"""Tests of tools/validation/rule_mutation_test.py (stub checker and data; one integration test on the public synthetic builds).

Run: python3 -m unittest tests.test_validation_rule_mutation
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "validation"))

import rule_mutation_test as rm  # noqa: E402
from ddoengine.buildmodel import Build  # noqa: E402


class StubEnv(rm.Env):
    FEATS = {
        "Power Attack": {"groups": ["Standard"], "requirements": {"all": [], "one_of": [], "none_of": []}, "max_times": 1},
        "Cleave": {"groups": ["Standard"], "requirements": {"all": [{"type": "Feat", "item": ["Power Attack"], "value": None}], "one_of": [], "none_of": []}, "max_times": 1},
        "Great Cleave": {"groups": ["Standard"], "requirements": {"all": [{"type": "Feat", "item": ["Cleave"], "value": None}], "one_of": [], "none_of": []}, "max_times": 1},
        "Improved Critical": {"groups": ["Standard"], "requirements": {"all": [{"type": "BAB", "item": [], "value": 8.0}], "one_of": [], "none_of": []}, "max_times": 1},
        "Mobility": {"groups": ["Standard"], "requirements": {"all": [{"type": "Feat", "item": ["Dodge"], "value": None}], "one_of": [], "none_of": []}, "max_times": 1},
        "Alertness": {"groups": ["Standard"], "requirements": {"all": [], "one_of": [], "none_of": []}, "max_times": 1},
        "Knowledge of Battle": {"groups": ["Standard"], "requirements": {"all": [], "one_of": [], "none_of": []}, "max_times": 1},
    }

    def feats(self):
        return self.FEATS

    def disallowed_alignments(self, build):
        return ["Lawful Good"]


def make_build(**kw):
    b = Build(name="t", source="test")
    b.class_levels = {"Barbarian": 20}
    b.alignment = "Chaotic Good"
    b.feats = [{"level": 1, "name": "Power Attack", "slot": "Standard", "class": None, "special": False},
               {"level": 3, "name": "Cleave", "slot": "Standard", "class": None, "special": False}]
    for k, v in kw.items():
        setattr(b, k, v)
    return b


def perfect_checker(build):
    """Stub of the real checker: reports exactly the illegalities the mutations inject."""
    v = []
    names = [f["name"] for f in build.feats]
    env = StubEnv.FEATS
    for f in build.feats:
        for r in env[f["name"]]["requirements"]["all"]:
            if r["type"] == "Feat" and r["item"][0] not in names:
                v.append({"code": "feat.prereq", "subject": f["name"], "severity": "error"})
            if r["type"] == "BAB" and f["level"] < 8:
                v.append({"code": "feat.prereq", "subject": f["name"], "severity": "error"})
    for n in set(names):
        if names.count(n) > 1:
            v.append({"code": "feat.dupes", "subject": n, "severity": "error"})
    if build.alignment == "Lawful Good":
        v.append({"code": "alignment.invalid", "subject": "Lawful Good", "severity": "error"})
    if "Knowledge of Battle" in names:
        v.append({"code": "feat.class_threshold", "subject": "Knowledge of Battle", "severity": "error"})
    per_level = {}
    for f in build.feats:
        per_level[f["level"]] = per_level.get(f["level"], 0) + 1
    for lvl, n in per_level.items():
        if n > 1:
            v.append({"code": "feat.slot_missing", "subject": "x", "severity": "error"})
    return v


class TestMutations(unittest.TestCase):
    env = StubEnv()

    def test_each_class_injects_one_known_illegality(self):
        b = make_build()
        for cls, fn in rm.MUTATIONS.items():
            mu = fn(b, self.env, "k")
            self.assertIsNotNone(mu, cls)
            self.assertNotEqual(rm._sig(perfect_checker(mu.build)), rm._sig(perfect_checker(b)), cls)
            self.assertEqual(mu.cls, cls)

    def test_mutations_do_not_touch_the_original_build(self):
        b = make_build()
        before = json.dumps(b.to_dict(), sort_keys=True)
        for fn in rm.MUTATIONS.values():
            fn(b, self.env, "k")
        self.assertEqual(json.dumps(b.to_dict(), sort_keys=True), before)

    def test_inapplicable_mutation_returns_none(self):
        class NoAlign(StubEnv):
            def disallowed_alignments(self, build):
                return []
        self.assertIsNone(rm.mut_alignment_restriction(make_build(), NoAlign(), "k"))
        self.assertIsNone(rm.mut_class_level_requirement(make_build(class_levels={"Favored Soul": 20}), self.env, "k"))
        self.assertIsNone(rm.mut_slot_overflow(make_build(feats=[]), self.env, "k"))

    def test_choice_is_deterministic(self):
        b = make_build()
        a = rm.mut_feat_prerequisite(b, self.env, "k")
        c = rm.mut_feat_prerequisite(b, self.env, "k")
        self.assertEqual(a.subject, c.subject)

    def test_auto_granted_feat_satisfies_a_prerequisite(self):
        class Grants(StubEnv):
            def granted_feats(self, build):
                return {"Dodge"}                 # a class grants Dodge: Mobility's prerequisite is met, not an illegality
        b = make_build()
        self.assertEqual(rm.mut_feat_prerequisite(b, self.env, "k").subject, "Mobility")
        self.assertIsNone(rm.mut_feat_prerequisite(b, Grants(), "k"))
        self.assertIn("Dodge", rm._owned(b, Grants()))
        self.assertNotIn("Dodge", rm._owned(b))

    def test_legal_env_counts_class_and_race_grants(self):
        env = rm.LegalEnv.__new__(rm.LegalEnv)
        env._data = type("D", (), {
            "classes": {"Sorcerer": {"auto_feats": [{"level": 1, "feat": "Magical Training"}, {"level": 5, "feat": "Later"}]}},
            "races": {"Elf": {"auto_feats": [{"level": 1, "feat": "Elven Keen Senses"}]}}})()
        b = make_build(class_levels={"Sorcerer": 3}, race="Elf")
        self.assertEqual(env.granted_feats(b), {"Magical Training", "Elven Keen Senses"})


class TestRun(unittest.TestCase):
    env = StubEnv()

    def test_perfect_checker_detects_everything_and_flags_nothing(self):
        res = rm.run([make_build(), make_build()], perfect_checker, self.env)
        for cls, s in res["classes"].items():
            self.assertEqual(s["applicable"], 2, cls)
            self.assertEqual(s["detected"], 2, cls)
        self.assertEqual(res["unmodified_flagged"], 0)
        v = rm.verdicts(res)
        self.assertTrue(all(x == "covered" for x in v["classes"].values()))
        self.assertEqual(v["wording"], "finding_wording")

    def test_blind_checker_detects_nothing(self):
        res = rm.run([make_build()], lambda b: [], self.env)
        self.assertTrue(all(s["detected"] == 0 for s in res["classes"].values()))
        self.assertTrue(all(x == "not_covered" for x in rm.verdicts(res)["classes"].values()))

    def test_preexisting_violation_is_not_credited_to_the_mutation(self):
        always = lambda b: [{"code": "feat.prereq", "subject": "Improved Critical", "severity": "error"}]
        res = rm.run([make_build()], always, self.env, classes=["bab_requirement"])
        self.assertEqual(res["classes"]["bab_requirement"]["detected"], 0)

    def test_unmodified_flags_are_counted_and_drive_the_wording(self):
        noisy = lambda b: [{"code": "feat.prereq", "subject": "z", "severity": "error"}]
        res = rm.run([make_build() for _ in range(10)], noisy, self.env)
        self.assertEqual(res["unmodified_flagged"], 10)
        self.assertEqual(rm.verdicts(res)["wording"], "informational")
        res["unmodified_flagged_rate"] = 0.03
        self.assertEqual(rm.verdicts(res)["wording"], "finding_wording_with_caveat")
        res["unmodified_flagged_rate"] = 0.02
        self.assertEqual(rm.verdicts(res)["wording"], "finding_wording")

    def test_warning_severity_is_not_a_flag(self):
        warn = lambda b: [{"code": "feat.prereq", "subject": "z", "severity": "warning"}]
        self.assertEqual(rm.run([make_build()], warn, self.env)["unmodified_flagged"], 0)

    def test_results_hold_counts_only(self):
        res = rm.run([make_build()], perfect_checker, self.env)
        text = json.dumps(res)
        for s in ("Power Attack", "Cleave", "Barbarian", "Chaotic"):
            self.assertNotIn(s, text)

    def test_detection_threshold_is_at_ninety_five_percent(self):
        res = {"classes": {"c": {"applicable": 20, "detected": 19, "rate": 0.95}, "d": {"applicable": 20, "detected": 18, "rate": 0.9},
                           "e": {"applicable": 0, "detected": 0, "rate": None}}, "unmodified_flagged_rate": 0.0}
        v = rm.verdicts(res)["classes"]
        self.assertEqual((v["c"], v["d"], v["e"]), ("covered", "not_covered", "not_assessable"))

    def test_run_once_refuses_an_existing_results_file(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "results.json"
            out.write_text("{}")
            self.assertEqual(rm.main(["run", "--builds", d, "--out", str(out)]), 2)

    def test_plan_lists_six_classes_and_the_thresholds(self):
        self.assertEqual(len(rm.MUTATIONS), 6)
        self.assertEqual(rm.THRESHOLDS["detection_min"], 0.95)
        pre = json.loads((ROOT / "validation" / "rule_check" / "mutations.json").read_text(encoding="utf-8"))
        self.assertEqual(set(pre["classes"]), set(rm.MUTATIONS))
        self.assertEqual(pre["thresholds"], rm.THRESHOLDS)
        self.assertFalse(pre["frozen"])


class TestIntegrationOnSyntheticBuilds(unittest.TestCase):
    def test_real_checker_on_the_public_synthetic_builds(self):
        try:
            from ddoengine import cache
            fresh = cache.cache_is_fresh()
        except Exception:
            fresh = False
        fx = ROOT / "tests" / "engine" / "fixtures" / "synthetic"
        if not fresh or not fx.exists():
            self.skipTest("the data cache is stale or missing here; loading it would rebuild it")
        res = rm.run(rm.load_builds([str(fx)]), rm.default_checker(), rm.LegalEnv())
        self.assertEqual(res["n_builds"], len(list(fx.glob("*.DDOBuild"))))
        for cls, s in res["classes"].items():
            self.assertGreater(s["applicable"], 0, cls)
            self.assertEqual(s["detected"], s["applicable"], cls)
        self.assertEqual(res["unmodified_flagged"], 0)


if __name__ == "__main__":
    unittest.main()
