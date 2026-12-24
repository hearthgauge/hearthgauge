"""infra/scan_secrets.py and the secrets inventory (INFRA-5). Fake secrets are built at run time from fragments so this file stays clean."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.infra.helpers import INFRA, REPO

sys.path.insert(0, str(INFRA))
import scan_secrets  # noqa: E402

SAMPLES = {
    "anthropic-key": "sk-" + "ant-api03-" + "A1b2C3d4E5f6G7h8",
    "github-token": "ghp" + "_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4",
    "aws-access-key": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "slack-token": "xox" + "b-" + "1234567890-abcdefghij",
    "private-key-block": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "jwt": "ey" + "JhbGciOiJIUzI1NiJ9." + "ey" + "JzdWIiOiIxMjM0NTY3ODkwIn0." + "dBjftJeZ4CVPmB92K27uhbUJU1p1r",
    "cloudflare-tunnel-token": "ey" + "JhIjoi" + "A" * 48,
    "cloudflare-credentials-json": '"Tunnel' + 'Secret": "' + "QUJDREVGR0hJSktMTU5PUFFSU1RVVldY" + '"',
    "assigned-secret": "api_" + "key = " + "Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MDEy",
    "home-path": "/ho" + "me/someone/project",
}


class Scanner(unittest.TestCase):
    def test_every_rule_fires_on_its_sample(self):
        for rule, text in SAMPLES.items():
            hits = [r for _, r in scan_secrets.scan_text(text)]
            self.assertIn(rule, hits, rule)

    def test_the_repository_parts_i_own_are_clean(self):
        hits = scan_secrets.scan_paths([INFRA, REPO / "tests" / "infra"])
        self.assertEqual(hits, [])

    def test_allow_marker_and_ordinary_text(self):
        self.assertEqual(list(scan_secrets.scan_text(SAMPLES["anthropic-key"] + "  # scan-secrets: allow")), [])
        self.assertEqual(list(scan_secrets.scan_text("pass_key is a credential name, token=short")), [])
        self.assertEqual(list(scan_secrets.scan_text("LoadCredential=pass_key:/etc/hearthgauge/secrets/pass_key")), [])

    def test_cli_exit_codes_and_the_matched_text_is_never_printed(self):
        d = Path(tempfile.mkdtemp(prefix="scan-"))
        self.addCleanup(lambda: [p.unlink() for p in d.iterdir()] and d.rmdir())
        (d / "ok.txt").write_text("nothing to see\n")
        r = subprocess.run([sys.executable, str(INFRA / "scan_secrets.py"), str(d)], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        (d / "bad.env").write_text("X=" + SAMPLES["github-token"] + "\n")
        r = subprocess.run([sys.executable, str(INFRA / "scan_secrets.py"), str(d)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("bad.env:1: github-token", r.stdout)
        self.assertNotIn(SAMPLES["github-token"], r.stdout + r.stderr)
        self.assertIn("Fix:", r.stderr)

    def test_binary_files_and_git_dir_are_skipped(self):
        d = Path(tempfile.mkdtemp(prefix="scan-"))
        (d / ".git").mkdir()
        (d / ".git" / "x").write_text(SAMPLES["github-token"])
        (d / "blob.bin").write_bytes(b"\0\0" + SAMPLES["github-token"].encode())
        self.assertEqual(scan_secrets.scan_paths([d]), [])
        (d / ".git" / "x").unlink(); (d / ".git").rmdir(); (d / "blob.bin").unlink(); d.rmdir()


class Inventory(unittest.TestCase):
    text = (INFRA / "secrets.md").read_text()

    def test_names_the_credentials_of_the_gateway_contract(self):
        for name in ("pass_key", "turnstile_secret", "staging_token", "tunnel-credentials.json"):
            self.assertIn(f"`{name}`", self.text)
        self.assertNotIn("hmac.key", self.text.replace("no `hmac.key`", ""))
        self.assertNotIn("delete.key", self.text)

    def test_every_row_has_rotation_and_blast_radius(self):
        rows = [l for l in self.text.splitlines() if l.startswith("| ") and not l.startswith("| Secret") and not l.startswith("|---")]
        self.assertGreaterEqual(len(rows), 6)
        for r in rows:
            self.assertEqual(r.count("|"), 7, r)
            self.assertTrue(all(c.strip() for c in r.strip("|").split("|")), r)

    def test_the_worker_has_no_credential(self):
        self.assertIn("worker has no credential", self.text)

    def test_units_load_exactly_the_documented_credentials(self):
        from tests.infra.helpers import unit
        names = {v.split(":")[0] for n in ("hearthgauge-api.service", "cloudflared.service") for v in unit(n)["Service"].get("LoadCredential", [])}
        for n in names:
            self.assertIn(n, self.text)

    def test_provision_generates_only_what_is_documented(self):
        text = (INFRA / "provision.sh").read_text()
        self.assertEqual(sorted(__import__("re").findall(r"^gen_secret (\w+)$", text, __import__("re").M)), ["answers_key", "pass_key", "staging_token"])


if __name__ == "__main__":
    unittest.main()
