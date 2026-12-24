"""Tests of ddoengine.reaper as the single source of Reaper tables (round 7, WP6)."""
import unittest

from ddoengine import reaper, survival


class SelfVersusOther(unittest.TestCase):
    def test_skull_10_factors(self):
        """Wiki Reaper_difficulty: in-combat self heal 4 % versus healing given 64 % at skull 10 (16x)."""
        self.assertAlmostEqual(reaper.self_heal_combat(10), 0.04, places=12)
        self.assertAlmostEqual(reaper.heal_other(10), 0.64, places=12)
        self.assertAlmostEqual(reaper.heal_other(10) / reaper.self_heal_combat(10), 16.0, places=9)

    def test_formulas_all_skulls(self):
        for s in reaper.SKULLS:
            self.assertAlmostEqual(reaper.self_heal_combat(s), (11 - s) / 25, places=12)
            self.assertAlmostEqual(reaper.heal_other(s), (26 - s) / 25, places=12)
            self.assertAlmostEqual(reaper.dmg_taken(s), (s * s + 11) / 10, places=12)
            self.assertGreater(reaper.heal_other(s), reaper.self_heal_combat(s))

    def test_skull_zero_is_neutral(self):
        for fn in (reaper.self_heal_combat, reaper.heal_other, reaper.dmg_taken, reaper.dmg_dealt):
            self.assertEqual(fn(0), 1.0)
        self.assertEqual(reaper.death_timer(0), 0.0)
        self.assertEqual(reaper.death_timer(7), 42.0)

    def test_bad_skull(self):
        for bad in (-1, 11, 2.5, "x", None):
            with self.assertRaises(ValueError):
                reaper.check_skull(bad)

    def test_bool_skull_rejected_loop109(self):
        """Loop 109: True == 1 used to pass as skull 1 (dmg_taken(True) was the R1 value)."""
        for bad in (True, False):
            with self.assertRaises(ValueError):
                reaper.check_skull(bad)
        with self.assertRaises(ValueError):
            reaper.dmg_taken(True)

    def test_dmg_dealt_validates_content_at_skull_zero_loop109(self):
        """Loop 109: dmg_dealt(0, 'bogus') returned 1.0 while dmg_dealt(1, 'bogus') raised."""
        for s in (0, 1):
            with self.assertRaises(ValueError):
                reaper.dmg_dealt(s, "bogus")
        self.assertEqual(reaper.dmg_dealt(0, "raids"), 1.0)


class SkullValidationLoop117(unittest.TestCase):
    def test_infinite_skull_is_a_value_error(self):
        for bad in (float("inf"), float("-inf"), float("nan")):
            with self.assertRaises(ValueError):
                reaper.check_skull(bad)
        with self.assertRaises(ValueError):
            reaper.dmg_taken(float("inf"))


class Eras(unittest.TestCase):
    def test_era_ratio_physical_quests(self):
        for s in range(1, 8):
            self.assertAlmostEqual(reaper.era_ratio(s), 1.0, places=2)
        self.assertAlmostEqual(reaper.era_ratio(10), 0.64, places=2)
        self.assertAlmostEqual(reaper.era_ratio(9), 0.84, places=2)

    def test_era_ratio_spell_and_raids(self):
        self.assertAlmostEqual(reaper.era_ratio(7, "spell"), 1.09, places=2)
        self.assertAlmostEqual(reaper.era_ratio(10, "spell"), 0.94, places=2)
        self.assertGreater(reaper.era_ratio(8, "physical", "raids"), 1.0)

    def test_round_trip(self):
        d = 1000.0
        self.assertAlmostEqual(reaper.to_unscaled_dps(d * reaper.dmg_dealt(6), 6), d, places=9)
        self.assertAlmostEqual(reaper.to_current_dps(d, 10), d * reaper.era_ratio(10), places=9)
        with self.assertRaises(ValueError):
            reaper.to_unscaled_dps(1.0, 6, era="nope")


class SingleSource(unittest.TestCase):
    def test_tables_function_matches_tables(self):
        t = reaper.tables()
        self.assertEqual(t["heal_other"], dict(reaper.HEAL_OTHER))
        self.assertEqual(set(t["taken"]), set(reaper.SKULLS))
        self.assertEqual(len(t), 11)

    def test_survival_reads_reaper(self):
        """survival keeps no copy of a Reaper table: it imports the module and calls it (heal_in_dps uses the two heal factors)."""
        self.assertIs(survival.reaper, reaper)
        inp = {"hamp": 0.0, "incoming_hamp": 0.0, "lsamp": 0.0}
        prof = {"self_heal_hps": 100.0, "regen_hps": 0.0, "lifesteal_hps": 0.0, "potion_floor_hps": 0.0, "ally_heal_hps": 100.0}
        h = survival.heal_in_dps(prof, inp, 10, survival.r7_params())
        self.assertAlmostEqual(h["self"], 100 * 0.04, places=9)
        self.assertAlmostEqual(h["ally"], 100 * 0.64, places=9)

    def test_cc_and_bypass_unchanged(self):
        self.assertEqual(reaper.cc_duration(60.0, 10), 6.0)
        self.assertEqual(reaper.conc_bypass(10), 30.0)
        self.assertEqual(reaper.inc_bypass(10), 35.0)


if __name__ == "__main__":
    unittest.main()
