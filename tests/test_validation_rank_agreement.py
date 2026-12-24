"""Tests of tools/validation/rank_agreement.py, build_manifest.py and the pre-registered files of validation/rank/.

Run: python3 -m unittest tests.test_validation_rank_agreement
The engine is never loaded here: predictor and engine info are stubbed.
"""
from __future__ import annotations

import copy
import itertools
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "validation"))

import build_manifest as bm  # noqa: E402
import rank_agreement as ra  # noqa: E402

CONSTANTS = {"gap_min": 1, "pass_C_min": 0.8, "pass_p_max": 0.05, "min_clean_units": 4, "min_pairs": 4, "downgrade_C_below": 0.6,
             "monitor_alert_C": 0.7, "sample_permutations": 2000, "seed": 7, "require_blind": False}


def unit(uid, value, calib=False, demo=True, era="pre-U81.4", fam="melee", blind=True, excl=None):
    return {"unit_id": uid, "consent": False,
            "claim": {"kind": "solo_reaper_skulls", "value": value, "bound": "lower", "demonstrated": demo, "demonstration": "statement", "context": "solo"},
            "era": era, "engine_family": fam, "engine": "melee-snb", "path": "declared_sheet", "sheet": {"hp": 4000, "prr": 300, "mrr": 100},
            "in_calibration": calib, "added_before_freeze_blind": blind, "exclusion": excl, "pipeline_build": None}


def manifest(values):
    return {"schema": 1, "units": [unit(f"U{i + 1:02d}", v) for i, v in enumerate(values)]}


class Stub:
    """Predictor returning a stored value per unit and engine info with a movable fingerprint."""
    preds: dict = {}
    fingerprint = "fp1"

    @classmethod
    def predictor(cls, u, constants):
        return cls.preds.get(u["unit_id"])

    @classmethod
    def info(cls):
        return {"engine_version": "ev", "data_version": {"game_update": "x"}, "behavior_fingerprint": cls.fingerprint}


class TestMetric(unittest.TestCase):
    def test_concordance_counts(self):
        s2, n = ra.concordance([1, 2, 3], [10, 20, 30], 1)
        self.assertEqual((s2, n), (6, 3))
        self.assertEqual(ra.c_value(s2, n), 1.0)
        s2, n = ra.concordance([1, 2, 3], [30, 20, 10], 1)
        self.assertEqual(ra.c_value(s2, n), 0.0)

    def test_gap_filters_pairs_and_tie_counts_half(self):
        s2, n = ra.concordance([1, 2, 5], [1, 1, 3], 2)       # only pairs with a claim gap of 2 or more
        self.assertEqual(n, 2)
        s2, n = ra.concordance([1, 3], [5, 5], 1)             # predictor tie
        self.assertEqual((s2, n), (1, 1))
        self.assertEqual(ra.c_value(s2, n), 0.5)

    def test_zero_pairs_is_none(self):
        self.assertIsNone(ra.c_value(*ra.concordance([4, 4, 4], [1, 2, 3], 1)))

    def test_exact_permutation_p_three_units(self):
        r = ra.permutation_p([1, 2, 3], [1, 2, 3], 1)
        self.assertEqual(r["method"], "exact")
        self.assertAlmostEqual(r["p"], 1 / 6)          # only the identity ordering reaches C = 1
        self.assertEqual(r["permutations"], 6)

    def test_chance_pass_matches_the_enumeration(self):
        # 3 distinct claims: P(C >= 0.75) = P(all 3 pairs concordant) = 1/6
        self.assertAlmostEqual(ra.chance_pass([6, 7, 8], 1, 0.75)["chance"], 1 / 6)
        # 4 distinct claims: 0.8 needs at most 1 discordant pair of 6 (C = 0.833): the identity and 3 adjacent swaps = 4 of 24
        self.assertAlmostEqual(ra.chance_pass([1, 2, 3, 4], 1, 0.8)["chance"], 4 / 24)

    def test_sampled_p_is_deterministic(self):
        claims = list(range(1, 11))
        a = ra.permutation_p(claims, claims, 1, limit_exact=9, samples=300, seed=5)
        b = ra.permutation_p(claims, claims, 1, limit_exact=9, samples=300, seed=5)
        self.assertEqual(a, b)
        self.assertTrue(a["method"].startswith("sampled"))

    def test_status_rules(self):
        c = CONSTANTS
        self.assertEqual(ra.classify(1.0, 0.001, 3, 3, c), "underpowered")
        self.assertEqual(ra.classify(0.9, 0.01, 6, 15, c), "pass")
        self.assertEqual(ra.classify(0.9, 0.2, 6, 15, c), "fail_weak")
        self.assertEqual(ra.classify(0.65, 0.2, 6, 15, c), "fail_weak")
        self.assertEqual(ra.classify(0.5, 0.2, 6, 15, c), "fail_bad")
        self.assertEqual(ra.classify(None, None, 6, 0, c), "underpowered")

    def test_compute_is_deterministic_and_byte_identical(self):
        m = manifest([1, 2, 3, 4, 5, 6])
        preds = {u["unit_id"]: float(u["claim"]["value"]) for u in m["units"]}
        a = ra.canonical(ra.compute(m, CONSTANTS, preds))
        b = ra.canonical(ra.compute(copy.deepcopy(m), dict(CONSTANTS), dict(preds)))
        self.assertEqual(a, b)
        out = json.loads(a)
        self.assertEqual(out["status"], "pass")
        self.assertEqual(out["C"], 1.0)

    def test_excluded_units_are_listed_with_reasons(self):
        m = manifest([1, 2, 3, 4, 5])
        m["units"][0]["in_calibration"] = True
        m["units"][1]["claim"]["demonstrated"] = False
        m["units"][2]["exclusion"] = "sheet incomplete: hp not published"
        out = ra.compute(m, CONSTANTS, {u["unit_id"]: 1.0 for u in m["units"]})
        reasons = {e["unit_id"]: e["reason"] for e in out["excluded"]}
        self.assertEqual(reasons, {"U01": "in calibration", "U02": "claim not demonstrated", "U03": "sheet incomplete: hp not published"})
        self.assertEqual(out["status"], "underpowered")

    def test_require_blind_excludes_non_blind_units(self):
        m = manifest([1, 2, 3])
        m["units"][0]["added_before_freeze_blind"] = False
        self.assertEqual(len(ra.primary_units(m, dict(CONSTANTS, require_blind=True))), 2)
        self.assertEqual(len(ra.primary_units(m, dict(CONSTANTS, require_blind=False))), 3)


class TestManifestCheck(unittest.TestCase):
    def check(self, m, consent=None):
        return ra.manifest_check(m, CONSTANTS, consent)["problems"]

    def test_clean_manifest_passes(self):
        self.assertEqual(self.check(manifest([1, 2, 3])), [])

    def test_seeded_identity_leaks_fail(self):
        for field, val in (("author_handle", "Someone"), ("source_url", "x"), ("url", "x")):
            m = manifest([1, 2, 3]); m["units"][0][field] = val
            self.assertTrue(self.check(m), field)
        m = manifest([1, 2, 3]); m["units"][1]["claim"]["demonstration"] = "see https://example.com/post"
        self.assertTrue(any("URL" in p for p in self.check(m)))
        m = manifest([1, 2, 3]); m["units"][1]["era"] = "posted by @someone"
        self.assertTrue(any("@handle" in p for p in self.check(m)))
        m = manifest([1, 2, 3]); m["doc"] = "write to " + "a" + "@" + "b.co"
        self.assertTrue(any("email" in p for p in self.check(m)))

    def test_model_output_fields_fail(self):
        m = manifest([1, 2, 3]); m["units"][0]["predicted_skull"] = 6
        self.assertTrue(any("model output" in p for p in self.check(m)))
        m = manifest([1, 2, 3]); m["units"][0]["band"] = [4, 6, 8]
        self.assertTrue(any("model output" in p for p in self.check(m)))

    def test_consent_needs_an_entry(self):
        m = manifest([1, 2, 3]); m["units"][0]["consent"] = True
        self.assertTrue(any("consent" in p for p in self.check(m, {"units": {}})))
        self.assertEqual(self.check(m, {"units": {"U01": {}}}), [])

    def test_schema_errors(self):
        m = manifest([1, 2, 3]); del m["units"][0]["era"]
        self.assertTrue(any("missing field era" in p for p in self.check(m)))
        m = manifest([1, 2, 3]); m["units"][0]["claim"]["value"] = 11
        self.assertTrue(any("1..10" in p for p in self.check(m)))
        m = manifest([1, 2, 3]); m["units"][0]["sheet"]["note"] = "text"
        self.assertTrue(any("numbers only" in p for p in self.check(m)))
        m = manifest([1, 2, 3]); m["units"][1]["unit_id"] = "U01"
        self.assertTrue(any("duplicate" in p for p in self.check(m)))

    def test_shortfall_is_reported_not_failed(self):
        r = ra.manifest_check(manifest([1, 2, 3]), CONSTANTS)
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["shortfall"]["clean_units"], 1)


class TestRunOnce(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.rank = self.tmp / "rank"
        self.rank.mkdir()
        self.m = manifest([1, 2, 3, 4, 5, 6])
        (self.rank / "manifest.json").write_text(json.dumps(self.m))
        (self.rank / "constants.json").write_text(json.dumps(CONSTANTS))
        Stub.preds = {u["unit_id"]: float(u["claim"]["value"]) for u in self.m["units"]}
        Stub.fingerprint = "fp1"
        self._p, self._e = ra.PREDICTOR, ra.ENGINE_INFO
        ra.PREDICTOR, ra.ENGINE_INFO = Stub.predictor, Stub.info

    def tearDown(self):
        ra.PREDICTOR, ra.ENGINE_INFO = self._p, self._e
        for p in self.rank.rglob("*"):
            if p.is_file():
                os.chmod(p, 0o644)
        shutil.rmtree(self.tmp)

    def freeze(self, note=""):
        return ra.do_freeze(self.rank, note, "approval-ref-1", allow_dirty=True)

    def test_freeze_records_hashes_and_refuses_without_approval(self):
        rec = self.freeze()
        self.assertEqual(rec["freeze_id"], "F1")
        self.assertEqual(rec["behavior_fingerprint"], "fp1")
        self.assertEqual(rec["constants_sha256"], ra.sha256_file(self.rank / "constants.json"))
        with self.assertRaises(ra.RankError):
            ra.do_freeze(self.rank, "x", "", allow_dirty=True)

    def test_second_freeze_needs_a_reason_and_a_new_id(self):
        self.freeze()
        with self.assertRaises(ra.RankError):
            ra.do_freeze(self.rank, "", "ref", allow_dirty=True)
        self.assertEqual(ra.do_freeze(self.rank, "engine numeric change", "ref", allow_dirty=True)["freeze_id"], "F2")
        with self.assertRaises(ra.RankError):
            ra.do_freeze(self.rank, "again", "ref", freeze_id="F2", allow_dirty=True)

    def test_run_writes_once_read_only_and_refuses_a_second_run(self):
        self.freeze()
        out = ra.do_run(self.rank, "F1", allow_dirty=True)
        self.assertEqual(out["status"], "pass")
        path = self.rank / "results" / "F1.json"
        self.assertEqual(path.stat().st_mode & 0o222, 0)
        with self.assertRaises(ra.RankError) as cm:
            ra.do_run(self.rank, "F1", allow_dirty=True)
        self.assertIn("ran once", str(cm.exception))
        self.assertIn("Fix:", str(cm.exception))

    def test_run_refuses_when_constants_or_fingerprint_moved(self):
        self.freeze()
        c = json.loads((self.rank / "constants.json").read_text()); c["pass_C_min"] = 0.5
        (self.rank / "constants.json").write_text(json.dumps(c))
        with self.assertRaises(ra.RankError) as cm:
            ra.do_run(self.rank, "F1", allow_dirty=True)
        self.assertIn("differ from the freeze", str(cm.exception))
        (self.rank / "constants.json").write_text(json.dumps(CONSTANTS))
        Stub.fingerprint = "fp2"
        with self.assertRaises(ra.RankError) as cm:
            ra.do_run(self.rank, "F1", allow_dirty=True)
        self.assertIn("fingerprint", str(cm.exception))

    def test_run_without_freeze_refuses(self):
        with self.assertRaises(ra.RankError):
            ra.do_run(self.rank, "F1", allow_dirty=True)

    def test_dirty_tree_refuses(self):
        orig = ra.tree_is_dirty
        ra.tree_is_dirty = lambda cwd=ra.ROOT: True
        try:
            with self.assertRaises(ra.RankError):
                ra.do_freeze(self.rank, "", "ref")
        finally:
            ra.tree_is_dirty = orig

    def claims_file(self, state):
        p = self.tmp / "claims.json"
        p.write_text(json.dumps({"state": state, "m1b": "not_run", "m1b_values": ["not_run"],
                                 "claims": {"C-BAND-RANK": {"allowed": state == "S1"}, "C-INDEX": {"allowed": True, "baseline": True}}}))
        return p

    def test_state_machine(self):
        self.assertEqual(ra.derive_state(self.rank)["state"], "S0")
        self.freeze(); ra.do_run(self.rank, "F1", allow_dirty=True)
        self.assertEqual(ra.derive_state(self.rank, "fp1")["state"], "S1")
        self.assertEqual(ra.verify(self.rank, self.claims_file("S1"))["ok"], True)

    def test_newer_freeze_without_result_is_s0(self):
        self.freeze(); ra.do_run(self.rank, "F1", allow_dirty=True)
        self.assertEqual(ra.derive_state(self.rank, "fp1")["state"], "S1")
        ra.do_freeze(self.rank, "engine numeric change", "ref", allow_dirty=True)
        d = ra.derive_state(self.rank, "fp1")
        self.assertEqual(d["state"], "S0")
        self.assertIn("newer freeze has no result", d["reason"])

    def test_simulated_fingerprint_change_reverts_to_s0_and_fails_verify(self):
        self.freeze(); ra.do_run(self.rank, "F1", allow_dirty=True)
        Stub.fingerprint = "fp-moved"
        d = ra.derive_state(self.rank, "fp-moved")
        self.assertEqual(d["state"], "S0")
        self.assertIn("revert rule", d["reason"])
        res = ra.verify(self.rank, self.claims_file("S1"))
        self.assertFalse(res["ok"])
        self.assertTrue(any("claims.json state is S1" in p for p in res["problems"]))

    def test_monitor_alert_reverts(self):
        self.freeze(); ra.do_run(self.rank, "F1", allow_dirty=True)
        Stub.preds = {u["unit_id"]: float(7 - u["claim"]["value"]) for u in self.m["units"]}     # reversed order
        mon = ra.do_monitor(self.rank)
        self.assertTrue(mon["alert"])
        self.assertEqual(ra.derive_state(self.rank, "fp1")["state"], "S0")

    def test_underpowered_and_failed_results_map_to_s2_s3(self):
        small = manifest([1, 2, 3])
        (self.rank / "manifest.json").write_text(json.dumps(small))
        Stub.preds = {u["unit_id"]: float(u["claim"]["value"]) for u in small["units"]}
        self.freeze(); ra.do_run(self.rank, "F1", allow_dirty=True)
        self.assertEqual(ra.derive_state(self.rank, "fp1")["state"], "S2")

    def test_verify_catches_constants_drift_after_freeze(self):
        self.freeze()
        c = json.loads((self.rank / "constants.json").read_text()); c["min_pairs"] = 1
        (self.rank / "constants.json").write_text(json.dumps(c))
        res = ra.verify(self.rank, self.claims_file("S0"))
        self.assertTrue(any("constants.json changed after freeze" in p for p in res["problems"]))

    def test_verify_refuses_a_flipped_claim_without_approval(self):
        p = self.claims_file("S0")
        doc = json.loads(p.read_text()); doc["claims"]["C-SURV"] = {"allowed": True}
        p.write_text(json.dumps(doc))
        res = ra.verify(self.rank, p, skip_fingerprint=True)
        self.assertTrue(any("C-SURV is allowed without" in x for x in res["problems"]))

    def test_apply_state_is_the_writer_of_state_and_band_claim(self):
        self.freeze(); ra.do_run(self.rank, "F1", allow_dirty=True)
        p = self.claims_file("S0")
        ra.apply_state(self.rank, p)
        doc = json.loads(p.read_text())
        self.assertEqual(doc["state"], "S1")
        self.assertTrue(doc["claims"]["C-BAND-RANK"]["allowed"])


class TestRealFiles(unittest.TestCase):
    """The committed pre-registration files."""

    def test_constants_match_the_pre_registered_values(self):
        c = ra.load_json(ra.RANK_DIR / "constants.json")
        self.assertEqual((c["gap_min"], c["pass_C_min"], c["pass_p_max"], c["min_clean_units"], c["min_pairs"]), (1, 0.80, 0.05, 8, 20))
        self.assertEqual((c["downgrade_C_below"], c["monitor_alert_C"], c["tie_score"]), (0.60, 0.70, 0.5))

    def test_public_manifest_is_anonymous_and_valid(self):
        c, m, consent = ra.load_inputs()
        res = ra.manifest_check(m, c, consent)
        self.assertEqual(res["problems"], [])
        text = json.dumps(m["units"])
        for needle in ("http", "@", "author", "handle", "url"):
            self.assertNotIn(needle, text)
        self.assertTrue(all(u["unit_id"].startswith("U") and u["path"] == "declared_sheet" for u in m["units"]))

    def test_no_model_output_in_the_manifest(self):
        _, m, _ = ra.load_inputs()
        for u in m["units"]:
            self.assertFalse([k for k in u if ra.OUTPUT_KEYS.search(k)], u["unit_id"])

    def test_claims_state_matches_the_files(self):
        res = ra.verify(skip_fingerprint=True)
        self.assertEqual(res["problems"], [])
        self.assertEqual(res["derived"]["state"], "S0")

    def test_chance_table_for_the_current_manifest_is_exact(self):
        c, m, _ = ra.load_inputs()
        t = ra.chance_table(ra.primary_units(m, c), c)
        self.assertEqual(t["method"], "exact")
        self.assertTrue(all(0 <= v <= 1 for k, v in t.items() if k.startswith("gap")))


class TestBuildManifest(unittest.TestCase):
    BENCH = {"builds": [
        {"id": "a1", "author": "Alpha", "url": "https://x/1", "era": "pre-81.4", "engine": "melee-snb", "stats": {"level": 36, "hp": 4000, "prr": 300, "mrr": 100},
         "claims": {"solo_current": 6, "solo": 7}, "anchor_id": "anchor-01", "calibrate": True},
        {"id": "a2", "author": "Alpha (second)", "url": "https://x/2", "engine": "melee-snb", "stats": {"hp": 1, "prr": 1, "mrr": 1}, "claims": {"solo": 9}, "anchor_id": "anchor-02"},
        {"id": "b1", "author": "Beta", "url": "https://x/3", "era": "post-81.4", "engine": "caster", "stats": {"hp": 3000, "prr": 100, "mrr": 100, "note": "text"},
         "claims": {"solo": 5}, "anchor_id": "anchor-03"},
        {"id": "c1", "author": "Gamma", "engine": "melee-twf", "stats": {"prr": 100}, "claims": {"solo_old": 9}, "anchor_id": "anchor-04"},
        {"id": "d1", "author": "Delta", "engine": "tank", "stats": {"hp": 1}, "claims": {"group": 10}, "anchor_id": "anchor-05"},
    ]}

    def test_one_unit_per_author_and_claim_rule(self):
        pub, priv = bm.build(self.BENCH)
        self.assertEqual(len(pub["units"]), 3)          # Delta has a group claim only
        by = {u["benchmark_id"]: u for u in priv["units"]}
        self.assertEqual(by["a1"]["claim"]["value"], 6)  # solo_current before solo
        self.assertEqual(by["a1"]["claim"]["context"], "solo_current")
        self.assertEqual(by["c1"]["claim"]["context"], "solo_old")

    def test_public_manifest_has_no_identity_and_no_notes(self):
        pub, _ = bm.build(self.BENCH)
        text = json.dumps(pub["units"])
        for s in ("Alpha", "Beta", "Gamma", "http", "author"):
            self.assertNotIn(s, text)
        self.assertEqual(ra.manifest_check(pub, CONSTANTS)["problems"], [])

    def test_sheet_is_numeric_only_and_calibration_is_derived(self):
        pub, priv = bm.build(self.BENCH)
        by = {u["benchmark_id"]: u for u in priv["units"]}
        self.assertNotIn("note", by["b1"]["sheet"])
        self.assertTrue(by["a1"]["in_calibration"])
        self.assertIn("legacy_theta_anchor", by["a1"]["calibration_basis"])
        self.assertFalse(by["b1"]["in_calibration"])
        self.assertTrue(by["c1"]["exclusion"].startswith("sheet incomplete"))

    def test_unit_ids_do_not_follow_input_order(self):
        pub, _ = bm.build(self.BENCH)
        rev = copy.deepcopy(self.BENCH); rev["builds"].reverse()
        pub2, _ = bm.build(rev)
        self.assertEqual(ra.canonical(pub), ra.canonical(pub2))

    def test_band_coverage(self):
        m = manifest([5, 5, 9])
        cov = bm.band_coverage(m, CONSTANTS, {"U01": 5.0, "U02": 1.0, "U03": 4.0})
        self.assertEqual(cov["clean_units"]["units"], 3)
        self.assertEqual(cov["clean_units"]["inside_band"], 1)     # claim 5 in 2..8; claim 5 outside 1..4; claim 9 outside 1..7
        self.assertEqual(cov["clean_units"]["outside"], ["U02", "U03"])

    def test_band_coverage_clean_units_follow_require_blind(self):
        m = manifest([5, 5, 9])
        for u in m["units"]:
            u["added_before_freeze_blind"] = False
        preds = {"U01": 5.0, "U02": 1.0, "U03": 4.0}
        blind = dict(CONSTANTS, require_blind=True)
        cov = bm.band_coverage(m, blind, preds)
        self.assertEqual(len(ra.primary_units(m, blind)), 0)
        self.assertEqual((cov["clean_units"]["units"], cov["clean_units"]["inside_band"]), (0, 0))
        self.assertEqual(bm.band_coverage(m, CONSTANTS, preds)["clean_units"]["units"], 3)


if __name__ == "__main__":
    unittest.main()
