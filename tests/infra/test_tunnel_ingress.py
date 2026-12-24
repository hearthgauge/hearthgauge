"""infra/tunnel_ingress.py: the hostname goes before the catch-all, other hostnames stay, idempotent, backup on write, --check and --dry-run write nothing."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.infra.helpers import INFRA

sys.path.insert(0, str(INFRA))
import tunnel_ingress as ti  # noqa: E402

CFG = """tunnel: abc
credentials-file: /run/credentials/cloudflared.service/tunnel-credentials.json
ingress:
  - hostname: other.example.org
    service: http://127.0.0.1:9000
  - service: http_status:404
"""
SCRIPT = INFRA / "tunnel_ingress.py"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


class TunnelIngress(unittest.TestCase):
    def test_rule_goes_before_catch_all_and_keeps_the_other_host(self):
        new = ti.render(CFG, "api.example.org")
        self.assertIn("other.example.org", new)
        self.assertIn("service: http://127.0.0.1:9000", new)
        self.assertLess(new.index("api.example.org"), new.index("http_status:404"))
        self.assertGreater(new.index("api.example.org"), new.index("other.example.org"))
        self.assertIn("service: http://127.0.0.1:8080", new)
        self.assertEqual(ti.routed_service(new, "api.example.org"), "http://127.0.0.1:8080")

    def test_idempotent(self):
        self.assertIsNone(ti.render(ti.render(CFG, "api.example.org"), "api.example.org"))

    def test_a_quoted_hostname_is_the_same_hostname(self):
        done = ti.render(CFG, "api.example.org")
        for q in "\"'":
            quoted = done.replace("hostname: api.example.org", f"hostname: {q}api.example.org{q}").replace("service: http://127.0.0.1:8080", f"service: {q}http://127.0.0.1:8080{q}")
            self.assertNotEqual(quoted, done)
            self.assertIsNone(ti.render(quoted, "api.example.org"))

    def test_a_host_routed_elsewhere_is_refused(self):
        with self.assertRaises(ValueError):
            ti.render(CFG, "other.example.org")

    def test_unknown_shape_is_refused(self):
        with self.assertRaises(ValueError):
            ti.render("tunnel: x\n", "api.example.org")

    def test_check_and_dry_run_write_nothing_and_apply_keeps_a_backup(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.yml"
            p.write_text(CFG)
            args = ("--config", str(p), "--hostname", "api.example.org")
            r = run(*args, "--check")
            self.assertEqual(r.returncode, 1)
            self.assertIn("Fix:", r.stderr)
            r = run(*args, "--dry-run")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(p.read_text(), CFG)
            self.assertIn("ingress validate", r.stdout)
            self.assertIn("systemctl restart cloudflared", r.stdout)
            r = run(*args)
            self.assertEqual(r.returncode, 0, r.stderr)
            baks = list(Path(d).glob("config.yml.bak-*"))
            self.assertEqual(len(baks), 1)
            self.assertEqual(baks[0].read_text(), CFG)
            self.assertIn("api.example.org", p.read_text())
            self.assertEqual(run(*args, "--check").returncode, 0)
            again = p.read_text()
            r = run(*args)
            self.assertEqual(r.returncode, 0)
            self.assertIn("nothing to do", r.stdout)
            self.assertEqual(p.read_text(), again)
            self.assertEqual(len(list(Path(d).glob("config.yml.bak-*"))), 1)

    def test_bad_usage(self):
        self.assertEqual(run("--config", "/nonexistent", "--hostname", "api.example.org").returncode, 2)
        self.assertEqual(run("--config", "/nonexistent", "--hostname", "Bad_Host").returncode, 2)
        self.assertEqual(run("--config", "/x", "--hostname", "api.example.org", "--service", "http://10.0.0.1:80").returncode, 2)


if __name__ == "__main__":
    unittest.main()
