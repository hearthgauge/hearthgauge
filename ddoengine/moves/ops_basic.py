"""Feat operators (swap, fill, chain, reorder) and the stat operator (``op_stat_shift``). Each takes ``(cand, rng, ctx)`` and returns a
Candidate or ``None``. Depends on ``commit``, ``repair_feats`` and ``repair_steps``."""
from __future__ import annotations

import collections
import dataclasses

from .. import catalog, legal

from .constants import ABILITIES, FROZEN_FEAT_SLOTS, CHAIN_MAX, ABILITY_MAX
from .core import _pick, _feat_entry, _sorted_feats, _kb_origin, _rec, _parent_ids
from .repair_steps import _stat_priority
from .repair_feats import (
    _protected_feats, blocked_feats, _prefer_usable, _sched_feats, _feat_support, _with_feats, empty_feat_slots,
    _fill_options, _with_feat_in_slot,
)
from .commit import _commit, _origin_of

def op_feat_swap(cand, rng, ctx):
    """Replace one feat by another legal for the same slot, drawn by KB frequency (0.6) and uniform (0.4)."""
    b = cand.build
    sched = _sched_feats(cand, ctx)
    dem = _protected_feats(b, ctx)
    names = collections.Counter(f["name"] for f in sched)
    dependents = ctx.legal_index.feat_dependents
    pool, w = [], []
    for f in sched:
        if f["slot"] in FROZEN_FEAT_SLOTS or f["name"] in dem:
            continue
        if any(names.get(d, 0) for d in dependents.get(f["name"], ())):
            continue
        pool.append(f)
        w.append(1.6 - min(1.0, ctx.feat_weight(f["name"], f["slot"])))
    victim = _pick(rng, pool, w)
    if victim is None:
        return None
    L, typ = int(victim["level"]), victim["slot"]
    owned_before = [x["name"] for x in sched if x["level"] < L]
    opts = [n for n in legal.feat_options(b, {"level": L, "type": typ}, owned=owned_before, access=ctx.access, data=ctx.data)
            if names.get(n, 0) == 0]
    if not opts:
        return None
    opts = _prefer_usable(opts, b, ctx)
    new = _pick(rng, opts, [ctx.feat_weight(n, typ) for n in opts])
    if new is None:
        return None
    entries = [_feat_entry(b, x["level"], new if x is victim else x["name"], x["slot"]) for x in sched]
    sup = _feat_support(ctx, typ, new)
    rec = _rec("feat", f"{new}@{L}", _kb_origin(ctx, sup, "feat_swap"), "mutate:feat_swap", _parent_ids(cand),
               replaced=victim["name"], slot=typ)
    return _commit(cand, dataclasses.replace(b, feats=_sorted_feats(entries)), cand.gear, [rec], ctx, "feat_swap")


def op_feat_fill(cand, rng, ctx):
    """Put a legal feat (KB frequency 0.6, uniform 0.4) into one EMPTY feat slot. ``feat_swap`` only replaces placed feats, so
    without this operator a slot a seed left empty stays empty (review F2)."""
    b = cand.build
    empties = empty_feat_slots(b, ctx)
    if not empties:
        return None
    lv, typ = empties[int(rng.random() * len(empties)) % len(empties)]
    sched, opts = _fill_options(b, lv, typ, ctx)
    if not opts:
        return None
    opts = _prefer_usable(opts, b, ctx)
    new = _pick(rng, opts, [ctx.feat_weight(n, typ) for n in opts])
    if new is None:
        return None
    rec = _rec("feat", f"{new}@{lv}", _kb_origin(ctx, _feat_support(ctx, typ, new), "feat_fill"), "mutate:feat_fill", _parent_ids(cand),
               slot=typ, filled=True)
    return _commit(cand, _with_feat_in_slot(b, sched, lv, typ, new), cand.gear, [rec], ctx, "feat_fill")


def op_feat_chain(cand, rng, ctx):
    """Pick a goal feat the KB uses, add its prerequisite chain (``catalog.feat_chain``) and let the scheduler place it,
    displacing the lowest-priority feats when slots run out."""
    b = cand.build
    owned = {f["name"] for f in b.feats or []}
    goals, w = [], []
    bl = blocked_feats(b, ctx)
    for typ, rows in sorted((ctx.catalog_pools.get("feats") or {}).items()):
        if typ in FROZEN_FEAT_SLOTS or typ == "Unlabelled":
            continue
        for n, freq in sorted(rows.items()):
            if n not in owned and n in ctx.data.feats and n not in bl:       # B7: no goal in a style chain the gear never uses
                goals.append((typ, n))
                w.append(float(freq) + 0.2)
    pick = _pick(rng, goals, w)
    if pick is None:
        return None
    typ, goal = pick
    try:
        chain = catalog.feat_chain([goal], build=b)
    except Exception:                                    # noqa: BLE001 - no prerequisite chain means no move
        return None
    if not chain or len(chain) > CHAIN_MAX + 1:
        return None
    nb = _with_feats(b, chain, ctx)
    if nb is None:
        ctx.stats["unplaceable:feat_chain"] += 1
        return None
    sup = _feat_support(ctx, typ, goal)
    recs = []
    for f in nb.feats:
        if f["name"] in chain:
            org = _kb_origin(ctx, _feat_support(ctx, f.get("slot"), f["name"]) or (sup if f["name"] == goal else []), "feat_chain")
            recs.append(_rec("feat", f"{f['name']}@{int(f['level'])}", org, "mutate:feat_chain", _parent_ids(cand), goal=goal,
                             chain=list(chain)))
    return _commit(cand, nb, cand.gear, recs, ctx, "feat_chain", fresh=chain)


def op_feat_reorder(cand, rng, ctx):
    """Swap the levels of two feats of the same slot type (a different feat timeline, same feat set)."""
    b = cand.build
    sched = _sched_feats(cand, ctx)
    by_type = collections.defaultdict(list)
    for f in sched:
        if f["slot"] not in FROZEN_FEAT_SLOTS:
            by_type[f["slot"]].append(f)
    types = [t for t in sorted(by_type) if len({x["level"] for x in by_type[t]}) >= 2]
    typ = _pick(rng, types, [len(by_type[t]) for t in types])
    if typ is None:
        return None
    lst = sorted(by_type[typ], key=lambda f: (f["level"], f["name"]))
    a = lst[int(rng.random() * len(lst)) % len(lst)]
    others = [f for f in lst if f["level"] != a["level"]]
    c = others[int(rng.random() * len(others)) % len(others)]
    entries = []
    for f in sched:
        lv = c["level"] if f is a else (a["level"] if f is c else f["level"])
        entries.append(_feat_entry(b, lv, f["name"], f["slot"]))
    recs = []
    for f, lv in ((a, c["level"]), (c, a["level"])):
        org = _origin_of(cand, "feat", f"{f['name']}@{f['level']}") or "improvised:feat_reorder"
        recs.append(_rec("feat", f"{f['name']}@{lv}", org, "mutate:feat_reorder", _parent_ids(cand), moved_from=f["level"]))
    return _commit(cand, dataclasses.replace(b, feats=_sorted_feats(entries)), cand.gear, recs, ctx, "feat_reorder", repair_ok=False)


def _spend_pool(scores: dict, pool: int, first: str, build) -> dict:
    """Creation scores with the point-buy points left over spent on ``first`` and then on the build's stat priority (cheapest
    one-point raise first within a rank); scores only go up, never past 18, never past the pool."""
    cost = lambda d: sum(legal.POINT_COST[v] for v in d.values())
    out = dict(scores)
    order = [first] + [a for a in _stat_priority(build) if a != first] + [a for a in ABILITIES if a != first and a not in _stat_priority(build)]
    for _ in range(40):
        for a in order:
            if out[a] < ABILITY_MAX and cost(out) - legal.POINT_COST[out[a]] + legal.POINT_COST[out[a] + 1] <= pool:
                out[a] += 1
                break
        else:
            break
    return out


def op_stat_shift(cand, rng, ctx):
    """Move one point-buy point between two abilities, or give one of the nine ability raises to another ability."""
    b = cand.build
    base = {a: int((b.base_stats or {}).get(a, 8)) for a in ABILITIES}
    ups = {int(k): v for k, v in (b.ability_level_ups or {}).items()}
    pool = int(b.point_buy or ctx.access.point_buy)
    cost = lambda d: sum(legal.POINT_COST[v] for v in d.values())
    for _try in range(8):
        if rng.random() < 0.6 and base:
            donors = [a for a in ABILITIES if base[a] > 8]
            recv = [a for a in ABILITIES if base[a] < 18]
            if not donors or not recv:
                continue
            a = donors[int(rng.random() * len(donors)) % len(donors)]
            r = [x for x in recv if x != a]
            if not r:
                continue
            c = r[int(rng.random() * len(r)) % len(r)]
            nb = dict(base)
            nb[a] -= 1
            nb[c] += 1
            if cost(nb) > pool:
                continue
            nb = _spend_pool(nb, pool, c, b)                       # B6: a move that frees points spends them (receiver first)
            new_stats, new_ups, what = nb, ups, {"point": [a, c], "from": dict(base), "to": dict(nb)}
        else:
            if not ups:
                continue
            lv = sorted(ups)[int(rng.random() * len(ups)) % len(ups)]
            others = [a for a in ABILITIES if a != ups[lv]]
            c = others[int(rng.random() * len(others)) % len(others)]
            new_stats, new_ups, what = base, {**ups, lv: c}, {"raise": [lv, ups[lv], c]}
        nb_ = dataclasses.replace(b, base_stats=new_stats, ability_level_ups=dict(sorted(new_ups.items())))
        nb_, _moved = legal.fit_skills(nb_, ctx.access, ctx.data)       # less Intelligence means fewer skill points per level (F5)
        if not ctx.check(nb_)["ok"]:
            continue
        rec = _rec("stats", "stats", "improvised:stat_shift", "mutate:stat_shift", _parent_ids(cand), **what)
        return _commit(cand, nb_, cand.gear, [rec], ctx, "stat_shift", repair_ok=False)
    return None
