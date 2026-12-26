#!/usr/bin/env python3
"""Write web/data/ref-*.json: the game reference of page /data (docs/companion.md), from the engine's own loader.

    .venv/bin/python tools/reference_data.py            write the files and print the sizes
    .venv/bin/python tools/reference_data.py --check    exit 1 when web/data/ref-*.json differ from what the data gives

The source is ``ddoengine.cache.load`` (corrections included), ``ddoengine.spells``, ``ddoengine.monsters``, ``ddoengine.reaper`` and, for what
the build editor needs (docs/editor.md), the constants and slot rules of ``ddoengine.legal``.
Output is deterministic. Only ``ref-*.json`` files of web/data/ are written or removed. Keys that are empty or false are left out.

ref-index.json      {game_update, game_update_date, data_refreshed_on, counts {..}, files {name: [files]}}
Row files (feats, spells, monsters) are ``{"rows": [...]}``; a file too large for one load is ``{"files": [{file, rows, from, to}]}`` and the
rows are in ``ref-<name>-<n>.json``.

Effect lines ``e`` are sentences like in the game; ``d`` lists the indexes of the lines the damage estimate reads from the stat sheet.
``p`` 1 means the damage estimate also prices the ability itself (an attack, a clicky, an on-hit effect or a spell-like ability).

A figure "a / b / c" is rank by rank (for a feat: each time it is taken). "Counts toward X" means the ability only feeds the total shown on X; "(with X)" needs X as well.

feat row       n name, g [groups], a how it is taken, t description (game text), e, d, p, r [requirements], by [[class or race, level]],
               l lowest character level, x times it can be taken (when more than once), sl [feat slot kinds it can fill, trained feats only],
               slc [kinds it fills only when a condition of the build holds]
ref-trees-index.json {rows: [{n, slug, kind, req [..], rows, points (all ranks of all enhancements), file}]}
ref-tree-<slug>.json {n, kind, req, rows: [{id InternalName, n, tier, x, y (grid position), k ranks, c [cost per rank], s points spent in the
               tree first, rq [requirements], pre [ids of this tree all needed], any [[ids of this tree, one needed]], ex exclusive group,
               t, e, d, p, ck 1 clicky (else passive), sel [{n, c, k, s, rq, pre, any, ex, t, e, d, p, ck}]}]}
               A selection has no InternalName: it is named by ``n``. Its k and s are given only when they differ from the enhancement's.
ref-rules.json {abilities [..], point_cost {score: cost}, raise_levels [..], feat_levels [..], level_max, heroic_levels, classes_max, alignments [..],
               tomes {ability, by_level [[up to level, cap]], racial_ap, universal_ap, destiny_points}, past_life_max, heroic_ap, destiny_points,
               reaper_points, trees {class_universal, racial, destiny, reaper}, points {race: [build points]}, slots [feat slot kinds],
               slot_alias {kind: group it takes}, skills [{n, ab, trained 1 (needs a rank), cls [classes that have it as a class skill]}]}
ref-classes.json {rows: [{n, base (class it is a variant of), hd hit die, bab [by class level, from 0], fort/ref/will "good"|"poor",
               sk skill points, cs [class skills], cast casting ability, al [alignments], sp [spell points by class level],
               slots {class level: [slots of spell level 1..]}, auto [[level, feat]], pick [[level, kind of feat slot]], trees [..], heroic 0}]}
ref-races.json  {rows: [{n, ab {ability: modifier}, bp [build points], auto [..], pick [[level, kind]], e, d, trees [..]}]}
spell row      n, sc school, cls {class: spell level}, au [classes that have it without choosing it], cost {class: spell points; a class
               that is missing has no cost in the game data: show it as unknown}, cd cooldown seconds, dice [sentences], mcl caster level cap,
               save, m [metamagics], dt [damage types], use what the model does with it
ref-monsters.json {cols [..], ev {col: evidence letter}, rows [[..]], note, ranges}: one row per level and difficulty; ``*_lo``/``*_hi`` is the
               width of the model when one assumption moves at a time. ``boss_hp*`` are null at the
               lowest levels, where the boss model gives fewer hit points than a normal monster.
ref-reaper.json  {rows: [{skull, ..}], cols {key: label}, old [{skull, physical, spell}], notes [..]}
ref-targets.json {rows: [{key, label, note, fort, fort_range, hp, hp_range, ev {fort, hp}, types [..], boss}]}
ref-updates.json {current, rows: [{number, date, url, note}], corrections {count, by_evidence}}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ddoengine import actives, buildmodel, gear, legal, monsters, procs, reaper  # noqa: E402
from ddoengine.spells.control import CONTROL_DECLARED  # noqa: E402
from ddoengine.spells.tables import compendium_cooldown, rules, tables, tree_mech  # noqa: E402
from ddoengine.stats.consts import SKILL_ABILITY, TOME_CAPS, TRAINED_ONLY_SKILLS  # noqa: E402
from ddoengine.stats.helpers import TOME_MAX  # noqa: E402
from service.bench import texts  # noqa: E402
from service.bench.conditions import TARGETS  # noqa: E402
from tools.bench_catalogue import LEVEL_CAP, LIMIT_GZIP, _compact, _dump, _priced_proc, _slug, _split, gzip_size  # noqa: E402

OUT_DIR = ROOT / "web" / "data"

#: Effect types the damage estimate reads from the stat sheet (ddoengine/stats weapon and spell blocks), written out: the engine keeps no single list.
DAMAGE_TYPES = frozenset({
    "AbilityBonus", "MeleePower", "RangedPower", "Doublestrike", "Doubleshot", "DoublestrikeOffhand", "SongDoublestrike", "SongDoubleshot",
    "Strikethrough", "HelplessDamage", "OffHandAttackBonus", "FortificationBypass", "DodgeBypass",
    "SneakAttackDice", "SneakAttackDamage", "SneakAttackRange", "RangedSneakAttackRange", "SneakAttackAttack", "ImbueDice",
    "Weapon_Attack", "Weapon_Damage", "Weapon_AttackAndDamage", "Weapon_AttackAndDamageCritical", "Weapon_DamageCritical",
    "Weapon_AttackCritical", "Weapon_BaseDamage", "Weapon_Enchantment", "Weapon_EnchantmentClass", "Weapon_Keen", "WeaponKeenDamageType",
    "Weapon_CriticalRange", "WeaponCriticalRangeClass", "Weapon_CriticalMultiplier", "WeaponCriticalMultiplierClass",
    "Weapon_CriticalMultiplier19To20", "Weapon_VorpalRange", "Weapon_Alacrity", "WeaponAlacrityClass",
    "Weapon_AttackAbility", "WeaponAttackAbilityClass", "Weapon_DamageAbility", "WeaponDamageAbilityClass",
    "DamageAbilityMultiplier", "DamageAbilityMultiplierOffhand", "AddGroupWeapon",
    "WeaponAttackBonusClass", "WeaponAttackBonusCriticalClass", "WeaponAttackBonusDamageType", "WeaponDamageBonusClass",
    "WeaponDamageBonusCriticalClass", "WeaponDamageBonusDamageType",
    "SpellPower", "UniversalSpellPower", "SpellLore", "UniversalSpellLore", "SpellCriticalDamage", "UniversalSpellCriticalDamage", "SpellDC",
    "SpellPenetrationBonus", "SongSpellPenetration", "CasterLevel", "CasterLevelSpell", "CasterLevelSchool", "SongCasterLevel",
    "MaxCasterLevel", "MaxCasterLevelSpell", "MaxCasterLevelSchool", "EldritchBlastD6", "EldritchBlastD8", "SpellPowerReplacement",
})
#: Effect types that only organise the game data: nothing a player reads.
HIDDEN_TYPES = frozenset({"ExclusionGroup", "EnhancementTree", "DestinyTree", "CreateSlider", "MergeGroups"})
#: Words for the effect types the workbench wording does not name.
WORDS = {
    "ArcaneSpellFailure": "Arcane Spell Failure", "ArcaneSpellFailureShields": "Arcane Spell Failure from shields",
    "ArmorACBonus": "Armor Class from armor", "ACBonusShield": "Armor Class from shields", "ACPercent": "Armor Class", "ArmorCheckPenalty": "Armor Check Penalty",
    "CasterLevelSchool": "%s caster level", "CasterLevelSpell": "%s caster level", "MaxCasterLevelSchool": "%s maximum caster level",
    "MaxCasterLevelSpell": "%s maximum caster level", "DamageAbilityMultiplier": "ability modifier to damage multiplier",
    "DamageAbilityMultiplierOffhand": "off-hand ability modifier to damage multiplier", "DestinyAPBonus": "destiny points",
    "DodgeBonusTowerShield": "Dodge with a tower shield", "DodgeBypass": "Dodge Bypass", "DoublestrikeOffhand": "off-hand Doublestrike",
    "ArmorCheckPenaltyShield": "shield Armor Check Penalty", "EnchantArmor": "armor enhancement bonus", "ShieldEnchantment": "shield enhancement bonus",
    "ExtraActionBoost": "extra Action Boost uses", "ExtraLayOnHands": "extra Lay on Hands uses", "ExtraRage": "extra Rage uses",
    "ExtraSmite": "extra Smite uses", "ExtraTurns": "extra Turn Undead uses", "ExtraWildEmpathy": "extra Wild Empathy uses",
    "ExtraWildEmpathyCharges": "extra Wild Empathy uses", "FatePoint": "Fate Points", "GhostTouch": "Ghost Touch",
    "HitpointsPercent": "Hit Points", "HitpointsReaper": "Hit Points in Reaper", "HitpointsStyleBonus": "Hit Points from combat style",
    "ImplementInYourHands": "implement bonus from your weapons", "KiCritical": "Ki on a critical hit", "KiHit": "Ki on hit",
    "KiMaximum": "maximum Ki", "KiPassive": "passive Ki regeneration", "LOHRegenRate": "Lay on Hands regeneration",
    "MaxDexBonus": "maximum Dexterity bonus of armor", "MaxDexBonusTowerShield": "maximum Dexterity bonus of tower shields",
    "MissileDeflection": "missile deflection", "MissileDeflectionBypass": "bypasses missile deflection", "NaturalArmor": "Natural Armor",
    "OffHandAttackBonus": "off-hand attack chance", "OverrideBAB": "Base Attack Bonus set to your level", "PointBlankShotRange": "Point Blank Shot range",
    "RangedSneakAttackRange": "ranged Sneak Attack range", "RAPBonus": "racial action points", "UAPBonus": "universal action points",
    "Regeneration": "hit point regeneration", "RuneArmChargeRate": "rune arm charge rate", "RuneArmStableCharge": "rune arm stable charge",
    "RustSusceptability": "vulnerability to rust", "SLACharge": "spell-like ability charges", "SaveBonusAbility": "%s-based saves",
    "SaveNoFailOn1": "a roll of 1 does not automatically fail %s saves", "SecondaryShieldBash": "chance of a second shield bash",
    "SongACBonus": "Armor Class from your songs", "SongAttackBonus": "Attack from your songs", "SongCasterLevel": "caster level from your songs",
    "SongCount": "song uses", "SongDamageBonus": "damage from your songs", "SongDodgeBonus": "Dodge from your songs",
    "SongDoubleshot": "Doubleshot from your songs", "SongDoublestrike": "Doublestrike from your songs", "SongDuration": "song duration",
    "SongHealingAmp": "Healing Amplification from your songs", "SongNegativeHealingAmp": "Negative Healing Amplification from your songs",
    "SongPRR": "PRR from your songs", "SongRepairAmp": "Repair Amplification from your songs", "SongSaveBonus": "saves from your songs",
    "SongSkillBonus": "skills from your songs", "SongSpellPenetration": "Spell Penetration from your songs",
    "SongUniversalSpellPower": "Universal Spell Power from your songs", "SpellCostReduction": "Spell Point cost reduction",
    "SpellPointCostPercent": "Spell Point cost", "SpellResistance": "Spell Resistance",
    "ThreatBonusMelee": "melee threat", "ThreatBonusRanged": "ranged threat", "ThreatBonusSpell": "spell threat", "TrueSeeing": "True Seeing",
    "TumbleCharge": "tumble charges", "TurnBonus": "Turn Undead check", "TurnDiceBonus": "Turn Undead dice",
    "TurnLevelBonus": "Turn Undead level", "TurnMaxDice": "Turn Undead maximum hit dice", "UnconsciousRange": "Unconsciousness Range",
    "Weapon_BaseDamage": "base weapon damage dice of %s", "Weapon_AttackCritical": "Attack to confirm critical hits",
    "Weapon_DamageCritical": "damage on critical hits", "Weapon_Alacrity": "attack speed with %s", "WeaponAlacrityClass": "attack speed with %s",
    "Weapon_CriticalRange": "critical threat range with %s", "WeaponCriticalRangeClass": "critical threat range with %s",
    "Weapon_CriticalMultiplier": "critical multiplier with %s", "WeaponCriticalMultiplierClass": "critical multiplier with %s",
    "Weapon_CriticalMultiplier19To20": "critical multiplier on a 19-20 with %s", "Weapon_Keen": "Keen (wider critical threat range) with %s",
    "WeaponKeenDamageType": "wider critical threat range with %s", "Weapon_EnchantmentClass": "weapon enchantment with %s",
    "Weapon_Enchantment": "weapon enchantment with %s", "Weapon_VorpalRange": "vorpal range with %s",
    "WeaponAttackBonusClass": "Attack with %s", "WeaponAttackBonusDamageType": "Attack with %s",
    "WeaponAttackBonusCriticalClass": "Attack to confirm critical hits with %s", "WeaponAttackBonusCriticalDamageType": "Attack to confirm critical hits with %s",
    "WeaponDamageBonusClass": "damage with %s", "WeaponDamageBonusDamageType": "damage with %s", "WeaponDamageBonusStat": "ability to damage with %s",
    "WeaponDamageBonusCriticalClass": "damage on critical hits with %s", "WeaponDamageBonusCriticalDamageType": "damage on critical hits with %s",
    "WeaponDamageBonusCriticalStat": "ability to critical damage with %s", "WeaponOtherDamageBonus": "extra damage on hit",
    "WeaponOtherDamageBonusClass": "extra damage on hit with %s", "WeaponOtherDamageBonusCritical": "extra damage on a critical hit",
    "WeaponOtherDamageBonusCriticalClass": "extra damage on a critical hit with %s", "WeaponProficiencyClass": "%s proficiency",
    "WildsurgeChance": "Wild Surge chance", "EldritchBlastD6": "Eldritch Blast d6 dice", "EldritchBlastD8": "Eldritch Blast d8 dice",
    "EnergyResistance": "%s resistance", "DRBypass": "bypasses damage reduction", "HelplessDamageReduction": "damage taken while helpless reduced",
    "UniversalSpellLore": "Spell Critical Chance",
    "HirelingAbilityBonus": "hireling %s", "HirelingConcealment": "hireling Concealment", "HirelingDodge": "hireling Dodge",
    "HirelingFortification": "hireling Fortification", "HirelingGrantFeat": "hirelings gain %s", "HirelingHitpoints": "hireling Hit Points",
    "HirelingMRR": "hireling MRR", "HirelingMeleePower": "hireling Melee Power", "HirelingPRR": "hireling PRR",
    "HirelingRangedPower": "hireling Ranged Power", "HirelingSaveBonus": "hireling saves", "HirelingSpellPower": "hireling Spell Power",
}
PERCENT_TYPES = frozenset({
    "SpellLore", "UniversalSpellLore", "SpellCriticalDamage", "UniversalSpellCriticalDamage", "Doublestrike", "Doubleshot", "DodgeBonus",
    "DodgeCapBonus", "DodgeBypass", "Fortification", "FortificationBypass", "HelplessDamage", "HitpointsPercent", "SpellPointCostPercent",
    "Incorporeality", "Displacement", "Weapon_Alacrity", "WeaponAlacrityClass", "OffHandAttackBonus", "MovementSpeed", "ArcaneSpellFailure",
    "ACPercent", "SecondaryShieldBash", "WildsurgeChance", "Strikethrough", "DoublestrikeOffhand", "SongDoublestrike", "SongDoubleshot",
    "SongDodgeBonus", "HirelingDodge", "HirelingFortification", "HirelingConcealment",
})
_ALL_OF = {"AbilityBonus": "all ability scores", "SkillBonus": "all skills", "SaveBonus": "all", "TacticalDC": "all", "SpellDC": "all",
           "HirelingAbilityBonus": "ability scores"}
_WEAPON_GROUPS = {"All": "all weapons", "Melee": "melee weapons", "Ranged": "ranged weapons", "All Ranged": "ranged weapons",
                  "One Handed": "one-handed weapons", "Two Handed": "two-handed weapons", "Thrown": "thrown weapons"}
_ABILITY_FOR = {"Weapon_AttackAbility": "Attack", "WeaponAttackAbilityClass": "Attack", "Weapon_DamageAbility": "damage",
                "WeaponDamageAbilityClass": "damage"}
#: effect types that are a switch: the game data carries an amount that means nothing to a player
_FLAGS = frozenset({"SaveNoFailOn1", "TrueSeeing", "GhostTouch", "ImplementInYourHands", "Weapon_Keen", "WeaponKeenDamageType"})
#: a longer list of spells or weapons is written once, after the figure
_LIST_INLINE = 6
_HANDS = {"Weapon1": "main hand", "Weapon2": "off hand"}
_ABILITY_MODE = {"AbilityMod": "modifier", "HalfAbilityMod": "half your {} modifier", "ThirdAbilityMod": "a third of your {} modifier",
                 "AbilityTotal": "your {} score", "HalfAbilityTotal": "half your {} score", "AbilityValue": "your {} score"}
_HOW = {"Train": "Taken in a feat slot", "Automatic": "Given automatically", "HeroicPastLife": "Heroic past life",
        "RacialPastLife": "Racial past life", "IconicPastLife": "Iconic past life", "EpicPastLife": "Epic past life",
        "Favor": "Favor reward", "Special": "Special", "UniversalTree": "Unlocks an enhancement tree", "EpicDestinyTree": "Unlocks an epic destiny"}
#: placeholder class of the game data (a level not chosen yet)
_NO_CLASS = "Unknown"
#: actives rows of these kinds do damage or raise it
_ACTIVE_KINDS = frozenset({"strike", "cleave", "buff", "action_boost", "epic_strike", "epic_moment"})


# --------------------------------------------------------------------------- effects in words

def _num(v) -> str:
    return texts.number(v)


def _signed(v) -> str:
    return ("+" if v > 0 else "") + _num(v)


def _plain_name(name: str) -> str:
    """A stance, weapon group or condition of the data as words: "RepeatingCrossbow" -> "Repeating Crossbow"."""
    return texts.humanise(str(name).replace("Snapshot", ""))


def _weapon_words(items: list) -> str:
    return texts.joined(list(dict.fromkeys(_WEAPON_GROUPS.get(i) or _plain_name(i) for i in items)))


def _stat(effect: dict) -> tuple:
    """``(stat, tail)``: the stat an effect changes, worded as the workbench words it, and a long list of spells or weapons written after it."""
    parts, tail = [], ""
    for t in effect.get("types") or ():
        if t in HIDDEN_TYPES:
            continue
        items = [i for i in effect.get("items") or () if i and i != "Unknown"]
        word = WORDS.get(t) or texts.EFFECT_WORDS.get(t) or texts.humanise(t)
        weapon = t.startswith("Weapon") and "%s" in word
        if t in ("CasterLevelSpell", "MaxCasterLevelSpell") and len(items) > 1:
            items = [i for i in items if i != "All"]                # a placeholder beside the spell names
        if weapon:
            what = _weapon_words(items or ["All"])
        else:
            what = texts.joined([_ALL_OF.get(t, "all") if i == "All" else i for i in items])
        if "%s" in word and len(items) > _LIST_INLINE:
            tail = f" {'with' if weapon else 'for'}: {what}"
            what = ""
        if "%s" in word:
            word = word.replace("%s", what) if what else word.replace("%s", "").strip(" -")
            if not what:
                word = re.sub(r" (with|of)$", "", word)
        if word and word not in parts:
            parts.append(word)
    text = texts.joined(parts)
    return text[:1].upper() + text[1:], tail


def _feat_count(effect: dict, unit: str) -> tuple:
    """A table indexed by how many feats of one kind you have: ``("+1%", " per 2 Wilderness Lore feats, up to +16%")``."""
    values = effect.get("amount") or []
    steps = [i for i in range(1, len(values)) if values[i] != values[i - 1]]
    if not steps:
        return _signed(values[-1]) + unit, ""
    gaps = [b - a for a, b in zip(steps, steps[1:])]
    every = max(set(gaps), key=gaps.count) if gaps else steps[0]
    step = values[steps[0]] - values[steps[0] - 1]
    source = effect.get("stack_source") or "matching"
    per = f" per {source} feat" if every == 1 else f" per {every} {source} feats"
    return _signed(step) + unit, f"{per}, up to {_signed(values[-1])}{unit}"


def _listed(values: list, unit: str) -> tuple:
    """Values rank by rank; one figure when they are all the same."""
    if len(set(values)) == 1:
        return _signed(values[0]) + unit, ""
    first = next((i for i, v in enumerate(values) if v), 0)
    if first and len(set(values[first:])) == 1:
        return _signed(values[first]) + unit, f" from rank {first + 1}"
    return " / ".join(_signed(v) + unit for v in values), ""


def _span(values: list, unit: str) -> str:
    low = next((v for v in values if v), 0)
    return _signed(low) + unit if low == values[-1] else f"{_signed(low)}{unit} to {_signed(values[-1])}{unit}"


def _copies(effect: dict) -> int:
    """How many times one effect counts: the game data repeats the type once per copy."""
    types = effect.get("types") or [None]
    return types.count(types[0])


def _by_rank(effect: dict, ranks: int) -> list:
    """The values an effect takes on a row of ``ranks`` ranks."""
    values = effect.get("amount") or []
    atype = effect.get("atype") or ""
    if atype == "Simple" or not atype:
        return values[:1]
    if atype != "Stacks":
        return values
    copies = _copies(effect)
    if ranks == 1 and copies > 1 and copies <= len(values):
        return [values[copies - 1]]
    return values[:ranks]


def _amounts(effect: dict, percent: bool, ranks: int, shared: str) -> tuple:
    """``(number, words after the stat)`` of an effect; a number that starts with "=" is a rule ("equal to ...")."""
    values = effect.get("amount") or []
    atype = effect.get("atype") or ""
    unit = "%" if percent else ""
    if atype in _ABILITY_MODE:
        names = [i for i in effect.get("items") or () if i in texts.ABILITY_NAMES.values()]
        ability = texts.joined(names) or _plain_name(effect.get("stack_source") or "") or "ability"
        rule = _ABILITY_MODE[atype]
        return "=" + (f"your {ability} modifier" if rule == "modifier" else rule.format(ability)), ""
    if atype == "HalfStrikethrough":
        return "=half your Strikethrough", ""
    if not values:
        return "", ""
    if atype == "BAB":
        return _signed(values[0]) + unit, " per point of your Base Attack Bonus"
    if atype == "APCount":
        return _signed(values[0]) + unit, " per action point spent in the tree"
    if atype == "FeatCount":
        return _feat_count(effect, unit)
    if atype in ("Stacks", "Simple", ""):
        nonzero = [v for v in values if v]
        if shared == "grows":
            return _span(values, unit), ""
        if shared == "with" and nonzero and not (ranks > 1 and any(values[:ranks])):
            return (" / ".join(_signed(v) + unit for v in dict.fromkeys(nonzero)) if len(nonzero) <= 6 else _span(nonzero, unit)), ""
        mine = _by_rank(effect, ranks)
        if not any(mine):
            mine = nonzero
        if not mine:
            return "", ""
        if len(mine) <= 6:
            return _listed(mine, unit)
        return _span(mine, unit), " by rank"
    by = {"TotalLevel": " by character level", "ClassLevel": " by class level", "BaseClassLevel": " by class level",
          "ClassCasterLevel": " by caster level", "Slider": " (set by a slider)", "SliderValue": " (set by a slider)",
          "SliderValueLookup": " (set by a slider)", "AbilityTotalIndex": " by ability score"}.get(atype, "")
    return _span(values, unit), by


# --------------------------------------------------------------------------- totals shared between abilities

def _is_named(owner: str, display: str) -> bool:
    """Whether the label of a shared total names this ability (and not another one)."""
    d, name = display.lower(), owner.lower()
    short = name.split(": ", 1)[-1]
    if d in (name, short) or d.startswith(name) or d.startswith(short + ":") or d.endswith((": " + short, " " + short)):
        return True
    return len(short.split()) > 1 and re.search(rf"\b{re.escape(short)}\b", d) is not None


def _display_owners(data) -> dict:
    """``{label of an effect in the game data: {ability names that carry it}}``."""
    rows = [(n, f.get("effects")) for n, f in data.feats.items()] + [(n, r.get("effects")) for n, r in data.races.items()]
    for tree_name, tree in data.trees.items():
        if not _retired(tree_name):
            for item in tree["items"]:
                rows.append((item["name"], item.get("effects")))
                rows += [(sel["name"], sel.get("effects")) for sel in item.get("selections") or ()]
    out: dict = {}
    for owner, effects in rows:
        for e in effects or ():
            if e.get("display"):
                out.setdefault(e["display"], set()).add(owner)
    return out


def _share(effect: dict, owner: str, owners: dict) -> tuple:
    """How an effect stands towards the total it is labelled with: ``("counts", "Counts toward ...")`` when it only feeds another
    ability, ``("grows", "")`` when this ability holds a total others feed, ``("with", other ability)`` when two abilities make it, or ``("", "")``."""
    display = effect.get("display")
    if not display or effect.get("atype") != "Stacks" or not owner:
        return "", ""
    holders = owners.get(display) or {owner}
    named = sorted(n for n in holders if _is_named(n, display))
    values = effect.get("amount") or []
    if _is_named(owner, display):
        if set(holders) - set(named):
            return "grows", ""
        parts = re.split(r" \+ | and ", display)
        if len(parts) > 1:
            short = owner.split(": ", 1)[-1].lower()
            others = [p for p in parts if short not in p.lower()]
            if others and len(others) < len(parts):
                return "with", texts.joined(others)
        return "", ""
    if named:
        return "counts", f"Counts toward {texts.joined(named)}"
    if len(holders) > 1 and len(values) > 1 and not any(_by_rank(effect, 1)):
        return "counts", f"Counts toward the {display}" + ("" if "bonus" in display.lower() else " bonus")
    return "", ""


def _spell_like(effect: dict, verb: str) -> str:
    items = effect.get("items") or []
    name = items[0] if items else "a spell"
    values = effect.get("amount") or []
    cls = items[1] if len(items) > 1 and items[1] not in ("None", "Unknown") else ""
    if verb == "sla":
        extra = []
        if len(values) >= 4:
            if values[1]:
                extra.append(f"{_num(values[1])} spell points")
            if values[3]:
                extra.append(f"cooldown {_num(values[3])} s")
        return f"Spell-like ability: {name}" + (f" ({', '.join(extra)})" if extra else "")
    level = f" (spell level {_num(values[0])})" if values and values[0] else ""
    return f"Adds {name} to your {cls + ' ' if cls else ''}spells{level}"


def effect_line(effect: dict, names: dict, owner: str = "", ranks: int = 1, owners: dict | None = None) -> str:
    """One effect of the ability ``owner`` (with ``ranks`` ranks) as a sentence a player reads; "" for effects that only organise the data.
    ``owners`` (:func:`_display_owners`) tells the totals that several abilities feed."""
    types = [t for t in effect.get("types") or () if t not in HIDDEN_TYPES]
    if not types:
        return ""
    items = [i for i in effect.get("items") or () if i and i != "Unknown"]
    first = types[0]
    shared, other = _share(effect, owner, owners or {})
    if shared == "counts":
        return other
    if first == "SpellLikeAbility":
        line = _spell_like(effect, "sla")
    elif first in ("GrantSpell", "SpellListAddition"):
        line = _spell_like(effect, "list")
    elif first == "GrantFeat":
        line = f"Grants the feat {texts.joined(items)}" if items else "Grants a feat"
    elif first == "Immunity":
        line = f"Immunity to {texts.joined(items)}" if items else "Immunity"
    elif first == "AddGroupWeapon":
        group, weapons = _plain_name(items[0]) if items else "", _weapon_words(items[1:])
        if not weapons:
            line = "Adds weapons to a weapon group"
        else:
            line = f"Proficiency with {weapons}" if group == "Proficiency" else f"Adds {weapons} to your {group} weapons"
    elif first in _ABILITY_FOR:
        abilities = [i for i in items if i in texts.ABILITY_NAMES.values()]
        weapons = [i for i in items if i not in abilities and i != "All"]
        uses = texts.joined(list(dict.fromkeys(_ABILITY_FOR[t] for t in types if t in _ABILITY_FOR)))
        line = f"You can use {texts.joined(abilities) or 'another ability'} for {uses}" + (f" with {_weapon_words(weapons)}" if weapons else "")
    elif first == "SpellPowerReplacement":
        line = f"{items[0]} spells use your {texts.joined(items[1:])} Spell Power when it is higher" if len(items) > 1 else "Changes a Spell Power"
    elif first in _FLAGS:
        line = "".join(_stat(effect))
    elif first == "DRBypass":
        what = effect.get("value") or ""
        line = f"{texts.joined(items) if len(items) <= 6 else 'Your weapons'} bypass {what + ' ' if what else ''}damage reduction"
    elif first == "DR":
        kind = [i for i in items if i != "%"]
        values = _by_rank(effect, ranks)
        unit = "%" if "%" in items else ""
        figures = " / ".join(_num(v) + unit for v in values) if len(values) <= 6 else f"{_num(values[0])}{unit} to {_num(values[-1])}{unit}"
        line = f"Damage Reduction {figures}" + (f" ({texts.joined(kind)})" if kind else "")
    elif any(t.startswith("MetamagicCost") for t in types):
        metas = [t[len("MetamagicCost"):] for t in types if t.startswith("MetamagicCost")]
        meta = texts.joined(list(dict.fromkeys(texts.humanise(m) for m in metas)))
        values = _by_rank(effect, ranks)
        amounts = " / ".join(_num(abs(v)) for v in values)
        more = "more" if all(v > 0 for v in values) else "fewer"
        line = f"{meta} metamagic costs {amounts} {more} spell point{'' if amounts == '1' else 's'}"
    elif effect.get("dice"):
        d = effect["dice"]
        def part(key):
            v = d.get(key)
            return " / ".join(_num(x) for x in v) if isinstance(v, list) else _num(v or 0)
        roll = f"{part('n')}d{part('s')}" + (f"+{part('bonus')}" if d.get("bonus") else "") if d.get("n") else part("bonus")
        stat, tail = _stat(effect)
        line = f"+{roll} {d.get('type') + ' ' if d.get('type') else ''}{stat[:1].lower()}{stat[1:]}{tail}"
    elif effect.get("amount") and not any(effect["amount"]) and effect.get("atype") in ("Simple", "Stacks"):
        return ""                                      # a bonus of zero changes nothing
    else:
        stat, tail = _stat(effect)
        number, after = _amounts(effect, bool(effect.get("percent")) or first in PERCENT_TYPES, ranks, shared)
        bonus = (effect.get("bonus") or "").strip()
        kind = "" if bonus in ("", "Stacking", "Untyped", "Not Set", "Base") or stat.lower().startswith(bonus.lower()) else f"{bonus} "
        if number.startswith("="):
            line = f"{kind}{stat} equal to {number[1:]}{after}{tail}"
        elif number:
            line = f"{number} {kind}{stat}{after}{tail}"
        else:
            line = f"{kind}{stat}{tail}"
        if effect.get("value") and not number:
            line += f": {effect['value']}"
    if shared == "grows":
        line += ", growing with what else counts toward it"
    condition = requirement_words(effect.get("reqs"), names)
    if shared == "with" and not any(other in c for c in condition):
        line += f" (with {other})"
    if condition:
        line += f" (only with: {'; '.join(condition)})"
    return " ".join(line.split())


# --------------------------------------------------------------------------- requirements in words

def _requirement(req: dict, names: dict) -> str:
    kind = req.get("type") or ""
    items = [str(i) for i in req.get("item") or () if i]
    what = " or ".join(items)
    value = req.get("value")
    v = _num(value) if value is not None else ""
    first = items[0] if items else ""
    if kind == "Level":
        return f"character level {v}"
    if kind == "SpecificLevel":
        return f"taken at character level {v}"
    if kind in ("Class", "BaseClass"):
        return f"{what} levels" + (f" ({v})" if v else "")
    if kind in ("ClassMinLevel", "BaseClassMinLevel"):
        return f"{what} level {v}"
    if kind in ("ClassAtLevel", "BaseClassAtLevel"):
        return f"a {what} level at character level {v}"
    if kind in ("Feat", "FeatTrained", "FeatAnySource"):
        return f"the {what} feat" + (f" taken {v} times" if value and value > 1 else "")
    if kind == "Enhancement":
        name = names.get(first, "another enhancement")
        rest = [i for i in items[1:]]
        return f"the enhancement {name}" + (f" ({rest[0]})" if rest else "") + (f" rank {v}" if value and value > 1 else "")
    if kind == "Stance":
        m = re.match(r"^(-?)(\d+)% (.+)$", first)
        if m:
            return f"{'below' if m[1] else 'at least'} {m[2]}% {m[3].replace('Hitpoints', 'Hit Points')}"
        return f"{_plain_name(first)} active"
    if kind == "Race":
        return f"the {what} race"
    if kind == "RaceConstruct":
        return "a construct race"
    if kind == "NotConstruct":
        return "a race that is not a construct"
    if kind == "BAB":
        return f"Base Attack Bonus {v}"
    if kind == "Ability":
        return f"{what} {v}"
    if kind == "Skill":
        return f"{v} ranks in {what}"
    if kind == "Exclusive":
        return "no other choice of the same group"
    if kind == "StartingWorld":
        return f"starting in {what}"
    if kind in ("Alignment", "AlignmentType"):
        return f"{what} alignment"
    if kind == "EnemyType":
        return f"against {what} targets"
    if kind == "MaterialType":
        return f"a {first} weapon" + (f" in the {_HANDS.get(items[1], items[1])}" if len(items) > 1 else "")
    if kind == "ItemTypeInSlot" and len(items) > 1:
        return f"{items[1]} armor" if first == "Armor" else f"{items[1]} in the {first} slot"
    if kind == "ItemSlot":
        return f"an item in the {' or '.join(_HANDS.get(i, i) for i in items)}"
    if kind == "AbilityGreaterCondition" and len(items) > 1:
        return f"{first} higher than {items[1]}"
    if kind == "WeaponTypesEquipped" and len(items) > 1:
        return f"{_plain_name(first)} in each hand" if first == items[1] else f"{_plain_name(first)} and {_plain_name(items[1])} equipped"
    if kind in ("GroupMember", "GroupMember2"):
        return f"a {_plain_name(first)} weapon"
    if kind == "WeaponClassMainHand":
        return f"a {_plain_name(what)} weapon in the main hand"
    if kind == "WeaponClassOffHand":
        return f"a {_plain_name(what)} weapon in the off hand"
    if kind in ("WeaponGroup", "WeaponTypesEquipped"):
        return f"{_plain_name(what)} equipped"
    return f"{texts.humanise(kind).lower()} {what}".strip()


def requirement_words(reqs: dict | None, names: dict) -> list:
    """``{"all", "one_of", "none_of"}`` as a list of clauses."""
    if not reqs:
        return []
    out = [_requirement(r, names) for r in reqs.get("all") or ()]
    out += ["one of: " + ", ".join(_requirement(r, names) for r in group) for group in reqs.get("one_of") or () if group]
    out += ["none of: " + ", ".join(_requirement(r, names) for r in group) for group in reqs.get("none_of") or () if group]
    return list(dict.fromkeys(out))


# --------------------------------------------------------------------------- what the damage estimate reads

def _lines(effects, names: dict, owner: str = "", ranks: int = 1, owners: dict | None = None) -> tuple:
    """``(effect lines, indexes of the lines the damage estimate reads)``."""
    lines, counted = [], []
    for effect in effects or ():
        line = effect_line(effect, names, owner, ranks, owners)
        if not line or line in lines:
            continue
        types = effect.get("types") or ()
        read = DAMAGE_TYPES.intersection(types) or ("SpellLikeAbility" in types and _priced_spell((effect.get("items") or [""])[0]))
        if read and not line.startswith("Counts toward "):
            counted.append(len(lines))
        lines.append(line)
    return lines, counted


def _priced_spell(name: str) -> bool:
    spells = tables()[0]
    return bool((spells.get(name) or {}).get("parts")) and name not in (rules().get("exclude_dps") or {}).get("names", ())


def _priced_names() -> tuple:
    """``(exact (tree, enhancement, selection) of priced actives, (tree, enhancement) of them, "Tree: Item" keys of the tree mechanics, feat names)``."""
    rows = []
    for path in (actives.PARSED_PATH, actives.CURATED_PATH):
        rows += json.loads(path.read_text(encoding="utf-8")).get("rows", [])
    exact, feats = set(), set()
    for r in rows:
        if (r.get("parsed") or {}).get("kind") not in _ACTIVE_KINDS:
            continue
        if r.get("tree"):
            exact.add((r["tree"], r.get("item"), r.get("selection")))
        elif (r.get("owned_when") or {}).get("feat"):
            feats.add(r["owned_when"]["feat"])
    mech = tree_mech()
    owned = set()
    for section, body in mech.items():
        if section.startswith("_"):
            continue
        for row in (body.values() if isinstance(body, dict) else body):
            if isinstance(row, dict):
                owned.update(row.get("own") or ())
                if row.get("enh"):
                    owned.add(row["enh"])
    riders = json.loads((ROOT / "data" / "actives" / "riders.json").read_text(encoding="utf-8"))
    for r in riders.get("rows", []):
        pair = (r.get("owned_when") or {}).get("tree_item")
        if pair:
            exact.add((pair[0], pair[1], None))
    return exact, owned, feats


def _proc(name: str, effects, text: str, kind: str) -> bool:
    found = procs.structured_procs(effects or [], name, kind, kind, text)
    if not _priced_proc(found) and procs._is_procish(text or ""):
        found = procs.parse_text(name, text, kind, kind)
    return _priced_proc(found)


# --------------------------------------------------------------------------- rows

def _names(data) -> dict:
    """Internal enhancement id of the data -> the name a player reads."""
    return {it["internal"]: it["name"] for tree in data.trees.values() for it in tree["items"] if it.get("internal")}


def _grants(data) -> dict:
    """``{feat: [[class or race, level]]}`` of the automatic feats."""
    out: dict = {}
    for owner, rec in list(data.classes.items()) + list(data.races.items()):
        for a in rec.get("auto_feats") or ():
            out.setdefault(a["feat"], set()).add((owner, a.get("level") or 1))
    for name, feat in data.feats.items():
        owner = (feat.get("owner") or {}).get("name")
        if owner and name not in out:
            out[name] = {(owner, 0)}
    return {k: [[o, lv] if lv else [o] for o, lv in sorted(v)] for k, v in out.items()}


def _min_level(reqs: dict) -> int:
    return max((int(r["value"]) for r in (reqs or {}).get("all") or () if r.get("type") == "Level" and r.get("value")), default=0)


def _slot_kinds(data) -> list:
    """Every feat slot kind a build can have: the standard one, the class and race ones, the optional swap slot."""
    kinds = {s["type"] for src in list(data.classes.values()) + list(data.races.values()) for s in src.get("feat_slots") or ()}
    return sorted(kinds | {"Standard", legal.ALTER_DARK_GIFT})


def _feat_slots(data, feat: dict) -> tuple:
    """``(kinds a trained feat fills, kinds it fills only when one of its conditional groups holds)``, by the engine's own test."""
    if feat.get("acquire") != "Train":
        return [], []
    idx, kinds = legal.index(data), _slot_kinds(data)
    always = [k for k in kinds if legal._feat_fits(idx, feat, k)]
    groups = list(feat.get("groups") or ()) + [g for c in feat.get("conditional_groups") or () for g in c.get("groups") or ()]
    return always, [k for k in kinds if k not in always and legal._feat_fits(idx, feat, k, groups)]


def feat_row(name: str, feat: dict, grants: list, names: dict, priced_feats: set, owners: dict, slots: tuple) -> dict:
    """One feat of ref-feats."""
    lines, counted = _lines(feat.get("effects"), names, name, feat.get("max_times") or 1, owners)
    lines = [re.sub(r" from rank (\d+)", r" once taken \1 times", x) for x in lines]   # a feat has no ranks: it is taken again
    text = feat.get("description") or ""
    times = feat.get("max_times") or 1
    return _compact({
        "n": name, "g": list(feat.get("groups") or ()), "a": _HOW.get(feat.get("acquire"), ""), "t": text, "e": lines, "d": counted,
        "p": 1 if name in priced_feats or _proc(name, feat.get("effects"), text, "feat") else 0,
        "r": requirement_words(feat.get("requirements"), names), "by": grants, "l": _min_level(feat.get("requirements")),
        "x": times if times > 1 else 0, "sl": slots[0], "slc": slots[1]})


def _links(reqs: dict | None, ids: set) -> dict:
    """``pre`` (all needed), ``any`` (one of each list) and ``ex`` (exclusive group) of a requirement block, within the tree of ``ids``."""
    def refs(rows) -> list:
        return list(dict.fromkeys(r["item"][0] for r in rows or () if r["type"] == "Enhancement" and r.get("item") and r["item"][0] in ids))
    reqs = reqs or {}
    groups = [r["item"][1] for r in reqs.get("all") or () if r["type"] == "Exclusive" and len(r.get("item") or ()) > 1]
    return {"pre": refs(reqs.get("all")), "any": [g for g in map(refs, reqs.get("one_of") or ()) if g], "ex": groups[0] if groups else ""}


def enhancement_row(tree: str, item: dict, names: dict, priced: tuple, owners: dict, ids: set) -> dict:
    """One enhancement of a tree file."""
    exact, owned, _ = priced
    name, text = item["name"], item.get("description") or ""
    ranks = item.get("ranks") or 1
    lines, counted = _lines(item.get("effects"), names, name, ranks, owners)
    selections = []
    for sel in item.get("selections") or ():
        s_lines, s_counted = _lines(sel.get("effects"), names, sel["name"], ranks, owners)
        s_text = sel.get("description") or ""
        p = (tree, name, sel["name"]) in exact or f"{tree}: {sel['name']}" in owned or f"{name} / {sel['name']}" in owned or f"{tree}: {name} / {sel['name']}" in owned \
            or _proc(name, sel.get("effects"), s_text, "enhancement")
        selections.append(_compact({"n": sel["name"], "c": list(sel.get("costs") or ()), "rq": requirement_words(sel.get("requirements"), names),
                                    "t": s_text, "e": s_lines, "d": s_counted, "p": 1 if p else 0, "ck": 1 if sel.get("clickie") else 0,
                                    "k": sel.get("ranks"), "s": sel.get("min_spent")} | _links(sel.get("requirements"), ids)))
    p = (tree, name, None) in exact or name in owned or f"{tree}: {name}" in owned or _proc(name, item.get("effects"), text, "enhancement")
    return _compact({
        "id": item["internal"], **_links(item.get("requirements"), ids), "n": name, "tier": item.get("tier"), "x": item.get("xpos"), "y": item.get("ypos"), "k": item.get("ranks"),
        "c": list(item.get("costs") or ()), "s": item.get("min_spent"), "rq": requirement_words(item.get("requirements"), names),
        "t": text, "e": lines, "d": counted, "p": 1 if p else 0, "ck": 1 if item.get("clickie") else 0, "sel": selections}) | \
        {"tier": item.get("tier") or 0, "x": item.get("xpos") or 0, "y": item.get("ypos") or 0}


def _retired(name: str) -> bool:
    """Old versions of a tree that the game data keeps beside the current one."""
    return name.endswith(" V1")


def tree_files(data, names: dict, priced: tuple, owners: dict) -> tuple:
    """``(index rows, {file: bytes})``."""
    index, files = [], {}
    for name in sorted(data.trees):
        if _retired(name):
            continue
        tree = data.trees[name]
        ids = {it["internal"] for it in tree["items"]}
        rows = [enhancement_row(name, it, names, priced, owners, ids) for it in sorted(tree["items"], key=lambda i: (i.get("tier") or 0, i.get("xpos") or 0, i.get("ypos") or 0, i["name"]))]
        req = requirement_words(tree.get("requirements"), names)
        fname = f"ref-tree-{_slug(name)}.json"
        if fname in files:
            raise SystemExit(f"error two trees give {fname}\nFix: make the file name of {name!r} unique.")
        files[fname] = _dump(_compact({"n": name, "kind": tree.get("kind"), "req": req, "rows": rows}))
        points = sum(sum(it.get("costs") or ()) * (it.get("ranks") or 1 if len(it.get("costs") or ()) == 1 else 1) for it in tree["items"])
        index.append(_compact({"n": name, "slug": _slug(name), "kind": tree.get("kind"), "req": req, "rows": len(rows), "points": points, "file": fname}))
    return index, files


def _trees_of(data, kinds: tuple, owner: str) -> list:
    out = []
    for name, tree in data.trees.items():
        reqs = tree.get("requirements") or {}
        wanted = [r for r in (reqs.get("all") or []) + [x for g in reqs.get("one_of") or [] for x in g] if r.get("type") in kinds]
        if not _retired(name) and any(owner in (r.get("item") or ()) for r in wanted):
            out.append(name)
    return sorted(out)


def class_row(name: str, cls: dict, data) -> dict:
    """One class of ref-classes."""
    saves = {k: {"type2": "good", "type1": "poor"}.get(v) for k, v in (cls.get("saves") or {}).items()}
    heroic = not cls.get("not_heroic")
    row = _compact({
        "n": name, "base": cls.get("base_class"), "hd": cls.get("hit_die"), "bab": [int(v) if v == int(v) else v for v in cls.get("bab") or []],
        "fort": saves.get("fort"), "ref": saves.get("ref"), "will": saves.get("will"), "sk": cls.get("skill_points"),
        "cs": sorted(cls.get("class_skills") or ()), "cast": cls.get("casting_stat"), "al": cls.get("alignments"),
        "sp": cls.get("spell_points_per_level") if any(cls.get("spell_points_per_level") or ()) else None,
        "slots": {k: v for k, v in sorted((cls.get("spell_slots") or {}).items(), key=lambda kv: int(kv[0])) if any(v)},
        "auto": sorted([a["level"], a["feat"]] for a in cls.get("auto_feats") or ()),
        "pick": sorted([s["level"], s["type"]] for s in cls.get("feat_slots") or ()),
        "trees": _trees_of(data, ("Class", "BaseClass", "ClassMinLevel", "BaseClassMinLevel"), name)})
    if not heroic:
        row["heroic"] = 0
    return row


def race_row(name: str, race: dict, names: dict, data, owners: dict) -> dict:
    """One race of ref-races."""
    lines, counted = _lines(race.get("effects"), names, name, 1, owners)
    return _compact({
        "n": name, "ab": {texts.ABILITY_NAMES[k]: v for k, v in (race.get("abilities") or {}).items() if v}, "bp": race.get("build_points"),
        "auto": sorted({a["feat"] for a in race.get("auto_feats") or ()}), "pick": sorted([s["level"], s["type"]] for s in race.get("feat_slots") or ()),
        "e": lines, "d": counted, "trees": _trees_of(data, ("Race",), name)})


def _dice_words(part: dict, per: str) -> str:
    """One damage part: "1d6+3 Fire damage per caster level"."""
    def roll(d):
        if not d or not (d[0] or (len(d) > 2 and d[2])):
            return ""
        bonus = d[2] if len(d) > 2 else 0
        return (f"{d[0]}d{d[1]}" + (f"+{bonus}" if bonus else "")) if d[0] else str(bonus)
    base, bonus, step = roll(part.get("base")), roll(part.get("bonus")), part.get("step")
    every = f" per {step} {per}s" if step and step > 1 else f" per {per}"
    words = [base] if base else []
    if bonus:
        words.append(bonus + every)
    return f"{' plus '.join(words)} {part.get('damage') or ''} damage".replace("  ", " ").strip() if words else ""


def _xml_dice(die: dict) -> str:
    n, s, bonus = die.get("n"), die.get("s"), die.get("bonus")
    if isinstance(n, list) or isinstance(s, list) or isinstance(bonus, list) or not (n and s):
        return ""
    step = die.get("per_caster_levels")
    every = "" if die.get("kind") == "base" else f" per {_num(step)} caster levels" if step and step > 1 else " per caster level"
    return f"{_num(n)}d{_num(s)}" + (f"+{_num(bonus)}" if bonus else "") + f"{every} {die.get('damage') or ''}".rstrip()


def _control(name: str, entry: dict) -> bool:
    save = (entry.get("save") or entry.get("dc") or {})
    return name in CONTROL_DECLARED or save.get("type") in ("Death", "Low HD Death", "Stun", "Daze")


def spell_row(name: str, data) -> dict:
    """One spell of ref-spells: the class data of the game, the dice the model uses when it has them."""
    spells = tables()[0]
    xml, model = data.spells.get(name) or {}, spells.get(name) or {}
    signed = xml.get("level_by_class") or model.get("level_by_class") or {}
    classes = {c: abs(lv) for c, lv in signed.items()}             # a negative level marks a spell the class has without choosing it
    cost = {c: v for c, v in (xml.get("cost_by_class") or {}).items() if v is not None}
    for c in classes:
        for row in (data.classes.get(c) or {}).get("class_spells") or ():
            if row.get("name") == name and row.get("cost"):
                cost.setdefault(c, row["cost"])
    cds = {compendium_cooldown(name, c) for c in classes} or {compendium_cooldown(name, None)}
    cds.discard(None)
    parts = model.get("parts") or []
    per = model.get("per") or "caster level"
    dice = [w for w in (_dice_words(p, per) for p in parts) if w] or [w for w in (_xml_dice(d) for d in xml.get("dice") or ()) if w]
    save = model.get("save") or xml.get("dc") or {}
    excluded = name in (rules().get("exclude_dps") or {}).get("names", ())
    if _priced_spell(name):
        use = "Damage counted when the spell is in the rotation."
    elif _control(name, model or xml):
        use = "The chance to land is shown. No damage is counted."
    elif name in data.self_party_buffs:
        use = "Counted on the stat sheet when the buff is switched on."
    elif excluded:
        use = "Left out of the damage estimate."
    else:
        use = "Not counted."
    old, new = xml.get("max_caster_level"), model.get("max_cl")
    if old and new and old > 0 and old != new:
        use += (f" Maximum caster level {_num(new)}: the game data files say {_num(old)}; the newer figure comes from the Update 81.4 "
                "release notes and the DDO Compendium.")
    return _compact({
        "n": name, "sc": xml.get("school") or model.get("school"), "cls": dict(sorted(classes.items())),
        "au": sorted(c for c, lv in signed.items() if lv < 0), "cost": dict(sorted(cost.items())),
        "cd": sorted(cds)[0] if len(cds) == 1 else (f"{_num(min(cds))} to {_num(max(cds))}" if cds else None),
        "dice": dice, "mcl": model.get("max_cl") or xml.get("max_caster_level"),
        "save": " ".join(x for x in (save.get("versus"), save.get("type")) if x),
        "m": sorted(model.get("metamagics") or xml.get("metamagics") or ()),
        "dt": sorted({p["damage"] for p in parts if p.get("damage") and p["damage"] != "same"} or ({xml["element"]} if xml.get("element") else set())),
        "use": use})


_MONSTER_FIELDS = (("hp", "Hit points", "hp"), ("boss_hp", "Boss hit points", "boss_hp"), ("ac", "Armor Class", "ac"),
                   ("attack_bonus", "Attack bonus", "attack_bonus"), ("dmg_per_hit", "Damage per hit", "dmg_per_hit"), ("dc", "Spell and ability DC", "dc"),
                   ("save_fort", "Fortitude save", "saves"), ("save_ref", "Reflex save", "saves"), ("save_will", "Will save", "saves"))


def monster_rows() -> tuple:
    """``(columns, evidence by column, rows)`` of every level and difficulty."""
    cols = ["level", "difficulty"]
    for key, _, _ in _MONSTER_FIELDS:
        cols += [key, key + "_lo", key + "_hi"]
    evidence, rows = {}, []
    for difficulty in monsters.DIFFICULTIES + monsters.REAPER_DIFFICULTIES:
        for level in range(monsters.MIN_LEVEL, monsters.MAX_LEVEL + 1):
            interval = monsters.monster_interval(level, difficulty)
            mid = monsters.monster_at(level, difficulty)
            row = [level, difficulty]
            for key, _, ev in _MONSTER_FIELDS:
                lo, value, hi = interval[key]
                if key == "boss_hp":
                    normal_lo, normal, _ = interval["hp"]
                    if value < normal:                  # below the range of the boss model: no figure
                        row += [None, None, None]
                        evidence[key] = mid["evidence"][ev]
                        continue
                    lo = max(lo, normal_lo)
                row += [_short(value), _short(lo), _short(hi)]
                evidence[key] = mid["evidence"][ev]
            rows.append(row)
    return cols, evidence, rows


def _short(v):
    return int(round(v)) if abs(v) >= 100 or v == int(v) else round(v, 1)


def reaper_doc() -> dict:
    """What each skull changes."""
    cols = {"dmg_quest": "Damage you deal in quests (%)", "dmg_raid": "Damage you deal in raids (%)", "taken": "Damage you take (times)",
            "self_heal": "Self healing in combat (%)", "heal_other": "Healing given, and self healing out of combat (%)",
            "cc": "Duration of crowd control on you (%)", "death_timer": "Death timer (s)", "conc_bypass": "Concealment bypassed by monsters (points)",
            "inc_bypass": "Incorporeality bypassed by monsters (points)", "saves": "Added to monster saves"}
    rows = []
    for s in reaper.SKULLS:
        rows.append({"skull": s, "dmg_quest": _short(100 * reaper.dmg_dealt(s)), "dmg_raid": _short(100 * reaper.dmg_dealt(s, "raids")),
                     "taken": _short(reaper.dmg_taken(s)), "self_heal": _short(100 * reaper.self_heal_combat(s)),
                     "heal_other": _short(100 * reaper.heal_other(s)), "cc": _short(100 * reaper.CC[s]), "death_timer": reaper.death_timer(s),
                     "conc_bypass": reaper.conc_bypass(s), "inc_bypass": reaper.inc_bypass(s),
                     "saves": _short(monsters.difficulty_scale(f"R{s}")["saves"])})
    old = [{"skull": s, "physical": reaper.OLD_PHYSICAL_PCT[s], "spell": reaper.OLD_SPELL_PCT[s]} for s in reaper.SKULLS]
    return {"cols": cols, "rows": rows, "old": old,
            "notes": [f"Crowd control on you never lasts less than {_num(reaper.CC_FLOOR_S)} s.",
                      "The current table is the community wiki's after Update 81.4. The old one, for reading older damage reports, is from before it.",
                      "On the Monsters page, R1 to R10 carry the Elite hit points and Armor Class: as far as we know, skulls do not change them. Casual, Normal and Hard have their own."]}


def _range(values):
    return [None if v is None else _short(v) for v in values] if values else None


def targets_doc() -> dict:
    """The targets the workbench offers."""
    rows = []
    for key, (fid, label, note) in TARGETS.items():
        rec = json.loads((ROOT / "data" / "targets" / f"{fid}.json").read_text(encoding="utf-8"))
        fields = rec.get("fields") or {}
        fort, hp = fields.get("fortification") or {}, fields.get("hp") or {}
        rows.append(_compact({
            "key": key, "label": label, "note": note, "fort": _short(fort["value"]) if fort.get("value") is not None else None,
            "fort_range": _range(fort.get("range")), "hp": hp.get("value"), "hp_range": _range(hp.get("range")),
            "ev": _compact({"fort": fort.get("level"), "hp": hp.get("level") if hp.get("value") is not None else None}),
            "types": rec.get("enemy_types"), "boss": 1 if rec.get("boss") else 0}) | ({"fort": 0} if fort.get("value") == 0 else {}))
    return {"rows": rows}


def updates_doc() -> dict:
    """Known game updates, and how many corrections are applied on top of the game data."""
    ledger = json.loads((ROOT / "data" / "game-updates.json").read_text(encoding="utf-8"))["updates"]
    version = json.loads((ROOT / "data" / "DATA-VERSION.json").read_text(encoding="utf-8"))
    corrections = json.loads((ROOT / "data" / "data-corrections.json").read_text(encoding="utf-8"))["corrections"]
    by: dict = {}
    for c in corrections:
        word = {"frame-confirmed": "read on an in-game tooltip", "family-inferred": "same family as an item read in game",
                "release-notes": "stated in official release notes"}.get(c.get("evidence"), "from another cited source")
        by[word] = by.get(word, 0) + 1
    rows = [_compact({"number": u["number"], "date": u["date"], "url": u.get("notes_url"),
                      "note": "" if u.get("note") == f"Update {u['number']}" else u.get("note")}) for u in ledger]
    return {"current": {"game_update": version["game_update"], "data_refreshed_on": version["refreshed_on"]},
            "rows": sorted(rows, key=lambda r: r["date"], reverse=True),
            "corrections": {"count": len(corrections), "by_evidence": dict(sorted(by.items()))}}


def rules_doc(data) -> dict:
    """The constants of the legality checker and of the sheet that the build editor draws with; the server's answer wins."""
    heroic = {n: c for n, c in data.classes.items() if n != _NO_CLASS and not c.get("not_heroic")}
    skills = [_compact({"n": s, "ab": ab, "trained": 1 if s in TRAINED_ONLY_SKILLS else 0,
                        "cls": sorted(n for n, c in heroic.items() if s in (c.get("class_skills") or ()))})
              for s, ab in sorted(SKILL_ABILITY.items())]
    return {
        "abilities": list(legal.ABILITIES), "point_cost": {str(k): v for k, v in legal.POINT_COST.items()},
        "raise_levels": list(legal.ABILITY_RAISE_LEVELS), "feat_levels": list(legal.STD_FEAT_LEVELS), "level_max": LEVEL_CAP,
        "heroic_levels": legal.HEROIC_LEVELS, "classes_max": legal.MAX_CLASSES, "alignments": list(legal.PLAYABLE_ALIGNMENTS),
        "tomes": {"ability": TOME_MAX, "by_level": [list(x) for x in TOME_CAPS], "racial_ap": legal.MAX_RACIAL_TOME_AP,
                  "universal_ap": legal.MAX_UNIVERSAL_AP,
                  "destiny_points": data.feats["Tome of Destiny"]["max_times"]},        # [E] Feats.xml MaxTimesAcquire
        "past_life_max": buildmodel.PAST_LIFE_MAX, "heroic_ap": legal.HEROIC_AP, "destiny_points": legal.DESTINY_DP_BASE,
        "reaper_points": legal.REAPER_POINTS_MAX,
        "trees": {"class_universal": legal.MAX_CLASS_UNIVERSAL_TREES, "racial": legal.MAX_RACIAL_TREES,
                  "destiny": legal.MAX_DESTINY_TREES, "reaper": legal.MAX_REAPER_TREES},
        "points": {n: list(r.get("build_points") or ()) for n, r in data.races.items()},
        "slots": _slot_kinds(data), "slot_alias": dict(legal.model._SLOT_ALIAS), "skills": skills}


# --------------------------------------------------------------------------- files

def _rows_files(stem: str, rows: list, key) -> dict:
    """``ref-<stem>.json``, cut in parts when too large for one load."""
    whole = _dump({"rows": rows})
    if gzip_size(whole) <= LIMIT_GZIP:
        return {f"ref-{stem}.json": whole}
    files, listed = {}, []
    for index, chunk in enumerate(_split(rows)):
        fname = f"ref-{stem}-{index + 1}.json"
        files[fname] = _dump({"rows": chunk})
        listed.append({"file": fname, "rows": len(chunk), "from": key(chunk[0]), "to": key(chunk[-1])})
    files[f"ref-{stem}.json"] = _dump({"files": listed})
    return files


def build_reference(data=None) -> dict:
    """``{file name: bytes}`` of every ref-*.json."""
    data = gear._load_data(data)
    names, priced, grants, owners = _names(data), _priced_names(), _grants(data), _display_owners(data)
    feats = [feat_row(n, data.feats[n], grants.get(n, []), names, priced[2], owners, _feat_slots(data, data.feats[n])) for n in sorted(data.feats)]
    index, trees = tree_files(data, names, priced, owners)
    classes = [class_row(n, data.classes[n], data) for n in sorted(data.classes) if n != _NO_CLASS]
    races = [race_row(n, data.races[n], names, data, owners) for n in sorted(data.races)]
    spells = [spell_row(n, data) for n in sorted(set(data.spells) | set(tables()[0]))]
    cols, evidence, monster = monster_rows()
    files = dict(trees)
    files.update(_rows_files("feats", feats, lambda r: r["n"]))
    files.update(_rows_files("spells", spells, lambda r: r["n"]))
    monster_head = {"cols": cols, "labels": {k: label for k, label, _ in _MONSTER_FIELDS}, "ev": evidence,
                    "note": "A model anchored on a few figures reported by players, not a table from the game. The low and high values show how far "
                            "each figure moves when one assumption changes."}
    whole = _dump(dict(monster_head, rows=monster))
    if gzip_size(whole) <= LIMIT_GZIP:
        files["ref-monsters.json"] = whole
    else:
        listed = []
        for index_, chunk in enumerate(_split(monster)):
            fname = f"ref-monsters-{index_ + 1}.json"
            files[fname] = _dump({"rows": chunk})
            listed.append({"file": fname, "rows": len(chunk), "from": chunk[0][:2], "to": chunk[-1][:2]})
        files["ref-monsters.json"] = _dump(dict(monster_head, files=listed))
    files["ref-trees-index.json"] = _dump({"rows": index})
    files["ref-classes.json"] = _dump({"rows": classes})
    files["ref-races.json"] = _dump({"rows": races})
    files["ref-rules.json"] = _dump(rules_doc(data))
    files["ref-reaper.json"] = _dump(reaper_doc())
    files["ref-targets.json"] = _dump(targets_doc())
    updates = updates_doc()
    files["ref-updates.json"] = _dump(updates)
    listed = {}
    for stem in ("feats", "spells", "monsters"):
        listed[stem] = sorted(f for f in files if f == f"ref-{stem}.json" or f.startswith(f"ref-{stem}-"))
    files["ref-index.json"] = _dump({
        "game_update": updates["current"]["game_update"], "data_refreshed_on": updates["current"]["data_refreshed_on"],
        "counts": {"feats": len(feats), "trees": len(index), "enhancements": sum(r["rows"] for r in index), "classes": len(classes),
                   "races": len(races), "spells": len(spells), "monsters": len(monster)}, "files": listed})
    return files


def differences(files: dict, out: Path) -> list:
    """Names of ref-*.json that are missing, stale or extra in ``out``."""
    present = {p.name for p in out.glob("ref-*.json")}
    bad = {n for n, blob in files.items() if n not in present or (out / n).read_bytes() != blob}
    return sorted(bad | (present - set(files)))


def write(files: dict, out: Path) -> None:
    """Write the reference and remove the ref-*.json of ``out`` that are no longer part of it."""
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("ref-*.json"):
        if old.name not in files:
            old.unlink()
    for name, blob in files.items():
        (out / name).write_bytes(blob)


def main(argv=None) -> int:
    """Command line: write or check web/data/ref-*.json."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 when the files differ")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    args = ap.parse_args(argv)
    files = build_reference()
    if args.check:
        bad = differences(files, args.out)
        if bad:
            print(f"error {len(bad)} file(s) differ in {args.out}: {', '.join(bad[:8])}\nFix: run tools/reference_data.py and commit the result.",
                  file=sys.stderr)
            return 1
        print(f"ok {len(files)} files up to date")
        return 0
    write(files, args.out)
    sizes = {n: (len(b), gzip_size(b)) for n, b in files.items()}
    for name in sorted(n for n in files if not n.startswith("ref-tree-")):
        print(f"{name:32s} {sizes[name][0]:>9d} B  gzip {sizes[name][1]:>7d} B")
    trees = [v for n, v in sizes.items() if n.startswith("ref-tree-")]
    print(f"ref-tree-*.json: {len(trees)} files, {sum(t[0] for t in trees)} B, gzip {sum(t[1] for t in trees)} B, largest gzip {max(t[1] for t in trees)} B")
    print(f"total {sum(s[0] for s in sizes.values())} B, gzip {sum(s[1] for s in sizes.values())} B, {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
