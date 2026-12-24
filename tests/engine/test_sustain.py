"""Round 7 WP7: sustain.profile, heal_output, Reaper factors, HAMP scaling (design 2.6 E5). Uses the shared WP0 fixtures only."""
import copy
import json
import math
import unittest
from pathlib import Path

from ddoengine import reaper, sustain
from tests.engine import r7_schema as sch
from tests.engine.markers import requires_kb


def _sheet(**over):
    sh = copy.deepcopy(sch.load("sheet"))
    sh["values"].update(over)
    return sh


def _bare():
    """A fixture sheet with no S14 key at all."""
    sh = copy.deepcopy(sch.load("sheet"))
    for k in sustain.S14_KEYS:
        sh["values"].pop(k, None)
    return sh


class ProfileContract(unittest.TestCase):
    def test_schema_and_fixture_keys(self):
        p = sustain.profile(sch.load("sheet"), {"skull": 0})
        sch.check(p, "sustain_profile")
        fx = sch.load("sustain_profile")
        self.assertTrue(set(fx) - {"_doc"} <= set(p))

    def test_deterministic(self):
        sh = sch.load("sheet")
        a = sustain.profile(sh, {"skull": 3, "ally_heal_hps": 10}, dps_out=500)
        b = sustain.profile(sh, {"skull": 3, "ally_heal_hps": 10}, dps_out=500)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_zero_profile_without_keys(self):
        p = sustain.profile(_bare(), {"skull": 0})
        sch.check(p, "sustain_profile")
        self.assertIn("sustain_keys_absent", p["flags"])
        for k in ("temp_hp", "self_heal_hps", "regen_hps", "lifesteal_hps", "ally_heal_hps", "heal_in_dps", "heal_output", "potion_floor_hps"):
            self.assertEqual(p[k], 0.0, k)

    def test_does_not_mutate_inputs(self):
        sh, sc = sch.load("sheet"), {"skull": 2}
        before = json.dumps([sh, sc], sort_keys=True)
        sustain.profile(sh, sc, dps_out=100)
        self.assertEqual(before, json.dumps([sh, sc], sort_keys=True))


class Sources(unittest.TestCase):
    def test_lifesteal_regen_fixture_nonzero(self):
        p = sustain.profile(sch.load("sheet"), {"skull": 0}, dps_out=400)
        self.assertGreater(p["regen_hps"], 0)
        self.assertAlmostEqual(p["lifesteal_hps"], 0.02 * 400)
        self.assertGreater(p["heal_in_dps"], 0)
        self.assertEqual(p["temp_hp"], 25.0)

    def test_lifesteal_scales_with_dps_out(self):
        sh = _sheet(hp_regen_hps=0.0)
        a = sustain.profile(sh, {}, dps_out=200)
        b = sustain.profile(sh, {}, dps_out=400)
        self.assertAlmostEqual(b["lifesteal_hps"], 2 * a["lifesteal_hps"])
        self.assertAlmostEqual(b["heal_in_dps"] - b["potion_floor_hps"] * (1 + b["amp_self_pct"] / 100),
                               2 * (a["heal_in_dps"] - a["potion_floor_hps"] * (1 + a["amp_self_pct"] / 100)), places=6)

    def test_lifesteal_without_dps_flagged(self):
        p = sustain.profile(sch.load("sheet"), {})
        self.assertIn("dps_out_absent", p["flags"])
        self.assertEqual(p["lifesteal_hps"], 0.0)

    def test_temp_hp_static_only_and_outside_hamp_and_reaper(self):
        p0 = sustain.profile(_sheet(healing_amp_by_school={"Positive": 0.0}), {"skull": 0})
        p1 = sustain.profile(_sheet(healing_amp_by_school={"Positive": 500.0}), {"skull": 10})
        self.assertEqual(p0["temp_hp"], 25.0)
        self.assertEqual(p1["temp_hp"], 25.0)

    def test_potion_floor_by_level(self):
        lo = sustain.profile(_sheet(level=3), {})["potion_floor_hps"]
        hi = sustain.profile(_sheet(level=30), {})["potion_floor_hps"]
        self.assertGreater(lo, 0)
        self.assertGreater(hi, lo)

    def test_regen_min_tick(self):
        p = sustain.profile(_sheet(hp_regen_hps=0.2, lifesteal_pct=0.0), {})
        self.assertAlmostEqual(p["regen_hps"], 0.2)                    # U40 floor is per real tick: 1 hp per 5 s stays 0.2 hp/s
        slow = sustain.profile(_sheet(hp_regen_hps=1 / 60, lifesteal_pct=0.0), {})
        self.assertAlmostEqual(slow["regen_hps"], 1 / 60)              # 1 hp/min enchant is not 1 hp/s
        self.assertEqual(sustain.tick_floor(0.0), 0.0)
        self.assertEqual(sustain.tick_floor(3.5), 3.5)
        q = sustain.profile(_sheet(hp_regen_hps=0.0, lifesteal_pct=0.0), {})
        self.assertEqual(q["regen_hps"], 0.0)

    def test_lifesteal_min_one_per_hit(self):
        # 1 % of 10 dps at 5 hits/s is 0.02 per hit: floored to 1 per hit = 5 HP/s
        p = sustain.profile(_sheet(hp_regen_hps=0.0, lifesteal_pct=1.0), {}, dps_out=10.0, hits_per_s=5.0)
        self.assertAlmostEqual(p["lifesteal_hps"], 0.1)             # base rate, floor comes after the factor
        self.assertAlmostEqual(p["heal_in_self_dps"] - p["potion_floor_hps"] * (1 + p["amp_self_pct"] / 100), 5.0)

    def test_regen_and_lifesteal_floor_after_reaper_factor_loop87(self):
        sh = _sheet(hp_regen_hps=3.0, lifesteal_pct=0.0, incoming_healing_amp=0.0, healing_amp_by_school={"Positive": 0.0}, potion_heal_hps=0.0)
        p = sustain.profile(sh, {"skull": 10})
        self.assertAlmostEqual(p["regen_hps"], 3.0)
        self.assertAlmostEqual(p["heal_in_self_dps"] - p["self_heal_hps"] * 0.04, 1.0)       # 3 x 0.04 = 0.12 per tick -> 1 HP
        ls = sustain.profile(_sheet(hp_regen_hps=0.0, lifesteal_pct=10.0, potion_heal_hps=0.0, incoming_healing_amp=0.0), {"skull": 10}, dps_out=100.0, hits_per_s=5.0)
        self.assertAlmostEqual(ls["heal_in_self_dps"] - ls["self_heal_hps"] * 0.04, 5.0)      # 2 per hit x 0.04 -> 1 per hit x 5 hits/s


class SkullContractLoop117(unittest.TestCase):
    SHEET = {"values": {"hp": 3000, "self_heal": 40, "healing_amp": 20, "hp_regen_hps": 2}}

    def test_profile_rejects_what_check_skull_rejects(self):
        for bad in (6.7, True, 10.9, 11, float("inf")):
            with self.assertRaises(ValueError, msg=repr(bad)):
                sustain.profile(self.SHEET, {}, skull=bad)
        with self.assertRaises(ValueError):
            sustain.profile(self.SHEET, {"skull": 6.7})
        self.assertEqual(sustain.profile(self.SHEET, {}, skull=6.0)["skull"], 6)
        self.assertEqual(sustain.profile(self.SHEET, {})["skull"], 0)


class Reaper(unittest.TestCase):
    def test_single_source_factors_skull10(self):
        p = sustain.profile(sch.load("sheet"), {"skull": 10}, dps_out=100)
        self.assertEqual(p["reaper_self"], reaper.self_heal_combat(10))
        self.assertEqual(p["reaper_other"], reaper.heal_other(10))
        self.assertAlmostEqual(p["reaper_self"], 0.04)
        self.assertAlmostEqual(p["reaper_other"], 0.64)
        self.assertAlmostEqual(p["reaper_other"] / p["reaper_self"], 16.0)

    def test_ally_uses_heal_other_self_uses_combat_factor(self):
        sh = _sheet(hp_regen_hps=10.0, lifesteal_pct=0.0, incoming_healing_amp=0.0, healing_amp_by_school={"Positive": 0.0}, level=1)
        p = sustain.profile(sh, {"skull": 10, "ally_heal_hps": 100.0})
        self.assertAlmostEqual(p["heal_in_ally_dps"], 64.0)
        self.assertAlmostEqual(p["heal_in_self_dps"], 1.0 + p["potion_floor_hps"] * 0.04)      # regen 10 x 0.04 = 0.4 per tick: lifted to 1 (U40, after the factor)
        self.assertAlmostEqual(p["heal_in_dps"], p["heal_in_ally_dps"] + p["heal_in_self_dps"])

    def test_skull_off_is_identity(self):
        sh = _sheet(hp_regen_hps=10.0, lifesteal_pct=0.0, incoming_healing_amp=0.0, healing_amp_by_school={"Positive": 0.0}, level=1)
        p = sustain.profile(sh, {"ally_heal_hps": 7.0})
        self.assertAlmostEqual(p["heal_in_ally_dps"], 7.0)
        self.assertEqual(p["reaper_self"], 1.0)

    def test_order_factor_then_amp(self):
        self.assertAlmostEqual(sustain.apply_heal(100, 0.04, 50), 100 * 0.04 * 1.5)
        self.assertAlmostEqual(sustain.apply_heal(100, 0.04, 50), sustain.apply_heal(100, 1.0, 50) * 0.04)

    def test_more_skulls_less_self_heal(self):
        sh = sch.load("sheet")
        vals = [sustain.profile(sh, {"skull": s}, dps_out=300)["heal_in_dps"] for s in range(0, 11)]
        self.assertEqual(vals, sorted(vals, reverse=True))


class Hamp(unittest.TestCase):
    def test_plus_500_hamp_changes_heal_in_dps(self):
        base = _sheet(self_heal=10.0, healing_amp_by_school={"Positive": 35.0})
        amp = _sheet(self_heal=10.0, healing_amp_by_school={"Positive": 535.0})
        a, b = sustain.profile(base, {}, dps_out=0), sustain.profile(amp, {}, dps_out=0)
        self.assertGreater(b["heal_in_dps"], a["heal_in_dps"])
        # self_heal term scales exactly with (100 + amp)
        self.assertAlmostEqual(b["heal_in_self_dps"] - a["heal_in_self_dps"],
                               10.0 * 5.0 + a["potion_floor_hps"] * 5.0, places=6)

    def test_hamp_at_or_below_minus_100_heals_nothing_loop132(self):
        self.assertEqual(sustain.apply_heal(100, 1.0, -155), 0.0)
        self.assertEqual(sustain.apply_heal(100, 1.0, -100), 0.0)
        self.assertGreaterEqual(sustain.lifesteal_heal(5.0, 1.0, -155, 2.0), 0.0)
        p = sustain.profile(_sheet(self_heal=10.0, lifesteal_pct=5.0, healing_amp_by_school={"Positive": -155.0}), {}, dps_out=100)
        self.assertGreaterEqual(p["heal_in_self_dps"], 0.0)
        self.assertGreaterEqual(p["heal_in_dps"], 0.0)

    def test_hamp_via_legacy_key_when_no_school_table(self):
        a = sustain.profile(_sheet(self_heal=10.0, healing_amp_by_school={}, healing_amp=0.0), {})
        b = sustain.profile(_sheet(self_heal=10.0, healing_amp_by_school={}, healing_amp=100.0), {})
        self.assertGreater(b["heal_in_dps"], a["heal_in_dps"])

    def test_hamp_not_on_regen_or_temp(self):
        a = sustain.profile(_sheet(self_heal=0.0, lifesteal_pct=0.0, level=0, healing_amp_by_school={"Positive": 0.0}), {})
        b = sustain.profile(_sheet(self_heal=0.0, lifesteal_pct=0.0, level=0, healing_amp_by_school={"Positive": 500.0}), {})
        self.assertAlmostEqual(a["heal_in_dps"], b["heal_in_dps"])          # regen only, no cure: HAMP-free
        self.assertEqual(a["temp_hp"], b["temp_hp"])

    def test_self_heal_requires_source(self):
        a = sustain.profile(_sheet(lifesteal_pct=0.0, hp_regen_hps=0.0, level=0, healing_amp_by_school={"Positive": 0.0}), {})
        b = sustain.profile(_sheet(lifesteal_pct=0.0, hp_regen_hps=0.0, level=0, healing_amp_by_school={"Positive": 500.0}), {})
        self.assertEqual(a["heal_in_dps"], 0.0)
        self.assertEqual(b["heal_in_dps"], 0.0)


class HealOutput(unittest.TestCase):
    def _healer(self, **over):
        return _sheet(**dict({"sp_max": 1000, "sp_regen": 0.0, "spell_power": 100.0, "spell_cl": {"*": 30}, "spell_max_cl": {"*": 40},
                              "level": 30}, **over))

    def test_non_healer_has_no_output(self):
        p = sustain.profile(sch.load("sheet"), {"engine": "melee-twf"})
        self.assertEqual(p["heal_output"], 0.0)

    def test_healer_engine_default_has_output(self):
        p = sustain.profile(self._healer(), {"engine": "healer", "window_s": 60})
        self.assertGreater(p["heal_output"], 0.0)
        self.assertTrue(p["heal_mix"])

    def test_explicit_spells_for_any_engine(self):
        p = sustain.profile(self._healer(), {"engine": "melee-twf"}, heal_spells=["Cure Light Wounds"])
        self.assertGreater(p["heal_output"], 0.0)

    def test_spell_power_scales_output(self):
        a = sustain.heal_output(self._healer(spell_power=0.0), {"engine": "healer", "window_s": 60})["hps"]
        b = sustain.heal_output(self._healer(spell_power=200.0), {"engine": "healer", "window_s": 60})["hps"]
        self.assertGreater(b, a * 1.9)                    # x3 for plain cures, x2 when Heal (50 % share) is the best spell
        self.assertLess(b, a * 3.1)

    def test_heal_gets_half_spell_power(self):
        full = sustain.spell_amount("Cure Critical Wounds", "Cleric", 20, 100.0)
        base = sustain.spell_amount("Cure Critical Wounds", "Cleric", 20, 0.0)
        self.assertAlmostEqual(full / base, 2.0)
        h_full = sustain.spell_amount("Heal", "Cleric", 15, 100.0)
        h_base = sustain.spell_amount("Heal", "Cleric", 15, 0.0)
        self.assertAlmostEqual(h_full / h_base, 1.5)

    def test_caster_level_capped_by_spell(self):
        a = sustain.spell_amount("Cure Light Wounds", "Cleric", 5, 0.0)
        b = sustain.spell_amount("Cure Light Wounds", "Cleric", 30, 0.0)
        self.assertEqual(a, b)                            # CLW caps at CL 5 (cache)

    def test_hamp_not_applied_to_ally_heals(self):
        a = sustain.heal_output(self._healer(healing_amp_by_school={"Positive": 0.0}), {"engine": "healer"})["hps"]
        b = sustain.heal_output(self._healer(healing_amp_by_school={"Positive": 500.0}), {"engine": "healer"})["hps"]
        self.assertEqual(a, b)
        c = sustain.heal_output(self._healer(healing_amp_by_school={"Positive": 500.0}), {"engine": "healer"},
                                params={"hamp_on_ally_heals": 1.0})["hps"]
        self.assertGreater(c, a)

    def test_sp_budget_and_regen_limit_output(self):
        small = sustain.heal_output(self._healer(sp_max=50), {"engine": "healer", "window_s": 60})["hps"]
        big = sustain.heal_output(self._healer(sp_max=2000), {"engine": "healer", "window_s": 60})["hps"]
        regen = sustain.heal_output(self._healer(sp_max=50, sp_regen=10.0), {"engine": "healer", "window_s": 60})["hps"]
        self.assertGreater(big, small)
        self.assertGreater(regen, small)

    def test_sp_cost_reduction_raises_sp_limited_output_loop101(self):
        z = {"sp_cost_pct": 0.0, "sp_cost_reduction": 0.0}
        base = sustain.heal_output(self._healer(sp_max=300, **z), {"engine": "healer", "window_s": 60})
        red = sustain.heal_output(self._healer(sp_max=300, sp_cost_pct=30.0, sp_cost_reduction=0.0), {"engine": "healer", "window_s": 60})
        self.assertGreater(red["hps"], base["hps"])
        both = sustain.heal_output(self._healer(sp_max=300, sp_cost_pct=20.0, sp_cost_reduction=10.0), {"engine": "healer", "window_s": 60})
        self.assertAlmostEqual(both["hps"], red["hps"])
        capped = sustain.heal_output(self._healer(sp_max=300, sp_cost_pct=500.0), {"engine": "healer", "window_s": 60})
        self.assertTrue(math.isfinite(capped["hps"]))

    def test_sp_cost_cap_matches_spells_loop101(self):
        from ddoengine import spells
        self.assertEqual(sustain.SP_COST_CAP, spells.PARAMS["sp_cost_cap"][0])
        for v in ({}, {"sp_cost_pct": 30.0}, {"sp_cost_pct": 40.0, "sp_cost_reduction": 60.0}):
            self.assertAlmostEqual(sustain.sp_cost_reduction(v), spells.sp_cost_reduction(v, spells._defaults(None)))

    def test_level_gates_spells(self):
        lo = sustain.heal_output(self._healer(level=1), {"engine": "healer"})
        hi = sustain.heal_output(self._healer(level=30), {"engine": "healer"})
        self.assertLess(lo["n_spells"], hi["n_spells"])
        self.assertEqual(lo["n_spells"], 1)               # Cleric level 1: Cure Light Wounds only

    def test_mix_respects_both_constraints(self):
        out = sustain.heal_output(self._healer(sp_max=300), {"engine": "healer", "window_s": 30})
        src = sustain.sources()["spells"]
        keep = 1.0 - sustain.sp_cost_reduction(sch.load("sheet")["values"])          # the fixture carries an SP cost reduction (loop 101)
        sp = sum(src[n]["by_class"]["Cleric"]["cost"] * keep * k for n, k in out["mix"])
        t = sum(k for _, k in out["mix"]) * sustain.PARAMS["heal_cast_time_s"][0]
        self.assertLessEqual(sp, out["sp_total"] + 1e-6)
        self.assertLessEqual(t, 30 + 1e-6)

    def test_self_share_when_no_self_heal(self):
        p = sustain.profile(self._healer(self_heal=None, lifesteal_pct=0.0, hp_regen_hps=0.0), {"engine": "healer", "window_s": 60})
        self.assertAlmostEqual(p["self_heal_hps"], p["heal_output"] * sustain.PARAMS["self_share"][0])

    def test_self_share_not_amplified_twice_with_hamp_on_ally_heals(self):
        sh = self._healer(self_heal=None, lifesteal_pct=0.0, hp_regen_hps=0.0, healing_amp_by_school={"Positive": 80.0})
        sc = {"engine": "healer", "window_s": 60}
        p0 = sustain.profile(sh, sc)
        p1 = sustain.profile(sh, sc, params={"hamp_on_ally_heals": 1.0})
        self.assertGreater(p1["heal_output"], p0["heal_output"])          # the ally figure carries the amplification
        self.assertAlmostEqual(p1["self_heal_hps"], p0["self_heal_hps"])  # was x1.8 again: the self heal is amplified once, in apply_heal
        self.assertAlmostEqual(p1["heal_in_self_dps"], p0["heal_in_self_dps"])

    def test_pure_healer_beats_dps_on_heal_output(self):
        dps = sustain.profile(sch.load("sheet"), {"engine": "caster"})
        healer = sustain.profile(self._healer(), {"engine": "healer"})
        self.assertGreater(healer["heal_output"], dps["heal_output"])


class ConsumablesKit(unittest.TestCase):
    """Round 8 (S3, S6): a sheet that carries ``potion_heal_hps`` (``consumables.apply``) has explicit heals: the legacy potion floor and the healer
    engine's ``self_share`` fallback are not added to them."""

    def test_the_explicit_consumable_heal_replaces_the_potion_floor(self):
        base = sustain.profile(_sheet(level=20), {"skull": 0})
        self.assertGreater(base["potion_floor_hps"], 0.0)
        kit = sustain.profile(_sheet(level=20, potion_heal_hps=3.0), {"skull": 0})
        self.assertEqual(kit["potion_floor_hps"], 3.0)
        zero = sustain.profile(_sheet(level=20, potion_heal_hps=0.0), {"skull": 0})
        self.assertEqual(zero["potion_floor_hps"], 0.0)

    def test_the_consumable_heal_takes_the_amplification_and_the_reaper_factor(self):
        a = sustain.profile(_sheet(level=20, potion_heal_hps=2.0, healing_amp=0.0, healing_amp_by_school={}, incoming_healing_amp=0.0, self_heal=0.0,
                                    hp_regen_hps=0.0, lifesteal_pct=0.0), {"skull": 0})
        b = sustain.profile(_sheet(level=20, potion_heal_hps=2.0, healing_amp=100.0, healing_amp_by_school={}, incoming_healing_amp=0.0, self_heal=0.0,
                                    hp_regen_hps=0.0, lifesteal_pct=0.0), {"skull": 0})
        self.assertAlmostEqual(b["heal_in_self_dps"], 2 * a["heal_in_self_dps"])
        c = sustain.profile(_sheet(level=20, potion_heal_hps=2.0, healing_amp=0.0, healing_amp_by_school={}, incoming_healing_amp=0.0, self_heal=0.0,
                                    hp_regen_hps=0.0, lifesteal_pct=0.0), {"skull": 10})
        self.assertLess(c["heal_in_self_dps"], a["heal_in_self_dps"])

    def test_no_self_share_fallback_once_the_kit_is_applied(self):
        sc = {"skull": 0, "engine": "healer", "level": 20}
        legacy = sustain.profile(_sheet(level=20, self_heal=0.0), sc)
        self.assertGreater(legacy["self_heal_hps"], 0.0)                 # healer engine: heal_output x self_share when the sheet has no self_heal
        kit = sustain.profile(_sheet(level=20, self_heal=0.0, potion_heal_hps=1.0), sc)
        self.assertEqual(kit["self_heal_hps"], 0.0)

    def test_heal_output_for_any_engine_with_the_builds_own_spells(self):
        out = sustain.heal_output(_sheet(level=20), {"engine": "melee-twf", "level": 20}, heal_spells=["Cure Light Wounds", "Cure Serious Wounds"],
                                  heal_class="Favored Soul", class_level=14.0)
        self.assertGreater(out["hps"], 0.0)
        self.assertEqual(sustain.heal_output(_sheet(level=20), {"engine": "melee-twf"})["hps"], 0.0)


class Net(unittest.TestCase):
    def test_ttl_and_x_self(self):
        sh = _sheet(self_heal=0.0)
        p = sustain.profile(sh, {"ally_heal_hps": 20.0}, incoming_dps=100.0, dps_out=0)
        self.assertAlmostEqual(p["net_in_dps"], 100.0 - p["heal_in_dps"])
        self.assertAlmostEqual(p["ttl_s"], (1180.0 + 25.0) / p["net_in_dps"])
        self.assertAlmostEqual(p["ehp_time"], p["ttl_s"] * 100.0)
        self.assertGreater(p["x_self"], 0)

    def test_heal_beyond_intake_flagged_not_infinite(self):
        p = sustain.profile(_sheet(), {"ally_heal_hps": 1e6}, incoming_dps=10.0, dps_out=0)
        self.assertIn("sustain_exceeds_intake", p["flags"])
        self.assertEqual(p["ttl_s"], sustain.PARAMS["ttl_cap_s"][0])

    def test_more_healing_longer_ttl(self):
        a = sustain.profile(_sheet(), {"ally_heal_hps": 10.0}, incoming_dps=100.0, dps_out=0)["ttl_s"]
        b = sustain.profile(_sheet(), {"ally_heal_hps": 50.0}, incoming_dps=100.0, dps_out=0)["ttl_s"]
        self.assertGreater(b, a)


class Params(unittest.TestCase):
    def test_every_param_has_evidence_and_source_and_d_has_range(self):
        for k, (v, ev, src) in sustain.PARAMS.items():
            self.assertIn(ev, "EMCD", k)
            self.assertTrue(src, k)
            if ev == "D":
                self.assertIn(k, sustain.PARAM_RANGES, k)
        for k, (lo, hi) in sustain.PARAM_RANGES.items():
            self.assertLessEqual(lo, hi)
            self.assertIn(k, sustain.PARAMS)

    def test_sources_file_spells_match_cache_shape(self):
        src = sustain.sources()
        for n, row in src["spells"].items():
            self.assertTrue(row["dice"], n)
            for cls, by in row["by_class"].items():
                self.assertGreater(by["cost"], 0, (n, cls))

    def test_cli_on_fixture_sheet(self):
        import io
        import contextlib
        path = str(sch.FIXTURE_DIR / "sheet.json")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = sustain.main([path, "--skull", "10", "--dps", "400", "--json"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["skull"], 10)
        self.assertGreater(out["heal_in_dps"], 0)


class TreeHealSlas(unittest.TestCase):
    """Opt-in pricing of the owned tree heal SLAs (PARAMS heal_tree_slas, 2026-12-08)."""
    ON = {"heal_tree_slas": 1.0}
    CHAIN = [("Exalted Angel", "Exalted Angel: Heavenly Magic / Chain Cure")]
    RS = [("Radiant Servant", "Radiant Servant: Cure Moderate Wounds"), ("Radiant Servant", "Radiant Servant: Positive Energy Aura")]
    SC = {"engine": "healer"}

    def test_default_off_is_the_same_dict(self):
        sh = _sheet(sp_max=500.0)
        a = sustain.heal_output(sh, self.SC)
        b = sustain.heal_output(sh, self.SC, owned=self.CHAIN + self.RS)                  # owned given, param off
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertNotIn("tree_heals", b)

    def test_param_on_raises_hps_and_keeps_the_class_list_figure(self):
        sh = _sheet(sp_max=500.0)
        off = sustain.heal_output(sh, self.SC, heal_spells=["Cure Light Wounds"])
        on = sustain.heal_output(sh, self.SC, heal_spells=["Cure Light Wounds"], params=self.ON, owned=self.CHAIN)
        self.assertGreater(on["hps"], off["hps"])
        self.assertAlmostEqual(on["tree_heals"]["hps_class_list"], off["hps"])
        self.assertIn("tree_heal_slas", on["flags"])

    def test_cooldown_caps_an_sla(self):
        sh = _sheet(sp_max=1.0e7)                                                       # SP never binds: only the cooldown and the cast time do
        off = sustain.heal_output(sh, self.SC, heal_spells=["Cure Light Wounds"])
        on = sustain.heal_output(sh, self.SC, heal_spells=["Cure Light Wounds"], params=self.ON, owned=self.CHAIN)
        opt = on["tree_heals"]["options"][0]
        cast = sustain.PARAMS["heal_cast_time_s"][0]
        self.assertAlmostEqual(opt["hps_cap"], opt["amount"] / max(opt["cooldown_s"], cast))
        self.assertLessEqual(on["hps"] - off["hps"], opt["hps_cap"] + 1e-6)
        chain_casts = dict(on["mix"]).get(opt["name"], 0.0)
        self.assertAlmostEqual(chain_casts, on["window_s"] / max(opt["cooldown_s"], cast), places=2)   # the cap binds
        self.assertLessEqual(chain_casts, on["window_s"] / max(opt["cooldown_s"], cast) + 1e-6)

    def test_aura_adds_its_own_hps_without_sp(self):
        sh = _sheet(sp_max=500.0)
        own = [("Radiant Servant", "Radiant Servant: Positive Energy Aura")]
        P = sustain.PARAMS
        on = sustain.heal_output(sh, self.SC, params=self.ON, owned=own, class_level=36.0)
        aura = on["tree_heals"]["aura_hps"]
        self.assertAlmostEqual(aura, 12 / P["tree_heal_aura_tick_s"][0] * P["tree_heal_aura_uptime"][0] * P["mass_targets"][0])   # targets = mass_targets, not the Cleric level
        self.assertAlmostEqual(on["hps"], on["tree_heals"]["hps_class_list"] + aura)

    def test_aura_params_move_the_result_as_declared(self):
        sh = _sheet(sp_max=500.0)
        own = [("Radiant Servant", "Radiant Servant: Positive Energy Aura")]

        def aura(cl=36.0, **kw):
            return sustain.heal_output(sh, self.SC, params=dict(self.ON, **kw), owned=own, class_level=cl)["tree_heals"]["aura_hps"]
        base = aura()
        self.assertAlmostEqual(aura(tree_heal_aura_uptime=0.5), base * 0.5)
        self.assertAlmostEqual(aura(tree_heal_aura_tick_s=6.0), base / 6.0)
        self.assertAlmostEqual(aura(mass_targets=3.0), base * 2.0)
        self.assertAlmostEqual(aura(cl=35.0), base * 11 / 12)                              # floor(level / 3), not level / 3
        self.assertAlmostEqual(aura(tree_heal_overheal=0.5), base * 0.5)
        o = sustain.heal_output(sh, self.SC, params=self.ON, owned=own)["tree_heals"]["options"][0]
        for k in ("tick", "uptime", "targets"):
            self.assertIn(k, o["ev"])
        for k in ("tree_heal_aura_tick_s", "tree_heal_aura_uptime"):
            self.assertEqual(sustain.PARAMS[k][1], "D")
            self.assertIn(k, sustain.PARAM_RANGES)

    def test_class_list_figure_takes_the_same_hamp_multiplier(self):
        sh = _sheet(sp_max=500.0, healing_amp_by_school={"Positive": 40.0})
        own = [("Radiant Servant", "Radiant Servant: Positive Energy Aura")]          # aura only: hps == class list + aura exactly
        for hon in (0.0, 1.0):
            r = sustain.heal_output(sh, self.SC, heal_spells=["Cure Light Wounds"], params=dict(self.ON, hamp_on_ally_heals=hon), owned=own, class_level=36.0)
            t = r["tree_heals"]
            self.assertAlmostEqual(r["hps"], t["hps_class_list"] + t["aura_hps"])
        plain = sustain.heal_output(sh, self.SC, heal_spells=["Cure Light Wounds"], params=dict(self.ON, hamp_on_ally_heals=1.0), owned=own, class_level=36.0)
        off = sustain.heal_output(sh, self.SC, heal_spells=["Cure Light Wounds"], params=dict(hamp_on_ally_heals=1.0), class_level=36.0)
        self.assertAlmostEqual(plain["tree_heals"]["hps_class_list"], off["hps"])

    def test_caster_level_cap_rule(self):
        rows = {r["name"]: r for r in sustain.TREE_HEALS}
        mass = rows["Exalted Angel: Mass Cure Moderate Wounds"]
        self.assertEqual((mass["max_cl"], mass["text_max_cl"], mass["cap_ev"]), (15.0, 30.0, "D"))      # Amount 15 kept, text 30 conflicts
        sh = _sheet(sp_max=500.0)
        for key, cap_ev in (("Exalted Angel: Noble Affinity / Mass Cure Moderate Wounds", "D"), ("Exalted Angel: Heavenly Magic / Chain Cure", "E")):
            o = sustain.heal_output(sh, self.SC, params=self.ON, owned=[("Exalted Angel", key)], class_level=36.0)["tree_heals"]["options"][0]
            self.assertEqual(o["ev"]["max_cl"], cap_ev)

    def test_sacred_fist_radiant_servant_is_priced_for_sacred_fist(self):
        rows = {r["name"]: r for r in sustain.TREE_HEALS}
        self.assertEqual(rows["Radiant Servant: Positive Energy Burst"]["trees"]["Radiant Servant (Pal)"], "Sacred Fist")   # tree XML requires class Sacred Fist
        sh = _sheet(sp_max=500.0)
        own = [("Radiant Servant (Pal)", "Radiant Servant: Positive Energy Burst"), ("Radiant Servant (Pal)", "Radiant Servant: Positive Energy Aura")]
        off = sustain.heal_output(sh, self.SC, heal_class="Sacred Fist", class_level=14.0)
        on = sustain.heal_output(sh, self.SC, heal_class="Sacred Fist", class_level=14.0, params=self.ON, owned=own)
        self.assertGreater(on["hps"], off["hps"])
        self.assertEqual([o["name"] for o in on["tree_heals"]["options"]], ["Radiant Servant: Positive Energy Burst", "Radiant Servant: Positive Energy Aura"])
        # a Paladin (not Sacred Fist) never owns the tree: the rows do not price for it
        pal = sustain.heal_output(sh, self.SC, heal_class="Paladin", class_level=14.0, params=self.ON, owned=own)
        self.assertNotIn("tree_heals", pal)

    @requires_kb
    def test_sacred_fist_build_owning_the_tree_is_priced(self):
        from ddoengine import objectives, scenario, score, simparse
        b = simparse.load_build(str(Path(__file__).resolve().parents[2] / "builds" / "test-05-healer-ki.txt"))   # Sacred Fist 14, Radiant Servant (Pal), Exalted Angel
        sc = scenario.get("P_dummy")
        sheet = score.compute_sheet(b, sc)
        cl = dict(b.class_levels)
        off = objectives.role_metrics(sheet, sc, "healer", class_levels=cl, build=b)
        on = objectives.role_metrics(sheet, dict(sc, heal_tree_slas=True), "healer", class_levels=cl, build=b)
        self.assertEqual(on["heal_class"], "Sacred Fist")
        self.assertGreater(on["heal_hps"], off["heal_hps"])
        names = {o["name"] for o in on["heal_tree"]["options"]}
        self.assertTrue({"Radiant Servant: Positive Energy Burst", "Radiant Servant: Cure Moderate Wounds", "Radiant Servant: Positive Energy Aura"} <= names)
        self.assertGreater(on["heal_tree"]["aura_hps"], 0.0)

    @requires_kb
    def test_cli_switch(self):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = sustain.main(["builds/test-05-healer-ki.txt", "--engine", "healer", "--heal-tree-slas", "--json"])
        self.assertEqual(rc, 0)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sustain.main([str(sch.FIXTURE_DIR / "sheet.json"), "--heal-tree-slas"]), 2)

    def test_class_gate_and_missing_item(self):
        sh = _sheet(sp_max=500.0)
        off = sustain.heal_output(sh, self.SC)
        pal = sustain.heal_output(sh, self.SC, params=self.ON, owned=[("Radiant Servant (Pal)", "Radiant Servant: Cure Moderate Wounds")])   # Sacred Fist tree, Cleric class
        self.assertEqual(pal["hps"], off["hps"])
        none = sustain.heal_output(sh, self.SC, params=self.ON, owned=[("Sacred Fist", "Sacred Fist: Sacred Flame")])
        self.assertEqual(none["hps"], off["hps"])
        self.assertNotIn("tree_heals", none)

    def test_rows_match_the_builder_xml(self):
        import re
        from pathlib import Path
        f = Path(__file__).resolve().parents[2] / "data" / "ddobuilder" / "Output" / "DataFiles" / "EnhancementTrees" / "ExaltedAngel.tree.xml"
        if not f.exists():
            self.skipTest("DDO Builder XML not present")
        txt = f.read_text(encoding="utf-8")
        for name, amount in (("Healing Pillar", "0 5 15 6"), ("Chain Cure", "0 40 20 9"), ("Cure Moderate Wounds, Mass", "0 35 15 9")):
            self.assertRegex(txt, re.escape(f"<Item>{name}</Item>") + r"\s*<Item>None</Item>\s*<AType>SpellInfo</AType>\s*<Amount size=\"4\">" + re.escape(amount))
        rows = {r["name"]: r for r in sustain.TREE_HEALS}
        self.assertEqual((rows["Exalted Angel: Chain Cure"]["sp"], rows["Exalted Angel: Chain Cure"]["cd"]), (40.0, 9.0))

    @requires_kb
    def test_role_metrics_passes_the_param_only_when_set(self):
        from ddoengine import objectives, scenario, score, simparse
        b = simparse.load_build("df77d066")                                              # Cleric 17 / Paladin 3, Radiant Servant and Exalted Angel
        sc = scenario.get("P_dummy")
        sheet = score.compute_sheet(b, sc)
        cl = dict(b.class_levels)
        off = objectives.role_metrics(sheet, sc, "healer", class_levels=cl, build=b)
        on = objectives.role_metrics(sheet, dict(sc, heal_tree_slas=True), "healer", class_levels=cl, build=b)
        self.assertNotIn("heal_tree", off)
        self.assertGreater(on["heal_hps"], off["heal_hps"])
        self.assertEqual(on["heal_hps_class_list"], off["heal_hps"])
        plain = simparse.load_build("b46ef732")                                          # Arcane Trickster / Cleric 17 without the tree items
        sh2 = score.compute_sheet(plain, sc)
        a = objectives.role_metrics(sh2, sc, "healer", class_levels=dict(plain.class_levels), build=plain)["heal_hps"]
        c = objectives.role_metrics(sh2, dict(sc, heal_tree_slas=True), "healer", class_levels=dict(plain.class_levels), build=plain)["heal_hps"]
        self.assertEqual(a, c)


class HealClassCasterLevelLoop112(unittest.TestCase):
    def _hps(self, spell_cl, caster_level):
        v = {"hp": 1000, "level": 30, "sp_max": 3000, "spell_power": {"Positive": 0}, "spell_cl": spell_cl, "caster_level": caster_level}
        return sustain.heal_output({"values": v}, {}, heal_spells=["Cure Critical Wounds"], heal_class="Cleric", class_level=7.0)["hps"]

    def test_heal_class_uses_its_own_caster_level(self):
        own = self._hps({}, {})
        self.assertEqual(self._hps({"*": 30}, {"Sorcerer": 30, "Cleric": 7}), own)
        self.assertGreater(self._hps({"*": 30}, {"Sorcerer": 30}), own)                 # no per-class level known: old behaviour
        self.assertEqual(self._hps({"*": 30}, {"Cleric": 30}), self._hps({"*": 30}, {}))  # the heal class is the top caster: unchanged


class LifestealPerHitLoop136(unittest.TestCase):
    """Loop 136: lifesteal HP/s was lifesteal_pct x the whole scaled dps_out; it is hp per hit x weapon hits per second."""

    def _p(self, hp, **kw):
        sh = _sheet(hp_regen_hps=0.0, lifesteal_pct=3.0, lifesteal_hp_per_hit={"main": hp, "off": 0.0})
        return sustain.profile(sh, kw.pop("sc", {}), dps_out=1000.0, **kw)

    def test_hp_per_hit_times_weapon_hits(self):
        self.assertAlmostEqual(self._p(1.5, hits_per_s=2.5)["lifesteal_hps"], 1.5 * 2.5)       # was 0.03 x 1000 = 30

    def test_vampirism_2_and_3_have_a_one_second_internal_cooldown(self):
        self.assertAlmostEqual(self._p(4.5, hits_per_s=2.5)["lifesteal_hps"], 4.5)
        self.assertAlmostEqual(self._p(3.0, hits_per_s=0.5)["lifesteal_hps"], 1.5)

    def test_spell_engine_has_no_weapon_hit(self):
        from unittest import mock
        from ddoengine import damage
        with mock.patch.object(damage, "evaluate", return_value={"kind": "caster", "hits_per_s": 1.0, "dps_total": 1900.0, "details": {}}):
            self.assertEqual(self._p(1.5, sc={"engine": "caster"})["lifesteal_hps"], 0.0)
        with mock.patch.object(damage, "evaluate", return_value={"kind": "melee", "hits_per_s": 3.0, "dps_total": 900.0, "details": {"hits_mh_min": 120.0, "hits_oh_min": 60.0}}):
            self.assertAlmostEqual(self._p(1.5, sc={"engine": "melee-swf"})["lifesteal_hps"], 1.5 * 2.0)

    def test_without_a_hit_rate_the_pct_of_dps_remains(self):
        self.assertAlmostEqual(self._p(1.5)["lifesteal_hps"], 0.03 * 1000.0)


class LifestealFloorOnEnginePathLoop146(unittest.TestCase):
    """Loop 146: the engine-derived Vampirism hit rate never reached the U40 per-hit minimum (lifesteal_hits_per_s stayed 0)."""

    def _p(self, hp, skull, ev):
        from unittest import mock
        from ddoengine import damage
        sh = _sheet(hp_regen_hps=0.0, lifesteal_pct=3.0, lifesteal_hp_per_hit={"main": hp, "off": 0.0}, potion_heal_hps=0.0, self_heal=0.0,
                    incoming_healing_amp=30.0, healing_amp_by_school={"Positive": 0.0})
        with mock.patch.object(damage, "evaluate", return_value=ev):
            return sustain.profile(sh, {"engine": "melee-swf"}, skull=skull)

    def test_engine_hit_rate_feeds_the_per_hit_floor(self):
        ev = {"kind": "melee", "dps_total": 900.0, "details": {"hits_mh_min": 147.42, "hits_oh_min": 0.0}}
        p = self._p(1.5, 10, ev)
        r = 147.42 / 60.0
        self.assertAlmostEqual(p["lifesteal_hits_per_s"], r)
        self.assertAlmostEqual(p["heal_in_self_dps"], 1.0 * r)            # 1.5 x 0.04 x 1.3 = 0.078 per hit -> 1 HP per hit
        self.assertAlmostEqual(self._p(1.5, 0, ev)["heal_in_self_dps"], 1.5 * r * 1.3)        # skull 0 unchanged

    def test_reported_rate_is_the_icd_capped_one(self):
        ev = {"kind": "melee", "dps_total": 900.0, "details": {"hits_mh_min": 150.0, "hits_oh_min": 0.0}}
        self.assertAlmostEqual(self._p(4.5, 10, ev)["lifesteal_hits_per_s"], 1.0)      # Vampirism 2/3: one proc per second


if __name__ == "__main__":
    unittest.main()
