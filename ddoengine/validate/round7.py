"""Round 7 ground-truth harness (design 2.7, WP8): holdout and pins, era rules, layers L1 to L7, scale file.

Depends on cases, metrics, parse_model, calibration and runner.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import math
import random
import re
from collections import Counter
from pathlib import Path

from .calibration import MIN_UNITS_FACTOR, POST_HOC_BUCKETS, _median
from .cases import EPS, ROOT, TARGET_PASS_RATE, VALIDATION_DIR, _default, _num, _reference, load_cases
from .metrics import _rate, quantile
from .parse_model import GROUPS, SMALL_N, _geo, parse_observation, stat_rows, unit_key

# --------------------------------------------------------------------------- Round 7 ground-truth harness (design 2.7, WP8)
# Seven layers, each a function and a section of ``--round7``: L1 sheet stats, L2 per-hit, L3 attack rate, L4 absolute DPS per unit,
# L5 skull, L6 leveling pins, L7 gear-set sanity. Evidence letters follow design 1.3 (E exact rule, M measured, C community, D hypothesis).
# Nothing here writes a constant into the engine: the harness measures, ``tools/calibrate.py`` reports residuals, and only rule 1.4
# (>= 3 independent units, leave-one-out error decreases) may let a residual be applied, and then only with ``--calibrated``.

R7_VERSION = 1
HOLDOUT_MOD = 3                               # [E] design 1.2 G: one unit in three, sha1(unit_key) % 3 == 0
PINS_PATH = ROOT / "research" / "round7" / "pins.json"
BASELINE_PATH = ROOT / "research" / "round7" / "baseline.json"
SCALE_PATH = ROOT / "data" / "calibration" / "dps-scale.json"
ERA_RULES_PATH = VALIDATION_DIR / "r7_era_rules.json"
C0_PATH = VALIDATION_DIR / "r7_c0_captures.json"
HIT_EVIDENCE_PATH = ROOT / "research" / "hit-evidence.json"
KITS_PATH = ROOT / "data" / "gear-reference-kits.json"
LEVELING_HOLDOUT_PATH = VALIDATION_DIR / "leveling-holdout.json"
LEVELING_PINS_PATH = VALIDATION_DIR / "leveling-pins.json"
LEVELING_RESULTS_PATH = VALIDATION_DIR / "leveling-results.json"

# Every constant of the round 7 harness: value, evidence letter, source. D entries have a range in R7_PARAM_RANGES (design 1.3.1).
R7_PARAMS = {
    "holdout_mod": {"value": HOLDOUT_MOD, "evidence": "E", "source": "design 1.2 G: 1 unit in 3 by sha1(unit_key) % 3 == 0"},
    "gate_pass_rate": {"value": 0.70, "evidence": "E", "source": "design 1.2 A: gold gate >= 70 % of the non-circular stats"},
    "gate_min_noncircular": {"value": 20, "evidence": "E", "source": "design 1.2 A: below 20 non-circular stats the gate is 'underpowered'"},
    "hit_tol_ln": {"value": math.log(1.15), "evidence": "D", "source": "audit-ground-truth 3.1 (L2): ln 1.15, crit and non-crit separate"},
    "family_tol_ln": {"value": math.log(1.5), "evidence": "D", "source": "audit-ground-truth 3.1 (L3): ln 1.5 for a family median, ln 1.3 stretch"},
    "bootstrap_n": {"value": 2000, "evidence": "D", "source": "same count as the leveling V1 bootstrap (leveling-pins.json boot_n)"},
    "bootstrap_seed": {"value": 20261117, "evidence": "D", "source": "fixed so the error bars are reproducible"},
    "skull_within": {"value": 1, "evidence": "E", "source": "design 1.2 D: skull prediction within +-1"},
    "skull_target_share": {"value": 5 / 7, "evidence": "E", "source": "design 1.2 D: >= 5 of 7 anchored cases"},
    "interval_coverage_target": {"value": 0.70, "evidence": "E", "source": "design 1.2 B: >= 70 % of claims inside the model interval"},
    "melee_median_target": {"value": 0.5, "evidence": "E", "source": "design 1.2 B: median model/claim ratio of melee >= 0.5"},
    "ranged_median_target": {"value": 0.25, "evidence": "E", "source": "design 1.2 B: median model/claim ratio of ranged >= 0.25"},
    "spell_rms_ln_target": {"value": 0.35, "evidence": "E", "source": "design 1.2 C: RMS ln(model/claim) of independent caster claims <= 0.35"},
    "min_units_factor": {"value": MIN_UNITS_FACTOR, "evidence": "E", "source": "design 1.4: a free parameter needs >= 3 independent units"},
    "envelope_iqr_k": {"value": 3.0, "evidence": "D", "source": "declared-sheet envelope: outside q1 - k*IQR .. q3 + k*IQR of the other silver cases"},
    "dodge_cap_slack": {"value": 0.0, "evidence": "D", "source": "declared-sheet consistency: dodge <= dodge cap (+ slack points)"},
}
R7_PARAM_RANGES = {
    "hit_tol_ln": (math.log(1.05), math.log(1.30)),
    "family_tol_ln": (math.log(1.3), math.log(2.0)),
    "bootstrap_n": (500, 5000),
    "bootstrap_seed": (1, 10 ** 9),
    "envelope_iqr_k": (1.5, 5.0),
    "dodge_cap_slack": (0.0, 2.0),
}
ERA_ORDER = ("pre-81", "pre-81.4", "81.4+", "u82-preview")
GATE_TIER = "or"


def r7_param(name: str):
    """Value of a round 7 constant (see R7_PARAMS for its evidence letter and source)."""
    return R7_PARAMS[name]["value"]


# ---- holdout and pins -------------------------------------------------------------------------------------------------------------

def is_holdout(key: str) -> bool:
    """Frozen holdout rule (design 1.2 G): int(sha1(unit_key), 16) % 3 == 0. Same rule as validation/leveling-holdout.json."""
    return int(hashlib.sha1(str(key).encode("utf-8")).hexdigest(), 16) % HOLDOUT_MOD == 0


def case_units(cases: list[dict]) -> dict:
    """{unit_key: {holdout, cases}} over the cases that carry a claim or stats. The three Archmage cases are one unit, e8167fa8 is one unit."""
    out: dict = {}
    for c in cases:
        u = unit_key(c)
        d = out.setdefault(u, {"holdout": is_holdout(u), "cases": []})
        d["cases"].append(c["id"])
    return out


def freeze_pins(cases: list[dict] | None = None) -> dict:
    """The content of src#maint-round7-pins: holdout units, parameters allowed to move, metrics that must improve.

    Written once by WP8 (``--freeze-pins``); tests compare it with a recomputation so it cannot drift silently."""
    cases = cases if cases is not None else load_cases()
    dps_units = {}
    for c in cases:
        if c.get("tier") != "bronze" or parse_observation(c)[0] is None:
            continue
        u = unit_key(c)
        d = dps_units.setdefault(u, {"holdout": is_holdout(u), "sha1_mod3": int(hashlib.sha1(u.encode()).hexdigest(), 16) % HOLDOUT_MOD, "cases": []})
        d["cases"].append(c["id"])
    return {
        "_doc": "Round 7 pins (design 1.2 G, 2.7). Written by ddoengine.validate --freeze-pins before any round 7 tuning. The DPS holdout "
                "is the set of units with sha1(unit_key) % 3 == 0: never tuned on, reported on its own, per unit. A unit is a character "
                "(unit_key), not a case: the 3 Archmage cases are one unit, e8167fa8 is one unit.",
        "version": R7_VERSION, "created": "2026-11-17",
        "rule": "holdout iff int(sha1(unit_key.encode('utf-8')).hexdigest(), 16) % 3 == 0 (ddoengine.validate.is_holdout)",
        "units": dict(sorted(dps_units.items())),
        "n_units": len(dps_units), "n_holdout_units": sum(1 for d in dps_units.values() if d["holdout"]),
        "leveling_holdout": "validation/leveling-holdout.json (WP0, frozen)",
        "parameters_allowed_to_move": {
            "data/calibration/dps-scale.json group factors": "only when design 1.4 holds: >= 3 independent units outside the holdout, "
                                                              "leave-one-unit-out error decreases, no post-hoc assumption; applied only with --calibrated",
        },
        "parameters_frozen": ["every PARAMS constant of damage.py, spells.py, procs.py, actives.py, stats.py (changed only by a sourced rule, never by fitting on a claim)",
                              "R7_PARAMS of ddoengine/validate.py (harness thresholds)"],
        "metrics_that_must_improve": {"L1": "gold gate: share of non-circular stats within tolerance (>= 70 %)",
                                      "L4": "median model/claim ratio per group on the units (melee >= 0.5, ranged >= 0.25), spell RMS ln <= 0.35",
                                      "L5": "skull within +-1 on >= 5 / 7 anchored cases"},
        "claim_rule": "design 1.3.4: no claim of a holdout unit, and no claim older than U81.4, is a tuning target",
    }


def load_pins(path: Path | None = None) -> dict | None:
    p = Path(path or PINS_PATH)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def check_pins(cases: list[dict] | None = None, pins: dict | None = None) -> dict:
    """Compares the committed pins with the cases on disk: units whose holdout flag changed, new units (hash rule applied), vanished units."""
    pins = pins if pins is not None else load_pins()
    if not pins:
        return {"status": "missing", "problems": ["src#maint-round7-pins is absent"]}
    now = freeze_pins(cases)["units"]
    old = pins.get("units", {})
    flipped = sorted(u for u in old if u in now and old[u]["holdout"] != now[u]["holdout"])
    bad_rule = sorted(u for u, d in old.items() if d["holdout"] != is_holdout(u))
    return {"status": "ok" if not (flipped or bad_rule) else "drift", "flipped": flipped, "rule_violations": bad_rule,
            "new_units": sorted(set(now) - set(old)), "missing_units": sorted(set(old) - set(now)),
            "holdout_units": sorted(u for u, d in old.items() if d["holdout"])}


# ---- parameter-count rule (design 1.4) --------------------------------------------------------------------------------------------

def parameter_count_decision(units_fit: list, loo_before, loo_after, post_hoc: str | None = None, units_holdout: list | None = None) -> dict:
    """May a free parameter be calibrated? Only with >= 3 independent units (holdout units never count), a leave-one-out error that
    decreases, and no post-hoc assumption. Otherwise it stays a documented hypothesis with a range (never silently applied)."""
    fit = sorted({u for u in units_fit if not is_holdout(u)})
    n = len(fit)
    if units_holdout is not None and any(not is_holdout(u) for u in units_holdout):
        raise ValueError("units_holdout must be holdout units")
    if n < r7_param("min_units_factor"):
        return {"calibrate": False, "n_units": n, "reason": f"only {n} independent unit(s) outside the holdout < {r7_param('min_units_factor')}"}
    if post_hoc:
        return {"calibrate": False, "n_units": n, "reason": f"depends on a post-hoc assumption ({post_hoc})"}
    if loo_before is None or loo_after is None or not loo_after < loo_before:
        return {"calibrate": False, "n_units": n, "reason": "leave-one-out error does not decrease"}
    return {"calibrate": True, "n_units": n, "reason": f"{n} units and the leave-one-out error falls ({loo_before:.3f} -> {loo_after:.3f})"}


# ---- era tags -----------------------------------------------------------------------------------------------------------------------

def era_rank(era) -> int | None:
    """Position of an era tag in ERA_ORDER; a boundary such as '81.4' means '81.4+' (the first era that has the new rule)."""
    if era in ERA_ORDER:
        return ERA_ORDER.index(era)
    return ERA_ORDER.index(f"{era}+") if f"{era}+" in ERA_ORDER else None


def load_era_rules(path: Path | None = None) -> list:
    p = Path(path or ERA_RULES_PATH)
    return json.loads(p.read_text(encoding="utf-8")).get("rules", []) if p.exists() else []


def era_exclusion(era, stat: str, rules: list | None = None):
    """(reason | None): a claim from before a rule change must not be judged on a stat whose rule changed (design 2.7 L1)."""
    rules = load_era_rules() if rules is None else rules
    rank = era_rank(era)
    if rank is None:
        return None
    for rule in rules:
        if stat in rule.get("stats", ()):
            boundary = era_rank(rule.get("changed_in"))
            if boundary is not None and rank < boundary:
                return f"{rule.get('reason', 'rule changed')} (changed in {ERA_ORDER[boundary]}, claim era {era})"
    return None


# ---- L1: sheet stats ----------------------------------------------------------------------------------------------------------------

def origin_of(circular) -> str:
    """'circular' (Builder-derived: an input, not a test), 'in_game' (non-circular) or 'undecided'."""
    return "circular" if circular is True else ("in_game" if circular is False else "undecided")


def load_c0(path: Path | None = None) -> list:
    """Character-sheet captures requested in collection.md item C0 (melee, tank, caster): case dicts with build_ref and in-game stats."""
    p = Path(path or C0_PATH)
    if not p.exists():
        return []
    return [dict(c, circular=False, tier=c.get("tier", "or"), c0=True) for c in json.loads(p.read_text(encoding="utf-8")).get("captures", [])]


def sheet_rows(case_results: list[dict], eras: dict, rules: list | None = None) -> list:
    """Flat scored rows with origin, era tag and era exclusion."""
    out = []
    for c in case_results:
        era = eras.get(c["id"])
        for r in c.get("rows", []):
            if not r.get("scored"):
                continue
            why = era_exclusion(era, r["stat"], rules)
            out.append({"case": c["id"], "tier": c.get("tier"), "stat": r["stat"], "status": r["status"], "rel_err": r.get("rel_err"),
                        "origin": origin_of(r.get("circular")), "era": era, "era_excluded": bool(why), "era_reason": why,
                        "c0": bool(c.get("c0"))})
    return out


def _bucket(rows: list) -> dict:
    cmp_ = [r for r in rows if r["status"] in ("pass", "fail")]
    n_pass = sum(1 for r in rows if r["status"] == "pass")
    return {"n": len(rows), "n_compared": len(cmp_), "n_pass": n_pass, "pass_rate": _rate(n_pass, len(rows)),
            "median_rel_err": _median([r["rel_err"] for r in cmp_ if r["rel_err"] is not None])}


def gold_gate(rows: list, tier: str = GATE_TIER) -> dict:
    """Design 1.2 A gate: gold stats plus the C0 captures, **non-circular only**; circular and undecided are printed separately.

    A missing model value counts as a failure. Fewer than ``gate_min_noncircular`` non-circular stats -> ``underpowered`` (not passed).
    Stats whose rule changed after the claim (era tag) are left out of the gate and counted in ``era_excluded``."""
    gold = [r for r in rows if r["tier"] == tier or r["c0"]]
    by_origin = {o: _bucket([r for r in gold if r["origin"] == o]) for o in ("circular", "undecided", "in_game")}
    noncirc = [r for r in gold if r["origin"] == "in_game"]
    counted = [r for r in noncirc if not r["era_excluded"]]
    b = _bucket(counted)
    if len(counted) < r7_param("gate_min_noncircular"):
        status = "underpowered"
    else:
        status = "pass" if b["pass_rate"] >= r7_param("gate_pass_rate") else "fail"
    return {"tier": tier, "n_all": len(gold), "by_origin": by_origin, "n_noncircular": len(noncirc), "n_counted": len(counted),
            "era_excluded": [{"case": r["case"], "stat": r["stat"], "reason": r["era_reason"]} for r in noncirc if r["era_excluded"]],
            "n_c0": sum(1 for r in gold if r["c0"]), "n_pass": b["n_pass"], "pass_rate": b["pass_rate"], "target": r7_param("gate_pass_rate"),
            "min_noncircular": r7_param("gate_min_noncircular"), "status": status,
            "all_stats": _bucket(gold),
            "note": "the gate counts only non-circular stats; Builder-declared values (circular) prove parity with the Builder, not the game"}


def layer_sheet(result: dict, cases: list[dict], c0_results: list | None = None, rules: list | None = None) -> dict:
    """L1: per-tier counts, origin split, era filter, per-stat bias, gold gate. ``result`` is the output of ``run``."""
    eras = {c["id"]: c.get("era") for c in cases}
    case_results = [c for c in result["cases"] if c.get("rows")] + list(c0_results or [])
    for c in c0_results or []:
        eras[c["id"]] = c.get("era")
    rows = sheet_rows(case_results, eras, rules)
    tiers = {}
    for t in sorted({r["tier"] for r in rows if r["tier"]}):
        tr = [r for r in rows if r["tier"] == t]
        tiers[t] = dict(_bucket(tr), era_filtered=_bucket([r for r in tr if not r["era_excluded"]]),
                        by_origin={o: _bucket([r for r in tr if r["origin"] == o]) for o in ("circular", "undecided", "in_game") if any(r["origin"] == o for r in tr)})
    per_stat = {}
    for s in sorted({r["stat"] for r in rows if r["tier"] == GATE_TIER}):
        sr = [r for r in rows if r["tier"] == GATE_TIER and r["stat"] == s]
        per_stat[s] = _bucket(sr)
    return {"all": _bucket(rows), "by_tier": tiers, "gate": gold_gate(rows), "gold_per_stat": per_stat,
            "target_all": TARGET_PASS_RATE}


# ---- L1b: declared-sheet path for the silver forum cases -------------------------------------------------------------------------

def parse_archetype(name: str) -> dict:
    """Class levels read from an archetype name such as 'Cleric 15/Fighter 5 tank/healer (Dwarf)' -> {'Cleric': 15, 'Fighter': 5}."""
    out: dict = {}
    head = re.split(r"\(", name or "")[0]
    for part in head.split("/"):
        m = re.match(r"\s*([A-Za-z' ]+?)\s+(\d{1,2})\b", part)
        if m and int(m.group(2)) <= 20:
            out[m.group(1).strip()] = out.get(m.group(1).strip(), 0) + int(m.group(2))
    return out


def declared_sheet_values(case: dict) -> dict:
    """The sheet a silver forum case declares: {stat: numeric reference}, with the derived reductions (formulas of src#maint-formules-defense)."""
    vals = {}
    for name, e in (case.get("stats") or {}).items():
        v = _reference(e.get("v"))
        if v is not None:
            vals[name] = v
    if "prr" in vals and vals["prr"] >= 0:
        vals["prr_reduction"] = vals["prr"] / (100.0 + vals["prr"])          # [E] f_prr = 100 / (100 + PRR)
    if "mrr" in vals and vals["mrr"] >= 0:
        vals["mrr_reduction"] = vals["mrr"] / (100.0 + vals["mrr"])
    return vals


_PAIRS = (("dodge", "dodge_cap"), ("mrr", "mrr_cap"), ("mrr_eff", "mrr_cap"), ("prr", "prr_peak"), ("mrr", "mrr_peak"))


def declared_path(cases: list[dict]) -> dict:
    """The declared-sheet stat path (design 2.7): the silver forum cases carry stats but no build, so the engine cannot compute them.
    Each declared entry is checked against (a) the internal consistency of the declared sheet (a value under its cap or peak) and (b) the
    envelope of the same stat in the OTHER silver cases (q1 - k IQR .. q3 + k IQR). This is a plausibility test, **not parity**:
    it never enters the gold gate and a pass proves nothing about the engine. Parity needs a build (collection worklist C0)."""
    silver = [c for c in cases if c.get("tier") == "argent" and not c.get("build_ref") and c.get("stats") and not c.get("excluded")]
    k = r7_param("envelope_iqr_k")
    pool: dict = {}
    for c in silver:
        for s, v in declared_sheet_values(c).items():
            pool.setdefault(s, []).append((c["id"], v))
    out_rows, counts = [], Counter()
    for c in silver:
        sheet = declared_sheet_values(c)
        levels = parse_archetype(c.get("name") or c.get("author_archetype") or "")
        for name, e in (c.get("stats") or {}).items():
            if name not in sheet:
                counts["unreadable"] += 1
                continue
            v, status, why = sheet[name], "consistent", None
            for a, b in _PAIRS:
                if name == a and b in sheet and v > sheet[b] + (r7_param("dodge_cap_slack") if "dodge" in a else 0.0) + EPS:
                    status, why = "inconsistent", f"{a} {v:g} exceeds {b} {sheet[b]:g}"
            if status == "consistent":
                others = [x for cid, x in pool.get(name, []) if cid != c["id"]]
                if len(others) >= 8:
                    q1, q3 = quantile(others, 0.25), quantile(others, 0.75)
                    lo, hi = q1 - k * (q3 - q1), q3 + k * (q3 - q1)
                    if not lo <= v <= hi:
                        status, why = "outlier", f"{v:g} outside [{lo:.0f}, {hi:.0f}] of the other silver cases"
            counts[status] += 1
            out_rows.append({"case": c["id"], "stat": name, "v": v, "status": status, "reason": why, "circular": c.get("circular"),
                             "class_levels": levels or None})
    n = sum(counts.values())
    return {"kind": "declared_envelope", "n_cases": len(silver), "n_entries": n + counts["unreadable"], "n_checked": n,
            "counts": dict(counts), "consistent_rate": _rate(counts["consistent"], n),
            "problems": [r for r in out_rows if r["status"] != "consistent"],
            "note": "plausibility of a declared sheet (consistency + envelope), not parity with the engine; excluded from the gold gate"}


# ---- L2: per-hit --------------------------------------------------------------------------------------------------------------------

HIT_FIELDS = ("hit", "crit", "power", "weapon_or_spell", "target")


def per_hit_error(model_hit: float, real_hit: float, crit: bool = False) -> dict:
    """ln(model / real) of one hit given the same sheet; pass within ln 1.15 (crit and non-crit are reported separately by the caller)."""
    if not model_hit or not real_hit or model_hit <= 0 or real_hit <= 0:
        return {"ln_error": None, "pass": False, "crit": crit}
    ln = math.log(model_hit / real_hit)
    return {"ln_error": ln, "pass": abs(ln) <= r7_param("hit_tol_ln"), "crit": crit}


def layer_per_hit(model=None, path: Path | None = None) -> dict:
    """L2 over src#maint-hit-evidence. A record is complete only with hit + crit + power + weapon/spell + target defences (its own
    ``completeness`` text starts with 'complete'). ``model(record) -> model hit`` scores the complete ones; none exists today, so the
    layer reports the count (0 of N), the target (20) and what each partial record still lacks."""
    p = Path(path or HIT_EVIDENCE_PATH)
    if not p.exists():
        return {"status": "no_data", "n_records": 0, "n_complete": 0, "target": 20}
    recs = json.loads(p.read_text(encoding="utf-8")).get("records", [])
    complete = [r for r in recs if str(r.get("completeness", "")).lower().startswith("complete")]
    out = {"status": "no_data" if not complete else "ok", "n_records": len(recs), "n_complete": len(complete), "target": 20,
           "partial": [{"id": r.get("id"), "completeness": r.get("completeness")} for r in recs if r not in complete],
           "worklist": "src#maint-round7-collection C1"}
    if complete and model:
        errs = []
        for r in complete:
            try:
                errs.append(dict(per_hit_error(model(r), _num(r.get("hit")), bool(r.get("crit"))), id=r.get("id")))
            except Exception as exc:  # noqa: BLE001 - a per-hit model call may fail in any way; the row records the error
                errs.append({"id": r.get("id"), "ln_error": None, "pass": False, "error": f"{type(exc).__name__}: {exc}"})
        out["errors"] = errs
        for label, flag in (("crit", True), ("non_crit", False)):
            xs = [e["ln_error"] for e in errs if e["crit"] == flag and e["ln_error"] is not None]
            out[label] = {"n": len(xs), "median_ln": _median(xs)}
    return out


# ---- L3: attack rate ----------------------------------------------------------------------------------------------------------------

def attack_rate_error(model_rate: float, real_rate: float) -> dict:
    """ln(model / real) of an attack (or cast) rate per second; tolerance ln 1.15 [D, as L2]."""
    if not model_rate or not real_rate or model_rate <= 0 or real_rate <= 0:
        return {"ln_error": None, "pass": False}
    ln = math.log(model_rate / real_rate)
    return {"ln_error": ln, "pass": abs(ln) <= r7_param("hit_tol_ln")}


def layer_attack_rate(cases: list[dict], model=None) -> dict:
    """L3 over the cases that declare ``performance.attack_rate`` ({'v': per second, 'engine': ...}). No case does today (0 combat-log minutes:
    worklist C1); with a ``model(case) -> rate`` callable each declared rate is scored."""
    declared = [c for c in cases if ((c.get("performance") or {}).get("attack_rate") or {}).get("v")]
    out = {"n_declared": len(declared), "status": "no_data" if not declared else "ok", "worklist": "src#maint-round7-collection C1"}
    if declared and model:
        rows = []
        for c in declared:
            try:
                rows.append(dict(attack_rate_error(model(c), _num(c["performance"]["attack_rate"]["v"])), id=c["id"], unit=unit_key(c)))
            except Exception as exc:  # noqa: BLE001 - an attack-rate model call may fail in any way; the row records the error
                rows.append({"id": c["id"], "ln_error": None, "pass": False, "error": f"{type(exc).__name__}: {exc}"})
        out["rows"] = rows
    return out


# ---- L4: absolute DPS per unit -------------------------------------------------------------------------------------------------------

def bootstrap_median(xs: list, n: int | None = None, seed: int | None = None) -> dict:
    """Bootstrap (by unit) of the median: {median, lo, hi} = 2.5 / 97.5 percentiles. Deterministic (fixed seed); needs >= 2 values."""
    xs = [x for x in xs if x is not None]
    if len(xs) < 2:
        return {"median": _median(xs), "lo": None, "hi": None, "n": len(xs), "anecdotal": True}
    rng = random.Random(r7_param("bootstrap_seed") if seed is None else seed)
    n = n or r7_param("bootstrap_n")
    meds = sorted(_median([xs[rng.randrange(len(xs))] for _ in xs]) for _ in range(n))
    return {"median": _median(xs), "lo": meds[int(0.025 * (n - 1))], "hi": meds[int(math.ceil(0.975 * (n - 1)))], "n": len(xs), "anecdotal": len(xs) < SMALL_N}


def unit_table(rows: list, sweep: dict | None = None) -> list:
    """One entry per unit (character): claims under identical conditions are collapsed (geometric mean), then the per-condition ln errors
    are averaged, so e8167fa8 (25k and 35k) and the three Archmage cases each count once. Left out: one-sided claims, derived relations
    (``exclusion_reason``). Each entry: group, era, holdout flag, ln error, ratio, claim interval coverage."""
    ok = [r for r in stat_rows(rows) if r.get("model_dps_label") and r.get("real_norm")]
    by_unit: dict = {}
    for r in ok:
        by_unit.setdefault(r["unit"], []).append(r)
    out = []
    for u, rs in sorted(by_unit.items()):
        # claims priced by the SAME model value (same build, scenario, overrides) are collapsed by geometric mean of the claims (25k and 35k of
        # e8167fa8 are one observation of one character); claims with different model values (Archmage with and without Time Stop) stay apart
        cond: dict = {}
        for r in rs:
            cond.setdefault((r.get("scenario"), json.dumps(r.get("overrides") or {}, sort_keys=True, default=_default), round(r["model_dps_label"], 6)), []).append(r)
        lns = [math.log(xs[0]["model_dps_label"] / _geo([x["real_norm"] for x in xs])) for xs in cond.values() if xs[0]["model_dps_label"] > 0]
        if not lns:
            continue
        ln = sum(lns) / len(lns)
        cov = [interval_covers(r, sweep) for r in rs]
        cov = [c for c in cov if c is not None]
        out.append({"unit": u, "group": rs[0]["group"], "engine": rs[0].get("engine_label") or rs[0]["engine"], "era": rs[0].get("era"),
                    "holdout": is_holdout(u), "n_claims": len(rs), "n_conditions": len(cond), "ids": [r["id"] for r in rs],
                    "ln_error": ln, "ratio": math.exp(ln), "post_u814": all(r.get("era") in (None, "81.4+", "u82-preview") for r in rs),
                    "covered": (sum(cov) / len(cov)) if cov else None, "n_interval_claims": len(cov)})
    return out


def interval_covers(row: dict, sweep: dict | None = None):
    """True/False when the claim lies inside the model interval [lo, hi], None when the row has no interval.

    Source order: the engine's own ``interval`` ([lo, hi] of damage.evaluate, WP3/WP5) when the row carries ``model_interval``;
    otherwise the target-fortification sweep (fort 0 / 100 / 175, both sneak rules) when given. The sweep brackets only one of the
    uncertainties (the target), so it understates the true interval: coverage is a lower bound of what the engine interval will give."""
    iv = row.get("model_interval")
    real = row.get("real_norm")
    if iv and len(iv) == 2 and real:
        return bool(iv[0] <= real <= iv[1])
    if sweep and real:
        ratios = list((sweep.get("per_case") or {}).get(row["id"], {}).values())
        if ratios:
            return bool(min(ratios) <= 1.0 <= max(ratios))
    return None


def layer_dps(rows: list, sweep: dict | None = None, pins: dict | None = None) -> dict:
    """L4: absolute DPS per unit with bootstrap error bars, split fit / holdout, group medians, interval coverage and the design 1.2 B / C targets."""
    units = unit_table(rows, sweep)
    pins = pins if pins is not None else load_pins() or {}
    pinned = set((pins.get("units") or {}))
    for u in units:
        u["pinned"] = u["unit"] in pinned

    def block(us):
        lns = [u["ln_error"] for u in us]
        cov = [u["covered"] for u in us if u["covered"] is not None]
        b = bootstrap_median(lns)
        return {"n_units": len(us), "median_ratio": math.exp(b["median"]) if lns else None,
                "ratio_lo": math.exp(b["lo"]) if b["lo"] is not None else None, "ratio_hi": math.exp(b["hi"]) if b["hi"] is not None else None,
                "rms_ln": math.sqrt(sum(x * x for x in lns) / len(lns)) if lns else None, "anecdotal": len(us) < SMALL_N,
                "min_ratio": math.exp(min(lns)) if lns else None, "max_ratio": math.exp(max(lns)) if lns else None,
                "interval_coverage": (sum(cov) / len(cov)) if cov else None, "n_with_interval": len(cov)}

    groups = {}
    for g in GROUPS:
        us = [u for u in units if u["group"] == g]
        if us:
            groups[g] = {"all": block(us), "holdout": block([u for u in us if u["holdout"]]), "fit": block([u for u in us if not u["holdout"]])}
    claims = [interval_covers(r, sweep) for r in stat_rows(rows)]
    claims = [c for c in claims if c is not None]
    sp = [u for u in units if u["group"] == "spell"]
    targets = {
        "melee_median": {"target": r7_param("melee_median_target"), "value": groups.get("melee", {}).get("all", {}).get("median_ratio"), "design": "1.2 B"},
        "ranged_median": {"target": r7_param("ranged_median_target"), "value": groups.get("ranged", {}).get("all", {}).get("median_ratio"), "design": "1.2 B"},
        "spell_rms_ln": {"target": r7_param("spell_rms_ln_target"), "value": block(sp)["rms_ln"] if sp else None, "design": "1.2 C"},
        "claim_in_interval": {"target": r7_param("interval_coverage_target"), "value": (sum(claims) / len(claims)) if claims else None,
                              "n": len(claims), "source": "engine interval" if any(r.get("model_interval") for r in rows) else ("fortification sweep" if sweep else "none"),
                              "design": "1.2 B"},
    }
    return {"n_claims_scored": len(stat_rows(rows)), "n_units": len(units), "units": units, "overall": block(units), "by_group": groups,
            "holdout_units": [u["unit"] for u in units if u["holdout"]], "targets": targets,
            "note": "headline numbers are over all units for information; tuning decisions use the fit side only (design 1.2 G)"}


# ---- L5: skull ----------------------------------------------------------------------------------------------------------------------

def layer_skull(result: dict, cases: list[dict]) -> dict:
    """L5: model skull minus declared skull for the anchored cases (survival.evaluate), within +-1 and per-unit holdout split."""
    by_id = {c["id"]: c for c in cases}
    rows = []
    for c in result.get("cases", []):
        pe = c.get("performance_eval") or {}
        if pe.get("status") != "ok":
            continue
        for k, v in (pe.get("skull") or {}).items():
            case = by_id.get(c["id"])
            u = unit_key(case) if case else c["id"]
            rows.append({"case": c["id"], "unit": u, "holdout": is_holdout(u), "kind": k, "declared": v["declared"], "model": v["model"], "error": v["error"]})
    within = sum(1 for r in rows if abs(r["error"]) <= r7_param("skull_within") + EPS)
    errs = [r["error"] for r in rows]
    return {"n": len(rows), "within_1": within, "share_within_1": _rate(within, len(rows)), "target_share": r7_param("skull_target_share"),
            "target_text": ">= 5 / 7 within +-1", "mean_signed": (sum(errs) / len(errs)) if errs else None,
            "mean_abs": (sum(abs(e) for e in errs) / len(errs)) if errs else None, "rows": rows,
            "holdout": {"n": sum(1 for r in rows if r["holdout"]), "within_1": sum(1 for r in rows if r["holdout"] and abs(r["error"]) <= 1 + EPS)}}


# ---- L6: leveling pins ----------------------------------------------------------------------------------------------------------------

def layer_leveling(holdout_path: Path | None = None, results_path: Path | None = None) -> dict:
    """L6: the leveling holdout frozen by WP0 (checked against the sha1 rule) and the status of the stored leveling checks (V1, V7, LQ-16, ...)."""
    hp = Path(holdout_path or LEVELING_HOLDOUT_PATH)
    out: dict = {"status": "ok"}
    if hp.exists():
        d = json.loads(hp.read_text(encoding="utf-8"))
        hb, fb = d.get("holdout_builds", []), d.get("fit_builds", [])
        out["holdout"] = {"n_builds": d.get("n_builds"), "n_holdout_builds": len(hb), "n_zones": d.get("n_zones"), "n_holdout_zones": d.get("n_holdout_zones"),
                          "rule_consistent": all(is_holdout(b) for b in hb) and not any(is_holdout(b) for b in fb),
                          "dead_zone_recall_gate": "underpowered" if (d.get("n_holdout_zones") or 0) < 5 else "gated"}
    else:
        out["status"], out["holdout"] = "missing", None
    rp = Path(results_path or LEVELING_RESULTS_PATH)
    if rp.exists():
        res = json.loads(rp.read_text(encoding="utf-8")).get("results", {})
        out["checks"] = {k: {f: v.get(f) for f in ("status", "passed", "verdict", "value", "n", "ev") if f in v} for k, v in sorted(res.items())}
    return out


# ---- L7: gear sets ------------------------------------------------------------------------------------------------------------------

GEARSETS_DIR = ROOT / "data" / "gearsets"


def _published_endgame(engine: str, directory: Path | None = None) -> dict | None:
    """The published endgame set of ``engine`` (``data/gearsets/endgame-<engine>.json``, written by ``tools/gen_gearsets.py``), one row per role."""
    path = (directory or GEARSETS_DIR) / f"endgame-{engine}.json"
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sets = doc if isinstance(doc, list) else (doc.get("sets") or doc.get("rows") or [doc])
    return {"n_sets": len(sets), "delta_vs_ref_kit": [x.get("delta_vs_ref_kit") for x in sets if isinstance(x, dict)],
            "delta_vs_cannith": [x.get("delta_vs_cannith") for x in sets if isinstance(x, dict)]}


def _gearset_resolve_fields(row: dict, eng: str, resolve) -> None:
    """Fill (in place) whether the reference kit of ``eng`` resolves, its ratio and its unresolved items (``ref_kit_gap``)."""
    try:
        res = resolve(eng) if resolve else None
        cov = (res.coverage if res is not None else {}) or {}
        row.update(resolved=res is not None, ratio=cov.get("ratio"), ref_kit_gap=[u if isinstance(u, str) else str(u) for u in (cov.get("unresolved") or [])])
    except Exception as exc:  # noqa: BLE001 - a kit resolver may fail in any way; the row records it
        row.update(resolved=False, ratio=None, ref_kit_gap=[], error=f"{type(exc).__name__}: {exc}")


def _gearset_proposer_fields(row: dict, eng: str, proposer: str, gs, directory: Path | None) -> None:
    """Fill (in place) the proposer side of a row: a fresh ``propose_endgame`` run, or the published endgame set."""
    if proposer == "run" and not row["ki_unvalidated"]:
        try:
            g = gs.propose_endgame(eng)
            row["proposer_score"] = getattr(g, "score", None) if not isinstance(g, dict) else g.get("score")
        except Exception as exc:  # noqa: BLE001 - the proposer is an arbitrary search; the row records the failure
            row["proposer_error"] = f"{type(exc).__name__}: {exc}"
    elif proposer == "published":
        pub = _published_endgame(eng, directory)
        row["published"] = pub
        if pub:
            row["below_kit"] = any(d is not None and d < -1e-9 for d in pub["delta_vs_ref_kit"]) and not row["ref_kit_gap"]


def layer_gearsets(kits: dict | None = None, resolve=None, proposer: str = "published", directory: Path | None = None) -> dict:
    """L7: sanity of the reference kits (``data/gear-reference-kits.json``) and kit versus proposer.

    Per engine: pool size (``single_build_kit`` when a kit rests on one build, design 1.2 F), whether the kit resolves, its unresolved
    items (the ``ref_kit_gap``) and the resolved ratio. ``proposer`` says where the proposer side comes from: ``"published"`` (default) reads
    the sets ``tools/gen_gearsets.py`` wrote to ``data/gearsets`` (``delta_vs_ref_kit`` must not be negative unless the set has a ``ref_kit_gap``);
    ``"run"`` calls ``gearsets.propose_endgame`` per engine (minutes per engine with the criteria objective: only for a one-off check);
    ``"none"`` checks the kits only."""
    if kits is None:
        kits = (json.loads(KITS_PATH.read_text(encoding="utf-8")).get("engines", {}) if KITS_PATH.exists() else {})
    gear = None
    try:
        gear = importlib.import_module("ddoengine.gear")
        resolve = resolve or gear.resolve_reference_kit
    except ImportError:
        pass
    gs = importlib.import_module("ddoengine.gearsets") if proposer == "run" else None
    rows = []
    for eng, kit in sorted(kits.items()):
        row = {"engine": eng, "pool": kit.get("pool"), "single_build_kit": (kit.get("pool") or 0) <= 1,
               "ki_unvalidated": eng in ("handwraps", "ki-caster")}
        _gearset_resolve_fields(row, eng, resolve)
        _gearset_proposer_fields(row, eng, proposer, gs, directory)
        rows.append(row)
    return {"n_engines": len(rows), "n_single_build_kits": sum(1 for r in rows if r["single_build_kit"]),
            "n_resolved": sum(1 for r in rows if r["resolved"]), "proposer": proposer,
            "n_published": sum(1 for r in rows if r.get("published")),
            "kit_vs_greedy": ("compared" if proposer == "run" else
                              (f"{sum(1 for r in rows if r.get('published'))} published endgame sets read from data/gearsets" if proposer == "published"
                               else "kit sanity only")),
            "engines": rows}


# ---- scale file (tools/calibrate.py) -------------------------------------------------------------------------------------------------------

def residual_report(rows: list) -> dict:
    """Residual ln(real / model) per engine group over the FIT units (holdout units reported separately and never used), with the rule 1.4
    decision. The applied factor is 1.0 unless the rule allows calibration."""
    units = unit_table(rows)
    out = {}
    for g in GROUPS:
        us = [u for u in units if u["group"] == g]
        if not us:
            continue
        fit = [u for u in us if not u["holdout"]]
        lns = [-u["ln_error"] for u in fit]                     # ln(real / model)
        loo_b = _median([abs(x) for x in lns]) if lns else None
        loo_a = None
        if len(fit) >= 2:
            res = [abs(lns[i] - _median(lns[:i] + lns[i + 1:])) for i in range(len(lns))]
            loo_a = _median(res)
        engines = sorted({u["engine"] for u in fit})
        post = next((POST_HOC_BUCKETS[e] for e in engines if e in POST_HOC_BUCKETS), None)
        dec = parameter_count_decision([u["unit"] for u in fit], loo_b, loo_a, post)
        factor = math.exp(_median(lns)) if lns else None
        out[g] = {"n_units_all": len(us), "n_units_fit": len(fit), "n_units_holdout": len(us) - len(fit),
                  "residual_factor": factor, "residual_factor_all_units": math.exp(-_median([u["ln_error"] for u in us])),
                  "loo_before": loo_b, "loo_after": loo_a, "calibrate": dec["calibrate"], "reason": dec["reason"],
                  "applied_factor": factor if dec["calibrate"] else 1.0, "evidence": "C" if dec["calibrate"] else "D",
                  "units_fit": [u["unit"] for u in fit], "units_holdout": [u["unit"] for u in us if u["holdout"]]}
    return out


def load_dps_scale(path: Path | None = None) -> dict:
    p = Path(path or SCALE_PATH)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def apply_scale(model_dps: float, group: str | None, scale: dict | None = None) -> float:
    """Model DPS times the applied factor of its group (1.0 unless the parameter-count rule allowed a calibration). Display only."""
    sc = scale if scale is not None else load_dps_scale()
    f = ((sc.get("groups") or {}).get(group) or {}).get("applied_factor")
    return model_dps * (f if isinstance(f, (int, float)) and f > 0 else 1.0)
