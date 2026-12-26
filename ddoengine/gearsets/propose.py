"""The proposal driver: ``_run`` / ``_run_impl`` (one band end to end) and the public ``propose_leveling``, ``propose_leveling_chain``,
``propose_endgame``, ``baseline_cannith``, ``cells``. Depends on every other submodule except ``verify`` and ``cli``.
"""
from __future__ import annotations

from .._gc import GC_THRESHOLD, relaxed_gc
from .params import BANDS, ENDGAME_LEVEL, ENGINE_ROLES, IMPLEMENT_GROUPS, P, Pick, SLOTS
from .context import Ctx, _Budget, _clamp, _is_craft, make_ctx, parse_band, wears_implement
from .session import Session
from .pools import Pools, _free_off_hand, _minor_artifacts
from .search import Searcher
from .result import (
    GearSet, _build_items, _ensure_weapon, _flags, _hysteresis, _levels, _mean, _mean_J, _race_locked, _regressions, _score_state,
    _sets_active, _swap_annotations, engine_version, weapon_scaling,
)


# [M] engine loop 21, 2026-12-12: the thresholds and the context manager now live in ``ddoengine/_gc.py`` (loop 46); the old names stay here.
_GC_THRESHOLD = GC_THRESHOLD
_relaxed_gc = relaxed_gc


def _run(ctx: Ctx, band: tuple[int, int], *, difficulty: str = "hard", previous: GearSet | None = None, endgame: bool = False,
         budget: int | None = None, incumbent: GearSet | None = None) -> GearSet:
    """One proposal: baseline, starts, ascent, augments, hysteresis, filigrees, swap annotation, gates, scoring.

    Runs inside ``damage.stance_memo()`` like ``leveling_score.score_levels``: the stance trials of ``damage._auto_toggles`` read the build and the scenario,
    not the gear, so every candidate of the run shares them (the snapshots of ``ctx`` are read only here)."""
    from .. import damage
    with _relaxed_gc(), damage.stance_memo():
        return _run_impl(ctx, band, difficulty=difficulty, previous=previous, endgame=endgame, budget=budget, incumbent=incumbent)


_PHASES = (("starts", 0.12), ("ascent", 0.62), ("augments", 0.86), ("filigrees", 1.0))


def _search_phases(s: Session, sr: Searcher, pools: Pools, base: dict, previous: GearSet | None) -> dict:
    """The four search phases (starts, ascent, augments, filigrees) under their cumulative budget caps; a spent budget keeps the phase's last state."""
    B = s.budget
    state = base
    for name, frac in _PHASES:
        s.cap = int(B * frac)
        sr.cur = state
        try:
            if name == "starts":
                state = sr.starts(base)
            elif name == "ascent":
                state = sr.sweep(state, int(P("ascent_passes")))
            elif name == "augments":
                state = sr.return_to_neutral(state, base)
                sr.cur = state
                state = sr.augment_phase(state)
                sr.cur = state
                state = sr.strip_off_role(state)
                state = _hysteresis(s, pools, state, previous) if previous is not None else state
            else:
                state = sr.filigree_phase(state)
        except _Budget:
            state = sr.cur or state
            sr.notes.append(f"budget_exhausted in phase {name}")
    return state


def _still_wearable(s: Session, pools: Pools, state: dict) -> bool:
    """A published state holds under the data and rules of today: every item, augment and filigree exists and can be had, no named ring worn twice,
    one minor artifact at most, no off hand under a two-hander, no item beside a slot it empties."""
    D, slots = s.D, state["slots"]
    named = {sl: pk.item for sl, pk in slots.items() if not pk.synth and not _is_craft(pk.item)}
    if any(n not in D.items for n in named.values()) or any(a not in D.augments for pk in slots.values() for a in pk.augs):
        return False
    if any(f not in D.filigrees for f in state["fil"] + state["afil"]) or not all(pools._ok_common(n, D.items[n]) for n in named.values()):
        return False
    if named.get("Ring1") and named.get("Ring1") == named.get("Ring2"):
        return False
    if _minor_artifacts(D, state) > 1 or "Weapon2" in slots and "Weapon2" not in _free_off_hand(D, state)["slots"]:
        return False
    return not any(b != sl and b in slots for sl, n in named.items() for b in D.items[n].get("restricted_slots") or ())


def _gate_candidates(ctx: Ctx, s: Session, sr: Searcher, state: dict, base: dict, incumbent: GearSet | None = None) -> tuple[dict, list, tuple | None, list, dict]:
    """The candidates of the gates (search result, curated list, level-legal kit, the ``incumbent`` set when one is given) and their scores:
    ``(cands, kit, kit_gap, scored, final)``."""
    final = _score_state(s, state)
    cands = [("search", state)]
    cur = sr.curated_state(base)
    if cur is not None:
        cands.append(("curated", _ensure_weapon(ctx, cur, base)))
    kit = sr.kit_state(base)
    kit_gap: list = []
    if kit is not None:
        kit_gap = kit[1]
        cands.append(("kit", _ensure_weapon(ctx, kit[0], base)))
    if incumbent is not None and _still_wearable(s, sr.pools, incumbent.state()):
        cands.append(("published", incumbent.state()))
    scored = {"search": final}
    for label, st in cands[1:]:
        try:
            scored[label] = _score_state(s, st)
        except RuntimeError:
            continue
    return cands, kit, kit_gap, scored, final


def _gate_pick(ctx: Ctx, s: Session, sr: Searcher, base: dict, cands: list, scored: dict) -> tuple[dict, dict, dict]:
    """The gates: the best candidate that is not below the baseline on the figures of its role, else the baseline: ``(state, final, base_ms)``."""
    base_ms = {lv: s.baseline_metrics(lv) for lv in _levels(s)}
    regress = {k: _regressions(ctx, v, base_ms) for k, v in scored.items()}
    if ctx.group in IMPLEMENT_GROUPS:                       # a caster or healer set that wears no implement is never published (a kit may lack one)
        for label, st in cands:
            if label in scored and not wears_implement(st["slots"], s.D):
                regress[label] = regress[label] + ["no spellcasting implement"]
    ok_labels = [k for k in scored if not regress[k]]
    if regress["search"]:
        sr.notes.append(f"gate: the search result is below the Cannith baseline on {', '.join(regress['search'])}")
    best_label = max(ok_labels, key=lambda k: (_mean_J(scored[k]), k == "search")) if ok_labels else None
    if best_label is None:
        sr.notes.append(f"gate: every candidate is below the Cannith baseline on {', '.join(regress['search'])}, the baseline is published")
        state, final = base, base_ms
    elif best_label != "search":
        if best_label == "published":
            sr.notes.clear()                                # they describe the search result that is dropped
        sr.notes.append(f"gate: the {best_label} set scores above the search result and is published instead")
        state, final = dict(cands)[best_label], scored[best_label]
    else:
        state, final = dict(cands)["search"], scored["search"]
    if _mean_J(final) < _mean_J(base_ms) - 1e-9:
        sr.notes.append("gate: below the Cannith baseline, the baseline is published")
        state, final = base, base_ms
    return state, final, base_ms


def _reference_deltas(ctx: Ctx, s: Session, endgame: bool, final: dict, base_ms: dict, scored: dict, kit: tuple | None,
                      kit_gap: list) -> tuple[float, float | None, float | None, dict | None, list]:
    """Gains over the baseline, the curated list and the kit, and the kit reference: ``(delta_c, delta_cur, delta_kit, ref, kit_gap)``."""
    J_set, J_base = _mean_J(final), _mean_J(base_ms)
    delta_c = (J_set / J_base - 1.0) if J_base > 0 else 0.0
    delta_cur = None
    if "curated" in scored:
        delta_cur = _mean_J(final) / _mean_J(scored["curated"]) - 1.0 if _mean_J(scored["curated"]) > 0 else None
    ref: dict | None = None
    delta_kit = None
    kit_slots = sum(1 for sl in SLOTS if sl in (ctx.ref_kit or {}).get("slots", {})) - len(kit_gap)
    if kit is not None and (endgame or ENGINE_ROLES[ctx.engine][0] == "caster" and ctx.role == "caster" and kit_slots >= P("hot_spot_min_kit_slots")):
        jk = _mean_J(scored["kit"])
        delta_kit = (J_set / jk - 1.0) if jk > 0 else None
        ref = {"pool": (ctx.ref_kit or {}).get("pool"),
               "hot_spot": bool(ctx.role == "caster" and jk > 0 and J_set / jk > P("hot_spot_ratio"))}
    elif not endgame:
        kit_gap = []
    return delta_c, delta_cur, delta_kit, ref, kit_gap


def _band_scores(s: Session, final: dict, base_ms: dict) -> dict:
    """The ``scores`` block of a set: criteria means, ratios to the baseline, J and the EHP report subset."""
    S_by = {k: final[v].S for k, v in (("lo", s.lo), ("mid", s.mid), ("hi", s.hi))}
    crit: dict = {}
    for m in final.values():
        for k, v in (m.criteria or {}).items():
            crit.setdefault(k, []).append(float(v))
    crit = {k: _mean(v) for k, v in crit.items()}
    dps_rel = _mean(final[lv].dps / max(base_ms[lv].dps, 1e-9) for lv in final)
    ehp_rel = _mean(final[lv].ehp / max(base_ms[lv].ehp, 1e-9) for lv in final)
    heal_base = _mean(base_ms[lv].heal for lv in base_ms)
    return {"S_band": _clamp(_mean(S_by.values()), 0.0, 100.0), "S_by_level": S_by, "criteria": crit, "dps_rel": dps_rel, "ehp_rel": ehp_rel,
            "dc": _mean(final[lv].dc for lv in final), "dc_baseline": _mean(base_ms[lv].dc for lv in base_ms),
            "sp_rel": _mean(final[lv].sp / max(base_ms[lv].sp, 1e-9) for lv in final) if _mean(base_ms[lv].sp for lv in base_ms) > 0 else None,
            "heal_rel": _mean(final[lv].heal / max(base_ms[lv].heal, 1e-9) for lv in final) if heal_base > 0 else None,
            "sp_pos": final[s.mid].sp_pos, "healing_amp": final[s.mid].amp,
            "J": _mean_J(final), "J_baseline": _mean_J(base_ms),
            "ehp_report_subset": {"ehp_skull%d" % P("ehp_skull"): final[s.mid].ehp, "ehp_baseline": base_ms[s.mid].ehp,
                                  "dps_model": final[s.mid].dps, "dps_baseline_model": base_ms[s.mid].dps},
            "S_baseline": _mean(base_ms[lv].S for lv in base_ms)}


def _checked_items(s: Session, state: dict, swaps: dict) -> dict:
    """The published rows of a state; refuses a non-synthetic item above the band's lo (rule W)."""
    items = _build_items(s, state, swaps)
    for slot, row in items.items():
        if row["min_level"] > s.lo and row["source"] != "synthetic":
            raise RuntimeError(f"rule W violated: {row['item']} has min_level {row['min_level']} > band lo {s.lo}. Fix: pool bug.")
    return items


def _crafting_info(s: Session, state: dict) -> dict:
    """The ``crafting`` block of a set: the crafting level that its Cannith Crafted items need."""
    crafted = [p for p in state["slots"].values() if _is_craft(p.item)]
    return {"required_crafting_level": int(P("cannith_crafting_per_ml")) * s.lo if crafted else 0,
            "unbound_bonus_note": f"+{P('cannith_unbound_bonus')} crafting level for unbound shards (C)", "evidence": "M",
            "crafted_items": len(crafted)}


def _extra_notes(ctx: Ctx, s: Session, items: dict, main: Pick | None, scores: dict) -> list[str]:
    """Notes of a set: low EHP, weapon scaling of a martial set, race-locked items."""
    ehp_rel, dps_rel = scores["ehp_rel"], scores["dps_rel"]
    extra = []
    if ehp_rel < P("ehp_note_min"):
        extra.append(f"ehp_low: mean EHP x{ehp_rel:.2f} of the Cannith baseline (< {P('ehp_note_min'):g}) for dps x{dps_rel:.2f}: the set trades survivability for damage")
    if ctx.group in ("melee", "ranged", "tank") and main is not None:
        plus, want, wtype = weapon_scaling(s.D, s.lo, main, s)
        if want and plus < P("weapon_scaling_min_ratio") * want:
            extra.append(f"weapon_scaling: {main.item} is +{plus} where the best plain {wtype} at level {s.lo} is +{want}: the model prefers its dice or effects")
    locked = sorted({r["item"] for r in items.values() if _race_locked(s.D.items.get(r["item"]))})
    if locked:
        extra.append(f"race_locked: {', '.join(locked)} require a race or a construct race (reference race {ctx.race}); a build of another race cannot wear them")
    return extra


def _run_impl(ctx: Ctx, band: tuple[int, int], *, difficulty: str = "hard", previous: GearSet | None = None, endgame: bool = False,
              budget: int | None = None, incumbent: GearSet | None = None) -> GearSet:
    from .. import gear
    s = Session(ctx, band, difficulty=difficulty, budget=budget, endgame=endgame)
    kits = gear.load_kits()
    if ctx.ref_kit is None:
        ctx.ref_kit = kits.get(ctx.engine)
    base = s.set_baseline()
    s.baseline_metrics(s.search_level)
    pools = Pools(s)
    sr = Searcher(s, pools)
    pools.element = sr.main_element(base)
    state = _search_phases(s, sr, pools, base, previous)
    state = _ensure_weapon(ctx, state, base)
    # ---- gates: never below the baseline, the curated list or the level-legal kit; never below the baseline on the figures of the role
    cands, kit, kit_gap, scored, final = _gate_candidates(ctx, s, sr, state, base, incumbent)
    state, final, base_ms = _gate_pick(ctx, s, sr, base, cands, scored)
    swaps = _swap_annotations(s, pools, state)        # on the published state (the gate may have replaced the search result)
    res = s.assemble(state)
    mode = s.mode()
    delta_c, delta_cur, delta_kit, ref, kit_gap = _reference_deltas(ctx, s, endgame, final, base_ms, scored, kit, kit_gap)
    flags, fnotes = _flags(s, ctx, state, res, ref)
    scores = _band_scores(s, final, base_ms)
    items = _checked_items(s, state, swaps)
    main = state["slots"].get("Weapon1")
    off = state["slots"].get("Weapon2")
    crafting = _crafting_info(s, state)
    extra = _extra_notes(ctx, s, items, main, scores)
    return GearSet(ctx.engine, ctx.role, band, items, _sets_active(s.D, res),
                   {"main": main.item if main else None, "off": off.item if off else None}, scores, delta_c, delta_cur, delta_kit,
                   kit_gap if endgame or ref else [], flags, "D", "endgame" if endgame else "leveling", list(state.get("fil", ())),
                   list(state.get("afil", ())), sr.notes + fnotes + extra + [f"evals {s.evals}"], ctx.build_id, mode, s.evals, crafting,
                   engine_version())


# --------------------------------------------------------------------------- public API (design 5.3.1)
def propose_leveling(engine_or_build, role: str | None = None, band=None, *, access=None, difficulty: str = "hard", workers: int = 1,
                     previous: GearSet | None = None, hysteresis: bool = True, budget: int | None = None, data=None) -> GearSet:
    """The leveling set of one band for an engine (reference build) or a build. ``previous`` is the set of the band before: with
    ``hysteresis`` the named items it shares are kept unless the gain is >= ``hysteresis_gain`` (use :func:`propose_leveling_chain`)."""
    if band is None:
        raise ValueError("band is required. Fix: pass band=20, '15-19' or a (lo, hi) of gearsets.BANDS; propose_leveling_chain gives all 8.")
    ctx = make_ctx(engine_or_build, role, access=access, data=data)
    return _run(ctx, parse_band(band), difficulty=difficulty, previous=previous if hysteresis else None, budget=budget)


def propose_leveling_chain(engine_or_build, role: str | None = None, *, bands=BANDS, access=None, difficulty: str = "hard",
                           hysteresis: bool = True, budget: int | None = None, data=None, progress=None, incumbents=None) -> list[GearSet]:
    """The leveling sets of every band, in order, each seeded by hysteresis from the one before. ``incumbents`` (band -> GearSet, default none):
    sets already published; one that still scores above the new search result is kept."""
    ctx = make_ctx(engine_or_build, role, access=access, data=data)
    out: list[GearSet] = []
    prev = None
    for b in bands:
        gs = _run(ctx, parse_band(b), difficulty=difficulty, previous=prev if hysteresis else None, budget=budget, incumbent=(incumbents or {}).get(parse_band(b)))
        out.append(gs)
        prev = gs
        if progress:
            progress(gs)
    return out


def propose_endgame(engine: str, role: str | None = None, *, build=None, access=None, workers: int = 1, difficulty: str = "hard",
                    budget: int | None = None, data=None, incumbent: GearSet | None = None) -> GearSet:
    """The level-36 set of one (engine, role) cell (Thunderforged excluded, sets and filigrees included, kit comparison, ``ref_kit_gap``).
    ``incumbent``: the set already published, kept when it still scores above the new search result."""
    if engine not in ENGINE_ROLES:
        raise ValueError(f"unknown engine {engine!r}. Fix: use one of {sorted(ENGINE_ROLES)}.")
    role = role or ENGINE_ROLES[engine][0]
    cells = (ENGINE_ROLES[engine][0],) + ENGINE_ROLES[engine][1]
    if role not in cells:
        raise ValueError(f"engine {engine!r} has no endgame cell for role {role!r}. Fix: use one of {cells} (design 4.3a).")
    ctx = make_ctx(engine if build is None else build, role, access=access, data=data)
    if build is not None:
        ctx.engine = engine
    return _run(ctx, (ENDGAME_LEVEL, ENDGAME_LEVEL), difficulty=difficulty, endgame=True, budget=budget, incumbent=incumbent)


def baseline_cannith(engine_or_build, band=20, role: str | None = None, *, data=None) -> dict:
    """The frozen Cannith baseline as ``{slot: {"item", "augments", "synthetic"}}`` (documented in the gear-set notes of the maintainers)."""
    ctx = make_ctx(engine_or_build, role, data=data)
    s = Session(ctx, parse_band(band))
    st = s.set_baseline()
    return {slot: {"item": p.item, "augments": list(p.augs), "synthetic": bool(p.synth)} for slot, p in st["slots"].items()}


def cells() -> list[tuple[str, str]]:
    """The 21 endgame cells ``(engine, role)`` of design 4.3a."""
    return [(e, r) for e, (pr, extra) in ENGINE_ROLES.items() for r in (pr,) + extra]
