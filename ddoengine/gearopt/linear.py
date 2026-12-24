"""The linear stacking model: ``totals`` per query, dominance pruning, residual shortlists, ``EMPTY`` and the state signature ``sig``.

Depends on ``base`` and ``problem``.
"""
from __future__ import annotations

import collections
import dataclasses

from .. import gearsets
from . import mrrcouple
from .base import ORB_TYPES, Opt, SHIELD_KINDS, SHORTLIST, SHORTLIST_PER_KIND, W_EPS
from .problem import Problem


def totals(contribs) -> dict:
    """Totals per query under the stacking rules: "highest" groups take their maximum, "always" groups add up."""
    hi: dict = {}
    al: dict = collections.defaultdict(float)
    for c in contribs:
        if c.mode == "highest":
            k = (c.q, c.g)
            if k not in hi or abs(c.amount) > abs(hi[k]):
                hi[k] = c.amount
        else:
            al[c.q] += c.amount
    out: dict = collections.defaultdict(float)
    for (q, _g), a in hi.items():
        out[q] += a
    for q, a in al.items():
        out[q] += a
    return dict(out)


def lin_total(contribs, w: dict) -> float:
    return sum(w.get(q, 0.0) * a for q, a in totals(contribs).items())


def _vec(o: Opt) -> dict:
    """Per (query, group) value of one candidate alone: the sum for always, the largest-magnitude signed amount for highest (a penalty is never read as 0, as in ``totals``)."""
    v: dict = {}
    for c in o.contribs:
        k = (c.q, c.g)
        if c.mode == "always":
            v[k] = v.get(k, 0.0) + c.amount
        elif k not in v or abs(c.amount) > abs(v[k]):
            v[k] = c.amount
    return v


def dominated(a: Opt, b: Opt, w: dict) -> bool:
    """True when ``b`` is at least as good as ``a`` in every respect the model sees (so ``a`` can never be needed)."""
    if a.inline:
        return False
    if b.minor_artifact and not a.minor_artifact:
        return False
    if a.fil_cap > b.fil_cap or (b.suppress and not a.suppress):
        return False
    if a.sentient and not b.sentient:
        return False
    if a.resid > b.resid + 1e-12:
        return False
    for k, n in a.sets.items():
        if b.sets.get(k, 0) < n:
            return False
    for k, n in a.grants.items():
        if b.grants.get(k, 0) < n:
            return False
    for k, n in a.slots.items():
        if b.slots.get(k, 0) < n:
            return False
    if any(w.get(c.q, 0.0) < 0 for c in b.contribs) or any(w.get(c.q, 0.0) < 0 for c in a.contribs):
        return False
    va, vb = _vec(a), _vec(b)
    return all(vb.get(k, 0.0) >= va.get(k, 0.0) for k in va.keys() | vb.keys())


def prune(opts: list[Opt], w: dict, csens: dict, dominate: bool = True) -> list[Opt]:
    """Drop dead contributions, merge identical candidates, then drop the candidates dominated by another one (exact for the model;
    ``dominate=False`` for the intrinsic slots, whose items differ by what the model does not see)."""
    live = []
    for o in opts:
        cs = tuple(c for c in o.contribs if abs(w.get(c.q, 0.0)) > W_EPS or c.q in csens)
        inl = tuple(ch for ch in (tuple(prune(list(ch), w, csens)) for ch in o.inline) if ch)
        o2 = dataclasses.replace(o, contribs=cs, inline=inl)
        o2.lin = sum(w.get(c.q, 0.0) * c.amount for c in cs)
        live.append(o2)
    live.sort(key=lambda o: (-o.lin, o.name))
    kept: list[Opt] = [Opt("", "item")] if dominate else []
    merged: dict = {}
    for o in live:
        sig = (tuple(sorted((c.q, c.g, c.mode, c.amount) for c in o.contribs)), tuple(sorted(o.sets.items())), tuple(sorted(o.grants.items())),
               tuple(sorted(o.slots.items())), o.minor_artifact, o.fil_cap, o.suppress, o.sentient, round(o.resid, 9),
               tuple(tuple(c.name for c in ch) for ch in o.inline))
        if dominate and sig in merged:                       # intrinsic slots: items differ by armour type, max Dex, weapon type, which the signature (resid still 0) does not see
            merged[sig].alts = merged[sig].alts + (o.name,)
            continue
        if dominate and any(dominated(o, b, w) for b in kept):
            continue
        merged[sig] = o
        kept.append(o)
    return [o for o in kept if o.name]


def model_value(T: dict, W: dict, ref_T: dict, armour_type=mrrcouple.UNSET) -> float:
    """Value of query totals under the model of a round: the concave curve of every curved query (relative to the reference), the
    constant weight of the others; with the MRR coupling (``W["mrr"]``) the effective-MRR curve replaces the MRR and MRRCap terms
    (``armour_type``: the worn armour type, which decides whether the MRR cap applies, as in ``Model._add_mrr_coupling``)."""
    seg, w = W.get("seg") or {}, W["w"]
    mrr = W.get("mrr")
    v = 0.0
    if mrr:                                                  # opt-in coupling: MRR / MRRCap are valued once, as the effective MRR
        v += mrrcouple.value(mrr, T, ref_T, armour_type)
    for q in sorted(set(T) | set(ref_T)):                   # fixed order: float sums over a set differ by ULPs across PYTHONHASHSEED (engine loop 88)
        if mrr and q in mrrcouple.QUERIES:
            continue
        if q in seg:
            d = T.get(q, 0.0) - ref_T.get(q, 0.0)
            v += min(slope * d + icpt for slope, icpt in seg[q])
        elif q in w:
            v += w[q] * T.get(q, 0.0)
    return v


def lin_state(P: Problem, state: dict, W: dict, ref_T: dict) -> float:
    """Model value of a concrete state: every effect the engine would apply (items, augments, filigrees, set tiers)."""
    res = P.assemble(state)
    if W.get("mrr"):                                         # coupling on: the armour worn decides whether the MRR cap applies
        return model_value(totals(P.reduce_gear(res)), W, ref_T, (res.armor or {}).get("type"))
    return model_value(totals(P.reduce_gear(res)), W, ref_T)


def item_kind(o: Opt, D) -> str:
    """Shortlist bucket of an intrinsic-slot item: armour type, shield type, orb, or weapon."""
    it = D.items[o.name]
    arm = (it.get("armor") or {}).get("type")
    wt = (it.get("weapon") or {}).get("type") or ""
    if wt in SHIELD_KINDS:
        return wt
    if wt in ORB_TYPES:
        return "Orb"
    return arm or "weapon"


def shortlist(P: Problem, slot: str, opts: list[Opt]) -> list[Opt]:
    """Candidates of an intrinsic slot that get a residual (and so stay candidates): the best by linear score per kind, plus set items."""
    D = P.D
    per: dict = collections.defaultdict(list)
    for o in opts:
        per[item_kind(o, D) if slot != "Weapon1" else "weapon"].append(o)
    keep: list[Opt] = []
    for kind, lst in per.items():
        n = SHORTLIST if slot in ("Weapon1", "Weapon2") else SHORTLIST_PER_KIND
        lst = sorted(lst, key=lambda o: (-o.lin, o.name))
        top = lst[:n]
        sets = [o for o in lst[n:] if o.sets][:8]
        keep += top + sets
    # level variants (defect 3): the highest-level sibling allowed at the result level of every candidate is a candidate too
    by_name = {}
    for o in opts:
        by_name[o.name] = o
        for a in o.alts:
            by_name.setdefault(a, o)
    have = {o.name for o in keep}
    for o in list(keep):
        sib = P.best_sibling(slot, o.name)
        rep_o = by_name.get(sib) if sib else None
        if rep_o is not None and rep_o.name not in have:
            have.add(rep_o.name)
            keep.append(rep_o)
    return keep


EMPTY = Opt("", "item")


def _with_slot(state: dict, slot: str, pick) -> dict:
    return gearsets._with(state, slot, pick)


def sig(state: dict) -> tuple:
    return (tuple(sorted((s, p.item, tuple(sorted(p.augs))) for s, p in state["slots"].items())),
            tuple(sorted(state.get("fil", ()))), tuple(sorted(state.get("afil", ()))))
