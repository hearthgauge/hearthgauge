"""Pass and Turnstile (03-api.md D13): HMAC pass valid/expired/tampered/other network/degraded, siteverify client against a local stub, HTTP flow."""
import http.server
import json
import threading
import unittest

from gateway.passes import FakeVerifier, OffVerifier, PassSigner, TurnstileVerifier, Verdict
from tests.api.helpers import FakeWorker, Gateway, fixture_bytes

T0 = 1_800_000_000
OCT = {"Content-Type": "application/octet-stream"}


class Signer(unittest.TestCase):
    def setUp(self):
        self.s = PassSigner(b"k" * 32)

    def test_valid_pass(self):
        value, exp = self.s.issue("1.2.3.4", False, now=T0)
        self.assertEqual(exp, T0 + 600)
        p = self.s.verify(value, "1.2.3.4", now=T0 + 599)
        self.assertEqual((p.degraded, p.expires), (False, exp))

    def test_expired(self):
        value, exp = self.s.issue("1.2.3.4", False, now=T0)
        self.assertIsNone(self.s.verify(value, "1.2.3.4", now=exp))

    def test_degraded_flag_is_signed(self):
        value, _e = self.s.issue("1.2.3.4", True, now=T0)
        self.assertTrue(self.s.verify(value, "1.2.3.4", now=T0).degraded)

    def test_tampered_payload_or_signature(self):
        value, _e = self.s.issue("1.2.3.4", True, now=T0)
        payload, sig = value.split(".")
        forged = PassSigner(b"x" * 32).issue("1.2.3.4", False, now=T0)[0]
        for bad in (payload[:-2] + "AA." + sig, payload + "." + sig[:-2] + "AA", forged, payload, sig + "." + payload, "", "a.b", "." , "x" * 600):
            self.assertIsNone(self.s.verify(bad, "1.2.3.4", now=T0), bad[:20])
        self.assertIsNone(self.s.verify(None, "1.2.3.4", now=T0))

    def test_degraded_cannot_be_flipped_to_full(self):
        import base64
        value, _e = self.s.issue("1.2.3.4", True, now=T0)
        payload, sig = value.split(".")
        raw = base64.urlsafe_b64decode(payload + "==").replace(b'"d":1', b'"d":0')
        flipped = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        self.assertIsNone(self.s.verify(flipped + "." + sig, "1.2.3.4", now=T0))

    def test_other_network_tag_is_refused_same_ipv6_64_accepted(self):
        value, _e = self.s.issue("2001:db8:1:2::1", False, now=T0)
        self.assertIsNone(self.s.verify(value, "1.2.3.4", now=T0))
        self.assertIsNone(self.s.verify(value, None, now=T0))
        self.assertIsNotNone(self.s.verify(value, "2001:db8:1:2:ffff::9", now=T0))

    def test_pass_holds_no_ip(self):
        import base64
        value, _e = self.s.issue("203.0.113.77", False, now=T0)
        self.assertNotIn(b"203.0.113.77", base64.urlsafe_b64decode(value.split(".")[0] + "=="))

    def test_empty_key_refused(self):
        with self.assertRaises(ValueError):
            PassSigner(b"")


class Stub(http.server.BaseHTTPRequestHandler):
    mode = "ok"
    seen = []

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        Stub.seen.append(self.rfile.read(n).decode())
        if Stub.mode == "hang":
            threading.Event().wait(3)
            return
        code, body = {"ok": (200, {"success": True}), "fail": (200, {"success": False, "error-codes": ["invalid-input-response"]}),
                      "internal": (200, {"success": False, "error-codes": ["internal-error"]}), "500": (500, {}),
                      "garbage": (200, ["x"]), "400": (400, {"success": False})}[Stub.mode]
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class Siteverify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/siteverify"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def verdict(self, mode, timeout=2.0):
        Stub.mode = mode
        return TurnstileVerifier("SECRET", self.url, timeout_s=timeout).verify("tok")

    def test_success_and_failure(self):
        self.assertEqual(self.verdict("ok"), Verdict.OK)
        self.assertEqual(self.verdict("fail"), Verdict.FAIL)
        self.assertEqual(self.verdict("400"), Verdict.FAIL)

    def test_cloudflare_trouble_is_error_not_fail(self):
        for mode in ("internal", "500", "garbage"):
            self.assertEqual(self.verdict(mode), Verdict.ERROR, mode)

    def test_timeout_is_error(self):
        self.assertEqual(self.verdict("hang", timeout=0.3), Verdict.ERROR)

    def test_unreachable_is_error(self):
        self.assertEqual(TurnstileVerifier("s", "http://127.0.0.1:9/x", timeout_s=0.5).verify("t"), Verdict.ERROR)

    def test_request_carries_secret_and_token_only(self):
        self.verdict("ok")
        self.assertIn("secret=SECRET", Stub.seen[-1])
        self.assertIn("response=tok", Stub.seen[-1])
        self.assertNotIn("remoteip", Stub.seen[-1])


class Http(unittest.TestCase):
    def gw(self, **kw):
        g = Gateway(auto_pass=False, **kw)
        self.addCleanup(g.close)
        g.worker = FakeWorker(g.app.spool)
        g.worker.start()
        return g

    def post_pass(self, g, token="ok", ip="198.51.100.7"):
        return g.json("POST", "/v1/pass", json.dumps({"token": token}).encode(), {"Content-Type": "application/json", "CF-Connecting-IP": ip})

    def test_pass_then_report(self):
        g = self.gw(verifier=FakeVerifier())
        status, _h, body = self.post_pass(g)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["degraded"])
        self.assertGreater(body["expires"], 0)
        st, _h, rep = g.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Pass": body["pass"], "CF-Connecting-IP": "198.51.100.7"}))
        self.assertEqual(st, 200, rep)

    def test_report_without_or_with_bad_pass_is_401(self):
        g = self.gw(verifier=FakeVerifier())
        for hdr in ({}, {"X-Pass": "garbage"}, {"X-Pass": g.pass_for("1.1.1.1")}):          # last: pass bound to another network
            st, _h, b = g.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **hdr, **{"CF-Connecting-IP": "9.9.9.9"}))
            self.assertEqual((st, b["error"]["code"]), (401, "pass_required"), hdr)

    def test_expired_pass_is_401(self):
        g = self.gw(verifier=FakeVerifier())
        old = g.pass_for("9.9.9.9", now=1_000_000)
        st, _h, b = g.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Pass": old, "CF-Connecting-IP": "9.9.9.9"}))
        self.assertEqual((st, b["error"]["code"]), (401, "pass_required"))

    def test_failed_check_is_refused_and_counted_nowhere_as_issued(self):
        g = self.gw(verifier=FakeVerifier())
        st, _h, b = self.post_pass(g, "fail")
        self.assertEqual((st, b["error"]["code"]), (401, "pass_required"))
        self.assertEqual(g.app.store.counter("pass_issued"), 0)

    def test_siteverify_unreachable_gives_a_degraded_pass_with_a_smaller_quota(self):
        g = self.gw(verifier=FakeVerifier(Verdict.ERROR), limits={"report_per_hour_degraded": 2})
        st, _h, p = self.post_pass(g)
        self.assertEqual((st, p["degraded"]), (200, True))
        self.assertEqual(g.app.store.counter("pass_degraded"), 1)
        h = dict(OCT, **{"X-Pass": p["pass"], "CF-Connecting-IP": "198.51.100.7"})
        codes = [g.json("POST", "/v1/report", fixture_bytes() + b"<!--%d-->" % i, h)[0] for i in range(3)]
        self.assertEqual(codes, [200, 200, 429])

    def test_token_validation(self):
        g = self.gw(verifier=FakeVerifier())
        for body in (b"{}", b'{"token":""}', b'{"token":5}', b'{"token":"%s"}' % (b"a" * 2049), b'{"token":"x","extra":1}', b"[]", b"nope"):
            st, _h, b = g.json("POST", "/v1/pass", body, {"Content-Type": "application/json"})
            self.assertEqual((st, b["error"]["code"]), (400, "bad_request"), body[:30])

    def test_pass_issuance_is_rate_limited_per_network(self):
        g = self.gw(verifier=FakeVerifier(), limits={"pass_per_hour": 2})
        codes = [self.post_pass(g)[0] for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        self.assertEqual(self.post_pass(g, ip="198.51.100.8")[0], 200)
        st, h, b = self.post_pass(g)
        self.assertEqual(st, 429)
        self.assertGreaterEqual(int(h["Retry-After"]), 1)

    def test_turnstile_off_passes_any_token_in_staging(self):
        g = self.gw(access_mode="staging", staging_token="tok", turnstile="off")
        st, _h, b = g.json("POST", "/v1/pass", b'{"token":"whatever"}', {"Content-Type": "application/json", "X-Staging-Token": "tok"})
        self.assertEqual((st, b["degraded"]), (200, False))

    def test_public_mode_refuses_turnstile_off(self):
        from gateway.config import Config, ConfigError
        with self.assertRaises(ConfigError):
            Config(access_mode="public", turnstile="off", allowed_origins=("https://pages.example",)).validate()

    def test_staging_without_token_is_404_on_every_route(self):
        g = self.gw(access_mode="staging", staging_token="tok", verifier=FakeVerifier())
        for method, path in (("POST", "/v1/pass"), ("POST", "/v1/report"), ("POST", "/v1/share"), ("POST", "/v1/compare"),
                             ("GET", "/v1/results/abcdefghijkl"), ("DELETE", "/v1/results/abcdefghijkl"), ("GET", "/v1/meta"), ("GET", "/healthz")):
            st, _h, b = g.json(method, path, b"{}" if method == "POST" else None, {"Content-Type": "application/json"} if method == "POST" else {})
            self.assertEqual((st, b["error"]["code"]), (404, "not_found"), path)

    def test_off_verifier_class(self):
        self.assertEqual(OffVerifier().verify("x"), Verdict.OK)

    def test_runtime_secret_check(self):
        from gateway.config import Config, ConfigError, check_runtime_secrets
        with self.assertRaises(ConfigError) as cm:
            check_runtime_secrets(Config(pass_key=None))
        self.assertIn("Fix:", str(cm.exception))
        with self.assertRaises(ConfigError):
            check_runtime_secrets(Config(pass_key="k", turnstile="on"))
        check_runtime_secrets(Config(pass_key="k", turnstile="off"))
        check_runtime_secrets(Config(pass_key="k", turnstile_secret="s"))


if __name__ == "__main__":
    unittest.main()
