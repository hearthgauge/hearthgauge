"""What is done with an EvalResult: the intent-dependent part (engine lock, violations, feasibility, vectors, scalarisation), Pareto dominance,
the decomposition of a gain by evidence level and ``explain_gain``. Depends on ``core``, ``intent_model``, ``sheets`` and ``base``.
"""
from __future__ import annotations

import copy
import math

from .base import CONTENT_STEP, D_MASK_EPS, D_SHARE_FLAG, EHP_FLOOR_FRAC, MIN_MEANINGFUL_GAIN, VERDICT_RANK
from .sheets import role_of
from .intent_model import ALTER_GIFT_PACK, Intent, content_missing, owned_packs
from .core import _ordered_flags


ROLE_LOCK_ENGINES = ("tank", "healer")      # engines judged on survival only (score.THRESHOLDS["damage_exempt_engines"])
ROLE_LOCK_RATIO = 0.75                      # [C] score.THRESHOLDS["engine_ambiguity_ratio"]: a family within 75 % of the winner's tree/weapon score is ambiguous, not refuted, 2026-11-12


def role_engine_ambiguous(engine: str, scores) -> bool:
    """True when the engine lock of a tank or healer run should not refuse a build that ``damage.detect_engine`` reads as another engine.

    Round 6 (src#maint-agent-eval section 7 item 1): the healer engine is detected from three trees and a title word, and any weapon in
    hand adds 15 melee points, so a Sacred Fist healer with a longsword scored melee 52 against healer 40 and every healer seed died at
    the lock. A tank or healer engine has no damage axis (``score.THRESHOLDS["damage_exempt_engines"]``) and its DPS_rel is not used for
    a verdict, so a wrong family changes no number; the lock only has to keep clear refutations out. The engine is accepted when its own
    score is at least ``ROLE_LOCK_RATIO`` of the best family's, the ambiguity ratio ``score.py`` already uses to flag ``engine_ambiguous``.
    Level D (a classification heuristic); other engines keep the strict lock because their DPS_rel is relative to the detected family."""
    if engine not in ROLE_LOCK_ENGINES or not scores:
        return False
    best = max(scores.values())
    return best > 0 and scores.get(engine, 0.0) >= ROLE_LOCK_RATIO * best


def _violations(core: dict, intent: Intent) -> tuple[float, list]:
    """(violation, reasons) of an evaluation under an intent: legality, engine lock, verdict floor, skull floor."""
    lg = core["legal"]
    viol, why = 0.0, []
    if not lg["ok"]:
        viol += max(lg["violation"], 1.0)
        why += [f"legal: {e}" for e in lg["errors"][:6]] or ["legal: not ok"]
        return viol, why
    det = core.get("engine_detected")
    allowed = {intent.engine, *intent.allow_engines}
    if det not in allowed and not role_engine_ambiguous(intent.engine, core.get("engine_scores")):
        viol += 1.0
        why.append(f"engine_mismatch: detected {det!r}, intent {intent.engine!r}")
    v = core["verdict"]
    if VERDICT_RANK[v["verdict"]] > VERDICT_RANK[intent.min_verdict]:
        b = v.get("bounds") or {}
        g = 0.0
        if not b.get("exempt"):
            sv = max(b.get("skull_viable_mid") or 0, 1e-9)
            dv = max(b.get("dps_rel_viable") or 0, 1e-9)
            g = max(0.0, (sv - v["skull"][1]) / sv) + max(0.0, (dv - core["dps"]["raw"]["mid"]) / dv)
        elif v.get("tank"):                    # round 7: the tank verdict is EHP_time >= threshold and TTL >= t_pull, so the violation is the distance to them
            tk = v["tank"]
            g = max(0.0, 1 - tk["ehp_time"] / max(tk["threshold"], 1e-9), 1 - tk["ttl"] / max(tk["t_pull"], 1e-9))
        else:                                  # round 6: tank / healer are judged by their role guards, so the violation is the distance to them
            from .. import survival
            g = survival.guard_shortfall(core.get("stat_values") or {}, role_of(intent.engine))
        viol += max(g, 0.01)
        why.append(f"verdict: {v['verdict']} below required {intent.min_verdict}")
        if v.get("tank"):
            tk = v["tank"]
            why.append(f"tank: EHP_time {tk['ehp_time']:,.0f} / needs {tk['threshold']:,.0f}, TTL {tk['ttl']:.1f} s / needs {tk['t_pull']:.1f} s at R{tk['skull']}")
        if b.get("exempt"):
            from .. import survival
            short = survival.guard_misses(core.get("stat_values") or {}, role_of(intent.engine))
            if short:
                why.append(f"role guards ({role_of(intent.engine)}, level D): " + "; ".join(short))
    miss = content_missing(core.get("content") or {}, owned_packs(intent))
    n_miss = len(miss["items"]) + len(miss["trees"]) + len(miss["alter_gift"])
    if n_miss:
        viol += min(1.0, CONTENT_STEP * n_miss)
        shown = [f"{i} ({', '.join(ps)})" for i, ps in sorted(miss["items"].items())]
        parts = shown[:4] + ([f"{len(shown) - 4} more item(s)"] if len(shown) > 4 else []) + [f"tree {t}" for t in miss["trees"]] \
            + [f"Alter Dark Gift ({ALTER_GIFT_PACK} saga)" for _ in miss["alter_gift"][:1]]
        why.append(f"content: not owned with content {intent.content!r}: " + "; ".join(parts))
    ehp = core.get("ehp") or {}
    if intent.role == "dps" and intent.min_verdict != "not viable" and ehp.get("floor") and ehp["value"] < ehp["floor"]:
        viol += (ehp["floor"] - ehp["value"]) / ehp["floor"]
        why.append(f"ehp: robust EHP {ehp['value']:.0f} at R{ehp.get('skull')} below the floor {ehp['floor']:.0f} "
                   f"({EHP_FLOOR_FRAC:g} x p10 of the {ehp.get('pool')} KB pool)")
    if intent.min_skull is not None and v["skull"][1] < intent.min_skull:
        viol += (intent.min_skull - v["skull"][1]) / max(intent.min_skull, 1.0)
        why.append(f"skull: held R{v['skull'][1]} below required R{intent.min_skull:g}")
    return viol, why


def _finalize(core: dict, intent: Intent, tier: str | None = None) -> dict:
    """Apply the intent (role order, weights, constraints) to the invariant core: returns a fresh EvalResult.

    ``tier`` is the tier the caller asked for (a richer stored row may answer a lighter request); None means the stored row's tier."""
    res = copy.deepcopy(core)
    viol, why = _violations(core, intent)
    res["violation"], res["violations"], res["feasible"] = viol, why, viol == 0.0
    flags = set(res.get("flags") or [])
    # the flag follows the violation of ``_violations``: an evaluated (legal) build whose engine is not allowed, a blank build (None) included
    if (res.get("legal") or {}).get("ok") and res.get("engine_detected") not in {intent.engine, *intent.allow_engines}:
        flags.add("engine_mismatch")
        if role_engine_ambiguous(intent.engine, res.get("engine_scores")):
            flags.discard("engine_mismatch")
            flags.add("engine_ambiguous")
    res["flags"] = _ordered_flags(flags)
    order = ("dps", "ehp", "gear") if intent.role == "dps" else ("ehp", "dps", "gear")
    res["order"] = list(order)
    res["role"] = intent.role

    # a zero gear weight on a screen row hides the kit objective: a richer memo row (screen+kit) must answer like a cold evaluation (engine loop 117)
    hide_gear = intent.weights[2] <= 0 and (tier or res.get("tier")) != "full"

    def vec(obj, which):
        out = []
        for name in order:
            if name == "dps":
                out.append(obj["dps"][which])
            elif name == "ehp":
                out.append(obj["ehp"])
            else:
                out.append(None if hide_gear or obj.get("gear") is None else obj["gear"][which])
        return tuple(out)

    obj = res["obj"]
    res["vector"], res["vector_lo"], res["vector_hi"] = vec(obj, "mid"), vec(obj, "lo"), vec(obj, "hi")
    res["scalar"] = scalarize(res, intent.weights)
    res["scalar_lo"] = _scalar_of(res["vector_lo"], order, intent.weights)
    if "obj_full" in res:
        of = dict(obj, dps=res["obj_full"]["dps"])
        res["vector_full"], res["vector_full_lo"], res["vector_full_hi"] = vec(of, "mid"), vec(of, "lo"), vec(of, "hi")
        res["scalar_full"] = _scalar_of(res["vector_full"], order, intent.weights)
    res["intent_key"] = intent.eval_key()
    return res


def _scalar_of(vector, order, weights) -> float:
    w = dict(zip(("dps", "ehp", "gear"), weights))
    return sum(w[name] * math.log(max(v, 1e-6)) for name, v in zip(order, vector) if v is not None and w[name] > 0)


def scalarize(res: dict, weights) -> float:
    """W = sum w_i ln(max(O_i, 1e-6)) over the vector of ``res`` (weights in Intent order: dps, ehp, gear; an objective that
    was not computed, e.g. O3 when its weight is 0, is skipped)."""
    return _scalar_of(res["vector"], res.get("order") or ("dps", "ehp", "gear"), weights)


def objective_vector(res: dict, intent: Intent | None = None) -> tuple:
    """(O1, O2, O3) in ``res["order"]`` (dps, ehp, gear for role dps; ehp, dps, gear for tank and healer)."""
    return tuple(res["vector"])



# --------------------------------------------------------------------------- dominance
def dominates(a: dict, b: dict, intent: Intent | None = None, certain: bool = False, use: str = "screen") -> bool:
    """Deb constrained domination, then Pareto on ``vector_lo`` (all objectives maximised).

    A feasible result beats an infeasible one; two infeasible results compare by violation; two feasible results compare on the
    lower bounds (``use="full"`` compares the tier-2 vectors). ``certain=True`` additionally needs ``a``'s lower bound to beat
    ``b``'s UPPER bound on the DPS objective (strictly) and on every other objective (at least): intervals must not overlap.
    An objective that was not computed (None) is ignored.
    """
    fa, fb = bool(a["feasible"]), bool(b["feasible"])
    if fa != fb:
        return fa
    if not fa:
        return a["violation"] < b["violation"]
    lo, hi = ("vector_lo", "vector_hi") if use == "screen" else ("vector_full_lo", "vector_full_hi")
    va, vb = a[lo], b[lo]
    if certain:
        vb = b[hi]
    pairs = [(x, y, name) for x, y, name in zip(va, vb, a.get("order") or ("dps", "ehp", "gear")) if x is not None and y is not None]
    if not pairs:
        return False
    if certain:
        return all((x > y) if name == "dps" else (x >= y) for x, y, name in pairs)
    return all(x >= y for x, y, _ in pairs) and any(x > y for x, y, _ in pairs)


# --------------------------------------------------------------------------- decomposition by evidence level
_LEVEL_ORDER = {"E": 0, "M": 1, "C": 2, "D": 3}


def _worst(*levels) -> str:
    ls = [x for x in levels if x in _LEVEL_ORDER]
    return max(ls, key=_LEVEL_ORDER.get) if ls else "D"


def _term_gains(cf: dict, bf: dict, scale: float) -> tuple[dict, dict]:
    """Per damage term the gain of the candidate block ``cf`` over the baseline block ``bf`` (in ``scale`` units) with its evidence level,
    and the gains summed by level E / M / C / D."""
    from .. import damage
    terms = {}
    by_level = dict.fromkeys(("E", "M", "C", "D"), 0.0)
    for t in damage.TERMS:
        c, bsl = cf["terms"].get(t, 0.0), bf["terms"].get(t, 0.0)
        lv = _worst(cf["levels"].get(t), bf["levels"].get(t)) if (c or bsl) else (cf["levels"].get(t) or "D")
        gain = (c - bsl) / scale
        terms[t] = {"baseline": bsl, "candidate": c, "gain": gain, "level": lv}
        by_level[lv] += gain
    return terms, by_level


def _moved_d_stats(cf: dict, bf: dict) -> list:
    """Level-D sheet stats whose value differs between the baseline and the candidate block (or is missing in one)."""
    moved = []
    for k in sorted(set(cf.get("d_stats") or {}) | set(bf.get("d_stats") or {})):
        x, y = (bf.get("d_stats") or {}).get(k), (cf.get("d_stats") or {}).get(k)
        if x is None or y is None or abs(y - x) > 1e-9:
            moved.append({"stat": k, "baseline": x, "candidate": y})
    return moved


def decompose(res: dict, baseline: dict) -> dict:
    """Evidence-level decomposition of the DPS gain of ``res`` over ``baseline`` (both tier-2 results; design 4.5).

    Per damage term ``t`` in auto, sneak, imbue, spell, procs, actives, aoe: ``gain_t = (T_res[t] - T_base[t]) / KBREF`` on the
    UNCAPPED terms (the cap must not hide D), KBREF = the KB build-aware median DPS_eff of the engine. The level of a term is the
    worse of its levels in the two builds. ``core_gain`` sums the E and M terms, ``c_gain`` the C terms, ``d_gain`` the D terms;
    ``d_share_of_gain = d_gain / total_gain`` when the total gain is positive, else None (it can leave [0, 1] when terms have
    opposite signs). ``d_share_gt_50`` and ``review`` are set when the share is ``>= D_SHARE_FLAG`` (0.5, inclusive: design 4.5
    writes ``>= 0.5``; the flag name is a label) AND when a positive D gain hides a core + C loss (``d_masks_core_loss``, share
    None because the total gain is not positive; review F19). The share on the credited (capped) numbers is reported
    as ``credited``. Stat-level D keys that moved (spell_power, temp_hp, skills, intimidate) are listed.

    ``meaningful`` (B4) is true when the total gain reaches ``MIN_MEANINGFUL_GAIN`` (0.02 KB-median units): below it
    ``d_share_of_gain`` is None (``d_share_raw`` keeps the ratio for the audit trail), ``credited.d_share`` is None and
    ``d_share_gt_50`` cannot fire from the share (it still fires for ``d_masks_core_loss`` when the D gain itself is meaningful).
    Callers that print or test the share (generate.py ``acceptance_checks`` M4-6, the report) use ``d_share_of_gain is None`` as
    "n/a" and ``dec["meaningful"]`` to tell "no gain to speak of" from "total gain not positive".
    """
    cf = (res.get("dps") or {}).get("full")
    bf = (baseline.get("dps") or {}).get("full")
    if not cf or not bf:
        raise ValueError("decompose needs tier-2 results (evaluate(..., tier='full')). Fix: evaluate both builds with tier='full'.")
    kbref = cf.get("kbref") or bf.get("kbref")
    unit = "KB-median build-aware DPS_eff" if kbref else "model DPS (no KB reference for this engine)"
    scale = kbref or 1.0
    terms, by_level = _term_gains(cf, bf, scale)
    core_gain = by_level["E"] + by_level["M"]
    c_gain, d_gain = by_level["C"], by_level["D"]
    total = core_gain + c_gain + d_gain
    # B4: a share of a negligible gain is noise (caster 01-peak: +0.004 and a D share of 1.00 sat in the review queue). The gain is
    # "meaningful" from MIN_MEANINGFUL_GAIN on: in KB-median units when the engine has a KB reference, else as a fraction of the
    # baseline's own DPS_eff (the unit is then the model DPS, which has no common scale).
    mat_scale = 1.0 if kbref else max(float(bf.get("eff") or 0.0), 1e-9)       # gains are already in KB-median units when kbref is set
    meaningful = (total / mat_scale) >= MIN_MEANINGFUL_GAIN
    share_raw = (d_gain / total) if total > 1e-12 else None
    share = share_raw if meaningful else None
    eff_gain = (cf["eff"] - bf["eff"]) / scale
    d_cred = (cf["d_counted"] - bf["d_counted"]) / scale
    cred_meaningful = (eff_gain / mat_scale) >= MIN_MEANINGFUL_GAIN
    cred_share = (d_cred / eff_gain) if (eff_gain > 1e-12 and cred_meaningful) else None
    moved = _moved_d_stats(cf, bf)
    # Review F19: the share is undefined when the total gain is <= 0, but a D gain that hides a core LOSS (the total gain is
    # at or below zero only because D rose) is exactly what the flag exists for: it fires on that case too. B4: the D gain that
    # does the hiding must itself be meaningful.
    d_meaningful = (d_gain / mat_scale) >= MIN_MEANINGFUL_GAIN
    masks_core_loss = d_meaningful and (core_gain + c_gain) < -D_MASK_EPS
    flags = ["d_share_gt_50", "review"] if ((share is not None and share >= D_SHARE_FLAG) or masks_core_loss) else []
    return {"unit": unit, "kbref": kbref, "terms": terms, "by_level": by_level, "core_gain": core_gain, "c_gain": c_gain,
            "d_gain": d_gain, "total_gain": total, "d_share_of_gain": share, "d_share_raw": share_raw,
            "meaningful": bool(meaningful), "min_meaningful_gain": MIN_MEANINGFUL_GAIN, "d_masks_core_loss": bool(masks_core_loss),
            "credited": {"eff_gain": eff_gain, "d_gain": d_cred, "d_share": cred_share},
            "sum_check": sum(x["gain"] for x in terms.values()) - total, "stat_levels_moved": moved, "flags": flags,
            "ratio_baseline": bf.get("ratio_kb"), "ratio_candidate": cf.get("ratio_kb")}


def explain_gain(parent_res: dict, child_res: dict) -> dict:
    """Per-term and per-objective deltas between a parent and its child (for moves provenance). Uses tier-2 terms when both
    results have them, else the sheet-only terms; includes flag and verdict changes."""
    pf, cf = parent_res["dps"].get("full"), child_res["dps"].get("full")
    if pf and cf:
        tier, pt, ct, scale = "full", pf["terms"], cf["terms"], (cf.get("kbref") or pf.get("kbref") or 1.0)
    else:
        tier, pt, ct, scale = "screen", parent_res["dps"]["terms"], child_res["dps"]["terms"], (parent_res["dps"].get("ref") or 1.0)
    terms = {k: (ct.get(k, 0.0) - pt.get(k, 0.0)) / scale for k in sorted(set(pt) | set(ct))}
    names = child_res.get("order") or ["dps", "ehp", "gear"]
    vec = {}
    for name, a, b in zip(names, parent_res["vector"], child_res["vector"]):
        if a is None or b is None:
            continue
        vec[name] = {"parent": a, "child": b, "abs": b - a, "rel": (b / a - 1.0) if a else None}
    pfl, cfl = set(parent_res["flags"]), set(child_res["flags"])
    return {"tier": tier, "terms": terms, "terms_unit": "KB-median build-aware DPS_eff" if tier == "full" and scale != 1.0 else "reference DPS",
            "objectives": vec, "scalar_delta": child_res["scalar"] - parent_res["scalar"],
            "flags_added": sorted(cfl - pfl), "flags_removed": sorted(pfl - cfl),
            "verdict": [parent_res["verdict"]["verdict"], child_res["verdict"]["verdict"]],
            "feasible": [parent_res["feasible"], child_res["feasible"]]}
