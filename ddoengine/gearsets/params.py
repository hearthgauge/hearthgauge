"""Constants of the gear set proposer: bands, engine roles, slots, PARAMS (value, evidence letter, source) and their ranges, baseline
preference lists, reference builds, proxy weights, the ``Pick`` tuple. Pure data plus tiny predicates; depends only on ``wear``, ``ki`` and late ``leveling_gear``.
"""
from __future__ import annotations

import copy
import re
from collections import namedtuple
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]

# --------------------------------------------------------------------------- bands, engines, roles
BANDS = ((1, 4), (5, 9), (10, 14), (15, 19), (20, 20), (21, 27), (28, 31), (32, 36))   # [E] design 4.1
ENDGAME_LEVEL = 36                                                                      # [E] design 4.1 (HL = level 36)

#: engine -> (primary role, extra endgame roles): the 21 cells of design 4.3a (the tank and healer engines carry that one role).
ENGINE_ROLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "melee-twf": ("melee", ("trapsmith",)), "melee-swf": ("melee", ()), "melee-thf": ("melee", ()),
    "melee-snb": ("melee", ("tank",)), "handwraps": ("melee", ()),
    "bow": ("ranged", ("trapsmith",)), "thrower": ("ranged", ("trapsmith",)), "crossbow": ("ranged", ("trapsmith",)),
    "repeater": ("ranged", ()),
    "caster": ("caster", ()), "caster-cold": ("caster", ()), "dc-caster": ("caster", ()), "warlock-eb": ("caster", ()),
    "ki-caster": ("caster", ()),
    "tank": ("tank", ()), "healer": ("healer", ()),
}
ROLES = ("melee", "ranged", "caster", "tank", "healer", "trapsmith")
SLOTS = ("Weapon1", "Weapon2", "Armor", "Helmet", "Necklace", "Trinket", "Cloak", "Belt", "Goggles", "Gloves", "Boots", "Bracers",
         "Ring1", "Ring2")                   # [E] gear.PROFILE_SLOTS, in search order (weapons first: they couple the rest)
FLAGS = ("thin_band", "model_hot_spot", "availability_D", "single_build_kit", "ki_unvalidated", "rank_only", "par_gear_mismatch",
         "legendary_tier_unpriced", "ml35_set_unpriced")      # [E] the closed set of the GearSet schema (tests/engine/r7_schema.py)

#: (value, evidence letter, source). D constants have a PARAM_RANGES entry. None is fitted on a claim.
PARAMS: dict[str, tuple] = {
    "top_k": (12, "D", "design 4.3 step 3: K = 12 candidates per slot after the marginal screen"),
    "proxy_top": (22, "D", "candidates per slot that reach the exact marginal screen (static proxy, recall guarded by forced inclusions)"),
    "proxy_top_weapon": (30, "D", "same for the two weapon slots (dice are not in the proxy weights)"),
    "set_seed_max": (10, "D", "design 4.3 step 3: set seeds whose tier screen passes, capped for runtime"),
    "ascent_passes": (3, "D", "design 4.3 step 4 and audit-gear-sets 7 step 3: two to three passes of slot sweeps"),
    "eval_budget": (900, "D", "exact evaluations per (engine, band) outside swap annotation (cost model ~0.1 s each, design 4.3 step 4)"),
    "eval_budget_heavy": (1800, "D", "eval_budget of the engines whose search exhausted 900 evaluations in the Round 7 verification (healer, melee-twf, melee-snb): the ascent stopped on ML 1-6 pieces "
                                     "while level-legal upgrades existed"),
    "ehp_note_min": (0.95, "D", "ehp_x below this value is noted on the set (note `ehp_low`) and marked `!` in INDEX.md: the set trades survivability for damage"),
    "swap_budget": (30, "D", "extra evaluations for the swap_at_ml annotation"),
    "augment_top": (6, "D", "augment candidates per (slot, augment type) reaching the exact screen"),
    "augment_slots_leveling": (2, "D", "audit-gear-sets 7 step 5: a leveling set uses at most 1-2 coloured augments per item (config)"),
    "hysteresis_gain": (0.03, "D", "design 4.3 step 6: keep the previous band's item unless the objective gain is >= 3 %"),
    "hot_spot_ratio": (1.25, "D", "design 4.3 step 7: a caster set > 25 % above the level-legal kit is a model hot spot"),
    "search_level": ("mid", "D", "the ascent scores one level of the band (mid); the published score is the lo / mid / hi mean (4.1)"),
    "ehp_skull": (1, "D", "audit-gear-sets 5: EHP read at skull 1 (objectives.robust_ehp minimum over the (phi, bypass) grid)"),
    "score_map_slope": (30.0, "D", "design 3.4: J points per doubling of a ratio (the slope of leveling_par.score_map, 1 -> 70, 0.5 -> 40); the score map itself is leveling_par.score_map"),
    "kit_policy": ("cheap", "D", "consumables.kit policy of the candidate sheets: the default of leveling_criteria.evaluate_level, the one K5 / K3 par curves were refitted with (round 8, audit S1 S3 S5 S6)"),
    "sentient_min_level": (20, "C", "maintainer game-knowledge note: sentient weapons need ML 20+"),
    "sentient_filigrees": (10, "E", "gear.KIT_MAX_FILIGREE (a sentient weapon holds 10 filigrees), design 4.3 step 5"),
    "artifact_filigrees": (5, "E", "gear.KIT_MAX_ARTIFACT, design 4.3 step 5"),
    "filigree_top": (36, "D", "filigrees reaching the exact screen (445 in the data)"),
    "cannith_crafting_per_ml": (10, "M", "ddowiki Cannith Crafting (leveling_gear.CRAFTING_LEVEL_PER_ML): bound shard needs crafting level 10 x ML"),
    "cannith_unbound_bonus": (50, "C", "maintainer game-knowledge note: unbound shards +50 crafting level (reported, not used to widen the pool)"),
    "thin_ml_windows": (((21, 24), (35, 36)), "M", "audit-gear-sets 2: 0 set pieces at ML 21-24 and 35-36"),
    "hot_spot_min_kit_slots": (7, "D", "the hot-spot comparison needs a level-legal kit with at least this many of its 14 slots (else it is the baseline)"),
    # ---- round 9, package C-gearsets: uncapped objective terms (CAST-5, CAST-6, M3) ------------------------------------------------------
    # J = S_final + score_map_slope * sum_t w_t * log2(clip(ratio_t)) (+ the DC points, - the floor penalties): S_final flattens far above the par
    # of K1 / K2 (leveling_par.score_map is a soft cap tending to 100: 2x -> 89, 4x -> 96), so past that point little moves the search; the extra terms keep a gradient and are never
    # published (the published S is S_final). Ratios are to the Cannith baseline of the same level.
    "extra_weight_dps": (0.5, "D", "weight of log2(dps / baseline dps) in J for melee, ranged, caster and trapsmith (one doubling of the model DPS = 0.5 x score_map_slope J points)"),
    "extra_weight_ehp": (0.5, "D", "weight of log2(ehp / baseline ehp) in J for the tank role (K3 is saturated at 100 for the baseline already: no gradient)"),
    "extra_weight_heal": (0.5, "D", "weight of log2(heal hps / baseline hps) in J for the healer role (the K5 / KH criteria give no gradient: KH is 0 at par 0.8)"),
    "extra_dc_per_point_dc_caster": (2.0, "D", "J points per point of the best-school total spell DC above the baseline, dc-caster engine: +1 DC moves a d20 save by 5 points, "
                                              "about 0.14 doublings of the failure chance near even odds, x score_map_slope 30 = 4; halved because the DC of the second school counts too"),
    "extra_dc_per_point_caster": (0.5, "D", "same for the caster and caster-cold engines (DC is a secondary stat of their damage rotation)"),
    "extra_ratio_cap": (8.0, "D", "a ratio to the baseline is clipped to [1 / cap, cap] before the log (a model hot spot cannot dominate the search)"),
    "floor_penalty_weight": (4.0, "D", "J lost per unit of relative shortfall x score_map_slope when a tank's EHP or a healer's heal is below the baseline (a floor, not a trade: M3)"),
    "gate_dps_tolerance": (0.01, "D", "a published set of a DPS role may have a mean model DPS at most this far below the Cannith baseline (rounding of the three-level mean)"),
    "gate_dc_tolerance": (0.5, "D", "a published caster set may have a mean total spell DC at most this many points below the baseline's"),
    "stale_tolerance": (1.0, "D", "verify: a published S_band differing from the re-scored one by more than this many points marks the set stale (CAST-7)"),
    "weapon_scaling_min_ratio": (0.5, "D", "verify: warn when the enhancement of a martial Weapon1 is below this share of the best plain weapon of its type at lo (M4)"),
    # ---- augment screen (CAST-4) -------------------------------------------------------------------------------------------------------
    "augment_universal": (3, "D", "per augment field of a caster or healer set: the universal spell-power / DC / healing augments always screened exactly (Potency, Insightful Spell Power ...)"),
    "suspect_spell_focus_value": (10.0, "D", "a SpellFocus item buff (the Builder's \"Spell Focus I/II: +N to the DC of all spells\") above this is a data value, not a game one: 9 items carry 25 or 50 "
                                             "(Wizard's Ward, Magewright's Cloak ...: a +45 DC jump on a level 20 build) where every other value of the data is at most 2 and the largest Spell Focus Mastery is 9; "
                                             "the item is left out of the pools until the data is corrected (handoff, data-corrections)"),
    "off_element_weight": (0.1, "D", "proxy share kept by a school-specific spell-power augment of an element other than the set's main element (ties used to fill the screen with schools that do not help)"),
}
PARAM_RANGES: dict[str, tuple] = {
    "top_k": (8, 16), "proxy_top": (14, 40), "proxy_top_weapon": (20, 60), "set_seed_max": (4, 16), "ascent_passes": (2, 4),
    "eval_budget": (400, 1200), "eval_budget_heavy": (900, 3000), "ehp_note_min": (0.8, 1.0), "swap_budget": (0, 60), "augment_top": (3, 10), "augment_slots_leveling": (1, 3),
    "hysteresis_gain": (0.0, 0.06), "hot_spot_min_kit_slots": (4, 11), "hot_spot_ratio": (1.1, 1.5), "search_level": ("lo", "hi"), "ehp_skull": (0, 3),
    "score_map_slope": (20.0, 40.0), "kit_policy": ("cheap", "rich"), "filigree_top": (20, 60),
    "extra_weight_dps": (0.0, 1.0), "extra_weight_ehp": (0.0, 1.0), "extra_weight_heal": (0.0, 1.0), "extra_dc_per_point_dc_caster": (0.5, 5.0),
    "extra_dc_per_point_caster": (0.0, 2.0), "extra_ratio_cap": (4.0, 16.0), "floor_penalty_weight": (1.0, 10.0), "gate_dps_tolerance": (0.0, 0.05),
    "gate_dc_tolerance": (0.0, 2.0), "stale_tolerance": (0.5, 3.0), "weapon_scaling_min_ratio": (0.3, 0.8), "augment_universal": (1, 6),
    "off_element_weight": (0.0, 0.5), "suspect_spell_focus_value": (9.0, 30.0),
}


def P(name: str):
    """Value of a PARAMS entry."""
    return PARAMS[name][0]


def all_params() -> dict:
    """``{name: {"default", "level", "note", "range"}}`` (same shape as ``damage.all_params``)."""
    return {k: {"default": v[0], "level": v[1], "note": v[2], "range": PARAM_RANGES.get(k), "module": "gearsets"} for k, v in PARAMS.items()}


#: Uncapped terms of the search objective per role [D, see PARAMS ``extra_*``]: ``dps`` log2 ratio of the model DPS, ``ehp`` log2 ratio of the EHP,
#: ``heal`` log2 ratio of the cure line's hps, ``dc`` best-school spell DC points (engine weights ``dc_weight``), ``floor_ehp`` / ``floor_heal``
#: a penalty below the baseline (a floor, not a trade). The trapsmith keeps its checks in K8; the healer's own DPS is not a goal.
ROLE_EXTRA: dict[str, tuple[str, ...]] = {
    "melee": ("dps",), "ranged": ("dps",), "caster": ("dps", "dc"), "trapsmith": ("dps",),
    "tank": ("ehp", "floor_ehp"), "healer": ("heal", "floor_heal", "floor_ehp"),
}
#: Roles whose published set may not fall below the Cannith baseline on the named figure (gate in ``_run``; ``dc`` only for the engines of ``dc_weight``).
ROLE_GATES: dict[str, tuple[str, ...]] = {
    "melee": ("dps",), "ranged": ("dps",), "caster": ("dps", "dc"), "tank": ("ehp",), "healer": ("heal",),
}
UNOBTAINABLE = re.compile(r"founder|no longer available|can no longer be (?:obtained|acquired)|unobtainable|discontinued", re.I)   # [D] drop_location text
IMPLEMENT_ENGINES = ("caster", "caster-cold", "dc-caster", "warlock-eb", "ki-caster", "healer")      # the engines whose role group is in IMPLEMENT_GROUPS
IMPLEMENT_GROUPS = ("caster", "healer")        # [D] roles that cast through a spellcasting implement: Weapon1 / Weapon2 are not locked to the reference weapon type
SPELL_EFFECT_TYPES = ("SpellPower", "UniversalSpellPower", "SpellLore", "UniversalSpellLore", "SpellCriticalDamage", "UniversalSpellCriticalDamage")
ELEMENT_TYPES = ("SpellPower", "SpellLore", "SpellCriticalDamage")       # effects whose ``items`` are damage elements (a school-specific augment names one)
DAMAGE_ELEMENTS = ("Fire", "Cold", "Electric", "Acid", "Sonic", "Force", "Light", "Negative", "Positive", "Poison", "Chaos", "Evil", "Good", "Lawful")


def dc_weight(engine: str) -> float:
    """J points per point of spell DC of ``engine`` (0 for the engines whose damage does not come from a save: warlock-eb, ki-caster, healer)."""
    return {"dc-caster": P("extra_dc_per_point_dc_caster"), "caster": P("extra_dc_per_point_caster"),
            "caster-cold": P("extra_dc_per_point_caster")}.get(engine, 0.0)


def is_implement(it: dict | None) -> bool:
    """True when a weapon or off-hand item is a spellcasting implement (a ``SpellcastingImplement`` buff: its minimum level is the Implement
    universal spell power, stats.py ``_implement_bonus``) [E, data]."""
    return any(b.get("name") == "SpellcastingImplement" for b in ((it or {}).get("buffs") or ()))


def data_suspect(it: dict | None) -> str | None:
    """Why an item's data is not trusted by the pools (else None): a ``SpellFocus`` buff above ``suspect_spell_focus_value`` [D, see PARAMS]."""
    for b in ((it or {}).get("buffs") or ()):
        if b.get("name") == "SpellFocus" and float(b.get("value1") or 0) > P("suspect_spell_focus_value"):
            return f"SpellFocus {b.get('value1'):g} (+{b.get('value1'):g} to every spell DC: a data value, not a game one)"
    return None


def is_two_handed(it: dict | None) -> bool:
    """True for a two-handed weapon: it leaves no off hand [E, weapon groups of the data]."""
    return "Two Handed" in (((it or {}).get("weapon") or {}).get("groups") or ())


EHP_ROLE = {"melee": "melee", "ranged": "ranged", "caster": "caster", "tank": "tank", "healer": "tank", "trapsmith": "melee"}
TRAP_SKILLS = ("Disable Device", "Open Lock", "Search")   # [E] the trapsmith checks (design 3.3 K8)

# --------------------------------------------------------------------------- frozen baseline (Cannith approximation)
#: Round 9: the caster and healer Suffix lists carry Potency (universal spell power, Gloves / Trinket Suffix), Spell Focus Mastery and Spell Lore, which a
#: player crafting a caster kit takes first (CAST-4: the baseline had none, so the search gained on it by adding them and the ratios flattered the set).
#: Preference lists for the frozen Cannith baseline [D]. ``ABIL1`` ... ``ABIL3`` are the abilities of the reference build by importance
#: (``leveling_gear.ability_priority``), ``CON`` Constitution. For each (slot, field) the first name that fits the slot type and is not
#: yet worn elsewhere is taken (same-name enhancement affixes do not stack). Frozen: tests/engine/fixtures/r7_wp12/baseline_cannith.json.
BASELINE_PREFS: dict[str, dict[str, list[str]]] = {
    "melee": {
        "Prefix": ["ABIL1", "CON", "ABIL2", "Doublestrike", "Melee Alacrity", "Armor Piercing", "Seeker", "Fortification", "Dodge",
                   "Sheltering", "Resistance"],
        "Suffix": ["ABIL1", "CON", "Doublestrike", "Deadly", "Accuracy", "Combat Mastery", "Dodge", "Fortification", "Natural Armor",
                   "Sheltering", "Protection", "False Life", "Assassinate"],
        "Extra": ["Insightful ABIL1", "Insightful CON", "Insightful ABIL2", "Insightful Combat Mastery", "Insightful Accuracy",
                  "Insightful Physical Sheltering", "Insightful Dodge", "Insightful Fortification", "Insightful Magical Sheltering"]},
    "ranged": {
        "Prefix": ["ABIL1", "CON", "ABIL2", "Doubleshot", "Ranged Alacrity", "Armor Piercing", "Seeker", "Fortification", "Dodge",
                   "Sheltering", "Resistance"],
        "Suffix": ["ABIL1", "CON", "Doubleshot", "Deadly", "Accuracy", "Combat Mastery", "Dodge", "Fortification", "Natural Armor",
                   "Sheltering", "Protection", "False Life", "Assassinate"],
        "Extra": ["Insightful ABIL1", "Insightful CON", "Insightful ABIL2", "Insightful Combat Mastery", "Insightful Accuracy",
                  "Insightful Physical Sheltering", "Insightful Dodge", "Insightful Fortification", "Insightful Magical Sheltering"]},
    "caster": {
        "Prefix": ["ABIL1", "CON", "Wizardry", "Spell Penetration", "ABIL2", "Concentration", "Fortification", "Sheltering", "Spell Saves"],
        "Suffix": ["ABIL1", "Potency", "CON", "Spell Penetration", "Spell Focus Mastery", "Insightful Wizardry", "Spell Lore", "Combat Mastery", "Dodge",
                   "Natural Armor", "Sheltering", "Protection"],
        "Extra": ["Insightful ABIL1", "Insightful Spell Power", "Insightful Spell Penetration", "Insightful CON",
                  "Insightful Concentration", "Insightful Intelligence", "Insightful Physical Sheltering", "Insightful Magical Sheltering",
                  "Insightful Spell Saves"]},
    "tank": {
        "Prefix": ["CON", "ABIL1", "Fortification", "Sheltering", "Dodge", "ABIL2", "Resistance", "Spell Resistance"],
        "Suffix": ["CON", "ABIL1", "Fortification", "Natural Armor", "Dodge", "Sheltering", "Protection", "Combat Mastery", "Parrying"],
        "Extra": ["Insightful CON", "Insightful ABIL1", "Insightful Physical Sheltering", "Insightful Magical Sheltering",
                  "Insightful Fortification", "Insightful Dodge", "Insightful Combat Mastery", "Insightful Spell Resistance"]},
    "healer": {
        "Prefix": ["CON", "ABIL1", "Fortification", "Sheltering", "Wizardry", "ABIL2", "Spell Saves", "Resistance"],
        "Suffix": ["CON", "ABIL1", "Healing Amplification", "Potency", "Natural Armor", "Protection", "Dodge", "Sheltering", "Combat Mastery"],
        "Extra": ["Insightful CON", "Insightful ABIL1", "Insightful Physical Sheltering", "Insightful Magical Sheltering",
                  "Insightful Spell Power", "Insightful Fortification", "Insightful Dodge", "Insightful Spell Saves"]},
}
BASELINE_PREFS["trapsmith"] = copy.deepcopy(BASELINE_PREFS["melee"])
#: Cannith Armor / Shield / Orb Enhancement progression used as the plain weapon's enchantment [D, frozen copy of
#: ``leveling_gear.WEAPON_PLUS`` as of round 6, index = character level - 1].
BASELINE_WEAPON_PLUS = (1, 1, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 6, 6, 6, 6, 6, 6, 6, 7, 7, 8, 10, 11, 12, 12, 12, 13, 13, 13, 14)

#: Reference build per engine [D, frozen]: the first build of the engine (Leveling-tagged, else KB, else kit pool) whose gear is readable,
#: with the audit build b992d454 (melee-twf) forced so that measurements are comparable with audit-gear-sets 5.
#: ``main`` / ``off`` / ``armor`` are the types worn by that build (``off``: shield, orb or weapon family), frozen from its gear, EXCEPT for
#: the engines of :data:`ARCANE_ENGINES` (round 9): their reference is an ARCANE build (a Dark Apostate cleric in plate is not what a wizard wears)
#: and the baseline wears the arcane kit, a plain Club + Orb + Cannith Robe [D]; the pool is not locked to those types (see :meth:`Pools._type_ok`).
#: dc-caster was 8baa3f7d until 2026-12-24: its author rebuilt it as a plain caster (ddobuildhub, edited 2026-12-21), so the rule above was applied
#: again and gives bd066aac (Arcane Trickster 20, Leveling-tagged).
#: Mirrored in tests/engine/fixtures/r7_wp12/reference_builds.json (a test keeps both equal).
ARCANE_ENGINES = ("caster", "caster-cold", "dc-caster", "warlock-eb")
REFERENCE_BUILDS: dict[str, dict] = {
    'melee-twf': {"id": "b992d454", "race": "Duergar", "main": "Dwarven Axe", "off": {"kind": "weapon", "type": "Dwarven Axe"}, "armor": "Light"},
    'melee-swf': {"id": "41e45cbc", "race": "Half-Orc", "main": "Dagger", "off": None, "armor": "Light"},
    'melee-thf': {"id": "0ece05d2", "race": "Dragonborn", "main": "Great Sword", "off": None, "armor": "Medium"},
    'melee-snb': {"id": "1a4cb612", "race": "Dhampir Dark Bargainer", "main": "Bastard Sword", "off": {"kind": "shield", "type": "Large Shield"}, "armor": "Medium"},
    'handwraps': {"id": "f7621d06", "race": "Warforged", "main": "Handwraps", "off": None, "armor": "Docent"},
    'bow': {"id": "e2caaad4", "race": "Wood Elf", "main": "Longbow", "off": None, "armor": "Medium"},
    'thrower': {"id": "071001ae", "race": "Warforged", "main": "Throwing Dagger", "off": None, "armor": "Docent"},
    'crossbow': {"id": "10d35682", "race": "Eladrin", "main": "Light Crossbow", "off": {"kind": "orb", "type": "Rune Arm"}, "armor": "Light"},
    'repeater': {"id": "269e3c78", "race": "Eladrin", "main": "Repeating Heavy Crossbow", "off": {"kind": "orb", "type": "Rune Arm"}, "armor": "Medium"},
    'caster': {"id": "ec85824c", "race": "Human", "main": "Club", "off": {"kind": "orb", "type": "Orb"}, "armor": "Cloth"},
    'caster-cold': {"id": "eda3d5ce", "race": "Dragonborn", "main": "Club", "off": {"kind": "orb", "type": "Orb"}, "armor": "Cloth"},
    'dc-caster': {"id": "bd066aac", "race": "Eladrin", "main": "Club", "off": {"kind": "orb", "type": "Orb"}, "armor": "Cloth"},
    'warlock-eb': {"id": "053fdb9a", "race": "Duergar", "main": "Club", "off": {"kind": "orb", "type": "Orb"}, "armor": "Cloth"},
    'ki-caster': {"id": "3cb9873b", "race": "Warforged", "main": "Quarterstaff", "off": None, "armor": "Docent"},
    'tank': {"id": "1e272185", "race": "Purple Dragon Knight", "main": "Bastard Sword", "off": {"kind": "shield", "type": "Tower Shield"}, "armor": "Heavy"},
    'healer': {"id": "a8e06c4c", "race": "Aasimar", "main": "Longsword", "off": {"kind": "shield", "type": "Tower Shield"}, "armor": "Heavy"},
}

Pick = namedtuple("Pick", "item augs synth")     # one worn item: name, tuple of augment names, ("weapon", type, plus) for a synthetic weapon, ("implement", type, level) for a synthetic implement
Pick.__new__.__defaults__ = ((), None)
SHIELD_TYPES = ("Buckler", "Small Shield", "Large Shield", "Tower Shield")
ORB_TYPES = ("Orb", "Rune Arm", "RuneArm")
SHIELD_RANK = {"Buckler": 0, "Small Shield": 1, "Large Shield": 2, "Tower Shield": 3}

# --------------------------------------------------------------------------- proxy weights (pre-filter only, D)
#: Static per-unit value of an effect for the pre-filter. They only order candidates before the exact (stats + damage + survival)
#: marginal screen; a wrong weight costs recall, never a wrong score. Evidence D, swept through ``proxy_top``.
_PW_COMMON = {"Hitpoints": 0.02, "HitpointsPercent": 1.5, "PRR": 0.15, "MRR": 0.08, "ACBonus": 0.6, "NaturalArmor": 0.6, "DodgeBonus": 0.6,
              "EnchantArmor": 0.6, "ShieldEnchantment": 0.5, "FalseLife": 0.02, "Fortification": 0.03, "SaveBonus": 0.2, "SpellResistance": 0.03,
              "AbilityBonus:Constitution": 1.2, "MovementSpeed": 0.03, "DR": 0.05, "MaxDexBonus": 0.1}
_PW = {
    "melee": {"Weapon_Enchantment": 4.0, "Weapon_Attack": 0.4, "Weapon_Damage": 0.8, "Weapon_AttackAndDamage": 1.2, "Weapon_BaseDamage": 6.0,
              "Doublestrike": 1.8, "Weapon_Alacrity": 2.0, "WeaponAlacrityClass": 1.5, "Weapon_Keen": 2.0, "MeleePower": 1.0,
              "Weapon_AttackAndDamageCritical": 0.3, "SneakAttackDamage": 0.3, "SneakAttackAttack": 0.2, "FortificationBypass": 0.05,
              "Weapon_CriticalMultiplier19To20": 4.0, "AbilityBonus:Strength": 2.5, "AbilityBonus:Dexterity": 1.8, "TacticalDC": 0.15,
              "KiHit": 1.0, "WeaponOtherDamageBonus": 0.0},
    "ranged": {"Weapon_Enchantment": 4.0, "Weapon_Attack": 0.4, "Weapon_Damage": 0.8, "Weapon_AttackAndDamage": 1.2, "Weapon_BaseDamage": 6.0,
               "Doubleshot": 1.8, "Weapon_Alacrity": 2.0, "WeaponAlacrityClass": 1.5, "Weapon_Keen": 2.0, "RangedPower": 1.0,
               "Weapon_AttackAndDamageCritical": 0.3, "SneakAttackDamage": 0.3, "SneakAttackAttack": 0.2, "FortificationBypass": 0.05,
               "Weapon_CriticalMultiplier19To20": 4.0, "AbilityBonus:Dexterity": 2.5, "AbilityBonus:Strength": 1.0},
    "caster": {"SpellPower": 0.35, "UniversalSpellPower": 0.9, "SpellDC": 4.0, "SpellLore": 0.05, "UniversalSpellLore": 0.2,
               "SpellCriticalDamage": 0.1, "SpellPenetrationBonus": 0.4, "SpellPoints": 0.02, "CasterLevel": 3.0, "MaxCasterLevel": 2.0,
               "AbilityBonus:Intelligence": 2.0, "AbilityBonus:Wisdom": 2.0, "AbilityBonus:Charisma": 2.0, "SpellPointCostPercent": -0.1,
               "ImplementInYourHands": 1.0, "EldritchBlastD6": 3.0, "Weapon_Enchantment": 0.3},
    "tank": {"ThreatBonusMelee": 0.03, "Weapon_Enchantment": 1.0, "Weapon_Attack": 0.2, "AbilityBonus:Strength": 1.0, "PRR": 0.25,
             "MRR": 0.15, "ACBonus": 1.0, "ShieldEnchantment": 1.0, "SecondaryShieldBash": 0.02, "DodgeBonus": 1.0},
    "healer": {"HealingAmplification": 0.3, "SpellPower": 0.25, "UniversalSpellPower": 0.7, "SpellDC": 0.5, "CasterLevel": 2.0,
               "AbilityBonus:Wisdom": 2.0, "AbilityBonus:Charisma": 1.5, "SpellPoints": 0.02, "SpellCriticalDamage": 0.05},
}
_PW["trapsmith"] = dict(_PW["melee"], SkillBonus=0.0)


HEAVY_ENGINES = ("healer", "melee-twf", "melee-snb")      # see PARAMS eval_budget_heavy
