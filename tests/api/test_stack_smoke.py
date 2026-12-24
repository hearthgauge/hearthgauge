"""Gateway core + a REAL worker process end to end on 127.0.0.1 (the fuller e2e, share/compare/pass, is API-10 after API-5..7)."""
import datetime
import json
import random
import time
import unittest

from tests.api.helpers import EXPECT_TODAY, FIXTURE_NAMES, Gateway, WorkerProc, canonical, expected_outputs, fixture_bytes, release_tree

OCT = {"Content-Type": "application/octet-stream"}


class Stack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()
        cls.exp = expected_outputs()
        cls.gw = Gateway(release_dir=cls.root)
        cls.gw.app.today = lambda: datetime.date.fromisoformat(EXPECT_TODAY)
        cls.w = WorkerProc(cls.root, spool=cls.gw.app.spool)
        if not cls.w.wait_ready():
            raise RuntimeError(cls.w.log_text())

    @classmethod
    def tearDownClass(cls):
        cls.w.close()
        cls.gw.close()

    def test_report_through_http_equals_service_report(self):
        for name in FIXTURE_NAMES:
            status, h, body = self.gw.json("POST", "/v1/report", fixture_bytes(name), OCT)
            self.assertEqual(status, 200, (name, body))
            self.assertEqual(canonical(body["report"]), canonical(self.exp["reports_today"][name]), name)
            self.assertEqual(body["versions"]["release_id"], "test-release-1")
            self.assertEqual(body["versions"]["engine_version"], self.exp["reports"][name]["engine_version"])
            self.assertEqual(h["X-Engine-Version"], self.exp["reports"][name]["engine_version"])

    def test_meta_carries_the_engine_enums(self):
        _s, _h, meta = self.gw.json("GET", "/v1/meta")
        self.assertEqual(meta["scenarios"], json.loads((self.root / "RELEASE.json").read_text())["scenarios"])
        self.assertIn("handwraps", meta["engines"])

    def test_healthz_through_the_real_worker(self):
        status, _h, hz = self.gw.json("GET", "/healthz")
        self.assertEqual((status, hz["ok"], hz["workers_alive"]), (200, True, 1))

    def test_engine_error_is_a_catalogued_4xx_with_the_importer_wording(self):
        status, _h, body = self.gw.json("POST", "/v1/report", b"<Build/>", OCT)
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["code"], "input_rejected")
        self.assertNotIn("Fix:", body["error"]["message"])

    def test_options_validated_by_the_gateway_reach_the_engine(self):
        status, _h, body = self.gw.json("POST", "/v1/report", fixture_bytes("synthetic-handwraps.DDOBuild"), dict(OCT, **{"X-Options": '{"scenario":"P_boss"}'}))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["report"]["request"]["scenario"], "P_boss")

    def test_leveling_option_reaches_the_engine_and_the_follow_up_has_the_block(self):
        """Real worker: a melee build gets a computed leveling block; the base answer says not_requested."""
        lev = dict(OCT, **{"X-Options": '{"leveling":"on"}'})
        self.gw.app.cfg.limits["wait_s"] = 120                              # a cold worker needs seconds for the first leveling
        self.addCleanup(self.gw.app.cfg.limits.update, wait_s=8)
        for name in ("synthetic-melee.DDOBuild", "synthetic-handwraps.DDOBuild"):      # not the caster: its first leveling in a cold worker takes 20 to 40 s (docs/api.md)
            s0, _h, base = self.gw.json("POST", "/v1/report", fixture_bytes(name), OCT)
            self.assertEqual((s0, base["report"]["leveling"]["status"]), (200, "not_requested"), name)
            s1, _h, raw = self.gw.request("POST", "/v1/report", fixture_bytes(name), lev, timeout=150)
            full = json.loads(raw)
            self.assertEqual(s1, 200, (name, full, self.w.log_text()[-600:]))
            lv = full["report"]["leveling"]
            self.assertEqual(lv["status"], "computed", name)
            self.assertTrue(lv["levels"] and lv["G"]["evidence"] == "D", name)
            rb = dict(full["report"])
            rb["leveling"] = base["report"]["leveling"]
            self.assertEqual(canonical(rb), canonical(base["report"]), name)   # nothing else differs from the fast answer

    def test_a_text_body_is_refused_at_the_gateway_even_when_it_is_a_build_txt(self):
        """The importer can read a build.txt; the public gateway does not let one through (it used to answer 200 with a scored report)."""
        from ddoengine import buildmodel, export
        from pathlib import Path
        sample = Path(__file__).resolve().parents[1] / "engine" / "fixtures" / "synthetic" / "synthetic-melee.DDOBuild"
        txt = export.to_buildtxt(buildmodel.load(str(sample))).encode()          # made here: the public copy ships no build.txt
        self.assertGreater(len(txt), 1000)
        before = self.gw.app.store.counter("report_total")
        for body in (txt, b"/etc/hostname", b"hello\n", b'{"a":1}', b"\xef\xbb\xbf  plain text"):
            status, _h, out = self.gw.json("POST", "/v1/report", body, OCT)
            self.assertEqual(status, 422, body[:20])
            self.assertEqual(out["error"]["code"], "input_rejected")
            self.assertEqual(out["error"]["message"], "This file is not a DDO Builder file.")
            self.assertNotIn("build.txt", json.dumps(out))
            self.assertNotIn("Error", out["error"]["message"])
        self.assertEqual(self.gw.app.store.counter("report_total"), before)         # refused before any job or cache lookup

    def test_seeded_mutants_never_crash_the_worker_or_5xx(self):
        base = bytearray(fixture_bytes("synthetic-melee.DDOBuild"))
        rng = random.Random(20261121)
        for i in range(12):
            m = bytearray(base)
            for _ in range(rng.choice((1, 5, 40))):
                m[rng.randrange(len(m))] = rng.randrange(256)
            if i % 3 == 0:
                m = m[: rng.randrange(100, len(m))]
            status, _h, body = self.gw.json("POST", "/v1/report", bytes(m), OCT)
            self.assertIn(status, (200, 400, 422), (i, status, body))
            self.assertIsNone(self.w.proc.poll(), "worker died on a mutant")
        status, _h, _b = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
