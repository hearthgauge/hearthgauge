"""infra/expert_ingress.py and infra/prepare_expert_host.sh: the MCP ingress rule is added before the catch-all, only on --apply, never twice, and the
scripts never name the gateway, worker or cloudflared units as a target of a service action. No real host, no network."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.infra.helpers import INFRA

sys.path.insert(0, str(INFRA))
import expert_ingress as ei  # noqa: E402

CFG = """tunnel: abc
credentials-file: /run/credentials/cloudflared.service/tunnel-credentials.json
ingress:
  - hostname: api.example.org
    service: http://127.0.0.1:8080
  - service: http_status:404
"""
SCRIPT = INFRA / "expert_ingress.py"


class IngressTest(unittest.TestCase):
    def test_rule_goes_before_catch_all_with_host_header(self):
        new = ei.render(CFG, "mcp.example.org")
        self.assertLess(new.index("mcp.example.org"), new.index("http_status:404"))
        self.assertGreater(new.index("mcp.example.org"), new.index("api.example.org"))
        self.assertIn("httpHostHeader: 127.0.0.1:18085", new)
        self.assertIn("service: http://127.0.0.1:18085", new)
        self.assertNotIn("{{", new)

    def test_idempotent(self):
        self.assertIsNone(ei.render(ei.render(CFG, "mcp.example.org"), "mcp.example.org"))

    def test_refuses_unknown_shape(self):
        with self.assertRaises(ValueError):
            ei.render("tunnel: x\n", "mcp.example.org")

    def test_dry_run_writes_nothing_and_apply_keeps_backup(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.yml"
            p.write_text(CFG)
            r = subprocess.run([sys.executable, str(SCRIPT), "--config", str(p), "--hostname", "mcp.example.org"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(p.read_text(), CFG)
            self.assertIn("+  - hostname: mcp.example.org", r.stdout)
            r = subprocess.run([sys.executable, str(SCRIPT), "--config", str(p), "--hostname", "mcp.example.org", "--apply"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("mcp.example.org", p.read_text())
            baks = list(Path(d).glob("config.yml.bak-*"))
            self.assertEqual(len(baks), 1)
            self.assertEqual(baks[0].read_text(), CFG)

    def test_bad_hostname(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "--config", "/nonexistent", "--hostname", "bad host;"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Fix:", r.stderr)

    def test_script_never_runs_systemctl(self):
        self.assertNotRegex(SCRIPT.read_text(), r"""subprocess\.\w+\(\s*\[\s*["']systemctl""")
        self.assertNotIn("systemctl", (INFRA / "cloudflared" / "expert-ingress.yml.frag").read_text())


class PrepareHostTest(unittest.TestCase):
    def test_only_expert_things(self):
        t = (INFRA / "prepare_expert_host.sh").read_text()
        code = "\n".join(l for l in t.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("cloudflared", code)
        self.assertNotRegex(code, r"(^|\n)\s*(run\s+)?systemctl\s+(enable|start|restart|reload|stop)")
        self.assertNotRegex(code, r"hearthgauge-(api|worker|selfcheck)")
        self.assertIn("hearthgauge-expert.service", code)

    def test_unit_limits(self):
        u = (INFRA / "systemd" / "hearthgauge-expert.service").read_text()
        for line in ("MemoryMax=512M", "CPUQuota=50%", "IPAddressDeny=any", "IPAddressAllow=127.0.0.1", "--listen 127.0.0.1:18085"):
            self.assertIn(line, u)


if __name__ == "__main__":
    unittest.main()
