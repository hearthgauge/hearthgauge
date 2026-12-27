"""Active abilities: table of damaging actives and a cooldown-limited rotation priced with damage/'s own hit function.

Two tables live in ``data/actives/``:

* ``parsed_actives.json``: generated from the DDO Builder cache (``cache.load().trees`` descriptions, ``feats``) by
  :func:`build_tables`. Every row carries the cache path it was read from; numbers read out of the game text are level E
  (the text is the game's own), their interpretation (a "+60% damage" strike is one weapon hit with a x1.6 scalar) is M.
* ``curated_actives.json``: hand-written rows for abilities whose text does not carry the numbers or the shape
  (Cleave family, Action Boost, Epic Moment, Manyshot...), each with a source and an evidence level.

:func:`rotation_for` selects the actives a build owns, schedules them greedily for a window under an animation-time
assumption (``params.json``, level D), and returns a per-ability breakdown. Damage is expressed in main-hand-hit
equivalents (``hit_eq``) so it can be priced by ``damage.weapon_hit``; ``damage_rotation`` is the same result in the
format ``damage.evaluate(..., rotation={"actives": [...]})`` already accepts. Nothing here edits damage/ or score.py.

Evidence levels: E exact (game text / XML), M modelled, C calibrated (none here), D default (assumed).
"""
from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "actives"
PARSED_PATH = DATA_DIR / "parsed_actives.json"
CURATED_PATH = DATA_DIR / "curated_actives.json"
PARAMS_PATH = DATA_DIR / "params.json"

POLICIES = ("sustained_single_target", "burst")

# Fallbacks when params.json is absent. Every value is level D (see params.json for the sources and the reasoning).
DEFAULT_PARAMS = {
    "anim_s": None,                # [D] null = one auto-attack swing slot (60/APM s), as params.json; animation time of one special attack / activation (see src#maint-notes-actives)
    "global_cd_s": 0.0,            # [D] no extra global cooldown beyond the animation (none documented)
    "window_s": 60.0,
    "warmup_s": 60.0,
    "action_boost_cooldown_s": 30.0,
    "epic_moment_cooldown_s": 300.0,
    "epic_moment_duration_s": 30.0,
    "default_buff_duration_s": 20.0,
    "riders_on_actives": True,
    "n_targets_default": 3,
    "dot_stacks_used": 1,
    "flat_unscaled_element_default_spell_power": True,
    "anim_mode": "swing_slot",
    "ability_offhand": True,       # [D] a melee ability also swings the off hand (jg meleeCalc.ts:505-523)
    "ki_per_s": 5.0,               # [D] same as damage.PARAMS['ki']
    "ki_pool": 100.0,              # [D]
    "ki_per_s_cap_boost": 0.0,
    "sp_regen_per_s": 0.0,         # [D] same as damage.PARAMS
    "default_cooldown_s": 6.0,     # [D] used only when a damaging active has no readable cooldown
    "ability_doublestrike": "cleave",  # [D] which abilities can doublestrike: "none" | "cleave" | "all" (wiki: only "many Cleave attacks")
    "shield_attack_hit_factor": 1.0,
    "dot_stacks_unsourced": 1,         # [D] simultaneous stacks of a DoT whose text gives no stacking rule (Shot Wound); interval 1..2, see INTERVALS
    "ki_strike_doublestrike": False,   # [D] True lets ki strikes (strikes with a Ki cost) doublestrike even when ability_doublestrike is 'cleave'; see INTERVALS
    "cooldown_override": {},           # {active id: seconds}: replaces a cooldown (the interval runs of rotation_intervals use it)
    "festering_duration_s": 6.0,       # [D] seconds a Festering Wound stack ticks per Cruel Cut use (text gives no duration; = the 6 s cooldown); interval 0..12
    "magical_ambush_scale_pct": 50.0,  # [E 0.5 without Master of Trickery, spells/rotation._ambush_spec] share of Force Spell Power the Magical Ambush dice of Mage Hand scale with; interval 50..100
    "debuffs_enabled": True,           # [D] price the build's own target debuffs (fortification shred, vulnerability) at their uptime; see price_debuff
    "debuff_save_fail_rate": 0.5,      # [D] share of uses whose save-negated debuff lands (target saves are not modelled); interval 0..1, INTERVALS['debuff_save']
    "unstated_debuff_duration_s": 6.0,  # [D] length of a debuff whose text gives none (the Sunder feat text says six seconds); interval 0..60 clamped to the cooldown
    "passive_debuff_uptime": 1.0,      # [D] share of the fight a no-cooldown debuff (Horizon Walker Marking) is on the target; interval 0..1
    "fort_stack_mode": "max",          # [D] "max" = only the strongest fortification shred counts; "sum" = one per source group stacks (upper reading)
    "typed_target_applies": False,     # [D] a debuff limited to some creature types (Jade Strike) when the scenario target declares none: not applied (False) / applied (True)
}

#: Unsourced mechanics priced as an interval [D, 2026-12-06]. ``low`` / ``high`` are the parameter values that give the LOWER / UPPER damage reading; the point
#: estimate of :func:`rotation_for` uses the DEFAULT_PARAMS value. :func:`rotation_intervals` re-runs the rotation at both ends. A confidence flag must be
#: computed on the upper reading (owner decision Q2), never on the point alone.
INTERVALS = {
    "shot_wound_stacks": {"param": "dot_stacks_unsourced", "low": 1, "high": 2, "level": "D",
                          "label": "Shot Wound (Shoot First) stacks",
                          "source": "Inquisitive.tree.xml: Ask Questions Later refers to 'at least one stack of Shot Wound', so it stacks; no count or rule is given"},
    "ki_strike_doublestrike": {"param": "ki_strike_doublestrike", "low": False, "high": True, "level": "D",
                               "label": "ki strikes doublestrike",
                               "source": "wiki Doublestrike: only 'many Cleave attacks' doublestrike since U45; no source for ki strikes either way"},
    "whirlwind_cooldown": {"param": "cooldown_override", "low": {"Feat/Whirlwind Attack": 10.0}, "high": {"Feat/Whirlwind Attack": 5.0}, "level": "D",
                           "label": "Whirlwind Attack cooldown 10 s .. 5 s",
                           "source": "ddocompendium 2024 snapshot says 5 s (stale); the Builder text has none"},
    "debuff_save": {"param": "debuff_save_fail_rate", "low": 0.0, "high": 1.0, "level": "D",
                    "label": "save-negated debuffs land 0 % .. 100 % of the uses",
                    "source": "Feats.xml Sunder / Improved Sunder, Shintao Jade Strike, Battle Engineer Shatter Defenses: 'a successful save negates this effect'; the target's save bonus is not in the repository"},
    "debuff_duration": {"param": "unstated_debuff_duration_s", "low": 0.0, "high": 60.0, "level": "D",
                        "label": "debuff of unstated length lasts 0 s .. its cooldown",
                        "source": "Shintao Jade Strike and Battle Engineer Shatter Defenses give no duration; the point value 6 s is the Sunder feat's stated length (Feats.xml)"},
    "debuff_passive_uptime": {"param": "passive_debuff_uptime", "low": 0.0, "high": 1.0, "level": "D",
                              "label": "Horizon Walker Marking on the target 0 % .. 100 % of the fight",
                              "source": "HorizonWalker.tree.xml Mark Target: no duration, 4 s cooldown to re-mark; uptime against a boss is not stated"},
    "fort_stacking": {"param": "fort_stack_mode", "low": "max", "high": "sum", "level": "D",
                      "label": "fortification shred of different sources: strongest only .. stacks (one per source group)",
                      "source": "no source says whether Sunder, Marking, Shattering Strike, Cracking Attack and Armor Destruction stack; HorizonWalker.tree.xml only says Marks do not stack with other players' Marks"},
    "debuff_target_type": {"param": "typed_target_applies", "low": False, "high": True, "level": "D",
                           "label": "type-limited debuff (Jade Strike) applies to an undeclared target: no .. yes",
                           "source": "Shintao Jade Strike text: only aberrations, extraplanar creatures and undead"},
    "festering_duration": {"param": "festering_duration_s", "low": 0.0, "high": 12.0, "level": "D",
                          "label": "Festering Wound ticks 0 s .. 12 s per Cruel Cut use",
                          "source": "Ravager tree: 1d6 Poison every 2 seconds per stack, max 10 stacks; no stack duration is stated (Cruel Cut cooldown is 6 s)"},
    "mage_hand_ambush": {"param": "magical_ambush_scale_pct", "low": 50.0, "high": 100.0, "level": "D",
                         "label": "Mage Hand Magical Ambush scales 50 % .. 100 % of Force Spell Power",
                         "source": "ArcaneTrickster tree: Mage Hand 'does apply magical ambush'; the scaling is 0.5, or 1.0 with Master of Trickery (spells/rotation.py _ambush_spec); whether the Mage Hand hit gets the Master rank is not stated"},
    "throw_boom_cooldown": {"param": "cooldown_override", "low": {"Unyielding Sentinel/Unyielding Sentinel: Throw the Boom": 120.0}, "high": {"Unyielding Sentinel/Unyielding Sentinel: Throw the Boom": 20.0}, "level": "D",
                            "label": "Throw the Boom cooldown 120 s .. 20 s",
                            "source": "UnyieldingSentinel.tree.xml Throw the Boom: no cooldown in the text; 20 s is Knight's Challenge, the Sentinel's other taunt"},
    "multitude_cooldown": {"param": "cooldown_override", "low": {"Feat/Multitude of Missiles": 60.0}, "high": {"Feat/Multitude of Missiles": 8.0}, "level": "D",
                           "label": "Multitude of Missiles cooldown 60 s .. 8 s",
                           "source": "Feats.xml: 'shares a cooldown with Manyshot' [E, point value = Manyshot's 8 s]; the low end 60 s (Whirling Blades' timer) stays as the reading if the shared timer is longer than the Builder text says [D]"},
}


# --------------------------------------------------------------------------------------------- text parsing
_NUM = r"(\d+(?:\.\d+)?)"
_RANK_LIST = re.compile(r"\[(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)+)\]")


def resolve_ranks(text: str, rank: int = 1) -> str:
    """Replace ``[5/10/15]`` by the value of the given rank (1-based, clamped)."""
    def pick(m):
        vals = m.group(1).split("/")
        return vals[min(max(rank, 1), len(vals)) - 1]
    return _RANK_LIST.sub(pick, text)


def max_rank_in(text: str) -> int:
    """Largest number of values in a ``[a/b/c]`` list of the text (1 when there is none)."""
    return max([len(m.group(1).split("/")) for m in _RANK_LIST.finditer(text)] or [1])


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _seconds(value: str, unit: str) -> float:
    v = float(value)
    return v * 60.0 if unit.lower().startswith("m") else v


_CD_PATTERNS = (
    re.compile(r"cooldown\s*[:=]?\s*(?:of\s+)?" + _NUM + r"\s*(seconds?|secs?|minutes?|mins?|s)\b", re.I),
    re.compile(_NUM + r"[ -]*(seconds?|secs?|minutes?|mins?)[ -]+cooldown", re.I),
)
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "five": 5, "ten": 10}
_CD_WORD = re.compile(r"cooldown\s*[:=]?\s*(?:of\s+)?(one|two|three|five|ten)\s+(seconds?|minutes?)\b", re.I)   # "Cooldown one minute" (Whirling Blades) [E]
_PCT_DAMAGE = re.compile(r"(?:deals?:?\s*)?\+\s*" + _NUM + r"\s*%\s*(?:weapon\s+)?damage\b(?!\s*(?:against|vs|versus|to helpless|from|when|while|with))", re.I)
_PCT_SPECIFIC = re.compile(r"(?:Deals?:?\s*)\+\s*" + _NUM + r"\s*%\s*(?:weapon\s+)?damage\b(?!\s*(?:against|vs|versus|to helpless|from|when|while|with))", re.I)
_NOT_ATTACK = re.compile(r"wands?,? (?:and )?scrolls|damage and healing of your wands", re.I)
_DOT_EVERY = re.compile(r"every\s+" + _NUM + r"\s*seconds?", re.I)
_STACKS = re.compile(r"[Ss]tacks?\s+(?:up to\s+)?(\d+)\s+times", re.I)
_DOT_DURATION = re.compile(r"Duration:?\s*" + _NUM + r"\s*seconds?|for\s+" + _NUM + r"\s*seconds?", re.I)
_W_BONUS = re.compile(r"\+\s*" + _NUM + r"\s*\[W\]")
_CRIT_RANGE = re.compile(r"\+\s*(\d+)\s*Critical Threat Range", re.I)
_CRIT_MULT = re.compile(r"\+\s*(\d+)\s*Critical (?:Damage )?Multiplier", re.I)
_AOE = re.compile(r"\bAOE\b|all (?:nearby )?enem|every (?:enemy|creature|opponent)|enemies (?:around|in a|in front|in an|caught|nearby|struck)|"
                  r"nearby enem|\bcone\b|in a (?:wide )?(?:line|arc)|\barc\b|hits? all|around you|area around|small area|"
                  r"Cleave", re.I)
_TWICE = re.compile(r"\btwice\b|two attacks|two strikes", re.I)
_KI_COST = re.compile(r"(?:Activation )?Cost:?\s*" + _NUM + r"\s*Ki|Activation cost:?\s*" + _NUM + r"\s*Ki|Spend " + _NUM + r" Ki", re.I)
_SP_COST = re.compile(r"(?:Activation )?Cost:?\s*" + _NUM + r"\s*(?:SP|spell points?)|Cost:?\s*" + _NUM + r"\s*Spell Points", re.I)
_HP_COST = re.compile(r"Expend\s+" + _NUM + r"\s+hit points", re.I)
_PER_REST = re.compile(r"(?:use this|Usable)\s+(\d+)\s+times? per rest", re.I)
_DICE_LEVEL = re.compile(r"(\d+)d(\d+)\s*(?:\+\s*(\d+))?\s+(?:additional\s+)?([A-Za-z]+(?: and [A-Za-z]+)?)\s+damage\s+per\s+(character|caster|monk|rogue|[a-z]+)\s+level", re.I)
_DICE_AND_BEFORE = re.compile(r"(\d+)d(\d+)\s*(?:\+\s*(\d+))?\s+([A-Za-z]+)\s+and\s+$", re.I)
_RIDER_PER_LEVEL = re.compile(r"(?<=\s)\+\s*(\d+)\s+([A-Za-z]+)\s+damage\s+per\s+(?!character\b|caster\b)([a-z]+)\s+level", re.I)
_DICE_DOT_LEVEL = re.compile(r"(\d+)d(\d+)\s+damage\s+per\s+(character|caster)\s+level\s+(?=every\s+\d)", re.I)
_DICE_PLAIN = re.compile(r"(\d+)d(\d+)\s*(?:\+\s*(\d+))?\s+(?:additional\s+)?(?:(?:([A-Z][a-z]+(?: and [A-Z][a-z]+)?)\s+damage(?!\s+per)|damage(?=\s+that\s+scales?\s+with)))", re.I)
_FLAT_NUM = re.compile(r"(?:dealing|deals?|inflicts?)\s+(\d{2,5})\s+(?:additional\s+)?([A-Z][a-z]+)\s+(?:energy\s+)?damage", re.I)
# the figure is "N%" or "Nx"; with none ("scales with Melee Power", "scales with the higher of Melee or Ranged power") the text states 100 % [E, game text], 2026-12-16
_SCALING = re.compile(r"scal\w+\s+with\s+(?:the\s+highest\s+of\s+)?(?:" + _NUM + r"\s*(%|x)\s*)?(?:of\s+)?(?:(?:your|the)\s+)?([A-Za-z ]*?)(Melee Power|Ranged Power|Spell Power|Power)", re.I)
_MAX_CL = re.compile(r"(?:up to )?a max(?:imum)? (?:Caster )?Level of (\d+)", re.I)
_DURATION = re.compile(r"for\s+" + _NUM + r"\s*(seconds?|secs?|minutes?|mins?)\b", re.I)
_DURATION_NEXT = re.compile(r"for\s+(?:the\s+)?next\s+" + _NUM + r"\s*(seconds?|secs?|minutes?|mins?)\b", re.I)    # "For the next 6 seconds, you gain ..." (Engines)
_SHARES = re.compile(r"[Ss]hares (?:its |a )cooldown with ([A-Za-z' ]+?)[.,;]|[Ss]hares a cooldown with ([A-Za-z' ]+?)\.", re.I)

# Buffs an active grants for a duration (priced by re-evaluating damage.py with the changed sheet).
_BUFF_POWER = re.compile(r"\+\s*" + _NUM + r"\s*(?:Action Boost |Morale |Insight |Sacred |Enhancement |Psionic |Primal |Profane |Competence )?(?:bonus )?(?:to )?(Melee and Ranged Power|Melee Power and Ranged Power|Melee Power|Ranged Power)", re.I)
# Doublestrike / Doubleshot buffs [E, game text], 2026-12-06: "N% (Morale|Action Boost) bonus to [melee|main hand] Doublestrike" with or without a "+" or a
# "gain a" (Quick Strike, Seize the Moment, Block and Cut, Action Boosts), "+N Melee Doublestrike" (A Thousand Cuts, no %), and "gains N doubleshot"
# (Whirling Blades). The type word is kept: a Morale bonus does not stack with another Morale bonus (wiki Doublestrike, Morale section).
_DS_NAME = r"(?:(?:\(?main hand\)?|melee|ranged|off hand)\s+)?(Doublestrike|Doubleshot)"
_BUFF_DS = re.compile(r"\+?\s*" + _NUM + r"\s*%\s*(?:(Morale|Action Boost|Insight|Sacred|Profane|Alchemical|Primal|Quality|Artifact|Enhancement)\s+)?(?:\w+\s+)?(?:bonus\s+)?(?:to\s+)?" + _DS_NAME, re.I)
_BUFF_DS_FLAT = re.compile(r"\+\s*" + _NUM + r"\s+(?:Melee\s+|Ranged\s+|Main Hand\s+)?(Doublestrike|Doubleshot)\b(?!\s*%)", re.I)
_BUFF_DS_GAINS = re.compile(r"\bgains?\s+" + _NUM + r"\s+" + _DS_NAME, re.I)
_BUFF_DS_B = re.compile(r"(Doublestrike|Doubleshot)[^.\n]{0,30}?\+\s*" + _NUM + r"\s*%", re.I)
_DS_BOTH = re.compile(r"Doublestrike\s+and\s+Doubleshot|Doubleshot\s+and\s+Doublestrike", re.I)
# "+1 Ranged Power per Wisdom", "+5% Doubleshot per Monk class level" (Ten Thousand Stars): the per-unit suffix right after a buff, read from the text that follows it [E, game text], 2026-12-16
_PER_ABILITY = re.compile(r"\s*per\s+(Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma)\b", re.I)
_PER_CLASS_LEVEL = re.compile(r"\s*per\s+([A-Z][a-z]+(?: [A-Z][a-z]+)?)\s+class\s+levels?\b")
_WIELDING_SHURIKEN = re.compile(r"while wielding an?\s+Shuriken", re.I)
_DS_TYPE_TAIL = re.compile(r"\((Morale|Action Boost|Insight|Sacred|Profane|Alchemical|Primal|Quality|Artifact|Enhancement)\s+bonus(?:es)?\)", re.I)
_ABILITY_KEY = {"strength": "str", "dexterity": "dex", "constitution": "con", "intelligence": "int", "wisdom": "wis", "charisma": "cha"}
_BUFF_ALACRITY = re.compile(r"\+\s*" + _NUM + r"\s*%\s*(?:Action Boost |\w+ )?(?:bonus )?(?:to )?(?:Melee |Ranged )?(?:Attack Speed|Alacrity|Haste)", re.I)
_BUFF_WDICE = re.compile(r"\+\s*" + _NUM + r"\s*(?:\[W\]|Weapon Dice)", re.I)
# The "+" must not follow a digit or "]": "10d100+180 Cold damage" is the constant of a proc dice, not a flat weapon bonus [E, game text], 2026-12-16.
_BUFF_DMG = re.compile(r"(?<![\d\]])\+\s*" + _NUM + r"\s*(?:\w+ )?(?:bonus )?(?:to )?(?:damage rolls|Damage Rolls|weapon damage|Damage)\b(?!\s*(?:%|\s*vs|\s*against|Multiplier))", re.I)
# "Grants an ally +1[W] ..." (Heroic Companion), "A target of your choice is filled ... That target gains" (Crown of Summer): the caster is not the recipient.
_OTHER_RECIPIENT = re.compile(r"\bgrants an ally\b|\bA target of your choice\b", re.I)
_BUFF_CRIT_MULT = re.compile(r"gains? \+\s*(\d+)\s*Critical Damage Multiplier", re.I)

_SKIP_START = re.compile(r"^\s*(?:toggle:|imbue toggle:|passive[: ])", re.I)


_PASSIVE_WORD = re.compile(r"\bpassive\b", re.I)   # case-insensitive: the Hip Flask tail reads "these passive benefits"


def _first_cooldown(text: str):
    for pat in _CD_PATTERNS:
        m = pat.search(text)
        if m:
            return _seconds(m.group(1), m.group(2))
    m = _CD_WORD.search(text)
    return _seconds(str(_WORD_NUM[m.group(1).lower()]), m.group(2)) if m else None


def _style_of(text: str) -> str:
    head = text[:220]
    if re.search(r"Shield Attack|shield bash", head, re.I):
        return "shield"
    # "scales with 200% of melee or ranged power" names a power, not the attack type: judge the head without it first (engine loop 86); when nothing else
    # names a style, the whole head decides as before (Sunder, whose only style word is the power phrase, stays melee)
    stripped = re.sub(r"\b(?:melee|ranged)\s+(?:and|or|/)\s+(?:melee|ranged)\s+power", " ", head, flags=re.I)
    st = _style_of_head(stripped)
    # the head turns from melee to ranged only on an explicit "Ranged ... Attack" row: a passive that lists "Doubleshot" next to "Melee and Ranged Power" keeps its old style
    if st == "any" or (st == "ranged" and not re.search(r"Ranged\b[^.:]{0,40}\bAttack\b", stripped, re.I)):
        return _style_of_head(head)
    return st


def _style_of_head(head: str) -> str:
    # "Tactical Ranges Crossbow Attack" is the XML's own typo of "Ranged" (Artificer_BattleEngineer.tree.xml, Shatter Defenses (Crossbow)) [E, 2026-12-06]
    if re.search(r"Ranged|Ranges\b|Archery|Single Shot|Manyshot|shot\b", head, re.I) and not re.search(r"Melee", head, re.I):
        return "ranged"
    if re.search(r"Melee|Cleave|Rush|Tactical|strike", head, re.I):
        return "melee"
    return "any"


def _dice_entries(text: str) -> list:
    out = []
    level_spans = []
    for m in _DICE_LEVEL.finditer(text):
        level_spans.append(m.span())
        n, s, plus = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        per = m.group(5).lower()
        cap = _MAX_CL.search(text[m.end(): m.end() + 80])
        out.append({"n": n, "s": s, "plus": plus, "element": m.group(4).title(), "per_level": per,
                    "level_cap": int(cap.group(1)) if cap else None})
        lead = _DICE_AND_BEFORE.search(text[: m.start()])
        if lead:
            # "1d6 Fire and 1d4 Force damage per Caster Level" (Henshin Mystic Ki Bolt): the first die shares the per-level clause [E, game text], 2026-12-16
            level_spans.append((lead.start(), m.start()))
            out.append({"n": int(lead.group(1)), "s": int(lead.group(2)), "plus": int(lead.group(3) or 0), "element": lead.group(4).title(),
                        "per_level": per, "level_cap": int(cap.group(1)) if cap else None})
    for m in _RIDER_PER_LEVEL.finditer(text):
        if any(a <= m.start() < b for a, b in level_spans):
            continue                            # "1d6 +3 Fire damage per Monk level": already the plus of the dice entry above
        # "1d6 Acid Damage +1 Acid Damage per Monk level" (Porous Soul): a flat rider per class level, n = 0 [E, game text], 2026-12-16
        out.append({"n": 0, "s": 0, "plus": int(m.group(1)), "element": m.group(2).title(), "per_level": m.group(3).lower(), "level_cap": None})
    for m in _DICE_DOT_LEVEL.finditer(text):
        # "Shot Wound deals 1d6 damage per Character Level every 2 seconds for 12 seconds" (no element word) [E text, element D = untyped]
        level_spans.append(m.span())
        out.append({"n": int(m.group(1)), "s": int(m.group(2)), "plus": 0, "element": "Untyped", "per_level": m.group(3).lower(),
                    "level_cap": None, "stacks_unsourced": not re.search(r"\bstack", text, re.I)})
    for m in _DICE_PLAIN.finditer(text):
        if any(a <= m.start() < b for a, b in level_spans):
            continue
        # no element word only before "that scales with" ("an additional 10d6 damage that scales with 200% of Melee or Ranged Power", the Falconry Hunting Bird): untyped [D, 2026-12-16];
        # a bare "NdM damage" elsewhere is a cap, a split or a rider already priced elsewhere ("up to a maximum of 15d4+60 damage"), so it stays unparsed
        out.append({"n": int(m.group(1)), "s": int(m.group(2)), "plus": int(m.group(3) or 0), "element": (m.group(4) or "Untyped").title(),
                    "per_level": None, "level_cap": None})
    for m in _FLAT_NUM.finditer(text):
        out.append({"n": 0, "s": 0, "plus": int(m.group(1)), "element": m.group(2).title(), "per_level": None, "level_cap": None})
    for d in out:
        # damage over time: "... every 2 seconds ... Duration: 8 seconds" right after the dice
        pos = text.find(f"{d['n']}d{d['s']}") if d["n"] else -1
        tail = text[pos: pos + 220] if pos >= 0 else ""
        ev = _DOT_EVERY.search(tail)
        if ev:
            dur = _DOT_DURATION.search(text[pos:])
            dsec = float(next(g for g in dur.groups() if g)) if dur else None
            d["interval_s"] = float(ev.group(1))
            d["ticks"] = max(1, int(dsec // float(ev.group(1)))) if dsec else None
            st = _STACKS.search(tail + text[pos + 220: pos + 400])
            d["max_stacks"] = int(st.group(1)) if st else 1
    return out


def _scaling_of(text: str):
    m = _SCALING.search(text)
    if not m:
        return None
    kind = m.group(4).lower()
    word = (m.group(3) or "").strip().lower()
    stat = "melee" if "melee" in kind else "ranged" if "ranged" in kind else "spell"
    if stat == "spell" and word:
        stat = "spell:" + word.split()[-1]
    if m.group(1) is None:
        if stat not in ("melee", "ranged"):
            return None                         # no figure and no Melee / Ranged Power named: keep the spell-power default of the pricing
        if re.search(r"\bhigher of\b", word) and re.search(r"\bmelee\b", word) and stat == "ranged":
            stat = "max"                        # "the higher of Melee or Ranged power" (Grandmaster Strikes) [E, game text], 2026-12-16
        pct = 100.0
    else:
        pct = float(m.group(1)) * (100.0 if m.group(2).lower() == "x" else 1.0)     # "3x Melee Power" is 300 %
    return {"pct": pct, "stat": stat}


def _parse_ds_buff(text: str, lined: str, b: dict) -> None:
    """Fill ``b`` with the doublestrike / doubleshot buff of ``text`` (and its bonus type, ``ds_type``); ``lined`` keeps the line breaks."""
    m = _BUFF_DS.search(text)
    val = name = btype = None
    if m:
        val, btype, name = float(m.group(1)), m.group(2), m.group(3)
    else:
        m = _BUFF_DS_FLAT.search(text) or _BUFF_DS_GAINS.search(text)
        if m:
            val, name = float(m.group(1)), m.group(m.lastindex)
        else:
            m = _BUFF_DS_B.search(lined)          # a "+N%" on the line after the name (Action Hero: "...Doublestrike and Doubleshot" / "+50% ... Movement Speed")
            if m:
                val, name = float(m.group(2)), m.group(1)
    if val is None:
        return
    keys = ["doublestrike", "doubleshot"] if _DS_BOTH.search(text[max(0, m.start() - 2): m.end() + 40]) else ["doublestrike" if name.lower() == "doublestrike" else "doubleshot"]
    for k in keys:
        b[k] = val
    if m.re is _BUFF_DS:
        # "+50% Doublestrike, +50% Doubleshot, and +5 Assassinate DCs (Morale bonuses)": the other stat of the same sentence has its own number [E, game text], 2026-12-16
        end = m.end()
        for m2 in _BUFF_DS.finditer(text, end):
            if _SENTENCE.search(text[end:m2.start()]):
                break
            k2 = "doublestrike" if m2.group(3).lower() == "doublestrike" else "doubleshot"
            if k2 not in b:
                b[k2] = float(m2.group(1))
                btype = btype or m2.group(2)
                if not btype:
                    mt = _DS_TYPE_TAIL.search(text, m2.end())
                    if mt and not _SENTENCE.search(text[m2.end():mt.start()]):
                        btype = mt.group(1)
    if btype:
        b["ds_type"] = btype.title()
    mc = _PER_CLASS_LEVEL.match(text, m.end())
    if mc and len(keys) == 1 and keys[0] in b and not ({"doublestrike", "doubleshot"} - {keys[0]}) & set(b):   # a second stat of the sentence has its own amount: not scaled
        b["ds_per_class_level"] = mc.group(1)         # the value is per level of that class: resolved against the sheet by ``buff_gain``
    if "doubleshot" in b and _WIELDING_SHURIKEN.search(text):
        b["weapon_groups"] = ["Shuriken"]             # Ten Thousand Stars: "while wielding a Shuriken"
    if "doubleshot" in b and re.search(r"throwing (?:dagger|knife) missile attack", text, re.I):
        b["weapon_groups"] = ["Throwing Dagger"]      # [E] Vistani.tree.xml:1215 Whirling Blades: "Your throwing knife gains 100 doubleshot", 2026-12-06


def parse_buffs(text: str) -> dict:
    """Numeric buffs read out of an activation text: power, doublestrike, alacrity, extra [W], flat damage, crit multiplier.

    ``text`` may keep its line breaks: the trailing-number doublestrike form never reads across a line.
    """
    lined = re.sub(r"[ \t]+", " ", text)
    text = _norm(text)
    b: dict = {}
    if _OTHER_RECIPIENT.search(text):
        return b          # the buff goes to an ally, not to the caster's own sheet [E, game text], 2026-12-16
    m = _BUFF_POWER.search(text)
    if m:
        b["power"] = float(m.group(1))
        b["power_kind"] = "ranged" if m.group(2).lower() == "ranged power" else "melee" if m.group(2).lower() == "melee power" else "both"
        ma = _PER_ABILITY.match(text, m.end())
        if ma:
            b["power_per_ability"] = _ABILITY_KEY[ma.group(1).lower()]      # "+1 Ranged Power per Wisdom": the power is per point of that ability score
    _parse_ds_buff(text, lined, b)
    m = _BUFF_ALACRITY.search(text)
    if m:
        b["alacrity"] = float(m.group(1))
    m = _BUFF_WDICE.search(text)
    if m:
        b["w"] = float(m.group(1))
    m = _BUFF_CRIT_MULT.search(text)
    if m:
        b["crit_mult"] = float(m.group(1))
    m = _BUFF_DMG.search(text)
    if m and re.search(r"Action Boost|Activate|for \d+ seconds|Epic Moment", text, re.I):
        b["damage"] = float(m.group(1))
    return b


def parse_description(text: str, rank: int = 1, name: str = "") -> dict:
    """Parse one enhancement / selection / feat description into a flat dict of readable numbers (all level E text reads).

    Keys (only when present): cooldown_s, pct_damage, w_bonus, crit_range, crit_mult, aoe, hits, style, ki_cost, sp_cost,
    hp_cost, per_rest, dice [{n,s,plus,element,per_level,level_cap}], scaling {pct,stat}, duration_s, buffs{}, shares,
    kind, is_active.
    """
    lined = resolve_ranks(text or "", rank)
    raw = _norm(lined)
    if not raw:
        return {}
    pm = _PASSIVE_WORD.search(raw)
    cut = pm.start() if pm else -1
    if cut > 20:
        raw = raw[:cut].strip()       # the passive tail (e.g. "Passive: +10 Melee Power", "you also gain these passive benefits") is not part of the activation
        lm = _PASSIVE_WORD.search(lined)
        if lm and lm.start() > 0:
            lined = lined[:lm.start()]
    out: dict = {}
    cd = _first_cooldown(raw)
    if cd is not None:
        out["cooldown_s"] = cd
    m = None if _NOT_ATTACK.search(raw) else (_PCT_SPECIFIC.search(raw) or _PCT_DAMAGE.search(raw))
    if m and not re.search(r"attack|strike|shot|Deals", raw[:400], re.I):
        m = None
    if m:
        out["pct_damage"] = float(m.group(1))
    m = _W_BONUS.search(raw)
    if m:
        out["w_bonus"] = float(m.group(1))
        out["w_is_passive"] = bool(re.search(r"\bPassive\b|\bWhile\b|\bwhile\b|gains?\s+\+\d+\[W\]", raw[: m.start() + 20]))
    m = _CRIT_RANGE.search(raw)
    if m:
        out["crit_range"] = int(m.group(1))
    m = _CRIT_MULT.search(raw)
    if m:
        out["crit_mult"] = int(m.group(1))
    if _AOE.search(raw[:400]):
        out["aoe"] = True
    out["hits"] = 2 if _TWICE.search(raw[:400]) else 1
    out["style"] = _style_of(raw)
    for key, pat in (("ki_cost", _KI_COST), ("sp_cost", _SP_COST), ("hp_cost", _HP_COST), ("per_rest", _PER_REST)):
        m = pat.search(raw)
        if m:
            out[key] = float(next(g for g in m.groups() if g))
    dice = _dice_entries(raw)
    if dice:
        out["dice"] = dice
    sc = _scaling_of(raw)
    if sc:
        out["scaling"] = sc
    m = _SHARES.search(raw)
    if m:
        out["shares"] = (m.group(1) or m.group(2)).strip()
    md = _DURATION.search(raw)
    if md:
        out["duration_s"] = _seconds(md.group(1), md.group(2))
    buffs = parse_buffs(lined)
    if buffs:
        out["buffs"] = buffs
        durs = _buff_durations(raw, buffs)
        if durs:
            out["buff_durations_s"] = durs
            out["duration_s"] = max(durs.values())
        elif "duration_s" not in out:
            mn = _DURATION_NEXT.search(raw)       # a buff text that only says "For the next N seconds" had no duration at all (Aggression Engine)
            if mn:
                out["duration_s"] = _seconds(mn.group(1), mn.group(2))
    out["kind"] = classify(raw, name, out)
    out["is_active"] = out["kind"] != "passive"
    return out


_SENTENCE = re.compile(r"(?<=[.!])\s+(?=[A-Z])")
_BUFF_KEY_OF = {"power": "power", "doublestrike": "doublestrike", "doubleshot": "doubleshot", "alacrity": "alacrity", "w": "w", "damage": "damage", "crit_mult": "crit_mult"}


def _buff_durations(raw: str, buffs: dict) -> dict:
    """``{buff key: seconds}`` when the sentences of an activation give DIFFERENT durations to different buffs (Renegade Tactical Engine: "For the next 6 seconds,
    you gain +20 Melee Power ... For the next 20 seconds, you gain +10% Doublestrike"), else ``{}`` (one duration: ``duration_s``). Each buff takes the
    duration of the sentence that grants it [E text]; a buff found in no sentence with a duration is left out (it keeps ``duration_s``)."""
    found: dict = {}
    for sent in _SENTENCE.split(raw):
        md = _DURATION.search(sent) or _DURATION_NEXT.search(sent)
        if not md:
            continue
        secs = _seconds(md.group(1), md.group(2))
        for k in parse_buffs(sent):
            if k in buffs and k in _BUFF_KEY_OF and k not in found:
                found[k] = secs
    return found if len(set(found.values())) > 1 else {}


def classify(raw: str, name: str, p: dict) -> str:
    """Kind of ability: epic_moment, epic_strike, action_boost, strike (weapon attack with +%/[W]), cleave, spell_like, buff, utility, passive."""
    head = raw[:260]
    if _SKIP_START.match(raw):
        return "passive"
    if re.search(r"Epic Moment", head):
        return "epic_moment"
    if re.search(r"Epic Strike\s*:", raw[:300]) or re.search(r"Epic Strike", name):
        if "pct_damage" in p or re.search(r"attack", head, re.I):
            return "epic_strike"
        return "epic_strike"
    if re.search(r"Action Boost", head) and re.search(r"Action Boost\s*:|Activate|Choose an action boost", head, re.I):
        return "action_boost"
    if p.get("buffs") and re.search(r"\+\s*\d+\s+Action Boost bonus", head, re.I):
        return "action_boost"      # Vanguard: Action Boost Power: "+30 Action Boost bonus to Melee and Ranged Power", no verb [E, 2026-12-16]
    if re.search(r"Action Boost\s*:", name or "") and p.get("buffs"):
        return "action_boost"      # "Nature's Warrior: Action Boost: Double Strike": the text carries no verb, the item name says it [E, 2026-12-06]
    if "Cleave" in head and "pct_damage" in p:
        return "cleave"
    if "pct_damage" in p or ("w_bonus" in p and not p.get("w_is_passive")
                             and re.search(r"Attack\s*:|Activate|Cleave|Strike\s*:", head)):
        return "strike"
    if "dice" in p and ("cooldown_s" in p or re.search(r"Activate|Spell-?Like|SLA|Activation", head, re.I)):
        return "spell_like"
    if p.get("buffs") and ("cooldown_s" in p or re.search(r"Activate|Activation", head, re.I)):
        return "buff"
    if "cooldown_s" in p or re.search(r"\bActivate\b", head):
        return "utility"
    return "passive"


# --------------------------------------------------------------------------------------------- table building
def _flatten_tree_rows(trees: dict) -> list:
    rows = []
    for tname, tree in trees.items():
        for it in tree.get("items", []):
            item_ranks = int(it.get("ranks") or 1)
            variants = [(None, it.get("description") or "", it)]
            for sel in it.get("selections") or []:
                variants.append((sel.get("name"), sel.get("description") or "", sel))
            for sel_name, desc, node in variants:
                if not desc:
                    continue
                # a selection with its own rank count (Great Summoner: 1) keeps it, not the element's
                ranks = int((node.get("ranks") if sel_name else None) or item_ranks)
                n_rank = max(ranks, max_rank_in(desc))
                by_rank = {}
                parent = parse_description(it.get("description") or "", 1, it["name"]) if sel_name else {}
                for r in range(1, n_rank + 1):
                    p = parse_description(desc, r, it["name"])
                    if p and parent:
                        for k in ("cooldown_s", "ki_cost", "sp_cost"):
                            if k not in p and k in parent:
                                p[k] = parent[k]
                                p.setdefault("inherited_from_parent", []).append(k)
                    if p:
                        by_rank[r] = p
                if not by_rank:
                    continue
                first = by_rank[1]
                rows.append({
                    "id": f"{tname}/{it['name']}" + (f"/{sel_name}" if sel_name else ""),
                    "tree": tname, "tree_kind": tree.get("kind"), "item": it["name"], "selection": sel_name,
                    "ranks": ranks, "tier": it.get("tier"), "clickie": bool(it.get("clickie")),
                    "parsed": first if n_rank == 1 else None, "by_rank": by_rank if n_rank > 1 else None,
                    "source": f"data/cache/trees.json :: {tname} :: {it['name']}" + (f" :: {sel_name}" if sel_name else "")
                              + " (DDO Builder V2 Enhancement/Destiny XML description)",
                    "level": "E",
                })
    return rows


def _feat_rows(feats: dict) -> list:
    rows = []
    for name, f in feats.items():
        desc = f.get("description") or ""
        if not desc or name.startswith(("Past Life", "Half-Elf Dilettante")):
            continue
        p = parse_description(desc, 1, name)
        if not p or p.get("kind") == "passive":
            continue
        rows.append({"id": f"Feat/{name}", "tree": None, "tree_kind": "feat", "item": name, "selection": None, "ranks": 1,
                     "tier": None, "clickie": False, "parsed": p, "by_rank": None, "owned_when": {"feat": name},
                     "source": f"data/cache/feats.json :: {name} (DDO Builder V2 Feat XML description)", "level": "E"})
    return rows


def _worth_keeping(row: dict) -> bool:
    plist = [row["parsed"]] if row["parsed"] else list((row["by_rank"] or {}).values())
    return any(p.get("is_active") and p.get("kind") != "passive" for p in plist)


def _load_cache():
    """``cache.load()``, imported late."""
    from . import cache
    return cache.load()


def build_tables(data=None, write: bool = True) -> dict:
    """Parse every tree item and selection of the cache; write ``data/actives/parsed_actives.json``; return rows and coverage.

    Coverage numbers: items scanned, items with an activation (kind != passive), damaging ones (strike, cleave, epic_strike,
    spell_like, buff with numbers), those whose cooldown is readable, and those with a priced shape.
    """
    if data is None:
        data = _load_cache()
    rows = [r for r in _flatten_tree_rows(data.trees) if _worth_keeping(r)]
    rows += [r for r in _feat_rows(data.feats) if _worth_keeping(r)]
    cov = coverage(rows, data)
    table = {"version": 1, "generated_from": "ddoengine.cache trees (data/cache/trees.json)", "coverage": cov, "rows": rows}
    if write:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        PARSED_PATH.write_text(json.dumps(table, ensure_ascii=False, indent=1), encoding="utf-8")
        _JSON_FILES.clear()
    return table


def _plist(row: dict) -> list:
    return [row["parsed"]] if row.get("parsed") else list((row.get("by_rank") or {}).values())


DAMAGING_KINDS = ("strike", "cleave", "epic_strike", "spell_like")


def coverage(rows: list, data=None) -> dict:
    """Parsing coverage over the rows (and over the cache when given)."""
    scanned = 0
    if data is not None:
        for t in data.trees.values():
            for it in t.get("items", []):
                scanned += 1 + len(it.get("selections") or [])
    kinds: dict = {}
    dmg = cd_ok = priced = 0
    for r in rows:
        p = _plist(r)[0]
        kinds[p["kind"]] = kinds.get(p["kind"], 0) + 1
        if p["kind"] in DAMAGING_KINDS:
            dmg += 1
            if "cooldown_s" in p:
                cd_ok += 1
            if "pct_damage" in p or "w_bonus" in p or p.get("dice"):
                priced += 1
    return {"items_and_selections_scanned": scanned, "active_rows": len(rows), "by_kind": kinds, "damaging_rows": dmg,
            "damaging_with_cooldown": cd_ok, "damaging_with_a_priced_shape": priced,
            "damaging_without_cooldown": dmg - cd_ok}


# --------------------------------------------------------------------------------------------- loading tables
_CACHE: dict = {}


_PARAMS_VALUES: dict = {}
_COVERAGE: dict = {}


def _copy_json(v):
    """Copy of parsed JSON (dicts and lists are rebuilt, scalars shared): what ``copy.deepcopy`` gives on these, without its memo."""
    if isinstance(v, dict):
        return {k: _copy_json(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy_json(x) for x in v]
    return v


def _file_cached(store: dict, path, build):
    """``build(parsed json of path)`` kept in ``store`` per (path, mtime, size), like :func:`_json_file`; a read or parse error is raised and not cached."""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    hit = store.get(key)
    if hit is None:
        hit = build(_json_file(path))
        if len(store) > 16:
            store.clear()
        store[key] = hit
    return hit


def load_params() -> dict:
    """Rotation parameters (params.json over DEFAULT_PARAMS); each carries its source in the file.

    The file's values are parsed once per (path, mtime, size); every call gets its own copy of the nested ones."""
    p = dict(DEFAULT_PARAMS)
    if PARAMS_PATH.exists():
        # a missing file falls back to DEFAULT_PARAMS (documented); an unreadable or malformed one must not be hidden
        try:
            values = _file_cached(_PARAMS_VALUES, PARAMS_PATH, lambda raw: _copy_json(raw.get("values", {})))
        except (OSError, ValueError) as e:
            raise ValueError(f"cannot read rotation parameters {PARAMS_PATH}: {e}") from e
        for k, v in values.items():
            p[k] = _copy_json(v)
    return p


_JSON_FILES: dict = {}


def _json_file(path) -> dict:
    """``json.loads`` of ``path``, parsed once per (path, mtime, size): rotation_for runs on every build-aware damage evaluate and
    used to re-read params.json and the 663 KB parsed table each time. Callers must not mutate the result (copy what they hand out).
    A read or parse error is raised and not cached."""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    hit = _JSON_FILES.get(key)
    if hit is None:
        hit = json.loads(path.read_text(encoding="utf-8"))
        if len(_JSON_FILES) > 16:
            _JSON_FILES.clear()
        _JSON_FILES[key] = hit
    return hit


def _with_row_fixes(parsed: list, fixes: dict) -> list:
    """``parsed`` with the ``dice`` / ``scaling`` of ``fixes["rows"]`` (params.json ``parsed_row_fixes``) put over the stored ``parsed`` dict of each row id.

    The stored table is published data only the owner regenerates; the 2026-12-16 parser fixes reach it through this patch [E, game text]."""
    patch = fixes.get("rows") or {}
    if not patch:
        return parsed
    out = []
    for r in parsed:
        fx = patch.get(r.get("id"))
        if fx and r.get("parsed"):
            r = dict(r, parsed=dict(r["parsed"], **_copy_json(fx)))
        out.append(r)
    return out


def load_tables(refresh: bool = False) -> dict:
    """Both tables as {'parsed': [...], 'curated': [...]}; the parsed one is rebuilt from the cache when absent."""
    if not refresh and "tables" in _CACHE:
        return _CACHE["tables"]
    if PARSED_PATH.exists() and not refresh:
        parsed = json.loads(PARSED_PATH.read_text(encoding="utf-8")).get("rows", [])
    else:
        parsed = build_tables()["rows"]
    if PARAMS_PATH.exists() and not refresh:
        parsed = _with_row_fixes(parsed, _json_file(PARAMS_PATH).get("parsed_row_fixes") or {})
    curated = json.loads(CURATED_PATH.read_text(encoding="utf-8")).get("rows", []) if CURATED_PATH.exists() else []
    _CACHE["tables"] = {"parsed": parsed, "curated": curated}
    return _CACHE["tables"]


# --------------------------------------------------------------------------------------------- ownership
def _owned_tree_entries(build) -> list:
    out = []
    for lst in (getattr(build, "enhancements", None) or [], getattr(build, "destinies", None) or [], getattr(build, "reaper", None) or []):
        for e in lst:
            if e.get("unresolved"):
                continue
            out.append(e)
    return out


def owned_actives(build, data=None) -> list:
    """Rows (parsed or curated) the build owns, with the rank taken: [{'row', 'rank', 'origin'}].

    A curated row with the same id as a parsed row replaces it. Enhancement rows are owned when the build has the
    (tree, item) and, for selection rows, that selection; feat rows when the build lists the feat (``owned_when``).
    """
    from . import damage
    memo = damage._stance_memo
    if memo is None:
        return _owned_actives(build)
    # inside a damage.stance_memo() scope builds are read only (the gear search prices every candidate of a level on one snapshot build)
    key = ("actives.owned_actives", id(build))
    hit = memo.get(key)
    if hit is None or hit[0] is not build:
        hit = (build, _owned_actives(build))
        if len(memo) >= damage._STANCE_MEMO_MAX:
            memo.clear()
        memo[key] = hit
    return [dict(e) for e in hit[1]]


def _owned_actives(build) -> list:
    tabs = load_tables()
    entries = _owned_tree_entries(build)
    by_item: dict = {}
    for e in entries:
        by_item.setdefault((e["tree"], e["item"]), []).append(e)
    sel_rows = {(r["tree"], r["item"], r["selection"]) for r in tabs["parsed"] if r.get("selection")}
    feats = {f["name"] for f in (getattr(build, "feats", None) or [])}
    curated_ids = {r["id"] for r in tabs["curated"]}
    found, seen = [], set()
    for row in [r for r in tabs["parsed"] if r["id"] not in curated_ids] + tabs["curated"]:
        req = row.get("owned_when") or {}
        if row.get("tree") and row.get("item"):
            for e in by_item.get((row["tree"], row["item"]), []):
                if row.get("selection") is not None and e.get("selection") != row["selection"]:
                    continue
                if row.get("selection") is None and e.get("selection") and (row["tree"], row["item"], e["selection"]) in sel_rows:
                    continue   # the selection row speaks for this entry
                if row["id"] not in seen:
                    seen.add(row["id"])
                    found.append({"row": row, "rank": int(e.get("ranks") or 1), "origin": "enhancement"})
        elif "feat" in req and req["feat"] in feats:
            if row["id"] not in seen:
                seen.add(row["id"])
                found.append({"row": row, "rank": 1, "origin": "feat"})
        elif "tree_item" in req and tuple(req["tree_item"]) in by_item:
            if row["id"] not in seen:
                seen.add(row["id"])
                found.append({"row": row, "rank": 1, "origin": "curated"})
    return found


def _params_of(entry: dict) -> dict:
    row = entry["row"]
    if row.get("parsed"):
        return row["parsed"]
    if row.get("by_rank"):
        ranks = {int(k): v for k, v in row["by_rank"].items()}
        return ranks[min(max(entry["rank"], 1), max(ranks))] if entry["rank"] <= max(ranks) else ranks[max(ranks)]
    return {}


# --------------------------------------------------------------------------------------------- pricing
PHYSICAL = {"slash", "slashing", "bludgeoning", "piercing", "physical", "extra", "untyped",
            "bludgeon", "bane", "pierce", "bonus", "additional"}   # [E] spellings of the parsed dice table: physical dice take no Spell Power, 2026-12-16
_ELEMENT_ALIAS = {"electrical": "electric", "electricity": "electric"}   # [E] the sheet keys Electric Spell Power under "Electric", 2026-12-16


def _f(x, d=0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _damage():
    from . import damage
    return damage


def _vals_power(vals: dict, stat: str) -> float:
    if stat == "melee":
        return _f(vals.get("melee_power"))
    if stat == "ranged":
        return _f(vals.get("ranged_power"))
    if stat in ("max", "maxpower"):        # "the higher of your Melee and Ranged Power" (Sunder Evil text) [E]
        return max(_f(vals.get("melee_power")), _f(vals.get("ranged_power")))
    sp = vals.get("spell_power") or {}
    el = stat.split(":", 1)[1].title() if ":" in stat else ""
    if isinstance(sp, dict):
        return _f(sp.get(el), _f(vals.get("universal_spell_power")))
    return _f(sp)


TIMED_BUFF_MAX_S = 30.0      # [D] same boundary as the stats PARAMS toggle_max_burst_s: a buff this short is a click, not a stance left on
_TIMED_STANCE = re.compile(r"\bfor (?:the next |up to )?(\d+) seconds", re.I)      # as stats.stances._BURST_RX


class _Ctx:
    """Everything the pricing needs from the baseline evaluation of damage.py (kept in one place)."""

    dot_priced = False                        # True once a damage-over-time die was priced (read by ``rotation_for``: the leveling criteria re-price a rotation that carries one)
    price_memo: dict | None = None            # class default: a context built without ``__init__`` (tests) prices without the shared memo

    def __init__(self, sheet, engine, scenario, baseline, P, price_memo: dict | None = None):
        dmg = _damage()
        self.dmg = dmg
        self.price_memo = price_memo          # engine loop 21: ``dps_total`` of the nested evaluations, shared by the rotation_for calls of one evaluate (see ``_evaluated``)
        self.sheet, self.engine, self.P = sheet, engine, P
        self.pricing_errors: list = []
        self.vals = sheet["values"]
        self.spec = dmg.ENGINES[engine]
        self.kind = self.spec["kind"]
        self.scenario = scenario
        self.base = baseline if baseline is not None else dmg.evaluate(sheet, engine, scenario)
        self.det = self.base.get("details") or {}
        self.terms = self.base["terms"]
        self.melee = self.kind == "melee"
        self.power = _f(self.vals.get("melee_power" if self.melee else "ranged_power"))
        self.hit_mh = _f(self.det.get("hit_mh"))
        self.hit_oh = _f(self.det.get("hit_oh"))
        self.k_w = _f(self.det.get("k_weapon"), 1.0)
        self.ds = _f(self.det.get("ds_eff")) / 100.0
        mh_min, oh_min = _f(self.det.get("hits_mh_min")), _f(self.det.get("hits_oh_min"))
        # ``mh_min`` counts every shot (physical: apm * (1 + ds) * dual_shooter_shots); a special attack takes one attack round, which holds all the shots,
        # so the animation slot (60 / apm) divides the shots out; ``oh_part`` stays a ratio of hits per main-hand hit (engine loop 86)
        hit_rate = mh_min / (1.0 + self.ds) if mh_min > 0 else 0.0
        shots = max(1.0, _f(self.det.get("dual_shooter_shots"), 1.0))
        self.apm = hit_rate / shots
        self.ds_oh = _f(self.det["ds_oh"]) if "ds_oh" in self.det else self.ds
        self.oh_part = (oh_min * self.hit_oh / (self.hit_mh * hit_rate)) if (self.hit_mh > 0 and hit_rate > 0) else 0.0
        self.weapon = self._main_hand() if self.kind in ("melee", "ranged") else None
        auto = _f(self.terms.get("auto"))
        riders = _f(self.terms.get("sneak")) + _f(self.terms.get("imbue"))
        use_r = bool(P.get("riders_on_actives"))
        self.rider_factor = (1.0 + riders / auto) if (use_r and auto > 0) else 1.0
        self.weapon_dps = auto + (riders if use_r else 0.0)
        self.unit = self.hit_mh * self.k_w          # damage of one main-hand hit, mitigated
        self.pc = 1.0                               # critical confirmation, as damage.PARAMS p_confirm default
        if P.get("anim_s"):
            self.anim = float(P["anim_s"])
        else:
            self.anim = 60.0 / self.apm if self.apm > 0 else 1.0
        self.anim += _f(P.get("global_cd_s"))
        # typed stacking [E, wiki Doublestrike]: a Morale bonus does not stack with another Morale bonus; the sheet's own applied Morale rows are the floor
        self.morale = {"doublestrike": 0.0, "doubleshot": 0.0}
        # Morale clicks already priced, each {key: amount} with its uptime: a later Morale click only adds what it brings over the max of the Morale bonuses up
        # at the same time, the expected value of the max over independent windows ([M] 2026-12-06; the windows are independent for lack of a sourced phase)
        self.morale_clicks: list = []
        self.applied_names: set = set()
        for key in ("doublestrike", "doubleshot", "ranged_power", "melee_power"):
            for r in (sheet.get("breakdowns") or {}).get(key) or []:
                if not r.get("applied"):
                    continue
                self.applied_names.add(str(r.get("display") or ""))
                if key in self.morale and str(r.get("bonus")).lower() == "morale":
                    self.morale[key] = max(self.morale[key], _f(r.get("points", r.get("amount"))))
        # engine loop 148: the stances the values already carry (the sheet's own, plus those ``damage`` toggled on): their click buff is not added again
        on = set((sheet.get("context") or {}).get("stances") or ()) | set(self.vals.get("toggled_stances") or ())
        names = {r.get("name") for r in self.vals.get("stances_available") or [] if isinstance(r, dict)}
        self.stances_on = {label for name in on & names for label in stance_labels(name)}
        # the Action Boost alacrity the values already carry is the floor of a boost click's, whether the Action Boost stance was declared (the sheet's
        # applied rows) or toggled by ``damage`` (``action_boost_alacrity_up``, on top of what the sheet had)
        held = max((_f(r.get("points", r.get("amount"))) for r in (sheet.get("breakdowns") or {}).get("alacrity") or []
                    if r.get("applied") and str(r.get("bonus")).lower() == "action boost"), default=0.0)
        held += _f(self.vals.get("action_boost_alacrity_up"))
        if held:
            self.morale["alacrity"] = held

    # -- weapon-hit abilities ------------------------------------------------------------------
    def _main_hand(self):
        """The sheet's main-hand weapon; without one the stand-in the auto attacks use (scenario ``missing_weapon``)."""
        if self.vals.get("weapon_main"):
            return self.dmg._weapon(self.vals.get("weapon_main"), None)
        P = self.dmg.resolve_params(None, self.scenario or {})
        return self.dmg._main_weapon(self.vals, self.engine, self.dmg._target(self.scenario or {}, self.vals, P, []), P, [])

    def _hit_rule_inputs(self):
        """``(ac, mode, params, conf)`` of the target hit rule, once per context (``conf``: share of confirmed crits kept, 0 against crit immunity, fortification p_fort, read in every hit mode; ``ac`` and ``mode`` are ``None`` without a usable AC, all four when the target cannot be resolved)."""
        got = getattr(self, "_hit_inputs", None)
        if got is None:
            got = (None, None, None, None)
            try:
                P = self.dmg.resolve_params(None, self.scenario or {})
                t = self.dmg._target(self.scenario or {}, self.vals, P, [])
                # the fortification share and the crit immunity apply in every hit mode, as damage.physical._hit_rule applies them [E, wiki Fortification], 2026-12-16
                conf = 0.0 if t.get("crit_immune") else _f(t.get("p_fort"), 1.0)
                if ((self.scenario or {}).get("target") or {}).get("ac") is None:
                    got = (None, None, P, conf)
                else:
                    got = (t.get("ac"), {"const": "const", "ac": "ac"}.get(t.get("p_hit_mode")), P, conf)
            except (KeyError, ValueError, TypeError):
                got = (None, None, None, None)
            self._hit_inputs = got
        return got

    def hit_ratio(self, w_bonus=0.0, crit_range=0, crit_mult=0) -> float:
        """Hit of the modified weapon / hit of the plain weapon, from damage.weapon_hit.

        With a target AC the threat-face hit rule and the confirmation roll apply to each weapon as ``damage.physical`` applies them to the main hand
        (n_nt_hit and the AC confirmation); without one every face but the natural 1 hits (engine loop 136). The confirmation carries the target's
        fortification share and crit immunity in every mode (engine loop 143).
        """
        if not self.weapon:
            return 1.0
        w0 = self.weapon
        w1 = dict(w0, w=w0["w"] + w_bonus, F=w0["F"] + crit_range, mult=w0["mult"] + crit_mult, m1920=w0["m1920"] + crit_mult)
        pp, sk = _f(self.vals.get("pct_phys")), _f(self.vals.get("seeker"))
        ac, mode, Pd, conf = self._hit_rule_inputs()
        hs = []
        for w in (w0, w1):
            kw, pc = {}, self.pc
            if Pd is not None:
                pc = _f(Pd.get("p_confirm"), self.pc) * conf
            if ac is not None:
                hr = self.dmg.hit_rolls(w, ac, Pd, confirm_bonus=_f(self.vals.get("crit_confirm_bonus")), mode=mode)
                if hr["mode"] == "ac":
                    kw, pc = {"n_nt_hit": hr["n_nt_hit"]}, hr["p_confirm"] * conf
            hs.append(self.dmg.weapon_hit(w, self.power, pp, sk, pc, **kw)[0])
        return hs[1] / hs[0] if hs[0] > 0 else 1.0

    def special_ratio(self, p: dict) -> float:
        """``hit_ratio`` of the weapon hit of ability ``p``: its own [W], threat range and critical multiplier."""
        return self.hit_ratio(0.0 if p.get("w_is_passive") else _f(p.get("w_bonus")), int(_f(p.get("crit_range"))), int(_f(p.get("crit_mult"))))

    def weapon_units(self, p: dict) -> float:
        """Main-hand-hit equivalents of one use on ONE target (doublestrike, off hand, crit extension, [W] included)."""
        if not self.weapon or self.unit <= 0:
            return 0.0
        hits = float(p.get("hits", 1))
        scalar = 1.0 + _f(p.get("pct_damage")) / 100.0
        rel = self.special_ratio(p)
        oh = self.oh_part if (self.P.get("ability_offhand") and p.get("style") != "shield" and self.melee) else 0.0
        mode = self.P.get("ability_doublestrike", "cleave")
        can_ds = mode == "all" or (mode == "cleave" and p.get("kind") == "cleave")
        if self.P.get("ki_strike_doublestrike") and p.get("kind") == "strike" and p.get("ki_cost"):
            can_ds = True                   # [D] interval upper reading: ki strikes doublestrike (INTERVALS['ki_strike_doublestrike'])
        if "doublestrike" in p and isinstance(p["doublestrike"], bool):
            can_ds = p["doublestrike"]      # per-ability override in curated rows [D]
        if not can_ds:
            oh /= 1.0 + self.ds_oh          # ``oh_part`` holds the off-hand Doublestrike: gate it like the main hand (engine loop 147)
        return hits * scalar * rel * ((1.0 + (self.ds if can_ds else 0.0)) + oh)

    def _types_apply(self, types) -> bool:
        """Whether a damage limited to creature ``types`` applies: the declared target types decide, else the ``typed_target_applies`` interval (D, as for debuffs)."""
        have = _declared_types(self)
        if have:
            return bool({str(w).lower() for w in types} & have)
        return bool(self.P.get("typed_target_applies"))

    def flat_damage(self, p: dict, level: int) -> float:
        """Dice / flat damage of one use on one target, after Power or Spell Power scaling and the target factor (D)."""
        total = 0.0
        if p.get("target_types") and not self._types_apply(p["target_types"]):
            return 0.0                      # dice limited to some creature types (Fists of Light: undead) on a target that is not one
        for d in p.get("dice") or []:
            el = str(d.get("element", "")).lower()
            el = _ELEMENT_ALIAS.get(el, el)
            if el in ("constitution", "strength", "dexterity", "intelligence", "wisdom", "charisma"):
                continue
            n_dice = d["n"] + (_f(self.vals.get("sneak_dice")) * d.get("per_sneak_die", 0) if d.get("per_sneak_die") else 0.0)
            avg = n_dice * (d["s"] + 1) / 2.0 + d.get("plus", 0)
            if d.get("per_level"):
                lv = level
                if isinstance(d["per_level"], str) and d["per_level"] not in ("character", "caster"):
                    # "per Monk level" is the class level, not the character level [E, game text], 2026-12-16; a class the sheet does not list keeps the character level
                    cl = (((getattr(self, "sheet", None) or {}).get("context") or {}).get("class_levels") or {}).get(d["per_level"].title())
                    if cl:
                        lv = int(cl)
                if d.get("level_cap"):
                    lv = min(lv, d["level_cap"])
                avg *= lv
            if d.get("interval_s"):
                stacks = (self.P.get("dot_stacks_unsourced", 1) if d.get("stacks_unsourced")
                          else min(d.get("max_stacks", 1), self.P.get("dot_stacks_used", 1)))
                if d.get("stacks_fixed"):
                    stacks = d["stacks_fixed"]                  # N stacks applied by one use (Festering Wound 1/2/3)
                ticks = (self.P[d["ticks_param"]] / d["interval_s"]) if d.get("ticks_param") else (d.get("ticks") or 1)
                life = float(self.P.get("dot_life_s") or 0.0)         # [M] monster life = HP / first-pass DPS (leveling_criteria._dps), 2026-12-14; absent = every tick lands
                if life > 0:
                    ticks = min(ticks * d["interval_s"], life) / d["interval_s"]
                self.dot_priced = True
                avg *= ticks * stacks
            sc = p.get("scaling")
            if sc:
                pct = self.P.get(d["pct_param"], sc["pct"]) if d.get("pct_param") else d.get("pct", sc["pct"])   # per-die override (Magical Ambush scales at 50 % / 100 %)
                avg *= 1.0 + pct / 100.0 * _vals_power(self.vals, sc["stat"]) / 100.0
            elif el not in PHYSICAL and self.P.get("flat_unscaled_element_default_spell_power"):
                avg *= 1.0 + _vals_power(self.vals, "spell:" + el) / 100.0
            total += avg
        return total * self.k_w

    def _evaluated(self, tag: str, key, sheet: dict, scenario: dict) -> float | None:
        """``dps_total`` of ``damage.evaluate(sheet, engine, scenario)`` from the memo shared by the ``rotation_for`` calls of one ``damage.evaluate``
        (``price_memo``), or None when it is not there (no memo, or not computed yet). Keyed on the nested change (``tag`` and ``key``), the engine and the
        identity of the sheet and scenario the owner of the memo handed to every call: the objects outlive the memo, so an id cannot be reused. A float is shared, nothing mutable."""
        if self.price_memo is None:
            return None
        return self.price_memo.get((tag, key, self.engine, id(self.sheet), id(self.scenario)))

    def _remember(self, tag: str, key, value: float) -> None:
        if self.price_memo is not None:
            self.price_memo[(tag, key, self.engine, id(self.sheet), id(self.scenario))] = value

    # -- buffs ---------------------------------------------------------------------------------
    def _scaled_buffs(self, buffs: dict) -> dict:
        """``buffs`` with the per-ability power (``power_per_ability``) and per-class-level Doublestrike / Doubleshot (``ds_per_class_level``) resolved against the sheet."""
        pa, pc = buffs.get("power_per_ability"), buffs.get("ds_per_class_level")
        if not (pa or pc):
            return buffs
        out = {k: v for k, v in buffs.items() if k not in ("power_per_ability", "ds_per_class_level")}
        if pa and "power" in out:
            out["power"] = out["power"] * _f(self.sheet["values"].get(pa))             # the ability total of the sheet [M] (Ten Thousand Stars tooltip, effects._a_ability_value)
        if pc:
            lv = _f(((self.sheet.get("context") or {}).get("class_levels") or {}).get(pc))
            for k in ("doublestrike", "doubleshot"):
                if k in out:
                    out[k] = out[k] * lv
        return out

    def buff_gain(self, buffs: dict, floors: dict | None = None) -> float:
        """Fractional gain of dps_total while the buff is on, re-evaluating damage.py on a changed copy of the sheet.

        ``floors`` ({"doublestrike", "doubleshot"}) is the Morale already up (default: the sheet's own applied Morale)."""
        if not buffs or self.base["dps_total"] <= 0:
            return 0.0
        buffs = self._scaled_buffs(buffs)
        # a copy of the two levels written below (every write is an assignment of a top-level key of ``values``, the weapon dicts are copied
        # before they are changed, the alacrity dicts are rebuilt): the nested objects stay shared with ``self.sheet`` and ``damage.evaluate`` only reads them
        orig_buffs = buffs
        sh = dict(self.sheet)
        v = sh["values"] = dict(self.sheet["values"])
        pk = buffs.get("power_kind", "both")
        if "power" in buffs:
            if pk in ("melee", "both"):
                v["melee_power"] = _f(v.get("melee_power")) + buffs["power"]
            if pk in ("ranged", "both"):
                v["ranged_power"] = _f(v.get("ranged_power")) + buffs["power"]
        for k in ("doublestrike", "doubleshot"):
            if k in buffs:
                add = buffs[k]
                if str(buffs.get("ds_type", "")).lower() == "morale":
                    add = max(0.0, add - (self.morale if floors is None else floors)[k])          # Morale does not stack with the Morale already up
                if k == "doublestrike" and add:
                    # keep the sheet invariant of stats.weapons (offhand_doublestrike = doublestrike x 0.5, 0.65 Perfect TWF): the off hand follows the buff
                    ds0, oh0 = _f(v.get(k)), _f(v.get("offhand_doublestrike"))
                    perfect = bool(v.get("perfect_twf") or (getattr(self, "P", None) or {}).get("perfect_twf"))
                    ratio = oh0 / ds0 if ds0 > 0 else (0.65 if perfect else 0.5)       # [D] ratio of the sheet; 0.5 / 0.65 when it has no Doublestrike, 2026-12-16
                    v["offhand_doublestrike"] = oh0 + add * ratio
                v[k] = _f(v.get(k)) + add
        if buffs.get("power_per_bab"):
            bab = _f((self.sheet.get("context") or {}).get("bab"), _f(v.get("bab")))
            key = "ranged_power" if buffs.get("power_kind") == "ranged" else "melee_power"
            v[key] = _f(v.get(key)) + buffs["power_per_bab"] * bab        # "2x your Base Attack Bonus to Ranged Power" (Multitude of Missiles) [E]
        if "alacrity" in buffs:
            add_a = buffs["alacrity"]
            if buffs.get("alac_type") == "Action Boost":
                add_a = max(0.0, add_a - _f((self.morale if floors is None else floors).get("alacrity")))      # an Action Boost bonus does not stack with the Action Boost already up
            a = v.get("alacrity", 0.0)
            v["alacrity"] = {k: _f(x) + add_a for k, x in a.items()} if isinstance(a, dict) else _f(a) + add_a
            abc = v.get("alacrity_by_class")                   # round 7 (S3): damage._alacrity reads the families when the sheet has them
            if isinstance(abc, dict):
                v["alacrity_by_class"] = dict(abc, all=_f(abc.get("all")) + add_a)
        dm = buffs.get("damage_per_mod")
        if dm:      # "Insight bonus to damage equal to 1/2 of your Charisma modifier" (Divine Might) [E text]
            mod = math.floor((_f(v.get(dm["ability"])) - 10.0) / 2.0)
            buffs = dict(buffs, damage=buffs.get("damage", 0.0) + math.floor(max(0.0, mod) * dm["frac"]))
        for key in ("weapon_main", "weapon_off"):
            w = v.get(key)
            if not w:
                continue
            w = dict(w)
            if "w" in buffs:
                w["w"] = _f(w.get("w")) + buffs["w"]
            if "damage" in buffs:
                w["damage_bonus"] = _f(w.get("damage_bonus")) + buffs["damage"]
            if "crit_mult" in buffs:
                m = _f(w.get("crit_mult"), 2.0)
                w["crit_mult"] = m + buffs["crit_mult"]
                w["crit_mult_1920"] = _f(w.get("crit_mult_1920"), m + 1.0) + buffs["crit_mult"]
            v[key] = w
        mkey = None
        new = None
        if self.price_memo is not None:
            # the buffs as given (before ``damage_per_mod`` widens them: a function of the sheet) and the Morale floor in force fix the changed copy ``sh``
            mkey = (repr(sorted(orig_buffs.items())), repr(sorted((self.morale if floors is None else floors).items())))
            new = self._evaluated("buff", mkey, self.sheet, self.scenario)
        if new is None:
            try:
                new = self.dmg.evaluate(sh, self.engine, self.scenario)["dps_total"]
            except (ValueError, KeyError, ArithmeticError) as e:
                # a changed sheet the damage module refuses: record it, do not present it as "no gain" silently
                self.pricing_errors.append(f"{type(e).__name__}: {e}")
                return 0.0
            if mkey is not None:
                self._remember("buff", mkey, new)
        return max(0.0, new / self.base["dps_total"] - 1.0)


    def buff_gain_mix(self, buffs: dict) -> float:
        """``buff_gain`` with the Morale clicks priced before it up with their uptime: sum over the up / down states of those clicks of
        P(state) x gain over the highest Morale of the state (the sheet's own Morale is always up). Equals ``buff_gain`` for a non-Morale buff or no earlier click."""
        keys = [k for k in ("doublestrike", "doubleshot") if k in buffs and str(buffs.get("ds_type", "")).lower() == "morale"]
        if "alacrity" in buffs and buffs.get("alac_type") == "Action Boost":
            keys.append("alacrity")           # Action Boost alacrity clicks are mixed like the Morale ones
        clicks = [c for c in self.morale_clicks if any(k in c["amounts"] for k in keys)]
        if not keys or not clicks:
            return self.buff_gain(buffs)
        total = 0.0
        for mask in range(1 << len(clicks)):
            pr, fl = 1.0, dict(self.morale)
            for i, c in enumerate(clicks):
                if mask >> i & 1:
                    pr *= c["uptime"]
                    for k, a in c["amounts"].items():
                        fl[k] = max(fl.get(k, 0.0), a)
                else:
                    pr *= 1.0 - c["uptime"]
            if pr > 1e-12:
                total += pr * self.buff_gain(buffs, fl)
        return total

    def timed_buffs(self, buffs: dict, durations: dict | None, dur: float | None, cd: float | None) -> tuple:
        """``(gain while everything is up, buff damage of one use)`` of an ability's buffs. With ``durations`` ({buff key: seconds}: Tactical Engine 6 s of Power,
        20 s of Doublestrike) each buff lasts min(its duration, cooldown): the damage is the sum over the nested intervals of gain(buffs still up) x length,
        so a short Power buff is not credited for the longer Doublestrike window [E text, M shape]."""
        base = self.base["dps_total"]
        gain = self.buff_gain_mix(buffs)
        cap = (lambda d: min(d, cd) if (d and cd) else (d or 0.0))
        if not durations or gain <= 0:
            return gain, gain * base * cap(dur)
        eff = {k: cap(durations.get(k, dur)) for k in buffs if k in _BUFF_KEY_OF}
        levels = sorted(set(eff.values()))
        damage_s, prev = 0.0, 0.0
        for lv in levels:
            keep = {k: v for k, v in buffs.items() if k not in eff or eff[k] >= lv}
            if "power" not in keep:
                keep.pop("power_kind", None)
            if "doublestrike" not in keep and "doubleshot" not in keep:
                keep.pop("ds_type", None)
            damage_s += self.buff_gain_mix(keep) * (lv - prev)
            prev = lv
        return gain, damage_s * base

    # -- target debuffs ------------------------------------------------------------------------
    def debuff_gain(self, fort: float = 0.0, vuln: float = 0.0) -> float:
        """Fractional gain of dps_total while the target carries ``fort`` points less fortification and ``vuln`` (fraction) more vulnerability.

        Re-evaluates damage.evaluate with the scenario's target changed (``fort_reduction`` added, ``vuln`` added under the 20 % cap); memoised.
        """
        key = (round(float(fort), 4), round(float(vuln), 4))
        memo = self.__dict__.setdefault("_debuff_memo", {})
        if key in memo:
            return memo[key]
        gain = 0.0
        if self.base["dps_total"] > 0 and (fort > 0 or vuln > 0):
            sc = dict(self.scenario)
            t = dict(sc.get("target") or {})
            t["fort_reduction"] = _f(t.get("fort_reduction")) + float(fort)
            if vuln > 0:
                cur = self.dmg._clamp(max(0.0, self.dmg._pct_or_frac(t.get("vuln", t.get("vulnerability")), 1.0)), 0.0, 1.0)
                new = min(self.dmg.PARAMS["vuln_cap"][0], cur + float(vuln))
                t["vuln"] = new
                if "vulnerability" in t:
                    t["vulnerability"] = new
            sc["target"] = t
            try:
                new_dps = self._evaluated("debuff", (float(fort), float(vuln)), self.sheet, self.scenario)
                if new_dps is None:
                    new_dps = self.dmg.evaluate(self.sheet, self.engine, sc)["dps_total"]
                    self._remember("debuff", (float(fort), float(vuln)), new_dps)
                gain = max(0.0, new_dps / self.base["dps_total"] - 1.0)
            except (ValueError, KeyError, ArithmeticError) as e:
                self.pricing_errors.append(f"{type(e).__name__}: {e}")
        memo[key] = gain
        return gain


# --------------------------------------------------------------------------------------------- abilities
def _cooldown_duration(p: dict, kind: str, P: dict):
    """``(cooldown, cooldown_assumed, duration)`` of an ability, with the PARAMS defaults of action boosts, epic moments and buffs."""
    cd = p.get("cooldown_s")
    cd_assumed = False
    if kind == "action_boost" and cd is None:
        cd, cd_assumed = P["action_boost_cooldown_s"], True
    if kind == "epic_moment" and cd is None:
        cd, cd_assumed = P["epic_moment_cooldown_s"], True
    dur = p.get("duration_s")
    if dur is None and kind in ("action_boost", "buff", "epic_moment"):
        dur = P["epic_moment_duration_s"] if kind == "epic_moment" else P["default_buff_duration_s"]
    return cd, cd_assumed, dur


def _shared_cooldown(row: dict) -> float | None:
    """Cooldown of the row named by ``row['shares_cooldown_with']`` (Multitude of Missiles -> Manyshot), None when the row has no such key or the partner has none.

    The partner row need not be owned: the timer is the game's, not the build's [E, Feats.xml 'Shares a cooldown with Manyshot', 2026-12-08].
    """
    pid = row.get("shares_cooldown_with")
    if not pid:
        return None
    t = load_tables()
    partner = next((r for r in t["curated"] + t["parsed"] if r.get("id") == pid), None)
    cd = ((partner or {}).get("parsed") or {}).get("cooldown_s")
    return float(cd) if cd else None


def _price_attack(p: dict, kind: str, weapon_shape: bool, ctx, level: int, ab: dict):
    """``(weapon units, flat dice damage)`` of an ability; the notes and ``priced_as`` entries go to ``ab``."""
    units = flat = 0.0
    if kind in ("strike", "cleave", "epic_strike") and weapon_shape:
        style = p.get("style")
        if ctx.kind == "caster" or not ctx.weapon:
            ab["notes"].append("weapon attack not priced: the engine is a caster / the sheet has no weapon")
        elif (style == "ranged" and ctx.melee) or (style == "melee" and not ctx.melee):
            ab["notes"].append(f"{style} attack not usable with the {ctx.engine} engine")
        else:
            units = ctx.weapon_units(p)
            if units > 0:
                ab["priced_as"].append("weapon hit(s)")
            if style == "shield":
                ab["notes"].append("shield attack priced as a main-hand weapon hit [D]")
    if p.get("dice") and kind in ("strike", "cleave", "epic_strike", "spell_like"):
        flat = ctx.flat_damage(p, level)
        if flat > 0:
            ab["priced_as"].append("dice damage")
    return units, flat


def _is_ab_alacrity(buffs: dict | None, kind: str | None) -> bool:
    """True when ``buffs`` carry an Action Boost alacrity (an Action Boost kind, or a buff typed Action Boost)."""
    return bool(buffs and "alacrity" in buffs and (kind == "action_boost" or str(buffs.get("ds_type", "")).lower() == "action boost"))


def _ability_buffs(p: dict, kind: str):
    """The buffs an ability prices: its own for buff-like kinds and for attacks that carry a duration (uptime = duration / cooldown, applied by the schedule)."""
    buffs = None
    if kind in ("action_boost", "buff", "epic_moment", "utility"):
        buffs = p.get("buffs")
    elif kind in ("strike", "cleave", "epic_strike") and p.get("buffs") and p.get("duration_s"):
        # Seize the Moment / Quick Strike / A Thousand Cuts / Rapid Attack: "On Hit: you gain +N% ... for D seconds" is priced like a buff click [E text, M shape]
        buffs = {k: v for k, v in p["buffs"].items() if k != "w" or not p.get("w_bonus")}
    elif p.get("buffs", {}).get("crit_mult") and p.get("duration_s"):
        buffs = {"crit_mult": p["buffs"]["crit_mult"]}
    if _is_ab_alacrity(buffs, kind):
        # Action Boost alacrity ("a +30% Action Boost bonus to attack speed": Haste Boost, Legendary Dreadnought Action Hero) is one bonus type: only the highest applies
        # [E, wiki Attack speed: "for each bonus type, only the highest bonus applies"], 2026-12-16
        buffs = dict(buffs, alac_type="Action Boost")
    return buffs



def _granted_flat(entry: dict, p: dict, ctx, level: int) -> float:
    """Expected extra dice damage per use of an owned modifier row's ``on_crit`` rider on an ability (Horizon Walker Powershot on Manyshot).

    Each of the ability's ``hits`` is a critical hit with probability crit_p x confirmation (on-crit effects fire even when fortification negates
    the crit damage [E, wiki Fortification, as in physical._extras]); the dice go through ``flat_damage`` (per-level dice, Power scaling, target factor).
    """
    total = 0.0
    for g in entry.get("granted_on_crit") or []:
        det = ctx.det or {}
        # crit_p is per landed hit (physical: crit_threat / rel_hit): a shot lands with p_hit before it can crit [M, damage.physical], 2026-12-16
        crit = _f(det.get("crit_p")) * _f(det.get("p_confirm_eff"), ctx.pc) * _f(det.get("p_hit"), 0.95)
        faces = _f((ctx.weapon or {}).get("F"))
        if faces > 0 and p.get("crit_range"):
            # the rider fires on a critical hit of THE ability: its own threat range (Manyshot +2) widens the chance like it does the weapon hit [E, game text], 2026-12-16
            crit *= min(20.0, faces + float(p["crit_range"])) / faces
        pp = {"dice": g["dice"], "scaling": g.get("scaling")}
        total += float(p.get("hits", 1)) * crit * ctx.flat_damage(pp, level)
    for g in entry.get("granted_dice") or []:           # per-use riders (Sunder Evil on Sunder / Improved Sunder, Dismember / Festering Wound on Cruel Cut)
        dice = []
        for d in g["dice"]:
            d = dict(d)
            if d.get("n_per_levels") and g.get("rank", 1) >= d.get("rank_min", 1):
                d["n"] = d["n"] + level // d["n_per_levels"]
            elif d.get("n_per_levels"):
                d["n"] = d["n"]
            dice.append(d)
        total += ctx.flat_damage({"dice": dice, "scaling": g.get("scaling")}, level)
    return total


def _debuff_blocks(row: dict, entry: dict) -> list:
    """The ``debuff`` blocks of an owned row: its own, plus those granted by owned modifier rows (Sundering Swings, Meddle with Reality)."""
    d = row.get("debuff")
    blocks = [d] if isinstance(d, dict) else list(d or [])
    return blocks + list(entry.get("granted_debuffs") or [])


def _declared_types(ctx) -> set:
    """Lower-case creature types the scenario target declares (``enemy_types``)."""
    t = (ctx.scenario or {}).get("target") or {}
    return {str(x).lower() for x in t.get("enemy_types") or []}


def price_debuff(blocks: list, cd, ctx) -> dict | None:
    """Best target debuff among ``blocks`` of one ability (per-component gains of fortification and vulnerability), or None.

    A block is ``{fort, vuln, duration_s, save, group, passive, stacks_per_use, max_stacks, per_stack_fort, target_types, scenario_flag, level, source}``.
    Uptime is ``min(1, duration / cooldown)`` of the ability fired on cooldown (``passive``: params ``passive_debuff_uptime``); a save-negated
    debuff lands ``debuff_save_fail_rate`` of the time; a duration the text omits is ``unstated_debuff_duration_s`` (all three are level D intervals,
    INTERVALS). Several blocks on one ability (Improved Sunder 25 %, Sundering Swings 75 %) are alternatives: the strongest counts.
    """
    P = ctx.P
    best = None
    for b in blocks:
        if b.get("scenario_flag") and b["scenario_flag"] in ((ctx.scenario or {}).get("debuffs") or []):
            continue                                    # the scenario already applies this debuff: never twice
        keys = []
        want = {w.lower() for w in b.get("target_types") or []}
        if want:
            have = _declared_types(ctx)
            if have:
                if not (want & have):
                    continue
            else:
                keys.append("debuff_target_type")
                if not P.get("typed_target_applies"):
                    continue
        passive = bool(b.get("passive"))
        cdv = float(cd) if cd else float(P["default_cooldown_s"])
        dur = b.get("duration_s")
        dur_assumed = dur is None and not passive
        if dur is None:
            dur = float(P["unstated_debuff_duration_s"])
        if passive:
            uptime, dur_eff = float(P["passive_debuff_uptime"]), 0.0
            keys.append("debuff_passive_uptime")
        else:
            dur_eff = min(float(dur), cdv)
            uptime = dur_eff / cdv if cdv > 0 else 1.0
            if dur_assumed:
                keys.append("debuff_duration")
        fort = float(b.get("fort") or 0.0)
        if b.get("stacks_per_use"):                     # Armor Destruction: stacks applied per use, one per-stack amount, a cap, a duration
            stacks = min(float(b.get("max_stacks") or 1), float(b["stacks_per_use"]) * max(1.0, float(dur) / cdv if cdv > 0 else 1.0))
            fort = stacks * float(b.get("per_stack_fort") or 0.0)
        vuln = float(b.get("vuln") or 0.0)
        p_apply = 1.0
        if b.get("save"):
            p_apply = float(P["debuff_save_fail_rate"])
            keys.append("debuff_save")
        gf, gv = ctx.debuff_gain(fort, 0.0) * p_apply, ctx.debuff_gain(0.0, vuln) * p_apply
        if gf <= 0 and gv <= 0:
            continue
        cand = {"fort": round(fort, 3), "vuln": vuln, "p_apply": p_apply, "duration_s": float(dur), "duration_assumed": dur_assumed,
                "duration_eff_s": dur_eff, "uptime": uptime, "passive": passive, "group": b.get("group") or "fort_shred",
                "gain_fort": gf, "gain_vuln": gv, "keys": keys, "level": b.get("level", "E"), "source": b.get("source"),
                "fort_kept": True}
        if best is None or (gf + gv) * uptime > (best["gain_fort"] + best["gain_vuln"]) * best["uptime"]:
            best = cand
    return best


def _debuff_gain(d: dict) -> float:
    """Combined gain fraction of a priced debuff: the fortification part only when it is kept by the overlap rule, the vulnerability part always."""
    return (1.0 + (d["gain_fort"] if d["fort_kept"] else 0.0)) * (1.0 + d["gain_vuln"]) - 1.0


def _set_debuff_value(ab: dict, ctx) -> None:
    """(Re)compute the DPS value of an ability's debuff into ``buff_gain`` / ``buff_dmg`` (or ``passive_dps``) from ``ab['_buff_*']`` and its debuff."""
    d = ab["debuff"]
    g = _debuff_gain(d)
    base = ctx.base["dps_total"]
    if d["passive"]:
        ab["passive_dps"] = g * d["uptime"] * base
        ab["buff_gain"], ab["buff_dmg"] = ab["_buff_gain"], ab["_buff_dmg"]
    else:
        ab["buff_gain"] = ab["_buff_gain"] + g
        ab["buff_dmg"] = ab["_buff_dmg"] + g * base * d["duration_eff_s"]


def _resolve_debuffs(abilities: list, ctx) -> None:
    """Overlap rule of the build's own debuffs: the strongest fortification shred per source group counts, and across groups only the
    strongest (``fort_stack_mode`` 'max') or one per group capped at the target's fortification ('sum', upper reading). Vulnerability adds.
    Only abilities the schedule would fire (net value of one use above the auto time it displaces) compete; the others keep their vulnerability part."""
    P = ctx.P
    cands = [a for a in abilities if a.get("debuff")]
    if not cands:
        return
    def viable(a):
        lost = a.get("anim_s", ctx.anim) * (ctx.weapon_dps if ctx.kind != "caster" else 0.0)
        return a.get("passive") or (a["dmg_single"] + a["_buff_dmg"] + _debuff_gain(a["debuff"]) * ctx.base["dps_total"] * a["debuff"]["duration_eff_s"] - lost > 0)

    def score(a):
        d = a["debuff"]
        return d["gain_fort"] * d["uptime"]
    fort_users = [a for a in cands if a["debuff"]["gain_fort"] > 0]
    groups: dict = {}
    for a in fort_users:
        groups.setdefault(a["debuff"]["group"], []).append(a)
    kept = []
    for lst in groups.values():
        v = [a for a in lst if viable(a)]
        top = max(v, key=score) if v else None
        for a in lst:
            if a is not top:
                a["debuff"]["fort_kept"] = False
                a["notes"].append(f"fortification shred overlaps with {top['name'] if top else 'a stronger source'} of the same group: the strongest counts [D]")
        if top:
            kept.append(top)
    if len(kept) > 1:
        a_top = max(kept, key=score)
        if P.get("fort_stack_mode", "max") == "max":
            for a in kept:
                if a is not a_top:
                    a["debuff"]["fort_kept"] = False
                    a["notes"].append(f"fortification shred of different sources does not stack ({a_top['name']} is stronger) [D, INTERVALS['fort_stacking']]")
        for a in kept:
            a["intervals"] = list(dict.fromkeys(list(a.get("intervals") or []) + ["fort_stacking"]))
        if P.get("fort_stack_mode") == "sum":
            total = sum(a["debuff"]["gain_fort"] * a["debuff"]["uptime"] for a in kept)
            full = ctx.debuff_gain(1000.0, 0.0)          # removing the whole fortification is the ceiling
            if total > full > 0:
                for a in kept:
                    a["debuff"]["gain_fort"] *= full / total
    for a in cands:
        _set_debuff_value(a, ctx)


def _interval_keys(row: dict, p: dict, kind: str, ab: dict, units: float, flat: float) -> list:
    """Keys of INTERVALS that move this ability's price (unsourced mechanics, level D)."""
    keys = [k for k in (row.get("intervals") or []) if k in INTERVALS]
    if flat > 0 and any(d.get("stacks_unsourced") for d in p.get("dice") or []):
        keys.append("shot_wound_stacks")
    if units > 0 and kind == "strike" and p.get("ki_cost"):
        keys.append("ki_strike_doublestrike")
    keys += (ab.get("debuff") or {}).get("keys") or []
    return list(dict.fromkeys(keys))


def _group_of(row: dict, p: dict, kind: str):
    """Scheduler cooldown group of a row: its own ``group``, the kind's group, or ``cleave`` when its own text says it shares the Cleave / Whirlwind cooldown."""
    group = row.get("group")
    if group is None:
        group = {"epic_strike": "epic_strike", "action_boost": "action_boost", "epic_moment": "epic_moment"}.get(kind)
    if group is None and re.search(r"cleave|whirlwind", str(p.get("shares") or ""), re.I):
        group = "cleave"     # the row's own text names the shared cooldown, like the curated feat rows' group [E, game text], 2026-12-16
    return group


def _build_ability(entry: dict, ctx: _Ctx, level: int, n_targets: int) -> dict | None:
    """One schedulable ability from an owned row, priced for 1 target and for n targets (None = nothing to price)."""
    row, P = entry["row"], ctx.P
    p = _params_of(entry)
    if not p or not p.get("is_active", True):
        return None
    kind = p.get("kind", "utility")
    name = row["item"] + (f" ({row['selection']})" if row.get("selection") else "")
    group = _group_of(row, p, kind)
    cd, cd_assumed, dur = _cooldown_duration(p, kind, P)
    shared_missing = False
    if cd is None and row.get("shares_cooldown_with"):
        cd = _shared_cooldown(row)
        shared_missing = cd is None
    override = (P.get("cooldown_override") or {}).get(row["id"])
    if override is not None:
        cd = float(override)
    ab = {"anim_s": 0.0 if row.get("extra_action") else ctx.anim, "id": row["id"], "name": name, "kind": kind, "group": group, "origin": entry["origin"], "rank": entry["rank"],
          "style": p.get("style", "any"), "aoe": bool(p.get("aoe")), "ki_cost": _f(p.get("ki_cost")), "sp_cost": _f(p.get("sp_cost")),
          "hp_cost": _f(p.get("hp_cost")), "per_rest": p.get("per_rest"), "source": row.get("source"), "level": row.get("level", "E"),
          "interp_level": row.get("interp_level", "M"), "duration_s": dur, "priced_as": [], "notes": []}
    if shared_missing:
        ab["notes"].append(f"shares a cooldown with {row['shares_cooldown_with']}, but that row has no cooldown to read: priced with the default cooldown {P['default_cooldown_s']:g} s [D]")
    weapon_shape = (p.get("pct_damage") is not None or bool(p.get("w_bonus") and not p.get("w_is_passive"))
                    or (p.get("hits", 1) > 1 and kind in ("strike", "cleave")))
    units, flat = _price_attack(p, kind, weapon_shape, ctx, level, ab)
    buffs = _ability_buffs(p, kind)
    if buffs and buffs.get("weapon_groups") and (ctx.vals.get("weapon_main") or {}).get("group") not in buffs["weapon_groups"]:
        ab["notes"].append(f"buff needs a weapon of group {buffs['weapon_groups']}: not priced")
        buffs = None
    if buffs and (_click_labels(row) & getattr(ctx, "stances_on", set()) or (row.get("skip_if_in_sheet") and row["item"] in ctx.applied_names)):
        ab["notes"].append("the sheet already applies this bonus (stance): not priced again")
        buffs = None
    gain, buff_use = ctx.timed_buffs(buffs, p.get("buff_durations_s"), dur, cd) if buffs else (0.0, 0.0)
    if gain > 0:
        ab["priced_as"].append("timed buff")
    deb = None
    if P.get("debuffs_enabled", True):
        blocks = _debuff_blocks(row, entry)
        if blocks:
            deb = price_debuff(blocks, cd if cd is not None else P["default_cooldown_s"], ctx)
    if deb:
        ab["debuff"] = deb
        ab["priced_as"].append("target debuff")
    extra_flat = _granted_flat(entry, p, ctx, level)
    if extra_flat > 0:
        flat += extra_flat
        ab["priced_as"].append("granted on-crit dice")
    if not ab["priced_as"]:
        return None
    ab["intervals"] = _interval_keys(row, p, kind, ab, units, flat)
    if not any(g.get("dice") and any(d.get("ticks_param") for d in g["dice"]) for g in entry.get("granted_dice") or []):
        ab["intervals"] = [k for k in ab["intervals"] if k != "festering_duration"]      # only when a Festering Wound rider is actually owned
    if cd is None:
        cd, cd_assumed = P["default_cooldown_s"], True
    group_cd = float(cd)         # what the ability holds of its cooldown group; a recast-on-lapse below lengthens only its own timer
    if gain > 0 and dur and dur > cd and not (units > 0 or flat > 0 or deb):
        # a pure buff that outlasts its cooldown is recast when it lapses, not every cooldown (Divine Might: 120 s buff, 20 s cooldown): schedule it every ``dur``
        ab["notes"].append(f"lasts {dur:g} s, longer than its {'assumed default ' if cd_assumed else ''}{cd:g} s cooldown: "
                           f"recast when it lapses (every {dur:g} s) [M]")
        ab["cooldown_listed_s"], cd = (None if cd_assumed else float(cd)), float(dur)
        gain, buff_use = ctx.timed_buffs(buffs, p.get("buff_durations_s"), dur, cd)
    max_t = p.get("max_targets")
    hit_multi = (min(n_targets, max_t) if max_t else n_targets) if ab["aoe"] else 1
    # sneak attack and imbue ride on the hit but take neither its extra [W] nor its critical bonuses: "Additional damage is generally not rolled multiple times
    # (such as elemental, alignment, bane, or sneak attack damage)" [M, wiki Critical hit]; that a +N % Damage attack raises them too is not sourced [D], 2026-12-27
    rider_units = units / (ctx.special_ratio(p) or 1.0) if units > 0 else 0.0
    per_target = (units + rider_units * (ctx.rider_factor - 1.0)) * ctx.unit + flat
    dur_eff = min(dur, cd) if (dur and cd) else (dur or 0.0)
    ab.update(cooldown_s=float(cd), group_cooldown_s=group_cd if row.get("shares_cooldown_with") else float(cd), cooldown_assumed=cd_assumed, buffs={k: v for k, v in (buffs or {}).items() if k != "alac_type"}, buff_gain=gain, units_single=units,
              flat_single=flat, max_targets=max_t, targets_hit_multi=hit_multi, dmg_single=per_target, dmg_multi=per_target * hit_multi,
              buff_dmg=buff_use if gain > 0 else 0.0)
    ab["buff_shape"] = (buff_use / (gain * ctx.base["dps_total"] * dur_eff)) if (gain > 0 and dur_eff > 0 and ctx.base["dps_total"] > 0) else 1.0
    ab["_buff_gain"], ab["_buff_dmg"] = ab["buff_gain"], ab["buff_dmg"]
    if deb:
        ab["passive"] = bool(deb["passive"])
        if ab["passive"]:
            ab["cooldown_s"], ab["cooldown_assumed"] = 1e9, False
            ab["dmg_single"] = ab["dmg_multi"] = 0.0
        _set_debuff_value(ab, ctx)
    return ab


def _displaced_rate(ctx: _Ctx) -> float:
    """DPS a second of animation costs when the schedule is chosen: auto, sneak and imbue, plus the weapon procs of the displaced swings when the caller
    gives them (param ``displaced_proc_dps``, set by ``damage.physical._extras``). A choice only: ``auto_dps_lost`` never holds the procs, ``damage`` cuts
    their own rate."""
    return ctx.weapon_dps + _f(ctx.P.get("displaced_proc_dps")) if ctx.kind != "caster" else 0.0


def _sim_rows(abilities: list, ctx: _Ctx, key: str) -> tuple:
    """The fields of every ability that :func:`_simulate_rows` reads, one tuple per ability, in order (``key`` picks the damage field read)."""
    anim = ctx.anim
    return tuple((a["id"], bool(a.get("passive")), a["group"], a.get("per_rest"), a["ki_cost"], a["sp_cost"], a[key], a["buff_dmg"], a.get("anim_s", anim),
                  a["cooldown_s"], a.get("group_cooldown_s", a["cooldown_s"])) for a in abilities)


def _simulate(abilities: list, ctx: _Ctx, key: str, t_end: float, t_count: float) -> tuple:
    """Greedy cooldown-limited schedule. Returns (events, uses by id) counting uses at t >= t_count.

    At each decision point the ready, affordable ability with the largest positive net value (damage of one use minus the
    damage of the auto-attack time its animation displaces) fires; time then advances by one animation. Cooldowns run from
    the start of the use; a cooldown group pushes every member onto cooldown (for ``group_cooldown_s`` when the ability shares a timer that is
    shorter than its own recast: Multitude of Missiles holds the Manyshot timer for 8 s, not for its 20 s recast).
    """
    return _simulate_rows(_sim_rows(abilities, ctx, key), ctx, t_end, t_count)


def _simulate_rows(rows: tuple, ctx: _Ctx, t_end: float, t_count: float) -> tuple:
    """:func:`_simulate` on the rows of :func:`_sim_rows` (engine loop 62: the net value of an ability is constant, so it is computed once, not at every decision point)."""
    P = ctx.P
    lost_rate = _displaced_rate(ctx)
    ready = {r[0]: 0.0 for r in rows}
    group_ready: dict = {}
    # (id, group, per_rest, ki_cost, sp_cost, net, cooldown, group cooldown, animation) of the non-passive abilities; ``net`` is the same expression as before
    live = [(r[0], r[2], r[3], r[4], r[5], r[6] + r[7] - r[8] * lost_rate, r[9], r[10], r[8]) for r in rows if not r[1]]
    ki_pool, ki_rate, sp_rate = P["ki_pool"], P["ki_per_s"], P["sp_regen_per_s"]
    ki, sp = ki_pool, _f(ctx.vals.get("sp"))
    t, last = 0.0, 0.0
    events, uses = [], {}
    t_stop = t_end - 1e-9
    while t < t_stop:
        ki = min(ki_pool, ki + ki_rate * (t - last))
        sp += sp_rate * (t - last)
        last = t
        best, best_net, nxt = None, 0.0, None
        t_eps, ki_eps, sp_eps = t + 1e-9, ki + 1e-9, sp + 1e-9
        for row in live:
            aid, grp, prr, kc, sc, net = row[0], row[1], row[2], row[3], row[4], row[5]
            r = ready[aid]
            if grp:
                g = group_ready.get(grp, 0.0)
                if g > r:
                    r = g
            if r > t_eps:
                nxt = r if nxt is None or r < nxt else nxt
                continue
            if kc > ki_eps or sc > sp_eps:
                if kc > ki_eps and ki_rate > 0 and sc <= sp_eps:
                    # Ki-starved: wake when the pool has refilled enough (engine loop 86), not only on a cooldown
                    w = t + (kc - ki) / ki_rate if kc <= ki_pool else None
                    if w is not None and (nxt is None or w < nxt):
                        nxt = w
                continue
            if net > best_net + 1e-12:
                best, best_net = row, net
        if best is None:
            if nxt is None or nxt >= t_end:
                break
            t = max(nxt, t + 1e-6)
            continue
        aid = best[0]
        ki -= best[3]
        sp -= best[4]
        ready[aid] = t + best[6]
        if best[1]:
            group_ready[best[1]] = t + best[7]
        events.append((round(t, 3), aid))
        if t >= t_count:
            uses[aid] = uses.get(aid, 0) + 1
        t += best[8]
    return events, uses


#: Schedules kept across rotations (engine loop 59): ``(fingerprint) -> (events, uses)``. The leveling score of a melee build prices the same abilities for many
#: sheets, scenarios and low / high readings: 468 schedules of which 236 distinct on test-01. Cleared whole when it grows past ``SIM_MEMO_CAP``.
_SIM_MEMO: dict = {}
#: Schedules kept at most. [D] one entry is a list of at most a few hundred (time, id) tuples, about 10 KB (estimated, not measured as RSS); 2048 of them stay under 30 MB, 2026-12-15
SIM_MEMO_CAP = 2048


def _simulate_memo(abilities: list, ctx: _Ctx, key: str, t_end: float, t_count: float) -> tuple:
    """:func:`_simulate` with the result kept under every input the schedule reads (engine loops 21 and 59).

    The inputs are the fields of every ability the schedule reads (the damage value under ``key``, not the name of ``key``: engine loop 62) and, from ``ctx``,
    ``kind``, the displaced rate, ``anim``, the sheet's ``sp`` and the three ``P`` rates (``ki_pool``, ``ki_per_s``, ``sp_regen_per_s``): the key holds all of them,
    so a hit is the same call. The single-target and the n-target view run the
    same schedule when no scheduled ability hits more than one target (``n_targets`` 1: the default of ``damage``), and the point, low and high readings of
    ``rotation_intervals`` price the same abilities when no interval touches them. A hit returns a copy of the events list and of the uses dict (``_view``
    edits ``uses``); the events are tuples of a float and a str."""
    P = ctx.P
    rows = _sim_rows(abilities, ctx, key)
    fp = (t_end, t_count, ctx.kind, _displaced_rate(ctx), _f(ctx.vals.get("sp")), ctx.anim,
          P["ki_pool"], P["ki_per_s"], P["sp_regen_per_s"], rows)
    hit = _SIM_MEMO.get(fp)
    if hit is None:
        hit = _simulate_rows(rows, ctx, t_end, t_count)
        if len(_SIM_MEMO) >= SIM_MEMO_CAP:
            _SIM_MEMO.clear()
        _SIM_MEMO[fp] = hit
    return list(hit[0]), dict(hit[1])


#: Scenario boost flags (scenario.BOOSTS) -> which owned active belongs to them. A flag the scenario sets to False removes the matching
#: owned abilities from the rotation; a flag set to True keeps them (priced from the build's own text, never from a number of this
#: table); a scenario without ``boosts`` (P0, P_reaper, P_boss) keeps everything the build owns, as before wave 5.
#: Sources: kinds are classify() output on the game text [E]; the Vistani split is the universal Vistani Knife Fighter tree [E].
BOOST_OF_KIND = {"action_boost": "action_boost", "epic_moment": "epic_moment"}


def boost_flag(kind: str | None, active_id: str = "") -> str | None:
    """Scenario boost flag that governs an active of this ``kind`` (None = not a boost, always kept)."""
    if kind == "action_boost" and "Vistani" in (active_id or ""):
        return "vistani_haste_boost"
    return BOOST_OF_KIND.get(kind or "")


def _boost_state(scenario: dict | None) -> dict | None:
    """The scenario's ``boosts`` dict, or None when it has none (legacy scenarios: nothing is gated)."""
    b = (scenario or {}).get("boosts")
    return dict(b) if isinstance(b, dict) else None


def _burst_coverage(events: list, aid: str, dur_eff: float, window: float) -> float:
    """Seconds of a timed buff that fall inside the counted window (uses at t, buff length ``dur_eff``, clipped at ``window``)."""
    return sum(max(0.0, min(dur_eff, window - t)) for t, i in events if i == aid and t < window)


def _debuff_report(d: dict) -> dict:
    """Report form of a priced debuff: amounts, uptime, per-component gain fractions, whether the overlap rule kept the fortification part."""
    return {"fort_pct": d["fort"], "vuln": d["vuln"], "p_apply": d["p_apply"], "duration_s": d["duration_s"], "duration_assumed": d["duration_assumed"],
            "uptime": round(d["uptime"], 4), "group": d["group"], "gain_fort": round(d["gain_fort"], 4), "gain_vuln": round(d["gain_vuln"], 4),
            "fort_kept": d["fort_kept"], "passive": d["passive"], "level": d["level"], "source": d["source"]}


def _view(abilities: list, ctx: _Ctx, key: str, policy: str, window: float) -> dict:
    """One scheduling view (single target or n targets): uses, per-ability damage, lost auto time, net extra DPS."""
    P = ctx.P
    # an ability whose net value is not positive is dropped by the scheduler; long cooldowns are amortised (sustained policy)
    passives = [a for a in abilities if a.get("passive")]
    abilities = [a for a in abilities if not a.get("passive")]
    # amortise every cooldown above the warm-up: a whole-use count in [warm, warm+window) quantises 60 s < cooldown < window (Divine Might 120/120 got 1 use in 180 s, not 1.5) [M, 2026-12-16]
    amortised = [a for a in abilities if policy != "burst" and a["cooldown_s"] > P["warmup_s"]]
    scheduled = [a for a in abilities if a not in amortised]
    warm = P["warmup_s"] if policy != "burst" else 0.0
    # the Ki of an amortised ability (cost / cooldown per second) comes out of the income the scheduled abilities refill with (engine loop 111) [M, 2026-12-16]
    fires = [a for a in amortised if a[key] + a["buff_dmg"] - a.get("anim_s", ctx.anim) * _displaced_rate(ctx) > 0]
    # an amortised ability must be affordable: an SP cost above the pool (or a Ki cost above the Ki pool) never fires, and uses are capped by the SP pool (engine loop 116)
    # members of one cooldown group share the window: each use holds the group for ``group_cooldown_s`` (the scheduler's rule), so two Epic Moments of different
    # destinies (one 300 s group) fire once between them, best value first, while Multitude of Missiles (8 s hold on a 20 s recast) keeps its own uses
    sp_left = _f(ctx.vals.get("sp")) + P["sp_regen_per_s"] * window
    group_left: dict = {}
    amort_uses: dict = {}
    for a in sorted(fires, key=lambda x: -(x[key] + x["buff_dmg"]) / max(x["cooldown_s"], 1e-9)):
        if a.get("ki_cost") and a["ki_cost"] > P["ki_pool"]:
            continue
        n = window / a["cooldown_s"]
        g = a.get("group")
        gcd = max(a.get("group_cooldown_s", a["cooldown_s"]) or 0.0, 0.0) if g else 0.0
        if g and gcd > 0:
            n = min(n, group_left.setdefault(g, window) / gcd)
        sc = _f(a.get("sp_cost"))
        if sc > 0:
            n = min(n, sp_left / sc)
        if n <= 1e-9:
            continue
        if g and gcd > 0:
            group_left[g] -= n * gcd
        if sc > 0:
            sp_left -= n * sc
        amort_uses[a["id"]] = n
    fires = [a for a in fires if a["id"] in amort_uses]
    drain = sum(a["ki_cost"] * amort_uses[a["id"]] / window for a in fires if a.get("ki_cost"))
    sctx = ctx
    spent = sum(_f(a.get("sp_cost")) * amort_uses[a["id"]] for a in fires)
    if drain > 0 or spent > 0:
        sctx = copy.copy(ctx)
        if drain > 0:
            sctx.P = dict(P, ki_per_s=max(0.0, P["ki_per_s"] - drain))
        if spent > 0:
            sctx.vals = dict(ctx.vals, sp=max(0.0, _f(ctx.vals.get("sp")) - spent))
    events, uses = _simulate_memo(scheduled, sctx, key, warm + window, warm)
    for a in fires:
        uses[a["id"]] = amort_uses[a["id"]]
    by = {a["id"]: a for a in abilities}
    lost_rate = ctx.weapon_dps if ctx.kind != "caster" else 0.0
    multi = key == "dmg_multi"
    out, tot_gross, tot_buff, time_lost = {}, 0.0, 0.0, 0.0
    for aid, n in sorted(uses.items(), key=lambda kv: -(by[kv[0]][key] + by[kv[0]]["buff_dmg"]) * kv[1]):
        a = by[aid]
        th = a["targets_hit_multi"] if multi else 1
        g = a[key] * n / window
        b = a["buff_dmg"] * n / window
        covered = None
        if policy == "burst" and a["buff_dmg"] > 0 and a["buff_gain"] > 0:
            # a timed buff only counts for the part of its length that falls inside the window [M: window logic of wave 5]
            dur = a["duration_s"] or (a.get("debuff") or {}).get("duration_eff_s") or 0.0     # a debuff-only active has no parsed duration: its debuff block holds it
            dur_eff = min(dur, a["cooldown_s"]) if (dur and a["cooldown_s"]) else dur
            covered = _burst_coverage(events, aid, dur_eff, window)
            b = a["buff_gain"] * ctx.base["dps_total"] * covered / window * a.get("buff_shape", 1.0)
        u = a["units_single"] * th
        out[aid] = {"name": a["name"], "kind": a["kind"], "uses": round(n, 3), "uses_per_min": round(n * 60.0 / window, 3),
                    "cooldown_s": a["cooldown_s"], "cooldown_assumed": a["cooldown_assumed"], "amortised": a in amortised,
                    "hit_eq_per_use": round(u, 4), "hit_eq_per_s": round(u * n / window, 4),
                    "flat_dmg_per_use": round(a["flat_single"] * th, 1), "dmg_per_use": round(a[key], 1),
                    "dps_gross": round(g, 1), "dps_from_buff": round(b, 1), "buff_gain_frac": round(a["buff_gain"], 4),
                    "boost": a.get("boost"), "buff_covered_s": (round(covered, 3) if covered is not None else None), "duration_s": a["duration_s"],
                    "targets_hit": th, "anim_time_s": round(n * a.get("anim_s", ctx.anim), 3), "group": a["group"], "origin": a["origin"],
                    "priced_as": a["priced_as"], "level": a["level"], "interp_level": a["interp_level"],
                    "source": a["source"], "notes": a["notes"]}
        if a.get("debuff"):
            out[aid]["debuff"] = _debuff_report(a["debuff"])
        tot_gross += g
        tot_buff += b
        time_lost += n * a.get("anim_s", ctx.anim)
    for a in passives:                  # no-cooldown target debuffs (Horizon Walker Marking): no animation, value = gain x uptime x dps
        pd = a["debuff"]
        out[a["id"]] = {"name": a["name"], "kind": a["kind"], "uses": 0, "uses_per_min": 0.0, "cooldown_s": 0.0, "cooldown_assumed": False, "amortised": False,
                        "hit_eq_per_use": 0.0, "hit_eq_per_s": 0.0, "flat_dmg_per_use": 0.0, "dmg_per_use": 0.0, "dps_gross": 0.0,
                        "dps_from_buff": round(a["passive_dps"], 1), "buff_gain_frac": round(_debuff_gain(pd), 4), "boost": a.get("boost"),
                        "buff_covered_s": None, "duration_s": None, "targets_hit": 1, "anim_time_s": 0.0, "group": a["group"], "origin": a["origin"],
                        "priced_as": a["priced_as"], "level": a["level"], "interp_level": a["interp_level"], "source": a["source"], "notes": a["notes"],
                        "debuff": _debuff_report(pd), "passive": True}
        tot_buff += a["passive_dps"]
    frac = min(1.0, time_lost / window)
    lost = frac * lost_rate
    return {"events": [(round(e[0] - warm, 3), e[1]) for e in events if e[0] >= warm][:200], "abilities": out, "time_lost_s": round(time_lost, 3),
            "auto_time_lost_frac": round(frac, 5), "dps_gross": round(tot_gross, 1), "dps_buffs": round(tot_buff, 1),
            "auto_dps_lost": round(lost, 1), "extra_dps_net": round(tot_gross + tot_buff - lost, 1),
            "hit_eq_per_s": round(sum(v["hit_eq_per_s"] for v in out.values()), 4)}


#: Wellspring of Power (design Q3), text of ``Epic.class.xml`` read in the DDO Builder data [E]: an ACTIVE gives +150 Universal Spell Power and +20 %
#: Spell Critical Damage for 30 s with a 3 minute cooldown, and a PASSIVE gives +110 Maximum Spell Points. It is a buff, not a spell-point refill:
#: the two active numbers are amortised over the window by their uptime and the +110 is a static addition to ``sp_max``. Pull from the Wellspring
#: (DraconicIncarnation.tree.xml:1354-1370, E) doubles the duration and adds +10 temporary SP per character level; both are priced in ``spells``. The paired-parse delta (+21 %, src#maint-dps-ground-truth 2, level C) is
#: kept only as a CHECK of the priced effect (+18.2 % expected on the Sorcerer 73218b0d 30 s window, tests/engine/test_actives.py).
WELLSPRING = {"universal_spell_power": 150.0, "spell_crit_damage_pct": 20.0, "duration_s": 30.0, "cooldown_s": 180.0, "sp_max": 110.0,
              "level": "E", "source": "data/ddobuilder/Output/DataFiles/Classes/Epic.class.xml (Wellspring of Power)",
              "paired_parse_check": {"delta_pct": 21.0, "level": "C", "source": "src#maint-dps-ground-truth 2, entry 22"}}


def wellspring_effect(window_s: float, *, burst: bool = False) -> dict:
    """Amortised Wellspring of Power effect over a ``window_s`` window: ``uptime = n_uses x 30 / window`` with ``n_uses = ceil(window / 180)``
    (everything ready at t = 0, so 30 s -> 1.0, 60 s -> 0.5, 180 s -> 1/6); the last use is clipped at the window end (190 s -> 40/190). Returns the WELLSPRING numbers plus ``uptime`` [E numbers, D window]."""
    w = max(1.0, float(window_s or 30.0))
    uses = 1 if burst else max(1, math.ceil(w / WELLSPRING["cooldown_s"] - 1e-9))
    covered = sum(min(WELLSPRING["duration_s"], w - k * WELLSPRING["cooldown_s"]) for k in range(uses))   # each use clipped at the window end
    return dict(WELLSPRING, window_s=w, uses=uses, uptime=min(1.0, max(0.0, covered) / w))


#: Boost flags that have NO number the engine may use (nothing is priced when the flag is on). Empty since round 7: Wellspring of Power is priced
#: from its XML text (``WELLSPRING``), by damage.evaluate for casters; actives.py itself prices weapon abilities and never a spell boost.
UNRESOLVED_BOOSTS: dict = {}


def _boost_uptime(rows: list, abilities: list, window: float):
    """Best uptime (0..1) of the buffs of a boost flag over the window, None when no row carries a buff."""
    uptime = None
    for v in rows:
        if v.get("buff_covered_s") is not None:
            uptime = max(uptime or 0.0, min(1.0, v["buff_covered_s"] / window))
        elif v["dps_from_buff"] > 0:
            a = next(x for x in abilities if x["name"] == v["name"])
            dur = min(a["duration_s"], a["cooldown_s"]) if (a["duration_s"] and a["cooldown_s"]) else (a["duration_s"] or 0.0)
            uptime = max(uptime or 0.0, min(1.0, v["uses"] * dur / window))
    return uptime


def _boost_status(flag: str, requested, rows: list, owned_priced: list, owned_off: list, owned_unpriced: list) -> str:
    """Human status of a boost flag (priced, off, unresolved, owned but not scheduled...)."""
    if flag == "wellspring" and requested is not False:
        status = (f"priced for casters by damage.evaluate when scenario boosts['wellspring'] is true (+{WELLSPRING['universal_spell_power']:g} Universal Spell Power, "
                  f"+{WELLSPRING['spell_crit_damage_pct']:g} % Spell Critical Damage for {WELLSPRING['duration_s']:g} s every {WELLSPRING['cooldown_s']:g} s, amortised by uptime; "
                  f"passive +{WELLSPRING['sp_max']:g} Maximum Spell Points) [E, Epic.class.xml]")
    elif flag in UNRESOLVED_BOOSTS and requested is not False:
        status = "unresolved"
    elif requested is False:
        status = "off" + (f" ({len(owned_off)} owned ability removed)" if owned_off else " (nothing owned)")
    elif rows:
        status = "priced"
    elif owned_priced:
        status = "owned, never scheduled in the window (shared cooldown group or no net gain)"
    elif owned_unpriced:
        status = "owned, effect not priceable from the text"
    else:
        status = "on, but the build owns no such active"
    return status


def boost_report(scenario: dict | None, abilities: list, switched_off: list, unpriced: list, single: dict, window: float, policy: str) -> dict:
    """Per scenario boost flag: requested?, owned abilities, DPS they add (gross + buff, before displaced auto time), uptime, status."""
    boosts = _boost_state(scenario)
    from . import scenario as scenario_mod
    flags: dict = {}
    for flag, meta in scenario_mod.BOOSTS.items():
        owned_priced = [a for a in abilities if a.get("boost") == flag]
        owned_off = [x["id"] for x in switched_off if x["boost"] == flag]
        owned_unpriced = [u["id"] for u in unpriced if boost_flag(u.get("kind"), u["id"]) == flag]
        rows = [v for v in single["abilities"].values() if v.get("boost") == flag]
        dps = sum(v["dps_gross"] + v["dps_from_buff"] for v in rows)
        requested = None if boosts is None or flag not in boosts else bool(boosts[flag])
        uptime = _boost_uptime(rows, abilities, window)
        status = _boost_status(flag, requested, rows, owned_priced, owned_off, owned_unpriced)
        flags[flag] = {"requested": requested, "status": status, "priced_dps": round(dps, 1), "uptime": (round(uptime, 4) if uptime is not None else None),
                       "owned_priced": [a["name"] for a in owned_priced], "owned_removed": owned_off, "owned_unpriced": owned_unpriced,
                       "cooldown_s": meta.get("cooldown_s"), "level": meta.get("level"), "source": meta.get("source"),
                       "note": UNRESOLVED_BOOSTS.get(flag, "")}
    return {"policy": policy, "window_s": window, "legacy_all_on": boosts is None, "flags": flags}


def _apply_grants(owned: list) -> list:
    """Hand the ``grants`` of owned modifier rows (``{"to": [row ids], "debuff", "on_crit", "dice"+"scaling", "standalone"}``) to the owned rows they modify.

    Modifier rows leave the list. One whose targets are not owned does nothing (Sundering Swings without Improved Sunder), unless it is
    ``standalone`` (Sunder Evil: Sunder is automatic for everyone, so the row then stands for one Sunder use). Entries are copied: the tables are shared.
    """
    mods = [m for m in owned if m["row"].get("grants")]
    carriers = {e["row"]["id"]: dict(e) for e in owned if not e["row"].get("grants")}
    standalone = []
    for m in mods:
        g = m["row"]["grants"]
        hit = False
        for tid in g.get("to", []):
            e = carriers.get(tid)
            if e is None:
                continue
            hit = True
            if g.get("debuff"):
                e["granted_debuffs"] = list(e.get("granted_debuffs") or []) + [g["debuff"]]
            if g.get("on_crit"):
                e["granted_on_crit"] = list(e.get("granted_on_crit") or []) + [g["on_crit"]]
            if g.get("by_rank"):                      # {"1": {"dice": [...]}, "3": ...}: the entry of the owned rank (clamped)
                ranks = sorted(int(k) for k in g["by_rank"])
                spec = g["by_rank"][str(max([r for r in ranks if r <= max(1, int(m.get("rank") or 1))] or ranks[:1]))]
                e["granted_dice"] = list(e.get("granted_dice") or []) + [{"dice": spec["dice"], "scaling": g.get("scaling"), "rank": int(m.get("rank") or 1)}]
            elif g.get("dice"):
                e["granted_dice"] = list(e.get("granted_dice") or []) + [{"dice": g["dice"], "scaling": g.get("scaling"), "rank": int(m.get("rank") or 1)}]
        if not hit and g.get("standalone"):
            standalone.append(dict(m, standalone=True))
    out = [carriers[e["row"]["id"]] for e in owned if e["row"]["id"] in carriers]
    return out + standalone


def stance_labels(name: str) -> set:
    """The names under which a stance and the click that grants it are matched: the full name and the part after its ``Owner: `` prefix."""
    return {name, name.split(": ")[-1]}


def _click_labels(row: dict) -> set:
    """:func:`stance_labels` of the ability an actives row clicks (its selection, else its item), without the words ``Action Boost``."""
    name = re.sub(r"Action Boost:? ", "", str(row.get("selection") or row.get("item") or ""))
    return stance_labels(name)


def timed_click_labels(build, data=None) -> set:
    """Stance labels ``damage``'s ``toggles: 'auto'`` never leaves on: the owned clicks whose buff lasts at most 30 s (the rotation prices it at its
    real uptime) and the timed stances of the ``User`` group, the player's momentary states (Fey Step: 10 s, limited charges)."""
    P = load_params()
    out: set = set()
    for e in _apply_grants(owned_actives(build, data)):
        p = _params_of(e)
        kind = p.get("kind", "utility")
        dur = _cooldown_duration(p, kind, P)[2]
        if _ability_buffs(p, kind) and dur and dur <= TIMED_BUFF_MAX_S:
            out |= _click_labels(e["row"])
    if data is None:
        data = _load_cache()
    for name, st in data.stances.items():
        timed = _TIMED_STANCE.search(st.get("description") or "") if st.get("group") == "User" else None
        if timed and float(timed.group(1)) <= TIMED_BUFF_MAX_S:
            out |= stance_labels(name)
    return out


def _price_owned(owned: list, ctx, level: int, n_t: int, boosts):
    """Price each owned active: ``(abilities, unpriced, switched_off)``; abilities of a boost the scenario turns off are skipped."""
    abilities, unpriced, switched_off = [], [], []
    owned = _apply_grants(owned)

    def morale_ds(e):
        b = _params_of(e).get("buffs") or {}
        return -max(_f(b.get("doublestrike")), _f(b.get("doubleshot"))) if str(b.get("ds_type", "")).lower() == "morale" else 0.0
    group = ((ctx.vals.get("weapon_main") or {}).get("group"))
    for e in sorted(owned, key=morale_ds):     # the largest Morale doublestrike is priced first: the others only add what exceeds it (typed stacking)
        need = e["row"].get("requires_weapon_groups")
        if need and ((group not in need) if group is not None else not e["row"].get("default_without_weapon")):
            continue                           # one branch of a two-branch text (Rapid Slash / Rapid Throw): the other branch is not this build's; no weapon known: the default branch only
        flag = boost_flag(_params_of(e).get("kind"), e["row"]["id"])
        if flag is not None and boosts is not None and flag in boosts and not boosts[flag]:
            switched_off.append({"id": e["row"]["id"], "boost": flag})
            continue
        ab = _build_ability(e, ctx, level, n_t)
        if ab is not None:
            ab["boost"] = flag
        if ab is None:
            tt = _params_of(e).get("target_types")
            if tt and not ctx._types_apply(tt):
                continue                       # loop 141: dice limited to creature types the target is not (Fists of Light vs undead): priced at 0, not unpriced
            unpriced.append({"id": e["row"]["id"], "kind": _params_of(e).get("kind"), "reason": "no weapon, dice or buff shape that can be priced"})
        else:
            abilities.append(ab)
            b = ab.get("buffs") or {}
            is_m = str(b.get("ds_type", "")).lower() == "morale"
            is_a = _is_ab_alacrity(b, ab.get("kind"))
            if ab.get("buff_gain", 0) > 0 and (is_m or is_a):
                dur, cdn = ab.get("duration_s"), ab.get("cooldown_s")
                up = min(1.0, dur / cdn) if (dur and cdn) else 1.0
                amounts = {k: _f(b.get(k)) for k in ("doublestrike", "doubleshot") if k in b} if is_m else {}
                if is_a:
                    amounts["alacrity"] = _f(b["alacrity"])
                ctx.morale_clicks.append({"amounts": amounts, "uptime": up})
    _resolve_debuffs(abilities, ctx)
    return abilities, unpriced, switched_off


def _rotation_assumptions(ctx, P: dict, policy: str, window: float, anim_src: str) -> list:
    """The assumption lines of a rotation report (levels M / D, sources)."""
    assumptions = [
        "[M] a 'Deals +N% damage' attack is one weapon attack whose full per-hit damage is multiplied by 1 + N/100 (jg meleeCalc.ts:605-609, "
        "src#maint-formules-degats 3.6); '+N[W]' adds N to the weapon [W] in damage.weapon_hit; extra crit range / multiplier go through the same function.",
        f"[D] animation {ctx.anim:.2f} s per use ({anim_src}; the replace-an-auto-swing rule is [M], src#wiki-Attack_speed L59, L96, but the slot length is [D]: "
        "no measured special-attack animation exists in the repository). The auto-attack time of that animation is lost and the ability's own hits replace it.",
        f"[D] ability_doublestrike={P.get('ability_doublestrike')!r}: {'doublestrike' if ctx.melee else 'doubleshot'} ({ctx.ds:.0%} on this sheet) multiplies the weapon hits of "
        + ("every ability with a weapon hit (Update 49 release notes: a Doubleshot multiplies the base damage of the attack, no exception given)."
           if P.get("ability_doublestrike") == "all" else
           "'cleave' abilities only (src#wiki-Doublestrike: 'many Cleave attacks can now doublestrike'); no source says Hamstring, Slicing Blow, "
           "Sunder or Ravager do. Values 'none' / 'all' bound the effect (see src#maint-dps-gap section 6)."),
        "[D] melee abilities also swing the off hand like an auto swing (jg meleeCalc.ts:505-523)" if P.get("ability_offhand") else "[D] off hand not swung by abilities",
        "[D] sneak and imbue ride on ability hits like on auto hits, outside the ability's own critical bonuses and [W]" if P.get("riders_on_actives") else "[D] sneak/imbue do not ride on ability hits",
        f"[M/D] cooldown groups: Epic Strikes share one cooldown (E, text); Action Boosts share a {P['action_boost_cooldown_s']:.0f} s cooldown (E for the Kensei and Vanguard "
        f"texts); Epic Moments {P['epic_moment_cooldown_s']:.0f} s; Cleave / Great Cleave / Whirlwind share a group (D).",
        f"policy {policy}: " + ("steady state; abilities with a cooldown above the warm-up are amortised as window/cooldown uses" if policy != "burst"
                                else f"first {window:.0f} s with every ability ready at t=0"),
        "[D] Ki starts at ki_pool and refills at ki_per_s; SP uses the sheet pool without regeneration; hit-point costs and per-rest charges are ignored.",
        "Buffs are priced by re-running damage.evaluate on a changed copy of the sheet (power, doublestrike, alacrity, [W], flat damage, crit multiplier) and summed additively across abilities.",
        "Mitigation: the weapon target factor (global x PRR x DR) is applied to dice damage of every element [D]; saves and spell resistance are ignored.",
        "AoE: every enemy in the area takes the full hit; the game text gives no target cap, so n_targets is the cap.",
    ]
    return assumptions


def _damage_rotation(single: dict, abilities: list, ctx, window: float) -> list:
    """The ``actives`` list ``damage.evaluate`` accepts, from the single-target view."""
    dr = []
    for aid, v in single["abilities"].items():
        if v.get("passive"):
            continue
        a = next(x for x in abilities if x["id"] == aid)
        period = a["cooldown_s"] if v["amortised"] else (window / v["uses"] if v["uses"] else 1e9)
        dr.append({"name": a["name"], "hits": round(a["units_single"] / (1.0 + ctx.ds), 5), "scalar": 1.0,
                   "flat_per_use": round(a["flat_single"] / ctx.k_w if ctx.k_w else a["flat_single"], 3),
                   "cooldown_s": round(period, 3), "duration_s": 0.0})
    return dr


def weapon_attacks(build, sheet: dict, engine: str, data=None, *, scenario: dict, baseline: dict, n_targets: int = 1, params: dict | None = None) -> tuple:
    """``(animation s, abilities)``: the owned special attacks that hit with the weapon, priced for 1 and ``n_targets`` targets, not scheduled. The spell
    rotation of a hybrid build weighs each of them against a spell (``damage.hybrid``); buffs, debuffs and spell-like actives are left out."""
    P = load_params()
    P.update(params or {})
    ctx = _Ctx(sheet, engine, scenario, baseline, P)
    level = int(getattr(build, "level", None) or 36)
    abilities, _, _ = _price_owned(owned_actives(build, data), ctx, level, int(n_targets), _boost_state(scenario))
    return ctx.anim, [a for a in abilities if a["units_single"] > 0 and a["dmg_single"] > 0 and not a.get("passive")]


def rotation_for(build, sheet: dict, engine: str, data=None, policy: str | None = None, *,
                 n_targets: int | None = None, window_s: float | None = None, scenario: dict | None = None,
                 baseline: dict | None = None, params: dict | None = None, price_memo: dict | None = None) -> dict:
    """Actives the build owns, a greedy cooldown-limited rotation, the auto-attack time they cost, and the extra damage.

    Returns ``owned`` (every recognised active), ``unpriced``, ``single`` and ``multi`` views (n = 1 and ``n_targets``),
    each with a per-ability breakdown (uses, cooldown, ``hit_eq_per_use`` = main-hand-hit equivalents priced with
    ``damage.weapon_hit``, flat dice damage, buff gain), ``auto_time_lost_frac`` and ``extra_dps_net``; ``damage_rotation``
    (the ``actives`` list ``damage.evaluate`` accepts); ``assumptions``; ``levels``. Policy ``sustained_single_target`` is
    steady state (warm-up run, cooldowns above the warm-up amortised); ``burst`` counts the first window with everything ready.
    """
    if scenario is None:
        from . import scenario as scenario_mod
        scenario = scenario_mod.get("P_boss")
    # policy / window: explicit argument, else the scenario's ``actives_policy`` / ``window_s`` (wave 5), else the historical defaults
    policy = policy or scenario.get("actives_policy") or "sustained_single_target"
    if policy not in POLICIES:
        raise ValueError(f"unknown policy {policy!r}; expected one of {POLICIES}")
    P = load_params()
    P.update(params or {})
    window = float(window_s or scenario.get("window_s") or P["window_s"])
    n_t = int(n_targets or P["n_targets_default"])
    boosts = _boost_state(scenario)
    ctx = _Ctx(sheet, engine, scenario, baseline, P, price_memo)
    level = int(getattr(build, "level", None) or 36)
    owned = owned_actives(build, data)
    abilities, unpriced, switched_off = _price_owned(owned, ctx, level, n_t, boosts)
    single = _view(abilities, ctx, "dmg_single", policy, window)
    multi = _view(abilities, ctx, "dmg_multi", policy, window)
    base_dps = ctx.base["dps_total"]
    st = _f(ctx.vals.get("strikethrough"))
    auto_multi = min(float(n_t), 1.0 + min(st, 400.0) / 100.0) if ctx.melee else 1.0
    anim_src = "explicit anim_s" if P.get("anim_s") else "one swing slot = 60 / APM"
    assumptions = _rotation_assumptions(ctx, P, policy, window, anim_src)
    dr = _damage_rotation(single, abilities, ctx, window)
    return {
        "engine": engine, "policy": policy, "window_s": window, "n_targets": n_t, "animation_s": round(ctx.anim, 4),
        "baseline": {"dps_total": base_dps, "dps_auto": ctx.base["dps_auto"], "hit_mh": ctx.hit_mh, "unit_dmg": ctx.unit,
                     "apm": round(ctx.apm, 3), "ds_eff": ctx.ds, "oh_part": round(ctx.oh_part, 4),
                     "rider_factor": round(ctx.rider_factor, 4), "hits_per_s": ctx.base.get("hits_per_s")},
        "owned": [{"id": e["row"]["id"], "kind": _params_of(e).get("kind"), "origin": e["origin"], "rank": e["rank"]} for e in owned],
        "unpriced": unpriced, "single": single, "multi": multi,
        "extra_dps_single": single["extra_dps_net"], "extra_dps_multi": multi["extra_dps_net"],
        "relative_gain_single": single["extra_dps_net"] / base_dps if base_dps else 0.0,
        "relative_gain_multi": multi["extra_dps_net"] / base_dps if base_dps else 0.0,
        "auto_multi_target_factor": auto_multi, "auto_time_lost_frac": single["auto_time_lost_frac"],
        "damage_rotation": {"actives": dr}, "assumptions": assumptions, "pricing_errors": ctx.pricing_errors,
        "boosts": boost_report(scenario, abilities, switched_off, unpriced, single, window, policy),
        "interval_flags": _interval_flags(abilities, single),
        "levels": {"numbers_read_from_text": "E", "pricing_shape": "M", "animation": "D", "cooldown_groups": "D",
                   "targets": "D", "overall": "D"},
        "coverage": load_coverage(),
        **({"dot_priced": True} if ctx.dot_priced and (ctx.P.get("dot_probe") or ctx.P.get("dot_life_s")) else {}),
    }


def _interval_flags(abilities: list, single: dict) -> dict:
    """INTERVALS that affect the priced abilities (scheduled or not: a reading can bring an ability into the rotation) of this rotation: ``{key: {abilities, low, high, level, source, param}}`` (empty when none)."""
    flags: dict = {}
    for a in abilities:
        for k in a.get("intervals") or []:
            f = flags.setdefault(k, dict(INTERVALS[k], abilities=[]))
            if a["name"] not in f["abilities"]:
                f["abilities"].append(a["name"])
    return flags


def rotation_intervals(build, sheet: dict, engine: str, data=None, **kw) -> dict:
    """:func:`rotation_for` at the point values plus at the LOW and HIGH end of every INTERVALS key the build's priced actives depend on.

    Returns ``{"point": result, "flags": {...}, "single": {"low", "point", "high"}, "multi": {...}}`` where the numbers are ``extra_dps_*`` and the
    ``upper_*`` entries are what a confidence flag must use (owner decision Q2). With no unsourced mechanic the three values are equal.
    The low / high runs all move together (joint interval, every unsourced mechanic at its lower / upper reading).
    """
    extra = dict(kw.pop("params", None) or {})
    point = rotation_for(build, sheet, engine, data, params=extra, **kw)
    flags = point["interval_flags"]
    out = {"point": point, "flags": flags, "single": {"low": point["extra_dps_single"], "point": point["extra_dps_single"], "high": point["extra_dps_single"]},
           "multi": {"low": point["extra_dps_multi"], "point": point["extra_dps_multi"], "high": point["extra_dps_multi"]}}
    if not flags:
        return out
    for end in ("low", "high"):
        prm = dict(extra)
        for f in flags.values():
            v = f[end]
            if isinstance(v, dict):
                prm[f["param"]] = dict(prm.get(f["param"]) or {}, **v)
            else:
                prm[f["param"]] = v
        r = rotation_for(build, sheet, engine, data, params=prm, **kw)
        out["single"][end], out["multi"][end] = r["extra_dps_single"], r["extra_dps_multi"]
        out[end] = r
    for view in ("single", "multi"):          # the point can sit outside a reading when the default is not one of the ends: widen, never narrow
        o = out[view]
        o["low"], o["high"] = min(o["low"], o["point"]), max(o["high"], o["point"])
    base = point["baseline"]["dps_total"]
    out["upper_extra_dps_single"] = out["single"]["high"]
    out["upper_relative_gain_single"] = out["single"]["high"] / base if base else 0.0
    out["unsourced_share_single"] = (out["single"]["high"] - out["single"]["low"]) / (base + out["single"]["high"]) if base else 0.0
    return out


def load_coverage() -> dict:
    """Parsing coverage stored in the parsed table."""
    if PARSED_PATH.exists():
        try:
            return _copy_json(_file_cached(_COVERAGE, PARSED_PATH, lambda raw: _copy_json(raw.get("coverage", {}))))
        except (OSError, ValueError):
            return {}
    return {}


def damage_rotation(result: dict, base_rotation: dict | None = None) -> dict:
    """``result['damage_rotation']`` merged into a copy of ``base_rotation`` (the engine's own rotation when given)."""
    rot = copy.deepcopy(base_rotation) if base_rotation else {}
    rot["actives"] = copy.deepcopy(result["damage_rotation"]["actives"])
    return rot


def render(res: dict) -> str:
    """Plain-English report of a rotation result."""
    b = res["baseline"]
    L = [f"Actives rotation: engine {res['engine']}, policy {res['policy']}, window {res['window_s']:.0f} s, animation {res['animation_s']:.2f} s/use",
         f"Baseline (damage.py, no actives): {b['dps_total']:,.0f} DPS; one main-hand hit = {b['unit_dmg']:,.0f}",
         f"Recognised actives: {len(res['owned'])}; priced {len(res['single']['abilities'])}; unpriced {len(res['unpriced'])}"]
    for title, key in (("Single target", "single"), (f"{res['n_targets']} targets", "multi")):
        v = res[key]
        L.append(f"\n{title}: gross {v['dps_gross']:,.0f} + buffs {v['dps_buffs']:,.0f} - auto lost {v['auto_dps_lost']:,.0f} "
                 f"= net {v['extra_dps_net']:+,.0f} DPS ({v['extra_dps_net'] / max(b['dps_total'], 1):+.1%}); "
                 f"auto time lost {v['auto_time_lost_frac']:.1%}; {v['hit_eq_per_s']:.2f} hit-eq/s")
        for ab in v["abilities"].values():
            L.append(f"  {ab['name'][:44]:44s} {ab['kind']:11s} {ab['uses_per_min']:6.2f}/min cd {ab['cooldown_s']:5.0f}s"
                     f"{'*' if ab['cooldown_assumed'] else ' '} hit-eq {ab['hit_eq_per_use']:6.2f} flat {ab['flat_dmg_per_use']:>9,.0f} "
                     f"gross {ab['dps_gross']:>8,.0f} buff {ab['dps_from_buff']:>8,.0f}")
    L.append("\nAssumptions ('*' = cooldown assumed, level D):")
    L += [" - " + x for x in res["assumptions"]]
    return "\n".join(L)


def main(argv=None) -> int:
    """CLI: ``python -m ddoengine.actives <build> [--scenario P_boss] [--policy burst] [--targets 3] [--json]`` or ``--build-tables``."""
    import argparse
    from . import damage, scenario as scenario_mod, score as score_mod, simparse
    ap = argparse.ArgumentParser(prog="ddoengine.actives", description="Active-ability rotation of a build.")
    ap.add_argument("build", nargs="?")
    ap.add_argument("--scenario", default="P_boss")
    ap.add_argument("--policy", default="sustained_single_target", choices=POLICIES)
    ap.add_argument("--targets", type=int, default=None)
    ap.add_argument("--window", type=float, default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--build-tables", action="store_true", help="re-parse the cache into data/actives/parsed_actives.json")
    a = ap.parse_args(argv)
    if a.build_tables:
        print(json.dumps(build_tables()["coverage"], indent=1))
        return 0
    if not a.build:
        ap.error("build required")
    build = simparse.load_build(a.build)
    sc = scenario_mod.get(a.scenario)
    sheet = score_mod.compute_sheet(build, sc)
    engine, _ = damage.detect_engine(build, sheet)
    ranged_all = damage.ENGINES[engine]["kind"] == "ranged" and damage.default_params()["ranged_special_doubleshot"] == "all"      # as damage.evaluate prices them
    res = rotation_for(build, sheet, engine, policy=a.policy, n_targets=a.targets, window_s=a.window, scenario=sc,
                       params={"ability_doublestrike": "all"} if ranged_all else None)
    print(json.dumps(res, indent=1, default=str) if a.json else render(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
