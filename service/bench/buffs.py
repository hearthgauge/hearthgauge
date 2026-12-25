"""Buffs, debuffs, guild level and the player's own bonuses among the conditions, and the clickies of the build (docs/bench.md).

A buff is the game data's own entry of ``SelfAndPartyBuffs.xml``. A manual bonus is one more effect of the same kind, stacked by the
engine by itself: it travels as a marked name of ``scenario["buffs"]``, which :func:`install` teaches the engine to read. The shared
data is never changed."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from ..errors import ServiceError
from . import itemfiles, texts

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_FILES = ROOT / "data" / "ddobuilder" / "Output" / "DataFiles"
BUFFS_MAX = 60
BONUS_MAX = 20
GUILD_MAX = 200
AMOUNT_MAX = 10_000
#: rows of the clickies list and lines of the guild amenities
CLICKIES_MAX = 60
GUILD_LINES_MAX = 80
OWN_LABEL = "Your own bonus"
#: start of a name of ``scenario["buffs"]`` that is a manual bonus; no name of the game data holds this character
_MARK = "\x01own:"
#: foe key -> (lowest, highest, key of the engine's target)
FOE = {"ac": (0, 500, "ac"), "prr": (-100, 1000, "prr"), "mrr": (-100, 1000, "mrr"), "vulnerability": (0, 0.2, "vuln")}
_FOE_WORDS = {"ac": "Armor Class", "prr": "PRR", "mrr": "MRR", "vulnerability": "vulnerability"}

#: debuff flag of the engine -> (label, note, evidence)
DEBUFFS = {
    "vulnerability": ("Vulnerable", "The target takes 20 % more damage: 20 stacks of Vulnerability, kept up.", "M"),
    "improved_sunder": ("Improved Sunder", "Takes 75 off the target's Fortification. The number is what players report, not game data.", "C"),
    "mark_of_the_hunted": ("Mark of the Hunted", "Takes 25 off the target's Fortification. The number is what players report, not game data.", "C"),
    "mark_target": ("Mark Target", "Takes 25 off the target's Fortification. The number is what players report, not game data.", "C"),
}

_PARTY = ("Aura of Courage", "Aura of Good", "Heroic Companion", "Primal Scream", "Primal Scream (Lesser)", "Recitation", "Walk of the Sun",
          "Fatesinger: Inspire Transcendence", "Crown of Summer", "Grasp the Earth Dragon")
_ABILITIES = ("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma")
_SHORT = {"str": "Strength", "dex": "Dexterity", "con": "Constitution", "int": "Intelligence", "wis": "Wisdom", "cha": "Charisma"}
#: stat key -> (effect types, items) of one manual bonus
_PLAIN_STATS = {
    "melee_power": (("MeleePower",), ()), "ranged_power": (("RangedPower",), ()), "doublestrike": (("Doublestrike",), ()),
    "doubleshot": (("Doubleshot",), ()), "strikethrough": (("Strikethrough",), ()), "alacrity": (("Weapon_Alacrity",), ("All",)),
    "fort_bypass": (("FortificationBypass",), ()), "sneak_dice": (("SneakAttackDice",), ()), "sneak_damage": (("SneakAttackDamage",), ()),
    "imbue_dice": (("ImbueDice",), ()), "helpless_damage": (("HelplessDamage",), ()),
    "seeker": (("Weapon_AttackAndDamageCritical",), ("All",)), "universal_spell_power": (("UniversalSpellPower",), ()),
    "sp": (("SpellPoints",), ()), "spell_penetration": (("SpellPenetrationBonus",), ()), "hp": (("Hitpoints",), ()),
    "ac": (("ACBonus",), ()), "prr": (("PRR",), ()), "mrr": (("MRR",), ()), "dodge": (("DodgeBonus",), ()),
    "fortification": (("Fortification",), ()), "concealment": (("Displacement",), ()), "incorporeality": (("Incorporeality",), ()),
    "healing_amp": (("HealingAmplification",), ()), "negative_healing_amp": (("NegativeHealingAmplification",), ()),
    "repair_amp": (("RepairAmplification",), ()), "movement_speed": (("MovementSpeed",), ()),
    "save_fort": (("SaveBonus",), ("Fortitude",)), "save_ref": (("SaveBonus",), ("Reflex",)), "save_will": (("SaveBonus",), ("Will",)),
    "attack_bonus": (("Weapon_Attack",), ("All",)), "damage_bonus": (("Weapon_Damage",), ("All",)),
}


@lru_cache(maxsize=1)
def bonus_stats() -> dict:
    """``{stat key: (label, effect types, items)}``: what a manual bonus may name."""
    from ddoengine.stats.consts import SPELL_POWER_SKILL, SPELL_SCHOOLS

    from . import statsview
    labels = {row[0]: row[1] for row in statsview._PLAIN}
    labels.update({"attack_bonus": "Attack bonus", "damage_bonus": "Weapon damage bonus"})
    out = {k: (texts.ABILITY_NAMES[k], ("AbilityBonus",), (name,)) for k, name in _SHORT.items()}
    out.update({k: (labels[k], types, items) for k, (types, items) in _PLAIN_STATS.items()})
    for el in SPELL_POWER_SKILL:
        out[f"spell_power.{el}"] = (f"{el} Spell Power", ("SpellPower",), (el,))
        out[f"spell_crit.{el}"] = (f"{el} Spell Critical Chance", ("SpellLore",), (el,))
        out[f"spell_crit_damage.{el}"] = (f"{el} Spell Critical Damage", ("SpellCriticalDamage",), (el,))
    for school in SPELL_SCHOOLS:
        if school not in ("Fear", "Rune Arm"):
            out[f"spell_dc.{school}"] = (f"{school} DC bonus", ("SpellDC",), (school,))
    for skill in statsview.SKILLS:
        out[f"skill.{skill}"] = (skill, ("SkillBonus",), (skill,))
    return out


@lru_cache(maxsize=1)
def bonus_types() -> tuple:
    """The bonus types of the game data a manual bonus may have."""
    from ddoengine import cache
    return tuple(sorted({str(n).strip() for n in cache.load().bonustypes} - {"Not Set", ""}))


def _bad(message: str, fix: str) -> ServiceError:
    return ServiceError("bad_request", message, fix)


def _number(value, key: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
        raise _bad(f"conditions.{key} must be a number from {lo:g} to {hi:g}", "send a value in that range")
    return int(value) if value == int(value) else float(value)


def _names(value, key: str, known, most: int, fix: str) -> list:
    if not isinstance(value, list) or len(value) > most or not all(isinstance(n, str) for n in value):
        raise _bad(f"conditions.{key} must be a list of at most {most} names", fix)
    unknown = next((n for n in value if n not in known), None)
    if unknown is not None:
        raise _bad(f"unknown name {texts.shown(unknown)} in conditions.{key}", fix)
    return sorted(set(value))


def _foe(value) -> dict:
    if not isinstance(value, dict) or set(value) - set(FOE):
        raise _bad(f"conditions.foe must be an object with {', '.join(FOE)}", "send e.g. {\"prr\": 30}")
    return {k: _number(value[k], f"foe.{k}", *FOE[k][:2]) for k in FOE if value.get(k) is not None}


def _bonus(value) -> list:
    if not isinstance(value, list) or len(value) > BONUS_MAX:
        raise _bad(f"conditions.bonus must be a list of at most {BONUS_MAX} bonuses", "remove some of them")
    out = []
    for row in value:
        if not isinstance(row, dict) or set(row) != {"stat", "type", "amount"}:
            raise _bad("each of conditions.bonus needs stat, type and amount", "send e.g. {\"stat\": \"hp\", \"type\": \"Insightful\", \"amount\": 10}")
        if not isinstance(row["stat"], str) or row["stat"] not in bonus_stats():
            raise _bad(f"unknown stat {texts.shown(row['stat'])} in conditions.bonus", "use a key of conditions.bonus_stats")
        if not isinstance(row["type"], str) or row["type"] not in bonus_types():
            raise _bad(f"unknown bonus type {texts.shown(row['type'])} in conditions.bonus", "use a name of conditions.bonus_types")
        out.append({"stat": row["stat"], "type": row["type"], "amount": _number(row["amount"], "bonus amount", -AMOUNT_MAX, AMOUNT_MAX)})
    return out


def normalise(value: dict) -> dict:
    """The keys of section A found in the request's conditions, checked; a key that is absent or empty is left out."""
    from ddoengine import cache, scenario
    out: dict = {}
    if value.get("buffs") is not None:
        out["buffs"] = _names(value["buffs"], "buffs", cache.load().self_party_buffs, BUFFS_MAX, "use names of conditions.buffs")
    if value.get("debuffs") is not None:
        out["debuffs"] = _names(value["debuffs"], "debuffs", scenario.debuff_names(), len(DEBUFFS), "use keys of conditions.debuffs")
    if value.get("guild_level") is not None:
        level = _number(value["guild_level"], "guild_level", 0, GUILD_MAX)
        if level != int(level):
            raise _bad("conditions.guild_level must be a whole number", "send a level or null")
        out["guild_level"] = int(level)
    if value.get("foe") is not None:
        out["foe"] = _foe(value["foe"])
    if value.get("bonus") is not None:
        out["bonus"] = _bonus(value["bonus"])
    return {k: v for k, v in out.items() if v or k == "guild_level"}


def overrides(cond: dict) -> dict:
    """``scenario.get`` overrides of the keys of section A, the target of ``foe`` under ``target``; empty without them."""
    ov: dict = {}
    names = list(cond.get("buffs") or ())
    if cond.get("bonus"):
        install()
        names += [_MARK + json.dumps([i, b["stat"], b["type"], b["amount"]]) for i, b in enumerate(cond["bonus"])]
    if names:
        ov["buffs"] = names
    if cond.get("debuffs"):
        ov["debuffs"] = list(cond["debuffs"])
    if cond.get("guild_level") is not None:
        ov["guild_level"] = cond["guild_level"]
    if cond.get("foe"):
        ov["target"] = {FOE[k][2]: v for k, v in cond["foe"].items()}
    return ov


def has_own(sc: dict) -> bool:
    """True when the scenario holds a bonus of the player's own."""
    return any(n.startswith(_MARK) for n in sc.get("buffs") or ())


def _own_effect(name: str) -> dict:
    from ddoengine.stats.helpers import synth
    index, stat, bonus, amount = json.loads(name[len(_MARK):])
    _, types, items = bonus_stats()[stat]
    return synth(types, bonus, amount, items, display=f"{OWN_LABEL} {index + 1}")          # its own name: two equal ones do not fuse


def install() -> None:
    """Teach the sheet engine to read a manual bonus among the buffs of a scenario; a scenario without one is read as before."""
    from ddoengine.stats.sources import SourcesMixin
    original = SourcesMixin.add_scenario_buffs
    if getattr(original, "reads_own_bonus", False):
        return

    def add_scenario_buffs(self) -> None:
        names = self.sc.get("buffs") or ()
        own = [n for n in names if n.startswith(_MARK)]
        if not own:
            return original(self)
        sc = self.sc
        self.sc = dict(sc, buffs=[n for n in names if not n.startswith(_MARK)])
        try:
            original(self)
        finally:
            self.sc = sc
        for name in own:
            self.pool.add(_own_effect(name), "item", f"Buff: {OWN_LABEL}")

    add_scenario_buffs.reads_own_bonus = True
    SourcesMixin.add_scenario_buffs = add_scenario_buffs


# --------------------------------------------------------------------------- what the answer lists

def _group(name: str) -> str:
    from ddoengine import cache
    if name.startswith("Bard:"):
        return "bard"
    if name in _PARTY:
        return "party"
    if name.startswith(("Mabar Candy", "Festival:")):
        return "food"
    if "Potion" in name or "Elixir" in name or name.startswith("Oil "):
        return "potion"
    return "spell" if name in (cache.load().spells or {}) else "other"


def _gives(buff: dict, level: int) -> list:
    """The effect lines of one buff as the game data gives them, for a character of ``level``."""
    out = []
    for e in buff.get("effects") or ():
        amounts = e.get("amount") or []
        if e.get("atype") == "TotalLevel" and amounts:
            amount = amounts[max(0, min(level, len(amounts)) - 1)]
        else:
            amount = amounts[0] if amounts else 0
        if not amount and e.get("atype") == "Stacks":
            continue
        line = texts.effect_text(e.get("types") or (), str(e.get("bonus") or ""), float(amount or 0), e.get("items"), bool(e.get("percent")),
                                 e.get("value") if isinstance(e.get("value"), str) else None)
        if line not in out:
            out.append(line)
    return out


def _own_names(run) -> set:
    """Names of what the build has by itself: its feats, its enhancements and destiny picks, the spells its file lists."""
    from ddoengine.spells.spellbook import known_spells
    ctx = run.stats.ctx
    names = set(ctx.feats or ())
    for _tree, item, pick in ctx.enhancements or ():
        names.update((item, str(item).split(": ")[-1], pick or ""))
    names.update(known_spells(run.build) or ())
    return {n.casefold() for n in names if n}


def _moves(run, cond: dict, name: str, elements: list, defence: list) -> bool:
    """True when switching this buff (off when it is on, on when it is off) changes something the answer shows: a stat, the damage
    figure or the survival figures. ``elements``: the spell damage types the stats show; ``defence``: the answer's survival rows."""
    from ddoengine import damage

    from . import explain, state, statsview
    on = cond.get("buffs") or []
    switched = [n for n in on if n != name] if name in on else [*on, name]
    own = [n for n in run.scenario.get("buffs") or () if n != name]
    engine, sheet = state.sheet_engine(run.build, dict(run.scenario, buffs=own if name in on else own + [name]), run.call[1])
    if sheet["values"] == run.sheet["values"]:
        return False
    named = tuple(b["stat"] for b in cond.get("bonus") or ())
    caster = run.trace["spec"]["kind"] == "caster"

    def shown(stats_engine, its_sheet) -> dict:
        rows = statsview.build(explain.Explainer(stats_engine), its_sheet, elements, caster, {}, [], named)
        return {k: s["value"] for k, s in rows.items()}

    if shown(engine, sheet) != shown(run.stats, run.sheet):          # the sheet holds much that no answer shows
        return True
    priced, sc, params = run.priced
    if priced is not run.sheet:          # stances the damage model was told to leave alone
        hidden = run.call[2]
        rows = [r for r in sheet["values"].get("stances_available") or [] if r["name"] not in hidden]
        sheet = dict(sheet, values=dict(sheet["values"], stances_available=rows))
    with damage.stance_memo(), damage.rotation_memo():
        dps = damage.evaluate(sheet, run.engine, sc, params=params, build=run.build)["dps_total"]
    if abs(dps - run.ev["dps_total"]) >= 1e-9:
        return True
    return state.survival_block(run.build, dict(cond, buffs=switched), run.engine, run.on)["rows"] != defence


def buff_rows(run, ex, cond: dict, elements: list, defence: list) -> list:
    """``conditions.buffs``: every buff of the game data; one that is on also says what became of its effects."""
    from ddoengine import cache
    on, have, level = set(cond.get("buffs") or ()), _own_names(run), int(run.build.level or 36)
    out = []
    for name, buff in cache.load().self_party_buffs.items():
        label = name[6:] if name.startswith("Bard: ") else name
        row = {"name": name, "label": label, "group": _group(name), "gives": _gives(buff, level), "on": name in on, "already": False}
        owned = label.casefold() in have
        if name in on or owned:
            moves = _moves(run, cond, name, elements, defence)
            # a name the build holds is not enough: its own ability may be another one, or one the figures do not count
            row["already"] = owned and not moves
        if name in on:
            row["lines"] = ex.lines(f"Buff: {name}")
            row["changes"] = moves
            if not moves:
                said = texts.say("buff_changes_nothing", "This changes nothing shown here: nothing it gives is counted in these figures, or an "
                                                        "equal or stronger bonus of the same type is already there.")
                row.update(note=str(said), note_code=said.code)
        out.append(row)
    return out


def debuff_rows(cond: dict) -> list:
    """``conditions.debuffs``: the debuffs on the target a player can state."""
    from ddoengine import scenario
    on = set(cond.get("debuffs") or ())
    return [{"key": k, "label": DEBUFFS[k][0], "note": DEBUFFS[k][1], "evidence": DEBUFFS[k][2], "on": k in on}
            for k in scenario.debuff_names() if k in DEBUFFS]


def guild(run, ex, cond: dict) -> dict:
    """``conditions.guild``: the guild level priced, where it comes from and what its amenities give that counts."""
    if cond.get("guild_level") is not None:
        source = "you"
    else:
        source = "file" if run.stats.sc.get("guild_level_source") == "file" else "default"
    lines = []
    for name in [s for s in ex.by_source if s.startswith("Guild: ")]:
        lines += [x["text"] for x in ex.lines(name) if x["state"] == "counted"]
    return {"level": int(run.stats.guild_level() or 0), "from": source, "gives": list(dict.fromkeys(lines))[:GUILD_LINES_MAX]}


def bonus_stat_rows() -> list:
    """``conditions.bonus_stats``."""
    return [{"key": k, "label": label} for k, (label, _, _) in bonus_stats().items()]


def notes(cond: dict, unused_foe: list, idle_debuffs: list, stats: dict) -> list:
    """Sentences for a condition that has no effect here."""
    out = [texts.say(f"foe_{k}_unused", f"The target's {_FOE_WORDS[k]} changes nothing in this damage figure.") for k in unused_foe]
    out += [texts.say("debuff_no_effect", f"{DEBUFFS[k][0]} changes nothing in this damage figure.") for k in idle_debuffs]
    for stat in dict.fromkeys(b["stat"] for b in cond.get("bonus") or ()):
        if stat not in stats:
            out.append(texts.say("bonus_no_stat", f"Your bonus to {bonus_stats()[stat][0]} has nothing to change on this build."))
    return out


def assumption_rows(cond: dict) -> list:
    """The buffs, debuffs, guild level, foe values and bonuses that are on, as entries of ``assumptions``."""
    def entry(key, label, value, evidence, note):
        return {"key": key, "label": label, "value": value, "evidence": evidence, "range": "", "note": note, "group": "fight"}

    out = []
    if cond.get("buffs"):
        out.append(entry("buffs", "Buffs you switched on", ", ".join(cond["buffs"]), "E",
                         "Their effects are the game's own; that you have them in the fight is your statement."))
    for key in cond.get("debuffs") or ():
        out.append(entry(f"debuff.{key}", f"Target debuff: {DEBUFFS[key][0]}", "on for the whole fight", DEBUFFS[key][2], DEBUFFS[key][1]))
    if cond.get("guild_level") is not None:
        out.append(entry("guild_level", "Guild level", str(cond["guild_level"]), "D", "The level you chose; 0 means no guild buffs."))
    for key, value in (cond.get("foe") or {}).items():
        text = f"{value * 100:g} %" if key == "vulnerability" else f"{value:g}"
        out.append(entry(f"foe.{key}", f"Target {_FOE_WORDS[key]}", text, "D", "A value you gave."))
    for i, b in enumerate(cond.get("bonus") or ()):
        out.append(entry(f"bonus.{i}", f"{OWN_LABEL}: {bonus_stats()[b['stat']][0]}", f"{b['amount']:+g} {b['type']}", "D",
                         "A bonus you added. It stacks like any other of its type."))
    return out


# --------------------------------------------------------------------------- clickies (section I)

_WORDS = {"once": 1, "one": 1, "twice": 2, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
          "ten": 10}
_PER_REST = re.compile(r"\b(\d+|once|twice|one|two|three|four|five|six|seven|eight|nine|ten)(?:\s+times?|\s+uses?)?\s*(?:per\s+rest|/\s*rest)", re.I)
_EXTRA = re.compile(r"\b(?:additional|more|extra)\s+(?:times?|uses?)\b[^.]*per rest|^\s*\+\s*\d+", re.I)
_COOLDOWN = re.compile(r"(?<!internal )\bcooldown\s*(?:of|[:;])\s*(\d+(?:\.\d+)?)\s*(second|minute)|(?<!on a )\b(\d+(?:\.\d+)?)[ -](second|minute)[ -]cooldown",
                       re.I)


#: a whole description of the game data; the page folds it
GIVES_MAX = 4000


def _plain(text, size: int = 220) -> str:
    text = " ".join(re.sub(r"\{[^{}]*\}", "", str(text or "")).split())
    return text if len(text) <= size else text[: size - 3].rstrip() + "..."


#: a shorter stated cooldown is the delay of a toggle, not something to wait for
COOLDOWN_MIN = 1
#: an action boost one switches on, as its description reads (not what only happens while, or when, a boost is used)
_BOOST = re.compile(r"^(?:activate|active)\b[^.]*action boost|^action boost:|^(?:\+|gain\b|you\b)[^.]*action boost bonus[^.]*\bfor \d+ seconds",
                    re.I)
_PASSIVE = re.compile(r"^(?:when|while|whenever|your|action boosts)\b", re.I)


def _is_boost(description) -> bool:
    text = " ".join(str(description or "").split())
    return bool(_BOOST.search(text)) and not _PASSIVE.match(text) and not _EXTRA.search(text)


def _from_text(text: str) -> tuple:
    """``(uses per rest, cooldown seconds)`` a description states, else (None, None)."""
    text = " ".join(str(text or "").split())
    if not text or _EXTRA.search(text):
        return None, None
    m = _PER_REST.search(text)
    uses = None if not m else int(m[1]) if m[1].isdigit() else _WORDS[m[1].lower()]
    m = _COOLDOWN.search(text)
    cooldown = None
    if m:
        cooldown = float(m[1] or m[3]) * (60 if (m[2] or m[4]).lower() == "minute" else 1)
        cooldown = int(cooldown) if cooldown == int(cooldown) else cooldown
    return uses, cooldown


@lru_cache(maxsize=1)
def _spell_texts() -> dict:
    """``{spell or clickie name: description}`` (the data cache does not keep them): from DDO Builder's files, and in a release,
    which holds none, from the file made with it (:func:`itemfiles.write`)."""
    return itemfiles.read_spell_texts(DATA_FILES) or itemfiles.spell_texts()


def _row(name, source, origin, slot="", uses=None, recharge=None, cooldown=None, caster_level=None, sp=None, gives="") -> dict:
    return {"name": name, "from": origin, "source": source, "slot": slot, "uses": uses, "recharge_per_day": recharge,
            "cooldown_s": cooldown, "caster_level": caster_level, "spell_points": sp, "gives": _plain(gives, GIVES_MAX)}


def _whole(x):
    return None if not x else int(x) if x == int(x) else float(x)


def _worn_clickies(run, ex) -> list:
    """Charged clickies of the worn items and augments (amounts: caster level, charges, charges back per day), and the worn item
    properties whose text states uses per rest."""
    from ddoengine import cache
    data, out = cache.load(), []
    for eff, src in run.stats.gear.effects or ():
        amounts = eff.get("amount") or []
        if "ItemClickie" not in (eff.get("types") or ()) or eff.get("atype") != "SLA" or len(amounts) < 3 or not amounts[1]:
            continue
        spell = next((i for i in eff.get("items") or () if i not in ("Unknown", "None")), "")
        if spell:
            out.append(_row(spell, ex.name_of(src), "augment" if ex.is_augment(src) else "item", ex.gear_slots.get(src, ""),
                            _whole(amounts[1]), int(amounts[2]), None, _whole(amounts[0]), None, _spell_texts().get(spell, "")))
    for slot, entry in (run.stats.gear.slots or {}).items():
        item = data.items.get(entry.get("item")) or {}
        for buff in item.get("buffs") or ():
            name = str(buff.get("name") or "")
            known = data.itembuffs.get(name) or [{}]
            text = str(known[0].get("display_text") or "").replace("%v1", f"{buff.get('value1') or 0:g}")
            uses, cooldown = _from_text(text)
            if uses and not name.startswith("Extra"):
                out.append(_row(name, entry.get("item"), "item", slot, uses, None, cooldown, gives=text))
    return out


def _own_clickies(run) -> list:
    """Feats and tree elements of the build that are used: a spell-like ability, uses per rest, a stated cooldown, an action boost or
    a feat one activates (the last two can have neither figure: the data states none)."""
    from ddoengine import cache
    data, ctx, out = cache.load(), run.stats.ctx, []

    def add(name, origin, source, description, effects, activated=False):
        abilities = [e for e in effects or () if "SpellLikeAbility" in (e.get("types") or ())]
        uses, cooldown = _from_text(description)
        for e in abilities:
            amounts = list(e.get("amount") or ()) + [0, 0, 0, 0]          # [-, spell points, highest caster level, cooldown]
            spell = next((i for i in e.get("items") or () if i != "None"), name)
            wait = _whole(amounts[3]) or cooldown
            wait = wait if wait and wait >= COOLDOWN_MIN else None
            if wait or uses:
                out.append(_row(spell, source, origin, uses=uses, cooldown=wait, sp=_whole(amounts[1]),
                                gives=_spell_texts().get(spell) or description))
        cooldown = cooldown if cooldown and cooldown >= COOLDOWN_MIN else None
        if not abilities and (uses or cooldown or activated):
            out.append(_row(name, source, origin, uses=uses, cooldown=cooldown, gives=description))

    for name in sorted(ctx.feats or ()):
        feat = data.feats.get(name)
        if feat and not (name == "Uncanny Dodge" and "Improved Uncanny Dodge" in ctx.feats):
            text = str(feat.get("description") or "")
            add(name, "feat", name, text, feat.get("effects"), text.startswith("Activate ") and not name.startswith("Dismiss "))
    for tree, element, pick in sorted(ctx.enhancements or (), key=str):
        item = next((i for i in (data.trees.get(tree) or {}).get("items") or () if i.get("name") == element), None)
        if item is None:
            continue
        sel = next((s for s in item.get("selections") or () if pick and s.get("name") == pick), None) or {}
        said = pick.removeprefix("Action Boost: ") if pick and element.endswith("Action Boost") else pick
        add(f"{element}: {said}" if pick else element, "enhancement", tree,
            " ".join(filter(None, (sel.get("description"), item.get("description")))),
            list(item.get("effects") or ()) + list(sel.get("effects") or ()),
            _is_boost(sel.get("description") if sel else item.get("description")))
    return out


def clickies(run, ex) -> list:
    """``clickies``: what the worn gear, the feats and the tree elements give to be used, with the uses per rest and cooldown the data states."""
    out, seen = [], set()
    for row in _worn_clickies(run, ex) + _own_clickies(run):
        key = (row["name"], row["source"], row["slot"])
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out[:CLICKIES_MAX]
