"""Item sources, extra items and curated leveling lists (round 7, WP13).

The DDO Builder item data carries one free-text field per item, ``drop_location`` (2883 distinct strings over 8887 items), and
no structured source, quest level, binding or availability. This module classifies that text offline into a source class, a
quest and pack join (``Quests.xml``), publishes the result as ``data/item-sources.json`` and exposes it to the gear proposer:

    load() -> {item: record}              the classified table (file, or computed on the fly when the file is absent)
    source_of(item_name) -> record        one row, never raises; unknown items get ``source == "unknown"``
    accessible(item_name, packs=None)     (bool, reason): can an account owning ``packs`` get the item
    extra_items() -> {item: item_dict}    items missing from the Builder data, same schema as ``cache`` items
    curated(engine, band) -> [row]        validated "known good" seeds for an engine and a wear band (rule W)
    coverage() -> dict                    the numbers of ``--coverage``
    item_alternatives(name) / augment_source(adef) / filigree_source(fdef)
                                          per-alternative provenance for an account profile (``accountprofile``)

Record schema (``item-sources.json``)::

    {"source": quest|raid|craft|exchange|store|event|reward|unknown,   primary class (quest > raid > exchange > craft > store > event > reward)
     "sources": [..],              every class found, in text order, each one is an alternative way to get the item
     "quest": str|null, "quest_level": int|null, "pack": str|null,    primary quest of Quests.xml and its pack
     "packs": [..],                packs of all the alternatives that name a quest or a pack (any one is enough)
     "raid": bool, "binding": BtC|BtA|none|null, "confidence": E|M|C|D, "derived_from": str|null}

Evidence letters of ``confidence``: E the text names a quest or pack of Quests.xml next to a chest / reward word (exact join);
M the class comes from a keyword rule on the text (store, craft, exchange, event, level reward) or the binding from a wiki
item page; C a curated list row; D inherited (``Epic version of X``), partial or unknown. Binding is null unless a wiki item
page gives it (the XML has none).

Honesty rule (design 1.1): the text is not a drop table. ``accessible`` answers "no known pack requirement" as True and
says so in the reason; it never claims an item is obtainable.

No network, stdlib only, deterministic. Python 3.12.
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import json
import os
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from . import _sources

ROOT = Path(__file__).resolve().parent.parent
SOURCES_PATH = ROOT / "data" / "item-sources.json"
CURATED_PATH = ROOT / "data" / "gear-leveling-curated.json"
EXTRA_PATH = ROOT / "data" / "items-extra.json"
QUESTS_XML = ROOT / "data" / "ddobuilder" / "Output" / "DataFiles" / "Quests.xml"
WIKI_DIR = ROOT / "data" / "wiki"

#: Leveling bands of design 4.1 plus the endgame pseudo band (level 36 only, rule W with lo = 36).
BANDS = ((1, 4), (5, 9), (10, 14), (15, 19), (20, 20), (21, 27), (28, 31), (32, 36))
ENDGAME_BAND = (36, 36)

SOURCE_CLASSES = ("quest", "raid", "craft", "exchange", "store", "event", "reward", "unknown")
#: Primary class when an item has several alternatives: the easiest-to-farm class first. [D] judgement, no source.
PRIMARY_ORDER = ("quest", "raid", "exchange", "craft", "store", "event", "reward", "unknown")

#: Every constant of the round with its evidence letter, source and (for D) a range swept by --sensitivity (design 1.3.1).
PARAMS = {
    "inherit_depth": {"value": 2, "evidence": "D", "source": "'Legendary version of Epic X' chains are at most two deep in the data (measured 2026-11-17)"},
    "min_coverage": {"value": 0.85, "evidence": "E", "source": "design 6 WP13 acceptance target (items with a source class)"},
    "curated_horizon_levels": {"value": 10, "evidence": "D", "source": "judgement: a leveling item stays useful about 10 levels after its ML (re-gear every 4 levels, src#maint-equipement 2.1 and forum synth leveling.md)"},
    "curated_top_ml": {"value": 26, "evidence": "D", "source": "judgement: Legendary items (ML 26+) stay in the kit to the cap"},
    "quest_level_pick": {"value": "closest", "evidence": "D", "source": "Quests.xml lists a heroic and an epic level; the one closest to the item ML is used"},
}
PARAM_RANGES = {
    "inherit_depth": (0, 3),
    "curated_horizon_levels": (5, 15),
    "curated_top_ml": (24, 30),
}

# --------------------------------------------------------------------------- text rules
#: A new alternative starts after ``;`` or at a ``, or turn in`` / ``, or trade`` / ``or Legendary version`` joint.
_ALT_SPLIT = re.compile(r"\s*;\s*|\s*,?\s+or\s+(?=turn in\b|trade\b|crafted\b|upgraded\b|(?:Epic|Legendary) version\b)", re.I)
#: Words after which the text no longer says where the item drops (ingredients, upgrade bases): quest names there are false positives.
_TAIL = re.compile(r"\b(?:turn in|trade with|crafted from|crafted|upgraded from|defiled version|(?:Epic|Legendary) version of|obtained in|obtained)\b", re.I)
_STORE = re.compile(r"\bDDO Store\b|\bLockbox\b|\bCosmetic\b", re.I)
_RANDOM_LOOT = re.compile(r"^\s*Random,\s*(?:low level|level|~level)?\s*~?\s*(?:level\s*)?~?(\d+)?", re.I)
_LEVEL_REWARD = re.compile(r"^\s*Advance to level (\d+)\b", re.I)
#: Leading ``\b`` on every keyword ("eastern" is not Easter, "Unhallowed" is not Hallow); ``Mabar`` followed by " room" is the Prison of the Planes room, not the festival.
_EVENT = re.compile(r"\b(?:Anniversary|Night Revels|Crystal Cove|Festival|Mimic Hunt|Invasion Tokens?|Snowpeaks|Brewfest|Moonsong|Mabar\b(?! room)|Feast of|Carnival of|Easter\b|Hallow|Hardcore League|Special event|Founder|Festivult|Veteran Status|Daily Dice)", re.I)
_CRAFT = re.compile(r"\bcrafted\b|crafting\b|\bcraft\b|Sealed Altar|Ritual Table|Catalyst|Schism Shard|\bForge\b|Altar of|Cauldron of Sora Katra|Syranian Forged|"
                    r"Vaults of the Artificers|Dragonscale Armor|Dragoncraft|Elfcraft|Giantcraft|Dragontouched|Augmentation Altar|Esoteric|"
                    r"upgraded from|defiled version|Tome of Untold Legends|Altar of Fecundity|Cannith", re.I)
#: Boss names that carry a craft keyword but are not in Quests.xml (loop 129): blanked before the ``_CRAFT`` test.
_CRAFT_NAMES = re.compile(r"Valgrim Forge-Bound", re.I)
#: Quest-table names that are themselves crafting stations: kept visible to the ``_CRAFT`` test.
_CRAFT_KEEP = re.compile(r"Ritual Table|Sealed Altar|Catalyst", re.I)
_EXCHANGE = re.compile(r"\bVendor\b|\bturn in\b|\btrade with\b|\bexchange\b|\bbarter\b|\bbuy\b|\bpurchase", re.I)
_VERSION_OF = re.compile(r"\b(?:Epic|Legendary) version of\s+(.+?)\s*$", re.I)
_RAID_WORD = re.compile(r"\braid\b", re.I)
_BIND_RULES = (("Character", "BtC"), ("Account", "BtA"), ("Unbound", "none"), ("No Binding", "none"))


class _FoldDict(dict):
    """Token table keyed by the canonical Quests.xml spelling; a lookup with other capitals falls back to the casefolded key (loop 109)."""
    fold: dict

    def __missing__(self, key):
        return dict.__getitem__(self, self.fold[key.casefold()])


@functools.lru_cache(maxsize=1)
def quest_table() -> tuple:
    """``(regex over quest and pack names, {token: {"packs", "levels", "raid", "quest"}})`` from Quests.xml [E].

    Same token set as ``objectives._quest_table`` (names of at least 4 characters, article-less variant, pack names) so the
    pack join agrees with the existing access check; this one also keeps the quest levels and the raid flag."""
    try:
        root = ET.parse(QUESTS_XML).getroot()
    except (OSError, ET.ParseError):
        return None, {}
    aliases = {"Isle of Dread": "The Isle of Dread"}
    tok: dict = {}

    def put(name: str, pack: str, levels: list, raid: bool, quest: str | None):
        if len(name) < 4:
            return
        t = tok.setdefault(name, {"packs": set(), "levels": [], "raid": False, "quest": quest})
        t["packs"].add(pack)
        t["levels"] += levels
        t["raid"] = t["raid"] or raid
        if t["quest"] is None:
            t["quest"] = quest

    for q in root.findall("Quest"):
        raw = (q.findtext("AdventurePack") or "").strip()
        pack = aliases.get(raw, raw)
        if not pack:
            continue
        lv = [int(x) for x in (q.findtext("Levels") or "").split() if x.isdigit()]
        raid = q.find("IsRaid") is not None
        for name in ((q.findtext("Name") or "").strip(), (q.findtext("EpicName") or "").strip()):
            if name:
                put(name, pack, lv, raid, name)
                if name.startswith("The "):
                    put(name[4:], pack, lv, raid, name)
        put(pack, pack, [], False, None)
        if pack.startswith("The "):
            put(pack[4:], pack, [], False, None)
    names = sorted(tok, key=lambda n: -len(n))
    rx = re.compile(r"(?<![\w'])(" + "|".join(re.escape(n) for n in names) + r")(?![\w])", re.I) if names else None
    out = _FoldDict((k, {"packs": frozenset(v["packs"]), "levels": sorted(set(v["levels"])), "raid": v["raid"], "quest": v["quest"]}) for k, v in tok.items())
    out.fold = {}
    for k in out:
        out.fold.setdefault(k.casefold(), k)
    return rx, out


def _pick_level(levels: list, ml: int | None) -> int | None:
    """Quest level used for an item: the listed level closest to the item ML [D] (heroic and epic levels are both listed)."""
    if not levels:
        return None
    if ml is None:
        return levels[0]
    return min(levels, key=lambda x: (abs(x - ml), x))


def _classify_alt(alt: str, ml: int | None) -> dict:
    """One alternative of a drop text -> ``{class, quest, level, packs, raid, derived_from, confidence}``."""
    alt = alt.strip()
    out = {"class": "unknown", "quest": None, "level": None, "packs": frozenset(), "raid": False, "derived_from": None, "confidence": "D"}
    if not alt:
        return out
    reward = _LEVEL_REWARD.match(alt)
    cut = _TAIL.search(alt)
    head = alt[:cut.start()] if cut else alt
    head = _AUG_PREREQ.sub("", head)                         # "(requires completion of X)" is a prerequisite, not a drop (loop 129)
    rx, tok = quest_table()
    packs: set = set()
    quest = None
    raid = False
    levels: list = []
    spans: list = []
    if rx is not None and head:
        for mm in rx.finditer(head):
            if not _CRAFT_KEEP.search(mm.group(0)):
                spans.append(mm.span())
            t = tok[mm.group(1)]
            packs |= t["packs"]
            if quest is None and t["quest"]:
                quest, levels, raid = t["quest"], t["levels"], t["raid"]
    out["packs"] = frozenset(packs)
    if _STORE.search(alt):
        out.update({"class": "store", "confidence": "M"})       # packs kept: "DDO Store, <pack> Bonus Items Pack" needs the pack
        return out
    if reward:                                               # "Advance to level 15, End reward": a level-up reward, not a quest chest
        out.update({"class": "reward", "level": int(reward.group(1)), "confidence": "M", "packs": frozenset()})
        return out
    rnd = _RANDOM_LOOT.match(alt)
    if rnd and re.search(r"chests?/rewards?", alt, re.I):    # "Random, level ~4 chests/rewards": random loot of quests at that level
        out.update({"class": "quest", "level": int(rnd.group(1)) if rnd.group(1) else None, "confidence": "D"})
        return out
    v = _VERSION_OF.search(alt)
    if _EVENT.search(head):
        out.update({"class": "event", "confidence": "M"})
        return out
    if v and not head.strip(" ,"):                           # "Epic version of X": derived, resolved by the caller
        out.update({"class": "derived", "derived_from": v.group(1).strip(), "confidence": "D"})
        return out
    if spans:                                                # quest names ("Brothers of the Forge") are not craft keywords (loop 129)
        pos, parts = 0, []
        for a, b in spans:
            parts.append(head[pos:a])
            pos = b
        parts.append(head[pos:])
        scan = "".join(parts) + (alt[cut.start():] if cut else "")
    else:
        scan = head + (alt[cut.start():] if cut else "")
    if _CRAFT.search(_CRAFT_NAMES.sub("", scan)):
        is_raid = raid or bool(_RAID_WORD.search(head))
        out.update({"class": "craft", "confidence": "M", "quest": quest, "raid": is_raid})
        if v:
            out["derived_from"] = v.group(1).strip()
        return out
    if _EXCHANGE.search(alt):
        out.update({"class": "exchange", "confidence": "M", "quest": quest})
        return out
    if v:
        out.update({"class": "derived", "derived_from": v.group(1).strip(), "confidence": "D"})
        return out
    if quest is not None or packs:
        is_raid = raid or bool(_RAID_WORD.search(head))
        out.update({"class": "raid" if is_raid else "quest", "quest": quest, "level": _pick_level(levels, ml), "raid": is_raid, "confidence": "E"})
        return out
    if _RAID_WORD.search(alt):
        out.update({"class": "raid", "raid": True, "confidence": "M"})
        return out
    if re.search(r"\b(?:chest|end reward|reward|drop|loot)\b", alt, re.I):
        out.update({"class": "quest", "confidence": "D"})        # a chest word without a known quest: still a drop, no pack
    return out


def _resolve_derived(recs: list, ml, lookup, depth: int) -> None:
    """Replace the ``derived`` alternatives of ``recs`` by the classification of their base item (in place)."""
    for r in recs:
        if r["class"] != "derived":
            continue
        base = r["derived_from"]
        sub = None
        if lookup is not None and depth < PARAMS["inherit_depth"]["value"] and base:
            base_loc = lookup(base)
            if base_loc:
                sub = classify_location(base_loc, ml, lookup=lookup, _depth=depth + 1)
        if sub is not None and sub["source"] != "unknown":
            r.update({"class": sub["source"], "quest": sub["quest"], "level": sub["quest_level"], "packs": frozenset(sub["packs"]),
                      "raid": sub["raid"], "confidence": "D"})
        else:
            r["class"] = "unknown"


def classify_location(loc: str | None, ml: int | None = None, *, lookup=None, _depth: int = 0) -> dict:
    """Classify one ``drop_location`` text into a record of the module docstring (binding left null).

    ``lookup(name) -> drop_location | None`` resolves the base item of ``Epic / Legendary version of X`` (depth bounded by
    ``PARAMS["inherit_depth"]``); without it such an item is ``unknown`` with ``derived_from`` set."""
    loc = (loc or "").strip()
    parts = [p for p in _ALT_SPLIT.split(loc) if p and p.strip()] if loc else []
    recs = [_classify_alt(p, ml) for p in parts]
    _resolve_derived(recs, ml, lookup, _depth)
    seen: list = []
    for r in recs:
        if r["class"] not in seen:
            seen.append(r["class"])
    if len(seen) > 1 and "unknown" in seen:
        seen.remove("unknown")                           # a continuation fragment ("; obtained in ..."), not an alternative source
    if not seen:
        seen = ["unknown"]
    primary = min(seen, key=PRIMARY_ORDER.index)
    prim = next((r for r in recs if r["class"] == primary), None)
    packs = sorted(set().union(*[r["packs"] for r in recs])) if recs else []
    pack = None
    if prim is not None and prim["packs"]:
        pack = sorted(prim["packs"])[0]
    elif packs:
        pack = packs[0]
    return {"source": primary, "sources": seen, "quest": prim["quest"] if prim else None, "quest_level": prim["level"] if prim else None,
            "pack": pack, "packs": packs, "raid": any(r["raid"] for r in recs), "binding": None,
            "confidence": prim["confidence"] if prim else "D", "derived_from": next((r["derived_from"] for r in recs if r["derived_from"]), None)}


# --------------------------------------------------------------------------- wiki item pages
def _wiki_dir(path=None) -> Path:
    return Path(path or os.environ.get("DDO_WIKI_DIR") or WIKI_DIR)


def parse_wiki_item(text: str) -> dict | None:
    """Fields of a ``src#wiki-Item-pages`` page: ``{name, min_level, binding, location, weapon_type, enchantments}`` or None.

    The cache stores the page body as ``label\\n| value`` pairs; a page without ``Minimum Level`` is not equipment."""
    first = text.splitlines()[0] if text else ""
    m = re.match(r"#\s*Item:(.+)$", first)
    if not m:
        return None
    name = urllib.parse.unquote(m.group(1)).replace("_", " ").strip()

    def field(label: str) -> str | None:
        mm = re.search(r"(?m)^" + re.escape(label) + r"\s*\n\|\s*(.*)$", text)
        return mm.group(1).strip() if mm else None

    ml = field("Minimum Level")
    if ml is None or not re.match(r"^\d+", ml):
        return None
    bind = field("Binding") or ""
    binding = next((v for k, v in _BIND_RULES if k.lower() in bind.lower()), None)
    ench = re.search(r"Enchantments\s*\n\|\s*(.*?)(?:\n\n|\Z)", text, re.S)
    return {"name": name, "min_level": int(re.match(r"\d+", ml).group(0)), "binding": binding, "location": field("Location"),
            "weapon_type": field("Weapon Type"), "enchantments": ench.group(1).strip()[:2000] if ench else None}


def wiki_items(wiki_dir=None) -> dict:
    """``{name: parsed page}`` for every equipment page of the wiki cache (``Item_*.txt``)."""
    out = {}
    d = _wiki_dir(wiki_dir)
    for p in sorted(d.glob("Item_*.txt")) if d.exists() else []:
        try:
            rec = parse_wiki_item(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            rec = None
        if rec:
            out[rec["name"]] = rec
    return out


# --------------------------------------------------------------------------- classification of the whole item table
def classify_all(data=None, wiki_dir=None) -> dict:
    """``{item: record}`` for every item of the Builder data plus the extra items (deterministic, well under 2 s)."""
    if data is None:
        from . import cache
        data = cache.load()
    items = data.items
    extra = extra_items()
    locs = {n: (v.get("drop_location") or "") for n, v in items.items()}
    for n, v in extra.items():
        locs.setdefault(n, v.get("drop_location") or "")

    def lookup(name):
        return locs.get(name) or locs.get(name.strip())

    wiki = wiki_items(wiki_dir)
    out = {}
    for name in sorted(locs):
        v = items.get(name) or extra.get(name) or {}
        rec = classify_location(locs[name], v.get("min_level"), lookup=lookup)
        w = wiki.get(name)
        if w and w.get("binding"):
            rec["binding"] = w["binding"]
        out[name] = rec
    return out


def source_hash() -> str:
    """Hash of the rules (this file) and of Quests.xml: the table file is stale when it changes."""
    h = hashlib.sha256()
    h.update(_sources.source_bytes(__file__))
    with contextlib.suppress(OSError):
        h.update(QUESTS_XML.read_bytes())
    return h.hexdigest()[:16]


# --------------------------------------------------------------------------- extra items
def _derived_weapon_items(data) -> dict:
    """Duergarcraft weapon bases named in the ``Turn in`` text of the ``of the Oozing Hunger`` items but absent from the data.

    Source: src#maint-equipement 3.2 (U81 quest loot, Heroic ML 11 / Legendary ML 35, 'toutes armes'); the weapon block
    (type, dice, slots) is copied from the upgraded item of the same base type, the enchantments are NOT known (no effect text):
    ``buffs`` is empty and the item is flagged ``unscored``."""
    items = data.items
    out = {}
    rx = re.compile(r"Turn in\s+((?:Legendary )?)Duergarcraft ([A-Za-z' ]+?)(?: and |,|$| \+)")
    for name, v in sorted(items.items()):
        loc = v.get("drop_location") or ""
        m = rx.search(loc)
        if not m or "Sealed Altar" not in loc:
            continue
        legendary = bool(m.group(1))
        base = f"{'Legendary ' if legendary else ''}Duergarcraft {m.group(2).strip()}"
        if base in items or base in out:
            continue
        row = {"name": base, "file": base, "slots": list(v.get("slots") or []), "min_level": 35 if legendary else 11,
               "effects": [], "buffs": [], "augment_slots": [], "set_bonuses": []}
        if v.get("weapon"):
            row["weapon"] = json.loads(json.dumps(v["weapon"]))
        if v.get("armor"):
            row["armor"] = json.loads(json.dumps(v["armor"]))
        row.update({"drop_location": "Terror of Demogorgon, quest loot (family of src#maint-equipement 3.2, chest not specified)",
                    "material": v.get("material") or "", "extra": True, "unscored": True, "evidence": "C",
                    "derived_from_item": name,
                    "source_doc": "src#maint-equipement 3.2 (Duergarcraft family, Heroic ML 11 / Legendary ML 35); weapon block copied from " + name})
        out[base] = row
    return out


def wiki_import(data, wiki_dir=None) -> dict:
    """Import the ML 35-36 equipment pages of the wiki cache: ``{in_cache, in_data, imported, unresolved, items}``.

    ``in_cache`` pages with ``Minimum Level`` 35 or 36; ``in_data`` already known to the Builder data; ``imported`` new rows
    (schema of the cache items). A wiki page carries no machine-readable slot or buff list, so every imported row is flagged
    ``unscored`` and listed in ``unresolved`` (the enchantment text is kept in ``enchantments_text``)."""
    pages = {n: p for n, p in wiki_items(wiki_dir).items() if p["min_level"] in (35, 36)}
    items, in_data, unresolved = {}, [], []
    for name, p in sorted(pages.items()):
        if name in data.items:
            in_data.append(name)
            continue
        row = {"name": name, "file": name, "slots": [], "min_level": p["min_level"], "effects": [], "buffs": [], "augment_slots": [],
               "set_bonuses": [], "drop_location": p.get("location") or "", "material": "", "extra": True, "unscored": True,
               "evidence": "M", "source_doc": "src#wiki-Item-pages"}
        if p.get("enchantments"):
            row["enchantments_text"] = p["enchantments"]
        items[name] = row
        unresolved.append(name)
    return {"in_cache": len(pages), "in_data": len(in_data), "imported": len(items), "unresolved": unresolved, "items": items}


def ml35_set_unpriced(data) -> list:
    """Items at ML 35-36 with no set tier in the data (design 1.2 F): listed, never given a set bonus."""
    return sorted(n for n, v in data.items.items() if v.get("min_level") in (35, 36) and not v.get("set_bonuses"))


def build_extra(data=None, wiki_dir=None) -> dict:
    """Content of ``data/items-extra.json``: ``{"_meta": {...}, "items": {...}}``."""
    if data is None:
        from . import cache
        data = cache.load()
    w = wiki_import(data, wiki_dir)
    items = dict(w["items"])
    fam = _derived_weapon_items(data)
    for k, v in fam.items():
        items.setdefault(k, v)
    meta = {"_doc": "Items missing from the DDO Builder data, same schema as cache items plus extra/unscored/evidence/source_doc. "
                    "Generated by tools/classify_item_sources.py; unscored items carry no effect: scoring code must skip them.",
            "ml35_36_wiki": {"X_in_cache": w["in_cache"], "X_in_data": w["in_data"], "X_imported": w["imported"], "unresolved": w["unresolved"]},
            "duergarcraft_family": {"count": len(fam), "heroic_ml": 11, "legendary_ml": 35},
            "ml35_set_unpriced": ml35_set_unpriced(data),
            "generator": "tools/classify_item_sources.py"}
    return {"_meta": meta, "items": dict(sorted(items.items()))}


@functools.lru_cache(maxsize=4)
def _extra_cached(path: str, mtime: int) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8")).get("items", {})


def extra_items(path=None) -> dict:
    """Items of ``data/items-extra.json`` in the cache item schema (empty when the file is absent). Callers must skip
    ``unscored`` rows in scoring pools; ``gear.match_item`` may still resolve their names."""
    p = Path(path) if path else EXTRA_PATH
    return dict(_extra_cached(str(p), p.stat().st_mtime_ns if p.exists() else 0))


# --------------------------------------------------------------------------- the published table
@functools.lru_cache(maxsize=2)
def _load_cached(path: str, mtime: int) -> tuple:
    p = Path(path)
    if p.exists():
        raw = json.loads(p.read_text(encoding="utf-8"))
        meta = raw.pop("_meta", {})
        return raw, meta
    return classify_all(), {"computed": True}


def load(path=None, *, with_meta: bool = False):
    """``{item: record}`` from ``data/item-sources.json`` (computed on the fly when the file is absent)."""
    p = Path(path) if path else SOURCES_PATH
    table, meta = _load_cached(str(p), p.stat().st_mtime_ns if p.exists() else 0)
    return (table, meta) if with_meta else table


_UNKNOWN = {"source": "unknown", "sources": ["unknown"], "quest": None, "quest_level": None, "pack": None, "packs": [], "raid": False,
            "binding": None, "confidence": "D", "derived_from": None}


def source_of(item_name: str) -> dict:
    """Source record of an item (copy). Unknown names give ``source == "unknown"``, confidence D; a name that only matches
    after ``gear.match_item`` (alias, normalisation) is resolved through it."""
    table = load()
    rec = table.get(item_name)
    if rec is None:
        try:
            from . import gear
            real, _how = gear.match_item(item_name)
            rec = table.get(real) if real else None
        except Exception:  # noqa: BLE001 - no data, or an import problem: stay offline-safe
            rec = None
    return json.loads(json.dumps(rec if rec is not None else _UNKNOWN))


def _owned(packs):
    """Owned pack set: ``None`` = everything; a tier name (f2p / vip / premium), an intent dict, or an iterable of packs."""
    if packs is None:
        return None
    if isinstance(packs, (str, dict)) or hasattr(packs, "content"):
        from . import objectives
        intent = {"content": packs} if isinstance(packs, str) else packs
        return objectives.owned_packs(intent)
    return frozenset(packs)


def accessible(item_name: str, packs=None) -> tuple:
    """``(ok, reason)``: can an account that owns ``packs`` (None = everything) get the item.

    False only when every alternative that names a pack needs a pack that is not owned. Items with no known pack (crafts,
    events, store, unknown text) are True with a reason that says the availability is not verified [D]."""
    owned = _owned(packs)
    rec = source_of(item_name)
    if owned is None:
        return True, f"all content owned ({rec['source']})"
    need = rec["packs"]
    if not need:
        why = {"store": "store item, ownership not verified", "event": "event item, availability window not verified",
               "craft": "crafted or upgraded, recipe access not verified", "exchange": "currency exchange, access not verified",
               "reward": "level-up reward", "unknown": "no source known"}.get(rec["source"], "no pack known")
        return True, f"{why} [D]"
    got = [p for p in need if p in owned]
    if got:
        return True, f"pack owned: {got[0]} ({rec['source']})"
    return False, f"needs one of: {', '.join(need)} ({rec['source']})"


# --------------------------------------------------------------------------- curated lists
@functools.lru_cache(maxsize=2)
def _curated_cached(path: str, mtime: int) -> list:
    p = Path(path)
    if not p.exists():
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    return raw.get("rows", []) if isinstance(raw, dict) else raw


def curated(engine: str, band: tuple, path=None) -> list:
    """Curated rows ``{engine, band, slot, item, source, evidence, ...}`` for an engine and a wear band.

    A row applies to ``engine`` when its ``engine`` is that engine or ``"*"`` (engine-agnostic slot item); ``band`` is one of
    ``BANDS`` or ``(36, 36)`` for the endgame. Every row satisfies rule W: ``min_level <= band lo`` (checked by the tests)."""
    p = Path(path) if path else CURATED_PATH
    want = [int(band[0]), int(band[1])]
    return [dict(r) for r in _curated_cached(str(p), p.stat().st_mtime_ns if p.exists() else 0)
            if r.get("band") == want and r.get("engine") in (engine, "*")]


# --------------------------------------------------------------------------- coverage report
def band_coverage(data=None) -> list:
    """Per band: items whose ``min_level`` is in the band, how many carry a set piece, and how many are wearable at ``lo``."""
    if data is None:
        from . import cache
        data = cache.load()
    rows = []
    priced = {n for n, st in (getattr(data, "sets", {}) or {}).items() if any(t.get("effects") for t in st.get("tiers", []))}
    for lo, hi in BANDS:
        inband = [v for v in data.items.values() if lo <= (v.get("min_level") or 0) <= hi]
        wear = [v for v in data.items.values() if (v.get("min_level") or 0) <= lo]
        no_set = [ml for ml in range(lo, hi + 1) if not any(v.get("min_level") == ml and v.get("set_bonuses") for v in data.items.values())]
        rows.append({"band": [lo, hi], "ml_in_band": len(inband), "ml_in_band_with_set": sum(1 for v in inband if v.get("set_bonuses")),
                     "ml_in_band_with_priced_set": sum(1 for v in inband if any(x in priced for x in v.get("set_bonuses") or [])),
                     "wearable_at_lo": len(wear), "ml_levels_without_set_piece": no_set})
    return rows


def coverage(data=None) -> dict:
    """Numbers of ``--coverage``: source-class and pack coverage, class counts, band coverage, extra-item import."""
    if data is None:
        from . import cache
        data = cache.load()
    table = load()
    n = len(data.items)
    rec = [table.get(k) or _UNKNOWN for k in data.items]
    with_class = sum(1 for r in rec if r["source"] != "unknown")
    with_pack = sum(1 for r in rec if r["packs"])
    counts: dict = {}
    conf: dict = {}
    for r in rec:
        counts[r["source"]] = counts.get(r["source"], 0) + 1
        conf[r["confidence"]] = conf.get(r["confidence"], 0) + 1
    try:
        from . import objectives
        old = sum(1 for k in data.items if objectives.item_packs_text(k, data))
    except Exception:  # noqa: BLE001 - the old-pack comparison is optional, any failure leaves it unknown
        old = None
    ex = json.loads(EXTRA_PATH.read_text(encoding="utf-8")).get("_meta", {}) if EXTRA_PATH.exists() else {}
    return {"items": n, "with_source_class": with_class, "with_source_class_pct": round(100 * with_class / n, 2),
            "with_pack": with_pack, "with_pack_pct": round(100 * with_pack / n, 2),
            "with_pack_objectives_before": old, "with_pack_objectives_before_pct": round(100 * old / n, 2) if old is not None else None,
            "target_pct": 100 * PARAMS["min_coverage"]["value"], "by_class": dict(sorted(counts.items())), "by_confidence": dict(sorted(conf.items())),
            "bands": band_coverage(data), "extra": ex}


# --------------------------------------------------------------------------- CLI
def _fmt_cov(c: dict) -> str:
    lines = [f"items                     {c['items']}",
             f"with a source class       {c['with_source_class']} ({c['with_source_class_pct']} %), target >= {c['target_pct']:.0f} %",
             f"with a pack               {c['with_pack']} ({c['with_pack_pct']} %); objectives.item_packs before: {c['with_pack_objectives_before']} ({c['with_pack_objectives_before_pct']} %)",
             "by class                  " + ", ".join(f"{k} {v}" for k, v in c["by_class"].items()),
             "by confidence             " + ", ".join(f"{k} {v}" for k, v in c["by_confidence"].items()),
             "bands (ML in band / with a set piece / wearable at lo):"]
    for b in c["bands"]:
        lines.append(f"  {b['band'][0]:>2}-{b['band'][1]:<2}  {b['ml_in_band']:>4} / {b['ml_in_band_with_set']:>3} (priced {b['ml_in_band_with_priced_set']:>3}) / {b['wearable_at_lo']:>5}"
                     + (f"   no set piece at ML {b['ml_levels_without_set_piece']}" if b["ml_levels_without_set_piece"] else ""))
    ex = c.get("extra") or {}
    w = ex.get("ml35_36_wiki")
    if w:
        lines.append(f"ML 35-36 wiki import      {w['X_imported']} imported / {w['X_in_cache']} in cache ({w['X_in_data']} already in the data), unresolved {len(w['unresolved'])}")
        lines.append(f"Duergarcraft family       {ex['duergarcraft_family']['count']} extra items (unscored)")
        lines.append(f"ml35_set_unpriced         {len(ex['ml35_set_unpriced'])} items at ML 35-36 with no set tier")
    return "\n".join(lines)


# --------------------------------------------------------------------------- per-alternative provenance (account profile)
#: Ravenloft-style filigree menus of the Builder data -> the pack that sells them. [D] inferred from the menu name, 2026-12-07 (the data has no drop table for filigrees).
FILIGREE_MENU_PACK = {"Ravenloft": "Mists of Ravenloft", "Masterminds of Sharn": "Masterminds of Sharn",
                      "Sinister Secret of Saltmarsh": "Sinister Secret of Saltmarsh"}
#: Augment files that are plain gems (ML 0, no drop line): random loot, no drop table in the data. [D] 2026-12-07.
GENERIC_AUGMENT_FILES = ("Diamond.", "Ruby.", "Sapphire.", "Topaz.", "Emerald.")
_RARE_TAG = re.compile(r"\(\s*rare\s*\)", re.I)
_AUG_DROPS = re.compile(r"(?is)drops? in(?: U\d+)?(?: Quest)?\s*:?\s*(.*)")
_AUG_REQUIRES = re.compile(r"(?is)requires?\b[: ](.*)")
_AUG_SKIP_LINE = re.compile(r"Trader|Barter Box|Festival|Anniversary")
_AUG_PREREQ = re.compile(r"(?is)\(?\s*requires?\s+(?:the\s+)?completion\b.*$")


def rare_only(text: str | None) -> bool:
    """True when every line / ``;`` / ``or`` part of a drop text is a ``(Rare)`` chest (and there is at least one part)."""
    parts = [p for p in re.split(r"\n|;|\bor\b", text or "") if p.strip()]
    return bool(parts) and all(_RARE_TAG.search(p) for p in parts)


def item_alternatives(name: str, items: dict, *, _depth: int = 0) -> list:
    """Every way to get an item, one dict per alternative of its ``drop_location``.

    ``{"class", "packs" (frozenset), "raid", "quest", "rare", "level", "confidence", "text"}``; ``confidence`` is E when the
    text names a quest or pack of Quests.xml (exact join), M for keyword classes, D for random loot and inherited ones. A
    derived ``Epic / Legendary version of X`` is replaced by the alternatives of X (depth at most 3, rare flag inherited).
    ``items`` is the Builder item table (``cache.load().items``). Read-only: ``item-sources.json`` is not involved."""
    it = items.get(name) or {}
    loc = (it.get("drop_location") or "").strip()
    ml = int(it.get("min_level") or 0) or None
    out: list = []
    for part in [p for p in _ALT_SPLIT.split(loc) if p and p.strip()]:
        r = _classify_alt(part, ml)
        if r["class"] == "derived":
            base = r["derived_from"]
            if base and _depth < 3 and base in items and base != name:
                out += item_alternatives(base, items, _depth=_depth + 1)
            continue
        out.append({"class": r["class"], "packs": frozenset(r["packs"]), "raid": bool(r["raid"] or r["class"] == "raid"), "quest": r["quest"],
                    "rare": bool(_RARE_TAG.search(part)), "level": r["level"], "confidence": r["confidence"], "text": part.strip()})
    return out


def _quest_hits(text: str) -> list:
    """Quest-table tokens (``{"quest", "packs", "raid"}``) found in a text, in order [E for the name join, the parse itself is M]."""
    rx, tok = quest_table()
    if rx is None:
        return []
    return [{"quest": tok[m.group(1)]["quest"], "packs": tok[m.group(1)]["packs"], "raid": tok[m.group(1)]["raid"]}
            for m in rx.finditer(text)]


def augment_source(adef: dict) -> dict:
    """Where an augment comes from, profile independent.

    ``{"kind", "alts", "all_needed", "file", "confidence", "note"}``. ``kind``: ``drop`` (a ``Drops in`` line; ``alts`` are the quests,
    any one is enough), ``recipe`` (a ``Named`` set augment; every ``alts`` quest is needed, ``all_needed`` True), ``generic`` (an ML 0
    gem, random loot [D]), ``crafting`` (any other augment file: Lamordia, Greensteel, Slavelords, Dinosaur Bone...; the data holds no
    ingredients), ``event`` (Festive / Night Revels). Each alt is ``{"quest", "packs", "raid", "rare"}``; lines about traders,
    barter boxes, festivals and anniversaries are skipped and counted in ``note``. A ``(requires completion of X)`` clause is a
    prerequisite, not a drop, and is cut. Evidence: M for the free-text parse, D for generic gems and crafting."""
    name, f, ml = adef.get("name") or "", str(adef.get("file", "")), int(adef.get("min_level") or 0)
    d = adef.get("description") or ""
    base = {"kind": "crafting", "alts": [], "all_needed": False, "file": f.split(".")[0], "confidence": "D", "note": ""}
    if f.startswith("DinosaurBone"):
        return dict(base, note="Dinosaur Bone crafting (Isle of Dread ingredients)")
    if "Festive" in name or "Night Revels" in d:
        return dict(base, kind="event", confidence="M", note="event augment")
    m = _AUG_DROPS.search(d)
    if m:
        alts, skipped = [], 0
        for line in [x.strip() for x in m.group(1).split("\n") if x.strip()]:
            rare = bool(_RARE_TAG.search(line))
            if _AUG_SKIP_LINE.search(line):
                skipped += 1
                continue
            line = _AUG_PREREQ.sub("", line).strip()
            for h in _quest_hits(line):
                alts.append({"quest": h["quest"], "packs": h["packs"], "raid": h["raid"], "rare": rare})
        return dict(base, kind="drop", alts=alts, confidence="M", note=f"{skipped} trader/festival line(s) skipped" if skipped else "")
    m = _AUG_REQUIRES.search(d)
    if f.startswith("Named") and m:
        hits = _quest_hits(m.group(1))
        return dict(base, kind="recipe", alts=[{"quest": h["quest"], "packs": h["packs"], "raid": h["raid"], "rare": False} for h in hits],
                    all_needed=True, confidence="M", note="" if hits else "recipe with no named quest")
    if ml == 0 and f.startswith(GENERIC_AUGMENT_FILES):
        return dict(base, kind="generic", note="generic ML0 gem: random loot, no drop table in the data")
    return dict(base, note=f"no source in the data ({base['file']})")


def filigree_source(fdef: dict) -> dict:
    """Source of a filigree from its Builder menu: ``{"menu", "pack", "raid", "event", "confidence"}``.

    The data has no drop table for filigrees: the menu name is exact, its mapping to a pack is inferred [D]. ``Raid Filigrees`` is
    raid, ``Festival`` is event, ``Ravenloft`` / ``Masterminds of Sharn`` / ``Sinister Secret of Saltmarsh`` map to their pack."""
    menu = fdef.get("menu")
    return {"menu": menu, "pack": FILIGREE_MENU_PACK.get(menu), "raid": menu == "Raid Filigrees", "event": menu == "Festival", "confidence": "D"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m ddoengine.itemsources", description="Item sources, extra items, curated lists (round 7 WP13).")
    ap.add_argument("--coverage", action="store_true", help="coverage report (source classes, packs, bands, extra import)")
    ap.add_argument("--item", metavar="NAME", help="source record of one item")
    ap.add_argument("--access", metavar="TIER", help="with --item: owned content, f2p / vip / premium (default: everything)")
    ap.add_argument("--curated", nargs=2, metavar=("ENGINE", "BAND"), help="curated rows, BAND as LO-HI (36-36 = endgame)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args(argv)
    if a.item:
        rec = source_of(a.item)
        ok, why = accessible(a.item, a.access)
        print(json.dumps({"item": a.item, **rec, "accessible": ok, "reason": why}, indent=2, ensure_ascii=False))
        return 0
    if a.curated:
        try:
            lo, hi = (int(x) for x in a.curated[1].split("-"))
        except ValueError:
            print("error: BAND must look like 15-19.\nFix: pass --curated ENGINE LO-HI, for example --curated melee-twf 15-19.", file=sys.stderr)
            return 2
        rows = curated(a.curated[0], (lo, hi))
        if a.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
        else:
            print("\n".join(f"{r['slot']:<10} {r['item']}  [{r['source']}, {r['evidence']}]" for r in rows) or "no curated rows")
        return 0
    if a.coverage:
        c = coverage()
        print(json.dumps(c, indent=2, ensure_ascii=False) if a.json else _fmt_cov(c))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
