"""Local correction layer for upstream data (ddoengine/corrections.py, data/data-corrections.json), video round 2026-11-20.

Unit tests of the layer on stand-in data, then one class per fix on the real cache (I14, I21, I31, I32, I28)."""
import copy
import unittest
from types import SimpleNamespace

from ddoengine import corrections, gear


def _eff(types, amount, bonus="Artifact", items=()):
    return corrections.make_effect({"types": list(types), "bonus": bonus, "amount": [amount], "items": list(items)})


def _fake():
    return SimpleNamespace(
        sets={"S": {"name": "S", "tiers": [{"count": 3, "effects": [], "description": "+10 thing"},
                                           {"count": 2, "effects": [_eff(["MRR"], 5)], "description": "+5 MRR"}]}},
        augments={"A": {"name": "A", "effects": [_eff(["Weapon_Damage"], 4, "Quality")], "description": "+4 Quality bonus to Damage."}},
        itembuffs={"T": [{"name": "T", "effects": [_eff(["WeaponAlacrityClass"], 15, "Enhancement", ["Ranged"]),
                                                    _eff(["WeaponAlacrityClass"], 15, "Enhancement", ["Melee"])]}]},
        items={"I": {"name": "I", "buffs": [{"name": "B", "bonus_type": "Insightful"}], "augment_slots": [{"type": "Blue"}]}})


class LayerTests(unittest.TestCase):
    def run_one(self, data, entry):
        import json, tempfile, pathlib
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / "c.json"
            p.write_text(json.dumps({"corrections": [entry]}))
            return corrections.apply_corrections(data, p)

    def _trees(self):
        return SimpleNamespace(trees={"T": {"items": [{"name": "T: Knowledge", "effects": [_eff(["MaxCasterLevel"], 2, "Enhancement", ["Cold"]),
                                                                                           _eff(["MaxCasterLevel"], 1, "Enhancement", ["Acid"])]},
                                                         {"name": "T: Core", "effects": []}]}})

    def test_tree_item_effect_amount_changes_only_the_matching_effect(self):
        d = self._trees()
        st = self.run_one(d, {"id": "x", "op": "tree_item_effect_amount", "tree": "T", "item": "T: Knowledge", "type": "MaxCasterLevel", "items": ["Cold"], "old": 2, "new": 1})
        self.assertEqual(st["applied"], ["x"])
        self.assertEqual([e["amount"] for e in d.trees["T"]["items"][0]["effects"]], [[1.0], [1.0]])

    def test_tree_item_effect_amount_is_skipped_when_upstream_changed(self):
        d = self._trees()
        st = self.run_one(d, {"id": "x", "op": "tree_item_effect_amount", "tree": "T", "item": "T: Knowledge", "type": "MaxCasterLevel", "items": ["Acid"], "old": 2, "new": 1})
        self.assertEqual([x["id"] for x in st["skipped"]], ["x"])

    def test_tree_display_effect_amount_zeroes_only_the_named_display(self):
        d = SimpleNamespace(trees={"T": {"items": [
            {"name": "T: A", "effects": [_eff(["UniversalSpellPower"], 5, "Enhancement"),
                                         dict(_eff(["UniversalSpellPower"], 5, "Enhancement"), display="per Core")]},
            {"name": "T: B", "effects": [dict(_eff(["UniversalSpellPower"], 5, "Enhancement"), display="per Core")]}]}})
        entry = {"id": "x", "op": "tree_display_effect_amount", "tree": "T", "display": "per Core", "old": 5, "new": 0}
        self.assertEqual(self.run_one(d, entry)["applied"], ["x"])
        self.assertEqual([[e["amount"] for e in it["effects"]] for it in d.trees["T"]["items"]], [[[5.0], [0.0]], [[0.0]]])
        d2 = SimpleNamespace(trees={"T": {"items": [{"name": "T: A", "effects": [dict(_eff(["UniversalSpellPower"], 0, "Enhancement"), display="per Core")]}]}})
        self.assertEqual([x["id"] for x in self.run_one(d2, entry)["skipped"]], ["x"])      # upstream is no longer 5

    def test_augment_min_level_changes_only_the_expected_value(self):
        entry = {"id": "x", "op": "set_augment_min_level", "augment": "A", "old": 318, "new": 18}
        d = SimpleNamespace(augments={"A": {"name": "A", "min_level": 318}})
        self.assertEqual(self.run_one(d, entry)["applied"], ["x"])
        self.assertEqual(d.augments["A"]["min_level"], 18)
        fixed = SimpleNamespace(augments={"A": {"name": "A", "min_level": 18}})
        self.assertEqual([x["id"] for x in self.run_one(fixed, entry)["skipped"]], ["x"])          # upstream corrected it

    def test_feat_effect_amount_changes_only_the_matching_effect(self):
        d = SimpleNamespace(feats={"F": {"name": "F", "effects": [_eff(["SpellPower"], 40, "Feat", ["Negative"]), _eff(["SpellPower"], 40, "Feat", ["Fire"]),
                                                                  _eff(["UniversalSpellPower"], 40, "Feat")]}})
        entry = {"id": "x", "op": "feat_effect_amount", "feat": "F", "type": "SpellPower", "items": ["Negative"], "old": 40, "new": 10}
        self.assertEqual(self.run_one(d, entry)["applied"], ["x"])
        self.assertEqual([e["amount"] for e in d.feats["F"]["effects"]], [[10.0], [40.0], [40.0]])
        d2 = SimpleNamespace(feats={"F": {"name": "F", "effects": [_eff(["SpellPower"], 10, "Feat", ["Negative"])]}})
        self.assertEqual([x["id"] for x in self.run_one(d2, entry)["skipped"]], ["x"])

    def test_tree_item_add_effect_adds_once_and_defers_to_upstream(self):
        d = self._trees()
        entry = {"id": "x", "op": "tree_item_add_effect", "tree": "T", "item": "T: Core", "effect": {"types": ["MeleePower"], "bonus": "Enhancement", "amount": [5]}}
        self.assertEqual(self.run_one(d, entry)["applied"], ["x"])
        self.assertEqual(d.trees["T"]["items"][1]["effects"][0]["amount"], [5.0])
        d2 = self._trees()
        d2.trees["T"]["items"][1]["effects"] = [_eff(["MeleePower"], 5, "Enhancement")]
        self.assertEqual([x["id"] for x in self.run_one(d2, entry)["skipped"]], ["x"])

    def test_fill_set_tiers_replaces_empty_tiers_and_marks_the_set(self):
        d = _fake()
        st = self.run_one(d, {"id": "x", "op": "fill_set_tiers", "set": "S", "tiers": [
            {"count": 3, "description": "+10 thing", "effects": [{"types": ["MeleePower"], "amount": [10]}]}]})
        self.assertEqual(st["applied"], ["x"])
        self.assertEqual(d.sets["S"]["tiers"][0]["effects"][0]["amount"], [10.0])
        self.assertTrue(d.sets["S"]["local_correction"])

    def test_fill_set_tiers_is_skipped_when_upstream_filled_the_tier(self):
        d = _fake()
        d.sets["S"]["tiers"][0]["effects"] = [_eff(["MeleePower"], 12)]
        st = self.run_one(d, {"id": "x", "op": "fill_set_tiers", "set": "S", "tiers": [
            {"count": 3, "description": "+10 thing", "effects": [{"types": ["MeleePower"], "amount": [10]}]}]})
        self.assertEqual(st["applied"], [])
        self.assertEqual(d.sets["S"]["tiers"][0]["effects"][0]["amount"], [12.0])      # upstream wins, never double-applied

    def test_add_set_tier_is_skipped_when_upstream_has_the_effect(self):
        d = _fake()
        entry = {"id": "x", "op": "add_set_tier", "set": "S",
                 "tier": {"count": 2, "description": "+3 MRR", "effects": [{"types": ["MRR"], "amount": [3]}]}}
        self.assertEqual(self.run_one(d, entry)["applied"], [])
        self.assertEqual(len(d.sets["S"]["tiers"]), 2)

    def test_amount_corrections_apply_only_while_upstream_has_the_old_value(self):
        d = _fake()
        entry = {"id": "x", "op": "set_itembuff_amount", "template": "T", "type": "WeaponAlacrityClass", "item": "Ranged", "old": 15, "new": 20}
        self.assertEqual(self.run_one(d, entry)["applied"], ["x"])
        amounts = {e["items"][0]: e["amount"] for e in d.itembuffs["T"][0]["effects"]}
        self.assertEqual(amounts, {"Ranged": [20.0], "Melee": [15.0]})                    # only the named Item
        d2 = _fake()
        d2.itembuffs["T"][0]["effects"][0]["amount"] = [18.0]
        st = self.run_one(d2, entry)
        self.assertEqual((st["applied"], st["skipped"][0]["id"]), ([], "x"))              # upstream changed: reported, not overridden

    def test_itembuff_amount_can_rekey_items_while_guarded(self):
        d = _fake()
        d.itembuffs["D"] = [{"name": "D", "effects": [_eff(["DR"], 5, "Not Set", ["Evil"])]}]
        entry = {"id": "x", "op": "set_itembuff_amount", "template": "D", "type": "DR", "item": "Evil", "old": 5, "new": 15, "new_items": ["Epic"]}
        self.assertEqual(self.run_one(d, entry)["applied"], ["x"])
        e = d.itembuffs["D"][0]["effects"][0]
        self.assertEqual((e["amount"], e["items"]), ([15.0], ["Epic"]))
        d2 = _fake()
        d2.itembuffs["D"] = [{"name": "D", "effects": [_eff(["DR"], 15, "Not Set", ["Epic"])]}]    # upstream fixed: untouched
        self.assertEqual(self.run_one(d2, entry)["applied"], [])
        self.assertEqual(d2.itembuffs["D"][0]["effects"][0]["items"], ["Epic"])

    def test_augment_amount_moves_amount_and_description(self):
        d = _fake()
        self.run_one(d, {"id": "x", "op": "set_augment_amount", "augment": "A", "type": "Weapon_Damage", "old": 4, "new": 3,
                         "description": "+3 Quality bonus to Damage."})
        self.assertEqual(d.augments["A"]["effects"][0]["amount"], [3.0])
        self.assertEqual(d.augments["A"]["description"], "+3 Quality bonus to Damage.")

    def test_item_buff_and_slot_corrections_check_the_old_value(self):
        d = _fake()
        st = self.run_one(d, {"id": "x", "op": "item_buff_field", "items": ["I"], "buff": "B", "field": "bonus_type", "old": "Insightful", "new": "Equipment"})
        self.assertEqual((st["applied"], d.items["I"]["buffs"][0]["bonus_type"]), (["x"], "Equipment"))
        st = self.run_one(d2 := _fake(), {"id": "y", "op": "item_buff_field", "items": ["I"], "buff": "B", "field": "bonus_type",
                                                  "old": "Equipment", "new": "Profane"})   # upstream is Insightful: not the old value
        self.assertEqual((st["applied"], d2.items["I"]["buffs"][0]["bonus_type"]), ([], "Insightful"))
        d3 = _fake()
        st = self.run_one(d3, {"id": "z", "op": "item_augment_slot", "item": "I", "old": "Blue", "new": "Green"})
        self.assertEqual((st["applied"], d3.items["I"]["augment_slots"][0]["type"]), (["z"], "Green"))

    def test_exclude_items_correction_applies_only_while_upstream_has_no_list(self):
        entry = {"id": "e", "op": "item_buff_exclude_items", "items": ["I"], "buff": "B", "exclude": ["Sonic"]}
        d = _fake()
        st = self.run_one(d, entry)
        self.assertEqual((st["applied"], d.items["I"]["buffs"][0]["exclude_items"]), (["e"], ["Sonic"]))
        d2 = _fake()
        d2.items["I"]["buffs"][0]["exclude_items"] = ["Sonic", "Force"]     # upstream changed the list: never overwritten silently
        st = self.run_one(d2, entry)
        self.assertEqual((st["applied"], d2.items["I"]["buffs"][0]["exclude_items"]), ([], ["Sonic", "Force"]))
        self.assertEqual([x["id"] for x in st["skipped"]], ["e"])

    def test_apply_is_idempotent_per_data_object_and_a_missing_file_is_empty(self):
        d = _fake()
        first = corrections.apply_corrections(d)
        self.assertIs(corrections.apply_corrections(d), first)
        self.assertEqual(corrections.load_corrections("/nonexistent.json"), [])

    def test_every_entry_of_the_file_is_sourced_and_graded(self):
        entries = corrections.load_corrections()
        self.assertTrue(entries)
        ids = [e["id"] for e in entries]
        self.assertEqual(len(ids), len(set(ids)))
        for e in entries:
            self.assertIn(e["evidence"], ("frame-confirmed", "family-inferred", "tooltip", "release-notes"), e["id"])
            self.assertTrue(e["source"], e["id"])


class SplitAugmentEffectTests(unittest.TestCase):
    TYPES = ["HealingAmplification", "NegativeHealingAmplification", "RepairAmplification"]
    ENTRY = {"id": "x", "op": "split_augment_effect", "augment": "A", "types": TYPES, "bonus": "Competence", "old": 61,
             "split": {"NegativeHealingAmplification": "Profane", "RepairAmplification": "Enhancement"}}

    def run_one(self, data, entry):
        return LayerTests.run_one(self, data, entry)

    def rows(self, data):
        return [(e["types"], e["bonus"], e["amount"]) for e in data.augments["A"]["effects"]]

    def test_each_split_type_gets_its_own_bonus_and_the_rest_keeps_the_upstream_one(self):
        d = SimpleNamespace(augments={"A": {"name": "A", "effects": [_eff(self.TYPES, 61, "Competence")]}})
        self.assertEqual(self.run_one(d, self.ENTRY)["applied"], ["x"])
        self.assertEqual(self.rows(d), [(["HealingAmplification"], "Competence", [61.0]), (["NegativeHealingAmplification"], "Profane", [61.0]),
                                        (["RepairAmplification"], "Enhancement", [61.0])])

    def test_skipped_once_upstream_changed_the_effect(self):
        for effects in ([_eff(["HealingAmplification"], 61, "Competence"), _eff(["NegativeHealingAmplification"], 61, "Profane")],
                        [_eff(self.TYPES, 61, "Profane")], [_eff(self.TYPES, 62, "Competence")]):
            d = SimpleNamespace(augments={"A": {"name": "A", "effects": copy.deepcopy(effects)}})
            self.assertEqual([x["id"] for x in self.run_one(d, self.ENTRY)["skipped"]], ["x"])
            self.assertEqual(d.augments["A"]["effects"], effects)


class MelancholicConverterTests(unittest.TestCase):
    """The augment's own text: Competence positive, Enhancement repair, Profane negative amplification (both tiers)."""

    @classmethod
    def setUpClass(cls):
        from ddoengine import cache
        cls.data = cache.load()

    def test_each_amplification_has_the_bonus_type_of_the_augment_text(self):
        for tier, amount in (("Heroic", 19.0), ("Legendary", 61.0)):
            got = {t: (e["bonus"], e["amount"]) for e in self.data.augments[f"Melancholic Converter ({tier})"]["effects"] for t in e["types"]}
            self.assertEqual(got, {"HealingAmplification": ("Competence", [amount]), "RepairAmplification": ("Enhancement", [amount]),
                                   "NegativeHealingAmplification": ("Profane", [amount])}, tier)


class RobustnessTests(unittest.TestCase):
    def run_entries(self, data, entries):
        import json, tempfile, pathlib
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / "c.json"
            p.write_text(json.dumps({"corrections": entries}))
            return corrections.apply_corrections(data, p)

    def test_entry_without_id_or_op_does_not_stop_the_following_entries(self):
        d = _fake()
        st = self.run_entries(d, [{"op": "set_augment_amount", "augment": "A", "type": "Weapon_Damage", "old": 4, "new": 3},
                                  {"id": "noop"},
                                  {"id": "ok", "op": "item_augment_slot", "item": "I", "old": "Blue", "new": "Green"}])
        self.assertEqual(st["applied"], ["<no id>", "ok"])
        self.assertEqual([x["id"] for x in st["skipped"]], ["noop"])
        self.assertEqual(d.items["I"]["augment_slots"][0]["type"], "Green")

    def test_multi_item_entry_reports_unmatched_items_as_partial(self):
        d = _fake()
        d.items["J"] = {"name": "J", "buffs": [{"name": "B", "bonus_type": "Other"}]}
        st = self.run_entries(d, [{"id": "m", "op": "item_buff_field", "buff": "B", "field": "bonus_type", "old": "Insightful",
                                   "new": "Quality", "items": ["I", "J", "Missing"]}])
        self.assertEqual(st["applied"], ["m"])
        self.assertEqual(st["partial"], [{"id": "m", "unmatched": ["J", "Missing"]}])
        self.assertEqual(d.items["I"]["buffs"][0]["bonus_type"], "Quality")

    def test_real_entries_have_no_unmatched_items(self):
        from ddoengine import cache
        try:
            cache.reset_memo()
            d = cache.load()
        except Exception:
            self.skipTest("cache not available")
        self.assertEqual(corrections.status(d)["partial"], [])


class ApplicationPointTests(unittest.TestCase):
    """T1: the layer is applied once, by cache.load(), whatever runs first."""

    def setUp(self):
        from ddoengine import cache
        self.cache = cache
        try:
            cache.reset_memo()
            self.data = cache.load()
        except Exception:
            self.skipTest("cache not available")

    def test_load_applies_without_any_gear_call(self):
        st = getattr(self.data, corrections.APPLIED_ATTR)
        self.assertTrue(st["applied"])
        self.assertEqual(self.data.augments["Dolorous Quality Damage (Legendary)"]["effects"][0]["amount"], [3.0])

    def test_gear_hook_is_a_noop_afterwards_and_keeps_the_index(self):
        idx = gear._index_for(self.data)
        gear._merge_extra_items(self.data)
        gear._apply_local_corrections(self.data)
        self.assertIs(gear._index_for(self.data), idx)
        self.assertIs(self.cache.load(), self.data)

    def test_order_independent_for_the_corrected_tables(self):
        import json
        a = self.cache._load_from_disk(self.cache.CACHE_DIR)
        b = self.cache._load_from_disk(self.cache.CACHE_DIR)
        corrections.apply_corrections(a)
        gear._index_for(b)
        corrections.apply_corrections(b)
        for attr in ("sets", "itembuffs", "augments"):
            self.assertEqual(json.dumps(getattr(a, attr), sort_keys=True, default=str),
                             json.dumps(getattr(b, attr), sort_keys=True, default=str), attr)

    def test_procs_reader_sees_corrected_data(self):
        from ddoengine import procs
        procs._load_data(None)
        self.assertIsNotNone(getattr(self.cache.load(), corrections.APPLIED_ATTR, None))

    def test_stand_ins_and_a_broken_file_never_raise(self):
        from types import SimpleNamespace
        from unittest import mock

        class Slotted:
            __slots__ = ()
        for obj in (SimpleNamespace(), self.cache.Data.__new__(self.cache.Data), Slotted()):
            self.cache._apply_local_corrections(obj)
        with mock.patch.object(corrections, "load_corrections", side_effect=RuntimeError("boom")):
            self.cache._apply_local_corrections(SimpleNamespace())

    def test_no_import_cycle(self):
        import subprocess, sys
        for mod in ("ddoengine.cache", "ddoengine.corrections"):
            r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(corrections.ROOT)!r}); import {mod}"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class RealDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ddoengine import cache
        cls.data = cache.load()
        gear._load_data(cls.data)                      # the hook applies the corrections once on this Data object

    def eff(self, text, level=34):
        return [(e, src) for e, src in gear.resolve(gear.parse(text), level, self.data).effects]

    def set_eff(self, text, set_name, typ):
        return [e for e, src in self.eff(text) if src.startswith(f"Set: {set_name}") and typ in e["types"]]

    def test_status_lists_every_entry_applied_none_skipped(self):
        st = corrections.status(self.data)
        self.assertEqual(st["skipped"], [])
        self.assertIsNone(st["error"])
        self.assertIn("I14-family-3pc", st["applied"])

    # ---- I14
    FAMILY = "{Hammerfist}\n{Platinum Knuckles}\n{Turncoat}"

    def test_part_of_the_family_3pc_applies_ds10_mp10_helpless5_fortbypass5(self):
        for typ, amount in (("Doublestrike", 10.0), ("MeleePower", 10.0), ("HelplessDamage", 5.0), ("FortificationBypass", 5.0)):
            got = self.set_eff(self.FAMILY, "Part of the Family", typ)
            self.assertEqual([(e["bonus"], e["amount"]) for e in got], [("Artifact", [amount])], typ)
        two = self.eff("{Hammerfist}\n{Platinum Knuckles}")
        self.assertFalse([1 for e, src in two if src.startswith("Set: Part of the Family")])
        self.assertTrue(self.data.sets["Part of the Family"]["local_correction"])

    def test_epic_and_legendary_ravens_eye_2pc_add_crit_confirm_3(self):
        for pieces, name in (("{Epic Raven's Sight}\n{Epic Raven's Talons}", "Epic Raven's Eye"),
                             ("{Legendary Raven's Sight}\n{Legendary Raven's Talons}", "Legendary Raven's Eye")):
            got = self.set_eff(pieces, name, "Weapon_AttackAndDamageCritical")
            self.assertEqual([(e["bonus"], e["amount"], e["items"]) for e in got], [("Artifact", [3.0], ["All"])], name)
        one = self.eff("{Epic Raven's Sight}")
        self.assertFalse([1 for e, src in one if src.startswith("Set:")])

    def test_heroic_ravens_eye_is_unchanged(self):
        for t in self.data.sets["Raven's Eye"]["tiers"]:
            self.assertNotIn("Weapon_AttackAndDamageCritical", [x for e in t["effects"] for x in e["types"]])

    def test_beacon_of_magic_heroic_3pc_mrr_artifact_20(self):
        pieces = "{Thrummingspark Cord}\n{Blurfingered Gloves}\n{Barovian Nobles' Regalia}"
        self.assertEqual([e["amount"] for e in self.set_eff(pieces, "Beacon of Magic Set (Heroic)", "MRR")], [[20.0]])
        self.assertEqual([e["amount"] for e in self.set_eff(pieces, "Beacon of Magic Set (Heroic)", "MRRCap")], [[20.0]])

    def test_set_corrections_leave_legendary_sets_unchanged(self):
        fam = {t["description"]: t["effects"][0]["amount"] for t in self.data.sets["Legendary Part of the Family"]["tiers"]}
        self.assertEqual(sorted(a[0] for a in fam.values()), [15.0, 15.0, 15.0, 30.0])
        mrr = [e["amount"] for t in self.data.sets["Beacon of Magic Set (Legendary)"]["tiers"] for e in t["effects"] if "MRR" in e["types"]]
        self.assertEqual(mrr, [[30.0]])
        self.assertNotIn("local_correction", self.data.sets["Legendary Part of the Family"])

    def test_gearsets_and_procs_paths_see_the_same_corrected_data_object(self):
        import importlib.util
        if importlib.util.find_spec("ddoengine.gearsets") is None:   # ddoengine/gearsets.py is not in the public tree
            self.skipTest("ddoengine.gearsets is not part of this distribution")
        gearsets = importlib.import_module("ddoengine.gearsets")
        self.assertIs(gearsets._data(self.data), self.data)
        tiers = self.data.sets["Part of the Family"]["tiers"]
        self.assertTrue(all(t["effects"] for t in tiers))
        self.assertEqual(gear.extra_items_status(self.data)["error"], None)

    # ---- I21
    def sonic_rows(self, text):
        return [(e["bonus"], e["amount"], sorted(e["items"])) for e, src in self.eff(text) if "EnergyResistance" in e["types"]]

    def test_legendary_downcast_garb_gives_no_sonic(self):
        for item in ("Legendary Downcast Armor", "Legendary Downcast Brawler's Garb"):
            rows = self.sonic_rows("{%s}" % item)
            self.assertEqual(rows, [("Competence", [15.0], ["Acid", "Cold", "Electric", "Fire"])], item)

    def test_family_inferred_downcast_items_and_value_5(self):
        self.assertEqual(self.sonic_rows("{Downcast Armor}"), [("Competence", [5.0], ["Acid", "Cold", "Electric", "Fire"])])
        self.assertEqual(self.sonic_rows("{Legendary Downcast Vest}")[0][2], ["Acid", "Cold", "Electric", "Fire"])
        by_id = {e["id"]: e for e in corrections.load_corrections()}
        self.assertEqual(by_id["I21-downcast-no-sonic"]["evidence"], "frame-confirmed")
        self.assertEqual(by_id["I21-downcast-no-sonic-inferred"]["evidence"], "family-inferred")

    def test_other_elemental_resistance_items_keep_sonic(self):
        crown = [n for n, v in self.data.items.items() if any(b["name"] == "Elemental Resistance" for b in v["buffs"]) and "Downcast" not in n]
        self.assertGreater(len(crown), 20)
        rows = self.sonic_rows("{%s}" % crown[0])
        self.assertIn("Sonic", rows[0][2])

    # ---- I31
    def test_shadow_striker_ranged_alacrity_20_melee_15(self):
        carriers = [n for n, v in self.data.items.items() if any(b["name"] == "Shadow Striker" for b in v["buffs"])]
        self.assertEqual(len(carriers), 7)
        self.assertIn("The Volley's Aria", carriers)
        for name in carriers:
            rows = {e["items"][0]: (e["bonus"], e["amount"]) for e, src in self.eff("{%s}" % name, 36)
                    if "WeaponAlacrityClass" in e["types"] and src.endswith(name)}
            self.assertEqual(rows.get("Ranged"), ("Enhancement", [20.0]), name)
            self.assertEqual(rows.get("Melee"), ("Enhancement", [15.0]), name)
        sd = [e for e in self.data.itembuffs["Shadow Striker"][0]["effects"] if "Doublestrike" in e["types"]]
        self.assertEqual(sd[0]["amount"], [3.0])

    # ---- I32
    def test_demon_engine_firestorm_lore_is_equipment_others_unchanged(self):
        buffs = {b["name"]: b for b in self.data.items["The Demon Engine"]["buffs"]}
        self.assertEqual(buffs["Firestorm Lore"]["bonus_type"], "Equipment")
        self.assertEqual((buffs["Combustion"]["bonus_type"], buffs["Combustion"]["value1"]), ("Insightful", 79.0))
        self.assertEqual((buffs["Power of the Firestorm"]["bonus_type"], buffs["Power of the Firestorm"]["value1"]), ("Equipment", 158.0))
        lore = [(e["bonus"], e["amount"]) for e, src in self.eff("{The Demon Engine}", 34) if "SpellLore" in e["types"]]
        self.assertIn(("Equipment", [23.0]), lore)
        self.assertNotIn(("Insightful", [23.0]), lore)

    # ---- I28
    def test_ring_of_brutal_force_has_a_green_slot(self):
        self.assertEqual(self.data.items["Ring of Brutal Force"]["augment_slots"], [{"type": "Green"}])

    def test_dinosaur_bone_bracers_plain_fang_claw_horn_artifact_scale(self):
        types = [s["type"] for s in self.data.items["Dinosaur Bone Bracers"]["augment_slots"]]
        self.assertEqual(types[:4], ["IoD: Accessory: Artifact Scale Slot", "IoD: Accessory: Fang Slot",
                                     "IoD: Accessory: Claw Slot", "IoD: Accessory: Horn Slot"])
        self.assertEqual(self.data.items["Dinosaur Bone Bracers"]["min_level"], 31)       # frame shows 32: open difference, not corrected
        for other in ("Dinosaur Bone Belt", "Dinosaur Bone Boots", "Dinosaur Bone Gloves", "Dinosaur Bone Necklace", "Dinosaur Bone Ring"):
            self.assertIn("IoD: Accessory: Artifact Fang Slot", [s["type"] for s in self.data.items[other]["augment_slots"]], other)

    def test_gem_of_many_facets_keeps_its_green_slot(self):
        types = [s["type"] for s in self.data.items["Legendary Gem of Many Facets"]["augment_slots"]]
        self.assertIn("Green", types)                  # I-0232 not applied: no wiki / second tooltip (orchestrator decision)

    # ---- I22 / I01 (entry I01-dolorous-quality-legendary, same old-value guard)
    def test_dolorous_quality_damage_legendary_is_3_heroic_stays_1(self):
        leg = self.data.augments["Dolorous Quality Damage (Legendary)"]
        self.assertEqual((leg["effects"][0]["amount"], leg["description"]), ([3.0], "+3 Quality bonus to Damage."))
        self.assertEqual(self.data.augments["Dolorous Quality Damage (Heroic)"]["effects"][0]["amount"], [1.0])
        res = gear.resolve(gear.parse("{Legendary Lamordian Helm}\n    {Dolorous Quality Damage}"), 34, self.data)
        self.assertEqual(res.details[0]["augments"][0][1], "Dolorous Quality Damage (Legendary)")

    # ---- I33 (Spell Focus I / II item buffs held 25 / 50 instead of the numeral's +1 / +2)
    def spell_dc(self, name, level=34):
        return [(e["bonus"], e["amount"]) for e, src in self.eff("{%s}" % name, level) if "SpellDC" in e["types"]]

    def test_spell_focus_i_items_give_plus_1_dc_not_25(self):
        for name in ("Magewright's Cloak", "Magewright's Spectacles", "Stormreaver's Napkin", "Wizard's Ward (Level 16)", "Wizard's Ward (Level 17)"):
            got = self.spell_dc(name)
            self.assertIn(("Equipment", [1.0]), got, name)
            self.assertNotIn(25.0, [a for _, am in got for a in am], name)

    def test_spell_focus_ii_wizards_ward_gives_plus_2_dc_not_50(self):
        for lvl in (18, 23, 24, 25):
            got = self.spell_dc("Wizard's Ward (Level %d)" % lvl)
            self.assertIn(("Equipment", [2.0]), got, lvl)

    def test_every_spell_focus_item_is_in_line_with_its_numeral_and_not_suspect(self):
        from ddoengine import gearsets
        roman = {"I": 1.0, "II": 2.0, "III": 3.0}
        n = 0
        for name, it in self.data.items.items():
            for b in it.get("buffs") or []:
                if b.get("name") == "SpellFocus":
                    n += 1
                    self.assertEqual(b["value1"], roman[b["description1"]], name)
            self.assertIsNone(gearsets.data_suspect(it), name)
        self.assertGreaterEqual(n, 17)

    def test_spell_focus_entries_are_skipped_when_upstream_changes_the_value(self):
        import copy
        d = copy.deepcopy(SimpleNamespace(items={k: v for k, v in self.data.items.items() if k == "Magewright's Cloak"}))
        d.items["Magewright's Cloak"]["buffs"] = [dict(b, value1=1.0) if b["name"] == "SpellFocus" else b for b in d.items["Magewright's Cloak"]["buffs"]]
        st = corrections.apply_corrections(d)
        self.assertIn("I33-spell-focus-i-value", [x["id"] for x in st["skipped"]])


class UpdateEightyOneAuditTests(unittest.TestCase):
    """Update 81.x audit, engine loop 33: tree items the Builder data still holds at the pre-U81.4 value
    (https://www.ddo.com/update-notes/ddo-update-81-4-release-notes, Enhancement Tree Changes)."""

    @classmethod
    def setUpClass(cls):
        from ddoengine import cache
        cls.data = cache.load()

    def item(self, tree, name):
        return next(it for it in self.data.trees[tree]["items"] if it["name"] == name)

    def test_draconic_knowledge_max_caster_level_is_1_for_every_element(self):
        # "Dragonborn's Draconic Knowledge bonus to Max Caster Level has been reduced to 1 (prev: 2)"
        got = {e["items"][0]: e["amount"] for e in self.item("Dragonborn", "Dragonborn: Draconic Knowledge")["effects"] if "MaxCasterLevel" in e["types"]}
        self.assertEqual(got, {"Acid": [1.0], "Cold": [1.0], "Electric": [1.0], "Fire": [1.0]})

    def test_war_soul_core_5_and_6_grant_melee_and_ranged_power(self):
        # "War Caster (Core 5) now grants +5 Melee and Ranged Power", "Implacable Foe (Core 6) now grants +10 Melee and Ranged Power"
        def power(name):
            return [e["amount"] for e in self.item("War Soul", name)["effects"] if "MeleePower" in e["types"] and "RangedPower" in e["types"]]
        self.assertEqual(power("War Soul: War caster: Haste"), [[5.0]])
        self.assertEqual(power("War Soul: Implacable Foe"), [[10.0]])
        self.assertEqual(sum(1 for it in self.data.trees["Warpriest"]["items"] for e in it["effects"] if it["internal"] in ("WPCore5", "WPCore6") and "MeleePower" in e["types"]), 2)

    def test_the_audit_entries_are_applied(self):
        st = corrections.status(self.data)
        for i in ("U81-draconic-knowledge-max-cl-cold", "U81-draconic-knowledge-max-cl-electric", "U81-draconic-knowledge-max-cl-fire",
                  "U81-war-soul-war-caster-power", "U81-war-soul-implacable-foe-power"):
            self.assertIn(i, st["applied"])


    def test_pale_master_cores_give_5_spell_power_each_not_twice(self):
        # ddocompendium.com/w/Pale_Master_Tree (2026-12-15): one "Passive Core Benefits" block per core, +5 Universal, +5 Negative, +3 Negative Healing Amplification
        # (the Builder file repeats it on Cores 2 to 6 as "per Core" effects)
        cores = [it for it in self.data.trees["Pale Master"]["items"] if it["internal"].startswith("PMCore")]
        self.assertEqual(len(cores), 6)
        def total(typ, item=None):
            return sum(e["amount"][0] for it in cores for e in it["effects"] if typ in e["types"] and (item is None or item in e["items"]))
        self.assertEqual(total("UniversalSpellPower"), 30.0)
        self.assertEqual(total("SpellPower", "Negative"), 30.0)
        self.assertEqual(total("NegativeHealingAmplification"), 28.0)          # 6 x 3, plus the 10 of Embraced the Void
        for i in ("PM-per-core-duplicate-negative-poison", "PM-per-core-duplicate-universal", "PM-per-core-duplicate-negative"):
            self.assertIn(i, corrections.status(self.data)["applied"])


    def test_pale_master_cores_give_no_poison_spell_power(self):
        # ddocompendium.com/w/Pale_Master_Tree lists Negative Energy only in the core block; the zeroed "per Core" effects were the only Poison source
        for it in self.data.trees["Pale Master"]["items"]:
            if it["internal"].startswith("PMCore"):
                for e in it["effects"]:
                    if "SpellPower" in e["types"] and "Poison" in e["items"]:
                        self.assertEqual(e["amount"], [0.0], it["name"])

    def test_acolyte_of_the_skin_cores_carry_each_block_once(self):
        # Same duplicate check as the Pale Master one: no tree item lists two identical (type, item, amount) effects
        for it in self.data.trees["Acolyte of the Skin"]["items"]:
            sig = [(tuple(e["types"]), tuple(e["items"]), tuple(e["amount"])) for e in it["effects"] if e["amount"]]
            dup = {x for x in sig if sig.count(x) > 1}
            # Ultimate Fiendish Form holds its own +20 Hit Points beside the +3 of the core block: different amounts, no duplicate
            self.assertEqual(dup, set(), it["name"])

    def test_scion_of_the_shadowfell_gives_10_negative_spell_power(self):
        # ddocompendium.com/w/Scion_of_the_Shadowfell (2026-12-15) and the feat's own text: +10 Negative, +30 Universal (the Builder effect held 40 Negative)
        eff = self.data.feats["Scion of the Shadowfell"]["effects"]
        self.assertEqual([e["amount"] for e in eff if "SpellPower" in e["types"]], [[10.0]])
        self.assertEqual([e["amount"] for e in eff if "UniversalSpellPower" in e["types"]], [[30.0]])
        self.assertIn("PM-scion-of-the-shadowfell-negative-power", corrections.status(self.data)["applied"])

    def test_vile_chemist_hidden_blades_iii_crit_multiplier_counts_once(self):
        # ddocompendium.com/w/Vile_Chemist_Tree (2026-12-15): one +1 Competence bonus to Critical Damage Multiplier; the Builder file lists it twice
        it = next(i for i in self.data.trees["Vile Chemist"]["items"] if i["internal"] == "VileCore5")
        eff = [e for e in it["effects"] if "WeaponCriticalMultiplierClass" in e["types"]]
        self.assertEqual([e["amount"] for e in eff], [[1.0]])
        self.assertIn("VC-hidden-blades-iii-crit-multiplier-twice", corrections.status(self.data)["applied"])

    def test_a_warhammer_or_morningstar_leaves_the_off_hand_free(self):
        # The Builder lists both types as two-handed since 2.0.0.88, for strikethrough only: a shield beside them stays legal
        from ddoengine.gearsets.params import is_two_handed
        self.assertIn("WPN-hand-and-a-half-not-two-handed", corrections.status(self.data)["applied"])
        by_type: dict = {}
        for it in self.data.items.values():
            w = it.get("weapon") or {}
            if w.get("type"):
                by_type.setdefault(w["type"], set()).add(is_two_handed(it))
        for t in ("Warhammer", "Morningstar", "Bastard Sword", "Dwarven Axe"):
            self.assertEqual(by_type[t], {False}, t)
        for t in ("Great Axe", "Great Sword", "Maul", "Falchion", "Great Club", "Quarterstaff"):
            self.assertEqual(by_type[t], {True}, t)
        # the extra items (data/items-extra.json) are merged after the corrections: they must not bring the group back
        from ddoengine import itemsources
        extra = itemsources.extra_items()
        extra = list(extra.values()) if isinstance(extra, dict) else list(extra)
        self.assertEqual([it["name"] for it in extra if (it.get("weapon") or {}).get("type") in ("Warhammer", "Morningstar") and is_two_handed(it)], [])
        # the group agrees with the slots of the item files: no weapon that fits the off hand is two-handed
        self.assertEqual([k for k, it in self.data.items.items() if is_two_handed(it) and "Weapon2" in (it.get("slots") or ())], [])

    def test_weapon_group_drop_op_replaces_shared_lists_and_skips_when_upstream_moved(self):
        spec = {"id": "x", "op": "weapon_group_drop", "group": "Two", "while_in": "Half", "weapons": ["Hammer"]}
        shared = ["Two", "Half", "Melee"]
        items = {"a": {"weapon": {"type": "Hammer", "groups": shared}}, "b": {"weapon": {"type": "Hammer", "groups": shared}},
                 "c": {"weapon": {"type": "Maul", "groups": ["Two"]}}, "d": {}}
        d = SimpleNamespace(weapon_groups={"Two": ["Hammer", "Maul"], "Half": ["Hammer"]}, items=items)
        self.assertIsNone(corrections._apply_one(d, spec))
        self.assertEqual(d.weapon_groups["Two"], ["Maul"])
        self.assertEqual([items[k]["weapon"]["groups"] for k in "abc"], [["Half", "Melee"], ["Half", "Melee"], ["Two"]])
        self.assertEqual(shared, ["Two", "Half", "Melee"])
        self.assertIn("upstream changed", corrections._apply_one(d, spec))
        d = SimpleNamespace(weapon_groups={"Two": ["Hammer"], "Half": []}, items={})
        self.assertIsNotNone(corrections._apply_one(d, spec))

    def test_drop_duplicate_effect_op_keeps_one_and_skips_when_single(self):
        spec = {"id": "x", "op": "tree_item_drop_duplicate_effect", "tree": "T", "item": "T: A", "type": "UniversalSpellPower", "old": 5}
        mk = lambda n: SimpleNamespace(trees={"T": {"items": [{"name": "T: A", "effects": [_eff(["UniversalSpellPower"], 5, "Enhancement") for _ in range(n)]}]}})
        d = mk(2)
        self.assertIsNone(corrections._apply_one(d, spec))
        self.assertEqual(len(d.trees["T"]["items"][0]["effects"]), 1)
        d1 = mk(1)
        self.assertIsNotNone(corrections._apply_one(d1, spec))
        self.assertEqual(len(d1.trees["T"]["items"][0]["effects"]), 1)

    def test_drop_duplicate_effect_op_keeps_effects_that_differ_by_requirements(self):
        spec = {"id": "x", "op": "tree_item_drop_duplicate_effect", "tree": "T", "item": "T: A", "type": "UniversalSpellPower", "old": 5}
        e1, e2 = _eff(["UniversalSpellPower"], 5, "Enhancement"), _eff(["UniversalSpellPower"], 5, "Enhancement")
        e1["reqs"], e2["reqs"] = {"all": [{"type": "Stance", "item": ["A"]}]}, {"all": [{"type": "Stance", "item": ["B"]}]}
        d = SimpleNamespace(trees={"T": {"items": [{"name": "T: A", "effects": [e1, e2]}]}})
        self.assertIsNotNone(corrections._apply_one(d, spec))
        self.assertEqual(len(d.trees["T"]["items"][0]["effects"]), 2)
        e3 = dict(e1)
        d = SimpleNamespace(trees={"T": {"items": [{"name": "T: A", "effects": [e1, e2, e3]}]}})
        self.assertIsNone(corrections._apply_one(d, spec))
        self.assertEqual(len(d.trees["T"]["items"][0]["effects"]), 2)

    def test_no_tree_item_lists_an_identical_simple_effect_twice(self):
        # Engine loop 44 scan: after the corrections, no tree item holds two Simple effects with the same fusion key (the pool would count them twice)
        import json
        for tn, tr in self.data.trees.items():
            for it in tr["items"]:
                seen = set()
                for e in it["effects"]:
                    if e.get("atype") != "Simple" or not e.get("amount") or e.get("display"):
                        continue
                    k = json.dumps([e["types"], e["bonus"], e["items"], e["amount"], e.get("reqs")], sort_keys=True)
                    self.assertNotIn(k, seen, (tn, it["name"]))
                    seen.add(k)


class SavantMaxCasterLevelLoop49Tests(unittest.TestCase):
    """Engine loop 49: the Savant cores 3 and 4 keep "+1 Caster Level" and lose the bundled "+1 Maximum Caster Level"
    (https://ddocompendium.com pages of the four trees, 'Maximum Caster Level' removed 2020-06-04, comment 'U46 Patch 2')."""

    def test_drop_effect_type_op_splits_only_the_named_type(self):
        spec = {"id": "x", "op": "tree_item_drop_effect_type", "tree": "T", "item": "T: A", "type": "MaxCasterLevelSpell", "old": 1}
        both, other, alone = _eff(["CasterLevelSpell", "MaxCasterLevelSpell"], 1, "Enhancement"), _eff(["CasterLevelSpell", "MaxCasterLevelSpell"], 3, "Enhancement"), \
            _eff(["MaxCasterLevelSpell"], 1, "Enhancement")
        d = SimpleNamespace(trees={"T": {"items": [{"name": "T: A", "effects": [both, other, alone]}, {"name": "T: B", "effects": [_eff(["CasterLevelSpell", "MaxCasterLevelSpell"], 1)]}]}})
        self.assertIsNone(corrections._apply_one(d, spec))
        eff = d.trees["T"]["items"][0]["effects"]
        self.assertEqual(eff[0]["types"], ["CasterLevelSpell"])
        self.assertEqual(eff[0]["amount"], [1.0])
        self.assertEqual(eff[1]["types"], ["CasterLevelSpell", "MaxCasterLevelSpell"])      # another amount: untouched
        self.assertEqual(eff[2]["types"], ["MaxCasterLevelSpell"])                          # not bundled: untouched
        self.assertEqual(d.trees["T"]["items"][1]["effects"][0]["types"], ["CasterLevelSpell", "MaxCasterLevelSpell"])   # another item
        self.assertIsNotNone(corrections._apply_one(d, spec))                               # already split: skipped, no change

    def test_real_savant_trees_carry_two_maximum_caster_levels(self):
        from ddoengine import cache
        data = cache.load()
        applied = corrections.status(data)["applied"]
        for el in ("Fire", "Air", "Earth", "Water"):
            tree = f"{el} Savant"
            per_item = {}
            for it in data.trees[tree]["items"]:
                for e in it["effects"]:
                    types = e.get("types") or []
                    if "CasterLevelSpell" in types and not e.get("reqs") and e["amount"] == [1.0]:
                        per_item[it["name"]] = "MaxCasterLevelSpell" in types
            self.assertEqual(len(per_item), 6, (tree, per_item))
            with_max = [n for n, v in per_item.items() if v]
            self.assertEqual(len(with_max), 2, (tree, per_item))                           # core 5 and the core 6 passive
            self.assertTrue(any(i.startswith(f"SAV-{el.lower()}-") for i in applied))

    def test_apotheosis_forms_have_no_alt_element_penalty(self):
        """Engine loop 52 (Earth) and 56 (Fire, Air, Water): the U81.4 note 'Removed the caster level debuffs from the cores for alt-elements' covers every Savant form."""
        from ddoengine import cache
        data = cache.load()
        applied = corrections.status(data)["applied"]
        for el in ("earth", "fire", "air", "water"):
            self.assertIn(f"SAV-{el}-apotheosis-no-alt-element-penalty", applied)
        self.assertIn("SAV-water-apotheosis-no-alt-element-penalty-fire", applied)
        for el in ("Earth", "Fire", "Air", "Water"):
            neg = []
            pos_form = 0
            for it in data.trees[f"{el} Savant"]["items"]:
                if "Elemental Apotheosis" in it["name"]:
                    for e in it["effects"]:
                        types = e.get("types") or []
                        if any("CasterLevel" in t for t in types) and e.get("amount"):
                            if e["amount"][0] < 0:
                                neg.append(e["amount"])
                            elif e["amount"][0] > 0 and e.get("reqs"):
                                pos_form += 1
            self.assertEqual(neg, [], el)
            self.assertGreaterEqual(pos_form, 1, el)             # the +1 / +1 on its own element in the form stays

    def test_savant_cores_3_and_4_are_the_level_6_and_12_cores_of_the_u46_2_note(self):
        """U46 Patch 2 (2020-06-03): 'The level 6 and level 12 core abilities from all four Sorcerer Elemental Savant trees no longer grant +1 Maximum Caster Level'."""
        from ddoengine import cache
        data = cache.load()
        for el, p in (("Fire", "FS"), ("Water", "WS"), ("Air", "AS"), ("Earth", "ES")):
            levels = {}
            for it in data.trees[f"{el} Savant"]["items"]:
                if it.get("internal") in (f"{p}Core3", f"{p}Core4"):
                    levels[it["internal"]] = [r["value"] for r in it["requirements"]["all"] if r["type"] == "BaseClassMinLevel"]
                    for e in it["effects"]:
                        self.assertNotIn("MaxCasterLevelSpell", e.get("types") or [], it["name"])
            self.assertEqual(levels, {f"{p}Core3": [6.0], f"{p}Core4": [12.0]})


class Loop137CorrectionTests(unittest.TestCase):
    """Engine loop 137: a filigree rare effect the XML leaves un-flagged, and a mantle requirement the XML omits."""

    def test_filigree_effect_to_rare_moves_only_the_matching_effect(self):
        fil = {"effects": [_eff(["UniversalSpellPower"], 6, "Stacking"), _eff(["UniversalSpellPower"], 4, "Stacking")], "rare_effects": []}
        d = SimpleNamespace(filigrees={"F": fil})
        st = LayerTests.run_one(None, d, {"id": "x", "op": "filigree_effect_to_rare", "filigree": "F", "type": "UniversalSpellPower", "old": 4})
        self.assertEqual(st["applied"], ["x"])
        self.assertEqual([e["amount"] for e in fil["effects"]], [[6.0]])
        self.assertEqual([(e["amount"], e["rare"]) for e in fil["rare_effects"]], [([4.0], True)])

    def test_filigree_effect_to_rare_is_skipped_when_upstream_has_rare_effects(self):
        fil = {"effects": [_eff(["UniversalSpellPower"], 4, "Stacking")], "rare_effects": [_eff(["UniversalSpellPower"], 4, "Stacking")]}
        d = SimpleNamespace(filigrees={"F": fil})
        st = LayerTests.run_one(None, d, {"id": "x", "op": "filigree_effect_to_rare", "filigree": "F", "type": "UniversalSpellPower", "old": 4})
        self.assertEqual(st["applied"], [])
        self.assertEqual(len(fil["effects"]), 1)

    def test_selection_effect_add_requirement(self):
        sel = {"name": "S", "effects": [_eff(["Hitpoints"], 25), _eff(["Hitpoints"], 5)]}
        d = SimpleNamespace(trees={"T": {"items": [{"name": "T: I", "selections": [sel], "effects": []}]}})
        entry = {"id": "x", "op": "selection_effect_add_requirement", "tree": "T", "item": "T: I", "selection": "S", "type": "Hitpoints",
                 "old": 25, "requirement": {"type": "Stance", "item": ["M"]}}
        st = LayerTests.run_one(None, d, entry)
        self.assertEqual(st["applied"], ["x"])
        self.assertEqual(sel["effects"][0]["reqs"]["all"], [{"type": "Stance", "item": ["M"], "value": None}])
        self.assertIsNone(sel["effects"][1]["reqs"])
        d2 = SimpleNamespace(trees=d.trees)                                          # a second pass never doubles the requirement
        self.assertEqual(LayerTests.run_one(None, d2, entry)["applied"], [])

    def test_real_angelic_wings_usp_is_6_plain_and_4_rare(self):
        from ddoengine import cache
        f = cache.load().filigrees["Angelic Wings: +6 Universal Spell Power"]
        self.assertEqual([e["amount"] for e in f["effects"]], [[6.0]])               # before: [[6.0], [4.0]]
        self.assertEqual([e["amount"] for e in f["rare_effects"]], [[4.0]])
        text = "[S]\n{Dinosaur Bone Ring}\n<Filigree> {Angelic Wings: +6 Universal Spell Power}"
        for rare, want in ((False, [6.0]), (True, [6.0, 4.0])):
            r = gear.resolve(gear.parse(text), 36, cache.load(), rare=rare)
            self.assertEqual([e["amount"][0] for e, s in r.effects if "Filigree" in s], want)

    def test_real_epic_blademark_docent_is_dr_15_epic(self):
        from ddoengine import cache
        d = cache.load()
        e = d.itembuffs["DR 15/Epic"][0]["effects"][0]
        self.assertEqual((e["amount"], e["items"]), ([15.0], ["Epic"]))              # before: [5.0], ["Evil"]
        r = gear.resolve(gear.parse("[S]\n{Epic Blademark's Docent}"), 36, d)
        dr = [(x["amount"][0], x["items"]) for x, s in r.effects if "DR" in x["types"]]
        self.assertIn((15.0, ["Epic"]), dr)
        self.assertNotIn((5.0, ["Evil"]), dr)

    def test_real_primal_resonance_mantle_effects_need_the_mantle(self):
        from ddoengine import cache
        sel = next(s for it in cache.load().trees["Fatesinger"]["items"] if it["name"] == "Fatesinger: Resonance of Fate"
                   for s in it["selections"] if s["name"] == "Primal Resonance")
        got = {e["types"][0]: e["reqs"] for e in sel["effects"] if e["types"][0] in ("Hitpoints", "SpellResistance", "HealingAmplification")}
        self.assertEqual(set(got), {"Hitpoints", "SpellResistance", "HealingAmplification"})
        for t, reqs in got.items():
            self.assertEqual([r["item"] for r in reqs["all"]], [["Mantle of Sound and Fury"]], t)    # before: no requirement


if __name__ == "__main__":
    unittest.main()
