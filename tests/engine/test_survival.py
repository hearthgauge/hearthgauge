"""Tests de ddoengine.reaper, ddoengine.scenario et ddoengine.survival (contrat §6 et §7)."""
import copy
import os
import unittest

from ddoengine import reaper, scenario, survival

CAL_ANCHOR = copy.deepcopy(survival.DEFAULT_ANCHORS[0])
SHEET_CAL = {"values": dict(CAL_ANCHOR["stats"])}
# Exemple chiffré de formules-defense §5.4 : HP 5000, PRR 300, MRR 140, dodge 40 %, phi 0,6.
# Le texte dit « light » mais MRR 140 dépasse le cap léger (100) : les chiffres supposent MRR 140 non plafonné.
# Fortification 500 et p_crit 0 : pas de pénalité de crit, comme dans l'exemple.
SHEET_EX = {"values": {"hp": 5000, "prr": 300, "mrr": 140, "dodge": 40, "fortification": 500}}
NO_CRIT = {"p_crit": 0.0}


class ReaperTables(unittest.TestCase):
    def test_wiki_table(self):
        for s, (dq, dr, taken, heal_c, heal_o, cc, death) in reaper.WIKI_TABLE.items():
            self.assertAlmostEqual(reaper.DMG_QUEST[s] * 100, dq, delta=0.06, msg=f"quêtes R{s}")
            self.assertAlmostEqual(reaper.DMG_RAID[s] * 100, dr, delta=1e-9, msg=f"raids R{s}")
            self.assertAlmostEqual(reaper.TAKEN[s], taken, delta=0.05, msg=f"subis R{s}")
            self.assertAlmostEqual(reaper.SELF_HEAL_COMBAT[s] * 100, heal_c, delta=1e-9)
            self.assertAlmostEqual(reaper.HEAL_OTHER[s] * 100, heal_o, delta=1e-9)
            self.assertAlmostEqual(reaper.CC[s] * 100, cc, delta=1e-9)
            self.assertEqual(reaper.DEATH_TIMER[s], death)

    def test_table_beats_text_formula_r7_r10(self):
        """Contradiction n°2 : 25/20/15/10 % (tableau), pas 5/(4s-8) = 25/20,8/17,9/15,6 %."""
        self.assertEqual([round(reaper.DMG_QUEST[s], 4) for s in (7, 8, 9, 10)], [0.25, 0.2, 0.15, 0.1])
        self.assertNotAlmostEqual(reaper.DMG_QUEST[8], 5 / (4 * 8 - 8), places=3)

    def test_callable_and_dict(self):
        self.assertEqual(reaper.DMG_QUEST(7), reaper.DMG_QUEST[7])
        self.assertEqual(reaper.CONC_BYPASS(3), 20)
        with self.assertRaises(ValueError):
            reaper.CONC_BYPASS(11)

    def test_functions_and_skull_zero(self):
        self.assertEqual(reaper.dmg_dealt(0), 1.0)
        self.assertEqual(reaper.dmg_taken(0), 1.0)
        self.assertAlmostEqual(reaper.dmg_taken(10), 11.1)
        self.assertAlmostEqual(reaper.dmg_dealt(6, "raids"), 0.45)
        self.assertAlmostEqual(reaper.dmg_dealt(6), 20 / 66)
        for bad in (-1, 11, 2.5, "x", None):
            with self.assertRaises(ValueError):
                reaper.dmg_taken(bad)
        with self.assertRaises(ValueError):
            reaper.dmg_dealt(3, "delve")

    def test_bypass_table(self):
        """formules-defense §5.4 : bypass Conc 10..30 (plafond 30), Incorp 5..35 (plafond 35)."""
        self.assertEqual([reaper.CONC_BYPASS[s] for s in range(1, 11)], [10, 15, 20, 25, 30, 30, 30, 30, 30, 30])
        self.assertEqual([reaper.INC_BYPASS[s] for s in range(1, 11)], [5, 10, 15, 20, 25, 30, 35, 35, 35, 35])
        self.assertEqual(reaper.conc_bypass(0), 0.0)

    def test_cc_duration_floor(self):
        self.assertEqual(reaper.cc_duration(30, 10), 6.0)             # 30 x 8 % = 2,4 -> plancher 6 s
        self.assertAlmostEqual(reaper.cc_duration(30, 1), 13.2)       # 30 x 44 %
        self.assertEqual(reaper.cc_duration(4, 10), 4.0)              # une base < 6 s n'est pas rallongée
        self.assertEqual(reaper.cc_duration(12, 0), 12.0)

    def test_pressure_relative_to_r1(self):
        """formules-defense §2 : pression relative à R1, quêtes R3 2,3, R6 9,9, R8 24, R10 71 ; raids R6 6,7, R8 13,4, R10 31."""
        base_q, base_r = reaper.pressure(1), reaper.pressure(1, "raids")
        for s, want in ((3, 2.3), (6, 9.9), (8, 24), (10, 71)):
            self.assertAlmostEqual(reaper.pressure(s) / base_q, want, delta=want * 0.03)
        for s, want in ((6, 6.7), (8, 13.4), (10, 31)):
            self.assertAlmostEqual(reaper.pressure(s, "raids") / base_r, want, delta=want * 0.03)


class Scenarios(unittest.TestCase):
    def test_profiles_exist_and_shape(self):
        self.assertEqual(set(scenario.PROFILES), {"P0", "P_reaper", "P_boss"})
        for name in scenario.PROFILES:
            sc = scenario.get(name)
            for key in ("name", "stances", "buffs", "skull", "content", "target", "fight_s", "builder_fidelity",
                        "notes"):
                self.assertIn(key, sc)
            for key in ("dr_frac", "prr", "mrr", "fortification", "ac", "hp", "cr", "vuln", "helpless_frac"):
                self.assertIn(key, sc["target"])
            self.assertEqual(sc["name"], name)

    def test_p0_reaper_off_and_p_reaper_stance(self):
        self.assertEqual(scenario.get("P0")["skull"], 0)
        self.assertNotIn("Reaper", scenario.get("P0")["stances"])
        pr = scenario.get("P_reaper")
        self.assertIn("Reaper", pr["stances"])
        self.assertTrue(1 <= pr["skull"] <= 10)

    def test_overrides_and_isolation(self):
        sc = scenario.get("P_reaper", skull=9, target={"prr": 50}, stances=["Reaper", "Power Attack"])
        self.assertEqual(sc["skull"], 9)
        self.assertEqual(sc["target"]["prr"], 50)
        self.assertIn("dr_frac", sc["target"])                       # fusion, pas remplacement
        self.assertEqual(sc["stances"], {"Reaper", "Power Attack"})
        sc["target"]["prr"] = 999
        sc["stances"].add("X")
        self.assertEqual(scenario.get("P_reaper")["target"]["prr"], 0.0)
        self.assertNotIn("X", scenario.PROFILES["P_reaper"]["stances"])

    def test_invalid(self):
        with self.assertRaises(KeyError):
            scenario.get("P_inconnu")
        for bad in ({"skull": 11}, {"skull": -1}, {"skull": 2.5}, {"content": "delve"}, {"fight_s": 0}):
            with self.assertRaises(ValueError, msg=str(bad)):
                scenario.get("P0", **bad)

    def test_boss_target_declares_unknowns(self):
        boss = scenario.get("P_boss")
        self.assertGreaterEqual(boss["target"]["fortification"], 175)
        self.assertEqual(boss["target_levels"]["hp"], "D")


class Ehp(unittest.TestCase):
    """Exemple chiffré de formules-defense §5.4 (tolérance 3 %)."""

    @classmethod
    def setUpClass(cls):
        cls.res = survival.evaluate(SHEET_EX, scenario.get("P_reaper"), 45.0, NO_CRIT)

    def assertNear(self, got, want):
        self.assertAlmostEqual(got / want, 1.0, delta=0.03, msg=f"{got:.0f} vs {want}")

    def test_mixed(self):
        for s, want in ((1, 16200), (3, 9700), (5, 5400), (6, 4100), (8, 2600), (10, 1750)):
            self.assertNear(self.res["ehp"][s], want)

    def test_physical_only(self):
        for s, want in ((1, 27800), (3, 16700), (5, 9300), (6, 7100), (8, 4400), (10, 3000)):
            self.assertNear(self.res["ehp_phys"][s], want)

    def test_magic_only(self):
        for s, want in ((1, 10000), (3, 6000), (5, 3300), (6, 2600), (8, 1600), (10, 1100)):
            self.assertNear(self.res["ehp_mag"][s], want)

    def test_marginal_values(self):
        """+10 PRR à 300 PRR = +2,5 % d'EHP physique ; dodge 40 -> 48 % = +15 %."""
        more = {"values": dict(SHEET_EX["values"], prr=310)}
        r2 = survival.evaluate(more, scenario.get("P_reaper"), 45.0, NO_CRIT)
        self.assertAlmostEqual(r2["ehp_phys"][5] / self.res["ehp_phys"][5], 1.025, delta=0.002)
        d48 = {"values": dict(SHEET_EX["values"], dodge=48)}
        r3 = survival.evaluate(d48, scenario.get("P_reaper"), 45.0, NO_CRIT)
        self.assertAlmostEqual(r3["ehp_phys"][5] / self.res["ehp_phys"][5], 1.2 / 1.2 * (0.6 / 0.52), delta=1e-6)

    def test_result_shape(self):
        for key in ("ehp", "ehp_phys", "ehp_mag", "margin", "skull", "guards", "params", "assumptions", "levels"):
            self.assertIn(key, self.res)
        self.assertEqual(set(self.res["ehp"]), set(range(1, 11)))
        self.assertEqual(set(self.res["skull"]), {"solo_current", "solo_old", "group"})
        self.assertIn(self.res["levels"]["ehp_mag"], "EMCD")


class Mitigation(unittest.TestCase):
    def inputs(self, **values):
        base = {"hp": 5000, "prr": 300, "mrr": 140, "dodge": 40, "fortification": 500}
        return survival.read_inputs({"values": dict(base, **values)}, survival.DEFAULT_PARAMS)

    def mit(self, s=1, **values):
        return survival.mitigation(self.inputs(**values), s, 0.6, dict(survival.DEFAULT_PARAMS, p_crit=0.0))

    def test_concealment_and_incorporeality_bypass(self):
        m = self.mit(2, concealment=20, incorporeality=12)
        self.assertAlmostEqual(m["p_conc"], 0.05)          # 20 - 15
        self.assertAlmostEqual(m["p_inc"], 0.02)           # 12 - 10
        self.assertEqual(self.mit(5, concealment=30, incorporeality=15)["p_conc"], 0.0)
        self.assertEqual(self.mit(5, concealment=30, incorporeality=15)["p_inc"], 0.0)

    def test_concealment_raises_ehp(self):
        base = survival.evaluate(SHEET_EX, scenario.get("P_reaper"), 45, NO_CRIT)["ehp_phys"][1]
        conc = {"values": dict(SHEET_EX["values"], concealment=40)}
        better = survival.evaluate(conc, scenario.get("P_reaper"), 45, NO_CRIT)["ehp_phys"][1]
        self.assertAlmostEqual(better / base, 1 / (1 - 0.30), delta=1e-6)    # R1 : 40 - 10 = 30 %

    def test_dodge_temp_uncapped_and_hard_ceiling(self):
        self.assertAlmostEqual(self.inputs(dodge=40, dodge_cap=25, dodge_temp=25)["dodge"], 50)
        self.assertEqual(self.inputs(dodge=90, dodge_temp=50)["dodge"], 95)
        self.assertEqual(self.inputs(dodge=40, dodge_eff=33)["dodge"], 33)

    def test_mrr_cap(self):
        self.assertEqual(self.inputs(mrr=140, mrr_cap=100)["mrr"], 100)
        self.assertEqual(self.inputs(mrr=140, mrr_cap=0)["mrr"], 140)             # 0 = pas de cap
        self.assertEqual(self.inputs(mrr=140, mrr_eff=120)["mrr"], 120)
        self.assertEqual(self.inputs(mrr=140, armor_type="cloth")["mrr"], 50)
        self.assertEqual(self.inputs(mrr=140, armor_type="light")["mrr"], 100)
        self.assertEqual(self.inputs(mrr=140, armor_type="heavy")["mrr"], 140)

    def test_crit_penalty_depends_on_fortification(self):
        p = survival.DEFAULT_PARAMS
        self.assertEqual(survival.crit_factor(377, p), 1.0)                       # 377 - 210 >= 100
        self.assertGreater(survival.crit_factor(210, p), survival.crit_factor(260, p))
        self.assertAlmostEqual(survival.crit_factor(0, p), 1 + p["p_crit"] * (p["mult_crit"] - 1))

    def test_ac_roll_optional(self):
        p = dict(survival.DEFAULT_PARAMS, p_crit=0.0)
        inp = self.inputs(ac=300)
        self.assertEqual(survival.mitigation(inp, 1, 0.6, p)["p_ac"], 1.0)        # désactivé par défaut
        p2 = dict(p, ac_mob_attack=100)
        self.assertAlmostEqual(survival.mitigation(inp, 1, 0.6, p2)["p_ac"], 110.5 / 600)
        self.assertEqual(survival.p_hit_ac(10, 1000), 0.95)
        self.assertEqual(survival.p_hit_ac(1000, 1), 0.05)

    def test_healing_adds_to_margin(self):
        base = survival.evaluate(SHEET_EX, scenario.get("P_reaper"), 45)["margin"]
        healed = {"values": dict(SHEET_EX["values"], self_heal=100, healing_amp=100)}
        more = survival.evaluate(healed, scenario.get("P_reaper"), 45)["margin"]
        self.assertGreater(more[1], base[1])
        self.assertAlmostEqual(more[1] / base[1], (5000 + 30 * 100 * 0.4 * 2) / 5000, delta=1e-9)
        self.assertGreater(more[1] / base[1], more[10] / base[10])               # l'autosoin vaut moins à R10

    def test_missing_fields_are_assumed(self):
        res = survival.evaluate({"values": {"hp": 4000}}, scenario.get("P_reaper"), 40)
        self.assertTrue(any("prr" in a for a in res["assumptions"]))
        with self.assertRaises(ValueError):
            survival.evaluate({"values": {}}, scenario.get("P_reaper"), 40)

    def test_margin_decreases_with_skull_and_scales_with_dps(self):
        m = survival.evaluate(SHEET_CAL, scenario.get("P_reaper"), 45)["margin"]
        self.assertEqual(sorted(m, reverse=False), list(range(1, 11)))
        values = [m[s] for s in range(1, 11)]
        self.assertEqual(values, sorted(values, reverse=True))
        m2 = survival.evaluate(SHEET_CAL, scenario.get("P_reaper"), 90)["margin"]
        self.assertAlmostEqual(m2[4] / m[4], 2.0)

    def test_raids_use_raid_table(self):
        q = survival.evaluate(SHEET_CAL, scenario.get("P_reaper", content="quests"), 45)["margin"]
        r = survival.evaluate(SHEET_CAL, scenario.get("P_reaper", content="raids"), 45)["margin"]
        self.assertAlmostEqual(r[8] / q[8], reaper.DMG_RAID[8] / reaper.DMG_QUEST[8])


class Calibration(unittest.TestCase):
    def test_anchor_returns_its_declared_skulls(self):
        """L ancrage de calibration ressort à ses propres skulls 6/8/10, avec intervalle encadrant."""
        res = survival.evaluate(SHEET_CAL, scenario.get("P_reaper"), CAL_ANCHOR["dps_idx"])
        self.assertEqual({k: v[1] for k, v in res["skull"].items()}, {"solo_current": 6, "solo_old": 8, "group": 10})
        for lo, mid, hi in res["skull"].values():
            self.assertLessEqual(lo, mid)
            self.assertLessEqual(mid, hi)
        self.assertEqual(res["skull"]["solo_current"], (5, 6, 7))
        self.assertEqual(res["skull"]["solo_old"], (7, 8, 9))
        self.assertEqual(res["skull"]["group"], (9, 10, 10))

    def test_calibrate_from_benchmarks_file(self):
        anchors = survival.load_anchors()
        self.assertEqual([a["id"] for a in anchors], [survival.CALIBRATION_ANCHOR])
        cal = survival.calibrate(anchors)
        self.assertEqual(cal["anchors"], [survival.CALIBRATION_ANCHOR])
        params = dict(survival.DEFAULT_PARAMS, theta=cal["theta"])
        res = survival.evaluate(SHEET_CAL, scenario.get("P_reaper"), anchors[0]["dps_idx"], params)
        self.assertEqual([v[1] for v in res["skull"].values()], [6, 8, 10])

    def test_theta_is_margin_at_declared_skull(self):
        cal = survival.calibrate([CAL_ANCHOR])
        marg = survival.evaluate(SHEET_CAL, scenario.get("P_reaper"), CAL_ANCHOR["dps_idx"])["margin"]
        th = cal["theta"]["quests"]
        self.assertAlmostEqual(th["solo_current"]["0.6"]["mid"], marg[6], delta=marg[6] * 1e-9)
        self.assertAlmostEqual(th["solo_old"]["0.6"]["mid"], marg[8], delta=marg[8] * 1e-9)
        self.assertAlmostEqual(th["group"]["0.6"]["mid"], marg[10], delta=marg[10] * 1e-9)
        self.assertAlmostEqual(th["solo_current"]["0.6"]["min"], marg[7], delta=marg[7] * 1e-9)
        self.assertAlmostEqual(th["solo_current"]["0.6"]["max"], marg[5], delta=marg[5] * 1e-9)
        for ctx in th.values():
            for k in ("0.5", "0.6", "0.8"):
                self.assertLess(ctx[k]["min"], ctx[k]["mid"])
                self.assertLess(ctx[k]["mid"], ctx[k]["max"])

    def test_default_params_match_calibration(self):
        cal = survival.calibrate(survival.DEFAULT_ANCHORS)
        self.assertEqual(survival.DEFAULT_PARAMS["theta"], cal["theta"])
        self.assertEqual(survival.DEFAULT_PARAMS["date"], "2026-11-05")

    def test_scale_invariance_of_dps_idx(self):
        """Recalibrer avec une autre échelle de dps_idx redonne les mêmes skulls."""
        anchor = dict(CAL_ANCHOR, dps_idx=100.0)
        params = dict(survival.DEFAULT_PARAMS, theta=survival.calibrate([anchor])["theta"])
        res = survival.evaluate(SHEET_CAL, scenario.get("P_reaper"), 100.0, params)
        self.assertEqual([v[1] for v in res["skull"].values()], [6, 8, 10])

    def test_model_change_recalibrates_theta(self):
        """Changer un paramètre du modèle recalibre l'ancrage : il garde ses skulls déclarés."""
        for over in ({"p_crit": 0.2}, {"bypass_mob": 330.0}, {"phi_grid": (0.4, 0.6, 0.9)}, {"ac_mob_attack": 100}):
            res = survival.evaluate(SHEET_CAL, scenario.get("P_reaper"), 45.0, over)
            self.assertEqual([v[1] for v in res["skull"].values()], [6, 8, 10], msg=str(over))

    def test_better_build_holds_higher_skull(self):
        strong = {"values": dict(CAL_ANCHOR["stats"], hp=6200, prr=354, mrr=170, dodge=29, fortification=374)}
        weak = {"values": dict(CAL_ANCHOR["stats"], hp=3000, prr=150, mrr=80)}
        s = lambda sh: survival.evaluate(sh, scenario.get("P_reaper"), 45.0)["skull"]
        self.assertGreaterEqual(s(strong)["solo_current"][1], 6)
        self.assertGreaterEqual(s(strong)["solo_old"][1], 8)
        m = lambda sh: survival.evaluate(sh, scenario.get("P_reaper"), 45.0)["margin"][8]
        self.assertGreater(m(strong), m(SHEET_CAL))
        self.assertLess(s(weak)["solo_current"][1], 6)
        self.assertLess(s(weak)["group"][1], 10)

    def test_interval_widens_with_phi_sweep(self):
        """Un build très physique ou très magique voit son intervalle s'élargir avec phi."""
        caster = {"values": {"hp": 3800, "prr": 80, "mrr": 100, "dodge": 25, "fortification": 220}}
        lo, mid, hi = survival.evaluate(caster, scenario.get("P_reaper"), 45.0)["skull"]["solo_current"]
        self.assertLessEqual(lo, mid)
        self.assertLessEqual(mid, hi)
        self.assertLess(mid, 6)

    def test_skipped_anchors(self):
        bad = [dict(CAL_ANCHOR, id="no-idx", dps_idx=None), dict(CAL_ANCHOR, id="no-claims", claims={}),
               {"id": "no-hp", "stats": {"prr": 1}, "claims": {"group": 10}, "dps_idx": 5}]
        cal = survival.calibrate(bad + [CAL_ANCHOR])
        self.assertEqual({s["id"] for s in cal["skipped"]}, {"no-idx", "no-claims", "no-hp"})
        self.assertEqual(cal["anchors"], [survival.CALIBRATION_ANCHOR])
        with self.assertRaises(ValueError):
            survival.calibrate(bad)

    def test_two_anchors_geometric_mean(self):
        barb = {"id": "barb", "dps_idx": 46.78, "claims": CAL_ANCHOR["claims"],
                "stats": dict(CAL_ANCHOR["stats"], hp=6200, prr=354, mrr=170, dodge=29, fortification=374)}
        cal = survival.calibrate([CAL_ANCHOR, barb])
        mids = [survival.calibrate([a])["theta"]["quests"]["solo_current"]["0.6"]["mid"] for a in (CAL_ANCHOR, barb)]
        self.assertAlmostEqual(cal["theta"]["quests"]["solo_current"]["0.6"]["mid"], (mids[0] * mids[1]) ** 0.5,
                               delta=mids[0] * 1e-9)
        self.assertGreater(mids[1], mids[0])


class Guards(unittest.TestCase):
    def test_each_guard_has_source_and_rule(self):
        res = survival.evaluate(SHEET_CAL, scenario.get("P_reaper"), 45)
        names = {g["name"] for g in res["guards"]}
        self.assertEqual(len(names), len(res["guards"]))
        for g in res["guards"]:
            for key in ("name", "ok", "value", "rule", "source"):
                self.assertIn(key, g)
            self.assertTrue(g["source"] and g["rule"])

    def test_floor(self):
        self.assertTrue(survival.guard_hp_prr_floor({"values": {"hp": 2000, "prr": 200}})["ok"])
        self.assertFalse(survival.guard_hp_prr_floor({"values": {"hp": 1999, "prr": 400}})["ok"])
        self.assertFalse(survival.guard_hp_prr_floor({"values": {"hp": 4000, "prr": 199}})["ok"])
        self.assertIsNone(survival.guard_hp_prr_floor({"values": {"hp": 4000}})["ok"])

    def test_melee_range_uses_effective_values(self):
        ok = survival.guard_defense_range({"values": dict(CAL_ANCHOR["stats"], hp=5200, dodge_eff=31)}, "melee")
        self.assertTrue(ok["ok"])
        self.assertFalse(survival.guard_defense_range(SHEET_CAL, "melee")["ok"])          # 4900 PV < 5000
        no_dodge = survival.guard_defense_range({"values": dict(CAL_ANCHOR["stats"], hp=5200, dodge_eff=20)}, "melee")
        self.assertFalse(no_dodge["ok"])                                                      # dodge_eff prime sur dodge
        low = survival.guard_defense_range({"values": dict(CAL_ANCHOR["stats"], hp=4000)}, "melee")
        self.assertFalse(low["ok"])
        self.assertIn("PV", low["source"])
        self.assertFalse(survival.guard_defense_range(SHEET_EX, "tank")["ok"])
        self.assertFalse(survival.guard_defense_range(SHEET_EX, "ranged")["applies"])

    def test_crit_immunity_and_fort_bypass(self):
        self.assertTrue(survival.guard_crit_immunity({"values": {"fortification": 310}})["ok"])
        self.assertFalse(survival.guard_crit_immunity({"values": {"fortification": 309}})["ok"])
        self.assertFalse(survival.guard_fort_bypass(SHEET_CAL)["ok"])              # 122 < 175
        self.assertTrue(survival.guard_fort_bypass({"values": {"fort_bypass": 180}})["ok"])
        self.assertEqual(survival.guard_fort_bypass(SHEET_CAL)["kind"], "offense")

    def test_mrr_cap_guard(self):
        over = survival.guard_mrr_under_cap({"values": {"mrr": 140, "mrr_cap": 100}})
        self.assertFalse(over["ok"])
        self.assertEqual(over["value"]["perdu"], 40)
        self.assertTrue(survival.guard_mrr_under_cap({"values": {"mrr": 140, "mrr_cap": 0}})["ok"])
        self.assertFalse(survival.guard_mrr_under_cap({"values": {"mrr": 60, "armor_type": "cloth"}})["ok"])

    def test_mrr_cap_none_means_no_cap(self):
        """Engine loop 119: a sheet mrr_cap None (Heavy stance, armor_type cloth) is no cap, not the cloth cap."""
        v = {"mrr": 140, "mrr_cap": None, "armor_type": "cloth"}
        self.assertTrue(survival.guard_mrr_under_cap({"values": v})["ok"])
        self.assertEqual(survival._effective_mrr(v, []), 140.0)
        self.assertEqual(survival._effective_mrr({"mrr": 140, "armor_type": "cloth"}, []), 50.0)   # key absent: armour type

    def test_tank_intimidate_only_for_tanks(self):
        self.assertFalse(survival.guard_tank_intimidate({"values": {}}, "melee")["applies"])
        self.assertTrue(survival.guard_tank_intimidate({"values": {"intimidate": 120}}, "tank")["ok"])
        self.assertFalse(survival.guard_tank_intimidate({"values": {"skills": {"Intimidate": 80}}}, "tank")["ok"])
        names = [g["name"] for g in survival.run_guards(SHEET_CAL, {"role": "tank"})]
        self.assertIn("Intimidate du tank", names)
        names = [g["name"] for g in survival.run_guards(SHEET_CAL, {})]
        self.assertNotIn("Intimidate du tank", names)


# ===================================================================================================================
# Round 7 (WP6): ehp_report, hit models, saves, sustain, absolute skull, tank verdict.  Numbers are pinned through relations.
# ===================================================================================================================
import io
import json
import types
from contextlib import redirect_stdout

from tests.engine.r7_schema import check as schema_check, load as load_fixture

BASE = {"hp": 6000, "prr": 300, "mrr": 150, "dodge": 30, "ac": 150, "fortification": 400, "concealment": 0, "incorporeality": 0,
        "save_fort": 90, "save_ref": 80, "save_will": 70}


def sh(**kw):
    return {"values": dict(BASE, **kw)}


def rep(sheet, sc=None, **kw):
    return survival.ehp_report(sheet, dict(sc or {}, skull=kw.pop("skull", 6)), **kw)


class ReportContract(unittest.TestCase):
    def test_schema_on_wp0_fixture_sheet(self):
        r = survival.ehp_report(load_fixture("sheet"))
        schema_check(r, "ehp_report")
        for k in ("ehp_phys", "ehp_mag", "ehp_elem", "ttl", "ehp_time", "p_hit_m", "sustain", "skull_interval", "interval", "assumptions",
                  "evidence", "reaper_points_assumed"):
            self.assertIn(k, r)

    def test_interval_brackets_point(self):
        r = rep(sh(prr_raw=-50, prr=-50))
        lo, hi = r["interval"]["neg_prr_form"]
        self.assertLessEqual(lo, r["ehp_phys"] + 1e-9)
        self.assertGreaterEqual(hi, r["ehp_phys"] - 1e-9)
        self.assertLess(lo, hi)
        lo, hi = r["interval"]["ac_mob_model"]
        self.assertTrue(lo <= r["ehp_phys"] <= hi)

    def test_reaper_points_flag(self):
        self.assertTrue(rep(sh(assumed=["reaper_points_assumed"]))["reaper_points_assumed"])
        r = rep(sh())
        self.assertFalse(r["reaper_points_assumed"])
        self.assertTrue(r["reaper_points_missing"])
        self.assertTrue(any("no Reaper points" in a for a in r["assumptions"]))

    def test_bad_skull_and_params_end_with_fix(self):
        with self.assertRaises(ValueError):
            survival.ehp_report(sh(), skull=11)
        with self.assertRaises(survival.EhpError) as cm:
            survival.ehp_report(sh(), params={"ac_mob_model": "nope"})
        self.assertTrue(str(cm.exception).splitlines()[-1].startswith("Fix:"))

    def test_params_have_evidence_and_ranges(self):
        for k in survival.PARAMS:
            self.assertIn(survival.PARAMS_META[k][0], "EMCD", k)
            self.assertTrue(survival.PARAMS_META[k][1], k)
            if survival.PARAMS_META[k][0] == "D" and k not in survival.PARAM_CHOICES:
                if isinstance(survival.PARAMS[k], (int, float)):
                    self.assertIn(k, survival.PARAM_RANGES, f"{k} is a D constant without a range")

    def test_fort_bypass_single_assumption(self):
        self.assertEqual(survival.FORT_BYPASS_MOB, 210.0)
        self.assertEqual(survival.FORT_BYPASS_MOB, survival.DEFAULT_PARAMS["bypass_mob"])
        lo = survival.crit_factor_r7(150, survival.r7_params())
        self.assertAlmostEqual(lo, 1.25)       # cap
        self.assertAlmostEqual(survival.crit_factor_r7(400, survival.r7_params()), 1.0)
        self.assertAlmostEqual(survival.crit_factor_r7(0, survival.r7_params(None) | {"crit_cap": 1.1}), 1.1)


class HitModels(unittest.TestCase):
    def test_ac_monotonic_both_models(self):
        for model in survival.HIT_MODELS:
            prev_p, prev_e = 2.0, 0.0
            for ac in range(40, 400, 20):
                p = survival.p_hit_model(ac, 90, model)
                e = rep(sh(ac=ac), params={"ac_mob_model": model})["ehp_phys"]
                self.assertLessEqual(p, prev_p + 1e-12, (model, ac))
                self.assertGreaterEqual(e, prev_e - 1e-9, (model, ac))
                prev_p, prev_e = p, e

    def test_d20_roll_and_bounds(self):
        self.assertAlmostEqual(survival.p_hit_model(100, 90, "d20"), 0.55)       # (21 + 90 - 100) / 20
        self.assertEqual(survival.p_hit_model(500, 90, "d20"), 0.05)
        self.assertEqual(survival.p_hit_model(10, 90, "d20"), 0.95)
        self.assertAlmostEqual(survival.p_hit_model(201, 90, "wiki_ratio"), (90 + 10.5) / 402)

    def test_wiki_halving(self):
        a, b = survival.p_hit_model(160, 150, "wiki_ratio"), survival.p_hit_model(320, 150, "wiki_ratio")
        self.assertAlmostEqual(a / b, 2.0, places=9)

    def test_unknown_ac_gives_upper_bound(self):
        self.assertEqual(survival.p_hit_model(None, 90, "d20"), 0.95)


class PhysicalLayers(unittest.TestCase):
    def test_negative_prr_forms(self):
        self.assertAlmostEqual(survival.prr_factor(100), 0.5)
        self.assertEqual(survival.prr_factor(-40, "off"), 1.0)
        self.assertAlmostEqual(survival.prr_factor(-40, "linear"), 1.4)
        with self.assertRaises(survival.EhpError):
            survival.prr_factor(-1, "x")
        a = rep(sh(prr=-40), params={"neg_prr_form": "off"})["ehp_phys"]
        b = rep(sh(prr=-40), params={"neg_prr_form": "linear"})["ehp_phys"]
        self.assertGreater(a, b)

    def test_dr_flat_before_prr_and_floored(self):
        a = rep(sh())["ehp_phys"]
        b = rep(sh(dr_flat={"Physical": 100}))["ehp_phys"]
        self.assertGreater(b, a)
        huge = rep(sh(dr_flat={"Physical": 1e9}))["ehp_phys"]        # damage floors at min_tick, never negative
        self.assertTrue(huge > b and huge < float("inf"))

    def test_dr_minus_item_key_reduces_physical_only(self):
        """The sheet keys DR by effect Item: "-" is DR/- (engine loop 86); typed DR is dropped, energy damage never reduced."""
        a = rep(sh())
        b = rep(sh(dr_flat={"-": 100}))
        self.assertGreater(b["ehp_phys"], a["ehp_phys"])
        self.assertEqual(b["ehp_mag"], a["ehp_mag"])
        self.assertEqual(b["ehp_elem"], a["ehp_elem"])
        self.assertEqual(rep(sh(dr_flat={"Slash": 100, "Adamantine": 100}))["ehp_phys"], a["ehp_phys"])
        self.assertEqual(rep(sh(dr_flat={"-": 100}))["ehp_phys"], rep(sh(dr_flat={"Physical": 100}))["ehp_phys"])

    def test_dr_pct_scales_physical_damage_only(self):
        """Barbarian Damage Reduction x %: x % of each physical hit (engine loop 86); magical and elemental hits unchanged."""
        a = rep(sh())
        b = rep(sh(dr_pct=10.0))
        self.assertAlmostEqual(b["ehp_phys"] / a["ehp_phys"], 1 / 0.9, places=6)
        self.assertEqual(b["ehp_mag"], a["ehp_mag"])
        self.assertEqual(b["ehp_elem"], a["ehp_elem"])
        self.assertEqual(rep(sh(dr_pct=0.0))["ehp_phys"], a["ehp_phys"])

    def test_temp_dodge_uptime_param_reads_the_available_amount(self):
        """A sheet computed without a scenario uptime carries dodge_temp 0 and dodge_temp_available 50: the survival-side uptime still works."""
        base = rep(sh(dodge_temp=0.0, dodge_temp_available=50))["ehp_phys"]
        up = rep(sh(dodge_temp=0.0, dodge_temp_available=50), {"temp_dodge_uptime": 1.0})["ehp_phys"]
        self.assertGreater(up, base)
        self.assertAlmostEqual(up, rep(sh(dodge_temp=50), {"temp_dodge_uptime": 1.0})["ehp_phys"], places=9)
        self.assertEqual(base, rep(sh())["ehp_phys"])           # default uptime 0: unchanged

    def test_temp_hp_is_innermost_layer(self):
        a = rep(sh())
        b = rep(sh(temp_hp=1000))
        self.assertAlmostEqual(b["ehp_phys"] / a["ehp_phys"], 7000 / 6000, places=9)
        self.assertAlmostEqual(b["ehp_mag"] / a["ehp_mag"], 7000 / 6000, places=9)

    def test_conceal_dodge_uptime(self):
        base = rep(sh(dodge_temp=50))["ehp_phys"]
        up = rep(sh(dodge_temp=50), {"temp_dodge_uptime": 1.0})["ehp_phys"]
        half = rep(sh(dodge_temp=50), {"temp_dodge_uptime": 0.5})["ehp_phys"]
        self.assertGreater(up, half)
        self.assertGreater(half, base)
        capped = rep(sh(dodge=90, dodge_temp=50), {"temp_dodge_uptime": 1.0})["ehp_phys"]
        self.assertEqual(capped, rep(sh(dodge=95), {})["ehp_phys"])        # hard cap 95
        c0 = rep(sh(concealment=50))["ehp_phys"]
        self.assertGreater(c0, base * 0.99)

    def test_minimum_one_per_swing(self):
        r = rep(sh(dr_flat={"Physical": 1e9}, mrr=1e9))
        self.assertTrue(all(v > 0 for v in r["ehp_elem"].values()))


class Elements(unittest.TestCase):
    def test_resistance_then_absorption_then_mrr(self):
        p = survival.r7_params()
        inp = survival.read_inputs_r7(sh(energy_res={"fire": 100}, energy_abs={"Fire": 20}, mrr=100))
        d = 1000.0
        self.assertAlmostEqual(survival.taken_elem(inp, d, "Fire", p), (d - 100) * 0.8 * 0.5)
        self.assertAlmostEqual(survival.taken_elem(inp, d, "Cold", p), d * 0.5)

    def test_absorb_order_switch_differs_only_with_both(self):
        p = survival.r7_params()
        both = survival.read_inputs_r7(sh(energy_res={"Fire": 100}, energy_abs={"Fire": 20}, mrr=0))
        a = survival.taken_elem(both, 1000.0, "Fire", p, order="before_mrr")
        b = survival.taken_elem(both, 1000.0, "Fire", p, order="after_mrr")
        self.assertAlmostEqual(a, 720.0)
        self.assertAlmostEqual(b, 700.0)
        only = survival.read_inputs_r7(sh(energy_abs={"Fire": 20}, mrr=0))
        self.assertAlmostEqual(survival.taken_elem(only, 1000.0, "Fire", p, order="before_mrr"),
                               survival.taken_elem(only, 1000.0, "Fire", p, order="after_mrr"))
        r = rep(sh(energy_res={"Fire": 100}, energy_abs={"Fire": 20}))
        self.assertGreater(r["interval"]["absorb_order"][1], r["interval"]["absorb_order"][0])

    def test_elements_reported_and_ordered_by_protection(self):
        r = rep(sh(energy_res={"Fire": 500}, energy_abs={"Cold": 50}))
        self.assertEqual(set(r["ehp_elem"]), set(survival.ELEMENTS))
        self.assertGreater(r["ehp_elem"]["Fire"], r["ehp_mag"])
        self.assertGreater(r["ehp_elem"]["Cold"], r["ehp_mag"])
        self.assertAlmostEqual(r["ehp_elem"]["Poison"], r["ehp_mag"])


class R7VerificationFixes(unittest.TestCase):
    def test_reaper_row_is_not_scaled_twice(self):
        from ddoengine import monsters
        row = monsters.monster_at(34, "R10")
        mon = survival.monster_model(None, row, survival.r7_params())
        self.assertAlmostEqual(mon["dmg_per_hit"] * reaper.dmg_taken(10), row["dmg_per_hit"], places=4)
        self.assertAlmostEqual(mon["dmg_per_hit"] * mon["swings_per_s"], row["dps_in"] / row["dmg_per_hit"] * mon["dmg_per_hit"], places=4)
        plain = survival.monster_model(None, monsters.monster_at(34, "elite"), survival.r7_params())
        self.assertAlmostEqual(mon["dmg_per_hit"], plain["dmg_per_hit"] * (monsters.monster_at(34, "R10")["dmg_per_hit"] / reaper.dmg_taken(10) / plain["dmg_per_hit"]), places=4)

    def test_cr_only_target_sets_the_monster_level(self):
        p = survival.r7_params()
        by_cr = survival.monster_model({"target": {"cr": 20}}, None, p)
        by_level = survival.monster_model({"target": {"level": 20}}, None, p)
        self.assertEqual(by_cr["cr"], 20.0)         # was the default mob_cr (36.0): the legacy "cr" key was ignored
        self.assertEqual(by_cr["dmg_per_hit"], by_level["dmg_per_hit"])
        self.assertEqual(survival.monster_model({"target": {"level": 12, "cr": 20}}, None, p)["cr"], 12.0)

    def test_legacy_skull_path_weights_temporary_dodge(self):
        sc = {"skull": 6, "dps_idx": 1.0}
        a = survival.ehp_report(sh(dodge_temp=30.0), sc)["skull_interval"]
        b = survival.ehp_report(sh(), sc)["skull_interval"]
        self.assertEqual(a, b)                      # uptime 0 by default: no temporary dodge in either path

    def test_no_nat1_fail_is_per_save(self):
        inp = survival.read_inputs_r7(sh(save_fort=500, save_ref=500, save_will=500, no_nat1_fail=True))
        ex = survival.save_exposure(inp, 30.0, survival.r7_params())
        self.assertEqual(ex["ref"]["p_pass"], 1.0)
        self.assertEqual(ex["fort"]["p_pass"], 0.95)
        self.assertEqual(ex["will"]["p_pass"], 0.95)
        inp = survival.read_inputs_r7(sh(save_fort=500, save_ref=500, save_will=500, no_nat1_fail=True,
                                         no_nat1_fail_by_save={"Fortitude": True, "Reflex": True, "Will": False}))
        ex = survival.save_exposure(inp, 30.0, survival.r7_params())
        self.assertEqual((ex["fort"]["p_pass"], ex["ref"]["p_pass"], ex["will"]["p_pass"]), (1.0, 1.0, 0.95))


class Saves(unittest.TestCase):
    def test_pass_floor_and_ceiling(self):
        self.assertEqual(survival.p_save_pass(-100, 50), 0.05)       # natural 20
        self.assertEqual(survival.p_save_pass(500, 50), 0.95)        # natural 1 fails
        self.assertEqual(survival.p_save_pass(500, 50, no_nat1_fail=True), 1.0)
        self.assertAlmostEqual(survival.p_save_pass(40, 50), 0.55)

    def test_evasion_table(self):
        p = survival.r7_params()
        no = survival.read_inputs_r7(sh(save_ref=40))
        ev = survival.read_inputs_r7(sh(save_ref=40, evasion=True))
        a = survival.save_exposure(no, 50, p)["ref"]
        b = survival.save_exposure(ev, 50, p)["ref"]
        self.assertAlmostEqual(a["p_pass"], 0.55)
        self.assertAlmostEqual(a["expected_fraction"], 0.45 + 0.55 * 0.5)       # a pass still deals half without Evasion
        self.assertAlmostEqual(b["expected_fraction"], 0.45)                    # Evasion zeroes a passed Reflex save
        self.assertNotAlmostEqual(b["expected_fraction"], 0.45 * 0.5)           # a FAILED save is never halved (Improved Evasion)

    def test_fort_will_pass_negates(self):
        p = survival.r7_params()
        out = survival.save_exposure(survival.read_inputs_r7(sh(save_fort=40, save_will=40)), 50, p)
        self.assertAlmostEqual(out["fort"]["expected_fraction"], out["fort"]["p_fail"])
        self.assertAlmostEqual(out["will"]["expected_fraction"], out["will"]["p_fail"])

    def test_one_shot_flag_not_in_ehp(self):
        weak = rep(sh(save_will=0))
        strong = rep(sh(save_will=300))
        self.assertTrue(weak["saves"]["one_shot_penalty"])
        self.assertFalse(strong["saves"]["one_shot_penalty"])
        self.assertEqual(weak["ehp_phys"], strong["ehp_phys"])

    def test_shield_doubles_reflex_magical(self):
        p = survival.r7_params()
        plain = survival.read_inputs_r7(sh(save_ref=40, mrr=100))
        tower = survival.read_inputs_r7(sh(save_ref=40, mrr=100, shield_type="tower"))
        self.assertLess(survival.reflex_mag_taken(tower, 1000.0, 50, p), survival.reflex_mag_taken(plain, 1000.0, 50, p))


class SustainBridge(unittest.TestCase):
    def setUp(self):
        self.fx = load_fixture("sustain_profile")
        self.saved = survival.sustain
        survival.sustain = types.SimpleNamespace(profile=lambda sheet, scenario=None, incoming_dps=None, skull=None, dps_out=None: dict(self.fx))

    def tearDown(self):
        survival.sustain = self.saved

    def test_plus_500_hamp_changes_heal(self):
        a = rep(sh(healing_amp=0))
        b = rep(sh(healing_amp=500))
        self.assertGreater(b["heal_in_dps"], a["heal_in_dps"])
        self.assertGreater(b["ttl"], a["ttl"])
        self.assertGreater(b["ehp_time"], a["ehp_time"])

    def test_temp_hp_ignores_hamp_and_reaper(self):
        a = rep(sh(healing_amp=0), skull=10)
        b = rep(sh(healing_amp=500), skull=10)
        self.assertEqual(a["sustain"]["temp_hp"], b["sustain"]["temp_hp"])
        self.assertEqual(a["sustain"]["temp_hp"], self.fx["temp_hp"])
        self.assertAlmostEqual(b["ehp_phys"], a["ehp_phys"])

    def test_two_reaper_factors(self):
        parts = rep(sh(), skull=10)["sustain"]["received_parts"]
        self.assertAlmostEqual(parts["self"], max(1.0, self.fx["self_heal_hps"] * 0.04))
        ally = dict(self.fx, ally_heal_hps=100.0)
        survival.sustain = types.SimpleNamespace(profile=lambda *a, **k: dict(ally))
        parts = rep(sh(), skull=10)["sustain"]["received_parts"]
        self.assertAlmostEqual(parts["ally"], 100 * 0.64)

    def test_heal_order_factor_then_hamp(self):
        inp = {"hamp": 100.0, "incoming_hamp": 0.0, "lsamp": 0.0}
        prof = {"self_heal_hps": 50.0, "regen_hps": 0.0, "lifesteal_hps": 0.0, "potion_floor_hps": 0.0, "ally_heal_hps": 0.0}
        h = survival.heal_in_dps(prof, inp, 5, survival.r7_params())
        self.assertAlmostEqual(h["self"], 50 * ((11 - 5) / 25) * 2.0)

    def test_potion_gets_hamp_loop87(self):
        inp = {"hamp": 100.0, "incoming_hamp": 0.0, "lsamp": 0.0}
        prof = {"self_heal_hps": 0.0, "regen_hps": 0.0, "lifesteal_hps": 0.0, "potion_floor_hps": 10.0, "ally_heal_hps": 0.0}
        self.assertAlmostEqual(survival.heal_in_dps(prof, inp, 1, survival.r7_params())["potion"], 10 * reaper.self_heal_combat(1) * 2.0)

    def test_regen_floor_after_factor_loop87(self):
        inp = {"hamp": 0.0, "incoming_hamp": 0.0, "lsamp": 0.0}
        prof = {"self_heal_hps": 0.0, "regen_hps": 3.0, "lifesteal_hps": 0.0, "potion_floor_hps": 0.0, "ally_heal_hps": 0.0}
        self.assertAlmostEqual(survival.heal_in_dps(prof, inp, 10, survival.r7_params())["regen"], 1.0)   # 3 x 0.04 = 0.12 per tick, lifted to 1

    def test_min_tick_one(self):
        inp = {"hamp": 0.0, "incoming_hamp": 0.0, "lsamp": 0.0}
        prof = {"self_heal_hps": 0.0, "regen_hps": 0.5, "lifesteal_hps": 0.0, "potion_floor_hps": 0.0, "ally_heal_hps": 0.0}
        self.assertAlmostEqual(survival.heal_in_dps(prof, inp, 10, survival.r7_params())["regen"], 0.5)   # 1 hp per 2 s tick, minimum applied after the factor: not 1 hp/s
        prof["self_heal_hps"] = 0.001
        self.assertEqual(survival.heal_in_dps(prof, inp, 10, survival.r7_params())["self"], 1.0)
        prof["self_heal_hps"] = 0.0
        prof["regen_hps"] = 0.0
        self.assertEqual(survival.heal_in_dps(prof, inp, 10, survival.r7_params())["total"], 0.0)


class DpsOutArgumentLoop105(unittest.TestCase):
    """``ehp_report(dps_out=...)`` reaches ``sustain.profile`` (lifesteal base), like the scenario key."""
    SHEET = {"values": {"hp": 5000, "prr": 300, "mrr": 150, "dodge": 30, "fortification": 300, "ac": 250, "lifesteal_pct": 10, "incoming_healing_amp": 0}}

    def test_argument_matches_scenario_key(self):
        a = survival.ehp_report(self.SHEET, {"skull": 1}, dps_out=1000.0)
        b = survival.ehp_report(self.SHEET, {"skull": 1, "dps_out": 1000.0})
        self.assertAlmostEqual(a["sustain"]["lifesteal_hps"], 100.0)
        self.assertNotIn("dps_out_absent", a["sustain"]["flags"])
        self.assertEqual(a["sustain"]["lifesteal_hps"], b["sustain"]["lifesteal_hps"])
        self.assertEqual(a["ttl"], b["ttl"])


class SustainFallback(unittest.TestCase):
    """The sustain bridge reads ``sustain.profile`` (WP7); a sheet without the S14 keys gives the zero profile."""
    def test_sheet_keys_feed_the_profile(self):
        r = rep(sh(hp_regen_hps=20.0))
        self.assertGreater(r["heal_in_dps"], 0.0)
        r0 = rep(sh())
        self.assertIn("sustain_keys_absent", r0["flags"])
        self.assertEqual(r0["heal_in_dps"], 0.0)
        self.assertGreater(r["ttl"], r0["ttl"])

    def test_ttl_and_ehp_time(self):
        r = rep(sh())
        self.assertAlmostEqual(r["ttl"], (6000) / r["incoming_dps"], places=6)
        d_s = r["monster"]["dmg_per_hit"] * reaper.dmg_taken(6)
        self.assertAlmostEqual(r["ehp_time"], r["ttl"] * r["monster"]["swings_per_s"] * d_s, places=6)
        # heal beating incoming damage caps the TTL
        big = rep(sh(hp_regen_hps=1e9))
        self.assertEqual(big["ttl"], survival.PARAMS["ttl_cap_s"])


class SustainSkullLoop97(unittest.TestCase):
    """Engine loop 97: the ``sustain`` sub-dict of ehp_report is built at the report skull, not the scenario skull; lsamp reads incoming_healing_amp."""
    SHEET = {"values": {"hp": 1500, "prr": 100, "mrr": 50, "self_heal": 40.0, "healing_amp": 20, "hp_regen_hps": 2, "lifesteal_pct": 0,
                        "incoming_healing_amp": 0, "temp_hp_static": 0, "sp_max": 0, "sp_regen": 0, "level": 36, "ac": 100}}

    def test_sub_dict_follows_the_report_skull(self):
        r = survival.ehp_report(self.SHEET, {"skull": 0}, skull=10)
        self.assertEqual(r["skull"], 10)
        self.assertEqual(r["sustain"]["skull"], 10)                 # was the scenario's 0
        self.assertAlmostEqual(r["sustain"]["heal_in_self_dps"], 40 * 1.2 * reaper.self_heal_combat(10) + 1.0, delta=1.0)
        self.assertLess(r["sustain"]["profile_heal_in_dps"], 10.0)  # was 50.84 (self heal at the Reaper-off factor)

    def test_sustain_block_carries_no_second_ehp_time(self):
        """Loop 140: the profile's own time figures are renamed profile_*; the block keeps one EHP_time (the report's)."""
        r = survival.ehp_report(self.SHEET, {"skull": 0}, skull=10)
        sus = r["sustain"]
        for k in ("ttl_s", "ehp_time", "net_in_dps", "heal_in_dps"):
            self.assertNotIn(k, sus)
            self.assertIn("profile_" + k, sus)
        self.assertAlmostEqual(sus["received_hps"], r["heal_in_dps"])
        self.assertNotAlmostEqual(sus["profile_ehp_time"], r["ehp_time"], places=3)

    def test_no_skull_argument_keeps_the_scenario_skull(self):
        r = survival.ehp_report(self.SHEET, {"skull": 3})
        self.assertEqual(r["sustain"]["skull"], r["skull"])

    def test_lifesteal_amp_reads_incoming_healing_amp(self):
        inp = survival.read_inputs_r7({"values": dict(self.SHEET["values"], incoming_healing_amp=50)}, {}, survival.r7_params())
        self.assertEqual(inp["lsamp"], 50.0)                        # was 0.0: the key lifesteal_amp is exported by no module


class SkullAbsolute(unittest.TestCase):
    def test_anchor_fields_and_units(self):
        self.assertTrue(survival.THETA_ABS)
        self.assertTrue(survival.THETA_ABS["solo_old"]["hypothesis"])         # one author only: rule 1.4
        self.assertFalse(survival.THETA_ABS["group"]["hypothesis"])
        for th in survival.THETA_ABS.values():
            self.assertLess(th["min"], th["max"])

    def test_atk_m_is_not_fitted(self):
        """E6: theta_abs is fitted with ATK_m at its default; changing the default does not refit anything silently."""
        self.assertEqual(survival.PARAMS["atk_per_cr"], 2.5)
        self.assertEqual(survival.PARAMS_META["atk_per_cr"][0], "D")

    def test_held_skull_monotone_in_hp_and_dps(self):
        p = survival.r7_params({"abs_kill_time": True})
        prof = {"temp_hp": 0.0, "self_heal_hps": 0.0, "regen_hps": 0.0, "lifesteal_hps": 0.0, "ally_heal_hps": 0.0, "potion_floor_hps": 0.0}
        mon = survival.monster_model(None, None, p)
        held = []
        for hp in (2000, 4000, 8000, 16000):
            inp = survival.read_inputs_r7(sh(hp=hp), None, p)
            held.append(survival.held_skull_abs(inp, prof, p, mon, 5000.0))
        self.assertEqual(held, sorted(held))
        inp = survival.read_inputs_r7(sh(), None, p)
        d = [survival.held_skull_abs(inp, prof, p, mon, x) for x in (500.0, 2000.0, 8000.0, 32000.0)]
        self.assertEqual(d, sorted(d))
        self.assertGreater(d[-1], d[0])

    def test_report_uses_abs_only_when_flagged(self):
        sc = {"dps_out": 5000.0, "dps_idx": 45.0}
        legacy = survival.ehp_report(sh(), dict(sc, skull=6))
        flagged = survival.ehp_report(sh(), dict(sc, skull=6), params={"abs_kill_time": True})
        self.assertTrue(any("absolute kill time" in a for a in flagged["assumptions"]))
        self.assertFalse(any("absolute kill time" in a for a in legacy["assumptions"]))
        lo, hi = flagged["skull_interval"]
        self.assertLessEqual(lo, hi)

    def test_interval_is_uncertainty_not_fixed_width(self):
        p = survival.r7_params()
        prof = {"temp_hp": 0.0, "self_heal_hps": 0.0, "regen_hps": 0.0, "lifesteal_hps": 0.0, "ally_heal_hps": 0.0, "potion_floor_hps": 0.0}
        mon = survival.monster_model(None, None, p)
        widths = set()
        for hp, prr, ac in ((3000, 150, 120), (6000, 300, 300), (9000, 450, 200), (12000, 100, 500)):
            inp = survival.read_inputs_r7(sh(hp=hp, prr=prr, ac=ac), None, p)
            lo, mid, hi = survival.skull_interval_abs(inp, prof, p, mon, 4000.0)
            self.assertLessEqual(lo, mid)
            self.assertLessEqual(mid, hi)
            widths.add(hi - lo)
        self.assertGreater(len(widths), 1)

    def test_skull_report_shape(self):
        rep_ = survival.skull_report()
        self.assertGreaterEqual(rep_["legacy"]["n"], 8)
        self.assertGreaterEqual(rep_["abs"]["n"], 5)
        for r in rep_["rows"]:
            if r["abs"]:
                self.assertEqual(len(r["abs"]), 3)

    def test_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(survival.main(["--params"]), 0)
        self.assertIn("atk_per_cr", buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            survival.main(["--anchors"])
        self.assertIn("absolute (leave-one-unit-out)", buf.getvalue())


class TankVerdict(unittest.TestCase):
    def test_anchored_tank_is_scored(self):
        a = next(b for b in json.loads(survival.BENCH.read_text(encoding="utf-8"))["builds"] if b["id"] == survival.TANK_ANCHORS[0])
        v = survival.tank_verdict({"values": a["stats"]})
        self.assertTrue(v["scored"])
        self.assertEqual(v["verdict"], "viable")
        self.assertIn("ehp_time", v)

    def test_weak_tank_fragile_with_warnings(self):
        v = survival.tank_verdict(sh(hp=2500, prr=120, mrr=60, fortification=150))
        self.assertEqual(v["verdict"], "fragile")
        self.assertTrue(v["guard_warnings"])
        self.assertTrue(any(w.startswith("hp") for w in v["guard_warnings"]))

    def test_static_guards_are_warnings_not_the_verdict(self):
        """hp 6900 < 7000 (the old hard guard) can still be viable when EHP_time and TTL are there: heal makes up for it."""
        tank = sh(hp=6900, prr=420, mrr=270, fortification=430, ac=300, hp_regen_hps=60.0)
        v = survival.tank_verdict(tank)
        self.assertTrue(any(w.startswith("hp") for w in v["guard_warnings"]))
        plain = survival.tank_verdict(sh(hp=6900, prr=420, mrr=270, fortification=430, ac=300))
        self.assertGreater(v["ehp_time"], plain["ehp_time"])

    def test_better_defence_never_worse(self):
        a = survival.tank_verdict(sh(hp=5000, prr=250))["ehp_time"]
        b = survival.tank_verdict(sh(hp=9000, prr=420))["ehp_time"]
        self.assertGreater(b, a)

    def test_threshold_follows_the_monster_row(self):
        """Loop 93: the anchored threshold is priced on the same monster as the sheet, so an anchor is viable against itself."""
        from ddoengine import monsters
        a = next(b for b in json.loads(survival.BENCH.read_text(encoding="utf-8"))["builds"] if b["id"] == survival.TANK_ANCHORS[0])
        mon = monsters.monster_at(36, "R10")
        thr = survival.tank_threshold(monster=mon)
        self.assertNotEqual(thr["ehp_time"], survival.tank_threshold()["ehp_time"])
        v = survival.tank_verdict({"values": a["stats"]}, monster=mon)
        self.assertEqual(v["threshold_anchor"]["ehp_time"], thr["ehp_time"])
        self.assertEqual(v["verdict"], "viable")

    def test_threshold_documents_anchors(self):
        t = survival.tank_threshold()
        self.assertEqual(t["n"], 2)
        self.assertEqual(t["level"], "D")

    def test_kb_tank_1373b34c_is_scored(self):
        try:
            from ddoengine import buildmodel, stats
            path = next(os.path.join("data", "builds", f) for f in os.listdir(os.path.join("data", "builds")) if f.startswith("1373b34c"))
            build = buildmodel.load(path)
            sheet = stats.compute(build, scenario.get("P_reaper", reaper_points={"Grim Barricade": 45, "Dread Adversary": 35}))
        except Exception as exc:        # no game data on this host
            self.skipTest(f"no game data: {type(exc).__name__}")
        v = survival.tank_verdict(sheet, {"skull": 10})
        self.assertTrue(v["scored"])
        self.assertIn(v["verdict"], ("viable", "fragile"))
        self.assertGreater(v["ehp_time"], 0)
        self.assertTrue(survival.guard_misses(sheet, "tank") is not None)


class DeathThresholdAndSoftGuards(unittest.TestCase):
    def test_unconscious_range_adds_to_pool(self):
        a, b = rep(sh()), rep(sh(unconscious_range=250))
        self.assertAlmostEqual(b["ehp_phys"] / a["ehp_phys"], 6250 / 6000, places=9)
        self.assertTrue(any("unconscious range" in x for x in b["assumptions"]))

    def test_tank_range_guard_is_soft(self):
        g = survival.guard_defense_range(sh(hp=100), "tank")
        self.assertFalse(g["ok"])
        self.assertTrue(g["soft"])
        self.assertFalse(survival.guard_defense_range(sh(hp=100), "melee")["soft"])
        self.assertIn("hp 100 < 7000", survival.guard_misses(sh(hp=100), "tank"))


class LegacyUntouched(unittest.TestCase):
    def test_evaluate_anchor_unchanged(self):
        ev = survival.evaluate(SHEET_CAL, {"content": "quests"}, 45.0)
        self.assertEqual(ev["skull"]["solo_current"], (5, 6, 7))
        self.assertEqual(ev["skull"]["group"], (9, 10, 10))

    def test_new_params_do_not_leak_into_legacy_params(self):
        self.assertNotIn("atk_per_cr", survival.DEFAULT_PARAMS)
        self.assertEqual(survival.DEFAULT_PARAMS["ac_mob_attack"], None)


class FloatSkullLoop109(unittest.TestCase):
    def test_integral_float_scenario_skull_is_read(self):
        sheet = {"values": {"hp": 3000, "prr": 100, "mrr": 50, "dodge": 10, "conc": 0, "inc": 0, "fort": 100}}
        self.assertEqual(survival.ehp_report(sheet, {"skull": 6})["skull"], 6)
        self.assertEqual(survival.ehp_report(sheet, {"skull": 6.0})["skull"], 6)    # was raid_skull (10)
        self.assertEqual(survival.ehp_report(sheet, {"skull": True})["skull"], survival.PARAMS["raid_skull"])


class Loop115Fixes(unittest.TestCase):
    def test_theta_tolerance_skulls_widens_theta_range(self):
        one = survival.calibrate(survival.DEFAULT_ANCHORS, {"theta_tolerance_skulls": 1})["theta"]
        two = survival.calibrate(survival.DEFAULT_ANCHORS, {"theta_tolerance_skulls": 2})["theta"]
        self.assertNotEqual(one, two)
        c, ctx, k = "quests", "solo_current", "0.6"
        self.assertGreater(two[c][ctx][k]["max"], one[c][ctx][k]["max"])
        self.assertLess(two[c][ctx][k]["min"], one[c][ctx][k]["min"])
        self.assertEqual(one[c][ctx][k]["mid"], two[c][ctx][k]["mid"])

    def test_neighbour_margin_steps_and_edges(self):
        m = {s: 2.0 ** -s for s in range(1, 11)}
        self.assertEqual(survival._neighbour_margin(m, 5, True), m[6])
        self.assertEqual(survival._neighbour_margin(m, 5, True, 2), m[7])
        self.assertAlmostEqual(survival._neighbour_margin(m, 9, True, 3), m[10] * 0.5 ** 2)
        self.assertAlmostEqual(survival._neighbour_margin(m, 2, False, 3), m[1] * 2.0 ** 2)

    def test_kill_time_uses_boss_hp_of_the_row(self):
        from ddoengine import monsters
        row = monsters.monster_at(36, "R10")
        p = survival.r7_params()
        mon = survival.monster_model(None, row, p)
        self.assertEqual(mon["kill_hp"], row["boss_hp"])
        self.assertNotEqual(mon["kill_hp"], row["hp"])
        self.assertAlmostEqual(survival.kill_time_s(1000.0, 0, mon), row["boss_hp"] / (1000.0 * reaper.dmg_dealt(0, "quests")))
        tgt = survival.monster_model({"target": {"hp": 5.0e5}}, row, p)
        self.assertEqual(tgt["kill_hp"], 5.0e5)
        self.assertNotIn("kill_hp", survival.monster_model(None, None, p))     # no row: kill_hp == hp, key not reported
        self.assertEqual(survival.kill_time_s(1000.0, 0, survival.monster_model(None, None, p)),
                         p["boss_hp"] / (1000.0 * reaper.dmg_dealt(0, "quests")))

    def test_missing_ac_assumption_names_the_upper_bound(self):
        r = survival.ehp_report({"hp": 3000, "prr": 100, "mrr": 50, "dodge": 10, "fortification": 100}, {"skull": 6})
        txt = " ".join(map(str, r["assumptions"]))
        self.assertNotIn("hit chance 1.0", txt)
        self.assertIn("upper bound", txt)

    def test_full_incorporeality_gives_infinite_physical_ehp(self):
        sh = {"hp": 3000, "prr": 100, "mrr": 50, "dodge": 10, "fortification": 100, "ac": 200, "incorporeality": 100}
        r = survival.ehp_report(sh, {"skull": 0})
        self.assertEqual(r["ehp_phys"], float("inf"))
        self.assertTrue(r["ehp_mag"] < float("inf"))


class Loop125Fixes(unittest.TestCase):
    def test_skull_interval_uses_scenario_fight_s(self):
        sheet = sh(hp=2500, prr=200, mrr=100, ac=100, dodge=20, fortification=300, self_heal=150, healing_amp=100)
        sc = {"content": "quests", "fight_s": 180.0, "skull": 6, "dps_idx": 45.0}
        ev = survival.evaluate(sheet, dict(sc), 45.0)["skull"]["solo_current"]
        r = survival.ehp_report(sheet, sc)["skull_interval"]
        self.assertEqual(r, [ev[0], ev[2]])
        self.assertGreater(r[0], survival.ehp_report(sheet, dict(sc, fight_s=30.0))["skull_interval"][0])

    def test_absorb_order_mean_skips_immune_elements(self):
        sheet = sh(energy_abs={"Cold": 102.0}, energy_res={"Fire": 20.0, "Acid": 5.0, "Sonic": 30.0})
        r = rep(sheet)
        self.assertGreater(r["ehp_elem"]["Cold"], 10 * r["ehp_elem"]["Fire"])
        others = [v for k, v in r["ehp_elem"].items() if k != "Cold"]
        self.assertLessEqual(r["interval"]["absorb_order"][1], max(others))
        allimm = rep(sh(energy_abs={e: 100.0 for e in survival.ELEMENTS}))["interval"]["absorb_order"]
        self.assertTrue(all(v > 0 for v in allimm))


class Loop134CritParams(unittest.TestCase):
    """Round 7 EHP honours p_crit, mult_crit and bypass_mob like the legacy path (loop 134)."""

    def ehp(self, **params):
        return survival.ehp_report(sh(fortification=250.0), {"skull": 6}, params=params or None)["ehp_phys"]

    def test_crit_parameters_move_ehp(self):
        base = self.ehp()
        self.assertGreater(self.ehp(p_crit=0.0), base)
        self.assertLess(self.ehp(p_crit=0.2), base)
        self.assertLess(self.ehp(mult_crit=3.0, p_crit=0.2), self.ehp(mult_crit=2.0, p_crit=0.2))

    def test_bypass_mob_moves_ehp_and_monster_row_wins(self):
        base = self.ehp()
        self.assertGreater(self.ehp(bypass_mob=100.0), base)
        self.assertLess(self.ehp(bypass_mob=250.0), base)
        m = survival.monster_model(None, None, survival.r7_params({"bypass_mob": 150.0}))
        self.assertEqual(m["fort_bypass"], 150.0)
        m = survival.monster_model(None, {"fort_bypass": 120.0}, survival.r7_params({"bypass_mob": 150.0}))
        self.assertEqual(m["fort_bypass"], 120.0)

    def test_defaults_unchanged(self):
        self.assertEqual((survival.PARAMS["p_crit"], survival.PARAMS["mult_crit"], survival.PARAMS["bypass_mob"]), (0.125, 3.0, 210.0))
        for k in ("p_crit", "mult_crit", "bypass_mob"):
            self.assertIn(k, survival.PARAMS_META)


if __name__ == "__main__":
    unittest.main()


class TankThresholdScenarioMonsterLoop136(unittest.TestCase):
    """The anchors are priced against the scenario's monster, as the evaluated sheet is."""

    def test_scenario_monster_level_reaches_the_anchors(self):
        p = survival.r7_params()
        same = survival.tank_threshold(p, 10, monster={"level": 16})
        via_scenario = survival.tank_threshold(p, 10, scenario={"monster_level": 16})
        self.assertAlmostEqual(via_scenario["ehp_time"], same["ehp_time"], places=6)
        self.assertNotAlmostEqual(via_scenario["ehp_time"], survival.tank_threshold(p, 10)["ehp_time"], places=3)

    def test_verdict_agrees_between_scenario_and_monster_routes(self):
        a = next(b for b in json.loads(survival.BENCH.read_text(encoding="utf-8"))["builds"] if b["id"] == survival.TANK_ANCHORS[0])
        sheet = {"values": a["stats"]}
        by_sc = survival.tank_verdict(sheet, {"monster_level": 20}, skull=10)
        by_mon = survival.tank_verdict(sheet, {}, skull=10, monster={"level": 20})
        self.assertAlmostEqual(by_sc["threshold"], by_mon["threshold"], places=6)
        self.assertAlmostEqual(by_sc["ehp_time"], by_mon["ehp_time"], places=6)


class Loop145CritCap(unittest.TestCase):
    """crit_cap is a hard maximum of the Round 7 monster crit factor (hunt 145)."""

    def test_cap_binds_above_its_own_product(self):
        base = survival.r7_params(None)
        capped = survival.crit_factor_r7(15.0, base | {"p_crit": 0.2, "mult_crit": 3.0})
        self.assertEqual(capped, base["crit_cap"])         # 1.40 uncapped: p_crit above 0.125 has no effect
        self.assertEqual(survival.crit_factor_r7(15.0, base | {"p_crit": 0.125}), capped)

    def test_ranges_stay_inside_the_cap(self):
        lo, hi = survival.PARAM_RANGES["p_crit"]
        m_hi = survival.PARAM_RANGES["mult_crit"][1]
        self.assertLessEqual(hi * (m_hi - 1.0), survival.PARAMS["crit_cap"] - 1.0 + 1e-9)
        self.assertIn("maximum", survival.PARAMS_META["crit_cap"][1])
