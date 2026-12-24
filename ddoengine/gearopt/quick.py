"""The opt-in ``--quick`` mode (``optimise(quick=SECONDS)``): the budget plan and the "which changes matter most" ranking.

``plan`` fixes what a quick run skips and keeps; ``top_changes`` reads a start set (what the player wears today) and the set found, and ranks
the single changes between them by the engine's own figure of merit. Everything is advisory: the search itself is ``search.optimise``.

Depends on ``linear`` and ``refine``.
"""
from __future__ import annotations

import math

from .linear import sig
from .refine import fil_legal, items_legal

DEFAULT_BUDGET = 90.0              # [D] seconds, default of ``--quick`` (4 cores); chosen from the measured phase times
RESERVE = 0.12                     # [D] share of the budget kept for dropping useless augments and the report after the last solve
MIN_BUDGET = 20.0                  # below this the model alone does not fit: refused with a Fix line
ROUNDS = 2                         # [D] rounds a quick run plans (each re-weighs at the best set so far); measured
FIRST_SHARE = 0.5                  # [D] share of the budget a planned round before the last may take
TOP_N = 3                          # changes reported by ``top_changes``


def budget_of(quick) -> float:
    """The budget in seconds of ``quick`` (True = the default); ValueError with a ``Fix:`` line when too small."""
    b = DEFAULT_BUDGET if quick is True else float(quick)
    if not math.isfinite(b) or b < MIN_BUDGET:
        raise ValueError(f"quick budget {b:g} s is too small: the model alone takes longer. Fix: pass --quick {MIN_BUDGET:g} or more (default {DEFAULT_BUDGET:g}).")
    return b


def distance_text(gap) -> str:
    """How far a quick set may be from the full search, in words. The solver bound is on the linear model and is far too loose to say anything (measured
    gaps of 300 % to 12,000 %); the measured distance is what the notes record: 4 test builds, quick (80 s) against the full run (350 to 450 s)."""
    bound = ("the solver found no incumbent in the budget, the start set is returned" if gap is None else
             f"the solver's own bound on the linear model is {gap * 100:.0f}% above the set found, which is too loose to say anything")
    return (f"{bound}. Measured on four test builds, the score (log J minus the floor penalty) of a quick run was between 0.0 and 1.7 below the full search's "
            "(1.0 is a factor 2.7 on J), mostly because a floor stayed unmet; the same build gives a different quick result from run to run (about 1 of score), "
            "because the wall-clock solve is not deterministic")


def _units(start: dict, final: dict) -> list[tuple[str, tuple]]:
    """The differences between two states as units that can be applied one at a time: ``(label, slots)`` per changed slot, the two weapon
    hands as one unit (a two-hander empties the off-hand), the filigrees as one unit (label ``Filigrees``, slots ``()``)."""
    a, b = start["slots"], final["slots"]
    changed = [s for s in sorted(set(a) | set(b)) if a.get(s) != b.get(s)]
    units: list[tuple[str, tuple]] = []
    weapons = tuple(s for s in changed if s in ("Weapon1", "Weapon2"))
    if weapons:
        units.append(("/".join(weapons), weapons))
    units += [(s, (s,)) for s in changed if s not in weapons]
    if (tuple(start.get("fil", ())), tuple(start.get("afil", ()))) != (tuple(final.get("fil", ())), tuple(final.get("afil", ()))):
        units.append(("Filigrees", ()))
    return units


def _apply(state: dict, final: dict, unit: tuple[str, tuple]) -> dict:
    """``state`` with one unit of ``final`` applied."""
    slots = dict(state["slots"])
    _label, names = unit
    for s in names:
        if s in final["slots"]:
            slots[s] = final["slots"][s]
        else:
            slots.pop(s, None)
    if not names:
        return {"slots": slots, "fil": final.get("fil", ()), "afil": final.get("afil", ())}
    return {"slots": slots, "fil": state.get("fil", ()), "afil": state.get("afil", ())}


def _describe(unit: tuple[str, tuple], start: dict, final: dict) -> dict:
    """The from / to text of a unit."""
    def show(st, s):
        pk = st["slots"].get(s)
        return "(empty)" if pk is None else pk.item + (f" [{', '.join(pk.augs)}]" if pk.augs else "")
    label, names = unit
    if not names:
        old = list(start.get("fil", ())) + list(start.get("afil", ()))
        new = list(final.get("fil", ())) + list(final.get("afil", ()))
        return {"slot": label, "from": ", ".join(old) or "(none)", "to": ", ".join(new) or "(none)"}
    return {"slot": label, "from": "; ".join(show(start, s) for s in names), "to": "; ".join(show(final, s) for s in names)}


def top_changes(P, start: dict, start_ev: dict, final: dict, final_ev: dict, ev_states, n: int = TOP_N) -> dict:
    """The ``n`` changes of ``start`` -> ``final`` that matter most, found greedily: at each step every remaining single change is applied alone to the
    set reached so far and scored by the engine, and the one with the best score is kept (a change that leaves the set illegal is skipped).

    Returns ``{"steps": [{slot, from, to, J_ratio, J_ratio_cumulative}], "all_changes": N, "rest": {...} or None}``: ``J_ratio`` is J after the
    step over J before it, ``J_ratio_cumulative`` over J of the start; ``rest`` is what the other changes add together."""
    units = _units(start, final)
    cur, cur_ev, steps = start, start_ev, []
    while units and len(steps) < n:
        trials = [(u, _apply(cur, final, u)) for u in units]
        trials = [(u, st) for u, st in trials if sig(st) != sig(cur) and fil_legal(P, st) and items_legal(P, st)]
        if not trials:
            break
        evs = ev_states([st for _u, st in trials])
        (u, st), (_s, ev) = max(zip(trials, evs), key=lambda t: t[1][1]["score"])
        if ev["score"] <= cur_ev["score"] + 1e-9:
            break
        row = _describe(u, start, final)
        row["J_ratio"] = math.exp(ev["logJ"] - cur_ev["logJ"])
        row["J_ratio_cumulative"] = math.exp(ev["logJ"] - start_ev["logJ"])
        steps.append(row)
        cur, cur_ev = st, ev
        units.remove(u)
    rest = None
    if units and sig(cur) != sig(final):
        rest = {"changes": [u[0] for u in units], "J_ratio": math.exp(final_ev["logJ"] - cur_ev["logJ"]),
                "J_ratio_cumulative": math.exp(final_ev["logJ"] - start_ev["logJ"])}
    return {"steps": steps, "all_changes": len(steps) + len(units), "rest": rest}
