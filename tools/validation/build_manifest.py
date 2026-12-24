#!/usr/bin/env python3
"""Build the anonymised rank-agreement manifest from the private benchmark file (VALIDATION-3).

    python3 tools/validation/build_manifest.py --benchmarks data/benchmarks.json \
        --out validation/rank/manifest.json --private-out <path outside the public tree>
    python3 tools/validation/build_manifest.py coverage            band coverage of the clean units (reads the engine)

The public manifest holds one object per independent unit (one per author): an opaque unit id, the claim, the era, the engine family
and the numeric sheet inputs of survival.evaluate. It never holds a handle, a URL, a name or a note, and it records NO model output.
The private identified manifest (same unit ids, plus handle, source URL and the review basis) goes to --private-out and is never exported.

Inclusion rules (05-validation 4.2): one claim per author, solo_current else solo else solo_old; the claim is demonstrated; the unit is
not in calibration; the unit was chosen blind. `in_calibration` is derived from the fitting code (ddoengine.survival constants) and from
the `calibrate` flags of the benchmark file, whichever says yes. `added_before_freeze_blind` is false for every unit that was already in
the benchmark file when the engine skull errors were printed (ddoengine.survival --anchors), which is all current units.

The demonstration review below is an agent reading of the benchmark notes, pending the owner's check: a claim is demonstrated when the
note records the author's own statement, video or log of a completion; hearsay and a bare capability claim are not.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CONTEXT_ORDER = ("solo_current", "solo", "solo_old")
FAMILY = {"melee-snb": "melee", "melee-twf": "melee", "melee-swf": "melee", "melee-thf": "melee", "melee": "melee",
          "caster": "caster", "dc-caster": "caster", "ranged": "ranged", "handwraps": "monk", "ki": "monk", "tank": "other"}
# Review of the demonstration of each claim, keyed by benchmark id. Private rationale stays out of the public manifest.
REVIEW = {
    "community-author-53-ravager-dl": (True, "video", "lower", "author states solo R6 on recent content and R8 on older content, with videos"),
    "community-author-53-ravager-barb": (True, "video", "lower", "same author and claims as the first build"),
    "full-meta-alchemist": (False, "statement", "lower", "post asks 'solo capability? R10', not demonstrated, HP not given"),
    "community-author-46-wizard": (False, "statement", "lower", "'R10 solo capable' at the level cap, not demonstrated, HP only as 'effective > 4000'"),
    "forum-27711-390788": (True, "statement", "lower", "author post: already running some solo R8"),
    "forum-27233-383773": (True, "statement", "lower", "author post: can solo R8 easily, struggles at R10"),
    "forum-20163-268143": (True, "video", "lower", "OP: soloing R7 comfortably, points to videos"),
    "forum-16357-204299": (True, "statement", "lower", "author post: done just about all R6 solo"),
    "forum-16357-204204": (True, "statement", "lower", "author post: some solo R8 quests at the level cap, a small amount of testing"),
    "forum-28098-396007": (True, "statement", "lower", "author post: R9 smoothly on older content"),
    "forum-14434-175575": (True, "statement", "lower", "author post: mostly solo R6"),
}


def author_key(b: dict) -> str:
    return str(b.get("author") or b.get("id")).split(" (")[0].strip().lower()


def claim_of(b: dict):
    """(context, value) of the build's claim by the rule solo_current else solo else solo_old, or None."""
    cl = b.get("claims") or {}
    for ctx in CONTEXT_ORDER:
        if isinstance(cl.get(ctx), int):
            return ctx, cl[ctx]
    return None


def numeric_sheet(stats: dict) -> dict:
    return {k: v for k, v in sorted(stats.items()) if isinstance(v, (int, float)) and not isinstance(v, bool)}


def sheet_problem(sheet: dict) -> str | None:
    missing = [k for k in ("hp", "prr", "mrr") if k not in sheet]
    return f"sheet incomplete: {', '.join(missing)} not published" if missing else None


def calibration_facts() -> dict:
    """What the fitting code uses: the anchor ids of the legacy theta, and the units whose build is flagged calibrate."""
    from ddoengine import survival
    return {"legacy_theta_anchor_ids": {survival.CALIBRATION_ANCHOR}, "tank_anchor_ids": set(survival.TANK_ANCHORS)}


def era_of(b: dict) -> str:
    e = str(b.get("era") or "")
    return "post-U81.4" if e.startswith("post") else "pre-U81.4"


def build(benchmarks: dict) -> tuple:
    """(public manifest, private identified manifest)."""
    facts = calibration_facts()
    by_author: dict = {}
    for b in benchmarks["builds"]:
        by_author.setdefault(author_key(b), []).append(b)
    chosen = []
    for key, builds in by_author.items():
        cands = [b for b in builds if claim_of(b)]
        if not cands:
            continue
        cands.sort(key=lambda b: (CONTEXT_ORDER.index(claim_of(b)[0]), sheet_problem(numeric_sheet(b.get("stats") or {})) is not None, b.get("anchor_id") or b["id"]))
        chosen.append((key, cands[0], builds))
    chosen.sort(key=lambda t: hashlib.sha256((t[1].get("anchor_id") or t[1]["id"]).encode()).hexdigest())
    pub, priv = [], []
    for n, (key, b, builds) in enumerate(chosen, 1):
        uid = f"U{n:02d}"
        ctx, value = claim_of(b)
        demonstrated, how, bound, why = REVIEW.get(b["id"], (False, "statement", "lower", "no review recorded: treated as not demonstrated"))
        sheet = numeric_sheet(b.get("stats") or {})
        basis = []
        if any((x.get("anchor_id") in facts["legacy_theta_anchor_ids"]) for x in builds):
            basis.append("legacy_theta_anchor")
        if any(x.get("calibrate") for x in builds):
            basis.append("benchmark_calibrate_flag")
        exclusion = sheet_problem(sheet)
        unit = {
            "unit_id": uid,
            "consent": False,
            "claim": {"kind": "solo_reaper_skulls", "value": value, "bound": bound, "demonstrated": demonstrated,
                      "demonstration": how, "context": ctx},
            "era": era_of(b),
            "engine_family": FAMILY.get(b.get("engine"), "other"),
            "engine": b.get("engine"),
            "path": "declared_sheet",
            "sheet": sheet,
            "in_calibration": bool(basis),
            "calibration_basis": basis,
            "pipeline_build": None,
            "added_before_freeze_blind": False,
            "exclusion": exclusion,
        }
        pub.append(unit)
        priv.append(dict(unit, benchmark_id=b["id"], author=b.get("author"), source_url=b.get("url"), review_basis=why,
                         claims_note=b.get("claims_note"), other_builds=[x["id"] for x in builds if x is not b]))
    manifest = {
        "schema": 1,
        "doc": "Pre-registered units of the rank-agreement test. Anonymised: no handle, no URL, no note; numeric sheet inputs only. "
               "No model output is stored here. One unit is one independent author.",
        "selection_note": "Every unit was already in the benchmark file when the skull errors of the engine were printed, so none was selected "
                          "before a model output existed (added_before_freeze_blind is false). Units added later with true are the blind ones.",
        "units": pub,
    }
    return manifest, {"schema": 1, "units": priv}


def band_coverage(manifest: dict, constants: dict, predictions: dict, tolerance: int = 3) -> dict:
    """How many claims fall inside the displayed band (predicted mid +/- tolerance, clamped to 1..10), for three populations."""
    def cover(units):
        rows = [u for u in units if predictions.get(u["unit_id"]) is not None]
        inside = 0
        outside = []
        for u in rows:
            mid = round(predictions[u["unit_id"]])
            lo, hi = max(1, mid - tolerance), min(10, mid + tolerance)
            if lo <= u["claim"]["value"] <= hi:
                inside += 1
            else:
                outside.append(u["unit_id"])
        return {"units": len(rows), "inside_band": inside, "outside": outside}
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import rank_agreement as ra          # sibling tool, imported late like main(): the clean population is the rank test's own definition
    prim = ra.primary_units(manifest, constants)
    demo = [u for u in manifest["units"] if not u.get("exclusion") and u["claim"]["demonstrated"]]
    allu = [u for u in manifest["units"] if not u.get("exclusion")]
    return {"tolerance_skulls": tolerance, "claim_context": "the author's own claim; band = predicted midpoint give or take the tolerance",
            "clean_units": cover(prim), "demonstrated_units_incl_calibration": cover(demo), "all_units_with_a_sheet": cover(allu),
            "note": "Units in calibration contributed to the fit, so their coverage is in-sample."}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    cv = sub.add_parser("coverage")
    cv.add_argument("--manifest", default=str(ROOT / "validation" / "rank" / "manifest.json"))
    ap.add_argument("--benchmarks", default=str(ROOT / "data" / "benchmarks.json"))
    ap.add_argument("--out", default=str(ROOT / "validation" / "rank" / "manifest.json"))
    ap.add_argument("--private-out", help="where to write the identified manifest (never inside the public tree)")
    a = ap.parse_args(argv)
    if a.cmd == "coverage":
        sys.path.insert(0, str(ROOT / "tools" / "validation"))
        import rank_agreement as ra
        constants = ra.load_json(ROOT / "validation" / "rank" / "constants.json")
        manifest = ra.load_json(Path(a.manifest))
        preds = ra.predictions(manifest["units"], constants)
        print(json.dumps(band_coverage(manifest, constants, preds), indent=1, sort_keys=True))
        return 0
    manifest, private = build(json.loads(Path(a.benchmarks).read_text(encoding="utf-8")))
    Path(a.out).write_text(json.dumps(manifest, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    if a.private_out:
        Path(a.private_out).write_text(json.dumps(private, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    prim = [u for u in manifest["units"] if not u["exclusion"] and u["claim"]["demonstrated"] and not u["in_calibration"]]
    print(f"{len(manifest['units'])} units, {len(prim)} in the primary population")
    return 0


if __name__ == "__main__":
    sys.exit(main())
