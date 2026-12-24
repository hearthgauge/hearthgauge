"""Worker start-up self-check and entry script under ``python3 -I`` (03-api.md 5.2; API-3 acceptance). Engine tests: normal tier."""
import json
import os
import subprocess
import sys
import unittest

from tests.api.helpers import REPO, copy_tree, release_tree, tmpdir

sys.path.insert(0, str(REPO / "tools"))
import api_baseline  # noqa: E402


def run_main(root, *args, timeout=180):
    return subprocess.run([sys.executable, "-I", str(root / "worker" / "worker_main.py"), *args], capture_output=True, text=True, cwd=str(root), timeout=timeout)


class SelfCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()

    def tree(self):
        return copy_tree(self.root)

    def assert_fails(self, root, needle):
        out = run_main(root, "--selfcheck-only")
        self.assertEqual(out.returncode, 78, out.stdout + out.stderr)
        line = out.stdout.strip()
        self.assertEqual(len(line.splitlines()), 1, line)
        self.assertTrue(line.startswith("error "), line)
        self.assertIn("Fix:", line)
        self.assertIn(needle, line)
        return line

    def test_selfcheck_passes_on_the_minimal_tree_under_dash_I(self):
        out = run_main(self.root, "--selfcheck-only")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertRegex(out.stdout.strip(), r"^selfcheck ok engine=[0-9a-f]{16} cache_files=1[89] ms=\d+$")

    def test_no_data_ddobuilder_no_generate_no_builds_in_the_tree(self):
        for p in ("data/ddobuilder", "data/cache/generate", "data/builds"):
            self.assertFalse((self.root / p).exists(), p)

    def test_missing_cache_file_exits_78_with_a_fix_line(self):
        t = self.tree()
        os.unlink(t / "data" / "cache" / "items.json")
        self.assert_fails(t, "items.json is missing")

    def test_empty_cache_file_exits_78(self):
        t = self.tree()
        (t / "data" / "cache" / "feats.json").write_text("")
        self.assert_fails(t, "feats.json is empty")

    def test_data_ddobuilder_present_exits_78(self):
        t = self.tree()
        (t / "data" / "ddobuilder").mkdir()
        self.assert_fails(t, "data/ddobuilder exists")

    def test_rebuild_is_refused_not_attempted(self):
        t = self.tree()
        meta = t / "data" / "cache" / "meta.json"
        d = json.loads(meta.read_text())
        d["version"] = 0                                   # cache_is_fresh() is False: load() would call build()
        meta.write_text(json.dumps(d))
        line = self.assert_fails(t, "rebuild refused")
        self.assertFalse((t / "data" / "ddobuilder").exists())
        # nothing was rebuilt: the file we edited is untouched
        self.assertEqual(json.loads(meta.read_text())["version"], 0)

    def test_engine_version_mismatch_with_release_json_exits_78(self):
        t = self.tree()
        rel = json.loads((t / "RELEASE.json").read_text())
        rel["engine_version"] = "0" * 16
        (t / "RELEASE.json").write_text(json.dumps(rel))
        self.assert_fails(t, "engine_version differs")

    def test_data_version_mismatch_exits_78(self):
        t = self.tree()
        rel = json.loads((t / "RELEASE.json").read_text())
        rel["data_version"] = {"ddobuilder_sha": "other"}
        (t / "RELEASE.json").write_text(json.dumps(rel))
        self.assert_fails(t, "data_version differs")

    def test_missing_release_json_and_missing_fixture_exit_78(self):
        t = self.tree()
        os.unlink(t / "RELEASE.json")
        self.assert_fails(t, "RELEASE.json is missing")
        t2 = self.tree()
        os.unlink(t2 / "health" / "fixture.DDOBuild")
        self.assert_fails(t2, "health fixture is missing")

    def test_works_with_the_tree_read_only(self):
        t = self.tree()
        api_baseline.lock_tree(t)
        self.addCleanup(api_baseline.make_writable, t.parent)
        out = run_main(t, "--selfcheck-only")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(any(p.name == "__pycache__" and not list(p.glob("*.pyc")) for p in t.rglob("__pycache__")))

    def test_describe_prints_what_release_json_needs(self):
        out = run_main(self.root, "--describe")
        self.assertEqual(out.returncode, 0, out.stderr)
        d = json.loads(out.stdout)
        self.assertEqual(set(d), {"engine_version", "data_version", "schema", "scenarios", "engines", "roles"})
        self.assertRegex(d["engine_version"], r"^[0-9a-f]{16}$")
        self.assertEqual(set(d["schema"]), {"report", "compare"})
        self.assertIn("P_reaper", d["scenarios"])
        self.assertIn("handwraps", d["engines"])
        self.assertEqual(d["roles"], ["melee", "ranged", "caster", "tank", "heal"])
        rel = json.loads((self.root / "RELEASE.json").read_text())
        self.assertEqual(rel["engine_version"], d["engine_version"])

    def test_entry_script_imports_under_dash_I_without_cwd_or_pythonpath(self):
        other = tmpdir()
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": "/nonexistent"}
        out = subprocess.run([sys.executable, "-I", str(self.root / "worker" / "worker_main.py"), "--describe"], capture_output=True, text=True, cwd=str(other), env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_missing_spool_argument_is_a_fix_line_not_a_traceback(self):
        out = run_main(self.root)
        self.assertEqual(out.returncode, 78)
        self.assertIn("Fix:", out.stdout)
        self.assertNotIn("Traceback", out.stdout + out.stderr)

    def test_write_guard_blocks_writes_under_the_tree_and_counts_them(self):
        code = (
            "import sys, os; sys.path.insert(0, %r); sys.dont_write_bytecode = True\n"
            "from worker import worker as w\n"
            "g = w.WriteGuard(%r); sys.addaudithook(g); g.armed = True\n"
            "r = []\n"
            "for fn in (lambda: open(%r + '/data/x.txt', 'w'), lambda: os.mkdir(%r + '/newdir'), lambda: os.rename(%r + '/RELEASE.json', '/tmp/x'),\n"
            "           lambda: os.remove(%r + '/RELEASE.json'), lambda: os.chmod(%r + '/RELEASE.json', 0o777)):\n"
            "    try: fn(); r.append('WROTE')\n"
            "    except PermissionError: r.append('blocked')\n"
            "open('/tmp/apitest-outside-ok.txt', 'w').close(); os.unlink('/tmp/apitest-outside-ok.txt')\n"
            "print(r, g.blocked)\n" % ((str(self.root),) * 7))
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=str(self.root))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "['blocked', 'blocked', 'blocked', 'blocked', 'blocked'] 5")
        self.assertTrue((self.root / "RELEASE.json").exists())

    def test_write_guard_blocks_chown_and_xattr(self):
        code = (
            "import sys, os; sys.path.insert(0, %r); sys.dont_write_bytecode = True\n"
            "from worker import worker as w\n"
            "g = w.WriteGuard(%r); sys.addaudithook(g); g.armed = True\n"
            "r = []\n"
            "R = %r\n"
            "for fn in (lambda: os.chown(R + '/RELEASE.json', -1, -1), lambda: os.lchown(R + '/RELEASE.json', -1, -1),\n"
            "           lambda: os.setxattr(R + '/RELEASE.json', 'user.x', b'1'), lambda: os.removexattr(R + '/RELEASE.json', 'user.x')):\n"
            "    try: fn(); r.append('WROTE')\n"
            "    except PermissionError: r.append('blocked')\n"
            "    except (OSError, AttributeError): r.append('error')\n"
            "print(r, g.blocked)\n" % ((str(self.root),) * 3))
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=str(self.root))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "['blocked', 'blocked', 'blocked', 'blocked'] 4")


if __name__ == "__main__":
    unittest.main()
