"""Tests synthétiques de ddoengine.effects (agrégateur d'effets, règles du Builder)."""
import unittest
from types import SimpleNamespace

from ddoengine import effects as fx
from ddoengine.effects import Context, Pool, amount, reqs_met, requirement_met


def eff(types="Hitpoints", bonus="Feat", amount_=(1.0,), atype="Simple", **kw):
    """Fabrique un Effect au format du contrat avec des valeurs par défaut."""
    base = {
        "types": [types] if isinstance(types, str) else list(types), "bonus": bonus,
        "atype": atype, "amount": list(amount_), "items": [], "value": None,
        "stack_source": None, "percent": False, "as_item": False, "rank": None,
        "display": None, "weapon": None, "item_specific": False, "rare": False,
        "cap": None, "dice": None, "reqs": None, "raw": {},
    }
    base.update(kw)
    return base


def stance(name):
    """Requirement Stance."""
    return {"type": "Stance", "item": [name], "value": None}


def req(type_, *items, value=None):
    """Requirement quelconque."""
    return {"type": type_, "item": list(items), "value": value}


def only(*requirements):
    """Req avec une liste ET."""
    return {"all": list(requirements), "one_of": [], "none_of": []}


def ctx(**kw):
    """Context avec la table de bonus par défaut (data=None)."""
    return Context(**kw)


class FakeData:
    """Données minimales : bonustypes, trees, classes, races."""
    def __init__(self, **kw):
        self.bonustypes = kw.get("bonustypes", {})
        self.trees = kw.get("trees", {})
        self.classes = kw.get("classes", {})
        self.races = kw.get("races", {})


# ---------------------------------------------------------------------------
class TestAbilityMath(unittest.TestCase):
    def test_base_stat_to_bonus(self):
        for score, mod in [(18, 4), (16, 3), (10, 0), (11, 0), (9, -1), (8, -1), (7, -2), (6, -2), (30, 10)]:
            self.assertEqual(fx.base_stat_to_bonus(score), mod, score)

    def test_ability_name_aliases(self):
        self.assertEqual(fx.ability_name("Str"), "Strength")
        self.assertEqual(fx.ability_name("dexterity"), "Dexterity")
        self.assertEqual(fx.ability_name("SnapshotCharisma"), "Charisma")
        self.assertIsNone(fx.ability_name(None))


# ---------------------------------------------------------------------------
class TestAmount(unittest.TestCase):
    def test_simple_multiplies_by_stacks(self):
        e = eff(amount_=(5.0,))
        self.assertEqual(amount(e, ctx()), 5.0)
        self.assertEqual(amount(e, ctx(), 3), 15.0)

    def test_empty_atype_is_simple(self):
        self.assertEqual(amount(eff(atype="", amount_=(2.0,)), ctx(), 2), 4.0)

    def test_stacks_indexes_not_multiplies(self):
        e = eff(atype="Stacks", amount_=(1, 2, 3))
        self.assertEqual([amount(e, ctx(), n) for n in (1, 2, 3, 4)], [1, 2, 3, 3])

    def test_total_level_is_one_based_and_clamped(self):
        vec = tuple(range(10, 50, 1))                  # 40 éléments : 10..49
        e = eff(atype="TotalLevel", amount_=vec)
        self.assertEqual(amount(e, ctx(total_level=1)), 10)
        self.assertEqual(amount(e, ctx(total_level=36)), 45)
        self.assertEqual(amount(e, ctx(total_level=99)), 49)
        self.assertEqual(amount(e, ctx(total_level=20), 2), 58)

    def test_class_level_exact_class_only(self):
        vec = tuple(range(0, 21))
        e = eff(atype="ClassLevel", amount_=vec, stack_source="Monk")
        c = ctx(class_levels={"Monk": 4, "Henshin Mystic": 6}, base_class_levels={"Monk": 10})
        self.assertEqual(amount(e, c), 4)

    def test_base_class_level_counts_prestige(self):
        vec = tuple(range(0, 21))
        e = eff(atype="BaseClassLevel", amount_=vec, stack_source="Monk")
        c = ctx(class_levels={"Monk": 4}, base_class_levels={"Monk": 10})
        self.assertEqual(amount(e, c), 10)
        self.assertEqual(amount(e, ctx()), 0)           # classe absente : index 0

    def test_class_caster_level_capped_at_40(self):
        e = eff(atype="ClassCasterLevel", amount_=tuple(range(100)), stack_source="Wizard")
        self.assertEqual(amount(e, ctx(caster_levels={"Wizard": 12})), 12)
        self.assertEqual(amount(e, ctx(caster_levels={"Wizard": 80})), 40)

    def test_set_bonus_count(self):
        e = eff(atype="SetBonusCount", amount_=(0, 0, 1, 1.5, 2), stack_source="Ethereal")
        self.assertEqual(amount(e, ctx(set_counts={"Ethereal": 3})), 1.5)
        self.assertEqual(amount(e, ctx(set_counts={"Ethereal": 9})), 2)
        self.assertEqual(amount(e, ctx()), 0)

    def test_feat_count_index_is_count(self):
        e = eff(atype="FeatCount", amount_=(0, 5, 10, 15), stack_source="Religious Lore")
        self.assertEqual(amount(e, ctx(feats={"Religious Lore": 2})), 10)
        self.assertEqual(amount(e, ctx(feats={"Religious Lore": 9})), 15)   # clamp
        self.assertEqual(amount(e, ctx()), 0)

    def test_ap_count_multiplies_by_points(self):
        e = eff(atype="APCount", amount_=(1.0,), stack_source="Arcanotechnician")
        self.assertEqual(amount(e, ctx(ap_by_tree={"Arcanotechnician": 21})), 21)

    def test_ability_value_ignores_amount_and_items(self):
        # Video round 2026-11-20 (S11): AbilityValue reads the TOTAL score (game tooltip).
        e = eff(atype="AbilityValue", amount_=(), stack_source="Wisdom")
        c = ctx(abilities_base={"Wisdom": 22}, abilities_total={"Wisdom": 40})
        self.assertEqual(amount(e, c), 40)

    def test_ability_value_falls_back_to_base_first_pass(self):
        e = eff(atype="AbilityValue", amount_=(), stack_source="Wisdom")
        self.assertEqual(amount(e, ctx(abilities_base={"Wisdom": 26})), 26)
        self.assertEqual(amount(e, ctx()), 0)

    def test_ability_total_with_cap(self):
        e = eff(atype="AbilityTotal", amount_=(), stack_source="Dexterity", cap=30)
        self.assertEqual(amount(e, ctx(abilities_total={"Dexterity": 45})), 30)
        self.assertEqual(amount(e, ctx(abilities_total={"Dexterity": 25})), 25)

    def test_ability_total_falls_back_to_base(self):
        e = eff(atype="AbilityTotal", amount_=(), stack_source="Dexterity")
        self.assertEqual(amount(e, ctx(abilities_base={"Dexterity": 18})), 18)

    def test_half_ability_total_is_float(self):
        e = eff(atype="HalfAbilityTotal", amount_=(), stack_source="Dexterity")
        self.assertEqual(amount(e, ctx(abilities_total={"Dexterity": 31})), 15.5)

    def test_ability_total_index(self):
        vec = tuple(i // 8 for i in range(177))
        e = eff(atype="AbilityTotalIndex", amount_=vec, stack_source="Strength")
        self.assertEqual(amount(e, ctx(abilities_total={"Strength": 40})), 5)
        self.assertEqual(amount(e, ctx(abilities_total={"Strength": 9999})), vec[-1])

    def test_ability_mod_ignores_stacks_and_amount(self):
        e = eff(atype="AbilityMod", amount_=(99,), stack_source="Wisdom")
        c = ctx(abilities_total={"Wisdom": 24})
        self.assertEqual(amount(e, c, 4), 7)

    def test_half_and_third_mod_truncate_toward_zero(self):
        half = eff(atype="HalfAbilityMod", amount_=(), stack_source="Strength")
        third = eff(atype="ThirdAbilityMod", amount_=(), stack_source="Strength")
        for score, h, t in [(20, 2, 1), (17, 1, 1), (7, -1, 0), (8, 0, 0), (4, -1, -1), (24, 3, 2)]:
            c = ctx(abilities_total={"Strength": score})
            self.assertEqual(amount(half, c), h, score)
            self.assertEqual(amount(third, c), t, score)

    def test_snapshot_ability_source(self):
        e = eff(atype="HalfAbilityMod", amount_=(), stack_source="SnapshotCharisma")
        self.assertEqual(amount(e, ctx(abilities_total={"Charisma": 26})), 4)

    def test_slider_value_uses_slider_not_stacks(self):
        e = eff(atype="SliderValue", amount_=(5.0,), stack_source="Archer's Focus ")
        c = ctx(sliders={"Archer's Focus ": 7})
        self.assertEqual(amount(e, c, 3), 35)
        self.assertEqual(amount(e, ctx()), 0)           # nom exact, espace final compris

    def test_slider_atype(self):
        e = eff(atype="Slider", amount_=(2.0,), items=["Kinetic Charge"])
        self.assertEqual(amount(e, ctx(sliders={"Kinetic Charge": 4})), 8)

    def test_slider_value_lookup(self):
        vec = (0, 1, 1, 1, 2, 2, 2, 3, 3, 3)
        e = eff(atype="SliderValueLookup", amount_=vec, stack_source="Artificer", items=["Kinetic Charge"])
        c = ctx(class_levels={"Artificer": 7}, sliders={"Kinetic Charge": 3})
        self.assertEqual(amount(e, c), 3 * 3)

    def test_bab_capped_at_25(self):
        e = eff(atype="BAB", amount_=(1.5,))
        self.assertEqual(amount(e, ctx(bab=20)), 30)
        self.assertEqual(amount(e, ctx(bab=30)), 37.5)

    def test_half_strikethrough(self):
        self.assertEqual(amount(eff(atype="HalfStrikethrough", amount_=()), ctx(strikethrough=17)), 8.5)

    def test_informational_atypes_are_zero(self):
        for at in ("Dice", "CriticalDice", "NotNeeded", "SpellInfo", "SLA"):
            self.assertEqual(amount(eff(atype=at, amount_=(9,)), ctx()), 0.0, at)

    def test_unknown_atype_is_zero(self):
        self.assertEqual(amount(eff(atype="Bogus"), ctx()), 0.0)

    def test_empty_amount_vector(self):
        self.assertEqual(amount(eff(amount_=()), ctx()), 0.0)


# ---------------------------------------------------------------------------
class TestRequirements(unittest.TestCase):
    def test_none_and_empty_blocks_are_true(self):
        self.assertTrue(reqs_met(None, ctx()))
        self.assertTrue(reqs_met({}, ctx()))
        self.assertTrue(reqs_met({"all": [], "one_of": [], "none_of": []}, ctx()))

    def test_and(self):
        c = ctx(stances={"A", "B"})
        self.assertTrue(reqs_met(only(stance("A"), stance("B")), c))
        self.assertFalse(reqs_met(only(stance("A"), stance("C")), c))

    def test_one_of_each_group_needs_one(self):
        c = ctx(stances={"A", "D"})
        reqs = {"all": [], "one_of": [[stance("A"), stance("B")], [stance("C"), stance("D")]], "none_of": []}
        self.assertTrue(reqs_met(reqs, c))
        reqs["one_of"].append([stance("X"), stance("Y")])
        self.assertFalse(reqs_met(reqs, c))

    def test_none_of(self):
        reqs = {"all": [], "one_of": [], "none_of": [[stance("A"), stance("B")]]}
        self.assertTrue(reqs_met(reqs, ctx(stances={"C"})))
        self.assertFalse(reqs_met(reqs, ctx(stances={"B"})))

    def test_mixed_block(self):
        reqs = {"all": [stance("A")], "one_of": [[stance("B"), stance("C")]], "none_of": [[stance("Z")]]}
        self.assertTrue(reqs_met(reqs, ctx(stances={"A", "C"})))
        self.assertFalse(reqs_met(reqs, ctx(stances={"A", "C", "Z"})))
        self.assertFalse(reqs_met(reqs, ctx(stances={"A"})))

    def test_stance_and_percent_stance(self):
        c = ctx(stances={"Reaper"}, sliders={"Weapon Bond": 60, "Hitpoints": 30})
        self.assertTrue(requirement_met(stance("Reaper"), c))
        self.assertFalse(requirement_met(stance("Rage"), c))
        self.assertTrue(requirement_met(stance("50% Weapon Bond"), c))
        self.assertFalse(requirement_met(stance("90% Weapon Bond"), c))
        self.assertTrue(requirement_met(stance("-50% Hitpoints"), c))     # 30 < 50
        self.assertFalse(requirement_met(stance("-20% Hitpoints"), c))    # 30 >= 20

    def test_unknown_type_is_false(self):
        self.assertFalse(requirement_met(req("Bogus", "x"), ctx()))

    def test_level_is_one_based_ge(self):
        self.assertTrue(requirement_met(req("Level", value=20), ctx(total_level=20)))
        self.assertFalse(requirement_met(req("Level", value=21), ctx(total_level=20)))
        self.assertTrue(requirement_met(req("SpecificLevel", value=1), ctx(total_level=1)))
        self.assertTrue(requirement_met(req("Level", value=25), ctx(total_level=36, eval_level=25)))
        self.assertFalse(requirement_met(req("Level", value=26), ctx(total_level=36, eval_level=25)))

    def test_ability(self):
        c = ctx(abilities_base={"Strength": 13}, abilities_total={"Strength": 30})
        self.assertTrue(requirement_met(req("Ability", "Strength", value=13), c))
        self.assertFalse(requirement_met(req("Ability", "Strength", value=14), c))
        self.assertFalse(requirement_met(req("Ability", "Dexterity", value=1), c))

    def test_ability_greater_condition(self):
        c = ctx(abilities_base={"Charisma": 18, "Strength": 14})
        self.assertTrue(requirement_met(req("AbilityGreaterCondition", "Charisma", "Strength"), c))
        self.assertFalse(requirement_met(req("AbilityGreaterCondition", "Strength", "Charisma"), c))
        c2 = ctx(abilities_base={"Charisma": 14, "Strength": 14})
        self.assertFalse(requirement_met(req("AbilityGreaterCondition", "Charisma", "Strength"), c2))

    def test_alignment_and_type(self):
        c = ctx(alignment="Lawful Good")
        self.assertTrue(requirement_met(req("Alignment", "Lawful Good", "Neutral Good"), c))
        self.assertFalse(requirement_met(req("Alignment", "Chaotic Good"), c))
        self.assertTrue(requirement_met(req("AlignmentType", "Lawful"), c))
        self.assertTrue(requirement_met(req("AlignmentType", "Good"), c))
        self.assertFalse(requirement_met(req("AlignmentType", "Evil"), c))
        self.assertFalse(requirement_met(req("AlignmentType", "Good"), ctx()))

    def test_bab(self):
        self.assertTrue(requirement_met(req("BAB", value=10), ctx(bab=10)))
        self.assertFalse(requirement_met(req("BAB", value=11), ctx(bab=10)))

    def test_class_family(self):
        c = ctx(class_levels={"Monk": 6, "Henshin Mystic": 3},
                base_class_levels={"Monk": 9})
        self.assertTrue(requirement_met(req("Class", "Monk"), c))                  # > 0
        self.assertTrue(requirement_met(req("ClassMinLevel", "Monk", value=6), c))
        self.assertFalse(requirement_met(req("ClassMinLevel", "Monk", value=7), c))
        self.assertFalse(requirement_met(req("Class", "Rogue"), c))
        self.assertTrue(requirement_met(req("BaseClass", "Monk"), c))
        self.assertTrue(requirement_met(req("BaseClassMinLevel", "Monk", value=9), c))
        self.assertFalse(requirement_met(req("BaseClassMinLevel", "Monk", value=10), c))
        self.assertFalse(requirement_met(req("BaseClass", "Fighter"), c))

    def test_class_at_level_zero_based_sequence(self):
        seq = ["Fighter"] * 3 + ["Monk"] * 2 + ["Fighter"]
        c = ctx(total_level=4, classes_by_level=seq)         # niveau 4 -> index 3 : Monk (1er niveau de Monk)
        self.assertTrue(requirement_met(req("ClassAtLevel", "Monk"), c))
        self.assertTrue(requirement_met(req("ClassAtLevel", "Monk", value=1), c))
        self.assertFalse(requirement_met(req("ClassAtLevel", "Monk", value=2), c))
        self.assertFalse(requirement_met(req("ClassAtLevel", "Fighter"), c))
        c6 = ctx(total_level=6, classes_by_level=seq)
        self.assertTrue(requirement_met(req("ClassAtLevel", "Fighter", value=4), c6))

    def test_base_class_at_level(self):
        data = FakeData(classes={"Henshin Mystic": {"base_class": "Monk"}})
        seq = ["Monk", "Monk", "Henshin Mystic"]
        c = ctx(total_level=3, classes_by_level=seq, data=data)
        self.assertTrue(requirement_met(req("BaseClassAtLevel", "Monk"), c))
        self.assertTrue(requirement_met(req("BaseClassAtLevel", "Monk", value=3), c))
        self.assertFalse(requirement_met(req("BaseClassAtLevel", "Fighter"), c))

    def test_epic_levels_in_class_at_level(self):
        c = ctx(total_level=22, classes_by_level=["Fighter"] * 20)
        self.assertTrue(requirement_met(req("ClassAtLevel", "Epic"), c))
        self.assertTrue(requirement_met(req("ClassAtLevel", "Epic", value=2), c))

    def test_enhancement_by_name_internal_and_selection(self):
        trees = {"Kensei": {"items": [{"name": "Power Surge", "internal": "KenseiCore1"}]}}
        enh = {("Kensei", "Power Surge", None): 3, ("Kensei", "Power Surge", "Fire"): 1}
        c = ctx(enhancements=enh, data=FakeData(trees=trees))
        self.assertTrue(requirement_met(req("Enhancement", "KenseiCore1"), c))
        self.assertTrue(requirement_met(req("Enhancement", "KenseiCore1", value=3), c))
        self.assertFalse(requirement_met(req("Enhancement", "KenseiCore1", value=4), c))
        self.assertTrue(requirement_met(req("Enhancement", "Power Surge"), c))
        self.assertTrue(requirement_met(req("Enhancement", "KenseiCore1", "Fire"), c))
        self.assertFalse(requirement_met(req("Enhancement", "KenseiCore1", "Ice"), c))
        self.assertFalse(requirement_met(req("Enhancement", "Other"), c))

    def test_enhancement_without_data(self):
        c = ctx(enhancements={("T", "X", None): 1})
        self.assertTrue(requirement_met(req("Enhancement", "X"), c))

    def test_exclusive_is_true(self):
        self.assertTrue(requirement_met(req("Exclusive", "AAElfCore6", "Capstone Enhancement"), ctx()))

    def test_feat_sources(self):
        c = ctx(feats={"Toughness": 2}, feats_trained={"Toughness": 1})
        self.assertTrue(requirement_met(req("Feat", "Toughness"), c))
        self.assertTrue(requirement_met(req("Feat", "Toughness", value=2), c))
        self.assertFalse(requirement_met(req("Feat", "Toughness", value=3), c))
        self.assertTrue(requirement_met(req("FeatAnySource", "Toughness", value=2), c))
        self.assertTrue(requirement_met(req("FeatTrained", "Toughness"), c))
        self.assertFalse(requirement_met(req("FeatTrained", "Toughness", value=2), c))
        self.assertFalse(requirement_met(req("Feat", "Dodge"), c))

    def test_feat_trained_defaults_to_feats(self):
        self.assertTrue(requirement_met(req("FeatTrained", "Dodge"), ctx(feats={"Dodge": 1})))

    def test_group_member_main_and_off(self):
        main = {"type": "Longsword", "groups": {"One Handed", "Martial", "Melee"}}
        off = {"type": "Dagger", "groups": {"One Handed", "Light"}}
        c = ctx(weapon_main=main, weapon_off=off)
        self.assertTrue(requirement_met(req("GroupMember", "Martial"), c))
        self.assertFalse(requirement_met(req("GroupMember", "Light"), c))
        self.assertTrue(requirement_met(req("GroupMember2", "Light"), c))
        self.assertFalse(requirement_met(req("GroupMember2", "Martial"), c))
        self.assertTrue(requirement_met(req("WeaponClassMainHand", "Longsword"), c))
        self.assertTrue(requirement_met(req("WeaponClassOffHand", "Dagger"), c))
        self.assertFalse(requirement_met(req("GroupMember", "Light"), ctx()))

    def test_one_handed_true_for_handwraps(self):
        c = ctx(weapon_main={"type": "Handwraps", "groups": {"Unarmed"}})
        self.assertTrue(requirement_met(req("GroupMember", "One Handed"), c))
        self.assertFalse(requirement_met(req("GroupMember2", "One Handed"), c))

    def test_weapon_types_equipped_and_group(self):
        c = ctx(weapon_main={"type": "Falchion", "groups": {"Two Handed"}})
        self.assertTrue(requirement_met(req("WeaponTypesEquipped", "Falchion"), c))
        self.assertTrue(requirement_met(req("WeaponTypesEquipped", "Two Handed"), c))
        self.assertFalse(requirement_met(req("WeaponTypesEquipped", "Thrown"), c))
        self.assertTrue(requirement_met(req("WeaponTypesEquipped", "All"), c))
        self.assertFalse(requirement_met(req("WeaponTypesEquipped", "All"), ctx()))
        c2 = ctx(weapon_off={"type": "Dagger", "groups": {"Hand and a Half"}})
        self.assertTrue(requirement_met(req("WeaponGroup", "Hand and a Half"), c2))

    def test_item_slot(self):
        c = ctx(slots={"Weapon1": {"item": "Sword"}})
        self.assertTrue(requirement_met(req("ItemSlot", "Weapon1"), c))
        self.assertFalse(requirement_met(req("ItemSlot", "Weapon2"), c))
        c.current_slot = "Weapon2"
        self.assertTrue(requirement_met(req("ItemSlot", "Weapon2"), c))
        self.assertFalse(requirement_met(req("ItemSlot", "Weapon1"), c))

    def test_item_type_in_slot(self):
        c = ctx(slots={"Armor": {"item": "Plate", "data": {"armor": "Heavy"}},
                       "Weapon2": {"item": "Tower", "type": "Tower Shield"}})
        self.assertTrue(requirement_met(req("ItemTypeInSlot", "Armor", "Heavy"), c))
        self.assertFalse(requirement_met(req("ItemTypeInSlot", "Armor", "Light"), c))
        self.assertFalse(requirement_met(req("ItemTypeInSlot", "Armor", "Empty"), c))
        self.assertTrue(requirement_met(req("ItemTypeInSlot", "Weapon2", "Tower Shield"), c))
        self.assertTrue(requirement_met(req("ItemTypeInSlot", "Weapon1", "Empty"), c))
        self.assertFalse(requirement_met(req("ItemTypeInSlot", "Weapon1", "Handwraps"), c))

    def test_material_type(self):
        c = ctx(slots={"Weapon1": {"item": "Staff", "data": {"material": "Darkwood"}}})
        self.assertTrue(requirement_met(req("MaterialType", "Darkwood", "Weapon1"), c))
        self.assertFalse(requirement_met(req("MaterialType", "Darkwood", "Weapon2"), c))
        self.assertFalse(requirement_met(req("MaterialType", "Wood", "Weapon1"), c))

    def test_race_and_constructs(self):
        self.assertTrue(requirement_met(req("Race", "Human", "Elf"), ctx(race="Elf")))
        self.assertFalse(requirement_met(req("Race", "Human"), ctx(race="Aasimar Scourge")))
        wf = ctx(race="Warforged")
        self.assertTrue(requirement_met(req("RaceConstruct"), wf))
        self.assertFalse(requirement_met(req("NotConstruct"), wf))
        hu = ctx(race="Human")
        self.assertFalse(requirement_met(req("RaceConstruct"), hu))
        self.assertTrue(requirement_met(req("NotConstruct"), hu))

    def test_construct_flag_from_data(self):
        data = FakeData(races={"Homunculus": {"is_construct": True}})
        self.assertTrue(requirement_met(req("RaceConstruct"), ctx(race="Homunculus", data=data)))

    def test_skill(self):
        c = ctx(skills={"Tumble": 12})
        self.assertTrue(requirement_met(req("Skill", "Tumble", value=10), c))
        self.assertFalse(requirement_met(req("Skill", "Tumble", value=13), c))
        self.assertFalse(requirement_met(req("Skill", "Balance", value=1), c))

    def test_starting_world(self):
        data = FakeData(races={"Human": {"starting_world": "Eberron"}})
        self.assertTrue(requirement_met(req("StartingWorld", "Eberron"), ctx(race="Human", data=data)))
        self.assertFalse(requirement_met(req("StartingWorld", "Forgotten Realms"), ctx(race="Human", data=data)))
        self.assertTrue(requirement_met(req("StartingWorld", "Eberron"), ctx(starting_world="Eberron")))
        self.assertFalse(requirement_met(req("StartingWorld", "Eberron"), ctx()))

    def test_enemy_type_fidelity(self):
        c = ctx(enemy_types={"Undead"})
        old = fx.BUILDER_FIDELITY
        try:
            fx.BUILDER_FIDELITY = True
            self.assertFalse(requirement_met(req("EnemyType", "Undead"), c))      # toujours faux
            fx.BUILDER_FIDELITY = False
            self.assertTrue(requirement_met(req("EnemyType", "Undead"), c))
            self.assertFalse(requirement_met(req("EnemyType", "Evil"), c))
            self.assertFalse(requirement_met(req("EnemyType", "Undead"), ctx()))  # ensemble vide
        finally:
            fx.BUILDER_FIDELITY = old

    def test_enemy_type_context_override(self):
        c = ctx(enemy_types={"Undead"}, builder_fidelity=False)
        self.assertTrue(requirement_met(req("EnemyType", "Undead"), c))
        c2 = ctx(enemy_types={"Undead"}, builder_fidelity=True)
        self.assertFalse(requirement_met(req("EnemyType", "Undead"), c2))


# ---------------------------------------------------------------------------
class TestBonusModes(unittest.TestCase):
    def test_default_table_matches_builder(self):
        for n in ("Untyped", "Stacking", "Temporary", "Unique", "Penalty", "Destiny", "Armor Enhancement"):
            self.assertEqual(fx.bonus_mode(n), "always", n)
        for n in ("Enhancement", "Insightful", "Competence", "Equipment", "Feat", "Morale", "Quality"):
            self.assertEqual(fx.bonus_mode(n), "highest", n)

    def test_unknown_is_always(self):
        self.assertEqual(fx.bonus_mode("Dodge"), "always")
        self.assertEqual(fx.bonus_mode("resistance"), "always")

    def test_competence_with_trailing_space_is_distinct(self):
        self.assertEqual(fx.bonus_mode("Competence "), "highest")
        pool = Pool()
        pool.add(eff("SkillBonus", "Competence", (3,)), "item", "A")
        pool.add(eff("SkillBonus", "Competence ", (2,)), "item", "B")
        self.assertEqual(pool.total({"SkillBonus"}, ctx()).total, 5)

    def test_data_bonustypes_override(self):
        data = FakeData(bonustypes={"Enhancement": "always", "Foo": "highest"})
        c = ctx(data=data)
        self.assertEqual(fx.bonus_mode("Enhancement", c), "always")
        self.assertEqual(fx.bonus_mode("Foo", c), "highest")
        self.assertEqual(fx.bonus_mode("Insightful", c), "always")      # inconnu de data

    def test_data_as_dict(self):
        c = ctx(data={"bonustypes": {"Foo": "highest"}})
        self.assertEqual(fx.bonus_mode("Foo", c), "highest")

    def test_highest_only_wording_accepted(self):
        c = ctx(data=FakeData(bonustypes={"Foo": "Highest Only"}))
        self.assertEqual(fx.bonus_mode("Foo", c), "highest")


# ---------------------------------------------------------------------------
class TestPoolStructure(unittest.TestCase):
    def test_multi_type_effect_is_exploded(self):
        pool = Pool()
        pool.add(eff(("PRR", "MRR"), "Stacking", (5,)), "feat", "Feat: Shell")
        self.assertEqual(len(pool), 2)
        self.assertEqual(pool.total({"PRR"}, ctx()).total, 5)
        self.assertEqual(pool.total({"MRR"}, ctx()).total, 5)
        self.assertEqual(pool.total({"PRR", "MRR"}, ctx()).total, 10)
        for e in pool.entries:
            self.assertEqual(e.effect["types"], [e.type])

    def test_original_effect_not_mutated(self):
        e = eff(("PRR", "MRR"), "Stacking", (5,))
        Pool().add(e, "item", "Item: X")
        self.assertEqual(e["types"], ["PRR", "MRR"])
        self.assertIsNone(e["display"])

    def test_repeated_type_makes_stacks(self):
        pool = Pool()
        pool.add(eff(("MeleePower", "MeleePower", "MeleePower"), "Stacking", (2,)), "feat", "Enh: X")
        self.assertEqual(len(pool), 1)
        self.assertEqual(pool.total({"MeleePower"}, ctx()).total, 6)

    def test_bad_origin_rejected(self):
        with self.assertRaises(ValueError):
            Pool().add(eff(), "bogus", "x")

    def test_select_with_affects(self):
        pool = Pool()
        pool.add(eff("SpellPower", "Equipment", (10,), items=["Fire"]), "item", "A")
        pool.add(eff("SpellPower", "Quality", (7,), items=["All"]), "item", "B")
        pool.add(eff("SpellPower", "Quality", (3,), items=["Cold"]), "item", "C")
        fire = lambda e: any(i in ("Fire", "All") for i in e["items"])
        got = pool.select({"SpellPower"}, fire)
        self.assertEqual([x.source for x in got], ["A", "B"])
        self.assertEqual(pool.total({"SpellPower"}, ctx(), fire).total, 17)

    def test_select_accepts_string(self):
        pool = Pool()
        pool.add(eff("PRR"), "feat", "x")
        self.assertEqual(len(pool.select("PRR")), 1)

    def test_extend(self):
        pool = Pool()
        pool.extend([eff("PRR", amount_=(1,)), eff("MRR", amount_=(1,))], "feat", "Feat: Y")
        self.assertEqual(len(pool), 2)

    def test_empty_pool_total(self):
        bd = Pool().total({"Hitpoints"}, ctx())
        self.assertEqual(bd.total, 0)
        self.assertEqual(bd.contributions, [])


# ---------------------------------------------------------------------------
class TestTotalBasics(unittest.TestCase):
    """Cas de la spécification §11.1 et règles §4.2."""

    def test_two_enhancement_item_bonuses_only_strongest(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Enhancement", (10,)), "item", "Item: A")
        pool.add(eff("Hitpoints", "Enhancement", (25,)), "item", "Item: B")
        bd = pool.total({"Hitpoints"}, ctx())
        self.assertEqual(bd.total, 25)
        applied = {c["source"]: c["applied"] for c in bd.contributions}
        self.assertEqual(applied, {"Item: A": False, "Item: B": True})
        dominated = {c["source"]: c["dominated_by"] for c in bd.contributions}
        self.assertEqual(dominated["Item: A"], "Item: B")
        self.assertIsNone(dominated["Item: B"])

    def test_stacking_bonus_accumulates(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Stacking", (10,)), "item", "Item: A")
        pool.add(eff("Hitpoints", "Stacking", (25,)), "item", "Item: B")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 35)

    def test_other_bonus_names_unknown_accumulate(self):
        pool = Pool()
        pool.add(eff("DodgeBonus", "Dodge", (3,)), "item", "Item: A")
        pool.add(eff("DodgeBonus", "Dodge", (3,)), "item", "Item: B")
        self.assertEqual(pool.total({"DodgeBonus"}, ctx()).total, 6)

    def test_competence_feat_and_item_stack_unless_as_item(self):
        c = ctx()
        pool = Pool()
        pool.add(eff("SkillBonus", "Competence", (4,)), "feat", "Feat: Skill Focus")
        pool.add(eff("SkillBonus", "Competence", (6,)), "item", "Item: Goggles")
        self.assertEqual(pool.total({"SkillBonus"}, c).total, 10)
        pool2 = Pool()
        pool2.add(eff("SkillBonus", "Competence", (4,), as_item=True), "feat", "Feat: Skill Focus")
        pool2.add(eff("SkillBonus", "Competence", (6,)), "item", "Item: Goggles")
        self.assertEqual(pool2.total({"SkillBonus"}, c).total, 6)

    def test_feat_effects_never_filtered(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Enhancement", (10,)), "feat", "Feat: A")
        pool.add(eff("Hitpoints", "Enhancement", (25,)), "feat", "Feat: B")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 35)

    def test_other_effects_never_filtered(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Racial", (2,)), "other", "Race")
        pool.add(eff("Hitpoints", "Racial", (2,), display="x"), "other", "Race2")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 4)

    def test_item_list_filtered_only_among_items(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Enhancement", (10,)), "feat", "Feat: A")      # liste feat
        pool.add(eff("Hitpoints", "Enhancement", (3,)), "item", "Item: B")       # liste item
        pool.add(eff("Hitpoints", "Enhancement", (5,)), "item", "Item: C")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 15)

    def test_inactive_requirements_excluded_and_dont_dominate(self):
        pool = Pool()
        pool.add(eff("MeleePower", "Enhancement", (30,), reqs=only(stance("Rage"))), "item", "Item: Big")
        pool.add(eff("MeleePower", "Enhancement", (10,)), "item", "Item: Small")
        bd = pool.total({"MeleePower"}, ctx())
        self.assertEqual(bd.total, 10)
        self.assertFalse(bd.contributions[0]["applied"])
        self.assertIsNone(bd.contributions[0]["dominated_by"])
        self.assertEqual(pool.total({"MeleePower"}, ctx(stances={"Rage"})).total, 30)

    def test_base_extra_added_to_base(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (30,)), "feat", "Feat: Heroic Durability")
        bd = pool.total({"Hitpoints"}, ctx(), base_extra=200)
        self.assertEqual(bd.total, 230)
        self.assertEqual(bd.contributions[0]["source"], "(base_extra)")

    def test_base_extra_is_base_of_percentages(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Legendary", (10,), percent=True), "item", "Item: Conditioning")
        self.assertEqual(pool.total({"Hitpoints"}, ctx(), base_extra=300).total, 330)

    def test_breakdown_float_and_base(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Stacking", (50,)), "item", "x")
        pool.add(eff("Hitpoints", "Stacking", (10,), percent=True, display="p"), "item", "y")
        bd = pool.total({"Hitpoints"}, ctx())
        self.assertEqual(bd.base, 50)
        self.assertEqual(bd.total, 55)
        self.assertEqual(float(bd), 55.0)

    def test_contribution_keys(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (3,)), "feat", "Feat: X")
        row = pool.total({"Hitpoints"}, ctx()).contributions[0]
        for key in ("source", "origin", "bonus", "amount", "applied", "dominated_by", "percent", "stacks"):
            self.assertIn(key, row)
        self.assertEqual((row["source"], row["origin"], row["bonus"], row["amount"], row["applied"],
                          row["percent"], row["stacks"]), ("Feat: X", "feat", "Feat", 3.0, True, False, 1))


class TestRemoveNonStacking(unittest.TestCase):
    def totals(self, specs, types="MeleePower"):
        pool = Pool()
        for i, (bonus, amt, extra) in enumerate(specs):
            pool.add(eff(types, bonus, (amt,), **extra), "item", f"I{i}")
        return pool.total({types}, ctx())

    def test_absolute_value_negative_wins_against_positive(self):
        """-5 contre +3 du même bonus : |-5| > |3|, le -5 reste et le +3 disparaît."""
        bd = self.totals([("Enhancement", 3, {}), ("Enhancement", -5, {})])
        self.assertEqual(bd.total, -5)
        self.assertEqual([c["applied"] for c in bd.contributions], [False, True])

    def test_equal_absolute_value_first_removed(self):
        bd = self.totals([("Enhancement", -5, {}), ("Enhancement", 5, {})])
        self.assertEqual(bd.total, 5)
        self.assertEqual([c["applied"] for c in bd.contributions], [False, True])
        bd = self.totals([("Enhancement", 5, {}), ("Enhancement", -5, {})])
        self.assertEqual(bd.total, -5)

    def test_equal_values_keep_exactly_one(self):
        bd = self.totals([("Quality", 4, {}), ("Quality", 4, {}), ("Quality", 4, {})])
        self.assertEqual(bd.total, 4)
        self.assertEqual([c["applied"] for c in bd.contributions], [False, False, True])

    def test_item_not_compared(self):
        bd = self.totals([("Enhancement", 10, {"items": ["Fire"]}), ("Enhancement", 7, {"items": ["Cold"]})],
                         types="SpellPower")
        self.assertEqual(bd.total, 10)

    def test_value_compared(self):
        bd = self.totals([("Enhancement", 10, {"value": "Magic"}), ("Enhancement", 7, {"value": "Cold Iron"})])
        self.assertEqual(bd.total, 17)
        bd = self.totals([("Enhancement", 10, {"value": "Magic"}), ("Enhancement", 7, {"value": "Magic"})])
        self.assertEqual(bd.total, 10)

    def test_value_presence_compared(self):
        bd = self.totals([("Enhancement", 10, {"value": "Magic"}), ("Enhancement", 7, {})])
        self.assertEqual(bd.total, 17)

    def test_percent_compared(self):
        bd = self.totals([("Enhancement", 10, {}), ("Enhancement", 20, {"percent": True})], types="Hitpoints")
        # base = 10 ; +20 % de 10 = 2 : ni l'un ni l'autre ne domine
        self.assertEqual(bd.total, 12)

    def test_percent_vs_percent_highest_only(self):
        bd = self.totals([("Quality", 10, {"percent": True}), ("Quality", 30, {"percent": True}),
                          ("Stacking", 100, {})], types="Hitpoints")
        self.assertEqual(bd.total, 130)

    def test_different_bonus_names_do_not_compete(self):
        bd = self.totals([("Enhancement", 10, {}), ("Insightful", 3, {}), ("Quality", 1, {})])
        self.assertEqual(bd.total, 14)

    def test_always_bonuses_never_removed(self):
        bd = self.totals([("Untyped", 1, {}), ("Untyped", 1, {}), ("Destiny", 2, {}), ("Destiny", 2, {}),
                          ("Penalty", -4, {}), ("Penalty", -4, {})])
        self.assertEqual(bd.total, -2)

    def test_removed_entry_no_longer_dominates(self):
        """Suppression immédiate : A(5) est retiré par B(5), puis B n'est pas retiré par A."""
        bd = self.totals([("Quality", 5, {}), ("Quality", 5, {}), ("Quality", 2, {})])
        self.assertEqual(bd.total, 5)

    def test_largest_wins_regardless_of_order(self):
        for order in ([2, 9, 5], [9, 5, 2], [5, 2, 9]):
            bd = self.totals([("Insightful", a, {}) for a in order])
            self.assertEqual(bd.total, 9, order)

    def test_dominated_by_names_the_winner(self):
        bd = self.totals([("Equipment", 2, {}), ("Equipment", 6, {})])
        self.assertEqual(bd.contributions[0]["dominated_by"], "I1")


class TestPercentages(unittest.TestCase):
    def test_two_ten_percent_are_two_lots_of_base(self):
        """Deux +10 % = deux fois 10 % de la base (jamais 21 %)."""
        pool = Pool()
        pool.add(eff("Hitpoints", "Stacking", (1000,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Stacking", (10,), percent=True, display="A"), "item", "Item: A")
        pool.add(eff("Hitpoints", "Stacking", (10,), percent=True, display="B"), "item", "Item: B")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 1200)

    def test_identical_percent_effects_fuse_into_stacks(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (1000,)), "feat", "Base")
        for _ in range(2):
            pool.add(eff("Hitpoints", "Stacking", (10,), percent=True), "feat", "Enh: Vitality")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 1200)

    def test_rounding_half_up_on_positive(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (15,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Stacking", (10,), percent=True), "feat", "P")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 17)       # int(1.5 + .5) = 2
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (14,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Stacking", (10,), percent=True), "feat", "P")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 15)       # int(1.4 + .5) = 1

    def test_no_cascade_with_other_percentages(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (200,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Stacking", (50,), percent=True, display="A"), "feat", "A")
        pool.add(eff("Hitpoints", "Stacking", (50,), percent=True, display="B"), "feat", "B")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 400)     # pas 450

    def test_percent_is_active_only_with_requirements(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (100,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Stacking", (20,), percent=True, reqs=only(stance("X"))), "feat", "P")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 100)
        self.assertEqual(pool.total({"Hitpoints"}, ctx(stances={"X"})).total, 120)

    def test_percent_points_in_contributions(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (100,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Stacking", (20,), percent=True), "feat", "P")
        rows = pool.total({"Hitpoints"}, ctx()).contributions
        pct = [r for r in rows if r["percent"]][0]
        self.assertEqual((pct["amount"], pct["points"], pct["applied"]), (20.0, 20.0, True))

    def test_percent_of_negative_base_truncates_toward_zero(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (-15,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Stacking", (10,), percent=True), "feat", "P")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, -15 + int(-1.5 + 0.5))


class TestTemporary(unittest.TestCase):
    def test_temporary_added_after_percentages(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (100,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Temporary", (100,)), "item", "Item: Potion")
        pool.add(eff("Hitpoints", "Stacking", (50,), percent=True), "feat", "P")
        bd = pool.total({"Hitpoints"}, ctx())
        self.assertEqual(bd.total, 100 + 50 + 100)       # le pourcentage ne voit pas le Temporary
        self.assertEqual(bd.base, 100)

    def test_temporary_stacks_with_each_other(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Temporary", (10,)), "item", "A")
        pool.add(eff("Hitpoints", "Temporary", (10,)), "item", "B")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 20)

    def test_temporary_percent_is_ignored(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (100,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Temporary", (50,), percent=True), "item", "T")
        bd = pool.total({"Hitpoints"}, ctx())
        self.assertEqual(bd.total, 100)
        self.assertFalse(bd.contributions[1]["applied"])

    def test_temporary_with_requirements(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Temporary", (10,), reqs=only(stance("Reaper"))), "item", "T")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 0)
        self.assertEqual(pool.total({"Hitpoints"}, ctx(stances={"Reaper"})).total, 10)


class TestAsItem(unittest.TestCase):
    def test_as_item_feat_enters_item_list(self):
        pool = Pool()
        pool.add(eff("Doubleshot", "Insightful", (8,), as_item=True), "feat", "Feat: Quick")
        pool.add(eff("Doubleshot", "Insightful", (5,)), "item", "Item: Bow")
        bd = pool.total({"Doubleshot"}, ctx())
        self.assertEqual(bd.total, 8)
        dominated = [c for c in bd.contributions if c["dominated_by"]]
        self.assertEqual(dominated[0]["source"], "Item: Bow")

    def test_as_item_losing_to_item(self):
        pool = Pool()
        pool.add(eff("Doubleshot", "Insightful", (3,), as_item=True), "feat", "Feat: Quick")
        pool.add(eff("Doubleshot", "Insightful", (5,)), "item", "Item: Bow")
        self.assertEqual(pool.total({"Doubleshot"}, ctx()).total, 5)

    def test_as_item_enhancement_with_other_feat_same_bonus(self):
        """Un effet as_item ne rivalise pas avec un effet de don normal (listes distinctes)."""
        pool = Pool()
        pool.add(eff("Doubleshot", "Insightful", (3,), as_item=True), "feat", "Enh: A")
        pool.add(eff("Doubleshot", "Insightful", (5,)), "feat", "Feat: B")
        self.assertEqual(pool.total({"Doubleshot"}, ctx()).total, 8)

    def test_as_item_on_other_origin_stays_other(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Racial", (2,), as_item=True), "other", "R1")
        pool.add(eff("Hitpoints", "Racial", (2,), as_item=True, display="z"), "other", "R2")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 4)


class TestFusion(unittest.TestCase):
    def test_past_life_three_times_simple(self):
        """Vie passée ×3 avec AType Simple : Amount[0] * 3."""
        pool = Pool()
        for _ in range(3):
            pool.add(eff("Hitpoints", "Feat", (3,), display="Past Life: Fighter"), "feat", "Feat: Past Life")
        bd = pool.total({"Hitpoints"}, ctx())
        self.assertEqual(len(pool), 1)
        self.assertEqual(bd.total, 9)
        self.assertEqual(bd.contributions[0]["stacks"], 3)

    def test_past_life_three_times_stacks_atype(self):
        """Vie passée ×3 avec AType Stacks : Amount[2] (table 1 2 3), pas 3 × Amount[0]."""
        pool = Pool()
        for _ in range(3):
            pool.add(eff("Hitpoints", "Feat", (1, 3, 4), atype="Stacks"), "feat", "Feat: Past Life")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 4)

    def test_stacks_table_one_two_three(self):
        for n, want in [(1, 1), (2, 2), (3, 3)]:
            pool = Pool()
            for _ in range(n):
                pool.add(eff("Doublestrike", "Feat", (1, 2, 3), atype="Stacks"), "feat", "PL")
            self.assertEqual(pool.total({"Doublestrike"}, ctx()).total, want)

    def test_rank_not_part_of_identity(self):
        pool = Pool()
        for r in (1, 2, 3):
            pool.add(eff("MeleePower", "Enhancement", (1,), rank=r), "feat", f"Enh: X r{r}")
        self.assertEqual(len(pool), 1)
        self.assertEqual(pool.total({"MeleePower"}, ctx()).total, 3)

    def test_rank_by_rank_with_stacks_table(self):
        pool = Pool()
        for r in (1, 2, 3):
            pool.add(eff("PRR", "Enhancement", (5, 12, 20), atype="Stacks"), "feat", f"Enh: Y r{r}")
        self.assertEqual(pool.total({"PRR"}, ctx()).total, 20)

    def test_different_fields_do_not_fuse(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (3,)), "feat", "A")
        pool.add(eff("Hitpoints", "Feat", (4,)), "feat", "B")                # montant
        pool.add(eff("Hitpoints", "Insightful", (3,)), "feat", "C")          # bonus
        pool.add(eff("Hitpoints", "Feat", (3,), items=["All"]), "feat", "D")  # item
        pool.add(eff("Hitpoints", "Feat", (3,), value="x"), "feat", "E")     # value
        pool.add(eff("Hitpoints", "Feat", (3,), percent=True), "feat", "F")  # percent
        pool.add(eff("Hitpoints", "Feat", (3,), reqs=only(stance("S"))), "feat", "G")  # reqs
        pool.add(eff("Hitpoints", "Feat", (3,), display="n"), "feat", "H")   # display
        self.assertEqual(len(pool), 8)

    def test_unique_never_merged(self):
        pool = Pool()
        for i in range(3):
            pool.add(eff("MeleePower", "Unique", (5,), display="Same"), "feat", f"S{i}")
        self.assertEqual(len(pool), 3)
        bd = pool.total({"MeleePower"}, ctx())
        self.assertEqual(bd.total, 15)
        self.assertTrue(all(c["stacks"] == 1 for c in bd.contributions))

    def test_item_effect_without_display_gets_source_as_display(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Enhancement", (5,)), "item", "Item: Ring A")
        self.assertEqual(pool.entries[0].effect["display"], "Item: Ring A")

    def test_two_items_same_effect_do_not_fuse_and_compete(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Enhancement", (5,)), "item", "Item: Ring A")
        pool.add(eff("Hitpoints", "Enhancement", (5,)), "item", "Item: Ring B")
        self.assertEqual(len(pool), 2)
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 5)

    def test_same_item_twice_with_explicit_display_fuses_and_adds(self):
        """Piège §4.4 : un DisplayName explicite empêche le suffixe et les deux exemplaires s'additionnent."""
        pool = Pool()
        pool.add(eff("Hitpoints", "Enhancement", (5,), display="Named"), "item", "Item: Ring A")
        pool.add(eff("Hitpoints", "Enhancement", (5,), display="Named"), "item", "Item: Ring B")
        self.assertEqual(len(pool), 1)
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 10)

    def test_ring_with_trailing_space_competes(self):
        """Le suffixe d'espace (posé par gear.py sur Ring2/Weapon2) évite la fusion."""
        pool = Pool()
        pool.add(eff("Hitpoints", "Enhancement", (5,)), "item", "Item: Ring")
        pool.add(eff("Hitpoints", "Enhancement", (5,)), "item", "Item: Ring ")
        self.assertEqual(len(pool), 2)
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 5)

    def test_no_fusion_across_lists(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (5,), display="same"), "feat", "A")
        pool.add(eff("Hitpoints", "Feat", (5,), display="same"), "other", "B")
        pool.add(eff("Hitpoints", "Feat", (5,), display="same", as_item=True), "feat", "C")
        self.assertEqual(len(pool), 3)

    def test_fusion_keeps_all_sources(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (1,)), "feat", "Enh: X r1")
        pool.add(eff("Hitpoints", "Feat", (1,)), "feat", "Enh: X r2")
        row = pool.total({"Hitpoints"}, ctx()).contributions[0]
        self.assertEqual(row["source"], "Enh: X r1")
        self.assertEqual(row["sources"], ["Enh: X r1", "Enh: X r2"])

    def test_fused_percent_effects_stack(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (200,)), "feat", "Base")
        pool.add(eff("Hitpoints", "Stacking", (5,), percent=True, display="Lore"), "feat", "a")
        pool.add(eff("Hitpoints", "Stacking", (5,), percent=True, display="Lore"), "feat", "b")
        self.assertEqual(pool.total({"Hitpoints"}, ctx()).total, 220)


class TestAmountsInsideTotal(unittest.TestCase):
    def test_total_level_and_stacks_in_total(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", tuple(range(3, 43)), atype="TotalLevel", display="Toughness"),
                 "feat", "Feat: Toughness")
        self.assertEqual(pool.total({"Hitpoints"}, ctx(total_level=36)).total, 38)

    def test_ability_mod_effects_follow_ctx_totals(self):
        pool = Pool()
        pool.add(eff("ACBonus", "Centered", (), atype="AbilityMod", stack_source="Wisdom", as_item=True,
                     reqs=only(stance("Centered"))), "feat", "Enh: Centered")
        c = ctx(stances={"Centered"}, abilities_total={"Wisdom": 30})
        self.assertEqual(pool.total({"ACBonus"}, c).total, 10)
        self.assertEqual(pool.total({"ACBonus"}, ctx(abilities_total={"Wisdom": 30})).total, 0)

    def test_set_bonus_count_percent_effect(self):
        pool = Pool()
        pool.add(eff("SpellPoints", "Feat", (1000,)), "feat", "Base")
        pool.add(eff("SpellPoints", "Legendary", (0, 0, 5, 6, 7), atype="SetBonusCount", stack_source="Dominion",
                     percent=True, as_item=True), "feat", "Set")
        self.assertEqual(pool.total({"SpellPoints"}, ctx(set_counts={"Dominion": 3})).total, 1060)


class TestScenarios(unittest.TestCase):
    """Assemblages réalistes de plusieurs règles à la fois."""

    def test_hitpoints_like_build(self):
        pool = Pool()
        pool.add(eff("Hitpoints", "Feat", (30,)), "feat", "Feat: Heroic Durability")
        pool.add(eff("Hitpoints", "Feat", tuple(range(3, 43)), atype="TotalLevel", display="Toughness"),
                 "feat", "Feat: Toughness")
        pool.add(eff("Hitpoints", "Vitality", (40,)), "item", "Item: Helm")
        pool.add(eff("Hitpoints", "Vitality", (53,)), "item", "Item: Cloak")
        pool.add(eff("Hitpoints", "Legendary", (10,), percent=True), "item", "Item: Ring")
        pool.add(eff("Hitpoints", "Temporary", (100,)), "item", "Buff: Heroism+")
        bd = pool.total({"Hitpoints"}, ctx(total_level=36), base_extra=200)
        base = 200 + 30 + 38 + 53
        self.assertEqual(bd.base, base)
        self.assertEqual(bd.total, base + int(base * 10 / 100 + 0.5) + 100)

    def test_penalty_always_applies(self):
        pool = Pool()
        pool.add(eff("PRR", "Armor", (30,)), "item", "Item: Armor")
        pool.add(eff("PRR", "Penalty", (-10,)), "item", "Debuff A")
        pool.add(eff("PRR", "Penalty", (-10,)), "item", "Debuff B")
        self.assertEqual(pool.total({"PRR"}, ctx()).total, 10)

    def test_spell_power_all_competes_with_element(self):
        fire = lambda e: any(i in ("Fire", "All") for i in e["items"])
        cold = lambda e: any(i in ("Cold", "All") for i in e["items"])
        pool = Pool()
        pool.add(eff("SpellPower", "Enhancement", (30,), items=["All"]), "item", "Item: A")
        pool.add(eff("SpellPower", "Enhancement", (20,), items=["Fire"]), "item", "Item: B")
        pool.add(eff("SpellPower", "Enhancement", (45,), items=["Cold"]), "item", "Item: C")
        self.assertEqual(pool.total({"SpellPower"}, ctx(), fire).total, 30)    # 30 bat 20
        self.assertEqual(pool.total({"SpellPower"}, ctx(), cold).total, 45)

    def test_multi_type_effect_with_conditions_routed_per_type(self):
        pool = Pool()
        pool.add(eff(("MeleePower", "RangedPower"), "Insightful", (10,), reqs=only(stance("Rage"))),
                 "item", "Item: Gloves")
        self.assertEqual(pool.total({"MeleePower"}, ctx(stances={"Rage"})).total, 10)
        self.assertEqual(pool.total({"RangedPower"}, ctx()).total, 0)


class TestFallbackBonusFile(unittest.TestCase):
    def test_cache_file_overrides_builtin_table(self):
        import json
        import tempfile
        from pathlib import Path
        old_root = fx.ROOT
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "data" / "cache"
            cache.mkdir(parents=True)
            (cache / "bonustypes.json").write_text(json.dumps({"Enhancement": "always", "Zed": "highest"}),
                                                   encoding="utf-8")
            try:
                fx.ROOT = Path(tmp)
                fx.reset_bonus_cache()
                self.assertEqual(fx.bonus_mode("Enhancement"), "always")
                self.assertEqual(fx.bonus_mode("Zed"), "highest")
                self.assertEqual(fx.bonus_mode("Insightful"), "always")      # absent du fichier : inconnu
            finally:
                fx.ROOT = old_root
                fx.reset_bonus_cache()
        self.assertEqual(fx.bonus_mode("Enhancement"), "highest")

    def test_broken_cache_file_falls_back_to_builtin(self):
        import tempfile
        from pathlib import Path
        old_root = fx.ROOT
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "data" / "cache"
            cache.mkdir(parents=True)
            (cache / "bonustypes.json").write_text("{not json", encoding="utf-8")
            try:
                fx.ROOT = Path(tmp)
                fx.reset_bonus_cache()
                self.assertEqual(fx.bonus_mode("Enhancement"), "highest")
            finally:
                fx.ROOT = old_root
                fx.reset_bonus_cache()


class TestCorrectionsRequirements(unittest.TestCase):
    """Corrections de relecture : paires d'armes, alignement entier, emplacement de la source."""

    def weapons(self, main=None, off=None):
        mk = lambda t: {"type": t, "groups": set()} if t else None
        return ctx(weapon_main=mk(main), weapon_off=mk(off))

    def test_weapon_pair_needs_both_hands(self):
        both = req("WeaponTypesEquipped", "Rapier", "Rapier")
        self.assertTrue(requirement_met(both, self.weapons("Rapier", "Rapier")))
        self.assertFalse(requirement_met(both, self.weapons("Rapier", None)))      # un seul Rapier
        self.assertFalse(requirement_met(both, self.weapons("Rapier", "Orb")))
        self.assertFalse(requirement_met(both, self.weapons(None, "Rapier")))

    def test_weapon_pair_is_ordered(self):
        pair = req("WeaponTypesEquipped", "Dagger", "Kukri")
        self.assertTrue(requirement_met(pair, self.weapons("Dagger", "Kukri")))
        self.assertFalse(requirement_met(pair, self.weapons("Kukri", "Dagger")))

    def test_single_weapon_item_keeps_or_over_hands(self):
        one = req("WeaponTypesEquipped", "Rapier")
        self.assertTrue(requirement_met(one, self.weapons("Rapier", None)))
        self.assertTrue(requirement_met(one, self.weapons(None, "Rapier")))
        self.assertFalse(requirement_met(one, self.weapons("Dagger", "Orb")))

    def test_alignment_type_full_name_or_word(self):
        neutral = req("AlignmentType", "True Neutral")
        self.assertTrue(requirement_met(neutral, ctx(alignment="True Neutral")))
        self.assertTrue(requirement_met(neutral, ctx(alignment="true neutral")))
        self.assertFalse(requirement_met(neutral, ctx(alignment="Lawful Good")))
        self.assertTrue(requirement_met(req("AlignmentType", "Good"), ctx(alignment="Lawful Good")))
        self.assertFalse(requirement_met(req("AlignmentType", "Good"), ctx(alignment="")))

    def pool_with(self, slot):
        pool = Pool()
        slot_req = only(req("ItemSlot", "Weapon2"))
        pool.add(eff("Weapon_BaseDamage", "Enhancement", (2.0,), reqs=slot_req), "item", "Item: Better Offhanded", slot=slot)
        return pool

    def test_item_slot_uses_the_slot_of_the_source(self):
        both = {"Weapon1": {"item": "A"}, "Weapon2": {"item": "B"}}
        c = ctx(slots=both)
        self.assertEqual(self.pool_with("Weapon1").total({"Weapon_BaseDamage"}, c).total, 0.0)   # objet en Weapon1
        self.assertEqual(self.pool_with("Weapon2").total({"Weapon_BaseDamage"}, c).total, 2.0)
        self.assertIsNone(c.current_slot)                                   # restauré après l'évaluation

    def test_item_slot_without_slot_falls_back_to_occupied(self):
        c = ctx(slots={"Weapon2": {"item": "B"}})
        self.assertEqual(self.pool_with(None).total({"Weapon_BaseDamage"}, c).total, 2.0)

    def test_same_effect_in_two_slots_is_not_fused(self):
        pool = Pool()
        e = eff("MeleePower", "Enhancement", (3.0,), reqs=only(req("ItemSlot", "Weapon1")))
        pool.add(e, "item", "Item: Ring", slot="Weapon1")
        pool.add(e, "item", "Item: Ring", slot="Weapon2")
        self.assertEqual(len(pool), 2)



class TestStanceNames(unittest.TestCase):
    """Round 7 (WP1): which stances an effect depends on."""

    def test_direct_and_one_of_stance_requirements(self):
        reqs = {"all": [stance("Rage"), req("Level", value=5)], "one_of": [[stance("Wind Stance"), stance("Fire Stance")]], "none_of": [[stance("Reaper")]]}
        self.assertEqual(fx.stance_names(reqs), {"Rage", "Wind Stance", "Fire Stance"})      # none_of stances must be OFF: not returned

    def test_empty_and_slider_requirements(self):
        self.assertEqual(fx.stance_names(None), set())
        self.assertEqual(fx.stance_names({"all": [], "one_of": [], "none_of": []}), set())
        self.assertEqual(fx.stance_names({"all": [stance("50% Slider")], "one_of": [], "none_of": []}), set())     # a slider, not a stance


class TestExportedEffectTypes(unittest.TestCase):
    """The round-7 sheet exports and the effect types they read (design 5.1)."""

    def test_table_names_known_sheet_keys_and_a_total_works_on_each(self):
        self.assertGreaterEqual(len(fx.EXPORTED_EFFECT_TYPES), 30)
        for type_, key in fx.EXPORTED_EFFECT_TYPES.items():
            self.assertTrue(type_ and key, type_)
            pool = Pool()
            pool.add(eff(type_, "Feat", (2.0,)), "feat", "Feat: X")
            self.assertEqual(pool.total({type_}, Context()).total, 2.0, type_)

    def test_every_listed_type_exists_in_the_data(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent.parent
        if not (root / "data" / "cache" / "meta.json").exists():
            self.skipTest("cache absent")
        from ddoengine import cache
        data = cache.load()
        seen = set()
        items = [i for t in data.trees.values() for i in t.get("items") or ()]
        selections = [x for i in items for x in i.get("selections") or ()]
        for source in (data.feats.values(), items, selections, data.items.values()):
            for obj in source:
                for e in obj.get("effects") or ():
                    seen.update(e.get("types") or ())
        missing = sorted(t for t in fx.EXPORTED_EFFECT_TYPES if t not in seen)
        self.assertEqual(missing, [])


class TestStanceCase(unittest.TestCase):
    def test_stance_requirement_ignores_case(self):
        """Engine loop 136: Mechanic: Sniper spells its stance item 'longbow'; a Longbow stance must still satisfy it."""
        self.assertTrue(requirement_met(stance("longbow"), ctx(stances={"Longbow"})))
        self.assertTrue(requirement_met(stance("Longbow"), ctx(stances={"longbow"})))
        self.assertFalse(requirement_met(stance("longbow"), ctx(stances={"Shortbow"})))


if __name__ == "__main__":
    unittest.main()
