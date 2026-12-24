#!/usr/bin/env python3
"""Generator of ``data/sustain/sources.json`` from the engine cache (DATAOPS-2).

    python3 tools/dataops/make_sustain.py             write data/sustain/sources.json
    python3 tools/dataops/make_sustain.py --check     exit 1 when the file on disk differs from what the cache gives
    python3 tools/dataops/make_sustain.py --stdout    print the table, write nothing

The table has two parts:

* ``spells``: the heal spell table, derived from ``data/cache/spells.json`` and ``data/cache/classes.json`` (Builder Spells.xml and
  Classes). Per spell: school, dice (the dice of the cache without the damage/power/block bookkeeping), ``mass`` (the name ends with
  ", Mass"), ``spell_power_share`` (0.5 for Heal and Heal, Mass, else 1.0). Per class that has the spell in ``level_by_class``:
  ``slot_level`` (magnitude: the Builder writes a spontaneous Cleric cure as a negative level), ``first_class_level`` (the first class
  level whose spell-slot row has a slot of that spell level), ``cost`` (``cost_by_class``; when the cache has none for that class it is
  estimated as 5 x slot level and ``cost_ev`` is "D"), ``max_cl`` (``max_cl_by_class``, else the spell's ``max_caster_level``).
  The list of spells is the constant ``HEAL_SPELLS``: adding a spell is a decision, not a cache change.
* everything else (potions, heal classes, spell-power and healing-amplification rules, defaults): hypotheses and sourced rules kept in
  this file as ``STATIC`` (evidence D unless the entry says E). Change them here, never in the JSON.

The cache is read as plain JSON, read-only: this tool never imports ``ddoengine.cache`` and never rebuilds anything.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "sustain" / "sources.json"
CACHE = ROOT / "data" / "cache"

VERSION = 1
DATE = "2026-11-17"     # date the table was last frozen on purpose; bump it by hand when the table changes
DOC = "Data for ddoengine/sustain.py (round 7 WP7). Heal spell table frozen from the cache (Builder Spells.xml and Classes: dice, slot level, first class level, SP cost, max caster level; evidence E). A cost marked cost_ev D is missing in the cache for that class and is estimated as 5 x slot level (Mass Cure Light 5 x 5 = 25 and Cure Critical 4 x 5 = 20 are the only checks, so the estimate stays flagged). Everything outside the spell table is a hypothesis (D) and carries a range in sustain.PARAM_RANGES; no value here was fitted to a claim."
HEAL_SPELLS = ("Cure Light Wounds", "Cure Moderate Wounds", "Cure Serious Wounds", "Cure Critical Wounds",
               "Cure Light Wounds, Mass", "Cure Moderate Wounds, Mass", "Cure Serious Wounds, Mass", "Cure Critical Wounds, Mass",
               "Heal", "Heal, Mass")
HALF_SPELL_POWER = ("Heal", "Heal, Mass")       # wiki Spell power: Heal and Mass Heal receive 50 % of it
COST_PER_SLOT_LEVEL = 5                         # estimate used when the cache has no cost for a class (cost_ev "D")
DICE_KEYS = ("kind", "n", "s", "bonus", "per_caster_levels")

#: Hand-kept part of the table (hypotheses and sourced rules), as JSON text so that it is copied byte for byte.
STATIC = json.loads(r"""
{
 "spell_power_rule": {
  "ev": "E",
  "src": "src#wiki-Spell_power (Spell power adds 1 % to base healing; Heal and Mass Heal receive 50 % of it; Empower Healing still gives them +75)"
 },
 "hamp_rule": {
  "ev": "E",
  "src": "src#wiki-Healing_amplification: rating multiplies cures by (100 + rating) / 100 and applies to healing received by oneself, not to healing given to others"
 },
 "potions": {
  "ev": "D",
  "note": "A cure potion is priced as the cure spell of its tier at caster level = character level (capped by the spell), used once per 2 pulls (design audit-leveling K5 floor). Tier thresholds are character levels.",
  "tiers": [
   {
    "min_level": 1,
    "spell": "Cure Light Wounds"
   },
   {
    "min_level": 6,
    "spell": "Cure Moderate Wounds"
   },
   {
    "min_level": 11,
    "spell": "Cure Serious Wounds"
   },
   {
    "min_level": 16,
    "spell": "Cure Critical Wounds"
   }
  ]
 },
 "heal_classes": {
  "Cleric": {
   "ev": "E",
   "note": "Cleric first class levels from cache slots"
  },
  "Favored Soul": {
   "ev": "E"
  },
  "Druid": {
   "ev": "E"
  },
  "Bard": {
   "ev": "E"
  }
 },
 "engine_defaults": {
  "healer": {
   "heal_class": "Cleric",
   "heal_class_level_from": "level",
   "temp_hp": 0.0,
   "ev": "D",
   "note": "the healer engine heals with the Cleric cure line; temp HP 0 until a source is attached"
  }
 },
 "temp_hp_default": {
  "v": 0.0,
  "ev": "D",
  "note": "No engine receives an invented temp-HP value: 0 means 'no assumption'. Static temp HP comes from the sheet key temp_hp_static; raise an engine default here only with a source."
 }
}
""")


class SustainError(Exception):
    """User-facing failure; the message ends with a 'Fix:' sentence."""


def _load(name: str, cache_dir: Path):
    p = cache_dir / name
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SustainError(f"{p} is unreadable ({exc.__class__.__name__}). Fix: restore the engine cache from the release artifact "
                           "(this tool never rebuilds it).") from None


def first_class_level(slots: dict, slot_level: int):
    """First class level whose row has a slot of spell level ``slot_level``; None when the class never gets one."""
    for lvl in sorted(slots, key=int):
        row = slots[lvl]
        if len(row) >= slot_level and row[slot_level - 1] > 0:
            return int(lvl)
    return None


def build(cache_dir: Path = CACHE) -> dict:
    """The full table as a dict (key order is the file order)."""
    spells, classes = _load("spells.json", cache_dir), _load("classes.json", cache_dir)
    out_spells = {}
    for name in HEAL_SPELLS:
        sp = spells.get(name)
        if sp is None:
            raise SustainError(f"heal spell {name!r} is not in the cache. Fix: check HEAL_SPELLS against data/cache/spells.json.")
        by_class = {}
        for cls in sorted(sp.get("level_by_class") or {}):
            slot = abs(int(sp["level_by_class"][cls]))
            fcl = first_class_level((classes.get(cls) or {}).get("spell_slots") or {}, slot)
            if fcl is None:
                raise SustainError(f"{name!r} / {cls}: no class level gives a slot of level {slot}. "
                                   "Fix: check the class in data/cache/classes.json.")
            cost = (sp.get("cost_by_class") or {}).get(cls)
            max_cl = (sp.get("max_cl_by_class") or {}).get(cls, sp.get("max_caster_level"))
            by_class[cls] = {"slot_level": slot, "first_class_level": fcl,
                             "cost": cost if cost is not None else COST_PER_SLOT_LEVEL * slot, "max_cl": max_cl,
                             "cost_ev": "E" if cost is not None else "D", "ev": "E"}
        out_spells[name] = {"school": sp["school"], "dice": [{k: d[k] for k in DICE_KEYS} for d in sp["dice"]],
                            "mass": name.endswith(", Mass"), "spell_power_share": 0.5 if name in HALF_SPELL_POWER else 1.0,
                            "by_class": by_class}
    out = {"version": VERSION, "date": DATE, "doc": DOC, "spells": out_spells}
    out.update(json.loads(json.dumps(STATIC)))
    return out


def render(table: dict) -> str:
    """The file text: indent 1, key order kept, no trailing newline (as the file has always been written)."""
    return json.dumps(table, indent=1, ensure_ascii=False)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="exit 1 when data/sustain/sources.json differs from the cache")
    ap.add_argument("--stdout", action="store_true", help="print the table instead of writing it")
    ap.add_argument("--cache-dir", default=str(CACHE), help=argparse.SUPPRESS)
    ap.add_argument("--out", default=str(OUT), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        text = render(build(Path(a.cache_dir)))
    except SustainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    out = Path(a.out)
    if a.stdout:
        print(text)
        return 0
    if a.check:
        ok = out.exists() and out.read_text(encoding="utf-8") == text
        print("sustain table up to date" if ok else f"{out.name} differs from the cache. Fix: python3 tools/dataops/make_sustain.py")
        return 0 if ok else 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} ({len(text)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
