"""The MRR / MRR cap coupling (``optimise(mrr_coupling=True)`` / ``--mrr-coupling``), the pure helpers.

The stats engine reports ``mrr_eff = min(mrr, mrr_cap)`` (the cap is the sheet's, none for medium and heavy armour). The separable model
prices a unit of each query at the reference state, so at a reference below the cap the weight of ``MRRCap`` is about 0 and above it the
weight of ``MRR`` is about 0: a move that raises both together (a filigree set that gives ``MRRCap`` with ``MRR`` pieces) has no value.
With the flag, ``Problem.compute_weights`` measures one value curve of the EFFECTIVE MRR with the real evaluator (the cap lifted, the raw
MRR moved by a few steps around the reference), the two queries leave the separable objective, and ``Model._add_mrr_coupling`` puts the
curve on an integer variable ``eff = min(raw, cap)`` built from the same stacking groups as every other query. ``W["mrr"]`` carries the
curve; it exists only with the flag, so the default weights and model are unchanged. The cap applies only for the Cloth / Light armour
stances (``armour_rules``, ``stances_of``, ``cap_base``): ``eff_of`` and ``Model._add_armour_conditional_cap`` follow the engine's rule.

Depends on nothing in the package.
"""
from __future__ import annotations

Q_RAW = ("MRR", None, False, None)         # the queries of the raw MRR and of the cap (an unqualified, non-percent total each)
Q_CAP = ("MRRCap", None, False, None)
QUERIES = (Q_RAW, Q_CAP)
LIFT = 1000.0                              # [D] a cap far above any MRR a build can reach: lifts the cap in the probes, 2026-12-08
STEPS = (1, 5, 25)                         # [D] probe distances in steps of ``STEP_BY_TYPE["MRR"]``, as the other value curves, 2026-12-08


UNSET = object()                           # ``armour_type`` not given: the reference's cap rule is kept (the reading before 2026-12-08)
CLOTH_STANCE, LIGHT_STANCE = "Cloth Armor", "Light Armor"
CAP_BASE = {CLOTH_STANCE: 50.0, LIGHT_STANCE: 100.0}   # [E] stats/sheet_values.py add_derived_sources: Base MRR cap (Cloth) 50, (Light) 100, 2026-12-08
CAP_STANCES = tuple(CAP_BASE)


def armour_rules(ref_stances, declared_stances, feats) -> dict:
    """The armour part of ``W["mrr"]``: what the stats engine reads to decide whether an MRR cap applies (``compute_defense``: only with the
    Cloth Armor or Light Armor stance). ``ref_stances``: the reference's stances; ``declared_stances``: stances of the scenario / build (they
    hold whatever the armour is); ``feats``: the feats of the reference (Mithral Body: Light stance, Adamantine Body: no Cloth stance)."""
    const = [s for s in CAP_STANCES if s in set(declared_stances or ())]
    return {"mithral": bool(feats.get("Mithral Body")), "adamantine": bool(feats.get("Adamantine Body")), "const": const,
            "base_ref": cap_base(ref_stances) or 0.0}


def stances_of(rules: dict, armour_type) -> set:
    """The cap-relevant stances of a worn armour type (``None`` / "" / Cloth / Docent / Light / Medium / Heavy), as the Stances.xml auto
    requirements give them: Cloth for cloth, docent or no armour unless Mithral / Adamantine Body; Light for light armour or Mithral Body."""
    t = (armour_type or "").lower()
    out = set(rules.get("const") or ())
    if t in ("", "cloth", "docent") and not (rules.get("mithral") or rules.get("adamantine")):
        out.add(CLOTH_STANCE)
    if t == "light" or rules.get("mithral"):
        out.add(LIGHT_STANCE)
    return out


def cap_base(stances) -> float | None:
    """The base MRR cap of a stance set (the larger of the Cloth and Light rows), ``None`` when no cap applies (medium / heavy armour)."""
    vals = [CAP_BASE[s] for s in CAP_STANCES if s in stances]
    return max(vals) if vals else None


def eff_of(M: dict, T: dict, ref_T: dict, armour_type=UNSET) -> tuple[float, float]:
    """``(eff, x)``: the effective MRR of query totals ``T`` (``ref_T`` are the totals of the reference) and its distance to the lifted-cap
    reference ``M["raw_ref"]`` (the abscissa of the curve ``M["lines"]``). With ``armour_type`` (and ``M["armour"]``) the cap follows the
    engine: it applies only for the Cloth / Light stances of that armour, its base is 50 / 100 and the reference's unmodelled part is kept;
    without it the cap of the reference is assumed in force."""
    raw = M["raw_ref"] + T.get(Q_RAW, 0.0) - ref_T.get(Q_RAW, 0.0)
    cap, rules = M["cap_ref"], M.get("armour")
    if rules is not None and armour_type is not UNSET:
        base = cap_base(stances_of(rules, armour_type))
        if base is None:
            return raw, raw - M["raw_ref"]
        unmod = (cap - rules["base_ref"] - ref_T.get(Q_CAP, 0.0)) if cap is not None else 0.0
        eff = min(raw, base + unmod + T.get(Q_CAP, 0.0))
    elif cap is not None:
        eff = min(raw, cap + T.get(Q_CAP, 0.0) - ref_T.get(Q_CAP, 0.0))
    else:
        eff = raw
    return eff, eff - M["raw_ref"]


def value(M: dict, T: dict, ref_T: dict, armour_type=UNSET) -> float:
    """Value in log J of the effective MRR of query totals ``T``, on the measured concave curve (0 at the lifted reference)."""
    x = eff_of(M, T, ref_T, armour_type)[1]
    return min(slope * x + icpt for slope, icpt in M["lines"])


def summary(M: dict) -> dict:
    """The coupling of a round as the result reports it (curve lines rounded)."""
    out = {"raw_ref": M["raw_ref"], "cap_ref": M["cap_ref"], "slope_at_ref": round(M["slope0"], 6),
           "lines": [[round(s, 6), round(i, 6)] for s, i in M["lines"]]}
    rules = M.get("armour")
    if rules is not None:                        # the cap follows the worn armour (Cloth / Light stances only), cap_ref is the reference's
        out["armour_rule"] = {"base_ref": rules["base_ref"], "declared_cap_stances": list(rules["const"]),
                              "mithral_body": rules["mithral"], "adamantine_body": rules["adamantine"]}
    return out
