"""The legality gate (``_is_legal``, ``_gear_ok``, ``_errors``), the gear item primitives (``_item_def``, ``_put_item``, ``_fit_augments``),
the commit checks (``_frozen_violation``, ``_intent_violation``) and the tier-1 feasibility checks.
Depends on ``constants`` and ``core``."""
from __future__ import annotations

import collections
import dataclasses
import time

from .. import catalog, export, gear, legal, objectives

from .constants import FROZEN_FEAT_SLOTS, GEAR_NEVER_TOLERATED, CLIMB_EHP_BONUS, CLIMB_EHP_CAP
from .core import Candidate

def _gear_deps(build) -> tuple:
    """What the gear check reads from the build besides the gear text: race, level, classes, feats, purchased elements and past
    lives (item requirements are judged on the race and the feats owned from any source, F1)."""
    return (build.race, build.level, tuple(build.classes_by_level or ()), tuple(sorted(str(f.get("name")) for f in build.feats or [])),
            tuple(sorted((str(e.get("tree")), str(e.get("internal")), str(e.get("selection")))
                         for g in (build.enhancements, build.destinies) for e in g)),
            repr(sorted((build.past_lives or {}).items(), key=lambda kv: str(kv[0]))))


def _wear_gated(idef: dict) -> bool:
    """An armour with arcane spell failure or a shield: the gear verdict depends on the classes, feats and elements (round 3)."""
    arm = idef.get("armor") or {}
    return bool(arm.get("arcane_spell_failure") or arm.get("shield_bonus"))


def _feat_gated(text: str, plan_or_text, ctx) -> bool:
    """Does a worn item need a feat (so that the gear verdict depends on the build's feats, classes and elements)? Memoised by text.
    Without such an item the verdict depends on the race and level only, which keeps the check cache effective across repairs."""
    hit = ctx._feat_gated.get(text)
    if hit is None:
        plan = plan_or_text if hasattr(plan_or_text, "slots") else export.GearPlan.from_text(text)
        hit = ctx._feat_gated[text] = any(legal.item_needs_feats(_item_def(ctx, e.item)) or _wear_gated(_item_def(ctx, e.item))
                                          for e in plan.slots)
    return hit


def _gear_report(plan_or_text, build, ctx) -> dict:
    text = plan_or_text if isinstance(plan_or_text, str) else plan_or_text.text()
    key = (text, _gear_deps(build) if _feat_gated(text, plan_or_text, ctx) else (build.race, build.level))
    r = ctx._gear_ok.get(key)
    if r is None:
        t = time.perf_counter()
        r = legal.check_gear(dataclasses.replace(build, gear_text=text), text, ctx.access, ctx.data)
        ctx.timing["check_gear"] += time.perf_counter() - t
        ctx._gear_ok[key] = r
    return r


def _gear_ok(plan, build, ctx) -> bool:
    """``legal.check_gear`` has no error beyond the data gaps the seeds already carried (``ctx.gear_tolerated``)."""
    r = _gear_report(plan, build, ctx)
    return r["ok"] or all(v["code"] not in GEAR_NEVER_TOLERATED and (v["code"], str(v["subject"])) in ctx.gear_tolerated
                          for v in r["violations"] if v["severity"] == "error")


def _is_legal(build, plan, ctx, rep=None) -> bool:
    """Strict ``legal.check`` ok AND gear ok (``legal.check_gear``, minus the data gaps tolerated from the seeds)."""
    rep = rep or ctx.check(build)
    return bool(rep["ok"]) and _gear_ok(plan, build, ctx)


def _errors(rep) -> list:
    return [v for v in rep["violations"] if v["severity"] == "error"]


def _log(log: list, op: str, scope: str, subject, reason: str, **detail) -> None:
    log.append({"op": op, "scope": scope, "subject": str(subject), "reason": reason, "detail": detail})


def _added_dup_names(old_build, new_build, ctx) -> list:
    """Elements the child holds that the parent did not and whose display name is duplicated in the cache (D14)."""
    have = {(e.get("tree"), e.get("internal")) for g in (old_build.enhancements, old_build.destinies) for e in g}
    out = []
    for g in (new_build.enhancements, new_build.destinies):
        for e in g:
            k = (e.get("tree"), e.get("internal"))
            if k not in have and not catalog.buyable(k[0], k[1], ctx.data):
                out.append(k)
    return out


def _intent_violation(build, ctx) -> str | None:
    """Intent constraints the access does not enforce: required classes and a fixed alignment."""
    if any(c not in (build.class_levels or {}) for c in ctx.must_classes):
        return "must_classes"
    if ctx.fixed_alignment and build.alignment != ctx.fixed_alignment:
        return "alignment"
    return None


def _iconic_conflict(build, ctx) -> bool:
    """An iconic race whose first class is not its iconic class (Dhampir Dark Bargainer that starts as a Wizard): reachable only by a Lesser
    Reincarnation after level 15, so a move does not create it unless the intent asks for the race (round 3, finding 12). [D] 2026-11-07"""
    ic = (ctx.data.races.get(build.race) or {}).get("iconic_classes") or []
    first = (build.classes_by_level or [None])[0]
    if not ic or not first or first in ic or (ctx.data.classes.get(first) or {}).get("base_class") in ic:
        return False
    it = ctx.intent
    races = it.get("races") if isinstance(it, dict) else getattr(it, "races", None)
    return build.race not in (races or ())


def _is_dup(entry, ctx) -> bool:
    return not catalog.buyable(entry.get("tree"), entry.get("internal"), ctx.data)


def _frozen_violation(parent: Candidate, child: Candidate, ctx, op: str = "") -> str | None:
    """D14: the frozen genes of the parent must survive every move. Returns the name of the first one that changed. ``op`` is the operator:
    ``x_split`` rebuilds every class and universal tree of the parent from the other parent's wishes (round 4: 31 of 31 x_split children of a
    melee-snb vip pool were refused here, because the parent's duplicate-name element of a rebuilt tree is gone by design, as with ``tree_swap``)."""
    pb, cb = parent.build, child.build
    if pb.reaper != cb.reaper:
        return "reaper"
    if pb.past_lives != cb.past_lives:
        return "past_lives"
    strip = lambda t: {k: v for k, v in (t or {}).items() if k != "racial_ap_total"}
    if strip(pb.tomes) != strip(cb.tomes):
        return "tomes"
    if list(pb.stances or []) != list(cb.stances or []):
        return "stances"
    names = lambda b: sorted(str(f.get("name")) for f in b.feats or [] if f.get("slot") in FROZEN_FEAT_SLOTS)
    if names(pb) != names(cb):
        return "alter_dark_gift"
    keys = lambda b: collections.Counter((e.get("tree"), e.get("internal"), e.get("selection"), int(e.get("ranks") or 1))
                                         for g in (b.enhancements, b.destinies) for e in g if _is_dup(e, ctx))
    kp, kc = keys(pb), keys(cb)
    child_trees = {e.get("tree") for g in (cb.enhancements, cb.destinies) for e in g if int(e.get("ap") or 0) > 0}
    # a whole tree removed on purpose (tree_swap, race_swap, class_shift) takes its elements with it; inside a kept tree they stay
    rebuilt = (lambda t: ctx.kind(t) in ("class", "universal")) if op == "x_split" else (lambda t: False)
    if any(kc.get(k, 0) < v and k[0] in child_trees and not rebuilt(k[0]) for k, v in kp.items()):
        return "duplicate_name_elements"
    return None


def _item_def(ctx, name: str) -> dict:
    return ctx.data.items.get(name) or {}


def _two_handed(ctx, name: str) -> bool:
    return "Two Handed" in ((_item_def(ctx, name).get("weapon") or {}).get("groups") or ())


def _fit_augments(ctx, item: str, texts) -> tuple:
    """The longest prefix-greedy subset of ``texts`` that fits the augment slots of ``item`` together."""
    idef = _item_def(ctx, item)
    kept: list = []
    for t in texts:
        if t in kept:
            continue
        recs = gear.resolve_augments(kept + [t], idef, ctx.gear_index(), 36)
        if all(r["def"] is not None and r["slot"] is not None for r in recs):
            kept.append(t)
    return tuple(kept)


def _worn(plan) -> set:
    return {e.item for e in plan.slots}


def _put_item(plan, slot: str, item: str, augments, ctx):
    """Plan with ``item`` in ``slot``; a two-handed main hand clears the off-hand slot."""
    new = plan.replace_slot(slot, item, augments)
    if slot == "Weapon1" and _two_handed(ctx, item):
        new = new.replace_slot("Weapon2", None)
    return new


def _tier1_feasibility(cand: Candidate, ctx) -> tuple[bool, float]:
    """``(feasible, violation)`` of the engine's tier-1 objective: legality, the engine lock and the hard floors (``res["feasible"]``)."""
    res = objectives.evaluate(cand.build, ctx.intent, access=ctx.access)
    return bool(res["feasible"]), float(res["violation"])


def _tier1_climb_check(cand: Candidate, ctx) -> tuple[bool, float, float]:
    """``(feasible, violation, bonus)`` for :func:`feasible_start`: the tier-1 feasibility plus ``CLIMB_EHP_BONUS`` x the robust EHP ratio
    (capped at ``CLIMB_EHP_CAP``). The verdict floor is a step function of the held skull (an Eldritch Blast warlock sat on "fragile",
    violation 0.50, for 299 checks of 60 rounds because no single move changed the skull); the hit-point margin is what lifts the skull,
    so on a plateau the climb prefers the candidate with more of it."""
    res = objectives.evaluate(cand.build, ctx.intent, access=ctx.access)
    ratio = float(((res.get("ehp") or {}).get("ratio")) or 0.0)
    return bool(res["feasible"]), float(res["violation"]), CLIMB_EHP_BONUS * min(CLIMB_EHP_CAP, ratio)


def _null_score(_build) -> float:
    return 0.0
