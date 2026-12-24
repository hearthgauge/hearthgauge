"""Tests of tools/update_data.py and data/DATA-VERSION.json (milestone M0 of the app, option A).

Run: python3 tools/run_tests.py --modules test_update_data
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import update_data as U  # noqa: E402

SHA_A = "a" * 40
SHA_B = "b" * 40
URL = "https://www.ddo.com/update-notes/ddo-update-%s-release-notes"


def ledger(*rows) -> str:
    return json.dumps({"schema": 1, "updates": [
        {"number": n, "date": d, "notes_url": URL % n.replace(".", "-"), "note": "t"} for n, d in rows]})


LEDGER = ledger(("82", "2026-10-14"), ("82.0.1", "2026-10-16"))


def make_root(tmp: Path, sha: str = SHA_A, updates: str = LEDGER) -> Path:
    """A tree with no private notes at all: the script must work on it (public tree)."""
    (tmp / "tools").mkdir()
    (tmp / "data").mkdir()
    (tmp / "tools" / "ddobuilder.sha").write_text(sha + "\n", encoding="utf-8")
    (tmp / "data" / "game-updates.json").write_text(updates, encoding="utf-8")
    return tmp


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class RepoVersionFile(unittest.TestCase):
    """The committed file of this checkout."""

    def test_file_is_read_and_complete(self):
        v = U.read_version(ROOT)
        for k in U.KEYS:
            self.assertIn(k, v)
        self.assertEqual(v["schema"], U.SCHEMA)

    def test_in_sync_with_pin_and_ledger(self):
        v = U.read_version(ROOT)
        self.assertEqual(v["ddobuilder_sha"], (ROOT / "tools" / "ddobuilder.sha").read_text().strip(),
                         "data/DATA-VERSION.json is stale. Fix: python3 tools/update_data.py --refresh-version")
        entry = {e["number"]: e for e in U.freshness.load_updates(ROOT)}[v["game_update"]]
        self.assertEqual(v["game_update_date"], U.display_date(entry["date"]))


class VersionFile(unittest.TestCase):
    def test_build_reads_sha_and_ledger(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            v = U.write_version(root, today="2026-01-02", game_update="82.0.1")
            self.assertEqual(v, {"schema": 1, "ddobuilder_sha": SHA_A, "game_update": "82.0.1",
                                 "game_update_date": "16/10/2026", "refreshed_on": "2026-01-02"})
            self.assertEqual(U.read_version(root), v)

    def test_game_update_resolution_order(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t), updates=ledger(("82", "2026-10-14"), ("82.0.1", "2026-10-16"), ("83", "2026-12-01")))
            U.write_version(root, today="2026-01-02", game_update="82.0.1")
            # same SHA: the stamp already in the file is kept, a newer ledger entry does not move it
            v = U.write_version(root, today="2026-12-02")
            self.assertEqual((v["game_update"], v["game_update_date"]), ("82.0.1", "16/10/2026"))
            # new SHA: the latest entry on or before the Builder commit date
            (root / "tools" / "ddobuilder.sha").write_text(SHA_B + "\n")
            v = U.write_version(root, today="2026-12-02", on_or_before="2026-10-15")
            self.assertEqual((v["ddobuilder_sha"], v["game_update"]), (SHA_B, "82"))
            (root / "tools" / "ddobuilder.sha").write_text("c" * 40 + "\n")
            v = U.write_version(root, today="2026-12-02", on_or_before="2026-12-01")
            self.assertEqual((v["game_update"], v["game_update_date"]), ("83", "01/12/2026"))
            # explicit flag wins
            v = U.write_version(root, today="2026-12-02", game_update="82", on_or_before="2026-12-01")
            self.assertEqual(v["game_update"], "82")

    def test_never_guesses_and_never_reads_private_notes(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            self.assertFalse((root / "knowledge").exists())
            with self.assertRaises(U.UpdateError) as c:  # no stamp, no commit date, no flag
                U.build_version(root)
            self.assertIn("--game-update", str(c.exception))
            with self.assertRaises(U.UpdateError) as c:  # entry absent from the ledger
                U.build_version(root, game_update="99")
            self.assertIn("Fix:", str(c.exception))

    def test_errors_end_with_a_fix_sentence(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t), updates="{not json")
            with self.assertRaises(U.UpdateError) as c:
                U.build_version(root)
            self.assertIn("Fix:", str(c.exception))
            with self.assertRaises(U.UpdateError) as c:
                U.read_version(root)  # no file yet
            self.assertIn("Fix:", str(c.exception))
            (root / U.VERSION_REL).write_text("{not json")
            with self.assertRaises(U.UpdateError):
                U.read_version(root)
            (root / U.VERSION_REL).write_text(json.dumps({"schema": 1, "ddobuilder_sha": "short"}))
            with self.assertRaises(U.UpdateError):
                U.read_version(root)

    def test_bad_pin_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t), sha="zzz")
            with self.assertRaises(U.UpdateError):
                U.read_pinned_sha(root)


class Drift(unittest.TestCase):
    def test_only_changed_kinds(self):
        self.assertEqual(U.drift({"feats": 10, "items": 5}, {"feats": 12, "items": 5, "spells": 3}),
                         {"feats": [10, 12], "spells": [None, 3]})
        self.assertEqual(U.drift({"a": 1}, {"a": 1}), {})


class Plan(unittest.TestCase):
    def test_steps_in_order_and_gearsets_opt_in(self):
        steps = U.plan(SHA_B)
        nums = [s["step"] for s in steps]
        self.assertEqual(nums, sorted(nums))
        self.assertEqual(set(nums), {2, 3, 4, 5, 6})
        flat = " ".join(" ".join(s["cmd"]) for s in steps if s["cmd"])
        for private in ("classify_item_sources", "--check-table", "--audit-kb"):  # corpus steps are opt-in
            self.assertNotIn(private, flat)
            self.assertIn(private, " ".join(" ".join(s["cmd"]) for s in U.plan(SHA_B, with_corpus=True) if s["cmd"]))
        self.assertTrue(any(SHA_B in s["cmd"] for s in steps if s["cmd"]))
        self.assertFalse(any(s["cmd"] and "gen_gearsets.py" in " ".join(s["cmd"]) for s in steps))
        self.assertTrue(any(s["cmd"] and "gen_gearsets.py" in " ".join(s["cmd"]) for s in U.plan(SHA_B, True)))
        self.assertEqual(steps[-1]["title"], "rewrite data/DATA-VERSION.json")  # the version is refreshed last


class DryRun(unittest.TestCase):
    def test_dry_run_changes_nothing_and_prints_the_plan(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            U.write_version(root, today="2026-01-02", game_update="82.0.1")
            before = snapshot(root)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = U.main(["--dry-run", "--sha", SHA_B, "--root", str(root)])
            self.assertEqual(rc, 0)
            self.assertEqual(snapshot(root), before)  # no file written, pin included
            text = out.getvalue()
            self.assertIn("DRY RUN", text)
            self.assertIn(SHA_B, text)
            self.assertIn("ddoengine.cache --force", text)
            self.assertIn("Steps 7 to 10 stay manual", text)

    def test_dry_run_previews_the_version_of_the_requested_sha(self):
        """Engine loop 86: ``--dry-run --sha X`` printed the pinned SHA in ``Would write``, not X."""
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            out = io.StringIO()
            with redirect_stdout(out):
                rc = U.main(["--dry-run", "--sha", SHA_B, "--game-update", "82.0.1", "--root", str(root)])
            self.assertEqual(rc, 0)
            would = [ln for ln in out.getvalue().splitlines() if ln.startswith("Would write")]
            self.assertEqual(len(would), 1)
            self.assertIn(SHA_B, would[0])
            self.assertNotIn(SHA_A, would[0])

    def test_dry_run_as_a_command_on_the_real_checkout(self):
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "update_data.py"), "--dry-run"],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(U.read_pinned_sha(ROOT), r.stdout)

    def test_no_target_is_a_usage_error(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                rc = U.main(["--root", str(root)])
            self.assertEqual(rc, 2)
            self.assertIn("Fix:", err.getvalue())

    def test_malformed_sha_refused(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                rc = U.main(["--sha", "abc", "--dry-run", "--root", str(root)])
            self.assertEqual(rc, 2)


class FailureLeavesVersionAlone(unittest.TestCase):
    def test_failing_fetch_stops_before_pin_and_version(self):
        """data/ddobuilder is not a git repository here: step 2 fails, so neither the pin nor the version file moves."""
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            (root / "data" / "ddobuilder").mkdir()
            U.write_version(root, today="2026-01-02", game_update="82.0.1")
            before = snapshot(root)
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                rc = U.main(["--sha", SHA_B, "--root", str(root)])
            self.assertEqual(rc, 2)
            self.assertIn("Fix:", err.getvalue())
            self.assertEqual(snapshot(root), before)


class Loop109(unittest.TestCase):
    """Engine loop 109: the commit-date branch was unreachable from --refresh-version / --dry-run, and the pin moved before the rebuild."""

    def _root_with_old_version(self, t):
        root = make_root(Path(t))
        U.write_version(root, today="2026-01-02", game_update="82")    # version file at SHA_A
        (root / "tools" / "ddobuilder.sha").write_text(SHA_B + "\n", encoding="utf-8")   # pin moved to another commit
        return root

    def test_refresh_version_uses_the_commit_date(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._root_with_old_version(t)
            with mock.patch.object(U, "commit_date", return_value="2026-10-15"), redirect_stdout(io.StringIO()):
                rc = U.main(["--refresh-version", "--root", str(root)])
            self.assertEqual(rc, 0)       # was exit 2 "cannot tell which game update"
            v = json.loads((root / U.VERSION_REL).read_text(encoding="utf-8"))
            self.assertEqual((v["ddobuilder_sha"], v["game_update"]), (SHA_B, "82"))

    def test_dry_run_previews_the_commit_date_branch(self):
        with tempfile.TemporaryDirectory() as t:
            root = self._root_with_old_version(t)
            out = io.StringIO()
            with mock.patch.object(U, "commit_date", return_value="2026-10-15"), redirect_stdout(out):
                self.assertEqual(U.main(["--dry-run", "--root", str(root)]), 0)
            self.assertIn("Would write:", out.getvalue())
            self.assertNotIn("Would stop", out.getvalue())

    def test_failing_rebuild_leaves_the_pin_alone(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            U.write_version(root, today="2026-01-02", game_update="82")
            before = snapshot(root)
            calls = []

            def fake_run(cmd, **kw):
                calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 1 if "ddoengine.cache" in cmd else 0)

            err = io.StringIO()
            with mock.patch.object(U.subprocess, "run", fake_run), redirect_stderr(err), redirect_stdout(io.StringIO()):
                rc = U.main(["--sha", SHA_B, "--game-update", "82", "--root", str(root)])
            self.assertEqual(rc, 2)
            self.assertTrue(any("ddoengine.cache" in c for c in calls))
            self.assertEqual(snapshot(root), before)      # pin and version file untouched
            self.assertIn("ddobuilder.sha", err.getvalue())

    def test_successful_run_writes_pin_and_version_last(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t))
            U.write_version(root, today="2026-01-02", game_update="82")
            seen = []

            def fake_run(cmd, **kw):
                seen.append((root / "tools" / "ddobuilder.sha").read_text().strip())
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with mock.patch.object(U.subprocess, "run", fake_run), redirect_stdout(io.StringIO()):
                res = U.run_plan(SHA_B, False, root, today="2026-01-03", game_update="82")
            self.assertEqual(set(seen), {SHA_A})          # every step ran against the old pin
            self.assertEqual((root / "tools" / "ddobuilder.sha").read_text().strip(), SHA_B)
            self.assertEqual(res["version"]["ddobuilder_sha"], SHA_B)


if __name__ == "__main__":
    unittest.main()
