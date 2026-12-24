"""tools/dataops/cycle.py and staging.py, fast path: fakes for the network, crun, the engine and the stack. Nothing is deployed, nothing leaves 127.0.0.1.

The real thing (a made-up upstream change, broken releases, kill -9) is run by hand and described in tools/dataops/RUNBOOK-refresh.md.
"""
import contextlib
import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "dataops"))
import cycle as C  # noqa: E402
import staging as S  # noqa: E402


GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")


def commit_all(repo: Path, branch: str = "main", message: str = "x") -> str:
    """Make ``repo`` a git repository on ``branch`` (once) and commit everything in it. Returns the commit."""
    if not (repo / ".git").exists():
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", branch], check=True, env=GIT_ENV, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=GIT_ENV, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", message], check=True, env=GIT_ENV, capture_output=True)
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def make_cfg(tmp: Path, **over) -> "C.Config":
    d = C.deep_merge(C.DEFAULTS, {"work_dir": str(tmp / "work"), "repo": str(tmp / "repo"), "shared_data": str(tmp / "shared"), **over})
    (tmp / "repo" / "data" / "builds").mkdir(parents=True, exist_ok=True)
    return C.Config(d)


GOOD_SITE = {"siteUrl": "https://site.example.org", "apiBase": "https://api.example.org", "turnstileSiteKey": "0x4AAAAAAAabcdefghijklmn"}


class Quiet(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.tmp = Path(tempfile.mkdtemp(prefix="cycletest-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)


class ConfigTests(Quiet):
    def test_defaults_are_safe(self):
        self.assertEqual(C.DEFAULTS["promote"], "ask")
        self.assertTrue(C.DEFAULTS["crun"]["enabled"])
        self.assertEqual(C.DEFAULTS["retry"]["max_tries"], 3)
        self.assertFalse(any(C.SECRET_KEY.search(k) for k in C.DEFAULTS))

    def test_a_secret_key_is_refused_with_a_fix(self):
        with self.assertRaises(C.CycleError) as cm:
            C.deep_merge(C.DEFAULTS, {"alert": {"webhook": "https://x"}})
        self.assertIn("Fix:", str(cm.exception))
        with self.assertRaises(C.CycleError):
            C.deep_merge(C.DEFAULTS, {"api_key": "x"})

    def test_a_credential_in_the_production_probe_headers_is_refused(self):
        p = self.tmp / "c.json"
        p.write_text(json.dumps({"production": {"probe_headers": {"CF-Access-Client-Secret": "x"}}}))
        with self.assertRaises(C.CycleError) as cm:
            C.Config.load(str(p))
        self.assertIn("Fix:", str(cm.exception))

    def test_a_token_file_path_is_allowed_and_unknown_keys_are_not(self):
        C.deep_merge(C.DEFAULTS, {"production": {"token_file": "/x/y"}})
        with self.assertRaises(C.CycleError):
            C.deep_merge(C.DEFAULTS, {"nonsense": 1})

    def test_promote_must_be_ask_or_auto(self):
        p = self.tmp / "c.json"
        p.write_text(json.dumps({"promote": "yes"}))
        with self.assertRaises(C.CycleError):
            C.Config.load(str(p))


class SiteValuesTests(Quiet):
    """The production site: configured completely, checked before anything is deployed, and a gateway still in staging mode is named, not rolled back."""

    def test_a_pages_project_without_site_values_is_refused_at_load(self):
        p = self.tmp / "c.json"
        p.write_text(json.dumps({"production": {"pages_project": "proj"}}))
        with self.assertRaises(C.CycleError) as cm:
            C.Config.load(str(p))
        self.assertIn("site_values", str(cm.exception))
        self.assertIn("Fix:", str(cm.exception))
        p.write_text(json.dumps({"production": {"pages_project": "proj", "site_values": "/x/v.json"}}))
        self.assertEqual(C.Config.load(str(p))["production"]["pages_project"], "proj")

    def values(self, **over):
        f = self.tmp / "v.json"
        f.write_text(json.dumps({**GOOD_SITE, **over}))
        return f

    def test_check_site_values_accepts_a_good_file_and_refuses_each_defect(self):
        C.check_site_values(str(self.values()))
        for over in ({"turnstileSiteKey": ""}, {"turnstileSiteKey": "off"}, {"turnstileSiteKey": "1x00000000000000000000AA"}, {"turnstileSiteKey": "0xshort"},
                     {"apiBase": "http://api.example.org"}, {"apiBase": "https://api.example.org/"}, {"siteUrl": ""}):
            with self.subTest(over), self.assertRaises(C.CycleError) as cm:
                C.check_site_values(str(self.values(**over)))
            self.assertIn("Fix:", str(cm.exception))
        with self.assertRaises(C.CycleError):
            C.check_site_values(str(self.tmp / "missing.json"))
        bad = self.tmp / "bad.json"
        bad.write_text("{not json")
        with self.assertRaises(C.CycleError):
            C.check_site_values(str(bad))
        bad.write_text("[1]")
        with self.assertRaises(C.CycleError):
            C.check_site_values(str(bad))

    def promote_run(self, values_path, status=200):
        cfg = make_cfg(self.tmp, promote="auto", production={"deploy_cmd": ["deploy", "{artifact}"], "rollback_cmd": ["rollback"], "url": "http://127.0.0.1:1",
                                                              "pages_project": "proj", "site_values": str(values_path)})
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        run.st["artifact"], run.st["release_id"] = "/a/b.tar.gz", "new"
        return run

    def test_a_bad_site_values_file_stops_the_promotion_before_the_api_is_deployed(self):
        run = self.promote_run(self.tmp / "missing.json")
        calls = []
        with mock.patch.object(C.subprocess, "run", lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0, "", "")):
            with self.assertRaises(C.CycleError) as cm:
                run.do_promote()
        self.assertIn("site_values", str(cm.exception))
        self.assertEqual(calls, [])

    def test_a_gateway_in_staging_mode_is_named_before_the_deployment(self):
        run = self.promote_run(self.values())
        calls = []
        with mock.patch.object(C.subprocess, "run", lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0, "", "")), \
                mock.patch.object(C, "_http", lambda *a, **k: (404, b"")):
            with self.assertRaises(C.CycleError) as cm:
                run.do_promote()
        self.assertIn("access mode staging", str(cm.exception))
        self.assertIn("go_public.sh", str(cm.exception))
        self.assertEqual(calls, [])                      # nothing deployed, nothing rolled back

    def test_the_probe_names_a_staging_gateway_on_a_404_without_a_token(self):
        with mock.patch.object(C, "_http", lambda *a, **k: (404, b"")):
            with self.assertRaises(C.CycleError) as cm:
                C.probe_api("http://x", {}, b"", {"release_id": "r"}, C.DEFAULTS["probe"], None, do_report=False)
        self.assertIn("access mode staging", str(cm.exception))
        # with a staging token the 404 is a wrong token, the generic message stays
        with mock.patch.object(C, "_http", lambda *a, **k: (404, b"")):
            with self.assertRaises(C.CycleError) as cm:
                C.probe_api("http://x", {"X-Staging-Token": "t"}, b"", {"release_id": "r"}, C.DEFAULTS["probe"], None)
        self.assertIn("answered 404", str(cm.exception))


class DetectTests(Quiet):
    def fake_repo(self, sha="a" * 40):
        r = self.tmp / "repo"
        (r / "data" / "builds").mkdir(parents=True)
        (r / "data" / "DATA-VERSION.json").write_text(json.dumps({"schema": 1, "ddobuilder_sha": sha, "game_update": "82.0.1", "game_update_date": "x", "refreshed_on": "2026-01-01"}))
        (r / "data" / "meta.json").write_text(json.dumps({"ids": ["b1", "b2"]}))
        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)).isoformat()
        for bid in ("b1", "b2"):
            (r / "data" / "builds" / f"{bid}.json").write_text(json.dumps({"id": bid, "name": bid, "likes": 1, "fetched": old}))
        commit_all(r, "main")
        return r

    def fake_hub(self, listing, pages, calls):
        def fetch(url):
            calls.append(url)
            return url
        return SimpleNamespace(BASE="https://hub", fetch=fetch, parse_listing=lambda page: (listing, 1, {}), parse_build=lambda bid, html, tags: pages[bid])

    def test_nothing_changed_exits_zero_and_a_new_pin_exits_ten(self):
        self.fake_repo()
        cfg = make_cfg(self.tmp, hub={"enabled": False})
        same = C.detect(cfg, ls_remote=lambda url: "a" * 40)
        self.assertFalse(same["changed"])
        moved = C.detect(cfg, ls_remote=lambda url: "b" * 40)
        self.assertTrue(moved["changed"])
        self.assertTrue(moved["key"].startswith("bbbbbbb"))
        args = SimpleNamespace(json=False)
        with mock.patch.object(C, "detect", return_value=same):
            self.assertEqual(C.cmd_detect(cfg, args), 0)
        with mock.patch.object(C, "detect", return_value=moved):
            self.assertEqual(C.cmd_detect(cfg, args), 10)

    def test_hub_new_removed_and_changed_builds(self):
        self.fake_repo()
        cfg = make_cfg(self.tmp)
        pages = {"b1": {"id": "b1", "name": "b1", "likes": 99, "fetched": "now"},          # only a volatile key moved: not a change
                 "b2": {"id": "b2", "name": "renamed", "likes": 1, "fetched": "now"}}      # a real change
        calls = []
        hub = self.fake_hub(["b2", "b3"], pages, calls)
        with mock.patch.object(C, "_load_ddobh", return_value=hub):
            d = C.detect_hub(cfg, fetch=hub.fetch)
        self.assertEqual(d["new"], ["b3"])
        self.assertEqual(d["removed"], ["b1"])
        self.assertEqual(d["changed"], ["b2"])
        self.assertTrue(d["digest"])

    def test_a_recent_look_is_not_repeated_and_the_cap_holds(self):
        self.fake_repo()
        cfg = make_cfg(self.tmp, hub={"max_rechecks": 1})
        pages = {"b1": {"id": "b1", "name": "b1", "likes": 1}, "b2": {"id": "b2", "name": "b2", "likes": 1}}
        hub = self.fake_hub(["b1", "b2"], pages, [])
        with mock.patch.object(C, "_load_ddobh", return_value=hub):
            first = C.detect_hub(cfg, fetch=hub.fetch)
            second = C.detect_hub(cfg, fetch=hub.fetch)
        self.assertEqual(first["checked"], 1)
        self.assertEqual(second["checked"], 1)       # the other one, not the same again
        checked = json.loads((cfg.state / "hub-checked.json").read_text())
        self.assertEqual(sorted(checked), ["b1", "b2"])

    def test_a_changed_build_is_reported_again_until_it_is_merged(self):
        self.fake_repo()
        cfg = make_cfg(self.tmp)
        pages = {"b1": {"id": "b1", "name": "b1", "likes": 1}, "b2": {"id": "b2", "name": "renamed", "likes": 1}}
        hub = self.fake_hub(["b1", "b2"], pages, [])
        with mock.patch.object(C, "_load_ddobh", return_value=hub):
            first = C.detect_hub(cfg, fetch=hub.fetch)
            second = C.detect_hub(cfg, fetch=hub.fetch)       # e.g. 'cycle.py detect' by hand, or a failed run, in between
        self.assertEqual(first["changed"], ["b2"])
        self.assertEqual(second["changed"], ["b2"])

    def test_an_empty_listing_is_an_error_not_nothing_changed(self):
        self.fake_repo()
        cfg = make_cfg(self.tmp)
        hub = self.fake_hub([], {}, [])
        with mock.patch.object(C, "_load_ddobh", return_value=hub), self.assertRaises(C.CycleError) as cm:
            C.detect_hub(cfg, fetch=hub.fetch)
        self.assertIn("Fix:", str(cm.exception))


class LockTests(Quiet):
    def test_second_holder_is_refused_and_release_frees_it(self):
        a, b = C.Lock(self.tmp), C.Lock(self.tmp)
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        a.release()
        self.assertTrue(b.acquire())
        b.release()

    def test_a_dead_holder_is_recognised_as_stale(self):
        C.write_json_atomic(self.tmp / "lock.json", {"pid": 2 ** 22 + 12345, "starttime": "1", "started": "2026-01-01T00:00:00Z"})
        lk = C.Lock(self.tmp)
        self.assertFalse(lk.holder()["alive"])
        self.assertTrue(lk.acquire())
        self.assertEqual(lk.recovered["pid"], 2 ** 22 + 12345)
        lk.release()

    def test_a_killed_process_releases_the_lock_by_itself(self):
        code = ("import sys; sys.path.insert(0, %r); import cycle, pathlib, time; l = cycle.Lock(pathlib.Path(%r)); "
                "print(l.acquire(), flush=True); time.sleep(60)") % (str(REPO / "tools" / "dataops"), str(self.tmp))
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.assertEqual(p.stdout.readline().strip(), "True")
        self.assertFalse(C.Lock(self.tmp).acquire())
        p.kill()
        p.wait()
        lk = C.Lock(self.tmp)
        self.assertTrue(lk.acquire())
        self.assertIsNotNone(lk.recovered)
        lk.release()


class FakeGateway(BaseHTTPRequestHandler):
    """The routes the probe uses. Class attributes set the behaviour of one test."""
    release = "rel-1"
    dps = 0.35
    skull = 0.0
    nan = False
    hang = False
    shares = {}

    def log_message(self, *a):
        pass

    def _send(self, status, obj=None, raw=None):
        body = raw if raw is not None else (json.dumps(obj).encode() if obj is not None else b"")
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.hang:
            import time
            time.sleep(5)
        p = self.path
        if p == "/healthz":
            self._send(200, {"ok": True, "release_id": self.release, "mode": "normal"})
        elif p == "/v1/meta":
            self._send(200, {"release_id": self.release, "data_version": {"ddobuilder_sha": "s" * 40, "game_update": "82.1"}})
        elif p.startswith("/v1/results/"):
            sid = p.rsplit("/", 1)[1]
            self._send(200 if sid in self.shares else 404, {"report": {}} if sid in self.shares else None)
        else:
            self._send(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        if self.path == "/v1/pass":
            self._send(200, {"pass": "p"})
        elif self.path == "/v1/report":
            dps = float("nan") if self.nan else self.dps
            rep = {"scored": True, "scenarios": {"P_played": {"dps_rel": {"value": dps}}}, "skull_held": {"solo_current": {"value": self.skull}}, "rules": {"counts": {"error": 0}}}
            self._send(200, raw=json.dumps({"id": "h" * 26, "report": rep}).encode())     # json.dumps writes NaN: that is the point
        elif self.path == "/v1/share":
            self.shares["abcdefghijkl"] = 1
            self._send(200, {"share_id": "abcdefghijkl", "delete_token": "tok"})
        else:
            self._send(404)

    def do_DELETE(self):
        self.shares.pop(self.path.rsplit("/", 1)[1], None)
        self._send(204)


class ProbeTests(Quiet):
    def serve(self, **attrs):
        handler = type("H", (FakeGateway,), dict(attrs, shares={}))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    probe_cfg = dict(C.DEFAULTS["probe"], http_timeout_s=1.0, report_timeout_s=3.0)
    baseline = {"figures": {"dps_played": 0.35, "skull_solo": 0.0, "rules_errors": 0}}

    def run_probe(self, url, **kw):
        return C.probe_api(url, {}, b"<x/>", dict({"release_id": "rel-1", "game_update": "82.1"}, **kw.pop("expect", {})), self.probe_cfg, kw.pop("baseline", self.baseline), **kw)

    def test_a_good_release_passes_and_the_share_is_created_and_deleted(self):
        res = self.run_probe(self.serve())
        self.assertEqual(res["figures"]["dps_played"], 0.35)

    def test_the_wrong_release_is_refused(self):
        with self.assertRaises(C.CycleError) as cm:
            self.run_probe(self.serve(release="old"))
        self.assertIn("expected rel-1", str(cm.exception))

    def test_old_data_is_refused(self):
        with self.assertRaises(C.CycleError) as cm:
            self.run_probe(self.serve(), expect={"game_update": "82.2"})
        self.assertIn("game update", str(cm.exception))

    def test_a_figure_that_is_not_finite_is_refused(self):
        with self.assertRaises(C.CycleError) as cm:
            self.run_probe(self.serve(nan=True))
        self.assertIn("JSON", str(cm.exception))

    def test_figures_too_far_from_the_last_good_release_are_refused(self):
        with self.assertRaises(C.CycleError) as cm:
            self.run_probe(self.serve(dps=0.9))
        self.assertIn("moved too far", str(cm.exception))
        with self.assertRaises(C.CycleError):
            self.run_probe(self.serve(skull=7.0))

    def test_a_small_move_is_inside_the_distance(self):
        self.run_probe(self.serve(dps=0.36))

    def test_a_hanging_gateway_fails_by_timeout_not_for_ever(self):
        with self.assertRaises(C.CycleError) as cm:
            self.run_probe(self.serve(hang=True))
        self.assertIn("no answer", str(cm.exception))

    def test_nothing_listening_is_a_failure(self):
        with self.assertRaises(C.CycleError):
            self.run_probe("http://127.0.0.1:1")

    def test_helpers(self):
        self.assertEqual(C.non_finite({"a": [1.0, float("inf")]}), ".a[1]")
        self.assertIsNone(C.non_finite({"a": [1.0, None]}))
        with self.assertRaises(C.CycleError):
            C.headline_figures({"scored": False})
        self.assertEqual(C.figure_distance({"dps_played": 0.2, "skull_solo": 0, "rules_errors": 0}, {"dps_played": 0.35, "skull_solo": 0, "rules_errors": 0}, self.probe_cfg)[0][:12], "damage index")


class RunStateTests(Quiet):
    def make_run(self, **over):
        cfg = make_cfg(self.tmp, crun={"enabled": False}, **over)
        run = C.Run(cfg, cfg.runs / "r1", key="k1")
        run.st["change"] = {"changed": True, "key": "k1", "sha": "a" * 40, "upstream": {"changed": True, "pinned": "b" * 40, "head": "a" * 40},
                            "hub": {"new": [], "removed": [], "changed": [], "enabled": False, "checked": 0, "errors": []}}
        return run

    def test_a_step_records_status_timing_and_log_path(self):
        run = self.make_run()
        run.step("detect", lambda: "fine")
        s = json.loads(run.state_path.read_text())["steps"]["detect"]
        self.assertEqual(s["status"], "ok")
        self.assertIn("seconds", s)
        self.assertIn("started", s)
        self.assertTrue(s["log"].endswith("detect.log"))

    def test_a_done_step_is_not_run_again_on_resume(self):
        run = self.make_run()
        calls = []
        run.step("detect", lambda: calls.append(1))
        run.step("detect", lambda: calls.append(1))
        self.assertEqual(len(calls), 1)

    def test_a_failed_step_keeps_its_message_and_a_resume_retries_it(self):
        run = self.make_run()
        def boom():
            raise C.CycleError("bad", "do this")
        with self.assertRaises(C.CycleError):
            run.step("pages", boom)
        saved = json.loads(run.state_path.read_text())["steps"]["pages"]
        self.assertEqual(saved["status"], "failed")
        self.assertIn("Fix: do this", saved["error"])
        run2 = C.Run(run.cfg, run.dir, hooks={})
        run2.recover()
        self.assertEqual(run2.st["steps"]["pages"]["status"], "pending")

    def test_a_crash_in_a_worktree_step_sends_the_run_back_to_a_new_worktree(self):
        run = self.make_run()
        run.st["steps"]["worktree"]["status"] = "ok"
        run.st["steps"]["refresh"]["status"] = "ok"
        run.st["steps"]["figures"]["status"] = "running"          # the process died here
        run.st["steps"]["baseline"]["status"] = "ok"
        run.save()
        run2 = C.Run(run.cfg, run.dir)
        run2.recover()
        for n in ("worktree", "refresh", "figures", "tests", "commit"):
            self.assertEqual(run2.st["steps"][n]["status"], "pending", n)
        self.assertEqual(run2.st["steps"]["baseline"]["status"], "ok")

    def test_a_crash_in_the_artifact_step_redoes_only_that_step(self):
        run = self.make_run()
        for n in ("worktree", "refresh", "commit"):
            run.st["steps"][n]["status"] = "ok"
        run.st["steps"]["artifact"]["status"] = "running"
        run.save()
        run2 = C.Run(run.cfg, run.dir)
        run2.recover()
        self.assertEqual(run2.st["steps"]["artifact"]["status"], "pending")
        self.assertEqual(run2.st["steps"]["commit"]["status"], "ok")

    def test_the_state_file_is_written_atomically(self):
        run = self.make_run()
        run.save()
        self.assertFalse([p for p in run.dir.iterdir() if ".tmp" in p.name])

    def test_run_cmd_logs_the_command_and_a_failure_ends_with_a_fix(self):
        run = self.make_run()
        run.step("pages", lambda: run.run_cmd("pages", [sys.executable, "-c", "print('hi')"]))
        self.assertIn("hi", run.log("pages").read_text())
        with self.assertRaises(C.CycleError) as cm:
            run.run_cmd("export", [sys.executable, "-c", "print('boom Fix: do the thing'); raise SystemExit(3)"])
        self.assertIn("Fix: do the thing", str(cm.exception))

    def test_a_timeout_kills_the_child_and_fails(self):
        run = self.make_run()
        with self.assertRaises(C.CycleError):
            run.run_cmd("export", [sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)


class WorktreeTests(Quiet):
    """The worktree step against a throw-away git repo: its data is a private copy, never a link to the shared data."""

    def setUp(self):
        super().setUp()
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        for args in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True, env=env, capture_output=True)
        self.shared = self.tmp / "shared"
        (self.shared / "cache").mkdir(parents=True)
        (self.shared / "cache" / "a.json").write_text("{}")
        (self.shared / "ddobuilder" / "Output").mkdir(parents=True)
        (self.shared / "ddobuilder" / "Output" / "f.xml").write_text("<a/>")

    def test_the_data_is_a_private_copy_and_writes_do_not_reach_the_shared_data(self):
        cfg = make_cfg(self.tmp, crun={"enabled": False})
        run = C.Run(cfg, cfg.runs / "r1", key="k1")
        run.st["change"] = {"key": "abc1234"}
        run.step("worktree", run.s_worktree)
        wt = run.wt
        for sub in ("cache", "ddobuilder", "generated"):
            p = wt / "data" / sub
            self.assertTrue(p.is_dir() and not p.is_symlink(), sub)
        (wt / "data" / "cache" / "a.json").write_text('{"changed": 1}')
        (wt / "data" / "ddobuilder" / "Output" / "f.xml").write_text("<b/>")
        self.assertEqual((self.shared / "cache" / "a.json").read_text(), "{}")
        self.assertEqual((self.shared / "ddobuilder" / "Output" / "f.xml").read_text(), "<a/>")
        self.assertRegex(run.st["branch"], r"^data/\d{4}-\d{2}-\d{2}-abc1234$")
        # discarding removes the worktree and the empty branch, and never anything outside work_dir/worktrees
        run.discard_worktree()
        self.assertFalse(wt.exists())
        r = subprocess.run(["git", "-C", str(self.repo), "branch", "--list", "data/*"], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "")
        self.assertEqual((self.shared / "cache" / "a.json").read_text(), "{}")

    def test_a_worktree_outside_the_work_dir_is_never_removed(self):
        cfg = make_cfg(self.tmp, crun={"enabled": False})
        run = C.Run(cfg, cfg.runs / "r1", key="k1")
        victim = self.tmp / "precious"
        victim.mkdir()
        with self.assertRaises(C.CycleError):
            run.git_worktree_remove(victim)
        self.assertTrue(victim.exists())

    def test_a_second_try_gets_a_new_branch_name(self):
        cfg = make_cfg(self.tmp, crun={"enabled": False})
        names = []
        for i in range(2):
            run = C.Run(cfg, cfg.runs / f"r{i}", key="k1")
            run.st["change"] = {"key": "abc1234"}
            run.step("worktree", run.s_worktree)
            names.append(run.st["branch"])
        self.assertEqual(len(set(names)), 2)


def _fail(run_self):
    run_self.st["steps"]["pages"]["status"] = "failed"
    raise C.CycleError("pages broke", "run build_pages.py")


class RunCommandTests(Quiet):
    """cmd_run end to end with a fake pipeline: failure memory, backoff, give-up, one alert, stale lock."""

    def setUp(self):
        super().setUp()
        self.cfg = make_cfg(self.tmp, crun={"enabled": False})
        self.alerts = []
        self.det = {"changed": True, "key": "k1", "sha": "a" * 40, "upstream": {"changed": True, "pinned": "b" * 40, "head": "a" * 40},
                    "hub": {"new": [], "removed": [], "changed": [], "enabled": False, "checked": 0, "errors": [], "digest": ""}}
        self.hooks = {"detect": lambda cfg: self.det}
        p = mock.patch.object(C, "alert", side_effect=lambda cfg, msg: self.alerts.append(msg) or True)
        p.start()
        self.addCleanup(p.stop)

    def run_with(self, execute, force=False):
        with mock.patch.object(C.Run, "execute", execute):
            return C.cmd_run(self.cfg, SimpleNamespace(force=force), hooks=self.hooks)

    def test_three_failures_then_one_alert_then_silence(self):
        self.cfg.d["retry"]["backoff_s"] = [0, 0]
        codes = [self.run_with(_fail) for _ in range(3)]
        self.assertEqual(codes, [1, 1, 1])
        self.assertEqual(self.run_with(_fail), 11)          # given up: not even tried
        self.assertEqual(self.run_with(_fail), 11)
        self.assertEqual(len(self.alerts), 2)                   # try 1 and the give-up, never more
        self.assertIn("pages", self.alerts[0])
        self.assertIn("Fix: run build_pages.py", self.alerts[0])
        self.assertIn("Giving up", self.alerts[1])
        f = json.loads((self.cfg.state / "failures.json").read_text())
        self.assertEqual(f["k1"]["tries"], 3)

    def test_a_cycle_that_dies_every_time_is_given_up_on(self):
        """kill -9, out of memory, power loss: the step never reports a failure, the process is just gone."""
        def die(run_self):
            run_self.st["steps"]["figures"]["status"] = "running"
            run_self.save()
            raise KeyboardInterrupt            # stands for the process vanishing: the state stays 'running'
        self.cfg.d["retry"]["backoff_s"] = [0, 0]
        for _ in range(3):
            with self.assertRaises(KeyboardInterrupt):
                self.run_with(die)
        self.assertEqual(self.run_with(die), 11)       # the fourth start sees three dead runs: given up, not run
        self.assertEqual(self.run_with(die), 11)
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("keeps dying during figures", self.alerts[0])
        self.assertIn("Fix:", self.alerts[0])

    def test_a_crash_backs_off_like_a_failure(self):
        """A step that kills the process (out of memory, disk full) is often one that does it again at once: the next start waits, as it does after a failure."""
        def die(run_self):
            run_self.st["steps"]["figures"]["status"] = "running"
            run_self.save()
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_with(die)
        executed = []
        self.assertEqual(self.run_with(lambda s: executed.append(1) or "nothing"), 11)      # the crash is counted and the 600 s wait applies
        self.assertEqual(executed, [])
        rec = json.loads((self.cfg.state / "failures.json").read_text())["k1"]
        self.assertEqual(rec["tries"], 1)
        self.assertGreater(rec["last_epoch"], 0)
        self.assertEqual(self.run_with(lambda s: executed.append(1) or "nothing", force=True), 0)      # --force goes now
        self.assertEqual(executed, [1])

    def test_backoff_waits_between_tries(self):
        self.assertEqual(self.run_with(_fail), 1)
        self.assertEqual(self.run_with(_fail), 11)          # 600 s have not passed
        self.assertEqual(self.run_with(_fail, force=True), 1)

    def test_a_new_upstream_change_starts_afresh(self):
        self.cfg.d["retry"]["backoff_s"] = [0, 0]
        for _ in range(3):
            self.run_with(_fail)
        self.det = dict(self.det, key="k2")
        self.assertEqual(self.run_with(_fail), 1)

    def test_success_clears_the_memory_and_a_staged_key_is_not_rerun(self):
        def good(run_self):
            run_self.st["status"] = "awaiting-promotion"
            run_self.st["awaiting_promotion"] = True
            return "awaiting"
        self.assertEqual(self.run_with(good), 0)
        self.assertIn("OK", self.alerts[-1])
        self.assertEqual(self.run_with(_fail), 0)           # same key, already on staging: nothing runs
        self.assertEqual(len(self.alerts), 1)

    def test_nothing_changed_runs_nothing(self):
        self.det = dict(self.det, changed=False)
        self.assertEqual(self.run_with(_fail), 0)
        self.assertEqual(self.alerts, [])

    def test_a_running_cycle_makes_the_second_one_exit_12(self):
        lk = C.Lock(self.cfg.state)
        self.assertTrue(lk.acquire())
        self.assertEqual(self.run_with(_fail), 12)
        lk.release()

    def test_a_stale_lock_is_taken_over_and_said(self):
        C.write_json_atomic(self.cfg.state / "lock.json", {"pid": 2 ** 22 + 99, "starttime": "1", "started": "2026-01-01T00:00:00Z"})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.run_with(lambda s: "nothing"), 0)
        self.assertIn("stale lock", out.getvalue())

    def test_status_prints_the_last_run(self):
        self.run_with(_fail)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            C.cmd_status(self.cfg, SimpleNamespace(json=False))
        self.assertIn("failed", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            C.cmd_status(self.cfg, SimpleNamespace(json=True))
        self.assertEqual(json.loads(out.getvalue())["last_run"]["status"], "failed")


class CrashedStagingTests(Quiet):
    def test_a_staging_root_left_without_its_config_is_made_again(self):
        cfg = make_cfg(self.tmp)
        half = cfg.work / "staging" / (S.PREFIX + "main")
        half.mkdir(parents=True)
        (half / S.MARKER).write_text("x")
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        st = run.staging()
        self.addCleanup(st.down)
        self.assertTrue((st.root / "staging.json").is_file())


class CommitStepTests(Quiet):
    def test_build_and_jobs_files_are_never_staged(self):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")
        wt = self.tmp / "wt"
        wt.mkdir()
        git = lambda *a: subprocess.run(["git", "-C", str(wt), *a], check=True, env=env, capture_output=True, text=True)  # noqa: E731
        git("init", "-q", "-b", "main")
        (wt / "data").mkdir()
        (wt / "data" / "x.json").write_text("1")
        (wt / "tools").mkdir()
        (wt / "tools" / "ddobuilder.sha").write_text("a" * 40 + "\n")
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        (wt / "data" / "x.json").write_text("2")
        (wt / "build" / "refresh").mkdir(parents=True)
        (wt / "build" / "refresh" / "state.json").write_text("{}")
        private = C.PRIVATE_PREFIXES[0]
        (wt / private).mkdir()
        (wt / private / "j.json").write_text("{}")
        cfg = make_cfg(self.tmp, crun={"enabled": False})
        run = C.Run(cfg, cfg.runs / "r1", key="k1")
        run.st["worktree"] = str(wt)
        run.st["change"] = {"upstream": {"changed": True, "pinned": "b" * 40, "head": "a" * 40}, "hub": {"new": [], "removed": [], "changed": []}}
        run.step("commit", run.s_commit)
        files = git("show", "--name-only", "--format=%B", "HEAD").stdout
        self.assertIn("data/x.json", files)
        self.assertNotIn("build/refresh", files)
        self.assertNotIn(C.PRIVATE_PREFIXES[0], files)
        self.assertIn(C.TRAILER, files)

    def test_nothing_to_commit_is_reported_not_forced(self):
        wt = self.tmp / "wt"
        wt.mkdir()
        subprocess.run(["git", "-C", str(wt), "init", "-q", "-b", "main"], check=True)
        (wt / "data").mkdir()
        cfg = make_cfg(self.tmp, crun={"enabled": False})
        run = C.Run(cfg, cfg.runs / "r1", key="k1")
        run.st["worktree"] = str(wt)
        run.step("commit", run.s_commit)
        self.assertTrue(run.st["no_change_after_regen"])


class AlertAndTimerTests(Quiet):
    def test_alert_is_one_line_and_reports_a_missing_channel(self):
        cfg = make_cfg(self.tmp, alert={"cmd": [sys.executable, "-c", "import sys; open(sys.argv[1], 'w').write(sys.argv[2])", str(self.tmp / "out.txt")]})
        self.assertTrue(C.alert(cfg, "line one\nline two   spaced"))
        self.assertEqual((self.tmp / "out.txt").read_text(), "line one line two spaced")
        cfg2 = make_cfg(self.tmp, alert={"cmd": ["false"]})
        self.assertFalse(C.alert(cfg2, "x"))

    def test_the_timer_text_is_a_user_unit_and_nothing_is_written(self):
        cfg = make_cfg(self.tmp)
        before = set(Path.home().glob(".config/systemd/user/*"))
        text = C.timer_text(cfg)
        self.assertIn("ExecStart=", text)
        self.assertIn(" run", text)
        self.assertIn("[Timer]", text)
        self.assertIn("OnCalendar=", text)
        self.assertIn("WantedBy=timers.target", text)
        self.assertNotIn("WantedBy=multi-user.target", text)
        self.assertEqual(before, set(Path.home().glob(".config/systemd/user/*")))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(C.main(["install-timer"]), 2)           # without --print it refuses

    def test_promote_commands_name_the_artifact_and_the_site(self):
        cfg = make_cfg(self.tmp, production={"target": "ssh:u@h", "pages_project": "proj"})
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        run.st["artifact"] = "/a/b.tar.gz"
        deploy, pages = run.promote_commands()
        self.assertEqual(deploy[-2:], ["ssh:u@h", "/a/b.tar.gz"])
        self.assertIn("--branch", pages)
        self.assertEqual(pages[pages.index("--branch") + 1], "production")

    def test_promote_ask_stops_and_names_the_command(self):
        cfg = make_cfg(self.tmp)
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        run.st["artifact"] = "/a/b.tar.gz"
        note = run.s_promote()
        self.assertIn("promote --run", note)
        self.assertTrue(run.st["awaiting_promotion"])

    def test_promote_auto_without_a_target_is_refused(self):
        cfg = make_cfg(self.tmp, promote="auto")
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        run.st["artifact"] = "/a/b.tar.gz"
        with self.assertRaises(C.CycleError) as cm:
            run.s_promote()
        self.assertIn("Fix:", str(cm.exception))

    def test_promote_auto_runs_the_deploy_and_probes_production_then_rolls_back_on_a_bad_probe(self):
        calls = []
        def fake_run(argv, **kw):
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, "", "")
        cfg = make_cfg(self.tmp, promote="auto", production={"deploy_cmd": ["deploy", "{artifact}"], "rollback_cmd": ["rollback"], "url": "http://127.0.0.1:1"})
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        run.st["artifact"], run.st["release_id"] = "/a/b.tar.gz", "r"
        with mock.patch.object(C.subprocess, "run", fake_run), mock.patch.object(C, "probe_api", side_effect=C.CycleError("down", "x")), \
                self.assertRaises(C.CycleError) as cm:
            run.s_promote()
        self.assertEqual(calls[0], ["deploy", "/a/b.tar.gz"])
        self.assertIn(["rollback"], calls)
        self.assertIn("rolled back", str(cm.exception))

    def test_production_rollback_is_proved_by_probing_the_old_release(self):
        """probe 1: the new release fails; probe 2: the old release answers again. Both are real calls of probe_api, faked here."""
        seen = []
        def fake_probe(url, headers, sample, expect, cfg_probe, baseline, **kw):
            seen.append(expect["release_id"])
            if expect["release_id"] == "new":
                raise C.CycleError("down", "x")
        cfg = make_cfg(self.tmp, promote="auto", production={"deploy_cmd": ["deploy", "{artifact}"], "rollback_cmd": ["rollback"], "url": "http://127.0.0.1:1"})
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        run.st["artifact"], run.st["release_id"] = "/a/b.tar.gz", "new"
        ok = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(C.subprocess, "run", return_value=ok), mock.patch.object(C, "probe_api", side_effect=fake_probe), \
                mock.patch.object(C.Run, "_prod_release", return_value="old"), self.assertRaises(C.CycleError):
            run.do_promote()
        self.assertEqual(seen, ["new", "old"])
        self.assertTrue(run.st["production_rollback_proof"]["answers"])

    def test_a_production_rollback_that_does_not_answer_says_so(self):
        def fake_probe(url, headers, sample, expect, cfg_probe, baseline, **kw):
            raise C.CycleError("down", "x")
        cfg = make_cfg(self.tmp, promote="auto", production={"deploy_cmd": ["deploy", "{artifact}"], "rollback_cmd": ["rollback"], "url": "http://127.0.0.1:1"})
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        run.st["artifact"], run.st["release_id"] = "/a/b.tar.gz", "new"
        ok = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(C.subprocess, "run", return_value=ok), mock.patch.object(C, "probe_api", side_effect=fake_probe), \
                mock.patch.object(C.Run, "_prod_release", return_value="old"), mock.patch.object(C.time, "sleep"), self.assertRaises(C.CycleError) as cm:
            run.do_promote()
        self.assertIn("ROLLBACK NOT PROVEN", str(cm.exception))
        self.assertFalse(run.st["production_rollback_proof"]["answers"])


class PromoteCrashTests(Quiet):
    """A promotion that stops half way and is run again must not deploy twice, and must not fail because the release is already current."""

    def setUp(self):
        super().setUp()
        self.live = "old"
        self.deploys = []
        self.site_values = self.tmp / "site-values.json"
        self.site_values.write_text(json.dumps(GOOD_SITE))
        self.cfg = make_cfg(self.tmp, promote="auto", production={"deploy_cmd": ["deploy", "{artifact}"], "rollback_cmd": ["rollback"], "url": "http://127.0.0.1:1", "pages_project": "proj",
                                                                   "site_values": str(self.site_values)})
        self.run_ = C.Run(self.cfg, self.cfg.runs / "r1", key="k")
        self.run_.st["artifact"], self.run_.st["release_id"] = "/a/b.tar.gz", "new"
        self.pages = []

    def fake_run(self, argv, **kw):
        if argv[0] == "deploy":
            self.deploys.append(list(argv))
            if self.live == "new":              # deploy.sh refuses a release that is already on the host
                return subprocess.CompletedProcess(argv, 1, "", "error: release new is already on this host\nFix: ...")
            self.live = "new"
        elif "deploy_pages.sh" in " ".join(argv):
            self.pages.append(1)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def go(self, probe=None):
        with mock.patch.object(C.subprocess, "run", self.fake_run), mock.patch.object(C.Run, "_prod_release", lambda s, p: self.live), \
                mock.patch.object(C, "probe_api", probe or (lambda *a, **k: {})):
            self.run_.do_promote()

    def test_a_crash_after_the_deployment_does_not_deploy_again(self):
        def die(*a, **k):
            raise KeyboardInterrupt            # the process vanishes after the deployment, before the probe
        with self.assertRaises(KeyboardInterrupt):
            self.go(die)
        self.assertEqual(len(self.deploys), 1)
        self.assertIn("deployed", self.run_.st["promote_phases"])
        again = C.Run(self.cfg, self.cfg.runs / "r1", key="k")                  # the next process reads the state file
        self.run_ = again
        self.go()
        self.assertEqual(len(self.deploys), 1)                                  # not deployed twice
        self.assertIn("probed", again.st["promote_phases"])
        self.assertEqual(len(self.pages), 1)
        self.assertIn("promoted_at", again.st)

    def test_a_crash_before_the_state_was_written_is_recognised_by_what_production_reports(self):
        self.live = "new"                      # the deployment landed, then the process died before it could write anything
        self.go()
        self.assertEqual(self.deploys, [])
        self.assertIn("already reports", self.run_.st["promote_phases"]["deployed"]["how"])

    def test_a_deploy_that_finds_the_release_already_on_the_host_is_not_a_failure(self):
        """The old process's deploy.sh went on by itself while the new one asked the host: the host refuses the second, which is the release we want."""
        reported = iter(["old", "new"])
        with mock.patch.object(C.subprocess, "run", self.fake_run), mock.patch.object(C.Run, "_prod_release", lambda s, p: next(reported, "new")), \
                mock.patch.object(C, "probe_api", lambda *a, **k: {}):
            self.live = "new"                  # fake_run answers 'already on this host'
            self.run_.do_promote()
        self.assertEqual(len(self.deploys), 1)
        self.assertIn("not deployed twice", self.run_.st["promote_phases"]["deployed"]["how"])
        self.assertIn("promoted_at", self.run_.st)

    def test_a_failed_probe_rolls_back_and_the_next_try_deploys_again_on_purpose(self):
        calls = []

        def bad(url, headers, sample, expect, cfg_probe, baseline, **kw):
            calls.append(expect["release_id"])
            if expect["release_id"] == "new" and len(calls) == 1:
                raise C.CycleError("down", "x")
        with mock.patch.object(C.subprocess, "run", self.fake_run), mock.patch.object(C.Run, "_prod_release", lambda s, p: self.live), \
                mock.patch.object(C, "probe_api", bad), self.assertRaises(C.CycleError):
            self.run_.do_promote()
        self.assertNotIn("deployed", self.run_.st["promote_phases"])
        self.assertEqual(self.run_.st["production_rollback_proof"]["answers"], True)


class BaseAndBranchTests(Quiet):
    """detect and the worktree read the SAME base; a crash in the commit step leaves no orphan branch."""

    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        (self.repo / "data" / "builds").mkdir(parents=True)
        self.version(self.repo, "a" * 40)
        (self.repo / "data" / "meta.json").write_text(json.dumps({"ids": []}))
        (self.repo / "marker.txt").write_text("main")
        commit_all(self.repo, "main")
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "-b", "base"], check=True, env=GIT_ENV, capture_output=True)
        self.version(self.repo, "c" * 40)
        (self.repo / "marker.txt").write_text("base")
        self.base_commit = commit_all(self.repo, "base", "base moves the pin")
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "main"], check=True, env=GIT_ENV, capture_output=True)
        self.shared = self.tmp / "shared"
        (self.shared / "cache").mkdir(parents=True)
        (self.shared / "ddobuilder").mkdir(parents=True)

    @staticmethod
    def version(repo, sha):
        (repo / "data" / "DATA-VERSION.json").write_text(json.dumps({"schema": 1, "ddobuilder_sha": sha, "game_update": "82.0.1", "game_update_date": "x", "refreshed_on": "2026-01-01"}))

    def test_detect_reads_base_ref_and_not_the_branch_that_is_checked_out(self):
        cfg = make_cfg(self.tmp, base_ref="base", hub={"enabled": False})
        self.assertEqual((self.repo / "marker.txt").read_text(), "main")              # the checkout is on main, whose pin is 'a'
        d = C.detect(cfg, ls_remote=lambda url: "c" * 40)
        self.assertFalse(d["changed"])                                                 # base pins 'c': upstream HEAD 'c' is not a change
        self.assertEqual(d["upstream"]["pinned"], "c" * 40)
        self.assertEqual(d["base_commit"], self.base_commit)
        moved = C.detect(cfg, ls_remote=lambda url: "d" * 40)
        self.assertTrue(moved["changed"])

    def test_the_hub_listing_is_compared_with_the_library_of_base_ref(self):
        main_ids = ["m1"]
        (self.repo / "data" / "meta.json").write_text(json.dumps({"ids": main_ids}))       # main (the checkout) knows m1; base knows nothing
        commit_all(self.repo, "main", "main has a build")
        cfg = make_cfg(self.tmp, base_ref="base")
        hub = SimpleNamespace(BASE="https://hub", fetch=lambda u: u, parse_listing=lambda page: (["m1"], 1, {}), parse_build=lambda *a: {})
        with mock.patch.object(C, "_load_ddobh", return_value=hub):
            d = C.detect_hub(cfg, fetch=hub.fetch)
        self.assertEqual(d["new"], ["m1"])             # new for base, even though the checkout already has it

    def test_the_worktree_starts_at_the_commit_the_detection_read_even_if_base_ref_moves(self):
        cfg = make_cfg(self.tmp, base_ref="base", crun={"enabled": False}, hub={"enabled": False})
        d = C.detect(cfg, ls_remote=lambda url: "d" * 40)
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "base"], check=True, env=GIT_ENV, capture_output=True)
        (self.repo / "marker.txt").write_text("later")
        commit_all(self.repo, "base", "base moved on after the detection")
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "main"], check=True, env=GIT_ENV, capture_output=True)
        run = C.Run(cfg, cfg.runs / "r1", key=d["key"])
        run.st["change"] = d
        run.step("worktree", run.s_worktree)
        head = subprocess.run(["git", "-C", str(run.wt), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, self.base_commit)
        self.assertEqual((run.wt / "marker.txt").read_text(), "base")

    def test_a_base_that_moved_drops_the_unfinished_run(self):
        cfg = make_cfg(self.tmp, base_ref="base", crun={"enabled": False}, hub={"enabled": False})
        d = C.detect(cfg, ls_remote=lambda url: "d" * 40)
        run = C.Run(cfg, cfg.runs / "r1", key=d["key"])
        run.st["change"], run.st["status"] = d, "failed"
        run.save()
        C.write_json_atomic(cfg.state / "current.json", {"run": "r1"})
        moved = dict(d, base_commit="f" * 40)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(C.Run, "execute", lambda s: "nothing"), mock.patch.object(C, "alert", return_value=True):
            C.cmd_run(cfg, SimpleNamespace(force=True), hooks={"detect": lambda c: moved})
        self.assertIn("base_ref moved", out.getvalue())

    # -- (c) no orphan branch
    def worktree_run(self):
        cfg = make_cfg(self.tmp, base_ref="base", crun={"enabled": False}, hub={"enabled": False}, shared_data=str(self.shared))
        d = C.detect(cfg, ls_remote=lambda url: "d" * 40)
        run = C.Run(cfg, cfg.runs / "r1", key=d["key"])
        run.st["change"] = d
        run.step("worktree", run.s_worktree)
        return cfg, run

    def branches(self):
        return subprocess.run(["git", "-C", str(self.repo), "branch", "--list", "data/*", "--format=%(refname:short)"], capture_output=True, text=True).stdout.split()

    def test_a_crash_right_after_the_commit_leaves_no_orphan_branch(self):
        cfg, run = self.worktree_run()
        (run.wt / "data" / "x.json").write_text("{}")
        real = C.Run.run_cmd

        def crash_after_commit(self_, name, argv, **kw):
            res = real(self_, name, argv, **kw)
            if "commit" in argv:
                raise KeyboardInterrupt            # the process vanishes with the commit made and the state not yet saved
            return res
        with mock.patch.object(C.Run, "run_cmd", crash_after_commit), self.assertRaises(KeyboardInterrupt):
            run.step("commit", run.s_commit)
        self.assertEqual(len(self.branches()), 1)                       # the commit is there: this is the orphan to be
        again = C.Run(cfg, cfg.runs / "r1", key=run.st["key"])           # the next process
        again.recover()
        self.assertEqual(self.branches(), [])
        self.assertFalse(run.wt.exists())
        self.assertNotIn("worktree", again.st)

    def test_a_branch_with_someone_elses_commit_is_kept(self):
        cfg, run = self.worktree_run()
        (run.wt / "data" / "y.json").write_text("{}")
        subprocess.run(["git", "-C", str(run.wt), "add", "-A", "data/y.json"], check=True, env=GIT_ENV, capture_output=True)
        subprocess.run(["git", "-C", str(run.wt), "commit", "-q", "-m", "the owner's work"], check=True, env=GIT_ENV, capture_output=True)
        run.st["steps"]["commit"]["status"] = "running"
        run.save()
        C.Run(cfg, cfg.runs / "r1", key=run.st["key"]).recover()
        self.assertEqual(len(self.branches()), 1)                       # never deleted: it is not this run's commit

    def test_a_crash_between_the_branch_and_the_state_leaves_no_orphan(self):
        cfg = make_cfg(self.tmp, base_ref="base", crun={"enabled": False}, hub={"enabled": False}, shared_data=str(self.shared))
        d = C.detect(cfg, ls_remote=lambda url: "d" * 40)
        run = C.Run(cfg, cfg.runs / "r1", key=d["key"])
        run.st["change"] = d
        with mock.patch.object(C.shutil, "copytree", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            run.step("worktree", run.s_worktree)                        # dies after 'git worktree add -b', before the step finished
        self.assertEqual(len(self.branches()), 1)
        C.Run(cfg, cfg.runs / "r1", key=d["key"]).recover()
        self.assertEqual(self.branches(), [])


class HubSyncTests(Quiet):
    """(d) the sync asks for the new and changed builds only, at a stated pace."""

    def test_the_sync_command_names_only_the_new_and_changed_builds_and_the_delay(self):
        cfg = make_cfg(self.tmp, crun={"enabled": False}, hub={"sync_delay_s": 4.0})
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        wt = self.tmp / "wt"
        (wt / "data" / "builds").mkdir(parents=True)
        run.st["worktree"] = str(wt)
        run.st["change"] = {"hub": {"new": ["n2", "n1"], "changed": ["c1"], "removed": ["gone"]}}
        seen = []

        def fake(self_, name, argv, **kw):
            seen.append(list(argv))
            for b in ("n1", "n2", "c1"):
                (wt / "data" / "builds" / f"{b}.json").write_text(json.dumps({"id": b, "fetched": "2099-01-01T00:00:00+00:00"}))
            return subprocess.CompletedProcess(argv, 0, "", "")
        with mock.patch.object(C.Run, "run_cmd", fake):
            note = run.s_hub_sync()
        argv = seen[0]
        self.assertEqual(argv[argv.index("--only") + 1], "c1,n1,n2")
        self.assertEqual(argv[argv.index("--delay") + 1], "4.0")
        self.assertNotIn("--max-age", argv)
        self.assertNotIn("--force", argv)
        self.assertIn("others were not requested", note)

    def test_a_sync_that_brought_back_nothing_new_is_a_failure(self):
        cfg = make_cfg(self.tmp, crun={"enabled": False})
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        wt = self.tmp / "wt"
        (wt / "data" / "builds").mkdir(parents=True)
        (wt / "data" / "builds" / "c1.json").write_text(json.dumps({"id": "c1", "fetched": "2020-01-01T00:00:00+00:00"}))
        run.st["worktree"] = str(wt)
        run.st["change"] = {"hub": {"new": [], "changed": ["c1"], "removed": []}}
        with mock.patch.object(C.Run, "run_cmd", lambda *a, **k: subprocess.CompletedProcess([], 0, "", "")), self.assertRaises(C.CycleError) as cm:
            run.s_hub_sync()
        self.assertIn("did not bring back", str(cm.exception))

    def test_a_build_taken_off_the_site_after_the_detection_is_skipped_not_a_failure(self):
        cfg = make_cfg(self.tmp, crun={"enabled": False})
        run = C.Run(cfg, cfg.runs / "r1", key="k")
        wt = self.tmp / "wt"
        (wt / "data" / "builds").mkdir(parents=True)
        (wt / "data" / "builds" / "n1.json").write_text(json.dumps({"id": "n1", "fetched": "2099-01-01T00:00:00+00:00"}))
        (wt / "data" / "meta.json").write_text(json.dumps({"ids": ["n1"]}))
        run.st["worktree"] = str(wt)
        run.st["change"] = {"hub": {"new": ["n1", "n2"], "changed": [], "removed": []}}
        with mock.patch.object(C.Run, "run_cmd", lambda *a, **k: subprocess.CompletedProcess([], 0, "", "")):
            note = run.s_hub_sync()
        self.assertIn("new 1", note)
        self.assertEqual(run.st["change"]["hub"]["new"], ["n1"])


class StagingTests(Quiet):
    def test_up_makes_a_private_root_with_free_ports_and_secrets(self):
        st = S.Staging.up(self.tmp / (S.PREFIX + "t"))
        self.assertTrue((st.root / S.MARKER).is_file())
        self.assertNotIn(st.port, S.TAKEN_PORTS)
        self.assertNotEqual(st.port, st.cfg["web_port"])
        for name in ("staging_token", "pass_key"):
            p = st.root / "creds" / name
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertGreaterEqual(len(p.read_text()), 32)
        self.assertTrue(os.access(st.root / "bin" / "systemctl", os.X_OK))
        env = st.env()
        self.assertEqual(env["HEARTHGAUGE_ROOT"], str(st.srv))
        self.assertEqual(env["HEARTHGAUGE_ALLOW_NONROOT"], "1")
        self.assertTrue(env["HEARTHGAUGE_HEALTH_URL"].startswith("http://127.0.0.1:"))
        self.assertEqual(env["HEARTHGAUGE_WORKERS"], "1")

    def test_a_folder_that_is_not_a_staging_root_is_refused_and_never_removed(self):
        other = self.tmp / "other"
        other.mkdir()
        (other / "keep.txt").write_text("x")
        with self.assertRaises(S.StagingError) as cm:
            S.Staging(other)
        self.assertIn("Fix:", str(cm.exception))
        with self.assertRaises(S.StagingError):
            S.unlock_and_remove(other)
        with self.assertRaises(S.StagingError):
            S.unlock_and_remove_path(other / "keep.txt")
        self.assertTrue((other / "keep.txt").exists())

    def test_a_root_name_without_the_prefix_is_refused(self):
        with self.assertRaises(S.StagingError):
            S.Staging.up(self.tmp / "plain")

    def test_down_removes_read_only_releases_and_stops_nothing_foreign(self):
        st = S.Staging.up(self.tmp / (S.PREFIX + "d"))
        rel = st.srv / "releases" / "r1"
        (rel / "data").mkdir(parents=True)
        (rel / "data" / "f").write_text("x")
        os.chmod(rel / "data" / "f", 0o444)
        os.chmod(rel / "data", 0o555)
        os.chmod(rel, 0o555)
        # a pid file that names a process that is not ours is not killed
        sleeper = subprocess.Popen(["sleep", "30"])
        self.addCleanup(sleeper.kill)
        (st.pids / "gateway.pid").write_text(str(sleeper.pid))
        self.assertIsNone(st.pid_of("gateway"))
        st.down()
        self.assertFalse(st.root.exists())
        self.assertIsNone(sleeper.poll())

    def test_the_fake_systemctl_ignores_what_deploy_sh_does_not_need(self):
        st = S.Staging.up(self.tmp / (S.PREFIX + "s"))
        self.assertEqual(S.fake_systemctl(st.root, ["daemon-reload"]), 0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            S.fake_systemctl(st.root, ["is-active", "hearthgauge-api"])
        self.assertEqual(out.getvalue().strip(), "inactive")

    def test_the_real_deploy_script_is_the_one_used(self):
        st = S.Staging.up(self.tmp / (S.PREFIX + "r"))
        r = st.deploy(self.tmp / "missing.tar.gz")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Fix:", r.stderr)
        self.assertIn("not found", r.stderr)


if __name__ == "__main__":
    unittest.main()
