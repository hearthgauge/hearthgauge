"""Worker jobs through the spool with a real worker process (03-api.md 5.2; API-3 acceptance). Engine tests: normal tier."""
import glob
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from tests.api.helpers import FIXTURE_NAMES, WorkerProc, canonical, expected_outputs, fixture_bytes, release_tree


class Jobs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()
        cls.exp = expected_outputs()
        cls.w = WorkerProc(cls.root, "--max-jobs", "1000")
        if not cls.w.wait_ready():
            raise RuntimeError("worker did not start:\n" + cls.w.log_text())

    @classmethod
    def tearDownClass(cls):
        cls.w.close()

    def test_fixture_reports_are_byte_equal_to_service_report(self):
        for name in FIXTURE_NAMES:
            res = self.w.run("report", fixture_bytes(name))
            self.assertTrue(res["ok"], (name, res))
            self.assertEqual(canonical(res["report"]), canonical(self.exp["reports"][name]), name)
            self.assertEqual(res["kind"], "report")
            self.assertEqual((res["engine_version"], res["schema_version"]), (self.exp["reports"][name]["engine_version"], "1.4"))
            self.assertEqual(res["data_version"], self.exp["reports"][name]["data_version"])
            self.assertIsInstance(res["wall_ms"], int)
            self.assertIsInstance(res["cpu_ms"], int)

    def test_report_validates_against_the_schema(self):
        from service import load_schema, validate
        res = self.w.run("report", fixture_bytes("synthetic-caster.DDOBuild"))
        self.assertEqual(validate(res["report"], load_schema("report")), [])

    def test_options_are_passed_and_checked(self):
        res = self.w.run("report", fixture_bytes("synthetic-handwraps.DDOBuild"), {"scenario": "P_boss"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["report"]["request"]["scenario"], "P_boss")
        res = self.w.run("report", fixture_bytes("synthetic-handwraps.DDOBuild"), {"engine": "handwraps", "role": "melee"})
        self.assertTrue(res["ok"])
        self.assertEqual((res["report"]["engine"]["status"], res["report"]["role"]["status"]), ("chosen", "chosen"))
        for bad in ({"leveling": True}, {"budget": 5}, {"leveling_reaper": True}):
            res = self.w.run("report", fixture_bytes("synthetic-handwraps.DDOBuild"), bad)
            self.assertFalse(res["ok"])
            self.assertEqual(res["error"]["code"], "bad_request")
        res = self.w.run("report", fixture_bytes("synthetic-handwraps.DDOBuild"), {"scenario": "nope"})
        self.assertEqual(res["error"]["code"], "bad_request")

    def test_compare_of_two_stored_reports_equals_service_compare(self):
        a, b = self.exp["compare_pair"]
        body = json.dumps({"a": self.exp["reports"][a], "b": self.exp["reports"][b]}).encode()
        res = self.w.run("compare", body)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "compare")
        self.assertEqual(canonical(res["comparison"]), canonical(self.exp["compare"]))
        self.assertTrue(res["comparison"]["comparable"])
        from service import load_schema, validate
        self.assertEqual(validate(res["comparison"], load_schema("compare")), [])

    def test_compare_input_errors(self):
        r = self.exp["reports"][FIXTURE_NAMES[0]]
        for body in (b"not json", b"[]", json.dumps({"a": r}).encode(), json.dumps({"a": r, "b": r, "c": 1}).encode(),
                     json.dumps({"a": r, "b": {"kind": "comparison"}}).encode(), json.dumps({"a": "x", "b": "y"}).encode()):
            res = self.w.run("compare", body)
            self.assertFalse(res["ok"], body[:20])
            self.assertEqual(res["error"]["code"], "bad_request")

    def test_health_job_returns_a_digest_and_timings(self):
        res = self.w.run("health")
        self.assertTrue(res["ok"])
        self.assertRegex(res["digest"], r"^[0-9a-f]{64}$")
        self.assertIsInstance(res["report_ms"], int)

    def test_input_errors_are_catalogued_and_never_echo_the_input(self):
        marker = b"ECHO-MARKER-77aa11bb"
        for body in (b"", b"plain text " + marker, b"<a>" + marker + b"</a>", b"<?xml version='1.0'?><Build>" + marker, b"<!DOCTYPE x>" + marker,
                     b"<x>\x00" + marker + b"</x>", b"\xff\xfe" + marker, b"PK\x03\x04" + marker, b"\x1f\x8b\x08\x00" + marker):
            res = self.w.run("report", body)
            self.assertFalse(res["ok"], body[:20])
            self.assertIn(res["error"]["code"], ("input_rejected", "unsupported_engine", "bad_request"), (body[:20], res))
            self.assertNotIn(marker.decode(), json.dumps(res), body[:20])
            self.assertEqual(set(res["error"]), {"code", "message", "fix"})
            self.assertNotIn("Fix:", res["error"]["message"])

    def test_release_changed_is_reported_without_running(self):
        res = self.w.run("report", fixture_bytes(), release_id="some-other-release")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "release_changed")
        self.assertEqual(res["wall_ms"] < 100, True)

    def test_unknown_kind_and_bad_header_never_crash_the_worker(self):
        from gateway import spool as sp
        job = sp.new_job_id()
        import time as _t
        with open(os.path.join(self.w.spool.queue, f"{_t.time_ns():019d}-{job}.job"), "wb") as fh:
            fh.write(b"garbage")
        res = self.w.result(job)
        self.assertEqual((res["ok"], res["error"]["code"]), (False, "internal_error"))
        self.assertTrue(self.w.run("health")["ok"])                      # still alive

    def test_input_file_is_emptied_and_marker_removed_after_the_job(self):
        marker = b"DISK-MARKER-5512"
        self.w.run("report", b"<Build>" + marker + b"</Build>")
        for path in glob.glob(str(self.w.spool.root) + "/**/*", recursive=True):
            if os.path.isfile(path):
                with open(path, "rb") as fh:
                    self.assertNotIn(marker, fh.read(), path)
        self.assertEqual(self.w.spool.running_jobs(), set())
        self.assertEqual(os.listdir(self.w.spool.queue), [])

    def test_uploaded_build_temp_file_stays_in_the_private_tmp_and_is_removed(self):
        before = set(glob.glob(os.path.join(tempfile.gettempdir(), "svc-*")))
        self.w.run("report", fixture_bytes("synthetic-melee.DDOBuild"))
        self.assertEqual(set(glob.glob(os.path.join(tempfile.gettempdir(), "svc-*"))), before)   # never in the shared /tmp
        wdir = os.path.join(self.w.spool.tmp, "w1")
        self.assertEqual(oct(os.stat(wdir).st_mode & 0o777), "0o700")
        self.assertEqual(os.listdir(wdir), [])

    def test_logs_are_json_lines_without_content(self):
        text = self.w.log_text()
        recs = [json.loads(l) for l in text.splitlines() if l.startswith("{")]
        jobs = [r for r in recs if r.get("event") == "job"]
        self.assertTrue(jobs)
        for r in jobs:
            for k in ("ts", "job", "kind", "ok", "wall_ms", "cpu_ms", "rss_mb", "release_id"):
                self.assertIn(k, r)
        self.assertNotIn("ECHO-MARKER", text)
        self.assertNotIn("Traceback", text)

    def test_the_tree_is_never_written_to(self):
        self.assertEqual(list(self.root.rglob("*.lock")), [])
        self.assertFalse((self.root / "data" / "cache" / "generate").exists())
        self.assertFalse((self.root / "data" / "ddobuilder").exists())


class TimeoutAndRecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()

    def test_job_timeout_returns_job_timeout_and_the_worker_survives(self):
        w = WorkerProc(self.root, "--job-timeout", "0.02", "--watchdog", "60")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        res = w.run("report", fixture_bytes("synthetic-fullgear.DDOBuild"))
        self.assertEqual((res["ok"], res["error"]["code"]), (False, "job_timeout"))
        self.assertEqual(res["error"]["fix"], "Try again; if it repeats, report the request id.")
        self.assertLess(res["wall_ms"], 3000)
        for _ in range(20):                                             # an instant job still works afterwards; on a loaded machine it can miss the 20 ms too
            res = w.run("report", b"")
            if res["error"]["code"] != "job_timeout":
                break
        self.assertEqual(res["error"]["code"], "input_rejected")
        self.assertIsNone(w.proc.poll())

    def test_env_worker_alarm_sets_the_job_timeout(self):
        """Engine loop 129: HEARTHGAUGE_LIMIT_WORKER_ALARM_S reaches the worker (before: ignored, 30 s)."""
        with mock.patch.dict(os.environ, {"HEARTHGAUGE_LIMIT_WORKER_ALARM_S": "0.02"}):
            w = WorkerProc(self.root, "--watchdog", "60")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        res = w.run("report", fixture_bytes("synthetic-fullgear.DDOBuild"))
        self.assertEqual((res["ok"], res["error"]["code"]), (False, "job_timeout"))
        self.assertLess(res["wall_ms"], 5000)

    def test_ki_caster_engine_runs_in_the_release_tree(self):
        """Engine loop 129: data/ki is in the artifact (before: FileNotFoundError, internal_error)."""
        w = WorkerProc(self.root)
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        res = w.run("report", fixture_bytes("synthetic-fullgear.DDOBuild"), options={"engine": "ki-caster"})
        self.assertTrue(res["ok"], res)
        self.assertTrue((self.root / "data" / "ki" / "ki.json").is_file())

    def test_watchdog_kills_a_hung_worker_with_exit_75(self):
        w = WorkerProc(self.root, "--job-timeout", "60", "--watchdog", "0.4")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        w.submit("report", fixture_bytes("synthetic-caster.DDOBuild"))        # the slowest synthetic build (about 1.5 s cold)
        self.assertEqual(w.proc.wait(timeout=30), 75)

    def test_recycle_after_max_jobs_exits_0(self):
        w = WorkerProc(self.root, "--max-jobs", "3")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        for _ in range(3):
            self.assertIsNotNone(w.run("report", b""))
        self.assertEqual(w.proc.wait(timeout=20), 0)
        self.assertIn('"event":"worker_recycle"', w.log_text())
        self.assertIn('"why":"max_jobs"', w.log_text())

    def test_recycle_on_rss_threshold_and_flag_file(self):
        w = WorkerProc(self.root, "--max-rss-mb", "1")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        w.run("report", b"")
        self.assertEqual(w.proc.wait(timeout=20), 0)
        self.assertIn('"why":"rss"', w.log_text())
        w2 = WorkerProc(self.root, "--max-jobs", "100")
        self.addCleanup(w2.close)
        self.assertTrue(w2.wait_ready(), w2.log_text())
        with open(os.path.join(w2.spool.root, "recycle-1"), "w"):
            pass
        w2.run("report", b"")
        self.assertEqual(w2.proc.wait(timeout=20), 0)
        self.assertFalse(os.path.exists(os.path.join(w2.spool.root, "recycle-1")))     # consumed: the restart does not loop

    def test_sigterm_finishes_the_current_job_then_exits_0(self):
        import signal
        w = WorkerProc(self.root)
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        job = w.submit("report", fixture_bytes("synthetic-melee.DDOBuild"))
        deadline = time.monotonic() + 10
        while job not in w.spool.running_jobs() and time.monotonic() < deadline:
            time.sleep(0.01)
        w.proc.send_signal(signal.SIGTERM)
        res = w.result(job)
        self.assertTrue(res and res["ok"], res)
        self.assertEqual(w.proc.wait(timeout=20), 0)
        self.assertIn('"event":"worker_stop"', w.log_text())


class InProcess(unittest.TestCase):
    def test_sheet_cache_is_cleared_after_a_job(self):
        from ddoengine import score
        from worker import worker as wk
        w = object.__new__(wk.Worker)
        if not hasattr(score, "_SHEET_CACHE"):          # another lane removed the cache (REPO-5): the clear must then be a no-op
            wk.Worker.after_job(w)
            return
        score._SHEET_CACHE["probe"] = {"x": 1}
        wk.Worker.after_job(w)
        self.assertEqual(score._SHEET_CACHE, {})

    def test_heartbeat_continues_while_the_main_thread_is_busy(self):
        """Engine loop 87: the beat was in the poll loop, so a job over 5 s made workers_alive() drop to 0."""
        from gateway.spool import ALIVE_FILE, Spool
        from worker import worker as wk
        with tempfile.TemporaryDirectory() as d:
            w = object.__new__(wk.Worker)
            w.spool, w.id = Spool(d), "7"
            done = w.start_heartbeat(interval=0.05)
            try:
                alive = os.path.join(w.spool.worker_dir("7"), ALIVE_FILE)
                time.sleep(0.2)                                   # the main thread does no polling here, as during a long job
                m1 = os.stat(alive).st_mtime_ns
                time.sleep(0.3)
                self.assertGreater(os.stat(alive).st_mtime_ns, m1)
                self.assertEqual(w.spool.workers_alive(), 1)
            finally:
                done.set()

    def test_job_timeout_is_a_base_exception_so_engine_code_cannot_swallow_it(self):
        from worker import worker as wk
        self.assertTrue(issubclass(wk.JobTimeout, BaseException))
        self.assertFalse(issubclass(wk.JobTimeout, Exception))


    def test_alarm_inside_an_except_handler_still_gives_a_result(self):
        """Engine loop 118: an alarm landing in the ServiceError handler body escaped handle() and killed the worker."""
        import tempfile as tf
        from gateway.spool import Spool, new_job_id
        from service import ServiceError
        from worker import worker as wk
        d = tf.mkdtemp(prefix="apitest-alarm-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        sp = Spool(d)
        sp.ensure()
        sp.enqueue(new_job_id(), "health", b"", release_id="r1", options={})
        w = wk.Worker(d, "1", rel={"release_id": "r1"}, job_timeout=0.3, watchdog=30)
        claimed = sp.claim("1")
        orig = ServiceError.public

        def slow_public(self):
            time.sleep(0.6)                                          # the alarm fires here, inside the handler body
            return orig(self)

        def bad(*a, **k):
            raise ServiceError("bad_request", "x", "y")
        with mock.patch.object(wk, "run_job", bad), mock.patch.object(ServiceError, "public", slow_public):
            res = w.handle(claimed)
        self.assertEqual((res["ok"], res["error"]["code"]), (False, "bad_request"))


class InProcessLoop(unittest.TestCase):
    """Engine loop 109: idle recycle and result-write failures, with a real spool and an in-process Worker."""

    def make(self, **kw):
        from gateway.spool import Spool
        from worker.worker import Worker
        d = tempfile.mkdtemp(prefix="apitest-loop-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        Spool(d).ensure()
        w = Worker(d, "1", rel={"release_id": "r1"}, poll_ms=1, **kw)
        return w

    def test_idle_worker_honours_the_recycle_flag(self):
        w = self.make()
        flag = os.path.join(w.spool.root, "recycle-1")
        with open(flag, "w"):
            pass
        timer = __import__("threading").Timer(1.0, lambda: setattr(w, "stop", True))
        timer.start()
        self.addCleanup(timer.cancel)
        self.assertEqual(w._loop(), 0)
        self.assertFalse(w.stop)                                    # left by the recycle, not by the safety timer
        self.assertFalse(os.path.exists(flag))                      # per-worker flag consumed

    def _job(self, w):
        from gateway.spool import new_job_id
        job = new_job_id()
        w.spool.enqueue(job, "report", b"", release_id="r1", options={})
        return job

    def _run_one(self, w):
        orig = w.spool.claim
        seen = []

        def claim(wid):
            c = orig(wid)
            if c is None:
                w.stop = True
            else:
                seen.append(c)
            return c
        w.spool.claim = claim
        with mock.patch.object(w, "handle", return_value={"ok": True, "kind": "report", "wall_ms": 1, "cpu_ms": 1}):
            w._loop()
        return seen

    def test_write_failure_retries_with_a_minimal_error_result(self):
        w = self.make()
        job = self._job(w)
        real = w.spool.write_result
        calls = []

        def flaky(j, r):
            calls.append(r)
            if len(calls) == 1:
                raise OSError("disk full")
            return real(j, r)
        w.spool.write_result = flaky
        self._run_one(w)
        (j, res), = w.spool.collect(lambda x: True)
        self.assertEqual((j, res["ok"], res["error"]["code"]), (job, False, "internal_error"))
        self.assertEqual(os.listdir(w.spool.work + "/1"), [".alive"] if os.path.exists(w.spool.work + "/1/.alive") else [])

    def test_double_write_failure_keeps_the_claim_for_the_gateway_timeout(self):
        w = self.make()
        job = self._job(w)
        w.spool.write_result = mock.Mock(side_effect=OSError("read-only"))
        seen = self._run_one(w)
        self.assertEqual(w.spool.write_result.call_count, 2)
        self.assertTrue(os.path.exists(seen[0].path))               # marker kept: the job is not silently "finished"
        self.assertEqual(os.listdir(w.spool.out), [])
        self.assertEqual(seen[0].job, job)


if __name__ == "__main__":
    unittest.main()
