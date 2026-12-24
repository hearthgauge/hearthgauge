"""Validation gate of the spell model (as-played plan, section 3 item 2): ``python -m ddoengine.spells --validate`` must not get worse.

The gate compares the RMS of ln(model / claim) over the distinct claim groups of data/spells/groundtruth.json (``ddoengine.spells.study.validate`` and
``claim_groups``, the numbers the CLI prints) with a stored baseline. A rise is allowed only when the rows that make it worse are tagged ``"stale": true`` in
the claims data (a claim older than the rule it is checked against, e.g. pre-U80 or pre-81.4): the RMS is then recomputed WITHOUT the groups whose every row
is stale and must be back under the baseline. The baseline is a file (``tests/engine/golden/spell_validate_baseline.json``) with its source, never a literal.
Lives in tools/ (not in ddoengine/): it reads ``ddoengine.spells`` from outside, so the engine's import graph is untouched.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
BASELINE_PATH = ROOT / "tests" / "engine" / "golden" / "spell_validate_baseline.json"
GROUNDTRUTH_PATH = ROOT / "data" / "spells" / "groundtruth.json"


def load_baseline(path: Path | None = None) -> dict:
    """The stored baseline ``{rms_ln, tolerance, source, ...}``."""
    return json.loads((path or BASELINE_PATH).read_text(encoding="utf-8"))


def stale_ids(groundtruth: dict) -> set:
    """Ids of the claim rows tagged ``"stale": true`` in the claims data."""
    return {c["id"] for c in groundtruth.get("cases", []) if c.get("stale")}


def rms_by_group(rows: list, skip_ids: set = frozenset()) -> tuple:
    """(RMS ln(model/claim), n groups) over the claim groups, leaving out the groups in which every row is in ``skip_ids`` (same grouping as claim_groups)."""
    by: dict = {}
    for r in rows:
        by.setdefault(r["claim_group"], []).append(r)
    g = [sum(x["ln_resid"] for x in v) / len(v) for v in by.values() if not all(x["id"] in skip_ids for x in v)]
    return (math.sqrt(sum(x * x for x in g) / len(g)) if g else 0.0), len(g)


def check(rows: list, baseline: dict, groundtruth: dict) -> dict:
    """Gate verdict: {ok, rms, rms_without_stale, baseline, limit, stale_groups, reason}. ``ok`` when the RMS is within baseline + tolerance, or when it is
    not but the RMS without the stale-tagged groups is."""
    limit = baseline["rms_ln"] + baseline.get("tolerance", 0.0)
    rms, n = rms_by_group(rows)
    stale = stale_ids(groundtruth)
    rms_ns, n_ns = rms_by_group(rows, stale)
    if rms <= limit:
        return {"ok": True, "rms": rms, "rms_without_stale": rms_ns, "baseline": baseline["rms_ln"], "limit": limit, "stale_groups": n - n_ns, "reason": "within the baseline"}
    if n_ns < n and rms_ns <= limit:
        return {"ok": True, "rms": rms, "rms_without_stale": rms_ns, "baseline": baseline["rms_ln"], "limit": limit, "stale_groups": n - n_ns,
                "reason": f"over the baseline, but back under it without the {n - n_ns} stale-tagged group(s)"}
    return {"ok": False, "rms": rms, "rms_without_stale": rms_ns, "baseline": baseline["rms_ln"], "limit": limit, "stale_groups": n - n_ns,
            "reason": (f"RMS ln(model/claim) {rms:.3f} > {limit:.3f} (baseline {baseline['rms_ln']}) and tagging the stale claims does not bring it back "
                       f"({rms_ns:.3f}). Fix: restore the model, or tag the rows that are older than the rule with \"stale\": true in data/spells/groundtruth.json")}


def run(scenario_name: str = "P_boss", duration: float = 60.0) -> dict:
    """Run the CLI's validation (same defaults as ``python -m ddoengine.spells --validate``) and apply the gate."""
    from ddoengine.spells import study
    rows = study.validate(scenario_name=scenario_name, duration=duration, variants=False)
    return check(rows, load_baseline(), json.loads(GROUNDTRUTH_PATH.read_text(encoding="utf-8")))
