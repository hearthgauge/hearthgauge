"""Forced filigree set-tier probing (``optimise(fil_sets=True)`` / ``--fil-sets``), run once after the normal search.

The CP-SAT model prices a filigree set tier jointly, but with the weights of the reference state (see the gearopt notes, "Known limits of
the filigree set pricing"): a tier whose effects all weigh 0 at the reference is dropped, ``mrr_eff = min(raw, cap)`` is a kink, and J is
not separable, so a package that needs 5 pieces to pay off is undervalued by single-unit marginals. This pass does not trust the model:
for every filigree set whose tier the incumbent did not reach (and whose tier carries an effect the role weighs, or a spell power / lore /
caster level / spell crit / MRR / MRRCap effect), it builds a state whose sentient-weapon and artifact filigrees are forced to reach that
tier, fills the remaining slots with the best singles, and scores it with the real evaluator (``Problem.evaluate`` through the caller's
``ev_states``). It then tries pairs of sets (e.g. 5 + 5 of 10) among the best single probes. The best state replaces the incumbent only
when its penalised score is higher. Every probe is reported (``result["fil_sets"]``).

Depends on ``base``, ``linear`` and ``refine``; ``search`` calls :func:`probe`, only when asked.
"""
from __future__ import annotations

import math

from .base import W_EPS
from .linear import sig
from .problem import Problem
from .refine import fil_legal, fil_limits

MAX_PROBES = 48                       # [D] default budget of real evaluations (about 0.3 s each, spread over the workers), 2026-12-07
STAGE1_SHARE = 2 / 3                  # [D] share of the budget for single-set probes; the rest goes to pairs, 2026-12-07
TOP_SETS_FOR_PAIRS = 5                # [D] pairs are formed among the best this many sets of stage 1, 2026-12-07
# effect types worth probing even when their weight at the reference is 0 (the model's blind spots: the cap kink and the products)
_ALWAYS_PROBE = ("MRR", "SpellPower", "SpellLore", "SpellCrit", "CasterLevel")


def _lin(o, w: dict) -> float:
    """Linear value of one filigree under the round's weights (only used to order candidates)."""
    return sum(w.get(c.q, 0.0) * c.amount for c in o.contribs)


def _tier_value(cs, w: dict) -> float | None:
    """How much the role weighs a tier (sum of |weight x amount|), or None when it carries nothing worth probing. A tier whose weights
    are all 0 still counts when it carries a blind-spot effect (MRR / MRRCap, spell power, lore, caster level, spell crit): value 0.0."""
    val, hit = 0.0, False
    for c in cs:
        wq = w.get(c.q, 0.0)
        if abs(wq) > W_EPS:
            val += abs(wq * c.amount)
            hit = True
        elif any(m in str(c.q[0]) for m in _ALWAYS_PROBE):
            hit = True
    return val if hit else None


def _pct(logj: float, ref: float) -> float:
    return round((math.exp(logj - ref) - 1.0) * 100.0, 3)


class _Ctx:
    """What one probing pass needs: the problem, the pool of filigrees, the weights, the incumbent and its capacity."""

    def __init__(self, P: Problem, W: dict | None, state: dict):
        self.P, self.state = P, state
        self.w = (W or {}).get("w") or {}
        self.pool = {o.name: o for o in P.fils}
        self.ns, self.na, self.tot = fil_limits(P, state)
        self.cap = min(self.ns + self.na, self.tot)
        self.inc = list(state.get("fil", ())) + list(state.get("afil", ()))
        self.by_lin = sorted(self.pool.values(), key=lambda o: (-_lin(o, self.w), o.name))

    def count(self, names, sname: str) -> int:
        return sum(self.pool[n].sets.get(sname, 0) for n in names if n in self.pool)

    def members(self, sname: str) -> list:
        """The pieces of a set, the incumbent's first, then by linear value."""
        inc = set(self.inc)
        return sorted((o for o in self.pool.values() if o.sets.get(sname, 0) > 0), key=lambda o: (o.name not in inc, -_lin(o, self.w), o.name))

    def force(self, plan: list) -> list | None:
        """The filigrees that reach every ``(set, pieces)`` of ``plan``; None when the pool or the capacity cannot."""
        forced: list = []
        for sname, need in plan:
            for o in self.members(sname):
                if self.count(forced, sname) >= need:
                    break
                if o.name not in forced:
                    forced.append(o.name)
            if self.count(forced, sname) < need:
                return None
        return forced if len(forced) <= self.cap else None

    def build(self, forced: list) -> tuple[dict, list]:
        """``(state, fillers)``: the forced pieces plus the best singles (the incumbent's others first) up to the capacity; sentient first."""
        names = list(forced)
        fillers = []
        for n in sorted((n for n in self.inc if n not in names), key=lambda n: (-_lin(self.pool[n], self.w) if n in self.pool else 0.0, n)):
            if len(names) < self.cap:
                names.append(n)
                fillers.append(n)
        for o in self.by_lin:
            if len(names) >= self.cap or _lin(o, self.w) <= 0:
                break
            if o.name not in names:
                names.append(o.name)
                fillers.append(o.name)
        st = {"slots": self.state["slots"], "fil": tuple(names[:self.ns]), "afil": tuple(names[self.ns:self.ns + self.na])}
        return st, fillers


def _stage1_plans(cx: _Ctx) -> list:
    """``[(priority, set, pieces)]``: every unreached, valued tier of every set the pool can complete and the capacity can hold."""
    out = []
    names = sorted({s for o in cx.pool.values() for s in o.sets})
    for sname in names:
        have = cx.count(cx.inc, sname)
        avail = sum(o.sets[sname] for o in cx.pool.values() if sname in o.sets)
        for need, cs in cx.P.set_tiers(sname):
            if need <= have or need > cx.cap or need > avail:
                continue
            v = _tier_value(cs, cx.w)
            if v is not None:
                out.append((v, sname, need))
    out.sort(key=lambda t: (-t[0], t[1], t[2]))
    return out


def _run(cx: _Ctx, plans: list, inc_ev: dict, ev_states, seen: set) -> list:
    """Evaluate the plans (a plan is ``[(set, pieces), ...]``): one row each, states kept under ``_state`` / ``_ev``."""
    jobs = []
    for plan in plans:
        forced = cx.force(plan)
        if forced is None:
            continue
        st, fillers = cx.build(forced)
        if not fil_legal(cx.P, st) or sig(st) in seen:
            continue
        seen.add(sig(st))
        jobs.append((plan, forced, fillers, st))
    rows = []
    for (plan, forced, fillers, st), (_s, ev) in zip(jobs, ev_states([j[3] for j in jobs]) if jobs else []):
        rows.append({"plan": " + ".join(f"{s} x{n}" for s, n in plan), "sets": [[s, n] for s, n in plan], "forced": forced, "fillers": fillers,
                     "fil": list(st["fil"]), "afil": list(st["afil"]), "J_delta_pct": _pct(ev["logJ"], inc_ev["logJ"]),
                     "score_delta": round(ev["score"] - inc_ev["score"], 6), "_state": st, "_ev": ev})
    return rows


def probe(P: Problem, W: dict | None, state: dict, ev: dict, ev_states, say=None, max_probes: int | None = None) -> tuple[dict, dict, dict]:
    """Probe the filigree set tiers around the incumbent ``(state, ev)``: ``(state, ev, report)``, the state replaced only by a strictly
    better one (penalised score). ``ev_states(states)`` is the caller's cached engine evaluator (``[(state, ev)]`` with ``ev['score']``).
    ``report`` is the ``fil_sets`` block of the result."""
    say = say or (lambda m: None)
    budget = MAX_PROBES if max_probes is None else max(0, int(max_probes))
    cx = _Ctx(P, W, state)
    report: dict = {"capacity": cx.cap, "sentient_slots": cx.ns, "artifact_slots": cx.na, "incumbent_filigrees": cx.inc,
                    "incumbent_sets": {s: cx.count(cx.inc, s) for s in sorted({s for n in cx.inc if n in cx.pool for s in cx.pool[n].sets})},
                    "budget": budget, "probes": [], "adopted": None, "J_delta_pct": 0.0, "evidence": "D"}
    if cx.cap <= 0:
        report["note"] = ("no filigree capacity (the weapon is not sentient-capable at this level and there is no minor artifact), nothing to probe. "
                          "Fix: none needed; wear a sentient-capable weapon or a minor artifact to use filigrees.")
        return state, ev, report
    seen = {sig(state)}
    plans1 = _stage1_plans(cx)
    n1 = min(len(plans1), max(1, int(budget * STAGE1_SHARE)) if budget else 0)
    rows = _run(cx, [[(s, n)] for _v, s, n in plans1[:n1]], ev, ev_states, seen)
    say(f"fil-sets: {len(rows)} single-set probes ({len(plans1)} unreached tiers, budget {budget})")
    best_per_set: dict = {}
    for r in rows:
        s = r["sets"][0][0]
        best_per_set[s] = max(best_per_set.get(s, -1e18), r["score_delta"])
    top = sorted(best_per_set, key=lambda s: (-best_per_set[s], s))[:TOP_SETS_FOR_PAIRS]
    singles = {(r["sets"][0][0], r["sets"][0][1]): r["score_delta"] for r in rows}
    pairs = []
    for i, a in enumerate(top):
        for b in top[i + 1:]:
            for (sa, na_), da in singles.items():
                if sa != a:
                    continue
                for (sb, nb), db in singles.items():
                    if sb == b and na_ + nb <= cx.cap:
                        pairs.append((da + db, [(a, na_), (b, nb)]))
    pairs.sort(key=lambda t: (-t[0], repr(t[1])))
    rows += _run(cx, [p for _d, p in pairs[:max(0, budget - len(rows))]], ev, ev_states, seen)
    report["unprobed_tiers"] = max(0, len(plans1) - n1)
    report["pairs_tried"] = sum(1 for r in rows if len(r["sets"]) == 2)
    best = max(rows, key=lambda r: (r["_ev"]["score"], r["plan"]), default=None)
    new_state, new_ev = state, ev
    if best is not None and best["_ev"]["score"] > ev["score"] + 1e-9:
        new_state, new_ev = best["_state"], best["_ev"]
        report["adopted"] = best["plan"]
        report["J_delta_pct"] = best["J_delta_pct"]
        say(f"fil-sets: adopted {best['plan']} (J {best['J_delta_pct']:+.2f}%)")
    else:
        say("fil-sets: no probe beats the incumbent")
    report["probes"] = [{k: v for k, v in r.items() if not k.startswith("_")} for r in sorted(rows, key=lambda r: (-r["score_delta"], r["plan"]))]
    for r in report["probes"]:
        r["adopted"] = r["plan"] == report["adopted"]
    return new_state, new_ev, report
