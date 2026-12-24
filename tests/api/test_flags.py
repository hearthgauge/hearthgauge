"""Modes and flags (03-api.md 5.9, 5.12, API-17): every flag changes the responses exactly as the error table says, precedence, the flag CLI,
the loopback admin listener and its own route table."""
import http.client
import json
import os
import subprocess
import sys
import time
import unittest

from gateway import flags as flags_mod
from gateway.config import Config, ConfigError
from tests.api.helpers import REPO, FakeWorker, Gateway, fixture_bytes

OCT = {"Content-Type": "application/octet-stream"}
JSON = {"Content-Type": "application/json"}
POSTS = [("/v1/report", fixture_bytes(), OCT), ("/v1/pass", b'{"token":"x"}', JSON), ("/v1/share", b'{"id":"abcdefgh"}', JSON),
         ("/v1/compare", b'{"a":"abcdefgh","b":"abcdefgh"}', JSON)]


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FlagDir(unittest.TestCase):
    def test_presence_means_on_and_it_is_rechecked_at_most_once_a_second(self):
        from tests.api.helpers import tmpdir
        d, clock = tmpdir(), Clock()
        f = flags_mod.Flags(str(d / "flags"), clock=clock)
        self.assertEqual(f.active(), frozenset())                        # missing directory: nothing on
        (d / "flags").mkdir()
        (d / "flags" / "read_only").write_text("")
        self.assertEqual(f.active(), frozenset())                        # cached for the second
        clock.t = 1.0
        self.assertEqual(f.active(), {"read_only"})
        (d / "flags" / "unknown_file").write_text("")
        (d / "flags" / "kill").write_text("")
        clock.t = 2.5
        self.assertEqual(f.active(), {"read_only", "kill"})              # unknown names are ignored

    def test_set_clear_and_unknown_names(self):
        from tests.api.helpers import tmpdir
        f = flags_mod.Flags(str(tmpdir() / "flags"))
        f.set("cache_only")
        self.assertEqual(f.active(), {"cache_only"})
        self.assertTrue(f.clear("cache_only"))
        self.assertFalse(f.clear("cache_only"))
        with self.assertRaises(ValueError):
            f.set("../etc/passwd")

    def test_precedence_table(self):
        R = flags_mod.refusal
        both = frozenset({"kill", "read_only", "cache_only"})
        self.assertEqual(R(both, "archived", "POST /v1/report"), "stopped")
        self.assertEqual(R(both, "archived", "GET /healthz"), None)                      # healthz is the one kill exemption
        self.assertEqual(R(both, "archived", "GET /v1/meta"), "stopped")
        self.assertEqual(R(frozenset({"read_only"}), "archived", "POST /v1/share"), "unmaintained")
        self.assertEqual(R(frozenset({"read_only"}), "readonly", "POST /v1/compare"), "unmaintained")
        self.assertEqual(R(frozenset({"read_only"}), "paused", "POST /v1/pass"), "read_only")
        self.assertEqual(R(frozenset({"read_only"}), "normal", "POST /v1/report"), "read_only")
        for route in ("GET /v1/results/<share_id>", "DELETE /v1/results/<share_id>", "GET /v1/meta", "POST /v1/hit", "GET /v1/jobs/<job>"):
            self.assertIsNone(R(frozenset({"read_only"}), "archived", route), route)
        self.assertIsNone(R(frozenset({"cache_only"}), "normal", "POST /v1/report"))     # cache_only is decided per request in the handler
        E = flags_mod.effective_mode
        self.assertEqual([E(frozenset(), "normal"), E(frozenset(), "paused"), E(frozenset({"cache_only"}), "paused"), E(frozenset({"read_only"}), "paused"),
                          E(frozenset({"read_only"}), "archived"), E(frozenset({"read_only", "kill"}), "readonly"), E(frozenset(), "readonly"),
                          E(frozenset({"cache_only", "read_only"}), "normal")],
                         ["normal", "paused", "cache_only", "read_only", "archived", "stopped", "readonly", "read_only"])


class Responses(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway()
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool)
        self.gw.worker.start()

    def flag(self, name, on=True):
        (self.gw.flags_dir).mkdir(exist_ok=True)
        path = self.gw.flags_dir / name
        path.write_text("") if on else path.unlink()
        self.gw.app.flags.refresh()

    def test_read_only_refuses_the_four_posts_and_keeps_reads_working(self):
        s, _h, rep = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual(s, 200)
        sh = self.gw.json("POST", "/v1/share", json.dumps({"id": rep["id"]}).encode(), JSON)[2]
        self.flag("read_only")
        for path, body, headers in POSTS:
            s, h, b = self.gw.json("POST", path, body, headers)
            self.assertEqual((s, b["error"]["code"], h["Retry-After"]), (503, "read_only", "600"), path)
            self.assertEqual(b["error"]["message"], "Calculations are paused for maintenance. Saved reports and shared links still work.")
        self.assertEqual(self.gw.json("GET", "/v1/results/" + sh["share_id"])[0], 200)
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["mode"], "read_only")
        hz = self.gw.json("GET", "/healthz")
        self.assertEqual((hz[0], hz[2]["mode"]), (200, "read_only"))
        self.assertEqual(self.gw.request("POST", "/v1/hit", b"", JSON)[0], 204)           # the beacon is not one of the four
        self.assertEqual(self.gw.request("DELETE", "/v1/results/" + sh["share_id"], None, {"X-Delete-Token": "wrong"})[0], 403)
        self.assertEqual(self.gw.app.store.counter("read_only_rejected"), 4)
        self.flag("read_only", on=False)
        self.assertEqual(self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)[0], 200)

    def test_refused_post_does_not_read_the_body_and_closes_the_connection(self):
        self.flag("read_only")
        s, h, _b = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual(s, 503)
        self.assertEqual(h.get("Connection"), "close")
        self.assertEqual(self.gw.worker.claimed, [])

    def test_cache_only_serves_hits_and_refuses_misses_with_busy_queue(self):
        self.assertEqual(self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)[0], 200)
        self.flag("cache_only")
        s, _h, b = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual(s, 200)                                                           # a hit
        s, h, b = self.gw.json("POST", "/v1/report", fixture_bytes() + b"<!--other-->", OCT)
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (503, "busy", "queue"))
        self.assertIn("Retry-After", h)
        self.assertEqual(len(self.gw.worker.claimed), 1)                                   # the miss never reached the queue
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["mode"], "cache_only")

    def test_cache_only_also_covers_a_compare_that_is_not_cached(self):
        a = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)[2]["id"]
        b = self.gw.json("POST", "/v1/report", fixture_bytes() + b"<!--b-->", OCT)[2]["id"]
        self.flag("cache_only")
        s, _h, body = self.gw.json("POST", "/v1/compare", json.dumps({"a": a, "b": b}).encode(), JSON)
        self.assertEqual((s, body["error"]["code"], body["error"]["reason"]), (503, "busy", "queue"))

    def test_kill_stops_every_route_but_healthz(self):
        self.flag("kill")
        for method, path in (("GET", "/v1/meta"), ("POST", "/v1/report"), ("GET", "/v1/results/abcdefghijkl"), ("POST", "/v1/hit"),
                             ("DELETE", "/v1/results/abcdefghijkl"), ("GET", "/v1/jobs/j_aaaaaaaaaaaaaaaaaaaaaaaaaa")):
            s, _h, b = self.gw.json(method, path, b"" if method == "POST" else None, OCT)
            self.assertEqual((s, b["error"]["code"]), (503, "stopped"), path)
        s, _h, hz = self.gw.json("GET", "/healthz")
        self.assertEqual((s, hz["mode"]), (200, "stopped"))
        self.assertEqual(self.gw.request("OPTIONS", "/v1/report")[0], 204)                  # a preflight is not a route
        self.assertEqual(self.gw.json("GET", "/v1/nothing")[0], 404)

    def test_kill_beats_read_only_and_cache_only(self):
        for n in ("read_only", "cache_only", "kill"):
            self.flag(n)
        self.assertEqual(self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)[2]["error"]["code"], "stopped")
        self.flag("kill", on=False)
        self.assertEqual(self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)[2]["error"]["code"], "read_only")

    def test_staging_gate_still_hides_the_service_while_killed(self):
        gw = Gateway(access_mode="staging", staging_token="tok")
        self.addCleanup(gw.close)
        gw.flags_dir.mkdir()
        (gw.flags_dir / "kill").write_text("")
        gw.app.flags.refresh()
        self.assertEqual(gw.json("GET", "/v1/meta")[0], 404)
        self.assertEqual(gw.json("GET", "/v1/meta", headers={"X-Staging-Token": "tok"})[2]["error"]["code"], "stopped")


class MaintenanceMode(unittest.TestCase):
    def test_archived_and_readonly_answer_unmaintained(self):
        for mode in ("archived", "readonly"):
            gw = Gateway(mode=mode)
            self.addCleanup(gw.close)
            for path, body, headers in POSTS:
                s, _h, b = gw.json("POST", path, body, headers)
                self.assertEqual((s, b["error"]["code"]), (503, "unmaintained"), (mode, path))
            self.assertEqual(gw.json("GET", "/v1/meta")[2]["mode"], mode)
            self.assertEqual(gw.json("GET", "/v1/results/abcdefghijkl")[2]["error"]["code"], "not_found")   # reads still work (404 here: unknown id)
            self.assertEqual(gw.app.store.counter("unmaintained_rejected"), 4)

    def test_paused_is_only_a_banner_value(self):
        gw = Gateway(mode="paused")
        self.addCleanup(gw.close)
        gw.worker = FakeWorker(gw.app.spool)
        gw.worker.start()
        self.assertEqual(gw.json("GET", "/v1/meta")[2]["mode"], "paused")
        self.assertEqual(gw.json("POST", "/v1/report", fixture_bytes(), OCT)[0], 200)

    def test_config_validates_the_mode_and_the_admin_port(self):
        with self.assertRaises(ConfigError) as cm:
            Config.from_env({"HEARTHGAUGE_MODE": "sleeping"}, credentials_dir="")
        self.assertIn("Fix:", str(cm.exception))
        cfg = Config(staging_token="t", access_mode="staging")
        self.assertEqual((cfg.mode, cfg.admin_port, cfg.flags_dir), ("normal", 8081, "/etc/hearthgauge/flags"))
        with self.assertRaises(ConfigError):
            Config(listen_port=8081, staging_token="t").validate()
        from tests.api.helpers import tmpdir
        cdir = tmpdir()
        (cdir / "staging_token").write_text("t")
        self.assertIsNone(Config.from_env({"HEARTHGAUGE_ADMIN_PORT": "off"}, credentials_dir=str(cdir)).admin_port)
        self.assertEqual(Config.from_env({"HEARTHGAUGE_ADMIN_PORT": "9090"}, credentials_dir=str(cdir)).admin_port, 9090)
        self.assertEqual(Config.from_env({}, credentials_dir=str(cdir)).admin_port, 8081)


class Cli(unittest.TestCase):
    def run_cli(self, *args, **env):
        from tests.api.helpers import tmpdir
        d = env.pop("dir", None) or str(tmpdir() / "flags")
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "flags.py"), *args], env=dict(os.environ, HEARTHGAUGE_FLAGS_DIR=d, **env),
                             capture_output=True, text=True)
        return out, d

    def test_set_status_clear(self):
        out, d = self.run_cli("set", "read_only")
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, {"flags": ["read_only"], "mode": "read_only"}))
        out, _ = self.run_cli("set", "kill", dir=d)
        self.assertEqual(json.loads(out.stdout)["mode"], "stopped")
        out, _ = self.run_cli("status", dir=d, HEARTHGAUGE_MODE="archived")
        self.assertEqual(json.loads(out.stdout), {"flags": ["kill", "read_only"], "mode": "stopped"})
        out, _ = self.run_cli("clear", "kill", dir=d, HEARTHGAUGE_MODE="archived")
        self.assertEqual(json.loads(out.stdout)["mode"], "archived")
        out, _ = self.run_cli("clear-all", dir=d)
        self.assertEqual(json.loads(out.stdout), {"flags": [], "mode": "normal"})

    def test_bad_input_is_exit_2_with_a_fix_line_and_a_path_trick_creates_nothing(self):
        for args in (("set",), ("set", "../x"), ("frob",), ("set", "read_only", "kill"), ()):
            out, d = self.run_cli(*args)
            self.assertEqual(out.returncode, 2, args)
            self.assertIn("Fix:", out.stderr)
            self.assertFalse(os.path.exists(d), args)


class Admin(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway()
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool)
        self.gw.worker.start()
        self.admin = flags_mod.AdminServer(self.gw.app, address=("127.0.0.1", 0))
        import threading
        threading.Thread(target=self.admin.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(lambda: (self.admin.shutdown(), self.admin.server_close()))
        self.port = self.admin.server_address[1]

    def get(self, path, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request(method, path)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_metrics_json_has_gauges_counters_and_no_per_request_data(self):
        self.gw.json("POST", "/v1/report", fixture_bytes(), OCT, )
        self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.gw.request("GET", "/v1/nope")
        # the gateway notes a request after it has written the reply (like its log line), so the third one can still be in flight here:
        # poll the window until it is counted (loop 25), then the exact assertions below still pin 3 and nothing more
        deadline = time.monotonic() + 30
        while True:
            s, data = self.get("/metrics.json?x=1")
            m = json.loads(data)
            if m["requests_15m"]["requests"] >= 3 or time.monotonic() > deadline:
                break
            time.sleep(0.02)
        self.assertEqual(s, 200)
        self.assertEqual(set(m), {"ts", "release_id", "access_mode", "mode", "flags", "gauges", "requests_15m", "requests_1h", "counters", "answers"})
        self.assertEqual(m["release_id"], "rel-test")
        self.assertEqual(m["requests_15m"]["requests"], 3)
        self.assertEqual(m["requests_15m"]["status_5xx"], 0)
        today = next(iter(m["counters"].values()))
        self.assertEqual((today["report_total"], today["report_cache_hit"]), (2, 1))
        for needle in ("127.0.0.1", "/v1/", "DDOBuild", "User-Agent"):
            self.assertNotIn(needle, data.decode(), needle)

    def test_admin_has_its_own_table_and_changes_nothing(self):
        self.assertEqual(flags_mod.ADMIN_ROUTES, {"GET /metrics.json": "metrics"})
        self.assertEqual(self.get("/v1/meta")[0], 404)
        self.assertEqual(self.get("/metrics.json", method="POST")[0], 404)
        self.assertEqual(self.get("/metrics.json", method="DELETE")[0], 404)

    def test_the_public_listener_does_not_serve_it(self):
        for path in ("/metrics.json", "/flags", "/admin", "/metrics"):
            self.assertEqual(self.gw.request("GET", path)[0], 404, path)

    def test_loopback_only_and_never_the_public_port(self):
        with self.assertRaises(ValueError):
            flags_mod.AdminServer(self.gw.app, address=("0.0.0.0", 0))
        self.gw.app.cfg.listen_port = 18080                           # the configured public port can never be the admin port
        with self.assertRaises(ValueError):
            flags_mod.AdminServer(self.gw.app, address=("127.0.0.1", 18080))
        self.assertEqual(self.admin.server_address[0], "127.0.0.1")

    def test_flags_show_in_the_metrics(self):
        self.gw.flags_dir.mkdir(exist_ok=True)
        (self.gw.flags_dir / "cache_only").write_text("")
        self.gw.app.flags.refresh()
        m = json.loads(self.get("/metrics.json")[1])
        self.assertEqual((m["flags"], m["mode"]), (["cache_only"], "cache_only"))

    def test_the_gateway_source_only_binds_loopback(self):
        text = (REPO / "gateway" / "flags.py").read_text()
        self.assertNotIn('"0.0.0.0"', text.replace('("127.0.0.1", "::1")', ""))
        main = (REPO / "gateway" / "main.py").read_text()
        self.assertIn("AdminServer(app)", main)


if __name__ == "__main__":
    unittest.main()
