#!/usr/bin/env python3
"""Write the stored gear sets and the "how the model works" data of web/data/ (docs/companion.md).

    .venv/bin/python tools/model_data.py            write the files and print their sizes
    .venv/bin/python tools/model_data.py --check    exit 1 when web/data/ differs from what the data gives

Owns ``web/data/gearsets-*.json`` and ``web/data/model-*.json`` only. Output is deterministic (no dates of the run, sorted keys).
Player-facing text is English; engine notes, internal ids and build titles never appear. Empty keys are left out of rows.

gearsets-index.json
    revision, game_update   the version stamps of the present model and data
    styles [{key, label, file, sets [{id, from "stored"|"search", kind "endgame"|"leveling", role, levels [lo, hi], current, aim}]}]
gearsets-<style>.json   {style, label, rows: [set]}
    id, from, kind, role, levels [lo, hi], aim, current (false = computed on an earlier model), revision, reference (classes and race of
    the build the set was fitted to), slots [{slot, item, ml, aug [names], placeholder 1 (a plain weapon, not a named item),
    source {q quest, p pack [names], r 1 raid, c 1 rare chest, s source class, d drop text}, swap {level, item},
    worth {pct, item, aug, changes [[stat, with, without]]} (search sets)}], filigrees [{n, pct}], artifact_filigrees [{n, pct}],
    sets [{name, pieces, bonuses [text]}], scores {damage_x, survival_x} (times a set of plain crafted items), flags [sentences],
    gear (the ``Gear`` value of docs/bench.md, ready to put on a build; placeholder weapons are left out of it)
    The "Adds a <colour> augment slot" choices of crafted items are left out of aug and gear (a flag says to add the slots);
    worth is left out of a piece when the other piece scored higher.
model-params.json
    groups [{key, label}], rows [{k "group.name", g, label, means, v, unit, range [low, high], ev "E"|"M"|"C"|"D", basis, src
    [{title, url}]}], hidden {group: how many internal parameters are left out}
model-corrections.json   rows [{subject, change, basis, on (false = the data no longer needs it)}]
model-notcounted.json    reasons {code: words}, rows [{kind, name, why, n (items or things that carry it), ex [examples]}], counts, note (what is not listed)
model-checks.json        sections [{key, title, verdict, text [..], table {head [..], rows [[..]]}}]
model-formulas.json      formulas [{key, title, about, steps [{out, text, expr}], symbols {name: {label, stat, param, depends, from}}}]
                         ``expr`` uses + - * / ** min max log2 and symbol names; ``stat`` is a key of the workbench ``stats``, ``param``
                         a key of model-params whose value is the symbol's value, ``depends`` a parameter the value is derived
                         with (never to be substituted for it), ``from`` says in words where another value comes from.
A file above about 60 KB gzip is split into ``<name>-2.json`` ...; the first then lists them under ``parts``.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ddoengine import actives, buildmodel, cache, consumables, corrections, damage, gear, gearsets, itemsources, leveling_par, leveling_score  # noqa: E402
from ddoengine import itemdamage, monsters, procs, reaper, scoring, survival, sustain, timeline  # noqa: E402
from ddoengine.damage.params import PARAM_RANGES as DAMAGE_RANGES  # noqa: E402
from ddoengine.spells import params as spell_params  # noqa: E402
from ddoengine.spells.tables import tables as spell_tables  # noqa: E402
from service.bench import gearview, texts  # noqa: E402

OUT_DIR = ROOT / "web" / "data"
LABELS_PATH = ROOT / "data" / "i18n" / "model-params.en.json"
LIMIT_GZIP = 60_000     # [D] bytes of one file
OWNED = ("gearsets-*.json", "model-*.json")

STYLES = {"bow": "Archery", "caster": "Spell caster", "caster-cold": "Cold caster", "crossbow": "Crossbow", "dc-caster": "Save-DC caster",
          "handwraps": "Unarmed (handwraps)", "healer": "Healer", "ki-caster": "Ki caster", "melee-snb": "Sword and board",
          "melee-swf": "Single-weapon melee", "melee-thf": "Two-handed melee", "melee-twf": "Two-weapon melee", "repeater": "Repeater",
          "tank": "Tank", "thrower": "Thrower", "warlock-eb": "Eldritch Blast warlock"}

AIMS = {"aoe": "Damage against groups, weighed with survival", "healer": "Healing, weighed with survival",
        "tank": "Staying alive and holding attention", "solo_reaper": "Playing alone on Reaper difficulty", "leveling": "Leveling"}

FLAG_TEXT = {
    "thin_band": "This level range has few named items to choose from.",
    "model_hot_spot": "The damage here is far above a hand-made set; treat it with caution.",
    "availability_D": "Where at least one of these items drops is not known with certainty.",
    "single_build_kit": "Only one build of this style was available as a reference.",
    "ki_unvalidated": "Ki damage has not been checked against game figures.",
    "rank_only": "For this style the damage model can only compare items, not put a value on the set.",
    "par_gear_mismatch": "The level score used here was set up with crafted gear, so its absolute level is rough.",
    "legendary_tier_unpriced": "A legendary set bonus of one of these items has a step the model cannot read; it counts nothing.",
    "ml35_set_unpriced": "An item of level 35 or more here has no set bonus the model can count.",
}

STAT_WORDS = {
    "str": "Strength", "dex": "Dexterity", "con": "Constitution", "int": "Intelligence", "wis": "Wisdom", "cha": "Charisma",
    "ac": "Armor Class", "prr": "PRR", "mrr": "MRR", "mrr_eff": "MRR", "hp": "Hit Points", "sp": "Spell Points",
    "sp_max": "Maximum Spell Points", "sp_cost_pct": "Spell point cost, percent", "dodge_eff": "Dodge", "max_dex_bonus": "Maximum Dexterity Bonus",
    "fortification": "Fortification", "incorporeality": "Incorporeality", "intimidate": "Intimidate", "unconscious_range": "Unconscious range",
    "fort_bypass": "Fortification Bypass", "doublestrike": "Doublestrike", "doubleshot": "Doubleshot", "melee_power": "Melee Power",
    "ranged_power": "Ranged Power", "sneak_dice": "Sneak Attack dice", "sneak_damage": "Sneak Attack damage",
    "imbue_dice": "Imbue dice", "dodge": "Dodge", "dodge_cap": "Dodge cap", "universal_spell_power": "Universal Spell Power",
    "weapon_main.attack_bonus": "Weapon attack bonus", "weapon_off.damage_bonus_flat": "Flat off-hand damage bonus",
    "weapon_off.damage_mod": "Ability bonus to off-hand damage",
    "crit_damage_bonus": "Critical damage bonus", "spell_penetration": "Spell Penetration", "healing_amp": "Healing Amplification",
    "repair_amp": "Repair Amplification", "save_fort": "Fortitude save", "save_ref": "Reflex save", "save_will": "Will save",
    "alacrity": "Attack speed", "alacrity_main": "Main-hand attack speed", "alacrity_swf": "Single-weapon attack speed",
    "alacrity_by_class.all": "Attack speed from class bonuses", "alacrity_by_class.ranged": "Ranged attack speed", "alacrity_by_class.melee": "Melee attack speed",
    "threat.melee": "Melee threat", "threat.ranged": "Ranged threat",
    "weapon_main.w": "Weapon damage multiplier [W]", "weapon_off.w": "Off-hand weapon damage multiplier [W]", "weapon_main.damage_bonus": "Weapon damage bonus",
    "weapon_main.damage_bonus_flat": "Flat weapon damage bonus", "weapon_main.damage_mod": "Ability bonus to weapon damage",
    "weapon_main.enchantment": "Weapon enhancement bonus", "weapon_main.crit_mult_1920": "Critical multiplier on 19 and 20",
    "weapon_off.attack_bonus": "Off-hand attack bonus", "weapon_off.damage_bonus": "Off-hand damage bonus",
    "weapon_off.enchantment": "Off-hand enhancement bonus", "weapon_off.crit_mult_1920": "Off-hand critical multiplier on 19 and 20",
}

#: stat keys with a target ("spell_power.Fire"): the words around the target's name
STAT_PATTERNS = {"energy_abs": "{} Absorption", "energy_res": "{} Resistance", "healing_amp_by_school": "{} Healing Amplification",
                 "metamagic_cost": "{} metamagic cost", "skill_totals": "{} skill", "skills": "{} skill", "spell_crit": "{} spell critical chance",
                 "spell_dc": "{} spell DC bonus", "spell_dc_total": "{} spell DC", "spell_power": "{} Spell Power"}


def _compact(row: dict) -> dict:
    return {k: v for k, v in row.items() if v not in (None, "", [], {}, False)}


def _dump(doc) -> bytes:
    return (json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def gzip_size(blob: bytes) -> int:
    """Compressed size of a file, as a server would send it."""
    return len(gzip.compress(blob, 6, mtime=0))


def _num(x, digits: int = 4):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return x
    v = round(float(x), digits)
    return int(v) if v == int(v) and abs(v) < 1e15 else v


def _json(path: str):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def _split(name: str, head: dict, key: str, rows: list) -> dict[str, bytes]:
    """``name.json`` (plus ``name-2.json`` ...) so that each file stays under the limit."""
    parts = 1
    while True:
        size = max(1, -(-len(rows) // parts))
        chunks = [rows[i:i + size] for i in range(0, len(rows), size)] or [[]]
        names = [f"{name}.json"] + [f"{name}-{i}.json" for i in range(2, len(chunks) + 1)]
        files = {}
        for i, (fname, chunk) in enumerate(zip(names, chunks)):
            doc = dict(head) if i == 0 else {}
            if i == 0 and len(names) > 1:
                doc["parts"] = names[1:]
            doc[key] = chunk
            files[fname] = _dump(doc)
        if all(gzip_size(b) <= LIMIT_GZIP for b in files.values()) or size == 1:
            return files
        parts += 1


def stat_word(key: str) -> str:
    """The words for a sheet stat key of a gear change; raises on a key that has none."""
    key = str(key)
    if key in STAT_WORDS:
        return STAT_WORDS[key]
    base, _, target = key.partition(".")
    if target and base in STAT_PATTERNS:
        return STAT_PATTERNS[base].format(target)
    raise ValueError(f"no words for the stat {key!r}. Fix: add it to STAT_WORDS or STAT_PATTERNS in tools/model_data.py.")


# --------------------------------------------------------------------------- gear sets

def revision() -> str:
    """The present ranking revision: the stamp a current set carries."""
    return gearsets.RANKING_REVISION


def gear_text(items: dict, filigrees: list, artifact: list) -> str:
    """Gear text (the engine's own format) of ``{slot: (item, [augments])}``."""
    out = []
    for slot in gearview.SLOTS:
        if slot in items:
            name, augments = items[slot]
            out.append("{" + name + "}")
            out += ["    {" + a + "}" for a in augments]
    out += ["<Filigree> {%s}" % f for f in filigrees] + ["<ArtifactFiligree> {%s}" % f for f in artifact]
    return "\n".join(out) + "\n"


EMPTY_GEAR = {"slots": {}, "weapon_filigrees": [], "artifact_filigrees": []}


_ADDS_SLOT = re.compile(r"^Adds an? \w+ augment slot$")
ADDED_SLOT_FLAG = ("Crafted items here use added augment slots: when you craft them, add a slot of the color of each augment "
                   "shown in an added slot.")


def _augments(names) -> list:
    """Augment names without the choices that only add a slot to a crafted item (they are not augments one puts in)."""
    return [a for a in names or () if not _ADDS_SLOT.match(a)]


def gear_value(items: dict, filigrees: list, artifact: list, level: int, data) -> dict:
    """The ``Gear`` of a stored set, read and checked by the workbench's own loader (raises on an unknown name)."""
    holder = types.SimpleNamespace(gear_text=gear_text(items, filigrees, artifact), level=level, raw={})
    view = gearview.read(holder, data, None)
    loose = [f"{a['text']} ({r['item_name']})" for r in view["records"] for a in r["augments"] if a["slot"] is None or a["def"] is None]
    if loose:
        raise ValueError(f"augments that fit no socket: {', '.join(loose)}. Fix: check the stored set against the data.")
    value = gearview.value_of(view)
    gearview.check(value, EMPTY_GEAR, data)
    wrong = [s for s, (name, _) in items.items() if (value["slots"].get(s) or {}).get("item") != name]
    if wrong:
        raise ValueError(f"the loader did not put the item of {', '.join(wrong)} in its slot. Fix: check the stored set against the data.")
    return value


def _placeholder(name: str) -> str | None:
    """Words for a stand-in weapon of a leveling set ("Leveling Great Sword +1"), None for a real item."""
    m = re.match(r"^Leveling (implement )?(.*?)(?: L\d+)?$", name)
    if not m:
        return None
    return f"Plain {m[2]}" + (" used to hold a spell implement" if m[1] else "")


def _added_slot_flags(value: dict) -> list:
    """The flag of a set that puts an augment in an added slot of a crafted item."""
    added = any(a and str(a["socket"]).startswith("Add Augment") for row in value["slots"].values() for a in row["augments"])
    return [ADDED_SLOT_FLAG] if added else []


def _source(name: str, data) -> dict:
    item = data.items.get(name) or {}
    rec = itemsources.source_of(name)
    text = texts.drop_place(item.get("drop_location"))
    alts = itemsources.item_alternatives(name, data.items)
    packs = [p for p in ([rec.get("pack")] if rec.get("pack") else []) if p]
    return _compact({"q": rec.get("quest"), "p": packs, "r": 1 if alts and all(a["raid"] for a in alts) else 0,
                     "c": 1 if text and itemsources.rare_only(text) else 0,
                     "s": None if rec.get("source") == "unknown" else rec.get("source"), "d": text})


def _set_bonuses(active: list, data) -> list:
    out = []
    for s in active:
        if not s.get("tiers"):
            continue
        lines = []
        for tier in (data.sets.get(s["set"]) or {}).get("tiers") or ():
            if tier.get("count") in s["tiers"]:
                for line in (tier.get("description") or "").split("\n"):
                    line = " ".join(line.split())
                    if line and line not in lines and not re.match(r"(?i)drops? (in|from)", line):
                        lines.append(line)
        out.append(_compact({"name": s["set"], "pieces": s.get("pieces"), "bonuses": lines}))
    return out


def reference_text(build_id: str | None) -> str | None:
    """Classes and race of the library build a set was fitted to (its title is not used)."""
    if not build_id:
        return None
    path = next(iter(sorted(buildmodel.BUILDS_DIR.glob(build_id + "*.json"))), None)
    if path is None:
        return None
    build = buildmodel.load(path)
    classes = " / ".join(f"{c} {n}" for c, n in sorted(build.class_levels.items(), key=lambda kv: (-kv[1], kv[0])))
    return ", ".join(x for x in (build.race, classes) if x)


def stored_set(style: str, key: str, s: dict, data) -> dict:
    """One row of a set of ``data/gearsets``."""
    items, slots, missing_gear = {}, [], False
    for slot in gearview.SLOTS:
        it = s["items"].get(slot)
        if not it:
            continue
        plain = _placeholder(it["item"])
        if plain is None:
            items[slot] = (it["item"], _augments(it["augments"]))
        else:
            missing_gear = True
        slots.append(_compact({"slot": slot, "item": plain or it["item"], "ml": it.get("min_level"), "aug": _augments(it.get("augments")),
                               "placeholder": 1 if plain else 0, "source": None if plain else _source(it["item"], data),
                               "swap": {"level": it["swap_at_ml"], "item": it.get("swap_to")} if it.get("swap_to") else None}))
    fil, afil = list(s.get("filigrees") or ()), list(s.get("artifact_filigrees") or ())
    scores = s.get("scores") or {}
    flags = [FLAG_TEXT[f] for f in s.get("flags") or ()]
    for note in s.get("notes") or ():
        if note.startswith("ehp_low"):
            flags.append("The search that made this set traded survival for damage on the character it was made on. "
                         "Your build's figures can move differently.")
        elif note.startswith("race_locked"):
            flags.append("Some items here can only be worn by the race the set was made for.")
    if missing_gear:
        flags.append("The weapon shown as plain is not a named item: pick any weapon of that kind.")
    lo, hi = s["band"]
    current = s.get("engine_version") == gearsets.engine_version()
    value = gear_value(items, fil, afil, lo, data)
    flags += _added_slot_flags(value)
    return _compact({
        "id": f"{style}-{s['kind']}-{key}-{lo}", "from": "stored", "kind": s["kind"], "role": s["role"], "levels": [lo, hi],
        "aim": "Leveling" if s["kind"] == "leveling" else "End game", "current": current or None,
        "revision": str(s.get("engine_version") or "").rsplit("|", 1)[-1], "reference": reference_text(s.get("reference_build")),
        "slots": slots, "filigrees": [{"n": f} for f in fil], "artifact_filigrees": [{"n": f} for f in afil],
        "sets": _set_bonuses(s.get("sets_active") or [], data),
        "scores": _compact({"damage_x": _num(scores.get("dps_rel"), 2), "survival_x": _num(scores.get("ehp_rel"), 2)}),
        "flags": sorted(set(flags)), "gear": value}) | {"current": current}


def _search_flags(result: dict) -> list:
    flags = []
    for w in result.get("warnings") or ():
        if "duplicate augments" in w:
            flags.append("A set bonus here counts two copies of one set augment on the same item; the game may not allow it.")
        elif "not proven" in w:
            flags.append("The search stopped on a time limit: another combination may do more.")
        elif "not validated" in w:
            flags.append("The damage model for this style has not been checked: use it to compare items only.")
        elif "skill grid missing" in w:
            flags.append("The reference build listed no skill ranks: the highest ranks were assumed.")
    for f in result.get("floors") or ():
        if f.get("evaluated") and not f.get("pass"):
            flags.append(f"{stat_word(f['stat'])} is {_num(f.get('value'), 0)}, below the usual minimum of {_num(f.get('min'), 0)}.")
    for c in result.get("caps") or ():
        if c.get("applies") and c.get("over") and c.get("direction") != "lower":      # a floor of negative threat is no news
            flags.append(f"{stat_word(c['stat'])} goes past its cap of {_num(c.get('cap'), 0)}.")
    return flags


def search_set(category: str, index: int, doc: dict, result: dict, data) -> dict:
    """One row of an exact search of ``data/rankings-gear``."""
    state = result["_state"]
    items = {slot: (v[0], _augments(v[1])) for slot, v in state["slots"].items()}
    slots = []
    for slot in gearview.SLOTS:
        if slot not in items:
            continue
        name, augments = items[slot]
        row = (result.get("slots") or {}).get(slot) or {}
        worth = None
        if row.get("delta_J") is not None and row["delta_J"] >= 0:
            other = row.get("runner_up") or {}
            worth = _compact({"pct": _num(100 * row["delta_J"], 1), "item": other.get("item"), "aug": _augments(other.get("augments")),
                              "changes": [[stat_word(m["stat"]), _num(m.get("best"), 1), _num(m.get("without"), 1)]
                                          for m in row.get("moves") or ()]})
        item = data.items.get(name) or {}
        slots.append(_compact({"slot": slot, "item": name, "ml": item.get("min_level"), "aug": augments, "source": _source(name, data),
                               "worth": worth}))
    values = {f["name"]: f.get("delta_J") for f in result.get("filigrees") or ()}

    def fils(names):
        return [_compact({"n": n, "pct": _num(100 * values[n], 1) if values.get(n) is not None and values[n] >= 0 else None}) for n in names]

    stamps = doc.get("stamps") or {}
    current = stamps.get("engine_version") == gearsets.engine_version()
    level = int(result["level"])
    engine = result["engine"]
    kind = "leveling" if doc["kind"] == "leveling" or category == "leveling" else "endgame"
    aim = AIMS.get(category, "Damage, with survival counting half")
    value = gear_value(items, state.get("fil") or [], state.get("afil") or [], level, data)
    row = _compact({
        "id": f"{engine}-search-{category.replace('_', '-')}-{level}-{index}", "from": "search", "kind": kind, "role": result.get("role"),
        "levels": [level, level], "aim": aim, "revision": str(stamps.get("engine_version") or "").rsplit("|", 1)[-1],
        "reference": reference_text(result.get("build_id")), "slots": slots,
        "filigrees": fils(state.get("fil") or []), "artifact_filigrees": fils(state.get("afil") or []),
        "sets": _set_bonuses(result.get("sets_active") or [], data), "flags": sorted(set(_search_flags(result) + _added_slot_flags(value))),
        "gear": value})
    row["current"] = current
    return row


def build_gearsets(data) -> dict[str, bytes]:
    """``gearsets-index.json`` and one file per style."""
    rows: dict[str, list] = {}
    for path in sorted((ROOT / "data" / "gearsets").glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        style = doc["engine"]
        sets = list(doc["sets"].items()) if "sets" in doc else [(s["role"], s) for s in doc["bands"]]
        rows.setdefault(style, []).extend(stored_set(style, key, s, data) for key, s in sets)
    for path in sorted((ROOT / "data" / "rankings-gear").glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        results = [b.get("result", b) for b in doc["bands"]] if "bands" in doc else [doc["result"]]
        for index, result in enumerate(results):
            sub = dict(doc, stamps=doc.get("stamps"))
            rows.setdefault(result["engine"], []).append(search_set(path.stem, index, sub, result, data))
    files: dict[str, bytes] = {}
    styles = []
    for style in sorted(rows):
        sets = sorted(rows[style], key=lambda r: (r["kind"] != "endgame", r["levels"][0], r["from"], r["id"]))
        label = STYLES.get(style, style.replace("-", " ").capitalize())
        files.update(_split(f"gearsets-{style}", {"style": style, "label": label}, "rows", sets))
        styles.append({"key": style, "label": label, "file": f"gearsets-{style}.json",
                       "sets": [_compact({k: r.get(k) for k in ("id", "from", "kind", "role", "levels", "aim")}) | {"current": r["current"]}
                                for r in sets]})
    files["gearsets-index.json"] = _dump({"revision": revision(), "game_update": _json("data/DATA-VERSION.json")["game_update"],
                                          "styles": styles})
    return files


# --------------------------------------------------------------------------- parameters

def _engine_params() -> dict:
    """``{group: {name: (default, evidence, note, range or None)}}`` of every model, from the engine."""
    out: dict = {}

    def add(group, name, default, level, note, rng=None):
        out.setdefault(group, {})[name] = (default, level, note, rng)

    for k, (v, lv, note) in damage.PARAMS.items():
        add("damage", k, v, lv, note, DAMAGE_RANGES.get(k))
    for k, (v, lv, note) in procs.PARAMS.items():
        add("procs", k, v, lv, note)
    for k, (v, lv, note) in spell_params.PARAMS.items():
        add("spells", k, v, str(lv).split("/")[0], note, spell_params.PARAM_RANGES.get(k))
    table = _json("data/actives/params.json")
    ranges: dict = {}
    for spec in actives.INTERVALS.values():
        if isinstance(spec.get("low"), (int, float, str)) and isinstance(spec.get("high"), (int, float, str)):
            ranges[spec["param"]] = (spec["low"], spec["high"])
    for k, v in {**actives.DEFAULT_PARAMS, **table.get("values", {})}.items():
        note = str(table.get("sources", {}).get(k, ""))
        m = re.search(r"\[([EMCD])\b", note)
        add("actives", k, v, m[1] if m else "D", note, ranges.get(k))
    for k, (v, lv, note) in timeline.PARAMS.items():
        add("timeline", k, v, lv, note, timeline.PARAM_RANGES.get(k))
    for k, v in survival.PARAMS.items():
        lv, note = survival.PARAMS_META.get(k, ("D", ""))
        add("survival", k, v, lv, note, survival.PARAM_RANGES.get(k) or survival.PARAM_CHOICES.get(k))
    for k, v in survival._BASE_PARAMS.items():
        add("survival_fit", k, v, survival.PARAM_LEVELS.get(k, "D"), "", survival.PARAM_RANGES.get(k))
    for k, (v, lv, note) in sustain.PARAMS.items():
        add("sustain", k, v, lv, note, sustain.PARAM_RANGES.get(k))
    for k, v in monsters.PARAMS.items():
        add("monsters", k, v, monsters.PARAM_LEVELS.get(k, "D"), monsters.PARAM_SOURCES.get(k, ""), monsters.PARAM_RANGES.get(k))
    for k, v in scoring.PARAMS.items():
        lv, note = scoring.PARAM_META.get(k, ("D", ""))
        add("scoring", k, v, lv, note, scoring.PARAM_RANGES.get(k))
    for k, v in leveling_score.PARAMS.items():
        lv, note = leveling_score.PARAM_META.get(k, ("D", ""))
        add("leveling", k, v, lv, note, leveling_score.PARAM_RANGES.get(k))
    for k, v in leveling_par.PARAMS.items():
        add("leveling_bars", k, v, leveling_par.PARAM_EVIDENCE.get(k, "D"), leveling_par.PARAM_SOURCES.get(k, ""),
            leveling_par.PARAM_RANGES.get(k))
    for name, table_, unit in (("damage_dealt_quests", reaper.DMG_QUEST, 100), ("damage_dealt_raids", reaper.DMG_RAID, 100),
                               ("damage_taken", reaper.TAKEN, 1), ("self_heal_combat", reaper.SELF_HEAL_COMBAT, 100),
                               ("heal_other", reaper.HEAL_OTHER, 100), ("crowd_control", reaper.CC, 100),
                               ("concealment_bypass", reaper.CONC_BYPASS, 1), ("incorporeal_bypass", reaper.INC_BYPASS, 1)):
        add("reaper", name, [_num(table_[s] * unit, 1) for s in reaper.SKULLS], "E", "src#wiki-Reaper_difficulty")
    return out


def _value(x, words: dict):
    """A parameter value as a player reads it."""
    if isinstance(x, bool):
        return "yes" if x else "no"
    if x is None:
        return "none"
    if isinstance(x, (int, float)):
        return words.get(str(_num(x)), _num(x))
    if isinstance(x, str):
        return words.get(x, x.replace("_", " "))
    if isinstance(x, dict):
        return ", ".join(f"{words.get(k, str(k).replace('_', ' '))}: {_value(v, words)}" for k, v in x.items()) or "none"
    items = [_value(v, words) for v in x]
    return items if all(isinstance(v, (int, float)) for v in items) else ", ".join(str(v) for v in items)


def _basis(level: str, note: str) -> str:
    kinds = []
    for words, pattern in (("DDO wiki", r"(?i)\bwiki\b|wiki-|ddowiki"), ("game data (DDO Builder)", r"(?i:\.xml\b)|XML|Builder|feats\.json|trees\.json"),
                           ("release notes", r"(?i)release.notes|update-notes|\bU[3-8]\d\b"), ("DDO Compendium", r"(?i)compendium"),
                           ("player reports", r"(?i)forum|player|parse|claim")):
        if re.search(pattern, note):
            kinds.append(words)
    listed = ", ".join(kinds)
    if level == "D":
        return "An assumption of the model" + (f", informed by: {listed}" if listed else "")
    return f"From: {listed}" if listed else "No public source recorded"


#: our own conventions and modelling switches: whatever the engine's note cites, they are assumptions of the model, not game rules
OWN_CONVENTIONS = frozenset({
    "damage.missing_weapon_plus", "spells.cap_bonus", "spells.sustained_window_s", "spells.wellspring_from_feat", "spells.tree_procs",
    "spells.tree_actives", "leveling_bars.score_center", "leveling_bars.cc_p_floor", "leveling_bars.cc_p_ceil",
    "leveling_bars.monster_ac_base", "scoring.dead_zone_lo_level", "scoring.dead_zone_hi_level"})


def shown_level(key: str, level: str, note: str) -> str:
    """The evidence a player is shown: D for our own conventions, and for an "exact" value with no recorded source."""
    if key in OWN_CONVENTIONS or (level == "E" and not _basis(level, note).startswith("From:")):
        return "D"
    return level


def _sources(note: str, public: dict) -> list:
    ids = re.findall(r"src#([A-Za-z0-9_-]+)", note)
    ids += ["wiki-" + w for w in re.findall(r"(?i)\bwiki[ :]+([A-Z][A-Za-z]+(?:_[A-Za-z]+)*)", note)]
    out = []
    for i in ids:
        i = i.rstrip("-_")
        if i in public and public[i] not in out:
            out.append(public[i])
    return out


def _public_sources() -> dict:
    out = {}
    for s in _json("data/sources.json")["sources"]:
        if s.get("url"):
            title = s["url"].rsplit("/", 1)[-1].replace("_", " ")
            title = f"DDO wiki: {title}" if s["kind"] == "wiki" else "Community document" if s["kind"] == "gdoc" else s.get("credit") or title
            out[s["id"]] = {"title": title, "url": s["url"]}
    return out


def build_params() -> dict[str, bytes]:
    """``model-params.json``: every labelled parameter with its value from the engine."""
    labels = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    engine, public = _engine_params(), _public_sources()
    rows, hidden = [], {}
    for group in labels["groups"]:
        known = labels["params"].get(group, {})
        left = set(labels["hidden"].get(group, ()))
        missing = sorted(set(engine[group]) - set(known) - left)
        stale = sorted((set(known) | left) - set(engine[group]))
        if missing or stale:
            raise ValueError(f"model-params.en.json, group {group}: not listed {missing}, no longer in the engine {stale}. "
                             "Fix: label or hide each new parameter and remove the stale ones.")
        if left:
            hidden[group] = len(left)
        for name, spec in known.items():
            label, unit, means = spec[:3]
            words = spec[3] if len(spec) > 3 else {}
            default, level, note, rng = engine[group][name]
            level = shown_level(f"{group}.{name}", level, note)
            rows.append(_compact({"k": f"{group}.{name}", "g": group, "label": label, "means": means, "unit": unit, "ev": level,
                                  "range": [_value(v, words) for v in rng] if rng else None, "basis": _basis(level, note),
                                  "src": _sources(note, public)}) | {"v": _value(default, words)})
    groups = [{"key": k, "label": v} for k, v in labels["groups"].items()]
    return _split("model-params", {"groups": groups, "hidden": hidden}, "rows", rows)


# --------------------------------------------------------------------------- corrections

_EVIDENCE_WORDS = {"frame-confirmed": "Seen on a video of the game", "family-inferred": "Inferred from the other pieces of the same family",
                   "tooltip": "From the in-game description", "release-notes": "From the official release notes"}
_FIELDS = {"bonus_type": "bonus type", "value1": "value"}


_TYPE_WORDS = {"WeaponAlacrityClass": "%s attack speed", "MaxCasterLevelSpell": "maximum caster level of one spell",
               "CasterLevelSpell": "caster level of one spell", "MaxCasterLevel": "%s maximum caster level"}


def _type_word(kind: str, items=None) -> str:
    word = _TYPE_WORDS.get(kind) or texts.EFFECT_WORDS.get(kind) or texts.humanise(kind)
    what = texts.joined([i for i in items or () if i != "All"])
    if "%s" in word:
        word = word.replace("%s", what).strip()
        for tail in (" with", " to"):
            word = word[:-len(tail)] if word.endswith(tail) else word
    elif what:
        word = f"{word} ({what})"
    word = " ".join(word.split())
    return word[:1].upper() + word[1:]


def correction_sentence(c: dict) -> tuple[str, str]:
    """``(subject, change)`` of one entry of ``data/data-corrections.json`` in words."""
    op = c["op"]
    names = texts.joined
    label = f"{c.get('set')}" + ("" if re.search(r"\bSet\b", str(c.get("set"))) else " set")
    if op == "fill_set_tiers":
        return label, "The game data describes this set in words only. Added: " + "; ".join(t["description"] for t in c["tiers"]) + "."
    if op == "add_set_tier":
        return label, f"Added the missing {c['tier']['count']}-piece bonus: {c['tier']['description'].rstrip('.')}."
    if op == "set_set_amount":
        return label, f"{_type_word(c['type'])} of the {c['count']}-piece bonus changed from {c['old']} to {c['new']}."
    if op == "set_augment_amount":
        return c["augment"], f"{_type_word(c['type'])} changed from {c['old']} to {c['new']}."
    if op == "split_augment_effect":
        return c["augment"], " ".join(f"{_type_word(t)} is {bonus}, not {c['bonus']}." for t, bonus in c["split"].items())
    if op == "set_augment_min_level":
        return c["augment"], f"Minimum level changed from {c['old']} to {c['new']}."
    if op == "set_itembuff_amount":
        return f"{c['template']} enchantment", f"{_type_word(c['type'])} changed from {c['old']} to {c['new']}."
    if op == "item_buff_exclude_items":
        return names(c["items"]), f"{c['buff']} no longer covers {names(c['exclude'])}."
    if op == "item_buff_field":
        return names(c["items"]), f"{texts.humanise(c['buff'])}: {_FIELDS.get(c['field'], c['field'])} changed from {c['old']} to {c['new']}."
    if op == "item_augment_slot":
        return c["item"], f"Augment slot changed from {c['old']} to {c['new']}."
    if op == "tree_item_effect_amount":
        return c["item"], f"{_type_word(c['type'], c.get('items'))} changed from {c['old']} to {c['new']}."
    if op == "tree_item_add_effect":
        e = c["effect"]
        return c["item"], f"Added +{e['amount'][0]} {e['bonus']} " + names(_type_word(t) for t in e["types"]) + "."
    if op == "tree_display_effect_amount":
        return f"{c['tree']} tree", f"\"{c['display']}\" was listed twice in the data: the extra copy no longer counts."
    if op == "tree_item_drop_duplicate_effect":
        return c["item"], f"{_type_word(c['type'], c.get('items'))} was listed twice; it counts once."
    if op == "tree_item_drop_effect_type":
        return c["item"], f"{_type_word(c['type'])} removed: the game does not give it."
    if op == "feat_effect_amount":
        return f"{c['feat']} feat", f"{_type_word(c['type'], c.get('items'))} changed from {c['old']} to {c['new']}."
    if op == "filigree_effect_to_rare":
        return c["filigree"], f"{_type_word(c['type'])} only comes with the rare version of the filigree."
    if op == "selection_effect_add_requirement":
        need = names(c["requirement"].get("item") or [])
        return f"{c['item']}: {c['selection']}", f"The {_type_word(c['type'])} bonus only applies while {need} is active."
    if op == "weapon_group_drop":
        return names(c["weapons"]), f"No longer counted as {c['group']} weapons when held as {c['while_in']} weapons."
    raise ValueError(f"unknown correction operation {op!r}. Fix: add its sentence to tools/model_data.py.")


def caster_caps(data) -> list:
    """``(spell, game data cap, model cap)`` of every spell whose maximum caster level the model replaces."""
    model = spell_tables()[0]
    out = []
    for name in sorted(model):
        old, new = (data.spells.get(name) or {}).get("max_caster_level"), model[name].get("max_cl")
        if old and new and old > 0 and old != new:
            out.append((name, _num(old), _num(new)))
    return out


def build_corrections(data) -> dict[str, bytes]:
    """``model-corrections.json``."""
    status = corrections.status(data)
    skipped = {s["id"] if isinstance(s, dict) else s for s in status.get("skipped") or ()}
    rows = []
    for c in corrections.load_corrections():
        subject, change = correction_sentence(c)
        rows.append({"subject": subject, "change": change, "basis": _EVIDENCE_WORDS[c["evidence"]], "on": c["id"] not in skipped})
    caps = caster_caps(data)
    if caps:
        rows.append({"subject": f"Maximum caster level of {len(caps)} spells",
                     "change": "The game data files give an older maximum caster level; the model uses the newer one (game data, then model): "
                     + "; ".join(f"{name} {old} to {new}" for name, old, new in caps) + ".",
                     "basis": "Update 81.4 release notes and the DDO Compendium pages of the spells", "on": True})
    return _split("model-corrections", {}, "rows", rows)


# --------------------------------------------------------------------------- not counted

REASONS = {
    "no_amount": "The game data names it but gives no amount the model can use.",
    "words_only": "Described in words only: nothing to compute.",
    "on_hit": "An effect on hit or on critical hit described in words, with no damage figure.",
    "grants": "Grants a spell or ability with charges, which the damage figures do not use.",
    "undefined": "The game data files do not define it.",
}
NOT_COUNTED_NOTE = ("Activated abilities of enhancement trees and destinies are not listed here: which of them the model counts cannot be "
                    "told reliably from the game data.")
_PROC_WORDS = re.compile(r"(?i)\bon (a )?(hit|vorpal|critical|attack|being|damage)|\bwhen (you )?(hit|attack|struck)")


def _priced_by_table(name: str) -> bool:
    """True for an effect the table of undescribed damages prices."""
    key = itemdamage.NAMES.get(name)
    return key is not None and itemdamage.EFFECTS[key]["dice"] is not None


def _priced_proc(rows: list) -> bool:
    return any(r.get("kind") == "damage" and r.get("quantified") is not False for r in rows)


def _enchantment_name(buff: dict, variant: dict | None) -> str:
    from tools.bench_catalogue import buff_text
    text = buff_text(dict(buff, value1=None, value2=None, bonus_type=""), variant)
    text = re.sub(r"%[a-z]\d|\(\s*\)", "", text)
    text = re.sub(r"\s+", " ", re.sub(r"(?<![A-Za-z])[+-]?(?=%|$)|%$", "", text)).strip(" :+-%")
    return text or texts.humanise(buff.get("name") or "")


def item_uncounted(item: dict, data) -> list:
    """``[(name, reason code)]`` of an item's enchantments that neither the sheet nor the damage of on-hit effects counts."""
    out = []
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
        if effects and (quantified or any("Weapon_Keen" in e.get("types", ()) for e in effects)):
            continue
        if _priced_proc(procs._buff_procs(b, variants, effects, "item", "main")):
            continue
        words = f"{(variant or {}).get('display_text') or ''} {(variant or {}).get('description') or ''} {b.get('description1') or ''}"
        code = ("undefined" if not variants else "no_amount" if effects else "on_hit" if _PROC_WORDS.search(words) else "words_only")
        out.append((_enchantment_name(b, variant), code))
    used = {(name, spec["spell"]) for specs in consumables.baseline()["clickies"].values() if isinstance(specs, list)
            for spec in specs for name in spec["items"]}       # charged items the leveling score does use
    for effect in item.get("effects") or ():
        kinds = effect.get("types") or []
        if "ItemClickie" in kinds or "SpellLikeAbility" in kinds:
            spells = [t for t in effect.get("items") or () if t and t not in ("Unknown", "None")]
            if any((item.get("name"), t) in used for t in spells):
                continue
            what = texts.joined(spells)
            out.append((f"{what or 'An ability'} (granted by the item)", "grants"))
    return out


def build_notcounted(data) -> dict[str, bytes]:
    """``model-notcounted.json``."""
    found: dict = {}

    def add(kind, name, code, carrier):
        found.setdefault((kind, name, code), set()).add(carrier)

    for name, item in data.items.items():
        if any(not s.startswith("Cosmetic") for s in item.get("slots") or ()):
            for what, code in item_uncounted(item, data):
                add("enchantment", what, code, name)
    for name, adef in data.augments.items():
        if adef.get("effects") or adef.get("set_bonuses") or adef.get("add_augment") or adef.get("grant_augment"):
            continue
        if not _priced_by_table(name) and not _priced_proc(procs.parse_text(name, adef.get("description") or "", "augment", "augment")):
            code = "on_hit" if _PROC_WORDS.search(adef.get("description") or "") else "words_only"
            add("augment", name, code, name)
    for name, fdef in data.filigrees.items():
        if not fdef.get("effects"):
            add("filigree", name, "words_only", name)
    holders: dict = {}
    for name, item in data.items.items():
        for s in item.get("set_bonuses") or ():
            holders.setdefault(s, set()).add(name)
    for name, sdef in data.sets.items():
        for tier in sdef.get("tiers") or ():
            text = tier.get("description") or ""
            if tier.get("effects") or _priced_proc(procs.parse_text(name, text, "set", "set")):
                continue
            code = "on_hit" if _PROC_WORDS.search(text) else "words_only"
            for carrier in holders.get(name) or {name}:
                add("set bonus", f"{name} ({tier.get('count')} pieces)", code, carrier)
    rows = [{"kind": kind, "name": name, "why": code, "n": len(c), "ex": [x for x in sorted(c) if x != name][:3]}
            for (kind, name, code), c in found.items()]
    rows.sort(key=lambda r: (r["kind"], -r["n"], r["name"], r["why"]))
    counts: dict = {}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    return _split("model-notcounted", {"reasons": REASONS, "counts": counts, "note": NOT_COUNTED_NOTE}, "rows", [_compact(r) for r in rows])


# --------------------------------------------------------------------------- checks

# id -> (source value the sentence was written from, what was checked, result in words)
_LEVELING_CHECKS = {
    "V1": ("AUC 0.667 on 6 positives and 3 negatives (18 pairs, 40 needed)", "Comfort while leveling: builds players call good against builds they call bad",
           "6 good and 3 poor builds: about two pairs in three in the expected order. Too few builds to conclude."),
    "V2": ("8 of 8 exact", "Level at which Magical Ambush arrives", "8 of 8 at the exact level."),
    "V3": ("difference 0.019, no threshold", "Dip in the middle levels around level 20", "Reported only; no pass mark was set."),
    "V4": ("3 of 3 concordant, Spearman 0.8, no threshold", "Order of power against one author's own ranking",
           "3 of 3 pairs in the same order; one author only."),
    "V5": ("feats 2 of 34, class 34 of 34, abilities 34 of 34", "Level-by-level plan against a published plan",
           "Classes and ability scores matched at 34 of 34 levels, feats at only 2 of 34."),
    "V6": ("8 of 10 within one level (8 testable)", "Levels where power jumps, against what players report",
           "8 of 10 within one level."),
}


def build_checks() -> dict[str, bytes]:
    """``model-checks.json``: the published comparison data, weak results included."""
    public = _json("validation/public/validation.json")
    sm, ra = public["survivability_match"], public["rank_agreement"]
    groups = {"hp": "Hit Points", "ac": "Armor Class", "saves": "Saving throws"}
    sheet_rows = [[label, sm["groups"][k]["k"], sm["groups"][k]["m"], f"{100 * sm['groups'][k]['rate']:.1f}%"] for k, label in groups.items()]
    q = sm["by_quality"]
    cover = ra["band_coverage"]
    skull = cover["demonstrated_units_incl_calibration"]
    sections = [{
        "key": "sheet", "title": "Character sheet against the game", "verdict": "weak",
        "text": [f"Hit Points, Armor Class and saving throws were compared with character sheets read from videos of the game. "
                 f"{sm['overall']['k']} of {sm['overall']['m']} values matched within the tolerance.",
                 f"Many of these characters were rebuilt with their real gear missing, and the cause of each difference was not isolated: "
                 f"{q['partial']['k']} of {q['partial']['m']} matched where the build was partly known, {q['skeleton']['k']} of "
                 f"{q['skeleton']['m']} where only its outline was.",
                 "The figure says how often the sheet shown here equals the sheet in the game, and today that is rarely for these characters."],
        "table": {"head": ["Value", "Matched", "Compared", "Share"], "rows": sheet_rows}},
        {"key": "skull", "title": "Reaper skull held alone", "verdict": "limited",
         "text": [f"For {skull['inside_band']} of {skull['units']} players who showed what they can do, the model's figure is within "
                  f"{cover['tolerance_skulls']} skulls of their claim. {cover['clean_units']['inside_band']} of "
                  f"{cover['clean_units']['units']} of those were not used to set the model.",
                  "A margin of 3 skulls on a scale of 10 is wide, and there are very few players.",
                  "A formal test of whether the model ranks builds in the same order as players has not been run: it needs at least 8 "
                  "independent players and only 3 are available."]}]
    scale = _json("data/calibration/dps-scale.json")["groups"]
    fam = _json("data/calibration/family-dps-factors.json")
    compared: dict = {}                       # styles pooled on the same posted figures are one comparison, so one row
    for key, label in STYLES.items():
        f = fam["families"].get(key)
        if f and f.get("n_parses") and f.get("model_ref") and f.get("parse_median") and f.get("factor") != 1.0:
            row = (f["n_parses"], f"{f['factor']:.1f}", f"{f['factor_lo']:.1f} to {f['factor_hi']:.1f}")
            compared.setdefault((f.get("parse_label"), row), []).append(label)
    family_rows = []
    for (_, row), labels in compared.items():
        name = labels[0] if len(labels) == 1 else f"{', '.join(labels)} (all together)"
        family_rows.append([name, *row])
    words = {"melee": "Melee", "ranged": "Ranged", "spell": "Spells"}
    group_rows = [[words[k], v["n_units_all"], f"{v['residual_factor_all_units']:.1f}"] for k, v in sorted(scale.items())]
    sections.append({
        "key": "damage", "title": "Estimated DPS against figures players posted", "verdict": "weak",
        "text": ["The estimated DPS is far from the damage players report. It is for comparing versions of a build under the same "
                 "assumptions, not for predicting what a combat log will show.",
                 "The first table compares figures posted by players with builds the model could price: a factor of 4 means the posted "
                 "figures are about four times the model's. No correction is applied to any figure.",
                 f"These comparisons were made on an earlier version of the model ({fam['date']}); it has changed since.",
                 "On order rather than size: spell casters came out in much the same order as posted figures on 6 characters; across all "
                 "styles together, on 8 characters, the order hardly agreed."],
        "table": {"head": ["Style", "Posted figures", "Posted / model", "Spread"], "rows": family_rows},
        "table2": {"head": ["Kind", "Characters", "Posted / model"], "rows": group_rows}})
    values = {t["id"]: t for t in public["v_tests"]}
    level_rows = []
    for key, (expected, what, result) in _LEVELING_CHECKS.items():
        if values[key]["value"] != expected:
            raise ValueError(f"leveling check {key} changed in validation/public/validation.json. Fix: reword it in tools/model_data.py.")
        level_rows.append([what, result])
    sections.append({"key": "leveling", "title": "Leveling", "verdict": "mixed",
                     "text": ["Small tests on the level-by-level figures. None of them shows that the leveling score ranks builds as players do."],
                     "table": {"head": ["What was checked", "Result"], "rows": level_rows}})
    if public["rule_check"]["status"] == "not_run":
        sections.append({"key": "rules", "title": "Rule checking", "verdict": "not done",
                         "text": ["The rule checker has not been tested for missed errors or false alarms."]})
    from ddoengine import survival
    published = {a["id"]: a for a in _json("data/anchors.json")["builds"]}
    used = [published[a["id"]] for a in survival.DEFAULT_ANCHORS]          # the anchors the engine really fits the threshold on
    old = all(a.get("era") == "pre-81.4" for a in used)
    if len(used) != 1 or not old or not used[0].get("engine", "").startswith("melee"):
        raise ValueError("survival.DEFAULT_ANCHORS changed. Fix: reword the sentence on the Reaper threshold in tools/model_data.py.")
    sections.append({"key": "fit", "title": "What was set from player reports", "verdict": "limited",
                     "text": ["The Reaper skull threshold was set from one published melee build whose author states the skull it holds, written before Update 81.4."]})
    return {"model-checks.json": _dump({"sections": sections})}


# --------------------------------------------------------------------------- formulas

def _sym(label: str, stat: str | None = None, param: str | None = None, source: str | None = None,
         depends: str | None = None) -> dict:
    """``param``: the parameter whose value IS the symbol's value; ``depends``: a parameter the symbol is derived with."""
    return _compact({"label": label, "stat": stat, "param": param, "from": source, "depends": depends})


def _formula(key: str, title: str, about: str, steps: list, symbols: dict) -> dict:
    return {"key": key, "title": title, "about": about, "steps": [{"out": o, "text": t, "expr": e} for o, t, e in steps], "symbols": symbols}


def formulas() -> list:
    """The formulas of the main figures; tests evaluate each on a real build against the engine."""
    target = "the situation you picked (the target)"
    return [
        _formula("weapon_hit", "Average damage of one weapon swing", "Twenty die faces: misses, ordinary hits, critical threats. "
                 "For a target with an Armor Class; the two highest faces (19 and 20) may have a larger multiplier.",
                 [("base", "Weapon dice and flat bonus before Power", "(n * (s + 1) / 2 + bd) * W + bonus"),
                  ("normal", "An ordinary hit", "base * (1 + power / 100) * (1 + phys / 100)"),
                  ("critical", "The amount that the multiplier enlarges on a critical hit",
                   "((n * (s + 1) / 2 + bd) * W + crit_bonus) * (1 + power / 100) * (1 + phys / 100) + seeker"),
                  ("top", "Critical faces among 19 and 20", "min(2, faces)"),
                  ("others", "Other critical faces", "max(0, faces - 2)"),
                  ("plain", "Ordinary faces that beat the Armor Class", "max(0, min(plain_hits, 19 - faces))"),
                  ("chance", "Chance a threat becomes a critical hit", "confirm * fort_pass"),
                  ("hit", "Average damage per swing, misses counted as zero",
                   "plain / 20 * normal + others / 20 * (chance * critical * mult + (1 - chance) * normal) "
                   "+ top / 20 * (chance * critical * mult_top + (1 - chance) * normal)")],
                 {"n": _sym("Number of weapon dice", source="the weapon"), "s": _sym("Size of the weapon die", source="the weapon"),
                  "bd": _sym("Flat bonus printed inside the dice", depends="damage.dice_bonus_in_w", source="the weapon"),
                  "W": _sym("Weapon damage multiplier [W]", stat="weapon_dice"),
                  "bonus": _sym("Weapon damage bonus", stat="damage_bonus"),
                  "crit_bonus": _sym("Weapon damage bonus on a critical hit", stat="damage_bonus", source="the same, unless the weapon states another"),
                  "power": _sym("Melee Power or Ranged Power", stat="melee_power"),
                  "phys": _sym("Percentage physical damage bonus", source="the sheet"), "seeker": _sym("Seeker", stat="seeker"),
                  "faces": _sym("Critical threat faces out of 20", stat="crit_faces"), "mult": _sym("Critical multiplier", stat="crit_mult"),
                  "mult_top": _sym("Critical multiplier on 19 and 20", source="the weapon and its bonuses"),
                  "plain_hits": _sym("Faces below the threat range that hit", stat="attack_bonus", source=target),
                  "confirm": _sym("Chance the confirmation roll succeeds", stat="attack_bonus", source=target),
                  "fort_pass": _sym("Share of crits that get past Fortification", stat="fort_bypass", source=target)}),
        _formula("attack_rate", "Attacks per minute", "The game's base rate for the fighting style, raised by attack speed.",
                 [("apm", "Attacks per minute", "base_rate * (1 + speed / 100)")],
                 {"base_rate": _sym("Base attacks per minute of the style and base attack bonus", depends="damage.ranged_apm",
                                    source="the game's attack rate table (melee) or an assumed rate (ranged)"),
                  "speed": _sym("Attack speed bonus", stat="alacrity")}),
        _formula("doublestrike", "Doublestrike and hits per minute", "Doublestrike or Doubleshot above 200% counts for half.",
                 [("counted", "Value that counts, in percent", "min(rating, 200) + 0.5 * max(0, rating - 200)"),
                  ("hits", "Hits per minute of the main hand", "apm * (1 + counted / 100) * shots"),
                  ("from_extra", "Share of weapon damage that comes from the extra hits", "(counted / 100) / (1 + counted / 100)")],
                 {"rating": _sym("Doublestrike or Doubleshot", stat="doublestrike", depends="damage.ds_model"),
                  "apm": _sym("Attacks per minute", source="Attacks per minute"),
                  "shots": _sym("Shots per attack (2 with Dual Shooter)", depends="damage.dual_shooter_shots", source="the style")}),
        _formula("weapon_dps", "Weapon damage per second", "Both hands, after the target's defences.",
                 [("dps", "Weapon damage per second", "(hits * hit + off_hits * off_hit) * kept / 60 * chain + bash")],
                 {"hits": _sym("Main-hand hits per minute", source="Doublestrike and hits per minute"),
                  "hit": _sym("Damage per main-hand swing", source="Average damage of one weapon swing"),
                  "off_hits": _sym("Off-hand hits per minute", depends="damage.offhand_ds_mode", source="two-weapon builds only"),
                  "off_hit": _sym("Damage per off-hand swing", depends="damage.offhand_stat_factor", source="two-weapon builds only"),
                  "kept": _sym("Share of damage that gets through the target's defences", source=target),
                  "chain": _sym("Attack chain bonus", param="damage.cycle_bonus"),
                  "bash": _sym("Shield bash damage per second", depends="damage.bash_chance", source="sword and board builds only")}),
        _formula("sneak", "Sneak attack damage per second", "Sneak dice never crit and are reduced by physical defences.",
                 [("one", "Damage of one sneak attack", "(dice * die + flat) * (1 + 1.5 * max(mp, rp) / 100)"),
                  ("dps", "Sneak damage per second", "one * active * gate * kept * total_hits / 60 * chain * landed")],
                 {"dice": _sym("Sneak Attack dice", stat="sneak_dice"), "die": _sym("Average of one die", param="damage.sneak_die"),
                  "flat": _sym("Sneak Attack flat damage", stat="sneak_damage"), "mp": _sym("Melee Power", stat="melee_power"),
                  "rp": _sym("Ranged Power", stat="ranged_power"), "active": _sym("Time sneak attack is active", param="damage.sneak_frac"),
                  "gate": _sym("Share not stopped by Fortification or range", depends="damage.sneak_fort_rule", source=target),
                  "kept": _sym("Share of damage that gets through physical defences", source=target),
                  "total_hits": _sym("Hits per minute, both hands", source="Doublestrike and hits per minute"),
                  "chain": _sym("Attack chain bonus", param="damage.cycle_bonus"),
                  "landed": _sym("Share of swings that hit", source=target)}),
        _formula("imbue", "Imbue damage per hit", "An imbue adds dice to every hit; imbue dice multiply how many are rolled.",
                 [("per_hit", "Damage added to one hit",
                   "(n * (s + 1) / 2 + flat) * (1 + dice) * (1 + pct * power / 10000) * weight")],
                 {"n": _sym("Dice of the imbue", source="the imbue"), "s": _sym("Die size of the imbue", source="the imbue"),
                  "flat": _sym("Flat bonus of the imbue", source="the imbue"), "dice": _sym("Imbue dice", stat="imbue_dice"),
                  "pct": _sym("Percentage of Power the imbue scales with", source="the imbue"),
                  "power": _sym("Power or Spell Power it scales with", stat="melee_power", source="the imbue"),
                  "weight": _sym("Share of hits it applies to", source="the imbue")}),
        _formula("spell_cast", "Damage of one spell cast", "One spell of one damage type; a spell of two types is the sum of the two.",
                 [("crit", "Average critical multiplier", "1 + min(1, chance / 100) * fort_pass * (1 + bonus / 100)"),
                  ("damage", "Damage of one cast",
                   "base * hits * (1 + (sp + meta) / 100) * crit * defence * world * debuff * save * touch * resist * extra")],
                 {"base": _sym("Base damage of one projectile at your caster level", source="the spell"),
                  "hits": _sym("Projectiles per cast", source="the spell"),
                  "sp": _sym("Spell Power of the damage type", stat="spell_power.Fire"),
                  "meta": _sym("Spell power from metamagics", depends="damage.metamagic_sp", source="the metamagics used"),
                  "chance": _sym("Spell critical chance", stat="spell_crit.Fire"),
                  "bonus": _sym("Spell critical damage", stat="spell_crit_damage.Fire"),
                  "fort_pass": _sym("Share of spell crits past Fortification", depends="spells.crit_applies_to_fort", source=target),
                  "defence": _sym("Share kept after magical resistance", source=target),
                  "world": _sym("Vulnerability and Reaper multiplier", source=target),
                  "debuff": _sym("Debuff multiplier", param="spells.debuff_mult"),
                  "save": _sym("Share kept after saving throws", depends="spells.save_chance_default", source=target),
                  "touch": _sym("Chance a touch spell hits", depends="spells.touch_ac_frac", source=target),
                  "resist": _sym("Chance to get past Spell Resistance", stat="spell_penetration", source=target),
                  "extra": _sym("Multiplier specific to the spell", source="the sheet")}),
        _formula("relative", "Relative index", "The build's estimated damage against a fixed reference of the same style, priced the same way.",
                 [("ratio", "Times the reference", "build / reference"), ("index", "Index", "place * ratio")],
                 {"build": _sym("Estimated damage of the build", source="the damage figures above"),
                  "reference": _sym("Estimated damage of the style's reference", source="the model's reference build of the style"),
                  "place": _sym("Weight of the style, a judgement of where it usually stands", source="the model")}),
        _formula("chance_to_be_hit", "Chance to be hit", "Armor Class first, then Dodge and concealment as separate chances to avoid.",
                 [("by_ac", "Chance an attack gets past Armor Class", "min(high, max(low, (attack + 10.5) / (2 * ac)))"),
                  ("dodge_p", "Chance to dodge", "min(0.95, dodge / 100)"),
                  ("conceal_p", "Chance from concealment after Reaper", "max(0, conceal - conceal_cut) / 100"),
                  ("incorp_p", "Chance from incorporeality after Reaper", "max(0, incorp - incorp_cut) / 100"),
                  ("avoid", "Chance to avoid", "1 - (1 - dodge_p) * (1 - conceal_p) * (1 - incorp_p)"),
                  ("hit", "Chance a swing lands", "by_ac * (1 - avoid)")],
                 {"attack": _sym("Enemy attack bonus", depends="survival.atk_per_cr", source=target),
                  "ac": _sym("Armor Class", stat="ac"), "low": _sym("Lowest chance", depends="survival.hit_bounds", source="the model"),
                  "high": _sym("Highest chance", depends="survival.hit_bounds", source="the model"), "dodge": _sym("Dodge", stat="dodge"),
                  "conceal": _sym("Concealment", stat="concealment"), "conceal_cut": _sym("Reaper concealment bypass", depends="reaper.concealment_bypass", source="the skull"),
                  "incorp": _sym("Incorporeality", stat="incorporeality"), "incorp_cut": _sym("Reaper incorporeality bypass", depends="reaper.incorporeal_bypass", source="the skull")}),
        _formula("effective_hp", "Effective hit points", "How much raw enemy damage you can take before falling, on average.",
                 [("crit", "Average effect of enemy critical hits",
                   "min(cap, 1 + p_crit * (1 - min(1, max(0, (fort - fort_bypass) / 100))) * (mult - 1))"),
                  ("per_hit", "Damage of one physical hit that lands",
                   "max(smallest, max(0, raw - flat) * 100 / (100 + prr) * crit * (1 - percent / 100))"),
                  ("physical", "Physical effective hit points", "pool * raw / (hit_chance * per_hit)"),
                  ("magical", "Magical effective hit points", "pool * raw / max(smallest, raw * 100 / (100 + mrr))")],
                 {"cap": _sym("Largest enemy critical factor", param="survival.crit_cap"),
                  "p_crit": _sym("Enemy critical chance", param="survival.p_crit"),
                  "mult": _sym("Enemy critical multiplier", param="survival.mult_crit"),
                  "fort": _sym("Fortification", stat="fortification"), "fort_bypass": _sym("Enemy Fortification bypass", depends="survival.bypass_mob", source=target),
                  "raw": _sym("Enemy hit after the Reaper multiplier", depends="reaper.damage_taken", source=target),
                  "flat": _sym("Damage Reduction", source="the sheet"), "prr": _sym("PRR", stat="prr"),
                  "percent": _sym("Percentage damage reduction", source="the sheet"), "smallest": _sym("Smallest damage", param="survival.min_tick"),
                  "pool": _sym("Hit points, temporary hit points and the room below zero before death", stat="hp"),
                  "hit_chance": _sym("Chance a swing lands", source="Chance to be hit"), "mrr": _sym("MRR", stat="mrr")}),
        _formula("leveling_score", "Score of one level", "Each criterion scores 70 at the reference; weak criteria weigh more than strong ones.",
                 [("term", "Part of one criterion (added up over all of them)", "weight * (score / 100) ** p"),
                  ("mix", "Weighted mean", "100 * total ** (1 / p)"),
                  ("gate", "Survival gate", "floor + (1 - floor) * max(0, min(1, survival / gate_ref))"),
                  ("final", "Score of the level", "mix * gate")],
                 {"weight": _sym("Weight of the criterion for your role", source="the role"),
                  "score": _sym("Score of the criterion, 0 to 100", depends="leveling_bars.score_slope", source="compared with the level's reference"),
                  "p": _sym("Balance between strong and weak points", param="leveling.power_mean_p"),
                  "total": _sym("Sum of the parts", source="the step above"),
                  "floor": _sym("Share kept with no survival", param="leveling.gate_floor"),
                  "survival": _sym("Survival score", source="the survival criterion of the level"),
                  "gate_ref": _sym("Survival score needed for full credit", param="leveling.gate_ref")}),
    ]


def build_formulas() -> dict[str, bytes]:
    """``model-formulas.json``."""
    return {"model-formulas.json": _dump({"formulas": formulas()})}


# --------------------------------------------------------------------------- files

def build_files(data=None) -> dict[str, bytes]:
    """``{file name: bytes}`` of everything this tool writes."""
    data = gear._load_data(data if data is not None else cache.load())
    files: dict[str, bytes] = {}
    for part in (build_gearsets(data), build_params(), build_corrections(data), build_notcounted(data), build_checks(), build_formulas()):
        files.update(part)
    return files


def differences(files: dict[str, bytes], out: Path) -> list[str]:
    """Names that are missing, stale or extra in ``out`` (only the files this tool owns)."""
    present = {p.name for pattern in OWNED for p in out.glob(pattern)} if out.is_dir() else set()
    bad = [n for n, blob in files.items() if n not in present or (out / n).read_bytes() != blob]
    return sorted(set(bad) | (present - set(files)))


def write(files: dict[str, bytes], out: Path) -> None:
    """Write the files and remove the owned ones that are no longer produced."""
    out.mkdir(parents=True, exist_ok=True)
    for pattern in OWNED:
        for old in out.glob(pattern):
            if old.name not in files:
                old.unlink()
    for name, blob in files.items():
        (out / name).write_bytes(blob)


def main(argv=None) -> int:
    """Command line: write or check the files."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 when the files differ")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    args = ap.parse_args(argv)
    files = build_files()
    if args.check:
        bad = differences(files, args.out)
        if bad:
            print(f"error {len(bad)} file(s) differ in {args.out}: {', '.join(bad[:8])}\nFix: run tools/model_data.py.", file=sys.stderr)
            return 1
        print(f"ok {len(files)} files up to date")
        return 0
    write(files, args.out)
    for name in sorted(files):
        print(f"{name:40s} {len(files[name]):>9d} B  gzip {gzip_size(files[name]):>7d} B")
    print(f"total {sum(map(len, files.values()))} B, gzip {sum(map(gzip_size, files.values()))} B, {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
