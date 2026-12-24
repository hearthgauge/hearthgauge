"""Constants, the pools and name universes, the DC landing model, and the small data types (``Contrib``, ``Opt``) of the linear model.

Depends on nothing inside the package (only ``stats``, ``wear`` and ``gearsets`` for tables).
"""
from __future__ import annotations

from typing import NamedTuple
import collections
import dataclasses
import re

from .. import gearsets, stats, wear


ROOT = gearsets.ROOT
SLOTS = ("Weapon1", "Weapon2", "Armor", "Helmet", "Goggles", "Necklace", "Cloak", "Bracers", "Gloves", "Belt", "Boots",
         "Ring1", "Ring2", "Trinket")                                     # design 3.1 (Quiver is added for bows)
ABILITIES = ("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma")
INTRINSIC_SLOTS = ("Weapon1", "Weapon2", "Armor")                          # slots whose worth is not only the sum of their effects
SHIELD_KINDS = wear.SHIELD_KINDS
ORB_TYPES = gearsets.ORB_TYPES
SCALE = 10 ** 8                                                            # log J is scaled to integers by this factor
AMOUNT_UNIT = 10                                                           # amounts of a query total are integers in 1/10
FLOOR_PENALTY = 3.0                                                        # log J lost per relative floor shortfall (D, design 3.4 "P large")
SENTIENT_FILIGREES = 10                                                    # src#maint-mecaniques 558-564: 10 on the sentient weapon ...
SENTIENT_MIN_LEVEL = 20                                                    # gearsets.PARAMS sentient_min_level
SHORTLIST = 40                                                             # intrinsic residuals: top N items by linear score (design 3.4)
SHORTLIST_PER_KIND = 40                                                    # same N per armour kind, shield type and orb (was 14: finding 17)
AUG_COST = int(1e-5 * SCALE)                                               # objective cost of one slotted augment (log J): a zero-value augment is never placed
LS_PASSES = 6                                                              # passes of the plain single-slot swap search (bounded)
LS_TOP = 12                                                                # candidates per slot by linear score (at least 10) ...
LS_SOLVER = 6                                                              # ... plus this many of the solver's shortlist (linear score + residual)
LS_LIMIT = 1.0                                                             # CP-SAT seconds per candidate of the swap search
# CP-SAT budgets are deterministic (round 10 CPU audit, owner request 2026-12-01): one search thread and ``max_deterministic_time`` instead of a
# wall-clock limit, so a run gives the same gear on any machine and under any load, and costs one core per solve whatever ``workers`` is
# (``workers`` still forks the engine evaluations). A limit of L "seconds" in the code is L x SOLVER_DTIME_PER_S deterministic units: 0.25 is the
# median rate of one CP-SAT thread on the Oracle VM (aarch64) measured on 3 KB builds at levels 12 and 30 (src#maint-perf-cpu-audit-2026-11-30),
# so the budgets keep about the search effort a single thread had there. SOLVER_WALL_CAP x L is only a runaway guard (the run would then be
# load dependent again; reported as "wall_capped" in the solve's result).
SOLVER_DTIME_PER_S = 0.25
SOLVER_WALL_CAP = 20.0
UNOBTAINABLE = re.compile(r"founder|no longer available|can no longer be (?:obtained|acquired)|unobtainable|discontinued", re.I)
_LEVEL_SUFFIX = re.compile(r"\s*\((?:level|Level)\s*\d+\)\s*$")
ENGINE_CAPPED = ("mrr", "dodge_eff")                                       # the stats engine applies these caps itself (mrr_eff, dodge_eff)


def artifact_filigree_cap(ml: int) -> int:
    """Filigree slots of a minor artifact by its minimum level: 3 (ML29), 4 (ML30-32), 5 (ML33+) (src#maint-mecaniques 564).
    Below ML29 (no such artifact in the data) the smallest documented value is used."""
    return 5 if ml >= 33 else 4 if ml >= 30 else 3


def total_filigree_cap(level: int) -> int:
    """All equipped filigrees (sentient weapon + artifact) by character level: 15 from 33, 14 at 30-32, 13 at 29, 11 at 20-28 (mecaniques.md 560)."""
    return 15 if level >= 33 else 14 if level >= 30 else 13 if level >= 29 else 11 if level >= 20 else 0


#: Effect types that the stats engine totals in ONE ``Pool.total`` call (so "highest only" runs across them): pool id -> member types.
#: The pool id is the type whose synthetic effect probes the pool (it is a member of this pool and of no other listed here).
POOL_MEMBERS = {
    "Weapon_Damage": ("Weapon_Damage", "Weapon_AttackAndDamage", "WeaponDamageBonusClass", "WeaponDamageBonusDamageType"),
    "Weapon_Attack": ("Weapon_Attack", "Weapon_AttackAndDamage", "WeaponAttackBonusClass", "WeaponAttackBonusDamageType"),
    "Weapon_Enchantment": ("Weapon_Enchantment", "Weapon_EnchantmentClass"),
    "Weapon_CriticalRange": ("Weapon_CriticalRange", "WeaponCriticalRangeClass"),
    "Weapon_CriticalMultiplier": ("Weapon_CriticalMultiplier", "WeaponCriticalMultiplierClass"),
    "Weapon_Keen": ("Weapon_Keen", "WeaponKeenDamageType"),
    "Weapon_Alacrity": ("Weapon_Alacrity", "WeaponAlacrityClass"),
    "ACBonus": ("ACBonus", "EnchantArmor"),
    "SpellPenetrationBonus": ("SpellPenetrationBonus", "SongSpellPenetration"),
    "CasterLevelSpell": ("CasterLevelSpell", "CasterLevelSchool"),
    "MaxCasterLevelSpell": ("MaxCasterLevelSpell", "MaxCasterLevelSchool"),
}
TYPE_POOLS: dict = collections.defaultdict(list)
for _pid, _members in POOL_MEMBERS.items():
    for _t in _members:
        TYPE_POOLS[_t].append(_pid)
ALACRITY_POOL = "Weapon_Alacrity"
#: Item names the stats engine reads (``_item_in(name)`` also takes the effects whose Item is "All"): an effect for "All" is one
#: contribution per name, so that it competes with the effects naming one (highest only ignores Item).
SAVE_NAMES = ("Fortitude", "Reflex", "Will")
SPELL_ELEMENTS = tuple(e for e in stats.SPELL_ELEMENTS if e != "Light/Alignment")      # "Light" and "Light/Alignment" are one pool in the engine
SPELL_SCHOOLS = tuple(stats.SPELL_SCHOOLS)
SKILL_NAMES = tuple(stats.SKILL_ABILITY)
ENERGY_NAMES = ("Acid", "Cold", "Electric", "Fire", "Sonic", "Negative", "Light", "Poison", "Force", "Lawful", "Chaos", "Good", "Evil")
NAME_UNIVERSE = {"AbilityBonus": ABILITIES, "SaveBonus": SAVE_NAMES, "SpellPower": SPELL_ELEMENTS, "SpellLore": SPELL_ELEMENTS,
                 "SpellCriticalDamage": SPELL_ELEMENTS, "SpellDC": SPELL_SCHOOLS, "SkillBonus": SKILL_NAMES,
                 "EnergyResistance": ENERGY_NAMES, "EnergyAbsorbance": ENERGY_NAMES}
LIGHT_POOLED = frozenset({"SpellPower", "SpellLore", "SpellCriticalDamage"})
#: Types the stats engine reads with an Item filter (``_item_in``); every other type is totalled over all its effects whatever their Item
#: ("All" or a name): one query, no name.
ITEM_READ = frozenset(NAME_UNIVERSE) | {"SkillBonusAbility", "CasterLevel", "MaxCasterLevel", "CasterLevelSpell", "MaxCasterLevelSpell",
                                        "SaveNoFailOn1", "DR"}

ENGINE_TO_ROLE = {"melee-twf": "melee", "melee-swf": "melee", "melee-thf": "melee", "melee-snb": "melee", "handwraps": "melee",
                  "bow": "ranged", "thrower": "ranged", "crossbow": "ranged", "repeater": "ranged", "caster": "caster",
                  "caster-cold": "caster", "warlock-eb": "caster", "dc-caster": "dc_caster", "ki-caster": "ki_caster",
                  "tank": "tank", "healer": "healer"}
CASTER_ROLES = frozenset({"caster", "dc_caster", "ki_caster", "healer", "support"})
STEP_BY_TYPE = {"Hitpoints": 20.0, "SpellPoints": 40.0, "FalseLife": 20.0, "SpellPower": 10.0, "UniversalSpellPower": 10.0,
                "PRR": 10.0, "MRR": 10.0, "Fortification": 10.0, "FortificationBypass": 10.0, "HealingAmplification": 10.0}
STEP_DEFAULT = 4.0
EHP_CAP = 1e9                                                              # EHP of a sheet the monster cannot hurt at all
CURVE_MIN = 0.02                                                           # curves only for queries worth more than this in log J at 25 steps
BAD_SLOT_PREFIXES = ("Thunderforged", "Deck Curse")                        # not choosable augment slots (see src#maint-notes-gearopt)


ENDGAME_SCENARIO = "P_endgame"   # see Problem.__init__

# DC figure (owner request 2026-11-26: "the DCs must count when they are the build's goal").
DC_SAVE_R10 = 105.0       # [C] mean save of a level-36 mob at R10: research-claims #21 ("120-130 for a reliable R10 instakill, 140+ for no fail")
DC_SAVE_PER_SKULL = 1.5   # [C] src#wiki-Reaper_difficulty "+1.5 to saves per skull" (= monsters.PARAMS reaper_saves_per_skull)
DC_SAVE_MIX = ((0.7, 15), (0.3, 45))   # [D] 70 % of mobs spread uniformly over mean +- 15, 30 % (weak or strong save of their kind)
                                       # over +- 45: every DC point from about 60 up moves the landing chance, so a gear search that starts
                                       # far below the content still sees the DC (a single +- 15 band was flat below 84 at R6)
CONTENT_SKULL = {"leveling": 0, "solo_r1_r3": 2, "solo_r4_r7": 6, "solo_r8_r10": 10, "raid": 6}   # [D] skull the DC figure assumes per content


def mob_save(level: int, skull: float) -> float:
    """Mean save of an ordinary mob of the content: DC_SAVE_R10 at level 36 R10, -1.5 per skull below, proportional to the level below 36 [C/D]."""
    return (DC_SAVE_R10 - DC_SAVE_PER_SKULL * (10.0 - float(skull))) * min(1.0, max(1, int(level)) / 36.0)


def dc_landing(dc: float, level: int = 36, skull: float = 6) -> float:
    """Mean chance that a mob of the content FAILS a save against ``dc``: d20 + save >= DC saves, a natural 1 always fails and a natural 20
    always saves (E), so p_fail = clamp((DC - 1 - save) / 20, 0.05, 0.95), averaged over the mob saves of DC_SAVE_MIX around the mean."""
    m, tot = mob_save(level, skull), 0.0
    for w, spread in DC_SAVE_MIX:
        ps = [max(0.05, min(0.95, (float(dc) - 1.0 - (m + d)) / 20.0)) for d in range(-spread, spread + 1)]
        tot += w * sum(ps) / len(ps)
    return tot / sum(w for w, _ in DC_SAVE_MIX)


class Contrib(NamedTuple):
    """One effect reduced to the linear model: ``amount`` added to query ``q`` in the stacking group ``g``."""
    q: tuple            # (effect type, item qualifier or None, percent flag, weapon index or None)
    g: tuple            # (bonus type, value): the "highest only" group inside the query
    mode: str           # "highest" or "always" (effects.bonus_mode)
    amount: float


@dataclasses.dataclass
class Opt:
    """A candidate reduced to the model: an item, an augment, an inline choice of an item or a filigree."""
    name: str
    kind: str                                                  # item | aug | inline | fil
    contribs: tuple = ()
    sets: dict = dataclasses.field(default_factory=dict)       # set name -> pieces carried
    grants: dict = dataclasses.field(default_factory=dict)     # slot type -> slots granted
    slots: dict = dataclasses.field(default_factory=dict)      # items: slot key -> count of global augment slots
    inline: tuple = ()                                         # items: per inline slot, a tuple of Opt choices
    minor_artifact: bool = False
    fil_cap: int = 0                                           # filigree slots of a minor artifact (by its minimum level)
    suppress: bool = False                                     # augment: ``suppress_set_bonus`` (the host item's own set no longer counts)
    sentient: bool = False
    resid: float = 0.0                                         # intrinsic residual (log J), items of intrinsic slots
    alts: tuple = ()                                           # names merged into this candidate (same signature)
    lin: float = 0.0                                           # linear score used for shortlists


# ---------------------------------------------------------------------------------------------------------------------
# problem: build, context, evaluator
# ---------------------------------------------------------------------------------------------------------------------
def _flat(values: dict) -> dict:
    """Numeric scalars of a sheet's ``values`` and the numeric entries of its dicts as ``key.sub``."""
    out = {}
    for k, v in values.items():
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            out[k] = float(v)
        elif isinstance(v, dict):
            for s, x in v.items():
                if isinstance(x, (int, float)) and not isinstance(x, bool):
                    out[f"{k}.{s}"] = float(x)
    return out


def _slot_key(t: str, tier) -> str:
    return t if tier is None else f"{t}|{tier}"


def _is_craft(name: str) -> bool:
    return name.startswith("Cannith Crafted ")


def family(name: str) -> str:
    """Family of an item name: ``Coat of the Wanderer (level 12)``, ``Epic X`` and ``Legendary X`` share the family of ``X``."""
    n = _LEVEL_SUFFIX.sub("", name)
    for pre in ("Legendary ", "Epic "):
        if n.startswith(pre):
            n = n[len(pre):]
    return n


def _tier_rank(name: str) -> int:
    return 2 if name.startswith("Legendary ") else 1 if name.startswith("Epic ") else 0


W_EPS = 2e-7                      # a query whose weight is below this (per unit) is dead: its contributions leave the model
