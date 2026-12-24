"""Enhancement and destiny operators: tree swap, destiny swap, AP shifts, item swap, selection swap, plus their shared helpers
(``_install``, ``_swap_tree``, ``_shift``). Depends on ``commit``, ``repair_steps`` and ``repair_feats``."""
from __future__ import annotations

from .. import catalog, legal

from .constants import AP_SHIFT_MAX, KB_ITEM_FLOOR, SHIFT_PICKS
from .core import (
    Prov, _pick, _tree_entries, _drop_tree, _put_tree, _tree_ap, _trees_of, _tree_cap, _wishes, _rebuild, _is_core,
    _kb_origin, _rec, _parent_ids, _min_spent,
)
from .gate import _is_dup
from .repair_steps import _spend_leftover, _pool_of, _item_weight
from .repair_feats import _with_feats
from .commit import _commit, _origin_of

def _template_for(ctx, rng, tree: str, build):
    """A KB purchase set for the tree (or the greedy template): ``(wishes, origin, template)`` with duplicate-name
    elements left out (D14)."""
    try:
        tpls = catalog.tree_templates(ctx.engine, tree, split=dict(build.class_levels or {}))
    except Exception:                                    # noqa: BLE001 - no template means the greedy template
        tpls = []
    tpls = tpls[:4]
    if not tpls:
        return [], "improvised:template", None
    tpl = _pick(rng, tpls, [float(t.get("freq") or 0) + 0.2 for t in tpls])
    wishes = [(e["internal"], int(e["ranks"]), e["selection"]) for e in tpl["entries"] if not e.get("dup_name")]
    ids = tpl.get("ids") or []
    origin = ("kb:" + sorted(ids)[0]) if ids else f"template:{tpl.get('source', 'greedy')}:{tree}"
    return wishes, origin, tpl


def _rebuild_with_feats(build, tree: str, wishes, ctx, budget):
    """``_rebuild`` that also buys the feats a skipped element needs (``Feat`` requirements) when they fit.
    Returns ``(build, fill_tree result, [added feats])``."""
    nb, res = _rebuild(build, tree, wishes, ctx, budget)
    need = []
    for sk in res["skipped"]:
        if sk["reason"] != "static":
            continue
        inn, _r, sel = sk["wish"]
        try:
            cl = legal.element_closure(tree, inn, sel, data=ctx.data)
        except Exception:                                # noqa: BLE001 - an element without a closure is skipped
            continue
        for r in cl["static_reqs"]:
            if r.get("type") == "Feat":
                for f in r.get("item") or []:
                    if f not in need and f in ctx.data.feats and ctx.data.feats[f].get("acquire") == "Train":
                        need.append(f)
    owned = {f["name"] for f in build.feats or []}
    need = [f for f in need if f not in owned]
    if need and len(need) <= 3:
        b2 = _with_feats(build, need, ctx)
        if b2 is not None:
            nb2, res2 = _rebuild(b2, tree, wishes, ctx, budget)
            if res2["spent"] > res["spent"]:
                return nb2, res2, need
    return nb, res, []


def _tree_record(ctx, tree: str, group: str, origin: str, op: str, parents, **detail) -> Prov:
    return _rec("destiny" if group == "destinies" else "tree", tree, origin, "mutate:" + op, parents, **detail)


def _install(cand, base, tree, group, ctx, rng, budget, op, **detail):
    """Install ``tree`` into ``base`` from a template. Returns ``(build, [records], spent)`` or ``None``."""
    wishes, origin, tpl = _template_for(ctx, rng, tree, base)
    if not wishes:
        return None
    nb, res, added = _rebuild_with_feats(base, tree, wishes, ctx, budget)
    if res["spent"] <= 0:
        return None
    recs = [_tree_record(ctx, tree, group, origin, op, _parent_ids(cand), ap=res["spent"], skipped=len(res["skipped"]), **detail)]
    for f in added:
        lv = next((int(x["level"]) for x in nb.feats if x["name"] == f), 0)
        recs.append(_rec("feat", f"{f}@{lv}", origin, "mutate:" + op, _parent_ids(cand), for_tree=tree))
    return nb, recs, res["spent"]


def _swap_tree(cand, rng, ctx, op: str, group: str):
    b = cand.build
    trees = _trees_of(b, group, ctx)
    if group == "enhancements":
        a_pool = [t for t in sorted(trees) if ctx.kind(t) in ("class", "universal") and _tree_ap(trees[t]) >= 2]
    else:
        a_pool = [t for t in sorted(trees) if _tree_ap(trees[t]) >= 2]
    a_pool = [t for t in a_pool if not any(_is_dup(e, ctx) for e in trees[t])]
    add_only = group == "destinies" and len(trees) < 3 and rng.random() < 0.4
    A = None
    if not add_only:
        A = _pick(rng, a_pool, [1.0 / (1.0 + _tree_ap(trees[t]) / 10.0) for t in a_pool])
        if A is None:
            return None
    base = _drop_tree(b, A, ctx) if A else b
    acc = legal.tree_access(base, ctx.access, ctx.data)
    allowed = acc["destiny"] if group == "destinies" else acc["class"] + acc["universal"]
    cands = [t for t in sorted(allowed) if t not in trees and catalog.access_ok("tree", t, ctx.intent)]
    if group == "enhancements" and not A:
        return None
    wts = [float((_pool_of(ctx, t, group) or {}).get("freq", 0)) + KB_ITEM_FLOOR for t in cands]
    B = _pick(rng, cands, wts)
    if B is None:
        return None
    budget = _tree_ap(trees[A]) if A else _tree_cap(base, B, ctx)
    got = _install(cand, base, B, group, ctx, rng, budget, op, replaced=A)
    if got is None:
        return None
    nb, recs, spent = got
    if spent < budget:
        nb = _spend_leftover(nb, ctx, group, [])
    return _commit(cand, nb, cand.gear, recs, ctx, op)


def op_tree_swap(cand, rng, ctx):
    """Replace a class or universal enhancement tree by another accessible one, bought from a KB purchase set."""
    return _swap_tree(cand, rng, ctx, "tree_swap", "enhancements")


def op_destiny_swap(cand, rng, ctx):
    """Replace an epic destiny by another accessible one (or add a third when only two are held)."""
    return _swap_tree(cand, rng, ctx, "destiny_swap", "destinies")


def _leaf_remove(entries, tree: str, k: int, ctx):
    """Remove about ``k`` AP leaf-first from a tree: the highest (min_spent, tier) elements with no remaining dependent,
    never a Core; a multi-rank element loses its last rank first. Returns ``(wishlist of what is kept, freed AP)``."""
    kept = {e["internal"]: [int(e.get("ranks") or 1), e.get("selection"), list(e.get("costs") or [1])] for e in entries}
    items = ctx.items(tree)
    order = sorted(entries, key=lambda e: (-_min_spent(items, e["internal"], e.get("selection")),
                                           -int((items.get(e["internal"]) or {}).get("tier") or 0), str(e["internal"])))
    freed = 0
    for e in order:
        if freed >= k:
            break
        inn = e["internal"]
        if inn not in kept or _is_core(inn):
            continue
        deps = {i for t, i in legal.dependents(tree, inn, ctx.data) if t == tree}
        if any(d in kept for d in deps) or not catalog.buyable(tree, inn, ctx.data):
            continue
        rk, sel, costs = kept[inn]
        last = int(costs[min(rk, len(costs)) - 1])
        freed += last
        if rk > 1:
            kept[inn][0] -= 1
        else:
            del kept[inn]
    order_w = sorted(kept.items(), key=lambda kv: (_min_spent(items, kv[0], kv[1][1]),
                                                   int((items.get(kv[0]) or {}).get("tier") or 0), kv[0]))
    return [(inn, v[0], v[1]) for inn, v in order_w], freed


def _buy_best(build, tree: str, group: str, rng, ctx, limit: int, picks: int = 3):
    """Spend up to ``limit`` AP in ``tree`` on purchasable elements drawn by KB frequency. Returns ``(build, [(internal, ids)])``."""
    bought = []
    cur = build
    for _ in range(picks):
        if limit <= 0:
            break
        rows = [r for r in legal.purchasable(cur, tree, access=ctx.access, data=ctx.data)
                if r["cost"] <= limit and catalog.buyable(tree, r["internal"], ctx.data)]
        if not rows:
            break
        wts = [_item_weight(ctx, tree, r["internal"], group)[0] for r in rows]
        r = _pick(rng, rows, wts)
        entries = _tree_entries(cur, tree, ctx)
        wishes = _wishes(entries, tree, ctx)
        wishes = [w for w in wishes if not (w[0] == r["internal"] and (w[2] == r["selection"] or r["selection"] is None))]
        wishes.append((r["internal"], r["next_rank"], r["selection"]))
        wishes.sort(key=lambda w: (_min_spent(ctx.items(tree), w[0], w[2]),
                                   int((ctx.items(tree).get(w[0]) or {}).get("tier") or 0), w[0]))
        before = _tree_ap(entries)
        nb, res = _rebuild(cur, tree, wishes, ctx, budget=before + limit)
        gained = res["spent"] - before
        if gained <= 0:
            break
        limit -= gained
        cur = nb
        bought.append((r["internal"], _item_weight(ctx, tree, r["internal"], group)[1]))
    return cur, bought


def _shift_take(cand, rng, ctx, group: str, trees: dict):
    """First half of a shift: draw ``k`` AP and a source tree, remove its leaves and rebuild it. Returns ``(source tree, build,
    AP taken)``, or ``None`` when no tree can give up that much."""
    b = cand.build
    k = 1 + int(rng.random() * AP_SHIFT_MAX)
    srcs = [t for t in sorted(trees) if _tree_ap(trees[t]) > k and not (group == "enhancements" and ctx.kind(t) == "reaper")]
    A = _pick(rng, srcs, [float(_tree_ap(trees[t])) for t in srcs])
    if A is None:
        return None
    kept, freed = _leaf_remove(trees[A], A, k, ctx)
    if freed <= 0:
        return None
    nb, res = _rebuild(b, A, kept, ctx, budget=_tree_ap(trees[A]) - freed)
    taken = _tree_ap(trees[A]) - res["spent"]
    if taken <= 0:
        return None
    return A, nb, taken


def _shift_target(rng, ctx, group: str, trees: dict, A: str, nb) -> tuple:
    """``(target tree, held trees)`` of a shift: a held tree (weight 3) or one of the first 6 new trees (weight 0.6), the target being
    ``None`` when no tree is allowed. New trees are not offered when the build already holds the most trees of its kind."""
    acc = legal.tree_access(nb, ctx.access, ctx.data)
    allowed = set(acc["destiny"] if group == "destinies" else acc["class"] + acc["universal"] + acc["racial"])
    held = [t for t in sorted(trees) if t != A and t in allowed]
    new = [t for t in sorted(allowed) if t not in trees and catalog.access_ok("tree", t, ctx.intent)]
    if group == "enhancements":
        n_cu = len([t for t in trees if ctx.kind(t) in ("class", "universal")])
        if n_cu >= 6:
            new = []
    else:
        if len(trees) >= 3:
            new = []
    targets = [(t, 3.0) for t in held] + [(t, 0.6) for t in new[:6]]
    B = _pick(rng, [t for t, _w in targets], [w for _t, w in targets])
    return B, held


def _shift_spend(rng, ctx, op: str, group: str, trees: dict, nb, B: str, taken: int, held: list):
    """Second half of a shift: spend the ``taken`` AP in the target ``B`` (a new tree from a template, or the best purchases of a held tree
    and then of the other held trees). Returns ``(build, bought_names, origin)``, or ``None`` when nothing was bought."""
    if B not in trees:
        wishes, origin, _tpl = _template_for(ctx, rng, B, nb)
        nb2, res2, _added = _rebuild_with_feats(nb, B, wishes, ctx, taken)
        if res2["spent"] <= 0:
            return None
        held_b = []                                        # the rebuild may skip wishes: the record names only the elements the tree holds now
        for x in _tree_entries(nb2, B, ctx):
            if x["internal"] not in held_b:
                held_b.append(x["internal"])
        bought_names = [(n, []) for n in held_b]
        nb = nb2
    else:
        before_b = _tree_ap(_tree_entries(nb, B, ctx))
        nb, bought_names = _buy_best(nb, B, group, rng, ctx, taken, picks=SHIFT_PICKS)
        if not bought_names:
            return None
        left = taken - (_tree_ap(_tree_entries(nb, B, ctx)) - before_b)
        for other in held:                                 # B6: the points a shift takes are spent, in the target first and then in the other held trees
            if left <= 0:
                break
            if other == B:
                continue
            b0 = _tree_ap(_tree_entries(nb, other, ctx))
            nb, more = _buy_best(nb, other, group, rng, ctx, left, picks=SHIFT_PICKS)
            left -= _tree_ap(_tree_entries(nb, other, ctx)) - b0
        origin = _kb_origin(ctx, bought_names[0][1], op)
    return nb, bought_names, origin


def _shift(cand, rng, ctx, op: str, group: str):
    b = cand.build
    trees = _trees_of(b, group, ctx)
    took = _shift_take(cand, rng, ctx, group, trees)
    if took is None:
        return None
    A, nb, taken = took
    B, held = _shift_target(rng, ctx, group, trees, A, nb)
    if B is None:
        return None
    spent = _shift_spend(rng, ctx, op, group, trees, nb, B, taken, held)
    if spent is None:
        return None
    nb, bought_names, origin = spent
    recs = [_tree_record(ctx, A, group, _origin_of(cand, "destiny" if group == "destinies" else "tree", A) or "improvised:" + op, op,
                         _parent_ids(cand), moved_ap=taken, to=B),
            _tree_record(ctx, B, group, origin, op, _parent_ids(cand), moved_ap=taken, source=A,
                         added=[x[0] for x in bought_names])]
    return _commit(cand, nb, cand.gear, recs, ctx, op)


def op_ap_shift(cand, rng, ctx):
    """Move k (1..8) action points from the leaf-most elements of one tree into another (held or new) tree."""
    return _shift(cand, rng, ctx, "ap_shift", "enhancements")


def op_destiny_shift(cand, rng, ctx):
    """Move k destiny points leaf-first from one destiny to another."""
    return _shift(cand, rng, ctx, "destiny_shift", "destinies")


def op_item_swap(cand, rng, ctx):
    """Swap one non-core element (and the elements that need it) for a purchasable one of the same tree."""
    b = cand.build
    group = "enhancements" if rng.random() < 0.8 or not b.destinies else "destinies"
    trees = _trees_of(b, group, ctx)
    ts = [t for t in sorted(trees) if _tree_ap(trees[t]) >= 3]
    T = _pick(rng, ts, [float(_tree_ap(trees[t])) for t in ts])
    if T is None:
        return None
    entries = trees[T]
    cands = [e for e in entries if not _is_core(e["internal"]) and not _is_dup(e, ctx)]
    if not cands:
        return None
    v = cands[int(rng.random() * len(cands)) % len(cands)]
    gone = {v["internal"]} | {i for t, i in legal.dependents(T, v["internal"], ctx.data) if t == T}
    if any(_is_dup(e, ctx) for e in entries if e["internal"] in gone):
        return None
    rest = [e for e in entries if e["internal"] not in gone]
    freed = _tree_ap(entries) - _tree_ap(rest)
    base = _put_tree(b, T, rest, ctx) if rest else _drop_tree(b, T, ctx)
    nb, bought = _buy_best(base, T, group, rng, ctx, freed + max(0, _tree_cap(_drop_tree(base, T, ctx), T, ctx) - _tree_ap(rest) - freed))
    if not bought:
        return None
    names = [x[0] for x in bought]
    if v["internal"] in names and len(names) == 1:
        return None
    org = _kb_origin(ctx, bought[0][1], "item_swap")
    rec = _tree_record(ctx, T, group, org, "item_swap", _parent_ids(cand), dropped=sorted(gone), added=names)
    return _commit(cand, nb, cand.gear, [rec], ctx, "item_swap")


def _selection_rows(b, ctx) -> list:
    """``[(group, element)]`` of the held elements that offer at least two selections and may be changed."""
    rows = []
    for group in ("enhancements", "destinies"):
        for e in getattr(b, group):
            it = ctx.items(e.get("tree")).get(e.get("internal")) or {}
            if len(it.get("selections") or []) >= 2 and e.get("selection") and not e.get("unresolved") and not _is_dup(e, ctx):
                rows.append((group, e))
    return rows


def _selection_ids(ctx, T: str, group: str, e: dict, selection: str) -> list:
    """KB ids behind ``selection`` of the element ``e`` of tree ``T`` (empty when the KB pool does not offer that selection)."""
    sel_ids = (((_pool_of(ctx, T, group) or {}).get("items") or {}).get(e["internal"]) or {}).get("selections") or {}
    return list((((_pool_of(ctx, T, group) or {}).get("items") or {}).get(e["internal"]) or {}).get("ids") or []) if selection in sel_ids else []


def op_selection_swap(cand, rng, ctx):
    """Change the selection (a stat, a school, a weapon group) of one element to another the element offers."""
    b = cand.build
    rows = _selection_rows(b, ctx)
    pick = _pick(rng, rows, [1.0] * len(rows))
    if pick is None:
        return None
    group, e = pick
    T = e["tree"]
    entries = _tree_entries(b, T, ctx)
    rest = [x for x in entries if x is not e]
    base = _put_tree(b, T, rest, ctx) if rest else _drop_tree(b, T, ctx)
    opts = [r for r in legal.purchasable(base, T, access=ctx.access, data=ctx.data)
            if r["internal"] == e["internal"] and r["selection"] and r["selection"] != e["selection"]]
    if not opts:
        return None
    r = opts[int(rng.random() * len(opts)) % len(opts)]
    wishes = _wishes(rest, T, ctx) + [(e["internal"], int(e.get("ranks") or 1), r["selection"])]
    items = ctx.items(T)
    wishes.sort(key=lambda w: (_min_spent(items, w[0], w[2]), int((items.get(w[0]) or {}).get("tier") or 0), w[0]))
    nb, res = _rebuild(b, T, wishes, ctx, budget=_tree_ap(entries))
    if not any(x["internal"] == e["internal"] and x.get("selection") == r["selection"] for x in _tree_entries(nb, T, ctx)):
        return None                                    # the fill skipped the wished selection (static) and bought another: the record would misreport the child
    ids = _selection_ids(ctx, T, group, e, r["selection"])
    rec = _tree_record(ctx, T, group, _kb_origin(ctx, ids, "selection_swap"), "selection_swap", _parent_ids(cand),
                       item=e["item"], was=e["selection"], now=r["selection"])
    return _commit(cand, nb, cand.gear, [rec], ctx, "selection_swap")
