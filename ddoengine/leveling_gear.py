"""Leveling gear policies (solo-leveling QoL v1, work item W-B1/2; design ``src#maint-leveling-qol`` section 3.4).

A snapshot of a build at level L needs an explicit gear assumption, printed in every output. v1 has three policies:

* ``none``    nothing worn. An honest floor (evidence E that it is a floor), the default for a first life and for F2P.
* ``cannith`` the Cannith Crafted skeletons of the cache with the level-scaled affixes (+3 at L=4, +6 at 12, +9 at 20, +13
              at 30 on an ability affix, formula E from ``augments[...]['level_values']``), plus armour, shield and weapons
              (see below). A CEILING for accessories, not a typical kit: a bound shard needs crafting level 10 x ML.
* ``own``     the build's own items whose ``min_level`` is at most L (E for wearability). Excluded from objectives.

* ``kit``     (round 7) the band set of the gear-set proposer, read from ``data/gearsets/leveling-<engine>.json`` (written by the
              integration step; absent files are tolerated: the plan falls back to ``cannith`` and says so in ``fallback``). REPORT
              ONLY: the par curves are fitted under ``cannith``, so a score under ``kit`` carries the flag ``par_gear_mismatch``.

Round 7 changes (``src#maint-notes-leveling-snapshot`` / ``src#maint-notes-gear`` have the measurements): the Cannith kit puts up to three affixes per
skeleton (Prefix, Suffix, Extra; the Extra slot only from ML 10, wiki) chosen by a role priority list with a stacking rule, on two rings,
armour and shield; the weapon is the best REAL plain item of its type at the level (the ``WEAPON_PLUS`` placeholder is gone); the
crafting level of the affixes and of an unbound ML shard (+50) is reported.

Round 8 (audit M1 / LV-01 / CAST-8 / CAST-10, 2026-11-29): a build whose gear text gives no weapon (49 of the 125 KB builds) no longer fights
bare-handed. ``weapon_family(engine)`` gives the engine's own weapon family (``damage`` PARAMS ``missing_weapon_types`` for the main type, a second
weapon for TWF, the shield and armour of ``gearsets.REFERENCE_BUILDS``), it is worn with the normal ``WEAPON_PLUS(level)`` enhancement and the plan
carries the flag ``weapon_imputed`` (``GearPlan.flags``, ``weapon_imputed`` in ``to_dict``). Casters and healers get an implement whatever their gear
text says: the Cannith Orb in the off hand (Spell Casting Implement = the level, Insightful Spell Power, Spell Focus Mastery on it) or, for a
two-handed main hand or a shield-keeping engine, a synthetic main-hand implement (``implement_weapon``: Implement bonus = the item's minimum level,
wiki Cannith Crafting, and the Potency value of the level). The caster priority lists lose ``@A2`` / ``@A2+`` (no Insightful Strength on a Wizard's
bracers) and an arcane-majority caster never wears Heavy armour. Evidence letters in ``PARAMS``; measurements in ``src#maint-notes-leveling-snapshot``.

Weapons. No Cannith weapon skeleton exists in the cache (0 of 8887 items). The weapon slot gets the build's final weapon TYPE as a
plain base item (the base dice and [W] of the plainest real item of that type) with a flat enhancement bonus ``WEAPON_PLUS(L)``
[D placeholder]. The item is synthetic; it is added to the resolved gear through ``gear._apply_item`` (a private helper, see the
W-F edit list in ``src#maint-notes-leveling-snapshot``) instead of ``build.raw['embedded_items']``, because an embedded item makes
``stats.resolve_gear`` rebuild the 8887-item name index on every call (0.2 s) and thrash ``gear._INDEX_CACHE``.
The gear is therefore returned as a ``GearResult`` to pass to ``stats.compute(build, scenario, gear=plan.gear)``; the same text
without the weapons is also kept in ``plan.text`` (what ``build.gear_text`` gets).

Public API: ``POLICIES``, ``WEAPON_PLUS(level)``, ``cannith_value(level, ability)``, ``crafting_level_required(level)``,
``ability_priority(build)``, ``own_gear_text(build, level)``, ``plan(build, level, policy, ...) -> GearPlan``, ``add_item``.
Every constant carries ``# [E|M|C|D] source, date`` (letters as in ``src#maint-leveling-qol`` and ``ddoengine/CONTRACT.md``).
"""
from __future__ import annotations

import copy
import dataclasses
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
GEARSETS_DIR = ROOT / "data" / "gearsets"        # round 7 (design 4.4): leveling-<engine>.json written by the integration step
POLICIES = ("none", "cannith", "own", "kit")     # [D] v1 scope 2026-11-07 none/cannith/own; ``kit`` added in round 7 (design 4.4), report only
CRAFTING_LEVEL_PER_ML = 10                       # [M] ddowiki Cannith Crafting, copy 2026-03-06 in data/wiki: bound shard needs crafting level 10 x ML
CRAFT_SLOWDOWN_ML = 23                           # [M] same page: progression slows after about ML 23 (printed, not modelled)
CANNITH_ARMOR_ENHANCEMENT = "Cannith Armor Enhancement"   # [E] cache augment, ChooseLevel table of 40 values, 2026-11-07
CANNITH_ITEM_PREFIX = "Cannith Crafted "         # [E] cache item names (20 skeletons), 2026-11-07
CRAFT_UNBOUND_ML_PLUS = 50                       # [M] wiki Cannith Crafting (copy 2026-03-06): an unbound Minimum Level shard needs 10 x ML + 50
CRAFT_UNBOUND_AFFIX_PLUS = 150                   # [M] same page: an unbound scaling or non-scaling enchantment shard adds +150
CRAFT_INSIGHTFUL_PLUS = 175                      # [M] same page: the Insightful version adds +175 (+325 for unbound and insightful)
CRAFT_MAX_LEVEL = 400                            # [M] same page: "the maximum crafting level is 400"
CRAFT_EXTRA_SLOT_MIN_ML = 10                     # [M] same page: a Mark of House Cannith adds the third (Extra) slot, not on items under ML 10
CRAFT_NONSCALING_DEFAULT = 250                   # [M] same page: most non-scaling enchantments are crafting level 250
CRAFT_RING_COPIES = 2                            # [E] two ring slots (Ring1, Ring2)
UNKNOWN_WEAPON_NOTE = "weapon_type_unknown"      # printed when the build gives no weapon to copy the type from
PLAIN_MAX_BUFFS = 1                              # [E] a "plain" real weapon carries at most one buff, a WeaponEnchantment (cache scan 2026-11-07)
PLAIN_FREE_BUFFS = ("Returning",)                # [E] cache scan 2026-11-29: every Throwing Dagger carries Returning, a buff with no damage term; not counted as a buff
IMPUTED_WEAPON_FLAG = "weapon_imputed"           # [D] plan flag: the build's gear text gave no weapon, the engine's weapon family was worn instead
CASTER_FAMILIES = ("caster", "healer")           # [D] ``affix_family`` values whose engines fight with spells: they get an implement
CASTER_DEFAULT_IMPLEMENT = "Club"                # [D] one-handed base of the cache's sceptres ('Alchemical Sceptre' is a Club); used when no readable caster weapon
CASTER_IMPLEMENT_TYPES = ("Club", "Quarterstaff")  # [D] reference mains of the caster engines (gearsets.REFERENCE_BUILDS) that are real implement bases; others fall back
SHIELD_CASTER_ENGINES = ("healer",)              # [D] engines that keep a shield and carry the implement in the main hand; the other casters take an Orb off hand
ORB_ENHANCEMENT = "Cannith Orb Enhancement"      # [E] cache augment of the Cannith Orb (SaveBonus and EnergyResistance of bonus type Orb, ``level_values``)
IMPLEMENT_AUGMENT = "Cannith Spell Casting Implement"   # [E] cache augment of the Cannith Orb: SpellPower, bonus type Implement, ``level_values`` per level
_LAUNCHER_HINTS = ("bow", "crossbow", "dart", "throwing", "shuriken")   # [D] weapon types a caster does not cast through

#: Reference affix set [D, own judgement, 2026-11-07; the design only fixes the scaling, ``engine.md`` 1.3 used belt Strength and
#: Constitution, ring Constitution, bracers Strength, necklace Constitution]: for each ability, where its Enhancement affix and its
#: Insightful affix sit. One Enhancement affix per ability is enough (same-type bonuses do not stack), the Insightful one stacks.
#: (slot, field, augment name); every name was checked against ``augments[name]['type']`` in the cache, 2026-11-07.
ABILITY_AFFIXES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "Strength": (("Bracers", "Prefix", "Strength"), ("Belt", "Extra", "Insightful Strength")),
    "Constitution": (("Necklace", "Prefix", "Constitution"), ("Ring", "Extra", "Insightful Constitution")),
    "Dexterity": (("Boots", "Prefix", "Dexterity"), ("Gloves", "Extra", "Insightful Dexterity")),
    "Intelligence": (("Goggles", "Prefix", "Intelligence"), ("Cloak", "Extra", "Insightful Intelligence")),
    "Wisdom": (("Helmet", "Prefix", "Wisdom"), ("Helmet", "Extra", "Insightful Wisdom")),
    "Charisma": (("Cloak", "Prefix", "Charisma"), ("Necklace", "Extra", "Insightful Charisma")),
}
ABILITY_ORDER = ("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma")
DEFAULT_ABILITY_COUNT = 3                        # [D] the three highest abilities of the final build get affixes, plus Constitution

_SHIELD_ITEMS = {"Buckler": "Cannith Crafted Buckler", "Small Shield": "Cannith Crafted Small Shield",
                 "Large Shield": "Cannith Crafted Large Shield", "Tower Shield": "Cannith Crafted Tower Shield",
                 "Orb": "Cannith Crafted Orb"}   # [E] the 5 off-hand skeletons of the cache
_ARMOR_ITEMS = {"Light": "Cannith Crafted Light Armor", "Medium": "Cannith Crafted Medium Armor",
                "Heavy": "Cannith Crafted Heavy Armor", "Cloth": "Cannith Crafted Robe",
                "Docent": "Cannith Crafted Docent"}   # [E] cache; Docent is for Warforged / Bladeforged (item Requirements)
_ACCESSORY_SLOTS = ("Ring", "Belt", "Bracers", "Necklace", "Helmet", "Cloak", "Gloves", "Goggles", "Boots", "Trinket")
_ARCANE = ("Wizard", "Sorcerer", "Warlock", "Bard", "Artificer")

#: Slot order of the multi-affix assignment (an affix goes to the first free (slot, field) where it is legal). Rings come twice (two
#: ring slots); armour and shield carry affixes too (their ``Cannith Armor / Shield Prefix / Suffix / Extra`` types). [D] own judgement.
AFFIX_SLOT_ORDER = ("Gloves", "Belt", "Boots", "Bracers", "Goggles", "Helmet", "Cloak", "Necklace", "Ring", "Ring2", "Trinket", "Armor", "Shield")
AFFIX_FIELDS = ("Prefix", "Suffix", "Extra")

#: Role priority of the affixes, best first, per engine kind. ``@A<i>`` is the i-th ability of ``ability_priority(build)`` (Enhancement),
#: ``@A<i>+`` the same ability's Insightful affix. Every name was checked against the augment table (``test_leveling_gear``). A name
#: that is not legal on a slot is skipped, a name whose bonus (type, item, bonus type) is already worn is skipped (same-type bonuses do
#: not stack, the stacking rule of ``data.bonus_rule``). [D] own judgement, round 7; the order puts the engine's damage terms first
#: (Doublestrike, Alacrity, Seeker, Accuracy, Deadly / Doubleshot / Potency, Spell Power) then HP, AC, PRR / MRR, saves.
AFFIX_PRIORITY = {
    "melee": ("@A0", "Doublestrike", "Melee Alacrity", "@A0+", "Seeker", "Accuracy", "Deadly", "Constitution", "Insightful Constitution", "@A1",
              "Insightful Dodge", "Dodge", "False Life", "Sheltering", "Natural Armor", "Fortification", "Combat Mastery", "Armor Piercing",
              "Insightful Physical Sheltering", "Insightful Magical Sheltering", "Spell Resistance", "Fortitude", "Reflex", "Will",
              "Resistance", "@A1+", "@A2", "@A2+", "Parrying", "Insightful Combat Mastery", "Vitality"),
    "ranged": ("@A0", "Doubleshot", "Ranged Alacrity", "@A0+", "Seeker", "Accuracy", "Deadly", "Constitution", "Insightful Constitution",
               "@A1", "Insightful Dodge", "Dodge", "False Life", "Sheltering", "Natural Armor", "Fortification", "Armor Piercing",
               "Insightful Physical Sheltering", "Insightful Magical Sheltering", "Spell Resistance", "Fortitude", "Reflex", "Will",
               "Resistance", "@A1+", "@A2", "@A2+", "Vitality"),
    "caster": ("@A0", "Potency", "Insightful Spell Power", "@A0+", "Spell Lore", "Spell Focus Mastery", "Insightful Spell Focus Mastery",
               "Spell Penetration", "Constitution", "Insightful Constitution", "Wizardry", "@A1", "False Life", "Sheltering", "Natural Armor",
               "Dodge", "Spell Saves", "Fortification", "Insightful Spell Penetration", "Insightful Magical Sheltering",
               "Insightful Physical Sheltering", "Spell Resistance", "Fortitude", "Reflex", "Will", "Resistance", "@A1+", "Vitality"),
    "tank": ("Sheltering", "Constitution", "Natural Armor", "@A0", "Insightful Constitution", "Dodge", "False Life", "Fortification",
             "Combat Mastery", "Insightful Physical Sheltering", "Insightful Magical Sheltering", "Fortitude", "Reflex", "Will", "Resistance",
             "Spell Resistance", "Insightful Combat Mastery", "Insightful Dodge", "@A0+", "@A1", "Vitality", "Parrying"),
    "healer": ("@A0", "Healing Amplification", "Potency", "Insightful Spell Power", "Constitution", "Sheltering", "Insightful Constitution", "@A0+",
               "Natural Armor", "False Life", "Dodge", "Spell Saves", "Fortification", "Insightful Physical Sheltering",
               "Insightful Magical Sheltering", "Fortitude", "Reflex", "Will", "Resistance", "Spell Resistance", "@A1", "@A1+", "Vitality"),
}
#: Round 8 (audit CAST-10): the caster and healer families have no ``@A2`` / ``@A2+`` token. A pure Wizard's third-ranked ability is a dump
#: stat (Strength 8 wins the tie on ``ABILITY_ORDER``), so the old lists put Insightful Strength on its bracers. The casting stat (``@A0``),
#: Constitution (``@A1`` / explicit) and the spell terms are what a caster's Extra slots are for. [D] own judgement, 2026-11-29.
#: Engine -> affix family: ``damage.ENGINES[engine]["kind"]`` except the two role engines. [D]
ENGINE_AFFIX_FAMILY = {"tank": "tank", "healer": "healer"}

# Crafting level of an enchantment shard (wiki Cannith Crafting, "Scaling Enchantment Groups", copy 2026-03-06) [M]; the mapping of data
# names onto the wiki's group lists is own judgement [D].
_SKILL_AFFIXES = frozenset(("Balance", "Bluff", "Concentration", "Diplomacy", "Disable Device", "Haggle", "Heal", "Hide", "Intimidate", "Jump",
                            "Listen", "Move Silently", "Open Lock", "Perform", "Repair", "Search", "Spellsight", "Spot", "Swim", "Tumble"))
_GROUP1 = frozenset(("Disease Ward", "Diversion", "False Life", "Fortification", "Fortitude", "Reflex", "Will", "Poison Ward", "Incite",
                     "Wizardry", "Enchantment Resistance", "Illusion Resistance")) | _SKILL_AFFIXES
_GROUP2 = frozenset(("Accuracy", "Armor Piercing", "Deadly", "Dodge", "Healing Amplification", "Negative Healing Amplification",
                     "Repair Amplification", "Parrying", "Seeker", "Shatter", "Sheltering", "Magical Sheltering", "Physical Sheltering",
                     "Shield Bash", "Spell Focus Mastery", "Spell Penetration", "Spell Power", "Spell Resistance", "Stunning", "Tendon Slice",
                     "Vertigo", "Combustion", "Corrosion", "Devotion", "Glaciation", "Impulse", "Magnetism", "Nullification", "Radiance",
                     "Reconstruction", "Resonance"))
_GROUP3 = frozenset(("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma", "Assassinate", "Combat Mastery",
                     "Doubleshot", "Doublestrike", "Melee Alacrity", "Ranged Alacrity", "Potency", "Resistance", "Riposte", "Spell Saves",
                     "Vampirism", "Vitality"))
_GROUP_CL = {1: 1, 2: 50, 3: 100}               # [M] wiki: minimum crafting level of group 1 / 2 / 3

#: Round 7 constants with evidence letters (design 1.3.1): ``PARAMS[name] = {"value", "evidence" (E exact rule, M measured, C community, D
#: hypothesis), "source"}``; every D entry has a ``PARAM_RANGES`` entry (a ``(lo, hi)`` interval a sweep may visit, or a description
#: of an ordering that is a judgement and not a number). No value here is fitted to a claim.
PARAMS = {
    "crafting_level_per_ml": {"value": CRAFTING_LEVEL_PER_ML, "evidence": "M", "source": "ddowiki Cannith Crafting (data/wiki copy 2026-03-06): ML shard difficulty 10 x ML"},
    "craft_unbound_ml_plus": {"value": CRAFT_UNBOUND_ML_PLUS, "evidence": "M", "source": "same page: unbound ML shard 10 x ML + 50"},
    "craft_unbound_affix_plus": {"value": CRAFT_UNBOUND_AFFIX_PLUS, "evidence": "M", "source": "same page: unbound enchantment +150"},
    "craft_insightful_plus": {"value": CRAFT_INSIGHTFUL_PLUS, "evidence": "M", "source": "same page: Insightful +175"},
    "craft_max_level": {"value": CRAFT_MAX_LEVEL, "evidence": "M", "source": "same page: maximum crafting level 400"},
    "craft_extra_slot_min_ml": {"value": CRAFT_EXTRA_SLOT_MIN_ML, "evidence": "M", "source": "same page: Extra slot (Mark of House Cannith) not under ML 10"},
    "craft_nonscaling_default": {"value": CRAFT_NONSCALING_DEFAULT, "evidence": "M", "source": "same page: most non-scaling enchantments are crafting level 250"},
    "craft_ring_copies": {"value": CRAFT_RING_COPIES, "evidence": "E", "source": "two ring slots (gear.PHYSICAL_SLOTS)"},
    "plain_max_buffs": {"value": PLAIN_MAX_BUFFS, "evidence": "E", "source": "cache scan 2026-11-07: a plain real weapon has at most one WeaponEnchantment buff"},
    "ability_count": {"value": DEFAULT_ABILITY_COUNT, "evidence": "D", "source": "own judgement 2026-11-07: the three highest abilities plus Constitution"},
    "affix_priority": {"value": "AFFIX_PRIORITY", "evidence": "D", "source": "own judgement, round 7: damage terms first, then HP, AC, PRR / MRR, saves"},
    "affix_slot_order": {"value": AFFIX_SLOT_ORDER, "evidence": "D", "source": "own judgement, round 7: first free (slot, field) where the affix is legal"},
    "affix_group_names": {"value": "_GROUP1/_GROUP2/_GROUP3", "evidence": "D", "source": "own mapping of data affix names onto the wiki group lists (M)"},
    # --- round 8 (audit M1 / LV-01 / CAST-8 / CAST-10)
    "plain_free_buffs": {"value": PLAIN_FREE_BUFFS, "evidence": "E", "source": "cache scan 2026-11-29: every Throwing Dagger carries Returning (no damage term), so no thrower item was 'plain'"},
    "weapon_family_source": {"value": "damage.PARAMS missing_weapon_types + gearsets.REFERENCE_BUILDS", "evidence": "D",
                             "source": "audit M1 / LV-01 2026-11-29: a build with no readable weapon wears its engine's own weapon family (main type, TWF second weapon, shield, armour) instead of nothing"},
    "imputed_generic_plus": {"value": "WEAPON_PLUS(level)", "evidence": "D",
                             "source": "an imputed weapon whose type has no plain item at the level gets the level's best plain enhancement over every type (E, cache scan) instead of +0"},
    "caster_default_implement": {"value": CASTER_DEFAULT_IMPLEMENT, "evidence": "D",
                                 "source": "audit CAST-8: one-handed base of the cache's sceptres ('Alchemical Sceptre' is a Club); Orb off hand carries the implement"},
    "caster_implement_types": {"value": CASTER_IMPLEMENT_TYPES, "evidence": "D",
                               "source": "reference mains of gearsets.REFERENCE_BUILDS that are implement bases (Club, Quarterstaff); other reference mains (Longsword, Dwarven Axe) are build-specific"},
    "shield_caster_engines": {"value": SHIELD_CASTER_ENGINES, "evidence": "D",
                              "source": "the healer reference build wears a Tower Shield (gearsets.REFERENCE_BUILDS); it keeps it and carries the implement in the main hand"},
    "implement_bonus_is_ml": {"value": "implement bonus = item minimum level", "evidence": "E",
                              "source": "src#wiki-Cannith_Crafting l.484 and l.1130: a spell shard on a weapon or shield gives an Implement bonus equal to the item's minimum level; "
                                        "the Orb's Cannith Spell Casting Implement augment table is indexed by level (cache)"},
    "implement_potency": {"value": "augments['Potency'].level_values[level - 1]", "evidence": "E",
                          "source": "cache augment table of Potency (SpellPower, Equipment); wiki l.484 lists Potency as a weapon spell effect; used on the synthetic main-hand implement only"},
    "caster_affix_no_third_ability": {"value": "no @A2 / @A2+ in the caster and healer priority lists", "evidence": "D",
                                      "source": "audit CAST-10: the third-ranked ability of a pure caster is a dump stat (Strength 8 wins the ABILITY_ORDER tie)"},
}
PARAM_RANGES = {
    "ability_count": (2, 4),
    "affix_priority": "an ordering (judgement, not swept): compare with the gear-set proposer's own optimum, never tune on a claim",
    "affix_slot_order": "an ordering (judgement, not swept): changes which slot carries an affix, not which affixes are worn",
    "affix_group_names": "a name mapping (judgement): only changes the reported crafting level, never a sheet value",
    "weapon_family_source": "a table choice (judgement): the types are the engine's own tables, nothing is swept",
    "imputed_generic_plus": "a rule choice (judgement): the alternative is the type's own plain plus, which is +0 below ML 8 for most types",
    "caster_default_implement": "a type choice (judgement): any one-handed plain base gives the same implement bonus, only the base dice differ",
    "caster_implement_types": "a type choice (judgement)",
    "shield_caster_engines": "an engine list (judgement): moving an engine out swaps its shield for the Orb",
    "caster_affix_no_third_ability": "a list choice (judgement): the casting stat and Constitution are kept",
}


def affix_crafting_level(name: str, *, unbound: bool = False) -> int:
    """Crafting level needed for the shard of the affix ``name`` (wiki Cannith Crafting [M], name -> group mapping [D]).

    Group 1 / 2 / 3 start at 1 / 50 / 100; Natural Armor is 175 and the critical Spell Lore 150 (the two exceptions of the page); a name
    outside every list is a non-scaling enchantment (250). Insightful adds 175, unbound adds 150."""
    base_name = name[len("Insightful "):] if name.startswith("Insightful ") else name
    insightful = base_name != name
    if base_name == "Natural Armor":
        base = 175
    elif base_name == "Spell Lore":
        base = 150
    elif base_name.endswith(" Resistance") and base_name not in _GROUP2 | _GROUP3 or base_name in _GROUP1:
        base = _GROUP_CL[1]
    elif base_name in _GROUP2 or base_name.endswith(" Absorption") or base_name.endswith(" Focus"):
        base = _GROUP_CL[2]
    elif base_name in _GROUP3:
        base = _GROUP_CL[3]
    else:
        base = CRAFT_NONSCALING_DEFAULT
    if base == _GROUP_CL[1] and (insightful or unbound):
        base = 0       # the wiki table gives Group 1 as 150 / 175 / 325, the increment alone (the base 1 is not added)
    return base + (CRAFT_INSIGHTFUL_PLUS if insightful else 0) + (CRAFT_UNBOUND_AFFIX_PLUS if unbound else 0)


# --------------------------------------------------------------------------- tables

def _data(data=None):
    if data is not None:
        return data
    from . import cache
    return cache.load()


#: Cache (no model level, engine loop 36, 2026-12-14): the plain items of each weapon type of one ``data`` object, best first, whatever the level: ``{id(data): (data, number of items, {wtype: [(plus, min_level, name)]})}``.
#: The reference to ``data`` keeps its id from being reused; items are only added after load, never edited in place, so the item count is the staleness key; the index is rebuilt when the item table has grown (``gear._merge_extra_items`` adds the Duergarcraft crafts to the shared cache
#: on the first ``gear.resolve`` of a process, and the scan this replaces saw them from then on); one entry per data object in use (a few at most), dropped past 8.
_PLAIN_INDEX: dict = {}


def _swing_damage(w: dict) -> float:
    """Average damage of one swing before ability and feats: (dice average + dice bonus) x [W] x critical factor, 1 + threat chance x (multiplier - 1).
    [M] expected value of the printed weapon fields, threat taken as certain to confirm, 2026-12-16."""
    dd = w.get("damage_dice") or {}
    avg = float(dd.get("n") or 0) * (float(dd.get("s") or 0) + 1.0) / 2.0 + float(dd.get("bonus") or 0)
    threat = float(w.get("crit_range") or 1) / 20.0
    return avg * float(w.get("w") or 0) * (1.0 + threat * (float(w.get("crit_mult") or 2) - 1.0))


def _plain_index(D) -> dict:
    """``{weapon type: [(plus, min_level, name)] best first}`` of every real plain item of ``D`` (one scan of the item table per data object).
    Order: highest plus, then highest damage per swing (:func:`_swing_damage`), then lowest minimum level, then name."""
    hit = _PLAIN_INDEX.get(id(D))
    if hit is not None and hit[0] is D and hit[1] == len(D.items):
        return hit[2]
    idx: dict = {}
    swing: dict = {}
    for name, it in D.items.items():
        w = it.get("weapon")
        if not w or it.get("synthetic"):
            continue
        bf = [b for b in (it.get("buffs") or []) if isinstance(b, dict) and b.get("name") not in PLAIN_FREE_BUFFS] if isinstance(it.get("buffs") or [], list) else None
        if bf is None or len(bf) > PLAIN_MAX_BUFFS or any(b.get("name") != "WeaponEnchantment" for b in bf):
            continue
        if it.get("effects") or it.get("requirements") or it.get("set_bonuses"):
            continue
        ml = int(it.get("min_level") or 0)
        plus = int(round(float(bf[0].get("value1") or 0))) if bf else 0
        idx.setdefault(w.get("type"), []).append((plus, ml, name))
        swing[name] = _swing_damage(w)
    for lst in idx.values():
        lst.sort(key=lambda t: (-t[0], -swing[t[2]], t[1], t[2]))
    if len(_PLAIN_INDEX) >= 8:
        _PLAIN_INDEX.clear()
    _PLAIN_INDEX[id(D)] = (D, len(D.items), idx)
    return idx


def _plain_candidates(wtype: str, level: int, data) -> list:
    """Real plain items of ``wtype`` wearable at ``level``: at most one buff (a WeaponEnchantment), no direct effect, no race / feat
    requirement, ``min_level <= level``, not synthetic; ``[(plus, min_level, name)]`` best first. [E] cache scan, 2026-11-17.
    Read from the per-data index (:func:`_plain_index`): the level only filters the sorted list, so the answer is the one a scan gives; a fresh list each call."""
    lv = int(level)
    return [t for t in _plain_index(_data(data)).get(wtype, ()) if t[1] <= lv]


_PLUS_MEMO: dict = {}


def WEAPON_PLUS(level: int, data=None, wtype: str | None = None) -> int:  # noqa: N802 (named so in the design)
    """Enhancement bonus of the best REAL plain weapon wearable at ``level`` (round 7: replaces the Cannith Armor Enhancement placeholder).

    For ``wtype`` the best plain item of that type; without it the best over every weapon type. [E] cache scan (items with at most one
    WeaponEnchantment buff, no effect, no requirement): +1 at ML 2, +3 at 6-7, +5 at 8, +9 at 22, +14 at 26, +15 at 29-31; 0 below ML 2."""
    D = _data(data)
    key = (id(D), int(level), wtype)
    hit = _PLUS_MEMO.get(key)
    if hit is None:
        if wtype is None:
            types = {(it.get("weapon") or {}).get("type") for it in D.items.values() if it.get("weapon")}
            hit = max((_plain_candidates(t, level, D)[:1] or [(0, 0, "")])[0][0] for t in types)
        else:
            hit = (_plain_candidates(wtype, level, D)[:1] or [(0, 0, "")])[0][0]
        if len(_PLUS_MEMO) > 4096:
            _PLUS_MEMO.clear()
        _PLUS_MEMO[key] = hit
    return hit


def real_plain_weapon(wtype: str, level: int, data=None) -> dict | None:
    """The best real plain item of ``wtype`` at ``level`` (the cache item dict, not a copy), or None when the type has none."""
    D = _data(data)
    c = _plain_candidates(wtype, level, D)
    return D.items[c[0][2]] if c else None


def cannith_value(level: int, ability: str = "Strength", data=None) -> int:
    """Value of an Enhancement ability affix at ``level``: +3 at L4, +6 at L12, +9 at L20, +13 at L30 [E] (``level_values`` of the
    augment, indexed by character level - 1 because the Cannith skeletons have ``user_sets_level``)."""
    aug = _data(data).augments.get(ability) or {}
    vals = aug.get("level_values") or []
    if not vals:
        return 0
    return int(vals[max(0, min(int(level) - 1, len(vals) - 1))])


def crafting_level_required(level: int, *, unbound: bool = False) -> int:
    """Crafting level needed for the Minimum Level shard of item level ``level`` [M] (10 x ML: ML4 = 40, ML12 = 120, ML20 = 200, ML30 = 300;
    ML 1 needs level 1; an UNBOUND shard needs 10 x ML + 50, wiki Cannith Crafting)."""
    ml = int(level)
    base = 1 if ml <= 1 else CRAFTING_LEVEL_PER_ML * ml
    return base + (CRAFT_UNBOUND_ML_PLUS if unbound else 0)


# --------------------------------------------------------------------------- build inspection

def ability_priority(build, count: int = DEFAULT_ABILITY_COUNT) -> list[str]:
    """Abilities of the FINAL build by importance: base score + raises (creation points and level-ups); Constitution always kept. [D]"""
    base = dict(build.base_stats or {})
    score = {a: int(base.get(a, 8)) for a in ABILITY_ORDER}
    for _lv, a in (build.ability_level_ups or {}).items():
        if a in score:
            score[a] += 1
    ranked = sorted(ABILITY_ORDER, key=lambda a: (-score[a], ABILITY_ORDER.index(a)))
    keep = ranked[:count]
    if "Constitution" not in keep:
        keep.append("Constitution")
    return keep


def _resolve_final_gear(build, data):
    """The build's own gear resolved at level 36 (only weapon / armour types are used), or None when it has no readable gear."""
    text = getattr(build, "gear_text", None)
    if not text:
        return None
    from . import gear as gearmod
    entries = gearmod.parse(text)
    if not entries:
        return None
    return gearmod.resolve(entries, 36, data, gear_set="auto")


def _weapon_type(view) -> str | None:
    if not view:
        return None
    return ((view.get("data") or {}).get("weapon") or {}).get("type")


def _arcane_majority(build) -> bool:
    classes = _data().classes                      # archetypes (Wild Mage, Stormsinger...) count under their base class
    levels: dict = {}
    for c, n in (build.class_levels or {}).items():
        base = (classes.get(c) or {}).get("base_class") or c
        levels[base] = levels.get(base, 0) + n
    return sum(n for c, n in levels.items() if c in _ARCANE) * 2 >= max(1, sum(levels.values()))


def _armor_type(build, final, family: dict | None = None) -> str:
    """Armour skeleton type of the Cannith kit: Docent for Warforged / Bladeforged, the build's own armour type when readable, else the
    engine family's reference armour (round 8, audit M1: it used to be Light for every non-arcane build), else Light.

    Round 8 (audit CAST-8): an arcane-majority CASTER never wears Heavy armour (arcane spell failure; the reference armour of the
    ``caster`` engine is the Heavy of a Cleric build), it gets the robe, which the old fallback already gave arcane builds without a
    readable armour. An arcane-majority build of a weapon engine (a Bard SnB, an Artificer repeater) keeps its engine's reference armour
    but is capped at Medium, no longer put in a robe. Without an engine the round 7 rule stands. [D]"""
    if (getattr(build, "race", "") or "") in ("Warforged", "Bladeforged"):
        return "Docent"
    arcane = _arcane_majority(build)
    engine = (family or {}).get("engine")
    caster = engine is None or affix_family(engine) in CASTER_FAMILIES
    t = (final.armor or {}).get("type") if final is not None else None
    if t not in _ARMOR_ITEMS or t == "Docent":
        t = None
    if t is None:
        if arcane and caster:
            return "Cloth"                               # [D] no readable armour: arcane casters in robes
        ref = (family or {}).get("armor")
        # a Docent reference is race-locked to constructs (this branch is reached only by other races): the robe is the closest wearable
        # skeleton for a Centered build [D] own judgement, 2026-12-16
        t = ref if ref in ("Light", "Medium", "Heavy") else ("Cloth" if ref == "Docent" else "Light")
    if arcane and t == "Heavy":
        return "Cloth" if caster else "Medium"
    return t


def _two_handed(wtype: str | None, data) -> bool:
    """True when the items of ``wtype`` cannot take an off-hand item too (slots are ``Weapon1`` only: staves, two-handers, launchers). [E] cache slots"""
    if not wtype:
        return False
    for it in _data(data).items.values():
        w = it.get("weapon")
        if w and w.get("type") == wtype and not it.get("synthetic"):
            return "Weapon2" not in (it.get("slots") or ())
    return False


def weapon_family(engine: str | None, data=None) -> dict | None:
    """The weapon family an engine fights with when the build's gear text gives no weapon (round 8, audit M1 / LV-01 / CAST-8).

    ``{"engine", "main", "off_kind" (weapon | shield | orb | None), "off", "armor", "source"}``, or None for an unknown engine. The main type
    is ``damage`` PARAMS ``missing_weapon_types`` (the base weapon the sheet is priced with when ``weapon_main`` is absent), by engine then
    by the engine's style (``tank`` is an ``snb`` style); a TWF engine gets a second weapon of the same type, a shield is the one of
    ``gearsets.REFERENCE_BUILDS[engine]['off']`` (Large Shield for SnB, Tower Shield for the tank), the armour is the reference build's. A
    Rune Arm off hand of the crossbow references is left out (the cache has no plain Rune Arm, every item carries an elemental effect). The
    caster engines (``affix_family`` caster / healer) get ``CASTER_DEFAULT_IMPLEMENT`` (or their reference main when it is an implement base
    such as the Quarterstaff of the ki caster) and an Orb off hand; ``SHIELD_CASTER_ENGINES`` keep their reference shield. [D] judgement,
    the types themselves are the engine's own tables."""
    if not engine:
        return None
    from . import damage, gearsets
    info = damage.ENGINES.get(engine)
    if info is None:
        return None
    ref = gearsets.REFERENCE_BUILDS.get(engine) or {}
    mw = damage.default_params().get("missing_weapon_types") or {}
    roff = ref.get("off") or {}
    if affix_family(engine) in CASTER_FAMILIES:
        main = ref.get("main") if ref.get("main") in CASTER_IMPLEMENT_TYPES else CASTER_DEFAULT_IMPLEMENT
        if engine in SHIELD_CASTER_ENGINES and roff.get("kind") == "shield":
            kind, off = "shield", roff.get("type")
        else:
            kind, off = "orb", "Orb"
        src = "gearsets.REFERENCE_BUILDS (caster implement)"
    else:
        main = mw.get(engine) or mw.get(f"melee-{info.get('style')}") or ref.get("main")
        if info.get("style") == "twf":
            kind, off = "weapon", main
        elif roff.get("kind") == "shield":
            kind, off = "shield", roff.get("type")
        else:
            kind, off = None, None
        src = "damage.PARAMS missing_weapon_types + gearsets.REFERENCE_BUILDS"
    return {"engine": engine, "main": main, "off_kind": kind, "off": off, "armor": ref.get("armor"), "source": src}


def _hands(final, engine: str | None, D) -> dict:
    """What the Cannith kit puts in the hands: ``{"main", "off" (weapon type or None), "shield" (type or None), "orb" (bool),
    "implement" (None | "Weapon1" | "Weapon2"), "imputed" (bool), "family" (weapon_family or None)}``.

    The build's own readable weapon types win (round 7 behaviour). Without a readable main hand (audit M1 / LV-01: 49 of 125 KB builds) the
    engine's weapon family is worn and ``imputed`` is True. Caster / healer engines (audit CAST-8) get an implement whatever their gear text
    says: an Orb in the off hand (the Cannith Orb carries Spell Casting Implement, Insightful Spell Power and spell DC prefixes in the
    data), or, when the main hand is two-handed or the engine keeps a shield, a synthetic main-hand implement (wiki Cannith Crafting: a spell
    shard on a weapon gives an Implement bonus equal to the item's minimum level; the Potency value is the augment table's)."""
    main_r = _weapon_type(final.weapon_main) if final is not None else None
    off_r = _weapon_type(final.weapon_off) if final is not None else None
    family = weapon_family(engine, D)
    shield_r = off_r if off_r in _SHIELD_ITEMS and off_r != "Orb" else None
    off_w = None if off_r in _SHIELD_ITEMS else off_r
    if family is not None and affix_family(engine) in CASTER_FAMILIES:
        usable = bool(main_r) and not any(h in main_r.lower() for h in _LAUNCHER_HINTS)
        main = main_r if usable else family["main"]
        shield = None
        if engine in SHIELD_CASTER_ENGINES:
            shield = shield_r or (family["off"] if family["off_kind"] == "shield" and not usable else None)
        base = {"main": main, "off": None, "shield": shield, "orb": False, "implement": "Weapon1", "imputed": not usable, "family": family}
        if shield or _two_handed(main, D):
            return base
        return dict(base, off="Orb", orb=True, implement="Weapon2")
    if main_r is not None or family is None:
        return {"main": main_r, "off": off_w, "shield": shield_r, "orb": off_r == "Orb", "implement": None, "imputed": False, "family": family}
    kind = family["off_kind"]
    return {"main": family["main"], "off": family["off"] if kind == "weapon" else None, "shield": family["off"] if kind == "shield" else None,
            "orb": False, "implement": None, "imputed": True, "family": family}


def plain_weapon(wtype: str, data=None) -> dict | None:
    """The ``weapon`` dict of the plainest real item of ``wtype`` (no buff but at most one WeaponEnchantment, lowest ``min_level``,
    then name) with the item's own damage bonus removed, or None when the cache has no such item. [E] cache, 2026-11-07."""
    D = _data(data)
    best = None
    for name, it in D.items.items():
        w = it.get("weapon")
        if not w or w.get("type") != wtype:
            continue
        bf = [b for b in (it.get("buffs") or []) if isinstance(b, dict) and b.get("name") not in PLAIN_FREE_BUFFS] if isinstance(it.get("buffs") or [], list) else None
        if bf is None or len(bf) > PLAIN_MAX_BUFFS or any(b.get("name") != "WeaponEnchantment" for b in bf):
            continue
        key = (int(it.get("min_level") or 0), len(bf), name)
        if best is None or key < best[0]:
            best = (key, it)
    if best is None:
        return None
    it = best[1]
    w = copy.deepcopy(it["weapon"])
    dice = dict(w.get("damage_dice") or {})
    if dice:
        dice["bonus"] = 0
        w["damage_dice"] = dice
    return {"weapon": w, "slots": list(it.get("slots") or ["Weapon1", "Weapon2"]), "base_item": it.get("name")}


def synthetic_weapon(wtype: str, plus: int, data=None) -> dict | None:
    """The item dict of the leveling weapon: plain base of ``wtype`` with a WeaponEnchantment of ``plus`` (0 means no buff)."""
    base = plain_weapon(wtype, data)
    if base is None:
        return None
    w = base["weapon"]
    w["dr_bypass"] = (["Magic"] if plus > 0 else []) + [d for d in (w.get("dr_bypass") or []) if d != "Magic"]
    buffs = [{"name": "WeaponEnchantment", "value1": float(plus), "bonus_type": "Enhancement", "apply_to_weapon_only": True}] if plus > 0 else []
    return {"name": f"Leveling {wtype} +{plus}", "file": f"Leveling {wtype} +{plus}", "slots": base["slots"], "min_level": 0,
            "effects": [], "buffs": buffs, "augment_slots": [], "set_bonuses": [], "weapon": w, "material": "Steel",
            "synthetic": True, "base_item": base["base_item"]}


# --------------------------------------------------------------------------- the plan

_EVIDENCE = {"none": "E (a floor)",
             "cannith": "E (affix scaling), M (crafting level 10 x ML, +50 unbound), D (availability at level, affix priority)",
             "own": "E (wearability by min_level)",
             "kit": "D (gear-set proposer output, availability D); report only, par_gear_mismatch"}


@dataclasses.dataclass
class GearPlan:
    """What a policy puts on the snapshot. ``text`` goes to ``build.gear_text``; ``gear`` (a ``gear.GearResult`` or None) must be
    passed to ``stats.compute(..., gear=plan.gear)`` when it is not None (it carries the real plain weapons)."""
    policy: str
    level: int
    text: str | None = None
    gear: Any = None
    ceiling: bool = False                      # True for cannith: an optimistic bound for accessories
    crafting_level: int | None = None          # crafting level needed for the ML shard at this level (cannith)
    weapon_plus: int | None = None
    weapons: dict = dataclasses.field(default_factory=dict)   # {"main": type, "off": type|None}
    affixes: dict = dataclasses.field(default_factory=dict)   # {slot: [augment names]}
    notes: list = dataclasses.field(default_factory=list)
    crafting_level_affixes: int | None = None  # highest crafting level among the chosen affixes (cannith)
    unbound: bool = False
    weapon_items: dict = dataclasses.field(default_factory=dict)   # {"Weapon1": real item name, ...} (cannith)
    flags: list = dataclasses.field(default_factory=list)     # ["par_gear_mismatch"] for kit
    fallback: str | None = None                # ``cannith`` when a ``kit`` plan could not read its band set
    kit_band: list | None = None               # [lo, hi] of the band set used by a kit plan
    engine: str | None = None                  # the pinned engine of a kit plan
    weapon_imputed: bool = False               # round 8: the gear text gave no usable weapon, the engine's weapon family is worn
    implement: dict = dataclasses.field(default_factory=dict)   # round 8 (casters): {"slot", "kind" (orb | synthetic), "bonus", "potency"}

    def to_dict(self) -> dict:
        """JSON-safe description printed in every proposal (policy, level, evidence, ceiling flag, notes)."""
        out = {"policy": self.policy, "level": self.level, "ceiling": self.ceiling, "evidence": _EVIDENCE[self.policy],
               "notes": list(self.notes)}
        if self.flags:
            out["flags"] = list(self.flags)
        if self.policy == "cannith" or self.fallback:
            out.update({"crafting_level_required": self.crafting_level, "weapon_plus": self.weapon_plus, "weapons": dict(self.weapons),
                        "affixes": {k: list(v) for k, v in sorted(self.affixes.items())},
                        "ability_affix_value": cannith_value(self.level),
                        "crafting_level_affixes": self.crafting_level_affixes, "unbound": self.unbound,
                        "weapon_items": dict(self.weapon_items), "weapon_imputed": self.weapon_imputed})
            if self.implement:
                out["implement"] = dict(self.implement)
        if self.policy == "kit":
            out.update({"fallback": self.fallback, "kit_band": self.kit_band, "engine": self.engine})
        return out


def check_policy(policy) -> str:
    """Validate a policy name (``none`` | ``cannith`` | ``own`` | ``kit``); an unknown one raises with a ``Fix:`` line."""
    if policy not in POLICIES:
        raise ValueError(f"unknown gear policy {policy!r}. Fix: use one of {POLICIES}.")
    return policy


def own_gear_text(build, level: int, data=None) -> str | None:
    """The build's gear text with every item whose ``min_level`` exceeds ``level`` removed (its augment lines go with it). Filigree
    lines and set headers are kept (they have no item level here, D). On a kept item, an augment line whose own ``min_level`` exceeds
    ``level`` is dropped (loop 135, as ``gearopt`` does), and so is the Extra affix of a Cannith Crafted item below ML
    ``CRAFT_EXTRA_SLOT_MIN_ML`` (the Extra slot opens at ML 10, [M] as in the cannith plan). Equal to ``build.gear_text`` when nothing is dropped."""
    text = getattr(build, "gear_text", None)
    if not text:
        return text
    from . import gear as gearmod
    D = _data(data)
    lines = text.splitlines()
    index = gearmod._index_for(D)
    starts = sorted((e["line"], e) for e in gearmod.parse(text) if e.get("item"))
    drop: set = set()
    for i, (ln, e) in enumerate(starts):
        name, _how = gearmod.match_item(e["item"], D)
        it = D.items.get(name) if name else None
        if it is None:
            continue
        end = starts[i + 1][0] if i + 1 < len(starts) else len(lines) + 1
        if int(it.get("min_level") or 0) > level:
            for n in range(ln, end):
                raw = lines[n - 1]
                if not (gearmod._FIL_RE.match(raw) or gearmod._PLAIN_FIL_RE.match(raw) or gearmod._HEADER_RE.match(raw)):
                    drop.add(n)
            continue
        crafted = name.startswith("Cannith Crafted")
        aug_lines = []                                     # the lines gear.parse attaches to this entry (a header ends it, a filigree line is no augment)
        for n in range(ln + 1, end):
            raw = lines[n - 1]
            if gearmod._HEADER_RE.match(raw):
                break
            if not (gearmod._FIL_RE.match(raw) or gearmod._PLAIN_FIL_RE.match(raw)) and gearmod._AUG_RE.match(raw):
                aug_lines.append(n)
        for n, aug in zip(aug_lines, e["augments"]):
            if gearmod._inline_defs(it, aug):
                continue                                   # an augment of the item itself: its level is the item's
            defs, _h = gearmod._augment_defs(aug, index, True, it)
            if not defs:
                continue
            if all(int(d.get("min_level") or 0) > level for d, _n in defs):
                drop.add(n)                                # the augment's own minimum level is above the level
            elif crafted and level < CRAFT_EXTRA_SLOT_MIN_ML and all(
                    any(str(t).endswith(" Extra") for t in d.get("type") or ()) and not any(
                        str(t).endswith((" Prefix", " Suffix")) for t in d.get("type") or ()) for d, _n in defs):
                drop.add(n)                                # no Extra affix slot on a Cannith Crafted item below ML 10
    if not drop:
        return text
    return "\n".join(l for n, l in enumerate(lines, start=1) if n not in drop) + ("\n" if text.endswith("\n") else "")


# ---- Cannith multi-affix kit

def affix_family(engine: str | None, data=None) -> str:
    """The priority family (``melee`` | ``ranged`` | ``caster`` | ``tank`` | ``healer``) of an engine; ``melee`` when unknown. [D]"""
    if engine in ENGINE_AFFIX_FAMILY:
        return ENGINE_AFFIX_FAMILY[engine]
    try:
        from . import damage
        kind = (damage.ENGINES.get(engine) or {}).get("kind")
    except Exception:  # noqa: BLE001 - engine table unavailable: the safe default below
        kind = None
    return kind if kind in AFFIX_PRIORITY else "melee"


def _skeleton_fields(item: dict) -> dict:
    """``{field: augment slot type}`` of a Cannith skeleton item (``Cannith Ring Prefix`` ...), from the item's own augment slots."""
    out = {}
    for sl in item.get("augment_slots") or ():
        t = str(sl.get("type") or "")
        for f in AFFIX_FIELDS:
            if t.startswith("Cannith ") and t.endswith(" " + f):
                out[f] = t
    return out


def _stack_key(aug: dict) -> tuple:
    """What an affix gives, as ``((types, items, bonus), ...)``: two affixes with the same key do not stack (same bonus type) unless the
    bonus type is ``always`` stacking."""
    return tuple((tuple(e.get("types") or ()), tuple(e.get("items") or ()), e.get("bonus")) for e in aug.get("effects") or ())


def affix_candidates(family: str, build, count: int = DEFAULT_ABILITY_COUNT) -> list[str]:
    """The affix names of the priority list of ``family``, ``@A<i>`` placeholders expanded with the abilities of the build."""
    abil = ability_priority(build, count=count)
    out: list[str] = []
    for tok in AFFIX_PRIORITY[family]:
        if tok.startswith("@A"):
            i = int(tok[2:].rstrip("+"))
            if i < len(abil):
                out.append(("Insightful " if tok.endswith("+") else "") + abil[i])
        else:
            out.append(tok)
    return list(dict.fromkeys(out))


def choose_affixes(skeletons: dict, names: list[str], level: int, data=None, *, preworn: tuple = (), slot_order: tuple | None = None) -> dict:
    """Greedy multi-affix assignment: ``{slot: {field: affix name}}``.

    ``skeletons`` is ``{slot: {field: slot type}}`` (``AFFIX_SLOT_ORDER`` keys). Every name of ``names``, in priority order, goes to the
    first free (slot, field) whose slot type lists it (``data.augments[name]["type"]``), if (a) the Extra field is open (ML >=
    ``CRAFT_EXTRA_SLOT_MIN_ML``, wiki), (b) the name is not already worn on another slot and (c) its bonus does not duplicate a
    non-stacking bonus already worn (same types / items / bonus type). Unfilled fields stay empty (never padded). [D] rule, round 7.

    Round 8: ``preworn`` names (an affix already carried by a synthetic implement, e.g. Potency) count as worn without taking a field;
    ``slot_order`` overrides ``AFFIX_SLOT_ORDER`` (the caster kit tries the Orb first)."""
    D = _data(data)
    out: dict = {}
    worn_names: set = set()
    worn_keys: set = set()
    for name in preworn:
        aug = D.augments.get(name)
        if aug:
            worn_names.add(name)
            worn_keys.update(k for k in _stack_key(aug) if D.bonus_rule(k[2]) != "always")
    for name in names:
        aug = D.augments.get(name)
        if not aug or name in worn_names:
            continue
        types = aug.get("type") or []
        types = set(types if isinstance(types, list) else [types])
        key = _stack_key(aug)
        if key and any(k in worn_keys for k in key if D.bonus_rule(k[2]) != "always"):
            continue
        placed = False
        for slot in (slot_order or AFFIX_SLOT_ORDER):
            fields = skeletons.get(slot) or {}
            for f in AFFIX_FIELDS:
                if f not in fields or fields[f] not in types or f in out.get(slot, {}):
                    continue
                if f == "Extra" and int(level) < CRAFT_EXTRA_SLOT_MIN_ML:
                    continue
                out.setdefault(slot, {})[f] = name
                placed = True
                break
            if placed:
                break
        if placed:
            worn_names.add(name)
            worn_keys.update(k for k in key if D.bonus_rule(k[2]) != "always")
    return out


def _cannith_skeletons(final_armor_name: str, off_name: str | None, data) -> dict:
    """``{slot: {field: type}}`` for the ten accessory skeletons (rings twice), the armour skeleton and the shield skeleton."""
    D = _data(data)
    out: dict = {}
    for slot in _ACCESSORY_SLOTS:
        it = D.items.get(f"{CANNITH_ITEM_PREFIX}{slot}")
        if it:
            f = _skeleton_fields(it)
            if f:
                out[slot] = f
                if slot == "Ring":
                    out["Ring2"] = dict(f)
    arm = D.items.get(final_armor_name) or {}
    if _skeleton_fields(arm):
        out["Armor"] = _skeleton_fields(arm)
    sh = D.items.get(off_name) if off_name else None
    if sh and _skeleton_fields(sh):
        out["Shield"] = _skeleton_fields(sh)
    return out


def _cannith_lines(build, final, affixes, *, engine: str | None = None, level: int = 36, data=None,
                   hands: dict | None = None, gated: list | None = None) -> tuple[list[str], dict]:
    """Gear text lines of the Cannith kit and ``{slot: [augment names]}`` (round 7: up to three affixes per skeleton).

    ``affixes`` (explicit override ``{slot: {field: augment}}``) replaces the chosen affixes of the slots it names, as before. Without
    ``engine`` the old reference set (one ability affix per slot) is used, which is what callers that do not know the engine
    get; with it, :func:`choose_affixes` fills Prefix, Suffix and (from ML 10) Extra by the role priority.

    Round 8: ``hands`` (:func:`_hands`) says which off-hand skeleton is worn: the shield of the final gear or of the engine's weapon
    family, or the Cannith Orb of a caster (its Spell Casting Implement and Orb Enhancement augments are listed like the armour's
    preselected ones, the Orb is tried first for the affixes so Insightful Spell Power and the spell DC prefixes land on it). A caster
    whose implement is the main-hand weapon already carries Potency there, so Potency is not asked of the gloves."""
    D = _data(data)
    hands = hands if hands is not None else _hands(final, engine, D)
    armor_name = _ARMOR_ITEMS[_armor_type(build, final, hands.get("family"))]
    shield_name = _SHIELD_ITEMS["Orb"] if hands["orb"] else (_SHIELD_ITEMS.get(hands["shield"]) if hands["shield"] else None)
    if engine is not None:
        order = (("Shield",) + tuple(x for x in AFFIX_SLOT_ORDER if x != "Shield")) if hands["orb"] else None
        pre = ("Potency",) if hands.get("implement") == "Weapon1" else ()
        per_slot = choose_affixes(_cannith_skeletons(armor_name, shield_name, D), affix_candidates(affix_family(engine), build), level, D,
                                  preworn=pre, slot_order=order)
    else:
        per_slot = {}
        for ab in ability_priority(build):
            for slot, fld, aug in ABILITY_AFFIXES.get(ab, ()):
                per_slot.setdefault(slot, {}).setdefault(fld, aug)
    for slot, fields in (affixes or {}).items():                    # explicit override: {slot: {field: augment}}
        per_slot[slot] = dict(fields)
    if int(level) < CRAFT_EXTRA_SLOT_MIN_ML:                         # the Extra slot does not exist under ML 10, whatever the path
        for slot, fields in per_slot.items():
            if "Extra" in fields:
                if gated is not None:
                    gated.append((slot, fields["Extra"]))
                per_slot[slot] = {f: a for f, a in fields.items() if f != "Extra"}
    lines: list[str] = []
    used: dict = {}

    def emit(slot_key: str, item_name: str, fields: dict) -> None:
        lines.append(f"{{{item_name}}}")
        names = [fields[f] for f in AFFIX_FIELDS if f in fields]
        lines.extend(f"  {{{n}}}" for n in names)
        used[slot_key] = names

    for slot in _ACCESSORY_SLOTS:
        copies = [("Ring", "Ring"), ("Ring2", "Ring")] if slot == "Ring" and engine is not None else [(slot, slot)]
        for key, _ in copies:
            fields = per_slot.get(key)
            if fields:
                emit(key, f"{CANNITH_ITEM_PREFIX}{slot}", fields)
    lines.append(f"{{{armor_name}}}")
    used["Armor"] = ["Cannith Armor Enhancement", "Armor AC Bonus"]       # preselected augments of the skeleton [E]
    lines.extend(f"  {{{n}}}" for n in (per_slot.get("Armor") or {}).values())
    used["Armor"] += list((per_slot.get("Armor") or {}).values())
    if shield_name:
        lines.append(f"{{{shield_name}}}")
        pre_sel = [ORB_ENHANCEMENT, IMPLEMENT_AUGMENT] if hands["orb"] else ["Cannith Shield Enhancement", "Shield AC Bonus"]
        if hands["orb"]:
            lines.extend(f"  {{{n}}}" for n in pre_sel)
        used["Weapon2"] = list(pre_sel)
        lines.extend(f"  {{{n}}}" for n in (per_slot.get("Shield") or {}).values())
        used["Weapon2"] += list((per_slot.get("Shield") or {}).values())
    return lines, used


def plan(build, level: int, policy: str, *, affixes: dict | None = None, data=None, resolve: bool = True, engine: str | None = None,
         unbound: bool = False, gearsets_dir=None, legacy_affixes: bool = False) -> GearPlan:
    """The gear of ``build`` at ``level`` under ``policy`` (``none`` | ``cannith`` | ``own`` | ``kit``). Pure: ``build`` is not modified.

    ``affixes`` overrides the reference affix set for cannith: ``{slot: {"Prefix"|"Suffix"|"Extra": augment name}}``. ``engine``
    (keyword-only, round 7) selects the multi-affix priority family; without it the engine of the build is detected
    (``leveling_snapshot.engine_of``). ``legacy_affixes=True`` restores the v1 reference set (one ability affix per slot, no engine
    needed). ``unbound=True`` reports the crafting level of unbound shards (+50 on the ML shard, +150 on enchantments).
    ``kit`` reads ``data/gearsets/leveling-<engine>.json`` (``gearsets_dir`` overrides the folder) and falls back to cannith when the
    file or the band is absent (``plan.fallback == "cannith"``)."""
    policy = check_policy(policy)
    level = int(level)
    if policy == "none":
        return GearPlan("none", level, None, None, False, notes=["no gear worn: honest floor, gear_inadequate expected"])
    D = _data(data)
    if policy == "own":
        return GearPlan("own", level, own_gear_text(build, level, D), None, False,
                        notes=["the build's own items with min_level <= level; excluded from any objective"])
    if policy == "kit":
        return _kit_plan(build, level, D, affixes=affixes, resolve=resolve, engine=engine, unbound=unbound, gearsets_dir=gearsets_dir)
    return _cannith_plan(build, level, D, affixes=affixes, resolve=resolve, engine=engine, unbound=unbound, legacy=legacy_affixes)


def _cannith_plan(build, level: int, D, *, affixes, resolve: bool, engine, unbound: bool, policy: str = "cannith",
                  legacy: bool = False) -> GearPlan:
    if legacy:
        engine = None
    elif engine is None:
        from . import leveling_snapshot
        engine = leveling_snapshot.engine_of(build, D)
    final = _resolve_final_gear(build, D)
    hands = _hands(final, engine, D)
    gated: list = []
    lines, used = _cannith_lines(build, final, affixes, engine=engine, level=level, data=D, hands=hands, gated=gated)
    main_t, off_t = hands["main"], hands["off"]
    imputed = bool(hands["imputed"]) and main_t is not None
    plus = WEAPON_PLUS(level, D, main_t) if main_t else WEAPON_PLUS(level, D)
    if imputed and not plus and (main_t is None or real_plain_weapon(main_t, level, D) is None):
        plus = WEAPON_PLUS(level, D)                    # [D] a type with no plain item at this level still gets the level's generic enhancement
    gp = GearPlan(policy, level, "[Leveling]\n" + "\n".join(lines) + "\n", None, True,
                  crafting_level=crafting_level_required(level, unbound=unbound), weapon_plus=plus, affixes=used, unbound=unbound,
                  engine=engine, weapon_imputed=imputed)
    _preselected = {"Cannith Armor Enhancement", "Armor AC Bonus", "Cannith Shield Enhancement", "Shield AC Bonus", ORB_ENHANCEMENT, IMPLEMENT_AUGMENT}
    affix_cl = [affix_crafting_level(n, unbound=unbound) for slot, names in used.items() for n in names if n not in _preselected]
    gp.crafting_level_affixes = max(affix_cl) if affix_cl else None
    gp.notes.append(f"Cannith ceiling: needs crafting level {gp.crafting_level} for the ML shard "
                    f"({'unbound, +50' if unbound else '10 x ML'}; wiki copy 2026-03-06); availability at this level is assumed")
    if gp.crafting_level_affixes and gp.crafting_level_affixes > CRAFT_MAX_LEVEL:
        gp.notes.append(f"an affix needs crafting level {gp.crafting_level_affixes} > the maximum {CRAFT_MAX_LEVEL}: not craftable")
    elif gp.crafting_level_affixes and gp.crafting_level_affixes > gp.crafting_level:
        gp.notes.append(f"the affixes need crafting level {gp.crafting_level_affixes} (Insightful +175, group 3 base 100)")
    if level > CRAFT_SLOWDOWN_ML:
        gp.notes.append(f"crafting progression slows after about ML {CRAFT_SLOWDOWN_ML} (wiki copy 2026-03-06); reaching it is optimistic")
    if level < CRAFT_EXTRA_SLOT_MIN_ML and (engine is not None or gated):
        gp.notes.append(f"no Extra affix slot below ML {CRAFT_EXTRA_SLOT_MIN_ML} (wiki copy 2026-03-06)")
    gp.weapons = {"main": main_t, "off": off_t}
    if imputed:
        gp.flags.append(IMPUTED_WEAPON_FLAG)
        fam = hands.get("family") or {}
        second = off_t or hands.get("shield")
        gp.notes.append(f"{IMPUTED_WEAPON_FLAG}: the gear text gives no usable weapon; the engine's weapon family is worn instead "
                        f"({main_t}{' + ' + second if second else ''}; {fam.get('source', '?')}), enhancement +{plus} as for any Cannith plan")
    elif main_t is None:
        gp.notes.append(f"{UNKNOWN_WEAPON_NOTE}: no weapon type to copy, no weapon worn")
    if hands.get("implement"):
        gp.implement = {"slot": hands["implement"], "kind": "orb" if hands["orb"] else "synthetic",
                        "bonus": cannith_value(level, IMPLEMENT_AUGMENT, D),
                        "potency": cannith_value(level, "Potency", D) if hands["implement"] == "Weapon1" else None}
        gp.notes.append(f"implement: {'Cannith Orb in the off hand' if hands['orb'] else 'synthetic ' + str(main_t) + ' in the main hand'} with an "
                        f"Implement bonus of {gp.implement['bonus']} (the item's minimum level, wiki Cannith Crafting)")
    if resolve:
        gp.gear = _resolve_with_weapons(gp, D, main_t, off_t, plus, hands)
    return gp


def implement_weapon(wtype: str, level: int, data=None, *, generic_plus: bool = False) -> dict | None:
    """The synthetic main-hand implement of a caster (round 8, audit CAST-8): the plain item of ``wtype`` at ``level`` (real when the cache
    has one, else the synthetic base of ``WEAPON_PLUS``) plus a ``SpellcastingImplement`` buff equal to the Cannith Spell Casting
    Implement value of the level (the item's minimum level, wiki Cannith Crafting [E]) and the ``Potency`` value of the augment table of
    the level (wiki: a spell shard on a weapon [E], value from ``augments['Potency'].level_values`` [E]). None when the type has no item."""
    D = _data(data)
    base = real_plain_weapon(wtype, level, D)
    if base is None:
        plus = WEAPON_PLUS(level, D) if generic_plus else WEAPON_PLUS(level, D, wtype)
        base = synthetic_weapon(wtype, plus, D)
    if base is None:
        return None
    item = copy.deepcopy(base)
    item["name"] = f"Leveling implement {base['name']}"
    item["file"] = item["name"]
    item["synthetic"] = True
    item["buffs"] = list(item.get("buffs") or []) + [
        {"name": "SpellcastingImplement", "value1": float(cannith_value(level, IMPLEMENT_AUGMENT, D)), "bonus_type": "Implement"},
        {"name": "Potency", "value1": float(cannith_value(level, "Potency", D)), "bonus_type": "Equipment", "ignore": "Equipment"}]
    return item


def _resolve_text(text: str, level: int, D):
    """``gear.resolve`` of a gear text, without a gear set."""
    from . import gear as gearmod
    return gearmod.resolve(gearmod.parse(text), level, D, gear_set=None)


def _resolve_with_weapons(gp: GearPlan, D, main_t: str | None, off_t: str | None, plus: int, hands: dict | None = None):
    """``gear.resolve`` of the Cannith text plus the real plain weapons (see the module docstring for why not ``embedded_items``).

    Round 7: the weapon is the best REAL plain item of the type at the level (its own dice, enhancement and name); only a type with no
    plain item in the cache (none today for the types a build wields) falls back to the synthetic item of ``WEAPON_PLUS``. Round 8: an
    imputed weapon falls back to the level's generic ``WEAPON_PLUS`` when its own type has no plain item yet, and a caster whose implement
    is the main hand gets :func:`implement_weapon` (the Orb of the other casters is already in the text)."""
    res = _resolve_text(gp.text, gp.level, D)
    for slot, wtype in (("Weapon1", main_t), ("Weapon2", off_t)):
        if not wtype or slot in res.slots:
            continue
        if slot == "Weapon1" and (hands or {}).get("implement") == "Weapon1":
            item = implement_weapon(wtype, gp.level, D, generic_plus=gp.weapon_imputed)
            if item is not None:
                gp.weapon_items[slot] = item["name"]
                add_item(res, slot, item, D)
                continue
        item = real_plain_weapon(wtype, gp.level, D)
        if item is None:
            item = synthetic_weapon(wtype, WEAPON_PLUS(gp.level, D) if gp.weapon_imputed else WEAPON_PLUS(gp.level, D, wtype), D)
            if item is not None:
                gp.notes.append(f"no real plain item of weapon type {wtype!r} at level {gp.level}: synthetic weapon used for {slot}")
        else:
            gp.weapon_items[slot] = item["name"]
        if item is None:
            gp.notes.append(f"no plain base item of weapon type {wtype!r} in the cache: {slot} left empty")
            continue
        add_item(res, slot, item, D)
    return res


def add_item(result, slot: str, item: dict, data) -> None:
    """Put an item (a real plain weapon or a synthetic one) into an already resolved ``GearResult``: effects, set tiers, slot view,
    weapon views. Round 7: applies the item's set bonuses (``gear.add_item`` recomputes the tiers; before, they were lost silently)."""
    from . import gear as gearmod
    gearmod.add_item(result, slot, item, data)        # public since round 6 W-F; round 7 applies the set tiers


# ---- kit policy (band sets of the gear-set proposer)

def kit_file(engine: str, gearsets_dir=None) -> Path:
    """``data/gearsets/leveling-<engine>.json`` (or the same name in ``gearsets_dir``)."""
    return Path(gearsets_dir or GEARSETS_DIR) / f"leveling-{engine}.json"


def load_kit_sets(engine: str, gearsets_dir=None) -> list[dict]:
    """The band sets of ``leveling-<engine>.json`` as a list of GearSet dicts (``band`` ``[lo, hi]``, ``items``); ``[]`` when the file
    is absent or unreadable. Accepted layouts: a bare list, ``{"sets": [...]}``, ``{"bands": [...]}`` or ``{"bands": {"15-19": {...}}}``."""
    path = kit_file(engine, gearsets_dir)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = doc if isinstance(doc, list) else (doc.get("sets") if isinstance(doc, dict) else None) or (doc.get("bands") if isinstance(doc, dict) else None) or []
    if isinstance(rows, dict):
        rows = [dict(v, band=v.get("band") or [int(x) for x in str(k).split("-")][:2] * (1 if "-" in str(k) else 2)) for k, v in rows.items()]
    out = []
    for r in rows:
        band = r.get("band") if isinstance(r, dict) else None
        if isinstance(band, (list, tuple)) and len(band) == 2 and isinstance(r.get("items"), dict):
            out.append(r)
    return sorted(out, key=lambda r: tuple(r["band"]))


def kit_set_for_level(sets: list[dict], level: int) -> tuple[dict | None, str | None]:
    """``(set, note)``: the band set that contains ``level``; for a level whose band has no set, the nearest lower band's set (thin
    band carry-over, design 4.3 step 2) with a note; ``(None, None)`` when there is none."""
    level = int(level)
    for r in sets:
        lo, hi = r["band"]
        if lo <= level <= hi:
            return r, None
    lower = [r for r in sets if r["band"][1] < level]
    if lower:
        r = lower[-1]
        return r, f"no set for level {level}: the band {r['band'][0]}-{r['band'][1]} set is carried over"
    return None, None


def kit_text(gearset: dict) -> str:
    """Gear text (DDO Builder layout) of a GearSet dict: one ``{item}`` line per slot with its augments, then its filigrees."""
    from . import gear as gearmod
    lines = ["[Leveling kit]"]
    for slot in gearmod.PROFILE_SLOTS:
        spec = (gearset.get("items") or {}).get(slot)
        if not spec or not spec.get("item"):
            continue
        lines.append("{" + spec["item"] + "}")
        lines += ["    {" + a + "}" for a in (spec.get("augments") or []) if a]
    lines += ["<Filigree> {" + f + "}" for f in gearset.get("filigrees") or [] if f]
    lines += ["<ArtifactFiligree> {" + f + "}" for f in gearset.get("artifact_filigrees") or [] if f]
    return "\n".join(lines) + "\n"


_KIT_WEAPON_RE = re.compile(r"^Leveling (?P<type>.+) \+(?P<plus>\d+)$")


def _resolve_kit_weapons(gp: GearPlan, chosen: dict, D):
    """``gear.resolve`` of the kit text plus the synthetic ``Leveling <Type> +N`` weapons of the band set, which are not in the item
    cache and would otherwise be dropped silently (the kit snapshot had no main hand or off-hand weapon in those bands)."""
    res = _resolve_text(gp.text, gp.level, D)
    for slot in ("Weapon1", "Weapon2"):
        name = ((chosen.get("items") or {}).get(slot) or {}).get("item") or ""
        m = _KIT_WEAPON_RE.match(name)
        if not m:
            continue
        other = "Weapon2" if slot == "Weapon1" else "Weapon1"
        other_name = ((chosen.get("items") or {}).get(other) or {}).get("item") or ""
        held = res.slots.get(slot)
        displaced = None
        if held is not None:
            # Engine loop 123: the occupant is only "this slot's item" when its name is the band item; the other slot's item, resolved
            # into this slot because the synthetic line took no slot, is moved to its own slot first.
            if held.get("item") == other_name and other not in res.slots and other_name != name:
                displaced = held.get("data")
            if displaced is None:
                continue
        item = synthetic_weapon(m.group("type"), int(m.group("plus")), D)
        if item is None:
            gp.notes.append(f"kit weapon {name!r} has no plain base item in the cache: {slot} left empty")
            continue
        gp.weapon_items[slot] = item["name"]
        add_item(res, slot, item, D)
        if displaced:
            add_item(res, other, displaced, D)
    return res


def _kit_plan(build, level: int, D, *, affixes, resolve: bool, engine, unbound: bool, gearsets_dir) -> GearPlan:
    """The ``kit`` policy. Falls back to the cannith plan (flagged) when there is no band set for the engine and level."""
    eng = engine
    if eng is None:
        from . import leveling_snapshot
        eng = leveling_snapshot.engine_of(build, D)
    sets = load_kit_sets(eng, gearsets_dir) if eng else []
    chosen, note = kit_set_for_level(sets, level)
    flags = ["par_gear_mismatch"]
    if chosen is None:
        gp = _cannith_plan(build, level, D, affixes=affixes, resolve=resolve, engine=eng, unbound=unbound, policy="kit")
        gp.fallback = "cannith"
        gp.engine = eng
        gp.flags = flags + ["kit_absent"] + [f for f in gp.flags if f not in flags]
        gp.notes.insert(0, f"kit policy: no band set for engine {eng!r} at level {level} in {kit_file(eng or '?', gearsets_dir)}: "
                           "cannith plan used instead (fallback)")
        return gp
    gp = GearPlan("kit", level, kit_text(chosen), None, False, flags=flags, kit_band=list(chosen["band"]), engine=eng,
                  notes=["band set of the gear-set proposer (availability D); report only, par_gear_mismatch"])
    if resolve:
        gp.gear = _resolve_kit_weapons(gp, chosen, D)
    locked = [n for n in (chosen.get("notes") or []) if isinstance(n, str) and n.startswith("race_locked")]
    if locked:                                      # the reference-race pieces stay in the plan: the note and the flag say so
        gp.notes += locked
        gp.flags.append("race_locked")
    if note:
        gp.notes.append(note)
        gp.flags.append("thin_band")
    gp.flags += [f for f in (chosen.get("flags") or []) if f not in gp.flags]
    return gp
