#!/usr/bin/env python3
"""HP, AC and saves match rate of the engine against in-game sheets read from videos (VALIDATION-17).

    python3 tools/validation/video_match.py <rows.json> [<rows.json> ...] [--out summary.json]

Each input is a result file of the video round: {"summary": {...}, "rows": [{"case", "quality", "stat", "status", "declared",
"model", "rel_err", ...}]}. A row compares one stat read on screen (declared) with the engine value (model) under the repository's
own tolerances; status is pass, fail, info (no tolerance applies, not comparable) or missing (the engine gave no value).
The match rate counts comparable rows only (pass + fail); info and missing rows are listed apart. Nothing is tuned: the rate is
whatever the rows say, and the row list is published with it. Cases are renamed C001.. in sorted order so no video is identified.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

STATS = {"hp": ("hp",), "ac": ("ac",), "saves": ("save_fort", "save_ref", "save_will")}
REL_TOL_REF = 0.05  # [D] the repository's default relative tolerance for these stats, reference column only, 2026-12-16
BAR_HP_MIN = 0.90   # proposed bar for the survivability claim; the owner approves it before the freeze


def load_rows(paths: list) -> list:
    rows = []
    for split, p in enumerate(paths):
        doc = json.loads(Path(p).read_text(encoding="utf-8"))
        name = (doc.get("summary") or {}).get("split") or f"file{split + 1}"
        for r in doc["rows"]:
            rows.append(dict(r, split=name))
    return rows


def summarise(rows: list, tolerances: dict | None = None) -> dict:
    wanted = {s: g for g, ss in STATS.items() for s in ss}
    sel = [r for r in rows if r["stat"] in wanted]
    cases = {c: f"C{i:03d}" for i, c in enumerate(sorted({r["case"] for r in sel}), 1)}
    out_rows = []
    for r in sorted(sel, key=lambda r: (cases[r["case"]], r["stat"])):
        out_rows.append({"case": cases[r["case"]], "split": r["split"], "group": wanted[r["stat"]], "stat": r["stat"],
                         "quality": r.get("quality"), "status": r["status"], "declared": r.get("declared"), "model": r.get("model"),
                         "rel_err": None if r.get("rel_err") is None else round(r["rel_err"], 4)})

    def tally(rs):
        k = sum(1 for r in rs if r["status"] == "pass")
        m = sum(1 for r in rs if r["status"] in ("pass", "fail"))
        exact = sum(1 for r in rs if r["status"] == "pass" and r.get("rel_err") == 0)
        near = sum(1 for r in rs if r["status"] in ("pass", "fail") and r.get("rel_err") is not None and abs(r["rel_err"]) <= REL_TOL_REF)
        return {"k": k, "m": m, "rate": (k / m) if m else None,
                "exact_match": exact, "within_5pct_any_status": near,
                "info_not_comparable": sum(1 for r in rs if r["status"] == "info"),
                "missing": sum(1 for r in rs if r["status"] == "missing")}

    groups = {g: tally([r for r in out_rows if r["group"] == g]) for g in STATS}
    overall = tally(out_rows)
    by_split = {s: tally([r for r in out_rows if r["split"] == s]) for s in sorted({r["split"] for r in out_rows})}
    by_quality = {q: tally([r for r in out_rows if r["quality"] == q]) for q in sorted({str(r["quality"]) for r in out_rows})}
    hp_rate = groups["hp"]["rate"]
    return {
        "doc": "HP, AC and saves of the engine against in-game sheets read from DDO videos (105 cases of the video round, 74 diagnosed and 31 held out). Match rate = rows scored pass over comparable rows. Rows the case file flags as integer values (most HP, AC and save rows) are scored exact, with no tolerance, whatever the tolerances block says; exact_match counts the rows whose error is zero and within_5pct_any_status counts the rows within 5 per cent whatever their status. Many builds in that round lack their real gear; the cause of each mismatch was not isolated; the rate says how often the sheet the tool shows equals the sheet in the game, nothing more.",
        "tolerances": tolerances or {},
        "tolerances_note": "The tolerances block is the default table. Rows flagged integer in the case files (345 of 367 HP, AC and save entries of the round) were scored exact (relative 0, absolute 0) instead; status reflects the tolerance actually applied.",
        "overall": overall, "groups": groups, "by_split": by_split, "by_quality": by_quality,
        "bar": {"hp_rows_within_tolerance_min": BAR_HP_MIN, "hp_rate": hp_rate, "met": bool(hp_rate is not None and hp_rate >= BAR_HP_MIN),
                "status": "proposed bar, owner approves before the freeze"},
        "rows": out_rows,
    }


def default_tolerances() -> dict:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from ddoengine import validate
        tol = {}
        for s in sum((list(v) for v in STATS.values()), []):
            rel, ab = validate.DEFAULT_TOL.get(s, validate.FALLBACK_TOL)
            tol[s] = {"relative": rel, "absolute": ab, "from_table": s in validate.DEFAULT_TOL}
        return tol
    except Exception:  # noqa: BLE001 - optional engine table: without it the tolerance map is empty
        return {}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("rows", nargs="+")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    s = summarise(load_rows(a.rows), default_tolerances())
    text = json.dumps(s, indent=1, sort_keys=True)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    print(json.dumps({k: s[k] for k in ("overall", "groups", "by_split", "bar")}, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
