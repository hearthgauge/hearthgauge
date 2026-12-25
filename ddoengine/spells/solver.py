"""The rotation solvers over priced options: greedy simulation (_simulate, _simulate_scan), solve_rotation (LP seeds, _drop_search, _polish) and the fluid LP solve_fluid.
Pure functions of their arguments; depends on nothing else in the package.
"""
from __future__ import annotations

import hashlib
import io
import pickle
from collections import Counter, deque
from itertools import accumulate
from operator import itemgetter
from bisect import bisect_left, bisect_right
from math import inf as INF, isfinite



class _Casts(dict):
    """Casts by option index of a simulation that cast a persistent aura (engine loop 20): a dict (equal to a plain one) that also holds ``aura``, the damage credited to
    each aura option (its casts, each credited the ticks of the window it covers). A simulation without an aura option returns a plain dict."""
    __slots__ = ("aura",)

    def __init__(self, casts: dict, aura: dict):
        dict.__init__(self, casts)
        self.aura = aura

    def copy(self) -> "_Casts":
        return _Casts(self, dict(self.aura))


def _aura_of(opts: list) -> dict | None:
    """The persistent-aura options of ``opts`` (engine loop 20): {index: (damage per aura second, duration)} from the option's ``aura`` marker, or None."""
    a = {i: tuple(o["aura"]) for i, o in enumerate(opts) if o.get("aura")}
    return a or None


def _context(opts: list) -> dict:
    """The per-solve state shared by every simulation of one option list: ``rank`` (a canonical rank of each option, from its spell, route, metamagics and cast
    group, so that exact ties of the priority key break the same way whatever the order of the options), ``memo`` (simulation results by candidate order) and
    ``stat`` (the price-independent fields of each option, filled by :func:`_simulate` the first time it meets the option; engine loop 14)."""
    tb = [(str(o.get("spell")), str(o.get("via")), repr(o.get("metas")), repr(o.get("group"))) for o in opts]
    order = sorted(range(len(opts)), key=lambda i: (tb[i], i))
    rank = [0] * len(opts)
    for r, i in enumerate(order):
        rank[i] = r
    return {"rank": rank, "memo": {}, "stat": [None] * len(opts), "aura": _aura_of(opts)}


def _static(o: dict, rank_i: int) -> tuple:
    """The fields of an option that a simulation reads and that do not depend on the SP price: (maintenance flag, rotation rank, tie rank, group, SP, cast time,
    group cap, cooldown wait, damage). Taken once per option and solve instead of once per simulation (engine loop 14, no output change)."""
    cs = o["cast_s"]
    wait = max(o["cooldown"], cs) if cs else 0.0
    if o.get("aura"):
        wait = max(wait, o["aura"][1])                  # a persistent aura is never recast while it runs (engine loop 20)
    return (0 if o.get("must") else 1, o["rank"] if o.get("rank") is not None else 0, rank_i, o["group"], o["sp"], cs, o.get("max_casts"), wait, o["damage"])


#: [D] engine loop 29, 2026-12-13: runs of the cast loop kept across solves (two generations of this many entries at most, about 500 bytes each). A run is a pure function of the SP, cast time,
#: cooldown, cap and group of each option, the candidate order, the window, the pool and the regeneration; the damage of an option only enters the sums, so the stored run is its cast sequence
_GCACHE_MAX = 30000
_GCACHE: dict = {}
_GOLD: dict = {}
_GSIG: dict = {}                                       # static signature of an option list (without the damage) -> small id
_GSIG_MAX = 4096
_GNEXT = [0]
_GSTATS = {"hit": 0, "miss": 0}


def _sig_id(E: list, aura: dict | None) -> int:
    """The id of the price-independent signature of a context (SP, cast time, cap, cooldown wait and group index of every option, by index, and the index and duration of the aura options; not the damage): two solves with the same
    signature, window, pool, regeneration and candidate order cast the same sequence (engine loop 29)."""
    sig = (None if aura is None else tuple(sorted([(i, a[1]) for i, a in aura.items()])), tuple([(e[0], e[1], e[2], e[4], e[6]) for e in E]))
    k = _GSIG.get(sig)
    if k is None:
        if len(_GSIG) >= _GSIG_MAX:
            _GSIG.clear()
            _GCACHE.clear()
            _GOLD.clear()
        _GNEXT[0] += 1
        k = _GSIG[sig] = _GNEXT[0]                      # never reused: a context that outlives a clear holds an id no signature has
    return k


def _simulate(opts: list, T: float, lam: float, pool: float, regen: float, idx: list | None = None, ctx: dict | None = None, rec: list | None = None) -> tuple:
    """Greedy cooldown simulation with an SP price `lam` (damage per SP): at each step cast the ready option with the best
    (damage - lam x SP) / cast time that the SP available at that moment (pool + regen x t) still pays for; cooldowns start at the
    beginning of the cast (timing.ts); epic strikes share one group.

    The value and the priority key of an option do not depend on t: they are computed once and the options sorted by
    (key, tie rank, index), so each step takes the FIRST ready and affordable option of that order. Inputs where that order is not total or a
    value cannot be computed up front (a zero cast time, a NaN value) go through the original scan, :func:`_simulate_scan`.

    Engine loop 7 (no output change, bit for bit): the scan runs on integer group ids and lists, with the per-option constants (cooldown wait, damage) taken out of the
    loop, and drops for good an option whose group cap is spent or that the SP can no longer pay for (SP used only grows; with a regeneration it is tested against the
    SP of the end of the window, ``t < T``; both prunings apply only when every option has sp >= 0 and regen >= 0, otherwise nothing is dropped for SP): 1.4x faster on the 688 captured solver inputs.

    Engine loop 14 (no output change, bit for bit): the fields of an option that do not depend on the price come from ``ctx["stat"]`` (taken once per solve), and a
    step looks at the cast GROUPS in the order of their best option: a group on cooldown is skipped whole, so only the options of a ready group are tested
    (the first ready and affordable option of the order is the one of the ready group that comes first, the same option as before). With a regeneration, a group
    whose cheapest option, taken at its slowest cast time, still fails the SP test by more than a rounding margin is skipped whole as well (every option of it
    fails the exact test: ``sp >= min sp`` and ``cast time <= max cast time``, the limit grows with the cast time). Measured 0.78x of the loop 12 simulation on 400 captured
    solver inputs of ``leveling_caster`` (exclusive CPU, regeneration 1.6 SP/s) and 0.84x on 52 of ``spell_rotation`` (no regeneration).

    ``idx``: the indexes of the options in play (default all); the casts are keyed by index in ``opts``. ``ctx`` (:func:`_context`): the canonical
    tie rank, and a memo: the run depends only on the candidate order, so two prices that sort the options alike share one run.

    Engine loop 19 (no output change, bit for bit): with a context whose options are all plain (a non-zero cast time and finite damage, SP and cast time, see
    :func:`_prepare`) the run goes through flat per-option lists of the context (value, canonical key, entry tuple) instead of the stat tuples: the candidates are one
    comprehension, sorted as 4-tuples (rank class, -value, tie rank, index; the tie rank is unique, the index is never reached), the cast groups come from a
    list per group index, a position table replaces the position held in each entry, and the SP gate is one subtraction per step plus a threshold per group. Other inputs
    take :func:`_simulate_legacy` (the loop 18 body). ``idx`` holds non-negative indexes (a negative one is read as a position by the fast path, as an
    option index by nothing else; every caller passes ``range`` indexes).

    Engine loop 22 (no output change, bit for bit): ``rec`` is the scan record of one :func:`_solve_greedy` call, ``[prices, candidate lists, length of its sequence]``, both lists
    sorted by price. With a context whose options all have SP >= 0 and a cast time > 0 (``ctx["mono"]``) the float value ``(damage - lam x SP) / cast time`` never rises with
    the price (rounding is monotone), so the candidates of a price are among those of the closest recorded price at or below it: the candidates are taken from that list (filtered
    to ``idx`` when ``idx`` is a subset of the recorded sequence) instead of from every option, and then sorted by the same keys as before. A call over the whole recorded
    sequence adds its own list to the record. ``rec`` is only valid for subsets of the sequence it was recorded from (the callers are the scan and the searches of one greedy)."""
    if ctx is not None:
        fast = ctx.get("fast")
        if fast is None:
            fast = _prepare(opts, ctx)
        if fast and lam - lam == 0.0:
            E, rows, ngrp, allnn, GSP, GCS = ctx["arr"]
            seq = range(len(opts)) if idx is None else idx
            src = seq
            ids = None
            if rec is not None and rec[0] and ctx.get("mono"):
                k = bisect_right(rec[0], lam) - 1
                if k >= 0:
                    src = rec[1][k]                          # the candidates of the closest recorded price at or below lam: a superset of the candidates of lam
                    if len(seq) != rec[2]:                   # a subset of the recorded sequence (groups left out)
                        ks = set(seq)
                        src = [i for i in src if i in ks]
                    if rec[0][k] == lam:
                        ids = src                            # the recorded price itself: its list is already the sorted candidates (a subset of a sorted list is sorted by the same keys), engine loop 54
            if ids is None:
                cand = [(mr, -v, tie, i) for i, dm, sp, cs, mr, tie in map(rows.__getitem__, src) if (v := (dm - lam * sp) / cs) > 0]
                cand.sort()
                ids = [c[3] for c in cand]
                if rec is not None and len(seq) == rec[2] and ctx.get("mono"):
                    k = bisect_left(rec[0], lam)
                    if k == len(rec[0]) or rec[0][k] != lam:
                        rec[0].insert(k, lam)
                        rec[1].insert(k, ids)
            memo = ctx["memo"]
            mk = tuple(ids)
            hit = memo.get(mk)
            if hit is not None:
                return hit[0], hit[1], hit[2].copy()
            nc = len(ids)
            pos = dict(zip(ids, range(nc)))
            if len(pos) == nc:
                aura = ctx.get("aura")
                gkey = None
                if ctx["gsid"] is not None and T - T == 0.0 and pool - pool == 0.0 and regen - regen == 0.0:
                    # a run stored by an earlier solve with the same signature, window, pool, regeneration and candidate order (engine loop 29)
                    try:
                        gkey = (ctx["gsid"], T, pool, regen, bytes(ids))
                    except ValueError:                       # an index above 255: the key holds the tuple (never equal to a bytes key)
                        gkey = (ctx["gsid"], T, pool, regen, mk)
                    hit = _GCACHE.get(gkey)
                    if hit is None:
                        hit = _GOLD.get(gkey)
                    if hit is not None:
                        _GSTATS["hit"] += 1
                        res = _replay(hit, ctx["dmv"], aura, T)
                        memo[mk] = (res[0], res[1], res[2].copy())
                        ctx["last"] = ((T, pool, regen), pos, tuple(res[2]), mk, gkey, None, None)
                        return res
                    _GSTATS["miss"] += 1
                last = ctx.get("last")
                if last is not None and last[0] == (T, pool, regen) and len(pos) <= len(last[1]) and last[1].keys() >= pos.keys():
                    # the candidates are a subset of the last run's: if every option before a cast option here is also before it there (the options of that run
                    # that were not cast, and every cast, are then tested the same way at every step), the run is the same run (engine loop 50)
                    posa = last[1]
                    pm = list(accumulate(map(posa.__getitem__, ids), max))     # the largest place in the last order among the first k options of this one
                    pg = pos.get
                    same = True
                    bad = None                                                 # the cast options that have an option before them here that is after them there: (place here) by option
                    for c in last[2]:
                        pb = pg(c)
                        if pb is None:
                            same = False
                            break
                        if pb and pm[pb - 1] > posa[c]:
                            same = False
                            if last[5] is None:
                                break
                            if bad is None:
                                bad = {c: pb}
                            else:
                                bad[c] = pb
                    if bad is not None and pb is not None and _same_run(last[5], last[6], bad, ids, posa, E, ngrp, pool, regen):
                        same = True                                            # tested step by step against the state of the last run (engine loop 54)
                    if same:
                        hit = memo.get(last[3])
                        if hit is not None:
                            res = (hit[0], hit[1], hit[2].copy())
                            memo[mk] = (res[0], res[1], hit[2].copy())
                            if gkey is not None and last[4] is not None:
                                ent = _GCACHE.get(last[4])
                                if ent is None:
                                    ent = _GOLD.get(last[4])
                                if ent is not None:
                                    if len(_GCACHE) >= _GCACHE_MAX:
                                        _GOLD.clear()
                                        _GOLD.update(_GCACHE)
                                        _GCACHE.clear()
                                    _GCACHE[gkey] = ent
                            ctx["last"] = (last[0], pos, last[2], mk, gkey, last[5], last[6])
                            return res
                glists: list = [[] for _ in range(ngrp)]
                for i in ids:
                    e = E[i]
                    glists[e[6]].append(e)
                act = [(pos[gl[0][3]], k) for k, gl in enumerate(glists) if gl]
                act.sort()
                tr: list = []
                res = _run(glists, act, pos, nc, T, pool, regen, allnn or all([E[i][0] >= 0 for i in ids]), mk, memo, GSP, GCS, aura, gkey, tr)
                ctx["last"] = ((T, pool, regen), pos, tuple(res[2]), mk, gkey, tr[0], tr[1])
                return res
    return _simulate_legacy(opts, T, lam, pool, regen, idx, ctx)


def _prepare(opts: list, ctx: dict) -> bool:
    """Fill ``ctx["stat"]`` for every option and, when every option is plain, the flat lists :func:`_simulate` reads (``ctx["arr"]``): damage, SP, cast time, canonical
    rank class (the dense index of (maintenance flag, rotation rank)), tie rank, and per option an entry (SP, cast time, group cap, index, cooldown wait, damage, group index).
    Sets ``ctx["fast"]`` to whether the fast path may be used. An option the legacy path would only reach by its own index (a missing field) leaves its stat unset."""
    stat, rk = ctx["stat"], ctx["rank"]
    ctx["fast"] = False
    ctx["gsid"] = None
    if "aura" not in ctx:
        ctx["aura"] = _aura_of(opts)
    try:
        n = len(opts)
        if len(stat) != n or rk is None or len(rk) != n:
            return False
        for i in range(n):
            if stat[i] is None:
                stat[i] = _static(opts[i], rk[i])
        for s in stat:
            if not s[5] or not (isfinite(s[5]) and isfinite(s[8]) and isfinite(s[4])) or s[1] != s[1]:
                return False
        dense = {k: j for j, k in enumerate(sorted({(s[0], s[1]) for s in stat}))}
        gk: dict = {}
        E = []
        for i, s in enumerate(stat):
            k = gk.get(s[3])
            if k is None:
                k = gk[s[3]] = len(gk)
            E.append((s[4], s[5], s[6], i, s[7], s[8], k))
        gsp = [None] * len(gk)
        gcs = [None] * len(gk)
        for e in E:
            k = e[6]
            if gsp[k] is None or e[0] < gsp[k]:
                gsp[k] = e[0]
            if gcs[k] is None or e[1] > gcs[k]:
                gcs[k] = e[1]
        rows = [(i, s[8], s[4], s[5], dense[(s[0], s[1])], s[2]) for i, s in enumerate(stat)]
        ctx["arr"] = (E, rows, len(gk), all(s[4] >= 0 for s in stat), gsp, gcs)
        ctx["gsid"] = _sig_id(E, ctx.get("aura"))
        ctx["dmv"] = [e[5] for e in E]                  # the damage of each option, for the replay of a stored run (engine loop 29)
        ctx["mono"] = all(s[4] >= 0 and s[5] > 0 for s in stat)         # sp >= 0 and cast time > 0 everywhere: the value of an option never rises with the price (engine loop 22)
    except Exception:                                  # noqa: BLE001 - whatever the legacy path would meet, it meets as before
        return False
    ctx["fast"] = True
    return True


def _same_run(seq: list, jumps: list, bad: dict, ids: list, posa: dict, E: list, ngrp: int, pool: float, regen: float) -> bool:
    """Whether the candidate order ``ids`` (a subset of the order of an earlier run, whose places are ``posa``) makes the cast loop cast the same sequence ``seq`` as that run (engine loop 54, no output change).
    ``jumps``: its idle steps, ``bad``: the options it cast that have, before them in ``ids``, an option that is after them in its order (place in ``ids`` by option; every other cast option is already
    known to pass the order test of :func:`_simulate`). The loop casts the first option of the order that passes its tests (group ready, group cap, SP) at the current state, a test that does not depend
    on the order. At every cast of the earlier run the state is the same by induction; the same option is cast again if no option before it in ``ids`` passes the tests there. An option before it in the
    earlier order does not (that run skipped it); only an option in ``bad`` has others before it, so those are tested, in the state rebuilt from the sequence with the same float operations as the loop (the
    cast times from the idle steps recorded in ``jumps``). An idle step of the earlier run has no option passing among a superset of ``ids``: the same here."""
    inv: dict = {}
    ready = [0.0] * ngrp
    gcount = [0] * ngrp
    sp_used = 0.0
    t = 0.0
    jn = len(jumps)
    jp = 0
    for j, i in enumerate(seq):
        while jp < jn and jumps[jp][0] == j:
            t = jumps[jp][1]
            jp += 1
        sp, cs, mc, _i, cd, _dm, g = E[i]
        if i in bad:
            L = inv.get(i)
            if L is None:
                pi = posa[i]
                L = inv[i] = [E[x] for x in ids[:bad[i]] if posa[x] > pi]       # the options before it here and after it there
            t1 = t + 1e-9
            for sx, csx, mcx, _ix, _cdx, _dmx, gx in L:
                if ready[gx] > t1:
                    continue
                if mcx is not None and gcount[gx] >= mcx:
                    continue
                if sp_used + sx > pool + regen * (t + csx) + 1e-9:
                    continue
                return False                                                     # this option would be cast here
        sp_used += sp
        gcount[g] += 1
        ready[g] = t + cd
        t += cs
    return True


def _run(glists: list, act: list, pos: dict, nc: int, T: float, pool: float, regen: float, nonneg: bool, mk: tuple, memo: dict, GSP: list, GCS: list, aura: dict | None = None,
         gkey: tuple | None = None, tr: list | None = None) -> tuple:
    """The cast loop of :func:`_simulate`. ``glists``: the entries of each cast group (by group index, in candidate order, an empty list for a group with no candidate);
    ``act``: (position of the best option, group index) of the groups with candidates, in that order (the position is a lower bound once options are dropped);
    ``pos``: the candidate position of each option index, ``nc``: the number of candidates. Memoised under ``mk``. ``aura`` (engine loop 20): the persistent-aura options of the
    context; a cast of one is credited the ticks of the ``min(duration, T - t)`` seconds it covers instead of ``dm``.

    Engine loop 29 (no output change, bit for bit): the loop also records the options cast, in order (``seq``, and for the casts of aura options their place in it and their start time, ``ts``); with ``gkey`` the record is
    stored for the later solves, which rebuild the result from it with :func:`_replay`. ``gkey``: where to store the run (None: not stored)."""
    ng = len(glists)
    ready = [0.0] * ng
    gcount = [0] * ng
    live: list = []                                   # the groups cast so far (the only ones with a cooldown to wait for)
    t, dmg, sp_used = 0.0, 0.0, 0.0
    ac: dict = {}                                     # damage credited to the aura options (engine loop 20)
    seq: list = []                                    # the options cast, in order
    sapp = seq.append
    ts: list = []                                     # (place in ``seq``, start time) of the casts of the aura options (their credit reads them)
    tapp = ts.append
    jumps: list = []                                  # (place in ``seq``, new time) of the idle steps: with ``seq`` they give the time of every cast (:func:`_same_run`, engine loop 54)
    japp = jumps.append
    t_end = T - 1e-9
    zero = regen == 0.0 and nonneg                    # the SP-based dead-option pruning needs sp >= 0 (SP used must never go down)
    sp_cap = pool + regen * 0.0 + 1e-9                # regen == 0: the SP limit of every step, exactly (pool + 0.0 + 1e-9)
    prune = regen >= 0 and nonneg
    gate = regen > 0 and not zero                     # regeneration > 0 (the limit of an option rises with its cast time); the margin is far above the rounding of the exact test
    gmargin = 1e-5 + 1e-12 * (abs(pool) + regen * (T + 100.0))
    if gate:
        # a group is skipped whole when sp_used - (pool + regen t) exceeds its threshold: its cheapest option, at its slowest cast time, fails the exact SP test by more than gmargin
        thr = [gmargin - GSP[k] + regen * GCS[k] for k in range(ng)]
        d = 0.0
    else:
        thr = [INF] * ng
        d = -INF                                       # never above a threshold: the gate is off
    big = nc + 1
    for _ in range(20000):
        if t >= t_end:
            break
        t1 = t + 1e-9
        best = None
        bp = big
        dead = None
        if gate:
            d = sp_used - (pool + regen * t)
        for f, g in act:
            if f > bp:
                break
            if ready[g] > t1:
                continue
            if d > thr[g]:
                continue
            cnt = gcount[g]
            for e in glists[g]:
                sp, cs, mc, i, cd, dm, _k = e
                p = pos[i]
                if p > bp:
                    break
                if mc is not None and cnt >= mc:
                    if dead is None:
                        dead = {g: {i}}
                    else:
                        dead.setdefault(g, set()).add(i)    # the per-rest cap of its group is spent for good
                    continue
                if zero:
                    if sp_used + sp > sp_cap:
                        if dead is None:
                            dead = {g: {i}}
                        else:
                            dead.setdefault(g, set()).add(i)    # the SP only goes down: it will never pay for this option again (regen == 0)
                        continue
                elif sp_used + sp > pool + regen * (t + cs) + 1e-9:
                    if prune and sp_used + sp > pool + regen * (T + cs) + 1e-9:
                        if dead is None:
                            dead = {g: {i}}
                        else:
                            dead.setdefault(g, set()).add(i)    # not even the SP of the end of the window pays for it, and t < T
                    continue
                best = e
                bp = p
                break
        if dead:
            for g, ds in dead.items():
                glists[g] = [e for e in glists[g] if e[3] not in ds]
            act = [a for a in act if glists[a[1]]]
        if best is None:
            pend = [r for r in [ready[g] for g in live] if r > t1]
            if regen > 0:
                # [M] engine loop 113, 2026-12-16: a caster waits for SP; the earliest time a live option is paid for, (sp_used + sp - pool) / regen - cast time
                tsp = t_end
                for g, _gl in [(a[1], glists[a[1]]) for a in act]:
                    for e in _gl:
                        if e[2] is not None and gcount[g] >= e[2]:
                            continue
                        x = (sp_used + e[0] - pool) / regen - e[1]
                        if t1 < x < tsp:
                            tsp = x
                if tsp < t_end:
                    pend.append(tsp)
            if not pend:
                break
            t = min(pend)
            japp((len(seq), t))
            continue
        sp, cs, mc, i, cd, dm, g = best
        if aura is not None and i in aura:
            a = aura[i]
            dm = a[0] * min(a[1], T - t)                  # the aura seconds this cast covers: min(duration, window left), engine loop 20
            ac[i] = ac.get(i, 0.0) + dm
            tapp((len(seq), t))                           # its place in the sequence and its start time, for the replay of the run (engine loop 29)
        dmg += dm
        sp_used += sp
        sapp(i)
        if not gcount[g]:
            live.append(g)
        gcount[g] += 1
        ready[g] = t + cd
        t += cs
    casts = dict(Counter(seq))                        # by option, in order of first cast
    if ac:
        casts = _Casts(casts, ac)
    if tr is not None:
        tr.append(seq)
        tr.append(jumps)
    memo[mk] = (dmg, sp_used, casts.copy())
    if gkey is not None:
        try:
            sq = bytes(seq)
        except ValueError:                             # an option index above 255
            sq = tuple(seq)
        if len(_GCACHE) >= _GCACHE_MAX:
            _GOLD.clear()
            _GOLD.update(_GCACHE)
            _GCACHE.clear()
        _GCACHE[gkey] = (sq, tuple(ts) if aura is not None else None, sp_used, tuple([x for kv in casts.items() for x in kv]))
    return dmg, sp_used, casts


def _replay(hit: tuple, dmv: list, aura: dict | None, T: float) -> tuple:
    """The result (damage, SP used, casts) of a stored run ``hit`` = (options cast in order, for the casts of aura options (place in the sequence, start time) (None without an aura), SP used, the casts as a flat tuple option, count, option, count, ... in order of first cast). The SP used and the casts
    do not depend on the damage, so they are stored; the damage is summed in the order of the casts exactly as the cast loop added it (``dmg += dm``; ``accumulate`` adds left to right
    in C, from 0.0), from the damage list ``dmv`` of THIS solve (a stored run is reused by solves that differ in damage); with an aura the credit of ``min(duration, T - t)`` of each of its
    casts comes from its start time (engine loop 29)."""
    seq, ts, sp_used, items = hit
    casts = dict(zip(items[::2], items[1::2]))
    if aura is None:
        return deque(accumulate(map(dmv.__getitem__, seq), initial=0.0), 1)[0], sp_used, casts
    dms = list(map(dmv.__getitem__, seq))
    ac: dict = {}
    for n, t in ts:                                    # the casts of aura options: the ticks of the seconds the cast covers
        i = seq[n]
        a = aura[i]
        dm = dms[n] = a[0] * min(a[1], T - t)
        ac[i] = ac.get(i, 0.0) + dm
    dmg = deque(accumulate(dms, initial=0.0), 1)[0]
    if ac:
        casts = _Casts(casts, ac)
    return dmg, sp_used, casts


def _simulate_legacy(opts: list, T: float, lam: float, pool: float, regen: float, idx: list | None = None, ctx: dict | None = None) -> tuple:
    """The engine loop 18 :func:`_simulate`, kept for the inputs the fast path does not take (no context, an option with a zero cast time or a non-finite figure, a repeated index): the same results, option by option."""
    seq = range(len(opts)) if idx is None else idx
    stat = ctx["stat"] if ctx else [None] * len(opts)
    rk0 = ctx["rank"] if ctx else None
    cand = []
    for i in seq:
        s = stat[i]
        if s is None:
            s = stat[i] = _static(opts[i], rk0[i] if rk0 else 0)
        cs = s[5]
        if not cs:
            return _simulate_sub(opts, T, lam, pool, regen, seq)
        v = (s[8] - lam * s[4]) / cs
        if v != v:
            return _simulate_sub(opts, T, lam, pool, regen, seq)
        if v <= 0:
            continue
        cand.append((s[0], s[1], -v, s[2], i))
    try:
        cand.sort()
    except TypeError:
        return _simulate_sub(opts, T, lam, pool, regen, seq)
    memo = ctx["memo"] if ctx else None
    if memo is not None:
        mk = tuple([c[4] for c in cand])
        hit = memo.get(mk)
        if hit is not None:
            return hit[0], hit[1], hit[2].copy()
    gid: dict = {}
    glists: list = []
    nonneg = True
    for p, c in enumerate(cand):
        i = c[4]
        s = stat[i]
        k = gid.get(s[3])
        if k is None:
            k = gid[s[3]] = len(glists)
            glists.append([])
        glists[k].append((p, s[4], s[5], s[6], i, s[7], s[8]))
        if s[4] < 0:
            nonneg = False
    ng = len(glists)
    gsp = [min([e[1] for e in gl]) for gl in glists]    # the cheapest and the slowest option of each group (still bounds once options are dropped)
    gcs = [max([e[2] for e in gl]) for gl in glists]
    first = [gl[0][0] for gl in glists]               # the position of the best option of each group (a lower bound once options are dropped)
    act = list(range(ng))
    ready = [0.0] * ng
    gcount = [0] * ng
    live: list = []                                   # the groups cast so far (the only ones with a cooldown to wait for)
    t, dmg, sp_used = 0.0, 0.0, 0.0
    casts: dict = {}
    aura = ctx["aura"] if ctx and "aura" in ctx else _aura_of(opts)  # the persistent-aura options (engine loop 20)
    ac: dict = {}
    t_end = T - 1e-9
    zero = regen == 0.0 and nonneg                    # the SP-based dead-option pruning needs sp >= 0 (SP used must never go down)
    sp_cap = pool + regen * 0.0 + 1e-9                # regen == 0: the SP limit of every step, exactly (pool + 0.0 + 1e-9)
    prune = regen >= 0 and nonneg
    gate = regen > 0 and not zero                     # regeneration > 0 (the limit of an option rises with its cast time); the margin is far above the rounding of the exact test
    gmargin = 1e-5 + 1e-12 * (abs(pool) + regen * (T + 100.0))
    big = len(cand) + 1
    for _ in range(20000):
        if t >= t_end:
            break
        t1 = t + 1e-9
        best = None
        bp = big
        dead = None
        for g in act:
            if first[g] > bp:
                break
            if ready[g] > t1:
                continue
            if gate and sp_used + gsp[g] - pool - regen * (t + gcs[g]) > gmargin:
                continue
            cnt = gcount[g]
            for e in glists[g]:
                p, sp, cs, mc, i, cd, dm = e
                if p > bp:
                    break
                if mc is not None and cnt >= mc:
                    if dead is None:
                        dead = {g: {i}}
                    else:
                        dead.setdefault(g, set()).add(i)    # the per-rest cap of its group is spent for good
                    continue
                if zero:
                    if sp_used + sp > sp_cap:
                        if dead is None:
                            dead = {g: {i}}
                        else:
                            dead.setdefault(g, set()).add(i)    # the SP only goes down: it will never pay for this option again (regen == 0)
                        continue
                elif sp_used + sp > pool + regen * (t + cs) + 1e-9:
                    if prune and sp_used + sp > pool + regen * (T + cs) + 1e-9:
                        if dead is None:
                            dead = {g: {i}}
                        else:
                            dead.setdefault(g, set()).add(i)    # not even the SP of the end of the window pays for it, and t < T
                    continue
                best = e
                bp = p
                break
        if dead:
            for g, ds in dead.items():
                glists[g] = [e for e in glists[g] if e[4] not in ds]
            act = [g for g in act if glists[g]]
        if best is None:
            pend = [r for r in [ready[g] for g in live] if r > t1]
            if regen > 0:
                # [M] engine loop 113, 2026-12-16: wait for the SP of the cheapest live option (see :func:`_run`)
                tsp = t_end
                for g in act:
                    for e in glists[g]:
                        if e[3] is not None and gcount[g] >= e[3]:
                            continue
                        x = (sp_used + e[1] - pool) / regen - e[2]
                        if t1 < x < tsp:
                            tsp = x
                if tsp < t_end:
                    pend.append(tsp)
            if not pend:
                break
            t = min(pend)
            continue
        p, sp, cs, mc, i, cd, dm = best
        g = gid[stat[i][3]]
        if aura is not None and i in aura:
            a = aura[i]
            dm = a[0] * min(a[1], T - t)                  # the aura seconds this cast covers: min(duration, window left), engine loop 20
            ac[i] = ac.get(i, 0.0) + dm
        dmg += dm
        sp_used += sp
        casts[i] = casts.get(i, 0) + 1
        if not gcount[g]:
            live.append(g)
        gcount[g] += 1
        ready[g] = t + cd
        t += cs
    if ac:
        casts = _Casts(casts, ac)
    if memo is not None:
        memo[mk] = (dmg, sp_used, casts.copy())
    return dmg, sp_used, casts


def _simulate_sub(opts: list, T: float, lam: float, pool: float, regen: float, seq) -> tuple:
    """:func:`_simulate_scan` on the options of ``seq``, casts keyed back to their index in ``opts``."""
    keep = list(seq)
    d, s, c = _simulate_scan([opts[i] for i in keep], T, lam, pool, regen)
    out = {keep[j]: n for j, n in c.items()}
    if getattr(c, "aura", None):
        out = _Casts(out, {keep[j]: x for j, x in c.aura.items()})
    return d, s, out


def _simulate_scan(opts: list, T: float, lam: float, pool: float, regen: float) -> tuple:
    """Reference implementation of :func:`_simulate` (scan of every option at every step)."""
    ready: dict = {}
    gcount: dict = {}
    t, dmg, sp_used = 0.0, 0.0, 0.0
    casts: dict = {}
    ac: dict = {}                                      # damage credited to the persistent-aura options (engine loop 20)
    for _ in range(20000):
        if t >= T - 1e-9:
            break
        best, bk = None, None
        for i, o in enumerate(opts):
            if o.get("max_casts") is not None and gcount.get(o["group"], 0) >= o["max_casts"]:
                continue
            if ready.get(o["group"], 0.0) > t + 1e-9 or sp_used + o["sp"] > pool + regen * (t + o["cast_s"]) + 1e-9:
                continue
            v = (o["damage"] - lam * o["sp"]) / o["cast_s"]
            if v <= 0:
                continue
            # maintenance abilities (Consume / Stricken) first, then the rotation rank (priority policy), then value
            k = (0 if o.get("must") else 1, o["rank"] if o.get("rank") is not None else 0, -v)
            if bk is None or k < bk:
                best, bk = i, k
        if best is None:
            pend = [r for r in ready.values() if r > t + 1e-9]
            if regen > 0:
                # [M] engine loop 113, 2026-12-16: wait for the SP of the cheapest option (see :func:`_run`)
                tsp = T - 1e-9
                for o in opts:
                    if o.get("max_casts") is not None and gcount.get(o["group"], 0) >= o["max_casts"]:
                        continue
                    x = (sp_used + o["sp"] - pool) / regen - o["cast_s"]
                    if t + 1e-9 < x < tsp:
                        tsp = x
                if tsp < T - 1e-9:
                    pend.append(tsp)
            if not pend:
                break
            t = min(pend)
            continue
        o = opts[best]
        wait = max(o["cooldown"], o["cast_s"])
        if o.get("aura"):
            a = o["aura"]
            dm = a[0] * min(a[1], T - t)              # the aura seconds this cast covers: min(duration, window left); never recast while it runs (engine loop 20)
            ac[best] = ac.get(best, 0.0) + dm
            wait = max(wait, a[1])
        else:
            dm = o["damage"]
        dmg += dm
        sp_used += o["sp"]
        casts[best] = casts.get(best, 0) + 1
        gcount[o["group"]] = gcount.get(o["group"], 0) + 1
        ready[o["group"]] = t + wait
        t += o["cast_s"]
    if ac:
        casts = _Casts(casts, ac)
    return dmg, sp_used, casts


#: [D] engine loop 12, 2026-12-08: the results of :func:`solve_rotation` by the SHA-256 of everything the solver reads (see :func:`_solve_key`); cleared when it holds
#: this many results (a result is a few small dicts; the key is a 32-byte digest). The gear search prices thousands of states whose spell figures are identical
#: (a swap that does not touch the spell stats), so more than half of the solves of a leveling proposal repeat an earlier one.
_SOLVE_CACHE_MAX = 50000
_SOLVE_CACHE: dict = {}
_SOLVE_STATS = {"hit": 0, "miss": 0}


_REQ_KEY = itemgetter("group", "damage", "sp", "cast_s", "cooldown")      # required: a missing one raises KeyError while the key is built, as before loop 22
_OPT_KEY_FIELDS = ("spell", "via", "metas", "must", "rank", "max_casts", "aura")      # optional: absent reads as None in the key


def _solve_key(opts: list, T: float, pool: float, regen: float) -> bytes:
    """Digest of the inputs of :func:`solve_rotation`: for each option the fields the solvers read (spell, route, metamagics and group for the canonical tie rank of
    :func:`_context`; damage, sp, cast time, cooldown, must, rank and max_casts for the simulation and the LP), their exact pickle (a float and its sign of zero, an int
    and a float stay distinct; engine loop 18: 3x cheaper than the ``repr`` it replaces, same equality of inputs), the window, the pool, the regeneration, and the module constants that steer the search (a test or a study may change them)."""
    rows = [_REQ_KEY(o) + tuple(map(o.get, _OPT_KEY_FIELDS)) for o in opts]     # engine loop 22: C-level reads; the five required fields raise KeyError here as before, the others read None when absent
    buf = io.BytesIO()
    pk = pickle.Pickler(buf, 5)
    pk.fast = True                                     # no memo: the bytes depend on the values only, not on which equal objects are shared (engine loop 18)
    pk.dump((rows, T, pool, regen, SEED_HINTS, POLISH_DEPTH, POLISH_TRY, ALT_STARTS, _LAM_SHORT_GRID))
    return hashlib.sha256(buf.getvalue()).digest()


def _copy_plan(r: dict) -> dict:
    """A copy of a solve result that shares no mutable part with it (``casts`` and ``dropped`` are rebuilt). Only these keys hold mutable objects (``aura``, engine loop 20, when a persistent aura is cast):
    ``_solve_rotation`` pops ``scan`` before returning (``tests/engine/test_perf_cache.py`` asserts it); a result that kept ``scan`` would need it deep-copied here."""
    out = dict(r, casts=dict(r["casts"]))
    if "aura" in out:
        out["aura"] = dict(out["aura"])
    if "dropped" in out:
        out["dropped"] = list(out["dropped"])
    if "alts" in out:
        out["alts"] = [_copy_plan(a) for a in out["alts"]]
    return out


def solve_rotation(opts: list, T: float, pool: float, regen: float = 0.0) -> dict:
    """Memoised :func:`_solve_rotation`: the solve is a pure function of the option fields it reads, the window, the pool and the regeneration (engine loop 12, no
    output change: the result of a repeated input is a copy of the first one)."""
    try:
        key = _solve_key(opts, T, pool, regen)
    except Exception:                                  # noqa: BLE001 - an option the key cannot read (a missing field) goes through the solver, which raises as before
        return _solve_rotation(opts, T, pool, regen)
    hit = _SOLVE_CACHE.get(key)
    if hit is not None:
        _SOLVE_STATS["hit"] += 1
        return _copy_plan(hit)
    _SOLVE_STATS["miss"] += 1
    res = _solve_rotation(opts, T, pool, regen)
    if len(_SOLVE_CACHE) >= _SOLVE_CACHE_MAX:
        _SOLVE_CACHE.clear()
    _SOLVE_CACHE[key] = _copy_plan(res)
    return res


def _finish(plan: dict) -> dict:
    """The plan without its ``scan``, and (engine loop 20) the damage credited to each persistent-aura option as a plain dict under ``aura`` (key absent without an aura)."""
    plan.pop("scan", None)
    a = getattr(plan["casts"], "aura", None)
    if a:
        plan["aura"] = dict(a)
    return plan


def _with_alts(best: dict, found: list) -> dict:
    """``best`` finished, with the other plans the search ended on under ``alts`` (distinct casts, best first, at most ``ALT_PLANS``; key absent when there is none). The solver
    sees the damage of the options only; a caller that prices what the casts trigger chooses among them."""
    out, seen = _finish(best), [best["casts"]]
    alts = []
    for p in sorted(found, key=lambda p: -p["damage"]):
        if len(alts) < ALT_PLANS and p["casts"] not in seen:
            seen.append(p["casts"])
            alts.append(_finish({k: v for k, v in p.items() if k not in ("scan", "ends")}))
    out.pop("ends", None)
    if alts:
        out["alts"] = alts
    return out


def _solve_rotation(opts: list, T: float, pool: float, regen: float = 0.0) -> dict:
    """Damage over T seconds under cooldowns, one cast at a time and the SP available at each moment (pool + regen x t).

    The best of :func:`_solve_greedy` on every option (then :func:`_polish`) and the same greedy on two LP-seeded subsets (audit finding
    greedy-nonmonotone: the greedy picks the variant with the best damage per cast second even in a group held by its cooldown, so a plan with fewer
    options can beat it): the option the fluid LP casts most in each of its cast groups, and every option of the groups the LP casts; ``must`` and
    ranked options always stay. The pick-one seed scans the full price grid whatever the pool (2026-12-25: with the short grid of a pool that does not bind, a larger pool
    missed the price of its best plan and solved lower); the other seed scans its short grid; both also scan the SP prices of the first greedy's best plans
    (``hint``). The result is never below the plain greedy's [M]; it is not guaranteed never below the previous solver's on every input (the canonical
    tie rank breaks exact ties differently from the index, a different but equally valid plan), only measured so [D]. Options identical in spell, route,
    metamagics and group tie on the index: exact duplicates are order-dependent. Heuristic, not an optimality proof [D]: a superset of options solves
    lower than its subset in a few percent of the cases left (``tests/engine/test_spells_monotone.py``)."""
    ctx = _context(opts)
    main = _solve_greedy(opts, T, pool, regen, None, ctx, None, True)
    best = main
    ends = list(main.pop("ends", ()))
    if len(opts) < 2:
        return _with_alts(best, ends)
    f = solve_fluid(opts, T, pool, regen)
    pick: dict = {}
    for i, x in f["casts"].items():
        g = opts[i]["group"]
        if g not in pick or x > f["casts"][pick[g]]:
            pick[g] = i
    active = {opts[i]["group"] for i in f["casts"]}
    seeds = []
    for keep, full in (([i for i, o in enumerate(opts) if o.get("must") or o.get("rank") is not None or pick.get(o["group"]) == i], True),
                       ([i for i, o in enumerate(opts) if o.get("must") or o.get("rank") is not None or o["group"] in active], False)):
        if len(keep) < len(opts) and keep not in [k for k, _ in seeds]:
            seeds.append((keep, full))
    hint = sorted({c["lam"] for c in sorted(main["scan"], key=lambda c: -c["damage"])[:SEED_HINTS]})
    for keep, full in seeds:
        sub = _solve_greedy(opts, T, pool, regen, keep, ctx, hint, False, full, wide=full)
        ends.append(dict(sub, seeded=True))
        if sub["damage"] > best["damage"] * (1 + 1e-9):
            best = ends[-1]
    ends.append(main)
    return _with_alts(best, ends)


SP_BINDING_FRAC = 0.9                                      # [D] a plan spending over 90 % of its SP budget is SP-bound, 2026-12-16 (engine loop 126)


def sp_binding(sol: dict, budget: float) -> bool:
    """True when SP actually binds the solved plan: a positive SP price was chosen and the plan spends over ``SP_BINDING_FRAC`` of ``budget`` (the solver's own criterion; a small price alone only reorders priorities)."""
    return sol["lam"] > 0 and sol["sp_used"] > SP_BINDING_FRAC * budget


_LAM_SHORT_GRID = (1, 2, 3, 4, 5, 6, 8, 10, 14, 20, 30, 45)

#: [D] engine loop 6, 2026-12-08: the seeded greedy runs also scan the SP price of the first greedy's best this-many distinct plans (the sub-plan of a subset often sits at a price
#: another grid, scaled by the subset's own best damage per SP, does not hit), instead of a second full 60-point grid
SEED_HINTS = 5
#: [D] engine loop 6, 2026-12-08: :func:`_polish` leaves out at most this many groups on one path, trying at each step only this many of the cast groups with
#: the smallest share of the damage. Measured 2026-12-08 on the 434 captured solver inputs (7 KB casters x 2 windows x 20 seeds), exclusive CPU time, old solver = 1:
#: 6 x 5 costs 1.56x, 5 x 4 1.43x, 4 x 4 1.38x; on the 84 guard cases 5 x 4 and 6 x 5 leave the same 3 non-monotone, 4 x 4 and 3 x 3 leave 4
POLISH_DEPTH = 5
POLISH_TRY = 4
#: [D] 2026-12-25: the drop search of the first greedy also starts from this many runners-up of its price scan. Leaving out filler spells can pay from the plan of
#: another SP price than the best one, and which price is best before any drop depends on the pool: with one start, a larger pool could solve lower
#: (Kemton's build without Maximize Spell: 3518 SP 0.9 % under 3100 SP). Measured on 21 inputs x 13 pools: 2 starts leave that case, 4 fix it, 8 add nothing
ALT_STARTS = 4
#: [D] 2026-12-25: a solve hands back at most this many other plans (``alts``), for the caller that adds the procs. A cap on the work only: a solve ends on 8 plans at most
ALT_PLANS = 8


def _solve_greedy(opts: list, T: float, pool: float, regen: float = 0.0, idx: list | None = None, ctx: dict | None = None,
                  hint: list | None = None, polish: bool = False, full: bool = True, wide: bool = False) -> dict:
    """The greedy rotation over the options ``idx`` (default all): lam = 0 burst, then a scan of the SP price lam (damage forgone per SP) on a geometric grid
    (the full 60 points when the SP binds, a 12-point grid otherwise: a small lam also reorders the priorities; with ``hint``, a list of prices, the 12-point
    grid and those prices; ``wide``: the 60 points in every case), then :func:`_drop_search`, then (``polish``) :func:`_polish`, and the drop search again from the
    ``ALT_STARTS`` next best plans of the scan. Best feasible simulation kept; the casts are keyed by index in
    ``opts``; ``scan`` lists every simulated plan."""
    seq = list(range(len(opts))) if idx is None else idx
    if not seq:
        return {"damage": 0.0, "sp_used": 0.0, "casts": {}, "lam": 0.0, "scan": []}
    if ctx is None:
        ctx = _context(opts)
    rec: list = [[], [], len(seq)]                         # the candidate orders of the scan, shared by the drop searches (engine loop 22)
    d0, s0, c0 = _simulate(opts, T, 0.0, pool, regen, seq, ctx, rec)
    best = {"damage": d0, "sp_used": s0, "casts": c0, "lam": 0.0}
    scan = [best]
    top = max((opts[i]["damage"] / opts[i]["sp"] for i in seq if opts[i]["sp"] > 0), default=0.0)
    if top > 0:
        bound = s0 > SP_BINDING_FRAC * (pool + regen * T)                    # SP is the binding constraint: look for a better price on the full grid
        lams = [top * (k / 60.0) ** 2 for k in (range(1, 61) if (bound and full) or wide else _LAM_SHORT_GRID)]
        lams += [h for h in (hint or ()) if h < top]
        for lam in lams:
            d, s, c = _simulate(opts, T, lam, pool, regen, seq, ctx, rec)
            scan.append({"damage": d, "sp_used": s, "casts": c, "lam": lam})
            if d > best["damage"] + 1e-9:
                best = scan[-1]
    out = _drop_search(opts, T, pool, regen, best, 2, seq, ctx, rec)
    if polish:
        out = _polish(opts, T, pool, regen, out, ctx, seq, rec)
        alt, ends = out, [best, out]
        for c in _runners_up(scan, best, ALT_STARTS):
            r = _drop_search(opts, T, pool, regen, c, 2, seq, ctx, rec)
            ends.append(r)
            if r["damage"] > alt["damage"] * (1 + 1e-9):
                alt = r
        if alt is not out:
            out = _polish(opts, T, pool, regen, alt, ctx, seq, rec)
        out = dict(out, ends=ends)
    out["scan"] = scan
    return out


def _runners_up(scan: list, best: dict, n: int) -> list:
    """The ``n`` best plans of the scan that differ from ``best`` (by damage and SP), best first."""
    seen, out = {(best["damage"], best["sp_used"])}, []
    for c in sorted(scan, key=lambda c: -c["damage"]):
        k = (c["damage"], c["sp_used"])
        if len(out) >= n:
            break
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def _droppable(opts: list, plan: dict) -> list:
    """The cast groups of a plan that a search may leave out (never a ``must`` one, never a ranked one: a priority rotation is played as written), in the
    order of their first cast."""
    used = []
    for i in plan["casts"]:
        g = opts[i]["group"]
        if g not in used and not opts[i].get("must") and opts[i].get("rank") is None:
            used.append(g)
    return used


def _without(opts: list, T: float, pool: float, regen: float, seq: list, drop, lam: float, ctx: dict, rec: list | None = None) -> dict:
    """The plan of the options ``seq`` outside the cast groups ``drop``, simulated at the SP price ``lam``."""
    st = ctx.get("stat") if ctx.get("fast") else None
    if st is not None and len(st) == len(opts):
        keep = [i for i in seq if st[i][3] not in drop]       # the group of an option from its static row (engine loop 22)
    else:
        keep = [i for i in seq if opts[i]["group"] not in drop]
    d, s, c = _simulate(opts, T, lam, pool, regen, keep, ctx, rec)
    return {"damage": d, "sp_used": s, "casts": c, "lam": lam, "dropped": sorted(drop, key=repr)}


def _drop_search(opts: list, T: float, pool: float, regen: float, best: dict, passes: int = 2, seq: list | None = None, ctx: dict | None = None, rec: list | None = None) -> dict:
    """Make the greedy monotone in its options (audit finding greedy-nonmonotone: a superset of options could solve lower): leave out, one at a time, each
    cast group of the current plan and keep the plan without it when it deals more; up to ``passes`` rounds, at the plan's SP
    price. A greedy that takes a high-value but time-hungry group first can then give its time back. Result >= the greedy's [M]."""
    if seq is None:
        seq = list(range(len(opts)))
    if ctx is None:
        ctx = _context(opts)
    out = dict(best, dropped=[])
    for _ in range(passes):
        improved = False
        for g in [g for g in _droppable(opts, out) if g not in out["dropped"]]:
            r = _without(opts, T, pool, regen, seq, set(out["dropped"]) | {g}, out["lam"], ctx, rec)
            if r["damage"] > out["damage"] * (1 + 1e-6):
                out = r
                improved = True
        if not improved:
            break
    return out


def _path(opts: list, T: float, pool: float, regen: float, seq: list, start: dict, ctx: dict, rec: list | None = None) -> dict:
    """Backward elimination from ``start``: at each step leave out the group whose absence deals the most among the ``POLISH_TRY`` least useful cast groups, even
    when that lowers the damage (``POLISH_DEPTH`` steps at most), at the plan's SP price. Returns the best plan met, ``start`` included."""
    best = cur = start
    for _ in range(POLISH_DEPTH):
        share: dict = {}
        for i, n in cur["casts"].items():
            share[opts[i]["group"]] = share.get(opts[i]["group"], 0.0) + n * opts[i]["damage"]
        step = None
        for g in sorted(_droppable(opts, cur), key=lambda g: (share.get(g, 0.0), repr(g)))[:POLISH_TRY]:
            r = _without(opts, T, pool, regen, seq, set(cur["dropped"]) | {g}, cur["lam"], ctx, rec)
            if step is None or r["damage"] > step["damage"]:
                step = r
        if step is None:
            break
        cur = step
        if cur["damage"] > best["damage"] * (1 + 1e-9):
            best = cur
    return best


def _polish(opts: list, T: float, pool: float, regen: float, plan: dict, ctx: dict, seq: list | None = None, rec: list | None = None) -> dict:
    """Search over the set of cast groups around ``plan`` (audit finding greedy-nonmonotone, remaining part). A superset of options can hold several
    filler groups that only hurt together (each one's absence alone does not pay, so :func:`_drop_search` keeps them): :func:`_path` leaves them out
    one after the other. Result >= ``plan`` [M]."""
    seq = list(range(len(opts))) if seq is None else seq
    cur = _path(opts, T, pool, regen, seq, dict(plan, dropped=list(plan.get("dropped", ()))), ctx, rec)
    return cur if cur["damage"] > plan["damage"] * (1 + 1e-9) else plan


def solve_fluid(opts: list, T: float, pool: float, regen: float = 0.0) -> dict:
    """Fluid (linear-programming) value of a rotation over ``T`` seconds, sheet-only and about 100 times faster than ``solve_rotation``.

    Same options and the same three limits as the greedy simulation, with casts taken as fractional numbers: time (the sum of cast times is at
    most ``T``), the cooldown of every group (at most ``T / max(cooldown, cast time)`` casts of a group) and the SP (``pool + regen x T``).
    The SP constraint is priced by a multiplier ``lam`` (damage forgone per SP): for a given ``lam`` every group keeps its best option and the
    time goes to the groups in order of value per second (a fractional knapsack); ``lam`` is bisected until the SP used equals the budget and
    the two bracketing plans are mixed to land on it exactly. It is a relaxation of the same options, so it sits near the simulation
    (``src#maint-notes-spells`` round 4 gives the measured gap on the KB casters). Returns {damage, sp_used, casts: {option index: casts}, lam}.
    [M] linear-programming relaxation of the rotation of ``solve_rotation``; no new constant."""
    if not opts:
        return {"damage": 0.0, "sp_used": 0.0, "casts": {}, "lam": 0.0}
    budget = pool + regen * T
    groups: dict = {}
    for i, o in enumerate(opts):
        groups.setdefault(o["group"], []).append(i)
    D = [o["damage"] for o in opts]
    SPc = [o["sp"] for o in opts]
    C = [o["cast_s"] for o in opts]
    W = [max(o["cooldown"], o["cast_s"]) for o in opts]
    Xcap = [T / w if w > 0 else 1e9 for w in W]
    for i, o in enumerate(opts):
        if o.get("aura"):
            # persistent aura (engine loop 104): never recast while it runs and the first cast covers min(duration, T) seconds of the window, as in the greedy
            # simulation. The option's ``damage`` is the window share of whole casts, which a fractional cast count cannot reuse: credit one cast the aura
            # seconds it covers and cap the casts at one per duration, at least one. [M] same contract as solve_rotation; no new constant, 2026-12-16
            rate, dur = o["aura"]
            D[i] = rate * min(dur, T)
            Xcap[i] = max(1.0, T / max(W[i], dur)) if max(W[i], dur) > 0 else 1.0
    glist = [(idxs, min(C[i] for i in idxs) < max(opts[i]["cooldown"] for i in idxs)) for idxs in groups.values()]

    def plan(lam: float, mu: float):
        segs = []
        for idxs, held in glist:
            best, bv = -1, 0.0
            for i in idxs:
                v = D[i] - lam * SPc[i]
                if v <= 0:
                    continue
                key = (v - mu * C[i]) if held else v / C[i]
                if best < 0 or key > bv:
                    best, bv = i, key
            if best >= 0:
                segs.append(((D[best] - lam * SPc[best]) / C[best], best))
        segs.sort(reverse=True)
        t, dmg, sp, casts, marginal = T, 0.0, 0.0, {}, 0.0
        for dens, i in segs:
            if t <= 1e-12:
                break
            x = min(Xcap[i], t / C[i], 1e9 if opts[i].get("max_casts") is None else opts[i]["max_casts"])
            dmg += x * D[i]
            sp += x * SPc[i]
            t -= x * C[i]
            casts[i] = x
            marginal = dens
        return dmg, sp, casts, (marginal if t <= 1e-12 else 0.0)

    # the price of time for the groups held back by their cooldown: the density of the last group that fitted at lam = 0 (kept for every lam)
    d0, s0, c0, mu = plan(0.0, 0.0)
    if any(h for _, h in glist) and mu > 0.0:
        d0, s0, c0, _m = plan(0.0, mu)
    if s0 <= budget + 1e-9:
        return {"damage": d0, "sp_used": s0, "casts": c0, "lam": 0.0}
    hi = max((D[i] / o["sp"] for i, o in enumerate(opts) if o["sp"] > 0), default=0.0)
    if hi <= 0:
        return {"damage": d0, "sp_used": s0, "casts": c0, "lam": 0.0}
    lo, a = 0.0, (d0, s0, c0)                  # a: plan with SP above the budget (lam = lo)
    bb = plan(hi, mu)                          # b: plan with SP at or under the budget (lam = hi: nothing positive is left)
    b = (bb[0], bb[1], bb[2])
    for _ in range(26):
        mid = 0.5 * (lo + hi)
        m = plan(mid, mu)
        if m[1] > budget:
            lo, a = mid, (m[0], m[1], m[2])
        else:
            hi, b = mid, (m[0], m[1], m[2])
    span = a[1] - b[1]
    th = (budget - b[1]) / span if span > 1e-12 else 0.0
    th = min(1.0, max(0.0, th))
    casts = {}
    for i, x in a[2].items():
        casts[i] = casts.get(i, 0.0) + th * x
    for i, x in b[2].items():
        casts[i] = casts.get(i, 0.0) + (1.0 - th) * x
    return {"damage": th * a[0] + (1.0 - th) * b[0], "sp_used": th * a[1] + (1.0 - th) * b[1], "casts": casts, "lam": 0.5 * (lo + hi)}
