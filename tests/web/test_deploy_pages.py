"""web/scripts/deploy_pages.sh (FRONTEND-22), dry run and refusals only. wrangler is a fake that records a call: it must never be called."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "web/scripts/deploy_pages.sh"
SECRET = "tok-SECRET-1234567890"
KEY = "0x4AAAAAAAabcdefghijklmn"


class DeployPages(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.called = self.tmp / "wrangler-called"
        w = self.bin / "wrangler"
        w.write_text(f'#!/bin/sh\necho "$@" >> "{self.called}"\nexit 0\n')
        w.chmod(0o755)
        self.token = self.tmp / "token"
        self.token.write_text(SECRET + "\n")
        self.token.chmod(0o600)
        self.site = self.tmp / "site"
        (self.site / "config").mkdir(parents=True)
        (self.site / "index.html").write_text("<title>Real name</title>\n")
        (self.site / "config/site.json").write_text('{"name": "Real name", "turnstileSiteKey": "%s"}\n' % KEY)

    def assertNoDeploy(self):
        """wrangler may be asked for its version (the step 1 check) but never to deploy."""
        self.assertNotIn("pages deploy", self.called.read_text() if self.called.exists() else "")

    def run_script(self, *args, token="default", env_extra=None):
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.tmp)}
        if token == "default":
            env["CLOUDFLARE_API_TOKEN_FILE"] = str(self.token)
        elif token:
            env["CLOUDFLARE_API_TOKEN_FILE"] = token
        env.update(env_extra or {})
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, cwd=self.tmp, timeout=60)

    def test_dry_run_prints_steps_and_never_calls_wrangler(self):
        r = self.run_script("--project", "my-site", "--branch", "staging", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 0, r.stderr)
        for needle in ("build_pages.py --check", "catalogue", "node --test", "wrangler pages deploy", "--project-name my-site", "--branch staging", "dry run"):
            self.assertIn(needle, r.stdout)
        self.assertNoDeploy()

    def test_only_public_files_are_assembled_for_the_deploy(self):
        """The deploy sends an assembled copy: no scripts/, no *.md, no dotfile; the real folder is only read."""
        (self.site / "scripts").mkdir()
        (self.site / "scripts" / "build_pages.py").write_text("print(1)\n")
        (self.site / "scripts" / "deploy_pages.sh").write_text("#!/bin/sh\n")
        (self.site / "README.md").write_text("notes\n")
        (self.site / "src").mkdir()
        (self.site / "src" / "NOTES.md").write_text("notes\n")
        (self.site / "src" / "app.js").write_text("export {};\n")
        (self.site / ".env").write_text("SECRET=1\n")
        (self.site / "src" / ".hidden").write_text("x\n")
        before = sorted(p.relative_to(self.site).as_posix() for p in self.site.rglob("*") if p.is_file())
        r = self.run_script("--project", "my-site", "--branch", "staging", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("3 files assembled", r.stdout)                      # index.html, config/site.json, src/app.js
        self.assertIn("wrangler pages deploy <the assembled folder>", r.stdout)
        for left_out in ("./scripts/build_pages.py", "./scripts/deploy_pages.sh", "./README.md", "./src/NOTES.md", "./.env", "./src/.hidden"):
            self.assertIn(left_out, r.stdout.split("left out:")[1])
        self.assertEqual(sorted(p.relative_to(self.site).as_posix() for p in self.site.rglob("*") if p.is_file()), before)   # the source folder is untouched
        self.assertNoDeploy()

    def test_the_folder_handed_to_wrangler_holds_only_public_files(self):
        """A real run (wrangler is a fake that records the folder and lists it) deploys the assembled copy, never the source folder."""
        (self.site / "scripts").mkdir()
        (self.site / "scripts" / "x.sh").write_text("#!/bin/sh\n")
        (self.site / "README.md").write_text("notes\n")
        listing = self.tmp / "listing"
        (self.bin / "wrangler").write_text(f'#!/bin/sh\necho "$@" >> "{self.called}"\nfor a in "$@"; do [ -d "$a" ] && (cd "$a" && find . -type f | sort > "{listing}"); done\nexit 0\n')
        shim = self.tmp / "shim"
        shim.mkdir()
        for tool in ("python3", "node"):
            (shim / tool).write_text("#!/bin/sh\nexit 0\n")           # the checks of steps 3 to 5 are not what this test is about
            (shim / tool).chmod(0o755)
        r = self.run_script("--project", "my-site", "--branch", "staging", "--dir", str(self.site), env_extra={"PATH": f"{shim}:{self.bin}:{os.environ['PATH']}"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(listing.read_text().split(), ["./config/site.json", "./index.html"])
        self.assertNotIn(str(self.site), self.called.read_text())

    def test_token_never_printed_or_on_a_command_line(self):
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        text = SCRIPT.read_text()
        self.assertNotIn("--api-token", text)
        self.assertIn("CLOUDFLARE_API_TOKEN=", text)         # environment only
        wrangler_lines = [ln for ln in text.splitlines() if "pages deploy" in ln and not ln.lstrip().startswith(("#", '"'))]
        self.assertTrue(wrangler_lines)
        for ln in wrangler_lines:
            self.assertNotIn("$(", ln.split("pages deploy")[1])

    def test_production_maps_to_main_branch_and_can_be_overridden(self):
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run", "--dir", str(self.site))
        self.assertIn("--branch main", r.stdout)
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run", "--dir", str(self.site),
                            env_extra={"PAGES_PRODUCTION_BRANCH": "live"})
        self.assertIn("--branch live", r.stdout)

    def test_production_refuses_placeholders_even_in_dry_run(self):
        (self.site / "takedown.html").write_text("<p>Contact: {{TAKEDOWN_CONTACT}}</p>\n")
        for extra in ([], ["--dry-run"]):
            r = self.run_script("--project", "my-site", "--branch", "production", "--dir", str(self.site), *extra)
            self.assertEqual(r.returncode, 1)
            self.assertIn("TAKEDOWN_CONTACT", r.stderr)
            self.assertIn("Fix:", r.stderr)
        self.assertNoDeploy()

    def test_production_of_the_repository_site_needs_its_values(self):
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run")
        self.assertEqual(r.returncode, 1)
        self.assertIn("production needs --site", r.stderr)
        values = self.tmp / "values.json"
        values.write_text('{"apiBase": "https://api.example.org", "turnstileSiteKey": "%s"}' % KEY)
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run", "--site", str(values))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("wrote", r.stdout)
        values.write_text('{"apiBase": "ftp://api.example.org", "turnstileSiteKey": "%s"}' % KEY)
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run", "--site", str(values))
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)
        self.assertNoDeploy()

    def test_staging_allows_placeholders(self):
        (self.site / "takedown.html").write_text("<p>Contact: {{TAKEDOWN_CONTACT}}</p>\n")
        r = self.run_script("--project", "my-site", "--branch", "staging", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 0, r.stderr)

    def set_key(self, value):
        cfg = self.site / "config/site.json"
        cfg.write_text('{"name": "Real name"%s}\n' % ("" if value is None else ', "turnstileSiteKey": "%s"' % value))

    def test_production_refuses_a_missing_off_test_or_malformed_turnstile_site_key(self):
        for value, needle in ((None, "empty"), ("", "empty"), ("off", "off"), ("1x00000000000000000000AA", "test key"), ("2x00000000000000000000AB", "test key"),
                              ("3x00000000000000000000FF", "test key"), ("0xshort", "does not look"), ("abcdefghijklmnopqrstuvwxyz", "does not look")):
            for extra in ([], ["--dry-run"]):
                with self.subTest(key=value, extra=extra):
                    self.set_key(value)
                    r = self.run_script("--project", "my-site", "--branch", "production", "--dir", str(self.site), *extra)
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertIn(needle, r.stderr)
                    self.assertIn("Fix:", r.stderr)
        self.assertNoDeploy()

    def test_staging_does_not_need_a_site_key_and_production_accepts_a_real_one(self):
        self.set_key(None)
        r = self.run_script("--project", "my-site", "--branch", "staging", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.set_key(KEY)
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("site key looks real", r.stdout)
        self.assertNotIn(KEY, r.stdout + r.stderr)

    def test_production_says_which_pages_branch_it_uses_and_how_to_check_it(self):
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run", "--dir", str(self.site))
        self.assertIn("Pages branch: main", r.stdout)
        self.assertIn("Production branch", r.stdout)

    def test_wrangler_is_checked_in_step_1_also_in_a_dry_run(self):
        for extra in ([], ["--dry-run"]):
            r = self.run_script("--project", "my-site", "--branch", "staging", "--dir", str(self.site), *extra, env_extra={"WRANGLER": "/nonexistent/wrangler"})
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("wrangler is not available", r.stderr)
            self.assertIn("Fix:", r.stderr)
            self.assertNotIn("step 2", r.stdout)

    def test_a_wrangler_variable_with_arguments_is_used_for_the_deploy(self):
        shim = self.bin / "wr-shim"
        shim.write_text(f'#!/bin/sh\necho "SHIM $@" >> "{self.called}"\nexit 0\n')
        shim.chmod(0o755)
        node_shim = self.tmp / "shim"
        node_shim.mkdir()
        for tool in ("python3", "node"):
            (node_shim / tool).write_text("#!/bin/sh\nexit 0\n")
            (node_shim / tool).chmod(0o755)
        r = self.run_script("--project", "my-site", "--branch", "staging", "--dir", str(self.site),
                            env_extra={"WRANGLER": f"{shim} --extra", "PATH": f"{node_shim}:{self.bin}:{os.environ['PATH']}"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(self.called.read_text(), r"SHIM --extra pages deploy .* --project-name my-site --branch staging")

    def test_without_a_global_wrangler_npx_no_install_is_used(self):
        shims = self.tmp / "npxbin"
        shims.mkdir()
        (shims / "npx").write_text(f'#!/bin/sh\necho "NPX $@" >> "{self.called}"\nexit 0\n')
        (shims / "npx").chmod(0o755)
        r = self.run_script("--project", "my-site", "--branch", "staging", "--dry-run", "--dir", str(self.site),
                            env_extra={"PATH": f"{shims}:/usr/bin:/bin"})
        if "wrangler: wrangler" in r.stdout:
            self.skipTest("a global wrangler is installed here")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("wrangler: npx --no-install wrangler", r.stdout)
        self.assertIn("NPX --no-install wrangler --version", self.called.read_text())

    def test_production_refuses_placeholders_in_subfolders(self):
        (self.site / "sub").mkdir()
        (self.site / "sub/page.html").write_text("<p>{{NAME}}</p>\n")
        r = self.run_script("--project", "my-site", "--branch", "production", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 1)
        self.assertIn("NAME", r.stderr)

    @unittest.skipUnless(shutil.which("node"), "node is not installed on this machine")
    def test_real_run_reaches_wrangler_with_the_node_tests_step(self):
        """Runs the real steps 3 to 5 (build check, catalogue, node tests) so a bad node --test argument is caught."""
        r = self.run_script("--project", "my-site", "--branch", "staging", "--dir", str(self.site))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("step 5", r.stdout)
        self.assertTrue(self.called.exists())
        self.assertIn("pages deploy", self.called.read_text())

    def test_refusals_end_with_fix_line(self):
        cases = [
            (["--project", "p", "--branch", "preview", "--dry-run"], {}, 2),
            (["--branch", "staging", "--dry-run"], {}, 2),
            (["--project", "Bad Name", "--branch", "staging", "--dry-run"], {}, 2),
            (["--project", "p", "--branch", "staging", "--dry-run", "--bogus"], {}, 2),
            (["--project", "p", "--branch", "staging", "--dry-run"], {"token": None}, 1),
            (["--project", "p", "--branch", "staging", "--dry-run"], {"token": "/nonexistent/token"}, 1),
        ]
        for args, kw, code in cases:
            r = self.run_script(*args, **kw)
            self.assertEqual(r.returncode, code, (args, r.stderr))
            self.assertIn("Fix:", r.stderr, args)
        self.assertNoDeploy()

    def test_token_file_must_be_private_and_not_empty(self):
        self.token.chmod(0o644)
        r = self.run_script("--project", "p", "--branch", "staging", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 1)
        self.assertIn("chmod 600", r.stderr)
        self.token.chmod(0o600)
        self.token.write_text("")
        r = self.run_script("--project", "p", "--branch", "staging", "--dry-run", "--dir", str(self.site))
        self.assertEqual(r.returncode, 1)
        self.assertIn("empty", r.stderr)

    def test_script_is_executable_and_syntax_ok(self):
        self.assertTrue(SCRIPT.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(subprocess.run(["bash", "-n", str(SCRIPT)]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
