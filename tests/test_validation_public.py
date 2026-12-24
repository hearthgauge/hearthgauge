"""Tests of the public validation data: V-test mapping (VALIDATION-2), survivability match (VALIDATION-17), band coverage and
the public scan of the new directories.

Run: python3 -m unittest tests.test_validation_public
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "validation"))

import build_public as bp  # noqa: E402
import video_match as vm  # noqa: E402

VAL = json.loads((ROOT / "validation" / "public" / "validation.json").read_text(encoding="utf-8"))


class TestVTests(unittest.TestCase):
    def test_every_v_test_appears_exactly_once(self):
        ids = [r["id"] for r in VAL["v_tests"]]
        self.assertEqual(sorted(ids, key=lambda s: int(s[1:])), [f"V{i}" for i in range(1, 14)])
        self.assertEqual(len(ids), len(set(ids)))

    def test_all_are_leveling_only_and_none_is_on_a_v1_screen(self):
        for r in VAL["v_tests"]:
            self.assertEqual(r["screen"], "labs_leveling")
            self.assertEqual(r["label"], "leveling only")
            self.assertNotIn(r["screen"], bp.NOT_ON_V1_SCREENS)
        for row in VAL["screen_map"]:
            if row["screen"].split(":")[0] in ("Verdict", "Reaper solo band", "What-if compare", "Rule and red-flag check"):
                self.assertEqual(row["v_tests"], [], row["screen"])

    def test_only_v2_and_v6_are_method_page_exhibits(self):
        self.assertEqual([r["id"] for r in VAL["v_tests"] if r["method_page_exhibit"]], ["V2", "V6"])

    def test_verdicts_match_the_recorded_run(self):
        v = {r["id"]: r["verdict"] for r in VAL["v_tests"]}
        self.assertEqual({k for k, x in v.items() if x == "fail"}, {"V5", "V7", "V11"})
        self.assertEqual({k for k, x in v.items() if x == "pass"}, {"V2", "V6", "V12"})
        self.assertEqual({k for k, x in v.items() if x == "not-run"}, {"V10", "V13"})
        self.assertEqual(v["V1"], "underpowered")

    def test_page_section_lists_every_test(self):
        md = (ROOT / "validation" / "public" / "validation.en.md").read_text(encoding="utf-8")
        for i in range(1, 14):
            self.assertEqual(md.count(f"| V{i} |"), 1, f"V{i}")

    def test_sources_are_ids_not_paths(self):
        for s in VAL["sources"]:
            self.assertTrue(s.startswith("src#"))
        for r in VAL["v_tests"]:
            self.assertTrue(r["source"].startswith("src#"))


class TestSurvivabilityMatch(unittest.TestCase):
    ROWS = [
        {"case": "z-vid", "quality": "partial", "stat": "hp", "status": "pass", "declared": 100, "model": 101, "rel_err": 0.01},
        {"case": "z-vid", "quality": "partial", "stat": "ac", "status": "fail", "declared": 300, "model": 250, "rel_err": -0.16},
        {"case": "a-vid", "quality": "skeleton", "stat": "hp", "status": "fail", "declared": 100, "model": 50, "rel_err": -0.5},
        {"case": "a-vid", "quality": "skeleton", "stat": "save_fort", "status": "info", "declared": 10, "model": 8, "rel_err": None},
        {"case": "a-vid", "quality": "skeleton", "stat": "save_will", "status": "pass", "declared": 10, "model": 10, "rel_err": 0},
        {"case": "a-vid", "quality": "skeleton", "stat": "str", "status": "pass", "declared": 10, "model": 10, "rel_err": 0},
    ]

    def test_counts_exclude_info_and_other_stats(self):
        s = vm.summarise([dict(r, split="s") for r in self.ROWS])
        self.assertEqual(s["groups"]["hp"], dict(s["groups"]["hp"], k=1, m=2))
        self.assertEqual((s["groups"]["ac"]["k"], s["groups"]["ac"]["m"]), (0, 1))
        self.assertEqual((s["groups"]["saves"]["k"], s["groups"]["saves"]["m"], s["groups"]["saves"]["info_not_comparable"]), (1, 1, 1))
        self.assertEqual((s["overall"]["k"], s["overall"]["m"]), (2, 4))
        self.assertEqual(len(s["rows"]), 5)           # str is not a survivability stat

    def test_cases_are_anonymised_in_sorted_order(self):
        s = vm.summarise([dict(r, split="s") for r in self.ROWS])
        self.assertEqual(sorted({r["case"] for r in s["rows"]}), ["C001", "C002"])
        self.assertNotIn("vid", json.dumps(s["rows"]))

    def test_summary_tells_exact_from_tolerant_scoring(self):
        rows = [dict(self.ROWS[0], rel_err=0.0), dict(self.ROWS[0], rel_err=-0.04, status="fail"),
                dict(self.ROWS[0], rel_err=-0.5, status="fail")]
        s = vm.summarise([dict(r, split="s") for r in rows])
        hp = s["groups"]["hp"]
        self.assertEqual((hp["k"], hp["m"], hp["exact_match"], hp["within_5pct_any_status"]), (1, 3, 1, 2))
        self.assertIn("exact", s["tolerances_note"])
        self.assertIn("scored exact", s["doc"])

    def test_bar_is_not_met_below_ninety_percent(self):
        s = vm.summarise([dict(r, split="s") for r in self.ROWS])
        self.assertFalse(s["bar"]["met"])
        ok = [dict(self.ROWS[0], split="s")]
        self.assertTrue(vm.summarise(ok)["bar"]["met"])

    def test_published_numbers_are_consistent_with_their_rows(self):
        s = VAL["survivability_match"]
        k = sum(1 for r in s["rows"] if r["status"] == "pass")
        m = sum(1 for r in s["rows"] if r["status"] in ("pass", "fail"))
        self.assertEqual((s["overall"]["k"], s["overall"]["m"]), (k, m))
        self.assertEqual(sum(g["k"] for g in s["groups"].values()), k)
        self.assertEqual(sum(g["m"] for g in s["groups"].values()), m)
        self.assertEqual(sum(g["k"] for g in s["by_split"].values()), k)

    def test_published_rows_hold_no_video_identity(self):
        text = json.dumps(VAL["survivability_match"]["rows"])
        self.assertNotIn("yt-", text)
        self.assertNotIn("http", text)

    def test_claims_registry_carries_the_same_numbers_and_stays_closed(self):
        reg = json.loads((ROOT / "validation" / "claims.json").read_text(encoding="utf-8"))
        o = VAL["survivability_match"]["overall"]
        self.assertEqual(reg["claims"]["C-SURV"]["values"], {"k": o["k"], "m": o["m"]})
        self.assertFalse(reg["claims"]["C-SURV"]["allowed"])
        self.assertFalse(reg["claims"]["C-SWAP-DIRECTION"]["allowed"])


class TestRankSection(unittest.TestCase):
    def test_not_run_and_shortfall_recorded(self):
        r = VAL["rank_agreement"]
        self.assertEqual(r["status"], "not_run")
        self.assertEqual(r["manifest"]["units"], 9)
        self.assertEqual(r["manifest"]["primary_units"], 3)
        self.assertEqual(r["shortfall"], {"clean_units": 5, "pairs": 17})

    def test_band_coverage_is_published_with_its_limits(self):
        c = VAL["rank_agreement"]["band_coverage"]
        self.assertEqual(c["tolerance_skulls"], 3)
        self.assertLessEqual(c["clean_units"]["inside_band"], c["clean_units"]["units"])
        self.assertIn("in-sample", c["note"])

    def test_swap_record_is_empty_not_invented(self):
        s = VAL["swap_record"]
        self.assertEqual(s["status"], "source_missing")
        self.assertIsNone(s["same_order"])
        self.assertEqual(s["reversed_cases"], [])


class TestPublicScan(unittest.TestCase):
    def test_new_directories_pass_the_public_scan(self):
        scan = ROOT / "tools" / "public" / "public_scan.py"
        if not scan.exists():
            self.skipTest("no scanner in this tree")
        for d in ("validation", "tools/validation"):
            # loop 25: --git-files = what the exporter would read (tracked or new, never git-ignored): other shards create __pycache__ here
            r = subprocess.run([sys.executable, str(scan), "tree", str(ROOT / d), "--git-files"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{d}: {r.stdout[-600:]}{r.stderr[-300:]}")


if __name__ == "__main__":
    unittest.main()
