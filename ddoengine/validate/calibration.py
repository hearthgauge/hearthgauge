"""DPS calibration study (scoreboard, leave-one-out, sensitivity, fortification sweep) and the DPS gap decomposition.

Depends on cases and parse_model.
"""
from __future__ import annotations

import importlib
import math
from collections import Counter

from .cases import DEFAULT_LN_TOL, load_cases
from .metrics import _fmt, kendall_tau, quantile
from .parse_model import (
    GROUPS,
    PRE_REAPER_ERAS,
    RANK_MIN_UNITS,
    SMALL_N,
    _PROCS_ONLY,
    _SHEET_ONLY,
    _damage,
    _declared_sheet,
    _default_loader,
    _geo,
    declared_class_levels,
    engine_group,
    evaluate_parse,
    exclusion_reason,
    parse_conditions,
    parse_metrics,
    parse_observation,
    reaper_era_factor,
    spearman,
    spell_case_params,
    stat_rows,
)

# --------------------------------------------------------------------------- calibration study (src#maint-dps-calibration)
# Nothing here writes a constant into damage.py: it measures how far the model is from the reported parses, whether a scale factor
# per engine family would close the gap out of sample (leave-one-out over characters), and which D-level parameters move that error.

FAMILY_OF_LABEL = {"caster-cold": "Archmage (caster-cold)", "caster": "Arcane Trickster (caster)", "dc-caster": "Arcane Trickster (caster)",
                   "warlock-eb": "Warlock EB", "repeater": "Repeater", "melee-twf": "Melee TWF"}


def family_of(row: dict) -> str:
    """Engine family used for per-family factors: the engine LABEL of the case (what the author played), grouped by archetype."""
    lab = row.get("engine_label") or row.get("engine")
    return FAMILY_OF_LABEL.get(lab, lab)


def _median(xs):
    return quantile(list(xs), 0.5) if xs else None


def _mad(xs):
    """Median absolute deviation about the median (None for an empty list)."""
    if not xs:
        return None
    m = _median(xs)
    return _median([abs(x - m) for x in xs])


def scoreboard(rows: list) -> dict:
    """Scored rows of a parse comparison, one line per case, plus statistics per engine type and overall.

    Case line: id, engine, era, target mode, input, real DPS (U81.4-normalised), model DPS, ratio (model / real), ln error.
    Statistics (claim level and unit level, a unit = one character): n, median ratio, MAD of ln ratio, and Spearman / Kendall of
    model vs real over the units (reported only when there are at least SMALL_N units, else flagged anecdotal)."""
    excluded = [{"id": r["id"], "reason": exclusion_reason(r)} for r in rows if r.get("status") == "ok" and exclusion_reason(r)]
    ok = [r for r in stat_rows(rows) if r.get("log_error") is not None]
    lines = [{"id": r["id"], "engine": r.get("engine_label") or r["engine"], "group": r["group"], "era": r.get("era"),
              "target_mode": r.get("target_mode") or "unknown", "input": r.get("input"), "unit": r.get("unit"), "scenario": r.get("scenario"),
              "real": r["real_norm"], "model": r["model_dps_label"] if r.get("model_dps_label") is not None else r["model_dps"],
              "ratio": r["ratio_label"], "ln_error": r["log_error"], "notes": r.get("notes") or []} for r in ok]

    def stats_for(ls):
        if not ls:
            return {"n_claims": 0, "n_units": 0}
        by: dict = {}
        for x in ls:
            by.setdefault(x["unit"], []).append(x)
        units = [{"unit": u, "ln": _median([x["ln_error"] for x in xs]), "real": _geo([x["real"] for x in xs]), "model": _geo([x["model"] for x in xs])}
                 for u, xs in by.items()]
        lns = [x["ln_error"] for x in ls]
        out = {"n_claims": len(ls), "n_units": len(units), "median_ratio": math.exp(_median(lns)), "mad_ln_ratio": _mad(lns),
               "min_ratio": math.exp(min(lns)), "max_ratio": math.exp(max(lns)), "median_abs_ln": _median([abs(x) for x in lns]),
               "unit_median_ratio": math.exp(_median([u["ln"] for u in units])), "unit_mad_ln_ratio": _mad([u["ln"] for u in units])}
        if len(units) >= SMALL_N:
            out["spearman"] = spearman([u["model"] for u in units], [u["real"] for u in units])
            out["kendall"] = kendall_tau([u["model"] for u in units], [u["real"] for u in units])
            out["rank_note"] = (f"n = {len(units)} units" if len(units) >= RANK_MIN_UNITS
                                else f"indicative only: {len(units)} units < {RANK_MIN_UNITS} (no ranking claim)")
        else:
            out["spearman"] = out["kendall"] = None
            out["rank_note"] = f"anecdotal: {len(units)} unit(s) < {SMALL_N}"
        return out

    by_group = {g: stats_for([x for x in lines if x["group"] == g]) for g in GROUPS if any(x["group"] == g for x in lines)}
    by_family: dict = {}
    for x in lines:
        by_family.setdefault(FAMILY_OF_LABEL.get(x["engine"], x["engine"]), []).append(x)
    return {"cases": lines, "excluded": excluded, "overall": stats_for(lines), "by_group": by_group,
            "by_family": {k: stats_for(v) for k, v in sorted(by_family.items())}, "missing_groups": [g for g in GROUPS if g not in by_group]}


def loo_calibration(lines: list, level: str = "family") -> dict:
    """Leave-one-out evaluation of a multiplicative factor fitted by median of ln(real / model) over UNITS (characters).

    ``level``: 'global' (one factor for all), 'group' (per engine type), 'family' (per engine family), 'engine' (per engine label). For each case the factor is
    fitted on the units of the same bucket EXCLUDING the case's own unit (so the 3 claims of one Archmage never calibrate each
    other), then applied to the case. A bucket whose other units are empty falls back to the global factor fitted on every
    other unit (flagged ``fallback``). Returns the median absolute ln error before (raw model) and after (LOO), per case residuals
    and the fitted factors (on all units, for reference only)."""
    if not lines:
        return {"n": 0}

    def bucket(x):
        if level == "global":
            return "all"
        if level == "group":
            return x["group"]
        return x["engine"] if level == "engine" else FAMILY_OF_LABEL.get(x["engine"], x["engine"])

    def unit_lns(xs):
        by: dict = {}
        for x in xs:
            by.setdefault(x["unit"], []).append(-x["ln_error"])          # ln(real / model)
        return {u: _median(v) for u, v in by.items()}

    out_rows, n_fallback = [], 0
    for x in lines:
        same = [y for y in lines if bucket(y) == bucket(x) and y["unit"] != x["unit"]]
        fb = False
        if len(unit_lns(same)) >= MIN_UNITS_FACTOR - 1:         # a fold needs as many other characters as a factor needs minus the left-out one
            shift = _median(list(unit_lns(same).values()))
        else:
            other = [y for y in lines if y["unit"] != x["unit"]]
            shift = _median(list(unit_lns(other).values())) if other else 0.0
            fb = True
            n_fallback += 1
        out_rows.append({"id": x["id"], "bucket": bucket(x), "before": x["ln_error"], "after": x["ln_error"] + shift, "factor": math.exp(shift), "fallback": fb})
    fitted = {}
    for b in sorted({bucket(x) for x in lines}):
        xs = [x for x in lines if bucket(x) == b]
        fitted[b] = {"n_units": len({x["unit"] for x in xs}), "factor": math.exp(_median(list(unit_lns(xs).values())))}
    return {"level": level, "n": len(lines), "median_abs_before": _median([abs(r["before"]) for r in out_rows]),
            "median_abs_after": _median([abs(r["after"]) for r in out_rows]),
            "n_in_bucket": len(out_rows) - n_fallback,
            "median_abs_after_in_bucket": _median([abs(r["after"]) for r in out_rows if not r["fallback"]]),
            "median_abs_before_in_bucket": _median([abs(r["before"]) for r in out_rows if not r["fallback"]]), "max_abs_before": max(abs(r["before"]) for r in out_rows),
            "max_abs_after": max(abs(r["after"]) for r in out_rows), "n_fallback": n_fallback, "rows": out_rows, "fitted": fitted}


def calibration_study(rows: list) -> dict:
    """Scoreboard + LOO at three levels + the verdict on a single global factor."""
    sb = scoreboard(rows)
    lines = sb["cases"]
    loo = {lv: loo_calibration(lines, lv) for lv in ("global", "group", "family", "engine")}
    fam = [v["factor"] for v in loo["family"].get("fitted", {}).values()]
    informative = [x for x in lines if x["id"] not in UNINFORMATIVE]
    loo_inf = {lv: loo_calibration(informative, lv) for lv in ("global", "group", "family")}
    spread = (max(fam) / min(fam)) if fam else None
    g, f = loo["global"], loo["family"]
    verdict = None
    if g.get("n"):
        verdict = {"family_factor_spread": spread, "global_loo_median_abs": g["median_abs_after"], "family_loo_median_abs": f["median_abs_after"],
                   "global_max_abs": g["max_abs_after"], "within_tolerance_global": g["max_abs_after"] <= DEFAULT_LN_TOL,
                   "single_factor_enough": bool(g["max_abs_after"] <= DEFAULT_LN_TOL),
                   "family_beats_global": f["median_abs_after"] < g["median_abs_after"]}
    decision = calibration_decision(loo)
    return {"scoreboard": sb, "loo": loo, "loo_informative": loo_inf, "verdict": verdict, "uninformative": sorted(UNINFORMATIVE),
            "decision": decision, "uncalibrated": [d["bucket"] for d in decision if d["decision"] != "factor justified"]}


#: A multiplicative factor needs at least this many INDEPENDENT characters (units) in its bucket to be fitted and left out in turn [D].
MIN_UNITS_FACTOR = 3

#: Buckets whose model value rests on an assumption that was fixed AFTER its effect on the ratios was seen (in-sample tuning, so a factor
#: fitted next to it is partly circular). Never "factor justified" (src#maint-dps-calibration section 6 item 5).
POST_HOC_BUCKETS = {
    "Arcane Trickster (caster)": "assumes Master of Trickery on declared sheets, chosen after seeing it lift the ratios from 0.39-0.66 to 0.58-0.97",
    "Warlock EB": "assumes Epic Pact Dice on declared sheets, an assumption of the same kind (fixed after seeing its effect)",
}
for _lab, _fam in (("caster", "Arcane Trickster (caster)"), ("dc-caster", "Arcane Trickster (caster)"), ("warlock-eb", "Warlock EB")):
    POST_HOC_BUCKETS[_lab] = POST_HOC_BUCKETS[_fam]


def calibration_decision(loo: dict) -> list:
    """Decision table: for each family and each engine label, may a factor be written down?

    A bucket is ``factor justified`` only when it holds at least MIN_UNITS_FACTOR independent characters AND the leave-one-character-out
    fit lowers the median |ln error| of its own cases (so the factor helps out of sample). Otherwise it is ``uncalibrated``: the model
    value stays raw and validate flags it. Nothing here writes a factor into damage.py (fitted values are reported, never applied)."""
    out = []
    for level in ("family", "engine"):
        d = loo.get(level) or {}
        for b, f in sorted((d.get("fitted") or {}).items()):
            rows = [r for r in d.get("rows", []) if r["bucket"] == b]
            own = [r for r in rows if not r["fallback"]]
            before = _median([abs(r["before"]) for r in rows]) if rows else None
            after = _median([abs(r["after"]) for r in own]) if own else None
            before_own = _median([abs(r["before"]) for r in own]) if own else None
            helps = bool(own) and after is not None and before_own is not None and after < before_own
            post_hoc = POST_HOC_BUCKETS.get(b)
            if f["n_units"] < MIN_UNITS_FACTOR:
                dec, why = "uncalibrated", f"only {f['n_units']} independent character(s) < {MIN_UNITS_FACTOR}: no leave-one-out fold is possible"
            elif post_hoc:
                dec, why = "uncalibrated", f"depends on a post-hoc assumption ({post_hoc}); in-sample tuning"
            elif not helps:
                dec, why = "uncalibrated", "leave-one-character-out fit does not lower the in-bucket error"
            else:
                dec, why = "factor justified", f"{f['n_units']} characters and the out-of-sample error falls"
            out.append({"level": level, "bucket": b, "n_units": f["n_units"], "factor": f["factor"], "median_abs_before": before,
                        "median_abs_loo_in_bucket": after, "decision": dec, "reason": why,
                        "residuals": {r["id"]: r["after"] for r in rows}})
    return out


#: Cases that cannot inform a factor even though they are scored (e.g. no weapon damage declared). Empty since the weapon of
#: bronze-1d6uti-dh-u70 is declared (corrected as a Heavy Crossbow case, 06/11/2026).
UNINFORMATIVE: set = set()


class _Ctx:
    """A scored case frozen for repeated evaluation (sheet and build loaded once): used by the sensitivity sweep."""

    def __init__(self, case: dict, row: dict):
        self.case, self.row = case, row
        self.name, self.ov, _ = parse_conditions(case)
        self.engine = row["engine"]
        self.targets = row.get("targets", 1)
        self.declared = row.get("input") == "declared_stats"
        score_mod = importlib.import_module("ddoengine.score")
        scenario_mod = importlib.import_module("ddoengine.scenario")
        self.scenario_mod = scenario_mod
        if self.declared:
            self.build, self.sheet = None, _declared_sheet(case)
        else:
            self.build = _default_loader(case["build_ref"])
            self.sheet = score_mod.compute_sheet(self.build, scenario_mod.get(self.name, **self.ov))
        self.real = row["real_norm"]

    def dps(self, params=None, scenario_name=None, scenario_kw=None) -> float:
        """Model DPS of the case under changed damage params / scenario (the baseline reproduces the scored row)."""
        sc = self.scenario_mod.get(scenario_name or self.name, **dict(self.ov, **(scenario_kw or {})))
        prm = {"n_targets": self.targets}
        if self.declared:
            prm["spells_module"] = True
            cl = declared_class_levels(self.case)
            if cl:
                prm["spells_class_levels"] = cl
            sp_ = spell_case_params(self.case)       # same documented rotation / window / debuffs as _declared_model, so the baseline equals the scored row
            if sp_:
                prm["spells_params"] = sp_
        extra = dict(params or {})
        if "spells_params" in extra and "spells_params" in prm:
            extra["spells_params"] = dict(prm["spells_params"], **extra["spells_params"])
        prm.update(extra)
        return _damage().evaluate(self.sheet, self.engine, sc, params=prm, build=self.build)["dps_total"]


def sensitivity_variants() -> list:
    """The D-level parameters swept one at a time: (label, kind, key, low/high variants). Every range is a plausible bracket of an
    unmeasured value (damage.PARAM_RANGES, spells.PARAMS alternatives named in src#maint-notes-spells, target fortification range of
    data/targets), not a confidence interval."""
    damage = _damage()
    out = []
    for key, rng in damage.PARAM_RANGES.items():
        meta = damage.PARAMS.get(key)
        if meta and meta[1] in ("C", "D") and rng:
            for v in rng:
                if v != meta[0]:
                    out.append((f"damage.{key} = {v!r}", "damage", key, v, meta[1]))
    sp = [("spell_crit_form", "a", "D"), ("spell_crit_form", "wiki", "D"), ("crit_applies_to_fort", True, "D"), ("cast_s", 0.75, "D"), ("cast_s", 1.5, "D"),
          ("sp_regen_per_s", 25.0, "D"), ("debuff_mult", 1.4, "D"), ("eb_shots_per_s", 1.0, "D"), ("eb_shots_per_s", 2.0, "D"), ("eb_form_pct", 150.0, "M"),
          ("arcane_initiate_cooldown_s", 3.0, "D"), ("arcane_initiate_cooldown_s", 12.0, "D"), ("ruin_cooldown_s", 15.0, "D"),
          ("ruin_cooldown_s", 60.0, "D"), ("save_chance", 0.5, "D"), ("epic_strike_metamagics", True, "D"), ("ambush_crit", False, "D"),
          ("sp_cost_reduction", 0.35, "D")]
    for key, v, lv in sp:
        out.append((f"spells.{key} = {v!r}", "spells", key, v, lv))
    for key, v in (("anim_s", 0.6), ("anim_s", 1.2), ("ability_doublestrike", "none"), ("ability_doublestrike", "all"), ("global_cd_s", 0.5)):
        out.append((f"actives.{key} = {v!r}", "actives", key, v, "D"))
    out.append(("declared sheets: no assumed enhancement/feat (no Master of Trickery, no Epic Pact Dice)", "damage", "spells_declared_owned",
                {"feats": [], "enhancements": []}, "D"))
    out.append(("procs.scaling = 'hypothesis'", "procs", "scaling", "hypothesis", "D"))
    out.append(("procs.assume_conditions = True", "procs", "assume_conditions", True, "D"))
    for lab, kw in (("target fortification low (100)", {"fort": "low"}), ("target fortification high (185)", {"fort": "high"}),
                    ("target fortification 0", {"fort": 0}), ("target debuffs: improved_sunder", {"debuffs": ["improved_sunder"]}),
                    ("target debuffs: vulnerability", {"debuffs": ["vulnerability"]})):
        out.append((lab, "scenario_kw", None, kw, "D"))
    out.append(("damage.sneak_fort_rule = 'linear' (wiki Fortification: chance to negate sneak; the default 'threshold' follows wiki Sneak_attack)",
                "damage", "sneak_fort_rule", "linear", "D"))
    for nm in ("P_burst", "P_sustained", "P_dummy"):
        out.append((f"scenario {nm} instead of P_boss", "scenario", nm, None, "D"))
    return out


def _variant_dps(ctx: "_Ctx", var: tuple) -> float:
    label, kind, key, v, _ = var
    if kind == "damage":
        return ctx.dps({key: v})
    if kind == "spells":
        return ctx.dps({"spells_params": {key: v}})
    if kind == "actives":
        return ctx.dps({"actives_params": {key: v}})
    if kind == "procs":
        return ctx.dps({"procs_params": {key: v}})
    if kind == "scenario_kw":
        return ctx.dps(scenario_kw=v)
    return ctx.dps(scenario_name=key)


def sensitivity_study(cases: list, rows: list, informative_only: bool = True) -> dict:
    """Rank the D-level parameters by how much they move the family-level LOO error.

    Per variant: every scored case is re-evaluated with ONE parameter changed; the metrics are the family-level LOO median |ln error|
    and the median ln ratio (global shift of the model). ``delta_loo`` = variant - baseline (negative: the variant fits better).
    Ranking key: |delta_loo|, then |shift|. A variant that fails on a case (parameter irrelevant to the engine) leaves that case
    unchanged."""
    by_id = {c["id"]: c for c in cases}
    ctxs = []
    for r in rows:
        if r.get("status") != "ok" or exclusion_reason(r) or (informative_only and r["id"] in UNINFORMATIVE):
            continue
        try:
            ctxs.append(_Ctx(by_id[r["id"]], r))
        except Exception:  # noqa: BLE001 - a case whose build or sheet cannot be rebuilt is left out of the study, whatever the failure
            continue
    base = {}
    for c in ctxs:
        base[c.row["id"]] = c.dps()

    def lines_for(dps_by_id):
        out = []
        for c in ctxs:
            d = dps_by_id[c.row["id"]]
            if d and d > 0:
                out.append({"id": c.row["id"], "engine": c.row.get("engine_label") or c.row["engine"], "group": c.row["group"],
                            "unit": c.row["unit"], "ln_error": math.log(d / c.real)})
        return out

    base_lines = lines_for(base)
    b_loo = loo_calibration(base_lines, "family")["median_abs_after"]
    b_raw = _median([abs(x["ln_error"]) for x in base_lines])
    b_shift = _median([x["ln_error"] for x in base_lines])
    results = []
    for var in sensitivity_variants():
        d = {}
        for c in ctxs:
            try:
                d[c.row["id"]] = _variant_dps(c, var)
            except Exception:  # noqa: BLE001 - a variant the engine cannot price falls back to the baseline value
                d[c.row["id"]] = base[c.row["id"]]
        if all(abs(d[k] - base[k]) < 1e-9 for k in d):
            continue                                                          # parameter does not touch any scored case
        ls = lines_for(d)
        moved = [k for k in d if abs(d[k] - base[k]) > 1e-9]
        results.append({"variant": var[0], "kind": var[1], "level": var[4], "n_cases_moved": len(moved),
                        "loo_median_abs": loo_calibration(ls, "family")["median_abs_after"],
                        "raw_median_abs": _median([abs(x["ln_error"]) for x in ls]),
                        "median_ln_ratio": _median([x["ln_error"] for x in ls]),
                        "max_case_move": max(abs(math.log(d[k] / base[k])) for k in moved if d[k] > 0 and base[k] > 0) if moved else 0.0})
    for r in results:
        r["delta_loo"] = r["loo_median_abs"] - b_loo
        r["delta_raw"] = r["raw_median_abs"] - b_raw
        r["shift"] = r["median_ln_ratio"] - b_shift
    results.sort(key=lambda r: (-abs(r["delta_loo"]), -abs(r["shift"])))
    return {"baseline": {"loo_median_abs": b_loo, "raw_median_abs": b_raw, "median_ln_ratio": b_shift, "n_cases": len(base_lines)},
            "variants": results, "informative_only": informative_only}


FORT_SWEEP = (0.0, 100.0, 175.0)
SNEAK_RULES = ("threshold", "linear")


def fort_sweep(cases: list, rows: list) -> dict:
    """Bronze scoreboard at several target fortification values and both sneak-versus-fortification rules, side by side.

    The default P_boss fortification (175) is a level-D value taken from a thread that uses "armor piercing" and "fort bypass" for the
    same number (ambiguity flagged in scenario.py), and the sneak rule is the wiki's threshold (Sneak_attack) against the chance of
    wiki Fortification: two pages that disagree. Nothing here picks one. Per cell: family-LOO median |ln|, raw median |ln| and median
    ln(model / real) over the cases that feed the aggregates. Per case: the ratio in each cell."""
    by_id = {c["id"]: c for c in cases}
    ctxs = []
    for r in stat_rows(rows):
        try:
            ctxs.append(_Ctx(by_id[r["id"]], r))
        except Exception:  # noqa: BLE001 - a case whose build or sheet cannot be rebuilt is left out of the sweep, whatever the failure
            continue
    cells, per_case = [], {c.row["id"]: {} for c in ctxs}
    for rule in SNEAK_RULES:
        for f in FORT_SWEEP:
            ls = []
            for c in ctxs:
                try:
                    d = c.dps(params={"sneak_fort_rule": rule}, scenario_kw={"fort": f})
                except Exception:  # noqa: BLE001 - a case the engine cannot price in this cell is skipped
                    continue
                if d and d > 0:
                    ls.append({"id": c.row["id"], "engine": c.row.get("engine_label") or c.row["engine"], "group": c.row["group"],
                               "unit": c.row["unit"], "ln_error": math.log(d / c.real)})
                    per_case[c.row["id"]][(rule, f)] = d / c.real
            if ls:
                loo = loo_calibration(ls, "family")
                cells.append({"sneak_rule": rule, "fort": f, "n": len(ls), "raw_median_abs": _median([abs(x["ln_error"]) for x in ls]),
                              "loo_median_abs": loo["median_abs_after"], "median_ln_ratio": _median([x["ln_error"] for x in ls])})
    return {"cells": cells, "per_case": {k: {f"{r}@{f:g}": v for (r, f), v in d.items()} for k, d in per_case.items()}}


def score_bronze(directory=None) -> tuple:
    """(cases, rows): every bronze case and its parse-comparison row (evaluate_parse), for the calibration study."""
    cases = [c for c in load_cases("bronze", directory=directory) if not c.get("excluded")]
    return cases, [evaluate_parse(c) for c in cases]


def _scoreboard_row(name, s):
    if not s.get("n_claims"):
        return f"| {name} | 0 | 0 | - | - | - | - | - | no scoreable case |"
    sp = "-" if s["spearman"] is None else f"{s['spearman']:.2f}"
    kt = "-" if s["kendall"] is None else f"{s['kendall']:.2f}"
    return (f"| {name} | {s['n_claims']} | {s['n_units']} | {s['median_ratio']:.3f} | {s['mad_ln_ratio']:.2f} | "
            f"{s['min_ratio']:.3f}-{s['max_ratio']:.3f} | {sp} | {kt} | {s['rank_note']} |")


def _report_scoreboard(study: dict) -> list[str]:
    """Markdown lines of the uncalibrated warning, the scoreboard table and its per-scope summary."""
    sb = study["scoreboard"]
    L = []
    if study.get("uncalibrated"):
        L += [f"> UNCALIBRATED buckets (fewer than {MIN_UNITS_FACTOR} independent characters or no out-of-sample gain): "
              + "; ".join(study["uncalibrated"]) + ". Their model values are raw; do not read an absolute DPS from them.", ""]
    L += ["## Scoreboard: every scoreable bronze case", "",
         "Ratio = model / real; ln error = ln(ratio). Real DPS is player-reported (level D); the model has no calibration.", "",
         "| Case | Engine | Era | Target mode | Input | Scenario | Real DPS | Model DPS | Ratio | ln error |", "|---|---|---|---|---|---|---|---|---|---|"]
    for x in sb["cases"]:
        L.append(f"| {x['id'].replace('bronze-', '')} | {x['engine']} | {x['era']} | {x['target_mode']} | {x['input']} | {x['scenario']} | "
                 f"{x['real']:,.0f} | {x['model']:,.0f} | {x['ratio']:.3f} | {x['ln_error']:+.2f} |")
    for ex in sb.get("excluded", []):
        L.append(f"| {ex['id'].replace('bronze-', '')} | (listed in the parse table, left out of every aggregate below) | | | | | | | | {ex['reason']} |")
    L += ["", "| Scope | n claims | n units | Median ratio | MAD of ln ratio | Min-max ratio | Spearman | Kendall | Rank reading |", "|---|---|---|---|---|---|---|---|---|"]

    L.append(_scoreboard_row("all", sb["overall"])[:-2] + "; mixes engine families, not a ranking claim |")
    for g in GROUPS:
        L.append(_scoreboard_row(g, sb["by_group"].get(g, {})))
    for k, s in sb["by_family"].items():
        L.append(_scoreboard_row("  " + k, s))
    return L


def _report_loo(study: dict) -> list[str]:
    """Markdown lines of the leave-one-out tables (all cases, then the informative ones)."""
    loo = study["loo"]
    L = []
    L += ["", "## Leave-one-out calibration (one multiplicative factor, fitted on the OTHER characters)", "",
          "| Level | n | median abs ln error before | after LOO | max abs before | max abs after | cases with a same-bucket fold (before -> after) | fitted factors on all units (real/model) |", "|---|---|---|---|---|---|---|---|"]
    for lv in ("global", "group", "family"):
        d = loo[lv]
        if not d.get("n"):
            continue
        ft = "; ".join(f"{k}: x{f['factor']:.2f} (n={f['n_units']})" for k, f in d["fitted"].items())
        L.append(f"| {lv} | {d['n']} | {d['median_abs_before']:.2f} | {d['median_abs_after']:.2f} | {d['max_abs_before']:.2f} | {d['max_abs_after']:.2f} | {d['n_in_bucket']}: {_fmt(d['median_abs_before_in_bucket'], 2)} -> {_fmt(d['median_abs_after_in_bucket'], 2)} | {ft} |")
    if study["uninformative"]:
        L += ["", "Without the uninformative cases (" + ", ".join(study["uninformative"]) + "):", "",
              "| Level | n | median abs ln error before | after LOO | max abs after | cases with a same-bucket fold (before -> after) |", "|---|---|---|---|---|---|"]
    for lv in ("global", "group", "family") if study["uninformative"] else ():
        d = study["loo_informative"][lv]
        if d.get("n"):
            L.append(f"| {lv} | {d['n']} | {d['median_abs_before']:.2f} | {d['median_abs_after']:.2f} | {d['max_abs_after']:.2f} | {d['n_in_bucket']}: {_fmt(d['median_abs_before_in_bucket'], 2)} -> {_fmt(d['median_abs_after_in_bucket'], 2)} |")
    return L


def _report_decision(study: dict) -> list[str]:
    """Markdown lines of the decision table, per-case residuals, uncalibrated warning and family-factor verdict."""
    loo, v = study["loo"], study["verdict"]
    L = []
    L += ["", "## Decision table: which buckets may carry a factor", "",
          f"A factor needs >= {MIN_UNITS_FACTOR} independent characters AND a lower leave-one-character-out error. "
          "Nothing below is written into damage.py: fitted factors are reported, never applied.", "",
          "| Level | Bucket | Characters | Fitted factor (real/model) | median abs ln before | LOO in-bucket after | Decision | Reason |", "|---|---|---|---|---|---|---|---|"]
    for d in study.get("decision", []):
        shown = d["decision"] if d["decision"] == "factor justified" else "**UNCALIBRATED**"
        L.append(f"| {d['level']} | {d['bucket']} | {d['n_units']} | x{d['factor']:.2f} | {_fmt(d['median_abs_before'], 2)} | "
                 f"{_fmt(d['median_abs_loo_in_bucket'], 2)} | {shown} | {d['reason']} |")
    L += ["", "Per-case leave-one-character-out residuals (ln of corrected model / real after the bucket factor fitted on the other characters; * = no other character in the bucket, global factor used):", ""]
    for lv in ("family", "engine"):
        L.append(f"- {lv}: " + ", ".join(f"{r['id'].replace('bronze-', '')} {r['after']:+.2f}{'*' if r['fallback'] else ''}" for r in loo[lv]["rows"]))
    unc = study.get("uncalibrated") or []
    if unc:
        L += ["", f"WARNING: {len(unc)} bucket(s) have no justified factor and stay UNCALIBRATED (raw model value, error unknown beyond the table): " + "; ".join(unc)]
    if v:
        L += ["", f"Family factor spread (max/min): x{v['family_factor_spread']:.1f}. Global LOO max |ln| = {v['global_max_abs']:.2f} against the "
              f"ln(1.3) = {DEFAULT_LN_TOL:.2f} tolerance: a single global factor is {'sufficient' if v['single_factor_enough'] else 'NOT sufficient'}. "
              f"Per-family LOO median {v['family_loo_median_abs']:.2f} vs global {v['global_loo_median_abs']:.2f}: "
              f"{'the family factor helps' if v['family_beats_global'] else 'the family factor does not beat the global one out of sample'}."]
    return L


def _report_fort(fort: dict | None) -> list[str]:
    """Markdown lines of the fortification and sneak-rule sweep (empty without cells)."""
    L = []
    if fort and fort.get("cells"):
        L += ["", "## Target fortification and sneak rule, side by side", "",
              "Level D on both axes: fortification 175 comes from forum thread 31059, where \"armor piercing\" and \"fort bypass\" name the same number, and the "
              "two wiki pages (Sneak_attack: threshold, Fortification: chance) disagree on sneak. Neither is preferred; read the spread.", "",
              "| Sneak rule | Target fortification | n | raw median abs ln | family-LOO median abs ln | median ln(model/real) |", "|---|---|---|---|---|---|"]
        for c in fort["cells"]:
            L.append(f"| {c['sneak_rule']} | {c['fort']:g} | {c['n']} | {c['raw_median_abs']:.2f} | {c['loo_median_abs']:.2f} | {c['median_ln_ratio']:+.2f} |")
        keys = [f"{r}@{f:g}" for r in SNEAK_RULES for f in FORT_SWEEP]
        L += ["", "Per-case ratio (model / real):", "", "| Case | " + " | ".join(keys) + " |", "|---|" + "---|" * len(keys)]
        for cid, d in fort["per_case"].items():
            L.append(f"| {cid.replace('bronze-', '')} | " + " | ".join(f"{d[k]:.3f}" if k in d else "-" for k in keys) + " |")
    return L


def _report_sensitivity(sens: dict | None) -> list[str]:
    """Markdown lines of the one-at-a-time sensitivity table (empty without a study)."""
    L = []
    if sens:
        b = sens["baseline"]
        L += ["", "## Sensitivity of the D-level parameters (one at a time)", "",
              f"Baseline over {b['n_cases']} informative cases: raw median |ln| {b['raw_median_abs']:.2f}, family-LOO median |ln| {b['loo_median_abs']:.2f}, "
              f"median ln ratio {b['median_ln_ratio']:+.2f}. Ranked by |change of the LOO error|, then by the shift of the model.", "",
              "| Rank | Variant | Level | Cases moved | LOO median abs | change | raw median abs change | shift of median ln ratio | largest single-case move (ln) |", "|---|---|---|---|---|---|---|---|---|"]
        for i, r in enumerate(sens["variants"][:40], 1):
            L.append(f"| {i} | {r['variant']} | {r['level']} | {r['n_cases_moved']} | {r['loo_median_abs']:.2f} | {r['delta_loo']:+.3f} | {r['delta_raw']:+.3f} | {r['shift']:+.3f} | {r['max_case_move']:.2f} |")
    return L


def report_calibration(study: dict, sens: dict | None = None, fort: dict | None = None) -> str:
    """Markdown tables of the calibration study (English)."""
    L = []
    L += _report_scoreboard(study)
    L += _report_loo(study)
    L += _report_decision(study)
    L += _report_fort(fort)
    L += _report_sensitivity(sens)
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------- DPS gap decomposition (src#maint-dps-gap)

def _ln_share(before, after, real):
    """Share of the log gap ln(real/before) closed by a stage that moved the model from ``before`` to ``after`` (None if undefined)."""
    if not (before and after and real) or before <= 0 or after <= 0 or real <= 0:
        return None
    gap = math.log(real / before)
    return math.log(after / before) / gap if gap > 1e-9 else None


def gap_row(row: dict) -> dict | None:
    """Decomposition of one scored parse row: model DPS after each stage, the residual factor real / final and the shares.

    Stages: before (sheet only), +procs, +actives (one target), +multi (only when the case is declared multi-target).
    ``final`` is the last applicable stage; ``residual`` = real / final (> 1: the model is still low). ``share_*`` is the
    fraction of the log gap closed by that stage. Rows without ``stages`` (fake models in tests) return None.
    """
    st = row.get("stages")
    if row.get("status") != "ok" or not st or not st.get("before"):
        return None
    real = row["real_norm"]
    seq = [("before", st["before"]), ("procs", st["procs"]), ("actives", st["actives"])]
    if st.get("multi"):
        seq.append(("multi", st["multi"]))
    final = seq[-1][1]
    out = {"id": row["id"], "build_ref": row.get("build_ref"), "engine": row["engine"], "group": row["group"], "era": row["era"], "real": real, "target_mode": row.get("target_mode"),
           "targets": row.get("targets", 1), "stages": {k: v for k, v in seq}, "final": final, "residual": real / final if final else None,
           "gap_before": real / st["before"], "multi_applicable": bool(st.get("multi"))}
    prev = st["before"]
    for k, v in seq[1:]:
        out["share_" + k] = _ln_share(st["before"], v, real) if k != "multi" else None
        out["step_" + k] = v / prev if prev else None
        prev = v
    out["share_total"] = _ln_share(st["before"], final, real)
    return out


def gap_decomposition(rows: list) -> dict:
    """Gap rows of every scored parse and the summary by engine group (n builds, median gaps, median share explained)."""
    items = [g for g in (gap_row(r) for r in rows) if g]
    by_group: dict = {}
    for g in GROUPS:
        gs = [x for x in items if x["group"] == g]
        if not gs:
            continue
        shares = [x["share_total"] for x in gs if x["share_total"] is not None]
        by_group[g] = {"n_cases": len(gs), "n_builds": len({x["build_ref"] for x in gs}),
                       "median_gap_before": quantile([x["gap_before"] for x in gs], 0.5),
                       "median_residual": quantile([x["residual"] for x in gs if x["residual"]], 0.5),
                       "median_share_explained": quantile(shares, 0.5) if shares else None,
                       "n_multi": sum(1 for x in gs if x["multi_applicable"])}
    return {"rows": items, "by_group": by_group, "n_cases": len(items),
            "n_multi_target_cases": sum(1 for x in items if x["multi_applicable"])}


def kb_stage_distribution(scenario_name: str = "P_boss", targets: int = 1, level: int = 36) -> dict:
    """Model DPS by engine group over the KB builds (data/builds): {group: [{id, engine, before, procs, actives, multi}]}.

    A PROXY for the new ground-truth cases, which have no build file: it says what the model gives to typical builds of an
    engine type, not to the posters' characters. Slow (loads the whole KB, a few tens of seconds).
    """
    buildmodel = importlib.import_module("ddoengine.buildmodel")
    damage = importlib.import_module("ddoengine.damage")
    score_mod = importlib.import_module("ddoengine.score")
    sc = importlib.import_module("ddoengine.scenario").get(scenario_name)
    out: dict = {}
    for f in sorted(buildmodel.BUILDS_DIR.glob("*.json")):
        try:
            b = buildmodel.load(str(f))
            if level and b.level != level:
                continue
            sheet = score_mod.compute_sheet(b, sc)
            cov = (sheet.get("coverage") or {}).get("gear") or {}
            if (cov.get("lines") or 0) < score_mod.KB_MIN_LINES or (cov.get("ratio") or 0) < score_mod.KB_MIN_RATIO:
                continue        # same completeness rule as score.kb_pools: a half-geared build says nothing about the engine
            eng, _ = damage.detect_engine(b, sheet)
            g = engine_group(eng)
            if not g:
                continue
            ev = lambda *, sheet=sheet, eng=eng, b=b, **kw: damage.evaluate(sheet, eng, sc, build=b, **kw)["dps_total"]
            row = {"id": f.stem[:8], "engine": eng, "before": ev(params=_SHEET_ONLY), "procs": ev(params=_PROCS_ONLY),
                   "actives": ev(params={"n_targets": 1}), "multi": ev(params={"n_targets": targets}) if targets > 1 else None}
        except Exception:  # noqa: BLE001 - a KB build that cannot be loaded or priced is skipped, whatever the failure
            continue
        out.setdefault(g, []).append(row)
    return out


def _case_real(case: dict):
    """(real DPS normalised to U81.4 rules, duration or None, group) of a bronze case that states a DPS; None otherwise."""
    obs, _ = parse_observation(case)
    if obs is None:
        return None
    cond = case.get("conditions") or {}
    group = engine_group(case.get("engine"))
    if not group:
        return None
    skull = cond.get("skull")
    kind = "spell" if group in ("spell", "ki") else "physical"
    era = (reaper_era_factor(skull, "raids" if cond.get("target_kind") == "raid" else "quests", kind)
           if case.get("era") in PRE_REAPER_ERAS and isinstance(skull, int) else {"factor": 1.0, "convertible": True})
    if not era["convertible"]:
        return None
    return obs["real"] * era["factor"], cond.get("duration_s"), group


def gap_proxy(cases: list, kb: dict, sustained_s: float = 45.0) -> dict:
    """Real single-target DPS points (bronze cases, with or without a build) against the model's DPS for typical KB builds, per group.

    Only cases with ``conditions.target_mode == 'single'`` count. Points are split into sustained (duration >= sustained_s,
    comparable to a 60 s model) and short (burst-dominated kills). The ratio of medians is a plausibility band, NOT a fitted
    constant: the KB builds are not the posters' characters (level D).
    """
    pts: dict = {}
    for c in cases:
        if c.get("tier") != "bronze" or (c.get("conditions") or {}).get("target_mode") != "single":
            continue
        r = _case_real(c)
        if r is None:
            continue
        real, dur, g = r
        pts.setdefault(g, []).append({"id": c["id"], "real": real, "duration_s": dur, "sustained": bool(dur and dur >= sustained_s),
                                      "has_build": bool(c.get("build_ref"))})
    out = {}
    for g in GROUPS:
        ps, models = pts.get(g, []), kb.get(g, [])
        if not ps and not models:
            continue
        sus = [p["real"] for p in ps if p["sustained"]]
        allp = [p["real"] for p in ps]
        med = lambda k, models=models: quantile([m[k] for m in models], 0.5) if models else None
        row = {"n_points": len(ps), "n_sustained": len(sus), "real_median_all": quantile(allp, 0.5) if allp else None,
               "real_median_sustained": quantile(sus, 0.5) if sus else None, "real_min": min(allp) if allp else None,
               "real_max": max(allp) if allp else None, "n_kb": len(models), "kb_q1_full": quantile([m["actives"] for m in models], 0.25) if models else None,
               "kb_q3_full": quantile([m["actives"] for m in models], 0.75) if models else None}
        for k in ("before", "procs", "actives"):
            row["kb_median_" + k] = med(k)
        for k in ("before", "procs", "actives"):
            for tag, real in (("all", row["real_median_all"]), ("sustained", row["real_median_sustained"])):
                m = row["kb_median_" + k]
                row[f"factor_{tag}_{k}"] = real / m if (real and m) else None
        out[g] = row
    return {"groups": out, "sustained_s": sustained_s,
            "note": "KB builds are typical builds of the engine type, not the posters' characters; the factor is a band, not a calibration."}


def _report_gap(pc, proxy=None) -> list[str]:
    """DPS gap section: per scored case (stages and residual), per group summary, and the optional engine-class proxy."""
    g = (pc or {}).get("gap")
    lines = ["## DPS gap decomposition", ""]
    if g and g["rows"]:
        lines += ["Model DPS after each stage and the factor still missing (real / final). Stages: before = sheet only (auto, sneak, imbue); "
                  "+procs = ddoengine.procs; +actives = ddoengine.actives on one target; +multi only for parses declared multi-target "
                  f"({g['n_multi_target_cases']} of {g['n_cases']} scored cases are).", "",
                  "| Case | Engine | Real | Before | +procs | +actives | +multi | Residual factor | Gap closed (log) |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for x in g["rows"]:
            st = x["stages"]
            multi = _fmt(st["multi"], 0) if "multi" in st else "n/a"
            sh = "-" if x["share_total"] is None else f"{x['share_total']:.0%}"
            lines.append(f"| {x['id']} | {x['engine']} | {_fmt(x['real'], 0)} | {_fmt(st['before'], 0)} | {_fmt(st['procs'], 0)} | "
                         f"{_fmt(st['actives'], 0)} | {multi} | {x['residual']:.1f} | {sh} |")
        lines += ["", "| Group | n cases | Median gap before | Median residual | Median gap closed | Multi-target cases |", "|---|---|---|---|---|---|"]
        for k, v in g["by_group"].items():
            sh = "-" if v["median_share_explained"] is None else f"{v['median_share_explained']:.0%}"
            lines.append(f"| {k} | {v['n_cases']} | {v['median_gap_before']:.1f} | {v['median_residual']:.1f} | {sh} | {v['n_multi']} |")
        lines.append("")
    else:
        lines += ["No scored case carries stage values.", ""]
    if proxy:
        lines += [f"Engine-class proxy (single-target points, no build file; model = KB builds at P_boss, one target; sustained = duration >= {proxy['sustained_s']:g} s):", "",
                  "| Group | n real (sustained) | Real median (sustained) | n KB | KB before | KB +procs | KB +actives | Factor before | Factor full |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for k, v in proxy["groups"].items():
            real = v["real_median_sustained"] or v["real_median_all"]
            tag = "sustained" if v["real_median_sustained"] else "all (short fights)"
            lines.append(f"| {k} | {v['n_points']} ({v['n_sustained']}) | {_fmt(real, 0)} ({tag}) | {v['n_kb']} | {_fmt(v['kb_median_before'], 0)} | "
                         f"{_fmt(v['kb_median_procs'], 0)} | {_fmt(v['kb_median_actives'], 0)} | "
                         f"{_fmt(v['factor_sustained_before'] or v['factor_all_before'], 1)} | {_fmt(v['factor_sustained_actives'] or v['factor_all_actives'], 1)} |")
        lines += ["", proxy["note"], ""]
    return lines


def parse_comparison(selected: list, model=None, loader=None):
    """Evaluate every bronze case that declares a DPS; None when no bronze case is selected."""
    cases = [c for c in selected if c.get("tier") == "bronze"]
    if not cases:
        return None
    rows = [evaluate_parse(c, model, loader) for c in cases]
    return {"rows": [r for r in rows if r["status"] != "not_dps"], "status_counts": dict(Counter(r["status"] for r in rows)),
            "metrics": parse_metrics(rows), "gap": gap_decomposition(rows)}
