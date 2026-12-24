"""Importer for DDO Builder V2 ``.DDOBuild`` files (platform milestone M2).

``load(path, life=None, build=None, level=None) -> Build`` produces the same :class:`ddoengine.buildmodel.Build`
dataclass as the ddobuildhub loader, so ``stats.compute()`` works on it unchanged.

Format (evidence level E unless noted; see ``src#maint-notes-import`` for the full mapping table):

* XML, root ``DDOBuilderCharacterData`` > ``Character`` (src#maint-plateforme-import-builds section 2.1).
  Character-scoped: ``StrTome``..``ChaTome``, ``SkillTomes``, ``SpecialFeats`` (past lives, inherent tomes,
  destiny-tree unlock feats), ``Life`` (repeatable), ``ActiveLifeIndex``, ``ActiveBuildIndex``,
  ``GuildLevel``/``ApplyGuildBuffs``. A ``Life`` holds ``Name``, ``Race``, ``Alignment``, ``SpecialFeats``
  (universal-tree unlock feats) and one or more ``Build`` (DDOBuilder/Character.cpp, BuildsPane.cpp:231).
* ``Build``: ``Level``, ``AbilitySpend`` (``XSpend`` = number of +1 steps above 8, max 10:
  DDOBuilder/AbilitySpend.cpp:17; ``AvailableSpend`` = point-buy budget), ``LevelN`` ability level-ups,
  one ``LevelTraining`` per level (``Class`` may be ``Epic``/``Legendary``; ``TrainedFeat``;
  ``TrainedSkill``), ``EnhancementSpendInTree`` / ``DestinySpendInTree`` / ``ReaperSpendInTree``,
  ``ActiveStances``, ``EquippedGear`` (repeatable gear sets), ``ActiveGear``.
* ``TrainedFeat/LevelTrainedAt`` is 0-based (DDOBuilder/Build.cpp:2206 prints ``LevelTrainedAt() + 1``); the
  level of a chosen feat here is ``LevelTrainedAt + 1`` with the ``LevelTraining`` position as a fallback.
* Equipped items are frozen copies of the item. The cache item of the same name is preferred
  (``Build.raw["gear_provenance"]`` says ``cache``); when the name is absent from the cache the embedded copy is
  parsed with ``cache.parse_item`` and used through :func:`gear_result` (``embedded``). The gear is also exposed as
  ``Build.gear_text`` in the export format read by ``gear.parse`` (active gear set first), so a plain
  ``stats.compute(build)`` resolves everything the cache knows; call :func:`compute` (or pass
  ``gear=gear_result(build)``) to include embedded fallbacks.

Second opinion (rewritten, not transliterated): johngalt316/ddo-builds ``src/utils/ddoBuildParser.ts`` (MIT).

Public API: :func:`load`, :func:`gear_result`, :func:`compute`, :func:`import_report`, :func:`format_summary`.
CLI: ``python -m ddoengine.ddobuild_import <file> [--stats] [--scenario P_reaper]``.
"""
from __future__ import annotations

import copy
import re
import sys
from collections import Counter
from pathlib import Path

from . import buildmodel
from .buildmodel import Build, Resolver, Warnings, ABILITIES

MAX_BYTES = 16 * 1024 * 1024        # [D] hostile-input cap; the largest known file is 2.3 MB
HEROIC = 20                         # [E] heroic levels
MAX_LEVEL = 40                       # [E] DDO level cap (20 heroic + 10 epic + 10 legendary); the Builder writes Level tags up to 40, 2026-12-16
PSEUDO_CLASSES = ("Epic", "Legendary")      # [E] pseudo classes stored in LevelTraining/Class (jg parser line ~190)
AUTO_FEAT_TYPES = {"Automatic", "HeroicPastLife", "RacialPastLife", "IconicPastLife", "EpicPastLife",
                   "UniversalTree", "EpicDestinyTree", "SpecialFeat", "Special"}   # [E] granted, never chosen in LevelTraining
PAST_LIFE_ACQUIRE = {"HeroicPastLife": "class", "RacialPastLife": "race", "IconicPastLife": "iconic",
                     "EpicPastLife": "epic"}
SPECIAL_ACQUIRE = ("Special", "EpicDestinyTree", "UniversalTree")    # feats kept as plain feats (level 0)
TOME_TAGS = {"Strength": "StrTome", "Dexterity": "DexTome", "Constitution": "ConTome",
             "Intelligence": "IntTome", "Wisdom": "WisTome", "Charisma": "ChaTome"}
SPEND_TAGS = {"Strength": "StrSpend", "Dexterity": "DexSpend", "Constitution": "ConSpend",
              "Intelligence": "IntSpend", "Wisdom": "WisSpend", "Charisma": "ChaSpend"}
LEVEL_UP_TAGS = tuple(range(4, 41, 4))      # Level4..Level40 [E] Build.cpp:121-132, 3131
NO_SELECTION = {"", "No selection", "No Selection"}
SKILL_TOME_NAMES = {"DisableDevice": "Disable Device", "MoveSilently": "Move Silently", "OpenLock": "Open Lock",
                    "SpellCraft": "Spellcraft", "UMD": "Use Magic Device"}     # tag -> skill name (others identical)
GEAR_SKIP_TAGS = {"Name", "Filigree", "ArtifactFiligree", "NumFiligrees"}
SLOT_ORDER = ("Helmet", "Necklace", "Trinket", "Cloak", "Belt", "Goggles", "Gloves", "Boots", "Bracers", "Armor",
              "MainHand", "OffHand", "Quiver", "Arrow", "Ring1", "Ring2")     # jg parser GEAR_SLOTS; others appended
# [D] evidence level of each imported block (used by import_report)
LEVELS = {"race/classes/level-ups/tomes/feats": "E", "enhancements": "E", "past lives": "E", "gear": "E (cache) / M (embedded)"}


# --------------------------------------------------------------------------- XML helpers

def _has_dtd(raw: bytes) -> bool:
    """True when the XML bytes declare a DOCTYPE or an ENTITY anywhere (any encoding the parser reads; expat handlers)."""
    from xml.parsers import expat

    class _Found(Exception):
        pass

    def stop(*a):
        raise _Found()

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = stop                     # stop at the first declaration: nothing is ever expanded
    parser.EntityDeclHandler = stop
    try:
        parser.Parse(raw, True)
    except _Found:
        return True
    except expat.ExpatError:
        pass                                                  # malformed XML is reported by the real parse
    return False


def _read_root(path: Path):
    """Parse a ``.DDOBuild`` file safely: size cap, no DTD/entity declarations (hostile-input rule)."""
    raw = Path(path).read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{path}: file larger than {MAX_BYTES} bytes")
    if _has_dtd(raw):
        raise ValueError(f"{path}: DTD/entity declarations are not accepted in .DDOBuild files. "
                         "Fix: remove the DOCTYPE/ENTITY declarations from the file.")
    from . import cache
    root = cache.parse_xml_bytes(raw)
    if root.tag != "DDOBuilderCharacterData" or root.find("Character") is None:
        raise ValueError(f"{path}: not a DDO Builder character file (root <{root.tag}>)")
    return root


def _txt(el, tag: str, default: str = "") -> str:
    """Stripped text of the first direct child ``tag`` (``default`` if absent)."""
    if el is None:
        return default
    child = el.find(tag)
    return (child.text or "").strip() if child is not None and child.text else default


def _int(el, tag: str, default: int = 0) -> int:
    """Integer value of a direct child (``default`` when absent or unreadable)."""
    try:
        return int(float(_txt(el, tag)))
    except (ValueError, OverflowError):                  # 'inf' / '1e400' overflow the int conversion
        return default


def _index(value, count: int, default: int) -> int:
    """Clamp a life/build index into ``0..count-1``."""
    try:
        i = int(value)
    except (TypeError, ValueError):
        i = default
    return max(0, min(i, count - 1))


# --------------------------------------------------------------------------- selection of life / build

def _select(root, life, build, level, w: Warnings):
    """Return ``(character, life_el, build_el, life_index, build_index, truncate_to)``."""
    if level is not None and level < 1:
        raise ValueError(f"level must be at least 1, got {level}. Fix: pass a level from 1 to the file's last level, or None for the whole build.")
    ch = root.find("Character")
    lives = ch.findall("Life")
    if not lives:
        raise ValueError("no <Life> in file")
    li = _index(life if life is not None else _int(ch, "ActiveLifeIndex"), len(lives), 0)
    if life is not None and not 0 <= life < len(lives):
        w.add("select", f"life {life} out of range (file has {len(lives)}); using {li}. "
                        f"Fix: pass a life index from 0 to {len(lives) - 1}.")
    elif life is None and not 0 <= _int(ch, "ActiveLifeIndex") < len(lives):
        w.add("select", f"ActiveLifeIndex {_int(ch, 'ActiveLifeIndex')} in the file is out of range "
                        f"(file has {len(lives)} lives); using {li}")
    if life is not None and li != _int(ch, "ActiveLifeIndex"):
        w.add("life", f"life {li} is not the active life: the file holds no per-life past-life tally, so past lives, racial/epic AP "
                      f"and tomes are the character-wide final tally, including lives completed after life {li}")
    life_el = lives[li]
    builds = life_el.findall("Build")
    if not builds:
        raise ValueError(f"life {li} has no <Build>")
    truncate = None
    # ActiveBuildIndex indexes the builds of the active life: honour it for the active life too when ``life`` is given explicitly
    use_active = life is None or life == _int(ch, "ActiveLifeIndex")
    if build is not None:
        bi = _index(build, len(builds), 0)
        if not 0 <= build < len(builds):
            w.add("select", f"build {build} out of range (life has {len(builds)} builds); using {bi}. "
                            f"Fix: pass a build index from 0 to {len(builds) - 1}.")
    elif level is not None:
        # [E] some files (Maetrim) hold one Build snapshot per level: take the last snapshot at that level.
        same = [i for i, b in enumerate(builds) if _int(b, "Level") == level]
        if same:
            bi = same[-1]
        else:
            bi = _index(_int(ch, "ActiveBuildIndex") if use_active and ch.find("ActiveBuildIndex") is not None else None, len(builds), len(builds) - 1)
            truncate = level
            w.add("level", f"no build snapshot at level {level}: truncating build {bi} to {level} levels "
                           "(enhancements, destinies and gear are not time-resolved in the file)")
    else:
        bi = _index(_int(ch, "ActiveBuildIndex") if use_active and ch.find("ActiveBuildIndex") is not None else None, len(builds), len(builds) - 1)
    if build is None and use_active and level is None and ch.find("ActiveBuildIndex") is not None             and not 0 <= _int(ch, "ActiveBuildIndex") < len(builds):
        w.add("select", f"ActiveBuildIndex {_int(ch, 'ActiveBuildIndex')} in the file is out of range "
                        f"(life has {len(builds)} builds); using {bi}")
    return ch, life_el, builds[bi], li, bi, truncate


# --------------------------------------------------------------------------- feats and past lives

def _chosen_feats(build_el, rs: Resolver, w: Warnings, rep: dict, upto: int | None):
    """Feats chosen in ``LevelTraining`` -> ``Build.feats`` entries; classes per level; skill grid."""
    feats, classes, grid = [], [], {}
    trainings = build_el.findall("LevelTraining")[: upto or None]
    for pos, lt in enumerate(trainings, start=1):
        cls = _txt(lt, "Class")
        classes.append(cls)
        for ts in lt.findall("TrainedSkill"):
            skill = _txt(ts, "Skill")
            if skill:
                row = grid.setdefault(skill, [0] * len(trainings))
                row[pos - 1] += 1
        for tf in lt.findall("TrainedFeat"):
            raw_name, ftype = _txt(tf, "FeatName"), _txt(tf, "Type")
            if not raw_name or raw_name.lower() == "no selection" or ftype in AUTO_FEAT_TYPES:
                continue
            lvl = _int(tf, "LevelTrainedAt", pos - 1) + 1
            name, how = rs.feat(raw_name)
            rep["feats"]["total"] += 1
            entry = {"level": lvl, "name": name or raw_name, "slot": ftype or None, "class": cls or None}
            if name is None:
                rep["feats"]["unmapped"][raw_name] += 1
                entry["unresolved"] = True
                w.add("feats", f"feat not in cache: {raw_name!r} (level {lvl}, {ftype})")
            else:
                rep["feats"]["mapped"] += 1
                if how == "approx":
                    rep["feats"]["approx"][f"{raw_name} -> {name}"] += 1
                    w.add("feats", f"feat matched approximately: {raw_name!r} -> {name!r}")
            feats.append(entry)
    return feats, classes, grid


def _special_feats(owner_el, rs: Resolver, w: Warnings, rep: dict, counts: Counter) -> None:
    """Count the ``SpecialFeats/TrainedFeat`` of ``owner_el`` by cache feat name (unknown names are reported)."""
    block = owner_el.find("SpecialFeats") if owner_el is not None else None
    for tf in (block if block is not None else ()):
        raw_name = _txt(tf, "FeatName")
        if not raw_name:
            continue
        name, how = rs.feat(raw_name)
        rep["special"]["total"] += 1
        if name is None:
            rep["special"]["unmapped"][raw_name] += 1
            w.add("special_feats", f"special feat not in cache: {raw_name!r}")
            continue
        rep["special"]["mapped"] += 1
        counts[name] += 1


def _split_special(counts: Counter, rs: Resolver, w: Warnings):
    """Split counted special feats into past lives (by cache ``acquire``) and plain granted feats.

    The Builder ignores ``TrainedFeat/Type`` for stacking and uses the feat's ``Acquire`` (jg parser comment,
    DDOBuilder feat counting), so we classify by the cache ``acquire`` too [E].
    """
    pairs: dict[str, list] = {"class": [], "race": [], "iconic": [], "epic": []}
    feats: list[dict] = []
    for name, n in sorted(counts.items()):
        feat = rs.feats[name]
        acq = feat.get("acquire")
        cap = int(feat.get("max_times") or buildmodel.PAST_LIFE_MAX)
        if acq in PAST_LIFE_ACQUIRE:
            tail = name[len("Past Life: "):] if name.startswith("Past Life: ") else name
            pairs[PAST_LIFE_ACQUIRE[acq]].append((tail, min(n, cap), name))
            if n > cap:
                w.add("past_lives", f"{name} x{n} capped at {cap}")
        elif acq in SPECIAL_ACQUIRE:
            if n > cap:
                w.add("special_feats", f"{name} x{n} capped at {cap}")
            feats += [{"level": 0, "name": name, "slot": acq, "class": None, "special": True}
                      for _ in range(min(n, cap))]
        else:
            w.add("special_feats", f"special feat {name!r} has unexpected acquire {acq!r}; kept as plain feat")
            feats += [{"level": 0, "name": name, "slot": acq, "class": None, "special": True} for _ in range(n)]
    return pairs, feats


def _race_for_tail(tail: str, rs: Resolver) -> str:
    """Full cache race name of a past-life tail (``Dark Bargainer`` -> ``Dhampir Dark Bargainer``); tail if unknown."""
    canon, _ = rs.race(tail)
    if canon:
        return canon
    return buildmodel.race_for_tail(tail, rs.races) or tail


def _past_lives(pairs: dict, rs: Resolver, w: Warnings) -> dict:
    """``Build.past_lives`` from classified pairs; names are canonicalised by ``buildmodel.normalise_past_lives``."""
    merged = {"class": {t: n for t, n, _ in pairs["class"]}, "epic": {t: n for t, n, _ in pairs["epic"]},
              "race": {_race_for_tail(t, rs): n for t, n, _ in pairs["race"] + pairs["iconic"]}}
    return buildmodel.normalise_past_lives(merged, rs, w)


def _tomes_and_ap(character, feat_entries: list[dict], w: Warnings) -> dict:
    """``Build.tomes``: inherent ability tomes (Character scope) + AP/DP counters read from special feats."""
    tomes = {a: _int(character, tag) for a, tag in TOME_TAGS.items()}
    counts = Counter(f["name"] for f in feat_entries if f.get("special"))
    for key, feat in (("racial_ap", "Inherent Racial Action Point"), ("universal_ap", "Inherent Universal Action Point"),
                      ("destiny_points", "Tome of Destiny")):
        if counts.get(feat):
            tomes[key] = counts[feat]      # informational: the feat entries themselves carry the stat effects
    return tomes


# --------------------------------------------------------------------------- enhancement trees

def _internal_index(rs: Resolver):
    """``{tree name: {internal: [items]}}`` and a global ``{internal: [(tree, item)]}`` index."""
    per_tree: dict[str, dict] = {}
    global_idx: dict[str, list] = {}
    for tname, tree in rs.trees.items():
        idx = per_tree.setdefault(tname, {})
        for item in tree.get("items") or ():
            idx.setdefault(item.get("internal"), []).append(item)
            global_idx.setdefault(item.get("internal"), []).append((tname, item))
    return per_tree, global_idx


def _open_tree_block(block, kind: str, rs: Resolver, w: Warnings, rep: dict):
    """``(file tree name, canonical name, cache tree)`` of a block, or ``None`` when it names no tree; reports the mapping."""
    tname = _txt(block, "TreeName")
    if tname in NO_SELECTION:
        return None
    canon, how = (tname, "exact") if tname in rs.trees else rs.tree(tname)
    rep["trees"]["total"] += 1
    if canon is None:
        rep["trees"]["unmapped"][tname] += 1
        w.add("trees", f"{kind} tree not in cache: {tname!r}")
    else:
        rep["trees"]["mapped"] += 1
        if how == "approx":
            rep["trees"]["approx"][f"{tname} -> {canon}"] += 1
    tree = rs.trees.get(canon) if canon else None
    if tree is not None:
        want = {"enhancements": ("class", "racial", "universal"), "destinies": ("destiny",), "reaper": ("reaper",)}[kind]
        if tree.get("kind") not in want:
            w.add("trees", f"{kind} block holds tree {canon!r} of kind {tree.get('kind')!r}")
    return tname, canon, tree


def _locate_enhancement(tree: dict, canon: str, internal: str, rs: Resolver, w: Warnings, rep: dict, idx):
    """Cache element of a trained enhancement: its tree, another tree of the same kind, then the display name; ``None`` if absent."""
    per_tree, global_idx = idx
    found = per_tree[canon].get(internal)
    if found:
        return found[0]
    # moved to another tree between updates, or the name is the display name
    elsewhere = [it for t, it in global_idx.get(internal, []) if rs.trees[t].get("kind") == tree.get("kind")]
    if elsewhere:
        w.add("enhancements", f"{internal!r} found outside {canon!r} in the cache; using it")
        return elsewhere[0]
    byname = [it for it in tree["items"] if buildmodel._key(it["name"]) in
              buildmodel._item_names({"name": internal, "internal": internal})
              or buildmodel._key(internal) in buildmodel._variants(it["name"])]
    if byname:
        item = byname[0]
        rep["enhancements"]["approx"][f"{canon}/{internal} -> {item['name']}"] += 1
        return item
    return None


def _clamp_tree_ranks(results: dict, w: Warnings) -> None:
    """Clamp declared ranks to the cache maximum (with a warning) and compute the AP of each element."""
    for res in results.values():
        res["ranks"] = min(res["declared_ranks"], res["max_ranks"])
        if res["declared_ranks"] > res["max_ranks"]:
            # [D] a clickable ability whose ranks changed between updates is expected; any other clamp lowers the AP
            # count and the effects of a real enhancement, so it gets its own, louder warning.
            why = ("clickable ability: rank count differs between updates" if res.get("clickie")
                    else "NOT a clickable ability: AP and effects of this enhancement are reduced")
            w.add("rank", f"{res['tree']} / {res['item']}: {res['declared_ranks']} ranks in file, maximum "
                          f"{res['max_ranks']} in the cache (clamped; {why})")
        res["ap"] = buildmodel._ap(res["costs"], res["ranks"])


def _trees(build_el, tag: str, kind: str, rs: Resolver, w: Warnings, rep: dict, idx) -> list[dict]:
    """Resolve every ``<tag>`` block (EnhancementSpendInTree...) to ``Build.enhancements``-style entries."""
    out: list[dict] = []
    for block in build_el.findall(tag):
        opened = _open_tree_block(block, kind, rs, w, rep)
        if opened is None:
            dropped = len(block.findall("TrainedEnhancement"))
            if dropped:
                w.add("trees", f"{kind} block with no tree selected holds {dropped} trained enhancement(s): dropped. "
                               "Fix: select the tree in DDO Builder.")
            continue
        tname, canon, tree = opened
        results: dict[str, dict] = {}
        for te in block.findall("TrainedEnhancement"):
            internal, sel_text, ranks = _txt(te, "EnhancementName"), _txt(te, "Selection"), _int(te, "Ranks", 1)
            rep["enhancements"]["total"] += 1
            item = sel = None
            if tree is not None:
                item = _locate_enhancement(tree, canon, internal, rs, w, rep, idx)
            if item is None:
                rep["enhancements"]["unmapped"][f"{tname}/{internal}"] += 1
                w.add("enhancements", f"enhancement not in cache: {tname!r} / {internal!r}")
                out.append({"tree": canon or tname, "item": internal, "selection": sel_text or None, "ranks": ranks,
                            "unresolved": True})
                continue
            rep["enhancements"]["mapped"] += 1
            sel = None
            if sel_text:
                sel = buildmodel._selection_match(item, sel_text)
                if sel is None and item.get("selections"):
                    w.add("enhancements", f"{item['name']}: selection {sel_text!r} not in cache")
            key = item["internal"]
            if key in results:
                results[key]["declared_ranks"] += ranks
                w.add("enhancements", f"{item['name']} listed twice; ranks added")
                continue
            results[key] = {"tree": canon, "item": item["name"], "selection": sel["name"] if sel else None,
                            "ranks": 0, "declared_ranks": ranks, "max_ranks": buildmodel._selection_max_ranks(item, sel),
                            "tier": item.get("tier"), "internal": key, "clickie": bool(item.get("clickie")),
                            "costs": (sel or {}).get("costs") or item.get("costs") or [1]}
            out.append(results[key])
        _clamp_tree_ranks(results, w)
    return out


# --------------------------------------------------------------------------- gear

def _slot_elements(gear_el):
    """``(slot tag, element)`` for every equipped item of an ``EquippedGear`` block, in a stable order."""
    items = {c.tag: c for c in gear_el if c.tag not in GEAR_SKIP_TAGS and not c.tag.startswith("Snapshot")
             and c.find("Name") is not None and _txt(c, "Name")}
    ordered = [t for t in SLOT_ORDER if t in items] + [t for t in items if t not in SLOT_ORDER]
    return [(t, items[t]) for t in ordered]


def _clean_name(text: str) -> str:
    """Single-line name without braces (the export grammar of ``gear.parse`` cannot carry them)."""
    return re.sub(r"\s+", " ", text.replace("{", "(").replace("}", ")")).strip()


def _set_name(text) -> str:
    """Gear set name safe for a ``[header]`` line (``gear.parse`` headers cannot hold brackets)."""
    return _clean_name(str(text).replace("[", "(").replace("]", ")"))


def _drift(embedded_el, cached: dict) -> list[str]:
    """Differences between the frozen copy in the file and the cache item of the same name (empty = identical)."""
    notes = []
    # a file MinLevel of 0 or 1 against an unset cache value is export noise (items without a level requirement)
    ml_file, ml_cache = _int(embedded_el, "MinLevel"), int(cached.get("min_level") or 0)
    if ml_file != ml_cache and not (ml_cache == 0 and ml_file <= 1):
        notes.append(f"MinLevel {_int(embedded_el, 'MinLevel')} vs {cached.get('min_level')}")

    def sig(buffs):
        return Counter(buffs)

    emb = sig([(_txt(b, "Type"), _txt(b, "Value1"), _txt(b, "BonusType")) for b in embedded_el.findall("Buff")])
    cac = sig([(b.get("name", ""), ("%g" % b["value1"]) if isinstance(b.get("value1"), float) else str(b.get("value1") or ""),
                b.get("bonus_type", "")) for b in cached.get("buffs") or ()])
    if emb != cac:
        only_file, only_cache = emb - cac, cac - emb
        notes.append("buffs only in file: " + (", ".join("/".join(x) for x in only_file) or "-")
                     + "; only in cache: " + (", ".join("/".join(x) for x in only_cache) or "-"))
    return notes


def _unique_set_names(sets) -> list[str]:
    """Importer names of the ``EquippedGear`` blocks; a repeated name (case-insensitive) gets a `` (2)`` suffix so index and name agree."""
    names: list[str] = []
    for i, g in enumerate(sets):
        base = n = _set_name(_txt(g, "Name")) or f"Set {i + 1}"
        k = 2
        while n.lower() in {x.lower() for x in names}:
            n, k = f"{base} ({k})", k + 1
        names.append(n)
    return names


def _pick_gear_set(wanted, gear_set, names: list, nsets: int, w: Warnings) -> int:
    """Index of the gear set to apply: ``wanted`` as an index or a (case-insensitive) name, else the first."""
    pick = 0
    if isinstance(wanted, int) and not isinstance(wanted, bool) and 0 <= wanted < nsets:
        pick = wanted
    elif isinstance(wanted, int) and not isinstance(wanted, bool) and gear_set is not None:
        w.add("gear", f"gear set index {gear_set} out of range (file has {nsets}); using the first. Fix: pass 0 to {nsets - 1} or a set name.")
    elif isinstance(wanted, str):
        wanted = _set_name(wanted)
        hit = [i for i, n in enumerate(names) if n.lower() == wanted.lower()]
        if hit:
            pick = hit[0]
        elif gear_set is not None and wanted.isascii() and wanted.isdigit() and int(wanted) < nsets:
            pick = int(wanted)                              # the CLI passes a string: a number that names no set is an index
        elif gear_set is not None:
            w.add("gear", f"gear set {gear_set!r} not found among {names}; using the first")
    return pick


def _emit_gear_set(g, i: int, pick: int, names: list, data, groups_by_type: dict, rep: dict,
                   lines: list, provenance: list, embedded: dict) -> None:
    """Append one ``EquippedGear`` block (header, slots, filigrees, blank line) to ``lines`` and its provenance."""
    from . import cache, gear as gearmod
    lines.append(f"[{names[i]}]")
    for slot, el in _slot_elements(g):
        raw_name = _txt(el, "Name")
        name = _clean_name(raw_name)
        matched, method = gearmod.match_item(name, data)
        augs = [a for a in el.findall("ItemAugment") if _txt(a, "SelectedAugment")]
        aug_names = [_clean_name(_txt(a, "SelectedAugment")) for a in augs]
        # [E] SelectedLevelIndex is the level the user chose for a level-scaled augment; "[level N]" after the brace carries it (gear.parse)
        aug_marks = [f" [level {_int(a, 'SelectedLevelIndex')}]" if _txt(a, "SelectedLevelIndex") else "" for a in augs]
        # [E] the file's own ItemAugment slot <Type>; "[slot Type]" after the level mark carries it (gear.parse, resolve_augments)
        aug_marks = [mark + (f" [slot {_txt(a, 'Type')}]" if _txt(a, "Type") and not re.search(r"[\[\]{}]", _txt(a, "Type")) else "")
                     for a, mark in zip(augs, aug_marks)]
        rec = {"set": names[i], "slot": slot, "name": raw_name, "augments": len(aug_names)}
        if matched:
            rec.update(source="cache", matched=matched, method=method or "exact")
            drift = _drift(el, data.items[matched])
            if drift:
                rec["drift"] = drift
        else:
            item = cache.parse_item(el, f"{raw_name} (embedded)", data.itembuffs, groups_by_type)
            item["embedded"] = True
            embedded.setdefault(raw_name, item)
            rec.update(source="embedded", matched=None, method=None)
        if i == pick:
            rep["items"]["total"] += 1
            if matched:
                rep["items"]["mapped"] += 1
                if rec.get("method") not in (None, "exact", "norm"):
                    rep["items"]["approx"][f"{raw_name} -> {matched}"] += 1
            else:
                rep["items"]["unmapped"][raw_name] += 1
        provenance.append(rec)
        lines.append("{%s}" % name)
        lines += ["    {%s}%s" % (a, mark) for a, mark in zip(aug_names, aug_marks)]
    for tag, label in (("Filigree", "Filigree"), ("ArtifactFiligree", "ArtifactFiligree")):
        for f in g.findall(tag):
            fname = _clean_name(_txt(f, "Name"))
            if fname:
                lines.append("<%s> {%s}" % (label, fname + (" (Rare)" if f.find("Rare") is not None else "")))
    lines.append("")


def _gear(build_el, active_name: str | None, rs: Resolver, data, w: Warnings, rep: dict, gear_set):
    """Gear text (export format, chosen set first), provenance list and embedded fallback items."""
    sets = build_el.findall("EquippedGear")
    names = _unique_set_names(sets)
    if not sets:
        w.add("gear", "no EquippedGear in file")
        return None, [], {}, names, None
    wanted = gear_set if gear_set is not None else active_name
    pick = _pick_gear_set(wanted, gear_set, names, len(sets), w)
    order = [pick] + [i for i in range(len(sets)) if i != pick]
    groups_by_type: dict = {}
    for gname, types in data.weapon_groups.items():
        for wtype in types:
            groups_by_type.setdefault(wtype, []).append(gname)
    lines: list[str] = []
    provenance: list[dict] = []
    embedded: dict[str, dict] = {}
    for i in order:
        _emit_gear_set(sets[i], i, pick, names, data, groups_by_type, rep, lines, provenance, embedded)
    return "\n".join(lines), provenance, embedded, names, names[pick]


def gear_result(build: Build, data=None, gear_set=None, rare=False):
    """``GearResult`` of an imported build, with embedded item copies available as fallbacks for names absent from the cache."""
    from . import cache, gear as gearmod
    data = data or cache.load()
    embedded = (build.raw or {}).get("embedded_items") or {}
    if embedded:
        data = copy.copy(data)
        data.items = {**data.items, **embedded}
    entries = gearmod.parse(build.gear_text or "")
    wanted = gear_set if gear_set is not None else (build.raw or {}).get("gear_set")
    names = (build.raw or {}).get("gear_sets") or []
    if isinstance(wanted, int) and not isinstance(wanted, bool) and 0 <= wanted < len(names):
        wanted = names[wanted]                               # an index is a file-order index (as in load); the text is reordered
    if isinstance(wanted, str):
        wanted = _set_name(wanted)                           # same sanitising as the headers written by _gear
    return gearmod.resolve(entries, build.level, data, gear_set=wanted, rare=rare)


def file_scenario(build: Build, scenario: dict | None = None) -> dict:
    """Scenario with the guild settings of the file, unless the scenario states a guild level itself.

    [E] ``ApplyGuildBuffs`` / ``GuildLevel`` of the ``.DDOBuild`` decide whether guild amenities apply and up to which level
    (``Build.cpp:5994-6090``). A scenario that carries ``guild_level`` keeps it (explicit what-if); otherwise a file with
    ``ApplyGuildBuffs=0`` turns the guild buffs off even when the scenario says ``boat``, and a file with the flag applies
    them up to its ``GuildLevel``. A file without guild fields leaves the scenario's own ``boat`` rule alone (D).
    """
    sc = dict(scenario or {})
    raw = build.raw or {}
    if sc.get("guild_level") is None and raw.get("apply_guild_buffs") is not None and raw.get("guild_level") is not None:
        sc["guild_level"] = int(raw["guild_level"]) if raw["apply_guild_buffs"] else 0
        sc["guild_level_source"] = "file"
    return sc


def compute(build: Build, scenario: dict | None = None):
    """``stats.compute`` of an imported build: embedded item fallbacks and the file's own guild settings."""
    from . import stats
    return stats.compute(build, file_scenario(build, scenario), gear=gear_result(build))


# --------------------------------------------------------------------------- main loader

def _new_report() -> dict:
    """Empty per-category mapping counters."""
    return {k: {"total": 0, "mapped": 0, "approx": Counter(), "unmapped": Counter()}
            for k in ("trees", "enhancements", "feats", "special", "items")}


def _stances(build_el) -> list[str]:
    """Names listed in ``ActiveStances`` (user stances; the engine adds automatic ones)."""
    block = build_el.find("ActiveStances")
    return [(s.text or "").strip() for s in (block if block is not None else ()) if (s.text or "").strip()]


def _file_race(race_raw: str, rs: Resolver, w: Warnings):
    """Canonical race of the file (``None`` when absent or unknown), with warnings."""
    race, how = rs.race(race_raw) if race_raw else (None, None)
    if not race_raw:
        w.add("race", "no <Race> in the file. Fix: pick a race in DDO Builder and save the file again.")
    elif race is None:
        w.add("race", f"race not in cache: {race_raw!r}")
    elif how == "approx":
        w.add("race", f"race matched approximately: {race_raw!r} -> {race!r}")
    return race


def _file_classes(class_raw: list, rs: Resolver, w: Warnings, total_level: int) -> tuple[list[str], dict[str, int]]:
    """``(classes_by_level, class_levels)`` of the heroic levels of the file, with warnings."""
    classes_by_level: list[str] = []
    for pos, cname in enumerate(class_raw, start=1):
        if cname in PSEUDO_CLASSES or pos > HEROIC:
            continue
        canon, _ = rs.cls(cname) if cname and cname != "Unknown" else (None, None)
        if canon is None:
            w.add("classes", f"level {pos}: class {cname!r} not usable (unknown or empty); level {pos} counts for no class. "
                             "Fix: pick a class for that level in DDO Builder.")
            classes_by_level.append("")                  # placeholder: keeps classes_by_level[i] = level i + 1 (feats, skills use file positions)
            continue
        classes_by_level.append(canon)
    class_levels: dict[str, int] = {}
    for c in classes_by_level:
        if c:
            class_levels[c] = class_levels.get(c, 0) + 1
    if len(classes_by_level) != min(total_level, HEROIC):
        w.add("classes", f"{len(classes_by_level)} heroic class levels for a level {total_level} build")
    return classes_by_level, class_levels


def _file_abilities(build_el, total_level: int, w: Warnings) -> tuple:
    """``(base_stats, point_buy, level_ups)`` of the file's ability spend, with a point-buy cost check."""
    spend = build_el.find("AbilitySpend")
    base_stats = {a: 8 + max(0, min(10, _int(spend, tag))) for a, tag in SPEND_TAGS.items()} if spend is not None else None
    budget = _int(spend, "AvailableSpend", 0) if spend is not None else 0
    point_buy = budget or (buildmodel.point_buy_cost(base_stats) if base_stats else None)
    if base_stats and budget:
        cost = buildmodel.point_buy_cost(base_stats)
        if cost is not None and cost > budget:
            w.add("stats", f"point-buy cost of the spend ({cost}) exceeds AvailableSpend ({budget})")
    ups: dict[int, str] = {}
    for lv in LEVEL_UP_TAGS:
        ability = buildmodel._ability(_txt(build_el, f"Level{lv}"))
        if ability and lv <= total_level:
            ups[lv] = ability
    return base_stats, point_buy, ups


def _file_past_lives(ch, life_el, rs: Resolver, w: Warnings, rep: dict, data) -> tuple:
    """``(past_lives, special_feats)`` from the character-scope feats, with a round-trip check of the past lives."""
    counts: Counter = Counter()
    _special_feats(ch, rs, w, rep, counts)
    _special_feats(life_el, rs, w, rep, counts)
    pairs, special_feats = _split_special(counts, rs, w)
    past = _past_lives(pairs, rs, w)
    stub = Build(name="", source="ddobuild", past_lives=past)
    expect = {f: n for f, n in counts.items() if rs.feats[f].get("acquire") in PAST_LIFE_ACQUIRE}
    got = buildmodel.past_life_feats(stub, data)
    for feat_name, n in sorted(expect.items()):
        want = min(n, int(rs.feats[feat_name].get("max_times") or buildmodel.PAST_LIFE_MAX))
        if got.get(feat_name, 0) != want:
            w.add("past_lives", f"round trip failed for {feat_name!r}: file {want}, rebuilt {got.get(feat_name, 0)}")
    return past, special_feats


def _warn_gear_provenance(embedded: dict, provenance: list, w: Warnings) -> None:
    """Warn about embedded copies and about cache items that differ from the file's frozen copy."""
    if embedded:
        w.add("gear", f"{len(embedded)} item(s) absent from the cache, embedded copy used: " + ", ".join(sorted(embedded)))
    drifted = [p for p in provenance if p.get("drift")]
    if drifted:
        w.add("gear", f"{len(drifted)} cache item(s) differ from the frozen copy in the file (cache preferred): "
                      + "; ".join(f"{p['name']} ({'; '.join(p['drift'])})" for p in drifted[:5]))


def load(path, life: int | None = None, build: int | None = None, level: int | None = None,
         gear_set=None, data=None) -> Build:
    """Load a ``.DDOBuild`` file into a :class:`Build`.

    ``life`` / ``build``: indices (default: ``ActiveLifeIndex`` / ``ActiveBuildIndex`` of the file). ``level``:
    pick the build snapshot of that level when the file has one, otherwise truncate classes/feats/level-ups to
    that level. ``gear_set``: name or index of the gear set to put first (default ``ActiveGear``).
    """
    path = Path(path)
    data = data or buildmodel._load_data()
    w, rs, rep = Warnings(), Resolver(data), _new_report()
    root = _read_root(path)
    ch, life_el, build_el, li, bi, truncate = _select(root, life, build, level, w)

    # race, alignment, classes ------------------------------------------------
    race_raw = _txt(life_el, "Race")
    race = _file_race(race_raw, rs, w)
    n_lt = len(build_el.findall("LevelTraining"))
    file_level = _int(build_el, "Level") or n_lt or buildmodel.DEFAULT_LEVEL
    if not 1 <= file_level <= MAX_LEVEL:
        clamped = max(1, min(MAX_LEVEL, file_level))
        w.add("level", f"<Level> {file_level} is outside 1..{MAX_LEVEL}; using {clamped}. Fix: correct the Level tag of the build in the file.")
        file_level = clamped
    upto = truncate if truncate is not None and truncate < n_lt else None
    total_level = truncate if upto is not None else file_level
    if truncate is not None and truncate > file_level:
        w.add("level", f"level {truncate} is above the last level of the build ({file_level}): using {file_level}")
    feats, class_raw, grid = _chosen_feats(build_el, rs, w, rep, upto)
    classes_by_level, class_levels = _file_classes(class_raw, rs, w, total_level)

    # abilities -----------------------------------------------------------------
    base_stats, point_buy, ups = _file_abilities(build_el, total_level, w)

    # special feats, past lives ---------------------------------------------------
    past, special_feats = _file_past_lives(ch, life_el, rs, w, rep, data)
    all_feats = special_feats + feats
    tomes = _tomes_and_ap(ch, special_feats, w)

    # trees ---------------------------------------------------------------------
    idx = _internal_index(rs)
    enh = _trees(build_el, "EnhancementSpendInTree", "enhancements", rs, w, rep, idx)
    des = _trees(build_el, "DestinySpendInTree", "destinies", rs, w, rep, idx)
    rea = _trees(build_el, "ReaperSpendInTree", "reaper", rs, w, rep, idx)

    # gear ----------------------------------------------------------------------
    active_gear = _txt(build_el, "ActiveGear") or None
    gear_text, provenance, embedded, set_names, set_used = _gear(build_el, active_gear, rs, data, w, rep, gear_set)
    _warn_gear_provenance(embedded, provenance, w)

    life_name = _txt(life_el, "Name") or f"{race or race_raw or 'Unnamed'} ({path.stem})"
    skill_tomes = {SKILL_TOME_NAMES.get(c.tag, c.tag): int((c.text or "0").strip() or 0)
                   for c in (ch.find("SkillTomes") if ch.find("SkillTomes") is not None else ())
                   if (c.text or "0").strip().lstrip("-").isdigit() and int(c.text) != 0}
    raw = {
        "file": path.name, "life_index": li, "build_index": bi,
        "lives": len(ch.findall("Life")), "builds_in_life": len(life_el.findall("Build")),
        "notes": _txt(build_el, "Notes"), "guild_level": _int(ch, "GuildLevel") if ch.find("GuildLevel") is not None else None,
        "apply_guild_buffs": bool(_int(ch, "ApplyGuildBuffs")) if ch.find("ApplyGuildBuffs") is not None else None,
        "skill_tomes": skill_tomes,
        "skills_grid": grid, "gear_sets": set_names, "gear_set": set_used, "active_gear": active_gear,
        "gear_provenance": provenance, "embedded_items": embedded,
        "epic_levels": sum(1 for c in class_raw if c in PSEUDO_CLASSES),
        "import_report": {k: {"total": v["total"], "mapped": v["mapped"], "approx": dict(v["approx"]),
                              "unmapped": dict(v["unmapped"])} for k, v in rep.items()},
    }
    result = Build(
        name=life_name, source="ddobuild", url=None, date=None, game_update=None, race=race or race_raw,
        alignment=_txt(life_el, "Alignment") or None, level=total_level, classes_by_level=classes_by_level,
        class_levels=class_levels, point_buy=point_buy, base_stats=base_stats, ability_level_ups=ups, tomes=tomes,
        feats=all_feats, enhancements=enh, destinies=des, reaper=rea, past_lives=past, gear_text=gear_text,
        stances=_stances(build_el), raw=raw)
    _check_budgets(result, w, raw)
    result.warnings = w.items
    return result


def _check_budgets(build: Build, w: Warnings, raw: dict) -> None:
    """Record AP spent per tree; warn when enhancement AP exceed 80 + racial + universal AP.

    Destiny points are recorded but not checked: the file's destiny budget also depends on epic past lives
    (``DestinyAPBonus`` effects) that the flat 76-91 range of ``buildmodel`` ignores [D].
    """
    spent = buildmodel.ap_spent(build.enhancements)
    dp = buildmodel.ap_spent(build.destinies)
    budget = buildmodel.HEROIC_AP + buildmodel.racial_ap_total(build) + min(
        build.tomes.get("universal_ap", 0), buildmodel.MAX_UNIVERSAL_AP)
    raw["rank_clamped"] = [{"tree": e["tree"], "item": e["item"], "declared": e["declared_ranks"], "kept": e["ranks"],
                            "clickie": bool(e.get("clickie"))}
                           for e in build.enhancements + build.destinies + build.reaper
                           if not e.get("unresolved") and e["declared_ranks"] > e["ranks"]]
    raw["ap_spent"] = {"enhancements": spent, "total": sum(spent.values()), "budget": budget,
                       "destinies": dp, "destiny_total": sum(dp.values())}
    if sum(spent.values()) > budget:
        w.add("ap", f"{sum(spent.values())} enhancement AP spent for {budget} available (80 + racial + universal)")


# --------------------------------------------------------------------------- reports

def import_report(build: Build, gear: bool = True, data=None) -> dict:
    """Per-category mapping counts ``{category: {total, mapped, approx, unmapped, rate}}`` (``rate`` = unmapped share).

    Categories: trees, enhancements, feats (chosen), special (character-scope feats), items (cache hits only: an
    embedded fallback counts as unmapped here), and with ``gear=True`` also augments and filigrees from
    ``gear.resolve`` coverage.
    """
    out = {}
    for cat, v in (build.raw.get("import_report") or {}).items():
        out[cat] = {**v, "rate": (v["total"] - v["mapped"]) / v["total"] if v["total"] else 0.0}
    if gear and build.gear_text:
        res = gear_result(build, data)
        cov = res.coverage
        for kind, label in (("augment", "augments"), ("filigree", "filigrees")):
            total = cov.get("lines_by_kind", {}).get(kind, 0)
            done = cov.get("resolved_by_kind", {}).get(kind, 0)
            miss = Counter(u.split(": ", 1)[1] for u in cov.get("unresolved", []) if u.startswith(kind + ":"))
            out[label] = {"total": total, "mapped": done, "approx": {}, "unmapped": dict(miss),
                          "rate": (total - done) / total if total else 0.0}
    return out


def _summary_mapping(report: dict) -> list[str]:
    """The ``Mapping (unmapped / total)`` block of the summary."""
    lines = ["Mapping (unmapped / total):"]
    for cat, v in report.items():
        miss = ", ".join(f"{k} x{n}" for k, n in list(v["unmapped"].items())[:6])
        lines.append(f"  {cat:<13} {v['total'] - v['mapped']:>3} / {v['total']:<4} ({100 * v['rate']:.1f}%)"
                     + (f"  unmapped: {miss}" if miss else ""))
    return lines


def _summary_head(build: Build, r: dict, ap: dict) -> list[str]:
    """The fixed header lines of the summary (identity, classes, stats, feats, trees)."""
    return [
        f"{build.name}: {build.race}, {build.alignment or 'alignment unknown'}, level {build.level}"
        f" (file {r['file']}, life {r['life_index']}/{r['lives']}, build {r['build_index']}/{r['builds_in_life']})",
        "Classes: " + (", ".join(f"{c} {n}" for c, n in build.class_levels.items()) or "none")
        + (f" + {r['epic_levels']} epic/legendary levels" if r.get("epic_levels") else ""),
        "Base stats: " + (", ".join(f"{a[:3]} {v}" for a, v in (build.base_stats or {}).items()) or "unknown")
        + f" (point buy {build.point_buy}); tomes " + ", ".join(f"{a[:3]} +{build.tomes.get(a, 0)}" for a in ABILITIES)
        + "; level-ups " + (", ".join(f"{lv}:{a[:3]}" for lv, a in sorted(build.ability_level_ups.items())) or "none"),
        f"Feats: {sum(1 for f in build.feats if not f.get('special'))} chosen, "
        f"{sum(1 for f in build.feats if f.get('special'))} special/granted",
        "Past lives: " + "; ".join(f"{k} {sum(v.values())} ({len(v)})" for k, v in build.past_lives.items()),
        f"Enhancements: {len(build.enhancements)} entries ({sum(ap.get('enhancements', {}).values())} AP in "
        f"{len(ap.get('enhancements', {}))} trees); destinies: {len(build.destinies)} entries "
        f"({ap.get('destiny_total', 0)} points); reaper: {len(build.reaper)} entries",
        "Trees: " + ", ".join(f"{t} {n}" for t, n in ap.get("enhancements", {}).items()),
        "Destinies: " + ", ".join(f"{t} {n}" for t, n in ap.get("destinies", {}).items()),
        "Stances (user): " + (", ".join(build.stances) or "none"),
    ]


def format_summary(build: Build, report: dict | None = None) -> str:
    """Human-readable English summary of an imported build."""
    r = build.raw
    ap = r.get("ap_spent", {})
    lines = _summary_head(build, r, ap)
    prov = r.get("gear_provenance") or []
    if prov:
        used = [p for p in prov if p["set"] == r.get("gear_set")]
        lines.append(f"Gear set {r.get('gear_set')!r} of {r.get('gear_sets')}: {len(used)} items, "
                     f"{sum(p['source'] == 'cache' for p in used)} from the cache, "
                     f"{sum(p['source'] == 'embedded' for p in used)} from the embedded copy")
    if report:
        lines += _summary_mapping(report)
    if build.warnings:
        lines.append(f"Warnings ({len(build.warnings)}):")
        lines += [f"  {x}" for x in build.warnings[:15]]
    return "\n".join(lines)


HEADLINE = ("str", "dex", "con", "int", "wis", "cha", "bab", "hp", "prr", "mrr", "mrr_eff", "dodge_eff", "ac",
            "fortification", "melee_power", "ranged_power", "doublestrike", "doubleshot", "sneak_dice", "alacrity",
            "universal_spell_power", "save_fort", "save_ref", "save_will", "sp", "healing_amp")


def main(argv=None) -> int:
    """CLI: ``python -m ddoengine.ddobuild_import <file> [--stats] [--scenario P_reaper]``."""
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ddoengine.ddobuild_import",
                                 description="Import a DDO Builder .DDOBuild file and summarise it.")
    ap.add_argument("file")
    ap.add_argument("--stats", action="store_true", help="also compute the StatSheet headline values")
    ap.add_argument("--scenario", default="P_reaper")
    ap.add_argument("--life", type=int)
    ap.add_argument("--build", type=int)
    ap.add_argument("--level", type=int)
    ap.add_argument("--gear-set")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        build = load(args.file, life=args.life, build=args.build, level=args.level, gear_set=args.gear_set)
    except (OSError, ValueError, SyntaxError) as exc:      # xml ParseError is a SyntaxError; a missing, empty or truncated file: one line and a Fix, no traceback
        print(f"cannot read {args.file}: {type(exc).__name__}: {exc}\nFix: give the path of an existing, complete .DDOBuild file (export it again from DDO Builder).", file=sys.stderr)
        return 2
    print(format_summary(build, import_report(build)))
    if args.stats:
        from . import scenario as scenario_mod
        sheet = compute(build, scenario_mod.get(args.scenario))
        print(f"\nStatSheet headline values (scenario {args.scenario}):")
        for key in HEADLINE:
            if key in sheet["values"]:
                print(f"  {key:<22} {sheet['values'][key]}")
        wm = sheet["values"].get("weapon_main")
        if wm:
            print(f"  weapon_main            {wm.get('name')} {wm.get('dice_n')}d{wm.get('dice_s')} [{wm.get('w')}W]")
        print(f"  gear coverage          {sheet['coverage']['gear'].get('resolved')}/{sheet['coverage']['gear'].get('lines')} lines")
        for text in sheet["warnings"][:10]:
            print("  !", text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
