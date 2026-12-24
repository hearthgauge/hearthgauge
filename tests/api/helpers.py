"""Shared helpers of the API tests: a minimal release tree, a gateway on 127.0.0.1, an HTTP client, a fake worker.

Nothing here binds anything but 127.0.0.1. Stdlib only.
"""
from __future__ import annotations

import atexit
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "engine" / "fixtures" / "synthetic"
FIXTURE_NAMES = ["synthetic-melee.DDOBuild", "synthetic-handwraps.DDOBuild", "synthetic-caster.DDOBuild", "synthetic-fullgear.DDOBuild"]
sys.path.insert(0, str(REPO))

_TREE = None
_TMP_DIRS = []


def _cleanup():
    for d in _TMP_DIRS:
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup)


def tmpdir(prefix="apitest-") -> Path:
    d = Path(tempfile.mkdtemp(prefix=prefix))
    _TMP_DIRS.append(str(d))
    return d


def _item_bundle(root: Path) -> None:
    """The item elements a release carries for a downloaded ``.DDOBuild`` (``infra/build_artifact.py`` makes them there too): the
    file next to the cache, else made from the item files of a checkout. Without either, the tree goes without, as a release would."""
    out = root / "data" / "cache" / "item-elements.json.gz"
    made = REPO / "data" / "cache" / out.name
    items = REPO / "data" / "ddobuilder" / "Output" / "DataFiles" / "Items"
    if made.is_file():
        shutil.copy2(made, out)
    elif items.is_dir():
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from service.bench import itemfiles, exportview; "
                "from ddoengine import cache; itemfiles.write(exportview.ITEMS, {n: i.get('file') or n for n, i in "
                "cache.load().items.items()}, Path(sys.argv[2]))")
        subprocess.run([sys.executable, "-c", code, str(REPO), str(out)], check=True)


def release_tree() -> Path:
    """A minimal release tree built once per test process (read-write; copy it before mutating): ``ddoengine``, ``service``, ``gateway``,
    ``worker``, 18 cache files, the small data files, ``health/fixture.DDOBuild`` and a ``RELEASE.json`` written from ``--describe``."""
    global _TREE
    if _TREE is not None:
        return _TREE
    sys.path.insert(0, str(REPO / "tools"))
    import api_baseline
    root = tmpdir("apitest-release-") / "release"
    root.mkdir()
    cache_files = api_baseline.build_tree(root)
    _item_bundle(root)
    for pkg in ("gateway", "worker"):
        shutil.copytree(REPO / pkg, root / pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    out = subprocess.run([sys.executable, "-I", str(root / "worker" / "worker_main.py"), "--describe"], capture_output=True, text=True, check=True)
    desc = json.loads(out.stdout)
    rel = dict(desc, release_id="test-release-1", built_at="2026-11-21T00:00:00Z", cache_files=cache_files,
               health_fixture="health/fixture.DDOBuild")
    (root / "RELEASE.json").write_text(json.dumps(rel, indent=1), encoding="utf-8")
    _TREE = root
    return root


def copy_tree(src: Path) -> Path:
    dst = tmpdir("apitest-copy-") / "release"
    shutil.copytree(src, dst, symlinks=True)
    return dst

# The freshness tests pin their own version file and ledger, so a data refresh (which rewrites data/DATA-VERSION.json and
# data/game-updates.json) cannot break them: they prove the stamp logic, not today's published data.
PINNED_DATA_VERSION = {"schema": 1, "ddobuilder_sha": "0" * 40, "game_update": "82.0.1", "game_update_date": "16/10/2026", "refreshed_on": "2026-11-18"}
PINNED_LEDGER = {"schema": 1, "updates": [
    {"number": "82.0.1", "date": "2026-10-16", "notes_url": "https://www.ddo.com/update-notes/ddo-update-82-0-1-release-notes", "note": "Update 82.0.1"},
    {"number": "82.1", "date": "2026-11-04", "notes_url": "https://www.ddo.com/update-notes/ddo-update-82-1-release-notes", "note": "Update 82.1"}]}
_PINNED = None


def pinned_release_tree() -> Path:
    """A copy of ``release_tree()`` whose ``data/DATA-VERSION.json`` and ``data/game-updates.json`` are the pinned fixtures above."""
    global _PINNED
    if _PINNED is None:
        root = copy_tree(release_tree())
        (root / "data" / "DATA-VERSION.json").write_text(json.dumps(PINNED_DATA_VERSION, indent=1), encoding="utf-8")
        (root / "data" / "game-updates.json").write_text(json.dumps(PINNED_LEDGER, indent=1), encoding="utf-8")
        rel = json.loads((root / "RELEASE.json").read_text(encoding="utf-8"))
        rel["data_version"] = {k: PINNED_DATA_VERSION[k] for k in ("ddobuilder_sha", "game_update", "game_update_date", "refreshed_on")}   # the worker checks it against the file
        (root / "RELEASE.json").write_text(json.dumps(rel, indent=1), encoding="utf-8")
        _PINNED = root
    return _PINNED



def fixture_bytes(name: str = "synthetic-melee.DDOBuild") -> bytes:
    return (FIXTURES / name).read_bytes()


# ------------------------------------------------------------------------------------------- gateway harness
def make_release_json(directory: Path, **over) -> Path:
    rel = {"release_id": "rel-test", "engine_version": "e" * 16, "data_version": {"ddobuilder_sha": "abc"}, "schema": {"report": "1.3", "compare": "1.3"},
           "scenarios": ["P0", "P_reaper", "P_boss"], "engines": ["handwraps", "caster"], "roles": ["melee", "caster"]}
    rel.update(over)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "RELEASE.json").write_text(json.dumps(rel), encoding="utf-8")
    return directory


class Gateway:
    """A gateway App + Server on 127.0.0.1:<free port> in a thread, with a captured log and an optional fake worker."""

    def __init__(self, *, access_mode="public", staging_token=None, origins=("https://pages.example",), limits=None, workers=1, start_jobs=True,
                 release_dir=None, auto_pass=True, verifier=None, turnstile="on", pass_key="test-pass-key", mode="normal", answers_key="test-answers-key-0123456789"):
        from gateway.config import Config, load_release
        from gateway.server import App, Server
        self.dir = tmpdir("apitest-gw-")
        if release_dir is None:
            make_release_json(self.dir / "release")
            release_dir = self.dir / "release"
        cfg = Config(listen_port=0, release_dir=str(release_dir), spool=str(self.dir / "spool"), db=str(self.dir / "store.db"), answers_db=str(self.dir / "answers.db"), answers_key=answers_key,
                     allowed_origins=tuple(origins), access_mode=access_mode, staging_token=staging_token, workers=workers,
                     pass_key=pass_key, turnstile=turnstile, mode=mode, flags_dir=str(self.dir / "flags"))
        cfg.limits.update(limits or {})
        cfg.validate()
        self.logs = []
        self.auto_pass = auto_pass
        self.app = App(cfg, load_release(cfg.release_dir), log_sink=self.logs.append, verifier=verifier)
        self.app.spool.ensure()
        if start_jobs:
            self.app.jobs.start(poll_ms=5)
        self.flags_dir = self.dir / "flags"           # a test creates or removes the flag files here
        self.server = Server(self.app)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.worker = None

    def close(self):
        if self.worker:
            self.worker.stop()
        self.app.jobs.stop()
        self.server.shutdown()
        self.server.server_close()

    def pass_for(self, ip=None, degraded=False, now=None) -> str:
        return self.app.signer.issue(ip, degraded, now)[0]

    def request(self, method, path, body=None, headers=None, timeout=15):
        headers = dict(headers or {})
        if self.auto_pass and method == "POST" and path in ("/v1/report", "/v1/compare") and "X-Pass" not in headers:
            headers["X-Pass"] = self.pass_for(headers.get("CF-Connecting-IP"))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, {k: v for k, v in resp.getheaders()}, data
        finally:
            conn.close()

    def json(self, method, path, body=None, headers=None):
        status, hdrs, data = self.request(method, path, body, headers)
        return status, hdrs, (json.loads(data) if data else None)

    def spool_files(self):
        out = []
        for d in ("tmp", "queue", "work", "out"):
            for dirpath, _dirs, files in os.walk(self.dir / "spool" / d):
                out += [os.path.join(dirpath, f) for f in files if f != ".alive"]
        return out


class FakeWorker(threading.Thread):
    """Stub worker speaking the spool protocol (no engine). ``behavior``: ``ok`` | ``error`` | ``hang`` | ``crash`` | ``slow``."""

    def __init__(self, spool, worker_id="1", behavior="ok", delay=0.0, release_id="rel-test", report_factory=None, error_code="input_rejected"):
        super().__init__(daemon=True)
        self.error_code = error_code              # the code of the error a worker in ``error`` behavior answers (a test may change it between requests)
        self.spool, self.id, self.behavior, self.delay, self.release_id = spool, worker_id, behavior, delay, release_id
        self.gate = None                          # optional threading.Event: results wait for it (single-flight tests)
        self.report_factory = report_factory      # callable(claimed) -> report dict (default: a canned one)
        self.bodies = {}                          # job id -> body bytes as the worker received them (test inspection only)
        self._stop_evt = threading.Event()
        self._beat = threading.Event()            # set once the first heartbeat file exists
        self.claimed = []

    def start(self):
        """Start the thread and return once the first heartbeat is on disk (loop 25: under load the thread could start late, and a ``/healthz``
        sent right after ``start()`` then saw no live worker and answered 503 ``no_worker``)."""
        super().start()
        if not self._beat.wait(30):
            raise RuntimeError("the fake worker wrote no heartbeat in 30 s. Fix: the machine is overloaded or the spool directory is not writable.")

    def stop(self):
        self._stop_evt.set()

    def run(self):
        last = 0.0
        while not self._stop_evt.is_set():
            if time.monotonic() - last > 0.5:
                self.spool.heartbeat(self.id)
                self._beat.set()
                last = time.monotonic()
            c = self.spool.claim(self.id)
            if c is None:
                time.sleep(0.005)
                continue
            self.claimed.append(c.job)
            self.bodies[c.job] = c.body
            if self.behavior == "hang":
                while not self._stop_evt.is_set():
                    time.sleep(0.05)
                return
            if self.behavior == "crash":
                continue
            if self.delay:
                time.sleep(self.delay)
            if self.gate is not None:
                self.gate.wait(30)
            kind = c.header.get("kind")
            if self.behavior == "error":
                res = {"ok": False, "job": c.job, "kind": kind, "error": {"code": self.error_code, "message": "This file is not a valid DDO Builder build.",
                                                                        "fix": "Export the build again from DDO Builder and upload the .DDOBuild file."},
                       "wall_ms": 5, "cpu_ms": 7}
            elif kind == "health":
                res = {"ok": True, "job": c.job, "kind": "health", "digest": "0" * 64, "engine_version": "e" * 16,
                       "data_version": {"ddobuilder_sha": "abc"}, "schema_version": "1.3"}
            elif kind == "bench":
                line, _sep, raw = c.body.partition(b"\n")
                doc = {"kind": "bench", "schema": 1, "request": json.loads(line), "file_bytes": len(raw)}
                res = {"ok": True, "job": c.job, "kind": kind, "bench_json": canonical(doc), "wall_ms": 5, "cpu_ms": 4}
            elif kind == "compare":
                res = {"ok": True, "job": c.job, "kind": kind, "comparison": {"kind": "comparison", "schema_version": "1.3", "comparable": True,
                                                                           "engine_version": "e" * 16, "data_version": {"ddobuilder_sha": "abc"}},
                       "engine_version": "e" * 16, "data_version": {"ddobuilder_sha": "abc"}, "schema_version": "1.3", "wall_ms": 5, "cpu_ms": 4}
            else:
                rep = self.report_factory(c) if self.report_factory else {"kind": "report", "schema_version": "1.3", "canned": True}
                res = {"ok": True, "job": c.job, "kind": kind, "report": rep,
                       "engine_version": "e" * 16, "data_version": {"ddobuilder_sha": "abc"}, "schema_version": "1.3", "wall_ms": 5, "cpu_ms": 4}
            self.spool.write_result(c.job, res)
            self.spool.finish(c)


# ------------------------------------------------------------------------------------------- worker harness
def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


EXPECT_TODAY = "2026-11-21"      # the date of exp["reports_today"]: a gateway under test pins app.today to it
_EXPECTED = None
_EXPECT_SCRIPT = r"""
import sys, json
sys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True
import datetime
from service import report, compare
fx = sys.argv[2]
names = sys.argv[3:]
reps = {n: report(open(fx + "/" + n, "rb").read()) for n in names}
# the 4 synthetic builds use 4 different engines, so the comparable pair is the handwraps build as asked and with the role forced
boss = names[1] + "#melee"
reps[boss] = report(open(fx + "/" + names[1], "rb").read(), role="melee")
today = datetime.date(2026, 11, 21)          # EXPECT_TODAY
reps_today = {n: report(open(fx + "/" + n, "rb").read(), today=today) for n in names}
out = {"reports_today": reps_today, "reports": reps, "compare": compare(reps[names[1]], reps[boss]), "compare_pair": [names[1], boss]}
print(json.dumps(out))
"""


def expected_outputs() -> dict:
    """What ``service.report`` / ``service.compare`` give for the 4 fixtures, computed in the SAME release tree and under ``python3 -I``
    (engine_version hashes the engine files, and other lanes edit the checkout while tests run)."""
    global _EXPECTED
    if _EXPECTED is None:
        root = release_tree()
        out = subprocess.run([sys.executable, "-I", "-c", _EXPECT_SCRIPT, str(root), str(FIXTURES)] + FIXTURE_NAMES, capture_output=True, text=True,
                             cwd=str(root), check=True)
        _EXPECTED = json.loads(out.stdout)
    return _EXPECTED


class WorkerProc:
    """A real worker process (``python3 -I worker/worker_main.py``) on a temp spool inside a release tree."""

    def __init__(self, root: Path, *extra, worker_id="1", spool=None):
        from gateway.spool import Spool
        self.dir = tmpdir("apitest-wk-")
        self.spool = spool or Spool(str(self.dir / "spool"))
        self.spool.ensure()
        self.log_path = self.dir / "worker.log"
        self.log_fh = open(self.log_path, "wb")
        self.proc = subprocess.Popen([sys.executable, "-I", str(root / "worker" / "worker_main.py"), "--spool", self.spool.root, "--id", worker_id,
                                      *(() if "--warmup-s" in extra else ("--warmup-s", "0")), *map(str, extra)], stdout=self.log_fh, stderr=subprocess.STDOUT, cwd=str(root))

    def wait_ready(self, timeout=90.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.spool.workers_alive(max_age_s=30) >= 1:
                return True
            if self.proc.poll() is not None:
                return False
            time.sleep(0.1)
        return False

    def submit(self, kind, body=b"", options=None, release_id="test-release-1"):
        from gateway.spool import new_job_id
        job = new_job_id()
        self.spool.enqueue(job, kind, body, release_id=release_id, options=options or {})
        return job

    def result(self, job, timeout=90.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            got = self.spool.collect(lambda j: j == job)
            if got:
                return got[0][1]
            if self.proc.poll() is not None and not self.spool.collect(lambda j: j == job):
                time.sleep(0.2)
                got = self.spool.collect(lambda j: j == job)
                if got:
                    return got[0][1]
                return None
            time.sleep(0.02)
        return None

    def run(self, kind, body=b"", options=None, **kw):
        return self.result(self.submit(kind, body, options, **kw))

    def log_text(self) -> str:
        self.log_fh.flush()
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.log_fh.close()
