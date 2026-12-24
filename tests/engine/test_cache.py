"""Tests de ddoengine.cache : analyse (données synthétiques) puis contenu du cache réel."""
import json
import os
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from ddoengine import cache

EFFECT_KEYS = {"types", "bonus", "atype", "amount", "items", "value", "stack_source", "percent", "as_item",
               "rank", "display", "weapon", "item_specific", "rare", "cap", "dice", "reqs", "raw"}


def el(xml: str):
    """Parse un fragment XML."""
    return ET.fromstring(xml)


_GUARDED_BUILD = None


def setUpModule():
    """Isolation from the agent tests: once a read-only tool of ddoagent has run in this process, ``ddoagent.tools._guard_cache_rebuild`` has replaced
    ``cache.build`` for good with a guard that refuses ``force=True`` and any rebuild of a stale cache (the public server must never write under data/).
    That is right for the server and wrong for the build tests below, which rebuild synthetic caches: they errored only in the full suite, after
    tests/agent/*. Put the real builder back for this module, and the guard back afterwards."""
    global _GUARDED_BUILD
    if getattr(cache.build, "_hearthgauge_guard", False):
        _GUARDED_BUILD = cache.build
        cache.build = cache.build.__wrapped__


def tearDownModule():
    global _GUARDED_BUILD
    if _GUARDED_BUILD is not None:
        cache.build = _GUARDED_BUILD
        _GUARDED_BUILD = None


class ParseEffectTests(unittest.TestCase):
    """Format Effect du contrat."""

    def test_repeated_types_and_all_fields(self):
        e = cache.parse_effect(el("""<Effect><DisplayName>X</DisplayName><Type>DR</Type><Type>DR</Type>
            <Bonus>Feat</Bonus><AType>Stacks</AType><Amount size="3">1 2.5 3.0</Amount><Item>All</Item><Item>Fire</Item>
            <Value>Adamantine</Value><StackSource>Fighter</StackSource><Percent/><ApplyAsItemEffect/><Rank>2</Rank>
            <Weapon2/><IsItemSpecific/><Rare/><Cap>100</Cap></Effect>"""))
        self.assertEqual(set(e), EFFECT_KEYS)
        self.assertEqual(e["types"], ["DR", "DR"])
        self.assertEqual(e["amount"], [1.0, 2.5, 3.0])
        self.assertEqual(e["items"], ["All", "Fire"])
        self.assertEqual((e["bonus"], e["atype"], e["value"], e["stack_source"]), ("Feat", "Stacks", "Adamantine", "Fighter"))
        self.assertTrue(e["percent"] and e["as_item"] and e["item_specific"] and e["rare"])
        self.assertEqual((e["rank"], e["weapon"], e["cap"], e["display"]), (2, 2, 100.0, "X"))

    def test_minimal_effect_defaults(self):
        e = cache.parse_effect(el("<Effect><Type>PRR</Type></Effect>"))
        self.assertEqual(e["bonus"], "")
        self.assertEqual(e["atype"], "")
        self.assertEqual(e["amount"], [])
        self.assertIsNone(e["reqs"])
        self.assertIsNone(e["dice"])
        self.assertFalse(e["percent"])

    def test_amount_size_with_space_and_trailing_blank(self):
        e = cache.parse_effect(el('<Effect><Type>X</Type><Amount size=" 2">0 0 1 2 3 4 </Amount></Effect>'))
        self.assertEqual(e["amount"], [0.0, 0.0, 1.0, 2.0, 3.0, 4.0])

    def test_dice_forms(self):
        crit = cache.parse_effect(el("""<Effect><Type>WeaponOtherDamageBonusCritical</Type><AType>CriticalDice</AType>
            <Dice><Number size="6">0 0 1 2 3 4</Number><Sides size="6">0 0 10 10 10 10</Sides><Damage>Acid</Damage></Dice></Effect>"""))
        self.assertEqual(crit["dice"]["n"], [0, 0, 1, 2, 3, 4])
        self.assertEqual(crit["dice"]["type"], "Acid")
        flat = cache.parse_effect(el('<Effect><Type>X</Type><Dice><Bonus size="1">1</Bonus><Damage>Acid</Damage>'
                                     '<ScalesWithMeleePower/></Dice></Effect>'))
        self.assertEqual((flat["dice"]["n"], flat["dice"]["s"], flat["dice"]["bonus"]), (0, 0, 1))
        self.assertTrue(flat["dice"]["scales_melee"])

    def test_a_condition_without_its_requirements_wrapper_is_kept(self):
        one = "<RequiresOneOf><Requirement><Type>Stance</Type><Item>Wolf</Item></Requirement></RequiresOneOf>"
        want = [[{"type": "Stance", "item": ["Wolf"], "value": None}]]
        for xml in (one, f"<Requirements>{one}</Requirements>"):
            e = cache.parse_effect(el(f"<Effect><Type>X</Type>{xml}</Effect>"))
            self.assertEqual((e["reqs"]["one_of"], e["raw"]), (want, {}))
        both = cache.parse_effect(el(f"<Effect><Type>X</Type><Requirements><Requirement><Type>Level</Type><Value>4</Value></Requirement></Requirements>{one}</Effect>"))
        self.assertEqual((len(both["reqs"]["all"]), both["reqs"]["one_of"]), (1, want))

    def test_unknown_tags_go_to_raw(self):
        e = cache.parse_effect(el("<Effect><Type>X</Type><UpdateAutomaticEffects/></Effect>"))
        self.assertEqual(e["raw"], {"UpdateAutomaticEffects": True})


class ParseReqsTests(unittest.TestCase):
    """Format Req du contrat."""

    def test_and_or_nor(self):
        r = cache.parse_reqs(el("""<Requirements>
            <Requirement><Type>Stance</Type><Item>Power Attack</Item></Requirement>
            <Requirement><Type>Level</Type><Value>12</Value></Requirement>
            <RequiresOneOf><Requirement><Type>Race</Type><Item>Elf</Item></Requirement>
                           <Requirement><Type>Race</Type><Item>Human</Item></Requirement></RequiresOneOf>
            <RequiresNoneOf><Requirement><Type>Feat</Type><Item>X</Item></Requirement></RequiresNoneOf></Requirements>"""))
        self.assertEqual(r["all"][0], {"type": "Stance", "item": ["Power Attack"], "value": None})
        self.assertEqual(r["all"][1]["value"], 12.0)
        self.assertEqual(len(r["one_of"]), 1)
        self.assertEqual([x["item"] for x in r["one_of"][0]], [["Elf"], ["Human"]])
        self.assertEqual(r["none_of"][0][0]["item"], ["X"])

    def test_empty_is_none_and_helper_gives_empty_req(self):
        self.assertIsNone(cache.parse_reqs(None))
        self.assertIsNone(cache.parse_reqs(el("<Requirements/>")))
        self.assertEqual(cache.reqs_or_empty(None), {"all": [], "one_of": [], "none_of": []})


class SmallParsersTests(unittest.TestCase):
    """Briques de l'analyse sur des fragments."""

    def test_plain(self):
        d = cache.plain(el("<A><B size='2'>1 2</B><C>x</C><C>y</C><D/></A>"))
        self.assertEqual(d, {"B": [1, 2], "C": ["x", "y"], "D": True})

    def test_bonus_type_table_lookup(self):
        t = cache.BonusTypeTable({"Competence": "highest", "Competence ": "highest", "Stacking": "always"})
        self.assertEqual(t.get("competence"), "highest")
        self.assertEqual(t.get("Unknown thing"), "always")
        self.assertEqual(t["Nope"], "always")
        self.assertEqual(len(t), 3)

    def test_parse_bonustypes(self):
        r = el("<BonusTypes><Bonus><Name>A</Name><Stacking>Highest Only</Stacking></Bonus>"
               "<Bonus><Name>B</Name><Stacking>Always</Stacking></Bonus></BonusTypes>")
        self.assertEqual(cache.parse_bonustypes(r), {"A": "highest", "B": "always"})

    def test_attackrates_drops_zero_and_keeps_bab_index(self):
        r = el('<AttackRates><Rate><Style>S</Style><AttacksPerMinute size="6">0 0 0 0 7 9</AttacksPerMinute></Rate></AttackRates>')
        self.assertEqual(cache.parse_attackrates(r), {"S": {4: 7, 5: 9}})

    def test_tree_kind(self):
        no_req = {"all": [], "one_of": [], "none_of": []}
        self.assertEqual(cache.tree_kind(el("<T><IsEpicDestiny/></T>"), no_req), "destiny")
        self.assertEqual(cache.tree_kind(el("<T><IsReaperTree/></T>"), no_req), "reaper")
        self.assertEqual(cache.tree_kind(el("<T><IsUniversalTree/></T>"), no_req), "universal")
        self.assertEqual(cache.tree_kind(el("<T><IsRacialTree/></T>"), no_req), "racial")
        race_req = {"all": [{"type": "Race", "item": ["Elf"], "value": None}], "one_of": [], "none_of": []}
        self.assertEqual(cache.tree_kind(el("<T/>"), race_req), "racial")
        self.assertEqual(cache.tree_kind(el("<T/>"), no_req), "class")

    def test_tree_item_costs_ranks_and_selection_inheritance(self):
        item = cache.parse_tree_item(el("""<EnhancementTreeItem><InternalName>Z1</InternalName><Name>T: Z</Name>
            <XPosition>1</XPosition><YPosition>2</YPosition><CostPerRank size="1">2</CostPerRank><Ranks>3</Ranks>
            <MinSpent>5</MinSpent><Tier5/><Selector><EnhancementSelection><Name>S1</Name></EnhancementSelection>
            <EnhancementSelection><Name>S2</Name><CostPerRank size="1">1</CostPerRank></EnhancementSelection></Selector>
            </EnhancementTreeItem>"""), "T", [])
        self.assertEqual((item["ranks"], item["costs"], item["min_spent"], item["tier"], item["tier5"]), (3, [2], 5, 2, True))
        self.assertEqual([s["costs"] for s in item["selections"]], [[2], [1]])

    def test_merge_stances_unions_incompatibilities(self):
        log = []
        cache.parse_stance(el("<Stance><Name>S</Name><IncompatibleStance>A</IncompatibleStance></Stance>"), log, "Feat: 1")
        cache.parse_stance(el("<Stance><Name>S</Name><Group>Imbue</Group><IncompatibleStance>B</IncompatibleStance></Stance>"), log, "Feat: 2")
        merged = cache.merge_stances(log)["S"]
        self.assertEqual(merged["incompatible"], ["A", "B"])
        self.assertEqual(merged["sources"], ["Feat: 1", "Feat: 2"])
        self.assertEqual(merged["group"], "Imbue")

    def test_parse_item_synthetic(self):
        templates = {"PhysicalSheltering": [{"name": "PhysicalSheltering", "ignore": "Enhancement", "effects": []}]}
        groups = {"Longsword": ["Martial", "One Handed"]}
        item = cache.parse_item(el("""<Item><Name> Test Blade </Name><MinLevel>12</MinLevel>
            <EquipmentSlot><Weapon1/><Weapon2/></EquipmentSlot><Weapon>Longsword</Weapon>
            <BaseDice><Number>1</Number><Sides>8</Sides><Bonus>2</Bonus></BaseDice><WeaponDamage>5.4</WeaponDamage>
            <CriticalThreatRange>2</CriticalThreatRange><CriticalMultiplier>3</CriticalMultiplier><DRBypass>Magic</DRBypass>
            <Buff><Type>PhysicalSheltering</Type><Value1>18</Value1><Value2>2</Value2><BonusType>Insightful</BonusType>
                  <Item>X</Item><Item2>Y</Item2></Buff>
            <ItemAugment><Type>Red</Type></ItemAugment><ItemAugment><Type>Blue</Type><SelectedAugment>Foo</SelectedAugment></ItemAugment>
            <SetBonus>Some Set</SetBonus><Effect><Type>PRR</Type><Bonus>Quality</Bonus><AType>Simple</AType><Amount size="1">3</Amount></Effect>
            </Item>"""), "test_blade_file", templates, groups)
        self.assertEqual(item["name"], "Test Blade")
        self.assertEqual(item["file"], "test_blade_file")
        self.assertEqual(item["slots"], ["Weapon1", "Weapon2"])
        self.assertEqual(item["weapon"]["damage_dice"], {"n": 1, "s": 8, "bonus": 2})
        self.assertEqual((item["weapon"]["crit_range"], item["weapon"]["crit_mult"], item["weapon"]["w"]), (2, 3, 5.4))
        self.assertEqual(item["weapon"]["groups"], ["Martial", "One Handed"])
        self.assertEqual(item["buffs"][0], {"name": "PhysicalSheltering", "value1": 18.0, "value2": 2.0,
                                            "bonus_type": "Insightful", "item": "X", "item2": "Y", "ignore": "Enhancement"})
        self.assertEqual(item["augment_slots"], [{"type": "Red"}, {"type": "Blue", "selected": "Foo"}])
        self.assertEqual(item["set_bonuses"], ["Some Set"])
        self.assertEqual(item["effects"][0]["types"], ["PRR"])
        self.assertNotIn("armor", item)

    def test_parse_set_and_filigree(self):
        s = cache.parse_set_bonus(el("""<SetBonus><Type>S</Type><Buff><EquippedCount>2</EquippedCount>
            <Effect><Type>PRR</Type><Amount size="1">5</Amount></Effect></Buff><Buff><EquippedCount>3</EquippedCount></Buff></SetBonus>"""))
        self.assertEqual([t["count"] for t in s["tiers"]], [2, 3])
        self.assertEqual(s["tiers"][1]["effects"], [])
        f = cache.parse_filigree(el("""<Filigree><Name>S: +1</Name><Effect><Type>A</Type></Effect>
            <Effect><Type>B</Type><Rare/></Effect><SetBonus>S</SetBonus></Filigree>"""))
        self.assertEqual((f["set"], len(f["effects"]), len(f["rare_effects"])), ("S", 1, 1))


class SyntheticBuildTests(unittest.TestCase):
    """build() sur un mini dossier DataFiles : fichiers JSON, empreinte, péremption."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "DataFiles"
        self.dest = Path(self.tmp.name) / "cache"
        (self.src / "Items").mkdir(parents=True)
        (self.src / "BonusTypes.xml").write_text(
            '<BonusTypes><Bonus><Name>Feat</Name><Stacking>Highest Only</Stacking></Bonus></BonusTypes>', encoding="utf-8")
        (self.src / "AttackRates.xml").write_text(
            '<AttackRates><Rate><Style>Wolf</Style><AttacksPerMinute size="3">0 0 9</AttacksPerMinute></Rate></AttackRates>',
            encoding="utf-8")
        (self.src / "Feats.xml").write_text(
            '<Feats><Feat><Name>Toughness </Name><Effect><Type>Hitpoints</Type><Bonus>Feat</Bonus></Effect></Feat></Feats>',
            encoding="utf-8")
        (self.src / "Items" / "a_file.item").write_text(
            '<Items><Item><Name>Real Name</Name><MinLevel>3</MinLevel></Item></Items>', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_writes_one_json_per_attribute_and_meta(self):
        cache.build(src=self.src, dest=self.dest)
        for attr in cache.ATTRIBUTES:
            self.assertTrue((self.dest / f"{attr}.json").exists(), attr)
        meta = json.loads((self.dest / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["version"], cache.CACHE_VERSION)
        self.assertEqual(meta["counts"]["items"], 1)
        self.assertEqual(meta["fingerprint"]["Items"]["files"], 1)
        self.assertIn(".", meta["fingerprint"])

    def test_names_come_from_name_tag_stripped(self):
        cache.build(src=self.src, dest=self.dest)
        data = cache._load_from_disk(self.dest)
        self.assertIn("Real Name", data.items)
        self.assertEqual(data.items["Real Name"]["file"], "a_file")
        self.assertIn("Toughness", data.feats)
        self.assertEqual(data.attackrates, {"Wolf": {2: 9}})

    def test_freshness_and_staleness(self):
        cache.build(src=self.src, dest=self.dest)
        self.assertTrue(cache.cache_is_fresh(self.src, self.dest))
        mtime = (self.dest / "meta.json").stat().st_mtime
        cache.build(src=self.src, dest=self.dest)
        self.assertEqual((self.dest / "meta.json").stat().st_mtime, mtime, "pas de reconstruction si à jour")
        (self.src / "Items" / "b_file.item").write_text('<Items><Item><Name>Other</Name></Item></Items>', encoding="utf-8")
        self.assertFalse(cache.cache_is_fresh(self.src, self.dest))
        cache.build(src=self.src, dest=self.dest)
        self.assertEqual(cache._load_from_disk(self.dest).meta["counts"]["items"], 2)

    def test_missing_cache_file_is_stale(self):
        cache.build(src=self.src, dest=self.dest)
        (self.dest / "feats.json").unlink()
        self.assertFalse(cache.cache_is_fresh(self.src, self.dest))

    def test_unreadable_item_is_reported_not_fatal(self):
        (self.src / "Items" / "bad.item").write_text("<Items><Item>", encoding="utf-8")
        cache.build(src=self.src, dest=self.dest)
        data = cache._load_from_disk(self.dest)
        self.assertEqual(len(data.raw["parse_errors"]), 1)
        self.assertIn("Real Name", data.items)

    def test_progress_only_on_stderr_when_verbose(self):
        import contextlib
        import io
        quiet, loud = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(quiet):
            cache.build(src=self.src, dest=self.dest)
        self.assertEqual(quiet.getvalue(), "")
        with contextlib.redirect_stderr(loud):
            cache.build(force=True, verbose=True, src=self.src, dest=self.dest)
        self.assertIn("objets", loud.getvalue())

    def test_missing_source_dir_raises(self):
        with self.assertRaises(FileNotFoundError):
            cache.build(src=self.src / "nope", dest=self.dest)


class RealCacheTests(unittest.TestCase):
    """Contenu du cache construit sur les vrais XML (le construit au besoin)."""

    @classmethod
    def setUpClass(cls):
        cls.d = cache.load()

    # --- comptes minimaux
    def test_minimum_counts(self):
        d = self.d
        self.assertGreaterEqual(len(d.items), 8800)
        self.assertGreaterEqual(len(d.trees), 110)
        self.assertGreaterEqual(len(d.bonustypes), 74)
        self.assertGreaterEqual(len(d.feats), 370)
        self.assertGreaterEqual(len(d.classes), 28)
        self.assertGreaterEqual(len(d.races), 30)
        self.assertGreaterEqual(len(d.itembuffs), 1790)
        self.assertGreaterEqual(len(d.augments), 2200)
        self.assertGreaterEqual(len(d.sets), 260)
        self.assertGreaterEqual(len(d.filigrees), 445)
        self.assertGreaterEqual(len(d.spells), 700)
        self.assertGreaterEqual(len(d.stances), 280)
        self.assertEqual(len(d.attackrates), 7)
        self.assertGreaterEqual(len(d.weapon_groups), 24)
        self.assertGreaterEqual(len(d.self_party_buffs), 138)
        self.assertGreaterEqual(len(d.guild_buffs), 37)

    def test_no_parse_errors_and_no_duplicate_items(self):
        self.assertEqual(self.d.raw["parse_errors"], [])
        self.assertEqual(self.d.raw["missing_sources"], [])
        self.assertEqual(self.d.raw["duplicate_items"], [])

    def test_bonus_types(self):
        values = list(self.d.bonustypes.values())
        self.assertEqual(values.count("highest"), 63)
        self.assertEqual(values.count("always"), 11)
        self.assertEqual(self.d.bonustypes["Enhancement"], "highest")
        self.assertEqual(self.d.bonustypes["Stacking"], "always")
        self.assertEqual(self.d.bonus_rule("Not A Real Bonus"), "always")
        self.assertEqual(self.d.bonus_rule("competence"), "highest")

    # --- feats
    def test_power_attack(self):
        feat = self.d.feats["Power Attack"]
        staged = [e for e in feat["effects"]
                  if any(r["type"] == "Stance" and r["item"] == ["Power Attack"] for r in e["reqs"]["all"])]
        self.assertGreaterEqual(len(staged), 2)          # le XML en compte 3 (attaque -5, +5 une main, +10 deux mains)
        self.assertEqual(len(staged), len(feat["effects"]))
        self.assertEqual([s["name"] for s in feat["stances"]], ["Power Attack"])
        self.assertIn("Combat Expertise", feat["stances"][0]["incompatible"])
        self.assertEqual(feat["requirements"]["all"][0]["type"], "Ability")
        self.assertIn("Power Attack", self.d.stances)

    def test_attack_pseudo_feat_holds_base_rules(self):
        by_display = {e["display"]: e for e in self.d.feats["Attack"]["effects"]}
        self.assertEqual(by_display["Base AC"]["amount"], [10.0])
        self.assertEqual(by_display["Base Dodge Cap"]["amount"], [25.0])
        self.assertEqual(by_display["Base Dodge Cap"]["types"], ["DodgeCapBonus"])
        self.assertEqual(by_display["Equipped Tower Shield PRR/MRR Bonus"]["amount"], [15.0])
        self.assertEqual(by_display["Equipped Tower Shield PRR/MRR Bonus"]["types"], ["PRR", "MRR"])

    def test_repeated_type_kept(self):
        eff = [e for e in self.d.feats["Adamantine Body"]["effects"] if e["types"] == ["DR"] * 4]
        self.assertEqual(len(eff), 1)
        self.assertEqual(eff[0]["atype"], "Stacks")

    def test_every_effect_has_contract_keys(self):
        for feat in list(self.d.feats.values())[:200]:
            for e in feat["effects"]:
                self.assertEqual(set(e), EFFECT_KEYS, feat["name"])
        for tree in self.d.trees.values():
            for item in tree["items"]:
                for e in item["effects"]:
                    self.assertEqual(set(e), EFFECT_KEYS, item["name"])

    def test_shared_effects_across_feats_are_flagged(self):
        shared = self.d.raw["shared_feat_effects"]
        self.assertGreater(len(shared), 50)
        self.assertTrue(all(len(s["feats"]) >= 2 for s in shared))

    def test_class_and_race_feats_are_in_feats(self):
        self.assertIn("Heavy Armor Champion", self.d.feats)          # imbriqué dans Fighter.class.xml
        self.assertEqual(self.d.feats["Heavy Armor Champion"]["owner"], {"kind": "class", "name": "Fighter"})
        self.assertIn("Past Life: Dwarf", self.d.feats)               # imbriqué dans Dwarf.race.xml

    # --- items
    def test_known_item_with_buffs_resolved_by_name(self):
        item = self.d.items["Legendary Lamordian Top Hat"]
        self.assertEqual(item["slots"], ["Helmet"])
        self.assertEqual(item["min_level"], 34)
        ab, prr = item["buffs"]
        self.assertEqual((ab["name"], ab["value1"], ab["bonus_type"], ab["item"]), ("AbilityBonus", 7.0, "Insightful", "Wisdom"))
        self.assertEqual((prr["name"], prr["value1"], prr["bonus_type"]), ("PhysicalSheltering", 18.0, "Insightful"))
        template = self.d.itembuffs["PhysicalSheltering"]
        self.assertGreaterEqual(len(template), 2)                      # nom dupliqué : liste de variantes
        self.assertEqual(template[0]["effects"][0]["types"], ["PRR"])
        self.assertEqual(template[0]["effects"][0]["bonus"], "Not Set")
        self.assertEqual(template[0]["ignore"], "Enhancement")
        self.assertEqual(prr["ignore"], "Enhancement")
        self.assertIn("Green", [s["type"] for s in item["augment_slots"]])

    def test_every_item_buff_resolves_in_itembuffs(self):
        missing = {b["name"] for it in self.d.items.values() for b in it["buffs"] if b["name"] not in self.d.itembuffs}
        self.assertEqual(missing, set())

    def test_item_key_is_name_tag_not_filename(self):
        moved = {k: v["file"] for k, v in self.d.items.items() if k != v["file"]}
        # 77 at DDO Builder 61ae590 (was 79 at 27b87a1): the two "Dhampir Dark Bargainer's ..." items now carry their filename as name tag.
        self.assertGreaterEqual(len(moved), 77)
        self.assertEqual(moved["Cannith Crafted Boots"], "Boots_CannithCrafted")

    def test_weapon_and_shield_blocks(self):
        w = self.d.items["Legendary Fried Sword Fish"]["weapon"]
        self.assertEqual((w["type"], w["damage_dice"], w["w"], w["crit_range"], w["crit_mult"]),
                         ("Longsword", {"n": 1, "s": 8, "bonus": 2}, 5.4, 2, 2))
        self.assertIn("One Handed", w["groups"])
        shield = self.d.items["Legendary Aegis of Aosu'riel"]
        self.assertEqual(shield["weapon"]["type"], "Tower Shield")
        self.assertEqual(shield["armor"]["shield_bonus"], 30)

    def test_armor_block(self):
        armor = self.d.items["Legendary Armor of Sunset"]["armor"]
        self.assertEqual((armor["type"], armor["armor_bonus"], armor["max_dex"]), ("Heavy", 42, 6))

    def test_item_sets_reference_existing_sets(self):
        used = {s for it in self.d.items.values() for s in it["set_bonuses"]}
        self.assertGreater(len(used), 150)
        self.assertEqual({s for s in used if s not in self.d.sets}, set())

    def test_inline_item_augments(self):
        slots = self.d.items["+3 Combustion Scorched Bastard Sword"]["augment_slots"]
        self.assertEqual(slots[0]["type"], "Tier 1")
        self.assertEqual(slots[0]["augments"][0]["effects"][0]["types"], ["SpellPenetrationBonus"])

    # --- sets, filigrees, augments
    def test_set_tiers(self):
        s = self.d.sets["Inevitable Balance"]
        self.assertEqual(len(s["tiers"]), 1)
        tier = s["tiers"][0]
        self.assertEqual(tier["count"], 2)
        self.assertEqual(tier["effects"][0]["types"], ["MeleePower", "Doublestrike"])
        self.assertEqual((tier["effects"][0]["bonus"], tier["effects"][0]["amount"]), ("Stacking", [5.0]))
        self.assertGreaterEqual(len(self.d.sets["Legendary Inevitable Balance"].get("variants", [])), 1)

    def test_filigree_set_and_rare(self):
        prowess = self.d.sets["Prowess"]
        self.assertEqual([t["count"] for t in prowess["tiers"]], [2, 3, 4, 5])
        fil = self.d.filigrees["Prowess: +1 Strength"]
        self.assertEqual(fil["set"], "Prowess")
        self.assertEqual(fil["effects"][0]["items"], ["Strength"])
        self.assertEqual(fil["rare_effects"][0]["types"], ["PRR"])
        self.assertEqual(fil["rare_effects"][0]["amount"], [2.0])

    def test_augment_levels(self):
        a = self.d.augments["Ruby of Acid Damage"]
        self.assertTrue(a["choose_level"])
        self.assertEqual(a["levels"][:3], [1, 4, 8])
        self.assertEqual(len(a["levels"]), len(a["level_values"]))
        self.assertEqual(a["effects"][0]["dice"]["type"], "Acid")
        self.assertIn("Red", a["type"])
        self.assertGreaterEqual(len(self.d.augments["Deathblock"].get("variants", [])), 1)

    # --- arbres
    def test_kensei_costs_and_ranks(self):
        tree = self.d.trees["Kensei"]
        self.assertEqual(tree["kind"], "class")
        items = {i["internal"]: i for i in tree["items"]}
        eab = items["KenseiExtraActionBoost"]
        self.assertEqual((eab["name"], eab["ranks"], eab["costs"], eab["tier"]), ("Kensei: Extra Action Boost", 3, [2], 1))
        self.assertEqual(eab["effects"][0]["atype"], "Stacks")
        self.assertEqual(eab["effects"][0]["amount"], [1.0, 2.0, 3.0])
        core = [items[f"KenseiCore{n}"] for n in range(1, 7)]
        self.assertEqual([c["min_spent"] for c in core], [0, 5, 10, 20, 30, 40])
        self.assertTrue(all(c["tier"] == 0 for c in core))
        self.assertGreaterEqual(len(core[0]["selections"]), 5)
        self.assertEqual(core[0]["selections"][0]["effects"][0]["types"], ["AddGroupWeapon"])
        self.assertTrue(items["KenseiKeenEdge"]["tier5"])

    def test_tree_kinds(self):
        kinds = {}
        for t in self.d.trees.values():
            kinds[t["kind"]] = kinds.get(t["kind"], 0) + 1
        self.assertEqual(kinds, {"class": 62, "racial": 30, "destiny": 13, "universal": 6, "reaper": 3})
        self.assertEqual(self.d.trees["Dread Adversary"]["kind"], "reaper")
        self.assertEqual(self.d.trees["Shadowdancer"]["kind"], "destiny")
        self.assertEqual(self.d.trees["Falconry"]["kind"], "universal")
        self.assertEqual(self.d.trees["Aasimar"]["kind"], "racial")

    def test_arcane_trickster_duplicate_file_ignored(self):
        tree = self.d.trees["Arcane Trickster"]
        self.assertEqual(tree["file"], "Rogue_ArcaneTrickster.tree.xml")
        n_effects = sum(len(i["effects"]) + sum(len(s["effects"]) for s in i["selections"]) for i in tree["items"])
        self.assertGreater(n_effects, 40)       # le doublon obsolète n'en a qu'un

    # --- classes, races
    def test_classes(self):
        fighter = self.d.classes["Fighter"]
        self.assertEqual((fighter["hit_die"], fighter["bab"][20], fighter["saves"]),
                         (10, 20.0, {"fort": "type2", "ref": "type1", "will": "type1"}))
        self.assertIn({"level": 1, "feat": "Heavy Armor Proficiency"}, fighter["auto_feats"])
        self.assertEqual(self.d.classes["Wizard"]["hit_die"], 6)
        self.assertEqual(self.d.classes["Wizard"]["bab"][2], 1.0)
        epic = self.d.classes["Epic"]
        self.assertTrue(epic["not_heroic"])
        self.assertEqual(epic["bab"][20], 10.0)
        self.assertEqual(epic["saves"]["fort"], "none")
        self.assertIn({"level": 2, "feat": "Epic Saves"}, epic["auto_feats"])
        self.assertIn("Legendary", self.d.classes)
        self.assertEqual(self.d.classes["Dark Hunter"]["base_class"], "Ranger")

    def test_races(self):
        dwarf = self.d.races["Dwarf"]
        self.assertEqual((dwarf["abilities"]["con"], dwarf["abilities"]["cha"], dwarf["abilities"]["str"]), (2, -2, 0))
        names = [a["feat"] for a in dwarf["auto_feats"]]
        self.assertIn("Dwarven Stability", names)
        for name in names:
            self.assertIn(name, self.d.feats)
        self.assertEqual(dwarf["build_points"], [28, 32, 34, 36])

    # --- divers
    def test_attack_rates(self):
        twf = self.d.attackrates["Two Weapon Fighting"]
        self.assertEqual(twf[25], 100)
        self.assertEqual(twf[20], 98)
        self.assertEqual(self.d.attack_rates_for("single weapon fighting")[25], 140)   # nom XML : « Single WeaponFighting »
        self.assertEqual(self.d.attackrates["Unarmed"], {25: 113})

    def test_weapon_groups(self):
        self.assertIn("Longsword", self.d.weapon_groups["Martial"])
        self.assertIn("Dagger", self.d.weapon_groups["Simple"])

    def test_stances(self):
        twf = self.d.stances["Two Weapon Fighting"]
        self.assertTrue(twf["auto"])
        self.assertEqual(twf["auto_reqs"]["all"][0]["type"], "GroupMember")
        self.assertIn("Reaper", self.d.stances)
        self.assertGreaterEqual(len(self.d.raw["implicit_stances"]), 100)
        self.assertIn("Longbow", self.d.raw["implicit_stances"])
        self.assertNotIn("Power Attack", self.d.raw["implicit_stances"])

    def test_spells(self):
        fireball = self.d.spells["Fireball"]
        self.assertEqual(fireball["level_by_class"]["Wizard"], 3)
        self.assertEqual(fireball["school"], "Evocation")
        self.assertEqual(fireball["element"], "Fire")
        self.assertEqual((fireball["dice"][0]["n"], fireball["dice"][0]["s"], fireball["dice"][0]["bonus"]), (1, 6, 3))
        self.assertEqual(fireball["dc"]["versus"], "Reflex")
        self.assertEqual(fireball["cost_by_class"]["Wizard"], 15)
        mm = self.d.spells["Magic Missile"]
        self.assertEqual(mm["dice"][0]["per_caster_levels"], 2)

    def test_buffs(self):
        bless = self.d.self_party_buffs["Bless"]
        self.assertEqual(bless["effects"][0]["bonus"], "Morale")
        self.assertEqual(self.d.guild_buffs["Sign of the Silver Flame I"]["level"], 10)

    def test_unknown_bonus_types_listed(self):
        self.assertIn("Dodge", self.d.raw["unknown_bonus_types"])


class NumAndLockTests(unittest.TestCase):
    """Loop 122: _num rejects non-finite and underscore tokens; _BuildLock unlinks only its own lock."""

    def test_num_rejects_unreadable_tokens(self):
        for tok in ("nan", "inf", "-inf", "1e999", "1_0", "infinity"):
            self.assertIsNone(cache._num(tok), tok)
        self.assertEqual(cache._num("10"), 10)
        self.assertEqual(cache._num(" 1.5 "), 1.5)
        self.assertEqual(cache._nums("1 nan 2 1_0 3"), [1, 2, 3])

    def test_lock_exit_keeps_a_lock_taken_over(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)
            first = cache._BuildLock(dest)
            first.__enter__()
            old = time.time() - cache.LOCK_STALE_S - 10
            os.utime(first.path, (old, old))
            second = cache._BuildLock(dest)
            second.__enter__()                       # stale takeover
            first.__exit__(None, None, None)         # must not delete the second lock
            self.assertTrue(second.path.exists())
            second.__exit__(None, None, None)
            self.assertFalse(second.path.exists())
            self.assertEqual([p.name for p in dest.iterdir()], [])


class LoadBehaviourTests(unittest.TestCase):
    """load() : mémoïsation, temps, JSON bien formé."""

    def test_load_is_memoized(self):
        self.assertIs(cache.load(), cache.load())

    def test_reload_from_disk_under_five_seconds(self):
        cache.build()
        cache.reset_memo()
        t0 = time.time()
        data = cache.load()
        elapsed = time.time() - t0
        self.assertLess(elapsed, 5.0)
        self.assertGreaterEqual(len(data.items), 8800)

    def test_cache_files_exist_and_are_json(self):
        for attr in cache.ATTRIBUTES:
            path = cache.CACHE_DIR / f"{attr}.json"
            self.assertTrue(path.exists(), attr)
        meta = json.loads((cache.CACHE_DIR / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["version"], cache.CACHE_VERSION)
        self.assertEqual(set(meta["fingerprint"]), set(cache.fingerprint()))

    def test_fingerprint_is_stable(self):
        self.assertEqual(cache.fingerprint(), cache.fingerprint())
        self.assertGreaterEqual(cache.fingerprint()["Items"]["files"], 8800)


class WeaponAbilityTagTests(unittest.TestCase):
    """Video round 2026-11-20 (I11): repeated AttackModifier / DamageModifier tags are all kept."""

    def test_repeated_tags_become_a_list_single_stays_a_string(self):
        multi = cache._item_weapon(el("""<Item><Weapon>Quarterstaff</Weapon><AttackModifier>Strength</AttackModifier>
            <AttackModifier>Intelligence</AttackModifier><DamageModifier>Strength</DamageModifier></Item>"""), {})
        self.assertEqual(multi["attack_ability"], ["Strength", "Intelligence"])
        self.assertEqual(multi["damage_ability"], "Strength")

    def test_real_cache_staves(self):
        items = cache.load().items
        self.assertEqual(items["Stave of the Seer"]["weapon"]["attack_ability"], ["Intelligence", "Wisdom"])
        self.assertEqual(items["Epic Staff of Inner Sight"]["weapon"]["damage_ability"], ["Strength", "Charisma"])


class DocentBodyValueTests(unittest.TestCase):
    """Video round 2026-11-20 (I08): MithralBody / AdamantineBody are armor VALUES, kept as numbers [E] Build.cpp:5807-5870."""

    def test_tag_values_are_numbers(self):
        item = cache.parse_item(el("<Item><Name>X</Name><MithralBody>15</MithralBody><AdamantineBody>26</AdamantineBody></Item>"), "X", {}, {})
        self.assertEqual((item["mithral_body"], item["adamantine_body"]), (15, 26))
        self.assertNotIsInstance(item["mithral_body"], bool)

    def test_no_tag_no_key_and_empty_tag_stays_truthy(self):
        plain = cache.parse_item(el("<Item><Name>X</Name></Item>"), "X", {}, {})
        self.assertNotIn("mithral_body", plain)
        self.assertNotIn("adamantine_body", plain)
        empty = cache.parse_item(el("<Item><Name>X</Name><MithralBody/></Item>"), "X", {}, {})
        self.assertIs(empty["mithral_body"], True)

    def test_real_cache_docents(self):
        items = cache.load().items
        core = items["Legendary Plasma Core"]
        self.assertEqual((core["mithral_body"], core["adamantine_body"]), (15, 26))
        self.assertNotIn("mithral_body", items["Stave of the Seer"])
        pairs = {(i["mithral_body"], i["adamantine_body"]) for i in items.values() if i.get("mithral_body")}
        for pair in ((15, 26), (8, 15), (5, 12)):
            self.assertIn(pair, pairs)


class CorrectionsHookTests(unittest.TestCase):
    """Review fix: cache.load() applies the corrections layer itself (no dependence on a prior gear call)."""

    def test_load_applies_the_corrections_before_any_gear_call(self):
        from ddoengine import corrections
        d = cache.load()
        self.assertIs(cache.load(), d)
        self.assertIsNotNone(getattr(d, corrections.APPLIED_ATTR, None))
        self.assertEqual(d.augments["Dolorous Quality Damage (Legendary)"]["effects"][0]["amount"], [3.0])

    def test_hook_never_raises_on_stand_ins(self):
        from types import SimpleNamespace
        class Slotted:
            __slots__ = ()
        for obj in (SimpleNamespace(), Slotted(), None):
            cache._apply_local_corrections(obj)

    def test_import_has_no_cycle(self):
        import subprocess, sys
        for mod in ("ddoengine.cache", "ddoengine.corrections"):
            r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(cache.ROOT)!r}); import {mod}"], cwd=str(cache.ROOT), capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class LoadedSnapshotTests(unittest.TestCase):
    """The derived pickle of the corrected Data (``loaded-<key>.pkl``): equal to the JSON path, keyed, atomic, never fatal."""

    @staticmethod
    def _same(a, b, path=""):
        """Deep equality including container and leaf types; returns the first difference or None."""
        if type(a) is not type(b):
            return f"type at {path}: {type(a).__name__} vs {type(b).__name__}"
        if isinstance(a, dict):
            if list(a) != list(b):
                return f"keys at {path}"
            for k in a:
                r = LoadedSnapshotTests._same(a[k], b[k], f"{path}/{k}")
                if r:
                    return r
            return None
        if isinstance(a, (list, tuple)):
            if len(a) != len(b):
                return f"len at {path}"
            for i, (x, y) in enumerate(zip(a, b)):
                r = LoadedSnapshotTests._same(x, y, f"{path}[{i}]")
                if r:
                    return r
            return None
        return None if a == b else f"value at {path}"

    def setUp(self):
        import shutil
        self._tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self._tmp.name)
        for f in cache._cache_files(cache.CACHE_DIR):
            shutil.copy(f, self.dest / f.name)
        self._old = (cache.CACHE_DIR, cache._DATA)
        cache.CACHE_DIR = self.dest
        cache._DATA = None

    def tearDown(self):
        cache.CACHE_DIR, cache._DATA = self._old
        self._tmp.cleanup()

    def _snaps(self):
        return sorted((self.dest / cache.SNAPSHOT_DIR).glob(cache.SNAPSHOT_PREFIX + "*"))

    def test_second_load_comes_from_the_snapshot_and_equals_the_json_path(self):
        first = cache.load()
        self.assertEqual([p.suffix for p in self._snaps()], [".pkl"])
        cache._DATA = None
        second = cache.load()
        self.assertIsNot(first, second)
        self.assertIsNone(self._same(first.__dict__, second.__dict__))
        self.assertIs(type(second.bonustypes), cache.BonusTypeTable)
        self.assertEqual(second.bonus_rule("no such type"), "always")
        fresh = cache._load_from_disk(self.dest)
        cache._apply_local_corrections(fresh)
        self.assertIsNone(self._same(fresh.__dict__, second.__dict__))

    def test_key_changes_with_cache_bytes_and_corrections_file(self):
        k1 = cache._snapshot_key(self.dest)
        self.assertEqual(k1, cache._snapshot_key(self.dest))
        with open(self.dest / "weapon_groups.json", "ab") as fh:
            fh.write(b" ")
        self.assertNotEqual(k1, cache._snapshot_key(self.dest))

    def test_corrupt_snapshot_falls_back_to_json_and_is_replaced(self):
        cache.load()
        snap = self._snaps()[0]
        snap.write_bytes(b"not a pickle")
        cache._DATA = None
        d = cache.load()
        self.assertIsNotNone(getattr(d, "_local_corrections", None))
        self.assertGreater(snap.stat().st_size, 1000)
        self.assertEqual(list(self.dest.rglob("*.tmp")), [])
        self.assertEqual(list(self.dest.glob(cache.SNAPSHOT_PREFIX + "*")), [])   # the digest hashes the top level only

    def test_source_files_match_what_the_sources_helper_hashes(self):
        from ddoengine import _sources
        expected = set()
        for name in ("cache", "corrections"):
            path = _sources.module_path(name)
            top = path if path.parent == _sources.PKG else _sources.PKG / path.relative_to(_sources.PKG).parts[0]
            expected |= {path} if top == path else set(top.rglob("*.py"))
        self.assertEqual(set(cache._snapshot_source_files()), {p.resolve() for p in expected})

    def test_writer_prunes_old_tmp_files_but_not_fresh_ones(self):
        cache.load()
        snapdir = self.dest / cache.SNAPSHOT_DIR
        old, new = snapdir / "loaded-dead.1.tmp", snapdir / "loaded-live.2.tmp"
        old.write_bytes(b"x")
        new.write_bytes(b"x")
        t = time.time() - cache.SNAPSHOT_KEEP_S - 60
        os.utime(old, (t, t))
        cache._write_snapshot(cache._DATA, self.dest, cache._snapshot_key(self.dest))
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_missing_cache_file_gives_no_key(self):
        (self.dest / "raw.json").unlink()
        self.assertIsNone(cache._snapshot_key(self.dest))


if __name__ == "__main__":
    unittest.main()
