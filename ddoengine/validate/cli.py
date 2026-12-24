"""Round 7 report orchestration and Markdown rendering, gap markdown writer, and the command-line entry point (``main``).

Depends on every other validate submodule.
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from pathlib import Path

from .calibration import (
    _report_gap,
    calibration_study,
    fort_sweep,
    gap_decomposition,
    kb_stage_distribution,
    report_calibration,
    score_bronze,
    sensitivity_study,
)
from . import cases as _cases
from .cases import EngineUnavailable, ROOT, _default, evaluate_case, load_cases
from .metrics import _pct
from .round7 import (
    BASELINE_PATH,
    GATE_TIER,
    PINS_PATH,
    R7_VERSION,
    apply_scale,
    check_pins,
    declared_path,
    freeze_pins,
    layer_attack_rate,
    layer_dps,
    layer_gearsets,
    layer_leveling,
    layer_per_hit,
    layer_sheet,
    layer_skull,
    load_c0,
    load_dps_scale,
    unit_table,
)
from .runner import report, run

# --------------------------------------------------------------------------- CLI

# ---- orchestration -----------------------------------------------------------------------------------------------------------------------

def _engine_stamp() -> dict:
    out = {}
    try:
        out["engine_version"] = importlib.import_module("ddoengine.score").engine_version()
    except Exception as exc:  # noqa: BLE001 - the stamp is informational: any failure is reported as unavailable
        out["engine_version"] = f"unavailable ({type(exc).__name__})"
    try:
        out["damage_model"] = importlib.import_module("ddoengine.damage").MODEL_VERSION
    except Exception:  # noqa: BLE001 - the stamp is informational: any failure gives None
        out["damage_model"] = None
    return out


def _parity_baseline():
    """Parity score of ddoengine.parity (WP1's module) when it can run: {n_rows, n_match}; None otherwise."""
    try:
        parity = importlib.import_module("ddoengine.parity")
        fixtures = getattr(parity, "FIXTURES", None)
        rows = []
        for f in (fixtures or []):
            rows += parity.compare(f)
        parity.apply_verdicts(rows)
        return dict(parity.verdict_counts(rows), n_rows=len(rows))
    except Exception:  # noqa: BLE001 - the parity score is optional: any failure of that module gives None
        return None


def round7_report(*, sweep: bool = True, calibrated: bool = False, include_parity: bool = False, load=None, compute=None,
                  parse_model=None, parse_loader=None) -> dict:
    """The seven layers plus the baseline table of design 1.1. ``load`` / ``compute`` / ``parse_model`` inject a fake engine (tests)."""
    cases = load_cases(include_excluded=True)
    result = run(None, None, include_excluded=False, performance=True, load=load, compute=compute, parse_model=parse_model, parse_loader=parse_loader)
    c0_cases = load_c0()
    c0_results = []
    if c0_cases:
        dload, dcompute = _cases._engine() if (load is None or compute is None) else (load, compute)
        c0_results = [evaluate_case(c, load or dload, compute or dcompute) for c in c0_cases]
    pc = result.get("parse_comparison") or {"rows": []}
    rows = pc["rows"]
    sweep_res = None
    if sweep and rows and parse_model is None:
        bronze, brows = score_bronze()
        try:
            sweep_res = fort_sweep(bronze, brows)
        except Exception:  # noqa: BLE001 - the sweep is only an interval fallback: any failure disables it
            sweep_res = None
    scale = load_dps_scale()
    if calibrated:
        for r in rows:
            if r.get("status") == "ok" and r.get("model_dps_label"):
                r["model_dps_label_raw"] = r["model_dps_label"]
                r["model_dps_label"] = apply_scale(r["model_dps_label"], r.get("group"), scale)
                r["ratio_label"] = r["model_dps_label"] / r["real_norm"]
    l1 = layer_sheet(result, cases, c0_results)
    l4 = layer_dps(rows, sweep_res)
    rep = {
        "round": 7, "version": R7_VERSION, "harness": "ddoengine.validate --round7", "calibrated": calibrated, "stamp": _engine_stamp(),
        "n_cases": len([c for c in cases if not c.get("excluded")]), "n_cases_loaded": len(cases),
        "holdout": {"rule": "sha1(unit_key) % 3 == 0", "pins": check_pins(cases)},
        "L1_sheet": l1, "L1_declared_path": declared_path(cases), "L2_per_hit": layer_per_hit(), "L3_attack_rate": layer_attack_rate(cases),
        "L4_dps": l4, "L5_skull": layer_skull(result, cases), "L6_leveling": layer_leveling(), "L7_gearsets": layer_gearsets(),
        "warnings": result.get("warnings", []),
    }
    rep["baseline_table"] = baseline_table(rep)
    if include_parity:
        rep["parity"] = _parity_baseline()
    return rep


def baseline_table(rep: dict) -> list:
    """The table of design 1.1 as rows {metric, now, source, measured_here}; rows not measurable by the harness cite the audit."""
    g = rep["L1_sheet"]["gate"]
    allb = rep["L1_sheet"]["all"]
    gold = rep["L1_sheet"]["by_tier"].get(GATE_TIER, {})
    dps = rep["L4_dps"]
    sk = rep["L5_skull"]
    grp = dps["by_group"]
    fmt = lambda g_: ("n/a" if g_ not in grp else f"{grp[g_]['all']['median_ratio']:.3f} (n={grp[g_]['all']['n_units']})")
    gate_now = (f"{g['status']}: {g['n_pass']} / {g['n_counted']} counted ({g['n_noncircular']} non-circular, "
                f"{g['by_origin']['circular']['n']} circular, {g['by_origin']['undecided']['n']} undecided)")
    cii = dps["targets"]["claim_in_interval"]
    interval_now = "n/a" if cii["value"] is None else f"{cii['value']:.0%} ({cii['source']})"
    l7 = rep["L7_gearsets"]
    kits_now = f"{l7['n_resolved']} / {l7['n_engines']}, {l7['n_single_build_kits']} single-build"
    return [
        {"metric": "Sheet stats pass, all tiers", "now": f"{allb['n_pass']} / {allb['n']}", "source": "validate L1", "measured_here": True},
        {"metric": "Gold tier sheet pass", "now": f"{gold.get('n_pass')} / {gold.get('n')}", "source": "validate L1", "measured_here": True},
        {"metric": "Gold gate (non-circular only)", "now": gate_now,
         "source": "validate L1 gold_gate", "measured_here": True},
        {"metric": "Absolute DPS, median model/claim by group", "now": f"melee {fmt('melee')}, ranged {fmt('ranged')}, spell {fmt('spell')}, ki {fmt('ki')}",
         "source": "validate L4 (units, deduplicated)", "measured_here": True},
        {"metric": "Claims inside the model interval", "now": interval_now,
         "source": "validate L4", "measured_here": True},
        {"metric": "Skull error vs claims", "now": f"mean abs {sk['mean_abs']:.2f} skulls, within +-1: {sk['within_1']} / {sk['n']}" if sk["n"] else "n/a", "source": "validate L5", "measured_here": True},
        {"metric": "Per-hit complete records", "now": f"{rep['L2_per_hit']['n_complete']} / {rep['L2_per_hit']['n_records']}", "source": "validate L2", "measured_here": True},
        {"metric": "Leveling holdout", "now": (rep["L6_leveling"].get("holdout") or {}).get("n_holdout_builds"), "source": "validate L6 (WP0 file)", "measured_here": True},
        {"metric": "Reference kits resolved / single-build kits", "now": kits_now, "source": "validate L7", "measured_here": True},
        {"metric": "Tank verdict, parity vs ddo-builds, leveling V7", "now": "see audits (0 / 107 KB tanks viable; 140 / 304 parity rows; V7 26 / 63 / 37 %)", "source": "audit-ehp, audit-stats-sheet, audit-leveling", "measured_here": False},
    ]


def report_round7(rep: dict) -> str:
    """Markdown rendering of ``round7_report``."""
    L = ["# Round 7 ground-truth report", "",
         f"Engine {rep['stamp'].get('engine_version')}, damage model {rep['stamp'].get('damage_model')}, calibrated factors applied: {rep['calibrated']}.", "",
         "## Baseline table (design 1.1)", "", "| Metric | Now | Source |", "|---|---|---|"]
    L += [f"| {r['metric']} | {r['now']} | {r['source']}{'' if r['measured_here'] else ' (not measured here)'} |" for r in rep["baseline_table"]]
    g = rep["L1_sheet"]["gate"]
    L += ["", "## L1 sheet stats", "",
          f"Gold gate: **{g['status']}** ({g['n_pass']} / {g['n_counted']} non-circular stats pass, target {g['target']:.0%}; threshold of {g['min_noncircular']} non-circular stats).", "",
          "| Origin | n | pass | rate |", "|---|---|---|---|"]
    for o, b in g["by_origin"].items():
        L.append(f"| {o} | {b['n']} | {b['n_pass']} | {_pct(b['pass_rate'], 0)} |")
    if g["era_excluded"]:
        L += ["", "Left out of the gate (rule changed after the claim): " + "; ".join(f"{e['case']}:{e['stat']}" for e in g["era_excluded"])]
    d = rep["L1_declared_path"]
    L += ["", f"Declared-sheet path (silver forum cases): {d['n_entries']} entries in {d['n_cases']} cases, {d['counts'].get('consistent', 0)} consistent, "
              f"{d['counts'].get('outlier', 0)} outliers, {d['counts'].get('inconsistent', 0)} inconsistent. Plausibility only, not parity.", ""]
    L += ["## L2 per hit", "", f"{rep['L2_per_hit']['n_complete']} complete records of {rep['L2_per_hit']['n_records']} (target 20, worklist C1).", "",
          "## L3 attack rate", "", f"{rep['L3_attack_rate']['n_declared']} declared rates (worklist C1).", "", "## L4 absolute DPS per unit", "",
          "| Unit | Group | Era | Holdout | Ratio | Claims | Covered |", "|---|---|---|---|---|---|---|"]
    for u in rep["L4_dps"]["units"]:
        L.append(f"| {u['unit']} | {u['group']} | {u['era']} | {'yes' if u['holdout'] else 'no'} | {u['ratio']:.3f} | {u['n_claims']} | {_pct(u['covered'], 0)} |")
    L += ["", "| Group | Units (fit / holdout) | Median ratio [95 % bootstrap] | RMS ln |", "|---|---|---|---|"]
    for k, v in rep["L4_dps"]["by_group"].items():
        a = v["all"]
        lo, hi = ("-" if a["ratio_lo"] is None else f"{a['ratio_lo']:.2f}"), ("-" if a["ratio_hi"] is None else f"{a['ratio_hi']:.2f}")
        L.append(f"| {k} | {v['fit']['n_units']} / {v['holdout']['n_units']} | {a['median_ratio']:.3f} [{lo}, {hi}]{' anecdotal' if a['anecdotal'] else ''} | {a['rms_ln']:.2f} |")
    L += ["", "| Target | Value | Goal |", "|---|---|---|"]
    for k, v in rep["L4_dps"]["targets"].items():
        val = "n/a" if v["value"] is None else format(v["value"], ".3f")
        L.append(f"| {k} (design {v['design']}) | {val} | {v['target']:.2f} |")
    s = rep["L5_skull"]
    L += ["", "## L5 skull", "", f"{s['within_1']} of {s['n']} within +-1 skull (target {s['target_text']}), mean signed error "
          f"{'n/a' if s['mean_signed'] is None else format(s['mean_signed'], '+.2f')}.", "", "## L6 leveling", ""]
    lv = rep["L6_leveling"].get("holdout") or {}
    L += [f"Holdout builds {lv.get('n_holdout_builds')} of {lv.get('n_builds')}, dead zones {lv.get('n_holdout_zones')} of {lv.get('n_zones')} "
          f"(recall gate {lv.get('dead_zone_recall_gate')}), rule consistent: {lv.get('rule_consistent')}.", "", "## L7 gear sets", "",
          f"{rep['L7_gearsets']['n_resolved']} of {rep['L7_gearsets']['n_engines']} kits resolve; {rep['L7_gearsets']['n_single_build_kits']} rest on one build. {rep['L7_gearsets']['kit_vs_greedy']}.", ""]
    return "\n".join(L)


def render_gap_markdown(rep_rows: list, pc_gap: dict) -> str:
    """The regenerated block of src#maint-dps-gap (between the r7 markers): stage decomposition per scored case and the round 7 unit table."""
    L = ["<!-- r7:begin -->", "## Round 7 regeneration (generated by `python3 -m ddoengine.validate --round7 --gap-md`)", "",
         "Regenerated numbers, same method as the sections below. Units are characters (deduplicated); the holdout is sha1(unit_key) % 3 == 0.", ""]
    L += _report_gap({"gap": pc_gap})
    ut = unit_table(rep_rows)
    L += ["| Unit | Group | Holdout | Model/claim | Claims |", "|---|---|---|---|---|"]
    L += [f"| {u['unit']} | {u['group']} | {'yes' if u['holdout'] else 'no'} | {u['ratio']:.3f} | {u['n_claims']} |" for u in ut]
    L += ["", "<!-- r7:end -->", ""]
    return "\n".join(L)


def write_gap_markdown(path: Path | None = None) -> Path:
    """Regenerates the r7 block of src#maint-dps-gap in place (the rest of the file is kept)."""
    path = Path(path or ROOT / "research" / "dps-gap.md")
    cases, rows = score_bronze()
    block = render_gap_markdown(rows, gap_decomposition(rows))
    raw = path.read_bytes().decode("utf-8") if path.exists() else ""
    crlf = "\r\n" in raw
    text = raw.replace("\r\n", "\n")
    if "<!-- r7:begin -->" in text:
        text = re.sub(r"<!-- r7:begin -->.*?<!-- r7:end -->\n?", lambda m: block, text, flags=re.S)
    else:
        lines = text.split("\n", 1)
        text = lines[0] + "\n\n" + block + "\n" + (lines[1] if len(lines) > 1 else "")
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))      # keeps the line endings of the file
    return path



def build_parser() -> argparse.ArgumentParser:
    """Command-line argument parser."""
    p = argparse.ArgumentParser(prog="python -m ddoengine.validate", description="Validates stats.compute against data/validation.")
    p.add_argument("--tier", action="append", help="tier: or (gold), or_reserve, argent (silver), bronze (repeatable or comma-separated)")
    p.add_argument("--id", action="append", dest="ids", help="id (or prefix) of a case; repeatable")
    p.add_argument("--json", action="store_true", help="JSON output instead of Markdown")
    p.add_argument("--performance", action="store_true", help="also evaluate skull / DPS (damage and survival modules)")
    p.add_argument("--include-excluded", action="store_true", help="include cases marked excluded (circular, unfinished)")
    p.add_argument("--output", help="write the report to this file instead of standard output")
    p.add_argument("--gap-proxy", action="store_true", help="with --performance: also compare single-target real points with the KB builds' model DPS per engine group (slow)")
    p.add_argument("--calibration", action="store_true", help="score every scoreable bronze case and print the scoreboard + leave-one-out calibration study (markdown)")
    p.add_argument("--sensitivity", action="store_true", help="with --calibration: also sweep the D-level parameters one at a time (slow, a few minutes)")
    p.add_argument("--round7", action="store_true", help="round 7 ground-truth report: seven layers L1-L7, holdout by sha1(unit_key), baseline table (design 2.7)")
    p.add_argument("--calibrated", action="store_true", help="with --round7: apply the factors of data/calibration/dps-scale.json (1.0 unless design 1.4 allowed a calibration)")
    p.add_argument("--no-sweep", action="store_true", help="with --round7: skip the target-fortification sweep used as the interval fallback (saves ~15 s)")
    p.add_argument("--parity", action="store_true", help="with --round7: also run ddoengine.parity (WP1) for the baseline table")
    p.add_argument("--write-baseline", action="store_true", help="with --round7: write src#maint-round7-baseline")
    p.add_argument("--freeze-pins", action="store_true", help="write src#maint-round7-pins (holdout units, parameters allowed to move)")
    p.add_argument("--gap-md", action="store_true", help="regenerate the round 7 block of src#maint-dps-gap")
    p.add_argument("--strict", action="store_true", help="exit code 1 if the 90 percent target is not met")
    return p


def main(argv=None) -> int:
    """CLI entry point; returns the exit code (0 ok, 1 target missed with --strict, 2 engine unavailable)."""
    args = build_parser().parse_args(argv)
    tiers = [t.strip() for raw in (args.tier or []) for t in raw.split(",") if t.strip()] or None
    ids = [i.strip() for raw in (args.ids or []) for i in raw.split(",") if i.strip()] or None
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.freeze_pins:
        PINS_PATH.parent.mkdir(parents=True, exist_ok=True)
        PINS_PATH.write_text(json.dumps(freeze_pins(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {PINS_PATH}")
        return 0
    if args.gap_md:
        print(f"wrote {write_gap_markdown()}")
        return 0
    if args.round7:
        try:
            rep = round7_report(sweep=not args.no_sweep, calibrated=args.calibrated, include_parity=args.parity)
        except EngineUnavailable as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if args.write_baseline:
            BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
            BASELINE_PATH.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=_default) + "\n", encoding="utf-8")
        text = json.dumps(rep, ensure_ascii=False, indent=1, default=_default) if args.json else report_round7(rep)
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            print(text)
        return 0
    if args.calibration:
        cases, rows = score_bronze()
        study = calibration_study(rows)
        sens = sensitivity_study(cases, rows) if args.sensitivity else None
        fort = fort_sweep(cases, rows)
        text = (json.dumps({"study": study, "sensitivity": sens, "fort_sweep": fort}, ensure_ascii=False, indent=1, default=_default) if args.json
                else report_calibration(study, sens, fort))
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            print(text)
        return 0
    try:
        kb = kb_stage_distribution() if (args.gap_proxy and args.performance) else None
        result = run(tiers, ids, include_excluded=args.include_excluded, performance=args.performance, gap_proxy_kb=kb)
    except EngineUnavailable as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(result, ensure_ascii=False, indent=1, default=_default) if args.json else report(result)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        print(text)
    if args.strict and not result["metrics"]["meets_target"]:
        return 1
    return 0

