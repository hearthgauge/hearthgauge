"""Orchestration of a validation run (``run``) and its Markdown report.

Depends on cases, metrics, parse_model and calibration.
"""
from __future__ import annotations

import math
from collections import Counter

from .calibration import _report_gap, gap_proxy, parse_comparison
from . import cases as _cases
from .cases import TIERS, case_weight, evaluate_case, load_cases
from .metrics import _fmt, _pct, _signed_pct, compute_metrics, distributions, evaluate_performance, performance_metrics
from .parse_model import SMALL_N, exclusion_reason, stat_rows

# --------------------------------------------------------------------------- orchestration

def _split_selected(cases: list, include_excluded: bool) -> tuple:
    """(selected cases, skipped [{id, reason}]) according to the ``excluded`` flag of each case."""
    selected = [c for c in cases if include_excluded or not c.get("excluded")]
    skipped = [{"id": c["id"], "reason": c.get("excluded_reason", "exclu")} for c in cases
               if not (include_excluded or not c.get("excluded"))]
    return selected, skipped


def _resolve_engine(computable: list, load, compute) -> tuple:
    """(load, compute) with the real engine filled in for whichever is None, only when some case is computable."""
    if computable and (load is None or compute is None):
        dload, dcompute = _cases._engine()
        load, compute = load or dload, compute or dcompute
    return load, compute


def _metrics_by_tier(scored: list) -> dict:
    """compute_metrics of each tier that has at least one scored case, in TIERS order."""
    return {t: compute_metrics([r for r in scored if r["tier"] == t]) for t in TIERS
            if any(r["tier"] == t for r in scored)}


def run(tier=None, ids=None, *, include_excluded=False, performance=False, directory=None, load=None, compute=None,
        parse_model=None, parse_loader=None, gap_proxy_kb=None) -> dict:
    """Charge les cas, calcule les feuilles, compare, agrege. Renvoie un dict serialisable (voir report())."""
    cases = load_cases(tier, ids, include_excluded=True, directory=directory)
    selected, skipped = _split_selected(cases, include_excluded)
    computable = [c for c in selected if c.get("build_ref") and c.get("stats")]
    computable_ids = {c["id"] for c in computable}
    load, compute = _resolve_engine(computable, load, compute)
    results = [evaluate_case(c, load, compute) if c["id"] in computable_ids else _stub(c) for c in selected]
    if performance:
        _attach_performance(results, selected)
    scored = [r for r in results if r["rows"]]
    result = {
        "tier": tier, "ids": ids, "n_cases": len(results), "excluded": skipped,
        "cases": [_public(r) for r in results],
        "metrics": compute_metrics(scored),
        "metrics_by_tier": _metrics_by_tier(scored),
        "distributions": distributions(selected),
        "performance": performance_metrics(results) if performance else None,
        "parse_comparison": parse_comparison(selected, parse_model, parse_loader) if performance else None,
        "gap_proxy": gap_proxy(selected, gap_proxy_kb) if (performance and gap_proxy_kb is not None) else None,
        "counts": dict(Counter(c.get("tier") for c in selected)),
        "warnings": _warnings(selected, results),
    }
    return result


def _stub(case: dict) -> dict:
    """Resultat sans calcul pour un cas sans build (distribution seulement) ou sans stats (bronze)."""
    return {"id": case["id"], "tier": case.get("tier"), "name": case.get("name"), "trust": case.get("trust"),
            "weight": case_weight(case), "circular": case.get("circular"),
            "status": "no_build" if not case.get("build_ref") else "no_stats", "error": None, "rows": [], "levels": {},
            "build_warnings": 0, "sheet_warnings": [], "_rank": (case.get("performance") or {}).get("rank")}


def _attach_performance(results, selected):
    """Ajoute l'evaluation de performance (skull / DPS) aux cas calculables, premiere unite seulement."""
    by_id = {c["id"]: c for c in selected}
    for r in results:
        case = by_id[r["id"]]
        r["_rank"] = (case.get("performance") or {}).get("rank")
        sheets = r.get("_sheets") or []
        if not sheets or not case.get("performance"):
            continue
        _, scenario, sheet = sheets[0]
        r["performance_eval"] = evaluate_performance(case, r.get("_build"), sheet, scenario)


def _public(r: dict) -> dict:
    """Copie d'un resultat de cas sans les objets internes (build, feuilles)."""
    return {k: v for k, v in r.items() if not k.startswith("_") or k == "_rank"}


def _warnings(selected, results) -> list[str]:
    """Avertissements de lecture : circularite, ere, cas en erreur, cles manquantes."""
    out = ["Declared statistics come partly from DDO Builder (R1): a good pass rate proves parity with the Builder, "
           "not in-game accuracy."]
    if any(c.get("era") in ("pre-81.4", "pre-81") and c.get("tier") == "or" for c in selected):
        out.append("Gold cases predate U81.4: a gap with a U81.4/U82 engine can be legitimate.")
    for r in results:
        if r["status"] == "error":
            out.append(f"{r['id']}: computation failed ({r['error']}).")
    return out


# --------------------------------------------------------------------------- rapport Markdown

def _tol_text(row: dict) -> str:
    """Tolerance lisible d'une ligne."""
    if row.get("allowed") is None:
        return "—"
    prefix = {"min": "≥ ", "max": "≤ "}.get(row.get("bound"), "±")
    return prefix + _fmt(row["allowed"], 1)


def report(result: dict) -> str:
    """Rapport Markdown d'un resultat de run() : synthese, metriques, biais par stat, detail par cas, distributions."""
    m = result["metrics"]
    lines = ["# ddoengine validation report", "",
             f"Cases: {result['n_cases']} ({', '.join(f'{k} {v}' for k, v in sorted(result['counts'].items()))}). "
             f"Tiers filtered: {result.get('tier') or 'all'}.", ""]
    lines += [f"> {w}" for w in result["warnings"]] + [""]
    lines += _report_summary(m) + _report_per_stat(m) + _report_by_tier(result) + _report_cases(result)
    lines += _report_performance(result) + _report_distributions(result)
    return "\n".join(lines).rstrip() + "\n"


def _report_summary(m: dict) -> list[str]:
    """Bloc de synthese des metriques."""
    ip = m["integer_parity"]
    lines = ["## Summary", "", "| Metric | Value |", "|---|---|",
             f"| Declared values (graded) | {m['n_declared']} |",
             f"| Compared (the model produces them) | {m['n_compared']} |",
             f"| Within tolerance | {m['n_pass']} |",
             f"| Pass rate (over compared) | {_pct(m['pass_rate'])} |",
             f"| Pass rate (missing = failures) | {_pct(m['pass_rate_all'])} (target ≥ {m['target'] * 100:.0f} %: "
             f"{'met' if m['meets_target'] else 'not met'}) |",
             f"| Trust-weighted pass rate | {_pct(m['pass_rate_weighted'])} |",
             f"| Integer parity | {ip['n_exact']}/{ip['n']} ({_pct(ip['rate'])}) |", ""]
    lv = m["levels"]
    if lv["counts"]:
        share = ", ".join(f"{k} {_pct(v, 0)}" for k, v in sorted(lv["share"].items()))
        lines += [f"Evidence levels of the computed sheets: {share}."]
        if lv["cases_over_20pct_default"]:
            lines += [f"Cases with more than 20 % default values (unusable for calibration): "
                      f"{', '.join(lv['cases_over_20pct_default'])}."]
        lines += [""]
    if m["by_circular"]:
        lines += ["By origin of the declared stats: " + " ; ".join(
            f"{k} {v['n_pass']}/{v['n']}" for k, v in m["by_circular"].items()) + ".", ""]
    return lines


def _report_per_stat(m: dict) -> list[str]:
    """Tableau des biais par statistique."""
    if not m["per_stat"]:
        return []
    lines = ["## Bias per statistic (signed relative error, model − declared)", "",
             "| Stat | n | Passes | Median | IQR | Q1 | Q3 |", "|---|---|---|---|---|---|---|"]
    for stat, s in m["per_stat"].items():
        lines.append(f"| {stat} | {s['n']} | {s['n_pass']} | {_signed_pct(s['median'])} | {_pct(s['iqr'])} | "
                     f"{_signed_pct(s['q1'])} | {_signed_pct(s['q3'])} |")
    return lines + [""]


def _report_by_tier(result: dict) -> list[str]:
    """Taux de passage par palier."""
    mt = result.get("metrics_by_tier") or {}
    if len(mt) < 2:
        return []
    lines = ["## By tier", "", "| Tier | Declared | Compared | Passes | Rate (compared) | Rate (missing = failures) |",
             "|---|---|---|---|---|---|"]
    for t, s in mt.items():
        lines.append(f"| {t} | {s['n_declared']} | {s['n_compared']} | {s['n_pass']} | {_pct(s['pass_rate'])} | {_pct(s['pass_rate_all'])} |")
    return lines + [""]


def _report_cases(result: dict) -> list[str]:
    """Detail par cas calcule."""
    lines = ["## Per-case detail", ""]
    shown = False
    for c in result["cases"]:
        if not c["rows"] and c["status"] != "error":
            continue
        shown = True
        lines += [f"### {c['id']} — {c.get('name') or ''} (tier {c['tier']}, trust {c.get('trust')})", ""]
        if c["status"] == "error":
            lines += [f"Computation error: `{c['error']}`", ""]
        lines += ["| Stat | Declared | Model | Signed gap | Tolerance | Verdict |", "|---|---|---|---|---|---|"]
        for r in c["rows"]:
            name = r["stat"] + (f" [{r['variant']}]" if r.get("variant") else "")
            lines.append(f"| {name} | {_fmt(r['declared'])} | {_fmt(r['model'])} | {_signed_pct(r['rel_err'])} | "
                         f"{_tol_text(r)} | {_verdict(r)} |")
        lines.append("")
    return lines if shown else lines + ["No case computed (cases without a build or without stats).", ""]


def _verdict(row: dict) -> str:
    """Libelle de verdict d'une ligne."""
    base = {"pass": "OK", "fail": "FAIL", "missing": "missing", "info": "info"}[row["status"]]
    if row.get("projection"):
        base += " (projection)"
    if row.get("unit_adjusted"):
        base += " (unit-adjusted)"
    return base


def _ratio_text(g: dict) -> str:
    """Median ratio model/real with min-max and the residual spread of a group, or a dash."""
    if not g.get("median_ratio"):
        return "-"
    return f"{g['median_ratio']:.3f} ({g['min_ratio']:.3f}-{g['max_ratio']:.3f})"


def _report_parse_comparison(pc) -> list[str]:
    """Simulated parse vs real parses: per-case table, then ratios, ranking and calibration by group (English)."""
    if not pc:
        return []
    m = pc["metrics"]
    sc = pc["status_counts"]
    lines = ["## Simulated parse vs real parses (bronze)", "",
             "Model DPS is in model units (damage.ABSOLUTE_RELIABLE is False); real DPS is player-reported (level D). "
             f"Ratio = model / real. Cases: {sum(sc.values())} bronze, {sc.get('ok', 0)} scored, "
             f"{sc.get('no_build', 0)} with a DPS but no loadable build, {sc.get('skipped', 0)} skipped, "
             f"{sc.get('error', 0)} errors, {sc.get('not_dps', 0)} not a DPS figure (burst, kill time, per hit, none).", ""]
    ok = [r for r in pc["rows"] if r["status"] == "ok"]
    if ok:
        lines += ["| Case | Era | Engine (detected / label) | Input | Scenario | Target mode | Real DPS | Model DPS | Ratio | Ratio (label engine) | ln error |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in ok:
            le = r.get("log_error")
            lines.append(f"| {r['id']} | {r['era']} | {r['engine']} / {r['engine_label']} | {r.get('input', 'build_ref')} | {r.get('scenario')} | "
                         f"{r.get('target_mode') or 'unknown'} | {_fmt(r['real_norm'], 0)} | "
                         f"{_fmt(r['model_dps'], 0)} | {r['ratio']:.4f} | {r['ratio_label']:.4f} | {'-' if le is None else format(le, '+.2f')} |")
        lines.append("")
    if not m["n_builds"]:
        return lines + ["No case could be scored.", ""]
    lines += ["| Group | n builds | Median ratio (min-max) | Per-claim ratio (min-max, n claims) | Scale factor real/model | Residual ln MAD / max | Spearman | Kendall | Reading |",
              "|---|---|---|---|---|---|---|---|---|"]

    def row(label, g, rk):
        sp = "-" if rk.get("spearman") is None else f"{rk['spearman']:+.2f}"
        kd = "-" if rk.get("kendall") is None else f"{rk['kendall']:+.2f}"
        sf = "-" if not g.get("scale_factor") else f"{g['scale_factor']:.1f}"
        res = "-" if g.get("residual_ln_max") is None else f"{g['residual_ln_mad']:.2f} / {g['residual_ln_max']:.2f}"
        pc_ = "-" if not g.get("n_claims") else f"{g['claim_min_ratio']:.3f}-{g['claim_max_ratio']:.3f} ({g['n_claims']})"
        return (f"| {label} | {g['n_builds']} | {_ratio_text(g)} | {pc_} | {sf} | {res} | {sp} | {kd} | "
                f"{'anecdotal (n < ' + str(SMALL_N) + ')' if g.get('anecdotal') else 'n >= ' + str(SMALL_N)} |")

    lines.append(row("all", m["overall"], m["overall_rank"]).replace("n >= 5 |", "n >= 5; mixes engine families, read the per-group rows |"))
    for g, st in m["by_group"].items():
        lines.append(row(g, st, st["rank"]))
    lines.append("")
    left_out = [(r["id"], exclusion_reason(r)) for r in ok if exclusion_reason(r)]
    for cid, why in left_out:
        lines.append(f"- Left out of the aggregates below (still listed above): {cid}, {why}.")
    for r in ok:
        if r.get("mixed_dates"):
            lines.append(f"- Mixed-date stats sheet: {r['id']} quotes {', '.join(r['mixed_dates'])}; the sheet and the claim may not describe the same character state.")
    for era, st in m["by_era"].items():
        lines.append(f"- Era {era}: n={st['n_builds']}, median ratio {_ratio_text(st)}.")
    for mc in m.get("multi_claim_builds", []):
        lines.append(f"- Build {mc['build_ref']}: {mc['n_claims']} claims ({', '.join(mc['ids'])}), per-claim ratios "
                     f"{mc['claim_min_ratio']:.3f}-{mc['claim_max_ratio']:.3f}; the averaged ratio {mc['averaged_ratio']:.3f} "
                     "hides this spread, read the per-claim range.")
    for mm in m["engine_mismatch"]:
        lines.append(f"- Engine mismatch {mm['id']}: detected {mm['detected']}, case labelled {mm['label']}.")
    c = m.get("calibration")
    if c:
        lines.append(f"- Calibration: global factor {c['global_scale_factor']:.1f}; max |ln residual| {c['global_residual_ln_max']:.2f} "
                     f"with one global factor, {c['per_group_residual_ln_max']:.2f} with one per group "
                     f"(ln(1.3) = {math.log(1.3):.2f}). "
                     + ("Anecdotal: fewer than %d builds." % SMALL_N if c["anecdotal"] else
                        ("A single factor is enough." if c["single_factor_enough"] else "A single factor is not enough.")))
        lines.append(f"  {c['note']}")
    return lines + [""]


def _report_performance(result: dict) -> list[str]:
    """Performance metrics (skull, DPS, rank) when they were computed."""
    p = result.get("performance")
    if not p:
        return []
    pc = result.get("parse_comparison")
    n_scored = sum(1 for r in (pc or {}).get("rows", []) if r.get("status") == "ok")
    n_stat = len(stat_rows((pc or {}).get("rows", [])))
    lines = (_report_parse_comparison(pc) + _report_gap(pc, result.get("gap_proxy"))
             + ["## Performance (bronze)", "",
                f"Cases scored against a posted parse: {n_scored} ({n_stat} in the aggregates, {n_scored - n_stat} left out as one-sided or derived claims; "
                f"build-file cases with a skull / DPS-versus-declared check: {p['n_cases']})."])
    if p["skull"]:
        lines.append(f"Skull error: signed mean {p['skull']['mean_signed']:+.2f}, absolute {p['skull']['mean_abs']:.2f} (n={p['skull']['n']}).")
    if p["dps"]:
        d = p["dps"]
        lines.append(f"DPS error ln(model/declared): median {d['median_ln']:+.3f}, dispersion {d['dispersion_mad']:.3f}, "
                     f"within ln(1.3): {_pct(d['share_within_tol'], 0)} (n={d['n']}).")
    for g, s in (p.get("rank") or {}).items():
        lines.append(f"Ranking {g}: " + (f"Kendall tau {s['tau']:.2f} (n={s['n']})" if s["status"] == "ok"
                                           else f"insufficient (n={s['n']} < {s['min_n']})") + ".")
    return lines + [""]


def _report_distributions(result: dict) -> list[str]:
    """Distribution of the declared stats of the silver cases."""
    d = result.get("distributions") or {}
    if not d:
        return []
    lines = ["## Declared distributions (silver)", "", "| Stat | n | Min | Q1 | Median | Q3 | P90 | Max |", "|---|---|---|---|---|---|---|---|"]
    for stat, s in d.items():
        if s["n"] >= 5:
            lines.append(f"| {stat} | {s['n']} | {_fmt(s['min'])} | {_fmt(s['q1'])} | {_fmt(s['median'])} | {_fmt(s['q3'])} | "
                         f"{_fmt(s['p90'])} | {_fmt(s['max'])} |")
    return lines + [""]
