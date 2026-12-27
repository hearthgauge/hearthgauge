"""On-hit damage sources ("procs") of a build, and their sustained DPS.

Public API
    procs_for(build, sheet, data=None, *, gear_result=None) -> list[dict]
    proc_dps(procs, attacks_per_s, crits_per_s, vals, target, **kw) -> dict
    rates_from_sheet(build, sheet, scenario) -> dict       (attacks/s, crits/s, vorpals/s for proc_dps)
    inventory(data=None) -> dict                           (counts over the whole data cache)
    python -m ddoengine.procs <build id|file> [--scenario P_boss] [--json]

Where a proc comes from (see src#maint-notes-procs for counts)
    1. Structured: Effects of type WeaponOtherDamageBonus / WeaponOtherDamageBonusCritical (+ Class variants) with a
       <Dice> block, on item buffs, item effects, augments, set tiers, filigrees, tree items, feats, buffs.
       These are "damage dice added to every hit" (and to every crit); the dice are exact (evidence E).
    2. Described: ItemBuffs DisplayText, augment / set / filigree / tree / feat descriptions that say "on hit",
       "on vorpal", "N% chance", "small chance"... A tested regex reads trigger, dice, damage type, chance,
       damage-over-time ticks and stated scaling. Numbers read from the text are evidence M; a chance that the text
       does not give is a flagged default (evidence D, ``DEFAULT_CHANCE``); a damage amount that the text does not
       give ("massive fire damage") makes the proc ``quantified=False`` and it contributes 0 DPS (never invented),
       unless ``itemdamage`` holds a figure from players, the wiki or the update notes for that name.

Everything is a model of sustained single-target auto-attack; AoE procs are counted once (single target).
Evidence levels: E exact (XML/Builder), M modelled (rule from a cited source), C calibrated, D default.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

from . import itemdamage

ROOT = Path(__file__).resolve().parent.parent

# --------------------------------------------------------------------------- parameters
#: Chance per qualifying hit when the description gives no number. [D] anchored on the only quantified rows of the
#: data: "Forged Lightning: On Hit: 2% Chance" (ItemBuffs.xml), "Ruby Eye of the Inferno: 2% Chance On-Hit"
#: (Augments), "Legendary Steam [15%]" / "Legendary Lightning [5~10%]" (Augments/Legendary sentient descriptions).
DEFAULT_CHANCE = {"small": 0.02, "plain": 0.05, "high": 0.10}
#: Natural-20 share of attack rolls: a "vorpal" hit is a natural 20 confirmed as a critical hit. [M] text of
#: Felling the Oak / Manslayer / Deadly Spider Venom ("On an attack roll of 20 which is confirmed as a critical hit");
#: Perfect Single Weapon Fighting widens it to 19-20 (not modelled, noted).
VORPAL_ROLL = 0.05
#: Physical damage types: mitigated by PRR. Everything else with a type is mitigated by MRR; untyped by neither.
#: [D] damage.py applies MRR to imbues (`imbue_resist`), PRR to weapon damage; the real rule for procs is unmeasured
#: (formules-degats §11 #14).
PHYSICAL_TYPES = {"Slash", "Pierce", "Bludgeon", "Bane", "Bleeding", "Bleed", "Ooze"}   # Bleed / Ooze: XML dice spellings, 2026-12-16
#: Evidence order, worst last.
_ORDER = "ECMD"

PARAMS = {
    "ds_repeats_default": (True, "M", "damage.py multiplies imbues by Doublestrike (formules-degats §3.8: 'pour le doublestrike, "
                                      "tout est multiplie', wiki Doubleshot); a doublestrike hit is a full hit, so on-hit effects roll again"),
    "scaling_default": ("none", "D", "No scaling unless the XML flags it (ScalesWithMeleePower/RangedPower) or the text says 'scales with'. "
                                     "The lead's hypothesis (element Spell Power for energy dice, Melee Power for physical) could not be "
                                     "verified: ddowiki.com returns 403 here; the wiki Weapon_enchantment page lists elemental dice as flat. "
                                     "Use params['scaling'] = 'hypothesis' to see that variant."),
    "dr_applies": (False, "D", "DR applies to weapon damage only (damage.py dr_applies_to default; formules-degats §11 #14)"),
    "assume_conditions": (False, "D", "conditional procs (EnemyType, 'vs Undead', 'vs Bosses') are inactive unless the target says so "
                                       "(Builder fidelity: EnemyType is false; effects.Context.enemy_types empty)"),
    "dot_ticks_all_land": (True, "D", "damage-over-time procs deal every tick once; no refresh or stacking is modelled"),
    "crit_dice": ("not_multiplied", "M", "wiki Critical_hit: added dice are not multiplied by the crit multiplier; the XML crit "
                                          "list carries the extra dice dealt on a crit (src#maint-formules-degats l.105)"),
}


def default_params() -> dict:
    """Plain {name: default} copy of PARAMS."""
    return {k: copy.deepcopy(v[0]) for k, v in PARAMS.items()}


# --------------------------------------------------------------------------- text parsing
_TYPE_WORDS = [
    (r"\bfire\b|\bflame|\bflaming\b|\bburn", "Fire"), (r"\bcold\b|\bfrost|\bice\b", "Cold"), (r"\bacid", "Acid"),
    (r"\belectric|\blightning|\belectrical", "Electric"), (r"\bsonic\b", "Sonic"), (r"\blight\b|\bholy\b|\bradiant", "Light"),
    (r"\bnegative\b", "Negative"), (r"\bpositive\b", "Positive"), (r"\bpoison", "Poison"), (r"\bforce\b", "Force"),
    (r"\bevil\b", "Evil"), (r"\bgood\b", "Good"), (r"\blawful\b|\blaw\b", "Lawful"), (r"\bchaotic\b|\bchaos\b", "Chaos"),
    (r"\buntyped\b", "Untyped"), (r"\bslash", "Slash"), (r"\bpierc", "Pierce"), (r"\bbludgeon", "Bludgeon"),
    (r"\bbane\b", "Bane"), (r"\bbleed", "Bleeding"),
]
_DICE = re.compile(r"(\d+)\s*d\s*(\d+)(?:\s*([+-])\s*(\d+))?", re.I)
_RANGE = re.compile(r"(?<![\d.d])(\d+)\s*(?:to|-|~)\s*(\d+)(?!\s*(?:%|seconds?|s\b|hit points|stacks?|levels?|times|hp))", re.I)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:~\s*(\d+(?:\.\d+)?))?\s*%\s*chance|chance[^.]{0,30}?\[?(\d+(?:\.\d+)?)\s*(?:~\s*(\d+(?:\.\d+)?))?\s*%", re.I)
_PCT2 = re.compile(r"\[(\d+(?:\.\d+)?)\s*(?:~\s*(\d+(?:\.\d+)?))?\s*%\]|(\d+(?:\.\d+)?)\s*%\s*chance|chance[^.]{0,12}?(\d+(?:\.\d+)?)\s*%", re.I)
_DOT = re.compile(r"every\s+(\d+(?:\.\d+)?)\s*(?:two\s*)?seconds?\s+for\s+(\d+(?:\.\d+)?)\s*seconds?|every two seconds for (six|ten|twelve|\d+)\s*seconds?", re.I)
_ICD = re.compile(r"(?:once every\s+|cooldown[: ]+(?:of )?|internal cooldown[: ]+)(\d+(?:\.\d+)?)\s*(?:seconds?|s\b)|(\d+(?:\.\d+)?)[- ]seconds?\s+cooldown|half-second cooldown", re.I)
_SCALE = re.compile(r"scal\w*\s+with\s+(?:(\d+)\s*%\s*(?:of\s+)?(?:your\s+)?)?(?:the\s+)?(?:higher of\s+)?((?:[A-Za-z]+\s+)?)(Melee|Ranged|Spell)\s+Power", re.I)
_SCALE_PRONOUNS = frozenset({"your", "the", "its", "their", "this", "that", "his", "her", "a", "an", "all", "any", "higher", "of"})


def _scale_element(word: str) -> str | None:
    """Element word captured by ``_SCALE`` ("Poison" of "scales with Poison Spell Power"), None when it is a pronoun or article ("your")."""
    w = (word or "").strip()
    return None if not w or w.lower() in _SCALE_PRONOUNS else w.title()


_NO_SCALE = re.compile(r"(?:doesn'?t|does not|not)\s+scale", re.I)
_INTERNAL_ICD = re.compile(r"internal cooldown[: ]+(?:of )?(\d+(?:\.\d+)?)\s*(?:seconds?|s\b)", re.I)
_DICE_GAP = re.compile(r"^\s*[A-Za-z]+(?:\s+damage)?\s*,?\s*and\s*$", re.I)   # "Sonic and ", "Fire Damage and ": same trigger and condition
_PER_LEVEL = re.compile(r"per\s+(character|minimum)\s+level", re.I)
_LEVEL_CAP = re.compile(r"\(\s*max(?:imum)?\s*(?:level\s*)?(\d+)\s*\)", re.I)
_HEAL = re.compile(r"\bheal(?:s|ed|ing)?\b", re.I)
_DEFENSIVE = re.compile(r"on being|being (?:hit|missed|attacked|damaged)|when (?:you|the wearer|an enemy|enemies) (?:are |is |strikes? )?(?:hit|attacked|struck|you)|"
                        r"when hit|are hit|is hit|successfully attacked|hit or missed|when you take damage|you take damage|"
                        r"being struck|enemy strikes you|when damaged|wearer of this item|"
                        r"attack(?:s|ed)? the wearer|those that attack|\bwhoever attacks\b", re.I)
#: "Your Spiked Chain Attack now has a 33% chance ...": a rider of one named special attack, priced with that attack, not a per-hit weapon proc [M, 2026-12-16].
_SPECIAL_RIDER = re.compile(r"\b[Yy]our\s+(?:[A-Z][\w'-]*\s+){1,3}(?:Attack|Strike)\s+now\s+(?:has|deals|causes|gains)\b")
_NEG_LEVELS = re.compile(r"\bnegative levels?\b", re.I)
#: A text that only avoids or reduces damage taken (Ghost Touch, Elusive Target, Evasive Dance): no damage dealt, so not an unpriced damage proc.
_AVOIDS = re.compile(r"\b(?:avoid|ignore|dodge|evasion|evade|only take)\b", re.I)
_DEALS_DAMAGE = re.compile(r"\bdeal(?:s|ing)?\b|\binflict|\bcauses?\b", re.I)
_VORPAL = re.compile(r"\bvorpal\b|natural 20|roll of 20|rolling a 20|roll a 20|rolls? a natural", re.I)
_CRIT = re.compile(r"on (?:a |weapon |melee |ranged )?crit|on critical|critical hits?|when you (?:score|land) a critical", re.I)
_HIT = re.compile(r"\bon[- ]hit\b|on (?:a )?(?:melee |ranged |weapon )?hit|on every swing|on any strike|each hit|every hit|"
                  r"successful hit|whenever it does damage|on (?:a )?successful|strikes with this weapon|on hit", re.I)
_CHANCE = re.compile(r"chance|high chang|occasionally|randomly|sometimes", re.I)
_SKIP_SENT = re.compile(r"spell critical|chance to critical|critical (?:hit )?damage (?:is|bonus)|\bheal(?:s|ed|ing)?\b(?!.*damage)|"
                        r"fortification|threshold|spell points|saving throw bonus|bonus to|penalty|immunity|immune|resistance|turn undead", re.I)
#: "...the damage is increased by 1d77 for every 7 bonus Imbue Dice" (Stay): a modifier of the sentence before, not a proc of its own.
_DAMAGE_MODIFIER = re.compile(r"\bthe damage is increased by \d+d\d+ for every\b", re.I)
#: "Rank 3: ... the damage is increased by 1d77 for every 7 bonus Imbue Dice": (rank, dice, die size, imbue dice per step) [M, game data text].
_IMBUE_STEP = re.compile(r"\bRank (\d+):[^.]*?\bthe damage is increased by (\d+)d(\d+) for every (\d+) bonus Imbue Dice", re.I)
_DEBUFF = re.compile(r"vulnerab|negative level|blind|stun|slow|confus|silence|fear|paraly|prone|trip|curse|-\d+ (?:morale|to)|reduc|dazzl|shaken", re.I)
_AOE = re.compile(r"nearby|surrounding|blast radius|all enemies|to all|within the blast|area|burst of", re.I)
_COND = re.compile(r"(?:vs\.?|versus|to|against)\s+(undead|evil|chaotic|lawful|good|constructs?|outsiders?|humanoids?|bosses|boss|"
                   r"creatures who have been paralyzed|aberrations?|dragons?|giants?|elementals?|oozes?|vermin|magical beasts?|"
                   r"creatures vulnerable to bleeding)|"
                   r"if (?:an? )?(undead|outsider|construct) ", re.I)
_QUALIFIER_DMG = re.compile(r"\b(massive|large|very strong|strong|significant|tremendous|devastating|overwhelming|incredible|powerful|"
                            r"incredibly|additional|extra)\b[^.]{0,40}?damage", re.I)
_DEALS = re.compile(r"\bdeal(?:s|ing)?\b|\bdoes\b|\binflict|\bcauses?\b|damage over time|\bextra\b[^.]{0,30}damage|\badditional\b[^.]{0,30}damage|"
                    r"takes? \d+ damage|\d+\s*(?:to|-)\s*\d+ [A-Za-z]+ damage", re.I)
_TAKES = re.compile(r"(?:they|it|target|enemy)\s+takes?\s+(\d+)\s+damage", re.I)
_ACTIVE_SENT = re.compile(r"\bactivate\b|\bcooldown:|epic moment|\bcharges?\b|\bper rest\b", re.I)
_MAXPOWER = re.compile(r"melee or ranged power", re.I)
_ANYHAND = re.compile(r"imbue any weapon you wield|any weapon you wield", re.I)
_CONTINUATION = ("If", "Otherwise", "Then", "Additionally", "In")
_WORDNUM = {"six": 6, "ten": 10, "twelve": 12, "two": 2}


def _worst(*levels: str) -> str:
    """Worst evidence level of several (E < C < M < D in confidence, so D is the worst)."""
    return max(levels, key=lambda lv: _ORDER.index(lv)) if levels else "D"


def _damage_type(sentence: str, default: str | None = None) -> str | None:
    """First damage-type word of a sentence, as the engine's type names (Fire, Slash, ...)."""
    best = None
    for rx, name in _TYPE_WORDS:
        m = re.search(rx, sentence, re.I)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), name)
    return best[1] if best else default


def _sentences(text: str) -> list[str]:
    """Split a description in sentences; the "Name:" prefix stays with its first sentence.

    Worked examples in parentheses ("(A weapon that deals 1d6 ...)") and the trailing "D&D Dice:" rules block are dropped.
    """
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"\(\s*A weapon that[^)]*\)", "", text)
    text = text.split("D&D Dice")[0]
    text = re.sub(r"\bvs\.", "vs", text)                   # "vs. Evil enemies" is not a sentence end
    return [s.strip() for s in re.split(r"(?<=[.!?])\)?\s+(?=[A-Z\[\+])", text) if s.strip()]


def _amount(sentence: str) -> dict | None:
    """Damage amount of a sentence: {'n','s','flat','text'} from dice or an 'X to Y' range; None if absent."""
    m = _DICE.search(sentence)
    if m:
        n, s = int(m.group(1)), int(m.group(2))
        flat = int(m.group(4)) * (1 if m.group(3) != "-" else -1) if m.group(4) else 0
        return {"n": n, "s": s, "flat": float(flat), "text": m.group(0)}
    m = _RANGE.search(sentence)
    if m and re.search(r"damage|points", sentence, re.I):
        lo, hi = int(m.group(1)), int(m.group(2))
        if hi >= lo:
            return {"n": 0, "s": 0, "flat": (lo + hi) / 2.0, "text": m.group(0)}
    return None


def _chance(sentence: str, whole: str) -> tuple[float | None, str, str]:
    """(probability or None, evidence, how) read from the sentence, else from the wording, else the flagged default."""
    m = _PCT2.search(sentence) or _PCT.search(sentence)
    if m:
        nums = [float(g) for g in m.groups() if g is not None]
        if nums:
            p = sum(nums[:2]) / len(nums[:2]) if len(nums[:2]) == 2 and m.group(0).count("~") else nums[0]
            return p / 100.0, "M", "text"
    low = (sentence + " " + whole).lower()
    if "high chance" in low or "high change" in low:
        return DEFAULT_CHANCE["high"], "D", "wording 'high chance'"
    if "small chance" in low or "occasionally" in low or "small percentage" in low:
        return DEFAULT_CHANCE["small"], "D", "wording 'small chance'"
    return DEFAULT_CHANCE["plain"], "D", "wording 'chance' (no number)"


def _icd(sentence: str, whole: str) -> float | None:
    m = _ICD.search(sentence) or _ICD.search(whole)
    if not m:
        return None
    if "half-second" in m.group(0).lower():
        return 0.5
    return float(m.group(1) or m.group(2))


def _internal_icd(sentence: str) -> float | None:
    """Seconds of an explicit "Internal cooldown of N seconds" note (an on-hit proc fires at most once per N); the cooldown of an activated ability is not one."""
    m = _INTERNAL_ICD.search(sentence)
    return float(m.group(1)) if m else None


_HIGHEST = re.compile(r"scal\w*\s+with\s+the\s+highest\s+of\s+(.+?)(?:\.(?:\s|$)|$)", re.I)
_HIGHEST_PAIR = re.compile(r"(?:(\d+)\s*%\s*(?:of\s+)?)?(Melee|Ranged) or (Melee|Ranged) Power", re.I)
_HIGHEST_ITEM = re.compile(r"^(?:(\d+)\s*%\s*(?:of\s+)?)?(?:your\s+)?(.*?)\s*(?:Spell\s+)?(?:Power)?$", re.I)


def _highest_scaling(text: str, dtype: str | None) -> dict | None:
    """"Scales with the highest of Sonic, or 200% of Melee or Ranged Power" -> ``{"stat": "maxof", "cands": [{stat, pct}, ...]}``, else None.

    The candidates are priced at ``proc_amount`` time and the largest wins (the text names the highest power, not a sum) [M, 2026-12-16].
    """
    m = _HIGHEST.search(re.sub(r"\s+", " ", text or ""))
    if not m:
        return None
    clause = _HIGHEST_PAIR.sub(lambda g: f"{g.group(1) or 100}% {g.group(2)} Power, {g.group(1) or 100}% {g.group(3)} Power", m.group(1))
    cands = []
    for piece in re.split(r",\s*or\s+|,\s*|\s+or\s+", clause):
        im = _HIGHEST_ITEM.match(piece.strip())
        if not im or not im.group(2):
            continue
        word, pct = im.group(2).strip().lower(), float(im.group(1) or 100)
        if word == "melee":
            stat = "melee"
        elif word == "ranged":
            stat = "ranged"
        else:
            stat = "spell:" + (word.title() if word.isalpha() else (dtype or "Universal"))
        cands.append({"stat": stat, "pct": pct})
    if len(cands) < 2:
        return None
    return {"stat": "maxof", "pct": 100.0, "cands": cands, "stated": True}


def _text_scaling(text: str, dtype: str | None) -> dict | None:
    """Scaling stated in a description ("scales with 200% Melee or Ranged power", "Negative Spell Power"), else None."""
    if not text or _NO_SCALE.search(text):
        return {"stat": "none", "pct": 100.0, "stated": True} if text and _NO_SCALE.search(text) else None
    hs = _highest_scaling(text, dtype)
    if hs:
        return hs
    mm = re.search(r"scal\w*\s+with\s+(?:(\d+)\s*%\s*)?melee or ranged power", text, re.I)
    if mm:
        return {"stat": "maxpower", "pct": float(mm.group(1) or 100), "stated": True}
    sm = _SCALE.search(text)
    if sm:
        kind = sm.group(3).lower()
        el = _scale_element(sm.group(2))
        stat = {"melee": "melee", "ranged": "ranged", "spell": "spell:" + (el or dtype or "Universal")}[kind]
        return {"stat": stat, "pct": float(sm.group(1) or 100), "stated": True}
    return None


def _empty_proc(name: str, source: str, kind: str, text: str) -> dict:
    return {"name": name, "source": source, "source_kind": kind, "kind": "damage", "text": (text or "")[:300],
            "trigger": {"kind": "on_hit", "p": None, "icd_s": None},
            "dice": {"n": 0, "s": 0, "flat": 0.0}, "per_level": None, "dot": None,
            "damage_type": None, "scaling": {"stat": "none", "pct": 100.0, "stated": False},
            "ds_repeats": PARAMS["ds_repeats_default"][0], "crit": PARAMS["crit_dice"][0],
            "mitigation": "mrr", "aoe": False, "applies": "weapon", "weapon_kinds": ["melee", "ranged"], "hand": "any", "conditions": [], "requires_stances": [],
            "condition_text": None, "quantified": True, "parse": "regex", "active": True, "inactive_reason": None,
            "levels": {}, "evidence": "D", "notes": []}


def _mitigation(dtype: str | None) -> str:
    if dtype in PHYSICAL_TYPES:
        return "prr"
    if dtype in (None, "Untyped"):
        return "none" if dtype == "Untyped" else "mrr"
    return "mrr"


def _rank_text(text: str, rank: int) -> str:
    """Pick the rank-th value of "[7/9/11]" lists in a description (rank 1-based, clamped)."""
    def pick(m):
        vals = m.group(1).split("/")
        return vals[max(0, min(rank, len(vals)) - 1)]
    return re.sub(r"\[(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)+)\]+", pick, text or "")      # "]+": the data has a doubled bracket ("[1/3/7]]d77")


def _fill_amount(p: dict, sent: str, vor):
    """Damage amount of a proc sentence into ``p`` (dice or vorpal flat damage, damage type); returns the amount or None."""
    amt = _amount(sent)
    tk = _TAKES.search(sent) if vor else None
    if tk and not amt:
        amt = {"n": 0, "s": 0, "flat": float(tk.group(1)), "text": tk.group(0)}
        p["notes"].append("flat damage a vorpal deals to a target above the instant-kill threshold (bosses)")
    if amt:
        p["dice"] = {"n": amt["n"], "s": amt["s"], "flat": amt["flat"]}
    else:
        p["quantified"] = False
        p["notes"].append("the text gives no damage amount: contributes 0 DPS (never invented)")
    p["damage_type"] = _damage_type(sent, None)
    return amt


def _fill_trigger(p: dict, sent: str, whole: str, amt, vor, crit, hit, chance_words, lv: dict) -> None:
    """Trigger of a proc sentence (vorpal, crit, chance with ICD, on hit) into ``p`` and its evidence letter into ``lv``."""
    # trigger
    if vor:
        p["trigger"] = {"kind": "on_vorpal", "p": VORPAL_ROLL, "icd_s": None}
        lv["trigger"] = "M"
        p["notes"].append("vorpal = natural 20 confirmed as a critical hit (5 % of attack rolls x crit confirmation)")
    elif crit and not hit and not _PCT2.search(sent):
        p["trigger"] = {"kind": "on_crit", "p": None, "icd_s": None}
        lv["trigger"] = "M"
    elif chance_words or _PCT2.search(sent):
        prob, ev, how = _chance(sent, whole if not amt else "")
        p["trigger"] = {"kind": "chance", "p": prob, "icd_s": _icd(sent, whole)}
        lv["trigger"] = ev
        if ev == "D":
            p["notes"].append(f"chance not in the text: default {prob:.0%} ({how}) [D]")
    else:
        p["trigger"] = {"kind": "on_hit", "p": None, "icd_s": _internal_icd(sent)}
        lv["trigger"] = "M"


def _fill_details(p: dict, sent: str, whole: str, lv: dict) -> None:
    """DoT, per level, area, scaling, spell / weapon kind, hand, condition and mitigation of a proc sentence into ``p`` (evidence into ``lv``)."""
    # dot, per level, scaling, aoe, conditions
    d = _DOT.search(sent)
    if d:
        if d.group(3):
            tick, dur = 2.0, float(_WORDNUM.get(d.group(3).lower(), d.group(3)))
        else:
            tick, dur = float(d.group(1)), float(d.group(2))
        p["dot"] = {"tick_s": tick, "duration_s": dur, "ticks": max(1.0, dur / tick)}
    pl = _PER_LEVEL.search(sent)
    if pl:
        p["per_level"] = pl.group(1).lower()
        cap = _LEVEL_CAP.search(sent)
        if cap:
            p["level_cap"] = int(cap.group(1))
    if _AOE.search(sent):
        p["aoe"] = True
        p["notes"].append("area effect: counted once (single target)")
    sm = _SCALE.search(sent) or _SCALE.search(whole)
    mm = re.search(r"scal\w*\s+with\s+(?:(\d+)\s*%\s*)?melee or ranged power", sent, re.I)
    hs = None if _NO_SCALE.search(sent) else (_highest_scaling(sent, p["damage_type"]) or _highest_scaling(whole, p["damage_type"]))
    if hs:
        p["scaling"] = hs
        lv["scaling"] = "M"
    elif mm:
        p["scaling"] = {"stat": "maxpower", "pct": float(mm.group(1) or 100), "stated": True}
        lv["scaling"] = "M"
    elif sm and not _NO_SCALE.search(sent):
        kind = sm.group(3).lower()
        el = _scale_element(sm.group(2))
        stat = {"melee": "melee", "ranged": "ranged", "spell": "spell:" + (el or p["damage_type"] or "Universal")}[kind]
        p["scaling"] = {"stat": stat, "pct": float(sm.group(1) or 100), "stated": True}
        lv["scaling"] = "M"
    elif _NO_SCALE.search(sent):
        p["scaling"] = {"stat": "none", "pct": 100.0, "stated": True}
        lv["scaling"] = "M"
    if re.search(r"\bspells?\b", sent, re.I) and not re.search(r"attacks?|strikes?|weapon|\bhits?\b", sent, re.I):
        p["applies"] = "spell"
        p["notes"].append("fires on spells only: not a weapon proc")
    low_s = sent.lower()
    if re.search(r"ranged|thrown|bow|crossbow", low_s) and not re.search(r"melee|unarmed", low_s):
        p["weapon_kinds"] = ["ranged"]
    elif re.search(r"melee|unarmed", low_s) and not re.search(r"ranged|thrown", low_s):
        p["weapon_kinds"] = ["melee"]
    if _ANYHAND.search(sent):
        p["hand"] = "any"
    cm = _COND.search(sent)
    if cm:
        p["condition_text"] = (cm.group(1) or cm.group(2)).title()
        p["conditions"].append("Text:" + p["condition_text"])
    p["mitigation"] = _mitigation(p["damage_type"])


def _qualifies(sent: str, has_dmg: bool, vor, crit, hit, chance_words: bool) -> bool:
    """True when the sentence describes damage dealt to the target on a trigger (not a self buff, not a bare status)."""
    if not (vor or crit or hit or chance_words):
        return False
    if not has_dmg and not _DEBUFF.search(sent):
        return False
    if not _DEALS.search(sent) and not _amount(sent):
        return False                                   # self buffs ("damage bonus"), not damage dealt to the target
    return True


def _early_kind(sent: str, vor, crit, hit, is_active_ability: bool) -> str | None:
    """``defensive`` / ``active`` when the sentence is not part of an attacker's DPS, else None."""
    if _DEFENSIVE.search(sent) and not (vor or crit):
        return "defensive"
    if is_active_ability or (_ACTIVE_SENT.search(sent) and not (vor or hit or _PCT2.search(sent))):
        return "active"
    return None


def _is_debuff(p: dict, sent: str) -> bool:
    """A proc with no damage amount that only applies a status."""
    if not p["quantified"] and _DEBUFF.search(sent) and not re.search(r"damage", sent, re.I):
        return True
    return bool(not p["quantified"] and not p["dot"] and _DEBUFF.search(sent) and not _QUALIFIER_DMG.search(sent))


def parse_text(name: str, text: str, source: str = "", source_kind: str = "item", *, is_active_ability: bool = False, rank: int = 1) -> list[dict]:
    """:func:`_parse_text` memoised on its arguments (the same ~20 descriptions were re-parsed at every level of a leveling run).

    The cached list is never handed out: callers mutate the proc dicts, so each call gets its own deep copy.
    """
    return copy.deepcopy(_parse_text_cached(name, text, source, source_kind, is_active_ability, rank))


@lru_cache(maxsize=4096)
def _parse_text_cached(name, text, source, source_kind, is_active_ability, rank):
    return _parse_text(name, text, source, source_kind, is_active_ability=is_active_ability, rank=rank)


def _parse_text(name: str, text: str, source: str = "", source_kind: str = "item", *, is_active_ability: bool = False, rank: int = 1) -> list[dict]:
    """Procs described by a free-text description (one dict per qualifying sentence).

    ``kind`` of each result: damage (counted), debuff (no damage amount, only a status), defensive (fires when the wearer is
    hit: not part of an attacker's DPS), active (an ability the player triggers: not a proc), imbue (toggle handled by
    damage.py's imbue term). Tested in tests/engine/test_procs.py::TestParseText.
    """
    out: list[dict] = []
    sents = _sentences(_rank_text(text, rank))
    whole = " ".join(sents)
    if re.match(r"\s*(?:\w+\s+)?Imbue Toggle", whole, re.I) or re.search(r"\bImbue Toggle\b", whole):
        p = _empty_proc(name, source, source_kind, whole)
        p["kind"] = "imbue"
        return [p]
    prev_vor = None
    for sent in sents:
        if _SKIP_SENT.search(sent) and not _DICE.search(sent):
            continue
        if _DAMAGE_MODIFIER.search(sent) or _SPECIAL_RIDER.search(sent):
            continue
        hm, dm = _HEAL.search(sent), _DICE.search(sent)
        if hm and (not dm or dm.start() > hm.start()) and not re.search(r"\bdeal(?:s|ing)?\b|\binflict|\bcauses?\b", sent, re.I):
            continue                                   # heals the wearer: not damage to the target, whatever dice it carries (dice before the heal word stay damage)
        has_dmg = bool(_amount(sent)) or bool(_QUALIFIER_DMG.search(sent)) or bool(re.search(r"\bdamage\b", sent, re.I))
        vor, crit, hit = _VORPAL.search(sent), _CRIT.search(sent), _HIT.search(sent)
        if not (vor or crit or hit) and prev_vor is not None and sent.split(" ", 1)[0].strip(",:") in _CONTINUATION:
            vor = prev_vor          # "On a Vorpal Strike: ... fewer than N HP, slain. If above N HP, takes 300 damage."
        if vor:
            prev_vor = vor
        chance_words = bool(_CHANCE.search(sent))
        if not _qualifies(sent, has_dmg, vor, crit, hit, chance_words):
            continue
        p = _empty_proc(name, source, source_kind, sent)
        early = _early_kind(sent, vor, crit, hit, is_active_ability)
        if early:
            p["kind"] = early
            out.append(p)
            continue
        amt = _fill_amount(p, sent, vor)
        lv = {"amount": "M" if amt else "D", "scaling": "D", "mitigation": "D"}
        _fill_trigger(p, sent, whole, amt, vor, crit, hit, chance_words, lv)
        _fill_details(p, sent, whole, lv)
        if _is_debuff(p, sent) or _NEG_LEVELS.search(sent):
            p["kind"] = "debuff"                       # negative levels are a status, not damage dice
        elif not p["quantified"] and _AVOIDS.search(sent) and not _DEALS_DAMAGE.search(sent):
            p["kind"] = "defensive"                    # avoids or reduces damage taken: not an unpriced damage proc of the wearer
        p["levels"] = lv
        p["evidence"] = _worst(*lv.values())   # every aspect counts: scaling, mitigation, default chance
        out.append(p)
        out.extend(_extra_dice_procs(p, sent))
    return out


def _extra_dice_procs(p: dict, sent: str) -> list[dict]:
    """One more proc per extra "NdM <Type>" die of a sentence that deals dice of different types ("11d20 Sonic and 11d20 Electric")."""
    ms = list(_DICE.finditer(sent))
    if len(ms) < 2 or p["kind"] != "damage":
        return []
    types = [_damage_type(sent[m.end():(ms[i + 1].start() if i + 1 < len(ms) else len(sent))], None) for i, m in enumerate(ms)]
    if None in types or len(set(types)) != len(types):
        return []
    if not all(_DICE_GAP.match(sent[m.end():ms[i + 1].start()]) for i, m in enumerate(ms[:-1])):
        return []                                      # a second die with its own trigger or condition ("on critical", "vs Good") is not priced here
    first = ms[0]
    orig_type = p["damage_type"]
    p["dice"] = {"n": int(first.group(1)), "s": int(first.group(2)),
                 "flat": float(int(first.group(4)) * (1 if first.group(3) != "-" else -1)) if first.group(4) else 0.0}
    p["damage_type"] = types[0]
    p["mitigation"] = _mitigation(types[0])
    own = p["scaling"]["stat"] == "spell:" + str(orig_type)        # scaling taken from the damage type, not stated per element
    if own:
        p["scaling"]["stat"] = "spell:" + types[0]
    extra = []
    for m, t in list(zip(ms, types))[1:]:
        q = copy.deepcopy(p)
        q["dice"] = {"n": int(m.group(1)), "s": int(m.group(2)),
                     "flat": float(int(m.group(4)) * (1 if m.group(3) != "-" else -1)) if m.group(4) else 0.0}
        q["damage_type"] = t
        q["mitigation"] = _mitigation(t)
        if own:
            q["scaling"]["stat"] = "spell:" + t
        q["notes"].append("second die of the same sentence, priced with its own type and Spell Power")
        extra.append(q)
    return extra


# --------------------------------------------------------------------------- structured effects
_HIT_T = ("WeaponOtherDamageBonus", "WeaponOtherDamageBonusClass")
_CRIT_T = ("WeaponOtherDamageBonusCritical", "WeaponOtherDamageBonusCriticalClass")


def _is_dice_effect(e: dict) -> bool:
    return bool(e.get("dice")) and any(t in _HIT_T + _CRIT_T for t in e.get("types", []))


def _reqs_to_conditions(reqs: dict | None) -> tuple[list[str], list[str]]:
    """(conditions, required stances) from an Effect's Requirements; only EnemyType and Stance are understood."""
    cond, stances = [], []
    for r in (reqs or {}).get("all", []):
        t = r.get("type")
        items = r.get("item") or []
        if t == "EnemyType":
            cond += [f"EnemyType:{i}" for i in items]
        elif t == "Stance":
            stances += list(items)
        else:
            cond.append(f"{t}:{','.join(map(str, items))}")
    for group in (reqs or {}).get("one_of", []):
        cond.append("OneOf:" + "|".join(f"{r.get('type')}:{','.join(map(str, r.get('item') or []))}" for r in group))
    for group in (reqs or {}).get("none_of", []):
        cond.append("NoneOf:" + "|".join(f"{r.get('type')}:{','.join(map(str, r.get('item') or []))}" for r in group))
    return cond, stances


def _structured_triggers(hit: bool, crit: bool, crit_only_text: bool, vorpal_only_text: bool = False) -> list:
    """``(trigger kind, evidence, notes)`` rows of one dice effect."""
    triggers = []
    if crit and vorpal_only_text:
        triggers.append(("on_vorpal", "M", ["text says vorpal-only; XML types it as a critical (text wins)"]))
    elif hit and crit and crit_only_text:
        triggers.append(("on_crit", "M", ["text says crit-only; XML carries both types (text wins)"]))
    else:
        if hit:
            triggers.append(("on_hit", "M", []))
        if crit:
            triggers.append(("on_crit", "M", [] if not hit else ["same dice dealt again on a crit (Builder crit list)"]))
    return triggers


def _structured_proc(e, dice, name, source, source_kind, text, hand, trig, ev, notes, n, s, flat, dtype, cond, stances) -> dict:
    """One proc of a WeaponOtherDamageBonus* dice effect for one trigger row."""
    p = _empty_proc(name, source, source_kind, text or "")
    p["parse"] = "xml"
    if "Imbue Toggle" in (text or ""):
        p["kind"] = "imbue"
        p["notes"].append("imbue toggle: counted by damage.py's imbue term, not here")
    p["trigger"] = {"kind": trig, "p": None, "icd_s": None}
    p["dice"] = {"n": int(n or 0), "s": int(s or 0), "flat": float(flat or 0)}
    p["damage_type"] = dtype
    p["mitigation"] = _mitigation(dtype)
    p["conditions"], p["requires_stances"] = cond, stances
    p["hand"] = hand
    p["notes"] = list(notes)
    if dtype in ("Constitution", "Strength", "Dexterity", "Wisdom", "Charisma", "Intelligence"):
        p["kind"] = "ability_damage"
        p["notes"].append("ability damage: no hit-point damage, 0 DPS")
    ts = _text_scaling(text, dtype)
    sm_, sr_ = bool(dice.get("scales_melee") or e.get("scales_melee")), bool(dice.get("scales_ranged") or e.get("scales_ranged"))
    if sm_ or sr_:        # <ScalesWithMeleePower/> <ScalesWithRangedPower/> inside <Dice> [E]
        p["scaling"] = {"stat": "maxpower" if sm_ and sr_ else ("melee" if sm_ else "ranged"), "pct": 100.0, "stated": True}
        scale_ev = "E"
    elif ts:
        p["scaling"], scale_ev = ts, "M"
    else:
        scale_ev = "D"
    if "Class" in "".join(e["types"]):
        p["notes"].append("Class variant: amount may scale with class levels; treated as plain dice [D]")
    p["levels"] = {"amount": "E", "trigger": ev, "scaling": scale_ev, "mitigation": "D"}
    p["evidence"] = _worst(*p["levels"].values())   # amount, trigger, scaling AND mitigation
    return p


#: Crit multiplier assumed when the wielded weapon is unknown (CriticalDice lists are indexed by it). [D] x2 is the most common multiplier, 2026-12-16
_DEFAULT_CRIT_MULT = 2


def _pick_mult(lst, mult) -> float:
    """Entry ``mult`` (rounded) of a CriticalDice list, clamped to the list."""
    if not isinstance(lst, list):
        return lst
    if not lst:
        return 0
    return lst[max(0, min(len(lst) - 1, int(round(float(mult)))))]


def _crit_dice_for(p: dict, vals: dict) -> dict:
    """Dice of ``p`` for the wielded weapon: a Burst / Blast / Maiming proc carries ``dice_by_mult`` (indexed by crit multiplier)."""
    bm = p.get("dice_by_mult")
    if not bm:
        return p["dice"]
    w = vals.get("weapon_off") if p.get("hand") == "off" else vals.get("weapon_main")
    mult = (w or {}).get("crit_mult") or _DEFAULT_CRIT_MULT
    return {"n": _pick_mult(bm["n"], mult), "s": _pick_mult(bm["s"], mult), "flat": float(_pick_mult(bm["flat"], mult) or 0)}


def structured_procs(effects: list[dict], name: str, source: str, source_kind: str, text: str | None, hand: str = "any") -> list[dict]:
    """Procs from WeaponOtherDamageBonus* effects of one buff/feature.

    Interpretation (evidence M, ddobuilder BreakdownItemWeaponOtherDamageEffects.cpp:68-76 keeps two lists, "Other Damage
    Effects" for the hit type and "Other Critical Damage Effects" for the critical type): the hit type is damage added to
    every hit, the critical type is damage added on a critical hit. An effect carrying both types is therefore dealt on every
    hit AND again on a crit, unless the description says it is crit-only ("On weapon critical: 16d6", Revel in Blood), in
    which case the text wins (the XML of Revel in Blood carries both types).
    """
    out = []
    low = (text or "").lower()
    crit_only_text = bool(re.search(r"on (?:a )?(?:weapon )?critical|on crit", low)) and not re.search(r"on[- ]hit|on every|on each|per hit", low)
    vorpal_only_text = bool(re.search(r"on (?:a )?vorpal", low)) and not re.search(r"on[- ]hit|on every|on each|per hit|on (?:a )?(?:weapon )?critical|on crit", low)
    for e in effects:
        if not _is_dice_effect(e):
            continue
        hit = any(t in _HIT_T for t in e["types"])
        crit = any(t in _CRIT_T for t in e["types"])
        dice = e["dice"]
        n, s, flat = dice.get("n", 0), dice.get("s", 0), dice.get("bonus", 0)
        by_mult = None
        if isinstance(n, list):                      # CriticalDice indexed by the weapon's crit multiplier (entries 0 and 1 are empty slots)
            by_mult = {"n": list(n), "s": s if isinstance(s, list) else [s] * len(n), "flat": flat if isinstance(flat, list) else [flat] * len(n)}
            n, s, flat = (_pick_mult(by_mult[k], _DEFAULT_CRIT_MULT) for k in ("n", "s", "flat"))   # default x2; proc_amount re-picks per weapon
        dtype = dice.get("type")
        cond, stances = _reqs_to_conditions(e.get("reqs"))
        triggers = _structured_triggers(hit, crit, crit_only_text, vorpal_only_text)
        for trig, ev, notes in triggers:
            q = _structured_proc(e, dice, name, source, source_kind, text, hand, trig, ev, notes, n, s, flat, dtype, cond, stances)
            if by_mult is not None:
                q["dice_by_mult"] = by_mult
            out.append(q)
    return out


# --------------------------------------------------------------------------- gather from a build
def _load_data(data):
    if data is not None and data is not False:
        return data
    from . import cache
    return cache.load()


def _gear_for(build, data, gear_result=None):
    """GearResult of a build (embedded item copies for imported .DDOBuild files)."""
    if gear_result is not None:
        return gear_result
    from . import gear as gearmod
    raw = getattr(build, "raw", None) or {}
    if raw.get("embedded_items"):
        from . import ddobuild_import
        return ddobuild_import.gear_result(build, data)
    entries = gearmod.parse(build.gear_text or "")
    return gearmod.resolve(entries, build.level, data, gear_set=raw.get("gear_set"))


def _hand_of(slot: str, item: dict) -> str:
    """Which hand an item's weapon effects apply to: main, off, shield (bash only) or any (armor, Rune Arm imbues)."""
    if (item.get("weapon") or {}).get("type") in ("Rune Arm", "RuneArm"):
        return "any"           # "Wearing this Rune Arm will imbue any weapon you wield" (ItemBuffs.xml, Rune Arm Imbue)
    if slot == "Weapon1":
        return "main"
    if slot == "Weapon2":
        armor = (item.get("armor") or {})
        return "shield" if armor.get("shield_bonus") or (item.get("weapon") or {}).get("type") in ("Buckler", "SmallShield", "LargeShield", "TowerShield", "Orb") else "off"
    return "any"


def _is_procish(text: str) -> bool:
    """Whether a description states a vorpal, on-hit, chance or critical trigger (memoised: 150 distinct texts, 3000+ calls per run)."""
    return _is_procish_str(text or "")


@lru_cache(maxsize=None)
def _is_procish_str(text: str) -> bool:
    return bool(_VORPAL.search(text) or _HIT.search(text) or _CHANCE.search(text) or _CRIT.search(text))


def _dice_avg(p: dict) -> float:
    """Mean of a proc's dice (``n``d``s`` + flat)."""
    d = p.get("dice") or {}
    return round((d.get("n") or 0) * ((d.get("s") or 0) + 1) / 2.0 + (d.get("flat") or 0.0), 6)


def _add_text_procs(structured: list[dict], text_rows: list[dict]) -> list[dict]:
    """Structured rows plus the quantified text damage rows no structured row covers (a row is covered by a structured row with the same trigger kind,
    or with the same mean dice whatever the trigger: the description restates the XML dice, often rounded).

    A structured dice effect used to hide every proc the description also states (a 5 % chance, a vorpal rider); the
    description's own rows of the same trigger or size stay hidden so the dice are not counted twice. The damage type is not compared: the XML and the
    text name the same damage differently (Good / Light, Bleed / Bleeding, Untyped / none), and comparing them doubled Holy, Poison, Maiming and the Dominion blasts.
    """
    out = list(structured)
    for t in text_rows:
        if t.get("kind") != "damage" or t.get("quantified") is False:
            continue
        if any(s["trigger"]["kind"] == t["trigger"]["kind"] or _dice_avg(s) == _dice_avg(t) for s in structured):
            continue
        out.append(t)
    return out


def _with_text_procs(structured: list[dict], text_rows: list[dict]) -> list[dict]:
    """``text_rows`` alone when there is no structured row, else only the extra rows of :func:`_add_text_procs`."""
    return list(text_rows) if not structured else _add_text_procs(structured, text_rows)[len(structured):]


def _buff_procs(buff: dict, variants, effects: list[dict], source: str, hand: str, kind: str = "item") -> list[dict]:
    text = (variants[0].get("display_text") if variants else None) or ""
    name = buff["name"]
    described = _described_proc(name, source, kind, text)
    if described:
        described["hand"] = _described_hand(described, hand)
        return [described]
    res = structured_procs(effects, name, source, kind, text, hand)
    if not variants or (res and not _is_procish(text)):
        return res
    out = parse_text(name, text, source, kind)
    out = _with_text_procs(res, out)
    for p in out:
        if not _ANYHAND.search(p["text"]):
            p["hand"] = hand
        cond, stances = _reqs_to_conditions(next((e["reqs"] for e in variants[0].get("effects", []) if e.get("reqs")), None))
        p["conditions"] += [c for c in cond if c not in p["conditions"]]
        p["requires_stances"] += stances
    return res + out


def _described_hand(p: dict, hand: str) -> str:
    """The hand of a described effect: one on a clock is kept up by both weapons, a chance or a vorpal hit belongs to its own; a shield's needs a bash."""
    return "any" if p["trigger"]["icd_s"] and not p["trigger"]["p"] and hand != "shield" else hand


def _described_proc(name: str, source: str, kind: str, text: str) -> dict | None:
    """The proc of an effect whose game text gives no usable figure (``itemdamage``: amounts, sources, levels), None for any other name. It scales with nothing. An
    effect with its own clock is capped by it, so Doublestrike and Doubleshot do not raise it; one no source prices stays listed without an amount."""
    key = itemdamage.NAMES.get(name)
    if key is None:
        return None
    row = itemdamage.EFFECTS[key]
    n, s, flat = row["dice"] or (0, 0, 0.0)
    trig, chance, icd = row["trigger"]
    p = _empty_proc(name, source, kind, text)
    p.update(parse="curated", dice={"n": n, "s": s, "flat": flat}, trigger={"kind": trig, "p": chance, "icd_s": icd}, damage_type=row["element"], effect=key,
             quantified=row["dice"] is not None, interval_d=bool(row.get("open")), mitigation=_mitigation(row["element"]),
             levels={"amount": row["level"], "trigger": "D", "scaling": "D", "mitigation": "D"}, notes=[row["note"]])
    if row.get("melee"):
        p["weapon_kinds"] = ["melee"]
    p["evidence"] = _worst(p["levels"]["amount"], p["levels"]["trigger"])
    return p


def _one_of_each_stack(procs: list) -> None:
    """Two sources of one stacking effect are one effect: the second only builds the stacks faster (player statement on the acid, thread 1267 post 11522) [D]."""
    first: dict = {}
    for p in procs:
        key = p.get("effect")
        if key is None or not itemdamage.EFFECTS[key].get("one") or not p["active"]:
            continue
        if key in first:
            p["active"], p["inactive_reason"] = False, f"one set of stacks at a time: {first[key]} already keeps it up"
        else:
            first[key] = p["source"]


def _item_procs(gr, data, gearmod) -> list[dict]:
    """Procs of the worn items: buffs, direct effects."""
    procs: list[dict] = []
    for slot, entry in (gr.slots or {}).items():
        item = entry["data"]
        iname = entry["item"]
        hand = _hand_of(slot, item)
        src = f"Item: {iname}"
        seen, totals = {}, {}
        for b in item.get("buffs", []):
            totals[b["name"]] = totals.get(b["name"], 0) + 1
        for b in item.get("buffs", []):
            occ = seen.get(b["name"], 0)
            seen[b["name"]] = occ + 1
            variants = data.itembuffs.get(b["name"])
            try:
                effs, _ok = gearmod.resolve_buff(b, variants, slot, occ, totals[b["name"]], getattr(data, "bonustypes", None))
            except Exception:  # noqa: BLE001 - a buff the gear resolver cannot read contributes no structured effect
                effs = []
            procs += _buff_procs(b, variants, effs, f"{src} [{b['name']}]", hand)
        direct = [e for e in item.get("effects", []) if _is_dice_effect(e)]
        procs += structured_procs(direct, iname, src, "item", None, hand)
    return procs


def _augment_procs(gr, data, gearmod, level) -> list[dict]:
    """Procs of the augments socketed in the worn items (a weapon gem's item-specific dice or weapon-worded text only from a hand slot)."""
    procs: list[dict] = []
    for det in gr.details or []:
        slot = det["slot"]
        item = (gr.slots.get(slot) or {}).get("data")
        hand = _hand_of(slot, item or {})
        for (_txt, aname, _how, _aslot) in det.get("augments", []):
            adef = data.augments.get(aname) if aname else None
            if not adef:
                continue
            try:
                effs = gearmod.augment_effects(adef, item, level)[0]
            except Exception:  # noqa: BLE001 - the augment resolver failed: fall back to the augment's raw effects
                effs = list(adef.get("effects", []))
            text = adef.get("effect_description") or adef.get("description") or ""
            src = f"Augment: {aname} on {det['item']}"
            # [E] Augments XML IsItemSpecific ("This weapon ... on each hit"): the damage belongs to the item that carries the gem, so armor and
            # jewellery (Cannith Crafted Add Augment places) deal none, and the text, which restates the dice, is not read either; 2026-12-26
            own = slot not in ("Weapon1", "Weapon2") and any(e.get("item_specific") and _is_dice_effect(e) for e in effs)
            # [M] Ruby Eyes, Blast / Maiming Rubies carry no such flag: a Red / Orange / Purple gem whose text speaks of "this / the upgraded weapon"
            # is that weapon's effect, so it prices nothing outside the hands (game data text); 2026-12-26
            if slot not in ("Weapon1", "Weapon2") and {"Red", "Orange", "Purple"} & set(adef.get("type") or []) and re.search(r"\bweapons?\b", text, re.I):
                continue
            if own:
                effs = [e for e in effs if not (e.get("item_specific") and _is_dice_effect(e))]
            got = structured_procs(effs, aname, src, "augment", text, hand)
            described = _described_proc(aname, src, "augment", text)
            if described:
                described["hand"] = _described_hand(described, hand)
                procs += [p for p in got if p["quantified"]] + [described]
                continue
            if not own and _is_procish(text):
                got = got + _with_text_procs(got, parse_text(aname, text, src, "augment"))
            for p in got:
                p["hand"] = hand
                p["level_value"] = (item or {}).get("min_level")
            procs += got
    return procs


def _set_procs(gr, data) -> list[dict]:
    """Procs of the active set tiers."""
    procs: list[dict] = []
    for sname, cnt in (gr.set_counts or {}).items():
        sdef = data.sets.get(sname)
        for tier in (sdef or {}).get("tiers", []):
            if tier["count"] <= cnt:
                src = f"Set: {sname} ({tier['count']})"
                got = structured_procs(tier.get("effects", []), sname, src, "set", tier.get("description"))
                if _is_procish(tier.get("description") or ""):
                    got = got + _with_text_procs(got, parse_text(sname, tier.get("description"), src, "set"))
                procs += got
    return procs


#: Selection texts that are not a weapon proc: an Epic Strike imbue, a rider of the Stunning feats, a dice range by crit multiplier.
_SELECTION_NOT_PROC = re.compile(r"when you activate|special versions? of|\d+d\d+\s*-\s*\d+d\d+", re.I)


def _selection_is_weapon_proc(desc: str) -> bool:
    """True when a selection text is a proc of the wielder's attacks (not an imbue toggle, a Stunning rider or a spell-only blast)."""
    if _SELECTION_NOT_PROC.search(desc):
        return False
    return bool(_HIT.search(desc) or _CRIT.search(desc) or re.search(r"\battacks (?:have|gain|deal)\b", desc, re.I))


_RIDER_ROWS: dict = {}   # (path, mtime_ns, size) -> parsed rows; callers only read them (_curated_riders copies every nested dict it keeps)


def _tag_imbue_step(rows: list[dict], desc: str, rank: int) -> list[dict]:
    """Mark the damage dice of a selection that grow with the bonus Imbue Dice from the rank the text names (priced by :func:`proc_amount`)."""
    m = _IMBUE_STEP.search(re.sub(r"\s+", " ", desc))
    if not m or rank < int(m.group(1)):
        return rows
    n, size, step = int(m.group(2)), int(m.group(3)), int(m.group(4))
    for p in rows:
        if p["kind"] == "damage" and p["dice"]["s"] == size:
            p["dice_per_imbue"] = [n, step]
            p["notes"].append(f"+{n}d{size} per {step} bonus Imbue Dice")
    return rows


def _rider_rows() -> list | None:
    """Parsed ``rows`` of riders.json, read once per file version (None when unreadable); callers must not mutate them."""
    try:
        st = RIDERS_PATH.stat()
        key = (str(RIDERS_PATH), st.st_mtime_ns, st.st_size)
        if key not in _RIDER_ROWS:
            _RIDER_ROWS.clear()
            _RIDER_ROWS[key] = json.loads(RIDERS_PATH.read_text(encoding="utf-8")).get("rows", [])
        return _RIDER_ROWS[key]
    except (OSError, ValueError):
        return None


def _curated_selections() -> set:
    """``(tree, item, selection)`` keys of the curated riders: their selection text is priced by the rider, not parsed again."""
    rows = _rider_rows()
    if rows is None:
        return set()
    return {(*r["owned_when"]["tree_item"], r["owned_when"].get("selection")) for r in rows}


def _tree_procs(build, data) -> list[dict]:
    """Procs of the chosen enhancements and destinies."""
    procs: list[dict] = []
    curated = _curated_selections()
    for sect, kind in (("enhancements", "tree"), ("destinies", "destiny")):
        for en in getattr(build, sect, None) or []:
            tree = data.trees.get(en.get("tree"))
            if not tree or not en.get("ranks"):
                continue
            ti = next((i for i in tree["items"] if i["name"] == en["item"] or i.get("internal") == en.get("internal")), None)
            if not ti:
                continue
            sel = next((s for s in ti.get("selections", []) if s["name"] == en.get("selection")), None) if en.get("selection") else None
            effs = list(ti.get("effects", [])) + list((sel or {}).get("effects", []))
            text = ti.get("description") or ""
            src = f"{'Destiny' if kind == 'destiny' else 'Enh'}: {en['tree']} / {en['item']}" + (f" ({en['selection']})" if en.get("selection") else "")
            got = structured_procs(effs, en["item"], src, kind, text)
            rank = en.get("ranks") or 1
            if _is_procish(text):
                active = bool(ti.get("clickie") or ti.get("attacks")) and "Mantle" not in text   # destiny mantles are passive procs
                got = got + _with_text_procs(got, parse_text(en["item"], text, src, kind, is_active_ability=active, rank=rank))
            if sel and (en.get("tree"), en["item"], en["selection"]) not in curated and not (sel.get("effects") and got) and _is_procish(sel.get("description", "")) and _selection_is_weapon_proc(sel["description"]):
                # the selection's own text is parsed on its own, with the entry's ranks ("[1/3/7]d77"), whatever the item text says
                sel_active = bool(ti.get("clickie") or ti.get("attacks")) and "Mantle" not in text and "Mantle" not in sel["description"]   # an Epic Moment selection is an active, not a permanent proc
                rows = parse_text(en["item"], sel["description"], src, kind, is_active_ability=sel_active, rank=rank)
                got = got + _with_text_procs(got, _tag_imbue_step(rows, sel["description"], rank))
            procs += got
    return procs


def _feat_procs(build, data) -> list[dict]:
    """Procs of the chosen feats."""
    procs: list[dict] = []
    names = {f["name"] for f in getattr(build, "feats", None) or []}
    for nm in sorted(names):
        fd = data.feats.get(nm)
        if not fd:
            continue
        text = fd.get("description") or ""
        src = f"Feat: {nm}"
        got = structured_procs(fd.get("effects", []), nm, src, "feat", text)
        if _is_procish(text):
            got = got + _with_text_procs(got, parse_text(nm, text, src, "feat"))
        procs += got
    return procs


RIDERS_PATH = ROOT / "data" / "actives" / "riders.json"


def _has_feat_or_item(build, need: dict) -> bool:
    """True when ``build`` owns the feat ``need['feat']`` (any slot except an automatic grant) or wears one of ``need['items']``."""
    feat = need.get("feat")
    if feat and any(f.get("name") == feat and "auto" not in str(f.get("slot") or "").lower() for f in (getattr(build, "feats", None) or [])):
        return True
    text = (getattr(build, "gear_text", None) or "").lower()
    return any(it.lower() in text for it in (need.get("items") or []))


def _curated_riders(build) -> list[dict]:
    """Per-hit riders of data/actives/riders.json the build owns (Law of the Divine, Dark Imbuement, Paranoia): procs with ``interval_d`` when their semantics are unsourced."""
    rows = _rider_rows()
    if rows is None:
        return []
    owned = {(e.get("tree"), e.get("item"), e.get("selection")) for sect in ("enhancements", "destinies", "reaper") for e in (getattr(build, sect, None) or [])
             if e.get("ranks") and not e.get("unresolved")}
    level = int(getattr(build, "level", 36) or 36)
    out = []
    for r in rows:
        tree, item = r["owned_when"]["tree_item"]
        sel = r["owned_when"].get("selection")
        if not any(t == tree and i == item and (sel is None or sl == sel) for t, i, sl in owned):
            continue
        need = r["owned_when"].get("requires_feat_or_item")
        if need and not _has_feat_or_item(build, need):
            continue
        p = _empty_proc(r["name"], "Curated rider: " + r["name"], "tree", r["source"])
        p["parse"] = "curated"
        p["trigger"] = dict(r["trigger"])
        p["dice"] = dict(r["dice"])
        p["damage_type"] = r["damage_type"]
        p["mitigation"] = r["mitigation"]
        p["scaling"] = dict(r["scaling"])
        if r.get("per_level_above") is not None:
            p["per_level"], p["level_value"] = "custom", float(max(0, level - int(r["per_level_above"])))
        p["dice_per_sneak_die"] = bool(r.get("dice_per_sneak_die"))
        p["uptime"] = float(r.get("uptime", 1.0))
        p["interval_d"] = bool(r.get("interval_d"))
        p["weapon_kinds"] = list(r.get("weapon_kinds") or p["weapon_kinds"])
        p["levels"] = dict(r["levels"])
        p["evidence"] = _worst(*p["levels"].values())
        p["notes"] = list(r.get("notes") or [])
        out.append(p)
    return out


def procs_for(build, sheet: dict | None = None, data=None, *, gear_result=None) -> list[dict]:
    """All proc-like damage sources of ``build`` (items, augments, sets, filigrees, trees, destinies, feats).

    Each proc is a dict: name, source, source_kind (item/augment/set/filigree/tree/destiny/feat), kind (damage, debuff,
    defensive, active, imbue, ability_damage), trigger {kind: on_hit|on_crit|on_vorpal|chance, p, icd_s}, dice {n, s, flat},
    per_level, dot, damage_type, scaling {stat: none|melee|ranged|spell:<Element>, pct, stated}, ds_repeats, crit,
    mitigation (prr|mrr|none), aoe, hand (any|main|off|shield), conditions, requires_stances, quantified, parse (xml|regex),
    active/inactive_reason (stance requirements checked against the sheet's stances), levels (per aspect), evidence
    (worst of amount and trigger; scaling and mitigation are reported separately in ``levels``), notes.
    Duplicates of one buff on two items are kept (each item rolls).
    """
    from . import gear as gearmod
    data = _load_data(data)
    gr = _gear_for(build, data, gear_result)
    ctx = (sheet or {}).get("context") or {}
    stances = set(ctx.get("stances") or []) | set(getattr(build, "stances", None) or [])
    level = getattr(build, "level", 36)
    procs: list[dict] = []
    procs += _item_procs(gr, data, gearmod)
    procs += _augment_procs(gr, data, gearmod, level)
    procs += _set_procs(gr, data)
    procs += _tree_procs(build, data)
    procs += _feat_procs(build, data)
    procs += _curated_riders(build)
    # activation by stance
    for p in procs:
        miss = [s for s in p["requires_stances"] if s not in stances]
        if miss:
            p["active"], p["inactive_reason"] = False, "stance not active: " + ", ".join(miss)
    _one_of_each_stack(procs)
    return procs


# --------------------------------------------------------------------------- DPS
def _stat(vals: dict, stat: str) -> float:
    from . import damage
    if stat == "melee":
        return damage._f(vals.get("melee_power"))
    if stat == "ranged":
        return damage._f(vals.get("ranged_power"))
    if stat == "maxpower":
        return max(damage._f(vals.get("melee_power")), damage._f(vals.get("ranged_power")))
    if stat.startswith("spell:"):
        el = stat.split(":", 1)[1]
        sp = vals.get("spell_power")
        if el == "Universal" and isinstance(sp, dict) and "Universal" not in sp:
            # the sheet stores the universal pool under Force / Untyped (no 'Universal' key): read it there [M, 2026-12-16]
            el = "Force" if "Force" in sp else "Untyped"
        if el in ("Pierce", "Piercing", "Bludgeon", "Bludgeoning", "Slash", "Slashing", "Physical") and isinstance(sp, dict):
            # the sheet exports one physical key (Force pool when absent): same mapping as spells._tab [M, 2026-12-16]
            el = "Physical" if "Physical" in sp else ("Force" if "Force" in sp else el)
        return damage._by_element(sp, el)
    return 0.0


def _hypothesis_scaling(p: dict, kind: str) -> dict:
    """The lead's unverified hypothesis: energy dice scale with their element's Spell Power, physical/untyped with the weapon Power."""
    if p["scaling"]["stated"]:
        return p["scaling"]
    t = p["damage_type"]
    if t in PHYSICAL_TYPES or t in (None, "Untyped"):
        return {"stat": "melee" if kind == "melee" else "ranged", "pct": 100.0, "stated": False}
    return {"stat": "spell:" + t, "pct": 100.0, "stated": False}


def condition_met(p: dict, target: dict, assume: bool = False) -> tuple[bool, str | None]:
    """Whether a proc's enemy conditions hold for a target dict (enemy_types set/list, boss flag)."""
    if assume or not (p["conditions"] or p["condition_text"]):
        return True, None
    types = {str(t).lower() for t in (target or {}).get("enemy_types") or []}
    if (target or {}).get("boss"):
        types.add("boss")
        types.add("bosses")
    for c in p["conditions"]:
        if c.startswith("EnemyType:"):
            want = c.split(":", 1)[1].lower()
            if want.startswith("non-"):
                if want[4:] in types or not types:
                    return False, f"needs {c.split(':', 1)[1]} target"
            elif want not in types:
                return False, f"needs {c.split(':', 1)[1]} target"
        elif c.startswith("Text:"):
            want = c[5:].lower()
            if want.rstrip("s") not in {t.rstrip("s") for t in types}:
                return False, f"needs {c[5:]} target"
        else:
            return False, f"unchecked requirement {c}"
    return True, None


def dot_ticks(p: dict, dot_life_s: float = 0.0) -> float:
    """Ticks of the damage-over-time of ``p`` that land: all of them (``duration / tick``, one at least), or, when ``dot_life_s`` > 0, only those of the
    seconds the monster lives after the proc (``min(duration, dot_life_s) / tick``, no one-tick floor, as the spells DoT of the same cap)."""
    d = p["dot"]
    if dot_life_s and dot_life_s > 0:
        return min(d["duration_s"], float(dot_life_s)) / d["tick_s"]
    return d["ticks"]


def proc_amount(p: dict, vals: dict, build_level: int = 36, kind: str = "melee", scaling_mode: str | None = None, dot_life_s: float = 0.0) -> float:
    """Average damage of one trigger of ``p`` before target mitigation. ``dot_life_s`` > 0 (the leveling criteria, trash): a DoT ticks only that long."""
    d = _crit_dice_for(p, vals)
    n_dice = float(vals.get("sneak_dice") or 0.0) if p.get("dice_per_sneak_die") else d["n"]
    if p.get("dice_per_imbue"):
        extra, step = p["dice_per_imbue"]
        n_dice += extra * int(float(vals.get("imbue_dice") or 0.0) // step)
    base = n_dice * (d["s"] + 1) / 2.0 + d["flat"]
    if p.get("per_level"):
        lvl = min(build_level, p["level_cap"]) if p.get("level_cap") else build_level
        base *= lvl if p["per_level"] == "character" else float(p.get("level_value") or 1.0)
    if p.get("dot"):
        base *= dot_ticks(p, dot_life_s)
    sc = p["scaling"]
    if scaling_mode == "hypothesis":
        sc = _hypothesis_scaling(p, kind)
    if sc["stat"] == "maxof":
        return base * (1.0 + max(c["pct"] * _stat(vals, c["stat"]) for c in sc["cands"]) / 10000.0)
    stat = _stat(vals, sc["stat"])
    return base * (1.0 + sc["pct"] * stat / 10000.0)


def _unpriced_worklist(procs: list, rows: list, unq: list, total: float) -> tuple:
    """Measurement worklist of the procs the model cannot price (design D11) and the DPS interval it implies. No amount is invented.

    ``procs_unpriced``: the described procs with no damage amount (``reason`` ``no_amount``) and the priced procs whose chance is the flagged default
    of ``DEFAULT_CHANCE`` (``reason`` ``default_chance``), ranked by estimated impact: for a default-chance proc the leave-one-out DPS delta (its own
    ``dps``, which disappears when the proc is removed); for a no-amount proc the trigger rate x ``probe_amount``, the median amount of the priced procs
    of the same run (a ranking probe, level D, never added to a total). ``proc_dps_interval`` = ``[priced only, priced + defaults]`` where ``priced
    only`` removes the default-chance procs (``total`` includes them, as the model always did)."""
    default_rows, default_dps = [], 0.0
    amounts = sorted(r["avg_damage"] for r in rows if r["avg_damage"] > 0)
    probe = amounts[len(amounts) // 2] if amounts else 0.0
    for r in rows:
        p = procs[r["proc_index"]] if r.get("proc_index") is not None else None
        if p and ((p["trigger"]["kind"] == "chance" and (p.get("levels") or {}).get("trigger") == "D") or p.get("interval_d")):
            default_dps += r["dps"]
            default_rows.append({"name": r["name"], "source": r["source"], "reason": "default_chance", "trigger": "chance",
                                 "chance_default": p["trigger"]["p"], "unsourced_semantics": bool(p.get("interval_d")), "impact_dps": r["dps"], "impact_basis": "leave-one-out DPS delta", "evidence": "D"})
    rows_unq = []
    for u in unq:
        trig = u.get("trigger", "on_hit")
        tps = float(u.get("triggers_per_s") or 0.0)
        rows_unq.append({"name": u["name"], "source": u["source"], "reason": "no_amount", "trigger": trig, "triggers_per_s": tps,
                         "impact_dps": tps * probe, "impact_basis": "trigger rate x median priced amount (probe, level D, not in the total)", "evidence": "D"})
    ranked = sorted(default_rows + rows_unq, key=lambda x: -x["impact_dps"])
    return ranked, {"lo": total - default_dps, "hi": total, "priced_only": total - default_dps, "priced_plus_defaults": total,
                    "default_chance_procs": len(default_rows), "no_amount_procs": len(rows_unq), "evidence": "D"}


def _target_factors(t: dict, vals: dict, sc: dict, damage):
    """``(prr_f, mrr_f, dr, glob, p_fort)`` of the target: resistances, damage reduction, global multiplier, fortification pass."""
    prr_f = t.get("prr_f", damage.rr_factor(damage._f(t.get("prr"))))
    mrr_f = t.get("mrr_f", damage.rr_factor(damage._f(t.get("mrr"))))
    dr = damage._clamp(damage._pct_or_frac(t.get("dr", t.get("dr_frac"))), 0.0, 0.95)
    glob = t.get("glob")
    if glob is None:
        glob = (1.0 + max(0.0, damage._pct_or_frac(t.get("vuln")))) * damage.reaper_mult(int(sc.get("skull") or 0), sc.get("content") or "quests")
    p_fort = t.get("p_fort")
    if p_fort is None:
        p_fort = damage._clamp(1.0 - (damage._f(t.get("fortification")) - damage._f(vals.get("fort_bypass"))) / 100.0, 0.0, 1.0)
    return prr_f, mrr_f, dr, glob, p_fort


def _proc_exclusion(p: dict, kind: str, include_imbues: bool, t: dict, P: dict):
    """``(reason,)`` when the proc is excluded from the DPS (not damage, inactive, wrong weapon, condition unmet), else None."""
    if p["kind"] == "imbue" and include_imbues:
        pass
    elif p["kind"] != "damage":
        return (p["kind"],)
    if not p["active"]:
        return (p["inactive_reason"],)
    if p.get("applies") == "spell" or kind not in p.get("weapon_kinds", ["melee", "ranged"]):
        return ("spell-only trigger" if p.get("applies") == "spell" else f"{'/'.join(p['weapon_kinds'])} attacks only",)
    ok, why = condition_met(p, t, P["assume_conditions"])
    if not ok:
        return (why,)
    return None


def _trigger_rate(trig: dict, hits_s: float, crits_per_s: float, vorpals_per_s: float, rep: float, hf: float) -> float:
    """Triggers per second of a proc: per hit, per crit, per vorpal, or chance capped by the ICD."""
    if trig["kind"] == "on_hit":
        rate = hits_s
        if trig.get("icd_s"):
            rate = min(rate, 1.0 / trig["icd_s"])
    elif trig["kind"] == "on_crit":
        rate = crits_per_s * rep * hf
    elif trig["kind"] == "on_vorpal":
        rate = vorpals_per_s * rep * hf
    else:
        rate = (trig["p"] or 0.0) * hits_s
        if trig.get("icd_s"):
            rate = min(rate, 1.0 / trig["icd_s"])
    return rate


def proc_dps(procs: list[dict], attacks_per_s: float, crits_per_s: float, vals: dict, target: dict | None, *,
             kind: str = "melee", vorpals_per_s: float | None = None, offhand_frac: float | None = None,
             build_level: int = 36, scenario: dict | None = None, params: dict | None = None, include_imbues: bool = False,
             ds_main: float | None = None, ds_oh: float | None = None) -> dict:
    """Sustained single-target DPS of each proc.

    ``ds_main`` / ``ds_oh`` (fractions) are the main-hand and off-hand Doublestrike the damage model used (``details["ds_eff"]`` / ``["ds_oh"]``);
    a main-hand proc repeats (1 + ds_main) times, an off-hand proc (1 + ds_oh), a hand-less ("any") proc the attack-weighted mean of both. Absent: the
    sheet's effective Doublestrike for every hand (the old behaviour).

    ``attacks_per_s`` is the HIT rate (attack rolls x the hit chance, as damage/physical hands it) and ``crits_per_s`` counts critical threats
    per second, both WITHOUT Doublestrike/Doubleshot (use :func:`rates_from_sheet`); each is multiplied by (1 + effective DS) for procs with ``ds_repeats``. ``vals`` is the
    sheet's values dict; ``target`` the scenario target dict (prr, mrr, dr_frac, enemy_types, boss) or damage._target output.
    Returns {total, by_proc[...], unquantified[...], excluded[...], params, notes}. Triggers/s by kind:
    on_hit = hits/s, on_crit = crits/s, on_vorpal = vorpals/s (default attacks x 5 % x crit pass), chance = min(p x hits/s, 1/ICD).
    """
    from . import damage
    P = default_params()
    P.update(params or {})
    t = target or {}
    vals = vals.get("values") if isinstance(vals.get("values"), dict) else vals
    prr_f, mrr_f, dr, glob, p_fort = _target_factors(t, vals, scenario or {}, damage)
    ds = damage.eff_ds(vals.get("doublestrike" if kind == "melee" else "doubleshot")) / 100.0 if ds_main is None else float(ds_main)
    ds_off = ds if ds_oh is None else float(ds_oh)
    if vorpals_per_s is None:
        vorpals_per_s = attacks_per_s * VORPAL_ROLL * p_fort
    if offhand_frac is None:
        off = vals.get("weapon_off")
        offhand_frac = 0.5 if off and off.get("dice_n") is not None else 0.0
    hand_frac = {"any": 1.0, "main": 1.0 - offhand_frac, "off": offhand_frac, "shield": 0.0}
    rows, unq, excl = [], [], []
    for pi, p in enumerate(procs):
        row = {"name": p["name"], "source": p["source"], "proc_index": pi, "trigger": p["trigger"]["kind"], "dps": 0.0, "triggers_per_s": 0.0,
               "avg_damage": 0.0, "evidence": p["evidence"], "damage_type": p["damage_type"], "note": ""}
        reason = _proc_exclusion(p, kind, include_imbues, t, P)
        if reason is not None:
            excl.append({"name": p["name"], "source": p["source"], "reason": reason[0]})
            continue
        trig = p["trigger"]
        hf = hand_frac.get(p["hand"], 1.0)
        if p["ds_repeats"]:
            # [M] each hand repeats with its own Doublestrike (damage._ds_offhand gives the off hand f x DS, capped); a hand-less proc rolls on both, weighted by attacks per hand, 2026-12-16
            rep = {"main": 1.0 + ds, "off": 1.0 + ds_off}.get(p["hand"], (1.0 - offhand_frac) * (1.0 + ds) + offhand_frac * (1.0 + ds_off))
        else:
            rep = 1.0
        hits_s = attacks_per_s * rep * hf
        rate = _trigger_rate(trig, hits_s, crits_per_s, vorpals_per_s, rep, hf) * float(p.get("uptime", 1.0))
        if not p["quantified"]:
            unq.append({"name": p["name"], "source": p["source"], "reason": "no damage amount in the data", "trigger": p["trigger"]["kind"],
                        "triggers_per_s": rate})
            continue
        life = float(P.get("dot_life_s") or 0.0) if p.get("dot") else 0.0      # [M] monster life = HP / first-pass DPS (leveling_criteria._dps), 2026-12-14; absent = every tick lands
        amt = proc_amount(p, vals, build_level, kind, P.get("scaling"), life)
        resist = {"prr": prr_f, "mrr": mrr_f, "none": 1.0}[p["mitigation"]]
        drf = (1.0 - dr) if P["dr_applies"] else 1.0
        dps = rate * amt * resist * glob * drf
        row.update({"dps": dps, "triggers_per_s": rate, "avg_damage": amt, "mitigation": p["mitigation"], "hand": p["hand"],
                    "scaling": p["scaling"]["stat"], "parse": p["parse"], "aoe": p["aoe"]})
        if p.get("dot") and (life > 0 or P.get("dot_probe")):     # informational: only a leveling-criteria call (probe or cap) sees it, a boss result keeps its old keys
            row["dot"] = True
            if life > 0:
                row["dot_life_s"] = life
        rows.append(row)
    total = sum(r["dps"] for r in rows)
    unpriced, interval = _unpriced_worklist(procs, rows, unq, total)
    return {"total": total, "by_proc": sorted(rows, key=lambda r: -r["dps"]), "unquantified": unq, "excluded": excl,
            "procs_unpriced": unpriced, "proc_dps_interval": interval,
            "params": P, "rates": {"attacks_per_s": attacks_per_s, "crits_per_s": crits_per_s, "vorpals_per_s": vorpals_per_s,
                                   "ds_effective": ds, "offhand_frac": offhand_frac},
            "notes": ["sustained single target; AoE counted once; DoT ticks all land (D); chance defaults are D (DEFAULT_CHANCE)"]}


def rates_from_sheet(build, sheet: dict, scenario: dict, engine: str | None = None) -> dict:
    """attacks/s, crits/s, vorpals/s and the offhand share for :func:`proc_dps`, from damage.py's own rate model.

    Attack rolls come from damage.evaluate with Doublestrike zeroed (hits/s then equals attack rolls/s); the crit rate is
    the threat probability damage reports (faces capped at 19, engine reference weapon when the sheet has none) times the fortification pass of the scenario target (damage.py uses the same pass for its crit share).
    """
    from . import damage
    vals = sheet["values"] if isinstance(sheet.get("values"), dict) else sheet
    if engine is None:
        engine = damage.detect_engine(build, sheet)[0]
    flat = copy.deepcopy(sheet)
    fv = flat["values"] if isinstance(flat.get("values"), dict) else flat
    for k in ("doublestrike", "doubleshot", "offhand_doublestrike"):
        if k in fv:
            fv[k] = 0.0
    ev = damage.evaluate(flat, engine, scenario)
    attacks = float(ev["hits_per_s"])      # attack rolls per second (Doublestrike zeroed)
    dt = ev.get("details") or {}
    # proc_dps takes the HIT rate as attacks_per_s, as damage/physical hands it: the natural 1 always misses (0.95 ceiling) unless an AC rule gives the real P_hit [M, 2026-12-16]
    rel_hit = float(dt.get("p_hit") or 0.95) if dt.get("hit_mode") == "ac" else 0.95
    w = vals.get("weapon_main") or {}
    tgt = damage._target(scenario, vals, damage.resolve_params(None, scenario), [])
    # on-crit enchantments keep firing when fortification negates the crit damage [E, wiki Fortification]: no p_fort on crits/s
    # the evaluated confirmation (AC-mode roll with the confirm bonus, 0 on a crit-immune target), as damage/physical hands it to proc_dps
    pconf = damage._f(dt.get("p_confirm_eff"), damage.resolve_params(None, scenario)["p_confirm"])
    # the threat probability damage priced (reference weapon when the sheet has none, faces capped at 19 as the natural 1 never threatens), per attack roll
    if dt.get("crit_p") is not None:
        threat = damage._clamp(damage._f(dt["crit_p"]) * rel_hit, 0.0, 1.0)
    else:
        ref_w = ((damage.ENGINES.get(engine) or {}).get("ref") or {}).get("values", {}).get("weapon_main") or {}
        threat = damage._clamp(damage._f(w.get("crit_faces") or ref_w.get("crit_faces"), 2.0), 0.0, 19.0) / 20.0
    crit_p = threat * pconf
    p_oh = float((ev.get("details") or {}).get("p_oh") or 0.0)      # off-hand strikes per main-hand swing, as damage.py rates them
    has_off = bool(vals.get("weapon_off") and vals["weapon_off"].get("dice_n") is not None)
    return {"engine": engine, "attacks_per_s": attacks * rel_hit, "attack_rolls_per_s": attacks, "crits_per_s": attacks * crit_p, "vorpals_per_s": attacks * VORPAL_ROLL * tgt["p_fort"] * pconf,
            "p_fort": tgt["p_fort"], "kind": damage.ENGINES[engine]["kind"] if engine in damage.ENGINES else "melee",
            "offhand_frac": (p_oh / (1.0 + p_oh)) if has_off and p_oh > 0 else 0.0,
            "target": tgt}


# --------------------------------------------------------------------------- inventory over the whole data cache
def inventory(data=None) -> dict:
    """Counts of proc-like sources in the data cache: structured dice vs description-only, per source kind."""
    data = _load_data(data)
    res: dict = {}

    def bump(src, key, n=1):
        res.setdefault(src, {}).setdefault(key, 0)
        res[src][key] += n

    def scan(src, name, effects, text, active=False):
        bump(src, "total")
        if any(_is_dice_effect(e) for e in effects):
            bump(src, "structured_dice")
            return
        if not _is_procish(text or ""):
            return
        found = parse_text(name, text, "", "x", is_active_ability=active)
        kinds = {p["kind"] for p in found}
        if "damage" in kinds:
            bump(src, "description_only_damage")
            dmg = [p for p in found if p["kind"] == "damage"]
            if any(p["quantified"] for p in dmg):
                bump(src, "description_numeric")
            else:
                bump(src, "description_unquantified")
            if any(p["trigger"]["kind"] == "chance" and p["levels"].get("trigger") == "D" for p in dmg):
                bump(src, "chance_defaulted")
        elif kinds & {"debuff"}:
            bump(src, "description_debuff_only")
        elif kinds & {"defensive"}:
            bump(src, "defensive_only")
        elif kinds & {"imbue"}:
            bump(src, "imbue_toggle")
        elif "active" in kinds:
            bump(src, "active_ability")

    for n, vs in data.itembuffs.items():
        scan("itembuff", n, [e for v in vs for e in v.get("effects", [])], vs[0].get("display_text"))
    for n, a in data.augments.items():
        scan("augment", n, a.get("effects", []), a.get("effect_description") or a.get("description"))
    for n, s in data.sets.items():
        for t in s["tiers"]:
            scan("set_tier", f"{n} {t['count']}", t.get("effects", []), t.get("description"))
    for n, f in data.filigrees.items():
        scan("filigree", n, f.get("effects", []) + f.get("rare_effects", []), f.get("description"))
    for tn, tr in data.trees.items():
        for it in tr["items"]:
            effs = list(it.get("effects", [])) + [x for s in it.get("selections", []) for x in s.get("effects", [])]
            scan("tree:" + tr["kind"], it["name"], effs, it.get("description"), active=bool(it.get("clickie") or it.get("attacks")))
    for n, f in data.feats.items():
        scan("feat", n, f.get("effects", []), f.get("description"))
    for n, b in data.self_party_buffs.items():
        scan("self_party_buff", n, b.get("effects", []), b.get("description"))
    tot = {}
    for src, d in res.items():
        for k, v in d.items():
            tot[k] = tot.get(k, 0) + v
    res["TOTAL"] = tot
    return res


# --------------------------------------------------------------------------- CLI
def _fmt(procs: list[dict], dps: dict) -> str:
    lines = []
    for p in procs:
        d = p["dice"]
        dice = f"{d['n']}d{d['s']}" + (f"{d['flat']:+g}" if d["flat"] else "") if d["n"] else f"{d['flat']:g}"
        lines.append(f"  {p['kind']:<14} {p['trigger']['kind']:<9} {dice:<9} {str(p['damage_type']):<9} {p['evidence']} "
                     f"{'ACTIVE ' if p['active'] else 'inactive'} {p['source']}")
    lines.append("")
    lines.append(f"Proc DPS total: {dps['total']:,.0f}   (attacks/s {dps['rates']['attacks_per_s']:.2f}, crits/s {dps['rates']['crits_per_s']:.2f}, "
                 f"vorpals/s {dps['rates']['vorpals_per_s']:.3f}, DS {dps['rates']['ds_effective']:.0%})")
    for r in dps["by_proc"]:
        lines.append(f"  {r['dps']:>9,.0f} DPS  {r['trigger']:<9} {r['triggers_per_s']:.3f}/s x {r['avg_damage']:,.0f}  {r['evidence']}  {r['source']}")
    for u in dps["unquantified"]:
        lines.append(f"  unquantified (0): {u['source']} [{u['trigger']}]")
    for x in dps["excluded"]:
        lines.append(f"  excluded: {x['source']}: {x['reason']}")
    return "\n".join(lines)


def main(argv=None) -> int:
    """CLI: print the procs of a build and their DPS under a scenario."""
    from . import scenario as scenario_mod, score, simparse
    ap = argparse.ArgumentParser(prog="python -m ddoengine.procs", description=__doc__.split("\n")[0])
    ap.add_argument("build")
    ap.add_argument("--scenario", default="P_boss")
    ap.add_argument("--scaling", choices=["none", "hypothesis"], default="none")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--inventory", action="store_true")
    ap.add_argument("--worklist", action="store_true", help="print the unpriced-proc worklist (no amount / default chance) ranked by estimated impact and the DPS interval")
    a = ap.parse_args(argv)
    if a.inventory:
        print(json.dumps(inventory(), indent=1))
        return 0
    b = simparse.load_build(a.build)
    sc = scenario_mod.get(a.scenario)
    sheet = score.compute_sheet(b, sc)
    pr = procs_for(b, sheet)
    r = rates_from_sheet(b, sheet, sc)
    d = proc_dps(pr, r["attacks_per_s"], r["crits_per_s"], sheet["values"], r["target"], kind=r["kind"], vorpals_per_s=r["vorpals_per_s"],
                 offhand_frac=r["offhand_frac"], build_level=b.level, scenario=sc, params={"scaling": a.scaling,
                 "assume_conditions": False})
    if a.worklist:
        iv = d["proc_dps_interval"]
        print(f"{b.name}  [{a.build}]  proc DPS interval [priced only, priced + defaults] = [{iv['lo']:,.0f}, {iv['hi']:,.0f}]  "
              f"({iv['default_chance_procs']} default-chance, {iv['no_amount_procs']} no-amount)")
        for u in d["procs_unpriced"]:
            print(f"  {u['impact_dps']:>9,.1f} DPS  {u['reason']:<14} {u['trigger']:<9} {u['source']}  [{u['impact_basis']}]")
        return 0
    if a.json:
        print(json.dumps({"procs": pr, "dps": d}, indent=1, default=str))
    else:
        print(f"{b.name}  [{a.build}]  scenario {a.scenario}  engine {r['engine']}")
        print(_fmt(pr, d))
    return 0


if __name__ == "__main__":
    sys.exit(main())
