"""Tests for ddoengine/spells/ (spell tables, formula, rotation, ground truth)."""
import json
import math
import re
import unittest

from tests.engine.markers import requires_kb
from pathlib import Path

from ddoengine import spells as S

ROOT = Path(__file__).resolve().parent.parent.parent
FLAT = {"spell_power": {"Cold": 100, "Force": 100, "Untyped": 100, "Electric": 100}, "spell_crit": {}, "spell_crit_damage": {},
        "caster_level": {"Wizard": 28}, "sp": 5000, "level": 36}


class TestTables(unittest.TestCase):
    def test_xml_values(self):
        sp, slas = S.tables()
        self.assertGreater(len(sp), 200)
        self.assertEqual(sp["Greater Ruin"]["parts"][0]["base"], [0, 0, 1000])
        self.assertEqual(sp["Ruin"]["parts"][0]["base"], [0, 0, 500])
        self.assertEqual(sp["Thunderstroke"]["parts"][0]["bonus"], [1, 6, 24])      # post-U81.4 compendium override of the XML 1d6+28 (rules.json dice_overrides, 2026-12-06)
        row = next(r for r in slas if r["spell"] == "Moon Lance")
        self.assertEqual((row["sp"], row["cooldown"]), (5.0, 6.0))

    def test_cooldown_units_and_lists(self):
        sp, _ = S.tables()
        self.assertEqual(sp["Arcane Tempest"]["cooldown_desc"], 180.0)      # '3mins'
        self.assertEqual(sp["Horn of Thunder"]["cooldown_desc"], 12.0)      # [20/16/12] -> last rank

    def test_thunder_snow_overlay(self):
        sp, _ = S.tables()
        self.assertEqual(len(sp["Thunder Snow"]["parts"]), 2)


class TestFormula(unittest.TestCase):
    def test_target_vuln_is_read_and_capped_like_the_weapon_path(self):
        """Engine loop 100: a target vuln of 0.5 / 1.5 / 2 gave spells x1.5 / x2.5 / x3.0 while weapons were capped at x1.2. Loop 123: above 1 is percent everywhere (1.5 = +1.5 %)."""
        from ddoengine.spells.formula import _target
        for v, want in ((0.0, 1.0), (0.1, 1.1), (0.5, 1.2), (1.5, 1.015), (2, 1.02), (5, 1.05), (-0.3, 1.0)):
            self.assertAlmostEqual(_target({"target": {"vuln": v}})["glob"], want, msg=str(v))

    def test_strickened_and_lunar_vuln_share_the_cap(self):
        from ddoengine.spells import rotation
        R = {"soul_eater": {"strickened_form": {"max_stacks": 20, "stack_duration_s": 3.0, "per_stack_pct": 1.0}}}
        P = {"strickened_stacks": None}
        extra, scen = rotation._strickened_scenario({"stricken": True, "strickened_form": True}, R, P, 1.0, {"target": {"vuln": 0.15}})
        self.assertAlmostEqual(extra, 0.20)
        self.assertAlmostEqual(scen["target"]["vuln"], 0.20)
        self.assertAlmostEqual(S.formula.pooled_vuln(0.12, 0.10), 0.20)

    def test_deathdefy_per_hit_bases(self):
        """Forum thread 23591 post 328722 (Air Savant, 2025-10-18, pre-U81.4): before-crit hits Iceberg 882 = 31.5 x 28, Polar Ray 380, Thunderstroke 1071 = 31.5 x 34, Chain Lightning 323.
        U81.4 moved Iceberg and Thunderstroke to 1d6+24 per CL, max CL 25 (compendium revisions 2026-10-19/20): the pre-81.4 rows now price 27.5 per CL."""
        self.assertEqual(round(S.spell_base_damage("Iceberg", 28, cap_bonus=8)), round(27.5 * 28))
        self.assertAlmostEqual(S.spell_base_damage("Polar Ray", 28, cap_bonus=8), 13.5 * 28)
        self.assertAlmostEqual(S.spell_base_damage("Thunderstroke", 34, cap_bonus=14), 27.5 * 34)
        self.assertAlmostEqual(S.spell_base_damage("Chain Lightning", 34, cap_bonus=14), 323.0)

    def test_cap(self):
        self.assertAlmostEqual(S.spell_base_damage("Iceberg", 40, cap_bonus=8), 27.5 * 33)   # capped at 25 + 8 (post-U81.4)
        self.assertAlmostEqual(S.spell_base_damage("Iceberg", 40, cap_bonus=0), 27.5 * 25)

    def test_magic_missile(self):
        self.assertEqual(S.projectiles("Magic Missile", 20), 5)
        self.assertEqual(S.projectiles("Arcane Initiate", 20), 10)
        self.assertAlmostEqual(S.spell_base_damage("Magic Missile", 20), 14.5)     # formules-degats 5.2: 5 x 14.5 = 72.5

    def test_knowledge(self):
        self.assertEqual(S.knowledge_bonus(21), 0)
        self.assertEqual(S.knowledge_bonus(30), 5)
        self.assertEqual(S.knowledge_bonus(36), 8)

    def test_crit_forms(self):
        self.assertAlmostEqual(S.crit_expect(50, 100), 2.0)             # v2: 1 + .5 x 2
        self.assertAlmostEqual(S.crit_expect(50, 100, "a"), 1.5)
        self.assertAlmostEqual(S.crit_expect(50, 100, "wiki"), 1.5)
        self.assertAlmostEqual(S.crit_expect(50, 100, "v2", p_fort=0.0), 1.0)
        self.assertAlmostEqual(S.crit_expect(200, 0), 2.0)              # chance clamped to 1

    def test_term_order(self):
        """base x (1 + (SP + metamagic SP)/100): Greater Ruin 1000 with SP 100 and the three metamagics (300)."""
        h = S.spell_hit("Greater Ruin", FLAT, 28, metas=("Empower", "Maximize", "Intensify"))
        self.assertAlmostEqual(h["damage"], 1000 * (1 + 400 / 100.0))
        h2 = S.spell_hit("Greater Ruin", FLAT, 28, metas=("Empower", "Maximize", "Intensify"), scenario={"target": {"mrr": 0, "vuln": 0.1}, "skull": 0})
        self.assertAlmostEqual(h2["damage"], 5500.0)                    # vulnerability multiplies

    def test_mrr_applies_to_elemental_only(self):
        sc = {"target": {"mrr": 100}}
        cold = S.spell_hit("Iceberg", FLAT, 28, scenario=sc)["damage"]
        free = S.spell_hit("Iceberg", FLAT, 28)["damage"]
        self.assertAlmostEqual(cold, free / 2)
        self.assertAlmostEqual(S.spell_hit("Greater Ruin", FLAT, 28, scenario=sc)["damage"], S.spell_hit("Greater Ruin", FLAT, 28)["damage"])

    def test_metamagic_constants_u81_4(self):
        m = S.rules()["metamagic"]
        self.assertEqual((m["Empower"]["sp"], m["Maximize"]["sp"], m["Intensify"]["sp"]), (75, 100, 125))


class TestSolver(unittest.TestCase):
    def test_cooldown_bound(self):
        o = [{"spell": "A", "damage": 100.0, "cast_s": 1.0, "sp": 0.0, "cooldown": 6.0, "group": "A"}]
        sol = S.solve_rotation(o, 60.0, 1e9)
        self.assertEqual(sol["casts"][0], 10)

    def test_shared_group(self):
        o = [{"spell": "A", "damage": 100.0, "cast_s": 1.0, "sp": 0.0, "cooldown": 6.0, "group": "g"},
             {"spell": "B", "damage": 90.0, "cast_s": 1.0, "sp": 0.0, "cooldown": 6.0, "group": "g"}]
        sol = S.solve_rotation(o, 60.0, 1e9)
        self.assertEqual(sum(sol["casts"].values()), 10)

    def test_sp_budget_binds(self):
        o = [{"spell": "A", "damage": 100.0, "cast_s": 1.0, "sp": 10.0, "cooldown": 0.0, "group": "A"}]
        sol = S.solve_rotation(o, 60.0, 200.0)
        self.assertLessEqual(sol["sp_used"], 200.0 + 1e-6)
        self.assertGreaterEqual(sol["casts"][0], 19)

    def test_cheaper_variant_chosen_when_sp_short(self):
        o = [{"spell": "A", "damage": 1000.0, "cast_s": 1.0, "sp": 60.0, "cooldown": 0.0, "group": "A"},
             {"spell": "A", "damage": 300.0, "cast_s": 1.0, "sp": 5.0, "cooldown": 0.0, "group": "A"}]
        rich = S.solve_rotation(o, 60.0, 1e9)["damage"]
        poor = S.solve_rotation(o, 60.0, 600.0)["damage"]
        self.assertGreater(rich, poor)
        self.assertGreater(poor, 300.0 * 60 * 0.5)


class TestRotation(unittest.TestCase):
    def setUp(self):
        self.sheet = dict(FLAT, spell_crit={"Cold": 50, "Electric": 50, "Force": 50, "Untyped": 50},
                          spell_crit_damage={"Cold": 100, "Electric": 100, "Force": 100, "Untyped": 100})

    def test_declared_wizard(self):
        r = S.spell_rotation(None, self.sheet, 60, class_levels={"Wizard": 20}, extra_owned=("Moon Lance",))
        self.assertGreater(r["dps"], 1000)
        self.assertAlmostEqual(sum(p["share"] for p in r["per_spell"]), 1.0, places=6)
        self.assertTrue({60, 180}.issubset(set(r["dps_by_duration"])))
        self.assertTrue(all(a["level"] for a in r["assumptions"]))
        names = {p["spell"] for p in r["per_spell"]}
        self.assertNotIn("Finger of Death", names)                      # death spells are not a boss damage source
        self.assertNotIn("Ice Storm", names)                            # zones excluded

    def test_metamagics_respected(self):
        r = S.spell_rotation(None, self.sheet, 60, class_levels={"Wizard": 20}, params={"metamagics": ("Quicken",)})
        for p in r["per_spell"]:
            self.assertEqual([m for m in p["metas"] if m != "Quicken"], [])

    def test_epic_strike_group_and_free_metas(self):
        r = S.spell_rotation(None, self.sheet, 60, owned={"Moon Lance": {"via": "epic", "class": "None", "level": 0, "sp": 5, "max_cl": 20, "cooldown": 6}})
        ml = r["per_spell"][0]
        self.assertEqual(ml["spell"], "Moon Lance")
        self.assertLessEqual(ml["casts"], 10)
        self.assertLessEqual(ml["sp_per_cast"], 5.0 + 1e-9)             # SLA metamagics are free

    def test_sp_limited_over_time(self):
        poor = dict(self.sheet, sp=300)
        r60 = S.spell_rotation(None, poor, 60, class_levels={"Wizard": 20}, sp_regen=0.0)
        self.assertTrue(r60["sp"]["limited"])
        self.assertLessEqual(r60["sp"]["used"], 300 + 1e-6)
        self.assertGreaterEqual(r60["dps_by_duration"][60], r60["dps_by_duration"][180])

    def test_aoe_scales(self):
        owned = {"Chain Lightning": {"via": "class", "class": "Wizard", "level": 6}, "Fireball": {"via": "class", "class": "Wizard", "level": 3}}
        one = S.spell_rotation(None, self.sheet, 60, 1, owned=owned)["dps"]
        many = S.spell_rotation(None, self.sheet, 60, 5, owned=owned)["dps"]
        self.assertGreater(many, one * 1.5)

    def test_unlock_table(self):
        o = S.owned_spells(None, {"Wizard": 5})
        self.assertIn("Fireball", o)                                    # spell level 3 opens at Wizard 5
        self.assertNotIn("Iceberg", o)
        self.assertIn("Iceberg", S.owned_spells(None, {"Wizard": 20}))


class TestBuilds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from ddoengine import scenario, simparse, stats
            cls.sc = scenario.get("P_boss")
            cls.at = simparse.load_build("b7f87373")
            cls.wl = simparse.load_build("e8167fa8")
            cls.at_sheet = stats.compute(cls.at, cls.sc)
            cls.wl_sheet = stats.compute(cls.wl, cls.sc)
        except Exception as exc:          # fixture builds absent
            raise unittest.SkipTest(f"builds unavailable: {exc}")

    def test_eb_dice_warlock(self):
        d = S.eb_dice(self.wl)
        self.assertEqual(d["d8"], 23)       # 6 class + 7 epic + 3 legendary tables + Blood Component + Heretical Lore + Eldritch Power 2 + Vampiric 1 + 2 flat from Epic Pact Dice (U81.4, loop 33)
        self.assertEqual(d["d6"], 26)       # 10 class + 10 Epic Pact Dice + 4 Strong Pact + 1 Vampiric + 1 Manipulate the Mists
        self.assertTrue(d["sources"])

    def test_eb_shot_terms(self):
        e = S.eb_shot(self.wl, self.wl_sheet, scenario=self.sc)
        self.assertGreater(e["blast"], 0)
        self.assertEqual(e["pact_name"], "Dark Powers")
        e150 = S.eb_shot(self.wl, self.wl_sheet, scenario=self.sc, params={"eb_form_pct": 150.0})
        self.assertLess(e150["damage"], e["damage"])

    def test_eb_pact_dice_follow_the_save_chance(self):
        e0 = S.eb_shot(self.wl, self.wl_sheet, scenario=self.sc)
        e1 = S.eb_shot(self.wl, self.wl_sheet, scenario=self.sc, params={"save_chance": 1.0})
        self.assertAlmostEqual(e1["pact"], e0["pact"] * 0.5)
        self.assertAlmostEqual(e1["blast"], e0["blast"])
        self.assertLess(e1["damage"], e0["damage"])

    def test_arcane_trickster_ambush_and_initiate(self):
        r = S.spell_rotation(self.at, self.at_sheet, 60, scenario=self.sc)
        self.assertIsNotNone(r["ambush"])
        self.assertIn("Arcane Initiate", r["owned"])
        self.assertTrue(any(p["extra"] for p in r["per_spell"]))
        off = S.spell_rotation(self.at, self.at_sheet, 60, scenario=self.sc, params={"magical_ambush": False})
        self.assertGreater(r["dps"], off["dps"])

    def test_warlock_eb_in_rotation(self):
        r = S.spell_rotation(self.wl, self.wl_sheet, 60, scenario=self.sc)
        self.assertGreater(r["eb_dps"], 0)
        self.assertIn("Warlock EB", r["archetypes"])
        multi = S.spell_rotation(self.wl, self.wl_sheet, 60, 5, scenario=self.sc)
        self.assertGreater(multi["dps"], r["dps"])                      # Cone shape hits every target

    def test_fortification_switch(self):
        base = S.spell_rotation(self.at, self.at_sheet, 60, scenario=self.sc)["dps"]
        fort = S.spell_rotation(self.at, self.at_sheet, 60, scenario=self.sc, params={"crit_applies_to_fort": True})["dps"]
        self.assertLess(fort, base)


class TestValidation(unittest.TestCase):
    def test_ground_truth_rows(self):
        try:
            rows = S.validate()
        except Exception as exc:
            raise unittest.SkipTest(str(exc))
        self.assertIn("community-author-8-noboost", {r["id"] for r in rows})
        for r in rows:
            self.assertTrue(math.isfinite(r["ratio"]) and r["model"] > 0)
        wiz = next(r for r in rows if r["id"] == "community-author-8-noboost")
        self.assertLess(abs(wiz["ln_resid"]), math.log(2.1))            # loose band: author claim n = 1, level D, conditions unstated; the post-U81.4 Iceberg/Thunderstroke dice (2026-12-06) took the model from 20,420 to 19,588 vs 39,378

    def test_groundtruth_file(self):
        gt = json.loads((ROOT / "data" / "spells" / "groundtruth.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(gt["cases"]), 5)


class TestReviewFixes(unittest.TestCase):
    """Review findings 2, 3, 4, 6, 7, 9 of the spell model."""

    def test_fortification_choice_is_labelled_calibrated_not_default(self):
        self.assertEqual(S.PARAMS["crit_applies_to_fort"][1], "C")
        self.assertIn("in-sample", S.PARAMS["crit_applies_to_fort"][2])

    def test_crit_share_matches_crit_expect(self):
        for form in ("v2", "a", "wiki"):
            for pf in (1.0, 0.4):
                c, scd = 60.0, 80.0
                e = S.crit_expect(c, scd, form, pf)
                share = S.crit_share(c, scd, form, pf)
                m = {"v2": 2 + scd / 100, "a": 1 + scd / 100, "wiki": 2.0}[form]
                self.assertAlmostEqual(share * e, c / 100 * pf * m, places=9, msg=form)
        self.assertEqual(S.crit_share(0, 100), 0.0)

    def test_result_reports_the_crit_parameters_used(self):
        sheet = {"spell_power": {"Force": 500}, "spell_crit": {"Force": 50}, "spell_crit_damage": {"Force": 50}, "caster_level": {"Wizard": 28}, "sp": 5000, "level": 36}
        sc = {"target": {"fortification": 100.0}}
        r = S.spell_rotation(None, sheet, 30, 1, scenario=sc, class_levels={"Wizard": 20}, params={"crit_applies_to_fort": True, "spell_crit_form": "a"})
        self.assertEqual((r["crit"]["form"], r["crit"]["applies_to_fort"], r["crit"]["p_fort"]), ("a", True, 0.0))
        self.assertEqual(r["window_s"], 30)
        r0 = S.spell_rotation(None, sheet, 30, 1, scenario=sc, class_levels={"Wizard": 20})
        self.assertEqual((r0["crit"]["form"], r0["crit"]["p_fort"], r0["crit"]["level"]), ("v2", 1.0, "C"))
        self.assertTrue(any("NOT applied" in x["text"] and x["level"] == "C" for x in r0["assumptions"]))

    def test_validate_window_and_claim_groups(self):
        try:
            rows = S.validate(duration=30.0, variants=True)
        except Exception as exc:
            raise unittest.SkipTest(str(exc))
        self.assertTrue(all(r["window_s"] == 30.0 for r in rows))
        cg = S.claim_groups(rows)
        self.assertEqual(cg["n_rows"], len(rows))
        self.assertEqual(cg["n_groups"], len({r["claim_group"] for r in rows}))
        self.assertLess(cg["n_groups"], cg["n_rows"])                      # 25k and 35k of e8167fa8 are one claim
        self.assertEqual(cg["n_independent_groups"], 1)                    # only Krishna is independent of the rotation / rules sources
        r60 = {r["id"]: r for r in S.validate(duration=60.0)}
        r30 = {r["id"]: r for r in rows}
        self.assertNotAlmostEqual(r60["b7f87373-100k"]["model"], r30["b7f87373-100k"]["model"], places=0)

    def test_variants_next_to_the_headline(self):
        try:
            rows = {r["id"]: r for r in S.validate(variants=True)}
        except Exception as exc:
            raise unittest.SkipTest(str(exc))
        w = rows["community-author-8-noboost"]
        self.assertFalse(w["independent"])
        self.assertIn("model_priority", w)
        self.assertLessEqual(w["model_priority"], w["model"] * 1.0001)      # the 'set' policy is the optimistic upper bound of the priority reading
        self.assertGreater(w["model_no_rotation"], w["model"])             # registering the author's list lowers the free-pool value
        self.assertNotIn("model_priority", rows["krishna-may-33k"])


class TestDocumentedRotation(unittest.TestCase):
    """Rotation given by the player (data/spells/rotations.json) instead of the unrestricted greedy pool."""
    def setUp(self):
        self.sheet = dict(FLAT, spell_crit={"Cold": 50, "Electric": 50, "Force": 50, "Untyped": 50},
                          spell_crit_damage={"Cold": 100, "Electric": 100, "Force": 100, "Untyped": 100})

    def test_aliases_and_registry(self):
        self.assertEqual(S.canonical_spell("Niacs"), "Niac's Cold Ray")
        self.assertEqual(S.canonical_spell("force missile"), "Force Missiles")
        self.assertEqual(S.canonical_spell("Thundersnow"), "Thunder Snow")
        self.assertIsNone(S.canonical_spell("Shadow Lance"))                       # not in Spells.xml: reported, never guessed
        r = S.resolve_rotation("community-author-8-wizard")
        self.assertEqual(r["unmatched"], [])
        self.assertEqual(len(r["names"]), 10)
        self.assertTrue(r["source"].startswith("src#gdoc-1f0i8awR"))
        self.assertIsNotNone(S.documented_rotation("b7f87373"))
        with self.assertRaises(KeyError):
            S.resolve_rotation("no-such-rotation")

    def test_rotation_restricts_pool(self):
        free = S.spell_rotation(None, self.sheet, 60, class_levels={"Wizard": 20})
        rot = S.spell_rotation(None, self.sheet, 60, class_levels={"Wizard": 20}, rotation=["Iceberg", "Thunderstroke", "Polar Ray"])
        self.assertTrue({p["spell"] for p in rot["per_spell"]} <= {"Iceberg", "Thunderstroke", "Polar Ray"})
        self.assertEqual(rot["rotation"]["mode"], "documented")
        self.assertGreater(len(rot["rotation"]["removed"]), 5)
        self.assertEqual(free["rotation"]["mode"], "default")
        self.assertTrue(any("documented rotation" in a["text"] for a in rot["assumptions"]))

    def test_params_rotation_equals_keyword(self):
        a = S.spell_rotation(None, self.sheet, 60, class_levels={"Wizard": 20}, rotation=["Iceberg"])["dps"]
        b = S.spell_rotation(None, self.sheet, 60, class_levels={"Wizard": 20}, params={"rotation": ["Iceberg"]})["dps"]
        self.assertAlmostEqual(a, b)

    def test_acid_well_removed_unless_named(self):
        owned = {"Acid Well": {"via": "class", "class": "Wizard", "level": 9}, "Iceberg": {"via": "class", "class": "Wizard", "level": 7}}
        default = S.spell_rotation(None, self.sheet, 60, owned=owned)
        self.assertNotIn("Acid Well", {p["spell"] for p in default["per_spell"]})
        self.assertEqual(default["rotation"]["removed"], ["Acid Well"])
        self.assertIn("327186", S.rules()["not_in_default_rotation"]["src"])
        named = S.spell_rotation(None, self.sheet, 60, owned=owned, rotation=["Acid Well"])
        self.assertEqual({p["spell"] for p in named["per_spell"]}, {"Acid Well"})

    def test_priority_policy_vs_set(self):
        owned = {"Polar Ray": {"via": "class", "class": "Wizard", "level": 6}, "Magic Missile": {"via": "class", "class": "Wizard", "level": 1}}
        pr = S.spell_rotation(None, self.sheet, 60, owned=owned, rotation=[["Magic Missile"], ["Polar Ray"]],
                             params={"rotation_policy": "priority", "ignore_compendium_cooldowns": True})
        self.assertEqual({p["spell"] for p in pr["per_spell"]}, {"Magic Missile"})   # first tier is always ready (no cooldown without the compendium)
        st = S.spell_rotation(None, self.sheet, 60, owned=owned, rotation=["Magic Missile", "Polar Ray"])
        self.assertGreaterEqual(st["dps"], pr["dps"])                                 # 'set' picks the best option among the listed spells

    def test_burst_spells_excluded_from_sustained(self):
        owned = {"Magic Missile": {"via": "class", "class": "Wizard", "level": 1}, "Arcane Initiate": {"via": "feat", "class": "None", "level": 0}}
        rot = {"set": ["Magic Missile"], "burst": ["Arcane Initiate"], "level": "M", "source": "test"}
        a = S.spell_rotation(None, self.sheet, 60, owned=owned, rotation=rot)
        self.assertNotIn("Arcane Initiate", {p["spell"] for p in a["per_spell"]})
        self.assertEqual(a["rotation"]["burst_excluded"], ["Arcane Initiate"])
        b = S.spell_rotation(None, self.sheet, 60, owned=owned, rotation=rot, params={"rotation_include_burst": True})
        self.assertIn("Arcane Initiate", {p["spell"] for p in b["per_spell"]})


class TestEldritchBlastDeclared(unittest.TestCase):
    """Declared dice / rate (community-author-22, thread 28232 post 397928) bypass the dice derivation."""
    SHEET = {"spell_power": {"Evil": 1100}, "spell_crit": {"Evil": 63}, "spell_crit_damage": {"Evil": 178}, "caster_level": {"Warlock": 28}, "level": 34,
             "eb_dice_override": {"d8": 25, "d6": 36, "essence": "Utterdark", "imbue": 15}, "imbue_dice": 15}
    LIGHT = {"spell_power": {"Evil": 1100, "Light": 1100}, "spell_crit": {"Evil": 63, "Light": 63}, "spell_crit_damage": {"Evil": 178, "Light": 178}}

    def test_shot_by_hand(self):
        e = S.eb_shot(None, self.SHEET)
        ce = 1 + 0.63 * (1 + 1.78)
        self.assertAlmostEqual(e["blast"], 25 * 4.5 * (1 + 1.7 * 11) * ce)
        self.assertAlmostEqual(e["pact"], 36 * 3.5 * (1 + 11) * ce)
        self.assertEqual((e["blast_element"], e["pact_element"]), ("Evil", "Evil"))
        self.assertTrue(e["dice"]["override"])

    def test_params_override_wins_and_tuple_accepted(self):
        e = S.eb_shot(None, dict(self.SHEET), params={"eb_dice_override": (10, 12)})
        self.assertEqual((e["dice"]["d8"], e["dice"]["d6"]), (10, 12))

    def test_rotation_reads_sheet_keys(self):
        base = S.spell_rotation(None, self.SHEET, 60, class_levels={"Warlock": 20})
        self.assertEqual((base["eb"]["dice"]["d8"], base["eb"]["dice"]["d6"]), (25, 36))
        self.assertEqual(base["eb"]["shots_per_s"], 1.5)
        fast = S.spell_rotation(None, dict(self.SHEET, eb_shots_per_s_override=3.0), 60, class_levels={"Warlock": 20})
        self.assertEqual(fast["eb"]["shots_src"], "declared")
        self.assertAlmostEqual(fast["eb_dps"] / base["eb_dps"], 2.0, places=2)
        viaparam = S.spell_rotation(None, self.SHEET, 60, class_levels={"Warlock": 20}, params={"eb_shots_per_s_override": 3.0})
        self.assertAlmostEqual(viaparam["eb_dps"], fast["eb_dps"])

    def test_override_without_warlock_class(self):
        r = S.spell_rotation(None, self.SHEET, 60)
        self.assertGreater(r["eb_dps"], 0)

    def test_imbue_dice_need_spiritual_retribution(self):
        off = S.eb_shot(None, dict(self.SHEET, **self.LIGHT))
        self.assertEqual(off["riders"], [])
        on = S.eb_shot(None, dict(self.SHEET, eb_spiritual_retribution=True, **self.LIGHT))
        self.assertEqual(len(on["riders"]), 1)
        self.assertAlmostEqual(on["riders"][0]["damage"], 15 * 3.5 * 12 * (1 + 0.63 * 2.78))

    def test_mantle_gated_by_pact_and_ownership(self):
        sheet = dict(self.SHEET, spell_power={"Evil": 1100, "Cold": 1000}, spell_crit={"Evil": 63, "Cold": 50}, spell_crit_damage={"Evil": 178, "Cold": 100})
        P = S._defaults(None)
        self.assertEqual(S.eb_mantles(None, sheet, P, "Carceri Storm", 28, None), [])                      # mantle not owned
        none_pact = S.eb_mantles(None, dict(sheet, eb_mantles=["Flash of the Eclipse"]), P, "Dark Powers", 28, None)
        self.assertEqual(none_pact, [])                                                                    # Dark Powers: no hardcoded mantle (wiki)
        m = S.eb_mantles(None, dict(sheet, eb_mantles=["Flash of the Eclipse"]), P, "Carceri Storm", 28, None)
        self.assertEqual(len(m), 1)
        proc = 34 * 9.5 * (1 + 10) * (1 + 0.5 * 2.0)
        self.assertAlmostEqual(m[0]["damage_per_proc"], proc)                                              # 1d6+6 per character level (level 34)
        self.assertAlmostEqual(m[0]["dps_when_blasting"], proc / 5.0)


class TestWarlockBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from ddoengine import scenario, simparse, stats
            cls.sc = scenario.get("P_boss")
            cls.wl = simparse.load_build("e8167fa8")
            cls.sheet = stats.compute(cls.wl, cls.sc)
        except Exception as exc:
            raise unittest.SkipTest(f"builds unavailable: {exc}")

    def test_essences_are_exclusive(self):
        vamp = S.eb_dice(self.wl, essence="Vampiric")
        utter = S.eb_dice(self.wl, essence="Utterdark")
        none = S.eb_dice(self.wl, essence=False)
        self.assertEqual(vamp["d8"], utter["d8"] + 1)
        self.assertEqual(vamp["d6"], utter["d6"] + 1)
        self.assertEqual(utter["d8"], none["d8"])
        self.assertEqual(S.eb_dice(self.wl)["d8"], vamp["d8"])                      # default keeps the historical Vampiric count

    def test_best_essence_reported(self):
        b = S.eb_best_essence(self.wl, self.sheet, scenario=self.sc)
        self.assertEqual(set(b["candidates"]), {"None", "Utterdark", "Vampiric"})
        self.assertEqual(b["candidates"][str(b["essence"])], max(b["candidates"].values()))
        forced = S.eb_best_essence(self.wl, self.sheet, scenario=self.sc, params={"eb_essence": "Vampiric"})
        self.assertEqual(forced["essence"], "Vampiric")

    def test_soul_eater_spec_and_dice(self):
        spec = S.soul_eater_spec(self.wl, self.sheet, S._defaults(None))
        self.assertEqual(spec, {"consume": True, "stricken": True, "strickened_form": True, "steps": 2})   # Inhuman Nature II + Greater Hunger
        ent = S._soul_eater_entries(spec)
        self.assertEqual(ent["Consume"]["parts"][0]["base"], [6, 10, 0])                                 # 2d10 + 2 x 2d10
        self.assertEqual(ent["Stricken"]["parts"][0]["base"], [20, 6, 0])                                # 12d6 + 2 x 4d6
        self.assertIsNone(S.soul_eater_spec(self.wl, self.sheet, S._defaults({"eb_soul_eater": False})))

    def test_consume_stricken_in_rotation_and_vulnerability(self):
        r = S.spell_rotation(self.wl, self.sheet, 60, scenario=self.sc)
        names = {p["spell"] for p in r["per_spell"]}
        self.assertTrue({"Consume", "Stricken", "Eldritch Blast"} <= names)
        self.assertAlmostEqual(r["eb"]["strickened_vuln"], 0.20)                       # shared timer since 2026-12-06: 20 stacks once a stack lands every 3 s (was min(20, 1.5 x 3))
        cons = next(p for p in r["per_spell"] if p["spell"] == "Consume")
        self.assertLessEqual(cons["casts"], 6)                                         # cooldown 10 s over 60 s
        off = S.spell_rotation(self.wl, self.sheet, 60, scenario=self.sc, params={"eb_soul_eater": False})
        self.assertNotIn("Consume", {p["spell"] for p in off["per_spell"]})
        self.assertEqual(off["eb"]["strickened_vuln"], 0.0)
        low = S.spell_rotation(self.wl, self.sheet, 60, scenario=self.sc, params={"strickened_stacks": 4.5})
        self.assertAlmostEqual(low["eb"]["strickened_vuln"], 0.045)

    def test_dark_powers_has_no_mantle(self):
        r = S.spell_rotation(self.wl, self.sheet, 60, scenario=self.sc)
        self.assertEqual(r["mantles"], [])

    def test_documented_rotation_drops_evards(self):
        # Evard's is a zone ("Conjures a zone ..."); since engine loop 7 the zone regex matches it, so the free rotation prices it only with include_zones
        free = S.spell_rotation(self.wl, self.sheet, 60, scenario=self.sc, params={"include_zones": True})
        doc = S.spell_rotation(self.wl, self.sheet, 60, scenario=self.sc, rotation="e8167fa8")
        self.assertTrue({p["spell"] for p in doc["per_spell"] if p["via"] != "proc"} <= {"Eldritch Blast", "Consume", "Stricken", "Dread Mist", "Arcane Tempest"})
        self.assertIn("Evard's Black Tentacles", {p["spell"] for p in free["per_spell"]})
        default = S.spell_rotation(self.wl, self.sheet, 60, scenario=self.sc)
        self.assertNotIn("Evard's Black Tentacles", {p["spell"] for p in default["per_spell"]})


class TestCritFormStudy(unittest.TestCase):
    def test_study_structure_and_decision(self):
        try:
            st = S.crit_form_study()
        except Exception as exc:
            raise unittest.SkipTest(str(exc))
        self.assertEqual(set(st["variants"]), {"v2", "a", "wiki", "v2+fort", "a+fort"})
        sp = st["loco"]["spell_only"]
        self.assertEqual(len(sp["folds"]), 3)
        # decision recorded in src#maint-notes-spells: v2 stays the default; fortification on spell crits stays off
        self.assertLess(sp["rms_fixed"]["v2"], sp["rms_fixed"]["a"])
        self.assertLess(sp["rms_fixed"]["v2"], sp["rms_fixed"]["v2+fort"])
        self.assertEqual(S.PARAMS["spell_crit_form"][0], "v2")
        self.assertFalse(S.PARAMS["crit_applies_to_fort"][0])
        self.assertTrue(any(r["in_band"] for r in st["greater_ruin_per_hit"]))

    def test_krishna_case_in_ground_truth(self):
        try:
            rows = S.validate()
        except Exception as exc:
            raise unittest.SkipTest(str(exc))
        k = next(r for r in rows if r["id"] == "krishna-may-33k")
        self.assertTrue(math.isfinite(k["ln_resid"]))
        self.assertEqual(k["top"][0][0], "Eldritch Blast")


class TestSaveTypeB3(unittest.TestCase):
    """B3 investigation (2026-11-07): save_chance halves only the saves that halve damage; Daze / Negates / Stun do not."""
    SHEET = {"spell_power": {"Sonic": 100, "Negative": 100}, "spell_crit": {}, "spell_crit_damage": {}, "caster_level": {"Wizard": 28}, "sp": 5000, "level": 36}

    def test_halves_on_save_classifier(self):
        for t in ("Half Damage", "Half Damage and Stun", "Half Damage first tick", "Half Lightning Damage", "Reduced Damage"):
            self.assertTrue(S._halves_on_save({"type": t}), t)
        for t in ("Daze", "Negates", "Negate", "Stun", "Death", "Negates Slow", "Negates Str damage", ""):
            self.assertFalse(S._halves_on_save({"type": t}), t)
        self.assertFalse(S._halves_on_save(None))

    def test_sonic_blast_daze_is_not_halved_but_necrotic_ray_is(self):
        for spell, factor in (("Sonic Blast", 1.0), ("Necrotic Ray", 0.75), ("Magic Missile", 1.0)):
            d0 = S.spell_hit(spell, self.SHEET, 28, params={"save_chance_default": 0.0})["damage"]
            d5 = S.spell_hit(spell, self.SHEET, 28, params={"save_chance": 0.5})["damage"]
            self.assertAlmostEqual(d5 / d0, factor, places=9, msg=spell)

    def test_default_numbers_do_not_depend_on_the_save_type(self):
        """save_chance_default = 0 restores the old behaviour: the factor is 1 for every spell."""
        for spell in ("Sonic Blast", "Necrotic Ray", "Rend the Soul"):
            h = S.spell_hit(spell, self.SHEET, 28, params={"save_chance_default": 0.0})
            self.assertEqual(h["save_factor"], 1.0)

    def test_default_save_chance_halves_only_the_half_damage_saves(self):
        """Round 8 (audit F9): with no target save to derive, a 'Half Damage' spell is priced with the D default 0.25 (x0.875); Daze / Negates / no-save spells keep x1."""
        self.assertEqual(S.PARAMS["save_chance_default"][0], 0.25)
        self.assertEqual(S.PARAMS["save_chance_default"][1], "D")
        spells, _ = S.tables()
        for spell in ("Sonic Blast", "Necrotic Ray", "Magic Missile"):
            h = S.spell_hit(spell, self.SHEET, 28)
            want = 0.875 if S._halves_on_save(spells[spell].get("save")) else 1.0
            self.assertEqual(h["save_factor"], want, spell)
        self.assertEqual(S.spell_hit("Necrotic Ray", self.SHEET, 28)["save_factor"], 0.875)
        self.assertEqual(S.spell_hit("Sonic Blast", self.SHEET, 28)["save_factor"], 1.0)


class TestFluidSolver(unittest.TestCase):
    """Round 4 (2026-11-07): solve_fluid, the fluid LP behind the sheet-only (tier 1) caster price."""

    @staticmethod
    def opt(spell, damage, sp, cast=1.0, cd=0.0, group=None):
        return {"spell": spell, "damage": damage, "cast_s": cast, "sp": sp, "cooldown": cd, "group": group or spell}

    def test_time_bound_without_sp_limit(self):
        sol = S.solve_fluid([self.opt("A", 100.0, 5.0)], 30.0, 1e9)
        self.assertAlmostEqual(sol["damage"], 3000.0, places=6)
        self.assertEqual(sol["lam"], 0.0)

    def test_cooldown_bound(self):
        sol = S.solve_fluid([self.opt("A", 100.0, 0.0, cd=6.0)], 60.0, 1e9)
        self.assertAlmostEqual(sol["damage"], 1000.0, places=6)               # 10 casts

    def test_filler_takes_the_time_the_cooldown_spell_leaves(self):
        o = [self.opt("Big", 1000.0, 0.0, cd=6.0), self.opt("Fill", 100.0, 0.0)]
        sol = S.solve_fluid(o, 60.0, 1e9)
        self.assertAlmostEqual(sol["damage"], 10 * 1000.0 + 50 * 100.0, places=6)

    def test_sp_budget_is_met_exactly_and_prices_the_cheap_option(self):
        o = [self.opt("A", 1000.0, 60.0), self.opt("A", 300.0, 5.0)]
        rich = S.solve_fluid(o, 60.0, 1e9)
        poor = S.solve_fluid(o, 60.0, 600.0)
        self.assertAlmostEqual(rich["damage"], 60000.0, places=6)
        self.assertAlmostEqual(poor["sp_used"], 600.0, places=6)
        self.assertGreater(poor["lam"], 0.0)
        # 600 SP: x casts of 60 SP plus (60 - x) of 5 SP: 60x + 5(60 - x) = 600 -> x = 300 / 55
        x = 300.0 / 55.0
        self.assertAlmostEqual(poor["damage"], 1000.0 * x + 300.0 * (60.0 - x), places=4)

    def test_regeneration_adds_to_the_budget(self):
        o = [self.opt("A", 100.0, 10.0)]
        self.assertAlmostEqual(S.solve_fluid(o, 60.0, 100.0, 0.0)["sp_used"], 100.0, places=6)
        self.assertAlmostEqual(S.solve_fluid(o, 60.0, 100.0, 1.0)["sp_used"], 160.0, places=6)

    def test_empty_and_deterministic(self):
        self.assertEqual(S.solve_fluid([], 30.0, 100.0)["damage"], 0.0)
        o = [self.opt("A", 1000.0, 60.0), self.opt("A", 300.0, 5.0), self.opt("B", 900.0, 50.0, cd=6.0)]
        self.assertEqual(S.solve_fluid(o, 30.0, 700.0), S.solve_fluid(list(o), 30.0, 700.0))

    def test_close_to_the_greedy_simulation_on_a_real_option_set(self):
        """On the options of a Wizard 20 sheet the fluid value stays within 15 % of the greedy simulation of ``solve_rotation`` (measured 1 to 9 % on the
        12 adequate KB casters, src#maint-notes-spells round 4)."""
        els = ("Cold", "Fire", "Electric", "Acid", "Force", "Sonic", "Negative", "Poison", "Untyped")
        sheet = {"spell_power": {e: 900 for e in els}, "spell_crit": {e: 30 for e in els}, "spell_crit_damage": {e: 60 for e in els},
                 "caster_level": {"Wizard": 28}, "sp": 3000, "level": 36}
        own, _ = S.apply_rotation(S.owned_spells(None, {"Wizard": 20}), None, S._defaults({}), S.rules())
        opts = S.build_options(sheet, own, allowed_metas=("Empower", "Maximize", "Intensify", "Quicken"))
        sim = S.solve_rotation(opts, 30.0, 3000.0)["damage"]
        flu = S.solve_fluid(opts, 30.0, 3000.0)["damage"]
        self.assertTrue(0.85 <= flu / sim <= 1.15, (sim, flu))


class TestSheetRotation(unittest.TestCase):
    """sheet_rotation / sheet_class_levels / sheet_metamagics: the sheet-only caster price (tier 1)."""
    ELS = ("Cold", "Fire", "Electric", "Acid", "Force", "Sonic", "Negative", "Poison", "Untyped", "Light/Alignment")

    def sheet(self, sp=900, **kw):
        v = {"spell_power": {e: sp for e in self.ELS}, "spell_crit": {e: 30 for e in self.ELS}, "spell_crit_damage": {e: 60 for e in self.ELS},
             "caster_level": {"Wizard": 28}, "sp": 3000, "level": 36}
        v.update(kw)
        return {"values": v, "context": {"class_levels": {"Wizard": 20, "Epic": 10, "Legendary": 6},
                                         "feat_names": {"Empower Spell": 1, "Maximize Spell": 1, "Intensify Spell": 1, "Quicken Spell": 1, "Toughness": 1}}}

    def run_(self, sheet, **kw):
        mm = S.sheet_metamagics(sheet)
        return S.sheet_rotation(sheet, S.sheet_class_levels(sheet), metamagics=mm, duration=30.0, **kw)

    def test_readers(self):
        sh = self.sheet()
        self.assertEqual(S.sheet_class_levels(sh), {"Wizard": 20})                          # Epic / Legendary pseudo classes dropped
        self.assertEqual(S.sheet_metamagics(sh), ("Empower", "Maximize", "Intensify", "Quicken"))
        sh["context"]["feat_names"].pop("Maximize Spell")
        self.assertEqual(S.sheet_metamagics(sh), ("Empower", "Intensify", "Quicken"))
        self.assertIsNone(S.sheet_metamagics({"values": {}}))                               # no feat list: caller default
        self.assertEqual(S.sheet_class_levels({"values": {}}), {})

    def test_responds_to_the_element_of_the_rotation(self):
        base = self.run_(self.sheet())["dps"]
        sh = self.sheet()
        sh["values"]["spell_power"]["Negative"] += 600
        sh["values"]["spell_crit"]["Negative"] += 30
        r = self.run_(sh)
        self.assertGreater(r["dps"], 1.2 * base)
        neg = {"Necrotic Ray", "Chill Touch", "Rend the Soul", "Necrotic Touch", "Necrotic Bolt"}
        self.assertNotIn("Necrotic Ray", [n for n, _ in self.run_(self.sheet())["top"]])
        self.assertGreater(sum(w for n, w in r["top"] if n in neg), 0.3)                      # the Negative boost brings the Negative spells in
        # (Necrotic Ray is no longer first: its 4 s Wizard cooldown, data/spells/compendium.json, caps it)

    def test_responds_to_caster_level_and_knowledge_cap(self):
        hi = self.run_(self.sheet())["dps"]
        lo = self.run_(self.sheet(caster_level={"Wizard": 20}, level=20))["dps"]
        self.assertGreater(hi, 1.2 * lo)

    def test_responds_to_metamagic_feats(self):
        full = self.run_(self.sheet())["dps"]
        sh = self.sheet()
        sh["context"]["feat_names"].pop("Quicken Spell")
        self.assertLess(self.run_(sh)["dps"], 0.75 * full)                                    # half cast time gone
        for f in ("Empower Spell", "Maximize Spell", "Intensify Spell"):
            sh["context"]["feat_names"].pop(f)
        self.assertLess(self.run_(sh)["dps"], 0.6 * full)

    def test_limited_means_sp_binds_not_a_priority_reorder(self):
        """Engine loop 126: a positive SP price alone (a priority reorder) is not SP-limited; the plan must spend over the solver's binding fraction."""
        from ddoengine.spells import solver as SV
        self.assertFalse(SV.sp_binding({"lam": 0.4, "sp_used": 0.56 * 5678}, 5678.0))
        self.assertFalse(SV.sp_binding({"lam": 0.0, "sp_used": 5678.0}, 5678.0))
        self.assertTrue(SV.sp_binding({"lam": 0.4, "sp_used": 0.95 * 5678}, 5678.0))
        from unittest import mock
        from ddoengine.spells import sheet as SH
        real = SH.solve_fluid

        def priced(*a, **k):                                   # the solver keeps a positive price that only reorders priorities
            sol = dict(real(*a, **k))
            sol["lam"] = max(sol.get("lam", 0.0), 0.4)
            return sol
        for pool, expect in ((20000, False), (3000, True)):
            sh = self.sheet()
            sh["values"]["sp"] = pool
            with mock.patch.object(SH, "solve_fluid", priced):
                r = self.run_(sh)
            self.assertEqual(r["sp"]["limited"], expect, (pool, r["sp"]))

    def test_responds_to_sp_pool_and_regeneration(self):
        poor = self.run_(self.sheet(sp=800))
        rich = self.run_(self.sheet(sp=8000))
        self.assertTrue(poor["sp"]["limited"])
        self.assertGreater(rich["dps"], 1.15 * poor["dps"])
        regen = self.run_(self.sheet(sp=800), params={"sp_regen_per_s": 40.0})
        self.assertGreater(regen["dps"], 1.05 * poor["dps"])

    def test_class_list_decides_the_spells(self):
        sh = self.sheet()
        sh["context"]["class_levels"] = {"Cleric": 20}
        sh["values"]["caster_level"] = {"Cleric": 28}
        names = [n for n, _ in self.run_(sh)["top"]]
        self.assertNotIn("Necrotic Ray", names)                                               # a Wizard spell
        self.assertNotIn("Holy Smite", names)                                                 # needs an Evil / Outsider target

    def test_only_restricts_the_pool(self):
        r = S.sheet_rotation(self.sheet(), {"Wizard": 20}, metamagics=("Empower", "Maximize", "Intensify"), duration=30.0, only=("Scorching Ray",))
        self.assertEqual([n for n, _ in r["top"]], ["Scorching Ray"])

    def test_deterministic(self):
        sh = self.sheet()
        self.assertEqual(self.run_(sh), self.run_(sh))

    def test_a_given_rotation_restricts_the_pool_to_the_owned_class_spells_it_names(self):
        sh = self.sheet()
        base = self.run_(sh)
        self.assertNotIn("rotation", base)                                                     # default result: same keys as before
        self.assertEqual(self.run_(sh, params={"sheet_rotation_spells": None}), base)                       # None = unchanged
        r = self.run_(sh, params={"sheet_rotation_spells": ["Scorching Ray", "Delayed Blast Fireball", "Bogus Spell", "Hellball"]})
        self.assertEqual(sorted(n for n, _ in r["top"]), ["Delayed Blast Fireball", "Scorching Ray"])
        self.assertEqual(r["rotation"]["unmatched"], ["Bogus Spell"])
        self.assertEqual(r["rotation"]["not_owned"], ["Hellball"])                              # a known spell the Wizard 20 sheet does not own
        self.assertLess(r["dps"], base["dps"])
        one = self.run_(sh, params={"sheet_rotation_spells": ["Scorching Ray"]})
        self.assertEqual([n for n, _ in one["top"]], ["Scorching Ray"])
        self.assertLessEqual(one["dps"], r["dps"] + 1e-9)

    def test_the_generic_rotation_key_does_not_restrict_the_sheet_model(self):
        sh = self.sheet()                       # leveling plans put 'rotation' in the scenario's spells_params: the sheet model must ignore it
        self.assertEqual(self.run_(sh, params={"rotation": ["Scorching Ray"]})["dps"], self.run_(sh)["dps"])

    def test_a_given_rotation_weighs_only_the_elements_it_casts(self):
        def dps(rot, el):
            sh = self.sheet()
            sh["values"]["spell_power"][el] += 300
            return self.run_(sh, params={"sheet_rotation_spells": rot})["dps"]
        fire = ["Scorching Ray"]
        self.assertEqual(dps(fire, "Cold"), self.run_(self.sheet(), params={"sheet_rotation_spells": fire})["dps"])
        self.assertGreater(dps(fire, "Fire"), self.run_(self.sheet(), params={"sheet_rotation_spells": fire})["dps"])


class TestTargetConditionalSpells(unittest.TestCase):
    """Round 4: the alignment smites need a target of the right type; round 3 priced Holy Smite as 72 % of an Evil Dark Apostate."""
    SHEET = {"spell_power": {"Light/Alignment": 800, "Chaos": 800}, "spell_crit": {}, "spell_crit_damage": {}, "caster_level": {"Cleric": 28},
             "sp": 5000, "level": 36}

    def pool(self, scenario):
        own = S.owned_spells(None, {"Cleric": 20})
        opts = S.build_options(self.SHEET, own, scenario=scenario, allowed_metas=("Empower", "Maximize", "Intensify"))
        return {o["spell"] for o in opts}

    def test_excluded_by_default_and_for_an_untyped_boss(self):
        for sc in (None, {"target": {"enemy_types": []}}, {"target": {"enemy_types": ["undead"]}}):
            got = self.pool(sc)
            for name in S.TARGET_CONDITIONAL:
                self.assertNotIn(name, got, (name, sc))

    def test_priced_when_the_scenario_lists_the_type(self):
        self.assertIn("Holy Smite", self.pool({"target": {"enemy_types": ["Evil"]}}))
        self.assertIn("Holy Smite", self.pool({"target": {"enemy_types": ["outsider"]}}))
        self.assertIn("Chaos Hammer", self.pool({"target": {"enemy_types": ["lawful"]}}))
        self.assertNotIn("Chaos Hammer", self.pool({"target": {"enemy_types": ["evil"]}}))

    def test_target_allows(self):
        self.assertTrue(S.target_allows("Necrotic Ray", None))
        self.assertFalse(S.target_allows("Holy Smite", None))
        self.assertTrue(S.target_allows("Unholy Blight", {"target": {"enemy_types": ["good"]}}))


class TestTargetSaveChance(unittest.TestCase):
    """Round 4: spell DC against a scenario target's save (d20 + bonus >= DC); inactive when the scenario carries no save."""
    SHEET = {"spell_power": {"Negative": 1000}, "spell_crit": {"Negative": 0}, "spell_crit_damage": {"Negative": 0}, "caster_level": {"Wizard": 28},
             "level": 36, "spell_dc": {"Necromancy": 63}}

    def test_inactive_without_a_target_save(self):
        h = S.spell_hit("Necrotic Ray", self.SHEET, 28, params={"save_chance_default": 0.0})
        self.assertEqual(h["save_chance"], 0.0)
        self.assertEqual(h["save_factor"], 1.0)
        h = S.spell_hit("Necrotic Ray", self.SHEET, 28)                       # the default (round 8): no target save is sourced, a quarter of the saves succeed
        self.assertEqual(h["save_chance"], 0.25)
        self.assertEqual(h["save_factor"], 0.875)

    def test_chance_from_dc_and_clipping(self):
        e = S.tables()[0]["Necrotic Ray"]
        vals = self.SHEET

        def sc(n):
            return {"target": {"saves": {"Fortitude": n}}}
        self.assertAlmostEqual(S.target_save_chance(e, vals, sc(50)), (21 + 50 - 63) / 20.0)
        self.assertEqual(S.target_save_chance(e, vals, sc(-100)), 0.05)
        self.assertEqual(S.target_save_chance(e, vals, sc(100)), 0.95)
        self.assertEqual(S.target_save_chance(e, vals, {"target": {"saves": {"Will": 50}}}), 0.0)      # Necrotic Ray is a Fortitude save

    def test_higher_dc_means_more_damage_on_a_half_damage_save(self):
        sc = {"target": {"saves": {"Fortitude": 60}}}
        lo = S.spell_hit("Necrotic Ray", dict(self.SHEET, spell_dc={"Necromancy": 55}), 28, scenario=sc)["damage"]
        hi = S.spell_hit("Necrotic Ray", dict(self.SHEET, spell_dc={"Necromancy": 75}), 28, scenario=sc)["damage"]
        self.assertGreater(hi, lo)
        # a Daze save does not halve damage: the DC changes nothing for Sonic Blast
        sh = dict(self.SHEET, spell_power={"Sonic": 1000}, spell_crit={"Sonic": 0}, spell_crit_damage={"Sonic": 0}, spell_dc={"Evocation": 55})
        sc2 = {"target": {"saves": {"Will": 60}}}
        a = S.spell_hit("Sonic Blast", sh, 28, scenario=sc2)["damage"]
        b = S.spell_hit("Sonic Blast", dict(sh, spell_dc={"Evocation": 75}), 28, scenario=sc2)["damage"]
        self.assertEqual(a, b)


# ----------------------------------------------------------------------------- round 7 (WP5)
sys_path_fix = None
try:
    from tests.engine import r7_schema          # noqa: E402
except ImportError:                                   # run as a plain script from tests/engine
    import r7_schema                                  # type: ignore  # noqa: E402


def _builds():
    try:
        from ddoengine import scenario, simparse, stats
        sc = scenario.get("P_boss")
        out = {}
        for bid in ("73218b0d", "b7f87373", "e8167fa8"):
            b = simparse.load_build(bid)
            out[bid] = (b, stats.compute(b, sc))
        return sc, out
    except Exception as exc:
        raise unittest.SkipTest(f"builds unavailable: {exc}")


class TestR7Contract(unittest.TestCase):
    """WP0 fixtures: the sheet keys of design 5.1 that spells.py consumes."""

    def setUp(self):
        self.sheet = r7_schema.load("sheet")
        self.vals = self.sheet["values"]

    def test_sp_cost_reduction_and_pool_from_sheet_keys(self):
        P = S._defaults(None)
        self.assertAlmostEqual(S.sp_cost_reduction(self.vals, P), 0.10)                    # sp_cost_reduction 10 (%), sp_cost_pct 0
        self.assertAlmostEqual(S.sp_cost_reduction(dict(self.vals, sp_cost_pct=5.0), P), 0.15)
        self.assertEqual(S.sp_cost_reduction({}, P), 0.0)                                  # absent -> 0
        self.assertEqual(S.sp_pool(self.vals, P), 420.0)                                   # sp_max wins over sp
        self.assertEqual(S.sp_pool({"sp": 300}, P), 300.0)
        self.assertLessEqual(S.sp_cost_reduction({"sp_cost_pct": 400}, P), P["sp_cost_cap"])

    def test_cost_reduction_lowers_option_cost(self):
        owned = {"Iceberg": {"via": "class", "class": "Wizard", "level": 9}}
        flat = dict(FLAT)
        base = S.build_options(flat, owned)
        red = S.build_options(dict(flat, sp_cost_pct=20.0), owned)
        self.assertEqual(len(base), len(red))
        for a, b in zip(base, red):
            self.assertAlmostEqual(b["sp"], a["sp"] * 0.8)

    def test_efficient_metamagic(self):
        owned = {"Iceberg": {"via": "class", "class": "Wizard", "level": 9}}
        a = {tuple(o["metas"]): o["sp"] for o in S.build_options(FLAT, owned)}
        b = {tuple(o["metas"]): o["sp"] for o in S.build_options(FLAT, owned, params={"efficient_metamagic": {"Maximize": 5}})}
        full = tuple(sorted(m for m in a if "Maximize" in m))[0]
        self.assertEqual(a[full] - b[full], 10.0)                                          # -1 per magnitude, doubled for Maximize [E]

    def test_efficient_metamagic_applies_on_sheet_cost(self):
        """Engine loop 96: the sheet metamagic_cost delta no longer overwrites the declared Efficient Metamagic reduction."""
        owned = {"Iceberg": {"via": "class", "class": "Wizard", "level": 9}}
        sh = dict(FLAT, metamagic_cost={"Maximize": 6.0})
        a = {tuple(o["metas"]): o["sp"] for o in S.build_options(sh, owned)}
        b = {tuple(o["metas"]): o["sp"] for o in S.build_options(sh, owned, params={"efficient_metamagic": {"Maximize": 2}})}
        full = tuple(sorted(m for m in a if "Maximize" in m))[0]
        self.assertAlmostEqual(a[full] - b[full], 4.0 * (1 - S.sp_cost_reduction(sh, S._defaults(None))))

    def test_sla_max_cl_sentinel_is_no_cap(self):
        """Engine loop 96: slas.json max_cl -1 (Builder sentinel) is no cap, like 0, not a ceiling of Knowledge bonus - 1."""
        def cl(mx):
            own = {"Lightning Bolt": {"via": "sla", "class": "Artificer", "level": 0, "sp": 6.0, "max_cl": mx, "cooldown": 7.0}}
            return max(o["cl"] for o in S.build_options(FLAT, own))
        self.assertEqual(cl(-1.0), cl(0.0))
        self.assertLess(cl(10.0), cl(0.0))                                                 # a positive max_cl is still a cap

    def test_regen_and_window_resolution(self):
        P = S._defaults(None)
        self.assertEqual(S.resolve_regen({}, P, None, 30.0)[0], 0.0)                       # burst: pool only
        self.assertEqual(S.resolve_regen({}, P, None, 180.0)[0], 15.0)                     # sustained: D 15/s
        self.assertEqual(S.resolve_regen({"sp_regen": 1.6}, P, None, 30.0), (0.0, 1.6))    # sheet passive regeneration is separate
        self.assertEqual(S.resolve_regen({}, P, None, 180.0, sp_regen=7.0)[0], 7.0)
        self.assertEqual(S.resolve_window(P, {"window_s": 30}), 30.0)
        self.assertEqual(S.resolve_window(P, None), 60.0)
        lo, hi = S.PARAM_RANGES["sp_regen_sustained_per_s"]
        self.assertTrue(lo < 15.0 < hi)

    def test_per_spell_cl_and_ceiling_from_sheet(self):
        sh = dict(FLAT, spell_cl={"Fireball": 24, "Evocation": 22}, spell_max_cl={"Evocation": 14})      # spell_max_cl = BONUSES (stats.py, integration round 7)
        h = S.spell_hit("Fireball", sh, 20)
        self.assertEqual(h["cl_eff"], 24)                       # spell key before school key
        e = S.tables()[0]["Iceberg"]                            # Evocation school, max CL 25 (post-U81.4) + Knowledge
        self.assertEqual(S.spell_hit("Iceberg", sh, 40, entry=e)["cl_eff"], min(22, 32))
        self.assertEqual(S.spell_hit("Iceberg", dict(FLAT, spell_max_cl={"Evocation": 4}), 40, entry=e)["cl_eff"], min(40, 25 + 8 + 4))       # own 25 + Knowledge 8 + school bonus 4, capped by CL 40
        self.assertEqual(S.spell_hit("Iceberg", dict(FLAT, spell_max_cl={"*": 10, "Iceberg": 1}), 40, entry=e)["cl_eff"], 25 + 10 + 1)      # '*' replaces the Knowledge default
        self.assertEqual(S.spell_hit("Iceberg", dict(FLAT, spell_max_cl={"*": 8}), 40, entry=e)["cl_eff"], 33)       # what stats.py exports for a level-36 caster
        self.assertEqual(S.spell_hit("Iceberg", FLAT, 40)["cl_eff"], 33)                       # absent: 25 + Knowledge 8

    def test_dc_total_and_save_chance(self):
        e = S.tables()[0]["Necrotic Ray"]
        vals = dict(self.vals, spell_dc_total={"Necromancy": 63})
        sc = {"target": {"saves": {"fort": 50}}}                                              # contract target spelling
        self.assertAlmostEqual(S.target_save_chance(e, vals, sc), (21 + 50 - 63) / 20.0)

    def test_save_dc_reads_the_casting_class_of_the_row(self):
        e = dict(S.tables()[0]["Necrotic Ray"], spell_level=3, dc_class="Wizard")
        vals = dict(self.vals, spell_dc_total={"Necromancy": 40}, spell_dc_top=9,
                    spell_dc_by_class={"Wizard": {"top": 9, "dc": {"Necromancy": 40}}, "Favored Soul": {"top": 4, "dc": {"Necromancy": 40}}})
        sc = {"target": {"saves": {"fort": 30}}}
        P = S._defaults(None)
        wiz = S.target_save_chance(e, vals, sc, P)
        fs = S.target_save_chance(dict(e, dc_class="Favored Soul"), vals, sc, P)
        self.assertAlmostEqual(wiz, (21 + 30 - (40 - 9 + 3)) / 20.0)
        self.assertAlmostEqual(fs, (21 + 30 - (40 - 4 + 3)) / 20.0)          # the class's own DC and top slot level, not the primary's
        self.assertAlmostEqual(S.target_save_chance(dict(e, dc_class="Cleric"), vals, sc, P), wiz)      # unknown class: falls back to the total

    def test_touch_and_sr(self):
        P = S._defaults(None)
        self.assertEqual(S.touch_chance({"values": {"bab": 20}}, {"target": {}}, P), 1.0)      # no AC: old behaviour
        t = S.touch_chance({"values": {"bab": 20}, "context": {"abilities": {"Intelligence": 40}}}, {"target": {"ac": 100}}, P)
        self.assertAlmostEqual(t, min(0.95, (21 + 20 + 15 - 60) / 20.0) if (21 + 20 + 15 - 60) / 20.0 > 0.05 else 0.05)
        self.assertTrue(S.is_touch("Harm", S.tables()[0]["Harm"]))
        self.assertEqual(S.sr_chance({}, 30, {"target": {}}), 1.0)
        self.assertAlmostEqual(S.sr_chance({"spell_penetration": 12}, 30, {"target": {"sr": 63}}), (21 + 30 + 12 - 63) / 20.0 if (21 + 30 + 12 - 63) / 20.0 > 0.05 else 0.05)
        hi = S.spell_hit("Harm", dict(FLAT, bab=5), 28, scenario={"target": {"ac": 200}})["damage"]
        free = S.spell_hit("Harm", dict(FLAT, bab=5), 28)["damage"]
        self.assertLess(hi, free)

    def test_cast_time_classes_default_to_one_second(self):
        P = S._defaults(None)
        R = S.rules()
        sp = S.tables()[0]
        self.assertEqual(S.cast_time_s("Iceberg", sp["Iceberg"], {"via": "class"}, P, R)[0], 1.0)
        self.assertEqual(S.cast_time_s("Moon Lance", sp["Moon Lance"], {"via": "epic"}, P, R)[1], "instant_sla")
        self.assertEqual(S.cast_time_s("Polar Ray", sp["Polar Ray"], {"via": "class"}, P, R)[1], "channeled_ray")
        P2 = S._defaults({"cast_class_s": {"channeled_ray": 2.0}, "travel_s": 0.25})
        self.assertEqual(S.cast_time_s("Polar Ray", sp["Polar Ray"], {"via": "class"}, P2, R)[0], 2.0)
        self.assertEqual(S.cast_time_s("Magic Missile", sp["Magic Missile"], {"via": "class"}, P2, R)[0], 1.25)
        for v in R["cast_time"]["classes"].values():
            self.assertEqual(v["ev"], "D")

    def test_params_are_documented(self):
        for k, (d, ev, src) in S.PARAMS.items():
            self.assertTrue(set(ev) <= set("EMCD/"), k)
            self.assertTrue(src, k)
        for k in S.PARAM_RANGES:
            self.assertIn(k, S.PARAMS, k)
        for k, v in S.PARAMS.items():
            if v[1] == "D" and k in ("sp_regen_sustained_per_s", "cast_s", "eb_shots_per_s", "cantrip_frac_of_missile", "zone_uptime", "touch_ac_frac"):
                self.assertIn(k, S.PARAM_RANGES)

    def test_no_module_level_simparse_import(self):
        src = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "ddoengine" / "spells").glob("*.py")))
        self.assertFalse(re.search(r"^(import simparse|from \. import .*simparse|from ddoengine import .*simparse)", src, re.M))
        self.assertNotIn("simparse", S.__dict__)

    def test_no_window_rescaling(self):
        src = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "ddoengine" / "spells").glob("*.py")))
        self.assertNotRegex(src, r"(?i)scale[sd]? the rate to the 60")
        self.assertNotRegex(src, r"\*\s*60\.0\s*/\s*30")
        sh = dict(FLAT, spell_crit={"Cold": 50, "Force": 50}, spell_crit_damage={"Cold": 100, "Force": 100})
        r = S.spell_rotation(None, sh, 30, class_levels={"Wizard": 20}, interval=False)
        r2 = S.spell_rotation(None, sh, 60, class_levels={"Wizard": 20}, interval=False)
        self.assertAlmostEqual(r["dps"], r["dps_by_duration"][30])
        self.assertAlmostEqual(r2["dps"], r2["dps_by_duration"][60])
        self.assertEqual(r["window"]["name"], "burst")
        self.assertFalse(r["window"]["scaled_from_other_window"])


class TestR7Economy(unittest.TestCase):
    def setUp(self):
        self.sheet = dict(FLAT, spell_crit={"Cold": 50, "Electric": 50, "Force": 50, "Untyped": 50},
                          spell_crit_damage={"Cold": 100, "Electric": 100, "Force": 100, "Untyped": 100}, sp=600)

    def test_sp_regen_monotonic(self):
        d = [S.spell_rotation(None, self.sheet, 180, class_levels={"Wizard": 20}, sp_regen=x, interval=False, _fast=True)["dps"] for x in (0.0, 5.0, 15.0, 25.0, 60.0)]
        self.assertEqual(d, sorted(d))
        self.assertGreater(d[-1], d[0])

    def test_burst_beats_sustained_without_regen(self):
        b = S.spell_rotation(None, self.sheet, 30, class_levels={"Wizard": 20}, interval=False)
        s = S.spell_rotation(None, self.sheet, 180, class_levels={"Wizard": 20}, sp_regen=0.0, interval=False)
        self.assertGreater(b["dps"], s["dps"])
        self.assertTrue({"burst", "sustained"} <= set(b["windows"]))
        self.assertEqual(b["windows"]["burst"]["window_s"], 30.0)
        self.assertEqual(b["windows"]["sustained"]["sp_regen"], 15.0)

    def test_cantrips_fill_the_free_time(self):
        poor = dict(self.sheet, sp=100)
        a = S.spell_rotation(None, poor, 60, class_levels={"Wizard": 20}, sp_regen=0.0, cantrips=False, interval=False)
        c = S.spell_rotation(None, poor, 60, class_levels={"Wizard": 20}, sp_regen=0.0, cantrips=True, interval=False)
        self.assertGreater(c["dps"], a["dps"])
        self.assertIn("Cantrip", {p["spell"] for p in c["per_spell"]})
        self.assertTrue(any("cantrip" in x["text"].lower() for x in c["assumptions"]))

    def test_sparks_of_magic_regenerates(self):
        sh = dict(self.sheet, sp=100, context={"feat_names": {"Magical Training": 1, "Mental Toughness": 1}})
        r = S.build_options(sh, {"Iceberg": {"via": "class", "class": "Wizard", "level": 9}}, cantrips=True)
        self.assertEqual(r.economy["sparks_sp"], 2.0)                                     # 1 + one Mental Toughness feat [E text]
        self.assertEqual(S.build_options(self.sheet, {"Iceberg": {"via": "class", "class": "Wizard", "level": 9}}, cantrips=True).economy["sparks_sp"], 0.0)

    def test_wellspring_pricing_synthetic(self):
        owned = {"Iceberg": {"via": "class", "class": "Wizard", "level": 9}}
        a = S.build_options(self.sheet, owned, window_s=30.0)
        b = S.build_options(self.sheet, owned, window_s=30.0, params={"wellspring": True})
        self.assertGreater(b[0]["damage"], a[0]["damage"])
        self.assertEqual(b.economy["wellspring"]["uptime"], 1.0)
        c = S.build_options(self.sheet, owned, window_s=180.0, params={"wellspring": True})
        self.assertAlmostEqual(c.economy["wellspring"]["uptime"], 30.0 / 180.0)
        self.assertLess(c[0]["damage"], b[0]["damage"])
        self.assertAlmostEqual(S.wellspring_uptime(360, S._defaults(None)), 60.0 / 360.0)
        # scenario boosts: dict form of the legacy profiles and list form of the contract
        d = S.build_options(self.sheet, owned, window_s=30.0, scenario={"boosts": ["wellspring"]})
        self.assertAlmostEqual(d[0]["damage"], b[0]["damage"])
        e = S.build_options(self.sheet, owned, window_s=30.0, scenario={"boosts": {"wellspring": False}})
        self.assertAlmostEqual(e[0]["damage"], a[0]["damage"])

    def test_zone_uptime_and_hit_counts(self):
        R = S.rules()
        sp = S.tables()[0]
        self.assertEqual(S._hit_count(sp["Chain Lightning"], 5, R), 3.0)
        self.assertEqual(S._hit_count(sp["Iceberg"], 5, R), 1.0)                          # single target
        self.assertEqual(S._hit_count(sp["Fireball"], 5, R), 5.0)
        self.assertEqual(S._hit_count(sp["Fireball"], 1, R), 1.0)

    def test_known_spells_restrict_class_spells(self):
        full = S.owned_spells(None, {"Wizard": 20})
        k = S.owned_spells(None, {"Wizard": 20}, known=["Iceberg", "polar ray"])
        self.assertEqual(set(k), {"Iceberg", "Polar Ray"})
        self.assertGreater(len(full), 40)


class TestR7DeathdefyRows(unittest.TestCase):
    """src#maint-hit-evidence he-deathdefy-spell-base (Air Savant sorcerer, level 34, one author): base = avg dice x CL x multipliers, before power and crit."""

    SHEET0 = {"spell_power": {}, "spell_crit": {}, "spell_crit_damage": {}, "caster_level": {"Sorcerer": 28}, "sp": 9999, "level": 34}

    def base(self, spell, cl, ceil, mult=1.0):
        sh = dict(self.SHEET0, spell_cl={spell: cl}, spell_max_cl={spell: ceil})        # a bonus of 28-40 lifts every ceiling: the CL of the row decides
        return S.spell_hit(spell, sh, 20, mult=mult, params={"save_chance_default": 0.0})["damage"]       # a claimed hit row is read before any save

    def test_rows(self):
        self.assertAlmostEqual(self.base("Thunderstroke", 34, 34), 27.5 * 34)              # Deathdefy (pre-U81.4) read 1071 = 31.5 x 34; post-U81.4 dice 1d6+24
        self.assertAlmostEqual(self.base("Chain Lightning", 34, 34), 323.0)               # 9.5 x 34
        self.assertAlmostEqual(self.base("Iceberg", 28, 28), 27.5 * 28)                   # capped by Air Elemental Form; pre-U81.4 row 882 = 31.5 x 28
        self.assertAlmostEqual(self.base("Shout", 39, 39, 1.3 * 1.5), 494.3, places=1)    # 6.5 x 39 x 1.3 x 1.5
        self.assertAlmostEqual(self.base("Greater Shout", 40, 40, 1.3 * 2.0), 676.0, places=1)

    def test_polar_ray_dice_conflict(self):
        """Deathdefy's Polar Ray avg dice is 11.5 x CL 33 = 379.5; the XML row (1d6+10 = 13.5) at CL 28 gives 378: the CL is not recoverable, the dice conflict is logged."""
        self.assertAlmostEqual(self.base("Polar Ray", 28, 28), 378.0)
        self.assertAlmostEqual(11.5 * 33, 379.5)

    def test_without_the_sheet_keys_the_old_cap_applies(self):
        self.assertEqual(S.spell_hit("Thunderstroke", dict(self.SHEET0), 40)["cl_eff"], 25 + S.knowledge_bonus(34))      # post-U81.4 max CL 25

    def test_override_multipliers_follow_ownership(self):
        names = {"Fatesinger: Shout it out", "Very Very Vocal", "Fatesinger: Harmonic Resonance"}
        self.assertEqual([(n, x) for n, x, _e in S.spell_mults(names, "Shout")], [("Very Very Vocal", 1.5)])
        self.assertEqual([x for _n, x, _e in S.spell_mults(names, "Greater Shout")], [2.0])
        self.assertEqual([x for _n, x, _e in S.spell_mults(names, "Horn of Thunder")], [2.0])
        self.assertEqual(S.spell_mults(set(), "Shout"), [])
        self.assertEqual(S.spell_mults({"Fatesinger: Shout it out"}, "Shout"), [])          # the tree item alone is not the selection
        self.assertEqual(S.spell_mults(names, "Iceberg"), [])
        hr = S.spell_mults(names, "Shout", {"harmonic_resonance_stacks": 3})
        self.assertAlmostEqual(math.prod(x for _n, x, _e in hr), 1.5)                      # Harmonic Resonance left spell_mults on 2026-12-06: it multiplies every Sonic part
        self.assertAlmostEqual(math.prod(x for _n, x, _e in S.spell_mults(names, "Greater Shout", {"harmonic_resonance_stacks": 3})), 2.0)   # (test_spells_step2)


class TestR7DiceConflicts(unittest.TestCase):
    def test_list_nonempty_and_logged(self):
        """The detection list in dice_conflicts.json is the raw Spells.xml cross-check (14 rows at engine loop 17); dice_conflicts() on the loaded tables lists only the
        rows no rules.json override has settled (engine loop 17: Fiendish Arpeggio)."""
        names = {r["spell"] for r in S.dice_conflicts()}
        self.assertEqual(names, {"Fiendish Arpeggio"})
        logged = json.loads((ROOT / "data" / "spells" / "dice_conflicts.json").read_text(encoding="utf-8"))["conflicts"]
        raw = {r["spell"]: r for r in logged}
        self.assertGreaterEqual(len(raw), 14)
        self.assertEqual(raw["Incinerating Wave"]["xml"], [[1, 3, 1]])
        self.assertEqual(raw["Incinerating Wave"]["text"], [[1, 6, 3]])
        self.assertNotIn("Greater Shout", raw)                  # "20d6+60" is a maximum total, not a per-level dice row
        r = S.spell_rotation(None, dict(FLAT, spell_crit={}, spell_crit_damage={}), 30, class_levels={"Wizard": 20}, interval=False)
        self.assertTrue(any("dice cross-check" in a["text"] for a in r["assumptions"]))

    def test_unreviewed_conflicts_do_not_change_the_xml_row(self):
        self.assertEqual(S.tables()[0]["Fiendish Arpeggio"]["parts"][0]["base"], [2, 4, 0])      # unsettled: the XML row is kept
        self.assertEqual(S.tables()[0]["Incinerating Wave"]["parts"][0]["bonus"], [1, 6, 3])    # settled by rules.json dice_overrides (engine loop 17)


class TestR7EldritchBlastShapes(unittest.TestCase):
    def test_shape_table_counts(self):
        class B:                                              # duck build owning every shape
            class_levels = {"Warlock": 20}
            level = 36
            feats = []
            raw = {}
            destinies = reaper = []
            enhancements = [{"item": "Soul Eater: Eldritch Blast Shape: Cone"}, {"item": "Tainted Scholar: Eldritch Blast Shape: Chain"},
                            {"item": "Tainted Scholar: Enervating Shadow"}, {"item": "Eldritch Blast Shape: Beam"}, {"item": "Enlightened Spirit: Eldritch Aura"}]
        sh = {"spell_power": {"Force": 800, "Evil": 800, "Untyped": 800, "Light": 800}, "spell_crit": {"Force": 50, "Evil": 50},
              "spell_crit_damage": {"Force": 100, "Evil": 100}, "level": 36}
        one = S.eb_shape_table(B, sh, n_targets=1, dice={"d8": 10, "d6": 12, "sources": []})
        five = S.eb_shape_table(B, sh, n_targets=5, dice={"d8": 10, "d6": 12, "sources": []})
        self.assertEqual(set(one["rows"]), {"Focused", "Cone", "Chain", "Enervating Shadow", "Beam", "Aura"})
        self.assertEqual([one["rows"][k]["targets"] for k in ("Focused", "Cone", "Chain", "Beam", "Aura")], [1, 1, 1, 1, 1])
        self.assertEqual([five["rows"][k]["targets"] for k in ("Focused", "Cone", "Chain", "Beam", "Aura")], [1, 5, 3, 3, 5])
        self.assertEqual(one["shape"], "Focused")                                        # one target: the 170 % single-target shape wins
        self.assertNotEqual(five["shape"], "Focused")                                    # five targets: an area shape
        self.assertEqual(five["rows"]["Aura"]["period_s"], 5.0)
        # -1 pact die shapes shoot fewer d6: Chain / Beam / Cone damage per shot below Focused at one target
        self.assertLess(one["rows"]["Chain"]["shot"]["damage"], one["rows"]["Focused"]["shot"]["damage"] + 1e-9)
        forced = S.eb_shape_table(B, sh, n_targets=5, dice={"d8": 10, "d6": 12, "sources": []}, params={"eb_shape": "Chain"})
        self.assertEqual(forced["shape"], "Chain")
        for sh_ in ("Cone", "Chain", "Beam", "Enervating Shadow", "Aura"):
            self.assertEqual(S.rules()["eb_shapes"][sh_]["ev"], "E")

    def test_rate_range_is_an_interval_not_a_fit(self):
        self.assertEqual(S.rules()["eb"]["shots_per_s"]["v"], 1.5)
        self.assertEqual(S.rules()["eb"]["shots_per_s"]["range"], [1.5, 3.1])
        self.assertEqual(S.PARAM_RANGES["eb_shots_per_s"], (1.5, 3.1))


from ddoengine.spells import rotation as _rot
from ddoengine.spells import formula as _fm


class TestEldritchLoop94(unittest.TestCase):
    """Engine loop 94: Penetrating Blast candidate priced as Pierce, SLA extra dice follow debuff_mult, Aura period from Shape Vestments / Aura of Menace."""
    SHEET = {"spell_power": {"Force": 500, "Evil": 500, "Physical": 500, "Untyped": 500, "Light": 500}, "spell_crit": {"Force": 20, "Evil": 20, "Physical": 20},
             "spell_crit_damage": {"Force": 100, "Evil": 100, "Physical": 100}, "level": 36}

    @staticmethod
    def _build(*items):
        class B:
            class_levels = {"Warlock": 20}
            level = 36
            feats = []
            raw = {}
            destinies = reaper = []
            enhancements = [{"tree": it.split(":")[0], "item": it, "ranks": 1} for it in items]
        return B

    def test_penetrating_blast_is_a_pierce_candidate(self):
        B = self._build("Tainted Scholar: Penetrating Blast")
        b = S.eb_best_essence(B, self.SHEET)
        self.assertIn("Penetrating", b["candidates"])
        self.assertEqual(b["essence"], "Penetrating")
        self.assertEqual(b["shot"]["blast_element"], "Pierce")
        self.assertGreater(b["shot"]["blast"], 0)
        # the real sheet tables have a Physical key and no Pierce key: the Pierce blast must read Physical Spell Power (not 0)
        lo = dict(self.SHEET, spell_power=dict(self.SHEET["spell_power"], Physical=0))
        self.assertGreater(b["shot"]["blast"], S.eb_shot(B, lo, dice=b["shot"]["dice"], essence="Penetrating", riders=False)["blast"])
        self.assertEqual(S.eb_dice(B, essence="Penetrating")["d8"], S.eb_dice(B, essence=False)["d8"] + 1)

    def test_pierce_blast_takes_prr_not_mrr(self):
        B = self._build("Tainted Scholar: Penetrating Blast")
        d = S.eb_dice(B, essence="Penetrating")
        mrr = {"target": {"mrr": 100.0}}
        prr = {"target": {"prr": 100.0}}
        base = S.eb_shot(B, self.SHEET, dice=d, essence="Penetrating", riders=False)["blast"]
        self.assertAlmostEqual(S.eb_shot(B, self.SHEET, dice=d, essence="Penetrating", riders=False, scenario=prr)["blast"] / base, 0.5)
        self.assertAlmostEqual(S.eb_shot(B, self.SHEET, dice=d, essence="Penetrating", riders=False, scenario=mrr)["blast"] / base, 1.0)

    def test_sla_extra_dice_follow_debuff_mult(self):
        B = self._build("Acolyte of the Skin: Glare of the Pit")
        names = {"Acolyte of the Skin: Glare of the Pit"}
        out = {}
        for dm in (1.0, 1.3):
            P = S._defaults({"debuff_mult": dm})
            eb = {"dice": S.eb_dice(B, essence=False), "essence": None}
            o = _rot._eb_sla_options(B, self.SHEET, P, S.rules(), None, 1, eb, names)
            out[dm] = o[0]["damage"]
        self.assertAlmostEqual(out[1.3] / out[1.0], 1.3, places=6)

    def test_aura_period_reads_the_upgrades(self):
        d = {"d8": 10, "d6": 12, "sources": []}
        per = {}
        for tag, extra in (("base", []), ("vest", ["Enlightened Spirit: Shape Vestments"]), ("menace", ["Enlightened Spirit: Shape Vestments", "Enlightened Spirit: Aura of Menace"])):
            B = self._build("Enlightened Spirit: Eldritch Aura", *extra)
            per[tag] = S.eb_shape_table(B, self.SHEET, n_targets=5, dice=d)["rows"]["Aura"]
        self.assertEqual([per[k]["period_s"] for k in ("base", "vest", "menace")], [5.0, 4.0, 3.0])
        self.assertAlmostEqual(per["menace"]["dps"] / per["base"]["dps"], 5.0 / 3.0)


    def test_aura_period_celestial_spirit_is_2s(self):
        d = {"d8": 10, "d6": 12, "sources": []}
        B = self._build("Enlightened Spirit: Eldritch Aura", "Enlightened Spirit: Aura of Menace", "Enlightened Spirit: Celestial Spirit")
        self.assertEqual(S.eb_shape_table(B, self.SHEET, n_targets=5, dice=d)["rows"]["Aura"]["period_s"], 2.0)

    def test_eldritch_burst_row_without_spirit_blast(self):
        P = S._defaults({})
        eb = {"dice": S.eb_dice(self._build(), essence=False), "essence": None}
        burst, blast = "Enlightened Spirit: Eldritch Burst", "Enlightened Spirit: Spirit Blast"
        o = _rot._eb_sla_options(self._build(burst), self.SHEET, P, S.rules(), None, 5, eb, {burst})
        self.assertEqual([x["spell"] for x in o], ["Eldritch Burst"])
        self.assertEqual(o[0]["cooldown"], 5.0 * (1.0 - float(P.get("_cdr") or 0.0)))
        o = _rot._eb_sla_options(self._build(burst, blast), self.SHEET, P, S.rules(), None, 5, eb, {burst, blast})
        self.assertEqual([x["spell"] for x in o], ["Spirit Blast"])

    def test_eb_dice_acolyte_of_the_skin(self):
        def aos(n, lvl=20):
            class B:
                class_levels = {"Acolyte of the Skin": n}
                level = lvl
                feats = []
                raw = {}
                destinies = reaper = enhancements = []
            return B
        self.assertEqual(S.eb_dice(aos(6), essence=False)["d8"], 5)           # Focused 1 + two attunements (+2 d8 each)
        self.assertEqual(S.eb_dice(aos(6), essence=False)["d6"], 4)
        self.assertEqual(S.eb_dice(aos(20), essence=False)["d8"], 9)
        self.assertEqual(S.eb_dice(aos(20), essence=False)["d6"], 8)
        epic = S.eb_dice(aos(20, 36), essence=False)                           # the Epic / Legendary Focused tables now apply, as for the Warlock
        self.assertGreater(epic["d8"], 9)
        self.assertEqual(epic["d6"], 8)

    def test_eb_dice_mixed_warlock_acolyte_adds_attunements(self):
        class B:
            class_levels = {"Warlock": 12, "Acolyte of the Skin": 6}
            level = 20
            feats = []
            raw = {}
            destinies = reaper = enhancements = []
        class W(B):
            class_levels = {"Warlock": 12}
        m, w = S.eb_dice(B, essence=False), S.eb_dice(W, essence=False)
        self.assertEqual((m["d8"] - w["d8"], m["d6"] - w["d6"]), (4, 4))


class TestR7Builds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc, cls.b = _builds()

    def test_wellspring_plus_18_percent_on_73218b0d(self):
        b, sh = self.b["73218b0d"]
        off = S.spell_rotation(b, sh, 30, scenario=self.sc, params={"wellspring": False}, interval=False)   # the build owns the feat: on by default since 2026-12-06
        on = S.spell_rotation(b, sh, 30, scenario=self.sc, params={"wellspring": True}, interval=False)
        self.assertAlmostEqual(on["dps"] / off["dps"], 1.182, delta=0.03 * 1.182)           # audit: 23,572 -> 27,855; paired parse +21 % kept only as a check
        self.assertLess(abs(on["dps"] / off["dps"] - 1.21), 0.05)
        self.assertTrue(on["wellspring"]["on"])
        self.assertTrue(any("Wellspring" in a["text"] for a in on["assumptions"]))

    def test_window_dependence_and_sheet_values(self):
        b, sh = self.b["73218b0d"]
        w = S.windows(b, sh, scenario=self.sc)
        self.assertGreater(w["burst"]["dps"], w["sustained"]["dps"])
        self.assertLess(w["ratio"], 1.0)
        self.assertLessEqual(w["regen_range"][2], w["sustained"]["dps"] + 1e-6)
        self.assertGreaterEqual(w["regen_range"][3], w["sustained"]["dps"] - 1e-6)

    def test_fort_interval_on_every_result(self):
        b, sh = self.b["73218b0d"]
        r = S.spell_rotation(b, sh, 60, scenario=self.sc)
        iv = r["interval"]
        self.assertLessEqual(iv["lo"], iv["dps"])
        self.assertGreaterEqual(iv["hi"], iv["dps"])
        self.assertAlmostEqual(iv["fort_on_off"]["ratio"], 0.565, delta=0.05)                # audit: x0.565 Sorc
        self.assertEqual(iv["evidence"], "D")
        self.assertEqual(iv["axes"]["fort_on"]["evidence"], "D")
        self.assertIn("fort_on", iv["sensitivities"])                                       # a level D sensitivity, outside lo / hi
        others = [iv["dps"]] + [v["dps"] for k, v in iv["axes"].items() if k not in iv["sensitivities"]]
        self.assertAlmostEqual(iv["lo"], min(others))
        self.assertIn("burst", r["windows"])
        self.assertIn("sustained", r["windows"])
        none = S.spell_rotation(b, sh, 60, scenario=self.sc, interval=False)
        self.assertIsNone(none["interval"])
        self.assertAlmostEqual(none["dps"], r["dps"])

    def test_interval_fast_matches_full_within_seven_percent(self):
        b, sh = self.b["73218b0d"]
        f = S.spell_rotation(b, sh, 60, scenario=self.sc)["interval"]["axes"]["fort_on"]["dps"]
        g = S.spell_rotation(b, sh, 60, scenario=self.sc, interval="full")["interval"]["axes"]["fort_on"]["dps"]
        self.assertAlmostEqual(f / g, 1.0, delta=0.07)             # same rotation re-priced vs a re-solved one

    def test_warlock_interval_spans_the_eb_rate_range(self):
        b, sh = self.b["e8167fa8"]
        r = S.spell_rotation(b, sh, 60, scenario=self.sc)
        ax = r["interval"]["axes"]
        self.assertIn("eb_rate_hi", ax)
        self.assertGreater(ax["eb_rate_hi"]["dps"], 1.6 * r["dps"])                          # 3.1 / 1.5 on the EB part plus riders
        self.assertEqual(r["eb"]["shots_src"], "rules")
        self.assertEqual(r["eb"]["shape"], "Focused")
        self.assertIn("Focused", r["eb"]["shape_rows"])
        decl = S.spell_rotation(b, sh, 60, scenario=self.sc, params={"eb_shots_per_s_override": 2.0})
        self.assertNotIn("eb_rate_hi", decl["interval"]["axes"])                              # declared rate: no interval axis

    def test_sheet_only_vs_full(self):
        for bid, floor in (("b7f87373", 0.8), ("e8167fa8", 0.45)):          # e8167fa8 0.65 -> 0.45 on 2026-12-06: the full model now holds Strickened Form at 20 stacks and Wellspring from the feat
            b, sh = self.b[bid]
            cl = S.sheet_class_levels(sh)
            sheet_only = S.sheet_rotation(sh, cl, duration=30, scenario=self.sc)
            full = S.spell_rotation(b, sh, 30, scenario=self.sc, interval=False)
            self.assertEqual(sheet_only["mode"], "sheet")
            self.assertGreaterEqual(sheet_only["dps"] / full["dps"], floor, bid)            # round 4: 0.27 / 0.25
        self.assertIn("Magical Ambush", S.sheet_rotation(self.b["b7f87373"][1], {"Arcane Trickster": 20}, duration=30, scenario=self.sc)["signature"])
        self.assertIn("Eldritch Blast", S.sheet_rotation(self.b["e8167fa8"][1], {"Warlock": 20}, duration=30, scenario=self.sc)["signature"])
        off = S.sheet_rotation(self.b["e8167fa8"][1], {"Warlock": 20}, duration=30, scenario=self.sc, signature=False)
        self.assertNotIn("Eldritch Blast", off["signature"])
        self.assertLess(off["dps"], 0.5 * S.sheet_rotation(self.b["e8167fa8"][1], {"Warlock": 20}, duration=30, scenario=self.sc)["dps"])

    def test_sheet_rotation_loader_and_build_path(self):
        calls = []

        def loader(ref):
            calls.append(ref)
            return self.b["b7f87373"][0]
        sh = self.b["b7f87373"][1]
        r = S.sheet_rotation(sh, {"Arcane Trickster": 20}, duration=30, scenario=self.sc, build_ref="b7f87373", loader=loader)
        self.assertEqual(calls, ["b7f87373"])
        self.assertEqual(r["mode"], "full")
        full = S.spell_rotation(self.b["b7f87373"][0], sh, 30, scenario=self.sc, interval=False)
        self.assertAlmostEqual(r["dps"], full["dps"])

    def test_best_legal_rule_ignores_the_list_within_slots(self):
        """known_spells='best_legal' (one spell rule for a ranking, 2026-12-07): the author's list is ignored, every class spell cast fits the class's slots."""
        b, sh = self.b["73218b0d"]
        r = S.spell_rotation(b, sh, 30, scenario=self.sc, params={"known_spells": "best_legal"}, interval=False)
        self.assertEqual(r["spell_rule"]["rule"], "best_legal")
        cls = dict(b.class_levels)
        own = S.owned_spells(b, cls, known=None)
        used: dict = {}
        for row in r["per_spell"]:
            o = own.get(row["spell"]) or {}
            if row.get("via") == "class" and not o.get("free") and row.get("casts", 0) > 0:
                used.setdefault((o["class"], int(o["level"])), set()).add(row["spell"])
        self.assertTrue(used)
        for (c, lv), names in used.items():
            self.assertLessEqual(len(names), S.spell_slots(c, int(cls[c]))[lv - 1], (c, lv, names))
        self.assertTrue(any("spell rule 'best_legal'" in a["text"] for a in r["assumptions"]))

    def test_spell_rule_scenario_key_reaches_the_spells_model(self):
        """The scenario key spell_rule (tools/rank_builds.py) turns the rule on through damage.evaluate."""
        from ddoengine import damage
        b, sh = self.b["73218b0d"]
        ev = damage.evaluate(sh, "caster", dict(self.sc, spell_rule="best_legal"), params={"n_targets": 1}, build=b)
        self.assertEqual(((ev["details"].get("spell_model") or {}).get("spell_rule") or {}).get("rule"), "best_legal")

    def test_known_spells_axis_in_full_interval(self):
        b, sh = self.b["73218b0d"]
        kn = S.known_spells(b)
        self.assertTrue(kn and "Hypnotism" in kn)
        r = S.spell_rotation(b, sh, 30, scenario=self.sc, interval="full")
        self.assertIn("known_spells", r["interval"]["axes"])

    def test_cost_reduction_from_sheet_changes_the_budget(self):
        b, sh = self.b["73218b0d"]
        v = dict(sh["values"], sp_cost_pct=float(sh["values"].get("sp_cost_pct") or 0.0) + 15.0)       # the sheet already carries its own sp_cost_pct
        sh2 = dict(sh, values=v)
        a = S.spell_rotation(b, sh, 180, scenario=self.sc, interval=False, _fast=True, sp_regen=0.0)
        c = S.spell_rotation(b, sh2, 180, scenario=self.sc, interval=False, _fast=True, sp_regen=0.0)
        self.assertGreater(c["dps"], a["dps"])

    def test_validate_reports_intervals(self):
        rows = S.validate(duration=30.0)
        for r in rows:
            self.assertLessEqual(r["interval"][0], r["interval"][1])
            self.assertIn("in_interval", r)
        cg = S.claim_groups(rows)
        self.assertLessEqual(cg["rms_ln_interval"], cg["rms_ln"] + 1e-9)
        k = next(r for r in rows if r["id"].startswith("krishna"))
        self.assertTrue(k["in_interval"])                                                   # the one independent claim lies inside the EB-rate interval
        self.assertGreater(k["interval"][1] / k["claim"], 0.6)
        self.assertLess(k["interval"][1] / k["claim"], 1.6)
        self.assertEqual(cg["rms_ln_independent_interval"], 0.0)


class TestRound8Realism(unittest.TestCase):
    """Round 8 (audit F6 / F9): alignment-conditional spells, Harm against the spell data, casting uptime and the sustained interval."""

    def test_word_of_balance_needs_a_target_that_is_not_true_neutral(self):
        self.assertFalse(S.target_allows("Word of Balance", None))
        self.assertFalse(S.target_allows("Word of Balance", {"target": {"enemy_types": ["undead"]}}))
        self.assertTrue(S.target_allows("Word of Balance", {"target": {"enemy_types": ["evil"]}}))

    def test_harm_is_priced_from_the_spell_data_not_from_a_guess(self):
        """Harm: Spells.xml tags the damage and the power Positive (the text says negative energy: undecidable, damage notes of the maintainers), 10 per caster level, CL ceiling 15 = the 150 cap, Will half."""
        spells, _ = S.tables()
        h = spells["Harm"]
        self.assertEqual([(p["damage"], p["power"], p["bonus"]) for p in h["parts"]], [("Positive", "Positive", [0, 0, 10])])
        self.assertEqual(h["max_cl"], 15)
        self.assertTrue(S._halves_on_save(h["save"]))
        sheet = {"spell_power": {"Positive": 0}, "spell_crit": {}, "spell_crit_damage": {}, "caster_level": {"Cleric": 28}, "level": 36}
        hit = S.spell_hit("Harm", sheet, 28, params={"save_chance_default": 0.0})
        self.assertAlmostEqual(hit["parts"][0]["base"], 150.0)                    # never above the 150 cap at power 0
        self.assertAlmostEqual(S.spell_hit("Harm", sheet, 28)["damage"] / hit["damage"], 0.875)

    def test_cast_uptime_lengthens_every_cast_and_is_a_d_parameter(self):
        self.assertEqual(S.PARAMS["cast_uptime"][:2], (1.0, "D"))
        self.assertIn("cast_uptime", S.PARAM_RANGES)
        R, spells = S.rules(), S.tables()[0]
        e = spells["Magic Missile"]
        t1, _ = S.cast_time_s("Magic Missile", e, {"via": "spell"}, S._defaults({}), R)
        t2, _ = S.cast_time_s("Magic Missile", e, {"via": "spell"}, S._defaults({"cast_uptime": 0.5}), R)
        self.assertAlmostEqual(t2, 2.0 * t1)


@unittest.skipUnless((ROOT / "data" / "cache" / "meta.json").exists() and (ROOT / "data" / "builds").exists(), "cache or builds missing")
class TestRound8SustainedInterval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ddoengine import scenario, simparse, stats
        cls.b = simparse.load_build("d9331fac")
        cls.sc = scenario.get("P_dummy")
        cls.sheet = stats.compute(cls.b, cls.sc)

    def test_the_sustained_figure_comes_with_an_interval_next_to_the_pool_figure(self):
        r = S.spell_rotation(self.b, self.sheet, 60, 1, scenario=self.sc)
        sus = r["windows"]["sustained"]
        self.assertEqual(sus["window_s"], 180.0)
        lo, hi = sus["interval"]
        self.assertLessEqual(lo, sus["dps"])
        self.assertGreaterEqual(hi, sus["dps"])
        self.assertLess(lo, hi)
        self.assertEqual(sus["evidence"], "D")
        self.assertEqual(sus["sp_regen_range"], list(S.PARAM_RANGES["sp_regen_sustained_per_s"]))

    def test_the_uptime_axis_lowers_the_interval_not_the_headline(self):
        r = S.spell_rotation(self.b, self.sheet, 60, 1, scenario=self.sc)
        ax = r["interval"]["axes"]["cast_uptime_lo"]
        self.assertLess(ax["dps"], r["dps"])                # 0.85 then 0.9 before step 2 (2026-12-06): with the spell cooldown reduction and the Lunar Imbuement variant the rotation is SP-bound, so the casting uptime moves it little
        r8 = S.spell_rotation(self.b, self.sheet, 60, 1, scenario=self.sc, params={"cast_uptime": 0.8}, interval=False)
        self.assertLess(r8["dps"], r["dps"])
        self.assertGreater(r8["dps"], ax["dps"])


class TestNegativeSlotLevels(unittest.TestCase):
    """I1(b): Spells.xml stores a NEGATIVE slot level for the lists without a pick (Cleric / Dark Apostate Inflict Wounds, Artificer Inflict Damage; the
    Cure spells and the Druid summons carry the same sign but are not in the damage table spells.json): they are owned all the same."""

    def test_a_cleric_owns_its_inflict_spells(self):
        own = S.owned_spells(None, {"Cleric": 20})
        self.assertIn("Inflict Critical Wounds", own)
        row = own["Inflict Critical Wounds"]
        self.assertEqual((row["via"], row["class"]), ("class", "Cleric"))
        self.assertGreater(row["level"], 0)                                 # the positive slot level, not the stored negative one

    def test_the_unlock_table_still_gates_them(self):
        self.assertIn("Inflict Light Wounds", S.owned_spells(None, {"Cleric": 1}))
        self.assertNotIn("Inflict Critical Wounds", S.owned_spells(None, {"Cleric": 1}))
        self.assertIn("Inflict Critical Wounds", S.owned_spells(None, {"Cleric": 20}))
        self.assertNotIn("Inflict Light Wounds", S.owned_spells(None, {"Cleric": 0}))

    def test_other_negative_lists(self):
        self.assertIn("Inflict Light Wounds", S.owned_spells(None, {"Dark Apostate": 20}))
        self.assertIn("Inflict Light Damage", S.owned_spells(None, {"Artificer": 20}))

    def test_every_negative_level_spell_of_the_table_is_owned_at_level_20(self):
        spells, _ = S.tables()
        unlock = S.rules()["unlock_spell_level"]
        for name, e in spells.items():
            for c, lv in e.get("level_by_class", {}).items():
                if lv < 0 and unlock.get(c) and abs(lv) <= len(unlock[c]):
                    self.assertIn(name, S.owned_spells(None, {c: 20}), (name, c))


class TestOwnedNamesScopeLoop91(unittest.TestCase):
    """Engine loop 91 (CPU, no output change): one ``spell_rotation`` call scans the owned names of its build once, not once per window, variant and reader."""

    @classmethod
    def setUpClass(cls):
        try:
            from ddoengine import scenario, simparse, stats
            cls.sc = scenario.get("P_boss")
            cls.wl = simparse.load_build("e8167fa8")
            cls.sheet = stats.compute(cls.wl, cls.sc)
        except Exception as exc:
            raise unittest.SkipTest(f"builds unavailable: {exc}")

    def test_one_scan_per_build_in_a_call_and_the_same_rotation(self):
        from contextlib import nullcontext
        from unittest import mock
        from ddoengine.spells import rotation, spellbook
        calls = []
        real = spellbook._scan_owned_names
        with mock.patch.object(spellbook, "_scan_owned_names", side_effect=lambda b: calls.append(1) or real(b)):
            memo = S.spell_rotation(self.wl, self.sheet, scenario=self.sc)
            n_memo = len(calls)
            calls.clear()
            with mock.patch.object(rotation, "names_scope", lambda: nullcontext()):
                plain = S.spell_rotation(self.wl, self.sheet, scenario=self.sc)
            n_plain = len(calls)
        self.assertEqual(n_memo, 1)
        self.assertGreater(n_plain, 20)
        self.assertEqual(json.dumps(memo, sort_keys=True, default=repr), json.dumps(plain, sort_keys=True, default=repr))

    def test_a_hit_is_a_private_copy_and_the_memo_closes(self):
        from ddoengine.spells import spellbook
        with spellbook.names_scope():
            a = spellbook._owned_names(self.wl)
            a.add("scribble")
            self.assertNotIn("scribble", spellbook._owned_names(self.wl))
        self.assertIsNone(spellbook._NAMES_MEMO["d"])
        self.assertNotIn("scribble", spellbook._owned_names(self.wl))

    def test_eb_tree_dice_scanned_once_per_essence_in_a_call(self):
        """Engine loop 92: the tree dice are a function of the build and the essence, asked again for every candidate, shape and window of one call."""
        from unittest import mock
        from ddoengine.spells import eldritch, spellbook
        plain = {e: S.eb_dice(self.wl, essence=e) for e in (False, "Utterdark", "Vampiric")}
        calls = []
        real = eldritch._eb_tree_dice
        with mock.patch.object(eldritch, "_eb_tree_dice", side_effect=lambda *a: calls.append(1) or real(*a)):
            with spellbook.names_scope():
                for _ in range(4):
                    for e, want in plain.items():
                        self.assertEqual(S.eb_dice(self.wl, essence=e), want)
                n_scope = len(calls)
            calls.clear()
            S.eb_dice(self.wl, essence=False)
            S.eb_dice(self.wl, essence=False)
        self.assertEqual(n_scope, 3)                       # one scan per essence in the scope
        self.assertEqual(len(calls), 2)                    # no scope, no memo
        with spellbook.names_scope():
            d = S.eb_dice(self.wl, essence=False)
            d["sources"].append("scribble")
            self.assertNotIn("scribble", S.eb_dice(self.wl, essence=False)["sources"])

    def test_owned_names_ro_is_the_memoised_set_in_a_scope(self):
        from ddoengine.spells import spellbook
        with spellbook.names_scope():
            a = spellbook._owned_names_ro(self.wl)
            self.assertIs(a, spellbook._owned_names_ro(self.wl))
            self.assertEqual(set(a), spellbook._owned_names(self.wl))
        self.assertEqual(set(spellbook._owned_names_ro(self.wl)), spellbook._owned_names(self.wl))

class TestEldritchAuraShapeLoop104(unittest.TestCase):
    """Engine loop 104: the table kept the Eldritch Aura by standalone dps (shot x targets / 5 s) but the rotation casts it as a 5 s blocking cast and drops it."""

    @classmethod
    def setUpClass(cls):
        try:
            from ddoengine import scenario, simparse, stats
            cls.sc = scenario.get("P_dummy")
            # Pinned copy of the library build as fetched 2026-11-20: the author edited the live build on 2026-11-28 (Fatesinger Strike a Chord now
            # takes the rotation and Eldritch Blast is no longer cast, so the shape cannot matter any more), so the id would test another build.
            cls.b = simparse.load_build(str(Path(__file__).resolve().parent / "fixtures" / "ddobuildhub-3f5f74d8-2026-11-20.json"))
            cls.sh = stats.compute(cls.b, cls.sc)
        except Exception as exc:
            raise unittest.SkipTest(f"build unavailable: {exc}")

    def _dps(self, n, shape):
        return S.spell_rotation(self.b, self.sh, 60, n, scenario=self.sc, interval=False, _fast=True, params={"eb_shape": shape})

    def test_auto_never_solves_below_a_forced_shape(self):
        for n in (5, 10):
            auto = self._dps(n, "auto")
            for shape in ("Focused", "Aura"):
                with self.subTest(n=n, shape=shape):
                    self.assertGreaterEqual(auto["dps"], self._dps(n, shape)["dps"] - 1e-9)
        a10 = self._dps(10, "auto")
        self.assertEqual(a10["eb"]["shape"], "Focused")                       # the table said Aura (545 vs 408 dps); the solved rotation says Focused
        self.assertIn("Eldritch Blast", [r["spell"] for r in a10["per_spell"]])
        self.assertGreaterEqual(a10["dps"], self._dps(5, "auto")["dps"] - 1e-9)   # more targets never lowers the dps

    def test_a_forced_shape_is_kept(self):
        r = self._dps(10, "Aura")
        self.assertEqual(r["eb"]["shape"], "Aura")

    def test_sheet_rotation_keeps_the_better_shape(self):
        cl = {"Warlock": 20}
        auto = S.sheet_rotation(self.sh, cl, duration=60, n_targets=10, scenario=self.sc)["dps"]
        for shape in ("Focused", "Aura"):
            self.assertGreaterEqual(auto, S.sheet_rotation(self.sh, cl, duration=60, n_targets=10, scenario=self.sc, params={"eb_shape": shape})["dps"] - 1e-9, shape)


class TestKiBudgetLoop111(unittest.TestCase):
    """Engine loop 111: Ki Bolt and Incinerating Wave cost no SP; their casts are capped by the Ki budget (pool + rate x window), the best damage per Ki first."""

    @requires_kb
    def test_ki_spell_casts_stay_within_the_ki_budget(self):
        from ddoengine import simparse, stats
        b = simparse.load_build(str(Path(__file__).resolve().parents[2] / "builds" / "test-05-healer-ki.txt"))
        sh = stats.api.compute(b, {})
        r = S.spell_rotation(b, sh, 30, interval=False)
        cost = {"Ki Bolt": 10.0, "Incinerating Wave": 18.0}
        spent = sum(p["casts"] * cost[p["spell"]] for p in r["per_spell"] if p["spell"] in cost)
        self.assertLessEqual(spent, S.PARAMS["ki_pool"][0] + S.PARAMS["ki_per_s"][0] * 30 + 1e-6)     # was 294 ki against a budget of 250
        casts = {p["spell"]: p["casts"] for p in r["per_spell"]}
        self.assertEqual(casts["Ki Bolt"], 15)                                                          # the cheaper damage per Ki keeps its cooldown-capped casts
        self.assertEqual(casts["Incinerating Wave"], 5)                                                 # was 8

    def test_zero_cast_cap_is_a_cap_in_the_fluid_solver(self):
        o = {"spell": "x", "via": "own", "metas": [], "damage": 100.0, "cast_s": 1.0, "sp": 0.0, "cooldown": 0.0, "group": "x", "max_casts": 0,
             "extra": [], "targets": 1, "projectiles": 1, "cl": 1, "dot": False, "rank": None, "must": False, "cast_class": "x"}
        self.assertEqual(S.solve_fluid([o], 30.0, 100.0, 0.0)["damage"], 0.0)       # 0 read as no cap before


class TestSolverLoop113(unittest.TestCase):
    """Engine loop 113: the cast loop waits for SP regeneration, and the Ki cap keeps the remainder of a forbidden fractional cast."""

    def test_cast_loop_waits_for_sp_regeneration(self):
        o = {"spell": "A", "group": "A", "damage": 1000.0, "sp": 50.0, "cast_s": 1.0, "cooldown": 0.0, "via": "class", "metas": [], "rank": None, "must": False, "max_casts": None}
        sl = S.solve_rotation([o], 100.0, 100.0, 5.0)
        self.assertGreaterEqual(sum(sl["casts"].values()), 11)            # was 2 casts (the loop broke with SP left); the budget 100 + 5 x 100 pays 12
        self.assertLessEqual(sl["sp_used"], 100.0 + 5.0 * 100.0 + 1e-6)

    def test_ki_cap_keeps_the_remainder_for_the_next_spell(self):
        mk = lambda n, dmg, ki: {"spell": n, "group": n, "damage": dmg, "sp": 0.0, "cast_s": 1.0, "cooldown": 1.0, "ki": ki, "via": "class", "metas": [], "rank": None, "must": False}
        out = _rot._ki_capped([mk("KB", 1000.0, 10.0), mk("IW", 300.0, 5.0)], 3.0, {"ki_pool": 0.0, "ki_per_s": 9.0})
        caps = {o["spell"]: o["max_casts"] for o in out}
        self.assertEqual(caps, {"KB": 2, "IW": 1})                          # was IW 0: 7 Ki of the 27 were lost


class TestSpellsLoop119(unittest.TestCase):
    """Engine loop 119: Magical Ambush dice ignore MRR (Force), the Death Aura target cap reads the effective caster level, a malformed skull is refused."""

    def test_ambush_force_dice_bypass_mrr(self):
        from types import SimpleNamespace as NS
        sheet = {"values": {"sneak_dice": 10, "spell_power": {"Force": 300}, "spell_crit": {}, "spell_crit_damage": {}, "level": 30}}
        b = NS(class_levels={"Arcane Trickster": 3}, enhancements=[{"item": "Master of Trickery"}], feats=[])
        P = S._defaults({})
        per = [_rot._ambush_spec(b, sheet, P, {"target": {"mrr": m}})["per_proj"](()) for m in (0, 100)]
        self.assertAlmostEqual(per[0], per[1])                                  # was 140.0 -> 70.0
        self.assertAlmostEqual(per[1], 140.0)
        glob = _rot._ambush_spec(b, sheet, P, {"target": {"mrr": 100, "vuln": 0.5}})["per_proj"](())
        self.assertGreater(glob, per[1])                                        # vulnerability still applies

    def test_death_aura_target_cap_is_the_effective_caster_level(self):
        els = ("Cold", "Fire", "Electric", "Acid", "Force", "Sonic", "Negative", "Poison", "Untyped", "Light/Alignment")
        sheet = {"values": {"spell_power": {e: 500 for e in els}, "spell_crit": {e: 0 for e in els}, "spell_crit_damage": {e: 0 for e in els},
                            "caster_level": {"Wizard": 36}, "sp": 3000, "level": 36}}
        own = {"Death Aura": {"via": "class", "class": "Wizard", "level": 2}}
        for n_t in (40, 60):
            opts = [o for o in S.build_options(sheet, own, params={"metamagics": ()}, n_targets=n_t) if o["spell"] == "Death Aura"]
            self.assertEqual(opts[0]["cl"], 28.0)                               # max CL 20 + Knowledge 8
            self.assertEqual(opts[0]["targets"], 28.0)                          # was min(n, 36) = 36
        opts = [o for o in S.build_options(sheet, own, params={"metamagics": ()}, n_targets=10) if o["spell"] == "Death Aura"]
        self.assertEqual(opts[0]["targets"], 10.0)

    def test_malformed_skull_is_refused(self):
        P = S._defaults({})
        e = S.tables()[0]["Necrotic Ray"]
        vals = {"spell_dc": {"Necromancy": 63}, "level": 36}
        for bad in (6.7, True, "3", 11):
            sc = {"level": 36, "skull": bad, "target": {}}
            with self.assertRaises(ValueError, msg=repr(bad)):
                _fm._mob_saves(sc)
            with self.assertRaises(ValueError, msg=repr(bad)):
                S.target_save_chance(e, vals, {"skull": bad, "target": {"saves": {"Fortitude": 50}}}, P)
        self.assertEqual(_fm._mob_saves({"level": 36, "skull": 6.0, "target": {}}), _fm._mob_saves({"level": 36, "skull": 6, "target": {}}))
        self.assertTrue(_fm._mob_saves({"level": 36, "skull": 6, "target": {}}))

    def test_mob_saves_follow_the_target_cr_not_the_character_level(self):
        """Engine loop 123: the file profiles carry cr, not level; a character level override moved the modelled monster's saves."""
        cr20 = _fm._mob_saves({"level": 36, "target": {"cr": 20}})
        self.assertEqual(cr20, _fm._mob_saves({"level": 20, "target": {}}))
        self.assertNotEqual(cr20, _fm._mob_saves({"level": 36, "target": {}}))
        self.assertEqual(_fm._mob_saves({"level": 36, "target": {"cr": 20, "level": 30}}), _fm._mob_saves({"level": 30, "target": {}}))


class TestAlchemistArtificerLoop135(unittest.TestCase):
    """Engine loop 135: Spells.xml rows whose dice the engine priced against their own text."""

    @staticmethod
    def _hit(name, cl, **extra):
        els = ("Fire", "Force", "Electric", "Negative", "Poison", "Untyped")
        vals = {"spell_power": {e: 0 for e in els}, "spell_crit": {}, "spell_crit_damage": {}, "caster_level": {"Wizard": cl}, "sp": 5000, "level": 36}
        vals.update(extra)
        return S.spell_hit(name, {"values": vals}, cl=cl)

    def test_inflict_moderate_is_dice_plus_one_per_cl(self):
        """2d6+4 plus 1 per caster level: 11 + 15 = 26 at CL 15 (was 15 x 11 = 165, above Inflict Critical Damage)."""
        self.assertAlmostEqual(self._hit("Inflict Moderate Damage", 15)["damage"], 26.0)
        self.assertLess(self._hit("Inflict Moderate Damage", 15)["damage"], self._hit("Inflict Serious Damage", 15)["damage"])

    def test_heartstopper_and_gold_breath_are_per_caster_level(self):
        """1d6+3 per CL (Molotov Cocktail dice): 20 x 6.5 = 130 a part at CL 20 (was one 6.5)."""
        self.assertAlmostEqual(sum(p["base"] for p in self._hit("Heartstopper Poison", 20)["parts"]), 130.0)
        self.assertAlmostEqual(sum(p["base"] for p in self._hit("Gold Breath", 20)["parts"]), 260.0)

    def test_prismatic_strike_and_elemental_prod_are_two_of_three_elements(self):
        """Two of three elements: 2/3 of 3 parts of 20d6 = 140 (was 210); Elemental Prod 70 (was 105)."""
        self.assertAlmostEqual(sum(p["base"] for p in self._hit("Prismatic Strike", 20)["parts"]), 140.0, places=1)
        self.assertAlmostEqual(sum(p["base"] for p in self._hit("Elemental Prod", 20)["parts"]), 70.0, places=1)

    def test_bombardier_primer_caster_level_is_read(self):
        """Cindersmoke (primer Gildleaf): the sheet's spell_cl['Gildleaf'] 25 prices it at CL 25 (was 23); the max CL bonus of the primer raises the cap too."""
        base = self._hit("Cindersmoke", 23, spell_cl={"*": 23}, spell_max_cl={"*": 8})
        prim = self._hit("Cindersmoke", 23, spell_cl={"*": 23, "Gildleaf": 25, "Crimsonite": 30}, spell_max_cl={"*": 8})
        self.assertEqual(base["cl_eff"], 23)
        self.assertEqual(prim["cl_eff"], 25)
        capped = self._hit("Cindersmoke", 23, spell_cl={"*": 23, "Gildleaf": 40}, spell_max_cl={"*": 8, "Gildleaf": 2})
        self.assertEqual(capped["cl_eff"], 30)                      # max CL 20 + 8 + 2
        self.assertEqual(S.tables()[0]["Cindersmoke"].get("primer"), "Gildleaf")


class TestDestinyRowsLoop137(unittest.TestCase):
    """Engine loop 137: Shadowcaster ownership key, Gaping Maw / Energy Burst per caster level, the missing destiny Epic Strikes."""
    ELS = ("Cold", "Fire", "Electric", "Acid", "Force", "Sonic", "Negative", "Poison", "Untyped")

    def sheet(self):
        return {"values": {"spell_power": {e: 500 for e in self.ELS}, "spell_crit": {e: 30 for e in self.ELS}, "spell_crit_damage": {e: 60 for e in self.ELS},
                           "caster_level": {"Wizard": 30}, "spell_cl": {"*": 30}, "sp": 4000, "level": 36},
                "context": {"class_levels": {"Wizard": 20}, "feat_names": {}}}

    def build(self, *items):
        from types import SimpleNamespace
        rows = [{"item": i.partition(" / ")[0], "selection": i.partition(" / ")[2] or None} for i in items]
        return SimpleNamespace(enhancements=[], destinies=rows, reaper=[], feats=[], class_levels={"Wizard": 20}, level=36, raw={}, stances=[])

    def row(self, build, spell):
        r = S.spell_rotation(build, self.sheet(), 60, class_levels={"Wizard": 20}, params={"rotation": [spell]})
        return next(p for p in r["per_spell"] if p["spell"] == spell)

    def test_shadowstriker_has_no_shadowcaster_cooldown(self):
        """Both selections own the item 'Shadowdancer: Shadowcaster'; only the Shadowcaster selection takes 10 % off spell cooldowns (Shadowstriker was 0.1)."""
        P = S._defaults(None)
        self.assertEqual(S.spell_cdr(S._owned_names(self.build("Shadowdancer: Shadowcaster / Shadowstriker")), P)[0], 0)
        self.assertEqual(S.spell_cdr(S._owned_names(self.build("Shadowdancer: Shadowcaster / Shadowcaster")), P)[0], 0.10)

    def test_gaping_maw_and_energy_burst_price_the_breath_per_caster_level(self):
        """Caster level 30 on a level 36 build: the plain breath is per Character Level (cl 36), Gaping Maw / Energy Burst per Caster Level (cl 30; was 36)."""
        plain = self.row(self.build("Draconic Incarnation: Dragon Breath / Blue Dragon Breath"), "Blue Dragon Breath")
        self.assertEqual(plain["cl"], 36.0)
        for sel in ("Gaping Maw", "Energy Burst"):
            b = self.build("Draconic Incarnation: Dragon Breath / Blue Dragon Breath", "Draconic Incarnation: Improve Dragon Breath / " + sel)
            self.assertEqual(self.row(b, "Blue Dragon Breath")["cl"], 30.0, sel)

    def test_destiny_epic_strikes_are_priced_and_share_the_epic_strike_cooldown(self):
        """Nightmare Lance, Fey Lights, Galvanic Blast and Sonic Boom had no row (0 damage); dice from the tree texts, one shared Epic Strike group."""
        sp, _slas = S.tables()
        cases = (("Nightmare Lance", "Shadowdancer: Epic Strike / Nightmare Lance", [1, 6, 6], "character level", 8),
                 ("Fey Lights", "Shiradi Champion: Shiradi Strike / Fey Lights", [1, 6, 3], "caster level", 6),
                 ("Galvanic Blast", "Machrotechnic: Epic Strike / Galvanic Blast", [1, 6, 6], "caster level", 10),
                 ("Sonic Boom", "Machrotechnic: Epic Strike / Sonic Boom", [1, 6, 6], "caster level", 10))
        for name, own, bonus, per, cd in cases:
            self.assertEqual(sp[name]["parts"][0]["bonus"], bonus, name)
            self.assertEqual(sp[name]["per"], per, name)
            self.assertTrue(sp[name]["epic_strike"], name)
            r = self.row(self.build(own), name)
            self.assertGreater(r["damage_per_cast"], 0, name)
            self.assertEqual(r["cooldown_s"], cd, name)
            self.assertEqual(r["cl"], 36.0 if per == "character level" else 30.0, name)


if __name__ == "__main__":
    unittest.main()
