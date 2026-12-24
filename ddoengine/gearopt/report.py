"""The result of an optimisation: cleaning by level, per-slot justification, floors and caps, sets, ``dps_scales`` and ``finalise``.

Depends on ``base``, ``problem`` and ``refine``.
"""
from __future__ import annotations

import collections
import math

from .. import gearsets
from .base import ABILITIES, mob_save
from .problem import Problem, run_parallel
from .refine import _runner_ups, top_moves


def _level_clean(P: Problem, state: dict) -> tuple[dict, list[str]]:
    """Drop the augments whose own minimum level is above the result level, and the choices of an "Add Augment" slot below that slot's level."""
    D = P.D
    slots, dropped = {}, []
    for slot, pk in state["slots"].items():
        if pk.synth:
            slots[slot] = pk
            continue
        keep = []
        for a in pk.augs:
            ml = int((D.augments.get(a) or {}).get("min_level") or 0)
            if ml > P.level:
                dropped.append(f"{pk.item}: augment {a} needs level {ml}, above {P.level}")
            else:
                keep.append(a)
        slots[slot] = gearsets.Pick(pk.item, tuple(keep)) if len(keep) != len(pk.augs) else pk
    return {"slots": slots, "fil": state.get("fil", ()), "afil": state.get("afil", ())}, dropped


def _duplicate_set_warnings(P: Problem, state: dict) -> list[str]:
    """Sets whose active tier exists only because one item carries two or more copies of the same set augment (the engine, like DDO Builder,
    counts every copy; whether the game does is unconfirmed)."""
    res = P.assemble(state)
    extra: collections.Counter = collections.Counter()
    for pk in state["slots"].values():
        for name, n in collections.Counter(pk.augs).items():
            if n > 1:
                for sn in (P.D.augments.get(name) or {}).get("set_bonuses") or ():
                    extra[P.canon_set(sn)] += n - 1
    out = []
    for sname, ex in sorted(extra.items()):
        n = res.set_counts.get(sname, 0)
        tiers = [t["count"] for t in (P.D.sets.get(sname) or {}).get("tiers", [])]
        if sum(1 for c in tiers if c <= n) > sum(1 for c in tiers if c <= n - ex):
            out.append(f"set {sname}: set completed by duplicate augments on one item ({ex} extra copy of a set augment), game rule unconfirmed "
                       "(counted as DDO Builder does)")
    return out


def _sets_active(P: Problem, state: dict) -> list[dict]:
    res = P.assemble(state)
    rows = []
    for name, n in sorted(res.set_counts.items()):
        sdef = P.D.sets.get(name) or {}
        tiers = [t for t in sdef.get("tiers", []) if t["count"] <= n]
        if tiers:
            rows.append({"set": name, "pieces": n, "tiers": [t["count"] for t in tiers],
                         "text": "; ".join((t.get("description") or "").strip() for t in tiers if t.get("description"))[:200]})
    return rows


def _unpriced(P: Problem, state: dict) -> list[str]:
    res = P.assemble(state)
    out = []
    for name, n in sorted(res.set_counts.items()):
        bad = [t["count"] for t in (P.D.sets.get(name) or {}).get("tiers", []) if t["count"] <= n and not t.get("effects")]
        if bad:
            out.append(f"set {name}: tier(s) {bad} are text-only in the data, counted as 0 by the model and by the engine")
    return out


def _cap_row(P: Problem, c: dict, flat: dict) -> dict:
    """One cap of the role judged on a flat sheet: its condition (armour MRR caps), its direction (threat reduction: lower is better) and
    whether the optimiser modelled it."""
    v = P.stat_value(flat, c["stat"])
    lower = c.get("direction") == "lower"
    row = {"stat": c["stat"], "cap": c["value"], "kind": c["kind"], "condition": c.get("condition"), "direction": "lower" if lower else "upper",
           "value": None if v is None else round(v, 2), "source": c.get("source"), "modelled": not P.cap_note(c)}
    note = P.cap_note(c)
    if note:
        row["note"] = note
    applies = True
    if c["stat"] == "mrr":                       # two caps by armour stance: the sheet's mrr_cap says which one is in force (None: no cap)
        mc = flat.get("mrr_cap")
        applies = mc is not None and abs(mc - c["value"]) < 1e-9
        if not applies:
            row["note"] = (note + "; " if note else "") + ("no MRR cap in this armour" if mc is None else f"this armour's cap is {mc:g}")
    row["applies"] = applies
    row["over"] = None if (v is None or not applies) else (v < c["value"] if lower else v > c["value"])
    return row


def _justify(P: Problem, slot: str, pick, best_ev: dict, alt_state: dict, alt_ev: dict) -> dict:
    """The justification of one slot: engine J and penalised score without it, floors that change, the moved role stats, in words."""
    dJ = math.exp(best_ev["logJ"] - alt_ev["logJ"]) - 1.0
    dS = math.exp(best_ev["score"] - alt_ev["score"]) - 1.0
    gb, ga = P.floor_gaps(best_ev["flat"]), P.floor_gaps(alt_ev["flat"])
    worse = [k for k in ga if ga[k] > gb.get(k, 0.0) + 1e-9]
    better = [k for k in ga if ga[k] < gb.get(k, 0.0) - 1e-9]
    ru = alt_state["slots"].get(slot)
    moves = top_moves(P, best_ev["flat"], alt_ev["flat"], 3, best_ev.get("levels"))
    runner = ru.item if ru else "nothing"
    ruaug = f" with {', '.join(ru.augs)}" if ru and ru.augs else ""
    head = (f"{pick.item}: plain single-slot swap to the best runner-up ({runner}{ruaug}; every other slot, its augments and the filigrees "
            "unchanged, so the figure can be reproduced from runner_up) ")
    if dJ >= 0:
        text = head + f"loses {dJ * 100:.1f}% of J [D]"
        if worse:
            text += f" and {dS * 100:.1f}% of the penalised score ({', '.join(worse)} would fall further below the floor)"
    else:
        text = head + f"would RAISE J by {-dJ * 100:.1f}% [D], but the penalised score " + (
            f"falls {dS * 100:.1f}% because {', '.join(worse)} would fall below the floor" if worse and dS > 0 else
            f"changes by {-dS * 100:+.1f}%" + (f" ({', '.join(better)} better)" if better else ""))
    if moves:
        text += ("; moves " if moves[0]["role_stat"] else "; no role stat moves, other sheet stats move ") + \
            ", ".join(f"{m['stat']} {m['delta']:+g} [{m['evidence']}]" for m in moves)
    return {"delta_J": dJ, "delta_score": dS, "floors_worse": worse, "floors_better": better, "moves": moves,
            "runner_up": {"item": ru.item if ru else None, "augments": list(ru.augs) if ru else []}, "justification": text}


def dps_scales(P: Problem, state: dict) -> dict:
    """The model DPS of ``state`` under the scenario the search ran in AND under the plain dummy ``P_dummy`` (RK-7, CAST-9): the search figure is
    the boss at Reaper 6 (damage dealt x0.303 in ``P_endgame``) and reads about 3x below the dummy figure of ``rankings.md`` for the same build (3 216 against 10 339 for 3ec7b5c8; more under solo Reaper 4-7 content).
    ``{}`` for a leveling result (its scenario is already the dummy-like ``P_leveling``)."""
    if not P.endgame:
        return {}
    from .. import scenario, stats
    out = {"scenario": P.scenario_name, "dps_search": None, "dps_P_dummy": None}
    try:
        res = P.assemble(state)
        out["dps_search"] = float(P.dps_of(stats.compute(P.ebuild, P.sc, gear=res))["dps_total"] or 0.0)
        sc = scenario.get("P_dummy")
        out["dps_P_dummy"] = float(P.dps_of(stats.compute(P.ebuild, sc, gear=res), sc)["dps_total"] or 0.0)
    except Exception as exc:                                  # noqa: BLE001 - a figure the model cannot read is reported, never fatal
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


#: Engines whose model is not validated against claims: their sets are published to rank items, not to value them (``ki.gear_set_policy`` for the ki
#: engines; the warlock's Eldritch Blast model has no in-game sheet to check it against: CAST-9) [D].
RANK_ONLY_ENGINES = ("handwraps", "ki-caster", "warlock-eb")


def finalise(P: Problem, best_state: dict, best_ev: dict, last: dict, history: list, justify: bool, workers: int, say,
             alts: dict | None = None, ev_states=None, diag: dict | None = None, ls_info: dict | None = None) -> dict:
    flat = best_ev["flat"]
    res = _result_header(P, best_ev, history)
    solver, solved, proven, gaps = _solver_block(last, history)
    res["solver"] = solver
    res["local_search"] = ls_info or {}
    warnings = _search_warnings(P, best_state, solved, proven, gaps, ls_info)
    res["floors"] = _floor_rows(P, flat, warnings)
    res["dps_scales"] = dps_scales(P, best_state)
    if P.dps_model in ("build", "sheet-rotation"):
        res["rotation"] = P.rotation_info(best_state)        # opt-in model only: the default result keeps its keys
    res["rank_only"] = P.engine in RANK_ONLY_ENGINES
    if res["rank_only"]:
        warnings.append(f"engine {P.engine}: the damage model is not validated against in-game sheets, this set ranks items and does not value them (rank_only)")
    res["caps"] = [_cap_row(P, c, flat) for c in P.crit["caps"]]
    alts = alts if alts is not None else ({} if not (justify and last) else None)
    if alts is None:
        say("justification: runner-up per slot")
        alts = _runner_ups(P, last, best_state, 2.0, workers, ev_states)
    fil_all = list(best_state.get("fil", ())) + list(best_state.get("afil", ()))
    fil_ev = _filigree_evals(P, best_state, fil_all, justify, ev_states, workers)
    res["slots"] = _slot_rows(P, best_state, best_ev, alts, justify, diag)
    res["filigrees"] = _filigree_rows(P, best_ev, flat, fil_all, fil_ev, justify)
    res["sets_active"] = _sets_active(P, best_state)
    res["unpriced"] = _unpriced(P, best_state)
    W = last["W"]["w"] if last else {}
    res["ability_marginals"] = {ab: {"d_logJ_per_point": round(W.get(("AbilityBonus", ab, False, None), 0.0), 6),
                                     "pct_J_per_plus2": round((math.exp(2 * W.get(("AbilityBonus", ab, False, None), 0.0)) - 1) * 100, 3),
                                     "evidence": "D"} for ab in ABILITIES}
    res["weights"] = [{"query": list(q), "d_logJ_per_unit": round(v, 6)} for q, v in sorted(W.items(), key=lambda kv: -abs(kv[1]))[:20]]
    res["warnings"] = warnings + _unplaced_augments(P, best_state) + [w for w in best_ev.get("warnings") or ()]
    res["warnings"] += _augment_level_warnings(P, best_state)
    res["evidence"] = "D"
    return res


def _result_header(P: Problem, best_ev: dict, history: list) -> dict:
    """The identity, objective, J, rounds, wear notes, unmodelled effects and pruning of a result."""
    flat = best_ev["flat"]
    return {
        "build": P.build.name, "build_id": P.ctx.build_id, "engine": P.engine, "role": P.role, "level": P.level, "content": P.content, "scenario": P.scenario_name,
        "objective": {"exponents": P.exps, "formula": "J = dps^a * ehp^b * heal^c * threat^d * dc^e", "evidence": "D",
                      "figures": {"dps": ("damage.evaluate dps_total (sheet only)" if P.dps_model not in ("build", "sheet-rotation") else
                                  "damage.evaluate dps_total (sheet model restricted to the rotation's owned class spells)" if P.dps_model == "sheet-rotation" else
                                  "damage.evaluate dps_total (build model, gear text cleared" + (", rotation given" if P.rotation else "") + ")"), "ehp": f"survival.ehp_report ehp_time at skull {P.skull}",
                                  "heal": "sustain.heal_output hps", "threat": "sheet threat.melee",
                                  "dc": (f"gearopt.dc_landing: mean chance a mob fails its save against spell_dc_total.{P.dc_school} "
                                         f"(mob save {mob_save(P.level, P.dc_skull):.1f}, skull {P.dc_skull})") if P.dc_school else "not used"},
                      "dc_school": P.dc_school, "dc_skull": P.dc_skull,
                      "dc_value": (best_ev.get("flat") or {}).get(f"spell_dc_total.{P.dc_school}") if P.dc_school else None},
        "J": {"value": math.exp(best_ev["logJ"]), "log": best_ev["logJ"], "parts": {k: round(v, 3) for k, v in best_ev["parts"].items()},
              "floor_shortfall": P.shortfall(flat), "score": best_ev["score"], "evidence": "D"},
        "rounds": history, "wear": list(P.rules.notes), "wear_dropped": list(dict.fromkeys(P.notes)),
        "unmodelled": [{"effect": k, "count": n} for k, n in P.unmodelled.most_common(12)],
        "pruning": P.pruning, "main_element": P.element,
    }


def _solver_block(last: dict, history: list) -> tuple[dict, list, bool, list]:
    """The ``solver`` section of a result and the pieces the warnings need: ``(block, solved rounds, proven optimal, gaps)``."""
    info = last["info"] if last else {}
    solved = [h for h in history if isinstance(h.get("round"), int) and "status" in h]
    proven = bool(solved) and all(h["status"] == "OPTIMAL" for h in solved)
    gaps = [h["gap_J"] for h in solved if h.get("gap_J") is not None]
    block = {"status": info.get("status"), "gap_J": info.get("gap_J"), "objective": info.get("objective"), "bound": info.get("bound"),
             "rounds": len([h for h in history if isinstance(h.get("round"), int)]), "time_limit_per_round": None,
             "ortools": getattr(__import__("ortools"), "__version__", "?"), "proven_optimal": proven,
             "statuses": [h["status"] for h in solved], "worst_gap_J": max(gaps) if gaps else None}
    return block, solved, proven, gaps


def _search_warnings(P: Problem, best_state: dict, solved: list, proven: bool, gaps: list, ls_info: dict | None) -> list:
    """Warnings of the search itself: not proven optimal, swap search not converged, duplicated set pieces (after the problem's own)."""
    warnings = list(P.warnings)
    if solved and not proven:
        bad = [f"round {h['round']} {h['status']} (gap {_pct(h.get('gap_J'))})" for h in solved if h["status"] != "OPTIMAL"]
        warnings.append(f"best found, not proven optimal (gap {_pct(max(gaps) if gaps else None)} on the linear model: {'; '.join(bad)}); "
                        "'exact' holds only for the model's search space, and the plain single-slot swap search is a local-optimality check, not a proof")
    if ls_info and not ls_info.get("converged"):
        warnings.append(f"the plain single-slot swap search did not reach a pass without improvement in {ls_info.get('passes')} passes")
    warnings += _duplicate_set_warnings(P, best_state)
    return warnings


def _floor_rows(P: Problem, flat: dict, warnings: list) -> list:
    """One row per floor of the role; a floor the sheet cannot evaluate adds a warning to ``warnings``."""
    floors = []
    for f in P.floors():
        v = P.stat_value(flat, f["stat"])
        floors.append({"stat": f["stat"], "min": f["min"], "value": None if v is None else round(v, 2),
                       "pass": None if v is None else v >= f["min"], "evaluated": v is not None, "source": f.get("source"),
                       "level": f.get("level"), "evidence": f.get("level", "D")})
        if v is None:
            warnings.append(f"floor {f['stat']} >= {f['min']} could not be evaluated: the sheet has no such value for this build (not counted in the score)")
    return floors


def _filigree_evals(P: Problem, best_state: dict, fil_all: list, justify: bool, ev_states, workers: int) -> list:
    """Engine evaluation of the best state without each filigree in turn (empty unless justifying)."""
    fil_ev = []
    if justify and fil_all:
        fil_states = [{"slots": best_state["slots"], "fil": tuple(x for x in best_state.get("fil", ()) if x != f),
                       "afil": tuple(x for x in best_state.get("afil", ()) if x != f)} for f in fil_all]
        fil_ev = [e for _s, e in ev_states(fil_states)] if ev_states else run_parallel(P, [("state", (st, ())) for st in fil_states], workers)
    return fil_ev


def _slot_rows(P: Problem, best_state: dict, best_ev: dict, alts: dict, justify: bool, diag: dict | None) -> dict:
    """One row per filled slot: item, augments, sets and the justification against the runner-up."""
    D = P.D
    slots: dict = {}
    for slot in P.slots:
        pick = best_state["slots"].get(slot)
        if pick is None:
            continue
        it = D.items.get(pick.item) or {}
        row: dict = {"item": pick.item, "augments": list(pick.augs), "min_level": it.get("min_level"), "sets": list(it.get("set_bonuses") or ()),
                     "evidence": "D"}
        alt = alts.get(slot) if alts else None
        if alt is not None:
            row.update(_justify(P, slot, pick, best_ev, alt[0], alt[1]))
        else:
            row["delta_J"] = row["delta_score"] = None
            row["runner_up"] = None
            d = (diag or {}).get(slot) or {}
            if justify:
                why = (f"no other candidate passed the shortlist: {d.get('considered', 0)} considered of a pool of {d.get('pool', '?')} wearable items "
                       f"({d.get('illegal_filigrees', 0)} refused for filigree legality, {d.get('infeasible', 0)} not placeable by the solver)") if d \
                    else "the plain-swap search did not run"
                row["justification"] = f"{pick.item}: {why} [D]"
            else:
                row["justification"] = "justification skipped (justify=False)"
        slots[slot] = row
    return slots


def _filigree_rows(P: Problem, best_ev: dict, flat: dict, fil_all: list, fil_ev: list, justify: bool) -> list:
    """One row per filigree: its set and, when justifying, the J its removal costs and the moves it makes."""
    D = P.D
    fils = []
    for f, e in zip(fil_all, fil_ev):
        fd = D.filigrees.get(f) or {}
        fils.append({"name": f, "set": fd.get("set"), "delta_J": math.exp(best_ev["logJ"] - e["logJ"]) - 1.0,
                     "moves": top_moves(P, flat, e["flat"], 2, best_ev.get("levels")), "evidence": "D"})
    if not justify:
        fils = [{"name": f, "set": (D.filigrees.get(f) or {}).get("set"), "delta_J": None} for f in fil_all]
    return fils


def _unplaced_augments(P: Problem, best_state: dict) -> list:
    """Warnings for the inline augments of the chosen items that found no slot."""
    unplaced = []
    for slot, pick in best_state["slots"].items():
        for rec in P.session.piece(slot, pick)[4]:
            if rec.get("slot") is None:
                unplaced.append(f"{pick.item}: augment {rec.get('text')} has no slot")
    return unplaced


def _augment_level_warnings(P: Problem, best_state: dict) -> list:
    """Warnings for the chosen augments whose level is above the build's."""
    D = P.D
    return [f"{pk.item}: augment {a} needs level {(D.augments.get(a) or {}).get('min_level')}, above {P.level}"
            for pk in best_state["slots"].values() if not pk.synth for a in pk.augs if int((D.augments.get(a) or {}).get("min_level") or 0) > P.level]


def _pct(x) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"
