"""Aggregation statistics of the gold harness: per-stat / per-tier metrics, distributions and the optional skull-DPS performance block.

Depends on cases only.
"""
from __future__ import annotations

import importlib
import math
from collections import Counter

from .cases import DEFAULT_LN_TOL, TARGET_PASS_RATE, _num, _reference

# --------------------------------------------------------------------------- statistiques d'agregation

def quantile(data, q: float):
    """Quantile `q` (0..1) par interpolation lineaire ; None si `data` est vide."""
    xs = sorted(data)
    if not xs:
        return None
    pos = (len(xs) - 1) * q
    lo, hi = int(math.floor(pos)), int(math.ceil(pos))
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def _summary(errs):
    """Mediane, quartiles et IQR d'une liste d'erreurs relatives signees."""
    if not errs:
        return {"median": None, "q1": None, "q3": None, "iqr": None, "mean_abs": None}
    q1, q3 = quantile(errs, 0.25), quantile(errs, 0.75)
    return {"median": quantile(errs, 0.5), "q1": q1, "q3": q3, "iqr": q3 - q1,
            "mean_abs": sum(abs(e) for e in errs) / len(errs)}


def _rate(n, d):
    """Rapport n/d, ou None si d == 0."""
    return (n / d) if d else None


def compute_metrics(case_results: list[dict]) -> dict:
    """Summary metrics (synthese section 5.7) over the scored lines of the computed cases."""
    rows = [(c, r) for c in case_results for r in c["rows"] if r["scored"]]
    compared = [(c, r) for c, r in rows if r["status"] in ("pass", "fail")]
    n_pass = sum(1 for _, r in compared if r["status"] == "pass")
    wsum = sum(c["weight"] for c, _ in rows)
    wpass = sum(c["weight"] for c, r in compared if r["status"] == "pass")
    metrics = {
        "n_declared": len(rows), "n_compared": len(compared), "n_pass": n_pass, "n_missing": len(rows) - len(compared),
        "pass_rate": _rate(n_pass, len(compared)), "pass_rate_all": _rate(n_pass, len(rows)),
        "pass_rate_weighted": _rate(wpass, wsum),
        "target": TARGET_PASS_RATE, "meets_target": bool(rows) and n_pass / len(rows) >= TARGET_PASS_RATE,
        "per_stat": _per_stat(compared), "integer_parity": _integer_parity(compared),
        "by_circular": _by_circular(rows), "levels": _levels(case_results),
    }
    return metrics


def _per_stat(compared) -> dict:
    """Pour chaque stat : n, reussites, mediane et IQR de l'erreur relative signee."""
    groups: dict[str, list] = {}
    for _, r in compared:
        groups.setdefault(r["stat"], []).append(r)
    out = {}
    for stat, rs in sorted(groups.items()):
        errs = [r["rel_err"] for r in rs if r["rel_err"] is not None]
        out[stat] = {"n": len(rs), "n_pass": sum(1 for r in rs if r["status"] == "pass"), **_summary(errs)}
    return out


def _integer_parity(compared) -> dict:
    """Part des entiers (caracteristiques, BAB) exacts ; les projections sont exclues."""
    ints = [r for _, r in compared if r["integer"] and not r["projection"]]
    exact = sum(1 for r in ints if r["abs_err"] is not None and abs(r["abs_err"]) < 0.5)
    return {"n": len(ints), "n_exact": exact, "rate": _rate(exact, len(ints))}


def _by_circular(rows) -> dict:
    """Taux de passage selon l'origine des stats declarees (Builder = circulaire, jeu, inconnue)."""
    buckets = {"circulaire": [], "en_jeu": [], "inconnue": []}
    for _, r in rows:
        key = "circulaire" if r.get("circular") is True else ("en_jeu" if r.get("circular") is False else "inconnue")
        buckets[key].append(r)
    return {k: {"n": len(v), "n_pass": sum(1 for r in v if r["status"] == "pass"),
                "pass_rate": _rate(sum(1 for r in v if r["status"] == "pass"), len(v))} for k, v in buckets.items() if v}


def _levels(case_results) -> dict:
    """Coverage by evidence level; a case with more than 20 % of D does not serve to calibrate (synthese section 5.7)."""
    total: Counter = Counter()
    flagged = []
    for c in case_results:
        total.update(c["levels"])
        n = sum(c["levels"].values())
        if n and c["levels"].get("D", 0) / n > 0.20:
            flagged.append(c["id"])
    n_all = sum(total.values())
    return {"counts": dict(total), "share": {k: v / n_all for k, v in total.items()} if n_all else {},
            "cases_over_20pct_default": flagged}


# --------------------------------------------------------------------------- distributions (argent)

def distributions(cases: list[dict]) -> dict:
    """Distribution of declared values per stat over the silver cases (excluded cases and suspect values left out)."""
    vals: dict[str, list] = {}
    for c in cases:
        if c.get("tier") != "argent" or c.get("excluded") or c.get("duplicate_of"):
            continue
        for name, e in (c.get("stats") or {}).items():
            v = _reference(e.get("v"))
            if v is None or e.get("suspect") or e.get("scored") is False or name.endswith("_cap"):
                continue
            vals.setdefault(name, []).append(v)
    out = {}
    for name, xs in sorted(vals.items()):
        out[name] = {"n": len(xs), "min": min(xs), "q1": quantile(xs, 0.25), "median": quantile(xs, 0.5),
                     "q3": quantile(xs, 0.75), "p90": quantile(xs, 0.9), "max": max(xs)}
    return out


# --------------------------------------------------------------------------- performance (bronze, optionnel)

def _mid(x):
    """Milieu d'un resultat (lo, mid, hi), d'une fourchette ou d'un nombre."""
    if isinstance(x, dict):
        for k in ("mid", "dps_idx", "value", "v"):
            if k in x:
                return _mid(x[k])
        return None
    if isinstance(x, (list, tuple)):
        return _num(x[1]) if len(x) == 3 else (_reference(list(x)) if len(x) == 2 else None)
    return _num(x)


def evaluate_performance(case: dict, build, sheet: dict, scenario: dict) -> dict:
    """Compare declared skull and DPS with the survival / damage modules when they exist; otherwise status 'unavailable'."""
    perf = case.get("performance") or {}
    try:
        damage = importlib.import_module("ddoengine.damage")
        survival = importlib.import_module("ddoengine.survival")
        engine, _ = damage.detect_engine(build, sheet)
        total = _mid(damage.evaluate(sheet, engine, scenario, build=build).get("dps_total"))
        idx = _mid(damage.relative(sheet, engine, scenario).get("dps_idx"))
        skull = survival.evaluate(sheet, scenario, idx if idx is not None else 1.0).get("skull", {})
    except Exception as exc:  # noqa: BLE001 - the optional performance block must report any engine failure as unavailable
        return {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
    res = {"status": "ok", "engine": engine, "dps_total": total, "skull": {}, "dps": None}
    for k, declared in ((perf.get("skull") or {}).items()):
        d, m = _num(declared), _mid(skull.get(k))
        if d is not None and m is not None and k in ("solo_current", "solo_old", "group"):
            res["skull"][k] = {"declared": d, "model": m, "error": m - d}
    dps = perf.get("dps")
    ref = _reference(dps.get("v")) if dps else None
    if ref and total and total > 0:
        res["dps"] = {"declared": ref, "model": total, "ln_ratio": math.log(total / ref),
                      "tol_ln": dps.get("tol_ln", DEFAULT_LN_TOL), "unit": dps.get("unit")}
    return res


def kendall_tau(a: list, b: list):
    """Tau de Kendall (tau-a) entre deux listes de scores de meme longueur ; None si moins de 2 elements."""
    n = len(a)
    if n < 2 or n != len(b):
        return None
    s = 0
    for i in range(n):
        for j in range(i + 1, n):
            s += _sign(a[i] - a[j]) * _sign(b[i] - b[j])
    return s / (n * (n - 1) / 2)


def _sign(x):
    """Signe de x (-1, 0, 1)."""
    return (x > 0) - (x < 0)


def performance_metrics(case_results: list[dict]) -> dict:
    """Skull error (signed and absolute mean), DPS error (ln) and Kendall tau of the rankings."""
    evals = [(c, c["performance_eval"]) for c in case_results if c.get("performance_eval", {}).get("status") == "ok"]
    sk = [v["error"] for _, e in evals for v in e["skull"].values()]
    dp = [e["dps"] for _, e in evals if e.get("dps")]
    lns = [d["ln_ratio"] for d in dp]
    out = {"n_cases": len(evals), "skull": None, "dps": None, "rank": _rank_metric(evals)}
    if sk:
        out["skull"] = {"n": len(sk), "mean_signed": sum(sk) / len(sk), "mean_abs": sum(abs(x) for x in sk) / len(sk)}
    if lns:
        med = quantile(lns, 0.5)
        out["dps"] = {"n": len(lns), "median_ln": med, "dispersion_mad": quantile([abs(x - med) for x in lns], 0.5),
                      "share_within_tol": sum(1 for d in dp if abs(d["ln_ratio"]) <= d["tol_ln"]) / len(dp)}
    return out


def _rank_metric(evals) -> dict | None:
    """Kendall tau per declared ranking group; 'insufficient' below 8 items (synthese section 5.7)."""
    groups: dict[str, list] = {}
    for c, e in evals:
        rk = (c.get("_rank") or {})
        if rk.get("group") and e.get("dps_total") is not None:
            groups.setdefault(rk["group"], []).append((rk["value"], e["dps_total"]))
    out = {}
    for g, items in groups.items():
        if len(items) < 8:
            out[g] = {"status": "insufficient", "n": len(items), "min_n": 8}
        else:
            out[g] = {"status": "ok", "n": len(items), "tau": kendall_tau([-r for r, _ in items], [s for _, s in items])}
    return out or None


def _fmt(x, nd=1):
    """Nombre formate pour le rapport (— si absent)."""
    if x is None:
        return "—"
    if isinstance(x, (list, tuple)):
        return "–".join(_fmt(v, nd) for v in x)
    if isinstance(x, float) and not x.is_integer():
        return f"{x:.{nd}f}"
    return str(int(x)) if isinstance(x, (int, float)) else str(x)


def _pct(x, nd=1):
    """Fraction en pourcentage signe ou non (— si absent)."""
    return "—" if x is None else f"{x * 100:.{nd}f} %"


def _signed_pct(x):
    """Ecart relatif signe en pourcentage."""
    return "—" if x is None else f"{x * 100:+.1f} %"
