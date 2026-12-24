"""API contract and end to end (03-api.md 5.1, 5.5, 5.12, API-10): every public route answers in the documented shape with the documented headers,
every error is the same envelope, and the whole visitor flow runs against a REAL worker (pass, report cold then cached, share, read, compare,
delete). Hostile input is in test_hostile.py, privacy in test_privacy.py, flags in test_flags.py."""
import datetime
import json
import re
import unittest

from gateway import errors
from tests.api.helpers import EXPECT_TODAY, FIXTURE_NAMES, FakeWorker, Gateway, WorkerProc, canonical, expected_outputs, fixture_bytes, release_tree
from tests.api.test_shares import fake_report

OCT = {"Content-Type": "application/octet-stream"}
JSON = {"Content-Type": "application/json"}
RID = re.compile(r"^r_[0-9a-f]{16}$")
HEADERS = ("X-Request-Id", "X-Content-Type-Options", "Referrer-Policy", "Cache-Control", "X-Release-Id", "X-Engine-Version", "X-Data-Version", "X-Schema-Version")


def check_envelope(tc, status, headers, body, code=None):
    tc.assertEqual(set(body), {"error"})
    e = body["error"]
    tc.assertTrue({"code", "message", "fix", "request_id"} <= set(e) and set(e) <= {"code", "message", "fix", "request_id", "reason"}, e)
    tc.assertIn(e["code"], errors.TABLE)
    tc.assertEqual(status, errors.status_for(e["code"], "content_type" if status == 415 else None))
    tc.assertRegex(e["request_id"], RID)
    tc.assertEqual(headers["X-Request-Id"], e["request_id"])
    tc.assertNotIn("Fix:", e["message"])
    tc.assertNotIn("{n}", e["message"] + e["fix"])
    tc.assertTrue(isinstance(e["message"], str) and e["message"] and isinstance(e["fix"], str) and e["fix"], e)
    tc.assertTrue(headers["Content-Type"].startswith("application/json"))
    if code:
        tc.assertEqual(e["code"], code)


class Shapes(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway()
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool, report_factory=fake_report)
        self.gw.worker.start()

    def test_every_response_carries_the_common_headers(self):
        calls = [("GET", "/v1/meta", None, {}), ("GET", "/healthz", None, {}), ("POST", "/v1/hit", b"", JSON), ("GET", "/v1/nothing", None, {}),
                 ("POST", "/v1/report", fixture_bytes(), OCT), ("POST", "/v1/report", b"", OCT), ("GET", "/v1/results/abcdefghijkl", None, {}),
                 ("OPTIONS", "/v1/report", None, {"Origin": "https://pages.example"})]
        for method, path, body, headers in calls:
            s, h, _d = self.gw.request(method, path, body, headers)
            for k in HEADERS:
                self.assertIn(k, h, (method, path, k))
            self.assertEqual(h["X-Content-Type-Options"], "nosniff")
            self.assertEqual(h["Referrer-Policy"], "no-referrer")

    def test_every_error_code_the_gateway_can_produce_over_http_is_the_envelope(self):
        seen = {}
        cases = [("GET", "/v1/nothing", None, {}), ("POST", "/v1/meta", b"", {}), ("POST", "/v1/report", b"", OCT), ("POST", "/v1/report", fixture_bytes(), {}),
                 ("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Options": "x"})), ("POST", "/v1/share", b"{}", JSON),
                 ("GET", "/v1/results/abcdefghijkl", None, {}), ("DELETE", "/v1/results/abcdefghijkl", None, {"X-Delete-Token": "t"}),
                 ("POST", "/v1/compare", b'{"a":"abcdefgh","b":"abcdefgh"}', JSON), ("GET", "/v1/jobs/j_aaaaaaaaaaaaaaaaaaaaaaaaaa", None, {}),
                 ("POST", "/v1/pass", b'{"token":""}', JSON)]
        for method, path, body, headers in cases:
            s, h, b = self.gw.json(method, path, body, headers)
            check_envelope(self, s, h, b)
            seen[b["error"]["code"]] = s
        self.assertTrue({"not_found", "method_not_allowed", "input_rejected", "bad_request"} <= set(seen), seen)
        s, h, _b = self.gw.json("POST", "/v1/meta", b"", {})
        self.assertIn("GET", h["Allow"])

    def test_retry_after_only_where_the_table_says(self):
        gw = Gateway(limits={"report_per_hour": 1})
        self.addCleanup(gw.close)
        gw.worker = FakeWorker(gw.app.spool)
        gw.worker.start()
        gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        s, h, b = gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        check_envelope(self, s, h, b, "rate_limited")
        self.assertGreaterEqual(int(h["Retry-After"]), 1)
        self.assertIn(h["Retry-After"], b["error"]["fix"])
        s, h, _b = self.gw.json("GET", "/v1/nothing")
        self.assertNotIn("Retry-After", h)

    def test_meta_fields_and_types(self):
        s, h, m = self.gw.json("GET", "/v1/meta")
        self.assertEqual((s, h["Cache-Control"]), (200, "public, max-age=60"))
        for k, t in (("release_id", str), ("engine_version", str), ("schema", dict), ("scenarios", list), ("engines", list), ("roles", list), ("limits", dict),
                     ("mode", str), ("freshness", (dict, type(None)))):
            self.assertIsInstance(m[k], t, k)
        self.assertEqual(set(m["limits"]), {"max_body_bytes", "pass_ttl_s", "leveling_per_hour", "leveling_per_day"})
        self.assertEqual(m["schema"]["report"], "1.3")
        self.assertEqual(m["mode"], "normal")
        self.assertNotIn("staging_token", json.dumps(m))

    def test_healthz_fields_and_mode_agree_with_meta(self):
        s, _h, hz = self.gw.json("GET", "/healthz")
        self.assertEqual(s, 200)
        self.assertEqual(set(hz), {"ok", "release_id", "queue_depth", "workers_alive", "last_job_age_s", "db_ok", "mode"})
        self.assertEqual(hz["mode"], self.gw.json("GET", "/v1/meta")[2]["mode"])

    def test_report_body_shape_and_cache_header_split(self):
        s, h, b = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual((s, set(b), h["Cache-Control"]), (200, {"id", "report", "versions"}, "no-store"))
        sh = self.gw.json("POST", "/v1/share", json.dumps({"id": b["id"]}).encode(), JSON)[2]
        self.assertEqual(set(sh), {"share_id", "url_path", "delete_token", "expires_policy"})
        self.assertEqual(sh["url_path"], "/r/" + sh["share_id"])
        s, h, g = self.gw.json("GET", "/v1/results/" + sh["share_id"])
        self.assertEqual((s, set(g), h["Cache-Control"]), (200, {"share_id", "report", "versions", "created"}, "public, max-age=300"))

    def test_cors_is_exact_origin_only(self):
        _s, h, _b = self.gw.request("GET", "/v1/meta", None, {"Origin": "https://pages.example"})
        self.assertEqual(h["Access-Control-Allow-Origin"], "https://pages.example")
        for origin in ("https://evil.example", "https://pages.example.evil.example", "null", "*"):
            _s, h, _b = self.gw.request("GET", "/v1/meta", None, {"Origin": origin})
            self.assertNotIn("Access-Control-Allow-Origin", h, origin)

    def test_the_documented_error_table_file_matches(self):
        data = json.loads((__import__("pathlib").Path(errors.__file__).with_name("api-errors.json")).read_text())
        self.assertEqual(set(data["codes"]), set(errors.TABLE))


class EndToEnd(unittest.TestCase):
    """Real worker, real engine: the whole flow once."""

    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()
        cls.exp = expected_outputs()
        cls.gw = Gateway(release_dir=cls.root, limits={"report_per_hour": 1000, "compare_per_hour": 1000, "share_per_hour": 1000})
        cls.gw.app.today = lambda: datetime.date.fromisoformat(EXPECT_TODAY)
        cls.w = WorkerProc(cls.root, spool=cls.gw.app.spool)
        if not cls.w.wait_ready():
            raise RuntimeError(cls.w.log_text())

    @classmethod
    def tearDownClass(cls):
        cls.w.close()
        cls.gw.close()

    def test_flow_report_cached_share_read_compare_delete(self):
        gw = self.gw
        name = FIXTURE_NAMES[1]
        s, _h, cold = gw.json("POST", "/v1/report", fixture_bytes(name), OCT)
        self.assertEqual(s, 200, cold)
        self.assertEqual(canonical(cold["report"]), canonical(self.exp["reports_today"][name]))
        s, _h, warm = gw.json("POST", "/v1/report", fixture_bytes(name), OCT)
        self.assertEqual((s, warm["report"] == cold["report"], warm["id"] != cold["id"], gw.app.store.counter("report_cache_hit")), (200, True, True, 1))
        s, _h, sh = gw.json("POST", "/v1/share", json.dumps({"id": cold["id"]}).encode(), JSON)
        self.assertEqual(s, 200, sh)
        s, h, got = gw.json("GET", "/v1/results/" + sh["share_id"])
        self.assertEqual(s, 200)
        self.assertEqual(got["versions"]["release_id"], "test-release-1")
        self.assertNotIn("rating_matrix", got["report"])                       # the served share goes through the allow-list
        other = gw.json("POST", "/v1/report", fixture_bytes(FIXTURE_NAMES[1]), dict(OCT, **{"X-Options": '{"role":"melee"}'}))[2]
        s, _h, cmp_ = gw.json("POST", "/v1/compare", json.dumps({"a": sh["share_id"], "b": other["id"]}).encode(), JSON)
        self.assertEqual(s, 200, cmp_)
        self.assertEqual(cmp_["comparison"]["kind"], "comparison")
        s, _h, _d = gw.request("DELETE", "/v1/results/" + sh["share_id"], None, {"X-Delete-Token": sh["delete_token"]})
        self.assertEqual(s, 204)
        self.assertEqual(gw.json("GET", "/v1/results/" + sh["share_id"])[0], 404)
        self.assertIsNone(self.w.proc.poll())
        self.assertEqual(gw.spool_files(), [])


if __name__ == "__main__":
    unittest.main()
