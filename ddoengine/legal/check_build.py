"""Rules on classes, race, alignment, ability scores, feats and skills (``_check_classes`` ... ``_check_feats``, ``_check_skill_grid``,
``skill_points_at``, ``fit_skills``). Each ``_check_*`` fills a ``_Report``. Depends on ``rules``, ``legal_index``, ``access`` and ``model``."""
from __future__ import annotations

import collections
import contextlib
import dataclasses
import pickle

from .. import cache
from .. import effects as fx
from .rules import (
    ABILITIES, ABILITY_RAISE_LEVELS, ALTER_DARK_GIFT_LEVEL, F2P_CLASSES, F2P_RACES, GRANTED_LABELS, HEROIC_LEVELS, MAX_CLASSES,
    POINT_COST, VIP_CLASSES, VIP_RACES
)
from .legal_index import _Report, _base_of, _feat, _req_text
from .access import Access, declared_inputs
from .model import _Model, _SLOT_ALIAS, _approx_feats, _describe, _eff_groups, _feat_fits, _match_slots, _slot_options


# --------------------------------------------------------------------------- rules: class, race, alignment, stats

def _loose(m: "_Model") -> bool:
    return m.mode != "strict"


def _class_accessible(name: str, content: str) -> bool:
    return content == "premium" or name in (F2P_CLASSES if content == "f2p" else VIP_CLASSES)


def _race_accessible(D, name: str, content: str) -> bool:
    if content == "premium":
        return True
    pool = F2P_RACES if content == "f2p" else VIP_RACES
    return name in pool


def _check_classes(m: "_Model", rep: _Report) -> None:
    b, D, acc = m.b, m.D, m.acc
    expected = min(m.level, HEROIC_LEVELS)
    if len(m.cbl_raw) != expected:
        rep.add("class.levels_total", "class", "split", f"{len(m.cbl_raw)} heroic class levels, {expected} expected",
                detail={"have": len(m.cbl_raw), "expected": expected}, fix="repair_classes")
    for w in (b.warnings or ()):           # the loader repaired a header / level-order disagreement: say so (warning only)
        w = str(w)
        if w.startswith("[classes]") and "repli sur des blocs" in w:
            rep.add("class.loader_repair", "class", "split", w, severity="warning", fix="repair_classes")
    classes = list(dict.fromkeys(m.cbl_raw))
    for c in (b.class_levels or {}):
        if c not in classes:
            classes.append(c)
    if b.class_levels and b.classes_by_level:
        head = {c: int(n) for c, n in b.class_levels.items() if int(n)}
        order = dict(collections.Counter(b.classes_by_level))
        if head != order:
            rep.add("class.header_mismatch", "class", "split",
                    f"class totals {head} differ from the class order {order} (header and level order must agree)",
                    detail={"class_levels": head, "classes_by_level": order}, fix="repair_classes")
    if len(classes) > MAX_CLASSES:
        rep.add("class.max3", "class", "split", f"{len(classes)} classes ({', '.join(classes)}): at most {MAX_CLASSES}",
                detail={"classes": classes}, fix="repair_classes")
    known = []
    for c in classes:
        info = D.classes.get(c)
        if not info or info.get("not_heroic"):
            rep.add("class.unknown", "class", c, f"class {c!r} not found in the cache")
        else:
            known.append(c)
    by_base: dict = collections.defaultdict(list)
    for c in known:
        by_base[_base_of(D, c)].append(c)
    for base, members in by_base.items():
        archetypes = [c for c in members if c != base]
        if base in members and archetypes:
            rep.add("class.archetype_with_base", "class", base,
                    f"{', '.join(archetypes)} is an archetype of {base}: both cannot be taken", fix="repair_classes")
        if len(archetypes) > 1:
            rep.add("class.two_variants_same_base", "class", base,
                    f"two archetypes of {base}: {', '.join(archetypes)}", fix="repair_classes")
    if acc.mode != "audit":
        for c in known:
            if acc.classes is not None and c not in acc.classes:
                rep.add("class.not_accessible", "class", c, f"class {c} is not in the allowed classes", fix="repair_classes")
            elif acc.mode == "strict" and not _class_accessible(c, acc.content):
                rep.add("class.not_accessible", "class", c, f"class {c} is not accessible with content {acc.content}",
                        fix="repair_classes")


def _check_race(m: "_Model", rep: _Report) -> None:
    b, D, acc = m.b, m.D, m.acc
    if not b.race or b.race not in D.races:
        rep.add("race.unknown", "class", b.race, f"race {b.race!r} not found in the cache")
        return
    iconic_classes = m.race.get("iconic_classes") or []
    if iconic_classes and m.cbl and m.cbl[0] not in iconic_classes and _base_of(D, m.cbl[0]) not in iconic_classes:
        rep.add("race.iconic_class", "class", b.race, f"iconic race {b.race} starts as {m.cbl[0]}, not {'/'.join(iconic_classes)} "
                "(iconic heroes start in their class: a Lesser Reincarnation is needed)",
                severity="error" if (m.mode == "strict" and not m.acc.reincarnated) else "warning")
    if acc.mode == "audit":
        return
    iconic = bool(iconic_classes)
    if acc.races is not None and b.race not in acc.races:
        rep.add("race.access", "class", b.race, f"race {b.race} is not in the allowed races", fix="swap_race")
    elif iconic and not acc.allow_iconic:
        rep.add("race.access", "class", b.race, f"iconic race {b.race} is not allowed", fix="swap_race")
    elif acc.mode == "strict" and not _race_accessible(D, b.race, acc.content):
        rep.add("race.access", "class", b.race, f"race {b.race} is not accessible with content {acc.content}", fix="swap_race")


def _check_alignment(m: "_Model", rep: _Report) -> None:
    b = m.b
    if not m.alignments:
        rep.add("alignment.none", "class", "split", f"classes {', '.join(dict.fromkeys(m.cbl_raw))} share no playable alignment",
                fix="repair_classes")
        return
    if not b.alignment:
        rep.add("alignment.undeclared", "class", "alignment", f"alignment not declared: {m.alignment} assumed",
                severity=None if m.mode == "strict" else "warning", detail={"allowed": m.alignments}, fix="set_alignment")
    elif b.alignment not in m.alignments:
        rep.add("alignment.invalid", "class", b.alignment,
                f"alignment {b.alignment} not allowed by the classes (allowed: {', '.join(m.alignments)})",
                detail={"allowed": m.alignments}, fix="set_alignment")


def _check_base_stats(m: "_Model", rep: _Report, out: dict) -> None:
    """``stats.range``, ``stats.point_buy``, ``stats.pool`` and ``stats.missing``; fills ``out["spent"]`` when the cost is known."""
    b, inp = m.b, m.inp
    if b.base_stats:
        bad = {k: v for k, v in b.base_stats.items() if v not in POINT_COST}
        if bad:
            rep.add("stats.range", "stats", "base_stats", f"creation scores outside 8..18: {bad}", detail=bad, fix="allocate_stats")
        else:
            cost = sum(POINT_COST[v] for v in b.base_stats.values())
            out["spent"] = cost
            if cost > inp.pool:
                rep.add("stats.point_buy", "stats", "base_stats", f"point-buy cost {cost} exceeds the pool {inp.pool}",
                        detail={"cost": cost, "pool": inp.pool}, fix="allocate_stats")
        pools = m.race.get("build_points") or []
        if "point_buy" in declared_inputs(b) and pools and inp.pool not in pools:
            rep.add("stats.pool", "stats", "point_buy", f"point-buy pool {inp.pool} is not offered to {b.race} (offered: {pools})",
                    detail={"pools": pools}, fix="allocate_stats")
    else:
        rep.add("stats.missing", "stats", "base_stats", "creation ability scores unknown: ability prerequisites assumed met",
                severity="warning" if _loose(m) else None)


def _check_ability_raises(m: "_Model", rep: _Report) -> None:
    """``stats.levelups``: too many raises, raises at invalid levels, unknown abilities, raises not yet declared."""
    ups = {int(k): v for k, v in (m.b.ability_level_ups or {}).items()}
    if len(ups) > len(ABILITY_RAISE_LEVELS):
        rep.add("stats.levelups", "stats", "ability_level_ups", f"{len(ups)} ability raises, at most {len(ABILITY_RAISE_LEVELS)}",
                fix="allocate_stats")
    badlv = [lv for lv in ups if lv % 4 or lv < 4 or lv > m.level]
    if badlv:
        rep.add("stats.levelups", "stats", "ability_level_ups", f"ability raises at invalid levels {sorted(badlv)}", fix="allocate_stats")
    badab = [v for v in ups.values() if v not in ABILITIES]
    if badab:
        rep.add("stats.levelups", "stats", "ability_level_ups", f"unknown abilities in the raises: {badab}", fix="allocate_stats")
    due = [lv for lv in ABILITY_RAISE_LEVELS if lv <= m.level]
    if len(ups) < len(due):
        rep.add("stats.levelups", "stats", "ability_level_ups", f"{len(ups)} of {len(due)} ability raises declared",
                severity="warning" if _loose(m) else None, fix="allocate_stats")


def _check_stats(m: "_Model", rep: _Report) -> dict:
    """Creation scores, point-buy pool, ability raises and tomes."""
    out = {"pool": m.inp.pool, "spent": None}
    _check_base_stats(m, rep, out)
    _check_ability_raises(m, rep)
    for a, v in (m.inp.tomes or {}).items():
        if v < 0 or v > 8:
            rep.add("stats.tome", "stats", a, f"{a} tome +{v} outside 0..8", fix="apply_access")
    return out


# --------------------------------------------------------------------------- rules: feats

def _collect_chosen_feats(m: "_Model", rep: _Report) -> tuple:
    """Split the build's feats into the ones that need a slot (``chosen_items``) and the granted / declared ones (``declared``,
    a Counter by name); reports ``feat.unknown`` and ``feat.acquire``."""
    b, D = m.b, m.D
    chosen_items: list[dict] = []
    declared: collections.Counter = collections.Counter()
    for f in b.feats or []:
        name = f.get("name")
        ft = _feat(D, name)
        if ft is None:
            rep.add("feat.unknown", "feat", name, f"feat {name!r} not found in the cache",
                    detail={"level": f.get("level")})
            continue
        label, lvl = f.get("slot"), f.get("level")
        if label in GRANTED_LABELS or (ft.get("acquire") != "Train" and not lvl):
            declared[ft["name"]] += 1
            continue
        if ft.get("acquire") != "Train":
            rep.add("feat.acquire", "feat", ft["name"], f"feat {ft['name']} is {ft.get('acquire')}, not trainable in a slot",
                    detail={"level": lvl, "acquire": ft.get("acquire")}, fix="drop_feat")
            declared[ft["name"]] += 1
            continue
        chosen_items.append({"ft": ft, "label": label, "level": int(lvl) if lvl else 0, "raw": f})
    return chosen_items, declared


class _FeatTimeline:
    """State of one :func:`_check_feats` run: feats owned so far, the schedule built, the feats that found no slot. ``settle``
    handles one level (slots, then prerequisites in a feasible order), ``settle_unleveled`` the feats without a level."""

    def __init__(self, m: "_Model", rep: _Report, declared: collections.Counter, supply_by_level: dict) -> None:
        self.m, self.rep, self.idx = m, rep, m.idx
        self.alter_free = [s for lv in supply_by_level.values() for s in lv if s.get("optional")]
        self.approx = _approx_feats(m.b)
        self.owned: dict = dict(declared)                 # chosen + declared granted feats (not auto)
        self.schedule: list[dict] = []
        self.unplaced: list[dict] = []

    def note_dupe(self, ft: dict, have: int, L) -> None:
        """A feat already owned at the time it is taken (granted earlier, or chosen twice) beyond ``max_times``."""
        approx = self.approx
        if have >= int(ft.get("max_times") or 1):
            fuzzy = ft["name"] in approx
            self.rep.add("feat.dupes", "feat", ft["name"],
                         f"{ft['name']} taken at level {L} while already owned {have} time(s) (max {ft.get('max_times')})"
                         + (f" (the loader matched {approx[ft['name']]!r} approximately: data gap)" if fuzzy else ""),
                         severity="warning" if fuzzy else None, detail={"have": have, "max": ft.get("max_times"), "level": L},
                         fix="drop_feat")

    def _report_no_slot(self, L: int, c: dict, pool: list) -> None:
        """``feat.group`` or ``feat.slot_missing`` for a feat that matched no free slot of ``pool``."""
        rep, idx = self.rep, self.idx
        labels = sorted({s["type"] for s in pool})
        exact = [s for s in pool if s["type"] == c["label"]]
        if c["label"] and exact and not any(_feat_fits(idx, c["ft"], s["type"], c["groups"]) for s in pool):
            rep.add("feat.group", "feat", c["ft"]["name"],
                    f"{c['ft']['name']} (level {L}) is not a {c['label']} feat (groups: {', '.join(c['ft'].get('groups') or ['none'])})",
                    detail={"level": L, "slot": c["label"], "groups": c["ft"].get("groups")}, fix="drop_feat")
        else:
            rep.add("feat.slot_missing", "feat", c["ft"]["name"],
                    f"{c['ft']['name']} (level {L}, {c['label'] or 'unlabelled'}): no free feat slot for it "
                    f"(slots at that level: {', '.join(labels) or 'none'})",
                    detail={"level": L, "label": c["label"], "slots": labels}, fix="drop_feat")
            self.unplaced.append({"name": c["ft"]["name"], "reason": "slots_exhausted" if labels else "no_slot_of_type",
                                  "detail": {"level": L}})

    def _assign_slots(self, L: int, items: list, slots: list) -> list:
        """Match ``items`` to the free slots of level ``L`` (plus the optional Alter Dark Gift slots); returns ``[(item, slot|None)]``."""
        idx = self.idx
        extra = [s for s in self.alter_free if not s["used"] and s not in slots and L >= ALTER_DARK_GIFT_LEVEL and
                 any(_feat_fits(idx, c["ft"], s["type"], c["groups"]) for c in items)]
        pool = slots + extra
        pool_free = [s for s in pool if not s["used"]]
        match = _match_slots(idx, items, pool_free)
        pending = []
        for c, j in zip(items, match):
            if j is None:
                self._report_no_slot(L, c, pool)
                pending.append((c, None))
            else:
                s = pool_free[j]
                s["used"] = True
                pending.append((c, s))
        return pending

    def _take_satisfied(self, L: int, pending: list, ctx_owned: dict) -> list:
        """Take the pending feats whose prerequisites hold, in a feasible order (same-level feats may unlock each other);
        returns the ones left over."""
        m, owned = self.m, self.owned
        todo = list(pending)
        progress = True
        while todo and progress:
            progress = False
            for entry in list(todo):
                c, s = entry
                ctx = m.ctx(L, ctx_owned)
                um = m.unmet(c["ft"].get("requirements"), ctx)
                if not um:
                    todo.remove(entry)
                    self.note_dupe(c["ft"], ctx_owned.get(c["ft"]["name"], 0), L)
                    owned[c["ft"]["name"]] = owned.get(c["ft"]["name"], 0) + 1
                    ctx_owned[c["ft"]["name"]] = ctx_owned.get(c["ft"]["name"], 0) + 1
                    if s is not None:
                        self.schedule.append({"level": L, "slot": s["type"], "name": c["ft"]["name"]})
                    progress = True
        return todo

    def _take_unmet(self, L: int, todo: list, ctx_owned: dict) -> None:
        """``feat.prereq`` / ``feat.none_of`` for the feats whose prerequisites never held; they are still counted."""
        m, rep, owned = self.m, self.rep, self.owned
        for c, s in todo:
            ctx = m.ctx(L, ctx_owned)
            um = m.unmet(c["ft"].get("requirements"), ctx)
            only_none = bool(um) and all(k == "none_of" for k, _ in um)
            code = "feat.none_of" if only_none else "feat.prereq"
            rep.add(code, "feat", c["ft"]["name"], f"{c['ft']['name']} at level {L}: {_describe(um)}",
                    detail={"level": L, "unmet": [_req_text(r) if k == "all" else [_req_text(x) for x in r] for k, r in um]},
                    fix="drop_feat")
            self.note_dupe(c["ft"], ctx_owned.get(c["ft"]["name"], 0), L)
            owned[c["ft"]["name"]] = owned.get(c["ft"]["name"], 0) + 1      # count it: avoid cascading errors
            ctx_owned[c["ft"]["name"]] = ctx_owned.get(c["ft"]["name"], 0) + 1
            if s is not None:
                self.schedule.append({"level": L, "slot": s["type"], "name": c["ft"]["name"], "unmet": _describe(um)})

    def settle(self, L: int, items: list, slots: list) -> None:
        """Assign ``items`` to ``slots`` at level ``L`` and verify their prerequisites in a feasible order."""
        m = self.m
        ctx_owned = m.owned_at(L, self.owned)
        gctx = m.ctx(L, ctx_owned)
        for c in items:
            c["groups"] = _eff_groups(c["ft"], gctx)
        pending = self._assign_slots(L, items, slots)
        todo = self._take_satisfied(L, pending, ctx_owned)
        self._take_unmet(L, todo, ctx_owned)

    def _place_unleveled(self, unleveled: list, supply_by_level: dict) -> list:
        """Match the feats without a level to the slots left over; returns the feats to verify."""
        m, rep, idx = self.m, self.rep, self.idx
        remaining = [s for lv in supply_by_level.values() for s in lv if not s["used"]]
        gctx = m.ctx(m.level, m.owned_at(m.level, self.owned))
        for c in unleveled:
            c["groups"] = _eff_groups(c["ft"], gctx)
        match = _match_slots(idx, unleveled, remaining)
        todo = []
        for c, j in zip(unleveled, match):
            if j is None:
                rep.add("feat.slot_missing", "feat", c["ft"]["name"], f"{c['ft']['name']}: no free feat slot left for it",
                        detail={"level": None, "label": c["label"]}, fix="drop_feat")
                self.unplaced.append({"name": c["ft"]["name"], "reason": "slots_exhausted", "detail": {}})
            else:
                remaining[j]["used"] = True
                self.schedule.append({"level": remaining[j]["level"], "slot": remaining[j]["type"], "name": c["ft"]["name"]})
            todo.append(c)
        return todo

    def settle_unleveled(self, unleveled: list, supply_by_level: dict) -> None:
        """Feats without a level: placed against the remaining slots, prerequisites judged at the build's level."""
        m, rep, owned = self.m, self.rep, self.owned
        rep.add("feat.level_unknown", "feat", "feats",
                f"{len(unleveled)} feat(s) without a level: placed against the remaining slots, prerequisites judged at level {m.level}",
                severity="warning")
        todo = self._place_unleveled(unleveled, supply_by_level)
        ctx_owned = m.owned_at(m.level, owned)
        progress = True
        while todo and progress:
            progress = False
            for c in list(todo):
                if not m.unmet(c["ft"].get("requirements"), m.ctx(m.level, ctx_owned)):
                    todo.remove(c)
                    self.note_dupe(c["ft"], ctx_owned.get(c["ft"]["name"], 0), m.level)
                    owned[c["ft"]["name"]] = owned.get(c["ft"]["name"], 0) + 1
                    ctx_owned[c["ft"]["name"]] = ctx_owned.get(c["ft"]["name"], 0) + 1
                    progress = True
        for c in todo:
            um = m.unmet(c["ft"].get("requirements"), m.ctx(m.level, ctx_owned))
            rep.add("feat.prereq", "feat", c["ft"]["name"], f"{c['ft']['name']}: {_describe(um)}", fix="drop_feat")
            owned[c["ft"]["name"]] = owned.get(c["ft"]["name"], 0) + 1


def _held_by_level(schedule: list, lv_: int) -> collections.Counter:
    """Feats of the schedule placed at or before level ``lv_``."""
    c = collections.Counter()
    for e in schedule:
        if e["level"] <= lv_:
            c[e["name"]] += 1
    return c


def _slot_prereq_feats(m: "_Model", typ_: str) -> set:
    """Feats named by the Feat requirements of the feats that could fill a slot of this type (what an earlier slot must supply)."""
    D = m.D
    out_ = set()
    aliased = _SLOT_ALIAS.get(typ_, typ_)
    candidates = set(m.idx.feats_by_group.get(typ_, ())) | set(m.idx.feats_by_group.get(aliased, ())) | set(m.idx.slot_choices.get(typ_, ()))
    for n_ in candidates:
        reqs_ = (D.feats.get(n_) or {}).get("requirements") or {}
        for grp_ in [reqs_.get("all") or []] + [g if isinstance(g, list) else [g] for g in reqs_.get("one_of") or []]:
            for r_ in grp_:
                if isinstance(r_, dict) and r_.get("type") == "Feat":
                    out_.update(r_.get("item") or [])
    return out_


def _fillable_with_earlier_slots(m: "_Model", schedule: list, slots_: list, status: list, i: int, own_: collections.Counter) -> bool:
    """Retry slot ``i`` assuming the feats that the EARLIER fillable empty slots could take are taken."""
    lv_, typ_ = slots_[i]
    opt = collections.Counter()
    need_ = _slot_prereq_feats(m, typ_)
    for j in range(i):
        if status[j] and need_:
            lj, tj = slots_[j]
            for n in _slot_options(m, lj, tj, m.owned_at(lj, _held_by_level(schedule, lj)), only=need_):
                opt[n] = 1
    if opt:
        own2 = collections.Counter(own_)
        own2.update(opt)
        return bool(_slot_options(m, lv_, typ_, m.owned_at(lv_, own2), free=opt, first=True))
    return False


def _slot_fillability(m: "_Model", schedule: list, slots_: list) -> list:
    """For each empty slot ``(level, type)`` of ``slots_`` (sorted): True when some legal feat of THIS build can fill it (B5).

    A slot that no legal feat can fill is not a defect of the build (the level-30 "Dark Gift Upgrade" slot of the Epic entry takes only
    "Enhanced <dark gift>" feats, which need the dark gift: a Duergar has none). A slot that fails the plain test is retried assuming
    the feats the earlier fillable empty slots could take are taken (a Dark Gift Upgrade slot needs a dark gift that an earlier empty
    Dark Gift slot would supply; the pact slots need a pact). The plain test stops at the first feat found, so a complete build pays
    almost nothing."""
    status: list = []
    for i, (lv_, typ_) in enumerate(slots_):
        own_ = _held_by_level(schedule, lv_)
        ok = bool(_slot_options(m, lv_, typ_, m.owned_at(lv_, own_), first=True))
        if not ok:
            ok = _fillable_with_earlier_slots(m, schedule, slots_, status, i, own_)
        status.append(ok)
    return status


#: Build fields ``_check_feats`` (and everything that runs before it in ``check``) never reads: the trees, the raw text and the labels.
_FEATS_UNREAD = frozenset(("name", "source", "url", "date", "game_update", "enhancements", "destinies", "reaper", "gear_text", "stances", "raw"))
_FEATS_FIELDS_BY_TYPE: dict = {}      # build class -> the field names read, filled at the first call (no import of the build model here)
FEATS_MEMO_MAX = 4096       # [D] entries of LegalIndex.feats_memo before it is cleared (a result is a few KB: schedule, owned feats, findings), 2026-12-15


def _feats_key(m: "_Model", rep: _Report):
    """Frozen key of everything ``_check_feats`` reads: the build fields above, the access, the findings already in the report and the
    skills noted so far (None when a part cannot be pickled: the plain call is made)."""
    if m.skills_needed:
        return None
    b = m.b
    names = _FEATS_FIELDS_BY_TYPE.get(type(b))
    if names is None:
        names = _FEATS_FIELDS_BY_TYPE[type(b)] = tuple(f.name for f in dataclasses.fields(b) if f.name not in _FEATS_UNREAD)
    try:
        return pickle.dumps(([getattr(b, n) for n in names], m.acc, rep.mode, [(v["code"], v["subject"], v["message"]) for v in rep.items]), 4)
    except Exception:                                  # noqa: BLE001 - an unpicklable field: no memo
        return None


def _check_feats(m: "_Model", rep: _Report) -> dict:
    """``_check_feats_run`` through a memo on the model's index (``LegalIndex.feats_memo``), engine loop 41. Builds that differ only in
    gear, enhancements or destinies read the same feat slice: the result, the findings the run added to ``rep`` (replayed in order through
    ``rep.add``, so the report's own de-duplication applies) and the skills it reserved are stored once and replayed. A hit unpickles the stored blob, so
    every call gets fresh objects and none is shared with the memo or with another report."""
    memo = m.idx.feats_memo
    key = _feats_key(m, rep)
    blob = memo.get(key) if key is not None else None
    if blob is not None:
        result, calls, skills = pickle.loads(blob)     # fresh objects on every hit: nothing is shared with the memo
        for args, kwargs in calls:
            rep.add(*args, **kwargs)
        m.skills_needed.update(skills)
        return result
    if key is None:
        return _check_feats_run(m, rep)
    calls: list = []
    orig_add = rep.add

    def recording_add(*args, **kwargs):
        calls.append((args, kwargs))
        return orig_add(*args, **kwargs)

    rep.add = recording_add                            # instance attribute, removed below
    try:
        result = _check_feats_run(m, rep)
    finally:
        del rep.add
    try:
        blob = pickle.dumps((result, calls, dict(m.skills_needed)), 4)
    except Exception:                                  # noqa: BLE001 - an unpicklable finding: not stored
        return result
    if len(memo) >= FEATS_MEMO_MAX:
        memo.clear()
    memo[key] = blob
    return result


def _check_feats_run(m: "_Model", rep: _Report) -> dict:
    """Match feats to slots level by level, verify prerequisites in timeline order, return the schedule and owned feats."""
    chosen_items, declared = _collect_chosen_feats(m, rep)
    by_level: dict[int, list] = collections.defaultdict(list)
    unleveled: list = []
    for c in chosen_items:
        (by_level[c["level"]] if 1 <= c["level"] <= m.level else unleveled).append(c)
    if any(c["label"] is None for c in chosen_items) and m.mode == "lenient":
        rep.add("feat.slot_unlabelled", "feat", "feats", "some feats carry no slot label: matched to slots by level and group",
                severity="warning")
    supply_by_level: dict[int, list] = collections.defaultdict(list)
    for s in m.supply:
        supply_by_level[s["level"]].append(dict(s, used=False))
    timeline = _FeatTimeline(m, rep, declared, supply_by_level)
    for L in sorted(by_level):
        timeline.settle(L, by_level[L], supply_by_level.get(L, []))
    if unleveled:
        timeline.settle_unleveled(unleveled, supply_by_level)
    all_empty = [(s["level"], s["type"]) for lv in supply_by_level.values() for s in lv if not s["used"] and not s.get("optional")]
    slots_ = sorted(all_empty)
    status = _slot_fillability(m, timeline.schedule, slots_)
    empty = [sl for sl, ok in zip(slots_, status) if ok]
    unfillable = [sl for sl, ok in zip(slots_, status) if not ok]
    if empty and (chosen_items or declared):
        rep.add("feat.slot_empty", "feat", "slots", f"{len(empty)} feat slot(s) empty: " +
                ", ".join(f"{lv} {t}" for lv, t in sorted(empty)[:8]) + (" ..." if len(empty) > 8 else ""),
                severity="warning", detail={"empty": sorted(empty), "unfillable": sorted(unfillable)})
    supply_n = sum(1 for lv in supply_by_level.values() for s in lv if not s.get("optional"))
    return {"owned": timeline.owned, "schedule": timeline.schedule, "unplaced": timeline.unplaced, "empty": sorted(empty),
            "unfillable": sorted(unfillable), "supply": supply_n, "used": supply_n - len(empty) - len(unfillable)}


# --------------------------------------------------------------------------- rules: skills

def _skill_budget(m: "_Model", rep: _Report) -> dict:
    """Skill ranks required by Skill prerequisites against the skill points of the build (upper bound) [M]."""
    need = m.skills_needed
    if not need:
        return {"points": None, "reserved": 0}
    D = m.D
    ab36 = m.abilities_at(m.level)
    int_mod = fx.base_stat_to_bonus(ab36.get("Intelligence", 10))
    race_sp = int(m.race.get("skill_points") or 0)
    pts = 0
    class_skills: set = set()
    for i, c in enumerate(m.cbl[:m.level]):
        info = D.classes.get(c) or {}
        class_skills |= set(info.get("class_skills") or [])
        per = max(1, int(info.get("skill_points") or 0) + int_mod + race_sp)
        pts += per * (4 if i == 0 else 1)
    reserved = 0
    for sk, v in need.items():
        is_class = sk in class_skills
        top = m.level + 3 if is_class else (m.level + 3) / 2
        if v > top:
            rep.add("skill.points", "feat", sk, f"{sk} {v:g} ranks required, at most {top:g} at level {m.level}")
        reserved += v * (1 if is_class else 2)
    if reserved > pts:
        rep.add("skill.points", "feat", "skills", f"{reserved:g} skill points reserved, {pts} available")
    return {"points": pts, "reserved": reserved}


def skill_points_at(build, level: int, access=None, data=None, *, _model=None) -> int:
    """Skill points the build gets at heroic level ``level`` (1-based): class points + Intelligence modifier (base, level-ups and
    declared tome at that level) + race points, at least 1, times 4 at level 1 [M] ddowiki Skills, 2026-11-06."""
    D = data if data is not None else cache.load()
    m = _model
    if m is None:
        acc = access if access is not None else Access.from_build(build)
        m = _Model(build, D, acc, _Report(acc.mode))
    if level < 1 or level > len(m.cbl):
        return 0
    info = D.classes.get(m.cbl[level - 1]) or {}
    int_mod = fx.base_stat_to_bonus(m.abilities_at(level).get("Intelligence", 10))
    per = max(1, int(info.get("skill_points") or 0) + int_mod + int(m.race.get("skill_points") or 0))
    return per * (4 if level == 1 else 1)


def _grid_of(build) -> dict:
    g = (build.raw or {}).get("skills_grid")
    return g if isinstance(g, dict) else {}


def _grid_spent(grid: dict, level: int) -> float:
    total = 0.0
    for pts in grid.values():
        if pts and len(pts) >= level:
            with contextlib.suppress(TypeError, ValueError):
                total += float(pts[level - 1] or 0)
    return total


def _check_skill_grid(m: "_Model", rep: _Report) -> dict:
    """Skill points spent per heroic level against the points of the class taken at that level (F5). The grid is optional
    (``Build.raw["skills_grid"]``, points per level); a build without one is not judged."""
    grid = _grid_of(m.b)
    if not grid:
        return {"levels": 0, "over": []}
    over = []
    for L in range(1, min(HEROIC_LEVELS, len(m.cbl)) + 1):
        spent, avail = _grid_spent(grid, L), skill_points_at(m.b, L, _model=m)
        if spent > avail + 1e-9:
            over.append({"level": L, "class": m.cbl[L - 1], "spent": spent, "available": avail})
            rep.add("skill.grid", "skills", f"level {L}",
                    f"level {L} ({m.cbl[L - 1]}) spends {spent:g} skill points, the level gives {avail}",
                    detail={"level": L, "spent": spent, "available": avail}, fix="fit_skills")
    return {"levels": min(HEROIC_LEVELS, len(m.cbl)), "over": over}


def fit_skills(build, access=None, data=None):
    """Copy of ``build`` whose skills grid spends at most the points each heroic level gives (F5), plus a log of the changes.

    Points over the budget of a level are taken from the skill with the most points at that level (ties: name) and re-placed, one
    point at a time, at the nearest later level with unspent points (then the nearest earlier one), so the final ranks stay as
    close to the wish as the budget allows; a point that fits nowhere is dropped. A grid that already fits (or no grid) comes back
    unchanged. Never mutates ``build``. Returns ``(build, [{"level", "skill", "moved_to"}])``."""
    D = data if data is not None else cache.load()
    acc = access if access is not None else Access.from_build(build)
    grid = _grid_of(build)
    if not grid:
        return build, []
    m = _Model(build, D, acc, _Report(acc.mode))
    n = min(HEROIC_LEVELS, len(m.cbl))
    new = {sk: list(pts) for sk, pts in grid.items()}
    avail = {L: skill_points_at(build, L, _model=m) for L in range(1, n + 1)}
    log = []

    def spare(L: int) -> float:
        return avail[L] - _grid_spent(new, L)

    for L in range(1, n + 1):
        while _grid_spent(new, L) > avail[L] + 1e-9:
            cands = sorted(((sk, pts[L - 1]) for sk, pts in new.items() if len(pts) >= L and pts[L - 1] > 0),
                           key=lambda kv: (-kv[1], kv[0]))
            if not cands:
                break
            sk = cands[0][0]
            new[sk][L - 1] -= 1
            dest = next((L2 for L2 in list(range(L + 1, n + 1)) + list(range(L - 1, 0, -1))
                         if spare(L2) >= 1 and len(new[sk]) >= L2), None)
            if dest is not None:
                new[sk][dest - 1] += 1
            log.append({"level": L, "skill": sk, "moved_to": dest})
    if not log:
        return build, []
    raw = dict(build.raw or {})
    raw["skills_grid"] = new
    return dataclasses.replace(build, raw=raw), log
