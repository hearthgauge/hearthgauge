"""Post-solve refinement and legality helpers on gearsets states: filigree legality, wear cleaning, ``top_moves``, runner-ups,
the single-slot swap search (``local_search``) and ``strip_useless``.

Depends on ``base``, ``problem`` and ``linear``.
"""
from __future__ import annotations

import dataclasses

from .. import criteria, gearsets, wear
from .base import INTRINSIC_SLOTS, LS_LIMIT, LS_PASSES, LS_SOLVER, LS_TOP, SENTIENT_FILIGREES, SENTIENT_MIN_LEVEL, _is_craft, artifact_filigree_cap, total_filigree_cap
from .problem import Problem
from .linear import EMPTY, lin_total, prune, sig


def state_text(P: "Problem", state: dict) -> tuple[str, list[str]]:
    """Gear text of a state in the DDO Builder export layout that ``gear.parse`` reads (``gear.kit_text`` layout, one item per slot in
    slot order, augments indented, filigrees last). Synthetic weapons (``Pick.synth``) have no item and are left out; returns
    ``(text, skipped slots)``."""
    lines, skipped = ["[gearopt]"], []
    for slot in P.slots:
        pick = state["slots"].get(slot)
        if not pick or not getattr(pick, "item", None):
            continue
        if getattr(pick, "synth", None):
            skipped.append(slot)
            continue
        lines.append("{" + pick.item + "}")
        augs = list(pick.augs or ())
        choices = {a["name"] for sl in (P.D.items.get(pick.item) or {}).get("augment_slots") or () for a in sl.get("augments") or ()
                   if a.get("grant_augment") or a.get("add_augment")}
        augs = [a for a in augs if a in choices] + [a for a in augs if a not in choices]      # the slot-granting choices first: the resolver fills slots in text order
        lines += ["    {" + a + "}" for a in augs]
    lines += ["<Filigree> {" + f + "}" for f in state.get("fil", ())]
    lines += ["<ArtifactFiligree> {" + f + "}" for f in state.get("afil", ())]
    return "\n".join(lines) + "\n", skipped


def fil_limits(P: Problem, state: dict) -> tuple[int, int, int]:
    """``(sentient filigrees allowed, artifact filigrees allowed, total allowed)`` of a state: 10 with a sentient-capable Weapon1 from level
    20, the artifact's slots by its minimum level, and the total by character level (``total_filigree_cap``)."""
    D = P.D
    w1 = state["slots"].get("Weapon1")
    sent = bool(w1 and not w1.synth and (D.items.get(w1.item) or {}).get("accepts_sentience") and P.level >= SENTIENT_MIN_LEVEL)
    art = 0
    for p in state["slots"].values():
        it = D.items.get(p.item) if not p.synth else None
        if it and it.get("minor_artifact"):
            art = artifact_filigree_cap(int(it.get("min_level") or 0))
    return (SENTIENT_FILIGREES if sent else 0), art, total_filigree_cap(P.level)


def fil_legal(P: Problem, state: dict) -> bool:
    """The filigrees of a state fit the sentient weapon, the artifact and the level (a state the solver built always does)."""
    ns, na, tot = fil_limits(P, state)
    fil, afil = state.get("fil", ()), state.get("afil", ())
    return len(fil) <= ns and len(afil) <= na and len(fil) + len(afil) <= tot


def items_legal(P: Problem, state: dict) -> bool:
    """The cross-slot exclusions the one-slot models enforce hold in a state: one minor artifact at most, a unique ring worn once, no
    item beside a slot its restricted slots empty, no off-hand with a two-handed main weapon."""
    D = P.D
    arts, rings, worn = 0, set(), {}
    for slot, pk in state["slots"].items():
        if pk.synth or not pk.item:
            continue
        it = D.items.get(pk.item) or {}
        worn[slot] = it
        if it.get("minor_artifact"):
            arts += 1
        if slot.startswith("Ring") and not _is_craft(pk.item):
            if pk.item in rings:
                return False
            rings.add(pk.item)
    if arts > 1:
        return False
    if "Weapon1" in worn and "Weapon2" in worn and gearsets.is_two_handed(worn["Weapon1"]):
        return False
    return not any(b != slot and b in worn for slot, it in worn.items() for b in it.get("restricted_slots") or ())


def _wear_clean(P: Problem, state: dict) -> dict:
    """The baseline minus the pieces the wear rules refuse (a Druid's Cannith skeleton in metal armour, a shield for a Monk...)."""
    slots = {}
    for slot, pick in state["slots"].items():
        if pick.synth:
            slots[slot] = pick
            continue
        it = P.D.items.get(pick.item) or {}
        ok, why = wear.allowed(it, slot, P.rules)
        if ok:
            slots[slot] = pick
        else:
            P.notes.append(f"baseline piece dropped: {why}")
    return {"slots": slots, "fil": state.get("fil", ()), "afil": state.get("afil", ())}


# ---------------------------------------------------------------------------------------------------------------------
# result: justification per slot, floors, sets
# ---------------------------------------------------------------------------------------------------------------------
_MOVE_SKIP = ("level", "bab", "assumed", "stances_available")


def _role_stats(P: Problem) -> list[str]:
    """The sheet stats a justification may quote: the key stats, floors and caps of the role (``key.*`` resolved to the build's element)."""
    rows = [k["stat"] for k in P.crit["key_stats"]] + [c["stat"] for fl in P.crit["floors"].values() for c in fl] \
        + [c["stat"] for c in P.crit["caps"]]
    return list(dict.fromkeys(rows))


def _relevant(P: Problem, key: str, role_stats: list | None = None) -> bool:
    """A sheet stat the role cares about (``_role_stats``); the stats that carry no weight for the role never justify a choice."""
    root, _, sub = key.partition(".")
    for stat in role_stats if role_stats is not None else _role_stats(P):
        r2, _, s2 = stat.partition(".")
        if stat == key:
            return True
        if s2 == "*" and r2 == root and (r2 in criteria.SCHOOL_KEYS or sub == P.element):
            return True
    return False


def top_moves(P: Problem, best: dict, alt: dict, n: int = 3, levels: dict | None = None, fallback: bool = True) -> list[dict]:
    """The ``n`` role stats that differ most between two flat sheets (relative change, absolute change >= 0.5). Each carries the evidence letter
    of the sheet (``sheet["levels"]``: E data, M measured rule, D design, ...). When no stat of the role moved (the value of the piece sits in
    a stat that is not a key stat, floor or cap of the role: a set tier, a crit damage) and ``fallback`` is true, the largest moves of any
    other sheet stat are returned instead, each marked ``role_stat: False`` so that the reader knows they are not role stats."""
    levels = levels or {}
    role_stats = _role_stats(P)

    def collect(only_role: bool) -> list:
        rows = []
        for k, v in best.items():
            a = alt.get(k)
            if a is None or k.split(".")[0] in _MOVE_SKIP or k.endswith("_base") or (only_role and not _relevant(P, k, role_stats)):
                continue
            d = v - a
            if abs(d) < 0.5:
                continue
            rows.append((abs(d) / max(abs(v), abs(a), 10.0), k, v, a))
        rows.sort(reverse=True)
        return rows[:n]
    rows, role = collect(True), True
    if not rows and fallback:
        rows, role = collect(False), False
    return [{"stat": k, "best": round(v, 2), "without": round(a, 2), "delta": round(v - a, 2), "evidence": levels.get(k.split(".")[0], "E"),
             "role_stat": role} for _r, k, v, a in rows]


def _slot_variants(P: Problem, last: dict, best_state: dict, slot: str, i: int, chosen: dict, limit: float, workers: int, topn: int) -> list:
    """The legal states that differ from ``best_state`` among the solver's ``topn`` next choices of ``slot`` (``i`` is the chosen candidate)."""
    cands = last["cands"]
    c2 = {s2: ([cands[s2][chosen[s2]]] if s2 in chosen and s2 != slot else
               [cands[s2][0]] + [o for j, o in enumerate(cands[s2]) if j and j != i] if s2 == slot else [cands[s2][0]])
          for s2 in P.slots}
    model = last["rebuild"](c2)
    model.add_hint({"slots": {s2: p for s2, p in best_state["slots"].items() if s2 != slot}, "fil": best_state.get("fil", ()),
                    "afil": best_state.get("afil", ())})
    found = []
    for k in range(topn):
        r = model.solve(limit if k == 0 else max(1.0, limit / 2), workers)
        st = r["state"] if r else None
        if st is None:
            break
        found.append(st)
        model.forbid({slot: r["items"][slot]})
    out = []
    for st in found:
        out.append(st)                                           # the solver's completion
        new = dict(best_state["slots"])
        if slot in st["slots"]:
            new[slot] = st["slots"][slot]
        else:
            new.pop(slot, None)
        out.append({"slots": new, "fil": st["fil"], "afil": st["afil"]})
    return [v for v in out if fil_legal(P, v) and sig(v) != sig(best_state)]


def _runner_ups(P: Problem, last: dict, best_state: dict, limit: float, workers: int, ev_states, topn: int = 3) -> dict:
    """For each worn slot, the best engine-evaluated alternative among the solver's ``topn`` next choices of that slot.

    A fresh small model per slot (the 13 other items fixed, augments and filigrees free, the chosen item forbidden); the solver is asked
    ``topn`` times, each time with the previous pick forbidden. Every pick gives two states: the solver's whole completion (augments of the
    other slots re-optimised) and the best state with only this slot's pick and the filigrees replaced. The engine scores them all and the best
    is the runner-up: ``{slot: (state, evaluation) or None}``. It is the best single-slot swap the linear model offers, not a full
    re-optimisation (the other items stay)."""
    cands = last["cands"]
    chosen = {}
    for slot, pick in best_state["slots"].items():
        for i, o in enumerate(cands[slot]):
            if o.name == pick.item or pick.item in o.alts:
                chosen[slot] = i
    variants: dict = {}
    for slot, i in chosen.items():
        variants[slot] = _slot_variants(P, last, best_state, slot, i, chosen, limit, workers, topn)
    allv = [v for lst in variants.values() for v in lst]
    ev = {sig(s): (s, e) for s, e in ev_states(allv)} if allv else {}
    out: dict = {}
    for slot, lst in variants.items():
        rows = [ev[sig(v)] for v in lst]
        out[slot] = max(rows, key=lambda t: t[1]["score"]) if rows else None
    return out


# ---------------------------------------------------------------------------------------------------------------------
# local optimality: plain single-slot swaps (defects 1 and 2), useless augments (6), level of augments (7)
# ---------------------------------------------------------------------------------------------------------------------
def _fixed_opt(P: Problem, slot: str, name: str, W: dict):
    """The live model candidate of an item name (dead contributions dropped), None when the item is not a candidate of the slot."""
    o = next((x for x in P.items.get(slot, ()) if x.name == name or name in x.alts), None)
    if o is None:
        return None
    r = prune([o], W["w"], W["c"], dominate=False)
    return r[0] if r else dataclasses.replace(o, contribs=(), inline=(), lin=0.0)


def _swap_names(P: Problem, last: dict, slot: str, inc: str, extra: tuple = ()) -> list[str]:
    """Candidates of the plain swap search for one slot: the best ``LS_TOP`` of the whole wearable pool by linear score, ``LS_SOLVER`` of
    the solver's own shortlist (linear score + intrinsic residual), the picks of the solver's K best solutions, and for the intrinsic slots
    the highest-level sibling of each (defect 3) and of the incumbent."""
    w = last["W"]["w"]
    pool = [o for o in P.items[slot] if o.name != inc and inc not in o.alts]
    lin = {o.name: lin_total(o.contribs, w) for o in pool}
    names = [o.name for o in sorted(pool, key=lambda o: (-lin[o.name], o.name))[:LS_TOP]]
    resid = {}
    for o in last["cands"].get(slot, ()):
        for nm in (o.name,) + o.alts:
            if nm:
                resid[nm] = o.resid
    solver = sorted((o for o in pool if o.name in resid), key=lambda o: (-(lin[o.name] + resid[o.name]), o.name))[:LS_SOLVER]
    names += [o.name for o in solver]
    names += [n for n in extra if n != inc and n in lin]
    if slot in INTRINSIC_SLOTS:
        for n in [inc] + list(dict.fromkeys(names)):
            sib = P.best_sibling(slot, n) if n in P.D.items else None
            if sib and sib != inc and sib in lin:
                names.append(sib)
    return list(dict.fromkeys(names))


def _swap_model(P: Problem, last: dict, state: dict, slot: str, opts: list, fixed: dict):
    """The CP-SAT model of one slot's swaps: ``slot`` free among ``opts``, every other slot fixed to its item with at most its own augments."""
    inc = state["slots"]
    c2 = {s2: (opts if s2 == slot else [fixed[s2]] if s2 in inc else [EMPTY]) for s2 in P.slots}
    model = last["rebuild"](c2)
    for (s2, _key, name), v in model.aug_vars.items():
        if s2 != slot:
            model.m.Add(v <= list(inc[s2].augs).count(name) if s2 in inc else v <= 0)
    for (s2, _i, _j, name), y in model.inline_vars.items():
        if s2 != slot:
            model.m.Add(y <= (1 if s2 in inc and name in inc[s2].augs else 0))
    model.add_hint({"slots": {s2: p for s2, p in inc.items() if s2 != slot}, "fil": state.get("fil", ()), "afil": state.get("afil", ())})
    # the swap keeps the state's filigrees (below): fix them in the model too, so the solve prices the augments with the filigrees that
    # will be evaluated and does not spend its budget choosing filigrees that are thrown away (most swap solves ran to their limit)
    keep_fil = set(state.get("fil", ())) | set(state.get("afil", ()))
    for n, v in model.fil_vars.items():
        model.m.Add(v == (1 if n in keep_fil else 0))
    return model


def _solve_swaps(model, slot: str, opts: list, workers: int, diag: dict) -> list:
    """The pick of ``slot`` of every feasible solve, one solve per candidate (counts the infeasible ones in ``diag``)."""
    found = []
    # One solve per candidate, the candidate fixed by an assumption (its best augments under the fixed rest): every candidate is tried.
    # The former K-best enumeration (solve, forbid, solve...) stopped the slot at the first solve that returned nothing, which a short
    # deterministic budget at level 30 made frequent (ranged test build: 255 swap solves instead of 717, log J 12.96 instead of 15.29).
    for i in range(len(opts)):
        if (slot, i) not in model.x:
            continue
        model.m.ClearAssumptions()
        model.m.AddAssumptions([model.x[slot, i]])
        r = model.solve(LS_LIMIT, workers)
        st = r["state"] if r else None
        if st is None or slot not in st["slots"]:
            diag[slot]["infeasible"] += 1
            continue
        found.append(st["slots"][slot])
    model.m.ClearAssumptions()
    return found


def _swap_variants(P: Problem, state: dict, slot: str, found: list, diag: dict) -> list:
    """The states that wear each found pick in ``slot`` (filigrees unchanged): legal and different from ``state`` only."""
    inc = state["slots"]
    variants = []
    for pick in found:
        new = dict(inc)
        new[slot] = pick
        v = {"slots": new, "fil": state.get("fil", ()), "afil": state.get("afil", ())}
        if not fil_legal(P, v):
            diag[slot]["illegal_filigrees"] += 1
        elif sig(v) != sig(state):
            variants.append(v)
    return variants


def _plain_swaps(P: Problem, last: dict, state: dict, workers: int, sols=()) -> tuple[dict, dict]:
    """For every worn slot, the plain single-slot swaps of its candidates: the new item and its best augments (a CP-SAT model of that slot
    alone: every other slot fixed to its item with at most its own augments), everything else of ``state`` unchanged (filigrees included, their
    legality rechecked). Returns ``({slot: [state]}, {slot: diagnostics})``."""
    W = last["W"]
    inc = state["slots"]
    fixed = {}
    for s2, pk in inc.items():
        fixed[s2] = (None if pk.synth else _fixed_opt(P, s2, pk.item, W)) or EMPTY
    out: dict = {}
    diag: dict = {}
    for slot, pk in inc.items():
        extra = tuple(st["slots"][slot].item for st in sols if slot in st["slots"])
        names = _swap_names(P, last, slot, pk.item, extra)
        opts = [x for x in (_fixed_opt(P, slot, n, W) for n in names) if x is not None]
        diag[slot] = {"pool": len(P.items.get(slot, ())), "considered": len(opts), "infeasible": 0, "illegal_filigrees": 0, "evaluated": 0}
        if not opts:
            continue
        model = _swap_model(P, last, state, slot, opts, fixed)
        found = _solve_swaps(model, slot, opts, workers, diag)
        out[slot] = _swap_variants(P, state, slot, found, diag)
    return out, diag


def local_search(P: Problem, last: dict, best_state: dict, best_ev: dict, ev_states, workers: int, say, passes: int = LS_PASSES):
    """Plain single-slot swap search: every pass tries, for every slot, its best candidates as plain swaps and adopts every swap that raises
    the penalised score (the best first, each re-checked against the engine on the current set), until a full pass adopts nothing or ``passes``
    passes were made. Returns ``(state, evaluation, {slot: (state, evaluation) or None}, diagnostics, info)``; the runner-ups and diagnostics
    are those of the last full pass, read against the returned state."""
    adopted: list = []
    converged = False
    sols = last.get("sols") or ()
    diag: dict = {}
    rows: dict = {}
    for ps in range(passes + 1):
        variants, diag = _plain_swaps(P, last, best_state, workers, sols)
        flat = [v for lst in variants.values() for v in lst]
        evs = {sig(s): (s, e) for s, e in ev_states(flat)} if flat else {}
        rows = {slot: sorted((evs[sig(v)] for v in lst), key=lambda t: -t[1]["score"]) for slot, lst in variants.items()}
        for slot, lst in rows.items():
            diag[slot]["evaluated"] = len(lst)
        gains = sorted(((lst[0][1]["score"] - best_ev["score"], slot) for slot, lst in rows.items() if lst
                        and lst[0][1]["score"] > best_ev["score"] + 1e-9), reverse=True)
        if not gains:
            converged = True
            break
        if ps == passes:
            break
        say(f"  local search pass {ps + 1}: {len(gains)} slot(s) improve ({', '.join(s for _g, s in gains)})")
        first = True
        for _g, slot in gains:
            st, ev = rows[slot][0]
            if not first:
                new = dict(best_state["slots"])
                new[slot] = st["slots"][slot]
                st = {"slots": new, "fil": best_state.get("fil", ()), "afil": best_state.get("afil", ())}
                if not fil_legal(P, st) or not items_legal(P, st):
                    continue
                ((st, ev),) = ev_states([st])
                if ev["score"] <= best_ev["score"] + 1e-9:
                    continue
            adopted.append({"slot": slot, "item": st["slots"][slot].item, "score": ev["score"], "pass": ps + 1})
            best_state, best_ev, first = st, ev, False
    alts = {slot: (rows[slot][0] if rows.get(slot) else None) for slot in best_state["slots"]}
    return best_state, best_ev, alts, diag, {"passes": min(ps + 1, passes), "adopted": adopted, "converged": converged}


def _grants_slot(adef: dict) -> bool:
    """True when the augment opens a slot (``grant_augment`` or ``add_augment``): it has no value of its own but its dependants need it."""
    return bool(adef.get("grant_augment") or adef.get("add_augment"))


def strip_useless(P: Problem, state: dict, ev: dict, ev_states, say):
    """Remove the augments the engine does not need: an augment whose removal does not lower the penalised score (a zero-value one, or one
    whose group an equal or better contribution already fills) is dropped. Augments that grant a slot stay. Returns ``(state, ev, dropped)``."""
    D = P.D
    cur, cur_ev, dropped = state, ev, []

    def without(st, slot, idx):
        pk = st["slots"][slot]
        augs = list(pk.augs)
        del augs[idx]
        return {"slots": dict(st["slots"], **{slot: gearsets.Pick(pk.item, tuple(augs))}), "fil": st.get("fil", ()), "afil": st.get("afil", ())}
    def granters(item):
        """Names of the augments that add a slot: global ones and the inline "Add Augment" choices of the item."""
        out = set()
        for sl in (D.items.get(item) or {}).get("augment_slots") or ():
            for a in sl.get("augments") or ():
                if a.get("grant_augment") or a.get("add_augment"):
                    out.add(a["name"])
        return out
    probes = [(slot, i) for slot, pk in cur["slots"].items() if not pk.synth for i, a in enumerate(pk.augs)
              if not _grants_slot(D.augments.get(a) or {}) and a not in granters(pk.item)]
    if not probes:
        return cur, cur_ev, dropped
    res = ev_states([without(cur, s_, i) for s_, i in probes])
    useless = [(s_, i) for (s_, i), (_st, e) in zip(probes, res) if e["score"] >= cur_ev["score"] - 1e-9]
    if not useless:
        return cur, cur_ev, dropped
    drop = {}
    for s_, i in useless:
        drop.setdefault(s_, set()).add(i)
    new = dict(cur["slots"])
    for s_, idxs in drop.items():
        pk = cur["slots"][s_]
        new[s_] = gearsets.Pick(pk.item, tuple(a for j, a in enumerate(pk.augs) if j not in idxs))
    cand = {"slots": new, "fil": cur.get("fil", ()), "afil": cur.get("afil", ())}
    ((cand, cand_ev),) = ev_states([cand])
    if cand_ev["score"] >= cur_ev["score"] - 1e-9:
        dropped = [f"{s_}: {cur['slots'][s_].augs[i]}" for s_, i in useless]
        say(f"  dropped {len(dropped)} augment(s) with no effect")
        return cand, cand_ev, dropped
    for s_, i in sorted(useless, key=lambda t: (t[0], -t[1])):          # interacting copies (set pieces): one at a time, highest index first
        pk = cur["slots"].get(s_)
        if pk is None or i >= len(pk.augs):
            continue
        name = pk.augs[i]
        trial = without(cur, s_, i)
        ((trial, t_ev),) = ev_states([trial])
        if t_ev["score"] >= cur_ev["score"] - 1e-9:
            cur, cur_ev = trial, t_ev
            dropped.append(f"{s_}: {name}")
    return cur, cur_ev, dropped
