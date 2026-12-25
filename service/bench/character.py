"""The character of a build as plain data: :func:`read` it from a loaded build, :func:`check` one sent by the page,
:func:`apply` it to a build and :func:`blank` a build of kind ``new``.

A character sent back unchanged gives the build itself. A changed one is rebuilt the way the loaders of ``ddoengine.buildmodel``
and ``ddoengine.ddobuild_import`` build it: an entry that did not change is the loader's own, a new one has the fields theirs have,
and class counts, spent points and the loader warnings of the changed parts are worked out again. Game rules are not judged here:
``ddoengine.legal`` lists what a character breaks, this module only refuses what cannot be read."""
from __future__ import annotations

import collections
import dataclasses
import math
import unicodedata

from ..errors import ServiceError
from . import texts

ABILITIES = ("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma")
PAST_GROUPS = ("class", "race", "epic", "iconic")
TREE_LISTS = {"enhancements": ("class", "racial", "universal"), "destinies": ("destiny",), "reaper": ("reaper",)}
KEYS = ("name", "race", "alignment", "level", "classes", "points", "scores", "raises", "tomes", "past_lives", "skills", "feats",
        "unlocks", "enhancements", "destinies", "reaper", "stances", "skill_tomes")
NAME_MAX = 200
LEVEL_MAX, HEROIC = 40, 20
#: the highest level of the game; a character above it is reported, not refused
LEVEL_CAP = 36
FEATS_MAX, UNLOCKS_MAX, ENTRIES_MAX, SKILLS_MAX, RANKS_MAX = 60, 100, 400, 40, 20
STANCES_MAX, SKILL_TOME_MAX = 80, 20
#: tome key -> highest number accepted (a rule may allow less: the checker says so)
TOMES = {**dict.fromkeys(ABILITIES, 20), "racial_ap": 10, "universal_ap": 10, "destiny_points": 40, "racial_ap_total": 30}
#: tome counter -> the level-0 feat a .DDOBuild holds for it (the feat carries the effect)
COUNTERS = {"racial_ap": "Inherent Racial Action Point", "universal_ap": "Inherent Universal Action Point",
            "destiny_points": "Tome of Destiny"}
UNLOCK_ACQUIRE = ("Special", "EpicDestinyTree", "UniversalTree", "Favor")
NEW_POINTS = 32


def _bad(message: str, fix: str = "Send the character as the answer gave it.") -> ServiceError:
    return ServiceError("bad_request", message, fix)


# --------------------------------------------------------------------------- read

def _is_unlock(feat: dict) -> bool:
    return bool(feat.get("special")) and not feat.get("level")


def _entry_id(entry: dict):
    return entry.get("internal") or entry.get("item")


def _entry_value(entry: dict) -> dict:
    out = {"tree": entry.get("tree"), "id": _entry_id(entry), "pick": entry.get("selection"), "ranks": entry.get("ranks")}
    if (entry.get("declared_ranks") or 0) > (entry.get("ranks") or 0) > 0:       # a file older than a cut of the maximum: its points count as spent
        out["declared"] = min(entry["declared_ranks"], RANKS_MAX)
    return out


def _skills_value(grid):
    """The skill grid as lists of the heroic levels (no skill point is bought past level 20); None when the build has no grid."""
    if not isinstance(grid, dict):
        return None
    return {str(skill): [p if isinstance(p, (int, float)) else 0 for p in list(points or ())[:HEROIC]] for skill, points in grid.items()}


def _one_line(text) -> str:
    """``text`` with a space for every control, formatting and line-break character: a file may hold them, a request may not."""
    return "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") else c for c in text or "")


def read(build) -> dict:
    """The Character of a loaded build."""
    lives = build.past_lives or {}
    return {
        "name": _one_line(build.name)[:NAME_MAX], "race": build.race or "", "alignment": build.alignment, "level": build.level,
        "classes": list(build.classes_by_level or []), "points": build.point_buy,
        "scores": None if build.base_stats is None else dict(build.base_stats),
        "raises": {str(level): ability for level, ability in (build.ability_level_ups or {}).items()},
        "tomes": dict(build.tomes or {}),
        "past_lives": {group: dict(lives.get(group) or {}) for group in PAST_GROUPS},
        "skills": _skills_value((build.raw or {}).get("skills_grid")),
        "feats": [{"level": f.get("level"), "slot": f.get("slot"), "name": f.get("name")} for f in build.feats or [] if not _is_unlock(f)],
        "unlocks": [f.get("name") for f in build.feats or [] if _is_unlock(f)],
        **{key: [_entry_value(e) for e in getattr(build, key) or []] for key in TREE_LISTS},
        "stances": list(dict.fromkeys(_one_line(s)[:NAME_MAX] for s in build.stances or [] if s)),
        "skill_tomes": {skill: n for skill, n in ((build.raw or {}).get("skill_tomes") or {}).items() if n},
    }


# --------------------------------------------------------------------------- check

def _text(value, what: str, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > NAME_MAX or (not value and not empty) \
            or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in value):
        raise _bad(f"{what} must be a text of at most {NAME_MAX} characters")
    return value


def _int(value, what: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise _bad(f"{what} must be a whole number from {lo} to {hi}")
    return value


def _list(value, what: str, limit: int) -> list:
    if not isinstance(value, list) or len(value) > limit:
        raise _bad(f"{what} must be a list of at most {limit} entries", f"Send at most {limit} entries.")
    return value


def _dict(value, what: str, limit: int, keys: tuple = ()) -> dict:
    if not isinstance(value, dict) or len(value) > limit or (keys and any(k not in keys for k in value)):
        raise _bad(f"{what} must be an object" + (f" with the keys {', '.join(keys)}" if keys else f" of at most {limit} entries"))
    return value


def _unknown(what: str, name) -> ServiceError:
    return _bad(f"unknown {what} {texts.shown(name)}", "Pick a name from the lists of the page.")


class _Known:
    """What the opened build already holds: a name the game data does not have stays accepted there."""

    def __init__(self, value: dict | None):
        v = value or {}
        self.new = value is None            # no opened build: the character may come from a file the request does not hold
        self.stances, self.skill_tomes = v.get("stances") or [], v.get("skill_tomes") or {}
        self.race, self.alignment = v.get("race"), v.get("alignment")
        self.classes = set(v.get("classes") or ())
        self.class_list = v.get("classes")
        self.feats = {f["name"] for f in v.get("feats") or ()}
        self.slots = {f["slot"] for f in v.get("feats") or ()}
        self.unlocks = set(v.get("unlocks") or ())
        self.lives = {g: set((v.get("past_lives") or {}).get(g) or ()) for g in PAST_GROUPS}
        self.skills = set(v.get("skills") or ())
        self.racial_total = (v.get("tomes") or {}).get("racial_ap_total")
        self.copies = {key: collections.Counter((e["tree"], e["id"]) for e in v.get(key) or ()) for key in TREE_LISTS}
        self.entries = {key: {(e["tree"], e["id"]): e["pick"] for e in v.get(key) or ()} for key in TREE_LISTS}


def _slot_kinds(data) -> set:
    from ddoengine.legal import rules
    kinds = {"Standard", rules.ALTER_DARK_GIFT}
    for table in (data.classes, data.races):
        for row in table.values():
            kinds.update(s["type"] for s in row.get("feat_slots") or ())
    return kinds


def _past_names(data) -> dict:
    """``{group: names}`` a past life can have."""
    races = {name: bool(r.get("iconic_classes")) for name, r in data.races.items()}
    return {"class": {n for n, c in data.classes.items() if not c.get("not_heroic") and n != "Unknown"},
            "race": {n for n, iconic in races.items() if not iconic}, "iconic": {n for n, iconic in races.items() if iconic},
            "epic": {n.rsplit(": ", 1)[-1] for n, f in data.feats.items() if f.get("acquire") == "EpicPastLife"}}


def _check_classes(value, level: int, data, known: _Known) -> list:
    classes = _list(value, "classes", LEVEL_MAX)
    for name in classes:
        _text(name, "a class", empty=True)
        if name in ("", "Unknown") or name in known.classes:
            continue
        if name not in data.classes or data.classes[name].get("not_heroic"):
            raise _unknown("class", name)
    if classes != known.class_list and len(classes) > min(level, HEROIC):
        raise _bad(f"a level {level} character has at most {min(level, HEROIC)} class levels", "Send one class per heroic level.")
    return list(classes)


def _check_scores(value, what: str = "scores") -> dict | None:
    if value is None:
        return None
    _dict(value, what, len(ABILITIES), ABILITIES)
    if len(value) != len(ABILITIES):
        raise _bad("scores must hold the six abilities")
    return {a: _int(value[a], f"the score of {a}", 0, 100) for a in ABILITIES}


def _check_raises(value) -> dict:
    out = {}
    for level, ability in _dict(value, "raises", LEVEL_MAX).items():
        if isinstance(level, int) and not isinstance(level, bool):
            level = str(level)
        if not isinstance(level, str) or not level.isascii() or not level.isdigit() or len(level) > 2 or not 1 <= int(level) <= LEVEL_MAX:
            raise _bad(f"raises are listed by character level, 1 to {LEVEL_MAX}")
        if ability not in ABILITIES:
            raise _unknown("ability", ability)
        out[str(int(level))] = ability
    return out


def _check_past_lives(value, data, known: _Known) -> dict:
    _dict(value, "past_lives", len(PAST_GROUPS), PAST_GROUPS)
    names = _past_names(data)
    out: dict = {g: {} for g in PAST_GROUPS}
    for group, lives in value.items():
        for name, count in _dict(lives, f"past_lives.{group}", ENTRIES_MAX).items():
            _text(name, "a past life")
            if name not in names[group] and name not in known.lives[group]:
                raise _unknown(f"{group} past life", name)
            out[group][name] = _int(count, f"the count of {name}", 0, 3)
    return out


def _check_skills(value, known: _Known) -> dict | None:
    if value is None:
        return None
    from ddoengine.stats.consts import SKILL_ABILITY
    out = {}
    for name, ranks in _dict(value, "skills", SKILLS_MAX).items():
        _text(name, "a skill")
        if name not in SKILL_ABILITY and name not in known.skills:
            raise _unknown("skill", name)
        for p in _list(ranks, f"the ranks of {name}", RANKS_MAX):
            if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 100 or not math.isfinite(p):
                raise _bad(f"the ranks of {name} must be numbers from 0 to 100")
        out[name] = list(ranks)
    return out


def _check_stances(value) -> list:
    """The stances saved in the build. A name this build does not offer switches nothing on, as in a file."""
    out = [_text(s, "a stance") for s in _list(value, "stances", STANCES_MAX)]
    return list(dict.fromkeys(out))


def _check_skill_tomes(value, known: _Known) -> dict:
    from ddoengine.stats.consts import SKILL_ABILITY
    out = {}
    for name, n in _dict(value, "skill_tomes", SKILLS_MAX).items():
        _text(name, "a skill")
        if name not in SKILL_ABILITY and name not in known.skill_tomes:
            raise _unknown("skill", name)
        out[name] = _int(n, f"the skill tome of {name}", 0, SKILL_TOME_MAX)
    return {name: n for name, n in out.items() if n}


def _check_feats(value, data, known: _Known) -> list:
    slots = _slot_kinds(data)
    out = []
    for row in _list(value, "feats", FEATS_MAX):
        _dict(row, "a feat", 3, ("level", "slot", "name"))
        name, level, slot = _text(row.get("name"), "a feat name"), row.get("level"), row.get("slot")
        if name not in data.feats and name not in known.feats:
            raise _unknown("feat", name)
        if level is not None:
            _int(level, f"the level of {name}", 0, LEVEL_MAX)
        if slot is not None and _text(slot, "a slot kind") not in slots and slot not in known.slots:
            raise _unknown("slot kind", slot)
        out.append({"level": level, "slot": slot, "name": name})
    return out


def _check_unlocks(value, data, known: _Known) -> list:
    for name in _list(value, "unlocks", UNLOCKS_MAX):
        _text(name, "an unlock")
        if name not in known.unlocks and (data.feats.get(name) or {}).get("acquire") not in UNLOCK_ACQUIRE:
            raise _unknown("unlock", name)
    return list(value)


def _check_entries(value, key: str, data, known: _Known) -> list:
    from ddoengine import legal
    by_tree = legal.index(data).items_by_tree
    out = []
    listed: collections.Counter = collections.Counter()
    for row in _list(value, key, ENTRIES_MAX):
        _dict(row, f"an entry of {key}", 5, ("tree", "id", "pick", "ranks", "declared"))
        tree, ident = _text(row.get("tree"), "a tree"), _text(row.get("id"), "an id")
        pick = None if row.get("pick") is None else _text(row["pick"], "a pick", empty=True)
        listed[(tree, ident)] += 1
        if listed[(tree, ident)] > max(1, known.copies[key][(tree, ident)]):
            raise _bad(f"{texts.shown(ident)} of {texts.shown(tree)} is listed twice", "Send one entry per element, with its number of ranks.")
        ranks = _int(row.get("ranks"), f"the ranks of {ident}", 0 if (tree, ident) in known.entries[key] else 1, RANKS_MAX)
        item = None
        if (data.trees.get(tree) or {}).get("kind", "class") in TREE_LISTS[key]:
            item = (by_tree.get(tree) or {}).get(ident)
        if (tree, ident) not in known.entries[key]:
            if tree not in data.trees or (data.trees[tree].get("kind", "class") not in TREE_LISTS[key]):
                raise _unknown(f"tree of {key}", tree)
            if item is None and not known.new:
                raise _unknown(f"element of {tree}", ident)
        if pick is not None and pick != known.entries[key].get((tree, ident)) \
                and pick not in [s.get("name") for s in (item or {}).get("selections") or ()]:
            raise _unknown(f"pick of {ident}", pick)
        out.append({"tree": tree, "id": ident, "pick": pick, "ranks": ranks})
        if row.get("declared") is not None and _int(row["declared"], f"the declared ranks of {ident}", 1, RANKS_MAX) > ranks > 0:
            out[-1]["declared"] = row["declared"]
    return out


def check(value, data, base=None) -> dict:
    """``value`` normalised (every key present); ``ServiceError("bad_request")`` for an unknown name, id or slot kind or an
    impossible number, never for a broken game rule. ``base``: the opened build, whose own names are always accepted."""
    _dict(value, "character", len(KEYS), KEYS)
    for key in ("race", "level", "classes"):
        if key not in value:
            raise _bad(f"character.{key} is missing")
    known = _Known(None if base is None else read(base))
    total = 0
    for key in TREE_LISTS:
        total += len(_list(value.get(key, []), key, ENTRIES_MAX))
    if total > ENTRIES_MAX:
        raise _bad(f"the three tree lists hold at most {ENTRIES_MAX} entries together")
    race = _text(value["race"], "the race", empty=True)
    if race != known.race and race not in data.races:
        raise _unknown("race", race)
    alignment = value.get("alignment")
    if alignment is not None:
        from ddoengine.legal import rules
        _text(alignment, "the alignment", empty=True)
        if alignment != known.alignment and alignment not in rules.PLAYABLE_ALIGNMENTS:
            raise _unknown("alignment", alignment)
    level = _int(value["level"], "the level", 1, LEVEL_MAX)
    points = value.get("points")
    if points is not None:
        _int(points, "points", 0, 100)
    tomes = _dict(value.get("tomes", {}), "tomes", len(TOMES), tuple(TOMES))
    if "racial_ap_total" in tomes and tomes["racial_ap_total"] != known.racial_total:
        raise _bad("a racial action point total comes with a build file and cannot be set here", "Leave tomes.racial_ap_total out.")
    return {
        "name": _text(value.get("name", ""), "the name", empty=True), "race": race, "alignment": alignment, "level": level,
        "classes": _check_classes(value["classes"], level, data, known), "points": points, "scores": _check_scores(value.get("scores")),
        "raises": _check_raises(value.get("raises", {})),
        "tomes": {k: _int(v, f"the tome {k}", 0, TOMES[k]) for k, v in tomes.items()},
        "past_lives": _check_past_lives(value.get("past_lives", {}), data, known),
        "skills": _check_skills(value.get("skills"), known),
        "feats": _check_feats(value.get("feats", []), data, known), "unlocks": _check_unlocks(value.get("unlocks", []), data, known),
        **{key: _check_entries(value.get(key, []), key, data, known) for key in TREE_LISTS},
        # an older page leaves these two out: the build keeps its own
        "stances": _check_stances(value.get("stances", known.stances)),
        "skill_tomes": _check_skill_tomes(value.get("skill_tomes", known.skill_tomes), known),
    }


# --------------------------------------------------------------------------- rebuild

def _take(pool: dict, key):
    """The next original entry under ``key`` of ``pool`` (``{key: [entries]}``), or None."""
    rows = pool.get(key)
    return rows.pop(0) if rows else None


def _in_order(original: list, matched: dict, new: list) -> list:
    """The kept entries (``matched``: ``{id(original entry): the entry to keep}``) in the order of the build, then the new ones."""
    return [matched[id(e)] for e in original if id(e) in matched] + new


def _class_at(classes: list, level):
    """The class label of a feat taken at ``level``."""
    if not level:
        return None
    if level <= HEROIC:
        return classes[level - 1] if level <= len(classes) else None
    return "Epic" if level <= 30 else "Legendary"


def _feats(build, value: dict, classes: list, data) -> list:
    original = list(build.feats or [])
    chosen: dict = collections.defaultdict(list)
    unlocks: dict = collections.defaultdict(list)
    for f in original:
        if _is_unlock(f):
            unlocks[f.get("name")].append(f)
        else:
            chosen[(f.get("level"), f.get("name"), f.get("slot"))].append(f)
    matched, new = {}, []
    for name in value["unlocks"]:
        entry = _take(unlocks, name)
        if entry is None:
            new.append(_unlock(name, data))
        else:
            matched[id(entry)] = entry
    moved = classes != list(build.classes_by_level or [])
    for row in value["feats"]:
        entry = _take(chosen, (row["level"], row["name"], row["slot"]))
        if entry is None:
            new.append({"level": row["level"], "name": row["name"], "slot": row["slot"], "class": _class_at(classes, row["level"])})
            continue
        kept, level = entry, entry.get("level")
        if moved and entry.get("class") and level and level <= HEROIC and _class_at(classes, level) not in (None, entry["class"]):
            kept = dict(entry, **{"class": _class_at(classes, level)})
        matched[id(entry)] = kept
    return _in_order(original, matched, new)


def _unlock(name: str, data) -> dict:
    return {"level": 0, "name": name, "slot": (data.feats.get(name) or {}).get("acquire"), "class": None, "special": True}


def _counters(build, value: dict, before: dict, feats: list, tomes: dict, data) -> tuple:
    """``(feats, tomes)`` with the AP and destiny tomes and their counter feats saying the same number: the one that was changed."""
    for key, name in COUNTERS.items():
        now = value["tomes"].get(key)
        held = sum(1 for f in feats if _is_unlock(f) and f.get("name") == name)
        if now != before["tomes"].get(key):
            want = now or 0
            while held > want:
                at = next(i for i in range(len(feats) - 1, -1, -1) if _is_unlock(feats[i]) and feats[i].get("name") == name)
                del feats[at]
                held -= 1
            feats += [_unlock(name, data) for _ in range(want - held)]
        elif held != before["unlocks"].count(name):
            tomes = dict(tomes)
            if held:
                tomes[key] = held
            else:
                tomes.pop(key, None)
    return feats, tomes


def _entries(build, value: dict, key: str, data) -> list:
    from ddoengine import buildmodel, legal
    original = list(getattr(build, key) or [])
    pool: dict = collections.defaultdict(list)
    for e in original:
        pool[(e.get("tree"), _entry_id(e))].append(e)
    by_tree = legal.index(data).items_by_tree
    from_file = "life_index" in (build.raw or {})
    matched, new = {}, []
    for row in value[key]:
        entry = _take(pool, (row["tree"], row["id"]))
        if entry is not None and entry.get("selection") == row["pick"] and entry.get("ranks") == row["ranks"]:
            matched[id(entry)] = entry
            continue
        item = (by_tree.get(row["tree"]) or {}).get(row["id"])
        if item is None:                       # an element the game data does not have, kept from the build
            made = dict(entry or {"tree": row["tree"], "item": row["id"], "unresolved": True}, selection=row["pick"], ranks=row["ranks"])
        else:
            selection = next((s for s in item.get("selections") or () if s.get("name") == row["pick"]), None)
            most = buildmodel._selection_max_ranks(item, row["pick"])
            costs = (selection or {}).get("costs") or item.get("costs") or [1]
            ranks = min(row["ranks"], most)
            declared = row.get("declared", 0) if ranks == most else 0
            made = {"tree": row["tree"], "item": item["name"], "selection": row["pick"], "ranks": ranks, "declared_ranks": max(row["ranks"], declared),
                    "max_ranks": most, "tier": item.get("tier"), "internal": item["internal"], "costs": costs,
                    "ap": buildmodel._ap(costs, ranks)}
            if from_file:
                made["clickie"] = bool(item.get("clickie"))
        if entry is None:
            new.append(made)
        else:
            matched[id(entry)] = made
    return _in_order(original, matched, new)


def _merged(original: dict, wanted: dict) -> dict:
    """``wanted`` in the key order of ``original``."""
    return {**{k: wanted[k] for k in original if k in wanted}, **{k: v for k, v in wanted.items() if k not in original}}


#: changed part of the character -> loader warnings that no longer describe the build
_STALE = {"race": ("race",), "level": ("level", "level_ups"), "classes": ("classes",), "points": ("stats",), "scores": ("stats",),
          "raises": ("level_ups",), "tomes": ("tomes", "ap"), "past_lives": ("past_lives", "ap"), "feats": ("feats", "special_feats"),
          "unlocks": ("feats", "special_feats"), "enhancements": ("trees", "rank", "ap", "enhancements"),
          "destinies": ("trees", "rank", "ap", "enhancements"), "reaper": ("trees", "rank", "enhancements")}


def _rebuild(build, value: dict, data):
    """A copy of ``build`` holding the checked character ``value``; ``build`` itself is not touched."""
    from ddoengine import buildmodel, ddobuild_import
    before = read(build)
    changed = {key for key in KEYS if value[key] != before[key]}
    raw = dict(build.raw or {})
    out: dict = {"race": value["race"] if "race" in changed else build.race,
                 "alignment": value["alignment"], "level": value["level"], "point_buy": value["points"],
                 "base_stats": None if value["scores"] is None else dict(value["scores"]),
                 "ability_level_ups": {int(k): v for k, v in sorted(value["raises"].items(), key=lambda kv: int(kv[0]))}}
    if "name" in changed:
        out["name"] = value["name"]
    classes = list(value["classes"])
    out["classes_by_level"] = classes
    if "classes" in changed:
        out["class_levels"] = dict(collections.Counter(c for c in classes if c))
    if "level" in changed and "epic_levels" in raw:
        raw["epic_levels"] = max(0, value["level"] - HEROIC)
    tomes = dict(value["tomes"])
    lives = build.past_lives or {}
    out["past_lives"] = {g: _merged(lives.get(g) or {}, {n: c for n, c in value["past_lives"][g].items() if c}) for g in PAST_GROUPS}
    feats = _feats(build, value, classes, data)
    out["feats"], out["tomes"] = _counters(build, value, before, feats, tomes, data)
    for key in TREE_LISTS:
        out[key] = _entries(build, value, key, data)
    if "skills" in changed:
        if value["skills"] is None:
            raw.pop("skills_grid", None)
        else:
            raw["skills_grid"] = {k: list(v) for k, v in value["skills"].items()}
    if "stances" in changed:
        out["stances"] = list(value["stances"])
    if "race" in changed:                 # a .DDOBuild lists the race among its stances
        out["stances"] = [out["race"] if build.race and s == build.race else s for s in out.get("stances", build.stances)]
    if "skill_tomes" in changed:
        raw["skill_tomes"] = dict(value["skill_tomes"])
    stale = tuple(f"[{c}]" for key in changed for c in _STALE.get(key, ()))
    warnings = [w for w in build.warnings or [] if not str(w).startswith(stale)] if stale else list(build.warnings or [])
    made = dataclasses.replace(build, raw=raw, warnings=warnings, **out)
    if changed & {"enhancements", "destinies", "reaper", "tomes", "past_lives", "unlocks"}:
        found = buildmodel.Warnings()
        budgets = ddobuild_import._check_budgets if "life_index" in raw else buildmodel._check_budgets
        budgets(made, found, raw)
        made.warnings = warnings + [w for w in found.items if w not in warnings]
    return made


def apply(build, value, data=None):
    """``build`` with the character ``value``: the same object when ``value`` is None or equals ``read(build)``, else a copy
    (``build`` is never changed)."""
    if value is None or value == read(build):
        return build
    if data is None:
        from ddoengine import cache
        data = cache.load()
    return _rebuild(build, check(value, data, base=build), data)


def blank(value, data=None):
    """The build of kind ``new`` holding ``value``: no file, no gear. What ``value`` leaves out starts empty (scores of 8, no
    tome, no past life, no skill rank)."""
    from ddoengine import buildmodel
    if not isinstance(value, dict):
        raise _bad("a new build needs its character", "Choose a race, a class and a level first.")
    if data is None:
        from ddoengine import cache
        data = cache.load()
    full = dict(value)
    if full.get("points") is None:
        offered = (data.races.get(full.get("race")) if isinstance(full.get("race"), str) else None) or {}
        pools = offered.get("build_points") or [NEW_POINTS]
        full["points"] = NEW_POINTS if NEW_POINTS in pools else pools[0]
    if full.get("scores") is None:
        full["scores"] = dict.fromkeys(ABILITIES, 8)
    if full.get("tomes") is None:
        full["tomes"] = dict.fromkeys(ABILITIES, 0)
    if full.get("skills") is None:
        full["skills"] = {}
    checked = check(full, data)
    empty = buildmodel.Build(name="", source="new", race="", level=checked["level"], raw={})
    made = _rebuild(empty, checked, data)
    made.raw["skills_grid"] = {k: list(v) for k, v in checked["skills"].items()}
    # what the file loader notes: ranks above the maximum of today, and an element the game data does not have (it counts for nothing)
    made.raw["rank_clamped"] = [{"tree": e["tree"], "item": e["item"], "declared": e["declared_ranks"], "kept": e["ranks"], "clickie": False}
                                for key in TREE_LISTS for e in getattr(made, key) if not e.get("unresolved") and e["declared_ranks"] > e["ranks"]]
    made.warnings += [f"[enhancements] enhancement not in cache: {e['tree']!r} / {e['item']!r}" for key in TREE_LISTS
                      for e in getattr(made, key) if e.get("unresolved")]
    return made
