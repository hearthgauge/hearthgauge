"""Constructive primitives for enhancement trees (``tree_access``, ``purchasable``, ``fill_tree``, ``element_closure``, ``dependents``,
``taken_elsewhere``) and ``migrate`` (clamp ranks, re-spend freed AP). Depends on the rule, model and ``feat_ops`` modules."""
from __future__ import annotations

import collections
import copy

from .. import cache
from .rules import TREE_KINDS
from .legal_index import _Report, _ap_of, _feat, _item_costs, _item_max_ranks, _item_min_spent, index
from .access import Access
from .model import _Model
from .check_build import fit_skills
from .check_trees import _link_conflict
from .feat_ops import apply_access


# --------------------------------------------------------------------------- constructive primitives: trees

def _entries_of(build) -> list:
    return [e for e in list(build.enhancements or []) + list(build.destinies or []) + list(build.reaper or [])
            if not e.get("unresolved")]


def tree_access(build, access=None, data=None) -> dict:
    """Trees whose requirements hold for the build: ``{"class": [...], "racial": [...], "universal": [...], "destiny": [...]}``.
    Universal and destiny trees follow ``access.unlocked_trees`` (None = all); legacy and Reaper trees are never offered."""
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    m = _Model(build, D, acc, _Report(acc.mode))
    final = m.owned_at(m.level, collections.Counter(f["name"] for f in build.feats or [] if f.get("name") in D.feats))
    ctx = m.ctx(m.level, final)
    owned_enh: dict = collections.defaultdict(dict)
    for e in _entries_of(build):
        d = owned_enh[e.get("internal")]
        d[e.get("selection")] = d.get(e.get("selection"), 0) + int(e.get("ranks") or 1)
        if e.get("selection") is not None:
            d[None] = d.get(None, 0) + int(e.get("ranks") or 1)
    out = {k: [] for k in TREE_KINDS}
    for tn, t in sorted(D.trees.items()):
        kind = t.get("kind")
        flags = m.idx.tree_access_flags.get(tn, {})
        if kind not in out or flags.get("legacy"):
            continue
        if flags.get("gated"):
            if acc.unlocked_trees is None or tn in acc.unlocked_trees:
                out[kind].append(tn)
        elif not m.unmet(t.get("requirements"), ctx, owned_enh):
            out[kind].append(tn)
    return out


def dependents(tree, internal, data=None) -> list[tuple]:
    """Reverse closure of the Enhancement chain: ``[(tree, internal)]`` of every element that (transitively) needs ``internal``."""
    D = data if data is not None else cache.load()
    idx = index(D)
    seen, order, stack = {internal}, [], [internal]
    while stack:
        cur = stack.pop()
        for tn, inn in idx.item_dependents.get(cur, ()):
            if inn not in seen:
                seen.add(inn)
                order.append((tn, inn))
                stack.append(inn)
    return order


def _exclusive_groups(it: dict, selection=None) -> list[str]:
    out = [q["item"][1] for q in (it.get("requirements") or {}).get("all", []) if q["type"] == "Exclusive" and len(q["item"]) > 1]
    for s in it.get("selections", []) or []:
        if s.get("name") == selection:
            out += [q["item"][1] for q in (s.get("requirements") or {}).get("all", [])
                    if q["type"] == "Exclusive" and len(q["item"]) > 1]
    return out


def element_closure(tree, internal, selection=None, ranks=1, data=None) -> dict:
    """What buying an element needs: ``{"requires": [internal...] (prerequisite chain, deepest first), "min_spent": int (largest in
    the chain), "exclusive": [groups], "static_reqs": [Req] (non-Enhancement requirements of the chain)}``."""
    D = data if data is not None else cache.load()
    idx = index(D)
    items = idx.items_by_tree.get(tree, {})
    requires: list[str] = []
    static: list[dict] = []
    groups: list[str] = []
    seen: set = set()
    min_spent = 0

    def visit(inn: str, sel, depth: int) -> None:
        nonlocal min_spent
        if inn in seen or depth > 20:
            return
        seen.add(inn)
        it = items.get(inn) or (idx.item_by_internal.get(inn) or (None, None))[1]
        if not it:
            return
        blocks = [it.get("requirements")] + [s.get("requirements") for s in it.get("selections", []) or [] if s.get("name") == sel]
        for blk in blocks:
            for r in (blk or {}).get("all", []):
                if r["type"] == "Enhancement" and r.get("item"):
                    visit(r["item"][0], r["item"][1] if len(r["item"]) > 1 else None, depth + 1)
                elif r["type"] != "Exclusive":
                    static.append(r)
            for g in (blk or {}).get("one_of", []):
                enh = [r for r in g if r["type"] == "Enhancement"]
                if enh and len(enh) == len(g):
                    visit(enh[0]["item"][0], None, depth + 1)
                else:
                    static.append({"type": "OneOf", "item": [], "value": None, "group": g})
        groups.extend(_exclusive_groups(it, sel))
        min_spent = max(min_spent, _item_min_spent(it, sel))
        if inn != internal:
            requires.append(inn)

    visit(internal, selection, 0)
    return {"requires": requires, "min_spent": min_spent, "exclusive": sorted(set(groups)), "static_reqs": static}


def _tree_spent(rows: list) -> int:
    return sum(r["ap"] for r in rows)


def _scan_owned_entries(D, idx, tree: str, entries: list) -> tuple:
    """One pass over the build's enhancement entries for :func:`purchasable`: ``(owned_enh, own_rank, mine, groups,
    tier5_elsewhere)`` = ranks per internal and selection, ranks per ``(tree, internal)``, the AP rows of ``tree`` itself, the Exclusive
    groups held anywhere and whether a Tier 5 element of the same scope is owned in another tree."""
    owned_enh: dict = collections.defaultdict(dict)
    own_rank: dict = collections.defaultdict(int)
    mine, groups, tier5_elsewhere = [], set(), False
    for e in entries:
        d = owned_enh[e.get("internal")]
        d[e.get("selection")] = d.get(e.get("selection"), 0) + int(e.get("ranks") or 1)
        if e.get("selection") is not None:
            d[None] = d.get(None, 0) + int(e.get("ranks") or 1)
        own_rank[(e.get("tree"), e.get("internal"))] += int(e.get("ranks") or 1)
        it = idx.items_by_tree.get(e.get("tree"), {}).get(e.get("internal"))
        if it:
            groups.update(_exclusive_groups(it, e.get("selection")))
            if e.get("tree") == tree:
                mine.append({"ap": int(e.get("ap") or _ap_of(_item_costs(it, e.get("selection")), int(e.get("ranks") or 1)))})
            elif it.get("tier") == 5 and (D.trees.get(e.get("tree")) or {}).get("kind") != "reaper":
                same_scope = (D.trees.get(e.get("tree")) or {}).get("kind") == "destiny"
                tier5_elsewhere = tier5_elsewhere or same_scope == ((D.trees.get(tree) or {}).get("kind") == "destiny")
    return owned_enh, own_rank, mine, groups, tier5_elsewhere


def _purchasable_choices(m: "_Model", entries: list, tree: str, inn: str, it: dict, have: int, ctx, owned_enh: dict,
                         groups: set, spent: int = 0) -> list[dict]:
    """The buyable ``(selection)`` variants of one element that already passed the element-level rank, ``min_spent``, Tier 5 and
    requirement filters; a selection with its own ``ranks`` or ``min_spent`` is judged on those (``spent``: AP held in the tree)."""
    sels = [s for s in it.get("selections", []) or []]
    options = [None] if not sels else [s["name"] for s in sels if not m.unmet(s.get("requirements"), ctx, owned_enh)]
    out = []
    for sel in options:
        if have >= _item_max_ranks(it, sel) or _item_min_spent(it, sel) > spent:
            continue
        if have and sels:
            chosen = {e.get("selection") for e in entries if e.get("tree") == tree and e.get("internal") == inn}
            if sel not in chosen:
                continue
        if any(g in groups for g in _exclusive_groups(it, sel)) and not have:
            continue
        out.append({"tree": tree, "internal": inn, "selection": sel, "next_rank": have + 1,
                    "cost": int(_item_costs(it, sel)[min(have, len(_item_costs(it, sel)) - 1)])})
    return out


def purchasable(build, tree, *, access=None, data=None) -> list[dict]:
    """Elements of ``tree`` that can be bought now: ``[{"tree","internal","selection","next_rank","cost"}]``."""
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    m = _Model(build, D, acc, _Report(acc.mode))
    idx = m.idx
    items = idx.items_by_tree.get(tree, {})
    final = m.owned_at(m.level, collections.Counter(f["name"] for f in build.feats or [] if f.get("name") in D.feats))
    ctx = m.ctx(m.level, final)
    entries = _entries_of(build)
    owned_enh, own_rank, mine, groups, tier5_elsewhere = _scan_owned_entries(D, idx, tree, entries)
    spent = _tree_spent(mine)
    out = []
    for inn, it in items.items():
        maxr = max([int(it.get("ranks") or 1)] + [_item_max_ranks(it, s.get("name")) for s in it.get("selections", []) or []])
        have = own_rank.get((tree, inn), 0)
        if have >= maxr or int(it.get("min_spent") or 0) > spent:
            continue
        if it.get("tier") == 5 and tier5_elsewhere and (D.trees.get(tree) or {}).get("kind") != "reaper":    # Reaper row 5 is no Tier 5 (checker agrees)
            continue
        if m.unmet(it.get("requirements"), ctx, owned_enh):
            continue
        out.extend(_purchasable_choices(m, entries, tree, inn, it, have, ctx, owned_enh, groups, spent))
    return out


def taken_elsewhere(build, tree, data=None) -> dict:
    """The cross-tree state :func:`fill_tree` needs for ``tree``: ``{"exclusive": groups held by elements of OTHER trees,
    "tier5": a Tier 5 element is owned in another tree of the same scope (heroic or destiny), "internals": InternalNames owned
    in other trees}``."""
    D = data if data is not None else cache.load()
    idx = index(D)
    scope = (D.trees.get(tree) or {}).get("kind") == "destiny"
    out = {"exclusive": set(), "tier5": False, "internals": set()}
    reaper_target = (D.trees.get(tree) or {}).get("kind") == "reaper"      # the Tier 5 rule never binds a Reaper tree
    for e in _entries_of(build):
        if e.get("tree") == tree:
            continue
        it = idx.items_by_tree.get(e.get("tree"), {}).get(e.get("internal"))
        if not it:
            continue
        out["internals"].add(e["internal"])
        out["exclusive"].update(_exclusive_groups(it, e.get("selection")))
        kind = (D.trees.get(e.get("tree")) or {}).get("kind")
        if it.get("tier") == 5 and kind != "reaper" and not reaper_target and (kind == "destiny") == scope:
            out["tier5"] = True
    return out


class _TreeFiller:
    """The planning state of one :func:`fill_tree` call: the tree's items, what is already chosen (``internal -> (ranks, selection)``)
    and what other trees hold (``taken_elsewhere``). ``plan`` reserves a wish with its prerequisites, ``fill_min_spent`` adds the
    cheapest legal elements until every ``min_spent`` threshold is reachable."""

    def __init__(self, m: "_Model", ctx, tree: str, items: dict, te: dict, filler_priority) -> None:
        self.m, self.ctx, self.tree, self.items = m, ctx, tree, items
        self.t_groups, self.t_tier5, self.t_int = set(te.get("exclusive", ())), bool(te.get("tier5")) and (m.D.trees.get(tree) or {}).get("kind") != "reaper", set(te.get("internals", ()))
        self.prio = {n: i for i, n in enumerate(filler_priority or [])}
        self.chosen: dict = {}           # internal -> (ranks, selection)

    def ap(self, inn, rs):
        return _ap_of(_item_costs(self.items[inn], rs[1]), rs[0])

    def spent_of(self, d):
        return sum(self.ap(k, v) for k, v in d.items())

    def _enh_planned(self, r, accum) -> bool:
        """True when the Enhancement requirement ``r`` is met by an element already chosen or reserved in this fill."""
        item = r.get("item") or []
        have = (accum or {}).get(item[0]) or self.chosen.get(item[0]) if item else None
        if not have:
            return False
        return len(item) < 2 or have[1] == item[1]

    def static_ok(self, blk, accum=None) -> bool:
        m, ctx = self.m, self.ctx
        for r in (blk or {}).get("all", []):
            if r["type"] not in ("Enhancement", "Exclusive") and not m.req_ok(r, ctx, None):
                return False
        for g in (blk or {}).get("one_of", []):
            if g and not all(r["type"] == "Enhancement" for r in g) and not any(
                    m.req_ok(r, ctx, None) for r in g if r["type"] != "Enhancement") and not any(r["type"] == "Enhancement" for r in g):
                return False
        for g in (blk or {}).get("none_of", []):
            if any(self._enh_planned(r, accum) if r["type"] == "Enhancement" else m.req_ok(r, ctx, None) for r in g):
                return False
        return True

    def _plan_first_selection(self, inn, it, ranks, accum, depth):
        """An element with selections is only legal with one chosen: take the first selection whose requirements hold."""
        last = "static"
        for s_ in sorted(it["selections"], key=lambda x: x["name"]):
            tmp = dict(accum)
            last = self.plan(inn, ranks, s_["name"], tmp, depth)
            if last is None:
                accum.update(tmp)
                return None
        return last

    def _exclusive_clash(self, inn, it, sel, accum):
        """``"exclusive"`` when an Exclusive group of the element is held by another tree or another chosen / reserved element."""
        for g in _exclusive_groups(it, sel):
            if g in self.t_groups:
                return "exclusive"
            for k2, (r2, s2) in list(self.chosen.items()) + list(accum.items()):
                if k2 != inn and g in _exclusive_groups(self.items[k2], s2):
                    return "exclusive"
        return None

    def _one_of_planned(self, enh, accum, depth) -> bool:
        """True when one Enhancement of a ``one_of`` group is held or can be planned (and is then merged into ``accum``)."""
        chosen, items, t_int = self.chosen, self.items, self.t_int

        def held(r) -> bool:
            have2 = accum.get(r["item"][0]) or chosen.get(r["item"][0])
            if have2:
                return len(r["item"]) < 2 or have2[1] == r["item"][1]
            return r["item"][0] in t_int
        if any(held(r) for r in enh):
            return True
        for r in enh:
            if r["item"][0] in items:
                tmp = dict(accum)
                if self.plan(r["item"][0], 1, r["item"][1] if len(r["item"]) > 1 else None, tmp, depth + 1) is None:
                    accum.update(tmp)
                    return True
        return False

    def _plan_prerequisites(self, inn, blocks, accum, depth):
        """Plan the Enhancement prerequisites of the requirement ``blocks``; ``None`` when all hold, else the skip reason (the
        reservation of ``inn`` in ``accum`` is then withdrawn)."""
        items, t_int = self.items, self.t_int
        for blk in blocks:
            for r in (blk or {}).get("all", []):
                if r["type"] == "Enhancement" and r.get("item"):
                    tgt = r["item"][0]
                    if tgt in items:
                        why = self.plan(tgt, int(r.get("value") or 1), r["item"][1] if len(r["item"]) > 1 else None, accum, depth + 1)
                        if why:
                            accum.pop(inn, None)
                            return why
                    elif tgt not in t_int:
                        accum.pop(inn, None)
                        return "cross_tree"
            for g in (blk or {}).get("one_of", []):
                enh = [r for r in g if r["type"] == "Enhancement"]
                if not enh:
                    continue
                if len(enh) < len(g) and any(self.m.req_ok(r, self.ctx, None) for r in g if r["type"] != "Enhancement"):
                    continue                   # a mixed group already met through a non-Enhancement member
                if not self._one_of_planned(enh, accum, depth):
                    accum.pop(inn, None)
                    return "cross_tree"
        return None

    def plan(self, inn, ranks, sel, accum, depth=0):
        """Return None when planned, else the skip reason."""
        if depth > 14:
            return "static"
        it = self.items.get(inn)
        if it is None:
            return "unknown"
        have = accum.get(inn) or self.chosen.get(inn)
        if have and have[0] >= ranks and (not sel or have[1] == sel):
            return None
        if have and sel and have[1] and have[1] != sel:
            return "static"                    # the element is already taken with another selection
        if sel is None and it.get("selections"):
            return self._plan_first_selection(inn, it, ranks, accum, depth)
        ranks = min(ranks, _item_max_ranks(it, sel))
        if it.get("tier") == 5 and self.t_tier5:
            return "tier5"
        if _link_conflict(self.tree, inn, sel, lambda x: accum.get(x) or self.chosen.get(x)):
            return "static"                    # a selection tied to another element's selection (Adaptability, Weapon Training), round 3
        blocks = [it.get("requirements")]
        sel_def = next((s for s in it.get("selections", []) or [] if s.get("name") == sel), None)
        if sel and it.get("selections") and sel_def is None:
            return "static"
        if sel_def:
            blocks.append(sel_def.get("requirements"))
        for blk in blocks:
            if not self.static_ok(blk, accum):
                return "static"
        why = self._exclusive_clash(inn, it, sel, accum)
        if why:
            return why
        accum[inn] = (ranks, sel)             # reserved first: prerequisites must not take the same exclusive group
        why = self._plan_prerequisites(inn, blocks, accum, depth)
        if why is None and not all(self.static_ok({"none_of": (blk or {}).get("none_of", [])}, accum) for blk in blocks):
            accum.pop(inn, None)              # a prerequisite planned after the reservation took an element that excludes this one
            return "static"
        return why

    def _min_spent_deficit(self, allm: dict):
        """The first ``min_spent`` threshold that the AP of ``allm`` below it do not reach, else None."""
        items = self.items
        ms = {k: _item_min_spent(items[k], v[1]) for k, v in allm.items()}
        for M in sorted(set(ms.values())):
            if M and sum(self.ap(k, v) for k, v in allm.items() if ms[k] < M) < M:
                return M
        return None

    def _cheapest_filler(self, allm: dict, M: int):
        """Reservation (``internal -> (ranks, selection)``) of the best legal element below threshold ``M``, else None."""
        items, chosen, prio = self.items, self.chosen, self.prio
        cands = [it for it in items.values() if int(it.get("min_spent") or 0) < M and it["internal"] not in allm]
        cands.sort(key=lambda i: (prio.get(i["internal"], 10 ** 6),
                                  -int(i.get("ranks") or 1) if _item_costs(i, None)[0] == 1 else 0,
                                  int(i.get("min_spent") or 0), _item_costs(i, None)[0], i["internal"]))
        for it in cands:
            a2: dict = {}
            saved = dict(chosen)
            chosen.update(allm)
            r = self.plan(it["internal"], int(it.get("ranks") or 1), None, a2)
            chosen.clear()
            chosen.update(saved)
            if r is None and all(_item_min_spent(items[k], v[1]) < M for k, v in a2.items()):
                return a2
        return None

    def fill_min_spent(self, trial: dict) -> tuple:
        """Fill ``min_spent`` deficits until every purchased element is reachable. Returns ``(added, failed)``; ``failed`` when no
        legal element is left to reach a threshold."""
        added: dict = {}
        while True:
            allm = {**trial, **added}
            deficit = self._min_spent_deficit(allm)
            if deficit is None:
                return added, False
            best = self._cheapest_filler(allm, deficit)
            if best is None:
                return added, True              # no legal element left to reach the min_spent threshold
            added.update(best)

    def exceeds_budget(self, new: dict, budget) -> bool:
        """True when committing ``new`` on top of ``chosen`` costs more than ``budget`` AP."""
        chosen = self.chosen
        return self.spent_of(chosen) + sum(self.ap(k, v) - (self.ap(k, chosen[k]) if k in chosen else 0) for k, v in new.items()) > budget

    def entries(self) -> list:
        """The chosen elements in ``Build.enhancements`` shape, ordered by ``(min_spent, tier, internal)``."""
        items, tree = self.items, self.tree
        out = []
        for inn, (rk, sel) in sorted(self.chosen.items(), key=lambda kv: (_item_min_spent(items[kv[0]], kv[1][1]), items[kv[0]].get("tier", 0), kv[0])):
            it = items[inn]
            costs = _item_costs(it, sel)
            out.append({"tree": tree, "item": it["name"], "selection": sel, "ranks": rk, "declared_ranks": rk,
                        "max_ranks": _item_max_ranks(it, sel), "tier": it.get("tier", 0), "internal": inn, "costs": list(costs),
                        "ap": _ap_of(costs, rk)})
        return out


def fill_tree(build, tree, wishes, budget, *, taken_elsewhere=None, filler_priority=None, pool="heroic", access=None, data=None) -> dict:
    """Buy a wishlist inside one tree, legally and within ``budget`` AP.

    ``wishes``: ordered ``[(internal, ranks, selection|None)]``, ideally sorted by ``(min_spent, tier)``. For each wish: (1) the
    closure of prerequisites is planned (Enhancement chains, static requirements now, Exclusive conflicts with the tree and
    ``taken_elsewhere``, Tier 5 owned by another tree); (2) ``min_spent`` is filled with the best filler (``filler_priority``,
    then rank-efficiency, then lowest tier); (3) the wish is committed iff it fits the budget. ``taken_elsewhere``:
    ``{"exclusive": set(groups), "tier5": bool, "internals": set(internals owned in other trees)}``.
    Returns ``{"entries": [Build.enhancements shape], "skipped": [{"wish","reason"}], "spent": int}``; skip reasons are
    ``static | cross_tree | exclusive | tier5 | budget | unknown`` (``static`` also covers a ``min_spent`` threshold that no legal
    filler can reach).
    """
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    m = _Model(build, D, acc, _Report(acc.mode))
    items = m.idx.items_by_tree.get(tree)
    if items is None:
        return {"entries": [], "skipped": [{"wish": w, "reason": "unknown"} for w in wishes], "spent": 0}
    final = m.owned_at(m.level, collections.Counter(f["name"] for f in build.feats or [] if f.get("name") in D.feats))
    ctx = m.ctx(m.level, final)
    filler = _TreeFiller(m, ctx, tree, items, taken_elsewhere or {}, filler_priority)
    chosen = filler.chosen
    skipped: list[dict] = []
    for wish in wishes:
        inn, ranks, sel = wish[0], int(wish[1] if len(wish) > 1 else 1), (wish[2] if len(wish) > 2 else None)
        accum: dict = {}
        why = filler.plan(inn, ranks, sel, accum)
        if why:
            skipped.append({"wish": wish, "reason": why})
            continue
        trial = dict(chosen)
        trial.update(accum)
        added, failed = filler.fill_min_spent(trial)
        if failed:
            skipped.append({"wish": wish, "reason": "static"})
            continue
        new = {k: v for k, v in {**accum, **added}.items() if k not in chosen or chosen[k] != v}
        if filler.exceeds_budget(new, budget):
            skipped.append({"wish": wish, "reason": "budget"})
            continue
        chosen.update(new)
    return {"entries": filler.entries(), "skipped": skipped, "spent": filler.spent_of(chosen)}


def _drop_unknown_feats(nb, D, log: list) -> None:
    """``migrate`` step: drop the feats the cache no longer has (one ``drop`` log row each)."""
    keep = []
    for f in nb.feats or []:
        if f.get("unresolved") or _feat(D, f.get("name")) is None:
            log.append({"op": "drop", "scope": "feat", "subject": f.get("name"), "reason": "not in the cache", "detail": {"level": f.get("level")}})
        else:
            keep.append(f)
    nb.feats = keep


def _clamp_wishes(es: list, items: dict, log: list) -> tuple:
    """Wishlist of one tree for the re-spend after a clamp: ``(freed_ap, wishes)`` with ``wishes`` sorted by ``(min_spent, tier)``;
    one ``clamp`` log row per element whose declared ranks exceed the current maximum."""
    freed = 0
    wishes = []
    for e in es:
        if e.get("unresolved") or not items or e.get("internal") not in items:
            continue
        it = items[e["internal"]]
        maxr = _item_max_ranks(it, e.get("selection"))
        dec = int(e.get("declared_ranks") or e.get("ranks") or 1)
        costs = _item_costs(it, e.get("selection"))
        if dec > maxr:
            freed += _ap_of(costs, dec) - _ap_of(costs, maxr)
            log.append({"op": "clamp", "scope": "tree", "subject": e["item"], "reason": "ranks above the current maximum",
                        "detail": {"declared": dec, "max": maxr, "ap_freed": _ap_of(costs, dec) - _ap_of(costs, maxr)}})
        wishes.append((e["internal"], min(dec, maxr), e.get("selection"), _item_min_spent(it, e.get("selection")), it.get("tier", 0)))
    wishes.sort(key=lambda w: (w[3], w[4]))
    return freed, wishes


def _refill_clamped_tree(nb, tn: str, es: list, items: dict, access, D, log: list) -> list:
    """Re-spend the AP freed by clamping the ranks of one tree with :func:`fill_tree`; returns the tree's new entries."""
    freed, wishes = _clamp_wishes(es, items, log)
    budget = sum(e.get("ap", 0) for e in es if not e.get("unresolved")) + freed
    probe = copy.copy(nb)
    probe.enhancements, probe.destinies, probe.reaper = [], [], []
    res = fill_tree(probe, tn, [w[:3] for w in wishes], budget, taken_elsewhere=taken_elsewhere(nb, tn, D),
                    access=access or Access.from_build(nb), data=D)
    for sk in res["skipped"]:
        log.append({"op": "skip", "scope": "tree", "subject": str(sk["wish"][0]), "reason": sk["reason"], "detail": {"tree": tn}})
    log.append({"op": "refill", "scope": "tree", "subject": tn, "reason": "re-spent after clamp",
                "detail": {"freed": freed, "spent": res["spent"], "budget": budget}})
    return res["entries"] + [e for e in es if e.get("unresolved")]


def _migrate_entries(nb, attr: str, idx, access, D, log: list) -> list:
    """The entries of ``nb.<attr>`` (``enhancements``, ``destinies`` or ``reaper``) after clamping the ranks above the current maximum."""
    by_tree: dict = collections.defaultdict(list)
    for e in getattr(nb, attr):
        by_tree[e.get("tree")].append(e)
    out: list = []
    for tn, es in by_tree.items():
        items = idx.items_by_tree.get(tn)
        clamped = [e for e in es if not e.get("unresolved") and items and e.get("internal") in items and
                   int(e.get("declared_ranks") or e.get("ranks") or 1) > _item_max_ranks(items[e["internal"]], e.get("selection"))]
        if not clamped:
            for e in es:
                e["declared_ranks"] = e.get("ranks", 1)
            out += es
            continue
        out += _refill_clamped_tree(nb, tn, es, items, access, D, log)
    return out


def migrate(build, access=None, data=None):
    """Bring a build to the current rules: set declarations from ``access``, drop feats the cache no longer has, clamp ranks to
    ``max_ranks`` and re-spend the freed AP with :func:`fill_tree`. Returns ``(new build, log)`` with
    ``log = [{"op","scope","subject","reason","detail"}]``."""
    D = data if data is not None else cache.load()
    nb = copy.deepcopy(build)
    log: list[dict] = []
    if access is not None:
        nb = apply_access(nb, access)
        log.append({"op": "set", "scope": "stats", "subject": "declarations", "reason": "access", "detail": {"mode": access.mode}})
    _drop_unknown_feats(nb, D, log)
    idx = index(D)
    for attr in ("enhancements", "destinies", "reaper"):
        setattr(nb, attr, _migrate_entries(nb, attr, idx, access, D, log))
    nb, moved = fit_skills(nb, access, D)       # published skill grids sometimes overspend a level (F5)
    if moved:
        log.append({"op": "clamp", "scope": "skills", "subject": "skills grid", "reason": "skill points per level",
                    "detail": {"points_moved": sum(1 for mv in moved if mv["moved_to"] is not None),
                               "points_dropped": sum(1 for mv in moved if mv["moved_to"] is None)}})
    return nb, log
