#!/usr/bin/env python3
"""Generate validation/public/validation.json and the screen-map page section (VALIDATION-2, 3, 17).

    python3 tools/validation/build_public.py --rows <after_nonholdout.json> <after_holdout.json> [--no-engine]

validation.json is the machine-readable data of the public validation page: the V-test to screen mapping, the screen map, the state of the
rank-agreement test (manifest counts, shortfall, chance-pass, band coverage), the survivability match rate with its row list and the
swap record (empty until its captures are found). validation.en.md holds the generated page sections; the page text around them belongs to
the page task. The script also writes the survivability numbers {k, m} into validation/claims.json (C-SURV values); it never changes an
`allowed` flag. Sources are ids of data/sources.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_manifest as bmf  # noqa: E402
import rank_agreement as ra  # noqa: E402
import video_match as vm  # noqa: E402

PUBLIC = ROOT / "validation" / "public"
LEVELING_SRC = "src#maint-leveling-qol-validation"
V_TESTS = [
    ("V1", "Rank and sign of the Comfort index, positives against negatives", "underpowered", "AUC 0.667 on 6 positives and 3 negatives (18 pairs, 40 needed)"),
    ("V2", "Magical Ambush arrival level", "pass", "8 of 8 exact"),
    ("V3", "Mid-range dip at level 20", "report-only", "difference 0.019, no threshold"),
    ("V4", "Agreement with one author's power rank", "report-only", "3 of 3 concordant, Spearman 0.8, no threshold"),
    ("V5", "Mechanics against the multi-snapshot file", "fail", "feats 2 of 34, class 34 of 34, abilities 34 of 34"),
    ("V6", "Milestone ledger against community spike levels", "pass", "8 of 10 within one level (8 testable)"),
    ("V7", "Negative control against random legal builds", "fail", "median published build beats 26 to 44 percent of random builds, 80 percent needed"),
    ("V8", "Reaper-negative, community-positive builds (in-sample)", "report-only", "2 of 5 above the pool median plus one MAD"),
    ("V9", "Robustness to gear policy and AP order", "partial", "gear rho 0.964 on 63; order not testable"),
    ("V10", "Prospective labels after update 81.4", "not-run", "no new labels"),
    ("V11", "Adversarial injection of token AoE and token self-heal", "fail", "one injection reaches ok, one is vacuous"),
    ("V12", "Dispersion threshold and the guard", "pass", "guard live on four engines"),
    ("V13", "Rank agreement with timed anchors", "not-run", "no test available"),
]
SCREEN_MAP = [
    {"screen": "Verdict: relative index", "tests": ["test_score", "test_scoring", "test_damage"],
     "evidence": "Spell family Spearman 0.89 on 6 characters; all families 0.24 on 8; physical engines 6x to 40x low; viability labels fitted on 33 builds, test half inspected",
     "claimable": "Relative index, not DPS. Not validated against in-game sheets. No cross-engine ordering.", "gate": "M2 (after launch, fresh builds only)",
     "v_tests": [], "sources": ["src#maint-dps-calibration", "src#maint-viability-labels"]},
    {"screen": "Reaper solo band", "tests": ["test_survival", "test_reaper"],
     "evidence": "Legacy path 9 of 11 within one band but 7 rows in-sample; absolute path leave-one-unit-out 3 of 9 within one, mean error 2.44; coverage of the displayed band on the clean units is in rank_agreement.band_coverage",
     "claimable": "Rough guess for every engine family until the registry reaches S1", "gate": "M1 (rank agreement)", "v_tests": [], "sources": ["src#maint-notes-survival"]},
    {"screen": "What-if compare", "tests": ["test_service compare tests"],
     "evidence": "Swap record not regenerated (capture file not found); overlap wording only",
     "claimable": "Overlap wording; C-SWAP-DIRECTION stays not allowed until its numbers are filled", "gate": "M3 (after launch)", "v_tests": [], "sources": []},
    {"screen": "Rule and red-flag check", "tests": ["test_legal", "test_parity", "test_buildmodel"],
     "evidence": "No known-illegal set; false alarm rate unmeasured until the mutation test runs",
     "claimable": "Checks N listed rules; no accuracy claim", "gate": "mutation test (VALIDATION-9)", "v_tests": [], "sources": ["src#maint-validite"]},
    {"screen": "Provenance stamp", "tests": ["test_cache", "test_corrections", "test_update_data"],
     "evidence": "Provenance only; the model was fitted before update 81.4",
     "claimable": "Data from DDO Builder {version}, Reaper fit based on a few player reports", "gate": "none", "v_tests": [], "sources": ["src#maint-app-calage-k3"]},
    {"screen": "Survivability and HP", "tests": ["test_survival"],
     "evidence": "Video-round HP, AC and saves rows: see survivability_match",
     "claimable": "Estimate badge; C-SURV stays not allowed", "gate": "VALIDATION-17 bar", "v_tests": [], "sources": ["src#maint-app-calage-k3"]},
    {"screen": "Hidden in v1: Top Gear, leveling, group skull, per-source units, 25-cell matrix, questionnaire", "tests": ["various"],
     "evidence": "V5, V7 and V11 fail; V1 underpowered; Top Gear engine below snapshot on 48 of 54 cells",
     "claimable": "Nothing shown in v1", "gate": "outside v1", "v_tests": [f"V{i}" for i in range(1, 14)], "sources": [LEVELING_SRC]},
]
NOT_ON_V1_SCREENS = ("verdict", "band", "compare", "rule_check")


def v_test_rows() -> list:
    rows = []
    for vid, name, verdict, value in V_TESTS:
        rows.append({"id": vid, "name": name, "verdict": verdict, "value": value, "screen": "labs_leveling", "label": "leveling only",
                     "method_page_exhibit": vid in ("V2", "V6"),
                     "exhibit_note": "rule-check exhibit on arrival and spike levels; not evidence for the verdict, the band or the compare" if vid in ("V2", "V6") else None,
                     "source": LEVELING_SRC})
    return rows


def md_table(headers, rows) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c).replace("|", "/") for c in r) + " |" for r in rows]
    return "\n".join(out)


def page_md(data: dict) -> str:
    s = data["survivability_match"]
    g = s["groups"]
    cov = data["rank_agreement"]["band_coverage"]
    parts = [
        "<!-- generated by tools/validation/build_public.py; do not edit by hand -->",
        "## What was tested and what was not, per screen",
        "",
        md_table(["Screen", "What the evidence says", "What we can claim", "Gate to upgrade"],
                 [[r["screen"], r["evidence"], r["claimable"], r["gate"]] for r in data["screen_map"]]),
        "",
        "### Leveling tests V1 to V13: leveling only",
        "",
        "These tests check the leveling comfort index, which is hidden in v1. None of them supports the verdict, the Reaper band, the compare or the rule check. "
        "V2 and V6 are shown only as rule-check exhibits on arrival and spike levels.",
        "",
        md_table(["Test", "What it checks", "Verdict", "Result"], [[r["id"], r["name"], r["verdict"], r["value"]] for r in data["v_tests"]]),
        "",
        "### Sheet match against in-game sheets (HP, AC, saves)",
        "",
        f"On {s['overall']['m']} comparable rows from the video round, {s['overall']['k']} matched the in-game sheet "
        f"(HP {g['hp']['k']} of {g['hp']['m']}, AC {g['ac']['k']} of {g['ac']['m']}, saves {g['saves']['k']} of {g['saves']['m']}). "
        "Integer values read off the sheet were scored exact, with no tolerance"
        + (f"; {s['overall']['within_5pct_any_status']} of the {s['overall']['m']} rows are within 5 per cent of the sheet whatever their score. "
           if "within_5pct_any_status" in s["overall"] else ". ")
        +
        "Many builds in that round lack their real gear; the cause of each mismatch was not isolated, and the match rate is what it is, and survivability "
        "keeps the Estimate badge. The row list is in validation.json.",
        "",
        "### First check: skull band against player claims",
        "",
        f"Status: {data['rank_agreement']['status']}. {data['rank_agreement']['manifest']['primary_units']} clean units and "
        f"{data['rank_agreement']['manifest']['qualifying_pairs']} qualifying pairs today; the test needs "
        f"{data['rank_agreement']['constants']['min_clean_units']} units and {data['rank_agreement']['constants']['min_pairs']} pairs. "
        f"The displayed band (give or take {cov['tolerance_skulls']} skulls) held the author's claim for {cov['clean_units']['inside_band']} of "
        f"{cov['clean_units']['units']} clean units; a band that wide covers most of the 10-skull scale, so this is a weak check.",
        "",
    ]
    return "\n".join(parts)


def build(rows_paths: list, use_engine: bool = True) -> dict:
    constants = ra.load_json(ra.RANK_DIR / "constants.json")
    manifest = ra.load_json(ra.RANK_DIR / "manifest.json")
    chk = ra.manifest_check(manifest, constants, {"units": {}})
    prev = ra.load_json(PUBLIC / "validation.json") if (PUBLIC / "validation.json").exists() else {}
    if use_engine:
        cov = bmf.band_coverage(manifest, constants, ra.predictions(manifest["units"], constants))
    else:
        cov = (prev.get("rank_agreement") or {}).get("band_coverage") or {}
    clean = ra.primary_units(manifest, constants)
    surv = vm.summarise(vm.load_rows(rows_paths), vm.default_tolerances())
    data = {
        "schema": 1,
        "doc": "Machine-readable data of the public validation page. Regenerate with tools/validation/build_public.py; never edit by hand.",
        "sources": ["src#maint-app-calage-k3", LEVELING_SRC, "src#maint-notes-survival", "src#maint-dps-calibration"],
        "v_tests": v_test_rows(),
        "screen_map": SCREEN_MAP,
        "rank_agreement": {
            "status": "not_run",
            "note": "Not frozen and not run. Preparation only: the owner approves thresholds and wording before the freeze.",
            "constants": {k: constants[k] for k in ("gap_min", "pass_C_min", "pass_p_max", "min_clean_units", "min_pairs", "require_blind")},
            "manifest": chk["counts"],
            "shortfall": chk["shortfall"],
            "chance_pass": ra.chance_table(clean, constants),
            "band_coverage": cov,
        },
        "survivability_match": surv,
        "swap_record": {"status": "source_missing", "n": None, "same_order": None, "ties": None, "reversed": None, "reversed_cases": [],
                        "note": "The planning record quotes 23 stat pairs from 5 snapshots (16 same order, 4 ties, 3 reversed, all Dex). The capture file behind it was not found, so nothing is filled and C-SWAP-DIRECTION stays not allowed."},
        "rule_check": {"status": "not_run", "note": "Mutation test tooling exists; it is not frozen or run."},
    }
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--rows", nargs="+", required=True, help="video-round result files with rows (after_* files)")
    ap.add_argument("--no-engine", action="store_true", help="keep the band coverage of the existing validation.json")
    a = ap.parse_args(argv)
    data = build(a.rows, use_engine=not a.no_engine)
    PUBLIC.mkdir(parents=True, exist_ok=True)
    (PUBLIC / "validation.json").write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    (PUBLIC / "validation.en.md").write_text(page_md(data), encoding="utf-8")
    claims = ra.load_json(ra.CLAIMS_PATH)
    o = data["survivability_match"]["overall"]
    claims["claims"]["C-SURV"]["values"] = {"k": o["k"], "m": o["m"]}
    ra.write_json(ra.CLAIMS_PATH, claims, sort_keys=False)
    print(f"wrote validation.json, validation.en.md; C-SURV values k={o['k']} m={o['m']} (allowed stays {claims['claims']['C-SURV']['allowed']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
