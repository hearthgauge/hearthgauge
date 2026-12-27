"""Player-facing English of the workbench: stat labels, drivers, requirements, sources, assumption sentences.

Nothing here computes a figure. Engine names (feats, items, stances) are game names and pass through; engine notes never do."""
from __future__ import annotations

import html

import re


class Said(str):
    """A sentence of an answer with its ``code``, so that a page never has to match on the words."""
    code = ""


def say(code: str, sentence: str) -> str:
    """``sentence`` carrying ``code``."""
    out = Said(sentence)
    out.code = code
    return out


def codes(sentences) -> list:
    """The code of each sentence, in order; "" for one that carries none."""
    return [getattr(s, "code", "") for s in sentences]

#: stat key -> (label, group, unit, evidence key of ``sheet['levels']``)
ABILITY_NAMES = {"str": "Strength", "dex": "Dexterity", "con": "Constitution", "int": "Intelligence", "wis": "Wisdom", "cha": "Charisma"}

#: Effect type of the game data -> words. ``%s`` is replaced by the item list of the effect.
EFFECT_WORDS = {
    "AbilityBonus": "%s", "SkillBonus": "%s", "SkillBonusAbility": "%s skills", "SpellPower": "%s Spell Power",
    "UniversalSpellPower": "Universal Spell Power", "SpellLore": "%s Spell Critical Chance", "UniversalSpellLore": "Spell Critical Chance",
    "SpellCriticalDamage": "%s Spell Critical Damage", "UniversalSpellCriticalDamage": "Spell Critical Damage", "SpellDC": "%s spell DC",
    "SpellPoints": "Spell Points", "SaveBonus": "%s saves", "Hitpoints": "Hit Points", "PRR": "PRR", "MRR": "MRR", "MRRCap": "MRR cap",
    "ACBonus": "Armor Class", "DodgeBonus": "Dodge", "DodgeBonusTactical": "Dodge", "DodgeCapBonus": "Dodge cap", "FalseLife": "False Life",
    "HealingAmplification": "Healing Amplification", "NegativeHealingAmplification": "Negative Healing Amplification",
    "RepairAmplification": "Repair Amplification", "Fortification": "Fortification", "FortificationBypass": "Fortification Bypass",
    "MeleePower": "Melee Power", "RangedPower": "Ranged Power", "Doublestrike": "Doublestrike", "Doubleshot": "Doubleshot",
    "Strikethrough": "Strikethrough", "Seeker": "Seeker", "SneakAttackDice": "Sneak Attack dice", "SneakAttackDamage": "Sneak Attack damage",
    "SneakAttackRange": "Sneak Attack range", "ImbueDice": "Imbue dice", "MeleeAlacrity": "melee attack speed",
    "RangedAlacrity": "ranged attack speed", "Alacrity": "attack speed", "HelplessDamage": "damage against helpless targets",
    "AttackBonus": "Attack", "DamageBonus": "weapon damage", "Weapon_Enchantment": "weapon enchantment",
    "Weapon_Attack": "Attack with %s", "Weapon_Damage": "damage with %s", "Weapon_BaseDamage": "%s base damage dice",
    "Weapon_CriticalMultiplier": "critical multiplier", "Weapon_CriticalRange": "critical threat range",
    "Weapon_CriticalMultiplier19To20": "critical multiplier on 19-20", "WeaponProficiency": "%s proficiency",
    "EnergyResistance": "%s resistance", "EnergyAbsorbance": "%s absorption", "Concealment": "Concealment",
    "Incorporeality": "Incorporeality", "SpellPenetrationBonus": "Spell Penetration", "CasterLevel": "%s caster level",
    "MaxCasterLevel": "%s maximum caster level", "DRBypass": "bypasses damage reduction", "DR": "Damage Reduction",
    "MovementSpeed": "movement speed", "SneakAttackAttack": "Attack on sneak attacks", "Immunity": "immunity to %s",
    "GrantFeat": "grants %s", "Weapon_OtherDamageBonus": "extra damage on hit", "Weapon_OtherDamageBonusCritical": "extra damage on a critical hit",
    "Weapon_AttackAndDamage": "Attack and damage with %s", "Weapon_AttackAndDamageCritical": "critical Attack and damage", "TacticalDC": "%s tactical DC", "Guard": "%s guard",
    "WeaponOtherDamageBonus": "extra damage on hit", "WeaponOtherDamageBonusCritical": "extra damage on a critical hit",
    "WeaponOtherDamageBonusClass": "extra damage on hit with %s weapons", "ItemClickie": "clicky: %s", "NegativeLevel": "negative levels",
    "SpellLikeAbility": "spell-like ability: %s", "ThreatBonusMelee": "melee threat", "ThreatBonusRanged": "ranged threat",
    "ThreatBonusSpell": "spell threat", "NaturalArmor": "natural armor", "GhostTouch": "Ghost Touch", "Displacement": "Displacement",
    "ACPercent": "Armor Class", "HitpointsPercent": "maximum Hit Points", "ImplementInYourHands": "implement bonus",
    "ArcaneSpellFailure": "arcane spell failure", "ArcaneSpellFailureShields": "arcane spell failure with shields",
    "NotModeled": "an effect the model has no figure for", "WeaponAlacrityClass": "%s attack speed", "Weapon_Alacrity": "attack speed with %s",
    "AddGroupWeapon": "adds %s to a weapon group", "ExtraTurns": "extra turn attempts", "SpellResistance": "Spell Resistance",
    "SongCount": "bard songs", "UnconsciousRange": "unconscious range", "ArmorCheckPenalty": "armor check penalty",
    "ArmorCheckPenaltyShield": "shield check penalty", "TurnDiceBonus": "turning dice", "TurnLevelBonus": "turning level",
    "TurnMaxDice": "maximum turning dice", "TurnBonus": "turning", "TrueSeeing": "True Seeing",
    "RuneArmChargeRate": "rune arm charge rate", "MissileDeflection": "Missile Deflection", "EldritchBlastD6": "Eldritch Blast d6 dice",
    "EldritchBlastD8": "Eldritch Blast d8 dice", "MaxDexBonus": "maximum Dexterity bonus of the armor",
    "MaxDexBonusTowerShield": "maximum Dexterity bonus of the tower shield", "HirelingAbilityBonus": "hireling abilities",
    "HirelingMeleePower": "hireling Melee Power", "HirelingPRR": "hireling PRR", "HirelingMRR": "hireling MRR",
    "SpellPointCostPercent": "spell point cost", "ExtraRage": "extra rages", "KiHit": "Ki on hit", "ExtraActionBoost": "extra action boosts",
    "CasterLevelSpell": "caster level for %s", "CasterLevelSchool": "%s caster level", "Weapon_DamageCritical": "critical damage with %s",
    "Weapon_AttackCritical": "critical confirmation with %s", "DodgeBypass": "Dodge bypass", "CreateSlider": "a %s setting",
    "ShieldEnchantment": "shield enchantment", "EnchantArmor": "armor enchantment", "ExtraRemoveDisease": "extra Remove Disease",
    "SecondaryShieldBash": "secondary shield bashes", "SongAttackBonus": "song Attack bonus", "SongDamageBonus": "song damage bonus",
    "SongUniversalSpellPower": "song Universal Spell Power", "SongPRR": "song PRR", "SpellCostReduction": "spell cost reduction",
    "WeaponDamageBonusClass": "%s weapon damage", "WeaponAttackBonusClass": "%s weapon Attack",
    "WeaponDamageBonusCriticalClass": "%s weapon critical damage", "Weapon_Keen": "Keen (wider critical threat range)",
    "OffHandAttackBonus": "off-hand Attack", "ExtraWildEmpathy": "extra Wild Empathy", "Unknown": "an effect the model has no figure for",
    "MetamagicCostExtend": "Extend cost", "MetamagicCostMaximize": "Maximize cost", "MetamagicCostEmpower": "Empower cost",
    "MetamagicCostEnlarge": "Enlarge cost", "MetamagicCostEmpowerHealing": "Empower Healing cost", "MetamagicCostQuicken": "Quicken cost",
    "MetamagicCostEmbolden": "Embolden cost", "MetamagicCostIntensify": "Intensify cost", "MetamagicCostHeighten": "Heighten cost",
    "BreakOath": "breaks an oath", "Uncenter": "stops being centered",
}
#: Effect type -> words when the item list is "All".
ALL_WORDS = {"AbilityBonus": "all abilities", "SkillBonus": "all skills", "SkillBonusAbility": "all skills", "SaveBonus": "all saves",
             "SpellDC": "all spell DCs", "SpellPower": "all Spell Power", "SpellLore": "all Spell Critical Chance",
             "SpellCriticalDamage": "all Spell Critical Damage", "TacticalDC": "all tactical DCs", "CasterLevel": "all caster levels",
             "MaxCasterLevel": "all maximum caster levels", "EnergyResistance": "all energy resistances",
             "EnergyAbsorbance": "all energy absorption", "Weapon_Attack": "Attack", "Weapon_Damage": "weapon damage"}
#: Effect types whose amount is a percentage even when the data does not flag it.
PERCENT_TYPES = frozenset({"HitpointsPercent", "ACPercent", "ThreatBonusMelee", "ThreatBonusRanged", "ThreatBonusSpell",
                           "SpellPointCostPercent", "ArcaneSpellFailure", "ArcaneSpellFailureShields"})

DRIVERS = {
    "rate": "Attack rate of ranged weapons", "ds_model": "How Doublestrike above 100 counts", "fortification_range": "Target Fortification",
    "swf_alacrity": "Single weapon attack speed", "shield_bash_reading": "How often the shield bashes",
    "shield_bash_damage": "Damage of a shield bash", "dual_shooter_shots": "Shots of Dual Shooter",
    "actives_unsourced": "Abilities whose rules are unclear", "procs_unsourced": "On-hit effects whose chance is assumed",
    "ranged_special_doubleshot": "Whether special attacks get Doubleshot", "imbue_choice": "Which imbue is used",
    "imbue_on_crit": "Imbue extra damage on a critical hit", "immunity_bypass_duration": "How long a Piercing effect lasts",
    "confirm_nat20_auto": "Critical confirmation on a natural 20", "attack_bonus_residual": "Attack bonus not fully counted",
    "attack_rate": "Attack rate", "alacrity": "Attack speed source whose uptime is unknown",
    "fort_on": "Whether spell crits pay Fortification", "crit_form_a": "How spell critical damage stacks",
    "crit_form_wiki": "How spell critical damage stacks (wiki reading)", "crit_form_mit": "How spell critical damage stacks (second reading)",
    "cast_s_lo": "Longer spell cast time", "cast_s_hi": "Shorter spell cast time", "cast_uptime_lo": "Less time spent casting",
    "sla_cast_0_5": "Spell-like ability cast time", "window_burst": "Short fight", "window_sustained": "Long fight",
    "master_x_per_target": "Master of effects per target", "ki": "Ki supply", "sp_regen": "Spell point regeneration",
    "eb_rate": "Eldritch Blast rate", "imbue_dice": "Imbue dice on spells",
    "item_effects_off": "Item damage over time counted as nothing",
}


def driver_label(name: str) -> str:
    """Plain words for one driver of the damage range; an unknown driver is never shown under its internal name."""
    if name in DRIVERS:
        return DRIVERS[name]
    if name.startswith("alacrity_"):
        return "Attack speed source whose uptime is unknown"
    return "Another rule of the model that is not settled"


#: stance names of DDO Builder that are not words a player reads, and what the page shows instead (the switch keeps the Builder name)
STANCE_LABELS = {"Soul of the Dragon: [Selected Dragon Type]": "Draconic Arms", "DrowVenomedBlades Blades": "Venomed Blades (Drow)",
                 "Battle Engineer: Imbue": "Thundershock"}


def humanise(name: str) -> str:
    """'ConstructBane6' or 'DodgeBonus' -> 'Construct Bane 6'; a name that already has spaces is kept."""
    s = str(name or "").strip()
    if not s:
        return ""
    s = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[A-Z])(?=[A-Z][a-z])", " ", s.replace("_", " "))
    return re.sub(r"\s+", " ", s).strip()


def shown(value, size: int = 60) -> str:
    """A value of the request as an error message quotes it: never longer than ``size``."""
    text = repr(value)
    return text if len(text) <= size else text[: size - 3] + "..."


def number(x, digits: int = 3) -> str:
    """A figure as people write it: 7, 7.5, 1,250 (up to ``digits`` decimals)."""
    v = float(x)
    if abs(v - round(v)) < 1e-9:
        return f"{round(v):,}"
    return f"{v:,.{digits}f}".rstrip("0").rstrip(".")


def joined(names) -> str:
    """'a', 'a and b', 'a, b and c'."""
    names = [str(n) for n in names if str(n)]
    return names[0] if len(names) == 1 else (", ".join(names[:-1]) + " and " + names[-1] if names else "")


def effect_text(types, bonus: str, amount: float, items, percent: bool = False, value=None) -> str:
    """One readable effect line, e.g. '+7 Insightful Wisdom' or '+5 Luck PRR and MRR'."""
    words = []
    plain = [i for i in items or () if i and i not in ("All", "Unknown", "None", "ReplacedDynamically")]
    percent = percent or any(t in PERCENT_TYPES for t in types)
    for t in types:
        w = EFFECT_WORDS.get(t) or humanise(t)
        if "All" in (items or ()) and t in ALL_WORDS:
            w = ALL_WORDS[t]
        elif "%s" in w:
            what = joined(plain)
            w = (w % what).strip() if what else " ".join(w.replace("%s", "").split()).rstrip(":")
            for tail in (" with", " to", " for", " a setting", " adds"):
                w = w[: -len(tail)] if w.endswith(tail) and not what else w
            w = w or humanise(t).lower()
        if w and w not in words:
            words.append(w)
    stat = joined(words)
    kind = "" if bonus in ("", "Stacking", "Untyped", "Not Set", "Base") or bonus.strip().lower() == stat.lower() else f"{bonus.strip()} "
    if kind and stat.lower().startswith(kind.lower()):
        kind += "bonus to "          # "Armor bonus to Armor Class", not "Armor Armor Class"
    if value and not amount:
        return f"{stat[:1].upper()}{stat[1:]}: {value}"
    if not amount:
        return f"{stat[:1].upper()}{stat[1:]}"
    return f"{'+' if amount > 0 else ''}{number(amount)}{'%' if percent else ''} {kind}{stat}".strip()


def source_name(source: str) -> tuple:
    """(kind, name) of an engine source label: kind of the contract, name without the internal prefix."""
    s = str(source).strip()
    head, _, rest = s.partition(":")
    rest = rest.strip()
    if head.startswith("Filigree") or head.startswith("Artifact Filigree"):
        return "filigree", rest
    if head == "Set":
        return "set", rest
    if head == "Item":
        return "item", rest
    if head in ("Enh", "Destiny", "Reaper"):
        name = rest.split(" / ")[-1]
        return "enhancement", re.sub(r" r\d+$", "", name)
    if head in ("Feat", "Granted"):
        return "feat", rest
    if head in ("Buff", "Guild"):
        return "buff", ("Guild: " if head == "Guild" else "") + rest
    return "other", s


def requirement_text(req: dict) -> str:
    """What one unmet requirement asks for."""
    kind, items = req.get("type") or "", req.get("item")
    items = [items] if isinstance(items, str) else [str(i) for i in items or ()]
    what = " ".join(items).strip()
    value = req.get("value")
    if isinstance(value, float) and value.is_integer():          # the game data writes some levels as 12.0
        value = int(value)
    if kind == "Stance":
        return what
    if kind == "AlignmentType":
        return f"{'an' if what[:1] in 'AEIOU' else 'a'} {what} alignment"
    if kind in ("Feat", "FeatTrained", "FeatAnySource"):
        return f"the {what} feat"
    if kind == "Enhancement":
        return "a given enhancement"
    if kind in ("Race",):
        return f"the {what} race"
    if kind in ("Class", "ClassMinLevel", "ClassAtLevel", "BaseClass", "BaseClassMinLevel", "BaseClassAtLevel"):
        return f"{what} levels" + (f" ({value})" if value else "")
    if kind in ("GroupMember", "WeaponClassMainHand", "GroupMember2", "WeaponClassOffHand", "WeaponGroup", "WeaponTypesEquipped",
                "ItemTypeInSlot"):
        return "another kind of weapon or armor"
    if kind == "EnemyType":
        return f"a target of type {what}"
    if kind == "Skill":
        return f"{value or ''} ranks in {what}".strip()
    if kind == "Ability":
        return f"{what} {value or ''}".strip()
    if kind in ("Level", "SpecificLevel"):
        return f"character level {value}"
    return (f"{humanise(kind).lower()} {what}").strip()


#: damage parameter -> (label, group, one sentence). The value, the evidence letter and the range come from the engine.
ASSUMPTIONS = {
    "cycle_bonus": ("Attack combo multiplier", "attacks", "The third and fourth melee attacks of a combo hit harder; this is the average."),
    "hit_chance": ("Share of attacks that hit fully", "attacks", "Misses and glancing hits are not rolled against the target."),
    "p_confirm": ("Critical hits confirmed", "attacks", "Share of threatened critical hits that are confirmed."),
    "ds_model": ("Doublestrike above 100", "attacks", "How Doublestrike beyond 100 is counted."),
    "sneak_frac": ("Time Sneak Attack applies", "attacks", "Share of the fight during which your attacks count as sneak attacks."),
    "sneak_die": ("Average of one Sneak Attack die", "attacks", "A six-sided die averages three and a half."),
    "imbue_crits": ("Imbue damage can crit", "attacks", "Whether imbue dice are multiplied on a critical hit."),
    "bow_81_4_factor": ("Bow attack rate since Update 81.4", "attacks", "The new bow speed is not published; this multiplies the old rate at full Base Attack Bonus, from a player's guide."),
    "thrower_81_4_factor": ("Thrown attack rate since Update 81.4", "attacks", "The speed change is only partly published; this multiplies the old rate."),
    "repeater_apm": ("Repeating crossbow bolts per minute", "attacks", "Base attack rate before attack speed bonuses."),
    "dual_shooter_shots": ("Shots per attack with Dual Shooter", "attacks", "Average number of bolts each attack fires."),
    "ranged_special_doubleshot": ("Doubleshot on special attacks", "abilities", "Whether Doubleshot multiplies special attacks. Update 49 says so for attacks in general; no source names Hunt's End."),
    "ranged_multi_x": ("Extra targets hit by one shot", "area", "Share of an extra target each ranged hit also reaches."),
    "cast_s": ("Seconds to cast a spell", "spells", "Base cast time; Quicken halves it."),
    "cast_uptime": ("Share of time spent casting", "spells", "Moving, dodging and latency reduce it."),
    "spell_crit_form": ("How spell criticals add up", "spells", "The way spell critical damage raises a critical cast."),
    "crit_applies_to_fort": ("Fortification stops spell criticals", "spells", "Whether the target's Fortification can cancel a spell critical."),
    "save_chance_default": ("Target saves against your spell", "spells", "Used when the target's saving throws are not known."),
    "sp_regen_sustained_per_s": ("Spell points regained per second", "spells", "Potions and effects during a long fight."),
    "debuff_mult": ("Extra damage from debuffs", "spells", "Multiplier for debuffs on the target that the spell list does not apply."),
}
PARAM_VALUES = {"v2": "a critical deals 2 + critical damage times", "u814_soft_200": "full up to 200, half beyond",
                "mainhand_cap_100": "nothing beyond 100", "none": "no", "all": "yes", "a": "1 + critical damage", "mit": "3 times or more"}


def param_value(v) -> str:
    """A parameter value as text."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float)):
        return number(v)
    return PARAM_VALUES.get(str(v), humanise(str(v)).lower())


#: Why a stat does not add up from its rows: stat key -> name of the step.
STEP_LABELS = {
    "sp": "Spell points from the class tables", "save": "Class save, ability modifier and other rules",
    "hp": "Other hit point rules", "ac": "Other Armor Class rules", "ability": "Other ability rules",
}


#: said when the main hand is taken off a build that fights with two weapons
OFF_HAND_COUNTED_AS_MAIN = ("With the main hand empty, the weapon of the off hand is counted as the main weapon: this is not the "
                            "figure of an empty main hand.")


def game_text(text) -> str:
    """Text of the game data without the markup and the double-encoded bytes some records carry (names are never touched)."""
    text = re.sub("\u00e2\u0080(.)", lambda m: "-" if m.group(1) == "\u00a2" else "", str(text or ""))
    return html.unescape(html.unescape(re.sub(r"<[^>]*>", " ", text)))          # some records are escaped twice


def drop_place(text) -> str:
    """A drop location as one clean line; empty when the data names none. A leading comma means the quest is not named."""
    out = " ".join(game_text(text).split()).lstrip(" ,;:.-")
    return "" if out == "None" else out


# --------------------------------------------------------------------------- the character editor

def sentence(text: str) -> str:
    """``text`` as a sentence: first letter capital, one full stop at the end."""
    out = " ".join(str(text).split()).rstrip(" .")
    return out[:1].upper() + out[1:] + "." if out else ""


def slot_label(kind: str) -> str:
    """The name of a feat slot kind of the game data as a player reads it."""
    if kind == "Standard":
        return "Any feat"
    return kind.replace(" Bonus Feat", " bonus feat").replace(" Feat", " feat")


def _need(req: dict, element=None) -> str:
    """What one requirement of the game data asks for. ``element(id)`` names an enhancement."""
    kind, value = req.get("type") or "", req.get("value")
    items = req.get("item")
    items = [items] if isinstance(items, str) else [str(i) for i in items or ()]
    what = items[0] if items else ""
    count = int(value) if isinstance(value, (int, float)) else 0
    if kind in ("Class", "ClassMinLevel", "BaseClass", "BaseClassMinLevel", "ClassAtLevel", "BaseClassAtLevel"):
        return f"{count or 1} {what} level{'s' if (count or 1) > 1 else ''}"
    if kind == "Ability":
        return f"{what} {count}"
    if kind == "BAB":
        return f"Base Attack Bonus {count}"
    if kind == "Enhancement":
        name = element(what) if element else ""
        ranks = f" (rank {count})" if count > 1 else ""
        pick = f" with {items[1]}" if len(items) > 1 else ""
        return f"{name}{pick}{ranks}" if name else "another enhancement first"
    if kind == "StartingWorld":
        return f"a race that starts in {what}"
    if kind == "Alignment":
        return f"the {what} alignment"
    return requirement_text(req)


def needs(unmet: list, element=None) -> str:
    """The unmet parts of a requirement block (``[("all", req) | ("one_of" | "none_of", [req...])]``) as one clause."""
    asks, refused = [], []
    for kind, req in unmet:
        if kind == "all":
            asks.append(_need(req, element))
        elif kind == "one_of":
            names = list(dict.fromkeys(_need(r, element) for r in req))
            asks.append(("one of " if len(names) > 1 else "") + ", ".join(names[:6]) + (" or another" if len(names) > 6 else ""))
        else:
            refused += [_need(r, element) for r in req]
    out = []
    if asks:
        out.append("needs " + joined(dict.fromkeys(asks)))
    if refused:
        out.append("cannot be taken with " + joined(dict.fromkeys(refused)))
    return " and ".join(out)


#: checker code -> what the player is told when the checker's own words are not for a player; ``{...}`` come from the finding
PROBLEMS = {
    "class.levels_total": "{have} class levels are set and your level asks for {expected}: give each heroic level one class.",
    "class.max3": "A character holds at most 3 classes, and this one has {classes}.",
    "class.unknown": "{subject} is not a class of the game data.",
    "race.unknown": "{subject} is not a race of the game data.",
    "alignment.none": "No alignment fits all your classes: change one of them.",
    "alignment.invalid": "Your classes do not allow {subject}: choose {allowed}.",
    "stats.range": "Creation scores go from 8 to 18.",
    "stats.point_buy": "Your creation scores cost {cost} build points and you have {pool}.",
    "stats.pool": "This race does not offer {pool} build points.",
    "stats.levelups": "An ability raise is set at a level that gives none: raises come every fourth level up to your level.",
    "stats.tome": "An ability tome goes from +0 to +8.",
    "feat.unknown": "{subject} is not a feat of the game data.",
    "feat.acquire": "{subject} cannot be picked in a feat slot.",
    "feat.slot_missing": "{subject}: no free feat slot takes it at that level.",
    "feat.group": "{subject} does not fit the kind of slot it is in.",
    "feat.dupes": "{subject} is taken more times than the game allows.",
    "feat.above_level": "{subject} is set at level {level}, above your level.",
    "tree.unknown": "The tree {subject} is not in the game data.",
    "tree.count_class_universal": "Points can go in at most 6 class and universal trees.",
    "tree.count_racial": "Points can go in one racial tree only.",
    "tree.count_destiny": "Points can go in at most 3 destiny trees.",
    "reaper.trees": "Points can go in at most 3 Reaper trees.",
    "tree.tier5": "Tier 5 can come from one tree only, and you have it in {trees}.",
    "item.unknown": "{subject} is no longer in that tree.",
    "item.rank": "{subject} has more ranks than the game allows.",
    "item.selection": "{subject}: choose one of its options.",
    "item.choice_link": "{name}: its choice does not go with the choice of an earlier rank.",
    "item.exclusive": "Only one of these can be taken: {names}.",
    "ap.budget": "You have spent more action points than you have: {used} of {avail}.",
    "dp.budget": "You have spent {spent} destiny points and you have {avail}.",
    "reaper.budget": "You have spent {spent} Reaper points and you have {avail}.",
    "level.cap": "The game stops at level {max} and this character is set to level {have}.",
    "skill.cap": "{subject} has {ranks} ranks at level {level}, and the most there is {max}.",
    "skill.grid": "Level {level} spends {spent} skill points and gives {available}.",
    "skill.points": "A feat of yours needs more skill ranks than your skill points allow.",
}


def problem(code: str, values: dict, fallback: str = "") -> Said:
    """The sentence of one broken rule: the text of :data:`PROBLEMS` filled with ``values``, else the checker's own words."""
    try:
        return say(code, PROBLEMS[code].format(**values))
    except (KeyError, IndexError):
        return say(code, sentence(fallback))
