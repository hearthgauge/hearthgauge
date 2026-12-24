"""Privacy contract (03-api.md 5.13, API-10): no address, file name, user agent, token or build content reaches a log line, a counter, the admin
metrics or a persistent file other than the shared report itself. Two harnesses: an in-process gateway (logs captured) and the REAL entry
script as a subprocess (its stdout and stderr read in full), both with a fake worker."""
import http.client
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

from tests.api.helpers import REPO, FakeWorker, Gateway, fixture_bytes, make_release_json, tmpdir
from tests.api.test_shares import JSON, OCT, fake_report

IPS = ("198.51.100.23", "2001:db8:abcd:12::77", "203.0.113.200")
MARKERS = {
    "ip4": "198.51.100.23", "ip6": "2001:db8:abcd:12", "ip4b": "203.0.113.200",
    "ua": "PrivacyAgent/9.9-uaMarker", "referer": "https://referrer.invalid/refMarker", "cookie": "sessionCookieMarker",
    "filename": "my-secret-character-FILEMARKER.DDOBuild", "query": "queryMarker77", "build": "BuildNameMarkerQ", "token": "deleteTokenMarker",
    "options": "optionsMarkerValue", "auth": "authMarkerValue",
}


def session(gw, extra_headers=None):
    """Every kind of request a visitor or a scraper can make, each carrying markers in every place a marker can sit."""
    base = {"CF-Connecting-IP": IPS[0], "User-Agent": MARKERS["ua"], "Referer": MARKERS["referer"], "Cookie": "c=" + MARKERS["cookie"],
            "Authorization": "Bearer " + MARKERS["auth"], "X-Delete-Token": MARKERS["token"],
            "Content-Disposition": 'attachment; filename="%s"' % MARKERS["filename"], "X-File-Name": MARKERS["filename"]}
    base.update(extra_headers or {})
    q = "?filename=%s&name=%s" % (MARKERS["filename"], MARKERS["query"])
    build = fixture_bytes() + ("<!--NAME:%s-->" % MARKERS["build"]).encode()
    out = {}
    for ip in IPS:
        h = dict(base, **{"CF-Connecting-IP": ip})
        out["hit"] = gw.request("POST", "/v1/hit" + q, b"", dict(JSON, **h))
        out["meta"] = gw.request("GET", "/v1/meta" + q, None, h)
        out["healthz"] = gw.request("GET", "/healthz" + q, None, h)
        hp = dict(h, **{"X-Pass": gw.pass_for(ip)})
        s, _h, d = gw.request("POST", "/v1/report" + q, build, dict(OCT, **hp))
        rep = json.loads(d)
        out["report"] = (s, _h, d)
        sh = gw.request("POST", "/v1/share" + q, json.dumps({"id": rep["id"]}).encode(), dict(JSON, **h))
        out["share"] = sh
        sid = json.loads(sh[2])["share_id"]
        out["get"] = gw.request("GET", "/v1/results/" + sid + q, None, h)
        out["compare"] = gw.request("POST", "/v1/compare" + q, json.dumps({"a": rep["id"], "b": sid}).encode(), dict(JSON, **hp))
        out["delete_wrong"] = gw.request("DELETE", "/v1/results/" + sid + q, None, h)
    # failures of every kind
    h = dict(base)
    out["bad1"] = gw.request("POST", "/v1/report" + q, b"<!DOCTYPE " + MARKERS["build"].encode() + b">", dict(OCT, **dict(h, **{"X-Pass": gw.pass_for(IPS[0])})))
    out["bad2"] = gw.request("POST", "/v1/report" + q, build, dict(h, **{"Content-Type": "text/html", "X-Pass": gw.pass_for(IPS[0])}))
    hp = dict(h, **{"X-Pass": gw.pass_for(IPS[0])})
    out["bad3"] = gw.request("POST", "/v1/report" + q, build, dict(OCT, **hp, **{"X-Options": '{"scenario":"%s"}' % MARKERS["options"]}))
    out["bad4"] = gw.request("POST", "/v1/report" + q, build, dict(OCT, **dict(h, **{"X-Pass": MARKERS["token"]})))
    out["bad5"] = gw.request("GET", "/v1/nothing/" + MARKERS["query"] + q, None, h)
    out["bad6"] = gw.request("POST", "/v1/share" + q, b'{"id": "' + MARKERS["build"].encode() + b'"}', dict(JSON, **h))
    out["bad7"] = gw.request("DELETE", "/v1/meta" + q, None, h)
    return out


def assert_no_markers(tc, blob: str, where: str, skip=()):
    for name, marker in MARKERS.items():
        if name in skip:
            continue
        tc.assertNotIn(marker, blob, f"{name} marker found in {where}")


class InProcess(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway(access_mode="public")
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool, report_factory=fake_report)
        self.gw.worker.start()
        self.out = session(self.gw)
        deadline = time.monotonic() + 3.0                      # the access line is written after the response is sent
        while time.monotonic() < deadline and sum('"event":"request"' in l for l in self.gw.logs) < len(self.out) + 2:
            time.sleep(0.02)

    def test_session_was_a_real_one(self):
        self.assertEqual(self.out["report"][0], 200)
        self.assertEqual(self.out["share"][0], 200)
        self.assertEqual(self.out["get"][0], 200)
        self.assertEqual(self.out["compare"][0], 200)
        self.assertEqual(self.out["delete_wrong"][0], 403)
        self.assertEqual([self.out[k][0] for k in ("bad1", "bad2", "bad3", "bad4", "bad5", "bad6", "bad7")], [422, 415, 400, 401, 404, 404, 405])

    def test_no_marker_in_any_log_line(self):
        blob = "\n".join(self.gw.logs)
        self.assertGreater(len(self.gw.logs), 20)
        assert_no_markers(self, blob, "logs")
        for needle in ("2001:db8", "198.51.100", "203.0.113", "Bearer", "Cookie", "Referer"):
            self.assertNotIn(needle, blob, needle)

    def test_log_lines_carry_only_the_documented_fields(self):
        allowed = {"ts", "level", "event", "request_id", "route", "method", "status", "dur_ms", "bytes_in", "bytes_out", "code", "release_id", "cache",
                   "queue_depth", "error", "frames", "listen", "access_mode", "mode", "admin", "job", "kind", "ok", "wall_ms", "cpu_ms", "rss_mb", "state", "reason", "message"}
        for line in self.gw.logs:
            rec = json.loads(line)
            self.assertTrue(set(rec) <= allowed, set(rec) - allowed)
            if rec.get("event") == "request":
                self.assertRegex(rec["route"], r"^(-|OPTIONS \*|(GET|POST|DELETE) /(v1/[a-z/<>_]+|healthz))$")       # a template, never the real path

    def test_no_marker_in_any_response_except_the_shared_report_the_caller_made(self):
        for name, (status, _h, data) in self.out.items():
            text = data.decode("utf-8", "replace")
            for key in ("ip4", "ip6", "ip4b", "ua", "referer", "cookie", "filename", "query", "token", "options", "auth"):
                self.assertNotIn(MARKERS[key], text, f"{key} in the {name} response")
        for name in ("bad1", "bad2", "bad3", "bad4", "bad5", "bad6", "bad7", "delete_wrong", "meta", "healthz", "hit"):
            self.assertNotIn(MARKERS["build"], self.out[name][2].decode("utf-8", "replace"), name)      # errors never echo content

    def test_no_address_name_agent_or_token_in_the_database_file(self):
        self.gw.app.store.purge("rel-test")
        raw = b"".join(Path(p).read_bytes() for p in (self.gw.app.cfg.db, self.gw.app.cfg.db + "-wal") if os.path.exists(p))
        for key in ("ip4", "ip6", "ip4b", "ua", "referer", "cookie", "filename", "query", "token", "options", "auth"):
            self.assertNotIn(MARKERS[key].encode(), raw, key)
        self.assertIn(MARKERS["build"].encode(), raw)                  # only the shared report (the user's own choice) holds the build name
        con = sqlite3.connect(self.gw.app.cfg.db)
        self.addCleanup(con.close)
        keys = {r[0] for r in con.execute("SELECT DISTINCT key FROM counters")}
        for k in keys:
            self.assertRegex(k, r"^(report_total|report_cache_hit|report_error:[a-z_]+|compare_total|share_created|share_deleted|rate_limited:[a-z]+|busy|cpu_ms|"
                                r"pass_issued|pass_degraded|visitors|visitors_staging|visitors_capped|read_only_rejected|unmaintained_rejected)$")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM counters WHERE day NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'").fetchone()[0], 0)

    def test_spool_is_empty_and_holds_no_upload_after_the_session(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and self.gw.spool_files():
            time.sleep(0.05)
        self.assertEqual(self.gw.spool_files(), [])

    def test_admin_metrics_hold_no_marker(self):
        from gateway import flags
        import threading
        adm = flags.AdminServer(self.gw.app, address=("127.0.0.1", 0))
        threading.Thread(target=adm.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(lambda: (adm.shutdown(), adm.server_close()))
        c = http.client.HTTPConnection("127.0.0.1", adm.server_address[1], timeout=5)
        c.request("GET", "/metrics.json?q=" + MARKERS["query"], headers={"User-Agent": MARKERS["ua"]})
        data = c.getresponse().read().decode()
        c.close()
        assert_no_markers(self, data, "metrics.json")
        self.assertNotIn("198.51.100", data)

    def test_takedown_tool_output_holds_no_marker(self):
        sid = json.loads(self.out["share"][2])["share_id"]
        env = dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db, HEARTHGAUGE_RELEASE_DIR=str(self.gw.dir / "release"), HEARTHGAUGE_FLAGS_DIR=str(self.gw.flags_dir))
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "purge.py"), "--share", sid, "--with-source"], env=env, capture_output=True, text=True)
        assert_no_markers(self, out.stdout + out.stderr, "purge output")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RealProcess(unittest.TestCase):
    """The shipped entry script: whatever it prints on stdout or stderr is the production log."""

    def test_stdout_and_stderr_of_the_real_gateway_hold_no_marker(self):
        d = tmpdir("apitest-main-")
        make_release_json(d / "release")
        creds = d / "creds"
        creds.mkdir()
        (creds / "staging_token").write_text("stagingTokenMarker")
        (creds / "pass_key").write_text("passKeyMarker")
        port, admin = free_port(), free_port()
        env = {"PATH": os.environ.get("PATH", ""), "CREDENTIALS_DIRECTORY": str(creds), "HEARTHGAUGE_LISTEN": f"127.0.0.1:{port}", "HEARTHGAUGE_ADMIN_PORT": str(admin),
               "HEARTHGAUGE_RELEASE_DIR": str(d / "release"), "HEARTHGAUGE_SPOOL": str(d / "spool"), "HEARTHGAUGE_DB": str(d / "store.db"), "HEARTHGAUGE_ACCESS_MODE": "staging",
               "HEARTHGAUGE_TURNSTILE": "off", "HEARTHGAUGE_FLAGS_DIR": str(d / "flags"), "HEARTHGAUGE_ALLOWED_ORIGIN": "https://pages.example", "HEARTHGAUGE_WORKERS": "1"}
        log = open(d / "gateway.log", "wb")
        proc = subprocess.Popen([sys.executable, "-I", str(REPO / "gateway" / "main.py")], env=env, stdout=log, stderr=subprocess.STDOUT, cwd=str(d))
        self.addCleanup(log.close)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        end = time.monotonic() + 15
        while time.monotonic() < end:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            self.fail((d / "gateway.log").read_text())
        from gateway.spool import Spool
        worker = FakeWorker(Spool(str(d / "spool")), report_factory=fake_report)
        worker.start()
        self.addCleanup(worker.stop)

        class Remote:
            """The ``Gateway.request`` surface over a remote port."""
            def __init__(self, port):
                self.port = port

            def pass_for(self, ip):
                return pass_for(ip)

            def request(self, method, path, body=None, headers=None):
                headers = dict(headers or {}, **{"X-Staging-Token": "stagingTokenMarker"})
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
                c.request(method, path, body=body, headers=headers)
                r = c.getresponse()
                data = r.read()
                c.close()
                return r.status, dict(r.getheaders()), data

        from gateway.passes import PassSigner
        signer = PassSigner(b"passKeyMarker")

        def pass_for(ip):
            return signer.issue(ip, False)[0]

        remote = Remote(port)
        out = session(remote)
        self.assertEqual(out["report"][0], 200, out["report"])
        self.assertEqual(out["share"][0], 200)
        c = http.client.HTTPConnection("127.0.0.1", admin, timeout=5)
        c.request("GET", "/metrics.json")
        self.assertEqual(c.getresponse().status, 200)
        c.close()
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", "/metrics.json", headers={"X-Staging-Token": "stagingTokenMarker"})
        self.assertEqual(c.getresponse().status, 404)                      # the admin route does not exist on the public port
        c.close()
        time.sleep(0.3)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=20), 0)
        log.flush()
        text = (d / "gateway.log").read_text(encoding="utf-8", errors="replace")
        self.assertIn('"event":"start"', text)
        self.assertIn('"event":"request"', text)
        assert_no_markers(self, text, "the gateway process output")
        for needle in ("stagingTokenMarker", "passKeyMarker", "2001:db8", "198.51.100", "203.0.113"):
            self.assertNotIn(needle, text, needle)


if __name__ == "__main__":
    unittest.main()
