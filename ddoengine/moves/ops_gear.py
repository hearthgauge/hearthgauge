"""Class and race operators, the gear operators (gear swap, weapon retarget, augment swap, filigree swap, stance toggle)
and the transplant operator with its graft helpers. Depends on ``ops_tree``, ``commit`` and ``repair_steps``."""
from __future__ import annotations

import collections
import dataclasses

from .. import catalog, export, gear, legal

from .constants import FROZEN_FEAT_SLOTS, _DMG_WORDS, _DMG_GROUPS
from .core import (
    _pick, _sorted_feats, _tree_entries, _drop_tree, _tree_ap, _trees_of, _tree_cap, _wishes, _kb_origin, _rec,
    _parent_ids,
)
from .gate import _item_def, _two_handed, _fit_augments, _worn, _put_item
from .repair_steps import _split_of, _ml_cap, _item_usable, _pool_of
from .repair_feats import _with_feats
from .commit import _commit, _origin_of
from .ops_tree import _rebuild_with_feats, _install

def _tree_classes(ctx, tree: str) -> set:
    reqs = (ctx.data.trees.get(tree) or {}).get("requirements") or {}
    out = set()
    for r in reqs.get("all") or []:
        if r.get("type") in ("Class", "BaseClass"):
            out.update(r.get("item") or [])
    for g in reqs.get("one_of") or []:
        for r in g:
            if r.get("type") in ("Class", "BaseClass"):
                out.update(r.get("item") or [])
    return out


def _class_shift_dest(rng, ctx, cnt: collections.Counter, X: str, k: int, support: dict):
    """The class that receives ``k`` levels of ``X``: an allowed heroic class (at most 3 classes in all, a base class of the build stays
    with its prestige class), drawn by held-ness and KB support. ``None`` when no class qualifies."""
    D = ctx.data
    ok_classes = sorted(set(catalog.allowed_classes(ctx.intent, D)) & set(legal.heroic_classes(D)))
    after = set(cnt)                                   # the classes held once the move is done: X leaves only when all its levels move
    if cnt[X] <= k:
        after.discard(X)
    dests, w = [], []
    for y in ok_classes:
        if y == X:
            continue
        base = (D.classes.get(y) or {}).get("base_class")
        if y not in cnt and len(cnt) >= 3 and cnt[X] > k:
            continue
        if base and base in after:                     # an archetype never stays with its base class (legal.check class.archetype_with_base)
            continue
        if any((D.classes.get(c) or {}).get("base_class") == y for c in after):
            continue                                   # y is the base of a held archetype
        dests.append(y)
        w.append((3.0 if y in cnt else 0.0) + float(len(support.get(y, ()))) * 0.5 + 0.3)
    return _pick(rng, dests, w)


def _shifted_alignment(b, split: list, D):
    """The alignment of ``b`` when it allows the new class split, else the nearest allowed one; ``None`` when no alignment allows it."""
    al = legal.allowed_alignments(split, D)
    if not al:
        return None
    alignment = b.alignment
    if alignment not in al:
        order = list(legal.PLAYABLE_ALIGNMENTS)
        cur = order.index(alignment) if alignment in order else 0
        alignment = sorted(al, key=lambda a: (abs(order.index(a) - cur) if a in order else 99, a))[0]
    return alignment


def _new_class_tree(cand, nb, rng, ctx, X: str, Y: str) -> tuple:
    """Give the new class ``Y`` a tree, replacing the smallest tree of the shrunk class ``X``. Returns ``(build, extra records)``."""
    D = ctx.data
    recs: list = []
    acc = legal.tree_access(nb, ctx.access, D)
    held = set(_trees_of(nb, "enhancements", ctx))
    opts = [t for t in sorted(acc["class"]) if t not in held and Y in _tree_classes(ctx, t) and catalog.access_ok("tree", t, ctx.intent)]
    trees = _trees_of(nb, "enhancements", ctx)
    out = sorted((t for t in trees if ctx.kind(t) == "class" and X in _tree_classes(ctx, t)), key=lambda t: (_tree_ap(trees[t]), t))
    if opts:
        T = _pick(rng, opts, [float((_pool_of(ctx, t, "enhancements") or {}).get("freq", 0)) + 0.3 for t in opts])
        budget = _tree_ap(trees[out[0]]) if out else min(12, _tree_cap(nb, T, ctx))
        base = _drop_tree(nb, out[0], ctx) if out else nb
        got = _install(cand, base, T, "enhancements", ctx, rng, budget, "class_shift", replaced=out[0] if out else None)
        if got is not None:
            nb, more, _spent = got
            recs += more
    return nb, recs


def op_class_shift(cand, rng, ctx):
    """Move 1..5 class levels from one class to another (existing or new, at most 3 classes); the new class gets a tree."""
    b = cand.build
    D = ctx.data
    cbl = list(b.classes_by_level or [])
    cnt = collections.Counter(cbl)
    if not cnt:
        return None
    X = _pick(rng, sorted(cnt), [float(cnt[c]) for c in sorted(cnt)])
    k = 1 + int(rng.random() * min(5, cnt[X]))
    support = (ctx.catalog_pools.get("support") or {}).get("classes") or {}
    Y = _class_shift_dest(rng, ctx, cnt, X, k, support)
    if Y is None:
        return None
    idx = [i for i, c in enumerate(cbl) if c == X][-k:]
    for i in idx:
        cbl[i] = Y
    split = sorted(set(cbl))
    alignment = _shifted_alignment(b, split, D)
    if alignment is None:
        return None
    nb = dataclasses.replace(b, classes_by_level=cbl, class_levels=_split_of(cbl), alignment=alignment)
    recs = [_rec("class_split", "split", _kb_origin(ctx, support.get(Y, []), "class_shift"), "mutate:class_shift", _parent_ids(cand),
                 moved=k, src=X, dst=Y)]
    if alignment != b.alignment:
        recs.append(_rec("alignment", alignment, "improvised:class_shift", "mutate:class_shift", _parent_ids(cand), was=b.alignment))
    if Y not in cnt:                                   # give the new class a tree, replacing the smallest tree of the shrunk class
        nb, more = _new_class_tree(cand, nb, rng, ctx, X, Y)
        recs += more
    return _commit(cand, nb, cand.gear, recs, ctx, "class_shift")


def op_race_swap(cand, rng, ctx):
    """Change the race: the racial tree is rebuilt from a KB purchase set and the creation scores are re-checked."""
    b = cand.build
    D = ctx.data
    races = [r for r in catalog.allowed_races(ctx.intent, D) if r != b.race and r in D.races]
    freq = ctx.catalog_pools.get("races") or {}
    Y = _pick(rng, races, [float(freq.get(r, 0)) + 0.3 for r in races])
    if Y is None:
        return None
    nb = dataclasses.replace(b, race=Y)
    old = [t for t in _trees_of(nb, "enhancements", ctx) if ctx.kind(t) == "racial"]
    old_ap = sum(_tree_ap(_tree_entries(nb, t, ctx)) for t in old)
    for t in old:
        nb = _drop_tree(nb, t, ctx)
    support = (ctx.catalog_pools.get("support") or {}).get("races") or {}
    recs = [_rec("race", Y, _kb_origin(ctx, support.get(Y, []), "race_swap"), "mutate:race_swap", _parent_ids(cand), was=b.race)]
    acc = legal.tree_access(nb, ctx.access, D)
    opts = [t for t in sorted(acc["racial"]) if t not in old]
    if opts:
        T = sorted(opts, key=lambda t: (0 if t == Y else 1, t))[0]
        budget = max(old_ap, ctx.ap["racial"])
        got = _install(cand, nb, T, "enhancements", ctx, rng, budget, "race_swap", replaced=old[0] if old else None)
        if got is not None:
            nb, more, _spent = got
            recs += more
    return _commit(cand, nb, cand.gear, recs, ctx, "race_swap")


def op_gear_swap(cand, rng, ctx):
    """Replace the item of one slot by another worn by the engine's KB builds (or its kit); augments are re-fitted."""
    b, plan = cand.build, cand.gear
    slots = list(gear.PROFILE_SLOTS)
    owned = None                     # computed only for the items whose requirements name a feat
    rows_by = {}
    for s in slots:
        if s == "Weapon2" and plan.entry("Weapon1") and _two_handed(ctx, plan.entry("Weapon1").item):
            continue
        cur = plan.entry(s)
        rows = [r for r in catalog.gear_pool(ctx.engine, s, ctx.intent, max_ml=ctx.max_ml)
                if (cur is None or r["item"] != cur.item) and r["item"] not in _worn(plan) and int(r.get("min_level") or 0) <= _ml_cap(ctx)
                and _item_usable(ctx, b, plan, s, r["item"], owned)]
        if rows:
            rows_by[s] = rows
    sl = sorted(rows_by)
    S = _pick(rng, sl, [1.0 + 0.2 * len(rows_by[s]) for s in sl])
    if S is None:
        return None
    rows = rows_by[S]
    row = _pick(rng, rows, [float(r["freq"]) + 0.3 for r in rows])
    cur = plan.entry(S)
    texts = [a for a, _f in sorted(row["augments"].items(), key=lambda kv: (-kv[1], kv[0]))] + list(cur.augments if cur else ())
    augs = _fit_augments(ctx, row["item"], texts)
    new = _put_item(plan, S, row["item"], augs, ctx)
    origin = f"template:kit-{ctx.engine}" if row["source"] == "kit" else _kb_origin(ctx, row.get("ids") or [], "gear_swap")
    rec = _rec("gear", S, origin, "mutate:gear_swap", _parent_ids(cand), item=row["item"], was=cur.item if cur else None,
               source=row["source"])
    return _commit(cand, b, new, [rec], ctx, "gear_swap")


def _damage_word(ctx, item: str) -> str | None:
    groups = (_item_def(ctx, item).get("weapon") or {}).get("groups") or ()
    for g, word in _DMG_GROUPS.items():
        if g in groups:
            return word
    if "Ranged" in groups:
        return "Ranged Weapons"
    if "Thrown" in groups:
        return "Thrown Weapons"
    return None


def op_weapon_retarget(cand, rng, ctx):
    """Macro: a new main-hand weapon, then every weapon-family feat (Weapon Focus / Improved Critical ...) follows its damage type."""
    b, plan = cand.build, cand.gear
    cur = plan.entry("Weapon1")
    if cur is None:
        return None
    old_word = _damage_word(ctx, cur.item)
    rows = [r for r in catalog.gear_pool(ctx.engine, "Weapon1", ctx.intent, max_ml=ctx.max_ml)
            if r["item"] != cur.item and r["item"] not in _worn(plan) and int(r.get("min_level") or 0) <= _ml_cap(ctx)
            and _damage_word(ctx, r["item"]) not in (None, old_word) and _item_usable(ctx, b, plan, "Weapon1", r["item"])]
    row = _pick(rng, rows, [float(r["freq"]) + 0.3 for r in rows])
    if row is None:
        return None
    new_word = _damage_word(ctx, row["item"])
    texts = [a for a, _f in sorted(row["augments"].items(), key=lambda kv: (-kv[1], kv[0]))] + list(cur.augments)
    new_plan = _put_item(plan, "Weapon1", row["item"], _fit_augments(ctx, row["item"], texts), ctx)
    entries, recs = [], []
    names = {f["name"] for f in b.feats or []}
    for f in b.feats or []:
        n = f["name"]
        hit = next((w for w in _DMG_WORDS if n.endswith(w) and w == old_word), None)
        if hit and n[:-len(hit)] + new_word in ctx.data.feats and n[:-len(hit)] + new_word not in names:
            n2 = n[:-len(hit)] + new_word
            entries.append(dict(f, name=n2))
            org = _origin_of(cand, "feat", f"{n}@{int(f['level'])}") or "improvised:weapon_retarget"
            recs.append(_rec("feat", f"{n2}@{int(f['level'])}", org, "mutate:weapon_retarget", _parent_ids(cand), was=n, damage=new_word))
        else:
            entries.append(f)
    org = f"template:kit-{ctx.engine}" if row["source"] == "kit" else _kb_origin(ctx, row.get("ids") or [], "weapon_retarget")
    recs.append(_rec("gear", "Weapon1", org, "mutate:weapon_retarget", _parent_ids(cand), item=row["item"], was=cur.item, source=row["source"]))
    return _commit(cand, dataclasses.replace(b, feats=_sorted_feats(entries)), new_plan, recs, ctx, "weapon_retarget")


def op_augment_swap(cand, rng, ctx):
    """Replace one augment of a worn item by another from the engine's KB pool that fits a free or the same slot."""
    b, plan = cand.build, cand.gear
    rows = [(e, i) for e in plan.ordered_slots() for i in range(len(e.augments))]
    pick = _pick(rng, rows, [1.0] * len(rows))
    if pick is None:
        return None
    e, i = pick
    allaug = {}
    for typ, d in sorted((ctx.catalog_pools.get("augments_by_type") or {}).items()):
        for a, f in d.items():
            allaug[a] = max(allaug.get(a, 0), f)
    names = sorted(a for a in allaug if a not in e.augments and a in ctx.data.augments)
    for _t in range(10):
        a = _pick(rng, names, [float(allaug[n]) + 0.2 for n in names])
        if a is None:
            return None
        names.remove(a)
        texts = list(e.augments)
        texts[i] = a
        if len(_fit_augments(ctx, e.item, texts)) == len(texts):
            new = plan.replace_slot(e.slot, e.item, tuple(texts))
            origin = f"template:kb-augments-{ctx.engine}" if allaug.get(a) else "improvised:augment_swap"
            rec = _rec("gear", e.slot, origin, "mutate:augment_swap", _parent_ids(cand),
                       item=e.item, was=e.augments[i], now=a)
            return _commit(cand, b, new, [rec], ctx, "augment_swap")
    return None


def op_filigree_swap(cand, rng, ctx):
    """Replace one filigree (or artifact filigree) by another the engine's KB builds use."""
    b, plan = cand.build, cand.gear
    opts = [("filigrees", i) for i in range(len(plan.filigrees))] + [("artifact_filigrees", i) for i in range(len(plan.artifact_filigrees))]
    pick = _pick(rng, opts, [1.0] * len(opts))
    if pick is None:
        return None
    field_, i = pick
    pool = ctx.catalog_pools.get(field_) or {}
    cur = list(getattr(plan, field_))
    cands = [n for n in sorted(pool) if n not in cur and n.replace(" (Rare)", "") not in [c.replace(" (Rare)", "") for c in cur]]
    n = _pick(rng, cands, [float(pool[c]) + 0.2 for c in cands])
    if n is None:
        return None
    cur[i] = n
    new = dataclasses.replace(plan, **{field_: tuple(cur)})
    origin = f"template:kb-filigrees-{ctx.engine}" if pool.get(n) else "improvised:filigree_swap"
    rec = _rec("filigrees", "filigrees", origin, "mutate:filigree_swap", _parent_ids(cand), was=getattr(plan, field_)[i], now=n)
    return _commit(cand, b, new, [rec], ctx, "filigree_swap")


def op_stance_toggle(cand, rng, ctx):
    """Disabled: stances belong to the scenario, not to the genome (D14). Always ``None``."""
    return None


def _donors(ctx, cand) -> list:
    """Seed records other than the candidate's own, sorted by id (KB builds of the engine and of related engines)."""
    own = {p.origin.split(":", 1)[1] for p in cand.prov if p.origin.startswith(("kb:", "seed:"))}
    allr = [ctx.seeds[k] for k in sorted(ctx.seeds) if ctx.seeds[k].get("build") is not None]
    return [d for d in allr if d["id"] not in own] or allr


def _graft_tree_choice(rng, ctx, b, group: str, mine: dict, theirs: dict, allowed: set, tree, shared: bool) -> tuple:
    """``(T, same)``: the donor tree to graft, drawn by its AP among the donor trees the candidate lacks (only ``tree`` when given), or,
    for the crossovers (``shared``), a tree both hold with different purchases (``same`` is then true). ``T`` is ``None`` when none."""
    opts = [t for t in sorted(theirs) if t not in mine and t in allowed and _tree_ap(theirs[t]) >= 3
            and catalog.access_ok("tree", t, ctx.intent) and (group == "destinies" or ctx.kind(t) in ("class", "universal"))]
    if tree is not None:
        opts = [t for t in opts if t == tree]
    T = _pick(rng, opts, [float(_tree_ap(theirs[t])) for t in opts])
    same = False
    if T is None and shared and tree is None:
        key = lambda es: sorted((str(e.get("internal")), str(e.get("selection")), int(e.get("ranks") or 1)) for e in es)
        both = [t for t in sorted(theirs) if t in mine and t in allowed and _tree_ap(theirs[t]) >= 3 and key(theirs[t]) != key(mine[t])
                and catalog.access_ok("tree", t, ctx.intent) and (group == "destinies" or ctx.kind(t) in ("class", "universal"))]
        T = _pick(rng, both, [float(_tree_ap(theirs[t])) for t in both])
        same = T is not None
    return T, same


def _graft_drop(rng, ctx, b, group: str, mine: dict, theirs: dict, T: str, same: bool):
    """The tree of the candidate that makes room for the graft of ``T``: ``T`` itself when ``same``, a drawn tree (the smaller, the likelier)
    when the candidate is full or short of points, else ``None``."""
    cap_free = _tree_cap(b, T, ctx)
    limit = 3 if group == "destinies" else 6
    n_now = len([t for t in mine if group == "destinies" or ctx.kind(t) in ("class", "universal")])
    drop = None
    if same:
        drop = T                                           # the candidate's own version of the tree goes, the donor's purchases come
    elif n_now >= limit or cap_free < _tree_ap(theirs[T]) // 2:
        pool = [t for t in sorted(mine) if group == "destinies" or ctx.kind(t) in ("class", "universal")]
        drop = _pick(rng, pool, [1.0 / (1.0 + _tree_ap(mine[t]) / 10.0) for t in pool])
    return drop


def _graft(cand, rng, ctx, op: str, src_build, src_origin: str, group: str, tree=None, shared: bool = False):
    """Bring one tree of ``src_build`` into the candidate: replaces the smallest class/universal tree (enhancements) or the
    smallest destiny, or fills free points when the candidate has room. Provenance origin is the donor's. With ``shared`` (the crossovers) a
    donor that holds no tree the candidate lacks (two parents of one family usually hold the same trees: 23 of 30 x_tree and 10 of 30 x_destiny
    attempts of a melee-swf pool had nothing to graft, round 4) gives its version of a tree both hold when the two purchase sets differ: the
    candidate's tree is rebuilt from the donor's purchases."""
    b = cand.build
    mine = _trees_of(b, group, ctx)
    theirs = _trees_of(src_build, group, ctx)
    acc = legal.tree_access(b, ctx.access, ctx.data)
    allowed = set(acc["destiny"] if group == "destinies" else acc["class"] + acc["universal"])
    T, same = _graft_tree_choice(rng, ctx, b, group, mine, theirs, allowed, tree, shared)
    if T is None:
        return None
    drop = _graft_drop(rng, ctx, b, group, mine, theirs, T, same)
    base = _drop_tree(b, drop, ctx) if drop else b
    wishes = _wishes([e for e in theirs[T] if catalog.buyable(T, e.get("internal"), ctx.data)], T, ctx)
    budget = _tree_cap(base, T, ctx)
    nb, res, added = _rebuild_with_feats(base, T, wishes, ctx, min(budget, _tree_ap(theirs[T])))
    if res["spent"] <= 0:
        return None
    comp = "destiny" if group == "destinies" else "tree"
    origin = src_origin(T) if callable(src_origin) else src_origin
    recs = [_rec(comp, T, origin, op, _parent_ids(cand), ap=res["spent"], replaced=drop, skipped=len(res["skipped"]))]
    for f in added:
        lv = next((int(x["level"]) for x in nb.feats if x["name"] == f), 0)
        recs.append(_rec("feat", f"{f}@{lv}", origin, op, _parent_ids(cand), for_tree=T))
    return nb, recs


def _graft_gear(cand, rng, ctx, op: str, src_plan, src_origin: str, slots=None):
    """Copy items (with augments that fit) of ``src_plan`` into the candidate's plan slot by slot."""
    plan = cand.gear
    mine = {e.slot: e for e in plan.slots}
    theirs = {e.slot: e for e in src_plan.slots}
    owned = None
    opts = [s for s in sorted(theirs) if (slots is None or s in slots) and (s not in mine or mine[s].item != theirs[s].item)
            and theirs[s].item not in _worn(plan) and _item_usable(ctx, cand.build, plan, s, theirs[s].item, owned)]
    if not opts:
        return None
    chosen = [s for s in opts if slots is not None] if slots is not None else [opts[int(rng.random() * len(opts)) % len(opts)]]
    new, recs = plan, []
    for s in chosen:
        t = theirs[s]
        if s == "Weapon2" and new.entry("Weapon1") and _two_handed(ctx, new.entry("Weapon1").item):
            continue
        new = _put_item(new, s, t.item, _fit_augments(ctx, t.item, list(t.augments)), ctx)
        recs.append(_rec("gear", s, src_origin(s) if callable(src_origin) else src_origin, op, _parent_ids(cand), item=t.item,
                         was=mine[s].item if s in mine else None))
    if not recs:
        return None
    return new, recs


def op_transplant(cand, rng, ctx):
    """Bring a whole component (a tree, a destiny, a gear item, a feat) from a KB build of the same family (design 7.2)."""
    donors = _donors(ctx, cand)
    if not donors:
        return None
    kind = _pick(rng, ["tree", "destiny", "gear", "feat"], [0.4, 0.2, 0.3, 0.1])
    d = donors[int(rng.random() * len(donors)) % len(donors)]
    src_origin = f"kb:{d['id']}" if d.get("source") in ("kb", "reference", "user", "related") else f"seed:{d['id']}"
    sb = d["build"]
    if kind in ("tree", "destiny"):
        got = _graft(cand, rng, ctx, "transplant", sb, src_origin, "destinies" if kind == "destiny" else "enhancements")
        if got is None:
            return None
        nb, recs = got
        return _commit(cand, nb, cand.gear, recs, ctx, "transplant")
    if kind == "gear":
        sp = d["gear"] if hasattr(d["gear"], "ordered_slots") else export.GearPlan.from_text(d["gear"].text())
        got = _graft_gear(cand, rng, ctx, "transplant", sp, src_origin)
        if got is None:
            return None
        new, recs = got
        return _commit(cand, cand.build, new, recs, ctx, "transplant")
    owned = {f["name"] for f in cand.build.feats or []}
    pool = [f for f in sb.feats or [] if f.get("name") not in owned and f.get("slot") not in FROZEN_FEAT_SLOTS and f.get("name") in ctx.data.feats]
    f = _pick(rng, pool, [1.0] * len(pool))
    if f is None:
        return None
    nb = _with_feats(cand.build, [f["name"]], ctx)
    if nb is None:
        return None
    lv = next((int(x["level"]) for x in nb.feats if x["name"] == f["name"]), 0)
    rec = _rec("feat", f"{f['name']}@{lv}", src_origin, "transplant", _parent_ids(cand), slot=f.get("slot"))
    return _commit(cand, nb, cand.gear, [rec], ctx, "transplant", fresh=[f["name"]])
