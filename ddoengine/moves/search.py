"""The operator registry (``OPERATORS``, ``DISABLED``), crossover, mutation (``mutate``, ``mutate_ex``), the feasibility climb
(``feasible_start``), ``random_legal`` / ``random_legal_ex`` and ``update_weights``. Depends on every operator module and ``commit``."""
from __future__ import annotations

import collections
import dataclasses
import hashlib
import random
import time

from .. import catalog, legal

from .constants import (
    FROZEN_FEAT_SLOTS, OP_PROB_GEOMETRIC, MAX_OPS, WEIGHT_FLOOR, TRANSPLANT_MAX_SHARE, CLASS_SHIFT_MAX_SHARE,
    RANDOM_CHUNK, RANDOM_RETRIES, FEAS_ROUNDS, FEAS_TRIES, CROSSOVER_KINDS, MoveError, DISABLED,
)
from .core import Candidate, _rehome, _pick, _feat_entry, _sorted_feats, _tree_ap, _trees_of, _wishes, _rec, _parent_ids
from .gate import _tier1_feasibility, _tier1_climb_check, _null_score
from .repair_feats import blocked_feats, _sched_feats
from .commit import _apply_fill, repair, _commit, _finalize, _origin_of
from .ops_basic import op_feat_swap, op_feat_fill, op_feat_chain, op_feat_reorder, op_stat_shift
from .ops_tree import (
    _rebuild_with_feats, op_tree_swap, op_destiny_swap, op_ap_shift, op_destiny_shift, op_item_swap, op_selection_swap,
)
from .ops_gear import (
    op_class_shift, op_race_swap, op_gear_swap, op_weapon_retarget, op_augment_swap, op_filigree_swap, op_stance_toggle,
    _graft, _graft_gear, op_transplant,
)

OPERATORS = {
    "feat_swap": op_feat_swap, "feat_fill": op_feat_fill, "feat_chain": op_feat_chain, "feat_reorder": op_feat_reorder, "ap_shift": op_ap_shift,
    "item_swap": op_item_swap, "selection_swap": op_selection_swap, "tree_swap": op_tree_swap, "destiny_swap": op_destiny_swap,
    "destiny_shift": op_destiny_shift, "class_shift": op_class_shift, "race_swap": op_race_swap, "stat_shift": op_stat_shift,
    "gear_swap": op_gear_swap, "weapon_retarget": op_weapon_retarget, "augment_swap": op_augment_swap,
    "filigree_swap": op_filigree_swap, "transplant": op_transplant, "stance_toggle": op_stance_toggle,
}


def _same_access(a: Candidate, b: Candidate) -> bool:
    """Same declarations (tomes, past lives, point buy): the two parents were normalised to one Access."""
    ta = {k: v for k, v in (a.build.tomes or {}).items() if k != "racial_ap_total"}
    tb = {k: v for k, v in (b.build.tomes or {}).items() if k != "racial_ap_total"}
    return ta == tb and a.build.past_lives == b.build.past_lives and a.build.point_buy == b.build.point_buy


def _x_feats(a, b, rng, ctx):
    ba = a.build
    sa, sb = _sched_feats(a, ctx), _sched_feats(b, ctx)
    theirs = collections.defaultdict(list)
    for f in sb:
        theirs[(f["level"], f["slot"])].append(f["name"])
    mine = {f["name"] for f in sa}
    held = collections.Counter(f["name"] for f in sa)          # live count of the feats the child holds, updated after each swap
    dependents = ctx.legal_index.feat_dependents
    removed: set = set()
    entries, recs = [], []
    swaps = 0
    for f in sa:
        name = f["name"]
        if f["slot"] not in FROZEN_FEAT_SLOTS and swaps < 6 and theirs.get((f["level"], f["slot"])) and rng.random() < 0.5:
            cand_name = theirs[(f["level"], f["slot"])].pop(0)
            if cand_name != name and cand_name not in mine and cand_name not in blocked_feats(ba, ctx) \
                    and not any(held.get(d, 0) for d in dependents.get(name, ())) \
                    and not any(cand_name in dependents.get(r, ()) for r in removed):      # keep a prerequisite a kept feat needs
                owned_before = [x["name"] for x in sa if x["level"] < f["level"]]
                if cand_name in legal.feat_options(ba, {"level": f["level"], "type": f["slot"]}, owned=owned_before,
                                                   access=ctx.access, data=ctx.data):
                    mine.discard(name)
                    mine.add(cand_name)
                    held[name] -= 1
                    held[cand_name] += 1
                    removed.add(name)
                    name = cand_name
                    swaps += 1
                    recs.append(_rec("feat", f"{name}@{f['level']}", _origin_of(b, "feat", f"{name}@{f['level']}") or "improvised:x_feats",
                                     "crossover:x_feats", _parent_ids(a) + _parent_ids(b), replaced=f["name"], slot=f["slot"]))
        entries.append(_feat_entry(ba, f["level"], name, f["slot"]))
    if not swaps:
        return None
    return dataclasses.replace(ba, feats=_sorted_feats(entries)), a.gear, recs


def _x_tree(a, b, rng, ctx, group: str):
    comp = "destiny" if group == "destinies" else "tree"
    got = _graft(a, rng, ctx, "crossover:" + ("x_destiny" if group == "destinies" else "x_tree"), b.build,
                 lambda T: _origin_of(b, comp, T) or "improvised:x_tree", group, shared=True)
    if got is None:
        return None
    nb, recs = got
    return nb, a.gear, recs


def _x_gear(a, b, rng, ctx):
    mine = {e.slot: e.item for e in a.gear.slots}
    theirs = [e.slot for e in b.gear.slots if mine.get(e.slot) != e.item]       # round 4: only the slots where the parents differ (30% of x_gear attempts found nothing to copy)
    chosen = [s for s in sorted(theirs) if rng.random() < 0.5]
    if not chosen and theirs:
        chosen = [sorted(theirs)[int(rng.random() * len(theirs)) % len(theirs)]]
    if not chosen:
        return None
    got = _graft_gear(a, rng, ctx, "crossover:x_gear", b.gear, lambda s: _origin_of(b, "gear", s) or "improvised:x_gear", slots=set(chosen))
    if got is None:
        return None
    new, recs = got
    if b.gear.filigrees and rng.random() < 0.3:
        new = dataclasses.replace(new, filigrees=b.gear.filigrees, artifact_filigrees=b.gear.artifact_filigrees)
        recs.append(_rec("filigrees", "filigrees", _origin_of(b, "filigrees", "filigrees") or "improvised:x_gear", "crossover:x_gear",
                         _parent_ids(a) + _parent_ids(b)))
    return a.build, new, recs


def _x_split(a, b, rng, ctx):
    bb = b.build
    nb = dataclasses.replace(a.build, classes_by_level=list(bb.classes_by_level), class_levels=dict(bb.class_levels),
                             alignment=bb.alignment)
    racial = [e for e in nb.enhancements if ctx.kind(e.get("tree")) == "racial"]
    nb = dataclasses.replace(nb, enhancements=racial)
    theirs = _trees_of(bb, "enhancements", ctx)
    recs = [_rec("class_split", "split", _origin_of(b, "class_split", "split") or "improvised:x_split", "crossover:x_split",
                 _parent_ids(a) + _parent_ids(b))]
    for T in sorted((t for t in theirs if ctx.kind(t) in ("class", "universal")), key=lambda t: (-_tree_ap(theirs[t]), t)):
        wishes = _wishes([e for e in theirs[T] if catalog.buyable(T, e.get("internal"), ctx.data)], T, ctx)
        nb2, res, _added = _rebuild_with_feats(nb, T, wishes, ctx, _tree_ap(theirs[T]))
        if res["spent"] > 0:
            nb = nb2
            recs.append(_rec("tree", T, _origin_of(b, "tree", T) or "improvised:x_split", "crossover:x_split", _parent_ids(a) + _parent_ids(b),
                             ap=res["spent"]))
    return nb, a.gear, recs


def crossover(a: Candidate, b: Candidate, rng, ctx, kind: str | None = None) -> Candidate | None:
    """Child of two candidates of the same engine and Access (design 7.2). Kinds: ``x_feats`` (slot-wise), ``x_tree``,
    ``x_destiny``, ``x_gear``, ``x_split`` (B's classes and class trees with A's feats and gear). Always ends in repair;
    ``None`` when the parents do not match or the child cannot be made legal."""
    if a.fp == b.fp or not _same_access(a, b):
        return None
    kinds = [kind] if kind else list(CROSSOVER_KINDS)
    order = []
    pool = list(kinds)
    while pool:
        k = _pick(rng, pool, [1.0] * len(pool))
        pool.remove(k)
        order.append(k)
    for k in order[:3]:
        t0 = time.perf_counter()
        ctx.stats["try:" + k] += 1
        try:
            if k == "x_feats":
                got = _x_feats(a, b, rng, ctx)
            elif k == "x_tree":
                got = _x_tree(a, b, rng, ctx, "enhancements")
            elif k == "x_destiny":
                got = _x_tree(a, b, rng, ctx, "destinies")
            elif k == "x_gear":
                got = _x_gear(a, b, rng, ctx)
            elif k == "x_split":
                got = _x_split(a, b, rng, ctx)
            else:
                raise MoveError(f"unknown crossover kind {k!r}. Fix: use one of {CROSSOVER_KINDS}.")
            if got is None:
                continue
            build, plan, recs = got
            child = _commit(a, build, plan, recs, ctx, k)
        finally:
            ctx.timing[k] += time.perf_counter() - t0
        if child is not None:
            ctx.last_ops = [k]
            return _finalize(child)
    return None


def _enabled(ctx, exclude=()) -> list:
    return sorted(n for n, w in ctx.weights.items() if w > 0 and n in OPERATORS and n not in DISABLED and n not in exclude)


def _choose_op(rng, ctx, exclude=()) -> str:
    """Operator by adaptive weight, with the caps of design 7.2 (class_shift 15%, transplant 10% of draws)."""
    total = sum(ctx.draws.values())
    skip = set(exclude)
    if total >= 20:
        for n, cap in (("class_shift", CLASS_SHIFT_MAX_SHARE), ("transplant", TRANSPLANT_MAX_SHARE)):
            if ctx.draws.get(n, 0) / total >= cap:
                skip.add(n)
    names = _enabled(ctx, skip) or _enabled(ctx)
    return _pick(rng, names, [ctx.weights[n] for n in names])


def mutate_ex(cand: Candidate, rng, ctx, n_ops: int | None = None) -> tuple[Candidate | None, list]:
    """:func:`mutate` that also returns the operator names applied (for adaptive weights)."""
    if n_ops is None:
        n_ops = 1
        while n_ops < MAX_OPS and rng.random() < OP_PROB_GEOMETRIC:
            n_ops += 1
    cur, applied = cand, []
    ctx.defer_fill = True                              # B6: the points are spent once, by the final repair, not after every operator
    try:
        for _step in range(n_ops):
            tried = []
            for _attempt in range(4):
                name = _choose_op(rng, ctx, exclude=tried)
                tried.append(name)
                ctx.draws[name] += 1
                ctx.stats["try:" + name] += 1
                t0 = time.perf_counter()
                try:
                    out = OPERATORS[name](cur, rng, ctx)
                finally:
                    ctx.timing[name] += time.perf_counter() - t0
                if out is not None:
                    cur = out
                    applied.append(name)
                    break
    finally:
        ctx.defer_fill = False
    if cur is cand:
        return None, []
    out, _log_ = repair(cur, ctx)                      # identity for a legal candidate; the last line of defence otherwise
    if out is None or out.fp == cand.fp:
        return None, []
    ctx.last_ops = applied
    return _finalize(out), applied


def mutate(cand: Candidate, rng, ctx, n_ops: int | None = None) -> Candidate | None:
    """1..3 operators (geometric p = 0.5), each followed by its own repair, then a final identity repair (design 7.2).
    Returns a legal Candidate whose fingerprint differs from the parent, or ``None``."""
    return mutate_ex(cand, rng, ctx, n_ops)[0]


def feasible_start(seed_cand: Candidate, ctx, check=None, *, rounds: int = FEAS_ROUNDS, tries: int = FEAS_TRIES) -> tuple[Candidate, bool, float, int]:
    """``(candidate, feasible, violation, checks)``: the seed itself when it is feasible, else the seed repaired toward the engine lock and
    the hard floors by a randomised greedy climb on the violation (round 4, M4-9: 200 of 200 random builds of an Eldritch Blast warlock and
    197 of 200 of a handwraps monk were infeasible because the walk started on an infeasible seed and a chunk had to *strictly* lower the
    violation). Each round tries ``tries`` random legal moves (1..2 operators, uniform, the points spent by KB weight only: no objective
    in the moves) from the best candidate so far, keeps the one with the lowest key (violation less the optional third element of ``check``'s answer, by default a small bonus for the robust
    EHP ratio: the verdict floor is a step function of the held skull, see :func:`_tier1_climb_check`) when it improves, and stops at the first feasible build.
    The climb has its own generator, seeded by the seed's fingerprint, so it does not depend on the caller's rng, and the result is
    memoised per fingerprint when ``check`` is the default (the 200 samples of a negative control share one climb). ``checks`` is the number
    of feasibility checks this call spent (0 on a memo hit)."""
    default = check is None
    check = check or (lambda c: _tier1_climb_check(c, ctx))
    memo = ctx.__dict__.setdefault("_feas_start", {})
    if default and (seed_cand.fp, rounds, tries) in memo:
        src_prov, out, ok, viol = memo[(seed_cand.fp, rounds, tries)]
        return _rehome(src_prov, out, seed_cand, ctx, "feasible_start"), ok, viol, 0

    def judge(c):             # (feasible, violation, climb key): the key is the violation less the optional bonus of a 3-tuple check
        r = check(c)
        return bool(r[0]), float(r[1]), float(r[1]) - (float(r[2]) if len(r) > 2 else 0.0)

    ok, viol, key = judge(seed_cand)
    spent, cur = 1, seed_cand
    if not ok and rounds > 0:
        names = _enabled(ctx)
        g = random.Random(int(hashlib.sha1(str(seed_cand.fp).encode("utf-8")).hexdigest()[:12], 16))
        for _round in range(rounds):
            best = None
            for _try in range(tries):
                trial = cur
                for _k in range(1 + int(g.random() * 2)):
                    name = names[int(g.random() * len(names)) % len(names)]
                    ctx.defer_fill = True
                    try:
                        out = OPERATORS[name](trial, g, ctx)
                    finally:
                        ctx.defer_fill = False
                    if out is not None:
                        trial = out
                if trial is cur:
                    continue
                trial, _flog, _rows = _apply_fill(trial, ctx, score=_null_score)
                ok2, viol2, key2 = judge(trial)
                spent += 1
                if best is None or (ok2, -key2) > (best[1], -best[3]):
                    best = (trial, ok2, viol2, key2)
                if ok2:
                    break
            if best is not None and (best[1] or best[3] < key):
                cur, ok, viol, key = best
                ctx.stats["feasible_climb:accepted"] += 1
            if ok:
                break
        cur = _finalize(cur)
    if default:
        if len(memo) > 256:
            memo.clear()
        memo[(seed_cand.fp, rounds, tries)] = (tuple(seed_cand.prov), cur, ok, viol)
    return cur, ok, viol, spent


def random_legal_ex(seed_cand: Candidate, rng, ctx, steps: int = 50, *, feasible: bool = True, chunk: int = RANDOM_CHUNK,
                    check=None, climb: int | None = None) -> tuple[Candidate, dict]:
    """:func:`random_legal` that also returns what the sampler did: ``{"steps", "chunks", "rejected_chunks", "seed_feasible",
    "feasible", "start_feasible", "climb_checks"}``. ``check(cand) -> (feasible, violation)`` defaults to the tier-1 objective
    (:func:`_tier1_feasibility`). ``climb`` is the number of rounds of :func:`feasible_start` for an infeasible seed (default
    ``FEAS_ROUNDS``, 0 = none: the round-3 behaviour); ``seed_feasible`` always describes the seed as given, ``start_feasible`` the
    candidate the walk started from."""
    names = _enabled(ctx)
    default_check = check is None
    check = check or (lambda c: _tier1_feasibility(c, ctx))
    info = {"steps": 0, "chunks": 0, "rejected_chunks": 0, "seed_feasible": None, "feasible": None, "start_feasible": None, "climb_checks": 0}

    def walk(cur, n):
        applied = 0
        for _ in range(n):
            name = names[int(rng.random() * len(names)) % len(names)]
            out = OPERATORS[name](cur, rng, ctx)
            ctx.stats["try:" + name] += 1
            if out is not None:
                cur = out
                applied += 1
        return cur, applied

    cur = seed_cand
    if steps <= 0:
        return _finalize(cur), info
    if not feasible:                                             # the round-2 sampler: uniform draws, nothing checked
        cur, _n = walk(cur, steps)
        info["steps"] = steps
        return _finalize(cur), info
    ok, viol = check(cur)
    info["seed_feasible"] = ok
    if not ok and (FEAS_ROUNDS if climb is None else climb) > 0:
        cur, ok, viol, info["climb_checks"] = feasible_start(cur, ctx, None if default_check else check,
                                                             rounds=FEAS_ROUNDS if climb is None else climb)
    info["start_feasible"] = ok
    done = 0
    while done < steps:
        n = min(chunk, steps - done)
        done += n
        info["chunks"] += 1
        for attempt in range(RANDOM_RETRIES):                     # a chunk that breaks the engine lock or a floor is drawn again, shorter
            size = max(1, n >> attempt)
            ctx.defer_fill = True                                # the points are spent once per chunk, below, without the objective
            try:
                trial, applied = walk(cur, size)
            finally:
                ctx.defer_fill = False
            if not applied:
                break
            trial, _flog, _rows = _apply_fill(trial, ctx, score=_null_score)    # spend the leftovers by KB weight only (no objective in a negative control)
            ok2, viol2 = check(trial)
            if ok2 or (not ok and viol2 < viol):                  # feasible, or closer to feasible when the seed was not
                cur, ok, viol = trial, ok2, viol2
                info["steps"] += applied
                break
            info["rejected_chunks"] += 1
            ctx.stats["random_chunk_rejected"] += 1
    info["feasible"] = ok
    return _finalize(cur), info


def random_legal(seed_cand: Candidate, rng, ctx, steps: int = 50, *, feasible: bool = True) -> Candidate:
    """Negative-control sampler (M4-A3, B8): about ``steps`` operator draws with uniform probabilities and no objective in the
    moves. Every accepted step is legal; with ``feasible=True`` (default) the walk advances in chunks of ``RANDOM_CHUNK`` draws and a
    chunk that leaves the engine, the engine lock or a hard floor (``objectives.evaluate(...)["feasible"]``) is thrown away and drawn
    again with fewer steps, so the returned build is feasible whenever the seed is (and moves toward feasibility when it is not).
    ``feasible=False`` is the round-2 sampler (about half of its builds were infeasible). Returns the last accepted candidate (the
    seed itself when nothing applied); :func:`random_legal_ex` also returns the statistics."""
    return random_legal_ex(seed_cand, rng, ctx, steps, feasible=feasible)[0]


def update_weights(ctx, credits: dict) -> dict:
    """Probability matching (design 7.2): ``credits = {operator: (children, improved)}``. New weight = floor + share of the
    remaining mass proportional to the success rate (+ a small prior); the total weight of the enabled operators is kept."""
    names = _enabled(ctx)
    total = sum(ctx.weights[n] for n in names)
    rate = {}
    for n in names:
        ch, imp = credits.get(n, (0, 0))
        rate[n] = (imp + 1.0) / (ch + 4.0)                       # [D] Laplace-like prior of 1 success in 4 children, 2026-11-06
    s = sum(rate.values())
    floor = WEIGHT_FLOOR
    for n in names:
        p = floor + (1.0 - floor * len(names)) * rate[n] / s
        ctx.weights[n] = p * total
    return dict(ctx.weights)
