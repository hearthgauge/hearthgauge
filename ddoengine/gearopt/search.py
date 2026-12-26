"""The rounds (weights -> candidates -> CP-SAT -> engine evaluation): ``round_candidates``, ``_solve_round``, ``optimise`` and
``optimise_leveling``. ``_solve_round`` looks ``Model`` and ``round_candidates`` up in this module.

Depends on ``base``, ``problem``, ``linear``, ``model``, ``refine`` and ``report``.
"""
from __future__ import annotations

import dataclasses
import math
import os
import time

from .. import gearsets
from .base import INTRINSIC_SLOTS, LS_PASSES, SHORTLIST, _is_craft
from . import mrrcouple, quick as quickmode
from .filsets import probe as probe_fil_sets
from .problem import Problem, run_parallel
from .linear import EMPTY, _with_slot, lin_state, prune, shortlist, sig, totals
from .model import Model, _require_solver
from .refine import _wear_clean, fil_legal, fil_limits, items_legal, local_search, state_text, strip_useless
from .report import _level_clean, finalise


def round_candidates(P: Problem, W: dict, ref_state: dict, workers: int) -> tuple[dict, dict, list, dict]:
    """The pruned candidate pool of one round and the intrinsic residuals (engine J of a one-slot swap minus its linear prediction)."""
    w, cs = W["w"], W["c"]
    ref_T = totals(P.reduce_gear(P.assemble(ref_state)))
    cands: dict = {}
    pending = []
    P.pruning = {}
    for slot in P.slots:
        intrinsic = slot in INTRINSIC_SLOTS
        pr = prune(P.items[slot], w, cs, dominate=not intrinsic)
        if intrinsic:
            n_pool = len(pr)
            pr = shortlist(P, slot, pr)
            P.pruning[slot] = {"pool": n_pool, "shortlist": len(pr), "per_kind_limit": SHORTLIST,
                               "ranked_by": "linear score (weights x effects, armour and shield AC rows included)"}
            for o in pr:
                pending.append((slot, o))
            pending.append((slot, None))
        cands[slot] = pr
    tasks = []
    for slot, o in pending:
        st = _with_slot(ref_state, slot, gearsets.Pick(o.name) if o is not None else None)
        tasks.append(("state", (st, ())))
    res = run_parallel(P, tasks, workers)
    empty_resid: dict = {}
    for (slot, o), st_task, r in zip(pending, tasks, res):
        resid = r["logJ"] - lin_state(P, st_task[1][0], W, ref_T)
        if o is None:
            empty_resid[slot] = resid
        else:
            o.resid = resid
    # one constant per slot cancels: express every residual relative to the empty slot
    for slot in INTRINSIC_SLOTS:
        if slot in empty_resid:
            for o in cands[slot]:
                o.resid -= empty_resid[slot]
    out = {}
    for slot in P.slots:
        out[slot] = [dataclasses.replace(EMPTY)] + cands[slot]
    augs = {key: prune(lst, w, cs) for key, lst in P.augs.items()}
    fils = prune(P.fils, w, cs)
    return out, augs, fils, empty_resid


class Result(dict):
    """The result of :func:`optimise` (a plain dict that also keeps the problem for justification)."""


def _solve_round(P: Problem, W: dict, ref_state: dict, ref_ev: dict, k_best: int, time_limit: float, workers: int, progress, deadline=None) -> dict:
    """One round: candidates, model, ``k_best`` solves. ``deadline`` (``--quick`` only, an absolute ``time.time()``) replaces the deterministic budget
    by a wall-clock one: the solves share what is left once the candidates and the model are built (at least 3 s), and the UNKNOWN retry is skipped."""
    t0 = time.time()
    cands, augs, fils, resid = round_candidates(P, W, ref_state, workers)
    t1 = time.time()
    ref_T = totals(P.reduce_gear(P.assemble(ref_state)))
    model = Model(P, cands, augs, fils, W, ref_state, ref_ev["flat"], ref_T)
    model.add_hint(ref_state)
    t2 = time.time()
    if progress:
        progress(f"  model built: {sum(len(v) for v in cands.values())} items, {sum(len(v) for v in augs.values())} augments, "
                 f"{len(fils)} filigrees, {len(model.obj)} terms ({t2 - t1:.1f}s)")
    sols = []
    wall_total = None if deadline is None else max(3.0, deadline - time.time())
    first_limit = time_limit * (0.5 if k_best > 1 else 1.0)
    rest = (time_limit - first_limit) / max(1, k_best - 1)
    if wall_total is not None:                                 # quick: the first solve takes 70 % of what is left, the others share the rest
        first_limit = wall_total * (0.7 if k_best > 1 else 1.0)
        rest = (wall_total - first_limit) / max(1, k_best - 1)
    info = None
    statuses = []
    for k in range(k_best):
        lim = first_limit if k == 0 else max(rest, 1.0 if wall_total is not None else 3.0)
        r = model.solve(lim, workers) if wall_total is None else model.solve(lim, workers, wall=lim)   # the default call keeps its two arguments
        if k == 0 and r["status"] == "UNKNOWN" and wall_total is None:   # no incumbent in time (a busy host): one retry with twice the time
            r = model.solve(2 * lim, workers)
        statuses.append(r["status"])
        if r["state"] is None:
            break
        if k == 0:
            info = {key: r[key] for key in ("status", "objective", "bound", "wall")}
        sols.append(r["state"])
        model.forbid(r["items"])
    if info is None:
        if statuses[0] != "UNKNOWN":
            raise RuntimeError(f"the CP-SAT model has no solution (status {statuses[0]}). Fix: relax owned=/access= or report the build.")
        P.warnings.append(f"CP-SAT found no solution in {(first_limit if wall_total is not None else 3 * first_limit):.0f} s (status UNKNOWN: the time limit is too short for this host or the host is busy); "
                          "the reference set of the round is kept. Fix: pass a larger time_limit" + (" or --quick with a larger budget." if wall_total is not None else "."))
        info = {"status": "UNKNOWN", "objective": None, "bound": None, "wall": first_limit if wall_total is not None else 3 * first_limit}
        sols = [ref_state]
    gap = None if info["objective"] is None else math.exp(max(0.0, info["bound"] - info["objective"])) - 1.0
    info.update(gap_J=gap, k_found=len(sols), statuses=statuses, t_candidates=round(t1 - t0, 1), t_model=round(t2 - t1, 1))
    return {"sols": sols, "info": info, "model": model, "cands": cands,
            "rebuild": lambda c=None: Model(P, cands if c is None else c, augs, fils, W, ref_state, ref_ev["flat"], ref_T), "W": W}


def _quick_report(P: Problem, quick, budget: float, t_start: float, t_setup: float, t_round1, history: list, last, start_state: dict,
                  start_ev: dict, seeded: bool, best_state: dict, best_ev: dict, ev_states, say) -> dict:
    """The ``quick`` block of a result: budget, phase times, legality, distance to the full search and the changes that matter most."""
    solved = [h for h in history if isinstance(h.get("round"), int) and h.get("gap_J") is not None]
    gap = min((h["gap_J"] for h in solved[-1:]), default=None)
    legal = fil_legal(P, best_state) and items_legal(P, best_state)
    say("quick: which changes matter most")
    changes = quickmode.top_changes(P, start_state, start_ev, best_state, best_ev, ev_states)
    return {
        "budget_s": budget, "seconds_so_far": round(time.time() - t_start, 1), "rounds": len([h for h in history if isinstance(h.get("round"), int)]),
        "setup_s": round(t_setup, 1), "round_overhead_s": None if t_round1 is None else round(t_round1, 1),
        "stopped": next((h["stopped"] for h in history if "stopped" in h), None),
        "start": "the build's own gear" if seeded else "the Cannith baseline (the build has no usable gear text)",
        "J_start": math.exp(start_ev["logJ"]), "J_final": math.exp(best_ev["logJ"]), "J_ratio": math.exp(best_ev["logJ"] - start_ev["logJ"]),
        "score_not_below_start": best_ev["score"] >= start_ev["score"] - 1e-9, "legal": bool(legal),
        "solver_status": last["info"]["status"] if last else None, "gap_J": gap,
        "distance": quickmode.distance_text(gap),
        "top_changes": changes,
        "evidence": "D"}


def _trim_filigrees(P: Problem, state: dict) -> tuple[dict, list[str]]:
    """The state with its filigrees cut to what the sentient weapon, the artifact and the level allow, and what was cut."""
    ns, na, tot = fil_limits(P, state)
    fil, afil, notes = tuple(state.get("fil", ())), tuple(state.get("afil", ())), []
    if len(fil) > ns:
        notes.append(f"{len(fil) - ns} sentient filigree(s) dropped (this weapon takes {ns} at level {P.level})")
        fil = fil[:ns]
    if len(afil) > na:
        notes.append(f"{len(afil) - na} artifact filigree(s) dropped (this artifact takes {na})")
        afil = afil[:na]
    if len(fil) + len(afil) > tot:
        before = len(fil) + len(afil)
        fil = fil[:max(0, tot - len(afil))]
        afil = afil[:max(0, tot - len(fil))]
        notes.append(f"{before - len(fil) - len(afil)} filigree(s) dropped (level {P.level} allows {tot} in all)")
    return {"slots": state["slots"], "fil": fil, "afil": afil}, notes


def _seed_state(P: Problem) -> tuple[dict | None, list[str]]:
    """The build's own gear as a start state (``--seed-gear``): ``(state, notes)``; state None (with the reason in ``notes``) when the build
    has no usable gear (fewer than 6 slots). The raw state of ``Problem.state_from_build_gear`` is made wearable (``_wear_clean``),
    level-legal (``_level_clean``), free of crafted items under ``no_craft``, and its filigrees are trimmed; every dropped piece is listed. Items
    the access / owned / source filters refuse stay worn (the solver cannot re-pick them); ``_seed_refusals`` lists them, with the refused augments and filigrees, as warnings."""
    raw = P.state_from_build_gear()
    if raw is None:
        return None, ["seed gear: the build has no gear text that resolves; the Cannith baseline is the start"]
    n0 = len(P.notes)
    state = _wear_clean(P, raw)
    state, dropped = _level_clean(P, state)
    notes = [f"seed gear: {d}" for d in P.notes[n0:] + dropped]
    del P.notes[n0:]
    if P.no_craft:
        notes += [f"seed gear: {pk.item} dropped (no_craft)" for pk in state["slots"].values() if _is_craft(pk.item)]
        state = dict(state, slots={s: pk for s, pk in state["slots"].items() if not _is_craft(pk.item)})
    state, cut = _trim_filigrees(P, state)
    notes += [f"seed gear: {c}" for c in cut]
    if len(state["slots"]) < 6:
        return None, [f"seed gear: only {len(state['slots'])} slot(s) usable (6 needed); the Cannith baseline is the start"] + notes
    return state, [f"start: build gear ({len(state['slots'])} slots, {len(state['fil']) + len(state['afil'])} filigrees)"] + notes


def _clean_seed(P: Problem, state: dict) -> dict | None:
    """A ``seeds`` state made wearable and level-legal, or None when it names a filigree the data no longer holds, an item the search itself
    could not pick, or breaks a cross-slot exclusion. An unknown augment prices nothing and ``strip_useless`` drops it from the result."""
    P._prepare()
    D = P.D
    fil, afil = tuple(state.get("fil", ())), tuple(state.get("afil", ()))
    if any(not pk.synth and (pk.item not in D.items or not P.item_allowed(sl, pk.item, D.items[pk.item])) for sl, pk in state["slots"].items()):
        return None
    if any(f not in D.filigrees for f in fil + afil):
        return None
    out, _dropped = _level_clean(P, _wear_clean(P, {"slots": dict(state["slots"]), "fil": fil, "afil": afil}))
    return out if items_legal(P, out) and fil_legal(P, out) else None


def _seed_refusals(P: Problem, state: dict) -> list[str]:
    """Warnings for the seed gear the filters refuse: items (access / owned / source filters, account profile), augments and filigrees the profile
    refuses. The seed stays worn (``--seed-gear`` contract), so the result can hold them; the warning says which."""
    P._prepare()
    from . import profile_filter
    out, bad_aug, bad_fil = [], [], []
    for slot, pk in state["slots"].items():
        if pk.synth or pk.item not in P.D.items:
            continue
        it = P.D.items[pk.item]
        if not P.item_allowed(slot, pk.item, it):                    # includes the account profile's item rule
            out.append(f"{slot}: {pk.item}")
        if P.profile is not None:
            bad_aug += [f"{slot}: {a}" for a in pk.augs if a in P.D.augments and not profile_filter.augment_ok(P, P.D.augments[a], "aug")]
    if P.profile is not None:
        f = profile_filter._flt(P)
        bad_fil = [n for n in tuple(state.get("fil", ())) + tuple(state.get("afil", ())) if n in P.D.filigrees and not f.filigree_ok(P.D.filigrees[n])]
    warns = []
    if out:
        warns.append("seed gear: worn but refused by the access / owned / source filters or the account profile, so the solver cannot re-pick them: " + "; ".join(out))
    if bad_aug:
        warns.append("seed gear: augment(s) worn but refused by the account profile: " + "; ".join(bad_aug))
    if bad_fil:
        warns.append("seed gear: filigree(s) worn but refused by the account profile: " + "; ".join(bad_fil))
    return warns


def _filter_reference(P: Problem, ref: dict, access=None) -> tuple[dict, list[str]]:
    """The baseline reference state restricted like the candidate pools: ``(state, notes)``. Only when an owned list, an ``access`` set or an account
    profile is given (otherwise the state is returned as is). Items the owned / access / profile filters refuse are dropped from the slots,
    augments the profile refuses are dropped from the kept items, and filigrees it refuses are dropped; every drop is listed. Synthetic weapons stay."""
    if P.profile is None and P.owned_items is None and access is None:
        return ref, []
    P._prepare()
    notes: list[str] = []
    slots = {}
    for slot, pk in ref["slots"].items():
        if not pk.synth and pk.item in P.D.items:
            it = P.D.items[pk.item]
            if (P.owned_items is not None and pk.item not in P.owned_items) or not gearsets._accessible(pk.item, P.ctx.owned, P.D):
                notes.append(f"{slot}: {pk.item} dropped (owned / access filter)")
                continue
            if P.profile is not None:
                from . import profile_filter
                if not profile_filter.item_ok(P, pk.item, it):
                    notes.append(f"{slot}: {pk.item} dropped (account profile)")
                    continue
                keep = tuple(a for a in pk.augs if a not in P.D.augments or profile_filter.augment_ok(P, P.D.augments[a], "aug"))
                if keep != tuple(pk.augs):
                    notes.append(f"{slot}: {pk.item}: augment(s) {', '.join(a for a in pk.augs if a not in keep)} dropped (account profile)")
                    pk = pk._replace(augs=keep)
        slots[slot] = pk
    fil, afil = tuple(ref.get("fil", ())), tuple(ref.get("afil", ()))
    if P.profile is not None:
        from . import profile_filter
        f = profile_filter._flt(P)
        nf = tuple(n for n in fil if n not in P.D.filigrees or f.filigree_ok(P.D.filigrees[n]))
        na = tuple(n for n in afil if n not in P.D.filigrees or f.filigree_ok(P.D.filigrees[n]))
        if len(nf) + len(na) != len(fil) + len(afil):
            notes.append(f"{len(fil) + len(afil) - len(nf) - len(na)} filigree(s) dropped (account profile)")
        fil, afil = nf, na
    return dict(ref, slots=slots, fil=fil, afil=afil), notes


def optimise(build, *, role=None, level=36, content="solo_r4_r7", access=None, owned=None, rare=False, time_limit=60, k_best=5,
             rounds=3, progress=None, workers=None, seeds=(), justify=True, polish=LS_PASSES, scenario=None, dc_school=None,
             objective=None, no_craft=False, exclude_sources=(), rotation=None, dps_model="sheet", element=None, seed_gear=False,
             profile=None, advise=False, fil_sets=False, fil_sets_max=None, mrr_coupling=False, quick=None) -> dict:
    """Best gear set of a build by exact search: see the module docstring and src#maint-notes-gearopt for the schema of the result.
    ``no_craft``: exclude every Cannith Crafted item (a character with no crafting level).
    ``profile``: opt-in account profile (``accountprofile.Profile``, a dict or a JSON path; ``None`` = unchanged output). It filters items,
    augments and filigrees by source and supplies ``access`` when none is given; the result notes say what it filtered.

    ``time_limit``: CP-SAT budget per round in reference seconds (deterministic: ``time_limit x SOLVER_DTIME_PER_S`` units of one search thread,
    the same result on any machine), half for the best solution and half shared by the other ``k_best - 1`` (design deviation: one limit per
    round, not per solve). ``seeds``: extra states evaluated and used as starting references (``_clean_seed`` drops what the wear and level
    rules refuse, and a seed that is not legal); the result is never below the best of them.
    ``polish``: at most this many passes of the plain single-slot swap search after the rounds (``local_search``): every slot's best candidates
    are tried as plain swaps (item and its best augments only), every swap that raises the penalised score is adopted, until a pass adopts nothing.

    Opt-in (defaults leave every figure unchanged): ``rotation`` (spell names; implies ``dps_model='build'``) and ``dps_model`` ('sheet' | 'build')
    price the DPS with the build's own spell rotation instead of the sheet model that casts every class spell; ``element`` fixes the main element
    of the ``spell_power.*`` floors (default: under the build model the element its spells gain most from, else the Cannith baseline's best element);
    ``advise``: add advisory warnings (the CLI passes True; the default result carries none that main did not).
    ``fil_sets``: after the search, probe the filigree set tiers the separable model can miss (``filsets.probe``: forced tiers and pairs of
    sets, scored by the real evaluator, at most ``fil_sets_max`` probes); a better state replaces the best one, and every probe is listed
    under ``result['fil_sets']`` (the key exists only when asked, so the default result is unchanged).
    ``mrr_coupling``: price the effective MRR ``min(MRR, MRRCap)`` exactly instead of separable MRR and MRRCap weights (see ``mrrcouple.py``); a
    move that raises both (a filigree set giving MRRCap with MRR pieces) is then valued. ``result['mrr_coupling']`` reports the curve of the last
    round (the key exists only when asked, so the default result is unchanged).
    ``seed_gear`` starts from the build's own gear text (the Cannith baseline stays a candidate) and takes the reference, weights and main element from it.
    ``quick``: opt-in time-boxed mode (``True`` = ``quick.DEFAULT_BUDGET`` seconds, or a number of seconds); see ``quick.py`` and the "Quick mode" notes. It starts from
    the build's own gear (``seed_gear``), solves with a wall-clock limit on all ``workers`` cores, skips the single-slot swap search and the runner-up
    justification, stops starting rounds that no longer fit, and never returns a set worse than the start. ``result['quick']`` (present only then) holds the budget,
    the phase times, the bound on what the full search could add and the three changes that matter most. Without it nothing changes.
    """
    _require_solver()
    t_start = time.time()
    deadline = None
    quick = None if quick is False else quick          # 0 is a budget (refused with a Fix line), not "off"
    if quick is not None:
        budget = quickmode.budget_of(quick)
        deadline = t_start + budget - budget * quickmode.RESERVE
        seed_gear, k_best, polish, justify = True, min(k_best, 2), 0, False
    workers = workers or max(1, min(8, os.cpu_count() or 1))
    say = progress or (lambda m: None)
    if profile is not None:
        from . import profile_filter
        profile = profile_filter.load(profile)
        access = access if access is not None else profile.access()
    P = Problem(build, role=role, level=level, content=content, access=access, owned=owned, rare=rare, scenario_name=scenario,
                dc_school=dc_school, objective=objective, no_craft=no_craft, exclude_sources=exclude_sources, rotation=rotation,
                dps_model=dps_model, element=element, profile=profile, advise=advise)
    if profile is not None:
        from . import profile_filter
        P.notes += profile_filter.describe(P)
    if no_craft:
        P.notes.append("no Cannith Crafted item (no_craft): the character has no crafting level")
    say(f"build {P.build.name!r}: engine {P.engine}, role {P.role}, level {P.level}, content {P.content}")
    ref = P.session.set_baseline()
    ref = _wear_clean(P, ref)
    ref, level_dropped = _level_clean(P, ref)
    if no_craft:
        ref = dict(ref, slots={s: pk for s, pk in ref["slots"].items() if not _is_craft(pk.item)})
    P.notes += [f"baseline: {d}" for d in level_dropped]
    ref, filt_dropped = _filter_reference(P, ref, access)   # the baseline must be wearable under the same owned / access / profile filters as the pools
    P.notes += [f"baseline: {d}" for d in filt_dropped]
    base_ref = ref
    seeded = False
    if seed_gear:
        seed, seed_notes = _seed_state(P)
        if seed is not None:
            ref = seed
            seeded = True
            P.notes += seed_notes
            P.warnings += _seed_refusals(P, seed)
        else:
            P.warnings += seed_notes                         # asked and not possible: said in the warnings, the baseline is the start
    P.mrr_coupling = bool(mrr_coupling)
    P.set_reference(ref)                                     # fixes the main element of the floors before any state is scored
    evaluated: dict = {}

    def ev_states(states: list) -> list:
        todo, keys, seen = [], [], set(evaluated)
        for s in states:
            k = sig(s)                                       # one signature per state, not one per pair
            if k not in seen:
                seen.add(k)
                todo.append(s)
                keys.append(k)
        if todo:
            for s, k, r in zip(todo, keys, run_parallel(P, [("state", (s, ())) for s in todo], workers)):
                r["score"] = P.score(r)
                evaluated[k] = (s, r)
        return [evaluated[sig(s)] for s in states]

    cand_states = [ref] + ([base_ref] if ref is not base_ref else []) + [s for s in (_clean_seed(P, s) for s in seeds) if s is not None]
    ev_states(cand_states)
    best_state, best_ev = max((evaluated[sig(s)] for s in cand_states), key=lambda t: t[1]["score"])
    start_state, start_ev = (ref, evaluated[sig(ref)][1]) if quick is not None else (None, None)
    t_setup = time.time() - t_start
    history = []
    last = None
    t_round1 = None
    for rnd in range(max(1, rounds)):
        t0 = time.time()
        round_deadline = None
        if deadline is not None:
            if rnd and deadline - t0 < 1.5 * t_round1 + 10.0:
                say(f"quick: {deadline - t0:.0f} s left, another round needs about {1.5 * t_round1 + 10.0:.0f} s: stopping")
                history[-1]["stopped"] = "quick budget"
                break
            n_plan = min(max(1, rounds), quickmode.ROUNDS)         # a planned round before the last takes FIRST_SHARE of what is left; one that ends early gives its time to the next
            round_deadline = deadline if rnd + 1 >= n_plan else t0 + (deadline - t0) * quickmode.FIRST_SHARE
        P.set_reference(best_state)
        P.build_candidates(None)
        W = P.compute_weights(best_state, workers)
        t_weights = time.time() - t0
        say(f"round {rnd + 1}: {len(W['w'])} queries weighed ({time.time() - t0:.1f}s), reference score {best_ev['score']:.4f}")
        out = _solve_round(P, W, best_state, W["base"], k_best, time_limit, workers, say, round_deadline)
        last = out
        if rnd == 0:
            t_round1 = t_weights + out["info"]["t_candidates"] + out["info"]["t_model"]
        evs = ev_states([s for s in out["sols"] if fil_legal(P, s) or sig(s) == sig(best_state)])
        top_state, top_ev = max(evs, key=lambda t: t[1]["score"])
        history.append({"round": rnd + 1, **out["info"], "best_score": top_ev["score"], "reference_score": best_ev["score"],
                        "candidates": [round(e["score"], 4) for _s, e in evs], "seconds": round(time.time() - t0, 1)})
        gap = out["info"]["gap_J"]
        say(f"  solver {out['info']['status']} gap {'n/a' if gap is None else f'{gap * 100:.2f}%'} -> engine best {top_ev['score']:.4f} "
            f"(J x{math.exp(top_ev['logJ'] - best_ev['logJ']):.3f} vs reference)")
        if top_ev["score"] > best_ev["score"] + 1e-9 and sig(top_state) != sig(best_state):
            best_state, best_ev = top_state, top_ev
        else:
            history[-1]["converged"] = True
            break
    alts, diag, ls_info = None, {}, None
    if last is not None and quick is not None:
        best_state, best_ev, dropped = strip_useless(P, best_state, best_ev, ev_states, say)
        ls_info = {"passes": 0, "adopted": [], "converged": True, "skipped": "quick", "dropped_augments": dropped}
        alts = {}
    elif last is not None:
        best_state, best_ev, dropped = strip_useless(P, best_state, best_ev, ev_states, say)
        say("local search: plain single-slot swaps")
        best_state, best_ev, alts, diag, ls_info = local_search(P, last, best_state, best_ev, ev_states, workers, say, max(0, int(polish)))
        for a in ls_info["adopted"]:
            history.append({"round": "local search", "pass": a["pass"], "slot": a["slot"], "item": a["item"], "best_score": a["score"]})
        more_all = []
        for _ in range(3):                                   # strip and swap again until both are stable: a swap the stripped state
            s2, ev2, more = strip_useless(P, best_state, best_ev, ev_states, say)   # makes profitable is adopted, never only recorded
            if not more:
                break
            more_all += more
            best_state, best_ev = s2, ev2
            best_state, best_ev, alts, diag, ls_info2 = local_search(P, last, best_state, best_ev, ev_states, workers, say,
                                                                     max(1, int(polish)))
            for a in ls_info2["adopted"]:
                history.append({"round": "local search", "pass": a["pass"], "slot": a["slot"], "item": a["item"], "best_score": a["score"]})
            ls_info["adopted"] += ls_info2["adopted"]
            ls_info["converged"] = ls_info2["converged"]
        ls_info["dropped_augments"] = dropped + more_all
    fil_sets_report = None
    if fil_sets and last is not None:
        say("filigree set probes (--fil-sets)")
        best_state, best_ev, fil_sets_report = probe_fil_sets(P, last["W"], best_state, best_ev, ev_states, say, fil_sets_max)
        if fil_sets_report.get("adopted"):      # the alternatives and swap diagnostics were computed on the pre-probe filigrees
            alts, diag = None, {}
            fil_sets_report["note"] = "a probe was adopted: alternatives are recomputed for the adopted state, swap diagnostics of the pre-probe state are dropped"
    result = Result(finalise(P, best_state, best_ev, last, history, justify, workers, say, alts, ev_states, diag=diag, ls_info=ls_info))
    if fil_sets_report is not None:
        result["fil_sets"] = fil_sets_report
    if mrr_coupling:
        M = last["W"].get("mrr") if last is not None else None
        result["mrr_coupling"] = mrrcouple.summary(M) if M else {"applied": False, "reason": "no candidate carries MRR or MRRCap, or the sheet has no MRR"}
    if quick is not None:
        result["quick"] = _quick_report(P, quick, budget, t_start, t_setup, t_round1, history, last, start_state, start_ev, seeded, best_state, best_ev, ev_states, say)
    result["seconds"] = round(time.time() - t_start, 1)
    result["evaluations"] = P.evals
    result["_state"] = best_state
    result["gear_text"], skipped = state_text(P, best_state)
    if skipped:
        result.setdefault("warnings", []).append(f"gear_text leaves out synthetic weapon(s) in {', '.join(skipped)} (no real item)")
    return result


def optimise_leveling(build, *, bands=gearsets.BANDS, **kw) -> list[dict]:
    """One :func:`optimise` per band, at the band's first level (``content`` defaults to ``leveling``)."""
    kw.setdefault("content", "leveling")
    out = []
    for b in bands:
        lo, hi = gearsets.parse_band(b)
        r = optimise(build, level=lo, **kw)
        r["band"] = [lo, hi]
        out.append(r)
    return out
