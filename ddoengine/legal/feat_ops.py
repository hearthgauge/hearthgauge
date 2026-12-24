"""Constructive primitives for access, stats and feats: ``apply_access``, ``canonical_key``, ``allocate_stats``, ``feat_options``,
``schedule_feats``. Depends on ``rules``, ``access``, ``legal_index`` and ``model``."""
from __future__ import annotations

import collections
import copy
import hashlib
import json

from .. import buildmodel as bm
from .. import cache
from ..stats import tome_cap
from .rules import ABILITIES, ABILITY_RAISE_LEVELS, POINT_COST
from .legal_index import LegalIndex, _Report, _feat
from .access import Access
from .model import _Model, _describe, _eff_groups, _feat_fits, _owned_counter, _slot_of, _slot_options


# --------------------------------------------------------------------------- constructive primitives: access, stats, key

def apply_access(build, access: Access):
    """Copy of ``build`` whose declarations follow ``access``: past lives (when the access fixes them), ability tomes, racial /
    universal AP tomes, destiny bonus and point buy. Never mutates ``build``."""
    nb = copy.deepcopy(build)
    t = dict(nb.tomes or {})
    t.pop("racial_ap_total", None)
    t.update({a: int(access.tomes.get(a, 0)) for a in ABILITIES})
    t["racial_ap"] = int(access.racial_ap_tomes)
    t["universal_ap"] = int(access.universal_ap_tomes)
    t["destiny_points"] = int(access.destiny_bonus)
    nb.tomes = t
    if access.past_lives is not None:
        nb.past_lives = copy.deepcopy(access.past_lives)
        for k in ("class", "race", "epic", "iconic"):
            nb.past_lives.setdefault(k, {})
    nb.warnings = [w for w in (nb.warnings or []) if not str(w).startswith(("[past_lives]", "[tomes]"))]
    if nb.point_buy is None or int(nb.point_buy) > access.point_buy:
        nb.point_buy = int(access.point_buy)
    return nb


def canonical_key(build) -> str:
    """Order-independent fingerprint of the build skeleton (no gear): sorted entries, feats by (level, name), slot labels and
    name / url / source / raw / warnings excluded. Class order is kept (it drives the feat timeline)."""
    def entries(lst):
        return sorted((e.get("tree"), e.get("internal") or e.get("item"), e.get("selection") or "", int(e.get("ranks") or 0))
                      for e in lst or [])
    payload = {
        "race": build.race, "alignment": build.alignment, "level": build.level, "cbl": list(build.classes_by_level or []),
        "feats": sorted((int(f.get("level") or 0), f.get("name")) for f in build.feats or []),
        "enh": entries(build.enhancements), "dest": entries(build.destinies), "reaper": entries(build.reaper),
        "pb": build.point_buy, "stats": sorted((build.base_stats or {}).items()),
        "ups": sorted((int(k), v) for k, v in (build.ability_level_ups or {}).items()),
        "tomes": sorted((k, int(v)) for k, v in (build.tomes or {}).items() if isinstance(v, (int, float))),
        "lives": {k: sorted((n, int(c)) for n, c in (v or {}).items()) for k, v in sorted((build.past_lives or {}).items())},
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def allocate_stats(build, needs, priority, access=None, data=None) -> dict:
    """Creation scores and ability raises that satisfy ``needs`` and spend the point-buy pool by ``priority``.

    ``needs``: ``{ability: [(threshold, level), ...]}`` (total ability value required at a character level, tomes capped by
    level); ``priority``: abilities in order of importance. Returns ``{"base_stats", "ability_level_ups", "unmet"}`` and never
    exceeds the pool. Raises first satisfy the needs at the latest allowed level; the rest go to the first priority ability.
    """
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    pool = int(build.point_buy or acc.point_buy)
    race = D.races.get(build.race) or {}
    rmods = {full: (race.get("abilities") or {}).get(short, 0) for short, full in bm.ABILITY_ABBR.items()}
    tomes = {a: int((acc.tomes or {}).get(a, 0)) for a in ABILITIES}
    prio = [a for a in priority if a in ABILITIES] + [a for a in ABILITIES if a not in priority]
    base = {a: 8 for a in ABILITIES}
    ups: dict[int, str] = {}
    free = list(ABILITY_RAISE_LEVELS)

    def value(a, L):
        return base[a] + rmods.get(a, 0) + sum(1 for lv, x in ups.items() if x == a and lv <= L) + min(tomes[a], tome_cap(L))

    def cost():
        return sum(POINT_COST[v] for v in base.values())

    unmet = []
    flat = sorted(((L, thr, a) for a, lst in (needs or {}).items() for thr, L in lst))
    for L, thr, a in flat:
        while value(a, L) < thr:
            avail = [lv for lv in free if lv <= L]
            if avail:
                lv = max(avail)
                free.remove(lv)
                ups[lv] = a
            elif base[a] < 18 and cost() - POINT_COST[base[a]] + POINT_COST[base[a] + 1] <= pool:
                base[a] += 1
            else:
                unmet.append({"ability": a, "needed": thr, "level": L, "best_reachable": value(a, L)})
                break
    for lv in free:                                  # the rest of the raises go to the key ability
        ups[lv] = prio[0]
    caps = [18, 16, 15, 14, 12, 10]          # [D] target creation scores by priority rank, 2026-11-06
    for cap_list in (caps, [18] * 6):        # second pass spends what is left up to 18
        for rank, a in enumerate(prio):
            cap = cap_list[min(rank, len(cap_list) - 1)]
            while base[a] < cap and cost() - POINT_COST[base[a]] + POINT_COST[base[a] + 1] <= pool:
                base[a] += 1
    return {"base_stats": base, "ability_level_ups": dict(sorted(ups.items())), "unmet": unmet}


def feat_options(build, slot, *, owned=None, data=None, access=None) -> list[str]:
    """Feats legal in one slot (``{"level","type"}``, ``(level, type)`` or a type name) given the earlier picks ``owned``."""
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    m = _Model(build, D, acc, _Report(acc.mode))
    L, typ = _slot_of(slot)
    return _slot_options(m, L, typ, m.owned_at(L, _owned_counter(owned)))


def _pending_feats(D, wanted) -> tuple:
    """Normalise the ``wanted`` list of :func:`schedule_feats` into ``(pending, unplaced)``: ``pending`` rows are
    ``{"ft", "types"}``, ``unplaced`` already holds the names the cache does not know."""
    pending, unplaced = [], []
    for w in wanted:
        name, types = (w, None) if isinstance(w, str) else ((w[0], w[1]) if isinstance(w, (tuple, list)) else (w["name"], w.get("types")))
        ft = _feat(D, name)
        if ft is None:
            unplaced.append({"name": name, "reason": "unknown", "detail": {}})
            continue
        types = {types} if isinstance(types, str) else (set(types) if types else None)
        pending.append({"ft": ft, "types": types})
    return pending, unplaced


def _slot_candidates(m: "_Model", supply: list, slot: dict, pending: list, owned: collections.Counter, needed_by: collections.Counter) -> list:
    """Pending feats that can take ``slot`` now, as ``(alternative slot types, -pending feats needing it, name, row)``."""
    idx = m.idx
    L = slot["level"]
    ctx_owned = m.owned_at(L, owned)
    ctx = m.ctx(L, ctx_owned)
    cands = []
    for it in pending:
        ft = it["ft"]
        if it["types"] and slot["type"] not in it["types"]:
            continue
        if not _feat_fits(idx, ft, slot["type"], _eff_groups(ft, ctx)):
            continue
        if ctx_owned.get(ft["name"], 0) >= int(ft.get("max_times") or 1):
            continue
        if m.unmet(ft.get("requirements"), ctx):
            continue
        alt = len({s["type"] for s in supply if _feat_fits(idx, ft, s["type"], ft.get("groups")) and
                   (not it["types"] or s["type"] in it["types"])})
        cands.append((alt, -needed_by.get(ft["name"], 0), ft["name"], it))
    return cands


def _unplaced_feat(m: "_Model", build, it: dict, supply: list, fctx) -> dict:
    """Why a pending feat found no slot: ``{"name","reason","detail"}`` with reason ``no_slot_of_type | ability | never_satisfiable |
    slots_exhausted``."""
    idx = m.idx
    ft = it["ft"]
    fits_any = any(_feat_fits(idx, ft, s["type"], _eff_groups(ft, fctx)) and (not it["types"] or s["type"] in it["types"])
                   for s in supply)
    if not fits_any:
        return {"name": ft["name"], "reason": "no_slot_of_type", "detail": {"types": sorted(it["types"] or ft.get("groups") or [])}}
    um = m.unmet(ft.get("requirements"), fctx)
    ab = next((r for k, r in um if k == "all" and r["type"] == "Ability"), None)
    if ab is not None:
        name = bm.ABILITY_ABBR.get(str(ab["item"][0])[:3].lower(), ab["item"][0])
        free = len(ABILITY_RAISE_LEVELS) - len(build.ability_level_ups or {})
        return {"name": ft["name"], "reason": "ability",
                "detail": {"ability": name, "needed": ab.get("value"),
                           "best_reachable": m.abilities_at(m.level).get(name, 0) + max(0, free)}}
    if um:
        return {"name": ft["name"], "reason": "never_satisfiable", "detail": {"unmet": _describe(um)}}
    return {"name": ft["name"], "reason": "slots_exhausted", "detail": {}}


def schedule_feats(build, wanted, *, slots=None, access=None, data=None) -> dict:
    """Place wanted feats into slots by forward list scheduling over ``(level, order)``.

    ``wanted``: feat names, ``(name, slot types)`` tuples or ``{"name", "types"}`` dicts. Returns ``{"placed": [{"level","slot",
    "name"}], "unplaced": [{"name","reason","detail"}]}`` with reasons ``no_slot_of_type | never_satisfiable | slots_exhausted |
    ability | unknown``. Candidates of a slot are ordered by (fewest alternative slot types, number of pending feats that need
    them, name); same-level order is free.
    """
    D = data if data is not None else cache.load()
    acc = access or Access.from_build(build)
    m = _Model(build, D, acc, _Report(acc.mode))
    idx = m.idx
    supply = sorted((dict(s) for s in (slots if slots is not None else m.supply)), key=lambda s: (s["level"], s.get("order", 0)))
    pending, unplaced = _pending_feats(D, wanted)
    needed_by = collections.Counter()
    for it in pending:
        for pre in _prereq_closure(idx, it["ft"]["name"]):
            needed_by[pre] += 1
    owned: collections.Counter = collections.Counter()
    placed = []
    for slot in supply:
        if not pending:
            break
        cands = _slot_candidates(m, supply, slot, pending, owned, needed_by)
        if not cands:
            continue
        cands.sort(key=lambda c: c[:3])
        it = cands[0][3]
        pending.remove(it)
        owned[it["ft"]["name"]] += 1
        placed.append({"level": slot["level"], "slot": slot["type"], "name": it["ft"]["name"]})
    final_owned = m.owned_at(m.level, owned)
    fctx = m.ctx(m.level, final_owned)
    for it in pending:
        unplaced.append(_unplaced_feat(m, build, it, supply, fctx))
    return {"placed": placed, "unplaced": unplaced}


def _prereq_closure(idx: LegalIndex, name: str) -> set:
    seen, stack = set(), [name]
    while stack:
        n = stack.pop()
        for p in idx.feat_prereqs.get(n, ()):
            if p not in seen:
                seen.add(p)
                stack.append(p)
    return seen
