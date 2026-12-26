"""View "character": what the editor shows of a character (lists, slots, budgets, broken rules) and the four
changes the server makes itself (``ask``: the feats of a slot, ``fix``, ``take`` back a rank, ``draft`` a starting character).

No sheet and no damage: a few hundredths of a second. Every rule, slot, cost and budget comes from ``ddoengine.legal``; this
module only puts them in order and in words."""
from __future__ import annotations

import collections
import copy
import dataclasses
import math
import re
import types

from ..errors import ServiceError
from . import character, source, state, texts

SCHEMA = 1
ABILITIES = character.ABILITIES
#: checker codes that are shown although the checker holds them as warnings (an input the build does not say makes them soft), when the
#: opened build did not already have them: what the data of a build lacks is not a rule the player broke
ALSO_SHOWN = frozenset(("skill.grid", "item.choice_link", "ap.budget", "dp.budget", "reaper.budget"))
NEVER_FIXED = frozenset(("class.max3", "class.archetype_with_base", "class.two_variants_same_base", "class.unknown", "race.unknown", "alignment.none"))
TREE_KINDS = {"enhancements": ("class", "racial", "universal"), "destinies": ("destiny",), "reaper": ("reaper",)}
KIND_PART = {kind: part for part, kinds in TREE_KINDS.items() for kind in kinds}
FIX_ROUNDS = 400

#: fighting style -> the order creation points go to (a default of the starting character, not a rule)
STYLE_ABILITIES = {
    "melee-thf": ("Strength", "Constitution", "Dexterity"), "melee-twf": ("Dexterity", "Constitution", "Strength"),
    "melee-swf": ("Strength", "Constitution", "Dexterity"), "melee-snb": ("Strength", "Constitution", "Dexterity"),
    "handwraps": ("Wisdom", "Constitution", "Dexterity", "Strength"), "bow": ("Dexterity", "Constitution", "Wisdom"),
    "crossbow": ("Dexterity", "Intelligence", "Constitution"), "repeater": ("Dexterity", "Intelligence", "Constitution"),
    "thrower": ("Dexterity", "Strength", "Constitution"), "tank": ("Constitution", "Strength", "Dexterity"),
}
SPELL_STYLES = ("caster", "dc-caster", "caster-cold", "ki-caster", "warlock-eb", "healer")
CAST_ABILITY = {"Wizard": "Intelligence", "Artificer": "Intelligence", "Alchemist": "Intelligence", "Sorcerer": "Charisma",
                "Warlock": "Charisma", "Acolyte of the Skin": "Charisma", "Bard": "Charisma", "Stormsinger": "Charisma",
                "Favored Soul": "Charisma", "Wild Mage": "Charisma", "Paladin": "Charisma", "Sacred Fist": "Wisdom",
                "Cleric": "Wisdom", "Dark Apostate": "Wisdom", "Druid": "Wisdom", "Blight Caster": "Wisdom", "Ranger": "Wisdom"}
_TWO = ("Two Weapon Fighting", "Improved Two Weapon Fighting", "Greater Two Weapon Fighting")
_SPELLS = ("Maximize Spell", "Empower Spell", "Quicken Spell", "Heighten Spell", "Spell Penetration", "Greater Spell Penetration",
           "Intensify Spell", "Toughness", "Epic Spell Penetration")
#: fighting style -> the feats a starting character asks the engine to place, in order; one it may not take is left out
STYLE_FEATS = {
    "melee-thf": ("Power Attack", "Two Handed Fighting", "Cleave", "Great Cleave", "Improved Two Handed Fighting",
                  "Improved Critical: Slashing Weapons", "Greater Two Handed Fighting", "Overwhelming Critical", "Toughness"),
    "melee-twf": _TWO + ("Power Attack", "Improved Critical: Slashing Weapons", "Overwhelming Critical", "Toughness"),
    "melee-swf": ("Single Weapon Fighting", "Precision", "Improved Single Weapon Fighting", "Improved Critical: Piercing Weapons",
                  "Greater Single Weapon Fighting", "Overwhelming Critical", "Toughness"),
    "melee-snb": ("Shield Mastery", "Power Attack", "Improved Shield Bash", "Improved Shield Mastery",
                  "Improved Critical: Slashing Weapons", "Overwhelming Critical", "Toughness"),
    "handwraps": _TWO + ("Power Attack", "Improved Critical: Bludgeoning Weapons", "Stunning Fist", "Overwhelming Critical", "Toughness"),
    "bow": ("Point Blank Shot", "Rapid Shot", "Precise Shot", "Manyshot", "Improved Critical: Ranged Weapons", "Improved Precise Shot",
            "Overwhelming Critical", "Toughness"),
    "crossbow": ("Point Blank Shot", "Rapid Reload", "Rapid Shot", "Precise Shot", "Improved Critical: Ranged Weapons",
                 "Improved Precise Shot", "Overwhelming Critical", "Toughness"),
    "thrower": ("Point Blank Shot", "Quick Draw", "Precise Shot", "Power Attack", "Improved Critical: Thrown Weapons",
                "Overwhelming Critical", "Toughness"),
    "tank": ("Shield Mastery", "Toughness", "Power Attack", "Improved Shield Mastery"),
}
STYLE_FEATS["repeater"] = STYLE_FEATS["crossbow"]
#: skills a starting character puts its ranks in first (class skills only), after the ones its feats ask for
STYLE_SKILLS = {"melee-swf": ("Balance",), "bow": ("Spot",), "melee-twf": ("Balance",)}
SKILL_ORDER = ("Concentration", "Spellcraft", "Use Magic Device", "Balance", "Tumble", "Jump", "Intimidate", "Heal", "Search",
               "Disable Device", "Spot", "Open Lock", "Perform", "Listen", "Hide", "Move Silently", "Diplomacy", "Bluff",
               "Haggle", "Swim", "Repair")


class _Ctx:
    """One character, resolved once: the data, the engine's model and its check."""

    def __init__(self, build, data, known: frozenset = frozenset(), opened=None):
        from ddoengine import legal
        from ddoengine.legal.declared import declared_access
        self.legal, self.build, self.data, self.known = legal, build, data, known
        self.opened = opened          # the build as opened; None for a new one
        self.level = max(1, min(character.LEVEL_CAP, int(build.level or character.LEVEL_CAP)))
        self.acc = declared_access(build)
        self.value = character.read(build)
        self.idx = legal.index(data)
        self._model = None
        self._report = None

    @property
    def model(self):
        if self._model is None:
            self._model = self.legal._Model(self.build, self.data, self.acc, self.legal._Report(self.acc.mode))
        return self._model

    @property
    def report(self) -> dict:
        if self._report is None:                       # without the gear text: the gear rules belong to view "state"
            bare = state.homeless_last(dataclasses.replace(self.build, gear_text=None), self.data)
            self._report = self.legal.check(bare, self.data, self.acc, at_level=self.level, detail="full")
        return self._report

    def chosen(self, level: int, without: int | None = None) -> collections.Counter:
        """Feats of the character held at ``level`` (the trained ones up to it, the unlocks), leaving out feat ``without``."""
        out = collections.Counter(self.value["unlocks"])
        for i, f in enumerate(self.value["feats"]):
            if i != without and (not f["level"] or f["level"] <= level):
                out[f["name"]] += 1
        return out

    def of(self, build) -> "_Ctx":
        """The same data and opened build, another character."""
        return _Ctx(build, self.data, self.known, self.opened)

    def element_name(self, ident: str) -> str:
        hit = self.idx.item_by_internal.get(ident)
        return hit[1]["name"] if hit else ""

    def feat_why(self, name: str, level: int, without: int | None = None) -> tuple:
        """``(clause, code)`` of why the feat cannot be taken at ``level`` ("needs ..."); both empty when it can."""
        m, ft = self.model, self.data.feats.get(name)
        if ft is None:
            return "is not in the game data", "feat.unknown"
        owned = m.owned_at(level, self.chosen(level, without))
        if owned.get(name, 0) >= int(ft.get("max_times") or 1):
            return "you already have it", "feat.dupes"
        unmet = m.unmet(ft.get("requirements"), m.ctx(level, owned))
        m.skills_needed.clear()
        if not unmet:
            return "", ""
        return texts.needs(unmet, self.element_name), "feat.none_of" if all(k == "none_of" for k, _ in unmet) else "feat.prereq"


# --------------------------------------------------------------------------- broken rules

def _shown(v: dict, known: frozenset) -> bool:
    if v["code"].startswith("meta."):
        return False
    return v["severity"] == "error" or (v["code"] in ALSO_SHOWN and (v["code"], v.get("subject")) not in known)


def _soft_of(c: _Ctx) -> frozenset:
    return frozenset((v["code"], v.get("subject")) for v in c.report["violations"] if v["severity"] != "error" and v["code"] in ALSO_SHOWN)


def _findings(c: _Ctx) -> list:
    """The checker's findings that are shown, the caps of :func:`state.over_caps` and the feats set above the character level."""
    out = [v for v in c.report["violations"] if _shown(v, c.known)] + state.over_caps(c.build, c.data, c.opened)
    for f in c.value["feats"]:
        if f["level"] and f["level"] > c.level:
            out.append({"code": "feat.above_level", "subject": f["name"], "detail": {"level": f["level"]}, "message": "", "severity": "error"})
    return out


def _element_of(c: _Ctx, v: dict) -> tuple:
    """``(tree, entry id)`` of a finding about one element (the subject is ``tree/element name`` or the name alone)."""
    d, subject = v.get("detail") or {}, str(v.get("subject") or "")
    tree, _, name = subject.partition("/")
    tree = d.get("tree") or (tree if name else None)
    name = name or subject
    ident = d.get("internal")
    for key in TREE_KINDS:
        for e in c.value[key]:
            item = (c.idx.items_by_tree.get(e["tree"]) or {}).get(e["id"])
            if (tree is None or e["tree"] == tree) and (e["id"] == ident or e["id"] == name or (item and item["name"] == name)):
                return e["tree"], e["id"]
    return tree, ident


def _feat_level(c: _Ctx, v: dict):
    level = (v.get("detail") or {}).get("level")
    return level if level else next((f["level"] for f in c.value["feats"] if f["name"] == v.get("subject")), None)


def _words(c: _Ctx, v: dict) -> texts.Said:
    """The player sentence of one finding."""
    code, d, subject = v["code"], dict(v.get("detail") or {}), str(v.get("subject") or "")
    message = v.get("message") or ""
    if code in ("feat.prereq", "feat.none_of"):
        level = _feat_level(c, v) or c.level
        at = next((i for i, f in enumerate(c.value["feats"]) if f["name"] == subject and f["level"] == level), None)
        why, _ = c.feat_why(subject, level, at)
        return texts.say(code, texts.sentence(f"{subject} {why or 'is not allowed'} at level {level}"))
    if code.startswith("item.") or code == "tree.access":
        return _tree_words(c, v)
    if code == "class.max3":
        d["classes"] = texts.joined(d.get("classes") or ())
    if code == "stats.pool":
        d["pool"] = c.report["budgets"]["point_buy"]["pool"]
    if code == "alignment.invalid":
        d["allowed"] = texts.joined(d.get("allowed") or ()).replace(" and ", " or ")
    if code == "tree.tier5":
        d["trees"] = texts.joined(d.get("trees") or ())
    if code == "ap.budget":
        d["used"] = d.get("class", 0) + max(0, d.get("universal", 0) - d.get("U", 0)) + max(0, d.get("racial", 0) - d.get("R", 0))
        d["avail"] = c.report["budgets"]["ap"]["heroic"]["avail"]
    if code == "skill.grid":
        d["spent"], d["available"] = texts.number(d.get("spent", 0)), texts.number(d.get("available", 0))
    d["subject"] = subject
    return texts.problem(code, d, message)


def _tree_words(c: _Ctx, v: dict) -> texts.Said:
    code, d = v["code"], v.get("detail") or {}
    subject = str(v.get("subject") or "")
    tree, ident = _element_of(c, v)
    name = c.element_name(ident) or subject.rsplit("/", 1)[-1]
    m = c.model
    if code == "tree.access":
        unmet = m.unmet((c.data.trees.get(subject) or {}).get("requirements"), m.ctx(c.level, m.owned_at(c.level, c.chosen(c.level))))
        return texts.say(code, f"{subject} is not open: {texts.needs(unmet, c.element_name) or 'your character does not meet what it asks'}.")
    if code == "item.req":
        item = (c.idx.items_by_tree.get(tree) or {}).get(ident)
        shown = _named(tree, name)
        if item:
            owned = m.owned_at(c.level, c.chosen(c.level))
            enh: dict = collections.defaultdict(dict)
            for key in TREE_KINDS:
                for e in c.value[key]:
                    enh[e["id"]][e["pick"]] = e["ranks"]
                    enh[e["id"]][None] = e["ranks"]
            pick = next((e["pick"] for key in TREE_KINDS for e in c.value[key] if e["tree"] == tree and e["id"] == ident), None)
            blocks = [item.get("requirements")] + [s.get("requirements") for s in item.get("selections") or () if s.get("name") == pick]
            unmet = [u for blk in blocks for u in m.unmet(blk, m.ctx(c.level, owned), enh)]
            m.skills_needed.clear()
            if unmet:
                return texts.say(code, f"{shown}: {texts.needs(unmet, c.element_name)}.")
        return texts.say(code, f"{name} in {tree}: what it asks for is missing.")
    if code == "item.min_spent":
        return texts.say(code, f"{name} needs {d.get('min_spent')} points spent in {tree} before it.")
    if code == "item.exclusive":
        names = [c.element_name(x.split(">")[0]) or x for x in d.get("members") or ()]
        return texts.problem(code, {"names": texts.joined(names)}, v["message"])
    if code == "item.choice_link":
        return texts.problem(code, {"name": name}, v["message"])
    return texts.problem(code, {"subject": name}, v["message"])


def _where(c: _Ctx, v: dict) -> dict:
    code = v["code"]
    family = code.split(".")[0]
    if family in ("class", "race", "alignment", "stats", "level"):
        return {"part": "basics"}
    if family == "feat":
        level = _feat_level(c, v)
        return {"part": "feats", **({"level": level} if level else {})}
    if family == "skill":
        level = (v.get("detail") or {}).get("level")
        return {"part": "skills", **({"level": level} if level else {})}
    if code == "ap.budget":
        return {"part": "enhancements"}
    if family == "dp":
        return {"part": "destinies"}
    if family == "reaper":
        return {"part": "reaper"}
    tree, ident = (str(v.get("subject")), None) if code.startswith("tree.") else _element_of(c, v)
    trees = (v.get("detail") or {}).get("trees") or [tree]
    if code == "item.exclusive":
        hit = c.idx.item_by_internal.get(((v.get("detail") or {}).get("members") or [""])[0].split(">")[0])
        tree = hit[0] if hit else None
    if tree not in c.data.trees:
        tree = next((t for t in trees if t in c.data.trees), None)
    kind = (c.data.trees.get(tree) or {}).get("kind")
    if kind is None:
        kind = {"tree.count_destiny": "destiny", "tree.tier5": "destiny" if v.get("subject") == "destiny" else "class"}.get(code, "class")
    out = {"part": KIND_PART.get(kind, "enhancements")}
    if tree:
        out["tree"] = tree
    if ident:
        out["id"] = ident
    return out


# --------------------------------------------------------------------------- fix

def _feat_record(c: _Ctx, value: dict, at: int, why: texts.Said) -> dict:
    """Feat ``at`` of ``value`` taken out; its record says what it needs when that is the reason."""
    f = value["feats"].pop(at)
    label = f["name"] + (f" (level {f['level']})" if f["level"] else "")
    short = c.feat_why(f["name"], f["level"] or c.level, at)[0] if why.code in ("feat.prereq", "feat.none_of") else ""
    return {"what": "feat", "label": label, "why": short or str(why), "code": why.code}


def _named(tree: str, name: str) -> str:
    """'Tree: Element', without saying the tree twice when the element's own name starts with it."""
    return name if name.startswith(f"{tree}:") else f"{tree}: {name}"


def _entry_record(c: _Ctx, value: dict, key: str, at: int, ranks: int, why: texts.Said) -> dict:
    """``ranks`` taken off entry ``at`` of ``value[key]`` (the entry goes with its last one)."""
    e = value[key][at]
    ranks = min(ranks, e["ranks"]) if e["ranks"] else 0
    e["ranks"] -= ranks
    if e["ranks"] <= 0:
        value[key].pop(at)
    name = c.element_name(e["id"]) or e["id"]
    return {"what": key, "label": _named(e["tree"], name) + (f" ({ranks} rank{'s' if ranks > 1 else ''})" if ranks else ""),
            "why": str(why), "code": why.code}


def _drop_entries(c: _Ctx, value: dict, test, why: texts.Said) -> list:
    """Every entry of the three tree lists for which ``test(entry)`` holds, taken out."""
    out = []
    for key in TREE_KINDS:
        for at in range(len(value[key]) - 1, -1, -1):
            if test(value[key][at]):
                out.append(_entry_record(c, value, key, at, value[key][at]["ranks"], why))
    return out[::-1]


def _entry_ap(c: _Ctx, e: dict, ranks: int) -> int:
    item = (c.idx.items_by_tree.get(e["tree"]) or {}).get(e["id"])
    return c.legal._ap_of(c.legal._item_costs(item, e["pick"]), ranks) if item else 0


def _kind_of(c: _Ctx, tree: str):
    return (c.data.trees.get(tree) or {}).get("kind")


def _peel(c: _Ctx, value: dict, v: dict) -> list:
    """Ranks taken off the deepest elements until an overspent pool fits."""
    from ddoengine.legal.legal_index import _item_min_spent
    code, d = v["code"], v.get("detail") or {}
    heroic = c.report["budgets"]["ap"]["heroic"]["avail"]
    pools = {"class": d.get("class", 0), "universal": d.get("universal", 0), "racial": d.get("racial", 0)}
    free = {"class": 0, "universal": d.get("U", 0), "racial": d.get("R", 0)}

    def excess() -> int:
        if code == "ap.budget":
            return pools["class"] + max(0, pools["universal"] - free["universal"]) + max(0, pools["racial"] - free["racial"]) - heroic
        return pools["dp"] - d.get("avail", 0)

    key = {"ap.budget": "enhancements", "dp.budget": "destinies", "reaper.budget": "reaper"}[code]
    if code != "ap.budget":
        pools = {"dp": d.get("spent", 0)}
    why, out = _words(c, v), []
    while excess() > 0:
        rows = []
        for at, e in enumerate(value[key]):
            item = (c.idx.items_by_tree.get(e["tree"]) or {}).get(e["id"])
            pool = _kind_of(c, e["tree"]) if code == "ap.budget" else "dp"
            if item and e["ranks"] and (pool in ("class", "dp") or pools.get(pool, 0) > free.get(pool, 0)):
                rows.append((_item_min_spent(item, e["pick"]), item.get("tier") or 0, at, pool))
        if not rows:
            break
        _, _, at, pool = max(rows)
        e = value[key][at]
        pools[pool] -= _entry_ap(c, e, e["ranks"]) - _entry_ap(c, e, e["ranks"] - 1)
        record = _entry_record(c, value, key, at, 1, why)
        same = next((r for r in out if r["id"] == (e["tree"], e["id"])), None)
        if same:
            same["ranks"] += 1
        else:
            out.append({"id": (e["tree"], e["id"]), "ranks": 1, "record": record})
    for r in out:
        r["record"]["label"] = r["record"]["label"].rsplit(" (", 1)[0] + f" ({r['ranks']} rank{'s' if r['ranks'] > 1 else ''})"
    return [r["record"] for r in out]


def _fix_basics(c: _Ctx, value: dict, v: dict) -> list:
    code, d = v["code"], v.get("detail") or {}
    why = _words(c, v)

    def record(what: str, label: str) -> list:
        return [{"what": what, "label": label, "why": str(why), "code": why.code}]

    if code == "level.cap":
        value["level"] = character.LEVEL_CAP
        return record("level", "Levels above the game's cap")
    if code == "class.levels_total" and len(value["classes"]) > min(value["level"], 20):
        value["classes"] = value["classes"][:min(value["level"], 20)]
        return record("classes", "Class levels above your level")
    if code == "alignment.invalid" and d.get("allowed"):
        words = set(str(value["alignment"]).split())
        value["alignment"] = max(d["allowed"], key=lambda a: len(words & set(a.split())))
        return record("alignment", str(v.get("subject")))
    scores = value["scores"]
    if code == "stats.range" and scores:
        value["scores"] = {a: max(8, min(18, x)) for a, x in scores.items()}
        return record("scores", "Creation scores")
    if code == "stats.point_buy" and scores:
        from ddoengine.legal import POINT_COST
        pool = d.get("pool", 0)
        while sum(POINT_COST[x] for x in scores.values()) > pool and any(x > 8 for x in scores.values()):
            top = max(reversed(ABILITIES), key=lambda a: scores[a])
            scores[top] -= 1
        return record("scores", "Creation points above your build points")
    if code == "stats.pool":
        offered = (c.data.races.get(value["race"]) or {}).get("build_points") or []
        if offered:
            value["points"] = max((p for p in offered if p <= (value["points"] or 0)), default=min(offered))
            return record("points", "Build points")
    if code == "stats.levelups":
        bad = [k for k in value["raises"] if int(k) % 4 or int(k) < 4 or int(k) > c.level]
        for k in bad:
            del value["raises"][k]
        return record("raises", "Raises at level " + texts.joined(sorted(bad, key=int))) if bad else []
    if code == "stats.tome" and value["tomes"].get(v.get("subject"), 0) > 8:
        value["tomes"][v["subject"]] = 8
        return record("tomes", str(v["subject"]))
    return []


def _fix_feats(c: _Ctx, value: dict, found: list) -> list:
    """Feats that break a rule. Of two that exclude each other only the later one goes."""
    codes = ("feat.prereq", "feat.none_of", "feat.dupes", "feat.slot_missing", "feat.group", "feat.acquire", "feat.unknown", "feat.above_level")
    drop: dict = {}
    excluded = []
    for v in found:
        if v["code"] not in codes:
            continue
        level = (v.get("detail") or {}).get("level")
        rows = [i for i, f in enumerate(value["feats"]) if f["name"] == v["subject"] and (level is None or f["level"] == level) and i not in drop]
        if not rows:
            continue
        if v["code"] == "feat.none_of":
            excluded.append((value["feats"][rows[-1]]["level"] or 0, rows[-1], v))
        else:
            drop[rows[-1]] = _words(c, v)
    if not drop and excluded:
        _, at, v = max(excluded, key=lambda x: x[:2])
        drop[at] = _words(c, v)
    return [_feat_record(c, value, at, drop[at]) for at in sorted(drop, reverse=True)][::-1]


def _trim_ranks(c: _Ctx, value: dict, skill: str) -> None:
    """The points of ``skill`` above the highest rank of their level taken back, level by level."""
    own = state.class_skill_levels(c.build, c.data, skill, min(c.level, 20))
    points, total = value["skills"][skill], 0
    for at in range(min(len(own), len(points))):
        rank = 1 if own[at] else 0.5
        over = total + points[at] * rank - (at + 4 if any(own[:at + 1]) else (at + 4) / 2)
        if over > 0:
            points[at] = max(0, points[at] - math.ceil(over / rank))
        total += points[at] * rank


def _fix_skills(c: _Ctx, value: dict, found: list) -> list:
    over = [v for v in found if v["code"] == "skill.cap"]
    if over:
        out = []
        for v in over:
            _trim_ranks(c, value, v["subject"])
            why = _words(c, v)
            out.append({"what": "skills", "label": f"{v['subject']} ranks", "why": str(why), "code": why.code})
        return out
    for v in found:
        if v["code"] == "skill.grid":
            fitted, moves = c.legal.fit_skills(c.build, c.acc, c.data)
            if moves:
                value["skills"] = character.read(fitted)["skills"]
                why = texts.say("skill.grid", "A level spent more skill points than it gives: they were moved to other levels.")
                return [{"what": "skills", "label": f"{mv['skill']} (level {mv['level']})", "why": str(why), "code": why.code} for mv in moves]
        if v["code"] == "skill.points":
            asks = []
            for i, f in enumerate(value["feats"]):
                reqs = (c.data.feats.get(f["name"]) or {}).get("requirements") or {}
                for r in reqs.get("all") or ():
                    if r["type"] == "Skill" and v["subject"] in ("skills", (r.get("item") or [None])[0]):
                        asks.append((r.get("value") or 0, f["level"] or 0, i))
            if asks:
                return [_feat_record(c, value, max(asks)[2], _words(c, v))]
    return []


def _fix_trees(c: _Ctx, value: dict, found: list) -> list:
    """Whole trees first (not open, too many, two with Tier 5), then one choice of an exclusive pair."""
    out: list = []

    def spent(tree: str) -> int:
        return sum(_entry_ap(c, e, e["ranks"]) for key in TREE_KINDS for e in value[key] if e["tree"] == tree)

    for v in found:
        code, subject, d = v["code"], v.get("subject"), v.get("detail") or {}
        if code in ("tree.access", "tree.unknown"):
            out += _drop_entries(c, value, lambda e: e["tree"] == subject, _words(c, v))
        elif code.startswith("tree.count_") or code == "reaper.trees":
            kinds, limit = {"tree.count_class_universal": (("class", "universal"), 6), "tree.count_racial": (("racial",), 1),
                            "tree.count_destiny": (("destiny",), 3), "reaper.trees": (("reaper",), 3)}[code]
            trees = list(dict.fromkeys(e["tree"] for key in TREE_KINDS for e in value[key] if _kind_of(c, e["tree"]) in kinds))
            over = set(sorted(trees, key=lambda t: -spent(t))[limit:])
            out += _drop_entries(c, value, lambda e: e["tree"] in over, _words(c, v))
        elif code == "tree.tier5" and d.get("trees"):
            keep = max(d["trees"], key=spent)
            over = set(d["trees"]) - {keep}
            out += _drop_entries(c, value, lambda e: e["tree"] in over and
                                 ((c.idx.items_by_tree.get(e["tree"]) or {}).get(e["id"]) or {}).get("tier") == 5, _words(c, v))
    if out:
        return out
    for v in found:
        code, d = v["code"], v.get("detail") or {}
        if code in ("item.unknown", "item.selection", "item.choice_link", "item.rank"):
            tree, ident = _element_of(c, v)
            if code == "item.choice_link":
                tree, ident = str(v["subject"]).split("/", 1)
            if code == "item.unknown" and ident is None:
                tree, ident = d.get("tree") or tree, d.get("item") or str(v["subject"])
            out += _drop_entries(c, value, lambda e: e["id"] == ident and tree in (None, e["tree"]), _words(c, v))
        elif code == "item.exclusive":
            members = {x.split(">")[0] for x in d.get("members") or ()}
            held = [(key, i) for key in TREE_KINDS for i, e in enumerate(value[key]) if e["id"] in members]
            if len(held) > 1:
                key, at = held[-1]
                out.append(_entry_record(c, value, key, at, value[key][at]["ranks"], _words(c, v)))
        if out:
            return out
    return out


def _fix_needs(c: _Ctx, value: dict, found: list) -> list:
    """Elements whose requirement or points-spent threshold no longer holds."""
    out: list = []
    for v in found:
        if v["code"] not in ("item.req", "item.min_spent"):
            continue
        tree, ident = _element_of(c, v)
        out += _drop_entries(c, value, lambda e: e["id"] == ident and e["tree"] == tree, _words(c, v))
    return out


def _fix_step(c: _Ctx) -> tuple:
    """``(character, removed)`` after one round of removals; ``removed`` empty when nothing more can be taken out."""
    value = copy.deepcopy(c.value)
    found = _findings(c)
    out: list = []
    for v in found:
        if v["code"].split(".")[0] in ("class", "race", "alignment", "stats", "level"):
            out += _fix_basics(c, value, v)
    out = out or _fix_feats(c, value, found) or _fix_skills(c, value, found) or _fix_trees(c, value, found) or _fix_needs(c, value, found)
    if not out:
        for v in found:
            if v["code"] in ("ap.budget", "dp.budget", "reaper.budget"):
                out += _peel(c, value, v)
    return value, out


def _fixable(c: _Ctx, v: dict) -> bool:
    """True when :func:`_fix_step` has something to take out for this finding."""
    code, d = v["code"], v.get("detail") or {}
    if code in NEVER_FIXED:
        return False
    if code == "class.levels_total":
        return len(c.value["classes"]) > min(c.level, 20)
    if code == "skill.points":
        return bool(_fix_skills(c, copy.deepcopy(c.value), [v]))
    if code == "stats.pool":
        return bool((c.data.races.get(c.value["race"]) or {}).get("build_points"))
    if code == "alignment.invalid":
        return bool(d.get("allowed"))
    return True


def fix(c: _Ctx, opened) -> tuple:
    """``(context, removed)``: what breaks a rule taken out, round by round, until nothing that can go is left."""
    removed: list = []
    for _ in range(FIX_ROUNDS):
        value, out = _fix_step(c)
        if not out:
            break
        made = character.apply(opened, value, c.data)
        if character.read(made) == c.value:
            break
        removed += out
        c = c.of(made)
    return c, removed


def take(c: _Ctx, opened, spec: dict) -> tuple:
    """``(context, removed)``: one rank of ``spec`` (``{tree, id, pick}``) given back, with what depended on it."""
    value = copy.deepcopy(c.value)
    for key in TREE_KINDS:
        for at, e in enumerate(value[key]):
            if e["tree"] == spec.get("tree") and e["id"] == spec.get("id") and spec.get("pick") in (None, e["pick"]) and e["ranks"]:
                why = texts.say("taken_back", "You took it back.")
                removed = [_entry_record(c, value, key, at, 1, why)]
                before = {(v["code"], v.get("subject")) for v in _findings(c)}
                c = c.of(character.apply(opened, value, c.data))
                for _ in range(FIX_ROUNDS):
                    new = [v for v in _findings(c) if v["code"] in ("item.req", "item.min_spent", "tree.access")
                           and (v["code"], v.get("subject")) not in before]
                    value = copy.deepcopy(c.value)
                    out = _fix_trees(c, value, new) or _fix_needs(c, value, new)
                    if not out:
                        break
                    removed += out
                    c = c.of(character.apply(opened, value, c.data))
                return c, removed
    raise ServiceError("bad_request", "That rank is not held.", "Choose a rank you have.")


# --------------------------------------------------------------------------- draft

def _draft_skills(build, legal, data, access, level: int, style: str) -> dict:
    """Ranks by heroic level: the class skills of the level, one point each up to level + 3, in the order of the style."""
    from ddoengine.legal import _Model, _Report
    m = _Model(build, data, access, _Report(access.mode))
    order = list(dict.fromkeys(STYLE_SKILLS.get(style, ()) + SKILL_ORDER))
    heroic = min(level, 20)
    out: dict = collections.defaultdict(lambda: [0] * heroic)
    ranks: collections.Counter = collections.Counter()
    for at, name in enumerate(build.classes_by_level[:heroic]):
        points = legal.skill_points_at(build, at + 1, data=data, _model=m)
        own = set((data.classes.get(name) or {}).get("class_skills") or ())
        for skill in order:
            if points < 1:
                break
            if skill not in own:
                continue
            spend = int(min(points, at + 4 - ranks[skill]))
            if spend > 0:
                out[skill][at] = spend
                ranks[skill] += spend
                points -= spend
    return dict(out)


def draft(spec: dict, asked: dict, engine: str | None, data) -> dict:
    """A legal starting character for ``spec`` (``{race, classes, level, style, account}``), with no enhancement bought."""
    from ddoengine import damage, legal
    style = spec.get("style") or engine or "melee-thf"
    if style not in damage.ENGINES:
        raise ServiceError("bad_request", f"unknown fighting style {texts.shown(style)}", "use a value of build.engine.choices")
    race = spec.get("race") or asked.get("race") or "Human"
    level = max(1, min(36, int(spec.get("level") or asked.get("level") or 36)))
    heroic = min(level, 20)
    classes = [str(x) for x in spec.get("classes") or asked.get("classes") or ["Fighter"]]
    classes = (classes + classes[-1:] * heroic)[:heroic]
    veteran = spec.get("account") != "new"
    info = data.races.get(race) or {}
    offered = info.get("build_points") or [character.NEW_POINTS]
    allowed = legal.allowed_alignments(list(dict.fromkeys(classes)), data)
    lives = legal.max_past_lives(data) if veteran else {g: {} for g in character.PAST_GROUPS}
    tomes = dict.fromkeys(ABILITIES, 8 if veteran else 0)
    if veteran:
        most = legal.Access.endgame()
        tomes.update(racial_ap=most.racial_ap_tomes, universal_ap=most.universal_ap_tomes, destiny_points=3)
    value = {"name": asked.get("name") or "", "race": race, "alignment": allowed[0] if allowed else "True Neutral", "level": level,
             "classes": classes, "points": max(offered) if veteran else min(offered), "scores": dict.fromkeys(ABILITIES, 8), "raises": {},
             "tomes": tomes, "past_lives": lives, "skills": {}, "feats": [], "unlocks": [], "enhancements": [], "destinies": [], "reaper": []}
    if veteran and level >= 20:                       # a veteran has claimed the destinies: their Fate Points count as destiny points
        value["unlocks"] = sorted(n for n, f in data.feats.items() if f.get("acquire") == "EpicDestinyTree")
    build = character.blank(value, data)                                  # refuses an unknown race or class
    access = legal.Access.from_build(build)
    order = list(STYLE_ABILITIES.get(style, ()))
    if style in SPELL_STYLES:
        order = [CAST_ABILITY.get(classes[0], "Charisma"), "Constitution"]
    wanted = [n for n in (_SPELLS if style in SPELL_STYLES else STYLE_FEATS.get(style, STYLE_FEATS["melee-thf"])) if n in data.feats]
    needs: dict = collections.defaultdict(list)
    for at, name in enumerate(wanted):
        for r in ((data.feats[name].get("requirements") or {}).get("all") or ()):
            ability = (r.get("item") or [None])[0]
            if r["type"] == "Ability" and ability in ABILITIES:          # asked for later the further down the list
                needs[ability].append((r["value"], max(1, min(level, 1 + 2 * at))))
    stats = legal.allocate_stats(build, needs, order, access=access, data=data)
    build = dataclasses.replace(build, base_stats=stats["base_stats"],
                                ability_level_ups={k: v for k, v in stats["ability_level_ups"].items() if k <= level})
    skills = _draft_skills(build, legal, data, access, level, style)
    build = dataclasses.replace(build, raw=dict(build.raw or {}, skills_grid=skills))
    placed = legal.schedule_feats(build, wanted, access=access, data=data)["placed"]
    value = character.read(build)
    value["skills"] = skills
    value["feats"] = [{"level": p["level"], "slot": p["slot"], "name": p["name"]} for p in placed]
    return value


# --------------------------------------------------------------------------- the answer

def _races(data) -> list:
    short = {full: s for s, full in (("str", "Strength"), ("dex", "Dexterity"), ("con", "Constitution"), ("int", "Intelligence"),
                                     ("wis", "Wisdom"), ("cha", "Charisma"))}
    return [{"name": name, "iconic": bool(r.get("iconic_classes")), "points": sorted(set(r.get("build_points") or ())),
             "scores": {a: (r.get("abilities") or {})[s] for a, s in short.items() if (r.get("abilities") or {}).get(s)}}
            for name, r in sorted(data.races.items())]


def _alignment_need(c: _Ctx, names: list, alignment: str) -> str:
    """What the classes ``names``, which refuse ``alignment``, ask for ("a lawful alignment"; the alignment when only one will do)."""
    allowed = [set(c.legal.allowed_alignments([x], c.data)) for x in names]
    common = set.intersection(*allowed)
    if len(common) == 1:
        return common.pop()
    if all(a and all(x.startswith("Lawful") for x in a) for a in allowed):
        return "a lawful alignment"
    if all(a and not any(x.startswith("Lawful") for x in a) for a in allowed):
        return "a non-lawful alignment"
    return f"another alignment than {alignment}"


def _alignments(c: _Ctx) -> list:
    classes = list(dict.fromkeys(x for x in c.value["classes"] if x in c.data.classes))
    allowed = c.legal.allowed_alignments(classes, c.data)
    out = []
    for name in c.legal.PLAYABLE_ALIGNMENTS:
        who = [x for x in classes if name not in c.legal.allowed_alignments([x], c.data)]
        why = f"{texts.joined(who)} need{'s' if len(who) == 1 else ''} {_alignment_need(c, who, name)}" if who else ""
        out.append({"name": name, "ok": name in allowed, "why": why, "why_code": "alignment.invalid" if why else ""})
    return out


def _classes(c: _Ctx) -> list:
    """Every heroic class, and whether it can be added to the classes of the character."""
    held = list(dict.fromkeys(x for x in c.value["classes"] if x and x != "Unknown"))
    out = []
    for name, info in sorted(c.data.classes.items()):
        if info.get("not_heroic") or name == "Unknown":
            continue
        why, code = "", ""
        together = held if name in held else held + [name]
        probe = types.SimpleNamespace(b=types.SimpleNamespace(class_levels={}, classes_by_level=[], warnings=()), D=c.data,
                                      acc=c.acc, mode=c.acc.mode, level=c.level, cbl_raw=together)
        rep = c.legal._Report(c.acc.mode)
        c.legal._check_classes(probe, rep)
        found = [v for v in rep.items if v["code"] != "class.levels_total" and v["severity"] == "error"]
        if found:
            code = found[0]["code"]
            d = found[0]["detail"]
            if code in ("class.archetype_with_base", "class.two_variants_same_base"):
                base = info.get("base_class") or name
                why = "cannot be mixed with " + texts.joined(x for x in held if x != name and (c.data.classes.get(x) or {}).get("base_class", x) == base)
            elif code == "class.max3":
                why = "a character holds at most 3 classes"
            else:
                why = str(texts.problem(code, {}, found[0]["message"])).rstrip(".")
        elif not c.legal.allowed_alignments(together, c.data):
            code, why = "alignment.none", f"needs {_alignment_need(c, [name], c.value['alignment'])}"
        elif c.value["alignment"] and c.value["alignment"] not in c.legal.allowed_alignments([name], c.data):
            code, why = "alignment.invalid", f"needs {_alignment_need(c, [name], c.value['alignment'])}"
        base = info.get("base_class")
        out.append({"name": name, "ok": not why, "why": why, "why_code": code, "base": base if base and base != name else None})
    return out


def _scores(c: _Ctx) -> list:
    from ddoengine.legal import POINT_COST
    from ddoengine.stats import tome_cap
    base = c.value["scores"]
    total = c.model.abilities_at(c.level)
    mods = c.model.race.get("abilities") or {}
    out = []
    for ability in ABILITIES:
        x = None if base is None else base[ability]
        short = ability[:3].lower()
        out.append({"ability": ability, "base": x, "race": mods.get(short, 0),
                    "raises": sum(1 for level, a in c.value["raises"].items() if a == ability and int(level) <= c.level),
                    "tome": min(c.value["tomes"].get(ability, 0), tome_cap(c.level)),
                    "total": None if x is None else int(total[ability]), "cost": POINT_COST.get(x),
                    "next_cost": POINT_COST[x + 1] - POINT_COST[x] if x in POINT_COST and x + 1 in POINT_COST else None})
    return out


def _tree_spent(c: _Ctx, tree: str) -> int:
    return sum(_entry_ap(c, e, e["ranks"]) for key in TREE_KINDS for e in c.value[key] if e["tree"] == tree)


def _budgets(c: _Ctx) -> dict:
    b = c.report["budgets"]
    ap = b["ap"]
    heroic, racial, universal = ap["heroic"], ap["racial"], ap["universal"]
    spent = sum(_tree_spent(c, t) for t in {e["tree"] for e in c.value["enhancements"]})
    grid = c.value["skills"] or {}
    levels = []
    for at in range(min(c.level, 20, len(c.value["classes"]))):
        levels.append({"level": at + 1, "spent": sum(p[at] for p in grid.values() if len(p) > at),
                       "of": c.legal.skill_points_at(c.build, at + 1, data=c.data, _model=c.model)})
    return {"points": {"spent": b["point_buy"]["spent"], "of": b["point_buy"]["pool"]},
            "enhancements": {"spent": spent, "of": heroic["avail"] + racial["avail"] + universal["avail"],
                             "racial": racial["avail"], "universal": universal["avail"], "racial_spent": racial["spent"],
                             "universal_spent": universal["spent"], "heroic_left": heroic["avail"] - heroic["spent"]},
            "destinies": {"spent": b["dp"]["spent"], "of": b["dp"]["avail"]},
            "reaper": {"spent": b["reaper"]["spent"], "of": b["reaper"]["avail"]},
            "skills": {"spent": sum(x["spent"] for x in levels), "of": sum(x["of"] for x in levels), "by_level": levels}}


def _slots(c: _Ctx) -> list:
    """Every feat slot in level order with the feat the engine's matching puts in it; then the feats that found no slot."""
    supply = c.legal.feat_slots(c.build, c.data)
    feats = c.value["feats"]
    rows = [{"level": s["level"], "slot": s["type"], "label": texts.slot_label(s["type"]), "name": "", "ok": True, "why": "",
             "why_code": "", "at": None, "optional": s["type"] == c.legal.ALTER_DARK_GIFT} for s in supply]
    left = list(range(len(feats)))
    for p in c.report["schedule"]["feats"]:
        free = [r for r in rows if not r["name"] and r["slot"] == p["slot"]]
        row = next((r for r in free if r["level"] == p["level"]), free[0] if free else None)
        same = [i for i in left if feats[i]["name"] == p["name"]]
        if row is None or not same:
            continue
        at = next((i for i in same if feats[i]["level"] == p["level"] and feats[i]["slot"] == p["slot"]),
                  next((i for i in same if feats[i]["level"] == p["level"]), same[0]))
        left.remove(at)
        row.update(name=p["name"], at=at)
    broken = {(v["subject"], (v.get("detail") or {}).get("level")): v for v in _findings(c) if v["code"].startswith("feat.")}
    for r in rows:
        if r["at"] is None:
            continue
        v = broken.get((r["name"], feats[r["at"]]["level"])) or broken.get((r["name"], None))
        if v:
            why, code = c.feat_why(r["name"], r["level"], r["at"])
            if not why:
                said = _words(c, v)
                why, code = str(said), said.code
            r.update(ok=False, why=why, why_code=code)
    for level, kind in c.report["budgets"]["feat_slots"]["unfillable"]:
        for r in rows:
            if r["level"] == level and r["slot"] == kind and not r["name"]:
                r.update(why="no feat your character can take fits this slot", why_code="feat.unfillable", optional=True)
    for i in left:
        f = feats[i]
        if (c.data.feats.get(f["name"]) or {}).get("acquire") != "Train" and not f["level"]:
            continue                                                     # held without a slot, as a granted feat
        above = f["level"] and f["level"] > c.level
        why = f"level {f['level']} is above your level" if above else "no free slot takes it"
        rows.append({"level": f["level"] or 0, "slot": f["slot"] or "", "label": texts.slot_label(f["slot"] or "Standard"), "name": f["name"],
                     "ok": False, "why": why, "why_code": "feat.above_level" if above else "feat.slot_missing", "at": i, "optional": False})
    return sorted(rows, key=lambda r: r["level"])


def _granted(c: _Ctx) -> list:
    """The feats held without a slot, with the level they arrive at and what gives them."""
    m = c.model
    race = {a["feat"] for a in m.race.get("auto_feats") or ()}
    lives = set(m.past_life_feats())
    by_class = {a["feat"]: name for name in dict.fromkeys(c.value["classes"]) if name in c.data.classes
                for a in c.data.classes[name].get("auto_feats") or ()}
    seen, out = set(), []
    for level in range(1, c.level + 1):
        chosen = c.chosen(level)
        for name, n in m.owned_at(level, chosen).items():
            if name in seen or n <= chosen.get(name, 0):
                continue
            seen.add(name)
            src = "Past lives" if name in lives else by_class.get(name) or (c.value["race"] if name in race else "Automatic")
            out.append({"level": level, "name": name, "from": src})
    return out


def _skills(c: _Ctx) -> list:
    from ddoengine.stats.consts import SKILL_ABILITY
    grid = c.value["skills"] or {}
    out = []
    for skill, ability in SKILL_ABILITY.items():
        at = state.class_skill_levels(c.build, c.data, skill, min(c.level, 20))
        points = grid.get(skill) or ()
        ranks = sum(p if own else p / 2 for p, own in zip(points, at))
        top = min(c.level, 20) + 3
        out.append({"name": skill, "ability": ability, "class_at": at, "ranks": int(ranks) if ranks == int(ranks) else ranks,
                    "max": top if any(at) else top / 2})
    return out


def _trees(c: _Ctx) -> dict:
    """The trees each part can show: the open ones, and any other the character has points in (with what it asks)."""
    access = c.legal.tree_access(c.build, c.acc, c.data)
    reaper = sorted(n for n, t in c.data.trees.items() if t.get("kind") == "reaper" and not c.idx.tree_access_flags[n]["legacy"])
    m = c.model
    out = {}
    for key, kinds in TREE_KINDS.items():
        held = list(dict.fromkeys(e["tree"] for e in c.value[key]))
        opened = [t for kind in kinds for t in (reaper if kind == "reaper" else access.get(kind, []))]
        rows = []
        for tree in opened + [t for t in held if t not in opened]:
            why = ""
            if tree not in opened:
                unmet = m.unmet((c.data.trees.get(tree) or {}).get("requirements"), m.ctx(c.level, m.owned_at(c.level, c.chosen(c.level))))
                why = texts.needs(unmet, c.element_name) or "no longer in the game"
            tier5 = key != "reaper" and any(((c.idx.items_by_tree.get(tree) or {}).get(e["id"]) or {}).get("tier") == 5
                                            for e in c.value[key] if e["tree"] == tree)
            rows.append({"tree": tree, "group": _kind_of(c, tree) or kinds[0], "open": tree in opened, "why": why,
                         "why_code": "tree.access" if why else "", "spent": _tree_spent(c, tree), "tier5": tier5})
        out[key] = rows
    return out


def _buy(c: _Ctx, trees: dict, wanted: list) -> dict:
    """``{tree: {element id: [{pick, rank, cost}]}}``: what can be bought now with the points left, in the trees asked for."""
    from ddoengine.legal import rules
    b = c.report["budgets"]
    ap = b["ap"]
    free = max(0, ap["heroic"]["avail"] - ap["heroic"]["spent"])
    left = {"class": free, "universal": free + max(0, ap["universal"]["avail"] - ap["universal"]["spent"]),
            "racial": free + max(0, ap["racial"]["avail"] - ap["racial"]["spent"]),
            "destiny": b["dp"]["avail"] - b["dp"]["spent"], "reaper": b["reaper"]["avail"] - b["reaper"]["spent"]}
    limits = {"class": rules.MAX_CLASS_UNIVERSAL_TREES, "universal": rules.MAX_CLASS_UNIVERSAL_TREES, "racial": rules.MAX_RACIAL_TREES,
              "destiny": rules.MAX_DESTINY_TREES, "reaper": rules.MAX_REAPER_TREES}
    held = {e["tree"] for key in TREE_KINDS for e in c.value[key]}
    used = collections.Counter("class" if _kind_of(c, t) == "universal" else _kind_of(c, t) for t in held)
    ranks = {(e["tree"], e["id"]): e for key in TREE_KINDS for e in c.value[key]}
    open_trees = {r["tree"] for rows in trees.values() for r in rows if r["open"]}
    out = {}
    for tree in sorted((held | set(wanted)) & open_trees):
        kind = _kind_of(c, tree)
        if tree not in held and used["class" if kind == "universal" else kind] >= limits[kind]:
            out[tree] = {}
            continue
        rows: dict = {}
        for x in c.legal.purchasable(c.build, tree, access=c.acc, data=c.data):
            picks = {e["pick"] for (t, _), e in ranks.items() if t == tree}
            if x["cost"] > left[kind] or (x["selection"] and picks and c.legal._link_conflict(
                    tree, x["internal"], x["selection"], lambda i: (ranks[(tree, i)]["ranks"], ranks[(tree, i)]["pick"]) if (tree, i) in ranks else None)):
                continue
            rows.setdefault(x["internal"], []).append({"pick": x["selection"], "rank": x["next_rank"], "cost": x["cost"]})
        out[tree] = rows
    return out


def _gives(description) -> str:
    """What a past life gives, from the text of its feat: the story around it is left out, whole sentences at a time."""
    text = " ".join(texts.game_text(description).split())
    text = re.sub(r"^You were [^.]*?\b(?:past|previous) life\b\.?\s*", "", text)
    at = text.find("Each time ")
    text = text[at:] if at >= 0 else text
    keep = [s for s in re.split(r"(?<=\.)\s+", text) if not s.startswith(("You occasionally", "This feat can"))]
    return " ".join(keep) or text


def _past_lives(c: _Ctx) -> list:
    from ddoengine import buildmodel
    from ddoengine.legal import _PAST_KIND
    most = c.legal.max_past_lives(c.data)
    out = []
    for group in character.PAST_GROUPS:
        table = c.idx.past_life_keys.get(_PAST_KIND[group], {})
        have = c.value["past_lives"].get(group) or {}
        for name in sorted(set(most[group]) | set(have)):
            words = buildmodel._clean(name).split(" ")
            feat = next(filter(None, (table.get(buildmodel._key(" ".join(words[i:]))) for i in range(len(words)))), None)
            gives = _gives((c.data.feats.get(feat) or {}).get("description"))
            out.append({"group": group, "name": name, "count": int(have.get(name, 0)), "max": most[group].get(name, 3),
                        "gives": gives if len(gives) <= 240 else gives[:237].rsplit(" ", 1)[0] + "..."})
    return out


def _options(c: _Ctx, ask: dict) -> list:
    """The feats of one slot: the ones allowed first, then the others that fit it, with why not."""
    level, kind = max(1, min(c.level, int(ask.get("level") or 1))), ask.get("slot")
    if kind not in {s["type"] for s in c.legal.feat_slots(c.build, c.data)}:
        raise ServiceError("bad_request", f"there is no {texts.shown(kind)} slot for this character", "Choose a slot from the list.")
    held = next((r["at"] for r in _slots(c) if r["level"] == level and r["slot"] == kind and r["at"] is not None), None)
    owned = c.chosen(level, held)
    allowed = set(c.legal.feat_options(c.build, (level, kind), owned=owned, data=c.data, access=c.acc))
    m = c.model
    ctx = m.ctx(level, m.owned_at(level, owned))
    out = [{"name": n, "ok": True, "why": "", "why_code": ""} for n in sorted(allowed)]
    for name, ft in sorted(c.data.feats.items()):
        if name in allowed or ft.get("acquire") != "Train" or not c.legal._feat_fits(c.idx, ft, kind, c.legal._eff_groups(ft, ctx)):
            continue
        why, code = c.feat_why(name, level, held)
        out.append({"name": name, "ok": False, "why": why or "does not fit this slot", "why_code": code or "feat.group"})
    return out


def answer(c: _Ctx, reference: dict, removed: list, ask: dict) -> dict:
    """The document of the view for the character of ``c``; ``reference``: the character the changes are counted from."""
    from ddoengine import score
    findings = _findings(c)
    problems = []
    for v in findings:
        said = _words(c, v)
        problems.append({"code": said.code, "text": str(said), "where": _where(c, v), "fixable": _fixable(c, v)})
    trees = _trees(c)
    out = {
        "kind": "bench-character", "schema": SCHEMA, "engine_version": score.engine_version(), "value": c.value, "removed": removed,
        "changed": [k for k in character.KEYS if c.value[k] != reference[k]], "races": _races(c.data), "alignments": _alignments(c),
        "classes": _classes(c), "scores": _scores(c), "budgets": _budgets(c), "slots": _slots(c), "granted": _granted(c),
        "skills": _skills(c), "trees": trees, "buy": _buy(c, trees, ask.get("trees") or []), "past_lives": _past_lives(c),
        "problems": list({(p["code"], p["text"]): p for p in problems}.values()),
    }
    if ask.get("feat") is not None:
        out["options"] = _options(c, ask["feat"])
    return out


def view(raw, request: dict) -> dict:
    """The answer of view "character" for ``request`` and the file bytes (None for a library build, an example or a new build)."""
    from ddoengine import cache
    data = cache.load()
    ask = request.get("ask") or {}
    opened, build = source.load_request(raw, request)
    new = (request.get("build") or {}).get("kind") == "new"
    reference = character.read(opened)
    removed: list = []
    if ask.get("draft") is not None:
        value = draft(ask["draft"], request.get("character") or reference, request.get("engine"), data)
        build = character.blank(value, data) if new else character.apply(opened, value, data)
    known: frozenset = frozenset()
    if new:
        opened = build
    elif build is not opened:
        known = _soft_of(_Ctx(opened, data))
    c = _Ctx(build, data, known, None if new else opened)
    if build is opened and not new:                       # nothing was changed: the soft findings are the build's own gaps
        c.known = _soft_of(c)
    if ask.get("draft") is not None:
        c, _ = fix(c, opened)
    if ask.get("take") is not None:
        c, removed = take(c, opened, ask["take"])
    if ask.get("fix"):
        c, more = fix(c, opened)
        removed += more
    return answer(c, reference, removed, ask)
