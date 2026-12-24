"""INFRA-8: the external uptime check and the alert command, against a local HTTP server and a recording alert command."""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.infra.helpers import INFRA

MON = INFRA / "monitor"
sys.path.insert(0, str(MON))
import check_uptime as cu  # noqa: E402


class Health(http.server.BaseHTTPRequestHandler):
    mode = "ok"

    def do_GET(self):
        m = Health.mode
        if m == "hang":
            time.sleep(3)
        code, body = (200, b'{"ok": true}') if m == "ok" else (503, b'{"ok": false, "reason": "no_worker"}')
        if m == "ok_false":
            code, body = 200, b'{"ok": false}'
        if m == "html":
            code, body = 200, b"<html>"
        try:
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass                                  # the client gave up (timeout test)

    def log_message(self, *a):
        pass


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Health)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        Health.mode = "ok"
        self.tmp = Path(tempfile.mkdtemp(prefix="mon-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.alerts = self.tmp / "alerts.log"
        cmd = self.tmp / "alert"
        cmd.write_text('#!/usr/bin/env bash\necho "$1" >> "' + str(self.alerts) + '"\n')
        cmd.chmod(0o755)
        self.env = {**os.environ, "HEARTHGAUGE_ALERT_CMD": str(cmd)}
        self.state = self.tmp / "state.json"

    def check(self, *extra, env=None, url=None):
        return subprocess.run([sys.executable, "-I", str(MON / "check_uptime.py"), "--url", url or f"http://127.0.0.1:{self.port}/healthz",
                               "--state", str(self.state), "--timeout", "1", *extra], env=env or self.env, capture_output=True, text=True)

    def sent(self):
        return self.alerts.read_text().splitlines() if self.alerts.exists() else []


class Uptime(Base):
    def test_healthy_passes_and_sends_nothing(self):
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PASS health", r.stdout)
        self.assertEqual(self.sent(), [])

    def test_one_failure_is_silent_the_second_alerts_once_the_third_is_silent(self):
        Health.mode = "down"
        for i in range(4):
            r = self.check()
            self.assertEqual(r.returncode, 1)
            self.assertEqual(len(self.sent()), 0 if i == 0 else 1, f"run {i + 1}")
        self.assertIn("ALERT 127.0.0.1: health check failing: HTTP 503", self.sent()[0])

    def test_recovery_sends_one_recovered_message_then_resets(self):
        Health.mode = "down"
        self.check()
        self.check()
        Health.mode = "ok"
        self.assertEqual(self.check().returncode, 0)
        self.assertEqual(self.check().returncode, 0)
        sent = self.sent()
        self.assertEqual(len(sent), 2)
        self.assertTrue(sent[1].startswith("RECOVERED"))
        Health.mode = "down"                      # a new incident alerts again after two failures
        self.check()
        self.check()
        self.assertEqual(len(self.sent()), 3)

    def test_failed_alert_command_is_retried_on_the_next_run(self):
        Health.mode = "down"
        good = self.env["HEARTHGAUGE_ALERT_CMD"]
        bad = self.tmp / "badalert"
        bad.write_text("#!/usr/bin/env bash\nexit 1\n")
        bad.chmod(0o755)
        self.check()
        r = self.check(env={**self.env, "HEARTHGAUGE_ALERT_CMD": str(bad)})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.sent(), [])
        self.check()                              # third failure, working command: the alert goes out now
        self.assertEqual(len(self.sent()), 1)
        self.assertTrue(self.sent()[0].startswith("ALERT"))
        self.check()
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(good, self.env["HEARTHGAUGE_ALERT_CMD"])

    def test_a_blip_that_recovers_before_the_threshold_sends_nothing(self):
        Health.mode = "down"
        self.check()
        Health.mode = "ok"
        self.check()
        self.assertEqual(self.sent(), [])

    def test_ok_false_and_non_json_and_unreachable_count_as_failures(self):
        for mode in ("ok_false", "html"):
            Health.mode = mode
            self.assertEqual(self.check().returncode, 1, mode)
        self.assertIsNotNone(cu.check_health("http://127.0.0.1:1/healthz", 1))
        self.assertIn("unreachable", cu.check_health("http://127.0.0.1:1/healthz", 1))

    def test_slow_answer_fails_by_timeout(self):
        Health.mode = "hang"
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL health", r.stdout)

    def test_alert_message_holds_no_url_path_or_query(self):
        Health.mode = "down"
        self.check()
        self.check(url=f"http://127.0.0.1:{self.port}/healthz?secret=abc")
        for line in self.sent():
            self.assertNotIn("secret", line)
            self.assertNotIn("healthz", line)

    def test_a_failing_alert_command_makes_the_run_fail_with_a_fix_line(self):
        Health.mode = "down"
        env = {**self.env, "HEARTHGAUGE_ALERT_CMD": "/bin/false"}
        self.check(env=env)
        r = self.check(env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)

    def test_state_file_is_written_with_counters_only(self):
        Health.mode = "down"
        self.check()
        self.assertEqual(json.loads(self.state.read_text()), {"health": {"alerted": False, "fails": 1}})


class BackupAge(Base):
    def test_fresh_backup_passes_and_old_one_alerts(self):
        d = self.tmp / "bk"
        d.mkdir()
        f = d / "store-20261120.db"
        f.write_bytes(b"x")
        self.assertEqual(self.check("--backup-dir", str(d)).returncode, 0)
        old = time.time() - 31 * 3600
        os.utime(f, (old, old))
        r1 = self.check("--backup-dir", str(d))
        r2 = self.check("--backup-dir", str(d))
        self.assertEqual((r1.returncode, r2.returncode), (1, 1))
        self.assertIn("FAIL backup: newest backup is 31 h old", r2.stdout)
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("backup check failing", self.sent()[0])

    def test_empty_backup_directory_fails(self):
        d = self.tmp / "empty"
        d.mkdir()
        self.assertIn("no backup file", cu.check_backup(d, 30, time.time()))


class AlertScript(unittest.TestCase):
    def run_alert(self, *args, env=None):
        home = tempfile.mkdtemp(prefix="alert-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        base = {k: v for k, v in os.environ.items() if not k.startswith("HEARTHGAUGE_")}
        return subprocess.run(["bash", str(MON / "alert.sh"), *args], env={**base, "HOME": home, **(env or {})}, capture_output=True, text=True)

    def test_no_channel_is_an_error_with_a_fix_line(self):
        r = self.run_alert("hello")
        self.assertEqual(r.returncode, 3)
        self.assertIn("Fix:", r.stderr)

    def test_no_message_and_plain_http_webhook_are_refused(self):
        self.assertEqual(self.run_alert().returncode, 2)
        r = self.run_alert("hello", env={"HEARTHGAUGE_ALERT_WEBHOOK": "http://example.invalid/x"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("https", r.stderr)

    def test_webhook_gets_one_json_post_with_the_message_and_the_url_only_on_stdin(self):
        bindir = Path(tempfile.mkdtemp(prefix="alert-bin-"))
        self.addCleanup(shutil.rmtree, bindir, ignore_errors=True)
        log = bindir / "curl.log"
        (bindir / "curl").write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "' + str(log) + '"\ncat > "' + str(log) + '.in"\n')
        (bindir / "curl").chmod(0o755)
        r = self.run_alert("ALERT host: health check failing", env={"HEARTHGAUGE_ALERT_WEBHOOK": "https://hooks.invalid/abc", "PATH": f"{bindir}:{os.environ['PATH']}"})
        self.assertEqual(r.returncode, 0, r.stderr)
        args = log.read_text().splitlines()
        self.assertNotIn("https://hooks.invalid/abc", " ".join(args))
        self.assertEqual(Path(str(log) + ".in").read_text(), 'url = "https://hooks.invalid/abc"\n')
        body = json.loads(args[args.index("-d") + 1])
        self.assertEqual(body["content"], "ALERT host: health check failing")
        self.assertEqual(body["text"], body["content"])

    def test_scripts_parse(self):
        self.assertEqual(subprocess.run(["bash", "-n", str(MON / "alert.sh")]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
