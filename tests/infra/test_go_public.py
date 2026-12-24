"""infra/go_public.sh against a FAKE gateway: a fake systemctl that copies gateway.env at restart and a fake curl that answers from that copy. Never a real host."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.infra.helpers import INFRA

SCRIPT = INFRA / "go_public.sh"
TOKEN = "stg-TOKEN-0123456789"
TSECRET = "ts-SECRET-0123456789"

FAKE_SYSTEMCTL = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
case "$1" in
  is-active) echo active ;;
  restart) cp "$HEARTHGAUGE_GATEWAY_ENV" "$FAKE_RUNNING" ;;
esac
exit 0
"""
FAKE_CURL = r"""#!/usr/bin/env python3
import os, sys
a = sys.argv[1:]
running = open(os.environ["FAKE_RUNNING"]).read()
env = dict(l.split("=", 1) for l in running.splitlines() if "=" in l and not l.startswith("#"))
hdrs = []
fail_http = "-f" in "".join(x for x in a if x.startswith("-") and not x.startswith("--")) and False
i = 0
fmt = dump = None
while i < len(a):
    if a[i] == "-H": hdrs.append(a[i + 1]); i += 2
    elif a[i] == "-w": fmt = a[i + 1]; i += 2
    elif a[i] == "-D": dump = a[i + 1]; i += 2
    elif a[i] == "-o": i += 2
    elif a[i] == "--max-time": i += 2
    else: i += 1
flat = []
for h in hdrs:
    flat += open(h[1:]).read().splitlines() if h.startswith("@") else [h]
public = env.get("HEARTHGAUGE_ACCESS_MODE") == "public"
status = 200
if not public and "X-Staging-Token: " + os.environ["FAKE_TOKEN"] not in flat: status = 404
if public and os.environ.get("FAKE_UNHEALTHY_PUBLIC"): status = 503
origin = next((h.split(": ", 1)[1] for h in flat if h.startswith("Origin: ")), None)
allowed = [o for o in env.get("HEARTHGAUGE_ALLOWED_ORIGIN", "").split(",") if o]
cors = origin is not None and (origin in allowed or os.environ.get("FAKE_CORS_ALL"))
head = "HTTP/1.1 %d X\r\n" % status + ("Access-Control-Allow-Origin: %s\r\n" % origin if cors else "") + "\r\n"
body = '{"ok": true, "release_id": "rel-a"}' if status == 200 else ""
if fmt: sys.stdout.write(fmt.replace("%{http_code}", str(status))); sys.exit(0)
if dump == "-": sys.stdout.write(head); sys.exit(0)
if status != 200: sys.exit(22)
sys.stdout.write(body)
"""

STAGING_ENV = """HEARTHGAUGE_LISTEN=127.0.0.1:8080
HEARTHGAUGE_ACCESS_MODE=staging
HEARTHGAUGE_ALLOWED_ORIGIN=
HEARTHGAUGE_TURNSTILE=off
HEARTHGAUGE_WORKERS=2
"""
UNIT = "[Service]\nLoadCredential=answers_key:/x\nLoadCredential=turnstile_secret:/y\n"


def make_exec(p: Path, text: str):
    p.write_text(text)
    p.chmod(0o755)


class GoPublic(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gopub-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        t = self.tmp
        (t / "etc").mkdir()
        (t / "secrets").mkdir()
        (t / "units").mkdir()
        (t / "bin").mkdir()
        self.envf = t / "etc" / "gateway.env"
        self.envf.write_text(STAGING_ENV)
        (t / "running.env").write_text(STAGING_ENV)
        for name, text in (("staging_token", TOKEN), ("turnstile_secret", TSECRET), ("answers_key", "k" * 20)):
            (t / "secrets" / name).write_text(text)
        (t / "units" / "hearthgauge-api.service").write_text(UNIT)
        self.log = t / "log"
        make_exec(t / "bin" / "systemctl", FAKE_SYSTEMCTL)
        make_exec(t / "bin" / "curl", FAKE_CURL)
        self.env = {**os.environ, "HEARTHGAUGE_GATEWAY_ENV": str(self.envf), "HEARTHGAUGE_SECRETS_DIR": str(t / "secrets"), "HEARTHGAUGE_UNIT_DIR": str(t / "units"),
                    "HEARTHGAUGE_SYSTEMCTL": str(t / "bin" / "systemctl"), "HEARTHGAUGE_CURL": str(t / "bin" / "curl"), "HEARTHGAUGE_HEALTH_TRIES": "2",
                    "HEARTHGAUGE_HEALTH_SLEEP": "0", "HEARTHGAUGE_ALLOW_NONROOT": "1", "FAKE_LOG": str(self.log), "FAKE_RUNNING": str(t / "running.env"),
                    "FAKE_TOKEN": TOKEN}

    def go(self, *args, **env):
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env={**self.env, **env}, timeout=60)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def restarts(self):
        return [c for c in self.calls() if c.startswith("restart")]

    def test_public_switch_edits_the_three_variables_restarts_and_verifies(self):
        r = self.go("--allowed-origin", "https://site.example.org", "--turnstile", "on")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.envf.read_text()
        for line in ("HEARTHGAUGE_ACCESS_MODE=public", "HEARTHGAUGE_ALLOWED_ORIGIN=https://site.example.org", "HEARTHGAUGE_TURNSTILE=on", "HEARTHGAUGE_WORKERS=2"):
            self.assertIn(line + "\n", text)
        self.assertEqual(Path(str(self.envf) + ".pre-public").read_text(), STAGING_ENV)
        self.assertEqual(self.restarts(), ["restart hearthgauge-api"])
        self.assertNotIn("reload", " ".join(self.calls()))

    def test_no_secret_is_ever_printed(self):
        r = self.go("--allowed-origin", "https://site.example.org")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for secret in (TOKEN, TSECRET):
            self.assertNotIn(secret, r.stdout + r.stderr)
        self.assertNotIn(TOKEN, SCRIPT.read_text())

    def test_missing_variable_lines_are_appended(self):
        self.envf.write_text("HEARTHGAUGE_ACCESS_MODE=staging\n")
        (self.tmp / "running.env").write_text("HEARTHGAUGE_ACCESS_MODE=staging\n")
        r = self.go("--allowed-origin", "https://site.example.org")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("HEARTHGAUGE_TURNSTILE=on\n", self.envf.read_text())
        self.assertIn("HEARTHGAUGE_ALLOWED_ORIGIN=https://site.example.org\n", self.envf.read_text())

    def test_dry_run_checks_and_changes_nothing(self):
        r = self.go("--allowed-origin", "https://site.example.org", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.envf.read_text(), STAGING_ENV)
        self.assertEqual(self.restarts(), [])
        self.assertFalse(Path(str(self.envf) + ".pre-public").exists())
        self.assertIn("restart hearthgauge-api", r.stdout)

    def test_each_check_refuses_before_any_change(self):
        cases = {
            "empty turnstile secret": lambda: (self.tmp / "secrets" / "turnstile_secret").write_text(""),
            "missing turnstile secret": lambda: (self.tmp / "secrets" / "turnstile_secret").unlink(),
            "missing answers key": lambda: (self.tmp / "secrets" / "answers_key").unlink(),
            "old unit": lambda: (self.tmp / "units" / "hearthgauge-api.service").write_text("[Service]\nLoadCredential=pass_key:/z\n"),
            "no unit": lambda: (self.tmp / "units" / "hearthgauge-api.service").unlink(),
            "bad token (unhealthy API)": lambda: (self.tmp / "secrets" / "staging_token").write_text("wrong"),
        }
        for name, break_it in cases.items():
            with self.subTest(name):
                setUp_state = self.envf.read_text()
                break_it()
                r = self.go("--allowed-origin", "https://site.example.org")
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("Fix:", r.stderr)
                self.assertEqual(self.envf.read_text(), setUp_state)
                self.assertEqual(self.restarts(), [])
                self.assertFalse(Path(str(self.envf) + ".pre-public").exists())
                self.tearDown_and_reset()

    def tearDown_and_reset(self):
        (self.tmp / "secrets" / "staging_token").write_text(TOKEN)
        (self.tmp / "secrets" / "turnstile_secret").write_text(TSECRET)
        (self.tmp / "secrets" / "answers_key").write_text("k" * 20)
        (self.tmp / "units" / "hearthgauge-api.service").write_text(UNIT)

    def test_bad_arguments_are_refused(self):
        for args in (["--allowed-origin", "http://site.example.org"], ["--allowed-origin", "https://site.example.org/"], ["--allowed-origin", "https://*.example.org"],
                     ["--allowed-origin", "https://a.example.org,https://b.example.org"], [], ["--allowed-origin", "https://site.example.org", "--turnstile", "off"]):
            with self.subTest(args):
                r = self.go(*args)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("Fix:", r.stderr)
        self.assertEqual(self.envf.read_text(), STAGING_ENV)

    def test_a_foreign_origin_with_a_cors_header_puts_the_old_file_back(self):
        r = self.go("--allowed-origin", "https://site.example.org", FAKE_CORS_ALL="1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Fix:", r.stderr)
        self.assertEqual(self.envf.read_text(), STAGING_ENV)
        self.assertEqual(len(self.restarts()), 2)              # the switch, then the way back
        self.assertEqual((self.tmp / "running.env").read_text(), STAGING_ENV)

    def test_an_unhealthy_public_api_puts_the_old_file_back(self):
        r = self.go("--allowed-origin", "https://site.example.org", FAKE_UNHEALTHY_PUBLIC="1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.envf.read_text(), STAGING_ENV)
        self.assertEqual(len(self.restarts()), 2)

    def test_undo_restores_the_backup_and_restarts(self):
        self.assertEqual(self.go("--allowed-origin", "https://site.example.org").returncode, 0)
        r = self.go("--undo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.envf.read_text(), STAGING_ENV)
        self.assertEqual(len(self.restarts()), 2)
        self.assertIn("Pages", r.stdout)

    def test_undo_without_a_backup_is_refused(self):
        r = self.go("--undo")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)

    def test_a_second_run_keeps_the_first_backup(self):
        self.assertEqual(self.go("--allowed-origin", "https://site.example.org").returncode, 0)
        self.assertEqual(self.go("--allowed-origin", "https://site.example.org").returncode, 0)
        self.assertEqual(Path(str(self.envf) + ".pre-public").read_text(), STAGING_ENV)

    def test_a_non_root_run_is_refused(self):
        if os.getuid() == 0:
            self.skipTest("running as root")
        r = self.go("--allowed-origin", "https://site.example.org", HEARTHGAUGE_ALLOW_NONROOT="")
        self.assertEqual(r.returncode, 1)
        self.assertIn("needs root", r.stderr)

    def test_script_is_executable_text_with_no_trace_flag(self):
        self.assertTrue(SCRIPT.stat().st_mode & stat.S_IXUSR)
        self.assertNotRegex(SCRIPT.read_text(), r"set -[a-z]*x")


if __name__ == "__main__":
    unittest.main()
