"""Tests of tools/validation/claims_lint.py and the claims registry validation/claims.json.

Run: python3 -m unittest tests.test_validation_claims_lint
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "validation"))

import claims_lint as cl  # noqa: E402

REG = cl.load_registry()
S0 = REG["states"]["S0"]["caveat"]


def rules(findings):
    return {f[0] for f in findings}


class TestRegistry(unittest.TestCase):
    def test_launch_state_and_flags(self):
        self.assertEqual(REG["state"], "S0")
        self.assertEqual(REG["m1b"], "not_run")
        for cid in ("C-SURV", "C-SWAP-DIRECTION", "C-BAND-RANK", "C-RULECHECK-TESTED"):
            self.assertFalse(REG["claims"][cid]["allowed"], cid)
        for cid in ("C-INDEX", "C-STAMP"):
            self.assertTrue(REG["claims"][cid]["allowed"])

    def test_band_badge_is_a_function_of_the_state(self):
        self.assertEqual(REG["band_badge"], {"S0": "rough guess", "S1": "estimate", "S2": "rough guess", "S3": "rough guess"})
        self.assertEqual(REG["band_display"]["max_headline_width_skulls"], 6)

    def test_shape_read_by_the_front_end(self):
        # web/src/claims.js reads these exact paths
        self.assertIsInstance(REG["claims"], dict)
        self.assertIn("allowed", REG["claims"]["C-SURV"])
        self.assertTrue(REG["states"]["S0"]["caveat"])
        self.assertIsInstance(REG["band_display"]["max_width"], int)

    def test_every_state_has_a_sentence_and_s0_text_is_the_final_one(self):
        self.assertEqual(S0, "Relative index, not DPS. Estimated from game rules and not yet validated against in-game sheets. Tank and healer builds are not rated.")
        for s in ("S0", "S1", "S2", "S3"):
            self.assertTrue(REG["states"][s]["caveat"])
        self.assertTrue(REG["states"]["S1"]["adds"] and REG["states"]["S2"]["adds"] and REG["states"]["S3"]["adds"])

    def test_survivability_values_come_from_the_published_data(self):
        val = json.loads((ROOT / "validation" / "public" / "validation.json").read_text(encoding="utf-8"))
        o = val["survivability_match"]["overall"]
        self.assertEqual(REG["claims"]["C-SURV"]["values"], {"k": o["k"], "m": o["m"]})
        self.assertFalse(val["survivability_match"]["bar"]["met"])

    def test_evidence_ids_are_registered_sources(self):
        known = {e["id"] for e in json.loads((ROOT / "data" / "sources.json").read_text(encoding="utf-8"))["sources"]}
        for cid, c in REG["claims"].items():
            for ev in c.get("evidence", []):
                self.assertTrue(ev.startswith("src#") and ev[4:] in known, f"{cid}: {ev}")


class TestLintStrings(unittest.TestCase):
    nums = cl.validation_numbers(None)

    def lint(self, text, **kw):
        return cl.lint_text(text, "t", REG, kw.get("nums", self.nums))

    def test_s0_sentence_and_registry_texts_pass(self):
        self.assertEqual(self.lint(S0), [])
        self.assertEqual(self.lint(REG["claims"]["C-INDEX"]["text"]), [])
        self.assertEqual(self.lint("Data from DDO Builder 2.0.0.87, refreshed 2026-11-21. Reaper fit based on a few player reports, game update 81.3."), [])

    def test_seeded_forbidden_phrase_fails(self):
        self.assertIn("forbidden", rules(self.lint("Our model is accurate for melee.")))
        self.assertIn("forbidden", rules(self.lint("The best build for Reaper.")))
        self.assertIn("forbidden", rules(self.lint("A tier list of builds")))
        self.assertIn("calibrated", rules(self.lint("Calibrated on real players.")))
        self.assertIn("calibrated", rules(self.lint("Numbers are validated.")))

    def test_forbidden_inside_an_allowed_claim_text_is_masked_but_not_next_to_it(self):
        self.assertEqual(self.lint(S0), [])
        self.assertIn("calibrated", rules(self.lint(S0 + " Fully calibrated.")))

    def test_whole_words_only(self):
        self.assertEqual(self.lint("The inaccuracies page is gone"), [])

    def test_bare_reaper_number_fails(self):
        self.assertIn("bare-reaper", rules(self.lint("You can solo R10")))
        self.assertIn("bare-reaper", rules(self.lint("Holds R6 solo")))

    def test_banded_reaper_text_passes(self):
        self.assertEqual(self.lint("Reaper solo reach: R4-R8, give or take 3 bands. Rough guess."), [])
        self.assertEqual(self.lint("Reaper solo reach: R{lo}-R{hi}."), [])
        self.assertEqual(self.lint("Reaper solo reach R4 – R8"), [])

    def test_ratio_not_from_validation_json_fails(self):
        self.assertIn("ratio", rules(self.lint("Matches the game 90% of the time.")))
        self.assertIn("ratio", rules(self.lint("Got 12 of 30 right.")))

    def test_ratio_from_validation_json_passes(self):
        nums = cl.validation_numbers({"survivability_match": {"overall": {"k": 8, "m": 455}}})
        self.assertEqual(cl.lint_text("Matched on 8 of 455 rows.", "t", REG, nums), [])
        self.assertIn("ratio", rules(cl.lint_text("Matched on 9 of 455 rows.", "t", REG, nums)))

    def test_html_text_extraction_ignores_script_and_comments(self):
        t = cl.html_text("<p>Hello</p><script>var accurate=1</script><!-- accurate --><style>.x{}</style>")
        self.assertEqual(t.strip(), "Hello")

    def test_front_end_strings_pass(self):
        p = ROOT / "web" / "src" / "i18n" / "en.json"
        if not p.exists():
            self.skipTest("no front-end dictionary in this tree")
        findings = cl.lint_strings(cl.flatten(json.loads(p.read_text(encoding="utf-8"))), REG, None, "en.json")
        self.assertEqual([str(f) for f in findings], [])


class TestReleaseZeroClaims(unittest.TestCase):
    """Lot D of Release 0: provenance and group sentences are registered, and the tone words are forbidden."""
    nums = cl.validation_numbers(None)

    def test_provenance_and_group_claims_are_allowed_and_pass_the_lint(self):
        for cid in ("C-PROVENANCE", "C-GROUPS"):
            self.assertTrue(REG["claims"][cid]["allowed"], cid)
            self.assertEqual(cl.lint_text(REG["claims"][cid]["text"], "t", REG, self.nums), [], cid)

    def test_new_forbidden_words(self):
        for text in ("The optimal build for Reaper.", "A perfect build.", "Our top build."):
            self.assertIn("forbidden", {f[0] for f in cl.lint_text(text, "t", REG, self.nums)}, text)

    def test_web_copy_of_the_registry_is_the_public_copy_and_is_current(self):
        sys.path.insert(0, str(ROOT / "web" / "scripts"))
        import sync_config
        text = (ROOT / "web" / "config" / "claims.json").read_text(encoding="utf-8")
        self.assertEqual(text, sync_config.claims_copy())
        copy = json.loads(text)
        self.assertEqual(copy, sync_config.claims_public(REG))

    def test_the_public_copy_holds_only_what_the_page_reads(self):
        """web/src/claims.js reads state, band_badge, band_display.max_width and claims['C-SURV'].allowed; evidence ids, unlock conditions, repository paths stay home."""
        copy = json.loads((ROOT / "web" / "config" / "claims.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(copy), ["_comment", "band_badge", "band_display", "claims", "schema", "state"])
        self.assertEqual(copy["band_display"], {"max_width": REG["band_display"]["max_width"]})
        self.assertEqual(copy["claims"], {"C-SURV": {"allowed": REG["claims"]["C-SURV"]["allowed"]}})
        blob = json.dumps(copy)
        for private in ("src#", "unlock", "evidence", "validation/", "values_source", "approved_ref", "tools/", "data/", "maint-"):
            self.assertNotIn(private, blob)

    def test_the_method_page_skips_the_two_claims_that_are_false_on_the_site(self):
        """C-PROVENANCE ('the date we copied its facts') and C-GROUPS (the library has no groups) are still allowed in the registry, which only the owner changes."""
        import re
        self.assertTrue(REG["claims"]["C-PROVENANCE"]["allowed"] and REG["claims"]["C-GROUPS"]["allowed"])      # not flipped here
        text = (ROOT / "web" / "method.html").read_text(encoding="utf-8")
        for cid in ("C-PROVENANCE", "C-GROUPS"):
            self.assertNotIn(cid, text)
        self.assertNotIn("the date we copied", text)
        self.assertNotIn("share a group", text)
        rows = re.findall(r"<tr><td>(C-[A-Z-]+)</td>", text)
        self.assertEqual(rows, [c for c in REG["claims"] if c not in ("C-PROVENANCE", "C-GROUPS")])


class TestLintRender(unittest.TestCase):
    good = {"state": "S0", "caveat": S0, "band_badge": "rough guess", "survivability_badge": "estimate", "claims_loaded": True}

    def test_good_render_passes(self):
        self.assertEqual(cl.lint_render(self.good, REG), [])

    def test_melee_band_estimate_while_not_s1_fails(self):
        r = dict(self.good, band_badge="Estimate")
        self.assertEqual(rules(cl.lint_render(r, REG)), {"band-badge"})

    def test_survivability_verified_rule_while_not_allowed_fails(self):
        r = dict(self.good, survivability_badge="Verified rule")
        self.assertEqual(rules(cl.lint_render(r, REG)), {"surv-badge"})

    def test_survivability_verified_rule_passes_when_the_claim_is_allowed(self):
        reg = copy.deepcopy(REG); reg["claims"]["C-SURV"]["allowed"] = True
        self.assertEqual(cl.lint_render(dict(self.good, survivability_badge="Verified rule"), reg), [])

    def test_caveat_mismatch_fails(self):
        self.assertIn("caveat", rules(cl.lint_render(dict(self.good, caveat="Accurate."), REG)))
        self.assertIn("caveat", rules(cl.lint_render(dict(self.good, state="S1"), REG)))

    def test_s1_state_allows_estimate_badge_only_in_s1(self):
        reg = copy.deepcopy(REG); reg["state"] = "S1"
        self.assertEqual(cl.lint_render(dict(self.good, state="S1", band_badge="estimate"), reg), [])
        reg["state"] = "S2"
        self.assertIn("band-badge", rules(cl.lint_render(dict(self.good, state="S2", band_badge="estimate"), reg)))

    def test_registry_not_loaded_is_flagged(self):
        self.assertIn("caveat", rules(cl.lint_render(dict(self.good, claims_loaded=False), REG)))


class TestCli(unittest.TestCase):
    def test_cli_exit_codes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "s.json"; bad.write_text(json.dumps({"a": "Very accurate numbers", "b": "R10 solo"}))
            self.assertEqual(cl.main(["--strings", str(bad)]), 1)
            ok = Path(d) / "ok.json"; ok.write_text(json.dumps({"a": S0}))
            self.assertEqual(cl.main(["--strings", str(ok)]), 0)
            text = Path(d) / "copy.md"; text.write_text("We fitted the model to a few player reports.")
            self.assertEqual(cl.main(["--text", str(text)]), 0)
            text.write_text("The model is calibrated.")
            self.assertEqual(cl.main(["--text", str(text)]), 1)


if __name__ == "__main__":
    unittest.main()
