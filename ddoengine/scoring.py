"""Final score of a build: leveling global average combined with the endgame score (round 7, WP14, design 3.5).

    Final = (1 - w_end) * G_r + w_end * S_end          caps (gates) applied after the blend, ranking by final_lo

G_r is the leveling headline of ``leveling_score.score_levels`` (WP10, ``LevelingReport``), S_end is the same aggregator
(power mean of the criteria scores, survivability gate, design 3.4) applied to the endgame ``LevelCriteria`` of
``leveling_criteria.evaluate_endgame`` (WP9). Both inputs are read through the WP0 contract (attribute or dict access, the
fixtures of ``tests/engine/fixtures/r7_contracts``), so this module never imports a sibling package at module load.

Public API (design 5.3):
    final_score(build, *, role=None, report=None, endgame=None, w_end=None, verdict=None, ...) -> FinalScore
    rank_final(builds, **kw) -> list[FinalScore]          sorted by final_lo (then final), best first
    role_template(role) -> dict                           weights K1..KT/KH, w_end, soft cap, evidence
    calibration_report() -> dict                          arithmetic, gate and cap checks, validation F1-F6 status
    score_map(r), aggregate(...), caps(...)               the pieces, public for the tests and for WP12

Nothing here changes ``score.py``, ``objectives/`` or ``generate/``: the hooks are specified in src#maint-notes-scoring and
wired by WP-Ib. The trust rung stays T0 (report only) until the validation of ``calibration_report`` passes.

Evidence letters: every constant of ``PARAMS`` is level D (published hypothesis, no label regressed it), listed in
``PARAM_META`` with its source and in ``PARAM_RANGES`` (swept by ``sweep``). A number built on a D constant carries D.

CLI:
    python3 -m ddoengine.scoring --report leveling.json --endgame endgame.json [--role melee] [--verdict fragile] [--json]
    python3 -m ddoengine.scoring <build_ref> [--role R] [--json]      needs WP9 / WP10 merged
    python3 -m ddoengine.scoring --templates | --calibration | --sensitivity
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_PATH = ROOT / "data" / "calibration" / "role-templates.json"
DPS_SCALE_PATH = ROOT / "data" / "calibration" / "dps-scale.json"
FIXTURE_DIR = ROOT / "tests" / "engine" / "fixtures" / "r7_contracts"

SCORING_VERSION = "wp14-v1"
CRITERIA = ("K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8", "K9", "KT", "KH")
EVIDENCE_ORDER = {"E": 0, "M": 1, "C": 2, "D": 3}
VERDICTS = ("viable", "fragile", "not viable")

#: Constants of the combination. All are hypotheses [D]; ranges in PARAM_RANGES, sources in PARAM_META.
PARAMS: dict[str, float] = {
    "p": 0.5,                    # power-mean exponent
    "gate_ref": 45.0,            # survivability gate: g = min(1, s_K3 / gate_ref)
    "gate_floor": 0.5,           # S_final = S * (gate_floor + (1 - gate_floor) * g)
    "score_slope": 30.0,         # score_map: s = 70 + slope * log2(r)
    "score_par": 70.0,           # score at r = 1 (par)
    "mix_G": 0.7,                # G_r = mix_G * G + (1 - mix_G) * G_min_band (only used when the report lacks G_r)
    "w_end_dps": 0.5,            # w_end of dps roles
    "w_end_support": 0.6,        # w_end of tank and healer
    "k10_weight": 0.05,          # kit independence weight, carved proportionally from the others
    "cap_not_viable": 50.0,      # verdict "not viable"
    "cap_fragile": 75.0,         # verdict "fragile"
    "cap_dead_zone": 60.0,       # a dead zone at level 1..30
    "cap_illegal": 60.0,         # a level 1..30 flagged illegal_at_level (design 3.8 says the 3.5 cap applies; value = dead-zone cap)
    "cap_role_unlabelled": 75.0,  # tank and healer, until labelled builds exist
    "cap_level_illegal": 40.0,   # per-level cap S_final(L) of an illegal level (design 3.8), also applied to S_end
    "dead_zone": 45.0,           # a level with S_final below this is a dead level
    "dead_zone_lo_level": 1.0,
    "dead_zone_hi_level": 30.0,
    "k7_lift_only": 1.0,         # S_end keeps K7 only while it lifts the inner mean (1 = on, 0 = off)
    "k8_lift_only": 1.0,         # same for K8
}

_SRC_34 = "design 3.4 / 3.5 (published constant, no label regressed it)"
PARAM_META: dict[str, tuple[str, str]] = {
    "p": ("D", "design 3.4: power mean p = 0.5"),
    "gate_ref": ("D", "design 3.4: g = min(1, s_3 / 45)"),
    "gate_floor": ("D", "design 3.4: zero survivability halves the score"),
    "score_slope": ("D", "design 3.2: s = clamp(70 + 30 log2 r, 0, 100)"),
    "score_par": ("D", "design 3.2: r = 1 maps to 70"),
    "mix_G": ("D", "design 3.4: G_r = 0.7 G + 0.3 G_min_band"),
    "w_end_dps": ("D", "design 3.5: w_end = 0.5 for DPS roles"),
    "w_end_support": ("D", "design 3.5: w_end = 0.6 for tank and healer"),
    "k10_weight": ("D", "design 3.5: K10 kit independence weight 0.05"),
    "cap_not_viable": ("D", "design 3.5: verdict not viable caps Final at 50"),
    "cap_fragile": ("D", "design 3.5: fragile caps Final at 75"),
    "cap_dead_zone": ("D", "design 3.5: a dead zone caps Final at 60"),
    "cap_illegal": ("D", "design 3.8 refers to the 3.5 build cap; set equal to the dead-zone cap (assumption)"),
    "cap_role_unlabelled": ("D", "design WP14: tank and healer soft cap 75 until labels exist"),
    "cap_level_illegal": ("D", "design 3.8: S_final(L) capped at 40 on illegal_at_level"),
    "dead_zone": ("D", "design 3.4: dead zone threshold 45"),
    "dead_zone_lo_level": ("E", "design 3.5: dead zone counted between levels 1 and 30"),
    "k7_lift_only": ("D", "switch, same rule as the leveling side (leveling_score k7_lift_only), 2026-12-16"),
    "k8_lift_only": ("D", "switch, same rule as the leveling side (leveling_score k8_lift_only), 2026-12-16"),
    "dead_zone_hi_level": ("E", "design 3.5: dead zone counted between levels 1 and 30"),
}
PARAM_RANGES: dict[str, tuple[float, float]] = {
    "p": (0.3, 1.0), "gate_ref": (35.0, 55.0), "gate_floor": (0.3, 0.7), "score_slope": (20.0, 40.0),
    "score_par": (60.0, 80.0), "mix_G": (0.5, 0.9), "w_end_dps": (0.4, 0.7), "w_end_support": (0.4, 0.7),
    "k10_weight": (0.0, 0.10), "cap_not_viable": (40.0, 60.0), "cap_fragile": (65.0, 85.0), "cap_dead_zone": (50.0, 70.0),
    "cap_illegal": (50.0, 70.0), "cap_role_unlabelled": (65.0, 85.0), "cap_level_illegal": (30.0, 50.0),
    "dead_zone": (40.0, 50.0), "k7_lift_only": (0.0, 1.0), "k8_lift_only": (0.0, 1.0),
}

#: Trust ladder of the audit (section 5.5): T0 report only, T1 finalist ranking, T2 search objective. Raised by hand,
#: only after ``calibration_report()["validation"]`` passes F1-F4 (design WP14 "trust-rung metadata").
TRUST_RUNG = "T0"
TRUST_LADDER = {
    "T0": "report only: Final is printed beside the legacy verdict and scalar, it ranks nothing",
    "T1": "finalist ranking by final_lo (generate --rank final)",
    "T2": "search objective at screen tier",
}
TRUST_REQUIRES = {"T1": ["F1", "F2", "F3", "F4"], "T2": ["F1", "F2", "F3", "F4", "F10"]}


# --------------------------------------------------------------------------- small helpers
def _get(obj, name, default=None):
    """Attribute or key access (the contract objects are dataclasses, their JSON form is a dict)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _worst(*letters) -> str:
    ls = [x for x in letters if x in EVIDENCE_ORDER]
    return max(ls, key=EVIDENCE_ORDER.get) if ls else "D"


def _r(x, nd=3):
    return None if x is None else round(float(x), nd)


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def score_map(r, *, params: dict | None = None) -> float:
    """Ratio to par -> score 0..100 (design 3.2): ``clamp(70 + 30 log2 r, 0, 100)``; 1 -> 70, 2 -> 100, 0.5 -> 40, r <= 0 -> 0."""
    P = params or PARAMS
    if r is None or r <= 0 or math.isnan(r):
        return 0.0
    return _clamp(P["score_par"] + P["score_slope"] * math.log2(r), 0.0, 100.0)


def _criterion_score_map(params: dict | None = None):
    """The ratio -> score map that produced the criterion row scores (``leveling_par.score_map``, soft cap above par).

    Read from the loaded module (no new import edge between engine modules): rows come from ``leveling_criteria``, which
    loads ``leveling_par``. Hand-built rows without it fall back to the hard clamp ``score_map``."""
    lp = sys.modules.get(f"{__package__}.leveling_par")
    if lp is None:
        return lambda r: score_map(r, params=params)
    # Below par the two maps are the same line, so keep the swept ``params`` there; only above par do they differ.
    return lambda r: lp.score_map(r) if r is not None and r > 1.0 else score_map(r, params=params)


# --------------------------------------------------------------------------- templates
_TEMPLATES: dict | None = None


def _templates() -> dict:
    global _TEMPLATES
    if _TEMPLATES is None:
        _TEMPLATES = json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))
    return _TEMPLATES


_ROLE_ALIASES = {"dps": "melee", "support": "healer", "trap": "trapsmith", "rogue": "trapsmith"}


def normalise_role(role: str | None, default: str = "melee") -> str:
    """Template role of a role word or an engine name (``melee-twf`` -> melee, ``bow`` -> ranged, ``dc-caster`` -> caster)."""
    if not role:
        return default
    r = str(role).lower()
    tpl = _templates()["roles"]
    if r in tpl:
        return r
    if r in _ROLE_ALIASES:
        return _ROLE_ALIASES[r]
    if r.startswith("melee") or r in ("handwraps", "ki-caster"):
        return "melee"
    if r in ("bow", "crossbow", "repeater", "thrower") or r.startswith("ranged"):
        return "ranged"
    if "caster" in r or r.startswith("warlock"):
        return "caster"
    raise ValueError(f"unknown role {role!r}. Fix: use one of {', '.join(tpl)} or an engine name of damage.ENGINES")


def role_template(role: str) -> dict:
    """Template of a role: ``{"role", "weights", "w_end", "soft_cap", "evidence", "source", "version"}`` (a copy).

    ``weights`` sum to 1 and carry K1..K9 plus KT (tank only) and KH (healer only); ``w_end`` is 0.5 (dps roles) or
    0.6 (tank, healer); ``soft_cap`` is 75 for tank and healer until labelled builds exist, else None. Evidence D.
    """
    name = normalise_role(role)
    t = _templates()
    row = t["roles"][name]
    return {"role": name, "weights": dict(row["weights"]), "w_end": float(row["w_end"]), "soft_cap": row.get("soft_cap"),
            "evidence": t["evidence"], "source": t["source"], "version": t["version"], "k10_weight": float(t["k10_weight"])}


# --------------------------------------------------------------------------- the aggregator (design 3.4 on one criteria vector)
def aggregate(scores: dict, weights: dict, *, kit_independence: float | None = None, params: dict | None = None,
              illegal: bool = False) -> dict:
    """Power mean of criteria scores with the survivability gate.

    ``scores`` maps K1..KH to 0..100 (None or missing = not measured: the weight is renormalised and the key listed in
    ``missing``). K10 (kit independence, 0..1) enters with weight ``k10_weight`` carved proportionally from the others,
    scored ``100 * independence``. Returns ``{"S", "S_final", "gated", "gate", "driver", "missing", "weights_used"}``.
    ``illegal`` caps S_final at ``cap_level_illegal`` (design 3.8).
    """
    P = params or PARAMS
    p = P["p"]
    use = {k: float(w) for k, w in weights.items() if w and scores.get(k) is not None}
    missing = sorted(k for k, w in weights.items() if w and scores.get(k) is None)
    tot = sum(use.values())
    if tot <= 0:
        return {"S": None, "S_final": None, "gated": False, "gate": None, "driver": None, "missing": missing, "weights_used": {}}
    use = {k: w / tot for k, w in use.items()}
    vals = {k: _clamp(float(scores[k]), 0.0, 100.0) for k in use}
    if kit_independence is not None and P["k10_weight"] > 0:
        w10 = P["k10_weight"]
        use = {k: w * (1 - w10) for k, w in use.items()}
        use["K10"] = w10
        vals["K10"] = 100.0 * _clamp(float(kit_independence), 0.0, 1.0)
    acc = sum(w * (vals[k] / 100.0) ** p for k, w in use.items())
    S = 100.0 * acc ** (1.0 / p)
    s3 = vals.get("K3")
    g = 1.0 if s3 is None else min(1.0, s3 / P["gate_ref"])
    S_final = S * (P["gate_floor"] + (1 - P["gate_floor"]) * g)
    if illegal:
        S_final = min(S_final, P["cap_level_illegal"])
    driver = max(use, key=lambda k: use[k] * (1 - vals[k] / 100.0))
    return {"S": S, "S_final": S_final, "gated": g < 1.0, "gate": g, "driver": driver, "missing": missing, "weights_used": use}


# --------------------------------------------------------------------------- reading the contracts
def _rows_of_criteria(lc) -> dict:
    """{key: {"score", "ratio", "raw", "par", "lo", "hi", "unit", "evidence"}} from a LevelCriteria (object, or dict in the
    ``results`` form of level_criteria.json, or the ``criteria`` form of a leveling-v2 level row). None results are skipped."""
    src = _get(lc, "results")
    if src is None:
        src = _get(lc, "criteria") or {}
    out = {}
    for k, r in src.items():
        if r is None or k not in CRITERIA:
            continue
        sc = _get(r, "score")
        if sc is None:
            continue
        out[k] = {"score": float(sc), "ratio": _get(r, "ratio"), "raw": _get(r, "raw"), "par": _get(r, "par"),
                  "lo": _get(r, "lo"), "hi": _get(r, "hi"), "unit": _get(r, "unit"), "evidence": _get(r, "evidence") or "D",
                  "flags": list(_get(r, "flags") or [])}
    return out


def _ratio_bounds(row: dict) -> tuple[float, float]:
    """(ratio_lo, ratio_hi), the ratios (a goodness: higher scores more) at the raw ``lo`` and ``hi`` bounds.

    The contract gives ``raw`` with ``lo <= raw <= hi`` and ``ratio`` = raw / par (higher is better) or par / raw (lower is
    better); the orientation is read from which of the two reproduces ``ratio``. Without bounds both equal ``ratio``."""
    ratio, raw, par, lo, hi = row["ratio"], row["raw"], row["par"], row["lo"], row["hi"]
    if ratio is None or ratio <= 0:
        return (0.0, 0.0)
    if not raw or not lo or not hi or raw <= 0 or lo <= 0 or hi <= 0 or par is None or par <= 0:
        return (ratio, ratio)
    higher_better = abs(ratio - raw / par) <= abs(ratio - par / raw)
    if higher_better:
        a, b = ratio * lo / raw, ratio * hi / raw
    else:
        a, b = ratio * raw / lo, ratio * raw / hi
    return (min(a, b, ratio), max(a, b, ratio))


def dps_scale_band(engine: str | None = None, path: Path | None = None) -> dict | None:
    """Model-error band of the DPS model from ``data/calibration/dps-scale.json`` (WP8), or None when the file is absent.

    Accepted shape (read tolerantly, requested from WP8 in src#maint-notes-scoring): ``{"engines": {<engine>: {"ratio_lo": a,
    "ratio_hi": b}}, "groups": {<family>: {...}}}`` where the band multiplies the DPS-driven criteria (K1, K2) ratio.
    ``lo`` / ``hi`` are accepted as aliases. Returns ``{"lo", "hi", "key", "evidence"}`` or None (no band for this engine).
    """
    p = Path(path or DPS_SCALE_PATH)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    row = None
    key = None
    for sect in ("engines", "groups"):
        tbl = d.get(sect) or {}
        for cand in ([engine] if engine else []) + ([engine.split("-")[0]] if engine else []):
            if cand in tbl:
                row, key = tbl[cand], f"{sect}.{cand}"
                break
        if row:
            break
    if not row:
        return None
    lo, hi = row.get("ratio_lo", row.get("lo")), row.get("ratio_hi", row.get("hi"))
    if lo is None or hi is None or lo <= 0 or hi <= 0:
        return None
    lo, hi = sorted((float(lo), float(hi)))
    return {"lo": lo, "hi": hi, "key": key, "evidence": row.get("evidence", d.get("evidence", "D"))}


def endgame_interval(rows: dict, weights: dict, *, kit_independence=None, params=None, band: dict | None = None,
                     illegal=False) -> tuple[float | None, float | None]:
    """(S_end_lo, S_end_hi): the aggregator with every criterion at its pessimistic / optimistic ratio.

    The ratio bounds come from the criterion ``lo`` / ``hi`` (WP9) and, for the DPS-driven criteria K1 and K2, the
    model-error band of ``dps_scale_band`` multiplies the ratio (min and max with the criterion's own bounds)."""
    P = params or PARAMS
    smap = _criterion_score_map(P)  # same map as the row scores, so lo <= score <= hi holds above par too
    lo_s, hi_s = {}, {}
    for k, row in rows.items():
        rl, rh = _ratio_bounds(row)
        if band and k in ("K1", "K2") and row["ratio"]:
            rl, rh = min(rl, row["ratio"] * band["lo"]), max(rh, row["ratio"] * band["hi"])
        lo_s[k], hi_s[k] = smap(rl), smap(rh)
        # the band can only widen, never push the score through the reported one
        lo_s[k], hi_s[k] = min(lo_s[k], row["score"]), max(hi_s[k], row["score"])
    a = aggregate(lo_s, weights, kit_independence=kit_independence, params=P, illegal=illegal)
    b = aggregate(hi_s, weights, kit_independence=kit_independence, params=P, illegal=illegal)
    return a["S_final"], b["S_final"]


# --------------------------------------------------------------------------- the leveling side
def _report_dict(report) -> dict | None:
    if report is None:
        return None
    if isinstance(report, dict):
        return report
    if hasattr(report, "to_dict"):
        return report.to_dict()
    raise TypeError(f"report must be a LevelingReport or its dict. Fix: pass leveling_score.score_levels(...) output, got {type(report)}")


def _classify_levels(d: dict, P: dict, lo_l: int, hi_l: int, dead: list, illegal: list, soft_illegal: list) -> None:
    """Fill ``dead`` / ``illegal`` / ``soft_illegal`` (in place) from the per-level rows of a leveling report dict."""
    for row in d.get("levels") or []:
        L = row.get("level")
        if L is None or not (lo_l <= L <= hi_l):
            continue
        sf = row.get("S_final", row.get("S"))
        if sf is not None and sf < P["dead_zone"]:
            dead.append(L)
        for f in row.get("flags") or []:
            if str(f).startswith("illegal_at_level"):
                (soft_illegal if "soft" in str(f) else illegal).append(L)
                break


def _fallback_dead_zones(d: dict, lo_l: int, hi_l: int, dead: list, illegal: list) -> None:
    """Without per-level rows: the report's own dead-zone list and flags (``dead`` / ``illegal`` filled in place)."""
    for z in d.get("dead_zones") or []:
        lv = _get(z, "levels") or ()
        if lv:
            a, b = int(lv[0]), int(lv[-1])
            if b >= lo_l and a <= hi_l:
                dead.extend(range(max(a, lo_l), min(b, hi_l) + 1))
    if any(str(f).startswith("illegal_at_level") and "soft" not in str(f) for f in d.get("flags") or []):
        illegal.append(-1)


def leveling_terms(report, params: dict | None = None) -> dict:
    """G_r, its interval, the dead levels in 1..30, the illegal levels and the report evidence, from a LevelingReport."""
    P = params or PARAMS
    d = _report_dict(report)
    G = d.get("G")
    Gmin = d.get("G_min_band")
    G_r = d.get("G_r")
    flags = []
    if G_r is None and G is not None:
        G_r = P["mix_G"] * G + (1 - P["mix_G"]) * (Gmin if Gmin is not None else G)
        flags.append("G_r_recomputed")
    itv = d.get("interval") or {}
    if G is not None and itv.get("G_lo") is not None and itv.get("G_hi") is not None:
        # G_r moves by at least the shift of G: the band minimum is unknown at the bounds, so the full shift is used (conservative)
        G_r_lo, G_r_hi = G_r - (G - itv["G_lo"]), G_r + (itv["G_hi"] - G)
    else:
        G_r_lo = G_r_hi = G_r
        flags.append("leveling_interval_missing")
    lo_l, hi_l = int(P["dead_zone_lo_level"]), int(P["dead_zone_hi_level"])
    dead, illegal, soft_illegal = [], [], []
    _classify_levels(d, P, lo_l, hi_l, dead, illegal, soft_illegal)
    if not d.get("levels"):  # no per-level rows: rely on the report's own dead-zone list
        _fallback_dead_zones(d, lo_l, hi_l, dead, illegal)
    return {"G": G, "G_r": G_r, "G_r_lo": G_r_lo, "G_r_hi": G_r_hi, "dead_levels": sorted(set(dead)),
            "illegal_levels": sorted(set(illegal)), "evidence": d.get("evidence") or "D", "flags": flags,
            "par_version": d.get("par_version"), "version": d.get("version"), "role": d.get("role"),
            "report_flags": list(d.get("flags") or [])}


# --------------------------------------------------------------------------- gates and caps
def caps(*, verdict: str | None, dead_levels, illegal_levels, role: str, params: dict | None = None,
         soft_cap: float | None = None) -> list[dict]:
    """The caps of 3.5 / 3.8 in their fixed order, each ``{"gate", "cap", "triggered", "reason"}``.

    Order: illegal_at_level, dead_zone, verdict (not viable / fragile), role_unlabelled. Final is the minimum of the
    triggered caps (the order is the printing order, the binding cap is the smallest). Evidence D."""
    P = params or PARAMS
    out = []
    ill = list(illegal_levels or [])
    out.append({"gate": "illegal_at_level", "cap": P["cap_illegal"], "triggered": bool(ill),
                "reason": (f"illegal at level(s) {[x for x in ill if x > 0][:6] or 'in 1..30'}: prerequisites unmet when the character is "
                           "at that level") if ill else "no illegal level in 1..30"})
    dz = list(dead_levels or [])
    out.append({"gate": "dead_zone", "cap": P["cap_dead_zone"], "triggered": bool(dz),
                "reason": (f"{len(dz)} level(s) below {P['dead_zone']:g} in 1..30: {dz[:8]}") if dz else "no dead level in 1..30"})
    v = (verdict or "").replace("_", " ").lower() or None
    if v is not None and v not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}. Fix: use one of {VERDICTS}")
    out.append({"gate": "verdict_not_viable", "cap": P["cap_not_viable"], "triggered": v == "not viable",
                "reason": "legacy verdict is not viable" if v == "not viable" else "verdict is not 'not viable'"})
    out.append({"gate": "verdict_fragile", "cap": P["cap_fragile"], "triggered": v == "fragile",
                "reason": "legacy verdict is fragile" if v == "fragile" else "verdict is not 'fragile'"})
    sc = soft_cap if soft_cap is not None else None
    out.append({"gate": "role_unlabelled", "cap": float(P["cap_role_unlabelled"]),  # the template soft_cap only triggers the gate; the parameter owns the value
                "triggered": sc is not None,
                "reason": (f"role {role}: no labelled build yet, soft cap {float(P['cap_role_unlabelled']):g} (F3 has no data)") if sc is not None else "role has labels or is dps"})
    return out


def apply_caps(value: float | None, gates: list[dict]) -> float | None:
    if value is None:
        return None
    c = [g["cap"] for g in gates if g["triggered"]]
    return min([value] + c)


# --------------------------------------------------------------------------- the final score
@dataclass
class FinalScore:
    final: float | None
    final_lo: float | None
    final_hi: float | None
    G_r: float | None
    S_end: float | None
    gates: list = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    role: str = "melee"
    w_end: float = 0.5
    uncapped: float | None = None
    G_r_interval: tuple = (None, None)
    S_end_interval: tuple = (None, None)
    binding_cap: dict | None = None
    flags: list = field(default_factory=list)
    trust: dict = field(default_factory=dict)
    versions: dict = field(default_factory=dict)
    terms: dict = field(default_factory=dict)
    rank: int | None = None

    def to_dict(self) -> dict:
        """JSON-safe form, schema ``final-v1``."""
        return {
            "schema": "final-v1", "role": self.role, "w_end": self.w_end,
            "final": _r(self.final), "final_lo": _r(self.final_lo), "final_hi": _r(self.final_hi), "uncapped": _r(self.uncapped),
            "G_r": _r(self.G_r), "G_r_interval": [_r(x) for x in self.G_r_interval],
            "S_end": _r(self.S_end), "S_end_interval": [_r(x) for x in self.S_end_interval],
            "gates": [dict(g, cap=_r(g["cap"], 1)) for g in self.gates], "binding_cap": self.binding_cap,
            "evidence": dict(self.evidence), "flags": list(self.flags), "trust": dict(self.trust),
            "versions": dict(self.versions), "terms": self.terms, "rank": self.rank,
        }


def _legacy_verdict(build, scenario="P_reaper"):
    """Verdict string of ``score.score`` for a Build (the only legacy dependency, imported lazily)."""
    from . import score as score_mod
    res = score_mod.score(build, (scenario,))
    return res["scenarios"][scenario]["verdict"]["verdict"]


def _levels_from_build(build, role, **kw):
    from . import leveling_score
    kw.setdefault("difficulty", leveling_score.LEVELING_DIFFICULTY)      # owner, 2026-12-23: the leveling side is read at Reaper 1, not hard
    return leveling_score.score_levels(build, role=role, **kw)


def _endgame_from_build(build, role):
    from . import leveling_criteria, score as score_mod
    # the stance trials of the endgame pass repeat the same stats.compute calls: share them in one memo scope. ``score`` already imports ``damage``,
    # so reaching the memo through it adds no import edge (import-graph ratchet)
    with score_mod.damage.stance_memo():
        return leveling_criteria.evaluate_endgame(build, difficulty="R6", role=role)


def _final_weight(tpl: dict, P: dict, w_end: float | None) -> float:
    """Endgame weight ``w``: PARAMS default per role, an edited template wins, then an explicit ``w_end`` (validated)."""
    w = P["w_end_support"] if tpl["role"] in ("tank", "healer") else P["w_end_dps"]
    if tpl["w_end"] != (0.6 if tpl["role"] in ("tank", "healer") else 0.5):
        w = tpl["w_end"]  # a edited template wins over the default PARAMS
    if w_end is not None:
        w = float(w_end)
        if not 0.0 <= w <= 1.0:
            raise ValueError(f"w_end must be in [0, 1], got {w_end}. Fix: pass a weight between 0 and 1")
    return w


#: Criterion flags meaning "par by absence": the criterion does not apply to the build, so its score is a placeholder at par [D] same rule as the
#: leveling side (``leveling_score`` drop_na, audit LV-05 / LV-08), 2026-12-16. Kept as a local tuple: no new import between engine modules.
_PAR_BY_ABSENCE = ("resource_free", "no_cc_source", "par_by_absence", "no_source")


def _lift_only_drops(live: dict, wts: dict, P: dict, role: str | None = None) -> list:
    """Sorted keys among K7 / K8 (each behind its ``k7_lift_only`` / ``k8_lift_only`` switch) to leave out of S_end, same rule as
    ``leveling_score._lift_only_drops``: of the four subsets the one with the highest inner power mean wins (K10 excluded, renormalised weights, 1e-9
    tolerance), so S_end = max(with, without) never falls when K7 or K8 rises. A trapsmith keeps K8 (the role weight is the point of the role, as on
    the leveling side). A local copy: no new import between engine modules."""
    cand = [k for k in ("K7", "K8") if k in live and P.get(f"{k.lower()}_lift_only") and not (k == "K8" and role == "trapsmith")]
    if not cand or len(live) < 2:
        return []
    best, drops = None, []
    for mask in range(1 << len(cand)):
        out = [k for i, k in enumerate(cand) if mask >> i & 1]
        keep = {k: v["score"] for k, v in live.items() if k not in out}
        if not keep:
            continue
        m = aggregate(keep, wts, params=P)["S"]
        if m is not None and (best is None or m > best + 1e-9):
            best, drops = m, out
    return sorted(drops)


def _live_rows(rows: dict, wts: dict, P: dict, flags: list, role: str | None = None) -> dict:
    """``rows`` without the not-applicable criteria and the lift-only K7, as ``leveling_score.level_score`` does for a level (K3 is never dropped).

    Not-applicable = a ``_PAR_BY_ABSENCE`` flag (kept when it would empty the vector). K7 (with or without a source) and K8 stay only while
    they lift the power mean of the other live criteria (``_lift_only_drops``). Appends ``S_end:criterion_na:...`` / ``S_end:K7:lift_only`` / ``S_end:K8:lift_only``."""
    keep = ("K3", "K8") if role == "trapsmith" else ("K3",)      # a trapsmith keeps K8 even without trap skills (engine loop 139, as leveling_score)
    na = sorted(k for k, v in rows.items() if k not in keep and any(f in _PAR_BY_ABSENCE for f in v.get("flags") or []))
    if not na or len(na) >= len(rows):
        na = []
    live = {k: v for k, v in rows.items() if k not in na}
    if na:
        flags.append("S_end:criterion_na:" + ",".join(na))
    for k in _lift_only_drops(live, wts, P, role):
        live = {kk: v for kk, v in live.items() if kk != k}
        flags.append(f"S_end:{k}:lift_only")
    return live


def _endgame_side(rows, wts, endgame, engine, dps_scale_path, kit_independence, P, flags, role=None):
    """S_end side of the blend: ``(S_end, S_lo, S_hi, agg, band)``; appends its flags to ``flags``."""
    S_end = S_lo = S_hi = None
    agg = None
    end_ill = False
    band = dps_scale_band(engine or _get(endgame, "engine"), dps_scale_path) if rows else None
    if rows:
        live = _live_rows(rows, wts, P, flags, role)
        wts = {k: w for k, w in wts.items() if k not in rows or k in live}    # a dropped criterion is not applicable, not missing
        rows = live
        end_ill = any(str(f).startswith("illegal_at_level") for f in (_get(endgame, "flags") or []))
        agg = aggregate({k: v["score"] for k, v in rows.items()}, wts, kit_independence=kit_independence, params=P, illegal=end_ill)
        S_end = agg["S_final"]
        S_lo, S_hi = endgame_interval(rows, wts, kit_independence=kit_independence, params=P, band=band, illegal=end_ill)
        if S_lo is not None:
            S_lo, S_hi = min(S_lo, S_end), max(S_hi, S_end)
        if band:
            flags.append("model_error_band_applied")
        else:
            flags.append("dps_scale_absent" if not Path(dps_scale_path or DPS_SCALE_PATH).exists() else "dps_scale_no_band")
        for m in agg["missing"]:
            if f"criterion_missing:{m}" not in flags:
                flags.append(f"criterion_missing:{m}")
    return S_end, S_lo, S_hi, agg, band


def _blend_sides(G_r, G_lo, G_hi, S_end, S_lo, S_hi, w, flags):
    """Blend of the leveling and endgame sides: ``(raw, raw_lo, raw_hi)``; one side alone carries the whole weight."""
    if G_r is not None and S_end is not None:
        raw = (1 - w) * G_r + w * S_end
        raw_lo = (1 - w) * G_lo + w * S_lo
        raw_hi = (1 - w) * G_hi + w * S_hi
    elif G_r is not None or S_end is not None:
        flags.append("partial_final")
        raw, raw_lo, raw_hi = (G_r, G_lo, G_hi) if G_r is not None else (S_end, S_lo, S_hi)
    else:
        raw = raw_lo = raw_hi = None
        flags.append("final_unavailable")
    return raw, raw_lo, raw_hi


def _final_evidence(tpl, lv, rows, band) -> dict:
    ev_w = _worst(tpl["evidence"], "D")  # all weights and caps are D
    evidence = {"weights": ev_w, "caps": "D", "w_end": "D", "G_r": (lv or {}).get("evidence", "D"),
                "S_end": _worst(*[r["evidence"] for r in rows.values()]) if rows else "D"}
    evidence["overall"] = _worst(*evidence.values())
    if band:
        evidence["model_error_band"] = band["evidence"]
    return evidence


def _final_terms(rows, agg, lv, verdict, band) -> dict:
    return {"criteria": {k: {"score": _r(v["score"], 2), "ratio": _r(v["ratio"], 4)} for k, v in rows.items()},
            "weights": {k: _r(x, 4) for k, x in (agg["weights_used"] if agg else {}).items()},
            "S_end_driver": agg["driver"] if agg else None, "S_end_gated": bool(agg and agg["gated"]),
            "dead_levels": (lv or {}).get("dead_levels", []), "verdict": verdict,
            "model_error_band": band}


def _trust_block() -> dict:
    return {"rung": TRUST_RUNG, "meaning": TRUST_LADDER[TRUST_RUNG], "next": None if TRUST_RUNG == "T2" else
            {"rung": "T%d" % (int(TRUST_RUNG[1]) + 1), "requires": TRUST_REQUIRES.get("T%d" % (int(TRUST_RUNG[1]) + 1))}}


def _final_rows(endgame, wts: dict, flags: list) -> dict:
    """Endgame criteria rows (``{}`` without endgame); flags the KT / KH criteria the role weights but the endgame lacks."""
    if endgame is None:
        return {}
    rows = _rows_of_criteria(endgame)
    for k in ("KT", "KH"):
        if wts.get(k) and k not in rows:
            flags.append(f"criterion_missing:{k}")
    return rows


def _resolve_verdict(verdict, build, flags: list):
    """Legacy verdict string, computed from ``build`` when absent; a failure only adds a flag (the gate is skipped)."""
    if verdict is None and build is not None:
        try:
            verdict = _legacy_verdict(build)
        except Exception as e:  # noqa: BLE001 - the legacy verdict is a gate input, never a reason to fail the score
            flags.append(f"verdict_unavailable:{type(e).__name__}")
    return verdict


def _gate_flags(raw, binding, lv, verdict, flags: list) -> None:
    if binding and raw is not None and raw > binding["cap"]:
        flags.append("final_gated")
    if lv and lv["dead_levels"]:
        flags.append("leveling_dead_zone")
    if verdict is None:
        flags.append("no_verdict")


def final_score(build=None, *, role: str | None = None, report=None, endgame=None, w_end: float | None = None,
                verdict: str | None = None, kit_independence: float | None = None, engine: str | None = None,
                params: dict | None = None, dps_scale_path=None) -> FinalScore:
    """Final score of a build: ``(1 - w_end) * G_r + w_end * S_end`` with caps, intervals and evidence.

    ``report`` (LevelingReport / leveling-v2 dict) and ``endgame`` (LevelCriteria / dict) are computed from ``build`` through
    WP10 / WP9 when absent. ``role`` defaults to the report's, then the endgame's, then melee. ``verdict`` is the legacy
    ``score.verdict`` string; None computes it from ``build`` when a build is given, else no verdict gate. ``w_end`` defaults
    to the role template (0.5 dps, 0.6 tank / healer). ``kit_independence`` (0..1, objectives O3) adds K10 to S_end.
    When one side is unavailable the other carries the whole weight, flag ``partial_final``, and the caps still apply.
    Deterministic and JSON-safe (``to_dict``); evidence D wherever a D constant (all of PARAMS, role weights) is involved.
    """
    P = dict(PARAMS, **(params or {}))
    flags: list[str] = []
    if report is None and build is not None:
        report = _levels_from_build(build, role)
    if endgame is None and build is not None:
        endgame = _endgame_from_build(build, role)
    if build is None and report is None and endgame is None:
        raise ValueError("final_score needs a build, a report or an endgame. Fix: pass at least one of them")
    lv = leveling_terms(report, P) if report is not None else None
    r_role = role or (lv or {}).get("role") or _get(endgame, "role") or "melee"
    tpl = role_template(r_role)
    wts = dict(tpl["weights"])
    rows = _final_rows(endgame, wts, flags)
    w = _final_weight(tpl, P, w_end)
    if lv is None:
        flags.append("leveling_unavailable")
    if not rows:
        flags.append("endgame_unavailable")
    S_end, S_lo, S_hi, agg, band = _endgame_side(rows, wts, endgame, engine, dps_scale_path, kit_independence, P, flags, tpl["role"])
    G_r, G_lo, G_hi = (lv["G_r"], lv["G_r_lo"], lv["G_r_hi"]) if lv else (None, None, None)
    flags += (lv or {}).get("flags", [])
    raw, raw_lo, raw_hi = _blend_sides(G_r, G_lo, G_hi, S_end, S_lo, S_hi, w, flags)
    # gates
    verdict = _resolve_verdict(verdict, build, flags)
    gates = caps(verdict=verdict, dead_levels=(lv or {}).get("dead_levels"), illegal_levels=(lv or {}).get("illegal_levels"),
                 role=tpl["role"], params=P, soft_cap=tpl["soft_cap"])
    final, f_lo, f_hi = apply_caps(raw, gates), apply_caps(raw_lo, gates), apply_caps(raw_hi, gates)
    trig = [g for g in gates if g["triggered"]]
    binding = min(trig, key=lambda g: g["cap"]) if trig else None
    _gate_flags(raw, binding, lv, verdict, flags)
    evidence = _final_evidence(tpl, lv, rows, band)
    versions = {"scoring": SCORING_VERSION, "role_templates": tpl["version"],
                "par_version": (lv or {}).get("par_version"), "leveling": (lv or {}).get("version"),
                "dps_scale": bool(band)}
    terms = _final_terms(rows, agg, lv, verdict, band)
    trust = _trust_block()
    return FinalScore(final=final, final_lo=f_lo, final_hi=f_hi, G_r=G_r, S_end=S_end, gates=gates, evidence=evidence,
                      role=tpl["role"], w_end=w, uncapped=raw, G_r_interval=(G_lo, G_hi), S_end_interval=(S_lo, S_hi),
                      binding_cap=binding, flags=list(dict.fromkeys(flags)), trust=trust, versions=versions, terms=terms)


def rank_final(builds, **kw) -> list[FinalScore]:
    """Final scores of many builds, best first by ``final_lo`` (ties by ``final``, then input order). Unscored last.

    Each item is a build, or a dict of ``final_score`` keyword arguments (``{"build": ..., "report": ..., "endgame": ...,
    "role": ...}``) merged over ``kw``. ``rank`` (1-based) is set on the results, and ``terms["index"]`` is the input index."""
    results = []
    for i, b in enumerate(builds):
        args = dict(kw)
        if isinstance(b, dict):
            args.update(b)
        else:
            args["build"] = b
        fs = final_score(**args)
        fs.terms = dict(fs.terms, index=i)
        results.append(fs)
    results.sort(key=lambda f: (f.final_lo is None, -(f.final_lo if f.final_lo is not None else 0.0),
                                -(f.final if f.final is not None else 0.0), f.terms["index"]))
    for n, f in enumerate(results, 1):
        f.rank = n
    return results


# --------------------------------------------------------------------------- sensitivity
def sweep(report, endgame, *, role=None, verdict=None, n: int = 3) -> dict:
    """Final of one build with each PARAMS entry moved over its PARAM_RANGES (others at default): {param: [(value, final)]}."""
    out = {}
    for name, (lo, hi) in PARAM_RANGES.items():
        vals = [lo + (hi - lo) * i / (n - 1) for i in range(n)]
        row = []
        for v in vals:
            fs = final_score(report=report, endgame=endgame, role=role, verdict=verdict, params={name: v})
            row.append((round(v, 4), _r(fs.final)))
        out[name] = row
    return out


# --------------------------------------------------------------------------- calibration report
def _auc(pos, neg) -> float | None:
    """Rank AUC (probability a positive outscores a negative, ties count half)."""
    if not pos or not neg:
        return None
    w = sum((p > q) + 0.5 * (p == q) for p in pos for q in neg)
    return w / (len(pos) * len(neg))


def _load_fixture(name):
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _fixture_arithmetic(a: dict) -> float | None:
    """Reproduction of 3.4 on the melee fixtures; fills ``a`` and returns the max abs error (None when unavailable)."""
    try:
        rep = _load_fixture("leveling_report")
        w = role_template("melee")["weights"]
        err = 0.0
        for lv in rep["levels"]:
            ag = aggregate({k: c["score"] for k, c in lv["criteria"].items()}, w)
            err = max(err, abs(ag["S_final"] - lv["S_final"]), abs(ag["S"] - lv["S"]))
        a["fixture_max_abs_error"] = round(err, 4)
        fs = final_score(report=rep, endgame=_load_fixture("level_criteria"), role="melee", verdict="viable")
        a["fixture_final"] = fs.to_dict()["final"]
        a["fixture_interval_ordered"] = bool(fs.final_lo <= fs.final <= fs.final_hi)
        a["fixture_binding_cap"] = fs.binding_cap["gate"] if fs.binding_cap else None
    except (OSError, ValueError, KeyError) as e:
        a["fixture_error"] = f"{type(e).__name__}: {e}"
        err = None
    return err


def _gate_max_s_final() -> dict:
    """Best S_final per role with s_K3 = 34.9 and every other criterion at 100."""
    gate_max = {}
    for r in _templates()["roles"]:
        w = role_template(r)["weights"]
        sc = {k: 100.0 for k, x in w.items() if x}
        sc["K3"] = 34.9
        gate_max[r] = round(aggregate(sc, w)["S_final"], 2)
    return gate_max


def _validation_f1(v: dict, scores, labels) -> None:
    """Validation F1 (rank AUC of ``final_lo`` on the TEST split vs the endgame labels) into ``v``."""
    unavailable = "needs WP9 / WP10 merged (final scores of the KB builds)"
    if scores:
        try:
            from . import score as score_mod
            lab = labels or score_mod.load_viability_labels()
            pos, neg = [], []
            for bid, s in scores.items():
                e = lab.get(bid)
                if e is None or e.get("endgame") is None or s is None:
                    continue
                if score_mod.split_of(bid) != "test":
                    continue
                (pos if e["endgame"] else neg).append(s)
            auc = _auc(pos, neg)
            v["F1"] = {"status": "measured" if auc is not None else "underpowered", "auc_test": _r(auc), "n_pos": len(pos),
                       "n_neg": len(neg), "target": 0.85, "pass": bool(auc is not None and auc >= 0.85 and len(pos) + len(neg) >= 10)}
        except (OSError, ValueError, KeyError) as e:
            v["F1"] = {"status": "unavailable", "reason": f"{type(e).__name__}: {e}"}
    else:
        v["F1"] = {"status": "unavailable", "reason": unavailable}


def calibration_report(*, scores: dict | None = None, labels: dict | None = None) -> dict:
    """Checks that need no producer package, and the status of the validation F1-F6 of the audit.

    ``arithmetic``: score_map fixed points, weights sum per role, reproduction of the WP0 leveling fixture, the maximum
    S_final reachable with s_K3 < 35 (design 3.4 gate: not the audit's cap of 50), interval ordering and caps on the fixtures.
    ``validation``: F1 (rank AUC of ``final_lo`` on the TEST split vs the endgame labels) and F2..F6 are computed only
    when ``scores`` (``{build_id: final_lo}``, from WP9 / WP10 once merged) and the label file exist; otherwise
    ``status = "unavailable"`` with the reason. ``eligible_rung`` is the highest trust rung whose required checks pass.
    """
    out: dict = {"version": SCORING_VERSION, "rung": TRUST_RUNG, "arithmetic": {}, "validation": {}}
    a = out["arithmetic"]
    a["score_map_fixed_points"] = {"1": score_map(1), "2": score_map(2), "0.5": score_map(0.5), "0": score_map(0), "4": score_map(4)}
    a["weights_sum"] = {r: round(sum(role_template(r)["weights"].values()), 9) for r in _templates()["roles"]}
    ok_sum = all(abs(v - 1) < 1e-9 for v in a["weights_sum"].values())
    err = _fixture_arithmetic(a)
    gate_max = _gate_max_s_final()
    a["max_S_final_with_K3_below_35"] = gate_max
    sc0 = {k: 100.0 for k, x in role_template("melee")["weights"].items() if x}
    full = aggregate(sc0, role_template("melee")["weights"])["S_final"]
    sc0["K3"] = 0.0
    a["zero_survivability_ratio"] = round(aggregate(sc0, role_template("melee")["weights"])["S_final"] / full, 4)
    a["pass"] = bool(ok_sum and err is not None and err < 0.01 and a.get("fixture_interval_ordered"))
    # validation
    v = out["validation"]
    _validation_f1(v, scores, labels)
    for k, why in (("F2", "negative control needs random legal builds scored by WP9 / WP10"),
                   ("F3", "tank / healer pairs need KT / KH from WP9 (3 healers, 5 tanks labelled)"),
                   ("F4", "Spearman of S_end vs the 23 Reaper claims needs S_end of the KB builds")):
        v[k] = {"status": "unavailable", "reason": why}
    v["F5"] = {"status": "superseded", "reason": "design 3.4 gate halves S instead of capping at 50; see arithmetic.max_S_final_with_K3_below_35",
               "measured": gate_max}
    band_present = DPS_SCALE_PATH.exists()
    v["F6"] = {"status": "unavailable", "reason": ("data/calibration/dps-scale.json (WP8) is absent" if not band_present
                                                   else "needs per-parse K1 implied values from WP8")}
    passed = {k for k, x in v.items() if x.get("pass")}
    out["eligible_rung"] = "T2" if set(TRUST_REQUIRES["T2"]) <= passed else "T1" if set(TRUST_REQUIRES["T1"]) <= passed else "T0"
    return out


# --------------------------------------------------------------------------- text and CLI
def render_text(fs: FinalScore) -> str:
    d = fs.to_dict()
    lines = [f"Final {d['final']} [{d['final_lo']} .. {d['final_hi']}]  role {fs.role}  w_end {fs.w_end}  evidence {fs.evidence.get('overall')}",
             f"  G_r {d['G_r']}  S_end {d['S_end']}  uncapped {d['uncapped']}  trust {fs.trust.get('rung')} ({fs.trust.get('meaning')})"]
    for g in fs.gates:
        if g["triggered"]:
            lines.append(f"  gate {g['gate']}: cap {g['cap']:g}: {g['reason']}")
    if fs.flags:
        lines.append("  flags: " + ", ".join(fs.flags))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m ddoengine.scoring", description=__doc__.split("\n")[0])
    ap.add_argument("build", nargs="?", help="build reference (needs WP9 / WP10), or use --report / --endgame")
    ap.add_argument("--report", help="leveling-v2 JSON (LevelingReport.to_dict)")
    ap.add_argument("--endgame", help="LevelCriteria JSON (level_criteria form)")
    ap.add_argument("--role")
    ap.add_argument("--verdict", choices=VERDICTS)
    ap.add_argument("--w-end", type=float, dest="w_end")
    ap.add_argument("--kit-independence", type=float, dest="kit")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--templates", action="store_true", help="print the role templates")
    ap.add_argument("--calibration", action="store_true", help="print calibration_report()")
    ap.add_argument("--sensitivity", action="store_true", help="Final over each PARAM_RANGES (needs --report and --endgame)")
    a = ap.parse_args(argv)
    try:
        if a.templates:
            print(json.dumps({r: role_template(r) for r in _templates()["roles"]}, indent=1))
            return 0
        if a.calibration:
            print(json.dumps(calibration_report(), indent=1))
            return 0
        report = json.loads(Path(a.report).read_text(encoding="utf-8")) if a.report else None
        endgame = json.loads(Path(a.endgame).read_text(encoding="utf-8")) if a.endgame else None
        build = None
        if a.build:
            from . import buildmodel
            build = buildmodel.load(a.build)
        if a.sensitivity:
            if report is None or endgame is None:
                raise ValueError("--sensitivity needs --report and --endgame. Fix: pass both JSON files")
            print(json.dumps(sweep(report, endgame, role=a.role, verdict=a.verdict), indent=1))
            return 0
        fs = final_score(build, role=a.role, report=report, endgame=endgame, w_end=a.w_end, verdict=a.verdict,
                         kit_independence=a.kit)
    except (ValueError, RuntimeError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(fs.to_dict(), indent=1) if a.json else render_text(fs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
