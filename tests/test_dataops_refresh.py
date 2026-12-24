"""Tests of tools/dataops/refresh.py on a stub tree (no network, no engine, no subprocess to the real repository).

Run: python3 -m unittest tests.test_dataops_refresh
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "dataops"))

import refresh as R  # noqa: E402

SHA_A, SHA_B = "a" * 40, "b" * 40
URL = "https://www.ddo.com/update-notes/ddo-update-%s-release-notes"
LEDGER = {"schema": 1, "updates": [{"number": n, "date": d, "notes_url": URL % n.replace(".", "-"), "note": "t"}
                                   for n, d in (("82", "2026-10-14"), ("82.0.1", "2026-10-16"), ("82.1", "2026-11-04"))]}
COUNTS = {"feats": 1000, "items": 8000, "spells": 700}


def write(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj, indent=1, sort_keys=True), encoding="utf-8")


def make_tree(tmp: Path) -> Path:
    write(tmp / "tools" / "ddobuilder.sha", SHA_A + "\n")
    write(tmp / "data" / "game-updates.json", LEDGER)
    write(tmp / "data" / "DATA-VERSION.json", {"schema": 1, "ddobuilder_sha": SHA_A, "game_update": "82.0.1", "game_update_date": "16/10/2026", "refreshed_on": "2026-11-01"})
    write(tmp / "data" / "cache" / "meta.json", {"counts": dict(COUNTS)})
    write(tmp / "data" / "cache" / "spells.json", {"Cure Light Wounds": {"level_by_class": {"Cleric": -1, "Bard": 1}}})
    write(tmp / "data" / "actives" / "parsed_actives.json", {"rows": [1, 2, 3]})
    write(tmp / "data" / "spells" / "spells.json", [1, 2])
    write(tmp / "data" / "spells" / "slas.json", [1])
    write(tmp / "data" / "sustain" / "sources.json", {"spells": {"Cure Light Wounds": {"by_class": {"Cleric": {"slot_level": 1}, "Bard": {"slot_level": 1}}}}})
    return tmp


class Fake:
    """A runner that plays the commands of the pipeline against the stub tree."""

    def __init__(self, root: Path, new_counts=None, fail=None, empty_table=None, suite_rc=0):
        self.root, self.new_counts, self.fail, self.empty_table, self.suite_rc = root, new_counts or dict(COUNTS), fail, empty_table, suite_rc
        self.calls = []

    def __call__(self, argv, timeout=None):
        self.calls.append(list(argv))
        a = " ".join(argv)
        rc, out = 0, ""
        if self.fail and self.fail in a:
            return subprocess.CompletedProcess(argv, 1, "", "boom")
        if "ddoengine.cache" in a:
            write(self.root / "data" / "cache" / "meta.json", {"counts": self.new_counts})
        elif "ddoengine.actives" in a:
            write(self.root / "data" / "actives" / "parsed_actives.json", {"rows": [] if self.empty_table == "actives" else [1, 2, 3, 4]})
        elif "ddoengine.spells" in a:
            write(self.root / "data" / "spells" / "spells.json", [1, 2, 3])
            write(self.root / "data" / "spells" / "slas.json", [1, 2])
        elif "make_sustain.py" in a:
            write(self.root / "data" / "sustain" / "sources.json", {"spells": {"Cure Light Wounds": {}, "Heal": {}}})
        elif "run_tests.py" in a:
            rc = self.suite_rc
        return subprocess.CompletedProcess(argv, rc, out, "")


def hooks(claims_event=False):
    return {"smoke": lambda root: [],
            "behaviour": lambda root, out: {"rows": [{"fixture": "f1", "band_before": 5, "band_after": 5 if not claims_event else 6, "index_before": 1.0, "index_after": 1.1}],
                                            "claims_event": claims_event}}


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_text(encoding="utf-8") for p in sorted(root.rglob("*")) if p.is_file() and "build" not in p.relative_to(root).parts}


def run_pipeline(root, sha=SHA_A, fake=None, today="2026-11-21", game_update=None, h=None, **kw):
    fake = fake or Fake(root)
    p = R.Pipeline(root, sha, run=fake, hooks=h or hooks(), today=today, game_update=game_update, allow_dirty=True, **kw)
    with redirect_stdout(io.StringIO()):
        return p, p.execute(), fake


class TestHelpers(unittest.TestCase):
    def test_count_drift(self):
        self.assertEqual(R.count_drift_problems({"a": 100, "b": 10}, {"a": 96, "b": 12, "c": 5}), [])
        self.assertTrue(R.count_drift_problems({"a": 100}, {"a": 0}))
        self.assertTrue(R.count_drift_problems({"a": 100}, {}))
        self.assertTrue(R.count_drift_problems({"a": 100}, {"a": 94}))
        self.assertEqual(R.count_drift_problems({"a": 100}, {"a": 95}), [])

    def test_sustain_stale_compares_the_file_with_the_generator(self):
        import make_sustain as MS
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "data" / "cache").mkdir(parents=True)
            for n in ("spells.json", "classes.json"):
                (root / "data" / "cache" / n).write_bytes((ROOT / "data" / "cache" / n).read_bytes())
            self.assertEqual(R.sustain_stale(root), ["data/sustain/sources.json is missing"])
            out = root / "data" / "sustain" / "sources.json"
            out.parent.mkdir(parents=True)
            out.write_text(MS.render(MS.build(root / "data" / "cache")), encoding="utf-8")
            self.assertEqual(R.sustain_stale(root), [])
            out.write_text(out.read_text(encoding="utf-8").replace('"slot_level": 1', '"slot_level": 9', 1), encoding="utf-8")
            self.assertTrue(any("differs" in m for m in R.sustain_stale(root)))
            (root / "data" / "cache" / "spells.json").write_text("{}", encoding="utf-8")
            self.assertTrue(any("cannot be rebuilt" in m for m in R.sustain_stale(root)))

    def test_derived_table_guard_catches_a_hand_edit(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            rebuilt = {"data/actives/parsed_actives.json": {"rows": [1, 2, 3]}, "data/spells/spells.json": [1, 2], "data/spells/slas.json": [1]}
            self.assertEqual(R.derived_table_diffs(root, rebuilt), [])
            write(root / "data" / "spells" / "spells.json", [1, 2, 99])                 # edited by hand
            self.assertEqual(R.derived_table_diffs(root, rebuilt), ["data/spells/spells.json: differs from a rebuild of the current cache"])
            rebuilt["data/spells/new.json"] = [1]
            self.assertTrue(any("missing" in m for m in R.derived_table_diffs(root, rebuilt)))

    def test_guard_notices_a_cache_change_without_a_rebuild(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            rebuilt_from_new_cache = {"data/actives/parsed_actives.json": {"rows": [1, 2, 3, 4]}}
            self.assertEqual(len(R.derived_table_diffs(root, rebuilt_from_new_cache)), 1)

    def test_table_rows(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            self.assertEqual(R.table_rows(root / "data/actives/parsed_actives.json"), 3)
            self.assertEqual(R.table_rows(root / "data/spells/spells.json"), 2)
            self.assertEqual(R.table_rows(root / "data/sustain/sources.json"), 1)
            self.assertIsNone(R.table_rows(root / "nope.json"))

    def test_status_labels(self):
        self.assertEqual(R.status_of(None, []), "GREEN")
        self.assertTrue(R.status_of(None, ["x"]).startswith("AMBER"))
        self.assertTrue(R.status_of("R3 Rebuild cache", []).startswith("RED"))


class TestDryRun(unittest.TestCase):
    def test_prints_thirteen_steps_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            before = snapshot(root)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = R.main(["--dry-run", "--root", str(root)])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            for sid, _ in R.STEPS:
                self.assertIn(f" {sid} ", out)
            self.assertEqual(len(R.STEPS), 13)
            self.assertEqual(snapshot(root), before)
            self.assertFalse((root / "build").exists())

    def test_bad_sha_and_missing_target_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            self.assertEqual(R.main(["--sha", "xyz", "--root", str(root)]), 2)
            self.assertEqual(R.main(["--root", str(root)]), 2)


class TestPipeline(unittest.TestCase):
    def test_green_on_the_fake_tree_and_report_is_written(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, fake = run_pipeline(root, game_update="82.0.1", with_corpus=True)
            self.assertNotIn("failed", st)
            rep = (root / "build" / "refresh" / SHA_A[:7] / "refresh-report.md").read_text(encoding="utf-8")
            for h in ("## Counts", "## Derived tables", "## Behaviour on fixtures", "## Reference builds moved", "## Needs a human", "## Checklist", "## Time"):
                self.assertIn(h, rep)
            self.assertIn("Step 9, no recalibration", rep)
            self.assertTrue((root / "build" / "refresh" / SHA_A[:7] / "changelog-draft.md").exists())
            self.assertTrue(any("make_sustain.py" in " ".join(c) for c in fake.calls))     # the sustain table is regenerated in R4
            self.assertFalse(any("sustain" in n for n in st["needs_human"]))            # and no longer reported as hand work
            self.assertEqual(st["tables"]["data/sustain/sources.json"], [1, 2])
            self.assertEqual(len(st["timings"]), 13)

    def test_idempotent_apart_from_refreshed_on(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            run_pipeline(root, today="2026-11-20", game_update="82.0.1")
            s1 = snapshot(root)
            run_pipeline(root, today="2026-11-22", game_update="82.0.1")
            s2 = snapshot(root)
            changed = [k for k in s1 if s1[k] != s2[k]]
            self.assertEqual(changed, ["data/DATA-VERSION.json"])
            self.assertEqual(json.loads(s2["data/DATA-VERSION.json"])["refreshed_on"], "2026-11-22")
            a, b = json.loads(s1["data/DATA-VERSION.json"]), json.loads(s2["data/DATA-VERSION.json"])
            a.pop("refreshed_on"); b.pop("refreshed_on")
            self.assertEqual(a, b)

    def test_derived_tables_are_rebuilt_from_the_cache(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, _ = run_pipeline(root, game_update="82.0.1")
            self.assertEqual(st["tables"]["data/actives/parsed_actives.json"], [3, 4])
            self.assertEqual(st["tables"]["data/spells/spells.json"], [2, 3])

    def test_zero_count_kind_fails_r3_with_a_fix_line_and_keeps_the_version(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            version = (root / "data" / "DATA-VERSION.json").read_text()
            p, st, fake = run_pipeline(root, fake=Fake(root, new_counts=dict(COUNTS, feats=0)), game_update="82.0.1")
            self.assertEqual(st["failed"], "R3 Rebuild cache")
            self.assertIn("Fix:", st["failure"])
            self.assertIn("feats: 1000 -> 0", st["failure"])
            self.assertEqual((root / "data" / "DATA-VERSION.json").read_text(), version)
            self.assertIn("RED (failed at R3 Rebuild cache)", (root / "build" / "refresh" / SHA_A[:7] / "refresh-report.md").read_text())
            self.assertFalse(any("ddoengine.actives" in " ".join(c) for c in fake.calls))      # stopped before R4

    def test_table_builder_failure_stops_at_r4(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, fake = run_pipeline(root, fake=Fake(root, fail="ddoengine.spells"), game_update="82.0.1")
            self.assertEqual(st["failed"], "R4 Derived tables")
            self.assertIn("Fix:", st["failure"])
            self.assertEqual([t[0] for t in st["timings"]], ["R1", "R2", "R3", "R4"])
            self.assertFalse(any("run_tests" in " ".join(c) for c in fake.calls))

    def test_empty_table_after_its_builder_fails_r4(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, _ = run_pipeline(root, fake=Fake(root, empty_table="actives"), game_update="82.0.1")
            self.assertEqual(st["failed"], "R4 Derived tables")
            self.assertIn("no rows", st["failure"])

    def test_dirty_tree_fails_r1(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))

            class Dirty(Fake):
                def __call__(self, argv, timeout=None):
                    if argv[:2] == ["git", "status"]:
                        return subprocess.CompletedProcess(argv, 0, " M data/x.json\n", "")
                    return super().__call__(argv, timeout)
            p = R.Pipeline(root, SHA_A, run=Dirty(root), hooks=hooks(), today="2026-11-21")
            with redirect_stdout(io.StringIO()):
                st = p.execute()
            self.assertEqual(st["failed"], "R1 Preconditions")
            self.assertIn("Fix:", st["failure"])

    def test_new_sha_without_a_resolvable_update_stops_at_r6(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, _ = run_pipeline(root, sha=SHA_B)          # no commit date available, no --game-update
            self.assertEqual(st["failed"], "R6 Version stamp")
            self.assertIn("Fix:", st["failure"])
            self.assertEqual((root / "tools" / "ddobuilder.sha").read_text().strip(), SHA_B)

    def test_new_sha_with_game_update_stamps_it_and_flags_the_ledger_gap(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, _ = run_pipeline(root, sha=SHA_B, game_update="82.0.1")
            self.assertNotIn("failed", st)
            self.assertEqual(json.loads((root / "data" / "DATA-VERSION.json").read_text())["ddobuilder_sha"], SHA_B)
            self.assertTrue(any("game update unconfirmed" in n and "82.1" in n for n in st["needs_human"]))

    def test_claims_event_is_labelled_and_reported(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, _ = run_pipeline(root, game_update="82.0.1", h=hooks(claims_event=True))
            self.assertTrue(st["claims_event"])
            rep = (root / "build" / "refresh" / SHA_A[:7] / "refresh-report.md").read_text()
            self.assertIn("CLAIMS EVENT", rep)
            self.assertIn("AMBER", rep)
            self.assertIn("claims-event", " ".join(st["needs_human"]))

    def test_no_fetch_runs_r3_on_without_git_and_takes_the_commit_date_from_the_fetch_step(self):
        """The unattended cycle splits the refresh: the fetch part (R1, R2) runs where .git is; the rest runs on a machine that has none."""
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            (root / "tools" / "ddobuilder.sha").write_text(SHA_B + "\n")                    # the fetch part pinned the new commit
            out = root / "build" / "refresh" / SHA_B[:7]
            write(out / "builder-commit-date.txt", "2026-11-05\n")                           # and left its date: the copy has no .git to ask
            fake = Fake(root)
            p = R.Pipeline(root, SHA_B, run=fake, hooks=hooks(), today="2026-11-21", allow_dirty=True, no_fetch=True)
            with redirect_stdout(io.StringIO()):
                st = p.execute()
            self.assertNotIn("failed", st)
            self.assertFalse(any(c[:2] == ["git", "status"] or "fetch" in c or "checkout" in c for c in fake.calls))
            v = json.loads((root / "data" / "DATA-VERSION.json").read_text())
            self.assertEqual((v["ddobuilder_sha"], v["game_update"]), (SHA_B, "82.1"))        # 2026-11-05 is on or after the 82.1 entry of 2026-11-04

    def test_no_fetch_refuses_a_tree_that_was_not_pinned_by_the_fetch_part(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))                                                         # the pin still says SHA_A
            p = R.Pipeline(root, SHA_B, run=Fake(root), hooks=hooks(), today="2026-11-21", allow_dirty=True, no_fetch=True)
            with redirect_stdout(io.StringIO()):
                st = p.execute()
            self.assertEqual(st["failed"], "R2 Fetch and pin")
            self.assertIn("Fix:", st["failure"])

    def test_failing_suite_stops_at_r7(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, _ = run_pipeline(root, fake=Fake(root, suite_rc=1), game_update="82.0.1")
            self.assertEqual(st["failed"], "R7 Public suite")

    def test_skip_suite_is_listed_for_a_human(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, fake = run_pipeline(root, game_update="82.0.1", skip_suite=True)
            self.assertTrue(any("suite was skipped" in n for n in st["needs_human"]))
            self.assertFalse(any("run_tests" in " ".join(c) for c in fake.calls))

    def test_smoke_problem_fails_r8(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            h = hooks(); h["smoke"] = lambda r: ["synthetic-melee.DDOBuild: $.x: expected string"]
            p, st, _ = run_pipeline(root, game_update="82.0.1", h=h)
            self.assertEqual(st["failed"], "R8 Fixture smoke")

    def test_report_only_rebuilds_the_report_from_state(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, _ = run_pipeline(root, game_update="82.0.1")
            rp = root / "build" / "refresh" / SHA_A[:7] / "refresh-report.md"
            rp.unlink()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(R.main(["--report-only", str(rp.parent)]), 0)
            self.assertIn("# Data refresh: DDO Builder aaaaaaa", rp.read_text())

    def test_changelog_draft_has_the_sections(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_tree(Path(d))
            p, st, _ = run_pipeline(root, fake=Fake(root, new_counts=dict(COUNTS, feats=1010)), game_update="82.0.1")
            draft = (root / "build" / "refresh" / SHA_A[:7] / "changelog-draft.md").read_text()
            for h in ("### Numbers that moved", "### Data", "### App", "### Fixed wrong numbers", "### Known issues"):
                self.assertIn(h, draft)
            self.assertIn("feats: 1000 -> 1010", draft)


class TestNoImportSideEffects(unittest.TestCase):
    def test_module_has_no_import_time_writes_or_network(self):
        src = (ROOT / "tools" / "dataops" / "refresh.py").read_text(encoding="utf-8")
        self.assertNotIn("urlopen", src)
        self.assertNotIn("requests", src)


if __name__ == "__main__":
    unittest.main()
