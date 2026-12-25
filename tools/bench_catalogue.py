#!/usr/bin/env python3
"""Write web/data/: the game data the workbench page searches without the server (docs/bench.md, "Static data").

    .venv/bin/python tools/bench_catalogue.py            write web/data/ and print the sizes
    .venv/bin/python tools/bench_catalogue.py --check    exit 1 when web/data/ differs from what the data gives

The source is the engine's own loader (``gear._load_data``: corrections and extra items included). Output is deterministic.

Files: ``meta.json``, ``items-<group>[-<part>].json`` (at most about 60 KB gzip each), ``augments.json``, ``choices.json``, ``filigrees.json``, ``sets.json``,
``bonuses.json``.
Every file is ``{"rows": [...]}`` except meta.json. Keys that are empty or false are left out.

meta.json
    ddobuilder_sha, game_update, counts {items, augments, filigrees, sets}
    groups     {group: {slots: [..], files: [{file, rows, lv: [lowest, highest minimum level]}]}}  (highest levels first)
    types      {weapon or shield type: group}       a weapon slot takes many groups: load the files of the wanted types only (the
               limit holds per group, all the groups of Weapon1 together are several times larger)
    slots      {slot: [group, ..]}                  which groups a slot takes items from
    added_sockets {slot: [socket type, ..]}         sockets DDO Builder adds to every item of the slot
    stats      {stat key: label}                    the keys used in ``f``

item row
    n name, l minimum level, s [slots], e [effect lines], u [indexes of lines the model does not count],
    x one list per socket of k's own entries: indexes in choices.json of what that socket offers (absent when none does),
    k sockets: "Blue", or {t: type, c: [choices the item itself offers]},  t [set names],
    w weapon {t type, d dice, x [W] multiplier, c threat range and multiplier ("19-20 x3"), h handedness},
    a armour or shield {t type, ac, dex maximum dexterity bonus, sh shield bonus},
    m 1 minor artifact, v 1 takes a sentient gem, mt material (weapons, shields, armour),
    o drop source {q quest, p pack, r 1 raid only, c 1 rare chest only, s source class, f confidence E|M|C|D, d the game's drop text},
    f {stat key: largest amount}   counted bonuses only, for filtering (1 when the bonus has no single amount)
augment row: n, l, k [socket types it fits], e, u, t, o {d}, f, ch {lv: [levels], v: [values]} when the value depends on a level;
             lv and v have the same length, v[i] applies from level lv[i] (the highest lv not above the level). When the game data names
             no levels, lv is 1, 2, ... and the level is the minimum level of the item holding the augment (the build's level when the
             item has none or lets the player set it). f takes the largest value up to the level cap
  g [socket types the augment adds to the item]
choices.json row (what a socket of an item offers by itself; referred to by index): n, l, e, u, t, g, ch
filigree row: n, t, e, u, r [rare effect lines], f, fr (rare stat keys)
set row: n, tiers [{c pieces, e [lines], u}], fil 1 when it is a filigree set
bonuses.json: {stats [stat keys], types [bonus types, "" when the game names none], items [[item name, then one triple per bonus of
             f and its type: index in stats, index in types, largest amount]]}. Read by page /data when a bonus type is asked for.
"""
from __future__ import annotations

import argparse
import ast
import gzip
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ddoengine import effects as effects_mod, gear, itemsources, leveling_score, procs  # noqa: E402
from service.bench import texts  # noqa: E402

OUT_DIR = ROOT / "web" / "data"
LIMIT_GZIP = 60_000          # [D] bytes of one items file, the contract's "about 60 KB"
LEVEL_CAP = leveling_score.LEVEL_CAP
#: the engine's modules that turn effects into figures; an effect type none of them names changes nothing
_READERS = ("stats", "damage", "spells", "effects.py", "procs.py", "survival.py", "sustain.py", "reaper.py", "actives.py", "ki.py", "wear.py")
#: named there, but not as a bonus of worn gear: a weapon field of the same name, and granted abilities
_NOT_READ = frozenset({"DRBypass", "ItemClickie", "SpellLikeAbility", "NotModeled"})
_DROPS = re.compile(r"^\s*Drops? (?:in|from)\s*:\s*", re.I | re.M)
_ABILITIES = {"Strength": "str", "Dexterity": "dex", "Constitution": "con", "Intelligence": "int", "Wisdom": "wis", "Charisma": "cha"}
_SAVES = {"Fortitude": "save_fort", "Reflex": "save_ref", "Will": "save_will"}
#: effect type -> stat key of the sheet (the names the engine's ``stats`` use, so the page filters and reads the same words)
_STAT_OF = {
    "Doublestrike": "doublestrike", "Doubleshot": "doubleshot", "MeleePower": "melee_power", "RangedPower": "ranged_power",
    "PRR": "prr", "MRR": "mrr", "DodgeBonus": "dodge", "ACBonus": "ac", "NaturalArmor": "ac", "Fortification": "fortification",
    "FortificationBypass": "fort_bypass", "UniversalSpellPower": "universal_spell_power", "SpellCriticalDamage": "spell_crit_damage",
    "HealingAmplification": "healing_amp", "NegativeHealingAmplification": "negative_healing_amp", "RepairAmplification": "repair_amp",
    "FalseLife": "hp", "Hitpoints": "hp", "HitpointsPercent": "hp_percent", "SpellPoints": "sp", "SneakAttackDamage": "sneak_damage",
    "SneakAttackAttack": "sneak_attack", "Weapon_Attack": "attack", "Weapon_Damage": "damage", "Weapon_AttackAndDamage": "attack_and_damage",
    "Weapon_AttackAndDamageCritical": "seeker", "Weapon_Enchantment": "weapon_enhancement", "EnchantArmor": "armor_enhancement",
    "ShieldEnchantment": "shield_enhancement", "SpellPenetrationBonus": "spell_penetration", "TacticalDC": "tactical_dc",
    "Displacement": "concealment", "Incorporeality": "incorporeality", "Weapon_Alacrity": "alacrity", "WeaponAlacrityClass": "alacrity",
    "MovementSpeed": "movement_speed", "WeaponOtherDamageBonus": "damage_dice", "WeaponOtherDamageBonusCritical": "critical_damage_dice",
    "Weapon_BaseDamage": "weapon_dice", "Weapon_Keen": "keen", "DR": "dr", "SaveBonus": "save", "SpellResistance": "spell_resistance",
}
#: effect types whose target (``items``) is part of the key
_PER_TARGET = {"SpellPower": "spell_power", "SpellLore": "spell_crit", "SpellDC": "spell_dc", "SkillBonus": "skill",
               "EnergyResistance": "energy_res", "EnergyAbsorbance": "energy_abs", "Immunity": "immunity",
               "CasterLevel": "caster_level", "MaxCasterLevel": "max_caster_level"}
_LABELS = {"str": "Strength", "dex": "Dexterity", "con": "Constitution", "int": "Intelligence", "wis": "Wisdom", "cha": "Charisma",
           "prr": "Physical Sheltering", "mrr": "Magical Sheltering", "ac": "Armor Class", "hp": "Hit Points", "sp": "Spell Points",
           "hp_percent": "Hit Points (%)", "dr": "Damage Reduction", "save_fort": "Fortitude save", "save_ref": "Reflex save",
           "save_will": "Will save", "fort_bypass": "Fortification Bypass", "healing_amp": "Healing Amplification",
           "energy_res": "Resistance", "energy_abs": "Absorption", "spell_crit": "Spell critical chance", "spell_dc": "Spell DC"}

_ONE_HANDED = {"Axes": ("Battle Axe", "Dwarven Axe", "Hand Axe"),
               "Swords": ("Longsword", "Shortsword", "Bastard Sword", "Khopesh", "Scimitar", "Rapier"),
               "Daggers and light blades": ("Dagger", "Kukri", "Sickle", "Kama"),
               "Blunt": ("Club", "Light Mace", "Heavy Mace", "Morningstar", "Warhammer", "Light Hammer"),
               "Picks": ("Light Pick", "Heavy Pick")}
_FAMILIES = {t: fam for fam, types in _ONE_HANDED.items() for t in types}
_FAMILIES.update({"Great Axe": "Great axes", "Great Sword": "Great swords and falchions", "Falchion": "Great swords and falchions",
                  "Great Club": "Great clubs and mauls", "Maul": "Great clubs and mauls", "Quarterstaff": "Quarterstaves",
                  "Handwraps": "Handwraps", "Collar": "Druid collars", "Longbow": "Bows", "Shortbow": "Bows",
                  "Great Crossbow": "Crossbows", "Light Crossbow": "Crossbows", "Heavy Crossbow": "Crossbows",
                  "Repeating Light Crossbow": "Repeating crossbows", "Repeating Heavy Crossbow": "Repeating crossbows",
                  "Dart": "Thrown weapons", "Shuriken": "Thrown weapons", "Throwing Axe": "Thrown weapons",
                  "Throwing Dagger": "Thrown weapons", "Throwing Hammer": "Thrown weapons",
                  "Buckler": "Shields", "Small Shield": "Shields", "Large Shield": "Shields", "Tower Shield": "Shields",
                  "Orb": "Orbs and rune arms", "Rune Arm": "Orbs and rune arms", "RuneArm": "Orbs and rune arms"})
_TWO_HANDED = {"Great Axe", "Great Sword", "Falchion", "Great Club", "Maul", "Quarterstaff"}
_RANGED_GROUPS = {"Bows", "Crossbows", "Repeating crossbows", "Thrown weapons"}


# --------------------------------------------------------------------------- what the engine reads

@lru_cache(maxsize=1)
def read_types() -> frozenset:
    """The effect types the engine reads: the names its figure modules write, and the types its sheet exports."""
    root = ROOT / "ddoengine"
    paths = [p for name in _READERS for p in (sorted((root / name).glob("*.py")) if (root / name).is_dir() else [root / name])]
    names = {node.value for p in paths for node in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
             if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    return frozenset(names | set(effects_mod.EXPORTED_EFFECT_TYPES)) - _NOT_READ


def is_read(effects) -> bool:
    """True when at least one of ``effects`` is of a type the engine reads."""
    return any(t in read_types() for e in effects or () for t in e.get("types") or ())


# --------------------------------------------------------------------------- effect lines

def _plain(text: str) -> str:
    """Drop text and descriptions without the markup and the double-encoded bytes some game records carry (names are never touched)."""
    return texts.game_text(text)


def _number(value) -> str:
    return str(int(value)) if float(value) == int(value) else str(round(float(value), 2))


def _spaced(name: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).replace("_", " ").strip()


def buff_text(buff: dict, variant: dict | None) -> str:
    """The game's own name of one item enchantment, with its numbers: "Insightful Strength +13", "Doublestrike 16%"."""
    head = ((variant or {}).get("display_text") or "").split(":")[0].strip()
    name = buff.get("name") or ""
    if not head or len(head) > 60:
        head = _spaced(name)
        if buff.get("value1") is not None:
            head += " %v1"
    bonus = buff.get("bonus_type") or ""
    if bonus in ((variant or {}).get("ignore"), "Enhancement", "Equipment", "Weapon Enchantment") or bonus == buff.get("item"):
        bonus = ""
    types = {t for e in (variant or {}).get("effects", ()) for t in e.get("types", ())}
    values = {"%v1": buff.get("value1"), "%v2": buff.get("value2")}
    for key, value in values.items():
        text = "" if value is None else _number(value)
        if text and (head.startswith(key) or (types & {"AbilityBonus", "SkillBonus"} and head.endswith(key))) and value > 0:
            text = "+" + text
        head = head.replace(key + "%", text + "%" if text else "").replace(key, text)
    numeral = str(buff.get("description1") or "")                  # "Wizardry VI": the numeral is not always the item
    item = str(buff.get("item") or (numeral if gear._NUMERAL_ITEM_RE.fullmatch(numeral) else ""))
    head = head.replace("%b1", bonus).replace("%i1", item).replace("%i2", str(buff.get("item2") or ""))
    head = head.replace("%d1", str(buff.get("description1") or ""))
    head = re.sub(r"\++(?=[+-])", "", head)
    return re.sub(r"\s+", " ", head).strip().rstrip("+").strip()


def with_amounts(text: str, effects: list, template: str = "", buff: dict | None = None) -> str:
    """``text`` followed by each amount of ``effects`` it does not show yet ("Wizardry VI +250", "Speed 28% (Alacrity 13%)")."""
    buff = buff or {}
    percent = {abs(buff[f"value{i}"]) for i in (1, 2) if buff.get(f"value{i}") is not None and f"%v{i}%" in template}
    shown = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}
    bare = not shown
    for effect in effects:
        amounts = effect.get("amount") or []
        if len(amounts) != 1 or effect.get("atype") not in ("", "Simple") or not amounts[0] or abs(amounts[0]) in shown:
            continue
        value = amounts[0]
        shown.add(abs(value))
        if abs(value) in percent or effect.get("percent"):
            number = f"{_number(value)}%"
        else:
            number = f"{'+' if value > 0 else ''}{_number(value)}"
        if bare:
            text, bare = f"{text} {number}", False
            continue
        keys: dict = {}
        stat_keys([dict(effect, reqs=None)], keys, every=True)
        label = " and ".join(dict.fromkeys(stat_label(k) for k in sorted(keys))) or _spaced(" and ".join(effect.get("types") or ()))
        text = f"{text} ({label} {number})"
    return text


def stat_keys(effects, out: dict, every: bool = False) -> None:
    """Add to ``out`` the filter keys of ``effects`` with the largest amount seen for each; ``every`` keeps the types the engine does not read."""
    for effect in effects:
        if effect.get("reqs"):
            continue                                   # a conditional bonus is not offered as a filter value
        amounts = effect.get("amount") or []
        value = amounts[0] if len(amounts) == 1 and effect.get("atype") == "Simple" else None
        targets = [t for t in effect.get("items") or () if t and t not in ("Unknown", "None")]
        for kind in effect.get("types") or ():
            if not every and kind not in read_types():
                continue
            if kind == "AbilityBonus":
                keys = [_ABILITIES[t] for t in (_ABILITIES if "All" in targets else targets) if t in _ABILITIES]
            elif kind == "SaveBonus":
                keys = [_SAVES[t] for t in (_SAVES if "All" in targets else targets) if t in _SAVES] or ["save"]
            elif kind in _PER_TARGET:
                keys = [f"{_PER_TARGET[kind]}:{t}" for t in targets]
            elif kind in _STAT_OF:
                keys = [_STAT_OF[kind]]
            else:
                continue
            for key in keys:
                if key not in out or (value is not None and (out[key] is None or value > out[key])):
                    out[key] = value


def stat_label(key: str) -> str:
    """The words for a filter key."""
    base, _, target = key.partition(":")
    label = _LABELS.get(base) or base.replace("_", " ").title()
    if not target:
        return label
    return f"{target} {label}" if base in ("energy_res", "energy_abs") else f"{label}: {target}"


def _compact(row: dict) -> dict:
    return {k: v for k, v in row.items() if v not in (None, "", [], {}, False)}


def _clean_values(stats: dict) -> dict:
    return {k: (1 if v is None else int(v) if float(v) == int(v) else round(float(v), 2)) for k, v in sorted(stats.items())}


def _priced_proc(rows: list) -> bool:
    return any(r.get("kind") == "damage" and r.get("quantified") is not False for r in rows)


def _typed(effects, out: dict) -> None:
    """Add to ``out`` the largest amount seen for each (filter key, bonus type) of ``effects``."""
    for effect in effects:
        keys: dict = {}
        stat_keys([effect], keys)
        for key, value in keys.items():
            pair = (key, effect.get("bonus") or "")
            if pair not in out or (value is not None and (out[pair] is None or value > out[pair])):
                out[pair] = value


def _item_lines(item: dict, data, typed: dict | None = None) -> tuple[list, list, dict]:
    """``(lines, indexes not counted, filter stats)`` of an item's own enchantments."""
    lines, unseen, stats = [], [], {}
    typed = {} if typed is None else typed
    buffs = item.get("buffs") or []
    totals: dict = {}
    for b in buffs:
        totals[b.get("name")] = totals.get(b.get("name"), 0) + 1
    seen: dict = {}
    slot = (item.get("slots") or [None])[0]
    for b in buffs:
        name = b.get("name")
        occurrence = seen.get(name, 0)
        seen[name] = occurrence + 1
        variants = data.itembuffs.get(name)
        variant = gear._pick_variant(variants, b, occurrence, totals[name]) if variants else None
        effects, quantified = gear.resolve_buff(b, variants, slot, occurrence, totals[name], data.bonustypes)
        # a Keen effect counts by being there (the engine reads no amount from it), the others need their number
        counted = is_read(effects) and (quantified or any("Weapon_Keen" in e.get("types", ()) for e in effects))
        if counted:
            stat_keys(effects, stats)
            _typed(effects, typed)
        else:
            counted = _priced_proc(procs._buff_procs(b, variants, effects, "item", "main"))
        text = with_amounts(buff_text(b, variant), effects, (variant or {}).get("display_text") or "", b)
        if not counted:
            unseen.append(len(lines))
        lines.append(text)
    for effect in item.get("effects") or ():
        targets = ", ".join(t for t in effect.get("items") or () if t and t not in ("Unknown", "None"))
        types = effect.get("types") or []
        if "ItemClickie" in types or "SpellLikeAbility" in types:
            unseen.append(len(lines))
            lines.append(f"Grants the spell: {targets}" if targets else "Grants an ability")
            continue
        keys: dict = {}
        stat_keys([effect], keys, every=True)
        if not is_read([effect]):
            unseen.append(len(lines))
        if not keys:
            lines.append(with_amounts(effect.get("display") or _spaced(" and ".join(types)), [effect]))
            continue
        stat_keys([effect], stats)
        _typed([effect], typed)
        amounts = effect.get("amount") or []
        number = f" {_number(amounts[0])}" if len(amounts) == 1 else ""
        bonus = effect.get("bonus") or ""
        lines.append(f"{bonus} {' and '.join(stat_label(k) for k in sorted(keys))}{number}".strip())
    return lines, unseen, stats


def _description_lines(text: str) -> tuple[list[str], str]:
    """``(effect lines, drop text)`` of a description of the game data."""
    parts = _DROPS.split(_plain(text), maxsplit=1)
    lines = [ln.strip() for ln in parts[0].split("\n") if ln.strip()]
    drops = " ".join(parts[1].split()) if len(parts) > 1 else ""
    return lines, drops


# --------------------------------------------------------------------------- rows

def _group_of(item: dict) -> str | None:
    slots = item.get("slots") or []
    real = [s for s in slots if not s.startswith("Cosmetic")]
    if not real:
        return None
    if any(s.startswith("Weapon") for s in real):
        weapon = (item.get("weapon") or {}).get("type") or ""
        return _FAMILIES.get(weapon, "Other off-hand and weapons")
    return real[0]


def _weapon(item: dict, group: str) -> dict | None:
    w = item.get("weapon")
    if not w:
        return None
    dice = w.get("damage_dice") or {}
    out = {"t": w.get("type")}
    if dice.get("n"):
        out["d"] = f"{dice['n']}d{dice['s']}" + (f"+{dice['bonus']}" if dice.get("bonus") else "")
        out["x"] = w.get("w")
    low = w.get("crit_low")
    if low:
        out["c"] = (f"{low}-20" if low < 20 else "20") + f" x{w.get('crit_mult')}"
    out["h"] = ("ranged" if group in _RANGED_GROUPS else None if group in ("Shields", "Orbs and rune arms")
                else "two-handed" if w.get("type") in _TWO_HANDED else "one-handed")
    return _compact(out)


def _armor(item: dict) -> dict | None:
    a = item.get("armor")
    if not a:
        return None
    return _compact({"t": a.get("type"), "ac": a.get("armor_bonus"), "dex": a.get("max_dex"), "sh": a.get("shield_bonus")})


def _source(name: str, item: dict, data) -> dict:
    rec = itemsources.source_of(name)
    text = texts.drop_place(item.get("drop_location"))
    alts = itemsources.item_alternatives(name, data.items)
    return _compact({"q": rec.get("quest"), "p": rec.get("pack"), "r": 1 if alts and all(a["raid"] for a in alts) else 0,
                     "c": 1 if text and itemsources.rare_only(text) else 0,
                     "s": None if rec.get("source") == "unknown" else rec.get("source"), "f": rec.get("confidence"), "d": text})


def item_row(name: str, item: dict, data, table: dict | None = None, typed: dict | None = None) -> dict:
    """One catalogue row of an item (keys in the module docstring)."""
    group = _group_of(item)
    lines, unseen, stats = _item_lines(item, data, typed)
    sockets = []
    for socket in item.get("augment_slots") or ():
        choices = [c.get("name") for c in socket.get("augments") or () if c.get("name")]
        sockets.append({"t": socket["type"].strip(), "c": choices} if choices else socket["type"].strip())
    held = bool(item.get("weapon") or item.get("armor"))
    refs = own_choices(item, data, table) if table is not None else []
    material = item.get("material")
    return _compact({
        "x": refs if any(refs) else None,
        "n": name, "l": item.get("min_level") or 0, "s": [s for s in item.get("slots") or () if not s.startswith("Cosmetic")],
        "e": lines, "u": unseen, "k": sockets, "t": list(item.get("set_bonuses") or ()), "w": _weapon(item, group or ""), "a": _armor(item),
        "m": 1 if item.get("minor_artifact") else 0, "v": 1 if item.get("accepts_sentience") else 0,
        "mt": material if held and material and material != "Category:No Material items" else None,
        "o": _source(name, item, data), "f": _clean_values(stats)})


def augment_row(name: str, adef: dict, data) -> dict:
    """One catalogue row of an augment."""
    lines, drops = _description_lines(adef.get("effect_description") or adef.get("description") or "")
    values = adef.get("level_values") or []
    choose = bool(adef.get("choose_level") and values)
    effects = adef.get("effects") or []
    counted = bool(is_read(effects) or adef.get("set_bonuses") or adef.get("add_augment") or adef.get("grant_augment"))
    if not counted:
        counted = _priced_proc(procs.parse_text(name, adef.get("description") or "", "augment", "augment"))
    stats: dict = {}
    lines = lines or [name]
    choice = None
    if not choose:
        stat_keys(effects, stats)
    else:
        levels = list(adef.get("levels") or range(1, len(values) + 1))
        pairs = [(lv, int(v) if float(v) == int(v) else v) for lv, v in zip(levels, values)]
        choice = {"lv": [lv for lv, _ in pairs], "v": [v for _, v in pairs]}
        reachable = [v for lv, v in pairs if lv <= LEVEL_CAP]
        if reachable:
            stat_keys([dict(e, amount=[max(reachable)], atype="Simple") for e in effects], stats)
        if not any(re.search(r"\d", line) for line in lines):
            low, high = _number(min(choice["v"])), _number(max(choice["v"]))
            lines = [lines[0] if low == high else f"{lines[0]} ({low} to {high} by level)", *lines[1:]]
            if low == high and not re.search(r"\d", lines[0]):
                lines[0] = f"{lines[0]} {low}"
    return _compact({
        "n": name, "l": adef.get("min_level") or 0, "k": [t.strip() for t in adef.get("type") or ()], "e": lines,
        "u": [] if counted else list(range(len(lines))), "t": list(adef.get("set_bonuses") or ()), "o": _compact({"d": drops}),
        "f": _clean_values(stats), "ch": choice, "g": gear._grants(adef)})


def _unwrapped(lines: list) -> list:
    """Description lines with the hard wraps of the game data joined back into sentences."""
    out: list = []
    for line in lines:
        if out and not out[-1].endswith((".", "!", ":")) and (line[:1].islower() or out[-1].endswith(",")):
            out[-1] = f"{out[-1]} {line}"
        else:
            out.append(line)
    return out


def own_choices(item: dict, data, table: dict) -> list:
    """One list per socket of ``item``: the indexes in ``table`` (record -> index, filled here) of the choices the item itself offers."""
    out = []
    for socket in item.get("augment_slots") or ():
        mine = []
        for choice in socket.get("augments") or ():
            if not choice.get("name"):
                continue
            row = augment_row(choice["name"], choice, data)
            row = {k: v for k, v in row.items() if k in ("n", "l", "e", "u", "t", "g", "ch")}
            row["e"] = _unwrapped(row["e"]) if not row.get("u") else [" ".join(row["e"])]
            if row.get("u"):
                row["u"] = [0]
            key = json.dumps(row, sort_keys=True, ensure_ascii=False)
            mine.append(table.setdefault(key, len(table)))
        out.append(mine)
    return out


def filigree_row(name: str, fdef: dict) -> dict:
    """One catalogue row of a sentient filigree (its rare effects apart)."""
    lines, rare = [], []
    for line in (fdef.get("description") or "").split("\n"):
        line = line.strip()
        if line.lower().startswith("rare:"):
            rare.append(line[5:].strip())
        elif line:
            lines.append(line)
    stats, rare_stats = {}, {}
    stat_keys(fdef.get("effects") or (), stats)
    stat_keys([dict(e, rare=False) for e in fdef.get("rare_effects") or ()], rare_stats)
    sets = fdef.get("sets") or ([fdef["set"]] if fdef.get("set") else [])
    return _compact({"n": name, "t": list(sets), "e": lines, "u": [] if is_read(fdef.get("effects")) else list(range(len(lines))), "r": rare,
                     "f": _clean_values(stats), "fr": _clean_values(rare_stats)})


def set_row(name: str, sdef: dict) -> dict:
    """One catalogue row of a set bonus with its tiers in words."""
    tiers: dict = {}
    for tier in sdef.get("tiers") or ():
        lines, _ = _description_lines(tier.get("description") or "")
        row = tiers.setdefault(tier.get("count"), {"c": tier.get("count"), "e": [], "u": []})
        counted = is_read(tier.get("effects")) or _priced_proc(procs.parse_text(name, tier.get("description") or "", "set", "set"))
        for line in lines:
            if not counted:
                row["u"].append(len(row["e"]))
            row["e"].append(line)
    return _compact({"n": name, "tiers": [_compact(tiers[c]) for c in sorted(tiers)],
                     "fil": 1 if "filigree" in str(sdef.get("source") or "").lower() else 0})


# --------------------------------------------------------------------------- files

def _dump(doc) -> bytes:
    return (json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def gzip_size(blob: bytes) -> int:
    """Compressed size of a file, as a server would send it."""
    return len(gzip.compress(blob, 6, mtime=0))


def _split(rows: list) -> list[list]:
    """``rows`` (highest minimum level first) cut into the fewest even parts whose file stays under the limit."""
    parts = max(1, gzip_size(_dump({"rows": rows})) // LIMIT_GZIP + 1)
    while True:
        size = -(-len(rows) // parts)
        chunks = [rows[i:i + size] for i in range(0, len(rows), size)]
        if all(gzip_size(_dump({"rows": c})) <= LIMIT_GZIP for c in chunks):
            return chunks
        parts += 1


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def build_catalogue(data=None) -> dict[str, bytes]:
    """``{file name: bytes}`` of web/data/, from the engine's loaded data."""
    data = gear._load_data(data)
    groups: dict[str, list] = {}
    choices: dict = {}
    typed: dict = {}
    for name in sorted(data.items):
        item = data.items[name]
        group = _group_of(item)
        if group:
            groups.setdefault(group, []).append(item_row(name, item, data, choices, typed.setdefault(name, {})))
    files: dict[str, bytes] = {}
    meta_groups, slots, keys = {}, {}, set()
    for group in sorted(groups):
        rows = sorted(groups[group], key=lambda r: (-r.get("l", 0), r["n"]))
        chunks = _split(rows)
        listed = []
        for index, chunk in enumerate(chunks):
            fname = f"items-{_slug(group)}" + (f"-{index + 1}" if len(chunks) > 1 else "") + ".json"
            files[fname] = _dump({"rows": chunk})
            listed.append({"file": fname, "rows": len(chunk), "lv": [chunk[-1].get("l", 0), chunk[0].get("l", 0)]})
        taken = sorted({s for r in rows for s in r.get("s", ())})
        meta_groups[group] = {"slots": taken, "files": listed}
        for slot in taken:
            for real in gear.PHYSICAL_SLOTS.get(slot, [slot]):
                slots.setdefault(real, []).append(group)
    files["bonuses.json"] = _dump(bonus_table(typed))
    augments = [augment_row(n, data.augments[n], data) for n in sorted(data.augments)]
    filigrees = [filigree_row(n, data.filigrees[n]) for n in sorted(data.filigrees)]
    sets = [set_row(n, data.sets[n]) for n in sorted(data.sets)]
    files["augments.json"] = _dump({"rows": augments})
    files["choices.json"] = _dump({"rows": [json.loads(key) for key in choices]})
    files["filigrees.json"] = _dump({"rows": filigrees})
    files["sets.json"] = _dump({"rows": sets})
    types = {r["w"]["t"]: group for group, rows in groups.items() for r in rows if r.get("w", {}).get("t")}
    for row in [r for rows in groups.values() for r in rows] + augments + filigrees:
        keys.update(row.get("f", ()))
        keys.update(row.get("fr", ()))
    added = {}
    for slot, socket in gear.REAPER_SLOT.items():
        for real in gear.PHYSICAL_SLOTS.get(slot, [slot]):
            added[real] = [socket, *gear.DYNAMIC_SLOTS]
    added["Weapon1"] = ["Reaper Weapon", *gear.DYNAMIC_SLOTS]
    added["Weapon2"] = ["Reaper Weapon", "Reaper Shield", *gear.DYNAMIC_SLOTS]
    version = json.loads((ROOT / "data" / "DATA-VERSION.json").read_text(encoding="utf-8"))
    files["meta.json"] = _dump({
        "ddobuilder_sha": version["ddobuilder_sha"], "game_update": version["game_update"],
        "counts": {"items": sum(len(r) for r in groups.values()), "augments": len(augments), "filigrees": len(filigrees), "sets": len(sets)},
        "groups": meta_groups, "types": types, "slots": slots, "added_sockets": added, "stats": {k: stat_label(k) for k in sorted(keys)}})
    return files


def bonus_table(typed: dict) -> dict:
    """bonuses.json from ``{item name: {(filter key, bonus type): amount}}``."""
    stats = sorted({k for found in typed.values() for k, _ in found})
    types = sorted({t for found in typed.values() for _, t in found})
    at, kind = {k: i for i, k in enumerate(stats)}, {t: i for i, t in enumerate(types)}
    rows = []
    for name, found in sorted(typed.items()):
        if found:
            row = [name]
            for (key, bonus), value in sorted(found.items()):
                row += [at[key], kind[bonus], _clean_values({key: value})[key]]
            rows.append(row)
    return {"stats": stats, "types": types, "items": rows}


def _own(out: Path) -> set[str]:
    """The catalogue's files present in ``out``: other tools write their own files in web/data/, which are never read nor removed here."""
    return {p.name for pattern in ("meta.json", "augments.json", "choices.json", "filigrees.json", "sets.json", "bonuses.json", "items-*.json") for p in out.glob(pattern)}


def differences(files: dict[str, bytes], out: Path) -> list[str]:
    """Names that are missing, stale or extra in ``out`` compared with ``files``."""
    present = _own(out)
    bad = [n for n, blob in files.items() if n not in present or (out / n).read_bytes() != blob]
    return sorted(set(bad) | (present - set(files)))


def write(files: dict[str, bytes], out: Path) -> None:
    """Write the catalogue and remove its files of ``out`` that are no longer part of it."""
    out.mkdir(parents=True, exist_ok=True)
    for name in _own(out) - set(files):
        (out / name).unlink()
    for name, blob in files.items():
        (out / name).write_bytes(blob)


def main(argv=None) -> int:
    """Command line: write or check web/data/."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 when the files differ")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    args = ap.parse_args(argv)
    files = build_catalogue()
    if args.check:
        bad = differences(files, args.out)
        if bad:
            print(f"error {len(bad)} file(s) differ in {args.out}: {', '.join(bad[:8])}\nFix: run tools/bench_catalogue.py and commit the result.",
                  file=sys.stderr)
            return 1
        print(f"ok {len(files)} files up to date")
        return 0
    write(files, args.out)
    for name in sorted(files):
        print(f"{name:45s} {len(files[name]):>9d} B  gzip {gzip_size(files[name]):>7d} B")
    print(f"total {sum(map(len, files.values()))} B, gzip {sum(map(gzip_size, files.values()))} B, {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
