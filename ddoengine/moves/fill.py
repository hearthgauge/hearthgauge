"""Fill of the unspent points (round 3, B6): the scored purchase options (``_purchase_options``), ``_fill_build`` and the
``unspent_points`` report. Pure build edits, no commit. Depends on ``repair_steps``, ``selections`` and ``gate``."""
from __future__ import annotations

import collections
import dataclasses

from .. import catalog, legal, objectives

from .constants import ABILITIES, FILL_MAX_OPTIONS, FILL_MAX_STEPS, FILL_SCORED_STEPS, FILL_NEW_TREES, FILL_LAMBDA, ABILITY_MAX
from .core import Prov, _min_spent, _tree_entries, _tree_ap, _trees_of, _wishes, _rebuild, current_records
from .gate import _log, _added_dup_names
from .repair_steps import _stat_priority, _pool_of, _item_weight
from .selections import wielded_types, element_alive

def unspent_points(rep) -> dict:
    """Points a legal build leaves unspent, from the ``budgets`` of a ``legal.check`` report: ``stat`` (point-buy points),
    ``dp`` (destiny points), ``ap_free`` (heroic pool: 80 minus what the class trees and the overflow of the universal and racial
    trees use), ``racial`` and ``universal`` (tome / past-life AP that only their own trees can take)."""
    b = rep["budgets"]
    pb = b["point_buy"]
    stat = (int(pb["pool"]) - int(pb["spent"])) if pb.get("spent") is not None and pb.get("pool") is not None else 0
    return {"stat": max(0, stat), "dp": max(0, int(b["dp"]["avail"]) - int(b["dp"]["spent"])), "ap_free": max(0, int(b["ap"]["free"])),
            "racial": max(0, int(b["ap"]["racial"]["avail"]) - int(b["ap"]["racial"]["spent"])),
            "universal": max(0, int(b["ap"]["universal"]["avail"]) - int(b["ap"]["universal"]["spent"]))}


def _tree_room(un: dict, kind: str) -> int:
    """AP (DP for a destiny) a tree of this kind can still take: the heroic pool plus the tome AP of its own kind."""
    if kind == "destiny":
        return un["dp"]
    if kind == "reaper":
        return 0
    return un["ap_free"] + (un["racial"] if kind == "racial" else un["universal"] if kind == "universal" else 0)


def _fill_default_score(ctx):
    """The engine's own tier-1 objective: ``scalar - 3 x violation`` of ``objectives.evaluate`` (same quantity as generate's fscore)."""
    if ctx.fill_score is not None:
        return ctx.fill_score

    def score(build) -> float:
        res = objectives.evaluate(build, ctx.intent, access=ctx.access)
        return float(res["scalar"]) - FILL_LAMBDA * float(res["violation"])
    return score


def _purchase_key(tree: str, row: dict) -> tuple:
    return (tree, row["internal"], row["selection"], row["next_rank"])


def _purchase_options(build, ctx, un: dict, resource: str, gains: dict | None = None, limit: int | None = None) -> list:
    """Legal purchases of one resource (``ap`` or ``dp``) as ``(tree, group, row)``, at most ``limit`` (default ``FILL_MAX_OPTIONS``).

    Ranked by KB weight; with ``gains`` (the measured gains of earlier fills) a purchase measured to help comes first and one measured to hurt
    last, unmeasured ones in between by KB weight.

    Held trees first; an untouched tree is offered only when no held tree can take a single point (a build with a free tree slot
    and 3 AP left and nothing else to buy may open a tree, the search never does this on purpose)."""
    group = "destinies" if resource == "dp" else "enhancements"
    held = [t for t in _trees_of(build, group, ctx) if ctx.kind(t) != "reaper"]
    rows: list = []
    wield = wielded_types(ctx, build)

    def scan(trees):
        for t in trees:
            room = _tree_room(un, ctx.kind(t))
            if room <= 0:
                continue
            for r in legal.purchasable(build, t, access=ctx.access, data=ctx.data):
                if r["cost"] <= room and catalog.buyable(t, r["internal"], ctx.data) \
                        and element_alive(ctx, wield, t, r["internal"], r["selection"]):          # round 3: no element the wielded weapons make worthless
                    rows.append((t, group, r))

    scan(sorted(held))
    if not rows:
        acc = legal.tree_access(build, ctx.access, ctx.data)
        names = acc["destiny"] if resource == "dp" else acc["class"] + acc["universal"] + acc["racial"]
        n_cu = len([t for t in held if ctx.kind(t) in ("class", "universal")])
        has_racial = any(ctx.kind(t) == "racial" for t in held)
        fresh = []
        for t in sorted(set(names) - set(held)):
            k = ctx.kind(t)
            if (resource == "dp" and len(held) >= 3) or (k in ("class", "universal") and n_cu >= 6) or (k == "racial" and has_racial):
                continue
            if _tree_room(un, k) > 0 and catalog.access_ok("tree", t, ctx.intent):
                fresh.append(t)
        fresh.sort(key=lambda t: (0 if _pool_of(ctx, t, group) else 1, t))
        scan(fresh[:FILL_NEW_TREES])
    g = gains or {}
    rows.sort(key=lambda x: (-g.get(_purchase_key(x[0], x[2]), 0.0) if g else 0.0, -_item_weight(ctx, x[0], x[2]["internal"], x[1])[0],
                             -x[2]["cost"], x[0], x[2]["internal"], str(x[2]["selection"])))
    return rows[:limit or FILL_MAX_OPTIONS]


def _purchase_build(build, tree: str, group: str, row: dict, ctx, room: int):
    """The build with ``row`` bought in ``tree`` (the tree is rebuilt from its wishlist inside ``room`` more points), or ``None`` when
    the rebuild would lose an element, buy a duplicate-name element (D14) or end up illegal."""
    entries = _tree_entries(build, tree, ctx)
    items = ctx.items(tree)
    wishes = [w for w in _wishes(entries, tree, ctx) if not (w[0] == row["internal"] and (w[2] == row["selection"] or row["selection"] is None))]
    wishes.append((row["internal"], row["next_rank"], row["selection"]))
    wishes.sort(key=lambda w: (_min_spent(items, w[0], w[2]), int((items.get(w[0]) or {}).get("tier") or 0), w[0], str(w[2])))
    before = _tree_ap(entries)
    nb, res = _rebuild(build, tree, wishes, ctx, budget=before + room)
    if res["spent"] <= before:
        return None
    key = lambda b: collections.Counter((e.get("internal"), e.get("selection"), int(e.get("ranks") or 1)) for e in _tree_entries(b, tree, ctx))
    lost = key(build) - key(nb)
    if any(k[0] != row["internal"] for k in lost):
        return None                                            # an old element was lost or changed
    if _added_dup_names(build, nb, ctx):
        return None
    return nb                                                   # legality is checked on the purchase that is chosen, not on every option


def _stat_options(build, left: int) -> list:
    """Abilities whose creation score can rise by one point with ``left`` point-buy points: ``[(ability, cost)]`` by the build's stat priority."""
    base = build.base_stats or {}
    order = _stat_priority(build)
    out = []
    for a in ABILITIES:
        v = int(base.get(a, 8))
        if v < ABILITY_MAX and legal.POINT_COST[v + 1] - legal.POINT_COST[v] <= left:
            out.append((a, legal.POINT_COST[v + 1] - legal.POINT_COST[v]))
    out.sort(key=lambda t: (order.index(t[0]) if t[0] in order else len(order), t[0]))
    return out


def _stat_candidates(cur, un: dict) -> list:
    """``[(build, meta)]`` of the starting-stat purchases (one more point in an ability) while stat points are unspent."""
    cands = []
    if un["stat"] > 0 and cur.base_stats:
        for a, c in _stat_options(cur, un["stat"]):
            sb = dict(cur.base_stats)
            sb[a] = int(sb.get(a, 8)) + 1
            cands.append((dataclasses.replace(cur, base_stats=sb), {"resource": "stat", "subject": a, "cost": c, "tree": None,
                                                                  "weight": 0.0, "key": ("stat", a, sb[a])}))
    return cands


def _purchase_candidates(cur, ctx, un: dict, resource: str, gains: dict, wide: bool):
    """``[(build, meta)]`` of the legal ``ap`` / ``dp`` purchases of ``cur`` (all of them up to ``FILL_MAX_OPTIONS`` on a measuring step,
    else the best-ranked one); ``None`` when no point of that resource is left."""
    if (un["dp"] if resource == "dp" else un["ap_free"] + un["racial"] + un["universal"]) <= 0:
        return None
    cands = []
    ranking = {k: v for k, v in gains.items()}
    for tree, group, row in _purchase_options(cur, ctx, un, resource, ranking, None if wide else FILL_MAX_OPTIONS):
        if len(cands) >= (FILL_MAX_OPTIONS if wide else 1):
            break                            # outside the measuring steps only the best-ranked legal purchase is built
        nb = _purchase_build(cur, tree, group, row, ctx, _tree_room(un, ctx.kind(tree)))
        if nb is not None:
            label = row["internal"] + (f">{row['selection']}" if row.get("selection") else "")
            cands.append((nb, {"resource": resource, "subject": label, "cost": row["cost"], "tree": tree,
                               "weight": _item_weight(ctx, tree, row["internal"], group)[0], "key": _purchase_key(tree, row)}))
    return cands


def _measure_fresh(fresh: list, cur, base, score, target: dict, ctx) -> tuple:
    """Score the purchases not measured yet as a gain over ``cur`` (``base`` is scored first when unknown) and store them in ``target``.
    Returns ``(base, evaluations)``."""
    evals = 0
    if base is None:
        base = score(cur)
        evals += 1
    for nb, meta in fresh:
        target[meta["key"]] = score(nb) - base
        evals += 1
    ctx.stats["fill:scored"] += evals
    return base, evals


def _first_legal(order: list, ctx):
    """``(build, meta, report)`` of the first purchase of ``order`` whose build passes the legality check, or ``None``."""
    for nb_, meta_ in order:                                                          # the best option that is legal
        rep_ = ctx.check(nb_)
        if rep_["ok"]:
            return nb_, meta_, rep_
    return None


def _fill_build(build, ctx, score=None, log=None, rows=None, measure: bool = True, rep0=None):
    """Spend what the build leaves unspent, one best purchase at a time: heroic AP (held trees, else untouched ones), destiny
    points, then starting-stat points. Deterministic: sorted options, no randomness. Returns the new build (``build`` itself when there
    was nothing to buy).

    ``measure=True`` (seeds, the public :func:`fill_unspent`): every legal purchase (at most ``FILL_MAX_OPTIONS`` per step, best KB weight
    first) is scored with ``score`` (default: the engine's tier-1 objective, ``scalar - 3 x violation``) as a gain over the current build
    and the best is committed; ties go to the higher KB weight, then to the larger purchase. A gain is measured once per purchase and per
    context (``ctx.fill_gain``, shared by every build of the run): later steps and later builds reuse it and score only purchases not seen
    yet, and only the first ``FILL_SCORED_STEPS`` purchases of a resource trigger new evaluations.

    ``measure=False`` (the search: ``repair``, ``_commit``, ``mutate``): no evaluation at all. The purchase with the best gain already
    measured (a purchase measured to hurt comes last, an unmeasured one counts 0, ties go to the KB weight) is bought. The search therefore
    spends its points by the objective's own verdict on the seeds, at the price of two table look-ups per purchase, which kept the
    final fill from tripling the cost of a move (round 3, 2026-11-07, section 14.4 of src#maint-notes-moves)."""
    if ctx.ap is None:
        ctx.ap = ctx.numbers(build)
    log = log if log is not None else []
    rows = rows if rows is not None else []
    shared = score is None
    score = score or _fill_default_score(ctx)
    table = ctx.fill_gain if shared else {}
    cur = build
    checked = rep0                                          # the legality report of ``cur`` when the caller or the last pick already has it
    for resource in ("ap", "dp", "stat"):
        gains = {}                                          # gains measured in this call with an explicit score
        known = lambda k, gains=gains: table.get(k) if shared else gains.get(k)
        base = None
        for _step in range(FILL_MAX_STEPS):
            rep = checked if checked is not None else ctx.check(cur)
            checked = rep
            if not rep["ok"]:
                return cur
            un = unspent_points(rep)
            wide = measure and _step < FILL_SCORED_STEPS
            if resource == "stat":
                cands = _stat_candidates(cur, un)
            else:
                cands = _purchase_candidates(cur, ctx, un, resource, table if shared else gains, wide)
                if cands is None:
                    break
            if not cands:
                break
            ctx.stats["fill:options"] += len(cands)
            evals = 0
            fresh = [c for c in cands if known(c[1]["key"]) is None] if (wide and len(cands) > 1) else []
            if fresh:
                base, evals = _measure_fresh(fresh, cur, base, score, table if shared else gains, ctx)
            order = sorted(cands, key=lambda c: (-(known(c[1]["key"]) or 0.0), -c[1]["weight"], -c[1]["cost"], str(c[1]["tree"]) + c[1]["subject"]))
            pick = _first_legal(order, ctx)
            if pick is None:
                break
            checked = pick[2]
            nb, meta = pick[0], pick[1]
            ctx.stats["fill:" + resource] += 1
            rows.append({"resource": resource, "subject": meta["subject"], "tree": meta["tree"], "cost": meta["cost"], "evals": evals})
            if resource == "stat":
                _log(log, "set", "stats", "stats", "unspent", ability=meta["subject"], cost=meta["cost"])
            else:
                _log(log, "add", "tree", meta["tree"], "unspent", tree=meta["tree"], element=meta["subject"], cost=meta["cost"])
            cur = nb
            g_ = known(meta["key"])
            base = (base + g_) if (base is not None and g_ is not None) else None            # score(nb) = base + its gain: no evaluation
    return cur


def _keep_origin(recs: list, prov, log: list) -> list:
    """The fill tops up a tree, a destiny or the stats the candidate already has: the component keeps the origin and operation of its
    record (a tree transplanted from a KB donor stays that donor's tree) and the record gains ``detail["unspent"]``, the elements bought. Only
    a component with no record (a tree opened by the fill) gets the origin ``repair:unspent``."""
    cur = current_records(prov)
    bought = collections.defaultdict(list)
    for e in log:
        if e["reason"] == "unspent":
            bought[e["scope"] if e["scope"] == "stats" else e["detail"].get("tree")].append(e["detail"].get("element") or e["detail"].get("ability"))
    out = []
    for r in recs:
        prev = cur.get(r.key)
        if prev is not None and r.origin.startswith("repair:") and r.component in ("tree", "destiny", "stats"):
            what = bought.get("stats" if r.component == "stats" else r.subject, [])
            out.append(Prov(prev.component, prev.subject, prev.origin, prev.op, prev.parents, dict(prev.detail, unspent=list(what))))
        else:
            out.append(r)
    return out
