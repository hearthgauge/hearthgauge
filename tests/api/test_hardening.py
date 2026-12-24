"""Public mode hardening (release batch 5): slow small bodies, per-caller concurrency, report body slots and the refused-upload budget, bounded memory of
``check_bytes``, the Turnstile hostname check and the degraded-pass counter, and the public-mode configuration rules."""
import http.server
import json
import socket
import sys
import threading
import time
import tracemalloc
import unittest

from gateway.config import Config, ConfigError
from gateway.limits import Slots
from gateway.passes import FakeVerifier, TurnstileVerifier, Verdict, is_test_secret, origin_hosts
from service.errors import ServiceError
from service.importer import MAX_BYTES, check_bytes
from tests.api.helpers import FakeWorker, Gateway, REPO, fixture_bytes

sys.path.insert(0, str(REPO / "infra" / "monitor"))
import check_uptime as cu  # noqa: E402


def head(method, path, ip=None, length=None, extra=""):
    h = f"{method} {path} HTTP/1.1\r\nHost: x\r\n"
    if ip:
        h += f"CF-Connecting-IP: {ip}\r\n"
    if length is not None:
        h += f"Content-Length: {length}\r\n"
    return (h + extra + "\r\n").encode()


def read_status(sock, timeout=5.0):
    sock.settimeout(timeout)
    data = b""
    while True:                                   # the gateway closes after a refusal: read to the end
        c = sock.recv(65536)
        if not c:
            break
        data += c
    return int(data.split(b" ", 2)[1]) if data else None, data


class SlotsUnit(unittest.TestCase):
    def test_total_and_per_key(self):
        s = Slots(2, 1)
        a = s.take("k")
        self.assertEqual(s.take("k"), "key")
        b = s.take("j")
        self.assertEqual(s.take("m"), "total")
        a.release()
        a.release()                                   # twice is the same as once
        self.assertEqual(s.held(), 1)
        c = s.take("k")
        self.assertNotIsInstance(c, str)
        b.release()
        c.release()
        self.assertEqual((s.held(), s._by_key), (0, {}))

    def test_zero_is_no_cap(self):
        s = Slots(0, 0)
        held = [s.take("k") for _ in range(50)]
        self.assertTrue(all(not isinstance(h, str) for h in held))


class Http(unittest.TestCase):
    def gw(self, **limits):
        g = Gateway(limits=limits, auto_pass=False)
        self.addCleanup(g.close)
        g.worker = FakeWorker(g.app.spool)
        g.worker.start()
        return g

    def test_slow_small_body_is_cut_at_the_short_deadline(self):
        g = self.gw(small_body_s=1)
        s = socket.create_connection(("127.0.0.1", g.port))
        self.addCleanup(s.close)
        s.sendall(head("POST", "/v1/hit", "198.51.100.1", 20, "Content-Type: application/json\r\n") + b"{")
        t0 = time.monotonic()
        status, data = read_status(s)
        self.assertEqual(status, 400, data)
        self.assertLess(time.monotonic() - t0, 3.5)

    def test_normal_small_post_still_works(self):
        g = self.gw()
        st, _h, _b = g.request("POST", "/v1/hit", b"{}", {"CF-Connecting-IP": "198.51.100.1", "Content-Type": "application/json"})
        self.assertEqual(st, 204)

    def test_concurrent_cap_per_caller(self):
        g = self.gw(concurrent_per_caller=2, small_body_s=5)
        held = []
        for _ in range(2):                            # two requests wait for a body that never comes
            s = socket.create_connection(("127.0.0.1", g.port))
            s.sendall(head("POST", "/v1/hit", "198.51.100.1", 5))
            held.append(s)
            self.addCleanup(s.close)
        time.sleep(0.4)
        self.assertEqual(g.app.callers.held(), 2)
        st, h, body = g.json("GET", "/v1/meta", headers={"CF-Connecting-IP": "198.51.100.1"})
        self.assertEqual(st, 429, body)
        self.assertEqual(body["error"]["code"], "rate_limited")
        self.assertIn("Retry-After", h)
        self.assertEqual(g.json("GET", "/v1/meta", headers={"CF-Connecting-IP": "198.51.100.2"})[0], 200)      # another caller
        self.assertEqual(g.json("GET", "/v1/meta")[0], 200)                                                    # no header: not counted
        self.assertEqual(g.json("GET", "/healthz")[0], 200)
        for s in held:
            s.close()
        deadline = time.monotonic() + 5
        while g.app.callers.held() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(g.json("GET", "/v1/meta", headers={"CF-Connecting-IP": "198.51.100.1"})[0], 200)      # the slots came back

    def test_page_load_stays_under_the_default_cap(self):
        g = self.gw()
        out = []

        def get():
            out.append(g.json("GET", "/v1/meta", headers={"CF-Connecting-IP": "198.51.100.9"})[0])
        ts = [threading.Thread(target=get) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(out, [200] * 6)

    def open_upload(self, g, ip, length=5000):
        s = socket.create_connection(("127.0.0.1", g.port))
        self.addCleanup(s.close)
        s.sendall(head("POST", "/v1/report", ip, length, f"Content-Type: application/octet-stream\r\nX-Pass: {g.pass_for(ip)}\r\n"))
        return s

    def test_report_body_slots_per_caller_and_global(self):
        g = self.gw(report_bodies_total=3, report_bodies_per_caller=2)
        a1, a2 = self.open_upload(g, "198.51.100.1"), self.open_upload(g, "198.51.100.1")
        time.sleep(0.4)
        self.assertEqual(g.app.report_bodies.held(), 2)
        s3 = self.open_upload(g, "198.51.100.1")
        status, data = read_status(s3)
        self.assertEqual(status, 429, data)
        self.assertIn(b'"inflight"', data)
        b1 = self.open_upload(g, "198.51.100.2")          # another caller takes the third global slot
        time.sleep(0.4)
        s5 = self.open_upload(g, "198.51.100.3")
        status, data = read_status(s5)
        self.assertEqual(status, 503, data)
        self.assertIn(b'"busy"', data)
        for s in (a1, a2, b1):
            s.close()
        deadline = time.monotonic() + 5
        while g.app.report_bodies.held() and time.monotonic() < deadline:
            time.sleep(0.05)
        st, _h, body = g.json("POST", "/v1/report", fixture_bytes("synthetic-melee.DDOBuild"),
                              {"Content-Type": "application/octet-stream", "X-Pass": g.pass_for("198.51.100.3"), "CF-Connecting-IP": "198.51.100.3"})
        self.assertEqual(st, 200, body)
        self.assertEqual(g.app.report_bodies.held(), 0)

    def test_refused_uploads_are_budgeted(self):
        g = self.gw(refused_uploads_per_hour=3)
        def up(ip, payload):
            return g.json("POST", "/v1/report", payload, {"Content-Type": "application/octet-stream", "X-Pass": g.pass_for(ip), "CF-Connecting-IP": ip})
        for _ in range(3):
            st, _h, body = up("198.51.100.1", b"not a build file")
            self.assertEqual((st, body["error"]["code"]), (422, "input_rejected"))
        st, h, body = up("198.51.100.1", fixture_bytes("synthetic-melee.DDOBuild"))
        self.assertEqual((st, body["error"]["code"]), (429, "rate_limited"))
        self.assertIn("Retry-After", h)
        self.assertEqual(up("198.51.100.2", fixture_bytes("synthetic-melee.DDOBuild"))[0], 200)       # another caller is not affected
        self.assertEqual(g.app.report_bodies.held(), 0)

    def test_a_few_wrong_files_do_not_block_a_player_with_the_default_budget(self):
        g = self.gw()
        for _ in range(5):
            self.assertEqual(g.json("POST", "/v1/report", b"x", {"Content-Type": "application/octet-stream", "X-Pass": g.pass_for("198.51.100.1"),
                                                                  "CF-Connecting-IP": "198.51.100.1"})[0], 422)
        st = g.json("POST", "/v1/report", fixture_bytes("synthetic-melee.DDOBuild"),
                    {"Content-Type": "application/octet-stream", "X-Pass": g.pass_for("198.51.100.1"), "CF-Connecting-IP": "198.51.100.1"})[0]
        self.assertEqual(st, 200)

    def test_degraded_passes_are_counted_in_the_metrics(self):
        from gateway.flags import build_metrics
        g = Gateway(verifier=FakeVerifier(Verdict.ERROR), auto_pass=False)
        self.addCleanup(g.close)
        for _ in range(2):
            self.assertEqual(g.json("POST", "/v1/pass", json.dumps({"token": "t"}).encode(), {"Content-Type": "application/json", "CF-Connecting-IP": "198.51.100.1"})[0], 200)
        m = build_metrics(g.app)
        self.assertEqual(m["requests_15m"]["pass_degraded"], 2)
        self.assertEqual(m["requests_1h"]["pass_issued"], 0)


class ImporterChecks(unittest.TestCase):
    def refused(self, raw):
        with self.assertRaises(ServiceError) as cm:
            check_bytes(raw)
        return cm.exception

    def test_dtd_and_entity_in_any_case(self):
        for tag in ("<!DOCTYPE a>", "<!doctype a>", "<!DocType a>", "<!ENTITY x 'y'>", "<!eNtItY x 'y'>", "<!ELEMENT a>", "<!ATTLIST a b CDATA #IMPLIED>", '<?XML-STYLESHEET href="x"?>'):
            self.refused(f"<?xml version='1.0'?>{tag}<a/>".encode())
            self.refused(b"\xef\xbb\xbf" + f"<a/>{tag}".encode())

    def test_utf16_in_every_form(self):
        text = "<?xml version='1.0'?><!DOCTYPE a><a/>"
        for enc in ("utf-16", "utf-16-le", "utf-16-be"):
            self.refused(text.encode(enc))
        self.refused(b"\xff\xfe" + text.encode("utf-16-le"))
        self.refused(b"\xfe\xff" + text.encode("utf-16-be"))

    def test_other_checks_unchanged(self):
        self.refused(b"")
        self.refused(b"<a>\x00</a>")
        self.refused(b"<a>\xc3</a>")                                              # invalid UTF-8
        self.refused(b"<a>" + b"x" * MAX_BYTES + b"</a>")                         # over the cap
        self.refused(b"<?xml version='1.0' encoding='ISO-8859-1'?><a/>")
        self.assertEqual(check_bytes(b"<a>\xc3\xa9</a>"), b"<a>\xc3\xa9</a>")

    def test_a_doctype_after_a_multibyte_chunk_boundary_is_found(self):
        body = "é".encode() * (70000) + b"<!DocType a>"
        self.refused(b"<a>" + body)

    def test_memory_stays_bounded_on_a_4_mb_upload(self):
        raw = b"<?xml version='1.0'?><a>" + b"a" * (MAX_BYTES - 40) + b"</a>"
        tracemalloc.start()
        try:
            base = tracemalloc.get_traced_memory()[0]
            tracemalloc.reset_peak()
            check_bytes(raw)
            peak = tracemalloc.get_traced_memory()[1] - base
        finally:
            tracemalloc.stop()
        self.assertLess(peak, MAX_BYTES // 8, f"check_bytes allocated {peak} bytes on a {len(raw)}-byte payload")     # was about 3x the payload

    def test_check_upload_memory_bounded_too(self):
        from gateway import validation as val
        raw = b"<?xml version='1.0'?><a>" + b"a" * (MAX_BYTES - 40) + b"</a>"
        tracemalloc.start()
        try:
            base = tracemalloc.get_traced_memory()[0]
            tracemalloc.reset_peak()
            val.check_upload(raw)
            peak = tracemalloc.get_traced_memory()[1] - base
        finally:
            tracemalloc.stop()
        self.assertLess(peak, MAX_BYTES // 8)


class Stub(http.server.BaseHTTPRequestHandler):
    answer = {}

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps(Stub.answer).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class TurnstileHostname(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/siteverify"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def verdict(self, answer, secret="SECRET", hosts=("pages.example",)):
        Stub.answer = answer
        return TurnstileVerifier(secret, self.url, timeout_s=2.0, allowed_hosts=hosts).verify("tok")

    def test_matching_host_passes_case_insensitive(self):
        self.assertEqual(self.verdict({"success": True, "hostname": "Pages.Example"}), Verdict.OK)

    def test_other_host_or_missing_host_fails(self):
        self.assertEqual(self.verdict({"success": True, "hostname": "evil.example"}), Verdict.FAIL)
        self.assertEqual(self.verdict({"success": True, "hostname": "pages.example.evil.test"}), Verdict.FAIL)
        self.assertEqual(self.verdict({"success": True}), Verdict.FAIL)
        self.assertEqual(self.verdict({"success": True, "hostname": 5}), Verdict.FAIL)

    def test_test_secret_without_hostname_is_deliberately_accepted(self):
        secret = "1x0000000000000000000000000000000AA"
        self.assertTrue(is_test_secret(secret))
        self.assertTrue(is_test_secret("2x0000000000000000000000000000000AA"))
        self.assertFalse(is_test_secret("SECRET"))
        self.assertFalse(is_test_secret("1x1234567890123456789012345678901AA"))
        self.assertEqual(self.verdict({"success": True}, secret=secret), Verdict.OK)
        self.assertEqual(self.verdict({"success": True, "hostname": "example.com"}, secret=secret), Verdict.OK)

    def test_no_allowed_hosts_means_no_check(self):
        self.assertEqual(self.verdict({"success": True}, hosts=()), Verdict.OK)

    def test_failure_stays_failure(self):
        self.assertEqual(self.verdict({"success": False, "error-codes": ["invalid-input-response"]}), Verdict.FAIL)

    def test_origin_hosts(self):
        self.assertEqual(origin_hosts(("https://Pages.example:8443", "https://pages.example", "http://localhost:5173")), ("localhost", "pages.example"))

    def test_the_app_builds_its_verifier_with_the_origin_hosts(self):
        g = Gateway(origins=("https://pages.example",))
        self.addCleanup(g.close)
        self.assertEqual(g.app.verifier.allowed_hosts, ("pages.example",))


class PublicConfig(unittest.TestCase):
    def cfg(self, **kw):
        return Config(access_mode="public", **kw)

    def test_public_needs_an_https_origin(self):
        with self.assertRaises(ConfigError) as cm:
            self.cfg().validate()
        self.assertIn("Fix:", str(cm.exception))
        with self.assertRaises(ConfigError):
            self.cfg(allowed_origins=("http://localhost:5173",)).validate()
        self.cfg(allowed_origins=("https://pages.example",)).validate()
        self.cfg(allowed_origins=("http://localhost:5173", "https://pages.example")).validate()

    def test_public_needs_turnstile_on(self):
        with self.assertRaises(ConfigError) as cm:
            self.cfg(allowed_origins=("https://pages.example",), turnstile="off").validate()
        self.assertIn("Fix:", str(cm.exception))

    def test_staging_is_not_affected(self):
        Config(access_mode="staging", staging_token="t").validate()

    def test_from_env(self):
        with self.assertRaises(ConfigError):
            Config.from_env({"HEARTHGAUGE_ACCESS_MODE": "public"})
        Config.from_env({"HEARTHGAUGE_ACCESS_MODE": "public", "HEARTHGAUGE_ALLOWED_ORIGIN": "https://pages.example"})


class MonitorDegraded(unittest.TestCase):
    def test_check_degraded(self):
        class H(http.server.BaseHTTPRequestHandler):
            n = 0

            def do_GET(self):
                body = json.dumps({"requests_15m": {"pass_degraded": H.n}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        url = f"http://127.0.0.1:{srv.server_address[1]}/metrics.json"
        H.n = 2
        self.assertIsNone(cu.check_degraded(url, 2.0, 5))
        H.n = 5
        self.assertIn("5 passes", cu.check_degraded(url, 2.0, 5))
        self.assertIn("unreachable", cu.check_degraded("http://127.0.0.1:9/m", 0.5, 5))


if __name__ == "__main__":
    unittest.main()
