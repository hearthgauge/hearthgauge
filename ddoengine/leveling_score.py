"""Leveling v2: per-level score, gate, global average, detections and the CLI (round 7 WP10; design section 3.3 to 3.8).

The criteria themselves (K1..K9, KT, KH) come from ``leveling_criteria`` (WP9); this module only aggregates them. Everything that decides a number
is a named entry of :data:`PARAMS` (evidence letter and source in :data:`PARAM_META`, sweep range in :data:`PARAM_RANGES`), nothing is a free
literal and nothing is fitted to a claim (rule 1.4): ``python3 -m ddoengine.leveling_score --sensitivity`` sweeps each parameter across its range.

Public API (design 5.3.1)::

    ROLE_WEIGHTS, TIER_WEIGHTS, PARAMS, PARAM_RANGES
    level_score(lc, role=None, *, params=None) -> LevelScore
    score_levels(build, *, role=None, difficulty="hard", gear="cannith", life="first", levels=None, full=False, order=None, scenario=None,
                 engine=None, evaluator=None, milestones=None, params=None, reach=False, with_delta=False) -> LevelingReport
    band_mean(scores, band) -> float          # shared with gearsets (design 4.1)
    final_score(report, end_lc, *, role, verdict=None, k10=None) -> dict       # 3.5: Final = (1 - w_end) G_r + w_end S_end
    sensitivity(criteria_sets, roles=None) -> dict                             # 3.4: Spearman >= 0.9 per parameter

``lc`` (a LevelCriteria) is read through attributes or dict keys, so the shared WP0 fixtures (``tests/engine/fixtures/r7_contracts``) and the
WP9 dataclasses are interchangeable. Pure functions have no engine import; the engine is only reached through ``evaluator`` (default:
``leveling_criteria.evaluate_level``).

CLI::

    python3 -m ddoengine.leveling_score <build_ref> [--role R] [--difficulty hard] [--gear cannith|kit|own|none] [--full] [--levels 1,3,5]
                                        [--json] [--compare REF2] [--reach] [--life first|tr|seed]
    python3 -m ddoengine.leveling_score --sensitivity [--builds a,b] [--workers N]

Docs and errors follow the repository convention (errors end with a ``Fix:`` line); deterministic, no network, stdlib only.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Callable

from . import leveling_criteria as ls_mod

LEVEL_CAP = 36                       # [E] Update 81.4; same value as leveling_snapshot.SNAPSHOT_LEVELS (checked by a test)
CRITERIA = ("K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8", "K9", "KT", "KH")
#: criteria where a lower raw value is better (3.2: the ratio is par / X); every other criterion is higher-is-better
LOWER_IS_BETTER = frozenset({"K1", "K2", "K4"})
CHECKPOINTS = (1, 3, 5, 7, 9, 12, 15, 18, 20, 24, 28, 30, 32, 34, 36)        # [D] design 3.1 (15 base checkpoints)
BANDS = ((1, 4), (5, 9), (10, 14), (15, 19), (20, 20), (21, 27), (28, 31), (32, 36))   # [D] gear bands of design 3.4 / 4.1
DIFFICULTIES = ("casual", "normal", "hard", "elite")
#: The difficulty at which every published or optimised solo-leveling figure is read (owner, 2026-12-23: Reaper 1 at least, never Hard or Elite).
#: ONE constant: the service report, the library, the rankings (``ddoeval leveling``), the generator objective (``scoring.final_score``), its leveling
#: sidecar, the agent tool and the derived default of ``leveling.LevelingSpec`` read it. The ``hard`` option stays available through the
#: ``difficulty`` argument of ``score_levels`` (whose own default is still ``hard``: the monster-table reference and the par fits).
LEVELING_DIFFICULTY = "R1"
SCHEMA = "leveling-v2"
VERSION = "v2-wp10-1"
RANK_SENSITIVE_MIN_RHO = 0.9         # [D] design 3.4: Spearman of the G ranking across each parameter range
#: flags of a criterion that mean "no source, exactly par": the interval is not widened (K6 resource-free, K9 without a CC source)
_PAR_BY_ABSENCE = ("resource_free", "no_cc_source", "par_by_absence", "no_source")

# --------------------------------------------------------------------------- weights (3.3)
#: Role weights (design 3.3, evidence D, regressed only when >= 40 label pairs exist). KT non-zero only for ``tank``, KH only for ``healer``;
#: K9 is .05 everywhere until ``data/leveling/cc-sources.json`` exists and is flagged D.
ROLE_WEIGHTS: dict = {
    "melee":     {"K1": .28, "K2": .15, "K3": .22, "K4": .08, "K5": .07, "K6": .05, "K7": .05, "K8": .05, "K9": .05, "KT": 0.0, "KH": 0.0},
    "ranged":    {"K1": .30, "K2": .13, "K3": .17, "K4": .08, "K5": .07, "K6": .07, "K7": .06, "K8": .07, "K9": .05, "KT": 0.0, "KH": 0.0},
    "caster":    {"K1": .23, "K2": .26, "K3": .13, "K4": .08, "K5": .03, "K6": .12, "K7": .05, "K8": .05, "K9": .05, "KT": 0.0, "KH": 0.0},
    "tank":      {"K1": .08, "K2": .12, "K3": .27, "K4": .12, "K5": .10, "K6": .03, "K7": .05, "K8": .03, "K9": .05, "KT": .15, "KH": 0.0},
    "healer":    {"K1": .06, "K2": .08, "K3": .18, "K4": .10, "K5": .12, "K6": .10, "K7": .04, "K8": .04, "K9": .05, "KT": 0.0, "KH": .23},
    "trapsmith": {"K1": .15, "K2": .10, "K3": .12, "K4": .08, "K5": .05, "K6": .05, "K7": .10, "K8": .30, "K9": .05, "KT": 0.0, "KH": 0.0},
}
ROLES = tuple(ROLE_WEIGHTS)
#: ``damage.ENGINES`` family -> default role (overridable by ``--role``). ``handwraps`` is a melee engine, ki-caster a caster one.
ENGINE_ROLE = {"melee-twf": "melee", "melee-swf": "melee", "melee-thf": "melee", "melee-snb": "melee", "handwraps": "melee",
               "bow": "ranged", "thrower": "ranged", "repeater": "ranged", "crossbow": "ranged",
               "caster": "caster", "caster-cold": "caster", "dc-caster": "caster", "warlock-eb": "caster", "ki-caster": "caster",
               "tank": "tank", "healer": "healer"}

#: Tier weights for the global average (3.4).
TIER_WEIGHTS: dict = {"heroic": 1.0, "epic": 0.8, "legendary": 0.6}

# --------------------------------------------------------------------------- PARAMS (3.4)
PARAMS: dict = {
    "power_mean_p": 0.5,           # S = 100 (sum w_k (s_k/100)^p)^(1/p); p = 0.5 gives the squared mean of square roots
    "gate_ref": 45.0,              # g = min(1, s_3 / gate_ref)
    "gate_floor": 0.5,             # S_final = S (floor + (1 - floor) g): zero survivability halves the level score
    "tier_heroic": 1.0, "tier_epic": 0.8, "tier_legendary": 0.6,
    "g_r_mix": 0.7,                # G_r = mix G + (1 - mix) G_min_band
    "cap_not_viable": 50.0, "cap_fragile": 75.0, "cap_dead_zone": 60.0,
    "w_end_dps": 0.5, "w_end_tank_healer": 0.6,
    "dead_zone": 45.0,             # a level with S_final below this is a dead level
    "weak_band": 55.0,             # a gear band whose mean S_final is below this is weak
    "spike": 15.0,                 # S_final(L) - S_final(previous evaluated level) >= this is a spike
    "score_slope": 30.0,           # score_map: s = clamp(70 + slope log2 r, 0, 100); only used when criteria are re-scored from their ratio
    "interp_min_s": 55.0,          # interpolation only if both neighbours have S >= this ...
    "interp_max_diff": 15.0,       # ... and |S_a - S_b| <= this, and neither is gated, and no milestone arrives between
    "illegal_cap": 40.0,           # legal_at_level failure caps S_final(L) (3.8)
    "interval_mult": 1.25,         # monster-model multiplier [1/m, m] on a criterion that carries no own lo/hi
    "k10_weight": 0.05,            # endgame kit independence, carved proportionally from the role weights (3.5)
    "model_error_lo": 0.90,        # Final_lo = Final(lo) x this (model-error band of WP8, evidence D until WP8 reports one)
    "xp_proxy": True,              # 3.8: report-only XP rate proxy, can be removed
    "t_fixed_s": 240.0,            # 3.8: seconds per quest not spent fighting (travel, loot)
    "n_packs": 6.0, "n_champions": 3.0,   # packs and champions per quest, 3.8 does not give them: D
    "reach_min_s": 55.0, "reach_min_k": 50.0,   # 3.8 content reach: S_final >= 55 and K1, K3 scores >= 50
    "weight_jitter": 0.0,          # relative perturbation of every role weight (sweep only; weights renormalised)
    "ac_mob_model": "d20",         # scenario key forwarded to the evaluator (2.6 E2); needs an engine re-run to sweep
    "drop_na": 1.0,                # 1 = a criterion flagged resource_free / no_cc_source / no_source (it does not apply to the build) leaves the role weights, which
                                   # are renormalised (audit LV-05, LV-08); 0 = it scores exactly par (70) as before round 8
    "k7_lift_only": 1.0,           # 1 = K7 stays in the weights only while its score is at least the power mean of the other criteria, so a source or a faster pace
                                   # can never lower S (engine loop 30, widened to K7 without a source in loop 132); 0 = it always enters as in loop 28 / 29
    "k8_lift_only": 1.0,           # 1 = K8 likewise (engine loop 132): a skill point crossing k8_min_p can never lower S; 0 = it always enters
}
XP_MULT: dict = {"casual": 0.8, "normal": 1.0, "hard": 1.2, "elite": 1.5}   # [D] XP bonus per difficulty, no table in the repository

PARAM_RANGES: dict = {
    "power_mean_p": (0.3, 1.0),
    "gate_ref": (35.0, 55.0), "gate_floor": (0.3, 0.7),
    "tier_epic": (0.6, 1.0), "tier_legendary": (0.3, 1.0),
    "g_r_mix": (0.5, 0.9),
    "cap_not_viable": (40.0, 60.0), "cap_fragile": (65.0, 85.0), "cap_dead_zone": (50.0, 70.0),
    "w_end_dps": (0.4, 0.7), "w_end_tank_healer": (0.4, 0.7),
    "dead_zone": (40.0, 50.0), "weak_band": (50.0, 60.0), "spike": (10.0, 20.0),
    "score_slope": (20.0, 40.0),
    "interp_min_s": (45.0, 65.0), "interp_max_diff": (10.0, 20.0),
    "illegal_cap": (30.0, 45.0),
    "interval_mult": (1.1, 1.5),
    "k10_weight": (0.0, 0.10), "model_error_lo": (0.8, 1.0),
    "t_fixed_s": (120.0, 360.0), "n_packs": (3.0, 10.0), "n_champions": (1.0, 6.0),
    "reach_min_s": (50.0, 60.0), "reach_min_k": (40.0, 60.0),
    "weight_jitter": (0.0, 0.3),
    "ac_mob_model": ("d20", "wiki_ratio"),
}
#: evidence letter and source of every PARAMS entry (rule 1.3.1). Everything here is D: a hypothesis with a range, none is fitted (rule 1.4).
#: Not swept: ``tier_heroic`` (the reference scale of the tier weights, only ratios matter) and ``xp_proxy`` (a switch).
NOT_SWEPT = ("tier_heroic", "xp_proxy", "drop_na", "k7_lift_only", "k8_lift_only")
PARAM_META: dict = {k: ("D", "design 3.4 (hypothesis, swept by --sensitivity)") for k in PARAMS}
PARAM_META.update({
    "power_mean_p": ("D", "design 3.4 power mean p = 0.5: one very weak criterion hurts more than an arithmetic mean, less than a min"),
    "illegal_cap": ("D", "design 3.8 legal_at_level cap 40"),
    "interp_min_s": ("D", "design 3.1 interpolation rule"), "interp_max_diff": ("D", "design 3.1 interpolation rule"),
    "interval_mult": ("D", "design 3.4 intervals: monster-model multipliers [0.8, 1.25]"),
    "k10_weight": ("D", "design 3.5 K10 weight 0.05"), "model_error_lo": ("D", "design 3.5 model-error band, placeholder until WP8 measures one"),
    "t_fixed_s": ("D", "design 3.8 T_fixed = 240 s, range 120-360"),
    "n_packs": ("D", "not given by the design: assumed packs per quest, swept"), "n_champions": ("D", "not given by the design: assumed champions per quest, swept"),
    "reach_min_s": ("D", "design 3.8"), "reach_min_k": ("D", "design 3.8"),
    "ac_mob_model": ("D", "design 2.6 E2, scenario key; sweeping it needs the engine"),
    "weight_jitter": ("D", "sweep only: tests the 3.3 weights, which are D"),
    "score_slope": ("D", "design 3.2 score_map slope 30"),
    "xp_proxy": ("D", "design 3.8"),
    "drop_na": ("D", "audit LV-05 / LV-08: a criterion that is exactly par by absence (K6 resource-free, K9 without a source, K8 without trap skills) is constant for the "
                     "build, so it leaves the weights instead of adding a flat 70; a switch, not swept"),
    "k7_lift_only": ("D", "engine loop 30, 2026-12-13: without a mobility source K7 is dropped (LV-05) and S is the mean of the other criteria; a source that put K7 (a score near "
                          "par, below that mean) into the mean would LOWER S. A pace source is a convenience, never a penalty: K7 enters only while it lifts the mean; a switch, not swept"),
    "k8_lift_only": ("D", "engine loop 132, 2026-12-16: K8 entering the weights at k8_min_p with a score near 0 dropped S_final by up to 7.8 points for one skill point; K8 enters only "
                          "while it lifts the mean, like K7; a switch, not swept"),
})


def make_params(over: dict | None = None) -> dict:
    """PARAMS with ``over`` applied; an unknown name raises."""
    p = dict(PARAMS)
    for k, v in (over or {}).items():
        if k not in PARAMS:
            raise ValueError(f"unknown parameter {k!r}. Fix: use one of {sorted(PARAMS)}.")
        p[k] = v
    return p


def tier_of(level: int) -> str:
    """heroic (1-20), epic (21-30), legendary (31-36)."""
    return "heroic" if level <= 20 else "epic" if level <= 30 else "legendary"


def tier_weight(level: int, p: dict | None = None) -> float:
    p = p or PARAMS
    return float(p["tier_" + tier_of(level)])


def default_role(engine: str | None) -> str | None:
    return ENGINE_ROLE.get(engine) if engine else None


def milestone_label(m) -> str:
    return m if isinstance(m, str) else f"L{m[0]} {m[1]}"


# --------------------------------------------------------------------------- reading a LevelCriteria (dataclass or dict)
def _g(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _num(x, default=None):
    if isinstance(x, bool) or x is None:
        return default
    try:
        x = float(x)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


def crit_view(key: str, cr) -> dict | None:
    """One criterion as a plain dict (raw, unit, par, ratio, score, lo, hi, evidence, flags); None when absent."""
    if cr is None:
        return None
    return {"key": key, "raw": _num(_g(cr, "raw")), "unit": _g(cr, "unit", "") or "", "par": _num(_g(cr, "par")), "ratio": _num(_g(cr, "ratio")),
            "score": _num(_g(cr, "score")), "lo": _num(_g(cr, "lo")), "hi": _num(_g(cr, "hi")), "evidence": _g(cr, "evidence", "D") or "D",
            "flags": list(_g(cr, "flags", []) or [])}


def criteria_views(lc) -> dict:
    res = _g(lc, "results", {}) or {}
    out = {}
    for k in CRITERIA:
        v = crit_view(k, res.get(k) if isinstance(res, dict) else None)
        if v is not None and v["score"] is not None:
            out[k] = v
    return out


def score_from_ratio(r: float | None, slope: float = 30.0) -> float:
    """``leveling_par.score_map`` (3.2, soft cap above par since round 8): used only to re-score under another slope or interval."""
    from . import leveling_par
    return leveling_par.score_map(r, slope)


def _ratio_at(v: dict, raw2: float) -> float | None:
    """The ratio the criterion would have at another raw value (polarity-aware), with the K4 risk floor and the K2 ratio cap of the central score.

    Recomputed from the par (``leveling_par.ratio``), as ``leveling_criteria.score_raw`` does; a view without a usable par is rescaled from its stored ratio."""
    if v["ratio"] is None or v["raw"] in (None, 0) or raw2 in (None, 0):
        return None
    k, par = v["key"], v.get("par")
    lp, P = ls_mod.lp, ls_mod.P
    if par is not None and par > 0 and k in lp.POLARITY and k not in lp.UNIT_PAR:
        r = lp.ratio(k, raw2, par, floor=P["risk_floor"] if k == "K4" else None)
        return min(r, P["aoe_ratio_cap"]) if k == "K2" else r
    return v["ratio"] * (v["raw"] / raw2 if k in LOWER_IS_BETTER else raw2 / v["raw"])


def _bounds(v: dict, p: dict) -> tuple:
    """(worst score, best score) of one criterion across its interval (own lo / hi when given, else the monster-model multiplier)."""
    slope = p["score_slope"]
    s = v["score"] if slope == PARAMS["score_slope"] else score_from_ratio(v["ratio"], slope) if v["ratio"] is not None else v["score"]
    if any(f in _PAR_BY_ABSENCE for f in v["flags"]) or v["ratio"] is None:
        return s, s
    ends = []
    if v["lo"] is not None and v["hi"] is not None:
        ends = [_ratio_at(v, v["lo"]), _ratio_at(v, v["hi"])]
    if len(ends) != 2 or None in ends:
        m = p["interval_mult"]
        ends = [v["ratio"] / m, v["ratio"] * m]
    sc = [score_from_ratio(r, slope) for r in ends]
    return min(s, *sc), max(s, *sc)


def weights_for(role: str, p: dict | None = None, available=None, k10: bool = False) -> dict:
    """The role weights over the available criteria, renormalised to sum 1 (a missing criterion with weight > 0 is dropped, never zero-scored).

    ``k10`` carves ``k10_weight`` for the endgame kit independence, proportionally from the others (3.5)."""
    p = p or PARAMS
    if role not in ROLE_WEIGHTS:
        raise ValueError(f"unknown role {role!r}. Fix: use one of {list(ROLE_WEIGHTS)}.")
    w = {k: v for k, v in ROLE_WEIGHTS[role].items() if v > 0 and (available is None or k in available)}
    j = p.get("weight_jitter") or 0.0
    if j:
        w = {k: v * _jit(role, k, j) for k, v in w.items()}
    tot = sum(w.values())
    if tot <= 0:
        raise ValueError(f"no criterion with a positive weight for role {role!r}. Fix: pass a LevelCriteria with results for {sorted(ROLE_WEIGHTS[role])}.")
    w = {k: v / tot for k, v in w.items()}
    if k10:
        c = p["k10_weight"]
        w = {k: v * (1 - c) for k, v in w.items()}
        w["K10"] = c
    return w


def _jit(role: str, key: str, amount: float) -> float:
    """Deterministic factor in [1 - amount, 1 + amount] (hash of role and key, no RNG state)."""
    h = int(hashlib.sha1(f"{role}:{key}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return 1.0 + amount * (2.0 * h - 1.0)


def power_mean(scores: dict, weights: dict, p: float) -> float:
    """100 (sum w_i (s_i/100)^p)^(1/p) over the keys of ``weights`` (weights sum to 1)."""
    acc = 0.0
    for k, w in weights.items():
        x = max(0.0, min(1.0, scores[k] / 100.0))
        acc += w * (x ** p)
    return 100.0 * (acc ** (1.0 / p))


def gate_factor(s3: float | None, p: dict) -> tuple:
    """(g, multiplier): g = min(1, s_3 / gate_ref), multiplier = floor + (1 - floor) g. No K3 -> no gate (flag raised by the caller)."""
    if s3 is None:
        return 1.0, 1.0
    g = max(0.0, min(1.0, s3 / p["gate_ref"]))
    return g, p["gate_floor"] + (1 - p["gate_floor"]) * g


@dataclasses.dataclass
class LevelScore:
    level: int
    S: float
    S_final: float
    S_lo: float
    S_hi: float
    gated: bool
    driver: str | None
    flags: list
    criteria: dict
    g: float = 1.0
    role: str = "melee"
    difficulty: str = "hard"
    interpolated: bool = False
    contributions: dict = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict:
        crit = {k: {"raw": _jsonnum(v["raw"]), "unit": v["unit"], "par": _jsonnum(v["par"]), "ratio": _jsonnum(v["ratio"]), "score": round(v["score"], 3),
                    "evidence": v["evidence"]} for k, v in self.criteria.items()}
        return {"level": self.level, "S": round(self.S, 3), "S_lo": round(self.S_lo, 3), "S_hi": round(self.S_hi, 3), "S_final": round(self.S_final, 3),
                "gated": self.gated, "criteria": crit, "flags": list(self.flags)}


def _jsonnum(x):
    return 0.0 if x is None else round(x, 4) if abs(x) < 1e6 else 1e6


def _illegal(flags) -> str | None:
    for f in flags:
        if str(f).startswith("illegal_at_level"):
            return str(f)
    return None


def _level_flags(lc, crit: dict, p: dict, role: str | None = None) -> tuple:
    """``(flags, na)``: the level flags plus each criterion's own flags prefixed by its key, and the sorted criteria dropped as not applicable.

    A trapsmith keeps K8 in the weights even without trap skills (the role weight is the point of the role), so K8 is never dropped as n/a for it."""
    flags = list(_g(lc, "flags", []) or [])
    for v in crit.values():
        flags += [f"{v['key']}:{f}" for f in v["flags"] if f"{v['key']}:{f}" not in flags]
    keep = {"K3"} | ({"K8"} if role == "trapsmith" else set())
    na = sorted(k for k, v in crit.items() if p["drop_na"] and k not in keep and any(f in _PAR_BY_ABSENCE for f in v["flags"]))
    if na and len(na) < len(crit):
        flags.append("criterion_na:" + ",".join(na))
    else:
        na = []
    return flags, na


def _criterion_scores(live: dict, p: dict) -> tuple:
    """``(score, lo, hi)`` dicts per live criterion; the score is re-derived from the ratio when ``score_slope`` is swept."""
    slope = p["score_slope"]
    sc, lo, hi = {}, {}, {}
    for k, v in live.items():
        sc[k] = v["score"] if slope == PARAMS["score_slope"] else (score_from_ratio(v["ratio"], slope) if v["ratio"] is not None else v["score"])
        lo[k], hi[k] = _bounds(v, p)
    return sc, lo, hi


_LIFT_PARAM = {"K7": "k7_lift_only", "K8": "k8_lift_only"}


def _lift_only_drops(live: dict, p: dict, role: str) -> list:
    """Sorted keys among K7 / K8 that leave the weights because they score below the power mean of the other live criteria, K10 excluded.

    ``k7_lift_only`` (engine loop 30, widened in loop 132 to K7 without a source) and ``k8_lift_only`` (loop 132). Adding an element to a weighted power mean
    raises it iff the element is at least the mean ([D] 2026-12-16, exact for the renormalised weights), so S = max(S with the criterion, S without it): it never
    falls when the criterion's input rises, whether the criterion has just entered (a source, a trap skill crossing ``k8_min_p``, a speed leaving the
    ``k7_na_tol`` window) or not. With both candidates the four subsets are compared, so S is monotone in each input. K10 is a fixed share carved out of
    the weights, so S rises with the inner mean over the non-K10 criteria: that is what is compared."""
    cand = [k for k in ("K7", "K8") if k in live and p.get(_LIFT_PARAM[k]) and not (k == "K8" and role == "trapsmith")]
    if not cand or len(live) < 2:
        return []
    sc, _, _ = _criterion_scores(live, p)
    best, drops = None, []
    for mask in range(1 << len(cand)):
        out = [k for i, k in enumerate(cand) if mask >> i & 1]
        keep = {k for k in live if k not in out}
        if not keep:
            continue
        m = power_mean({k: sc[k] for k in keep}, weights_for(role, p, available=keep), p["power_mean_p"])
        if best is None or m > best + 1e-9:
            best, drops = m, out
    return sorted(drops)


def level_score(lc, role: str | None = None, *, params: dict | None = None, k10_score: float | None = None) -> LevelScore:
    """S, S_final, gate, driver and flags of one level (3.4). ``role`` defaults to the role stored on ``lc``.

    S = power mean of the criterion scores under the role weights; ``g = min(1, s_3 / gate_ref)`` and ``S_final = S (floor + (1 - floor) g)``;
    a ``illegal_at_level`` flag caps S_final at ``illegal_cap`` (3.8). ``S_lo`` / ``S_hi`` are on the S_final scale (own interval of each criterion,
    else the monster-model multiplier). ``k10_score`` (0..100, endgame only) adds the kit-independence term."""
    p = make_params(params)
    role = role or _g(lc, "role") or "melee"
    crit = criteria_views(lc)
    flags, na = _level_flags(lc, crit, p, role)
    live = {k: v for k, v in crit.items() if k not in na}
    for k in _lift_only_drops(live, p, role):
        na = sorted(na + [k])
        flags.append(f"{k}:lift_only")
        live = {kk: v for kk, v in live.items() if kk != k}
    w = weights_for(role, p, available=set(live) | ({"K10"} if k10_score is not None else set()), k10=k10_score is not None)
    missing = sorted(k for k, x in ROLE_WEIGHTS[role].items() if x > 0 and k not in crit)
    if missing:
        flags.append("criterion_missing:" + ",".join(missing))
    sc, lo, hi = _criterion_scores(live, p)
    if k10_score is not None:
        sc["K10"] = lo["K10"] = hi["K10"] = float(k10_score)
    pm = p["power_mean_p"]
    S = power_mean(sc, w, pm)
    s3 = sc.get("K3")
    if s3 is None:
        flags.append("no_K3_no_gate")
    g, mult = gate_factor(s3, p)
    S_final = S * mult
    S_lo = power_mean(lo, w, pm) * gate_factor(lo.get("K3"), p)[1]
    S_hi = power_mean(hi, w, pm) * gate_factor(hi.get("K3"), p)[1]
    ill = _illegal(flags)
    if ill:
        cap = p["illegal_cap"]
        S_final, S_lo, S_hi = min(S_final, cap), min(S_lo, cap), min(S_hi, cap)
    contrib = {k: w[k] * (1 - sc[k] / 100.0) for k in w}
    driver = max(contrib, key=lambda k: (contrib[k], k)) if contrib else None
    return LevelScore(level=int(_g(lc, "level", 0) or 0), S=S, S_final=S_final, S_lo=min(S_lo, S_final), S_hi=max(S_hi, S_final), gated=g < 1.0,
                      driver=driver, flags=flags, criteria=crit, g=g, role=role, difficulty=_g(lc, "difficulty", "hard") or "hard", contributions=contrib)


# --------------------------------------------------------------------------- aggregation (3.4)
def band_mean(scores: dict, band: tuple) -> float:
    """Mean of the scores at the levels lo, mid and hi of ``band`` (mid = (lo + hi) // 2, duplicates counted once). Shared by ``G_min_band`` and
    the gear-set score of design 4.1 so both use the same levels. A level absent from ``scores`` is skipped; none present raises."""
    lo, hi = int(band[0]), int(band[1])
    lv = sorted({lo, (lo + hi) // 2, hi})
    vals = [scores[L] for L in lv if L in scores]
    if not vals:
        raise KeyError(f"no score for the levels {lv} of band {tuple(band)}. Fix: score at least one of the band levels lo, mid, hi.")
    return sum(vals) / len(vals)


def _wmean(scores: dict, p: dict, tiers=None) -> float:
    num = den = 0.0
    for L, s in scores.items():
        if tiers is not None and tier_of(L) not in tiers:
            continue
        w = tier_weight(L, p)
        num += w * s
        den += w
    return num / den if den else float("nan")


def _rnd(v: float, nd: int = 3):
    """``round(v, nd)``, or None for a non-finite value (JSON has no NaN)."""
    return round(v, nd) if isinstance(v, (int, float)) and math.isfinite(v) else None


def _fmt1(v: float) -> str:
    """One decimal, or "-" for a non-finite value."""
    return f"{v:.1f}" if isinstance(v, (int, float)) and math.isfinite(v) else "-"


def aggregate_scores(s_final: dict, p: dict | None = None) -> dict:
    """G, G_tiers, G_uniform, G_min_band and G_r from ``{level: S_final}`` (3.4). Missing levels are not invented: the means run over the levels
    given (all 36 for a full report)."""
    p = p or PARAMS
    G = _wmean(s_final, p)
    tiers = {t: _wmean(s_final, p, (t,)) for t in ("heroic", "epic", "legendary")}
    uni = sum(s_final.values()) / len(s_final) if s_final else float("nan")
    bm = {}
    for b in BANDS:
        try:
            bm[b] = band_mean(s_final, b)
        except KeyError:
            continue
    gmin = min(bm.values()) if bm else float("nan")
    mix = p["g_r_mix"]
    G_r = mix * G + (1 - mix) * gmin if bm else G      # no band has a lo / mid / hi level (partial report): the headline is G itself, never NaN
    return {"G": G, "G_tiers": tiers, "G_uniform": uni, "G_min_band": gmin, "G_r": G_r, "band_means": bm}


def detect_dead_zones(s_final: dict, scores: dict, milestones: dict | None, p: dict | None = None) -> list:
    """Maximal runs of levels with S_final below ``dead_zone``: ``{levels: (lo, hi), driver, milestone}``. The driver is the criterion with the
    largest mean ``w_k (1 - s_k/100)`` over the evaluated levels of the run; the milestone is the nearest arrival at or after the run start."""
    p = p or PARAMS
    out, run = [], []
    for L in sorted(s_final):
        if s_final[L] < p["dead_zone"] and (not run or L == run[-1] + 1):
            run.append(L)
        else:
            if run:
                out.append(run)
            run = [L] if s_final[L] < p["dead_zone"] else []
    if run:
        out.append(run)
    return [{"levels": (r[0], r[-1]), "driver": _driver(scores, r), "milestone": _nearest_milestone(milestones, r[0], r[-1])} for r in out]


def detect_spikes(s_final: dict, evaluated: list, milestones: dict | None, p: dict | None = None) -> list:
    """``S_final(L) - S_final(previous evaluated level) >= spike``, labelled by the milestone that arrives in (previous, L]."""
    p = p or PARAMS
    out = []
    ev = sorted(evaluated)
    for a, b in zip(ev, ev[1:]):
        d = s_final[b] - s_final[a]
        if d >= p["spike"]:
            lab = [m for m in (milestones or {}) if a < m <= b]
            out.append({"level": b, "delta": d, "milestone": "; ".join(milestone_label((m, milestones[m])) for m in sorted(lab)) if lab else None})
    return out


def detect_weak_bands(s_final: dict, scores: dict, p: dict | None = None) -> list:
    p = p or PARAMS
    out = []
    for b in BANDS:
        try:
            m = band_mean(s_final, b)
        except KeyError:
            continue
        if m < p["weak_band"]:
            out.append({"band": b, "mean": m, "driver": _driver(scores, [b[0], (b[0] + b[1]) // 2, b[1]])})
    return out


def _driver(scores: dict, levels) -> str | None:
    """The criterion that drags most over ``levels`` (evaluated levels only; the nearest evaluated level stands in when none is inside)."""
    ev = [scores[L] for L in levels if L in scores and not scores[L].interpolated]
    if not ev and scores:
        mid = (min(levels) + max(levels)) / 2
        near = min((L for L in scores if not scores[L].interpolated), key=lambda L: abs(L - mid), default=None)
        ev = [scores[near]] if near is not None else []
    acc: dict = {}
    for s in ev:
        for k, c in s.contributions.items():
            acc[k] = acc.get(k, 0.0) + c
    return max(acc, key=lambda k: (acc[k], k)) if acc else None


def _nearest_milestone(milestones: dict | None, lo: int, hi: int) -> str | None:
    if not milestones:
        return None
    near = [m for m in sorted(milestones) if lo <= m <= hi + 2] or [m for m in sorted(milestones) if m >= lo][:1]   # at or after the run start, else none
    return milestone_label((near[0], milestones[near[0]])) if near else None


# --------------------------------------------------------------------------- level plan and interpolation (3.1)
def level_plan(milestones: dict | None = None, *, full: bool = False, levels=None) -> list:
    """Levels to evaluate first: all 36 for ``full``; ``levels`` verbatim; else the 15 base checkpoints plus every milestone arrival and the
    level before it."""
    if levels:
        return sorted({int(L) for L in levels if 1 <= int(L) <= LEVEL_CAP})
    if full:
        return list(range(1, LEVEL_CAP + 1))
    s = set(CHECKPOINTS)
    for m in (milestones or {}):
        for L in (m - 1, m):
            if 1 <= L <= LEVEL_CAP:
                s.add(L)
    return sorted(s)


def can_interpolate(a: LevelScore, b: LevelScore, milestones: dict | None, p: dict | None = None) -> bool:
    """3.1: both neighbours S >= interp_min_s, |S_a - S_b| <= interp_max_diff, no milestone arrives strictly between. Stricter than the design on
    one point: a gated or illegal neighbour is never interpolated across (its S_final is far below S)."""
    p = p or PARAMS
    if a.gated or b.gated or _illegal(a.flags) or _illegal(b.flags):
        return False
    if a.S < p["interp_min_s"] or b.S < p["interp_min_s"] or abs(a.S - b.S) > p["interp_max_diff"]:
        return False
    return not any(a.level < m < b.level for m in (milestones or {}))


def interpolate(a: LevelScore, b: LevelScore, level: int) -> LevelScore:
    t = (level - a.level) / (b.level - a.level)
    mix = lambda x, y: x + t * (y - x)   # noqa: E731
    return LevelScore(level=level, S=mix(a.S, b.S), S_final=mix(a.S_final, b.S_final), S_lo=mix(a.S_lo, b.S_lo), S_hi=mix(a.S_hi, b.S_hi), gated=False,
                      driver=None, flags=["interpolated"], criteria={}, g=1.0, role=a.role, difficulty=a.difficulty, interpolated=True)


def resolve_levels(evaluate: Callable[[int], LevelScore], plan: list, milestones: dict | None, p: dict | None = None, *, forced: bool = False) -> dict:
    """Evaluate the planned levels, then fill every gap: linearly interpolated where :func:`can_interpolate`, evaluated where not (no interpolation
    across weak stretches). ``forced`` interpolates every gap (sensitivity runs on cached criteria)."""
    p = p or PARAMS
    done = {L: evaluate(L) for L in plan}
    ev = sorted(done)
    # levels outside the first / last planned level are evaluated (never extrapolated)
    out = dict(done)
    for lo_edge in range(1, ev[0]):
        out[lo_edge] = dataclasses.replace(done[ev[0]], level=lo_edge) if forced else evaluate(lo_edge)
    for hi_edge in range(ev[-1] + 1, LEVEL_CAP + 1):
        out[hi_edge] = dataclasses.replace(done[ev[-1]], level=hi_edge) if forced else evaluate(hi_edge)
    for a, b in zip(ev, ev[1:]):
        if b - a <= 1:
            continue
        if forced or can_interpolate(done[a], done[b], milestones, p):
            for L in range(a + 1, b):
                out[L] = interpolate(done[a], done[b], L)
        else:
            for L in range(a + 1, b):
                out[L] = evaluate(L)
    return out


# --------------------------------------------------------------------------- XP proxy and reach (3.8)
def xp_index(crit: dict, difficulty: str, p: dict | None = None) -> float | None:
    """xp_mult[d] / T_clear, T_clear = n_packs T_c + n_champions T_k + T_fixed (K2 raw = T_c, K1 raw = T_k, both in seconds); None without K1 / K2."""
    p = p or PARAMS
    k1, k2 = crit.get("K1"), crit.get("K2")
    if not k1 or not k2 or k1["raw"] is None or k2["raw"] is None:
        return None
    t = p["n_packs"] * k2["raw"] + p["n_champions"] * k1["raw"] + p["t_fixed_s"]
    from . import reaper_leveling as _rl
    xm = _rl.xp_mult(difficulty, XP_MULT) if _rl.is_reaper_difficulty(difficulty) else XP_MULT.get(difficulty, 1.0)
    return xm / t if t > 0 else None


def reach_of(ls: LevelScore, p: dict | None = None) -> bool:
    """3.8: S_final >= reach_min_s and K1, K3 scores >= reach_min_k."""
    p = p or PARAMS
    k = ls.criteria
    return ls.S_final >= p["reach_min_s"] and all(k.get(x) and k[x]["score"] >= p["reach_min_k"] for x in ("K1", "K3"))


# --------------------------------------------------------------------------- the report
G_SHOWN_ROLES = ("melee", "caster")


def _masked_dead_zone(z: dict) -> bool:
    lo, hi = z["levels"]
    return z.get("driver") == "K3" and lo <= 11 and hi >= 10


@dataclasses.dataclass
class LevelingReport:
    build: str
    role: str
    difficulty: str
    gear: str
    life: str
    per_level: list
    G: float
    G_tiers: dict
    G_uniform: float
    G_min_band: float
    G_r: float
    dead_zones: list
    spikes: list
    weak_bands: list
    flags: list
    interval: dict
    evidence: str = "D"
    assumptions: list = dataclasses.field(default_factory=list)
    version: str = VERSION
    par_version: str = "unknown"
    band_means: dict = dataclasses.field(default_factory=dict)
    reach: dict = dataclasses.field(default_factory=dict)
    xp: dict = dataclasses.field(default_factory=dict)
    rankable: bool = True
    delta_vs_cannith: float | None = None
    G_r_lo: float | None = None
    G_r_hi: float | None = None
    role_source: str = ""
    reaper_leveling: dict = dataclasses.field(default_factory=dict)     # solo Reaper leveling block (non calibre), empty without a skull

    def s_final(self) -> dict:
        return {x.level: x.S_final for x in self.per_level}

    def presentation(self) -> dict:
        """What a display may show (app milestone M3). The numbers stay in the report for the engine; a front end must follow this block.

        ``G`` is shown only for the melee and caster roles (the only ones whose criteria have any validation); ranged, healer, tank and
        the others are 'non noté'. A dead zone driven by K3 that touches level 10 or 11 is hidden: its cause is not diagnosed (final report
        section 2), so showing it would read as a verdict on the build."""
        g_ok = self.role in G_SHOWN_ROLES and not self.reaper_leveling
        hidden = [{"levels": list(z["levels"]), "reason": "k3_unexplained_l10_11"} for z in self.dead_zones if _masked_dead_zone(z)]
        reason = (None if g_ok else "non noté: leveling Reaper non calibré (aucune unité indépendante pour l'ajuster)" if self.reaper_leveling
                  else f"non noté: G n'est pas validé pour le rôle {self.role}")
        return {"g_shown": g_ok, "g_reason": reason,
                "hidden_dead_zones": hidden, "evidence": self.evidence}

    def to_dict(self) -> dict:
        d = {"schema": SCHEMA, "build": self.build, "role": self.role, "difficulty": self.difficulty, "gear": self.gear, "life": self.life,
             "version": self.version, "par_version": self.par_version, "levels": [x.to_dict() for x in self.per_level],
             "G": round(self.G, 3), "G_tiers": {k: _rnd(v) for k, v in self.G_tiers.items()}, "G_uniform": _rnd(self.G_uniform),
             "G_min_band": _rnd(self.G_min_band), "G_r": _rnd(self.G_r),
             "dead_zones": [{"levels": list(z["levels"]), "driver": z["driver"] or "", "milestone": z["milestone"]} for z in self.dead_zones],
             "spikes": [{"level": s["level"], "delta": round(s["delta"], 3), "milestone": s["milestone"]} for s in self.spikes],
             "weak_bands": [{"band": list(w["band"]), "mean": round(w["mean"], 3), "driver": w["driver"] or ""} for w in self.weak_bands],
             "assumptions": list(self.assumptions), "flags": list(self.flags),
             "interval": {k: round(v, 3) for k, v in self.interval.items()}, "evidence": self.evidence, "rankable": self.rankable,
             "presentation": self.presentation()}
        if self.reach:
            d["reach"] = {str(k): v for k, v in sorted(self.reach.items())}
        if self.xp:
            d["xp"] = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in self.xp.items()}
        if self.delta_vs_cannith is not None:
            d["delta_vs_cannith"] = round(self.delta_vs_cannith, 3)
        if self.reaper_leveling:
            d["reaper_leveling"] = self.reaper_leveling
        if self.G_r_lo is not None:
            d["G_r_interval"] = {"lo": round(self.G_r_lo, 3), "hi": round(self.G_r_hi, 3)}
        return d

    def render_text(self) -> str:
        pres = self.presentation()
        role_src = (" (" + self.role_source + ")") if self.role_source else ""
        L = [f"Leveling v2 ({VERSION}) {self.build}: role {self.role}{role_src}, difficulty {self.difficulty}, gear {self.gear}, life {self.life}, evidence {self.evidence}",
             (f"G {_fmt1(self.G)} (heroic {_fmt1(self.G_tiers['heroic'])}, epic {_fmt1(self.G_tiers['epic'])}, legendary {_fmt1(self.G_tiers['legendary'])}; uniform {_fmt1(self.G_uniform)}); "
              f"G_min_band {_fmt1(self.G_min_band)}; headline G_r {_fmt1(self.G_r)} [{self.interval.get('G_lo', float('nan')):.1f} .. {self.interval.get('G_hi', float('nan')):.1f} on G]")
             if pres["g_shown"] else f"G: {pres['g_reason']}"]
        if self.flags:
            L.append("flags: " + ", ".join(self.flags))
        L.append("level  S_final  [lo .. hi]   driver  flags")
        for x in self.per_level:
            L.append(f"{x.level:>5}  {x.S_final:7.1f}  [{x.S_lo:5.1f} .. {x.S_hi:5.1f}]  {x.driver or '-':<6} {' '.join(x.flags)}")
        L.append("bands: " + "  ".join(f"{b[0]}-{b[1]}: {m:.1f}" for b, m in self.band_means.items()))
        for z in self.dead_zones:
            if _masked_dead_zone(z):
                continue
            L.append(f"dead zone L{z['levels'][0]}-{z['levels'][1]}: driver {z['driver']}, nearest milestone {z['milestone'] or 'none'}")
        for w in self.weak_bands:
            L.append(f"weak band {w['band'][0]}-{w['band'][1]}: mean {w['mean']:.1f}, driver {w['driver']}")
        for s in self.spikes:
            L.append(f"spike at L{s['level']}: +{s['delta']:.1f} ({s['milestone'] or 'no milestone'})")
        if self.reach and not self.reaper_leveling:
            L.append("reach (highest difficulty with S_final >= 55 and K1, K3 >= 50): " + " ".join(f"L{k}:{v}" for k, v in sorted(self.reach.items())))
        if self.reaper_leveling:
            rl = self.reaper_leveling
            L.append(f"Reaper leveling R{rl['skull']} (solo, points {rl['points_profile']}, hirelings {rl['hirelings']}): NON CALIBRE, evidence D, no verdict; group: {rl['group']}")
            if rl["reach_by_band"]:
                L.append("reach_reaper by band (highest skull held over the damage-anchor range, none = not even R1, below Elite = the Elite itself fails): " +
                         "  ".join(f"{b}: {_reach_text(v)}" for b, v in rl["reach_by_band"].items()))
        if self.xp:
            L.append(f"XP proxy (report only, evidence D): G_xp {self.xp.get('G_xp', float('nan')):.5f} per second")
        if self.delta_vs_cannith is not None and pres["g_shown"]:
            L.append(f"delta_vs_cannith on G: {self.delta_vs_cannith:+.1f}")
        if self.reaper_leveling:
            L.append("NOT rankable: solo Reaper leveling is non calibré (reaper_uncalibrated)")
        elif not self.rankable:
            why = ("structure_empty: no parsed feats or enhancements" if "structure_empty" in self.flags else
                   "par_kit_mismatch: not the kit the par curves were fitted on" if "par_kit_mismatch" in self.flags else
                   "plan_supplied: a caster plan was scored" if "plan_supplied" in self.flags else
                   "ki_unvalidated: no ki claim exists" if "ki_unvalidated" in self.flags and "par_gear_mismatch" not in self.flags else "par_gear_mismatch")
            L.append("NOT rankable against Cannith-scored builds (" + why + ")")
        return "\n".join(L)


def _reach_text(v: dict) -> str:
    """``R2 to R4`` (``R3`` when the interval is a point) for the text report of a Reaper-leveling band."""
    short = lambda x: f"R{x}" if x > 0 else ("none" if x == 0 else "below Elite")
    lo, hi = v.get("reach_lo", v["reach"]), v.get("reach_hi", v["reach"])
    return short(v["reach"]) if lo == hi else f"{short(lo)} to {short(hi)} (default {short(v['reach'])})"


def build_report(label: str, scores: dict, *, role: str, difficulty: str, gear: str, life: str, evaluated: list, milestones: dict | None = None,
                 p: dict | None = None, flags=None, assumptions=None, par_version: str = "unknown", partial: bool = False) -> LevelingReport:
    """Assemble a LevelingReport from ``{level: LevelScore}`` (pure; used by ``score_levels`` and by the tests on the WP0 fixture)."""
    p = p or PARAMS
    sf = {L: s.S_final for L, s in scores.items()}
    agg = aggregate_scores(sf, p)
    lo_agg = aggregate_scores({L: s.S_lo for L, s in scores.items()}, p)
    hi_agg = aggregate_scores({L: s.S_hi for L, s in scores.items()}, p)
    fl = list(flags or [])
    if partial:
        fl.append("partial_levels")
    for L in sorted(scores):
        if _illegal(scores[L].flags) and "illegal_at_level" not in fl:
            fl.append("illegal_at_level")
    return LevelingReport(
        build=label, role=role, difficulty=difficulty, gear=gear, life=life, per_level=[scores[L] for L in sorted(scores)], G=agg["G"], G_tiers=agg["G_tiers"],
        G_uniform=agg["G_uniform"], G_min_band=agg["G_min_band"], G_r=agg["G_r"], dead_zones=detect_dead_zones(sf, scores, milestones, p),
        spikes=detect_spikes(sf, evaluated, milestones, p), weak_bands=detect_weak_bands(sf, scores, p), flags=fl,
        interval={"G_lo": lo_agg["G"], "G_hi": hi_agg["G"]}, assumptions=list(assumptions or []), par_version=par_version, band_means=agg["band_means"],
        G_r_lo=lo_agg["G_r"], G_r_hi=hi_agg["G_r"])


# --------------------------------------------------------------------------- engine side
def _default_evaluator():
    return ls_mod.evaluate_level


def _par_version() -> str:
    from . import leveling_par
    return str(leveling_par.PAR_VERSION)


def _par_gear(par_version: str) -> str | None:
    """The gear policy embedded in PAR_VERSION ('v1-cannith-<hash>'), None when unknown."""
    parts = str(par_version).split("-")
    return parts[1] if len(parts) >= 3 and parts[1] in ("cannith", "kit", "own", "none") else None


def resolve_build(ref):
    """(build, kb id8 or None, label). Accepts a Build object or a reference (id8, path, build.txt)."""
    if isinstance(ref, str):
        from . import leveling
        build, bid = leveling._load_build(ref)
        return build, bid, bid or str(ref)
    return ref, None, getattr(ref, "name", None) or "build"


def engine_of_build(build, bid: str | None = None) -> str | None:
    if bid:
        try:
            from . import catalog
            return catalog.engine_of(bid)
        except Exception:  # noqa: BLE001 - best effort: the catalog engine is optional, detection follows
            pass
    try:
        from . import damage, scenario, stats
        sheet = stats.compute(build, scenario.get("P0"))
        return damage.detect_engine(build, sheet)[0]
    except Exception:  # noqa: BLE001 - best effort: no detectable engine gives None
        return None


def _annotation_roles(bid: str | None) -> list:
    """Hybrid roles named by the KB annotation (data/annotations) that the score weights know: Healer -> healer, Tank -> tank."""
    if not bid:
        return []
    try:
        import json as _json
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / "data" / "annotations"
        f = next(iter(sorted(root.glob(f"{bid}*.json"))), None)
        roles = _json.loads(f.read_text(encoding="utf-8")).get("roles", []) if f else []
    except Exception:  # noqa: BLE001 - best effort: unreadable annotation means no hybrid role
        return []
    m = {"healer": "healer", "tank": "tank", "trapsmith": "trapsmith", "trapfinder": "trapsmith", "pièges": "trapsmith"}
    return [m[str(r).strip().lower()] for r in roles if str(r).strip().lower() in m]


def milestones_of(build) -> dict:
    """{level: label} of the milestone arrivals of the build (leveling_dims.milestones: key spells, class features, destiny access, class tiers)."""
    from . import leveling_dims as ld
    ms = ld.milestones(build)
    out: dict = {}

    def add(item, name):
        if isinstance(item, dict) and isinstance(item.get("level"), int):
            out.setdefault(item["level"], f"{name}: {item.get('source') or ''}".strip(": "))
    for k, v in ms.items():
        if k == "note":
            continue
        if k in ("aoe_events", "heal_events"):      # same ledger entries as leveling_par.milestone_levels
            for r in v or []:
                if isinstance(r, dict) and isinstance(r.get("level"), int):
                    out.setdefault(r["level"], f"{k}: {r.get('name') or ''}".strip(": "))
            continue
        if k == "key_features" and isinstance(v, dict):
            for n, it in v.items():
                add(it, n)
        else:
            add(v, k)
    first_class = {}
    for lv, cls in enumerate(getattr(build, "classes_by_level", []) or [], start=1):
        first_class.setdefault(cls, lv)
    for cls, lv in first_class.items():
        out.setdefault(lv, f"class {cls}")
    return {L: n for L, n in out.items() if 1 <= L <= LEVEL_CAP}


def _score_levels(build, *, role: str | None = None, difficulty: str = "hard", gear: str = "cannith", life: str = "first", levels=None, full: bool = False,
                 order=None, scenario=None, engine: str | None = None, evaluator: Callable | None = None, milestones: dict | None = None,
                 params: dict | None = None, reach: bool = False, with_delta: bool = False, reaper_points: str = "none",
                 quest_level_offset: int = 0, context: str = "solo", caster_plan=None, kit: str | None = "cheap", auto_plan: bool = True,
                 layout: str = "nested") -> LevelingReport:
    """Score a build at its checkpoints and aggregate (design 3.6). ``build`` is a Build or a reference.

    ``layout`` (step 3, 2026-12-06): ``"nested"`` (default) scores every level on the nested prefix of ONE static purchase order (the final build's
    enhancements truncated by the AP of the level, no respec); ``"respec"`` lays the AP of each level out again, as a player who resets his trees
    does: every candidate of ``leveling_snapshot.respec_priorities`` (static plus one tree-first order per class / universal tree) is scored at that
    level at the report's difficulty and the best S is kept (the same layout then serves the other difficulties of that level). Flag
    ``layout_respec``; each level's choice is in ``LevelScore.flags`` as ``layout:<priority>``. The reset itself costs 15 Astral Shards or platinum
    that scales with the AP spent (ddowiki Astral_shard, U82.0.1; Respec): not priced in S, an upper bound when the layout changes every level.

    ``evaluator(build, level, *, difficulty, role, gear, life, order, scenario, engine) -> LevelCriteria`` defaults to
    ``leveling_criteria.evaluate_level``; ``milestones`` ({level: label}) defaults to the build's ledger. ``levels`` scores only those levels
    (flag ``partial_levels``, means over the levels given); ``full`` evaluates all 36. ``reach`` also evaluates the four difficulties at every
    evaluated level (about 4x the cost). ``with_delta`` adds ``delta_vs_cannith`` for the other gear policies.

    Solo Reaper leveling (``difficulty`` ``"R1"``..``"R10"``, spec src#maint-app-reaper-leveling-spec): ``reaper_points`` (``none`` default,
    ``some``, ``max``), ``quest_level_offset`` (<= 0, D) and ``context`` (``solo``; ``group`` raises ``reaper_leveling.NonNoteError``). The
    report then carries a ``reaper_leveling`` block, flag ``reaper_uncalibrated``, evidence D, no verdict, and ``reach=True`` gives ``reach_reaper``
    per level band (highest skull passing the same rule as ``reach_of``) instead of the four-difficulty reach.

    ``caster_plan`` (a ``leveling_plan.load`` dict, a path or a JSON string; default None = unchanged): the caster's self-buffs, temporary
    HP, self-heal, rotation and their SP drain per level band are counted (``leveling_plan``). The report carries flag ``plan_supplied``
    and is not rankable against plan-less scores (the par curves were fitted without plans).

    Round 8: every build is scored with the consumables kit (``kit`` ``"cheap"``, the policy the par curves were fitted on; ``"rich"`` or None change it) and
    its derived plan (``auto_plan``); any other choice carries flag ``par_kit_mismatch`` and is not rankable, like a gear policy the par was not fitted on."""
    from . import reaper_leveling as RL
    rmode, difficulty = _check_score_args(RL, gear, difficulty, reaper_points, quest_level_offset, context)
    p = make_params(params)
    bobj, bid, label = resolve_build(build)
    flags, assumptions = [], ["monster model is a placeholder (evidence D): scores are hypotheses, not measurements"]
    eng = engine or engine_of_build(bobj, bid)
    _flag_empty_structure(bobj, flags, assumptions)
    role, role_source = _resolve_role(role, eng, bid, flags, assumptions)
    ev, hits, anchor_evs, elite_evs = _make_evaluators(RL, rmode, evaluator, reaper_points, quest_level_offset, context)
    if rmode:
        flags.extend(f for f in RL.FLAGS if f not in flags)
        assumptions.append("solo Reaper leveling is not calibrated (evidence D): no claim fits it (the three solo claims are in the holdout, the "
                           "fourth is a group); hirelings none; group is non noté")
    kw, kit_mismatch = _evaluator_kwargs(p, rmode, role, gear, life, order, scenario, eng, kit, auto_plan)
    caster_plan = _attach_caster_plan(caster_plan, rmode, kw, flags, assumptions)
    raw_eval = _make_raw_eval(rmode, ev, anchor_evs, elite_evs, hits, bobj, kw, label, difficulty)
    if layout not in ("nested", "respec"):
        raise ValueError(f"unknown layout {layout!r}. Fix: use 'nested' or 'respec'.")
    if layout == "respec" and order is None:
        raw_eval = _respec_raw_eval(rmode, ev, anchor_evs, elite_evs, hits, bobj, kw, label, difficulty, role, p)
        flags.append("layout_respec")
        assumptions.append("layout respec: the AP of each level are laid out again (best of the static and tree-first orders at that level); the reset "
                           "cost (15 Astral Shards or platinum, ddowiki Astral_shard U82.0.1) is not priced (D)")

    ms = milestones if milestones is not None else _safe_milestones(bobj, flags)
    plan = level_plan(ms, full=full, levels=levels)
    partial = bool(levels)

    def evaluate(L):
        ls_ = level_score(raw_eval(L), role, params=p)
        chosen = getattr(raw_eval, "chosen", {}).get(L)
        if chosen:
            base_, _, rest_ = chosen.partition(ls_mod.DEFER)
            ls_.flags = list(ls_.flags) + [f"layout:{base_}"] + ([f"layout_deferred:{rest_.count(chr(31)) + 1}"] if rest_ else [])
        return ls_

    if partial:
        scores = {L: evaluate(L) for L in plan}
    else:
        scores = resolve_levels(evaluate, plan, ms, p)
    evaluated = sorted(L for L, s in scores.items() if not s.interpolated)
    par_v = _par_version()
    rankable = _par_gear_ok(gear, par_v, flags)
    if kit_mismatch:
        flags.append("par_kit_mismatch")
        assumptions.append(f"kit {kit!r}, derived plan {'on' if auto_plan else 'off'}: the par curves were fitted with kit 'cheap' and the derived plan: NOT rankable")
    rep = build_report(label, scores, role=role, difficulty=difficulty, gear=gear, life=life, evaluated=evaluated, milestones=ms, p=p, flags=flags,
                       assumptions=assumptions, par_version=par_v, partial=partial)
    rep.rankable = rankable and "structure_empty" not in flags and not kit_mismatch
    rep.role_source = role_source
    _mark_ki_unvalidated(rep, scores)
    if caster_plan is not None:
        rep.rankable = False
    if rmode:
        _reaper_reach_block(rep, RL, scores, evaluated, difficulty, reaper_points, quest_level_offset, reach, hits, elite_evs, raw_eval, role, p)
    elif p["xp_proxy"]:
        rep.xp = _xp_block(scores, evaluated, difficulty, p, rep.reach)
    if reach and not rmode:
        _four_difficulty_reach(rep, scores, evaluated, difficulty, raw_eval, role, p)
    if with_delta and gear != "cannith":
        base = _score_levels(bobj, role=role, difficulty=difficulty, gear="cannith", life=life, levels=levels, full=full, order=order, scenario=scenario,
                            engine=eng, evaluator=evaluator, milestones=ms, params=params, reaper_points=reaper_points,
                            quest_level_offset=quest_level_offset, context=context, caster_plan=caster_plan, kit=kit, auto_plan=auto_plan, layout=layout)
        rep.delta_vs_cannith = rep.G - base.G
    return rep


def _evaluator_kwargs(p: dict, rmode: bool, role: str, gear: str, life: str, order, scenario, eng, kit, auto_plan: bool) -> tuple:
    """``(kw, kit_mismatch)``: the keyword arguments every criteria evaluation receives, and whether the kit or plan differs from the fitted one."""
    scen = dict(scenario) if scenario else None
    if p["ac_mob_model"] != PARAMS["ac_mob_model"]:
        scen = dict(scen or {}, ac_mob_model=p["ac_mob_model"])
    kw = dict(role=role, gear=gear, life=life, order=order, scenario=scen, engine=eng)
    if rmode and (kit != "cheap" or not auto_plan):
        # the Reaper evaluator has no kit or plan option: it always uses the cheap kit and the derived plan, so a different choice would be dropped without a trace
        raise ValueError(f"kit {kit!r} and auto_plan={auto_plan} are not available with the Reaper difficulties (the figure always uses the cheap kit and the derived plan). "
                         "Fix: leave kit and auto_plan at their defaults, or pass difficulty casual, normal, hard or elite.")
    kit_mismatch = (kit != "cheap" or not auto_plan) and not rmode
    if not rmode:
        if kit != "cheap":
            kw["kit"] = kit
        if not auto_plan:
            kw["auto_plan"] = False
    return kw, kit_mismatch


def _mark_ki_unvalidated(rep, scores: dict) -> None:
    if any("ki_unvalidated" in f for x in scores.values() for f in (x.flags or [])):
        # no ki claim exists (design 1.2 I): a score whose damage criteria are unvalidated must not be ranked against validated builds
        rep.rankable = False
        if "ki_unvalidated" not in rep.flags:
            rep.flags.append("ki_unvalidated")


def _check_score_args(RL, gear: str, difficulty: str, reaper_points: str, quest_level_offset, context: str) -> tuple:
    """Validate the gear and difficulty arguments; returns ``(reaper mode, normalised difficulty)``."""
    if gear not in ("cannith", "kit", "own", "none"):
        raise ValueError(f"unknown gear policy {gear!r}. Fix: use cannith, kit, own or none.")
    rmode = RL.is_reaper_difficulty(difficulty)
    if rmode:
        RL.check_context(context)
        RL.check_profile(reaper_points)
        difficulty = str(difficulty).strip().upper()
    elif difficulty not in DIFFICULTIES:
        raise ValueError(f"unknown difficulty {difficulty!r}. Fix: use one of {list(DIFFICULTIES) + list(RL.REAPER_DIFFICULTIES)}.")
    elif reaper_points != "none" or quest_level_offset or context != "solo":
        raise ValueError("reaper_points, quest_level_offset and context apply to the Reaper difficulties only. "
                         f"Fix: pass difficulty R1..R10 (got {difficulty!r}), or leave them at their defaults.")
    return rmode, difficulty


def _flag_empty_structure(bobj, flags: list, assumptions: list) -> None:
    _f, _e = getattr(bobj, "feats", None), getattr(bobj, "enhancements", None)
    if (_f is not None and not _f) or (_e is not None and not _e):
        # EG-2: a page whose feats or enhancements did not parse (prose-only build): the engine would score the empty shell, so no number is rankable
        flags.append("structure_empty")
        assumptions.append("structure_empty: the build has no parsed feats or no parsed enhancements, so its score describes an empty shell: NOT rankable")


def _resolve_role(role, eng, bid, flags: list, assumptions: list) -> tuple:
    """``(role, role_source)``: the given role, else the one of the damage engine (``melee`` when unmapped), with the hybrid-role assumption."""
    role_source = "from --role" if role is not None else ""
    if role is None:
        role = default_role(eng)
        role_source = f"auto: damage engine {eng}"
        if role is None:
            role = "melee"
            role_source = "assumed: engine unmapped"
            flags.append("role_assumed")
        else:
            hyb = [r for r in _annotation_roles(bid) if r != role]
            if hyb:
                flags.append("hybrid_role:" + "+".join(hyb))
                assumptions.append(f"role {role} comes from the damage engine; the annotation also lists {', '.join(hyb)}: pass --role to score that role instead [D]")
    if role not in ROLE_WEIGHTS:
        raise ValueError(f"unknown role {role!r}. Fix: use one of {list(ROLE_WEIGHTS)}.")
    return role, role_source


def _make_evaluators(RL, rmode: bool, evaluator, reaper_points: str, quest_level_offset, context: str) -> tuple:
    """``(ev, hits, anchor_evs, elite_evs)``: the criteria evaluator and, in Reaper mode, one evaluator per damage anchor and per Elite reference."""
    ev = evaluator or (RL.make_evaluator(reaper_points=reaper_points, quest_level_offset=quest_level_offset, context=context) if rmode
                       else _default_evaluator())
    if rmode and evaluator is None:
        # interval of the reach over the damage anchor (high, default, low): one evaluator per end; the default one is ``ev``; plus the Elite
        # reference of each anchor. A caller's own evaluator gets no interval and no Elite reference (it cannot take the anchor).
        hits = RL.anchor_hits()
        anchor_evs = {h: RL.make_evaluator(reaper_points=reaper_points, quest_level_offset=quest_level_offset, context=context, dmg_hit=h)
                      for h in hits if h != hits[1]}
        anchor_evs[hits[1]] = ev
        elite_evs = {h: RL.make_elite_evaluator(quest_level_offset=quest_level_offset, context=context, dmg_hit=h) for h in hits}
    else:
        hits, anchor_evs, elite_evs = (None, None, None), {None: ev}, None
    return ev, hits, anchor_evs, elite_evs


def _attach_caster_plan(caster_plan, rmode: bool, kw: dict, flags: list, assumptions: list):
    """Load the caster plan into the evaluator arguments (flag ``plan_supplied``); returns the loaded plan or None."""
    if caster_plan is None:
        return None
    if rmode:
        raise ValueError("caster_plan is not wired into the solo Reaper leveling evaluators yet. Fix: score the plan at casual..elite.")
    from . import leveling_plan
    caster_plan = leveling_plan.load(caster_plan)
    kw["plan"] = caster_plan
    flags.append("plan_supplied")
    assumptions.append(f"caster plan {caster_plan.get('name')!r} ({caster_plan['_hash']}): self-buffs, temporary HP, self-heal, rotation and their SP "
                       "drain counted per band (ddoengine/leveling_plan.py, evidence D); par curves fitted without plans")
    return caster_plan


def _make_raw_eval(rmode: bool, ev, anchor_evs, elite_evs, hits, bobj, kw: dict, label: str, difficulty: str):
    """The memoised ``raw_eval(L, d, hit, elite)`` over the criteria evaluators; evaluation failures are re-raised with the level and difficulty."""
    cache: dict = {}

    def raw_eval(L, d=difficulty, hit=hits[1], elite=False):
        key = (L, d, hit, elite)
        if key not in cache:
            try:
                cache[key] = ((elite_evs[hit](bobj, L, difficulty=d, **kw) if elite else anchor_evs[hit](bobj, L, difficulty=d, **kw))
                              if rmode else ev(bobj, L, difficulty=d, **kw))
            except ImportError:
                raise
            except Exception as exc:  # noqa: BLE001 - any evaluator failure is re-raised with the level, difficulty and build it came from
                raise RuntimeError(f"criteria evaluation failed at level {L} difficulty {d} for {label}: {type(exc).__name__}: {exc}. "
                                   f"Fix: score the other levels with levels=[...] or repair the evaluator.") from exc
        return cache[key]
    return raw_eval


def _respec_raw_eval(rmode: bool, ev, anchor_evs, elite_evs, hits, bobj, kw: dict, label: str, difficulty: str, role: str, p: dict):
    """``raw_eval`` of ``layout="respec"``: at each level the candidate purchase priority (``leveling_snapshot.respec_priorities``) with the best S at
    ``difficulty`` is chosen once; every call for that level (other difficulties, reach) then reads that layout. ``raw_eval.chosen`` = {level: priority}."""
    ls = ls_mod
    cands = ls.respec_priorities(bobj)
    evals = {c: _make_raw_eval(rmode, ev, anchor_evs, elite_evs, hits, bobj, dict(kw, order=c), label, difficulty) for c in cands}
    chosen: dict = {}

    def ev_of(c):
        if c not in evals:
            evals[c] = _make_raw_eval(rmode, ev, anchor_evs, elite_evs, hits, bobj, dict(kw, order=c), label, difficulty)
        return evals[c]

    def pick(L):
        if L not in chosen:
            best, best_s = cands[0], None
            for c in cands:                                   # ties keep the earlier candidate (static first): deterministic
                s = level_score(evals[c](L), role, params=p).S
                if best_s is None or s > best_s + 1e-12:
                    best, best_s = c, s
            # deferral search: an element bought at L whose AP buy more S elsewhere goes last (one pass, purchase order, accepted when S rises)
            order = ls.order_of(bobj, best, kw.get("life"))
            if order.spent_at(L)["heroic"] < order.wish_heroic_ap:
                keys, seen = [], set()
                for st in order.steps_upto(L):
                    k = (st.tree, st.internal, st.selection)
                    if st.kind in ("class", "universal") and k not in seen:
                        seen.add(k)
                        keys.append(k)
                base, deferred = best, []
                for k in keys:
                    c = ls.defer_priority(base, deferred + [k])
                    s = level_score(ev_of(c)(L), role, params=p).S
                    if s > best_s + 1e-9:
                        deferred.append(k)
                        best, best_s = c, s
            chosen[L] = best
        return chosen[L]

    def raw_eval(L, d=difficulty, hit=hits[1], elite=False):
        return ev_of(pick(L))(L, d, hit, elite)
    raw_eval.chosen = chosen
    return raw_eval


def _par_gear_ok(gear: str, par_v: str, flags: list) -> bool:
    """False (and flag ``par_gear_mismatch``) when the gear policy is not the one the par curves were fitted on."""
    pg = _par_gear(par_v)
    if pg is not None and gear != pg:
        flags.append("par_gear_mismatch")
        return False
    if pg is None and gear != "cannith":
        flags.append("par_gear_mismatch")
        return False
    return True


def _reaper_reach_block(rep, RL, scores: dict, evaluated: list, difficulty: str, reaper_points: str, quest_level_offset, reach: bool, hits, elite_evs,
                        raw_eval, role: str, p: dict) -> None:
    """Fill ``rep.reach`` (when asked), ``rep.reaper_leveling`` and ``rep.xp`` of a solo Reaper leveling report; the report is never rankable."""
    rep.rankable = False
    sk_levels: dict = {}
    sk_lo: dict = {}
    sk_hi: dict = {}
    if reach:
        def passes_at(L, sk, h):
            d = f"R{sk}"
            ls = scores[L] if (d == difficulty and h == hits[1]) else level_score(raw_eval(L, d, h), role, params=p)
            return reach_of(ls, p)

        def elite_at(L, h):
            if elite_evs is None:
                return True
            return reach_of(level_score(raw_eval(L, "elite", h, True), role, params=p), p)
        for L in evaluated:
            lo_, mid_, hi_ = RL.level_reach_interval(lambda sk, h, L=L: passes_at(L, sk, h), lambda h, L=L: elite_at(L, h), hits)
            sk_lo[L], sk_levels[L], sk_hi[L] = lo_, mid_, hi_
        rep.reach = {L: (f"R{v}" if v > 0 else "none" if v == 0 else "below_elite") for L, v in sk_levels.items()}
    rep.reaper_leveling = RL.report_block(RL.skull_of(difficulty), reaper_points, quest_level_offset, sk_levels, BANDS, evaluated,
                                          levels_lo=sk_lo or None, levels_hi=sk_hi or None, params=p)
    if p["xp_proxy"]:
        rep.xp = _xp_block(scores, evaluated, difficulty, p, rep.reach, raw_eval if reach else None, role)


def _four_difficulty_reach(rep, scores: dict, evaluated: list, difficulty: str, raw_eval, role: str, p: dict) -> None:
    """Fill ``rep.reach`` with the highest of the four difficulties passing the reach rule at each evaluated level (and ``rep.xp``)."""
    rep.reach = {}
    for L in evaluated:
        best = None
        for d in DIFFICULTIES:
            ls = scores[L] if d == difficulty else level_score(raw_eval(L, d), role, params=p)
            if reach_of(ls, p):
                best = d
        rep.reach[L] = best or "none"
    if p["xp_proxy"]:
        rep.xp = _xp_block(scores, evaluated, difficulty, p, rep.reach, raw_eval, role)


def score_levels(build, **kw) -> LevelingReport:
    """Public entry point: see ``_score_levels`` for the arguments. Runs inside ``damage.stance_memo()`` so the stance trials of the automatic
    toggles are computed once per distinct (build, scenario, stance set) instead of once per evaluation (round app M3)."""
    from . import damage
    with damage.stance_memo():
        return _score_levels(build, **kw)


def _safe_milestones(build, flags) -> dict:
    try:
        return milestones_of(build)
    except Exception as exc:  # noqa: BLE001 - the failure is recorded as flag milestones_unavailable, the score goes on
        flags.append(f"milestones_unavailable:{type(exc).__name__}")
        return {}


def _xp_block(scores: dict, evaluated: list, difficulty: str, p: dict, reach: dict, raw_eval=None, role=None) -> dict:
    """XP-rate proxy (3.8, report only): xp_index per evaluated level at d* (the reach difficulty when computed, else the run difficulty)."""
    idx = {}
    for L in evaluated:
        d = reach.get(L, difficulty) if reach else difficulty
        d = difficulty if d in ("none", "below_elite") else d
        crit = scores[L].criteria
        if raw_eval is not None and d != difficulty:
            crit = level_score(raw_eval(L, d), role, params=p).criteria
        v = xp_index(crit, d, p)
        if v is not None:
            idx[L] = v
    if not idx:
        return {}
    return {"G_xp": _wmean(idx, p), "levels": len(idx), "evidence": "D"}


# --------------------------------------------------------------------------- final score (3.5)
def final_score(report: LevelingReport, end_lc, *, role: str | None = None, verdict: str | None = None, k10: float | None = None,
                params: dict | None = None) -> dict:
    """Final = (1 - w_end) G_r + w_end S_end (3.5). ``end_lc`` is ``leveling_criteria.evaluate_endgame(...)``; ``k10`` (0..100) the kit-independence
    score. Caps: verdict 'not viable' 50, 'fragile' 75, a dead zone between levels 1 and 30 60. ``Final_lo`` uses S_lo, G_r_lo and the model-error band;
    ranking uses ``Final_lo``."""
    p = make_params(params)
    role = role or report.role
    end = level_score(end_lc, role, params=p, k10_score=k10)
    w_end = p["w_end_tank_healer"] if role in ("tank", "healer") else p["w_end_dps"]
    final = (1 - w_end) * report.G_r + w_end * end.S_final
    glo = report.G_r_lo if report.G_r_lo is not None else report.G_r
    final_lo = ((1 - w_end) * glo + w_end * end.S_lo) * p["model_error_lo"]
    caps = []
    vd = (verdict or "").lower()
    if vd in ("not viable", "not_viable", "not-viable"):
        caps.append(("verdict_not_viable", p["cap_not_viable"]))
    elif vd == "fragile":
        caps.append(("verdict_fragile", p["cap_fragile"]))
    if any(z["levels"][0] <= 30 for z in report.dead_zones):
        caps.append(("dead_zone_1_30", p["cap_dead_zone"]))
    cap = min((c for _, c in caps), default=None)
    out = {"S_end": end.S_final, "S_end_lo": end.S_lo, "G_r": report.G_r, "w_end": w_end, "Final_raw": final, "Final_lo_raw": final_lo,
           "Final": final if cap is None else min(final, cap), "Final_lo": final_lo if cap is None else min(final_lo, cap),
           "caps": [n for n, _ in caps], "cap": cap, "k10": k10, "end_flags": end.flags, "evidence": "D"}
    return out


# --------------------------------------------------------------------------- sensitivity (3.4)
def _grid(name: str, rng, n: int = 5) -> list:
    base = PARAMS[name]
    if isinstance(rng[0], str):
        return [v for v in rng]
    lo, hi = float(rng[0]), float(rng[1])
    vals = [lo + (hi - lo) * i / (n - 1) for i in range(n)]
    return sorted(set([round(v, 6) for v in vals] + [float(base)]))


def lcs_to_report(lcs: dict, role: str, p: dict, label: str = "?") -> LevelingReport:
    """Aggregate cached criteria ``{level: LevelCriteria}`` under ``p``; missing levels are linearly interpolated (forced) from the cached ones."""
    scores = {L: level_score(lc, role, params=p) for L, lc in sorted(lcs.items())}
    plan = sorted(scores)
    full = resolve_levels(lambda L: scores[L], plan, None, p, forced=True)
    return build_report(label, full, role=role, difficulty="hard", gear="cannith", life="first", evaluated=plan, p=p)


def sensitivity(criteria_sets: dict, roles: dict | None = None, *, names=None, grid: int = 5, headline: str = "G",
                reeval: Callable | None = None, seed_roles: str = "melee") -> dict:
    """Sweep every parameter across its range (the others at default) over the builds of ``criteria_sets`` (``{id: {level: LevelCriteria}}``,
    cached evaluations; the 107 KB builds for the real run) and return the Spearman rank correlation of ``headline`` against the default
    ranking. ``rho >= 0.9`` is required (3.4): a parameter below it is flagged ``rank_sensitive`` and may not change without new labels.

    ``ac_mob_model`` changes the engine, not the aggregator: it is swept only when ``reeval(name, value) -> criteria_sets`` is given, else its
    row says ``needs_engine``."""
    from . import leveling_validate as lvv
    roles = roles or {}
    ids = sorted(criteria_sets)

    def ranking(over, sets=None):
        s = sets or criteria_sets
        p = make_params(over)
        return [lcs_to_report(s[b], roles.get(b, seed_roles), p, b).__dict__[headline] for b in ids]
    base = ranking({})
    out = {}
    for name, rng in PARAM_RANGES.items():
        if names and name not in names:
            continue
        rows = []
        for v in _grid(name, rng, grid):
            if name == "ac_mob_model":
                if reeval is None:
                    rows = None
                    break
                vals = ranking({name: v}, reeval(name, v))
            else:
                vals = ranking({name: v})
            rows.append({"value": v, "rho": lvv.spearman(base, vals)})
        if rows is None:
            out[name] = {"status": "needs_engine", "range": list(rng), "evidence": PARAM_META[name][0]}
            continue
        rhos = [r["rho"] for r in rows if r["rho"] is not None]
        worst = min(rhos) if rhos else None
        out[name] = {"status": "ok" if worst is None or worst >= RANK_SENSITIVE_MIN_RHO else "rank_sensitive", "min_rho": worst,
                     "range": list(rng), "rows": rows, "default": PARAMS[name], "evidence": PARAM_META[name][0]}
    return {"headline": headline, "n_builds": len(ids), "threshold": RANK_SENSITIVE_MIN_RHO, "parameters": out,
            "rank_sensitive": sorted(k for k, v in out.items() if v["status"] == "rank_sensitive")}


def collect_kb_criteria(ids=None, *, levels=CHECKPOINTS, difficulty="hard", evaluator=None, workers: int = 1) -> tuple:
    """(criteria_sets, roles) for the KB builds at ``levels`` through the evaluator (the real, slow part of ``--sensitivity``)."""
    from . import catalog
    ids = list(ids) if ids else catalog.kb_ids(contradictions=True)
    ev = evaluator or _default_evaluator()
    sets, roles = {}, {}
    for i, bid in enumerate(ids, 1):
        print(f"[sensitivity] collecting criteria {i}/{len(ids)}: {bid} (the full KB sweep takes about 15 minutes; --builds a,b restricts it)", file=sys.stderr, flush=True)
        build, _, _ = resolve_build(bid)
        eng = engine_of_build(build, bid)
        roles[bid] = default_role(eng) or "melee"
        sets[bid] = {L: ev(build, L, difficulty=difficulty, role=roles[bid], gear="cannith", life="first", order=None, scenario=None, engine=eng) for L in levels}
    return sets, roles


def render_sensitivity(res: dict) -> str:
    L = [f"Sensitivity of {res['headline']} across the PARAM_RANGES ({res['n_builds']} builds, threshold Spearman >= {res['threshold']})"]
    for k, v in res["parameters"].items():
        if v["status"] == "needs_engine":
            L.append(f"  {k:<18} needs_engine (range {v['range']})")
        else:
            L.append(f"  {k:<18} min rho {('n/a' if v['min_rho'] is None else format(v['min_rho'], '.3f'))}  {v['status']}  range {v['range']}  [{v['evidence']}]")
    L.append("rank_sensitive: " + (", ".join(res["rank_sensitive"]) or "none"))
    return "\n".join(L)


# --------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python3 -m ddoengine.leveling_score", description="Leveling v2: nine criteria plus role criteria at every checkpoint, G and G_r.")
    ap.add_argument("build_ref", nargs="?", help="KB id8, path of a data/builds json or a build.txt")
    ap.add_argument("--role", choices=ROLES)
    from . import reaper_leveling as RL
    ap.add_argument("--difficulty", default=LEVELING_DIFFICULTY, type=lambda x: x.upper() if x.upper() in RL.REAPER_DIFFICULTIES else x.lower(),
                    choices=DIFFICULTIES + RL.REAPER_DIFFICULTIES,
                    help="casual, normal, hard, elite, or R1..R10 (solo Reaper leveling, non calibre, evidence D, no verdict); default LEVELING_DIFFICULTY (R1)")
    ap.add_argument("--reaper-points", default="none", choices=RL.PROFILES, help="Reaper points profile with R1..R10: none (0), some (40, D), max (146)")
    ap.add_argument("--quest-level-offset", type=int, default=0, help="with R1..R10: quest level minus character level, -6..0 (D)")
    ap.add_argument("--context", default="solo", choices=RL.CONTEXTS, help="Reaper leveling context: solo is rated, group is 'non noté' (refused)")
    ap.add_argument("--gear", default="cannith", choices=("cannith", "kit", "own", "none"))
    ap.add_argument("--life", default="first", choices=("first", "tr", "seed"))
    ap.add_argument("--full", action="store_true", help="score all 36 levels")
    ap.add_argument("--layout", default="nested", choices=("nested", "respec"),
                    help="enhancement layout per level: nested prefix of one order (default) or respec (best of the static and tree-first layouts at each level)")
    ap.add_argument("--levels", help="comma list of levels (partial report)")
    ap.add_argument("--reach", action="store_true", help="evaluate the four difficulties (content reach and XP proxy)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--compare", metavar="REF2", help="score a second build with the same options and print the difference")
    ap.add_argument("--sensitivity", action="store_true", help="sweep PARAM_RANGES over the KB builds (Spearman >= 0.9)")
    ap.add_argument("--builds", help="with --sensitivity: comma list of KB ids (default all)")
    ap.add_argument("--delta", action="store_true", help="also report delta_vs_cannith for another gear policy")
    ap.add_argument("--plan", metavar="PLAN.json", help="caster plan (ddoengine/leveling_plan.py): self-buffs, temp HP, self-heal, rotation per band; not rankable")
    ap.add_argument("--kit", default="cheap", choices=("cheap", "rich", "none"),
                    help="consumables policy (ddoengine/consumables.py): cheap is the one the par curves were fitted on; rich or none are not rankable")
    ap.add_argument("--no-auto-plan", action="store_true", help="do not apply the plan derived from the spells the build owns (not rankable)")
    ap.add_argument("--kit-dir", metavar="DIR", help="with --gear kit: read leveling-<engine>.json from DIR instead of data/gearsets (a build's own band sets)")
    a = ap.parse_args(argv)
    try:
        if a.sensitivity:
            ids = [x for x in (a.builds or "").split(",") if x] or None
            sets, roles = collect_kb_criteria(ids)
            res = sensitivity(sets, roles)
            print(json.dumps(res, indent=1, default=str) if a.json else render_sensitivity(res))
            return 1 if res["rank_sensitive"] else 0
        if not a.build_ref:
            ap.error("build_ref is required (or use --sensitivity)")
        lv = [int(x) for x in a.levels.split(",") if x] if a.levels else None
        kw = dict(role=a.role, difficulty=a.difficulty, gear=a.gear, life=a.life, levels=lv, full=a.full, reach=a.reach, with_delta=a.delta)
        kw["kit"] = None if a.kit == "none" else a.kit
        kw["auto_plan"] = not a.no_auto_plan
        if a.layout != "nested":
            kw["layout"] = a.layout
        if a.plan:
            kw["caster_plan"] = a.plan
        if a.kit_dir:
            if a.gear != "kit":
                ap.error("--kit-dir needs --gear kit")
            from . import leveling_gear
            leveling_gear.GEARSETS_DIR = Path(a.kit_dir)
        if a.context != "solo":
            RL.check_context(a.context)             # group: refuse with the "non noté" error, whatever the difficulty
        if RL.is_reaper_difficulty(a.difficulty):
            kw.update(reaper_points=a.reaper_points, quest_level_offset=a.quest_level_offset, context=a.context)
        elif a.reaper_points != "none" or a.quest_level_offset:
            ap.error("--reaper-points and --quest-level-offset need --difficulty R1..R10")
        rep = score_levels(a.build_ref, **kw)
        other = score_levels(a.compare, **kw) if a.compare else None
    except (ValueError, ImportError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if other is not None:
        diff = {"a": rep.to_dict(), "b": other.to_dict(), "delta_G": round(rep.G - other.G, 3), "delta_G_r": round(rep.G_r - other.G_r, 3)}
        if a.json:
            print(json.dumps(diff, indent=1, sort_keys=True))
        else:
            print(rep.render_text(), "\n" + "-" * 60, "\n" + other.render_text(), f"\nG {rep.G:.1f} vs {other.G:.1f} (delta {rep.G - other.G:+.1f}); G_r {rep.G_r:.1f} vs {other.G_r:.1f}")
        return 0
    print(json.dumps(rep.to_dict(), indent=1, sort_keys=True) if a.json else rep.render_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
