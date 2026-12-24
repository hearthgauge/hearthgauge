"""Committing a move and the repair pipeline: ``_commit`` (legality, frozen genes, duplicates, repair, fill), ``repair``
(R1..R7 fixpoint), ``_apply_fill`` / ``fill_unspent`` and ``fill_empty_feats``. These four call each other, so they live together.
Depends on every repair module, ``fill``, ``selections`` and ``gate``."""
from __future__ import annotations

import collections
import dataclasses
import time

from .. import legal, objectives

from .constants import (
    FROZEN_FEAT_SLOTS, MAX_FIXPOINT_ROUNDS, FEAT_FILL_MAX_OPTIONS, FEAT_FILL_REPEAT_OPTIONS, FEAT_MEMORY_TOP,
    FEAT_FILL_FINAL_OPTIONS,
)
from .core import (
    Prov, component_key, Candidate, _sorted_feats, _trees_of, _kb_origin, _rec, _parent_ids, components,
    current_records, _compact, _reconcile, _rehome,
)
from .gate import _gear_ok, _is_legal, _errors, _log, _added_dup_names, _intent_violation, _iconic_conflict, _frozen_violation
from .repair_steps import _repair_classes, _repair_stats, _repair_trees, _shield_feats_needed, _repair_gear
from .repair_feats import (
    _prefer_usable, _fill_empty_slots, _repair_feats, _feat_support, _with_feats, empty_feat_slots, _fill_options,
    _with_feat_in_slot, _fill_pool,
)
from .selections import _normalize_selections, normalize
from .fill import unspent_points, _fill_default_score, _fill_build, _keep_origin

FEAT_FILL_SCORED_OP = "feat_fill_scored"          # the commit label of :func:`fill_empty_feats`, so ``commit:feat_fill`` counts only the operator's own draws
FEAT_FILL_OPS = ("feat_fill", FEAT_FILL_SCORED_OP)   # neither leaves a feat slot empty by design: both skip the empty-count guard of :func:`_commit`

def _apply_fill(cand, ctx, score=None, rep=None, feats: bool = False, measure: bool = False):
    """``(candidate, log, rows)`` after the final fill: the unspent points (:func:`_fill_build`), then, with ``feats=True``, the empty
    feat slots with a scored pass (:func:`fill_empty_feats`, at most ``FEAT_FILL_FINAL_OPTIONS`` feats per slot, blocked style chains
    last). The same object when there is nothing to do. Provenance: one ``repair:unspent`` record per changed tree / destiny / stats (not
    ``improvised``, so the quarantine never reverts a purchase that the budget rule demands)."""
    if ctx._filling or (cand.fp, feats) in ctx._fill_none:
        return cand, [], []
    memo_key = (cand.fp, feats, measure, id(ctx.fill_score)) if score is None else None      # an explicit score is never memoised
    if memo_key is not None and memo_key in ctx._fill_out:
        src_prov, out, log, rows = ctx._fill_out[memo_key]
        return _rehome(src_prov, out, cand, ctx, "fill_unspent"), log, rows
    rep = rep if rep is not None else ctx.check(cand.build)
    if not rep["ok"]:
        return cand, [], []
    un = unspent_points(rep)
    empties = [e for e in rep["budgets"]["feat_slots"]["empty"] if e[1] not in FROZEN_FEAT_SLOTS] if feats else []
    if not any(un.values()) and not empties:
        return cand, [], []
    ctx._filling = True
    try:
        log, rows = [], []
        out = cand
        nb = _fill_build(cand.build, ctx, score, log, rows, measure=measure, rep0=rep) if any(un.values()) else cand.build
        if nb is not cand.build:
            recs = _keep_origin(_diff_records(cand.build, cand.gear, nb, cand.gear, cand.prov, log, ctx), cand.prov, log)
            out = _reconcile(cand.prov, Candidate(nb, cand.gear, _compact(tuple(cand.prov) + tuple(recs)), objectives.fingerprint(nb)),
                             ctx, "fill_unspent")
        if empties:
            seen = list(out.prov)
            out, frows = fill_empty_feats(out, ctx, score or _fill_default_score(ctx), max_options=FEAT_FILL_FINAL_OPTIONS)
            rows += [dict(r, resource="feat", subject=r["feat"], tree=None, cost=1) for r in frows]
            # a feat the fill put in an empty slot is a repair, not an improvisation: the quarantine must not empty the slot again
            out = Candidate(out.build, out.gear, tuple(Prov(p.component, p.subject, "repair:feat.slot_empty", p.op, p.parents, p.detail)
                                                      if (p not in seen and p.component == "feat" and p.origin.startswith("improvised:")) else p
                                                      for p in out.prov), out.fp)
    finally:
        ctx._filling = False
    if out is cand:
        ctx._fill_none.add((cand.fp, feats))
        return cand, [], []
    ctx.stats["fill:candidates"] += 1
    if memo_key is not None:
        if len(ctx._fill_out) > 2048:
            ctx._fill_out.clear()
        ctx._fill_out[memo_key] = (tuple(cand.prov), out, log, rows)
    return out, log, rows


def fill_unspent(cand, ctx, score=None) -> tuple["Candidate", list[dict]]:
    """Final fill step (B6): no delivered build may leave heroic AP, destiny points or starting-stat points unspent while a legal
    purchase exists. ``repair`` and ``_commit`` call it, so ``generate`` needs no change; it is also public for a caller that wants
    the rows. ``score(build) -> float`` defaults to the engine's tier-1 objective (see :func:`_fill_build`). Returns ``(candidate,
    rows)``; ``rows`` holds ``{"resource": ap|dp|stat, "subject", "tree", "cost", "evals"}`` per purchase. A candidate with nothing
    to buy comes back unchanged. Empty feat slots are filled too (scored, blocked style chains last: B7). The candidate must be legal
    (an illegal one is returned unchanged)."""
    out, _log_, rows = _apply_fill(cand, ctx, score, feats=True, measure=True)
    return out, rows


def _tree_scopes(rep, ctx) -> tuple[bool, bool]:
    enh = dest = False
    for v in _errors(rep):
        c = v["code"]
        if c == "ap.budget":
            enh = True
        elif c == "dp.budget":
            dest = True
        elif c.startswith(("tree.", "item.")):
            tn = str(v["subject"]).split("/")[0]
            if ctx.kind(tn) == "destiny" and tn in ctx.data.trees:
                dest = True
            elif tn in ctx.data.trees:
                enh = True
            else:
                enh = dest = True
    return enh, dest


def _trees_signature(build, group: str, ctx) -> dict:
    return {t: sorted((e.get("internal"), int(e.get("ranks") or 1), e.get("selection") or "") for e in es)
            for t, es in _trees_of(build, group, ctx).items()}


def _repair_rec(out: list, cur: dict, comp: str, subj: str, reason: str, **detail) -> None:
    """Append the ``repair:<reason>`` record of one changed component to ``out``, linked to the record it replaces (``cur``)."""
    prev = cur.get(component_key(comp, subj))
    out.append(Prov(comp, subj, "repair:" + reason, "repair", (prev.origin,) if prev else (), dict(detail, **({"from": prev.origin} if prev else {}))))


def _diff_feat_records(out: list, cur: dict, old_build, new_build, log) -> None:
    """One record per feat entry the repair added (the reason of its ``add`` log entry, else an empty slot refilled)."""
    old_names = collections.Counter(f["name"] for f in old_build.feats or [])
    adds = {e["subject"]: e["reason"] for e in log if e["scope"] == "feat" and e["op"] == "add"}
    for f in new_build.feats or []:
        if old_names.get(f["name"], 0) <= 0:
            _repair_rec(out, cur, "feat", f"{f['name']}@{int(f['level'])}", adds.get(f["name"], "feat.slot_empty"))
        else:
            old_names[f["name"]] -= 1


def _diff_tree_records(out: list, cur: dict, old_build, new_build, log, ctx) -> None:
    """One record per enhancement tree and destiny whose purchases the repair changed, with what was added and dropped."""
    for group, comp in (("enhancements", "tree"), ("destinies", "destiny")):
        a, b = _trees_signature(old_build, group, ctx), _trees_signature(new_build, group, ctx)
        for t in sorted(b):
            if a.get(t) != b[t]:
                why = next((e["reason"] for e in log if e.get("detail", {}).get("tree") == t or e["subject"] == t), None) or \
                    ("dp.budget" if comp == "destiny" else "ap.budget")
                added = sorted({x[0] for x in b[t]} - {x[0] for x in a.get(t, [])})
                gone = sorted({x[0] for x in a.get(t, [])} - {x[0] for x in b[t]})
                _repair_rec(out, cur, comp, t, why, added=added, dropped=gone)


def _diff_records(old_build, old_plan, new_build, new_plan, cur_prov, log, ctx) -> list[Prov]:
    """Provenance of what a repair changed: one ``repair:<code>`` record per changed component."""
    reasons = collections.defaultdict(lambda: None)
    for e in log:
        reasons.setdefault((e["scope"], e["subject"]), e["reason"])
    first = {}
    for e in log:
        first.setdefault(e["scope"], e["reason"])
    cur = current_records(cur_prov)
    out = []
    if old_build.class_levels != new_build.class_levels:
        _repair_rec(out, cur, "class_split", "split", first.get("class", "class.max3"))
    if old_build.alignment != new_build.alignment:
        _repair_rec(out, cur, "alignment", new_build.alignment or "", "alignment.invalid")
    if (old_build.base_stats, old_build.ability_level_ups, old_build.tomes, old_build.point_buy) != \
            (new_build.base_stats, new_build.ability_level_ups, new_build.tomes, new_build.point_buy):
        _repair_rec(out, cur, "stats", "stats", first.get("stats", "stats"))
    _diff_feat_records(out, cur, old_build, new_build, log)
    _diff_tree_records(out, cur, old_build, new_build, log, ctx)
    if old_plan.text() != new_plan.text():
        olds = {e.slot: e for e in old_plan.slots}
        for e in new_plan.slots:
            if olds.get(e.slot) != e:
                _repair_rec(out, cur, "gear", e.slot, "gear")
    return out


def _repair_classes_stats_round(build, rep, ctx, log) -> tuple:
    """Repair steps R0-R2 of one round: re-picked tied selections, classes and alignment, stats. Returns ``(build, rep, progressed)``."""
    progressed = False
    codes = {v["code"] for v in _errors(rep)}
    if "item.choice_link" in codes:                     # round 3: a tied selection (Greater Adaptability, Weapon Training II-IV) is re-picked
        nb, ch = _normalize_selections(build, ctx, log)
        if ch:
            progressed = True
            build = nb
            rep = ctx.check(build)
            codes = {v["code"] for v in _errors(rep)}
    if any(c.startswith(("class.", "alignment.")) for c in codes):
        build, ch = _repair_classes(build, rep, ctx, log)
        if ch:
            progressed = True
            rep = ctx.check(build)
            codes = {v["code"] for v in _errors(rep)}
    if any(c.startswith(("stats.", "meta.")) for c in codes):
        build, ch = _repair_stats(build, rep, ctx, log)
        if ch:
            progressed = True
            rep = ctx.check(build)
    return build, rep, progressed


def _repair_skills_feats_round(build, rep, ctx, log) -> tuple:
    """Repair steps of one round for skills (grid) and feats (R5). Returns ``(build, rep, progressed)``."""
    progressed = False
    if any(v["code"] == "skill.grid" for v in _errors(rep)):
        nb, moved = legal.fit_skills(build, ctx.access, ctx.data)
        if moved:
            for mv in moved:
                _log(log, "clamp", "skills", f"level {mv['level']}", "skill.grid", skill=mv["skill"], moved_to=mv["moved_to"])
            progressed = True
            build = nb
            rep = ctx.check(build)
    if any(v["code"].startswith("feat.") or v["code"] == "skill.points" or
           (v["code"] == "item.req" and ": Feat " in v["message"]) for v in _errors(rep)):
        nb, ch, _items = _repair_feats(build, ctx, log)
        if ch:
            progressed = True
            build = nb
            rep = ctx.check(build)
    return build, rep, progressed


def _repair_trees_round(build, rep, ctx, log) -> tuple:
    """Repair steps R3 / R4 of one round: the enhancement trees, then the destinies. Returns ``(build, rep, progressed)``."""
    progressed = False
    enh, dest = _tree_scopes(rep, ctx)
    if enh:
        nb = _repair_trees(build, ctx, log, "enhancements")
        if _trees_signature(nb, "enhancements", ctx) != _trees_signature(build, "enhancements", ctx):
            progressed = True
        build = nb
        rep = ctx.check(build)
        enh, dest2 = _tree_scopes(rep, ctx)
        dest = dest or dest2
    if dest:
        nb = _repair_trees(build, ctx, log, "destinies")
        if _trees_signature(nb, "destinies", ctx) != _trees_signature(build, "destinies", ctx):
            progressed = True
        build = nb
        rep = ctx.check(build)
    return build, rep, progressed


def _repair_gear_round(build, plan, rep, ctx, log) -> tuple:
    """Gear step of the last round (the build is legal): a shield worn without its proficiency feat gets the feat, then the gear is
    repaired. Returns ``(build, plan, rep)``."""
    if not _gear_ok(plan, build, ctx):
        need = _shield_feats_needed(plan, build, ctx)          # round 3: a shield worn without its proficiency feat
        if need:
            nb = _with_feats(build, need, ctx)
            if nb is not None:
                for f in need:
                    _log(log, "add", "feat", f, "gear.shield_proficiency")
                build = nb
                rep = ctx.check(build)
        plan, ch = _repair_gear(build, plan, ctx, log)
        if ch:
            build = dataclasses.replace(build, gear_text=plan.text())
    return build, plan, rep


def repair(cand, ctx) -> tuple[Candidate | None, list[dict]]:
    """Repair pipeline R1..R7 (design 7.2). A legal candidate comes back unchanged with an empty log. Passes are idempotent and
    run to a fixpoint (at most 4 rounds): R1 classes, R2 stats, R3 enhancements, R4 destinies, R5 feats, gear. R7 verifies with
    ``legal.check(strict)`` and ``legal.check_gear``; when that fails the result is ``(None, [{"op": "discard", ...}])`` and
    ``ctx.stats["illegal_after_repair"]`` is incremented. The log entries are ``{"op", "scope", "subject", "reason", "detail"}``."""
    t0 = time.perf_counter()
    build, plan = cand.build, cand.gear
    rep = ctx.check(build)
    if _is_legal(build, plan, ctx, rep):
        if ctx.defer_fill:
            return cand, []
        out, flog, _rows = _apply_fill(cand, ctx, rep=rep)                 # B6: identity unless points are left and a legal purchase exists
        return out, flog
    ctx.stats["repair_calls"] += 1
    log: list[dict] = []
    for _rnd in range(MAX_FIXPOINT_ROUNDS):
        build, rep, progressed = _repair_classes_stats_round(build, rep, ctx, log)
        build, rep, p2 = _repair_skills_feats_round(build, rep, ctx, log)
        build, rep, p3 = _repair_trees_round(build, rep, ctx, log)
        progressed = progressed or p2 or p3
        if rep["ok"]:
            build, plan, rep = _repair_gear_round(build, plan, rep, ctx, log)
            break
        if not progressed:
            break
    rep_end = ctx.check(build)
    ok = _is_legal(build, plan, ctx, rep_end)
    if ok and not ctx.defer_fill:
        build = _fill_build(build, ctx, None, log, measure=False, rep0=rep_end)     # B6: last step of the pipeline, legal by construction
    ctx.timing["repair"] += time.perf_counter() - t0
    if not ok:
        ctx.stats["illegal_after_repair"] += 1
        top = sorted({v["code"] for v in _errors(ctx.check(build))})[:3]
        return None, log + [{"op": "discard", "scope": "build", "subject": cand.fp, "reason": top[0] if top else "gear", "detail": {"codes": top}}]
    ctx.stats["repaired"] += 1
    build = dataclasses.replace(build, gear_text=plan.text())
    recs = _diff_records(cand.build, cand.gear, build, plan, cand.prov, log, ctx)
    out = _relabel_feats(Candidate(build, plan, _compact(tuple(cand.prov) + tuple(recs)), objectives.fingerprint(build)))
    return _reconcile(cand.prov, out, ctx, "repair"), log     # R1 can merge classes: public callers (seeds, adapt) get right labels too


def _relabel_feats(cand: Candidate) -> Candidate:
    """Engine loop 134: a feat entry's ``class`` label is the class held at its level (heroic levels 1..20). Class moves change
    ``classes_by_level`` without touching the entries, so relabel them. Epic / Legendary and level-0 entries stay. The fingerprint
    ignores the label, so it is kept."""
    cbl = cand.build.classes_by_level or []
    feats = cand.build.feats or []
    out, changed = [], False
    for f in feats:
        lv = int(f.get("level") or 0)
        if 1 <= lv <= min(20, len(cbl)) and f.get("class") != cbl[lv - 1]:
            f = dict(f, **{"class": cbl[lv - 1]})
            changed = True
        out.append(f)
    if not changed:
        return cand
    return Candidate(dataclasses.replace(cand.build, feats=out), cand.gear, cand.prov, cand.fp)


def _commit(parent: Candidate, build, plan, records, ctx, op: str, *, repair_ok: bool = True, fresh=()) -> Candidate | None:
    """Make a child from a changed build, verify it, repair it if needed. ``None`` when it is a no-op, a duplicate-name
    purchase (D14), or illegal after repair. The child's provenance is the parent's plus ``records`` plus the repair's."""
    ctx.stats["commit:" + op] += 1
    if build.gear_text != plan.text():
        build = dataclasses.replace(build, gear_text=plan.text())
    cand = Candidate(build, plan, tuple(parent.prov) + tuple(records), objectives.fingerprint(build))
    if cand.fp == parent.fp:
        ctx.stats["noop:" + op] += 1
        return None
    rep = ctx.check(build)
    if not _is_legal(build, plan, ctx, rep):
        if not repair_ok:
            ctx.stats["rejected:" + op] += 1
            return None
        ctx.fresh = set(fresh)
        try:
            cand, _log_ = repair(cand, ctx)
        finally:
            ctx.fresh = set()
        if cand is None:
            ctx.stats["rejected:" + op] += 1
            return None
        if cand.fp == parent.fp:
            ctx.stats["noop:" + op] += 1
            return None
    cand = normalize(cand, ctx)                                          # round 3: dead feats, choice links, weapon-limited elements
    if not ctx.defer_fill and not ctx._filling:
        cand, _flog, _rows = _apply_fill(cand, ctx)                      # B6: spend the points the move left
        if cand.fp == parent.fp:
            ctx.stats["noop:" + op] += 1
            return None
    if _added_dup_names(parent.build, cand.build, ctx):
        ctx.stats["dup_name:" + op] += 1
        return None
    frozen = _frozen_violation(parent, cand, ctx, op)
    if frozen:
        ctx.stats["frozen:" + op + ":" + frozen] += 1
        return None
    why = _intent_violation(cand.build, ctx)
    if why and not _intent_violation(parent.build, ctx):
        ctx.stats["intent:" + op + ":" + why] += 1
        return None
    if _iconic_conflict(cand.build, ctx) and not _iconic_conflict(parent.build, ctx):
        ctx.stats["intent:" + op + ":iconic_class"] += 1
        return None
    if op not in FEAT_FILL_OPS and _empty_count(cand.build, cand.fp, ctx) > _empty_count(parent.build, parent.fp, ctx):
        cand = _refill_empties(parent, cand, ctx, op)             # F14: a move must not leave more feat slots empty than its parent
        if cand is None:
            ctx.stats["empty_grew:" + op] += 1
            return None
    cand = _relabel_feats(cand)
    cand = _reconcile(parent.prov, cand, ctx, op)
    ctx.stats["ok:" + op] += 1
    ctx.stats["edit:" + op] += _edit_size(parent, cand)
    return cand


def _refill_empties(parent: Candidate, cand: Candidate, ctx, op: str) -> Candidate | None:
    """Fill the feat slots a move emptied (highest KB weight first, ``_fill_empty_slots``). ``None`` when the child is not legal
    afterwards or still has more empty slots than its parent."""
    log: list = []
    entries = _sorted_feats(_fill_empty_slots(cand.build, list(cand.build.feats or []), ctx, log))
    nb = dataclasses.replace(cand.build, feats=entries)
    if not ctx.check(nb)["ok"]:
        return None
    fp = objectives.fingerprint(nb)
    if fp == parent.fp or _empty_count(nb, fp, ctx) > _empty_count(parent.build, parent.fp, ctx):
        return None
    old = collections.Counter((int(f["level"]), f["name"]) for f in cand.build.feats or [])
    recs = []
    for f in nb.feats:
        k = (int(f["level"]), f["name"])
        if old.get(k, 0) > 0:
            old[k] -= 1
        else:
            recs.append(_rec("feat", f"{f['name']}@{int(f['level'])}", "repair:feat.slot_empty", "repair", (), added=True, after=op))
    ctx.stats["refilled:" + op] += 1
    return Candidate(nb, cand.gear, _compact(tuple(cand.prov) + tuple(recs)), fp)


def _finalize(cand: Candidate) -> Candidate:
    """Keep the provenance records of current components only."""
    keys = {component_key(c, s) for c, s in components(cand.build, cand.gear)}
    cur = current_records(cand.prov)
    return Candidate(cand.build, cand.gear, tuple(cur[k] for k in sorted(cur) if k in keys), cand.fp)


def _origin_of(parent, comp: str, subj: str):
    p = current_records(parent.prov).get(component_key(comp, subj))
    return p.origin if p else None


def _empty_count(cand_or_build, fp, ctx) -> int:
    """Number of fillable empty feat slots, memoised by fingerprint."""
    n = ctx._empties.get(fp)
    if n is None:
        n = ctx._empties[fp] = len(empty_feat_slots(cand_or_build, ctx))
    return n


def fill_empty_feats(cand, ctx, score=None, *, max_options: int = FEAT_FILL_MAX_OPTIONS) -> tuple["Candidate", list[dict]]:
    """Value-driven pass over the empty feat slots (review F2): for each empty slot, every legal feat (at most ``max_options``,
    best KB weight first) is scored and the best one is committed; ties go to the higher KB weight, a feat that lowers the score
    is never added. ``score(build) -> float`` defaults to the tier-1 scalar of ``objectives.evaluate`` for the context's intent
    (about 0.1-0.2 s per option). Slots of one type share their ranking: after the first slot of a type only the
    ``FEAT_FILL_REPEAT_OPTIONS`` best options are re-scored. Returns ``(candidate, rows)``; ``rows`` holds ``{"level","slot",
    "feat","gain","evals"}`` per filled slot. A candidate without empty slots comes back unchanged."""
    if score is None:
        score = lambda build: objectives.evaluate(build, ctx.intent, access=ctx.access)["scalar"]
    cur, rows = cand, []
    ranking: dict = {}
    mem = ctx._feat_mem if ctx.seeding else None                  # the seeds of one run share the gains they measure (round 4: the seed phase is the slow one)
    base = None
    for lv, typ in sorted(empty_feat_slots(cand.build, ctx)):
        if (lv, typ) not in set(empty_feat_slots(cur.build, ctx)):
            continue
        sched, opts = _fill_options(cur.build, lv, typ, ctx)
        if not opts:
            continue
        usable = _prefer_usable(opts, cur.build, ctx)
        if typ in ranking:                          # the best of the earlier slots of this type plus every option they never saw
            seen = {n for _v, n in ranking[typ]}
            top = [n for _v, n in sorted(ranking[typ], key=lambda t: (-t[0], t[1])) if n in usable][:FEAT_FILL_REPEAT_OPTIONS]
            opts = top + [n for n in _fill_pool(ctx, usable, typ, max_options) if n not in seen]
        elif mem is not None and mem.get(typ):
            known = mem[typ]
            top = [n for n in sorted(known, key=lambda n: (-known[n], n)) if n in usable][:FEAT_MEMORY_TOP]
            opts = top + [n for n in _fill_pool(ctx, usable, typ, max_options) if n not in known]
        else:
            opts = _fill_pool(ctx, usable, typ, max_options)
        if base is None:
            base = score(cur.build)
        best, evals, scored = None, 0, []
        for n in opts:
            child = _commit(cur, _with_feat_in_slot(cur.build, sched, lv, typ, n), cur.gear,
                            [_rec("feat", f"{n}@{lv}", _kb_origin(ctx, _feat_support(ctx, typ, n), "feat_fill"), "polish:feat_fill",
                                  _parent_ids(cur), slot=typ, filled=True)], ctx, FEAT_FILL_SCORED_OP, repair_ok=False)
            if child is None:
                continue
            val = score(child.build)
            evals += 1
            scored.append((val, n))
            key = (val, ctx.feat_weight(n, typ), n)
            if best is None or key > best[0]:
                best = (key, child, n, val)
        ranking[typ] = ranking.get(typ, []) + scored
        if mem is not None:
            mem.setdefault(typ, {}).update({n: v - base for v, n in scored})
        if best is None or best[3] < base - 1e-12:
            continue
        rows.append({"level": lv, "slot": typ, "feat": best[2], "gain": float(best[3] - base), "evals": evals})
        cur, base = _finalize(best[1]), best[3]
    return cur, rows


def _edit_size(parent: Candidate, child: Candidate) -> int:
    """Rough size of a change: feats, tree elements and gear slots that differ."""
    pf = collections.Counter((int(f["level"]), f["name"]) for f in parent.build.feats or [])
    cf = collections.Counter((int(f["level"]), f["name"]) for f in child.build.feats or [])
    n = sum(((pf - cf) + (cf - pf)).values()) // 2
    for g in ("enhancements", "destinies"):
        a = collections.Counter((e.get("tree"), e.get("internal"), e.get("selection"), int(e.get("ranks") or 1)) for e in getattr(parent.build, g))
        c = collections.Counter((e.get("tree"), e.get("internal"), e.get("selection"), int(e.get("ranks") or 1)) for e in getattr(child.build, g))
        n += sum(((a - c) + (c - a)).values())
    pg = {(e.slot, e.item, e.augments) for e in parent.gear.slots}
    cg = {(e.slot, e.item, e.augments) for e in child.gear.slots}
    return n + len(pg ^ cg)
