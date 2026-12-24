"""The individual repair steps: R1 classes, R2 stats, R3 / R4 enhancement and destiny trees (with their KB pool helpers) and the
gear repair (``_repair_gear``, ``_item_usable``). Each step edits a build and logs what it changed.
Depends on ``constants``, ``core`` and ``gate``."""
from __future__ import annotations

import collections
import dataclasses

from .. import buildmodel as bm
from .. import catalog, gear, legal

from .constants import ABILITIES, KB_ITEM_FLOOR, GEAR_NEVER_TOLERATED, ITEM_ML_CAP
from .core import _tree_entries, _drop_tree, _tree_ap, _trees_of, _tree_cap, _wishes, _rebuild
from .gate import _gear_deps, _wear_gated, _gear_report, _log, _item_def, _two_handed, _fit_augments, _worn, _put_item

def _split_of(cbl) -> dict:
    return dict(collections.Counter(cbl))


def _repair_classes(build, rep, ctx, log):
    """R1: merge to at most 3 classes, 20 levels, archetype exclusivity, a playable alignment. Returns (build, changed)."""
    D = ctx.data
    cbl = list(build.classes_by_level or [])
    changed = False
    heroic = set(legal.heroic_classes(D))
    ok_cls = set(catalog.allowed_classes(ctx.intent, D)) & heroic

    def primary() -> str:
        cnt = collections.Counter(c for c in cbl if c in ok_cls) or collections.Counter(cbl)
        return sorted(cnt, key=lambda c: (-cnt[c], c))[0] if cnt else "Fighter"

    def merge(src: str, dst: str, reason: str) -> None:
        nonlocal changed
        for i, c in enumerate(cbl):
            if c == src:
                cbl[i] = dst
        changed = True
        _log(log, "drop", "class", src, reason, into=dst)

    for c in sorted(set(cbl)):
        if c not in ok_cls:
            merge(c, primary(), "class.not_accessible")
    for _ in range(4):                                  # archetype versus its base class, two archetypes of one base
        cnt = collections.Counter(cbl)
        bad = None
        for c in sorted(cnt):
            base = (D.classes.get(c) or {}).get("base_class")
            if base and base in cnt:
                bad = (c, base)
                break
        if bad is None:
            by_base = collections.defaultdict(list)
            for c in sorted(cnt):
                base = (D.classes.get(c) or {}).get("base_class")
                if base:
                    by_base[base].append(c)
            for base in sorted(by_base):
                if len(by_base[base]) > 1:
                    bad = (by_base[base][0], by_base[base][1])
                    break
        if bad is None:
            break
        lo, hi = sorted(bad, key=lambda c: (cnt[c], c))
        merge(lo, hi, "class.archetype_with_base")
    cnt = collections.Counter(cbl)
    while len(cnt) > 3:
        order = sorted(cnt, key=lambda c: (cnt[c], c))
        merge(order[0], order[-1], "class.max3")
        cnt = collections.Counter(cbl)
    if len(cbl) != 20:
        p = primary()
        cbl = (cbl + [p] * 20)[:20]
        changed = True
        _log(log, "clamp", "class", "levels", "class.levels_total")
    while True:                                         # the split must share a playable alignment
        if legal.allowed_alignments(sorted(set(cbl)), D) or len(set(cbl)) <= 1:
            break
        cnt = collections.Counter(cbl)
        order = sorted(cnt, key=lambda c: (cnt[c], c))
        merge(order[0], order[-1], "alignment.none")
    nb = build
    if changed or cbl != list(build.classes_by_level or []):
        nb = dataclasses.replace(nb, classes_by_level=cbl, class_levels=_split_of(cbl))
        changed = True
    al = legal.allowed_alignments(sorted(set(cbl)), D)
    if al and nb.alignment not in al:
        order = list(legal.PLAYABLE_ALIGNMENTS)
        cur = order.index(nb.alignment) if nb.alignment in order else 0
        pick = sorted(al, key=lambda a: (abs(order.index(a) - cur) if a in order else 99, a))[0]
        _log(log, "set", "alignment", nb.alignment, "alignment.invalid", to=pick)
        nb = dataclasses.replace(nb, alignment=pick)
        changed = True
    return nb, changed


def _stat_priority(build) -> list:
    base = build.base_stats or {}
    ups = collections.Counter((build.ability_level_ups or {}).values())
    return sorted(ABILITIES, key=lambda a: (-(int(base.get(a, 8)) + ups.get(a, 0)), ABILITIES.index(a)))


def _access_tomes(build, acc) -> tuple:
    """``(tomes, changed)``: the tomes of ``build`` set to the ones the access owns (the 9 ability raises, the AP tomes, the destiny points)."""
    changed = False
    t = dict(build.tomes or {})
    for a in ABILITIES:
        if int(t.get(a, -1)) != int(acc.tomes.get(a, 0)):
            t[a] = int(acc.tomes.get(a, 0))
            changed = True
    for k, v in (("racial_ap", acc.racial_ap_tomes), ("universal_ap", acc.universal_ap_tomes), ("destiny_points", acc.destiny_bonus)):
        if int(t.get(k, -1)) != int(v):
            t[k] = int(v)
            changed = True
    t.pop("racial_ap_total", None)
    return t, changed


def _point_buy_base(build, ctx, prio: list) -> tuple:
    """``(pool, base_stats)``: the largest point-buy pool the race offers within the access, and the base scores (8..18) trimmed from the
    lowest-priority ability until they fit it."""
    acc = ctx.access
    race = ctx.data.races.get(build.race) or {}
    offered = sorted(race.get("build_points") or [acc.point_buy])
    pool_wanted = min(int(build.point_buy or acc.point_buy), int(acc.point_buy))
    fits = [p for p in offered if p <= pool_wanted]
    pool = max(fits) if fits else min(offered)
    base = {a: min(18, max(8, int((build.base_stats or {}).get(a, 8)))) for a in ABILITIES}
    while sum(legal.POINT_COST[v] for v in base.values()) > pool:
        for a in reversed(prio):
            if base[a] > 8:
                base[a] -= 1
                break
        else:
            break
    return pool, base


def _repair_stats(build, rep, ctx, log, needs=None):
    """R2: tomes from the access, exactly the 9 ability raises, scores 8..18 within the point-buy pool."""
    acc = ctx.access
    t, changed = _access_tomes(build, acc)
    prio = _stat_priority(build)
    pool, base = _point_buy_base(build, ctx, prio)
    ups = {int(k): v for k, v in (build.ability_level_ups or {}).items() if int(k) in legal.ABILITY_RAISE_LEVELS and v in ABILITIES}
    for lv in legal.ABILITY_RAISE_LEVELS:
        ups.setdefault(lv, prio[0])
    if needs:
        alloc = legal.allocate_stats(dataclasses.replace(build, point_buy=pool, tomes=t), needs, prio, ctx.access, ctx.data)
        base, ups = alloc["base_stats"], alloc["ability_level_ups"]
        _log(log, "alloc", "stats", "allocate_stats", "feat.prereq", unmet=alloc.get("unmet"))
    ups = dict(sorted(ups.items()))
    if base != (build.base_stats or {}) or ups != dict(build.ability_level_ups or {}) or pool != build.point_buy:
        changed = True
        _log(log, "alloc", "stats", "base_stats", "stats", pool=pool)
    if not changed:
        return build, False
    return dataclasses.replace(build, tomes=t, base_stats=base, ability_level_ups=ups, point_buy=pool), True


def _ability_needs(names, ctx) -> dict:
    """``{ability: [(value, level)]}`` from the Ability requirements of the given feats (level 36 as the latest moment)."""
    needs: dict = collections.defaultdict(list)
    for n in names:
        ft = ctx.data.feats.get(n) or {}
        for r in ((ft.get("requirements") or {}).get("all") or []):
            if r.get("type") == "Ability" and r.get("item"):
                ab = bm.ABILITY_ABBR.get(str(r["item"][0])[:3].lower())
                if ab and r.get("value"):
                    needs[ab].append((int(r["value"]), 36))
    return dict(needs)


def _kb_wishes(ctx, tree: str, skip=()) -> list:
    """KB-popular wishes of a tree for this engine: ``[(internal, ranks, selection)]`` by (-freq, min_spent, tier). The
    wishes exclude elements whose display name is duplicated in the cache (D14) and the internals in ``skip``."""
    pool = ((ctx.catalog_pools.get("trees") or {}).get(tree) or (ctx.catalog_pools.get("destinies") or {}).get(tree))
    rows = []
    if pool:
        cache_items = ctx.items(tree)
        for inn, it in pool["items"].items():
            if inn in skip or it.get("dup_name"):
                continue
            ranks = max((int(r) for r in it["ranks"]), default=1) if it.get("ranks") else 1
            sel = next(iter(it["selections"]), None) if it.get("selections") else None
            if inn in cache_items:
                ranks = min(ranks, legal.legal_index._item_max_ranks(cache_items[inn], sel))     # the chosen selection's own cap (Great Summoner 1)
            rows.append((-int(it["freq"]), int(it["min_spent"]), int(it["tier"]), inn, ranks, sel))
    else:
        try:
            tpl = catalog.tree_templates(ctx.engine, tree)
        except Exception:                                # noqa: BLE001 - no template means no template wishes
            tpl = []
        if tpl:
            for e in tpl[0]["entries"]:
                if e["internal"] in skip or e.get("dup_name"):
                    continue
                rows.append((0, int(e["min_spent"]), int(e["tier"]), e["internal"], int(e["ranks"]), e["selection"]))
    rows.sort(key=lambda r: r[:4])
    return [(r[3], r[4], r[5]) for r in rows]


def _repair_trees(build, ctx, log, group: str, drop_unreachable: bool = True):
    """R3 (``enhancements``) / R4 (``destinies``): drop inaccessible trees, cap the tree counts, then rebuild every tree from
    its wishlist with ``legal.fill_tree`` inside the budget, smallest trees first so that the biggest keep their AP.
    Freed AP of dropped trees are re-spent on the largest class tree with the catalog's popular elements."""
    D = ctx.data
    acc = legal.tree_access(build, ctx.access, D)
    allowed = set(acc["destiny"] if group == "destinies" else acc["class"] + acc["racial"] + acc["universal"])
    trees = _trees_of(build, group, ctx)
    dropped_ap = 0
    for tn in sorted(trees):
        if tn not in allowed:
            dropped_ap += _tree_ap(trees[tn])
            _log(log, "drop", "tree", tn, "tree.access", ap=_tree_ap(trees[tn]))
            build = _drop_tree(build, tn, ctx)
            trees.pop(tn)
    if group == "enhancements":
        cu = [t for t in trees if ctx.kind(t) in ("class", "universal") and _tree_ap(trees[t]) > 0]
        for t in sorted(cu, key=lambda t: (-_tree_ap(trees[t]), t))[6:]:
            dropped_ap += _tree_ap(trees[t])
            _log(log, "drop", "tree", t, "tree.count_class_universal", ap=_tree_ap(trees[t]))
            build = _drop_tree(build, t, ctx)
            trees.pop(t)
        ra = [t for t in trees if ctx.kind(t) == "racial"]
        for t in sorted(ra, key=lambda t: (-_tree_ap(trees[t]), t))[1:]:
            dropped_ap += _tree_ap(trees[t])
            _log(log, "drop", "tree", t, "tree.count_racial", ap=_tree_ap(trees[t]))
            build = _drop_tree(build, t, ctx)
            trees.pop(t)
    else:
        for t in sorted(trees, key=lambda t: (-_tree_ap(trees[t]), t))[3:]:
            dropped_ap += _tree_ap(trees[t])
            _log(log, "drop", "tree", t, "tree.count_destiny", ap=_tree_ap(trees[t]))
            build = _drop_tree(build, t, ctx)
            trees.pop(t)
    for tn in sorted(trees, key=lambda t: (_tree_ap(trees[t]), t)):
        cur_entries = _tree_entries(build, tn, ctx)
        res_b, res = _rebuild(build, tn, _wishes(cur_entries, tn, ctx), ctx, budget=_tree_ap(cur_entries))
        for sk in res["skipped"]:
            _log(log, "drop", "item", sk["wish"][0], "item." + sk["reason"], tree=tn)
        old_ap, new_ap = _tree_ap(cur_entries), res["spent"]
        if new_ap < old_ap:
            dropped_ap += old_ap - new_ap
        build = res_b
    if dropped_ap > 0 and drop_unreachable:
        build = _spend_leftover(build, ctx, group, log)
    return build


def _spend_leftover(build, ctx, group: str, log):
    """Spend free AP / DP on the largest trees with the catalog's popular elements for the engine (never beyond the budget)."""
    trees = _trees_of(build, group, ctx)
    order = sorted((t for t in trees if ctx.kind(t) not in ("racial",)), key=lambda t: (-_tree_ap(trees[t]), t))
    if group == "enhancements" and not order:
        return build
    for tn in order[:3]:
        cur = _tree_entries(build, tn, ctx)
        have = {e.get("internal") for e in cur}
        free = _tree_cap(_drop_tree(build, tn, ctx), tn, ctx) - _tree_ap(cur)
        if free <= 0:
            continue
        wishes = _wishes(cur, tn, ctx) + _kb_wishes(ctx, tn, skip=have)
        nb, res = _rebuild(build, tn, wishes, ctx)
        if res["spent"] > _tree_ap(cur):
            _log(log, "refill", "tree", tn, "ap.budget", gained=res["spent"] - _tree_ap(cur))
            build = nb
    return build


def _plan_without_item(plan, item: str):
    return dataclasses.replace(plan, slots=tuple(e for e in plan.slots if e.item != item))


def _plan_without_augment(plan, item: str, aug: str):
    slots = tuple(dataclasses.replace(e, augments=tuple(a for a in e.augments if a != aug)) if e.item == item else e
                  for e in plan.slots)
    return dataclasses.replace(plan, slots=slots)


def _owned_gear_feats(build, ctx):
    """Feats the build owns from any source (what item requirements are judged on), memoised per build state."""
    key = _gear_deps(build)
    hit = ctx._owned.get(key)
    if hit is None:
        hit = ctx._owned[key] = legal.gear_owned_feats(build, ctx.access, ctx.data)
    return hit


def _is_artifact(ctx, item: str) -> bool:
    return bool(_item_def(ctx, item).get("minor_artifact"))


def _ml_cap(ctx, max_ml: int | None = None) -> int:
    """Item-level ceiling of a gear operator: ``max_ml`` when given, else ``ctx.max_ml``, else the level cap 36 (the old behaviour)."""
    m = max_ml if max_ml is not None else getattr(ctx, "max_ml", None)
    return ITEM_ML_CAP if m is None else min(ITEM_ML_CAP, int(m))


def _item_usable(ctx, build, plan, slot: str, item: str, owned=None, *, max_ml: int | None = None) -> bool:
    """Can ``item`` go into ``slot`` of ``plan`` for ``build``: level, race / construct / feat requirements (F1) and at most one
    Minor Artifact (F2) once the slot's current item has left."""
    idef = _item_def(ctx, item)
    if int(idef.get("min_level") or 0) > _ml_cap(ctx, max_ml):
        return False
    if idef.get("requirements"):
        have = owned if owned is not None else (_owned_gear_feats(build, ctx) if legal.item_needs_feats(idef) else {})
        if legal.item_blockers(build, item, have, ctx.access, ctx.data):
            return False
    if idef.get("minor_artifact") and any(e.slot != slot and _is_artifact(ctx, e.item) for e in plan.slots):
        return False
    if slot in ("Armor", "Weapon2") and _wear_gated(idef):                      # round 3: arcane spell failure, shield proficiency
        worn = {e.slot: e.item for e in plan.slots if e.slot != slot}
        worn[slot] = item
        have = owned if owned is not None else _owned_gear_feats(build, ctx)
        if any(item in str(subj) for _code, subj, _msg in legal.worn_problems(build, worn, ctx.data, have)):
            return False
    return True


def _pool_freq(ctx, slot: str, item: str) -> float:
    for r in catalog.gear_pool(ctx.engine, slot, ctx.intent, max_ml=ctx.max_ml):
        if r["item"] == item:
            return float(r["freq"])
    return -1.0


def _swap_out(build, plan, item: str, ctx, log, code: str):
    """Take ``item`` out of the plan; its slot gets the most frequent pool item that ``build`` can use (not for the main hand,
    which would change the weapon family), else stays empty. Returns the new plan."""
    ent = next((e for e in plan.slots if e.item == item), None)
    if ent is None:
        return plan
    slot = ent.slot
    base = _plan_without_item(plan, item)
    if slot != "Weapon1":
        owned = None
        worn = _worn(base)
        for row in catalog.gear_pool(ctx.engine, slot, ctx.intent, max_ml=ctx.max_ml):
            if row["item"] in worn or row["item"] == item or not _item_usable(ctx, build, base, slot, row["item"], owned):
                continue
            if slot == "Weapon2" and base.entry("Weapon1") and _two_handed(ctx, base.entry("Weapon1").item):
                break
            if slot == "Weapon2" and gear._is_shield(_item_def(ctx, item)) != gear._is_shield(_item_def(ctx, row["item"])):
                continue                                         # a shield is replaced by a shield, an off-hand weapon by a weapon (round 3)
            texts = [a for a, _f in sorted(row["augments"].items(), key=lambda kv: (-kv[1], kv[0]))] + list(ent.augments)
            new = _put_item(base, slot, row["item"], _fit_augments(ctx, row["item"], texts), ctx)
            _log(log, "replace", "gear", item, code, slot=slot, by=row["item"])
            return new
    _log(log, "drop", "gear", item, code, slot=slot)
    return base


def _shield_feats_needed(plan, build, ctx) -> list:
    """Proficiency feats of the shields ``legal.check_gear`` refuses (``gear.shield_proficiency``): trainable, not owned."""
    out = []
    for v in _gear_report(plan, build, ctx)["violations"]:
        if v["code"] == "gear.shield_proficiency" and v["severity"] == "error":
            typ = (_item_def(ctx, str(v["subject"])).get("weapon") or {}).get("type")
            f = legal.SHIELD_PROFICIENCY.get(typ)
            if f and (ctx.data.feats.get(f) or {}).get("acquire") == "Train" and f not in out:
                out.append(f)
    return out


def _swap_out_worn_armour(build, new, ctx, log, code: str, subj: str):
    """``gear.arcane_failure`` / ``gear.shield_proficiency``: the shield goes first (it is the cheaper loss and its failure has fewer
    reductions), then the armour. Returns the new plan."""
    for _ in range(2):
        worn = {e.slot: e.item for e in new.slots}
        info = legal.arcane_failure(build, worn, ctx.data)
        if code == "gear.shield_proficiency":
            out = subj
        else:
            out = info["shield_item"] if info["shield"] > 0 else info["armor_item"] if info["armor"] > 0 else None
        if not out or not any(e.item == out for e in new.slots):
            break
        new = _swap_out(build, new, out, ctx, log, code)
        if code == "gear.shield_proficiency":
            break
    return new


def _swap_out_extra_artifacts(build, new, ctx, log, code: str, v: dict):
    """``gear.minor_artifact``: every Minor Artifact but the most frequent one of the pool is swapped out. Returns the new plan."""
    arts = [e for e in new.slots if e.item in (v.get("detail") or {}).get("items", ())]
    if len(arts) > 1:
        keep = max(arts, key=lambda e: (_pool_freq(ctx, e.slot, e.item), e.item))
        for e in arts:
            if e is not keep:
                new = _swap_out(build, new, e.item, ctx, log, code)
    return new


def _plan_without_violation(new, code: str, subj: str):
    """The plan without the augment, item, filigree or off-hand a drop-type violation names; ``None`` for any other violation code."""
    if code == "gear.augment" and "/" in subj:
        item, aug = subj.split("/", 1)
        return _plan_without_augment(new, item, aug)
    if code in ("gear.unresolved", "gear.slot", "gear.level"):
        if any(e.item == subj for e in new.slots):
            return _plan_without_item(new, subj)
        return dataclasses.replace(new, slots=tuple(dataclasses.replace(e, augments=tuple(a for a in e.augments if a != subj))
                                                    for e in new.slots),
                                   filigrees=tuple(f for f in new.filigrees if f != subj),
                                   artifact_filigrees=tuple(f for f in new.artifact_filigrees if f != subj))
    if code == "gear.twohander":
        return dataclasses.replace(new, slots=tuple(e for e in new.slots if e.slot != "Weapon2"))
    return None


def _repair_gear(build, plan, ctx, log):
    """Fix what ``legal.check_gear`` refuses: unresolved or too-high-level items and items without a slot are dropped, the
    off-hand of a two-hander, augments that fit no slot; an item the race or feats cannot use (F1) and every Minor Artifact but
    the most frequent one (F2) are replaced by the most frequent usable pool item of the slot. Returns ``(plan, changed)``."""
    rep = _gear_report(plan, build, ctx)
    new = plan
    for v in rep["violations"]:
        if v["severity"] != "error":
            continue
        code, subj = v["code"], str(v["subject"])
        if code not in GEAR_NEVER_TOLERATED and (code, subj) in ctx.gear_tolerated:
            continue
        if code == "gear.requirement":
            new = _swap_out(build, new, subj, ctx, log, code)
            continue
        if code in ("gear.arcane_failure", "gear.shield_proficiency"):
            new = _swap_out_worn_armour(build, new, ctx, log, code, subj)
            continue
        if code == "gear.minor_artifact":
            new = _swap_out_extra_artifacts(build, new, ctx, log, code, v)
            continue
        dropped = _plan_without_violation(new, code, subj)
        if dropped is None:
            continue
        new = dropped
        _log(log, "drop", "gear", subj, code)
    return new, new != plan


def _pool_of(ctx, tree: str, group: str):
    return (ctx.catalog_pools.get("destinies" if group == "destinies" else "trees") or {}).get(tree)


def _item_weight(ctx, tree: str, internal: str, group: str) -> tuple[float, list]:
    """(weight, supporting KB ids) of an element: floor + 3 x relative KB frequency in the engine's pool."""
    pool = _pool_of(ctx, tree, group)
    if not pool:
        return KB_ITEM_FLOOR, []
    top = max((v["freq"] for v in pool["items"].values()), default=1) or 1
    it = pool["items"].get(internal)
    if not it:
        return KB_ITEM_FLOOR, []
    return KB_ITEM_FLOOR + 3.0 * it["freq"] / top, list(it.get("ids") or [])
