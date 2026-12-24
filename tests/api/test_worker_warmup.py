"""Worker warm-up at start (worker/warmup.py) and the cost bound of a slow file (rb4 load): real worker processes on the test release tree."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from tests.api.helpers import WorkerProc, fixture_bytes, release_tree

REPO = Path(__file__).resolve().parents[2]
SORCERER = (REPO / "infra" / "health" / "warmup" / "caster.DDOBuild").read_bytes()


def events(w, name):
    out = []
    for line in w.log_text().splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("event") == name:
            out.append(d)
    return out


class SampleFiles(unittest.TestCase):
    def test_samples_are_melee_caster_ranged_then_the_health_fixture(self):
        from worker import warmup
        root = str(release_tree())
        names = [os.path.basename(p) for p in warmup.sample_files(root, {})]
        self.assertEqual(names, ["caster.DDOBuild", "melee.DDOBuild", "ranged.DDOBuild", "fixture.DDOBuild"])

    def test_a_missing_folder_leaves_the_health_fixture_only(self):
        from worker import warmup
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "health").mkdir()
            (Path(d) / "health" / "fixture.DDOBuild").write_bytes(b"x")
            self.assertEqual([os.path.basename(p) for p in warmup.sample_files(d, {})], ["fixture.DDOBuild"])
            self.assertEqual(warmup.sample_files(d + "/nothing", {}), [])

    def test_budget_from_the_environment(self):
        from worker import warmup
        self.assertEqual(warmup.default_budget({}), warmup.DEFAULT_BUDGET_S)
        self.assertEqual(warmup.default_budget({"HEARTHGAUGE_WARMUP_S": "0"}), 0.0)
        self.assertEqual(warmup.default_budget({"HEARTHGAUGE_WARMUP_S": "-3"}), 0.0)
        self.assertEqual(warmup.default_budget({"HEARTHGAUGE_WARMUP_S": "12.5"}), 12.5)
        self.assertEqual(warmup.default_budget({"HEARTHGAUGE_WARMUP_S": "soon"}), warmup.DEFAULT_BUDGET_S)
        self.assertEqual(warmup.default_budget({"HEARTHGAUGE_WARMUP_S": "inf"}), warmup.MAX_BUDGET_S)      # never open-ended
        self.assertEqual(warmup.default_budget({"HEARTHGAUGE_WARMUP_S": "1e9"}), warmup.MAX_BUDGET_S)
        self.assertEqual(warmup.default_budget({"HEARTHGAUGE_WARMUP_S": "nan"}), warmup.DEFAULT_BUDGET_S)

    def test_a_stop_request_ends_the_warm_up_before_the_first_run(self):
        from worker import warmup
        from worker.worker import JobTimeout
        facts = warmup.warm_up(str(release_tree()), {}, 30.0, alarm_exc=JobTimeout, should_stop=lambda: True)
        self.assertEqual((facts["runs"], facts["stopped"]), (0, "stop"))


class WarmWorker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()

    def test_a_worker_warms_up_then_serves_and_the_heartbeat_beats_meanwhile(self):
        w = WorkerProc(self.root, "--warmup-s", "40")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())             # alive from the first beat, before the warm-up ends
        job = w.submit("report", fixture_bytes("synthetic-melee.DDOBuild"))   # arrives meanwhile: served between two warm-up runs
        res = w.result(job, timeout=120)
        self.assertTrue(res["ok"], res)
        end = time.monotonic() + 90
        while not events(w, "worker_warm") and time.monotonic() < end:
            time.sleep(0.1)
        warm = events(w, "worker_warm")
        self.assertEqual(len(warm), 1, w.log_text())
        self.assertIn(warm[0]["stopped"], ("done", "budget"))     # "budget" on a machine so loaded that 40 s do not suffice: the worker still serves
        self.assertGreaterEqual(warm[0]["runs"], 1)
        if warm[0]["stopped"] == "done":
            self.assertGreaterEqual(warm[0]["runs"], 9)           # 4 reports, 3 workbench states, melee and ranged with the leveling option (not the caster)
        self.assertGreater(warm[0]["rss_mb_after"], warm[0]["rss_mb_before"])
        self.assertLess(warm[0]["rss_mb_after"], 400)             # under the default recycle threshold: a warmed worker is not recycled at once
        self.assertEqual(events(w, "worker_start")[0]["worker"], "1")

    def test_a_short_budget_stops_the_warm_up_and_the_worker_still_serves(self):
        w = WorkerProc(self.root, "--warmup-s", "1")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        res = w.result(w.submit("report", fixture_bytes("synthetic-melee.DDOBuild")), 120)
        self.assertTrue(res["ok"], res)
        end = time.monotonic() + 60                                                 # the job may be served between two warm-up runs
        while not events(w, "worker_warm") and time.monotonic() < end:
            time.sleep(0.1)
        warm = events(w, "worker_warm")
        self.assertEqual(warm[0]["stopped"], "budget", warm)
        self.assertGreaterEqual(warm[0]["skipped"], 1)
        self.assertIsNone(w.proc.poll())

    def test_no_warm_up_with_zero(self):
        w = WorkerProc(self.root, "--warmup-s", "0")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        self.assertTrue(w.run("report", fixture_bytes("synthetic-melee.DDOBuild"))["ok"])
        self.assertEqual(events(w, "worker_warm"), [])


class CostBound(unittest.TestCase):
    def test_a_slow_file_ends_as_job_timeout_and_the_worker_serves_the_next_job(self):
        """The caster sample with leveling takes 10 to 30 s: with a 3 s alarm it ends as job_timeout in a few seconds, the process lives,
        and the job that was waiting behind it is answered normally."""
        w = WorkerProc(release_tree(), "--job-timeout", "3", "--watchdog", "60")
        self.addCleanup(w.close)
        self.assertTrue(w.wait_ready(), w.log_text())
        slow = w.submit("report", SORCERER, {"leveling": "on"})
        nxt = w.submit("report", fixture_bytes("synthetic-melee.DDOBuild"))
        t0 = time.monotonic()
        res = w.result(slow, timeout=60)
        self.assertEqual((res["ok"], res["error"]["code"]), (False, "job_timeout"), res)
        self.assertLess(res["wall_ms"], 8000)
        res2 = w.result(nxt, timeout=60)
        self.assertTrue(res2["ok"], res2)
        self.assertIsNone(w.proc.poll())
        self.assertLess(time.monotonic() - t0, 30)


if __name__ == "__main__":
    unittest.main()
