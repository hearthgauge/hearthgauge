"""tools/site_dev.py: the development server answers only on its own address and never forwards the headers a gateway trusts for the caller."""
import http.client
import http.server
import socket
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import site_dev  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Recorder(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        Recorder.seen.append({k.lower(): v for k, v in self.headers.items()})
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


class SiteDev(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
        cls.port = free_port()
        cls.srv = site_dev.Server(("127.0.0.1", cls.port), site_dev.make_handler(cls.gw.server_address[1], cls.port))
        for s in (cls.gw, cls.srv):
            threading.Thread(target=s.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.gw, cls.srv):
            s.shutdown()
            s.server_close()

    def get(self, path, host, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest("GET", path, skip_host=True)
        if host is not None:
            c.putheader("Host", host)
        for k, v in (headers or {}).items():
            c.putheader(k, v)
        c.endheaders()
        r = c.getresponse()
        try:
            return r.status, r.read()
        finally:
            c.close()

    def test_host_check(self):
        p = self.port
        for ok in (f"127.0.0.1:{p}", f"localhost:{p}", f"LocalHost:{p}"):
            self.assertTrue(site_dev.host_ok(ok, p), ok)
        for bad in (None, "", "127.0.0.1", "localhost", f"127.0.0.1:{p + 1}", f"evil.example:{p}", f"127.0.0.1.evil.example:{p}", f"localhost.evil.example:{p}",
                    f"[::1]:{p}", f"0.0.0.0:{p}", f"127.0.0.1:{p}@evil.example", f"user@127.0.0.1:{p}", f"127.0.0.1:{p}0"):
            self.assertFalse(site_dev.host_ok(bad, p), bad)

    def test_a_foreign_host_is_refused_for_pages_and_for_the_api(self):
        p = self.port
        for path in ("/", "/v1/meta", "/healthz", "/config/site.json"):
            status, _ = self.get(path, f"rebind.example:{p}")
            self.assertEqual(status, 421, path)
            self.assertEqual(self.get(path, None)[0], 421, path)
        n = len(Recorder.seen)
        self.get("/v1/meta", f"rebind.example:{p}")
        self.assertEqual(len(Recorder.seen), n)                       # nothing reached the gateway

    def test_the_caller_headers_are_not_forwarded_to_the_gateway(self):
        Recorder.seen.clear()
        status, body = self.get("/v1/meta", f"localhost:{self.port}", {
            "CF-Connecting-IP": "203.0.113.9", "X-Forwarded-For": "203.0.113.9", "X-Real-IP": "203.0.113.9", "True-Client-IP": "203.0.113.9",
            "Forwarded": "for=203.0.113.9", "X-Forwarded-Host": "evil.example", "X-Pass": "abc", "X-Options": "{}"})
        self.assertEqual((status, body), (200, b"ok"))
        seen = Recorder.seen[-1]
        for h in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "true-client-ip", "forwarded", "x-forwarded-host"):
            self.assertNotIn(h, seen)
        self.assertEqual((seen.get("x-pass"), seen.get("x-options")), ("abc", "{}"))          # the headers the API needs still go through

    def test_the_dev_staging_token_is_added_even_when_the_page_does_not_send_it(self):
        Recorder.seen.clear()
        self.get("/v1/meta", f"localhost:{self.port}", {"X-Staging-Token": "forged"})
        self.assertEqual(Recorder.seen[-1].get("x-staging-token"), site_dev.DEV_TOKEN)       # /improve reads /v1/meta without a token: the answers route stays open in dev

    def test_every_page_address_answers_at_once_as_on_the_live_site(self):
        host = f"localhost:{self.port}"
        for path in ("/", "/kb", "/improve", "/method", "/r/abc123", "/s/abc123", "/build/1a4666eb", "/build?id=1a4666eb"):
            self.assertEqual(self.get(path, host)[0], 200, path)
        self.assertEqual(self.get("/method.html", host)[0], 308)                             # Cloudflare Pages sends every .html address to its clean one
        self.assertEqual(site_dev.html_redirect("/kb.html"), "/kb")
        self.assertEqual(site_dev.html_redirect("/index.html"), "/")
        self.assertIsNone(site_dev.html_redirect("/kb"))


if __name__ == "__main__":
    unittest.main()
