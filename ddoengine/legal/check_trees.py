"""Rules on enhancement trees, epic destinies and Reaper trees (``_check_trees`` and its row/gap helpers) and the choice-link rules
(``CHOICE_LINKS``, ``_check_choice_links``). Depends on ``rules``, ``legal_index``, ``model`` and ``check_build``."""
from __future__ import annotations

import collections
import itertools
from dataclasses import dataclass

from .rules import (
    DESTINY_DP_BASE, HEROIC_AP, LEGACY_ELEMENT_COST, MAX_CLASS_UNIVERSAL_TREES, MAX_DESTINY_TREES, MAX_RACIAL_TREES,
    MAX_REAPER_TREES, UPDATE_814_DATE
)
from .legal_index import _Report, _ap_of, _item_costs, _item_max_ranks, _item_min_spent
from .model import _Model, _describe, _grant_names
from .check_build import _loose


# --------------------------------------------------------------------------- rules: enhancements, destinies, Reaper

TREES_MEMO_MAX = 8192      # [D] entries of LegalIndex.trees_memo before it is cleared (a value is a tuple of a few hundred bytes), 2026-12-08


def _entry_verdict(m: "_Model", e: dict, tn: str, tree: dict, it: dict, total: int) -> tuple:
    """Everything :func:`_entry_rows` derives from one resolved entry and the cache: ``(findings, kind, ranks, ap_dec, ap)``.
    ``findings`` is the ordered list of ``(args, kwargs)`` handed to ``_Report.add`` (details copied on replay)."""
    found: list = []

    def add(*a, **kw):
        found.append((a, kw))

    maxr = _item_max_ranks(it, e.get("selection"))
    clamped = int(e.get("ranks") or 1)
    declared = int(e.get("declared_ranks") or clamped)
    if total is None:
        total = declared
    if total > maxr >= declared and m.mode == "strict":
        add("item.rank", "tree", e["item"], f"{e['item']}: {total} ranks summed over its duplicate entries, maximum {maxr}",
            detail={"declared": total, "max": maxr}, fix="migrate")
    if declared > maxr:
        if m.mode == "strict":
            add("item.rank", "tree", e["item"], f"{e['item']}: {declared} ranks, maximum {maxr}",
                detail={"declared": declared, "max": maxr}, fix="migrate")
        else:
            add("item.rank_legacy", "tree", e["item"], f"{e['item']}: {declared} ranks declared, maximum {maxr} "
                "(judged on the declared ranks)", severity="warning", detail={"declared": declared, "max": maxr})
    sel = e.get("selection")
    sel_names = [s["name"] for s in it.get("selections", []) or []]
    if sel and sel_names and sel not in sel_names:
        add("item.selection", "tree", e["item"], f"{e['item']}: selection {sel!r} not offered (options: {', '.join(sel_names)})",
            fix="fix_selection")
    elif sel_names and not sel:
        add("item.selection", "tree", e["item"], f"{e['item']}: no selection chosen among {', '.join(sel_names[:4])}...",
            severity="warning" if _loose(m) else None, fix="fix_selection")
    costs = _item_costs(it, sel)
    eff = min(declared, maxr) if m.mode == "strict" else declared
    return (tuple(found), tree.get("kind"), eff, _ap_of(costs, eff), _ap_of(costs, min(clamped, maxr, eff)))


def _entry_rows(m: "_Model", rep: _Report) -> list[dict]:
    """Resolve every enhancement / destiny / Reaper entry against the cache: tree, element, effective ranks and AP.

    The verdict of a resolved entry is memoised on ``LegalIndex.trees_memo`` (engine loop 42), keyed on every field it reads (mode, tree,
    element, selection, name, ranks, declared ranks, summed ranks) and checked against the tree and element objects of the index;
    a hit replays the stored findings through ``rep.add`` in the same order and builds a fresh row."""
    D, idx, b = m.D, m.idx, m.b
    memo = idx.trees_memo
    mode = m.mode
    trees, by_tree = D.trees, idx.items_by_tree
    ents = []
    # the same element listed twice counts once with the sum of its ranks (F9); the Build loader merges them, a Build object may not
    agg: dict = {}
    for section, lst in (("enhancements", b.enhancements), ("destinies", b.destinies), ("reaper", b.reaper)):
        for e in lst or []:
            get = e.get
            tn, inn, sel, rk, dk, unres = (get("tree"), get("internal"), get("selection"), get("ranks"), get("declared_ranks"),
                                           get("unresolved"))
            ents.append((section, e, tn, inn, sel, rk, dk, unres))
            if not unres:
                k = (tn, inn)       # per element, summed over its selections: one element cannot be held under two selections
                agg[k] = agg.get(k, 0) + int(dk or rk or 1)
    rows = []
    for section, e, tn, inn, sel, rk, dk, unres in ents:
        if unres:
            rep.add("item.unknown", "tree", e.get("item"), f"element {e.get('tree')!r} / {e.get('item')!r} not found in the cache",
                    detail={"tree": e.get("tree"), "item": e.get("item")})
            continue
        tree = trees.get(tn)
        if tree is None:
            rep.add("tree.unknown", "tree", tn, f"tree {tn!r} not found in the cache")
            continue
        items = by_tree.get(tn)
        it = items.get(inn) if items else None
        if it is None:
            rep.add("item.unknown", "tree", e.get("item"), f"element {e.get('item')!r} is not in tree {tn}")
            continue
        total = agg.get((tn, inn))
        name = e.get("item")
        verdict = None
        if memo is not None:
            try:
                key = (mode, tn, inn, sel, name, rk, dk, total)
                hit = memo.get(key)
            except TypeError:               # an unhashable field: judged from scratch
                key = hit = None
            if hit is not None and hit[0] is tree and hit[1] is it:
                verdict = hit[2]
            elif key is not None:
                verdict = _entry_verdict(m, e, tn, tree, it, total)
                if len(memo) >= TREES_MEMO_MAX:
                    memo.clear()
                memo[key] = (tree, it, verdict)
        if verdict is None:
            verdict = _entry_verdict(m, e, tn, tree, it, total)
        found, kind, eff, ap_dec, ap = verdict
        for a, kw in found:
            d = kw.get("detail")
            rep.add(*a, **(kw if d is None else {**kw, "detail": dict(d)}))
        rows.append({"section": section, "tree": tn, "kind": kind, "item": it, "internal": it["internal"],
                     "selection": sel, "name": e["item"], "ranks": eff, "ap_dec": ap_dec,
                     "ap": ap, "tier": it.get("tier", 0), "e": e})
    return rows


_STATIC_UID = itertools.count()
# Requirement types whose verdict reads only the evaluation level and the class / base class levels of the context (``effects._r_level``,
# ``_r_class``, ``_r_base_class``); the others (feats, abilities, stances, gear...) read more of it.
_LEVEL_TYPES = frozenset(("Level", "SpecificLevel", "Class", "ClassMinLevel", "BaseClass", "BaseClassMinLevel"))


def _block_plan(blk: dict, from_sel: bool) -> tuple:
    """``(block, from_selection, mode, level_reqs, rest)`` of a non-empty requirement block. ``mode`` 1: every requirement is a level /
    class-level one (``level_reqs``); 2: only ``all`` requirements, level ones (``level_reqs``) plus Enhancement / Exclusive ones
    (``rest``, in order); 0: anything else, judged by ``_Model.unmet`` alone."""
    if not blk.get("one_of") and not blk.get("none_of"):
        allr = tuple(blk.get("all") or ())
        lv = tuple(r for r in allr if r.get("type") in _LEVEL_TYPES)
        rest = tuple(r for r in allr if r.get("type") not in _LEVEL_TYPES)
        if lv and not rest:
            return (blk, from_sel, 1, lv, ())
        if lv and all(r.get("type") in ("Enhancement", "Exclusive") for r in rest):
            return (blk, from_sel, 2, lv, rest)
    return (blk, from_sel, 0, (), ())


def _item_static(m: "_Model", tn: str, it: dict, sel) -> tuple:
    """``(it, grants, blocks, uid)`` of an element and its selection: the feats its ``GrantFeat`` effects name that the cache knows, its
    non-empty requirement blocks as :func:`_block_plan` tuples and a number never reused. Memoised on ``LegalIndex.trees_memo`` under (tree, element, selection);
    an entry is trusted only while it holds the same element object."""
    memo = m.idx.trees_memo
    key = None
    if memo is not None:
        try:
            key = ("static", tn, it["internal"], sel)
            hit = memo.get(key)
        except TypeError:
            key = hit = None
        if hit is not None and hit[0] is it:
            return hit
    D = m.D
    own = it.get("requirements")
    blocks = [(own, False)]
    if sel:
        blocks += [(s.get("requirements"), s.get("requirements") is not own) for s in it.get("selections", []) or [] if s.get("name") == sel]
    st = (it, tuple(n for n in _grant_names(it, sel) if n in D.feats), tuple(_block_plan(blk, f) for blk, f in blocks if blk),
          next(_STATIC_UID))
    if key is not None:
        if len(memo) >= TREES_MEMO_MAX:
            memo.clear()
        memo[key] = st
    return st


def _enh_gap(m: "_Model", um: list, tn: str, rows: list, unres_trees: set) -> str:
    """Reason an unmet Enhancement prerequisite is a data gap rather than an illegal purchase ('' = a real violation).

    (a) the prerequisite is owned but the build text did not name its selection (loader gap, warned as ``item.selection``);
    (b) the prerequisite has the display name of an element the build owns (the loader maps duplicated display names to one
    InternalName, trap L5-2); (c) the tree holds elements the cache no longer knows, so the prerequisite may be one of them.
    """
    owned_names = {(r["tree"], r["name"]) for r in rows}
    sels: dict = collections.defaultdict(list)
    for r in rows:
        sels[r["internal"]].append(r["selection"])
    reasons = []
    for kind, r in um:
        group = [r] if kind == "all" else (r if kind == "one_of" else None)
        if group is None or any(x["type"] != "Enhancement" for x in group):
            return ""
        why = ""
        for x in group:
            item = x.get("item") or [None]
            tgt = m.idx.item_by_internal.get(item[0])
            if len(item) > 1 and item[0] in sels and None in sels[item[0]]:
                why = "selection not read from the build text: data gap"
            elif tgt and (tgt[0], tgt[1]["name"]) in owned_names and item[0] not in sels:
                why = "display-name collision: data gap"
        if not why and tn in unres_trees:
            why = "the tree has elements the cache no longer knows: data gap"
        if not why:
            return ""
        reasons.append(why)
    return reasons[0] if reasons else ""


def _edited_before(build, date: str) -> bool:
    """True when the build carries an ISO edit (or creation) date strictly before ``date``; a build without a date is never old."""
    raw = getattr(build, "raw", None) or {}
    stamp = str(raw.get("edited") or raw.get("created") or "")[:10]
    return bool(stamp) and stamp < date


@dataclass
class _TreeScan:
    """What the per-tree and per-element checks of :func:`_check_trees` share: the model, the report, the feat context, the owned
    enhancement ranks, the trees with unresolved elements and the Tier 5 / Exclusive accumulators."""
    m: "_Model"
    rep: _Report
    ctx: object
    base_final: dict
    grants_total: collections.Counter
    owned_enh: dict
    unres_trees: set
    tier5: dict
    excl: dict
    lvl_pass: set | None = None      # (element uid, block) keys whose level / class-level requirements hold for this build's levels


def _tree_feat_context(m: "_Model", rows: list, owned_feats: dict):
    """Feats held at the final level plus what the elements grant. Fills ``r["grants"]`` of every row.
    Returns ``(base_final, final, grants_total, ctx)``."""
    D = m.D
    base_final = m.owned_at(m.level, owned_feats)
    final = dict(base_final)
    grants_total: collections.Counter = collections.Counter()
    for r in rows:
        r["grants"] = list(_item_static(m, r["tree"], r["item"], r["selection"])[1])
        grants_total.update(r["grants"])
    for name in grants_total:
        final[name] = max(final.get(name, 0), 1)
    # unlock feats named by gated trees are granted by Access.unlocked_trees (None = all), not by the build
    ctx = m.ctx(m.level, final)
    return base_final, final, grants_total, ctx


def _level_passed(m: "_Model", ctx) -> "set | None":
    """The set of (element uid, block) keys judged to meet their level / class-level requirements for the levels of ``ctx``
    (evaluation level, class levels, base class levels: all those requirements read), shared by every check of the same split.
    None when the memo is off or the levels do not hash."""
    memo = m.idx.trees_memo
    if memo is None:
        return None
    try:
        key = ("levels", ctx.level, tuple(ctx.class_levels.items()), tuple(ctx.base_class_levels.items()))
        got = memo.get(key)
    except TypeError:
        return None
    if got is None:
        if len(memo) >= TREES_MEMO_MAX:
            memo.clear()
        got = memo[key] = set()
    return got


def _owned_enhancement_ranks(rows: list) -> dict:
    """``{internal: {selection: ranks, None: total ranks}}`` over the entry rows."""
    owned_enh: dict = collections.defaultdict(dict)
    for r in rows:
        d = owned_enh[r["internal"]]
        d[r["selection"]] = d.get(r["selection"], 0) + r["ranks"]
        if r["selection"] is not None:      # None already holds the total when there is no selection
            d[None] = d.get(None, 0) + r["ranks"]
    return owned_enh


def _check_tree_access(scan: _TreeScan, tn: str, kind: str) -> None:
    """``tree.legacy`` and ``tree.access`` of one tree."""
    m, rep, D = scan.m, scan.rep, scan.m.D
    flags = m.idx.tree_access_flags.get(tn, {})
    if flags.get("legacy"):
        rep.add("tree.legacy", "tree", tn, f"tree {tn} is a legacy version, replaced in the current game", fix="migrate")
    # access
    if flags.get("gated"):
        if m.acc.unlocked_trees is not None and tn not in m.acc.unlocked_trees:
            rep.add("tree.access", "tree", tn, f"tree {tn} is not unlocked", fix="drop_tree")
    elif kind != "reaper":
        um = m.unmet(D.trees[tn].get("requirements"), scan.ctx, scan.owned_enh)
        if um:
            rep.add("tree.access", "tree", tn, f"tree {tn}: {_describe(um)}", detail={"tree": tn}, fix="drop_tree")


def _tree_ap_ledger(scan: _TreeScan, tn: str, kind: str, rs: list, spent: collections.Counter) -> dict:
    """AP spent per ``min_spent`` threshold in one tree (``by_min``); adds the tree's AP to ``spent[kind]`` and warns
    ``item.cost_legacy`` for the elements whose cost Update 81.4 lowered on a build edited before it."""
    m, rep = scan.m, scan.rep
    by_min = collections.defaultdict(int)
    pre814 = m.acc.mode != "strict" and _edited_before(m.b, UPDATE_814_DATE)
    for r in rs:
        extra = 0
        old_cost = LEGACY_ELEMENT_COST.get((tn, r["internal"])) if pre814 else None
        if old_cost is not None:
            new_cost = _item_costs(r["item"], None)[0]
            extra = max(0, old_cost - new_cost) * int(r["ranks"])
            if extra:
                rep.add("item.cost_legacy", "tree", f"{tn}/{r['name']}",
                        f"{r['name']} cost {old_cost} AP before Update 81.4 ({new_cost} now): the build was last edited "
                        f"before {UPDATE_814_DATE}, the {extra} AP are counted for min_spent", severity="warning",
                        detail={"tree": tn, "old_cost": old_cost, "cost": new_cost})
        by_min[_item_min_spent(r["item"], r["selection"])] += r["ap_dec"] + extra
        spent[kind] += r["ap"]
    return by_min


def _check_item_min_spent(scan: _TreeScan, tn: str, r: dict, by_min: dict, core_only: bool) -> None:
    """``item.min_spent`` of one element."""
    it = r["item"]
    ms = _item_min_spent(it, r["selection"])
    if ms and sum(a for mm, a in by_min.items() if mm < ms) < ms:
        gap = tn in scan.unres_trees
        scan.rep.add("item.min_spent", "tree", f"{tn}/{r['name']}",
                     f"{r['name']} needs {ms} AP spent in {tn} before it; {sum(a for mm, a in by_min.items() if mm < ms)} are"
                     + (" (the tree has elements the cache no longer knows: AP undercounted)" if gap else "")
                     + (" (only core abilities are listed for this tree: the listing is incomplete, a core cannot be owned "
                        "without the AP that unlock it)" if core_only else ""),
                     severity="warning" if (gap or core_only) else None,
                     detail={"tree": tn, "min_spent": ms, "unresolved_in_tree": gap, "core_only": core_only}, fix="fill_tree")


def _check_item_requirements(scan: _TreeScan, tn: str, rs: list, r: dict) -> None:
    """``item.req`` of one element and the Exclusive groups its requirement blocks name (collected in ``scan.excl``)."""
    m, rep, ctx = scan.m, scan.rep, scan.ctx
    it = r["item"]
    st = _item_static(m, tn, it, r["selection"])
    blocks = st[2]
    if not blocks:                   # no requirement block: nothing to judge, nothing to collect
        return
    rctx = ctx
    if r["grants"]:                  # an element must not be refused for the feat it grants itself
        own = collections.Counter(r["grants"])
        eff = dict(scan.base_final)
        for n, c in scan.grants_total.items():
            if c - own.get(n, 0) > 0:
                eff[n] = max(eff.get(n, 0), 1)
        rctx = m.ctx(m.level, eff)
    passed, owned_enh = scan.lvl_pass, scan.owned_enh
    for j, (blk, from_sel, mode, lv, rest) in enumerate(blocks):
        if passed is None or not mode:
            um = m.unmet(blk, rctx, owned_enh)
        elif (st[3], j) in passed:       # the level part holds: only the Enhancement / Exclusive requirements are left to judge
            um = [("all", q) for q in rest if not m.req_ok(q, rctx, owned_enh)]
        else:
            um = m.unmet(blk, rctx, owned_enh)
            if not um or all(m.req_ok(q, rctx, owned_enh) for q in lv):
                passed.add((st[3], j))
        if um:
            why = _enh_gap(m, um, tn, rs, scan.unres_trees)
            rep.add("item.req", "tree", f"{tn}/{r['name']}", f"{r['name']}: {_describe(um)}" + (f" ({why})" if why else ""),
                    severity="warning" if why else None, detail={"tree": tn, "internal": r["internal"], "gap": why},
                    fix="fill_tree")
        for q in blk.get("all", []):
            if q["type"] == "Exclusive" and len(q["item"]) > 1:
                scan.excl[q["item"][1]].add(r["internal"] + (">" + r["selection"] if from_sel else ""))


def _check_tree_elements(scan: _TreeScan, tn: str, kind: str, rs: list, by_min: dict) -> None:
    """Per element of one tree: Tier 5 bookkeeping, ``item.min_spent`` and ``item.req``."""
    core_only = scan.m.acc.mode != "strict" and all(r["item"].get("tier", 0) == 0 for r in rs)
    below: dict = {}                 # min_spent -> AP spent in this tree below that threshold
    for r in rs:
        it = r["item"]
        if it.get("tier") == 5 and kind != "reaper":
            scan.tier5["destiny" if kind == "destiny" else "heroic"].add(tn)
        ms = _item_min_spent(it, r["selection"])
        if ms:
            have = below.get(ms)
            if have is None:
                have = below[ms] = sum(a for mm, a in by_min.items() if mm < ms)
            if have < ms:
                _check_item_min_spent(scan, tn, r, by_min, core_only)
        _check_item_requirements(scan, tn, rs, r)


def _report_exclusive_groups(rep: _Report, excl: dict) -> None:
    """``item.exclusive``: an exclusive group with more than one member."""
    for g, members in excl.items():
        if len(members) > 1:
            rep.add("item.exclusive", "tree", g, f"exclusive group {g!r} has {len(members)} members: {', '.join(sorted(members))}",
                    detail={"group": g, "members": sorted(members)}, fix="fill_tree")


def _report_tier5(rep: _Report, tier5: dict) -> None:
    """``tree.tier5``: Tier 5 enhancements in more than one heroic (or destiny) tree."""
    for scope, ts in tier5.items():
        if len(ts) > 1:
            rep.add("tree.tier5", "tree", scope, f"Tier 5 enhancements in {len(ts)} {scope} trees ({', '.join(sorted(ts))}): at most one",
                    detail={"trees": sorted(ts)}, fix="drop_tree")


def _check_tree_counts(rep: _Report, kinds: dict) -> tuple:
    """``tree.count_*`` and ``reaper.trees``. Returns ``(n_class_universal, n_racial, n_destiny)``."""
    n_cu = sum(1 for tn, k in kinds.items() if k in ("class", "universal"))
    n_rac = sum(1 for k in kinds.values() if k == "racial")
    n_des = sum(1 for k in kinds.values() if k == "destiny")
    n_rea = sum(1 for k in kinds.values() if k == "reaper")
    if n_cu > MAX_CLASS_UNIVERSAL_TREES:
        rep.add("tree.count_class_universal", "tree", "trees", f"{n_cu} class/universal trees, at most {MAX_CLASS_UNIVERSAL_TREES}",
                detail={"trees": sorted(tn for tn, k in kinds.items() if k in ("class", "universal"))}, fix="drop_tree")
    if n_rac > MAX_RACIAL_TREES:
        rep.add("tree.count_racial", "tree", "trees", f"{n_rac} racial trees, at most {MAX_RACIAL_TREES}", fix="drop_tree")
    if n_des > MAX_DESTINY_TREES:
        rep.add("tree.count_destiny", "tree", "trees", f"{n_des} destiny trees, at most {MAX_DESTINY_TREES}", fix="drop_tree")
    if n_rea > MAX_REAPER_TREES:
        rep.add("reaper.trees", "reaper", "trees", f"{n_rea} Reaper trees, at most {MAX_REAPER_TREES}", fix="drop_tree")
    return n_cu, n_rac, n_des


def _check_dp_builder(m: "_Model", rep: _Report, spent: int, level: int) -> int:
    """``dp.budget`` by DDO Builder's own formula (``access.builder_dp_budget``, evidence E): the message says the level and how the total is made.
    When the build does not declare an input the formula needs (not a ``.DDOBuild``), the figure is a lower bound and an overrun is a warning."""
    from .access import builder_dp_budget
    b = builder_dp_budget(m.b, level, m.D)
    avail = b["total"]
    if spent > avail:
        lv = b["level"]
        parts = [f"level {level}: {lv['epic']} epic" + (f" + {lv['legendary']} legendary" if lv["legendary"] else "") + " level points"]
        if b["tome"]:
            parts.append(f"{b['tome']} from Tome of Destiny")
        if b["epic_dp"]:
            parts.append(f"{b['epic_dp']} from {b['epic_lives']} Epic past lives")
        if b["fate_dp"]:
            parts.append(f"{b['fate_dp']} from {b['fate_points']} Fate Points")
        text = f"{spent} destiny points spent, {avail} available ({' + '.join(parts)}, DDO Builder's formula)"
        unk = b["unknown"]
        if unk:
            text += f"; not declared, so not counted: {', '.join(unk)}"
        rep.add("dp.budget", "dest", "dp", text, severity="warning" if unk else None,
                detail={"spent": spent, "avail": avail, "rule": "builder", "parts": {k: v for k, v in b.items() if k != "unknown"}, "unknown": unk},
                fix="fill_tree")
    return avail


def _check_tree_budgets(m: "_Model", rep: _Report, spent: collections.Counter) -> tuple:
    """``ap.budget``, ``dp.budget`` and ``reaper.budget``. Returns ``(ap_used, uni_over, rac_over, dp_avail)``."""
    inp, acc = m.inp, m.acc
    soft = m.mode == "lenient" and bool(inp.undeclared & {"racial_ap", "universal_ap", "past_lives", "destiny_points"})
    sev = "warning" if soft else None
    cls_ap, uni_ap, rac_ap = spent["class"], spent["universal"], spent["racial"]
    uni_over = max(0, uni_ap - inp.universal)
    rac_over = max(0, rac_ap - inp.racial_total)
    used = cls_ap + uni_over + rac_over
    at_level = getattr(m, "at_level", None)
    heroic_avail = HEROIC_AP if at_level is None else 4 * min(int(at_level), 20)       # [M] 4 AP per heroic level, cap 20 levels, round 6 W-F, 2026-11-13
    if used > heroic_avail:
        rep.add("ap.budget", "tree", "ap", f"{used} AP needed from the heroic pool of {heroic_avail} "
                f"(class {cls_ap}, universal {uni_ap} with {inp.universal} tome AP, racial {rac_ap} with {inp.racial_total} racial AP)",
                severity=sev, detail={"class": cls_ap, "universal": uni_ap, "racial": rac_ap, "U": inp.universal, "R": inp.racial_total},
                fix="fill_tree")
    dp = spent["destiny"]
    if acc.dp_rule == "builder" and at_level is not None:
        dp_avail = _check_dp_builder(m, rep, dp, int(at_level))
    else:
        dp_avail = DESTINY_DP_BASE + inp.dp_bonus
        if at_level is not None:
            from .. import leveling_snapshot as _ls          # lazy: the leveling modules import legal
            dp_avail = _ls.dp_available(int(at_level), dp_avail)
        if dp > dp_avail:
            rep.add("dp.budget", "dest", "dp", f"{dp} destiny points spent, {dp_avail} available (76 + {inp.dp_bonus})"
                    + (f" at level {at_level}" if at_level is not None and int(at_level) != 36 else ""),
                    severity=sev, detail={"spent": dp, "avail": dp_avail}, fix="fill_tree")
    rp = spent["reaper"]
    if rp > acc.reaper_points:
        rep.add("reaper.budget", "reaper", "reaper", f"{rp} Reaper points spent, {acc.reaper_points} declared",
                severity="warning" if _loose(m) else None, detail={"spent": rp, "avail": acc.reaper_points})
    return used, uni_over, rac_over, dp_avail


def _check_trees(m: "_Model", rep: _Report, owned_feats: dict) -> dict:
    """Tree access, element requirements, thresholds, exclusives, tier 5, tree counts and AP / DP budgets."""
    D = m.D
    rows = _entry_rows(m, rep)
    unres_trees = {e.get("tree") for lst in (m.b.enhancements, m.b.destinies, m.b.reaper) for e in lst or [] if e.get("unresolved")}
    base_final, final, grants_total, ctx = _tree_feat_context(m, rows, owned_feats)
    trees: dict = collections.defaultdict(list)
    for r in rows:
        trees[r["tree"]].append(r)
    kinds = {tn: D.trees[tn].get("kind") for tn in trees}
    spent = collections.Counter()
    tier5: dict = collections.defaultdict(set)
    scan = _TreeScan(m, rep, ctx, base_final, grants_total, _owned_enhancement_ranks(rows), unres_trees, tier5,
                     collections.defaultdict(set), _level_passed(m, ctx))
    for tn, rs in trees.items():
        kind = kinds[tn]
        _check_tree_access(scan, tn, kind)
        by_min = _tree_ap_ledger(scan, tn, kind, rs, spent)
        _check_tree_elements(scan, tn, kind, rs, by_min)
    _check_choice_links(rows, rep)
    _report_exclusive_groups(rep, scan.excl)
    _report_tier5(rep, tier5)
    n_cu, n_rac, n_des = _check_tree_counts(rep, kinds)
    used, uni_over, rac_over, dp_avail = _check_tree_budgets(m, rep, spent)
    return {"rows": rows, "spent": dict(spent), "ap_used": used, "uni_over": uni_over, "rac_over": rac_over, "dp_avail": dp_avail,
            "counts": {"class_universal": n_cu, "racial": n_rac, "destiny": n_des},
            "tier5_heroic": sorted(tier5.get("heroic", ())), "tier5_destiny": sorted(tier5.get("destiny", ())),
            "final_feats": final}


# --------------------------------------------------------------------------- choice links, thresholds, engine-dead feats (round 3)

# Enhancement elements whose selection is tied to another element's selection. [E] descriptions of the cache trees (Human.tree.xml:
# "(You may not select the same ability score as Human Adaptability.)", Pale Master "Pick a different ability", Nature's Protector
# "Choose a different stance to that chosen in tier1", Dwarf / Duergar / Mindcleaver "Choose the same Training from Dwarven Weapon
# Training, Tier N"); the table is verified against the cache by tests (``ChoiceLinkTests``). 2026-11-07
# (tree, element, [elements it is tied to], mode); mode "differ" = another selection than every tied element, "same" = the same selection.
CHOICE_LINKS = (
    ("Human", "HumanCore4", ("HumanCore2",), "differ"),
    ("Purple Dragon Knight", "PDKCore4", ("PDKCore2",), "differ"),
    ("Pale Master", "PMCore4", ("PMCore3",), "differ"),
    ("Pale Master", "PMCore5", ("PMCore3", "PMCore4"), "differ"),
    ("Nature's Protector", "NPImprovedNaturesDefenseII", ("NPImprovedNaturesDefenseI",), "differ"),
    ("Nature's Protector", "NPGreaterNaturesDefenseII", ("NPGreaterNaturesDefenseI",), "differ"),
) + tuple((tree, f"{pre}{n}", (f"{pre}{p}",), "same")
          for tree, pre in (("Dwarf", "DwarfDwarvenWeaponTraining"), ("Duergar", "DuergarDwarvenWeaponTraining"),
                            ("Duergar Mindcleaver", "MindcleaverDwarvenWeaponTraining"))
          for n, p in (("II", "I"), ("III", "II"), ("IV", "III")))


_LINK_FWD: dict = {}
_LINK_REV: dict = {}
for _t, _inn, _refs, _mode in CHOICE_LINKS:
    _LINK_FWD.setdefault((_t, _inn), []).append((_refs, _mode))
    for _r in _refs:
        _LINK_REV.setdefault((_t, _r), []).append((_inn, _mode))


def _link_conflict(tree: str, inn: str, sel, lookup) -> bool:
    """True when taking ``sel`` on ``inn`` would break a :data:`CHOICE_LINKS` rule against what ``lookup(internal)`` says is held
    (``(ranks, selection)`` or None). Both directions: the element itself and the elements tied to it."""
    if not sel:
        return False
    for refs, mode in _LINK_FWD.get((tree, inn), ()):
        for r in refs:
            have = lookup(r)
            if have and have[1] and ((mode == "differ" and have[1] == sel) or (mode == "same" and have[1] != sel)):
                return True
    for other, mode in _LINK_REV.get((tree, inn), ()):
        have = lookup(other)
        if have and have[1] and ((mode == "differ" and have[1] == sel) or (mode == "same" and have[1] != sel)):
            return True
    return False


def _check_choice_links(rows: list, rep: "_Report") -> None:
    """``item.choice_link``: Greater Adaptability on the same ability as Adaptability, a Weapon Training of another family than the
    previous tier, and the other links of :data:`CHOICE_LINKS` (round 3 finding: a Human took +1 Intelligence twice)."""
    held = {(r["tree"], r["internal"]): r["selection"] for r in rows}
    for tree, inn, refs, mode in CHOICE_LINKS:
        sel = held.get((tree, inn))
        if sel is None:
            continue
        for ref in refs:
            other = held.get((tree, ref))
            if other is None:
                continue
            if (mode == "differ" and other == sel) or (mode == "same" and other != sel):
                rep.add("item.choice_link", "tree", f"{tree}/{inn}",
                        f"{tree}: {inn} takes {sel!r} but {ref} took {other!r}; the element must pick "
                        + ("another choice than" if mode == "differ" else "the same choice as") + " it",
                        detail={"tree": tree, "internal": inn, "selection": sel, "tied_to": ref, "tied_selection": other, "mode": mode},
                        fix="reselect")
