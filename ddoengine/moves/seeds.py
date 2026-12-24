"""Seeds: ``seed_candidate`` turns a seed record into a legal Candidate (repair, normalise, fill) and ``fit_gear`` fits the gear of
an access-limited seed. Depends on ``commit``, ``fill``, ``selections`` and the repair modules."""
from __future__ import annotations

import collections
import dataclasses

from .. import catalog, export, gear, legal, objectives

from .constants import GEAR_NEVER_TOLERATED, FIT_GEAR_ROWS, FIT_GEAR_KB_ROWS, RETIRE_BY_VALUE
from .core import (
    Prov, Candidate, make_candidate, _feat_entry, _sorted_feats, _kb_origin, _rec, _parent_ids, components, _compact,
    _reconcile,
)
from .gate import _gear_report, _gear_ok, _intent_violation, _fit_augments, _worn, _put_item, _tier1_feasibility
from .repair_steps import _ml_cap, _item_usable
from .repair_feats import _fill_empty_slots, empty_feat_slots
from .selections import normalize
from .fill import _fill_default_score
from .commit import fill_unspent, repair, _commit, _finalize

def _static_fill(cand, ctx):
    """``cand`` with its fillable empty feat slots filled by weight (``_fill_empty_slots``); ``cand`` itself when there is none or the result
    is not legal. Provenance: ``repair:feat.slot_empty``."""
    if cand is None or not empty_feat_slots(cand.build, ctx):
        return cand
    log: list = []
    entries = _sorted_feats(_fill_empty_slots(cand.build, list(cand.build.feats or []), ctx, log, by_value=RETIRE_BY_VALUE))
    nb = dataclasses.replace(cand.build, feats=entries)
    if not log or not ctx.check(nb)["ok"]:
        return cand
    old = collections.Counter((int(f["level"]), f["name"]) for f in cand.build.feats or [])
    recs = []
    for f in nb.feats:
        k = (int(f["level"]), f["name"])
        if old.get(k, 0) > 0:
            old[k] -= 1
        else:
            recs.append(_rec("feat", f"{f['name']}@{int(f['level'])}", "repair:feat.slot_empty", "repair", (), added=True))
    return _reconcile(cand.prov, Candidate(nb, cand.gear, _compact(tuple(cand.prov) + tuple(recs)), objectives.fingerprint(nb)), ctx, "static_fill")


def _fill_gift_upgrade(cand, ctx):
    """``cand`` with the level-30 "Dark Gift Upgrade" slot filled by "Enhanced <gift>" when the build holds the dark gift (a shrine gift in the
    Alter Dark Gift slot, or the race's own Dark Gift feat) and the slot is empty; ``cand`` itself otherwise (round 4, change request of the
    legal fixer, src#maint-notes-legal 15.2: a Duergar with Form of Pain left the slot empty and the +10 PRR / MRR of Enhanced Form of Pain unspent).
    The slot is a frozen gene (D14), so only a seed can take the feat: the search then carries it. The feat comes from ``legal.feat_options``
    (the base gift is a prerequisite, so only a held gift qualifies); several candidates go to the higher KB weight, then the name."""
    if cand is None:
        return cand
    b = cand.build
    held = {f.get("name") for f in b.feats or [] if f.get("slot") in ("Alter Dark Gift", "Dark Gift")}
    empty = [(int(lv), t) for lv, t in ctx.check(b)["budgets"]["feat_slots"]["empty"] if t == "Dark Gift Upgrade"]
    if not held or not empty:
        return cand
    lv, typ = empty[0]
    owned = [f["name"] for f in ctx.check(b, "full").get("schedule", {}).get("feats", []) if int(f["level"]) < lv]
    names = {f.get("name") for f in b.feats or []}
    opts = [n for n in legal.feat_options(b, {"level": lv, "type": typ}, owned=owned, access=ctx.access, data=ctx.data) if n not in names]
    if not opts:
        return cand
    new = sorted(opts, key=lambda n: (-ctx.feat_weight(n, typ), n))[0]
    entries = _sorted_feats(list(b.feats or []) + [_feat_entry(b, lv, new, typ)])
    nb = dataclasses.replace(b, feats=entries)
    if not ctx.check(nb)["ok"]:
        return cand
    rec = _rec("feat", f"{new}@{lv}", "repair:feat.slot_empty", "repair", (), added=True)
    out = Candidate(nb, cand.gear, _compact(tuple(cand.prov) + (rec,)), objectives.fingerprint(nb))
    return _reconcile(cand.prov, out, ctx, "gift_upgrade")


def _fit_gear_rows(cur, ctx, slot: str, entry, max_rows: int, max_ml) -> list:
    """The candidate items tried in ``slot`` by :func:`fit_gear`: up to ``FIT_GEAR_KB_ROWS`` KB rows, then tier rows, at most ``max_rows``."""
    cap = _ml_cap(ctx, max_ml)
    pool = [r for r in catalog.gear_pool(ctx.engine, slot, ctx.intent, race=cur.build.race, max_ml=cap)
            if (entry is None or r["item"] != entry.item) and r["item"] not in _worn(cur.gear) and int(r.get("min_level") or 0) <= cap
            and _item_usable(ctx, cur.build, cur.gear, slot, r["item"], max_ml=cap)]
    kb_rows = [r for r in pool if r["source"] != "tier"][:FIT_GEAR_KB_ROWS]
    return kb_rows + [r for r in pool if r["source"] == "tier"][:max(0, max_rows - len(kb_rows))]


def _best_gear_row(cur, ctx, slot: str, entry, rows_: list, score):
    """``(key, row, plan)`` of the best row of ``rows_`` by ``(score, KB frequency, item)`` among the plans that pass the gear rules, or ``None``."""
    best = None
    for r in rows_:
        texts = [a for a, _f in sorted(r["augments"].items(), key=lambda kv: (-kv[1], kv[0]))] + list(entry.augments if entry else ())
        plan = _put_item(cur.gear, slot, r["item"], _fit_augments(ctx, r["item"], texts), ctx)
        b2 = dataclasses.replace(cur.build, gear_text=plan.text())       # what ``cur.with_gear(plan).build`` is, without the fingerprint nobody reads here
        if not _gear_ok(plan, b2, ctx):
            continue
        val = score(b2)
        key = (val, float(r["freq"]), r["item"])
        if best is None or key > best[0]:
            best = (key, r, plan)
    return best


def fit_gear(cand, ctx, slots=None, score=None, *, max_rows: int = FIT_GEAR_ROWS, until_feasible: bool = False,
             max_ml: int | None = None) -> tuple["Candidate", list[dict]]:
    """One greedy pass over the armour slots on the tier-1 objective (``scalar - 3 x violation``, so an infeasible build climbs toward
    feasibility): for each slot, up to ``max_rows`` items of ``catalog.gear_pool`` (``FIT_GEAR_KB_ROWS`` from the KB rows, the rest from the
    tier rows of a restricted content tier) are tried in place of the worn one, and the best is kept when it beats the current build.
    ``slots`` (default: all armour slots) are visited in the order given, so the slots ``conform`` emptied or filled with a stand-in come
    first. Weapons are never touched (a weapon family is the engine). Used by :func:`seed_candidate` for a seed that is infeasible after
    ``catalog.conform`` replaced its gear (round 3, section 6 item 8 of src#maint-generator-eval: every f2p caster seed was ``fragile``
    because ``conform`` could only choose among items worn by premium KB builds; a search that moves one slot at a time never crossed the
    hard floor from there). Returns ``(candidate, rows)``, ``rows`` = ``{"slot","item","was","gain","evals"}`` per slot changed.
    ``until_feasible=True`` stops as soon as the build is feasible (the search takes over from there).
    ``max_ml`` (round 7, keyword-only): item-level ceiling of the pool (default ``ctx.max_ml``, then the level cap 36); an item above it
    is neither listed by ``catalog.gear_pool`` nor accepted by ``_item_usable``.
    Deterministic; provenance: the usual gear record (``polish:gear``), origin ``kb:`` / ``template:kit-`` or ``improvised:gear_fit``."""
    score = score or _fill_default_score(ctx)
    order = list(slots) if slots is not None else [x for x in gear.PROFILE_SLOTS if x not in ("Weapon1", "Weapon2")]
    cur, base, out = cand, score(cand.build), []
    for slot in order:
        if slot in ("Weapon1", "Weapon2", "Quiver"):
            continue
        entry = cur.gear.entry(slot)
        rows_ = _fit_gear_rows(cur, ctx, slot, entry, max_rows, max_ml)
        best = _best_gear_row(cur, ctx, slot, entry, rows_, score)
        if best is None or best[0][0] <= base + 1e-9:
            continue
        r, plan = best[1], best[2]
        origin = f"template:kit-{ctx.engine}" if r["source"] == "kit" else _kb_origin(ctx, r.get("ids") or [], "gear_fit")
        rec = _rec("gear", slot, origin, "polish:gear", _parent_ids(cur), item=r["item"], was=entry.item if entry else None, source=r["source"])
        child = _commit(cur, cur.build, plan, [rec], ctx, "gear_swap", repair_ok=False)
        if child is None:
            continue
        out.append({"slot": slot, "item": r["item"], "was": entry.item if entry else None, "gain": float(best[0][0] - base), "evals": len(rows_)})
        cur, base = _finalize(child), best[0][0]
        if until_feasible and _tier1_feasibility(cur, ctx)[0]:
            break
    return cur, out


def seed_candidate(seed_record, ctx) -> Candidate | None:
    """Candidate of a ``catalog.seeds`` record; every component carries origin ``kb:<id8>`` (``seed:<id>`` for cold-start
    assemblies, ``template:kit-<engine>`` for gear replaced by the reference kit). An illegal seed is repaired; ``None`` when
    it cannot be repaired."""
    build, plan = seed_record["build"], seed_record["gear"]
    if not hasattr(plan, "ordered_slots"):
        plan = export.GearPlan.from_text(plan.text())
    sid, source = seed_record["id"], seed_record.get("source")
    base = f"kb:{sid}" if source in ("user", "reference", "kb", "related") else f"seed:{sid}"
    gear_origin = f"template:kit-{ctx.engine}" if seed_record.get("gear_source") == "kit" else base
    notes = len(seed_record.get("migration_log") or [])
    prov = [Prov(c, s, gear_origin if c in ("gear", "filigrees") else base, "seed", (base,),
                 {"source": source, "migration_notes": notes}) for c, s in components(build, plan)]
    cand = make_candidate(build, plan, prov)
    if not _gear_report(plan, build, ctx)["ok"]:
        ctx.gear_tolerated |= {(v["code"], str(v["subject"])) for v in _gear_report(plan, build, ctx)["violations"]
                               if v["severity"] == "error" and v["code"] not in GEAR_NEVER_TOLERATED}
        ctx.stats["seed_gear_not_ok"] += 1
    ctx.defer_fill = True                                       # the measured fill below is the seed's fill, not the search's table look-up
    try:
        out, _log_ = repair(cand, ctx)
    finally:
        ctx.defer_fill = False
    if out is not None:
        ctx.seeding = True
        try:
            out = normalize(out, ctx, leave_empty=True)          # round 3: a seed starts without dead feats and with sane choices; round 4: the freed feat slots stay empty ...
            out, _rows = fill_unspent(out, ctx)                  # ... B6/B7: a seed starts with every point spent and every fillable feat slot filled, the feats chosen by the tier-1 objective
            out = _static_fill(out, ctx)                         # a slot the scored fill left empty (no option raised the score) still gets the best legal feat by weight
            out = _fill_gift_upgrade(out, ctx)                   # round 4: the level-30 upgrade of a held dark gift (frozen gene: only the seed can take it)
        finally:
            ctx.seeding = False
    if out is not None and ctx.fit_gear_seeds:
        changed = [n for n in (seed_record.get("access_log") or []) if n.get("scope") == "gear"]
        if changed and not objectives.evaluate(out.build, ctx.intent, access=ctx.access)["feasible"]:
            first = [n["detail"]["slot"] for n in changed if (n.get("detail") or {}).get("slot")]
            rest = [x for x in gear.PROFILE_SLOTS if x not in first and x not in ("Weapon1", "Weapon2")]
            out, _rows = fit_gear(out, ctx, slots=first + rest, until_feasible=True)  # conform could only pick KB items: give the infeasible seed a chance to cross the floor
    if out is not None and source != "user" and _intent_violation(out.build, ctx):
        ctx.stats["seed_intent_violation"] += 1                 # F13: only an explicit user seed may start outside the intent
        return None
    return out
