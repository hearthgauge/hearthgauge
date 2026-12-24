"""Tests for the sustain table generator (DATAOPS-2): ``python3 -m unittest tests.test_dataops_sustain``."""
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_sustain", ROOT / "tools/dataops/make_sustain.py")
MS = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MS)


def cache_copy() -> Path:
    d = Path(tempfile.mkdtemp())
    for n in ("spells.json", "classes.json"):
        shutil.copy(ROOT / "data/cache" / n, d / n)
    return d


class RealTree(unittest.TestCase):
    def test_file_on_disk_is_what_the_cache_gives(self):
        self.assertEqual((ROOT / "data/sustain/sources.json").read_text(encoding="utf-8"), MS.render(MS.build()))

    def test_check_mode_passes_and_writes_nothing(self):
        before = (ROOT / "data/sustain/sources.json").read_bytes()
        self.assertEqual(MS.main(["--check"]), 0)
        self.assertEqual((ROOT / "data/sustain/sources.json").read_bytes(), before)

    def test_estimated_costs_are_flagged_d(self):
        t = MS.build()
        e = t["spells"]["Cure Moderate Wounds, Mass"]["by_class"]["Cleric"]
        self.assertEqual((e["cost"], e["cost_ev"], e["slot_level"]), (30, "D", 6))     # no cost in the cache: 5 x 6
        e = t["spells"]["Cure Light Wounds"]["by_class"]["Cleric"]
        self.assertEqual((e["cost"], e["cost_ev"], e["slot_level"]), (6, "E", 1))      # Cleric level is -1 in the cache: magnitude kept

    def test_heal_and_mass_heal_get_half_spell_power(self):
        s = MS.build()["spells"]
        self.assertEqual((s["Heal"]["spell_power_share"], s["Heal, Mass"]["spell_power_share"]), (0.5, 0.5))
        self.assertTrue(s["Heal, Mass"]["mass"])
        self.assertFalse(s["Heal"]["mass"])


class Mutations(unittest.TestCase):
    def setUp(self):
        self.d = cache_copy()
        self.addCleanup(shutil.rmtree, self.d)

    def edit(self, name, fn):
        p = self.d / name
        j = json.loads(p.read_text(encoding="utf-8"))
        fn(j)
        p.write_text(json.dumps(j), encoding="utf-8")

    def table_text(self):
        return MS.render(MS.build(self.d))

    def test_a_cache_change_shows_as_a_difference(self):
        base = self.table_text()
        self.edit("spells.json", lambda j: j["Cure Light Wounds"]["cost_by_class"].__setitem__("Bard", 7))
        self.assertNotEqual(self.table_text(), base)

    def test_check_mode_fails_on_a_hand_edited_table(self):
        out = self.d / "sources.json"
        out.write_text(self.table_text(), encoding="utf-8")
        args = ["--cache-dir", str(self.d), "--out", str(out), "--check"]
        self.assertEqual(MS.main(args), 0)
        out.write_text(out.read_text(encoding="utf-8").replace('"cost": 6', '"cost": 7', 1), encoding="utf-8")
        self.assertEqual(MS.main(args), 1)

    def test_write_then_check(self):
        out = self.d / "sub" / "sources.json"
        self.assertEqual(MS.main(["--cache-dir", str(self.d), "--out", str(out)]), 0)
        self.assertEqual(MS.main(["--cache-dir", str(self.d), "--out", str(out), "--check"]), 0)

    def test_missing_spell_and_missing_cache_end_with_fix(self):
        self.edit("spells.json", lambda j: j.pop("Heal"))
        with self.assertRaises(MS.SustainError) as c:
            MS.build(self.d)
        self.assertIn("Fix:", str(c.exception))
        (self.d / "classes.json").unlink()
        self.assertEqual(MS.main(["--cache-dir", str(self.d), "--stdout"]), 2)

    def test_class_without_a_slot_is_an_error(self):
        self.edit("classes.json", lambda j: j["Paladin"].__setitem__("spell_slots", {}))
        with self.assertRaises(MS.SustainError) as c:
            MS.build(self.d)
        self.assertIn("Paladin", str(c.exception))


class FirstClassLevel(unittest.TestCase):
    def test_first_row_with_a_slot(self):
        slots = {"1": [0, 0], "2": [1, 0], "3": [1, 1]}
        self.assertEqual(MS.first_class_level(slots, 1), 2)
        self.assertEqual(MS.first_class_level(slots, 2), 3)
        self.assertIsNone(MS.first_class_level(slots, 3))


if __name__ == "__main__":
    unittest.main()
