"""Repair R5 (feats) and the feat helpers shared by the operators: ``_repair_feats``, ``blocked_feats``, ``_fill_empty_slots``,
``empty_feat_slots``, ``_with_feats``, ``_filler_rank``. Depends on ``core``, ``gate`` and ``repair_steps``."""
from __future__ import annotations

import collections
import dataclasses

from .. import catalog, legal

from .constants import FROZEN_FEAT_SLOTS, CHAIN_MAX, VALUE_POOL_MIN, FEAT_FILL_VALUE_OPTIONS, _VALUE_TYPES
from .core import _feat_entry, _sorted_feats
from .gate import _errors, _log
from .repair_steps import _repair_stats, _ability_needs

def _protected_feats(build, ctx) -> set:
    """Feats named by a requirement of an element the build holds (dropped last, design R5)."""
    dem = ctx.demanded()
    have = {(e.get("tree"), e.get("internal")) for g in (build.enhancements, build.destinies) for e in g if not e.get("unresolved")}
    return {f for f, lst in dem.items() if any(x in have for x in lst)} | set(ctx.fresh)


def _item_feat_needs(entry, ctx) -> list:
    """Trainable feats named by the all-requirements of a held element (and of its chosen selection)."""
    it = ctx.items(entry.get("tree")).get(entry.get("internal")) or {}
    blocks = [it.get("requirements")] + [s.get("requirements") for s in it.get("selections", []) or [] if s.get("name") == entry.get("selection")]
    out = []
    for blk in blocks:
        for r in (blk or {}).get("all", []):
            if r.get("type") == "Feat":
                for f in r.get("item") or []:
                    if f in ctx.data.feats and (ctx.data.feats[f].get("acquire") == "Train") and f not in out:
                        out.append(f)
    return out


def _feat_family(ctx, a: str, b: str) -> bool:
    ga = set((ctx.data.feats.get(a) or {}).get("groups") or [])
    gb = set((ctx.data.feats.get(b) or {}).get("groups") or [])
    return bool(ga & gb)


def blocked_feats(build, ctx) -> frozenset:
    """Feats of the fighting-style chains the build's weapons never use (B7): ``legal.STYLE_CHAINS`` minus the chains whose stances
    the gear puts the build in (``legal.gear_stances``, the automatic stances of Stances.xml on the main hand and off hand, [E]).
    A Perfect Two Handed Fighting chain on a sword-and-board or single-weapon build, or a Shield Mastery chain on a two-hander, is
    blocked. Empty when the gear is unknown (no main-hand weapon read) or ``legal`` has no style table.

    Handwraps are NOT blocked from the Two Weapon Fighting chain: the chain is usable with the ``Handwraps`` stance
    (ddowiki "Two weapon fighting" [M]) and 3 of the 3 adequate handwraps builds of the KB take it (Perfect TWF in 2 of 3), so
    banning it would contradict the evidence the engine is calibrated on. The feats still give hit points
    (``HitpointsStyleBonus``) whatever the stance, which the objective prices; blocking only decides what is *added*."""
    chains = getattr(legal, "STYLE_CHAINS", None)
    stances = getattr(legal, "gear_stances", None)
    dead = legal.dead_feats(ctx.engine, ctx.data)                      # round 3: feats the engine cannot use are never added
    if not chains or stances is None:
        return dead
    text = build.gear_text or ""
    got = ctx._blocked.get(text)
    if got is None:
        try:
            active = stances(text, int(build.level or 36), ctx.data)
        except Exception:                                    # noqa: BLE001 - an unreadable gear text blocks nothing
            active = None
        got = frozenset() if active is None else frozenset(n for _cn, feats, sts in chains if not (set(sts) & set(active)) for n in feats)
        if len(ctx._blocked) > 512:
            ctx._blocked.clear()
        ctx._blocked[text] = got
    return got | dead


def _prefer_usable(opts: list, build, ctx) -> list:
    """``opts`` without the feats of blocked style chains, unless that leaves nothing (then ``opts`` unchanged)."""
    if not opts:
        return opts
    bl = blocked_feats(build, ctx) | legal.class_threshold_unmet(build)     # round 3: Knowledge of Battle / Grace of Battle below their Favored Soul share do nothing
    dead = legal.dead_feats(ctx.engine, ctx.data) | legal.class_threshold_unmet(build)
    ok = [n for n in opts if n not in bl]
    if ok:
        return ok
    return [n for n in opts if n not in dead]        # a style chain the gear never uses is a last resort; a feat the engine cannot use never


def _fill_empty_slots(build, entries: list, ctx, log, avoid=(), by_value: bool = False) -> list:
    """Fill empty feat slots (not the frozen dark-gift ones) with the highest-weight legal feat."""
    supply = collections.Counter((s["level"], s["type"]) for s in legal.feat_slots(build, ctx.data))
    used = collections.Counter((int(f["level"]), f.get("slot")) for f in entries)
    names = collections.Counter(f["name"] for f in entries)
    out = list(entries)
    for (lv, typ) in sorted(supply):
        if typ in FROZEN_FEAT_SLOTS:
            continue
        for _ in range(supply[(lv, typ)] - used.get((lv, typ), 0)):
            owned = [f["name"] for f in out if int(f["level"]) < lv]
            tmp = dataclasses.replace(build, feats=_sorted_feats(out))
            opts = [n for n in legal.feat_options(tmp, {"level": lv, "type": typ}, owned=owned, access=ctx.access, data=ctx.data)
                    if names.get(n, 0) < 1 and n not in avoid]
            if not opts:
                continue
            opts = _prefer_usable(opts, build, ctx)
            if not opts:
                continue
            best = sorted(opts, key=lambda n: _filler_rank(ctx, n, typ, by_value))[0]
            out.append(_feat_entry(build, lv, best, typ))
            names[best] += 1
            _log(log, "add", "feat", best, "feat.slot_empty", level=lv, slot=typ)
    return out


def _restore_levels(cur, placed: list, original, ctx) -> list:
    """The scheduler may permute feats of one slot type across the levels of that type; put every feat back on the level it
    had (same slot type) when the permuted result is still legal. Keeps repairs small. Falls back to ``placed``."""
    want = collections.defaultdict(list)
    for f in original.feats or []:
        want[f.get("name")].append((int(f.get("level") or 0), f.get("slot")))
    by_type = collections.defaultdict(list)
    for p in placed:
        by_type[p["slot"]].append(p)
    out = []
    for typ in sorted(by_type, key=str):
        ps = sorted(by_type[typ], key=lambda p: (p["level"], p["name"]))
        free = collections.Counter(p["level"] for p in ps)
        left = []
        for p in sorted(ps, key=lambda p: p["name"]):
            lv = next((l for l, t in want.get(p["name"], []) if t == typ and free.get(l, 0) > 0), None)
            if lv is not None:
                free[lv] -= 1
                want[p["name"]].remove((lv, typ))
                out.append({"level": lv, "slot": typ, "name": p["name"]})
            else:
                left.append(p)
        slots_left = sorted(l for l, n in free.items() for _ in range(n))
        for p, lv in zip(sorted(left, key=lambda p: (p["level"], p["name"])), slots_left):
            out.append({"level": lv, "slot": typ, "name": p["name"]})
    if sorted((p["level"], p["slot"] or "", p["name"]) for p in out) == sorted((p["level"], p["slot"] or "", p["name"]) for p in placed):
        return placed
    trial = dataclasses.replace(cur, feats=_sorted_feats([_feat_entry(cur, p["level"], p["name"], p["slot"]) for p in out]))
    if any(v["code"].startswith("feat.") for v in _errors(ctx.check(trial))):
        return placed
    return out


def _wanted_feats(build, ctx, log, types: set) -> list:
    """The feats ``_repair_feats`` must place: the known feats of ``build`` (an unknown one is dropped and logged) and the feats its kept
    elements demand and it does not hold yet (added and logged), as ``{"name", "label"}`` rows."""
    D = ctx.data
    wanted = []
    for f in _sorted_feats(list(build.feats or [])):
        if f.get("unresolved") or f.get("name") not in D.feats:
            _log(log, "drop", "feat", f.get("name"), "feat.unknown")
            continue
        wanted.append({"name": f["name"], "label": f.get("slot")})
    have_names = {w["name"] for w in wanted} | set(legal.granted_feats(build, 36, D, ctx.access))
    for e in list(build.enhancements or []) + list(build.destinies or []):
        if e.get("unresolved"):
            continue
        for f in _item_feat_needs(e, ctx):
            if f not in have_names:
                have_names.add(f)
                wanted.append({"name": f, "label": None})
                _log(log, "add", "feat", f, "feat.prereq", for_item=e.get("internal"))
    return wanted


def _missing_chain(cur, wanted: list, name: str, dropped_names: set) -> list:
    """The prerequisite feats of ``name`` that are neither wanted nor dropped yet (``catalog.feat_chain`` over the wanted feats)."""
    try:
        owned_like = dataclasses.replace(cur, feats=[{"name": w["name"]} for w in wanted])
        chain = catalog.feat_chain([name], build=owned_like)
    except Exception:                                    # noqa: BLE001 - no prerequisite chain means nothing to add
        chain = []
    have = {w["name"] for w in wanted}
    return [c for c in chain if c != name and c not in have and c not in dropped_names]


def _feat_victim(wanted: list, w_u: dict, name: str, ctx, protected: set):
    """The wanted feat to drop so that the unplaceable ``w_u`` can stay: the lowest-weight feat of its slot type or family that is not
    protected or frozen, ``w_u`` itself when it is the weakest, ``None`` when nothing can be displaced."""
    pool = [w_u] + [w for w in wanted if w is not w_u and w["name"] not in protected and w["label"] not in FROZEN_FEAT_SLOTS
                    and (w["label"] is None or w["label"] == w_u["label"] or _feat_family(ctx, w["name"], name))]
    if name in protected:
        pool = pool[1:]
    if not pool:
        return None
    return sorted(pool, key=lambda w: (ctx.feat_weight(w["name"], w["label"]) + (100.0 if w["label"] in FROZEN_FEAT_SLOTS else 0.0),
                                       w["name"]))[0]


def _drop_demanding_items(cur, name: str, ctx, log):
    """A demanded feat nobody can displace: drop the elements that need it. Returns ``(build, dropped_any)``."""
    D = ctx.data
    dropped_items = False
    for tn, inn in ctx.demanded().get(name, []):
        for g in ("enhancements", "destinies"):
            gone = {inn} | {i for t2, i in legal.dependents(tn, inn, D) if t2 == tn}
            kept = [e for e in getattr(cur, g) if not (e.get("tree") == tn and e.get("internal") in gone)]
            if len(kept) != len(getattr(cur, g)):
                cur = dataclasses.replace(cur, **{g: kept})
                dropped_items = True
                _log(log, "drop", "item", inn, "item.req", tree=tn, because=name)
    return cur, dropped_items


def _repair_feats(build, ctx, log, fill: bool = True):
    """R5: re-place every feat with ``legal.schedule_feats`` (author slot type as a hint), add missing prerequisite chains,
    fix ability prerequisites with ``allocate_stats``, drop the lowest-priority feat that cannot be placed (a feat demanded by a
    kept element last, then the element and its dependents), fill empty slots. Returns ``(build, changed, dropped_items)``."""
    D = ctx.data
    types = {s["type"] for s in legal.feat_slots(build, D)}
    protected = _protected_feats(build, ctx)
    wanted = _wanted_feats(build, ctx, log, types)
    cur = build
    chain_done: set = set()
    stats_fixed = False
    dropped_items = False
    dropped_names: set = set()
    placed = None
    for _ in range(14):
        args = [(w["name"], (w["label"] if w["label"] in types else None)) for w in wanted]
        res = legal.schedule_feats(cur, args, access=ctx.access, data=D)
        if not res["unplaced"]:
            placed = res["placed"]
            break
        u = res["unplaced"][0]
        name, reason = u["name"], u["reason"]
        w_u = next((w for w in wanted if w["name"] == name), None)
        if w_u is None:
            break
        if w_u["label"] is not None and w_u["label"] in types:
            w_u["label"] = None                                  # second chance: any compatible slot type
            continue
        if reason == "ability" and not stats_fixed:
            stats_fixed = True
            cur2, ch = _repair_stats(cur, None, ctx, log, needs=_ability_needs([w["name"] for w in wanted], ctx))
            if ch:
                cur = cur2
                continue
        if reason == "never_satisfiable" and name not in chain_done:
            chain_done.add(name)
            add = _missing_chain(cur, wanted, name, dropped_names)
            if add and len(add) <= CHAIN_MAX:
                for c in add:
                    wanted.append({"name": c, "label": None})
                    _log(log, "add", "feat", c, "feat.prereq", for_feat=name)
                continue
        victim = _feat_victim(wanted, w_u, name, ctx, protected)
        if victim is not None:
            wanted.remove(victim)
            dropped_names.add(victim["name"])
            _log(log, "drop", "feat", victim["name"], "feat." + ("slot_missing" if reason in ("no_slot_of_type", "slots_exhausted") else reason),
                 for_feat=name)
        else:                                                   # a demanded feat nobody can displace: drop the elements that need it
            wanted.remove(w_u)
            dropped_names.add(name)
            cur, dropped_any = _drop_demanding_items(cur, name, ctx, log)
            dropped_items = dropped_items or dropped_any
    if placed is None:
        return build, False, dropped_items
    placed = _restore_levels(cur, placed, build, ctx)
    entries = [_feat_entry(cur, p["level"], p["name"], p["slot"]) for p in placed]
    if fill:
        entries = _fill_empty_slots(cur, entries, ctx, log)
    entries = _sorted_feats(entries)
    old = sorted((int(f["level"]), f["name"], f.get("slot")) for f in build.feats or [])
    new = sorted((int(f["level"]), f["name"], f.get("slot")) for f in entries)
    changed = old != new or cur is not build
    return dataclasses.replace(cur, feats=entries), changed, dropped_items


def _filler_rank(ctx, name: str, slot_type, by_value: bool = False) -> tuple:
    """Sort key of a feat offered to fill a slot: KB weight first; among equal weights the feat with the best static value prior
    (hit points, DCs, spell power, resistances before skill-only feats), then the name (finding 15: ``Acrobatic`` filled slots because
    it comes first in the alphabet)."""
    memo = ctx.__dict__.setdefault("_prior", {})
    pr = memo.get(name)
    if pr is None:
        types = [t for ef in (ctx.data.feats.get(name) or {}).get("effects") or [] for t in ef.get("types") or []]
        pr = memo[name] = max((_VALUE_TYPES.get(t, 1.0) for t in types), default=0.0)
    if by_value:
        return (-pr, -ctx.feat_weight(name, slot_type), name)
    return (-ctx.feat_weight(name, slot_type), -pr, name)


def _sched_feats(cand, ctx) -> list:
    return ctx.check(cand.build, "full").get("schedule", {}).get("feats", [])


def _feat_support(ctx, typ: str, name: str) -> list:
    return list((((ctx.catalog_pools.get("support") or {}).get("feats") or {}).get(typ) or {}).get(name, []))


def _with_feats(build, names, ctx, log=None):
    """The build with extra feats placed by the scheduler (and prerequisite chains), or ``None`` when they do not fit."""
    names = [n for n in names if n in ctx.data.feats]
    tmp = dataclasses.replace(build, feats=list(build.feats or []) + [{"level": 0, "name": n, "slot": None, "class": ""} for n in names])
    prev = set(ctx.fresh)
    ctx.fresh = prev | set(names)
    try:
        nb, ch, _items = _repair_feats(tmp, ctx, log if log is not None else [], fill=False)
    finally:
        ctx.fresh = prev
    have = collections.Counter(f["name"] for f in nb.feats)
    if not ch or any(have.get(n, 0) < 1 for n in names):
        return None
    if ctx.check(nb)["ok"]:
        return nb
    return None


def empty_feat_slots(build, ctx) -> list[tuple[int, str]]:
    """Empty ``(level, slot type)`` feat slots of ``build`` that a move may fill (not the frozen dark-gift slots)."""
    rep = ctx.check(build)
    return [(int(lv), t) for lv, t in rep["budgets"]["feat_slots"]["empty"] if t not in FROZEN_FEAT_SLOTS]


def _fill_options(build, lv: int, typ: str, ctx) -> tuple[list, list]:
    """``(scheduled feats, legal feat names)`` for the empty slot ``(lv, typ)``: feats the build does not own yet."""
    sched = ctx.check(build, "full").get("schedule", {}).get("feats", [])
    names = collections.Counter(f["name"] for f in sched)
    owned_before = [x["name"] for x in sched if x["level"] < lv]
    opts = [n for n in legal.feat_options(build, {"level": lv, "type": typ}, owned=owned_before, access=ctx.access, data=ctx.data)
            if names.get(n, 0) == 0]
    return sched, opts


def _with_feat_in_slot(build, sched, lv: int, typ: str, name: str):
    entries = [_feat_entry(build, x["level"], x["name"], x["slot"]) for x in sched] + [_feat_entry(build, lv, name, typ)]
    return dataclasses.replace(build, feats=_sorted_feats(entries))


def _fill_pool(ctx, usable: list, typ: str, max_options: int) -> list:
    """Feats scored for one empty slot: the ``max_options`` best by KB weight plus the ``FEAT_FILL_VALUE_OPTIONS`` best by their static
    value prior (round 4: a feat nobody in the KB takes, Toughness for a warlock, Epic Toughness, Legendary Toughness, Epic Damage
    Reduction, a Past Life that gives hit points, was never offered to the scored fill, so the freed style-chain slots of an
    Eldritch Blast warlock went to Mental Toughness and Augment Summoning). The union keeps the KB order first, then the value order."""
    kb = sorted(usable, key=lambda n: (-ctx.feat_weight(n, typ), n))[:max_options]
    seen = set(kb)
    by_value = [n for n in sorted(usable, key=lambda n: _filler_rank(ctx, n, typ, True)) if n not in seen
                and -_filler_rank(ctx, n, typ, True)[0] >= VALUE_POOL_MIN][:FEAT_FILL_VALUE_OPTIONS]
    return kb + by_value
