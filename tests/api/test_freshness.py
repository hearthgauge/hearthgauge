"""API-16: GET /v1/meta carries the freshness fields, and report jobs carry the gateway's UTC date so the report's state is filled."""
import datetime
import json
import unittest

from gateway import freshness_meta
from tests.api.helpers import REPO, FakeWorker, Gateway, WorkerProc, canonical, fixture_bytes, pinned_release_tree, release_tree, tmpdir, PINNED_DATA_VERSION

OCT = {"Content-Type": "application/octet-stream"}
D = datetime.date


class Stamp(unittest.TestCase):
    def test_states_for_the_real_ledger(self):
        root = str(pinned_release_tree())
        s = freshness_meta.stamp(root, D(2026, 11, 21))
        self.assertEqual(set(s), {"data_update", "refreshed_on", "latest_known_update", "state", "days"})
        self.assertEqual((s["data_update"], s["refreshed_on"]), ("82.0.1", "2026-11-18"))
        self.assertEqual(s["latest_known_update"], {"number": "82.1", "date": "2026-11-04"})
        self.assertEqual((s["state"], s["days"]), ("behind", 17))
        self.assertEqual(freshness_meta.stamp(root, D(2026, 11, 5))["state"], "fresh")           # 82.1 is 1 day old: not behind yet
        self.assertEqual(freshness_meta.stamp(root, D(2027, 1, 1))["state"], "behind")

    def test_missing_files_give_none_not_an_error(self):
        s = freshness_meta.stamp(str(tmpdir()), D(2026, 11, 21))
        self.assertEqual(s, {"data_update": None, "refreshed_on": None, "latest_known_update": None, "state": None, "days": None})

    def test_missing_ledger_keeps_the_data_fields(self):
        import shutil
        d = tmpdir() / "r"
        (d / "data").mkdir(parents=True)
        (d / "service").mkdir()
        (d / "data" / "DATA-VERSION.json").write_text(json.dumps(PINNED_DATA_VERSION), encoding="utf-8")
        shutil.copy2(REPO / "service" / "freshness.py", d / "service")
        s = freshness_meta.stamp(str(d), D(2026, 11, 21))
        self.assertEqual((s["data_update"], s["state"]), ("82.0.1", None))


class Meta(unittest.TestCase):
    def test_meta_has_freshness_for_the_gateway_date(self):
        gw = Gateway(release_dir=pinned_release_tree())
        try:
            gw.app.today = lambda: D(2026, 11, 21)
            s, _h, body = gw.json("GET", "/v1/meta")
            self.assertEqual(s, 200)
            self.assertEqual(body["freshness"], {"data_update": "82.0.1", "refreshed_on": "2026-11-18",
                                                 "latest_known_update": {"number": "82.1", "date": "2026-11-04"}, "state": "behind", "days": 17})
            gw.app.today = lambda: D(2026, 11, 5)
            self.assertEqual(gw.json("GET", "/v1/meta")[2]["freshness"]["state"], "fresh")
        finally:
            gw.close()


class JobsCarryToday(unittest.TestCase):
    def test_report_job_options_hold_the_utc_date_and_the_cache_splits_by_day(self):
        gw = Gateway()
        try:
            fw = FakeWorker(gw.app.spool)
            fw.start()
            gw.worker = fw
            seen = []
            fw.report_factory = lambda c: seen.append(c.header["options"]) or {"kind": "report", "schema_version": "1.3"}
            for day in (D(2026, 11, 21), D(2026, 11, 21), D(2026, 11, 22)):
                gw.app.today = lambda day=day: day
                self.assertEqual(gw.json("POST", "/v1/report", fixture_bytes(), OCT)[0], 200)
            self.assertEqual([o["today"] for o in seen], ["2026-11-21", "2026-11-22"])          # second call was a cache hit
        finally:
            gw.close()

    def test_default_today_is_a_utc_date(self):
        gw = Gateway()
        try:
            self.assertEqual(gw.app.today(), datetime.datetime.now(datetime.timezone.utc).date())
        finally:
            gw.close()


class WorkerToday(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = WorkerProc(pinned_release_tree(), "--max-jobs", "1000")
        if not cls.w.wait_ready():
            raise RuntimeError("worker did not start:\n" + cls.w.log_text())

    @classmethod
    def tearDownClass(cls):
        cls.w.close()

    def test_state_is_filled_and_deterministic_for_a_date(self):
        body = fixture_bytes()
        a = self.w.run("report", body, {"today": "2026-11-21"})
        b = self.w.run("report", body, {"today": "2026-11-21"})
        self.assertTrue(a["ok"], a)
        self.assertEqual((a["report"]["freshness"]["state"], a["report"]["freshness"]["days"]), ("behind", 17))
        self.assertEqual(canonical(a["report"]), canonical(b["report"]))
        none = self.w.run("report", body)
        self.assertIsNone(none["report"]["freshness"]["state"])

    def test_bad_today_is_rejected(self):
        res = self.w.run("report", fixture_bytes(), {"today": "yesterday"})
        self.assertEqual(res["error"]["code"], "bad_request")
