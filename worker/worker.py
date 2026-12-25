"""Engine worker (03-api.md 5.2, decisions D2, D3, D14): long-lived, one job at a time, no network, read-only release tree.

Spec path is ``service/worker.py``; it lives in ``worker/`` while ``service/`` belongs to another lane (one ``git mv`` to relocate).

CLI: ``--spool DIR --id N [--max-jobs 500] [--max-rss-mb 400] [--selfcheck-only] [--describe]`` plus test knobs
(``--root``, ``--job-timeout``, ``--watchdog``, ``--poll-ms``).

* ``--describe`` prints the JSON that ``tools/build_artifact.py`` puts into ``RELEASE.json``.
* ``--selfcheck-only`` exits 0 or 78 with one line (``selfcheck ok ...`` or ``error ... Fix: ...``); no data cache rebuild is ever attempted.
* Job loop: poll ``queue/`` every 50 ms, claim by rename, empty the input file at once, run under ``setitimer`` (30 s) with a 45 s watchdog
  thread (``os._exit(75)``), write ``out/<job>.json``, clear ``score._SHEET_CACHE``, exit 0 after ``--max-jobs`` jobs, RSS above
  ``--max-rss-mb``, or a ``recycle`` flag (systemd restarts the unit). SIGTERM finishes the current job and exits 0.

Liveness: a daemon thread touches ``work/<id>/.alive`` every second for as long as the process lives (engine loop 87: it used to beat only
at the top of the poll loop, so ``workers_alive()`` read 0 during any job over 5 s). A hung job is still ended by the watchdog.
Engine loop 87 finding left untouched: ``rank_published`` engine_pool (plausible, not confirmed; needs an owner decision).

Hardening that does not depend on systemd: a write audit hook blocks every write under the release tree; ``tempfile`` is pointed at a
private 0700 directory in the spool ``tmp/`` (``service/importer.py`` writes each upload to a temp file); ``cache.build`` is guarded.
Logs: JSON lines on stdout; never a body, a name, or exception text derived from the input.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
import traceback
import contextlib

EX_CONFIG = 78
EX_WATCHDOG = 75
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
OPTION_KEYS = ("scenario", "engine", "role", "leveling")
#: what one workbench state counts towards ``max_jobs``: the page sends hundreds of short ones, and a recycle costs seconds (memory has its own limit)
BENCH_STATE_WEIGHT = 0.1
#: set by the gateway, never by a client: the UTC date (ISO) the freshness state of the report is computed for
GATEWAY_OPTION_KEYS = ("today",)
_WFLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
# os.mkfifo / os.mknod raise no audit event in CPython (3.12 checked): the hook cannot see them, ReadOnlyPaths= is the barrier.
_MUTATING = ("os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.truncate", "os.rename", "os.symlink", "os.link", "os.utime",
             "os.chown", "os.lchown", "os.setxattr", "os.removexattr")


class JobTimeout(BaseException):
    """Raised by the SIGALRM handler. A ``BaseException`` so that engine code with ``except Exception`` cannot swallow it."""


class SelfCheckError(Exception):
    def __init__(self, message: str, fix: str):
        super().__init__(message)
        self.message, self.fix = message, fix


#: entries the engine's identity caches may hold between two jobs (a warm worker that only reads shared data stays far below)
IDENTITY_ENTRIES_MAX = 30_000


def log(**kw) -> None:
    kw = dict({"ts": round(time.time(), 3)}, **kw)
    try:
        sys.stdout.write(json.dumps(kw, separators=(",", ":"), ensure_ascii=False, default=str) + "\n")
        sys.stdout.flush()
    except Exception:  # noqa: BLE001, S110 - logging must never break the worker loop (closed stdout, bad value)
        pass


def rss_mb() -> float:
    try:
        with open("/proc/self/statm") as fh:
            return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576.0
    except (OSError, ValueError, IndexError):
        return 0.0


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


# ------------------------------------------------------------------------------------------- guards
class WriteGuard:
    """Audit hook that blocks (and counts) any write under the release tree: defence in depth next to ``ReadOnlyPaths=``."""

    def __init__(self, root: str):
        self.root = os.path.realpath(root)
        self.blocked = 0
        self.armed = False

    def _under(self, p) -> bool:
        try:
            ap = os.path.abspath(os.fsdecode(p))
        except (TypeError, ValueError):
            return False
        return ap == self.root or ap.startswith(self.root + os.sep)

    def __call__(self, event, args):
        if not self.armed:
            return
        try:
            if event == "open":
                path, flags = args[0], args[2]
                if not isinstance(path, int) and isinstance(flags, int) and flags & _WFLAGS and self._under(path):
                    self.blocked += 1
                    raise PermissionError("write under the release tree is blocked")
            elif event in _MUTATING:
                targets = args[:2] if event in ("os.rename", "os.symlink", "os.link") else args[:1]
                for p in targets:
                    if isinstance(p, (str, bytes, os.PathLike)) and self._under(p):
                        self.blocked += 1
                        raise PermissionError("write under the release tree is blocked")
        except PermissionError:
            raise
        except Exception:  # noqa: BLE001 - an audit hook must never raise anything but the PermissionError above
            return


def install_rebuild_guard(cache_mod):
    """``cache.load()`` calls ``build(force=False)`` on every first use and that call is a no-op while the cache is fresh, so a stub that
    always raises (03-api.md 5.2 step 2) would make ``load()`` fail. This wrapper lets the no-op through and refuses any real rebuild."""
    from service.errors import ServiceError
    real = cache_mod.build
    if getattr(real, "_hearthgauge_guard", False):
        return real

    def guarded(*a, **k):
        if not k.get("force") and cache_mod.cache_is_fresh():
            return real(*a, **k)
        raise ServiceError("data_error", "data cache rebuild refused in the worker", "Rebuild the release artifact instead.")

    guarded._hearthgauge_guard = True
    cache_mod.build = guarded
    return guarded


def install_suggest_memo(gear_mod, keep: int = 512):
    """The closest names of a gear name the game data does not know cost about 0.2 s, and one request asks for the same ones several
    times over (a file with 13 such items: 98 calls, 22 s). The answer depends on the index and the text only, so it is kept."""
    real = gear_mod._NameIndex.suggest
    if getattr(real, "_hearthgauge_memo", False):
        return real
    kept: dict = {}

    def suggest(self, text: str, limit: int = 3):
        key = (self, text, limit)
        if key not in kept:
            if len(kept) >= keep:
                kept.clear()
            kept[key] = real(self, text, limit)
        return [dict(row) for row in kept[key]]

    suggest._hearthgauge_memo, suggest.forget = True, kept.clear
    gear_mod._NameIndex.suggest = suggest
    return suggest


# ------------------------------------------------------------------------------------------- release and self-check
def read_release(root: str) -> dict:
    path = os.path.join(root, "RELEASE.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rel = json.load(fh)
    except FileNotFoundError:
        raise SelfCheckError("RELEASE.json is missing", "Build the release artifact (tools/build_artifact.py).") from None
    except (OSError, ValueError):
        raise SelfCheckError("RELEASE.json is unreadable", "Rebuild the release artifact.") from None
    if not isinstance(rel, dict) or not isinstance(rel.get("release_id"), str):
        raise SelfCheckError("RELEASE.json has no release_id", "Rebuild the release artifact.")
    return rel


def _same(a, b) -> bool:
    return a == b or canonical(a) == canonical(b)


def selfcheck(root: str, rel: dict) -> dict:
    """The four checks of 5.2. Raises :class:`SelfCheckError`; returns the facts printed on success."""
    t0 = time.perf_counter()
    from ddoengine import cache
    names = rel.get("cache_files") or ([f"{a}.json" for a in cache.ATTRIBUTES] + ["meta.json"])
    for name in names:
        p = os.path.join(root, "data", "cache", name)
        try:
            if os.path.getsize(p) <= 0:
                raise SelfCheckError(f"data cache file {name} is empty", "Rebuild the release artifact.")
        except OSError:
            raise SelfCheckError(f"data cache file {name} is missing", "Rebuild the release artifact.") from None
    if os.path.lexists(os.path.join(root, "data", "ddobuilder")):
        raise SelfCheckError("data/ddobuilder exists in the release tree", "Remove it: the artifact ships data/cache only (a rebuild could overwrite the cache).")
    install_rebuild_guard(cache)
    from ddoengine import gear
    install_suggest_memo(gear)
    from service import ServiceError
    try:
        cache.load()
    except ServiceError as exc:
        raise SelfCheckError(exc.message, exc.fix) from None
    fixture = os.path.join(root, rel.get("health_fixture") or "health/fixture.DDOBuild")
    try:
        with open(fixture, "rb") as fh:
            raw = fh.read()
    except OSError:
        raise SelfCheckError("the health fixture is missing", "Rebuild the release artifact (health/fixture.DDOBuild).") from None
    import service
    try:
        rep = service.report(raw)
    except ServiceError as exc:
        raise SelfCheckError(f"the health fixture failed: {exc.code}", exc.fix) from None
    problems = service.validate(rep, service.load_schema("report"))
    if problems:
        raise SelfCheckError("the health fixture report does not validate against the schema", "Rebuild the release artifact.")
    for key in ("engine_version", "data_version"):
        if key in rel and not _same(rel[key], rep[key]):
            raise SelfCheckError(f"{key} differs between RELEASE.json and the running engine", "Rebuild the release artifact.")
    return {"engine_version": rep["engine_version"], "data_version": rep["data_version"], "cache_files": len(names),
            "ms": int((time.perf_counter() - t0) * 1000), "digest": hashlib.sha256(canonical(rep)).hexdigest()}


def describe() -> dict:
    import service
    from ddoengine import damage, score, scenario
    from service.report import data_version
    return {"engine_version": score.engine_version(), "data_version": data_version(),
            "schema": {"report": service.SCHEMA_VERSION, "compare": service.SCHEMA_VERSION},
            "scenarios": list(scenario.names()), "engines": sorted(damage.ENGINES), "roles": list(service.ROLES)}


# ------------------------------------------------------------------------------------------- jobs
def _error_result(job: str, kind, code: str, message: str, fix: str, wall_ms: int = 0) -> dict:
    return {"ok": False, "job": job, "kind": kind, "error": {"code": code, "message": message, "fix": fix}, "wall_ms": wall_ms}


def run_job(kind: str, body: bytes, options: dict, root: str, rel: dict) -> dict:
    """Run one job; returns the result payload (without ``job``, ``cpu_ms``, ``wall_ms``). Raises ``ServiceError`` for input errors."""
    import service
    from service import ServiceError
    if kind == "report":
        bad = [k for k in options if k not in OPTION_KEYS + GATEWAY_OPTION_KEYS]
        if bad:
            raise ServiceError("bad_request", "Option not available in this version.", "Remove the option.")
        kwargs = {k: v for k, v in options.items() if v is not None and k not in ("today", "leveling")}
        if options.get("leveling") is not None:
            if options["leveling"] != "on":
                raise ServiceError("bad_request", "Option not available in this version.", "Remove the option.")
            kwargs["leveling"] = True
        if options.get("today") is not None:
            import datetime
            try:
                kwargs["today"] = datetime.date.fromisoformat(str(options["today"]))
            except ValueError:
                raise ServiceError("bad_request", "Option not available in this version.", "Remove the option.") from None
        from service.bench.weight import check_gear_weight
        from service.importer import check_bytes
        check_gear_weight(check_bytes(body))
        rep = service.report(body, **kwargs)
        return {"ok": True, "kind": "report", "report": rep, "engine_version": rep["engine_version"],
                "data_version": rep["data_version"], "schema_version": rep["schema_version"]}
    if kind == "compare":
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ServiceError("bad_request", "The comparison input is not valid JSON.", "Send two report objects.") from None
        if (not isinstance(data, dict) or set(data) != {"a", "b"}
                or not all(isinstance(data[k], dict) and data[k].get("kind") == "report" for k in ("a", "b"))):
            raise ServiceError("bad_request", "The comparison input must be an object with two reports, a and b.", "Send two report objects.")
        comp = service.compare(data["a"], data["b"])
        return {"ok": True, "kind": "compare", "comparison": comp, "engine_version": comp["engine_version"],
                "data_version": comp["data_version"], "schema_version": comp["schema_version"]}
    if kind == "bench":
        line, _sep, raw = body.partition(b"\n")
        try:
            request = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ServiceError("bad_request", "The request line is not valid JSON.", "Send the request as the API reference describes it.") from None
        if isinstance(request, dict) and request.get("view") == "ddobuild":
            from service.bench.exportview import ddobuild, file_name
            out = ddobuild(raw, request)
            return {"ok": True, "kind": "bench", "bench_file": base64.b64encode(out).decode("ascii"), "file_name": file_name(raw, request)}
        from service.bench import bench
        doc = bench(raw, request)
        # sent as one string: the gateway passes the text on without parsing the document; NaN would not be JSON for a browser
        return {"ok": True, "kind": "bench", "bench_json": json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False),
                "engine_version": doc.get("engine_version")}
    if kind == "health":
        with open(os.path.join(root, rel.get("health_fixture") or "health/fixture.DDOBuild"), "rb") as fh:
            raw = fh.read()
        t0 = time.perf_counter()
        rep = service.report(raw)
        return {"ok": True, "kind": "health", "digest": hashlib.sha256(canonical(rep)).hexdigest(),
                "engine_version": rep["engine_version"], "data_version": rep["data_version"], "schema_version": rep["schema_version"],
                "report_ms": int((time.perf_counter() - t0) * 1000)}
    raise ServiceError("bad_request", "Unknown job kind.", "Use report, compare, bench or health.")


def _sentence(text: str) -> str:
    """``text`` with a capital and a final stop."""
    text = str(text).strip()
    return text[:1].upper() + text[1:] + ("" if not text or text.endswith((".", "?", "!")) else ".")


def _frames(exc: BaseException) -> list:
    return [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)][-8:]


class Worker:
    def __init__(self, spool_dir: str, worker_id: str, *, root: str = ROOT, max_jobs: int = 500, max_rss_mb: float = 400.0,
                 job_timeout: float = 30.0, watchdog: float = 45.0, poll_ms: int = 50, rel: dict | None = None, warmup_s: float = 0.0):
        from gateway.spool import Spool
        self.spool = Spool(spool_dir)
        self.id, self.root = str(worker_id), root
        self.max_jobs, self.max_rss_mb = max_jobs, max_rss_mb
        self.job_timeout, self.watchdog, self.poll_s = job_timeout, watchdog, poll_ms / 1000.0
        self.rel = rel if rel is not None else read_release(root)
        self.warmup_s = warmup_s
        self.jobs_done = 0
        self.wear = 0.0                              # what counts towards max_jobs
        self.started = time.time()
        self.stop = False

    # ---- one job
    def handle(self, claimed) -> dict:
        from service import ServiceError
        header, job = claimed.header, claimed.job
        kind = header.get("kind")
        t0, c0 = time.perf_counter(), time.process_time()
        if header.get("bad_header") or kind is None:
            result = _error_result(job, kind, "internal_error", "Unexpected failure.", "Try again; report the request id if it repeats.")
        elif header.get("release_id") != self.rel["release_id"]:
            result = _error_result(job, kind, "release_changed", "The release changed while the job waited.", "Retry the request.")
        else:
            from gateway.spool import RANK_WALL_FACTOR
            wall = RANK_WALL_FACTOR if header.get("lane") == "rank" else 1.0
            timer = threading.Timer(self.watchdog * wall, lambda: os._exit(EX_WATCHDOG))
            timer.daemon = True
            timer.start()
            old = signal.signal(signal.SIGALRM, self._on_alarm)
            try:
                try:
                    signal.setitimer(signal.ITIMER_REAL, self.job_timeout * wall)
                    from ddoengine._gc import relaxed_gc      # engine loop 46: one context per job, the thresholds are back before the next one
                    with relaxed_gc():
                        result = run_job(kind, claimed.body, header.get("options") or {}, self.root, self.rel)
                    result["job"] = job
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)   # engine loop 118: disarmed before any handler body runs; an alarm landing here still reaches the outer JobTimeout clause
            except ServiceError as exc:
                error = exc.public()
                if kind == "bench":             # the workbench shows message and fix one after the other
                    error = dict(error, message=_sentence(error["message"]), fix=_sentence(error["fix"]))
                result = {"ok": False, "job": job, "kind": kind, "error": error}
            except JobTimeout:
                result = _error_result(job, kind, "job_timeout", "The calculation took too long and was stopped.",
                                       "Try again; if it repeats, report the request id.")
            except BaseException as exc:                     # MemoryError and everything else: never echo exception text
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                log(event="job_exception", job=job, kind=kind, exc=exc.__class__.__name__, frames=_frames(exc))
                result = _error_result(job, kind, "internal_error", "Unexpected engine failure.",
                                       "Try again; if it repeats, report the request id.")
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
                signal.signal(signal.SIGALRM, old)
                timer.cancel()
        result["wall_ms"] = int((time.perf_counter() - t0) * 1000)
        result["cpu_ms"] = int((time.process_time() - c0) * 1000)
        return result

    @staticmethod
    def _on_alarm(signum, frame):
        raise JobTimeout()

    def after_job(self) -> None:
        try:
            from ddoengine import score
            cache = getattr(score, "_SHEET_CACHE", None)
            if cache is not None:
                cache.clear()
        except Exception:  # noqa: BLE001, S110 - best-effort cache clear between jobs
            pass
        from ddoengine import effects, gear
        from ddoengine.stats import stances
        getattr(gear._NameIndex.suggest, "forget", lambda: None)()        # it holds the indexes of the last file
        # caches keyed by object identity: each workbench state with buffs on adds its own effect copies, about 2 MB, up to the RSS limit
        if len(effects._DUMPS) + len(stances._STANCE_NAMES) > IDENTITY_ENTRIES_MAX:
            effects._DUMPS.clear()
            stances._STANCE_NAMES.clear()

    def should_recycle(self) -> str | None:
        if self.wear >= self.max_jobs - 1e-9:
            return "max_jobs"
        if rss_mb() > self.max_rss_mb:
            return "rss"
        for name in (f"recycle-{self.id}", "recycle"):
            p = os.path.join(self.spool.root, name)
            try:
                if name == "recycle" and os.stat(p).st_mtime <= self.started:
                    continue                                 # a global flag older than this process already did its job
                os.stat(p)
            except OSError:
                continue
            if name != "recycle":
                with contextlib.suppress(OSError):
                    os.unlink(p)
            return "flag"
        return None

    # ---- loop
    def start_heartbeat(self, interval: float = 1.0) -> threading.Event:
        """Beat from a daemon thread so a job longer than the 5 s liveness window does not make the gateway see no worker.
        The thread dies with the process (the watchdog's ``os._exit`` still ends a hung job); set the returned event to stop it."""
        done = threading.Event()

        def beat():
            while not done.is_set():
                self.spool.heartbeat(self.id)
                done.wait(interval)
        threading.Thread(target=beat, name="heartbeat", daemon=True).start()
        return done

    def run(self) -> int:
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "stop", True))
        self.spool.heartbeat(self.id)
        beat_done = self.start_heartbeat()
        try:
            self.warm_up()
            return self._loop()
        finally:
            beat_done.set()

    def warm_up(self) -> dict | None:
        """Compute the public sample builds (``worker/warmup.py``) before the first claim, inside ``warmup_s`` seconds. The heartbeat already beats, so
        the gateway sees a live worker: a job that arrives meanwhile is taken by the other worker or waits in the queue. A hard watchdog ends a stuck
        warm-up (``os._exit``, systemd restarts the unit); SIGTERM ends it at the next sample."""
        if self.warmup_s <= 0:
            return None
        from worker import warmup
        rss0 = rss_mb()

        def watch() -> threading.Timer:
            t = threading.Timer(self.warmup_s + 15.0, lambda: os._exit(EX_WATCHDOG))
            t.daemon = True
            t.start()
            return t
        timer = watch()

        def between() -> float:
            """Serve what is waiting before the next sample, so that a restart never makes a visitor wait for the warm-up. Returns the seconds spent."""
            nonlocal timer
            t0 = time.monotonic()
            while not self.stop:
                claimed = self.spool.claim(self.id)
                if claimed is None:
                    break
                timer.cancel()                       # the job has its own watchdog
                self._serve(claimed)
                timer = watch()
            return time.monotonic() - t0
        old = signal.signal(signal.SIGALRM, self._on_alarm)
        try:
            facts = warmup.warm_up(self.root, self.rel, self.warmup_s, alarm_exc=JobTimeout, should_stop=lambda: self.stop, clear=self.after_job, between=between)
        except BaseException as exc:                         # never block the worker on its own warm-up
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            log(event="warmup_failed", exc=exc.__class__.__name__, frames=_frames(exc))
            facts = {"runs": 0, "skipped": -1, "ms": 0, "stopped": "error"}
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
            timer.cancel()
        log(event="worker_warm", worker=self.id, rss_mb_before=round(rss0, 1), rss_mb_after=round(rss_mb(), 1), **facts)
        return facts

    def _publish(self, claimed, result: dict) -> bool:
        """Write the result; on OSError retry once with a minimal internal_error. False = nothing written: the claim stays so the
        gateway tick can time the job out (finishing it would leave no result and no marker, and the job would look queued)."""
        try:
            self.spool.write_result(claimed.job, result)
            return True
        except OSError as exc:
            log(event="result_write_failed", job=claimed.job, exc=exc.__class__.__name__)
        minimal = {"ok": False, "job": claimed.job, "error": {"code": "internal_error", "message": "The result could not be stored.",
                                                              "fix": "Try again; if it repeats, report the request id."}}
        try:
            self.spool.write_result(claimed.job, minimal)
            return True
        except OSError as exc:
            log(event="result_write_failed", job=claimed.job, exc=exc.__class__.__name__, retry=True)
            return False

    def _serve(self, claimed) -> None:
        result = self.handle(claimed)
        if self._publish(claimed, result):
            self.spool.finish(claimed)
        self.after_job()
        self.jobs_done += 1
        self.wear += BENCH_STATE_WEIGHT if claimed.header.get("lane") == "bench" else 1.0
        err = result.get("error") or {}
        log(event="job", job=claimed.job, kind=result.get("kind"), ok=result["ok"], code=err.get("code"), wall_ms=result["wall_ms"],
            cpu_ms=result["cpu_ms"], rss_mb=round(rss_mb(), 1), release_id=self.rel["release_id"])

    def _loop(self) -> int:
        log(event="worker_start", worker=self.id, release_id=self.rel["release_id"], pid=os.getpid())
        while not self.stop:
            claimed = self.spool.claim(self.id)
            if claimed is None:
                why = self.should_recycle()
                if why:
                    log(event="worker_recycle", worker=self.id, why=why, jobs=self.jobs_done)
                    return 0
                time.sleep(self.poll_s)
                continue
            self._serve(claimed)
            why = self.should_recycle()
            if why:
                log(event="worker_recycle", worker=self.id, why=why, jobs=self.jobs_done)
                return 0
        log(event="worker_stop", worker=self.id, jobs=self.jobs_done)
        return 0


def prepare_tmp(spool_dir: str, worker_id: str) -> str:
    """Private temp directory (0700) inside the spool ``tmp/``; ``tempfile`` is pointed at it so that uploaded builds written by
    ``service/importer.py`` never land in a shared ``/tmp`` and are swept at start."""
    d = os.path.join(spool_dir, "tmp", f"w{worker_id}")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    tempfile.tempdir = d
    os.environ["TMPDIR"] = d
    return d


def default_job_timeout(env=None) -> float:
    """Per-job alarm in seconds: HEARTHGAUGE_LIMIT_WORKER_ALARM_S (the gateway limit ``worker_alarm_s``) when it is a positive number, else 30."""
    raw = (os.environ if env is None else env).get("HEARTHGAUGE_LIMIT_WORKER_ALARM_S", "")
    try:
        v = float(raw)
    except ValueError:
        return 30.0
    return v if v > 0 else 30.0


def default_warmup_s() -> float:
    from worker import warmup
    return warmup.default_budget()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="worker_main.py")
    ap.add_argument("--spool")
    ap.add_argument("--id", default="0")
    ap.add_argument("--max-jobs", type=int, default=500)
    ap.add_argument("--max-rss-mb", type=float, default=400.0)
    ap.add_argument("--selfcheck-only", action="store_true")
    ap.add_argument("--describe", action="store_true")
    ap.add_argument("--root", default=ROOT, help=argparse.SUPPRESS)
    ap.add_argument("--job-timeout", type=float, default=default_job_timeout(), help=argparse.SUPPRESS)
    ap.add_argument("--watchdog", type=float, default=None, help=argparse.SUPPRESS)   # default: job timeout + 15 s, so a raised alarm still fires before the hard kill
    ap.add_argument("--poll-ms", type=int, default=50, help=argparse.SUPPRESS)
    ap.add_argument("--warmup-s", type=float, default=None, help="seconds of sample reports before the first job (0 = none; default HEARTHGAUGE_WARMUP_S or 20)")
    args = ap.parse_args(argv)
    sys.dont_write_bytecode = True
    root = os.path.realpath(args.root)
    guard = WriteGuard(root)
    sys.addaudithook(guard)
    guard.armed = True
    if args.describe:
        json.dump(describe(), sys.stdout, sort_keys=True)
        sys.stdout.write("\n")
        return 0
    if args.selfcheck_only:
        tmp = tempfile.mkdtemp(prefix="selfcheck-")
        tempfile.tempdir = tmp
        try:
            facts = selfcheck(root, read_release(root))
        except SelfCheckError as exc:
            print(f"error {exc.message} Fix: {exc.fix}")
            return EX_CONFIG
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        print(f"selfcheck ok engine={facts['engine_version']} cache_files={facts['cache_files']} ms={facts['ms']}")
        return 0
    if not args.spool:
        print("error --spool is required. Fix: pass --spool /run/hearthgauge/spool")
        return EX_CONFIG
    from gateway.spool import Spool
    spool = Spool(args.spool)
    if not spool.wait_for_dirs(30.0):
        print("error the spool directories do not exist. Fix: start hearthgauge-api first (RuntimeDirectory=hearthgauge)")
        return EX_CONFIG
    prepare_tmp(spool.root, args.id)
    try:
        rel = read_release(root)
        selfcheck(root, rel)
    except SelfCheckError as exc:
        print(f"error {exc.message} Fix: {exc.fix}")
        return EX_CONFIG
    w = Worker(args.spool, args.id, root=root, max_jobs=args.max_jobs, max_rss_mb=args.max_rss_mb, job_timeout=args.job_timeout,
               watchdog=args.watchdog if args.watchdog is not None else args.job_timeout + 15.0, poll_ms=args.poll_ms, rel=rel,
               warmup_s=args.warmup_s if args.warmup_s is not None else default_warmup_s())
    return w.run()
