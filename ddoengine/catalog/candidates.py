"""Candidate pools (trees, feats, splits, tree templates, feat chains) mined from the KB for one engine and intent.

Depends on ``core``, ``kb`` and ``access``. Entry points: :func:`pools`, :func:`pool_sizes`, :func:`splits`, :func:`feat_weights`,
:func:`tree_templates`, :func:`feat_chain`, :func:`buyable`.
"""
from __future__ import annotations

import itertools
from collections import Counter, defaultdict

from .. import cache
from .core import (
    ALLOW_DUPLICATE_NAMES, CatalogError, FEAT_FREQ_WEIGHT, FEAT_UNIFORM_WEIGHT, FROZEN_SLOT_TYPES, MIN_ENGINE_SEEDS,
    RING_SLOTS, TEMPLATE_GREEDY_AP, _POOLS, _data, _field, _sibling,
)
from .kb import _CATALOG, _dup_names, _records, _tree_index, build_catalog, kb_ids
from .access import _tier, access_ok, allowed_classes, allowed_races


# --------------------------------------------------------------------------- pools
def _median(xs):
    xs = sorted(xs)
    if not xs:
        return 0
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def _split_key(split: dict) -> tuple:
    return tuple(sorted(split.items(), key=lambda kv: (-kv[1], kv[0])))


def _pool_cache_key(engine: str, intent) -> tuple:
    return (_CATALOG.get("hash"), engine, _tier(intent), tuple(_field(intent, "races", None) or ()),
            tuple(sorted(_field(intent, "ban_classes", ()) or ())), tuple(sorted(_field(intent, "packs", ()) or ())))


def _tree_pool(field: str, all_ids: list, by_id: dict, data, dups: set, intent) -> dict:
    """Enhancement (``enh``) or destiny (``dest``) trees mined from the KB builds ``all_ids``: frequency, support ids, median AP and per-item counts."""
    out: dict = {}
    for rid in all_ids:
        r = by_id[rid]
        seen = defaultdict(list)
        for e in r[field]:
            seen[e[0]].append(e)
        for tname, entries in seen.items():
            if not access_ok("tree", tname, intent):
                continue
            t = out.setdefault(tname, {"freq": 0, "ids": [], "kind": data.trees.get(tname, {}).get("kind"),
                                       "aps": [], "items": {}})
            t["freq"] += 1
            t["ids"].append(rid)
            t["aps"].append(sum(e[7] for e in entries))
            counted: set = set()
            for e in entries:
                if e[1] is None:        # unresolved internal name: all such entries would merge into one bogus item
                    continue
                it = t["items"].setdefault(e[1], {"item": e[2], "tier": e[5], "min_spent": e[6], "freq": 0, "ids": [],
                                                  "ranks": Counter(), "selections": Counter(),
                                                  "dup_name": e[2] in dups})
                if e[1] not in counted:         # a frequency counts builds, not copies
                    counted.add(e[1])
                    it["freq"] += 1
                    it["ids"].append(rid)
                it["ranks"][e[4]] += 1
                if e[3]:
                    it["selections"][e[3]] += 1
    for t in out.values():
        t["ap_median"] = _median(t.pop("aps"))
        for it in t["items"].values():
            it["ranks"] = {str(k): v for k, v in sorted(it["ranks"].items())}
            it["selections"] = dict(sorted(it["selections"].items(), key=lambda kv: (-kv[1], kv[0])))
    return dict(sorted(out.items(), key=lambda kv: (-kv[1]["freq"], kv[0])))


def _desc(c: Counter) -> dict:
    return dict(sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))


def _mine_classes_races_splits(all_ids: list, by_id: dict, classes_ok: set, races_ok: set) -> tuple:
    """Class, race and class-split frequencies of the KB builds ``all_ids`` restricted to the accessible classes and races, with their support ids."""
    sup_classes: dict = defaultdict(list)
    sup_races: dict = defaultdict(list)
    classes: Counter = Counter()
    races: Counter = Counter()
    splits_: dict = {}
    for rid in all_ids:
        r = by_id[rid]
        for c in r["split"]:
            if c in classes_ok:
                classes[c] += 1
                sup_classes[c].append(rid)
        if r["race"] in races_ok:
            races[r["race"]] += 1
            sup_races[r["race"]].append(rid)
        if all(c in classes_ok for c in r["split"]):
            k = _split_key(r["split"])
            s = splits_.setdefault(k, {"split": dict(k), "order": r["class_order"], "freq": 0, "ids": []})
            s["freq"] += 1
            s["ids"].append(rid)
    return classes, races, splits_, sup_classes, sup_races


def _mine_feats(all_ids: list, by_id: dict) -> tuple:
    """``({slot_type: Counter of feats}, {slot_type: {feat: ids}})`` over the KB builds ``all_ids`` (Alter Dark Gift slot and trailing-space feats excluded, D14)."""
    sup_feats: dict = defaultdict(lambda: defaultdict(list))
    feats: dict = defaultdict(Counter)
    for rid in all_ids:
        once: set = set()
        for _lvl, name, slot in by_id[rid]["feats"]:
            stype = slot or "Unlabelled"
            if stype in FROZEN_SLOT_TYPES or not name or name.endswith(" "):
                continue
            if (stype, name) in once:       # a frequency counts builds, not copies
                continue
            once.add((stype, name))
            feats[stype][name] += 1
            sup_feats[stype][name].append(rid)
    return feats, sup_feats


def _mine_gear(all_ids: list, adq_ids: list, by_id: dict, data, intent) -> tuple:
    """Gear per slot, augments per type, filigrees, artifact filigrees (adequate-gear builds ``adq_ids``) and stances (all builds)."""
    gear_by_slot: dict = {}
    aug_by_type: dict = defaultdict(Counter)
    fil, art, stances = Counter(), Counter(), Counter()
    for rid in adq_ids:
        g = by_id[rid]["gear"]
        for slot, spec in g["slots"].items():
            item = spec["item"]
            if not access_ok("item", item, intent):
                continue
            for tslot in (RING_SLOTS if slot in RING_SLOTS else (slot,)):
                row = gear_by_slot.setdefault(tslot, {}).setdefault(
                    item, {"freq": 0, "augments": Counter(), "ids": [], "access": "permissive (D, unverified)"})
                if rid not in row["ids"]:
                    row["freq"] += 1
                    row["ids"].append(rid)
                    for a in spec["augments"]:
                        row["augments"][a] += 1
            for a in spec["augments"]:
                for typ in (data.augments.get(a, {}).get("type") or ["Unknown"]):
                    aug_by_type[typ][a] += 1
        for f in dict.fromkeys(g["filigrees"]):
            fil[f] += 1
        for f in dict.fromkeys(g["artifact_filigrees"]):
            art[f] += 1
    for rid in all_ids:
        for s in dict.fromkeys(by_id[rid]["stances"]):
            stances[s] += 1
    for slot_rows in gear_by_slot.values():
        for row in slot_rows.values():
            row["augments"] = dict(sorted(row["augments"].items(), key=lambda kv: (-kv[1], kv[0])))
    return gear_by_slot, aug_by_type, fil, art, stances


def pools(engine: str, intent=None) -> dict:
    """Candidate pools of an engine mined from its KB builds, filtered by the Intent's access (spec 7.1).

    Keys: ``classes`` {name: freq}, ``splits`` [{split, order, freq, ids}], ``races`` {name: freq}, ``trees`` and
    ``destinies`` {tree: {freq, ids, kind, ap_median, items: {internal: {...}}}}, ``feats`` {slot_type: {feat: freq}},
    ``gear_by_slot`` {slot: {item: {freq, augments, ids, access}}} (adequate-gear builds only), ``augments_by_type``,
    ``filigrees``, ``artifact_filigrees``, ``stances``, ``support`` (ids behind every int frequency) and ``meta``.
    Frequencies count builds. The "Alter Dark Gift" slot and trailing-space feats are excluded (D14).
    """
    build_catalog()
    key = _pool_cache_key(engine, intent)
    hit = _POOLS.get(key)
    if hit is not None:
        return hit
    data = cache.load()
    by_id = _records()
    all_ids = kb_ids(engine)
    adq_ids = kb_ids(engine, adequate=True)
    dups = _dup_names(data)
    classes_ok = set(allowed_classes(intent, data))
    races_ok = set(allowed_races(intent, data))
    classes, races, splits_, sup_classes, sup_races = _mine_classes_races_splits(all_ids, by_id, classes_ok, races_ok)
    feats, sup_feats = _mine_feats(all_ids, by_id)
    gear_by_slot, aug_by_type, fil, art, stances = _mine_gear(all_ids, adq_ids, by_id, data, intent)

    out = {
        "classes": _desc(classes), "races": _desc(races),
        "splits": sorted(splits_.values(), key=lambda s: (-s["freq"], _split_key(s["split"]))),
        "trees": _tree_pool("enh", all_ids, by_id, data, dups, intent), "destinies": _tree_pool("dest", all_ids, by_id, data, dups, intent),
        "feats": {k: _desc(v) for k, v in sorted(feats.items())},
        "gear_by_slot": {s: dict(sorted(rows.items(), key=lambda kv: (-kv[1]["freq"], kv[0])))
                         for s, rows in sorted(gear_by_slot.items())},
        "augments_by_type": {k: _desc(v) for k, v in sorted(aug_by_type.items())},
        "filigrees": _desc(fil), "artifact_filigrees": _desc(art), "stances": _desc(stances),
        "support": {"classes": dict(sup_classes), "races": dict(sup_races),
                    "feats": {k: dict(v) for k, v in sup_feats.items()}},
        "meta": {"engine": engine, "n_builds": len(all_ids), "n_adequate": len(adq_ids), "ids": all_ids,
                 "adequate_ids": adq_ids, "content": _tier(intent), "thin": len(adq_ids) < MIN_ENGINE_SEEDS},
    }
    _POOLS[key] = out
    return out


def pool_sizes(engine: str, intent=None) -> dict:
    """Counts used in the report: builds, distinct feats, enhancement items, destiny items, gear items per slot."""
    p = pools(engine, intent)
    return {
        "builds": p["meta"]["n_builds"], "adequate_builds": p["meta"]["n_adequate"],
        "classes": len(p["classes"]), "races": len(p["races"]), "splits": len(p["splits"]),
        "trees": len(p["trees"]), "destinies": len(p["destinies"]),
        "feats_distinct": len({n for v in p["feats"].values() for n in v}),
        "enhancement_items": len({(t, i) for t, v in p["trees"].items() for i in v["items"]}),
        "destiny_items": len({(t, i) for t, v in p["destinies"].items() for i in v["items"]}),
        "gear_items_per_slot": {s: len(v) for s, v in p["gear_by_slot"].items()},
        "gear_items_total": len({i for v in p["gear_by_slot"].values() for i in v}),
        "filigrees": len(p["filigrees"]), "artifact_filigrees": len(p["artifact_filigrees"]),
    }


def buyable(tree: str, internal: str, data=None) -> bool:
    """False for an element whose display name is duplicated in the cache while ``ALLOW_DUPLICATE_NAMES`` is False (D14)."""
    if ALLOW_DUPLICATE_NAMES:
        return True
    data = _data(data)
    it = _tree_index(data).get((tree, internal))
    return bool(it) and it["name"] not in _dup_names(data)


# --------------------------------------------------------------------------- splits, feats, templates
def splits(engine: str, intent=None, rng=None) -> list[dict]:
    """Class splits of an engine from the KB, most frequent first; with ``rng`` a weighted shuffle (weight = freq).

    ``intent.must_classes``: only splits that contain them; when the KB has none, up to 5 *synthetic* splits are made by
    giving the replaced class's levels to the missing class (``synthetic: True``, level D, legality is checked later).
    """
    p = pools(engine, intent)
    must = list(_field(intent, "must_classes", ()) or ())
    have = [s for s in p["splits"] if all(m in s["split"] for m in must)]
    out = [dict(s, synthetic=False) for s in have]
    if must and not have:
        ok = set(allowed_classes(intent))
        for s in p["splits"][:5]:
            split = dict(s["split"])
            for m in must:
                if m in split or m not in ok:
                    continue
                victim = min((c for c in split if c not in must), key=lambda c: (split[c], c), default=None)
                if victim is None:
                    break
                split[m] = split.pop(victim)
            if all(m in split for m in must):
                order = [c for c in s["order"] if c in split] + [c for c in split if c not in s["order"]]
                out.append({"split": split, "order": order, "freq": 0, "ids": list(s["ids"]), "synthetic": True, "level": "D"})
    if rng is not None and out:
        keyed = [((rng.random() ** (1.0 / max(s["freq"], 0.5))), i, s) for i, s in enumerate(out)]
        out = [s for _, _, s in sorted(keyed, key=lambda t: (-t[0], t[1]))]
    return out


def _feat_universe(slot_type: str, data) -> list[str]:
    """Feat names that can occupy a slot type: cache group (E) plus the ``choices`` lists of class and race slots (E)."""
    names = {n for n, f in data.feats.items() if slot_type in (f.get("groups") or [])}
    for src in itertools.chain(data.classes.values(), data.races.values()):
        for s in src.get("feat_slots") or []:
            if s.get("type") == slot_type:
                names.update(s.get("choices") or [])
    return sorted(n for n in names if n in data.feats and not n.endswith(" "))


def feat_weights(engine: str, slot_type: str, intent=None) -> dict:
    """Feat name -> weight in [0, 1] for a slot type: 0.4 uniform floor + 0.6 x (KB frequency / max frequency) (D21, level D).

    Options are the cache feats allowed in the slot type (group or choices); feats the engine's KB builds took in that
    slot type but that the cache does not list under it are added too. The frozen "Alter Dark Gift" slot gives ``{}``.
    """
    if slot_type in FROZEN_SLOT_TYPES:
        return {}
    data = cache.load()
    freq = pools(engine, intent)["feats"].get(slot_type, {})
    names = sorted(set(_feat_universe(slot_type, data)) | set(freq))
    top = max(freq.values()) if freq else 0
    return {n: round(FEAT_UNIFORM_WEIGHT + (FEAT_FREQ_WEIGHT * freq.get(n, 0) / top if top else 0.0), 6)
            for n in names if access_ok("feat", n, intent)}


def tree_templates(engine: str, tree: str, split: dict | None = None, *, budget: int = TEMPLATE_GREEDY_AP) -> list[dict]:
    """Purchase sets of a tree used by the engine's KB builds, ordered by support, entries ordered by (min_spent, tier).

    Each template: ``{"tree","entries":[{internal,item,selection,ranks,tier,min_spent,ap,dup_name}],"ap","freq","ids","source"}``.
    ``split`` (a class-level dict) prefers builds with the same class set. When no KB build of the engine uses the tree,
    builds of any engine are used (source ``kb-other-engine``); when none does, a greedy template (cores then the
    cheapest closed items by (min_spent, tier), ``budget`` AP) is returned with ``source: "greedy"`` and
    ``closure_required: True``. Entries whose display name is duplicated in the cache are kept but flagged ``dup_name``.
    """
    by_id = _records()
    data = cache.load()
    dups = _dup_names(data)

    def templates(ids: list[str], source: str) -> list[dict]:
        groups: dict = {}
        for rid in ids:
            r = by_id[rid]
            ents = sorted((e for e in r["enh"] + r["dest"] if e[0] == tree), key=lambda e: (e[6], e[5], e[1] or ""))
            if not ents:
                continue
            key = tuple((e[1], e[3], e[4]) for e in ents)
            g = groups.setdefault(key, {
                "tree": tree, "freq": 0, "ids": [], "source": source,
                "entries": [{"internal": e[1], "item": e[2], "selection": e[3], "ranks": e[4], "tier": e[5],
                             "min_spent": e[6], "ap": e[7], "dup_name": e[2] in dups} for e in ents],
                "ap": sum(e[7] for e in ents)})
            g["freq"] += 1
            g["ids"].append(rid)
        return sorted(groups.values(), key=lambda g: (-g["freq"], g["ap"], [e["internal"] or "" for e in g["entries"]]))

    ids = kb_ids(engine)
    if split:
        out = templates([i for i in ids if set(by_id[i]["split"]) == set(split)], "kb")
        if out:
            for t in out:
                t["split_match"] = True
            return out
    out = templates(ids, "kb")
    if out:
        for t in out:
            t["split_match"] = False
        return out
    out = templates([i for i in kb_ids() if i not in set(ids)], "kb-other-engine")
    if out:
        return out
    t = data.trees.get(tree)
    if t is None:
        raise CatalogError(f"unknown tree {tree!r}. Fix: use a tree name from cache.load().trees.")

    def closed(it) -> bool:
        reqs = it.get("requirements") or {}
        return not any(q.get("type") in ("Enhancement", "Exclusive") for q in (reqs.get("all") or []))

    legal = _sibling("legal")

    def first_sel(it):
        return ((it.get("selections") or [None])[0] or {}).get("name")

    def gate(it) -> int:
        """AP the element needs spent, under its first selection (the selection's own gate counts)."""
        if legal is None:
            return int(it.get("min_spent") or 0)
        return legal.legal_index._item_min_spent(it, first_sel(it))

    items = sorted(t["items"], key=lambda it: (0 if "Core" in (it.get("internal") or "") else 1,
                                               gate(it), int(it.get("tier") or 0), it.get("internal") or ""))
    entries, spent = [], 0
    for it in items:
        core = "Core" in (it.get("internal") or "")
        cost = (it.get("costs") or [1])[0]
        if not core and (spent + cost > budget or not closed(it)):
            continue
        entries.append({"internal": it["internal"], "item": it["name"], "selection": first_sel(it), "ranks": 1,
                        "tier": int(it.get("tier") or 0), "min_spent": gate(it), "ap": cost,
                        "dup_name": it["name"] in dups})
        spent += cost
    return [{"tree": tree, "entries": entries, "ap": spent, "freq": 0, "ids": [], "source": "greedy", "closure_required": True}]


def feat_chain(goals, build=None) -> list[str]:
    """Ordered prerequisite closure of goal feats: prerequisites first, goals last (cheapest chain, E from the cache).

    Only Feat requirements are followed (ability, level, BAB and class gates are ``legal``'s job). For a ``one_of``
    group, a member the build already owns or the chain already contains wins; otherwise the member with the shortest
    chain (ties: name). Feats the build already owns are left out. Unknown feats raise CatalogError.
    """
    data = cache.load()
    owned = ({f.get("name") if isinstance(f, dict) else f for f in (getattr(build, "feats", None) or [])}
             if build is not None else set())
    chain: list[str] = []

    def feat_reqs(name: str) -> tuple:
        req = (data.feats.get(name) or {}).get("requirements") or {}
        allf = [i for q in (req.get("all") or []) if q.get("type") == "Feat" for i in (q.get("item") or [])]
        oneof = [[i for q in g if q.get("type") == "Feat" for i in (q.get("item") or [])] for g in (req.get("one_of") or [])]
        return allf, [g for g in oneof if g]

    def size(name: str, seen: frozenset) -> int:
        if name in owned or name in chain:
            return 0
        if name in seen:
            return 99
        allf, oneof = feat_reqs(name)
        total = 1 + sum(size(f, seen | {name}) for f in allf)
        for g in oneof:
            total += min(size(f, seen | {name}) for f in g)
        return total

    def visit(name: str, stack: tuple) -> None:
        if name not in data.feats:
            raise CatalogError(f"unknown feat {name!r}. Fix: use a feat name from cache.load().feats.")
        if name in owned or name in chain or name in stack:
            return
        allf, oneof = feat_reqs(name)
        for f in sorted(allf):
            visit(f, stack + (name,))
        for g in oneof:
            if any(f in owned or f in chain for f in g):
                continue
            pick = min(sorted(g), key=lambda f: (size(f, frozenset(stack) | {name}), f))
            visit(pick, stack + (name,))
        chain.append(name)

    for goal in ([goals] if isinstance(goals, str) else list(goals)):
        visit(goal, ())
    return chain
