"""Simulated parse versus real parses (bronze): engine-group mapping, reaper era factors, claim to scenario matching, model DPS from build files or declared stats, per-build metrics.

Depends on cases.
"""
from __future__ import annotations

import copy
import importlib
import json
import math
import re
from pathlib import Path

from .cases import DEFAULT_LN_TOL, _default, _reference, load_build_ref
from .metrics import kendall_tau, quantile

# --------------------------------------------------------------------------- simulated parse vs real parses (bronze)
# Added in wave 2. Compares the simparse DPS (ddoengine.simparse, model units) with player-reported DPS of validation/bronze-*.
# Evidence: the real figures are level D (self-reported, see src#maint-parses-verification); the model is not calibrated
# (damage.ABSOLUTE_RELIABLE is False). Everything here measures that gap, it never corrects damage.py.

ENGINE_GROUP = {   # [D] engine -> parse comparison group (src#maint-dps-vs-parses section 3)
    "melee-twf": "melee", "melee-swf": "melee", "melee-thf": "melee", "melee-snb": "melee", "handwraps": "melee",
    "bow": "ranged", "crossbow": "ranged", "thrower": "ranged", "repeater": "ranged",
    "caster": "spell", "caster-cold": "spell", "dc-caster": "spell", "warlock-eb": "spell",
    "ki-caster": "ki",
}
GROUPS = ("melee", "ranged", "spell", "ki")
SMALL_N = 5                                   # [D] below this many distinct builds a group result is anecdotal
RANK_MIN_UNITS = 8                            # [D] a rank correlation is a ranking claim only from this many characters (same gate as _rank_metric, synthese 5.7); below it it is indicative
PRE_REAPER_ERAS = ("pre-81.4", "pre-81")
# [E] johngalt316/ddo-builds src/engine/dps/difficulty.ts L25-36 (physical) and L41-52 (spells): the pre-U81.4 damage-dealt
# tables. They equal the U81.4 table for R1-R6 and differ for R7-R10 (src#maint-synthese section 2.2 item 2).
OLD_REAPER_PHYSICAL = {7: 0.250, 8: 0.208, 9: 0.179, 10: 0.156}
OLD_REAPER_SPELL = {7: 0.230, 8: 0.188, 9: 0.149, 10: 0.106}


def engine_group(engine):
    """Comparison group (melee, ranged, spell, ki) of an engine name, or None."""
    return ENGINE_GROUP.get(engine)


def reaper_era_factor(skull, content="quests", kind="physical") -> dict:
    """Factor new/old to bring a pre-U81.4 parse taken at `skull` to U81.4 rules: real_u814 = real_pre * factor.

    Level M. Only R7-R10 quests differ between the two tables (R1-R6 and Reaper off: factor 1). Pre-U81.4 raid values are
    not in any source we hold, so a raid parse at R7+ is reported as not convertible.
    """
    try:
        s = importlib.import_module("ddoengine.reaper").check_skull(skull or 0)      # integral 0..10 only: -1, True, "3" and 6.7 are refused, not read as R0 / R1 / R3 / R6
    except ImportError:               # no reaper module: the wiki-table fallback below still answers (nothing to check the skull against)
        s = int(skull or 0)
    if s <= 6:
        return {"factor": 1.0, "convertible": True, "note": "no change below R7 (tables identical)"}
    if content != "quests":
        return {"factor": None, "convertible": False, "note": "no pre-U81.4 raid table in our sources"}
    old = (OLD_REAPER_SPELL if kind == "spell" else OLD_REAPER_PHYSICAL)[min(s, 10)]
    fallback = ""
    try:
        new = importlib.import_module("ddoengine.reaper").dmg_dealt(s, content)
    except ImportError as exc:    # only a missing module may fall back; any other error is a bug and propagates
        new = {7: 0.25, 8: 0.20, 9: 0.15, 10: 0.10}[min(s, 10)]
        fallback = f" [WARNING: ddoengine.reaper unavailable ({exc}); wiki table values used]"
    return {"factor": new / old, "convertible": True,
            "note": f"R{s} {kind}: U81.4 {new:.3f} / pre-U81.4 {old:.3f} (difficulty.ts){fallback}"}


def spearman(a: list, b: list):
    """Spearman rank correlation (average ranks for ties); None below 2 elements or for a constant series."""
    n = len(a)
    if n < 2 or n != len(b):
        return None

    def ranks(x):
        order = sorted(range(n), key=lambda i: x[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and x[order[j + 1]] == x[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2.0 + 1
            i = j + 1
        return r

    ra, rb = ranks(a), ranks(b)
    ma, mb = sum(ra) / n, sum(rb) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return num / den if den else None


def parse_observation(case: dict):
    """(observation, reason): real DPS of a bronze case. Only unit == 'dps' counts; bursts, kill times and per-hit claims do not."""
    d = (case.get("performance") or {}).get("dps")
    if not d or d.get("unit") != "dps":
        return None, "not_dps"
    v = d.get("v")
    ref = _reference(v)
    if not ref or ref <= 0:
        return None, "not_dps"
    lo, hi = (float(v[0]), float(v[1])) if isinstance(v, (list, tuple)) and len(v) == 2 else (ref, ref)
    return {"real": ref, "lo": lo, "hi": hi, "tol_ln": d.get("tol_ln", DEFAULT_LN_TOL), "bound": d.get("bound"),
            "derived_from": d.get("derived_from")}, None


_DATE_RE = re.compile(r"(?<!\d)(20\d\d-\d\d-\d\d)(?!\d)")


def mixed_date_sheet(case: dict) -> list:
    """Distinct ISO dates quoted in ``scoring.stats_source`` when there are at least two (a sheet assembled from posts of different dates,
    possibly different from the date of the claim); an empty list otherwise. A flag, not a correction: the sheet may have changed between dates."""
    src = (case.get("scoring") or {}).get("stats_source")
    txt = json.dumps(src, ensure_ascii=False, default=str) if src else ""
    dates = sorted(set(_DATE_RE.findall(txt)))
    return dates if len(dates) >= 2 else []


def exclusion_reason(row: dict):
    """Why a scored row must not feed the statistics (median ratio, rank, leave-one-out), or None.

    * ``bound == 'lower'``: the claim is a floor ("under 33 s" -> DPS >= v); the model gap would be understated and a factor biased.
    * ``bound == 'upper'``: symmetric.
    * ``derived_from``: the figure is a relation to another case ("roughly the same as the 70k build"), not an independent observation.
    The row stays in the per-case tables; it is only left out of the aggregates."""
    b = row.get("bound")
    if b in ("lower", "upper"):
        return f"one-sided claim ({b} bound): not a point value"
    if row.get("derived_from"):
        return f"derived relation to {row['derived_from']}: not an independent claim"
    return None


def stat_rows(rows: list) -> list:
    """Scored rows that may feed aggregates (exclusion_reason is None)."""
    return [r for r in rows if r.get("status") == "ok" and exclusion_reason(r) is None]


BURST_MAX_S = 30.0       # [D] a posted kill of at most 30 s is priced with P_burst (25 s window, Experiment Y profile, boost flags)
SUSTAINED_MIN_S = 120.0  # [D] a fight of at least 2 minutes is priced with P_sustained (180 s window, raid-boss profile)


def matching_scenario(case: dict) -> str:
    """Scenario that matches the conditions of a case: its own ``conditions.scenario`` when it names a specific one, else by duration.

    A stated duration of at most BURST_MAX_S s -> P_burst, at least SUSTAINED_MIN_S s -> P_sustained, anything else (including
    a missing duration, the case of every scoreable bronze case at 2026-11-06) -> P_boss [D]."""
    cond = case.get("conditions") or {}
    name = cond.get("scenario")
    if name and name != "P_boss":
        return name
    try:
        dur = float(cond.get("duration_s"))
    except (TypeError, ValueError):
        return name or "P_boss"
    if dur <= BURST_MAX_S:
        return "P_burst"
    if dur >= SUSTAINED_MIN_S:
        return "P_sustained"
    return name or "P_boss"


def parse_conditions(case: dict) -> tuple:
    """(scenario name, scenario overrides, problem) taken from the parse conditions of a case."""
    cond = case.get("conditions") or {}
    name = matching_scenario(case)
    stances = set(cond.get("stances") or ())
    skull = cond.get("skull")
    ov: dict = {}
    if isinstance(skull, int) and not isinstance(skull, bool) and skull > 0:
        stances.add("Reaper")
        ov["skull"] = skull
        ov["content"] = "raids" if cond.get("target_kind") == "raid" else "quests"
    elif "Reaper" in stances:
        return name, ov, "Reaper stance declared but skull not stated"
    elif name in ("P_parse", "P_endgame") and "skull" not in ov:
        ov["skull"] = 0              # a claim that states no skull is priced WITHOUT the Reaper damage multiplier (P_parse's own default is skull 6); the Reaper trees and stances stay
    if stances:
        ov["stances"] = sorted(stances)
    for k in ("level", "boat"):
        if cond.get(k) is not None:
            ov[k] = cond[k]
    if engine_group(case.get("engine")) == "spell":
        # spell family (round 7): ONE pricing window for every unit and both input paths (build file and declared stats): the claim's own stated duration, else
        # SPELL_WINDOW_S; and the era's fortification bracket as the target's ``fortification_range`` (the interval's fort_on axis prices its high end)
        ov["fight_s"] = spell_window(case)
        rng = era_fortification_range(case)
        if rng:
            ov["target"] = {"fortification_range": rng}
    return name, ov, None


SPELL_WINDOW_S = 60.0    # [D] window of a spell claim that states none: the length simparse.simulate always used for build files (and the training-dummy window); the declared path used 30 s


def spell_window(case: dict) -> float:
    """Window in seconds over which a spell claim is priced: its stated ``conditions.duration_s``, else SPELL_WINDOW_S. The same for build files and declared sheets,
    so two units are never compared over different windows (the diagnosis measured x0.87-0.96 between the two paths on one build)."""
    try:
        d = float((case.get("conditions") or {}).get("duration_s"))
        if d > 0:
            return d
    except (TypeError, ValueError):
        pass
    return SPELL_WINDOW_S


def spell_case_params(case: dict) -> dict:
    """``spells.PARAMS`` overrides a spell case asks for: its documented rotation, ``window_stated`` (a stated duration is not a hypothesis) and the debuff multiplier
    its claim states (``declared_debuffs``: default and community range, level D). Priced like the posted conditions, never read from the claim's number."""
    out: dict = {}
    rot = declared_documented_rotation(case)
    if rot:
        out["rotation"] = rot
    try:
        out["window_stated"] = float((case.get("conditions") or {}).get("duration_s")) > 0
    except (TypeError, ValueError):
        out["window_stated"] = False
    dd = case.get("declared_debuffs")
    if isinstance(dd, dict) and dd.get("mult"):
        out["debuff_mult"] = float(dd["mult"])
        if dd.get("range"):
            out["debuff_mult_range"] = (float(dd["range"][0]), float(dd["range"][1]))
    return out


MULTI_TARGETS_DEFAULT = 3     # [D] enemies assumed when a parse is declared multi-target and the case gives no count
# the two early stages of the gap decomposition use the legacy single-filler spell model (spells_module False), so that the step
# "+actives" of a caster carries the spells.py rotation (physical engines ignore the key)
_SHEET_ONLY = {"include_procs": False, "include_actives": False, "spells_module": False}
_PROCS_ONLY = {"include_procs": True, "include_actives": False, "spells_module": False}
STAGES = ("before", "procs", "actives", "multi")


#: Fortification bracket of a physical claim by era (level D, ONE source for the ranged and melee families): the 175-185 figures are from 2026 level-37 quests and
#: legendary raid bosses (forum thread 31059 posts 452480), AFTER the claims of the pre-81.4 era; no source says what the target of a claim of that era had, so the
#: default stays the profile's central 175 and the interval spans to 0 (driver ``fortification_range``). Post-81.4 claims keep the profile's own sourced 100-185.
ERA_FORT_RANGE = {"pre-81.4": (0.0, 175.0), "pre-81": (0.0, 175.0), "81.4+": (100.0, 185.0)}


def era_fortification_range(case: dict):
    """[lo, hi] fortification bracket of a physical case: its own ``conditions.target_fortification_range`` (a claim-specific source), else ERA_FORT_RANGE[era]."""
    cond = case.get("conditions") or {}
    rng = cond.get("target_fortification_range") or ERA_FORT_RANGE.get(case.get("era"))
    return [float(rng[0]), float(rng[1])] if rng else None


def apply_sheet_overrides(sheet: dict, declared: dict | None) -> dict:
    """Copy of ``sheet`` with the author-declared values of a case's ``declared_sheet.overrides`` injected (the claim's own posted stats, level B/C).

    ``overrides`` maps a sheet key to ``{"v": number, "mode": "set" | "floor"}``: ``set`` replaces the computed value, ``floor`` keeps the larger (a stat the author
    gives as a lower bound, '~380 before prowess, missing mythic / reaper / curse'). Special keys: ``to_damage`` (the posted 'To-damage': ``weapon_main.damage_bonus``,
    the off-hand shifted by the same amount: it is a bonus of the character, not of one hand) and ``to_hit`` (``weapon_main`` / ``weapon_off`` attack_bonus)."""
    if not declared or not declared.get("overrides"):
        return sheet
    import copy
    out = copy.deepcopy(sheet)
    vals = out["values"] if isinstance(out.get("values"), dict) else out
    for key, spec in declared["overrides"].items():
        v = float(spec["v"] if isinstance(spec, dict) else spec)
        mode = spec.get("mode", "set") if isinstance(spec, dict) else "set"
        if key == "to_damage":
            shift = v - float((vals.get("weapon_main") or {}).get("damage_bonus") or 0.0)
            for hand in ("weapon_main", "weapon_off"):
                w = vals.get(hand)
                if isinstance(w, dict) and w.get("damage_bonus") is not None:
                    old_flat = w.get("damage_bonus_flat")
                    w["damage_bonus"] = float(w["damage_bonus"]) + shift
                    if old_flat is not None:
                        w["damage_bonus_flat"] = float(old_flat) + shift
            continue
        if key == "to_hit":
            for hand in ("weapon_main", "weapon_off"):
                if isinstance(vals.get(hand), dict):
                    vals[hand]["attack_bonus"] = v
            continue
        cur = vals.get(key)
        vals[key] = max(float(cur), v) if (mode == "floor" and isinstance(cur, (int, float))) else v
    return out


_PARSE_BOOSTS_OFF = {"action_boost": False, "vistani_haste_boost": False, "epic_moment": False, "wellspring": False}
_PARSE_BOOSTS_ON = {"action_boost": True, "vistani_haste_boost": True, "epic_moment": True, "wellspring": False}


def _physical_build_model(case: dict, build, scenario_name: str, overrides: dict, targets: int = 1) -> dict:
    """Model DPS of a build-file physical (melee) case priced like the posted conditions (round 7, melee family).

    * the sheet is the build's under the case's scenario (P_parse: Reaper trees, Martial Sphere Doublestrike, no skull multiplier when none is stated), with the
      claim's OWN posted stats injected (``declared_sheet.overrides``): they already hold the author's stances, so ``toggles`` stay off by default and 'auto' is the high end;
    * target fortification: the case's / era's bracket (``era_fortification_range``), default the profile's central value, interval over the bracket;
    * boost state ``unknown`` (the default of a claim that does not say): no Action Boost / Haste Boost / Epic Moment in the default, all of them at the high end;
    * the build-owned Vulnerability is linked to the target by ``damage.evaluate`` (PARAMS build_vuln);
    * a stated kill window of at most BURST_MAX_S s is priced over that window by ``timeline`` (boosts, cooldowns inside the window) instead of the closed-form rate;
    * ``interval`` is the JOINT low / high evaluation of every level-D driver (a full re-pricing with the actives, not an additive envelope), the drivers one at a time are listed.
    """
    damage = _damage()
    scenario_mod = importlib.import_module("ddoengine.scenario")
    score_mod = importlib.import_module("ddoengine.score")
    cond = case.get("conditions") or {}
    eng = case["engine"]
    decl = case.get("declared_sheet") or {}
    ov = dict(overrides)
    rng = era_fortification_range(case)
    sc0 = scenario_mod.get(scenario_name, **ov)
    t = dict(sc0.get("target") or {})
    if rng:
        t["fortification_range"] = rng
        if cond.get("target_fortification") is not None:
            t["fortification"] = float(cond["target_fortification"])
        else:
            t["fortification"] = min(max(float(t.get("fortification") or rng[1]), rng[0]), rng[1])
    sc0["target"] = t
    sc0["toggles"] = decl.get("toggles", "none") if decl.get("overrides") else sc0.get("toggles")
    sheet0 = score_mod.compute_sheet(build, sc0)
    sheet = apply_sheet_overrides(sheet0, decl)
    state = cond.get("boost_state") or "included"
    p = {"n_targets": targets}
    off = dict(sc0, boosts=dict(_PARSE_BOOSTS_OFF)) if state == "unknown" else sc0
    on = dict(sc0, boosts=dict(_PARSE_BOOSTS_ON))

    def ev(sc_, sh_, **prm):
        return damage.evaluate(sh_, eng, sc_, params=dict(p, **prm), build=build)

    full = ev(off, sheet)
    total = full["dps_total"]
    stages = {"before": ev(off, sheet, **_SHEET_ONLY)["dps_total"], "procs": ev(off, sheet, **_PROCS_ONLY)["dps_total"], "actives": total, "multi": None}
    drivers: dict = {}

    def with_power(sh_, frac):
        import copy
        o = copy.deepcopy(sh_)
        vv = o["values"] if isinstance(o.get("values"), dict) else o
        vv["melee_power"] = float(vv.get("melee_power") or 0.0) * (1.0 + frac)
        return o

    def with_fort(sc_, f):
        return dict(sc_, target=dict(sc_["target"], fortification=f))
    lo_sc, hi_sc, lo_sh, hi_sh, lo_p, hi_p = off, off, sheet, sheet, {}, {}
    if rng:
        lo_sc, hi_sc = with_fort(lo_sc, rng[1]), with_fort(hi_sc, rng[0])
        drivers["fortification_range"] = {"lo": ev(with_fort(off, rng[1]), sheet)["dps_total"], "hi": ev(with_fort(off, rng[0]), sheet)["dps_total"]}
    if state == "unknown":
        hi_sc = dict(hi_sc, boosts=dict(_PARSE_BOOSTS_ON))
        drivers["boost_actives"] = {"lo": total, "hi": ev(on, sheet)["dps_total"]}
    if decl.get("overrides") and decl.get("toggles", "none") != "auto":
        drivers["stances_toggled"] = {"lo": total, "hi": ev(dict(off, toggles="auto"), sheet)["dps_total"]}
        hi_sc = dict(hi_sc, toggles="auto")
    frac = (decl.get("unlisted_power_frac") or [0.0, 0.0])[1]
    if frac and "melee_power" in (decl.get("overrides") or {}):
        hi_sh = with_power(hi_sh, float(frac))
        drivers["power_unlisted"] = {"lo": total, "hi": ev(off, with_power(sheet, float(frac)))["dps_total"]}
    if full.get("vuln_linked"):      # Builder text of Disorienting Smash: 'loses one stack every 3 seconds' (a refresh reading): the stacks then saturate at 20 above 0.33 applications per second; the wiki's independent 3 s timers are the default
        hi_p = dict(hi_p, vuln_stack_s=60.0)
        drivers["vuln_decay_reading"] = {"lo": total, "hi": ev(off, sheet, vuln_stack_s=60.0)["dps_total"]}
    lo_all = ev(lo_sc, lo_sh, **lo_p)["dps_total"] if (rng or lo_p) else total
    hi_all = ev(hi_sc, hi_sh, **hi_p)["dps_total"]
    iv = {"default": total, "lo": min(total, lo_all), "hi": max(total, hi_all), "drivers": drivers, "joint": True, "evidence": "D",
          "basis": "joint re-pricing (procs and actives included) at the low / high end of every level-D driver; drivers one at a time listed"}
    window = None
    try:
        dur = float(cond.get("duration_s"))
    except (TypeError, ValueError):
        dur = None
    if dur and 0 < dur <= BURST_MAX_S:
        tl = importlib.import_module("ddoengine.timeline")
        s_ = tl.run_many(sheet, eng, off if state != "unknown" else off, n=60, seed=0, duration=dur, build=build, params=p)
        window = {"duration_s": dur, "mean_dps": s_.mean_dps, "closed_form": s_.closed_form_dps}
        total = s_.mean_dps
        iv["default"] = total
        iv["lo"], iv["hi"] = min(iv["lo"], total), max(iv["hi"], total)
    return {"engine": eng, "dps": total, "dps_rel": None, "stages": stages, "confidence": "declared sheet (author's posted stats injected)",
            "dps_label_engine": None, "interval": iv, "boost_state": state, "window": window,
            "vuln_linked": full.get("vuln_linked"), "drivers": sorted(drivers), "terms": full.get("terms"), "toggles_on": full.get("toggles_on")}


def _default_model(build, scenario_name: str, overrides: dict, label_engine=None, targets: int = 1, case: dict | None = None) -> dict:
    """Run the simulated parse (simparse.simulate) and the gap stages; also the DPS under the case's labelled engine when it differs.

    ``stages`` = model DPS of the detected engine: ``before`` (sheet only: auto, sneak, imbue), ``procs`` (+ procs.py),
    ``actives`` (+ actives.py, one target) and ``multi`` (the same on ``targets`` enemies, only when targets > 1).
    ``dps`` is the last applicable stage (it includes everything the engine models).
    """
    damage = importlib.import_module("ddoengine.damage")
    if case is not None and (case.get("declared_sheet") or (case.get("conditions") or {}).get("boost_state")) \
            and case.get("engine") in damage.ENGINES and damage.ENGINES[case["engine"]]["kind"] == "melee":
        return _physical_build_model(case, build, scenario_name, overrides, targets)
    simparse = importlib.import_module("ddoengine.simparse")
    score_mod = importlib.import_module("ddoengine.score")
    scenario_mod = importlib.import_module("ddoengine.scenario")
    sp_case = spell_case_params(case) if (case is not None and engine_group(case.get("engine")) == "spell") else {}
    mp = {"spells_params": sp_case} if sp_case else None
    rep = simparse.simulate(build, scenario_name, float((overrides or {}).get("fight_s") or 60.0), overrides=overrides, targets=targets, model_params=mp)
    conf = rep.get("confidence")
    sc = scenario_mod.get(scenario_name, **overrides)
    sheet = score_mod.compute_sheet(build, sc)
    eng = rep["engine"]
    ev = lambda **kw: damage.evaluate(sheet, eng, sc, build=build, **kw)["dps_total"]
    full = damage.evaluate(sheet, eng, sc, build=build, params=dict(mp or {}, n_targets=1))
    stages = {"before": ev(params=_SHEET_ONLY), "procs": ev(params=_PROCS_ONLY), "actives": full["dps_total"],
              "multi": ev(params={"n_targets": targets}) if targets > 1 else None}
    out = {"engine": eng, "dps": rep["dps"], "dps_rel": (rep["score"].get("dps_rel") or {}).get("mid"), "stages": stages,
           "confidence": conf.get("level") if isinstance(conf, dict) else conf, "dps_label_engine": None,
           "interval": full.get("interval") if label_engine in (None, eng) else None}
    if label_engine and label_engine != rep["engine"] and label_engine in damage.ENGINES:
        lab = damage.evaluate(sheet, label_engine, sc, params=dict(mp or {}, n_targets=targets), build=build)
        out["dps_label_engine"] = lab["dps_total"]
        if engine_group(label_engine) == "spell" and lab.get("interval"):     # the scored value is the label engine's: its interval is the one the claim is compared with
            out["interval"] = lab["interval"]
    return out


def _default_loader(ref: str):
    """Load a Build from a build_ref (path relative to the project root) with simparse.load_build."""
    return load_build_ref(ref)


def case_targets(case: dict) -> int:
    """Enemies to price for a case: 1 unless the parse is declared multi-target (``conditions.target_mode == 'multi'``).

    ``conditions.n_targets`` gives the count when known, else MULTI_TARGETS_DEFAULT [D]. An 'unknown' target mode is NOT
    treated as multi-target: no parse of the repository is known to be one (src#maint-dps-ground-truth).
    """
    cond = case.get("conditions") or {}
    if cond.get("target_mode") != "multi":
        return 1
    try:
        return max(2, int(cond.get("n_targets") or MULTI_TARGETS_DEFAULT))
    except (TypeError, ValueError):
        return MULTI_TARGETS_DEFAULT


def _damage():
    return importlib.import_module("ddoengine.damage")


#: Claims that are not independent of another case (the unit of a leave-one-out fold is the CHARACTER, not the claim).
_UNIT_ALIAS = {"bronze-nsovxcb-dl-boss-dps": "eaa2c167"}   # its figure is a relation to the 70k claim of the same author


def unit_key(case: dict) -> str:
    """Identity of the character behind a case (leave-one-out unit): the doc/post of its declared stats, else its build file, else its id."""
    if case["id"] in _UNIT_ALIAS:
        return _UNIT_ALIAS[case["id"]]
    src = (case.get("scoring") or {}).get("stats_source")
    if isinstance(src, dict):
        for k in ("doc", "post"):
            if src.get(k):
                return str(src[k]).rstrip("/").split("/")[-1][:24]
    ref = case.get("build_ref")
    if ref:
        return Path(ref).stem[:8]
    return case["id"].replace("bronze-", "")


def declared_class_levels(case: dict):
    """Class levels of a declared case from its ``build.classes`` (integer entries only), or None (engine default of damage.py)."""
    cl = {k: v for k, v in ((case.get("build") or {}).get("classes") or {}).items() if isinstance(v, int) and not isinstance(v, bool)}
    return cl or None


def _declared_sheet(case: dict):
    """Sheet of a declared-stats case: damage.declared_sheet (sheet_from_benchmark + spell-path completion)."""
    level = (case.get("conditions") or {}).get("level")
    return _damage().declared_sheet(case["declared_stats"], case["engine"], level, declared_class_levels(case))


def declared_documented_rotation(case: dict):
    """Key of the documented spell rotation (data/spells/rotations.json) of a declared-stats case, or None.

    A case's own ``rotation`` field wins; otherwise a token of the case id (length >= 7, e.g. '1f0i8awr') that appears in the rotation's
    ``source`` path (the player's Google Doc) links the two [M: same document, same character]."""
    try:
        spells = importlib.import_module("ddoengine.spells")
        reg = spells.rotations()["rotations"]
    except (ImportError, OSError, KeyError, ValueError):
        return None
    if case.get("rotation") in reg:
        return case["rotation"]
    toks = [t.lower() for t in re.split(r"[-_]", str(case.get("id", ""))) if len(t) >= 7]
    for key, rot in reg.items():
        src = str(rot.get("source", "")).lower()
        if any(t in src for t in toks):
            return key
    return None


def _declared_model(case: dict, scenario_name: str, overrides: dict, targets: int = 1) -> dict:
    """Model DPS of a declared-stats case (no build file): ``damage.declared_sheet`` then ``damage.evaluate`` with the spells.py path.

    Stages: ``before`` = the legacy single-filler spell model on the same sheet (what validate saw before the integration),
    ``procs`` = same (no build, so no procs), ``actives`` = the spells.py rotation (the full value). Physical engines have one value."""
    damage = _damage()
    scenario_mod = importlib.import_module("ddoengine.scenario")
    eng = case["engine"]
    sc = scenario_mod.get(scenario_name, **overrides)
    sheet = _declared_sheet(case)
    cl = declared_class_levels(case)
    prm = {"n_targets": targets}
    if cl:
        prm["spells_class_levels"] = cl
    if damage.ENGINES[eng]["kind"] in ("melee", "ranged"):
        doc_rot = declared_documented_rotation(case)
        if doc_rot:
            prm["spells_params"] = {"rotation": doc_rot}
        return _declared_physical_model(case, eng, sheet, sc, prm)
    prm["spells_params"] = spell_case_params(case)
    full = damage.evaluate(sheet, eng, sc, params=dict(prm, spells_module=True))
    legacy = damage.evaluate(sheet, eng, sc, params=dict(prm, spells_module=False))["dps_total"]
    iv = full.get("interval")
    state = (case.get("conditions") or {}).get("boost_state")
    if state == "unknown" and isinstance(iv, dict) and iv.get("lo") is not None:
        # boost state unknown (the sheet says 'non-boosted', the test says 'boosted gear'): the default prices NO Wellspring of Power, the high end of the interval prices it
        # (E: Epic.class.xml +150 Universal Spell Power, +20 % Spell Critical Damage for 30 s of the 180 s cooldown; the window's uptime is priced by spells.wellspring_uptime)
        sp_on = dict(prm["spells_params"], wellspring=True)
        on = damage.evaluate(sheet, eng, sc, params=dict(prm, spells_module=True, spells_params=sp_on))["dps_total"]
        axes = dict(iv.get("axes") or {})
        axes["boost_wellspring"] = {"dps": on, "evidence": "E/D", "what": "Wellspring of Power active (boost state of the claim unknown)", "method": "re-solved"}
        iv = dict(iv, axes=axes, hi=max(iv["hi"], on), drivers=sorted(set(iv.get("drivers") or ()) | {"boost_wellspring"}))   # sensitivity axes (fort_on) stay out
    return {"engine": eng, "dps": full["dps_total"], "dps_rel": None,
            "stages": {"before": legacy, "procs": legacy, "actives": full["dps_total"], "multi": None},
            "confidence": "declared stats (level D)", "dps_label_engine": None, "interval": iv, "boost_state": state}


_DECLARED_BOOSTS_OFF = {"action_boost": False, "vistani_haste_boost": False, "epic_moment": False, "wellspring": False}
_DECLARED_BOOSTS_ON = {"action_boost": True, "vistani_haste_boost": True, "epic_moment": True, "wellspring": False}


def _declared_physical_model(case: dict, eng: str, sheet: dict, sc: dict, prm: dict) -> dict:
    """Model DPS of a declared-stats physical case (round 7, ranged family), priced like the posted conditions.

    * the case's ``declared_kit`` (trees, stances, weapon of the post) becomes a light build, so the actives (Hunt's End, Pluck of a String, Epic
      Moment ...), the weapon procs and the owned imbue are priced by the same modules as for a build; without a kit the sheet alone is priced;
    * ``conditions.target_fortification_range`` (level D, era of the claim) is the target's fortification interval;
    * ``conditions.boost_state``: ``included`` (the declared power / doubleshot already hold the boosts: no boost active is priced, it would count
      them twice) or ``unknown``: the default prices NO boost active, and the high end of the interval prices the Epic Moment / Action Boost actives on top;
    * ``sheet['alacrity_optional']`` and ``dual_shooter_shots`` are interval drivers of ``damage._physical_interval`` (level D).
    Returns the same dict as the spell path plus ``extras`` (the kit's priced actives / procs)."""
    from .. import declared_kit
    damage = _damage()
    cond = case.get("conditions") or {}
    sc = dict(sc)
    t = dict(sc.get("target") or {})
    rng_f = era_fortification_range(case)
    if rng_f:
        t["fortification_range"] = rng_f
    sc["target"] = t
    kit = declared_kit.kit_from_case(case)
    state = cond.get("boost_state") or ("included" if kit is None else "unknown")
    off = dict(sc, boosts=dict(_DECLARED_BOOSTS_OFF))
    on = dict(sc, boosts=dict(_DECLARED_BOOSTS_ON))
    p = dict(prm, interval_enabled="always")
    full = damage.evaluate(sheet, eng, off, params=p, build=kit)
    sheet_only = damage.evaluate(sheet, eng, off, params=dict(p, **_SHEET_ONLY), build=kit)["dps_total"]
    procs_only = damage.evaluate(sheet, eng, off, params=dict(p, **_PROCS_ONLY), build=kit)["dps_total"]
    iv = dict(full.get("interval") or {})
    total = full["dps_total"]
    if kit is not None and state == "unknown":      # "included": the declared power / doubleshot already hold the boosts, pricing the actives again would count them twice
        boosted = damage.evaluate(sheet, eng, on, params=p, build=kit)["dps_total"]
        gain = max(0.0, boosted - total)
        drivers = dict(iv.get("drivers") or {})
        drivers["boost_actives"] = {"lo": total, "hi": total + gain}
        iv.update(drivers=drivers, hi=max(iv.get("hi", total), total + gain), hi_all=iv.get("hi_all", total) + gain)
    if damage.ENGINES[eng]["kind"] == "melee":       # melee family: the interval is the JOINT re-pricing (actives and procs included) at the ends of every level-D driver, not the additive envelope
        t_hi = dict(t, fortification=(rng_f[0] if rng_f else t.get("fortification")))
        t_lo = dict(t, fortification=(rng_f[1] if rng_f else t.get("fortification")))
        sh_lo = copy.deepcopy(sheet)
        sh_lo["values"].pop("shield_bash_hit", None) if isinstance(sh_lo.get("values"), dict) else None
        hi_ev = damage.evaluate(sheet, eng, dict(on if state == "unknown" else off, target=t_hi), params=dict(p, shield_bash_cooldown_s=0.0), build=kit)["dps_total"]
        lo_ev = damage.evaluate(sh_lo, eng, dict(off, target=t_lo), params=p, build=kit)["dps_total"]
        iv.update(lo=min(total, lo_ev), hi=max(total, hi_ev, iv.get("hi", total)), joint=True)
    iv.setdefault("default", total)
    return {"engine": eng, "dps": total, "dps_rel": None,
            "stages": {"before": sheet_only, "procs": procs_only, "actives": total, "multi": None},
            "confidence": "declared stats (level D)", "dps_label_engine": None, "interval": iv or None,
            "declared_kit": None if kit is None else {"source": (case.get("declared_kit") or {}).get("source"), "warnings": kit.warnings,
                                                       "terms": full.get("terms")},
            "boost_state": state, "drivers": sorted((iv.get("drivers") or {}).keys())}


def _interval_of(m: dict):
    """[lo, hi] of the model DPS when the evaluation carries one (``interval`` key of damage.evaluate, round 7 WP3/WP5), else None."""
    iv = m.get("interval") if isinstance(m, dict) else None
    if isinstance(iv, dict) and all(isinstance(iv.get(k), (int, float)) for k in ("lo", "hi")):   # damage.evaluate: {default, lo, hi, ...}
        return [float(iv["lo"]), float(iv["hi"])]
    if isinstance(iv, (list, tuple)) and len(iv) == 2 and all(isinstance(x, (int, float)) for x in iv):
        return [float(iv[0]), float(iv[1])]
    return None


def _parse_model_output(case: dict, declared: bool, name: str, ov: dict, label, targets: int, model, loader) -> dict:
    """Model figures of one case: the injected ``model`` callable, else the declared-stats model, else the build-file model."""
    if declared:
        return model(None, name, ov, label) if model else _declared_model(case, name, ov, targets)
    build = (loader or _default_loader)(case["build_ref"])
    return model(build, name, ov, label) if model else _default_model(build, name, ov, label, targets, case)


def _era_conversion(case: dict, ov: dict, skull, kind: str) -> dict:
    """Reaper era factor of a pre-U81.4 claim; the identity conversion for later parses."""
    return (reaper_era_factor(skull, ov.get("content", "quests"), kind) if case.get("era") in PRE_REAPER_ERAS
            else {"factor": 1.0, "convertible": True, "note": "U81.4+ parse: no conversion"})


def _parse_notes_head(row: dict, era: dict, skull) -> list:
    """First notes of a parse row: era conversion, mixed dates of the stats sheet, exclusion from the aggregates."""
    notes = [era["note"]] if skull else []
    if row["mixed_dates"]:
        notes.append(f"stats sheet quotes several dates ({', '.join(row['mixed_dates'])}): stats and claim may not describe the same state of the character")
    why_ex = exclusion_reason(row)
    if why_ex:
        notes.append(f"left out of the aggregates: {why_ex}")
    return notes


def _parse_notes_tail(notes: list, case: dict, declared: bool, label, m: dict) -> None:
    """Append (in place) the notes of a convertible row: declared-stats input, engine mismatch, pre-U81.4 caveat."""
    if declared:
        notes.append("declared stats (no build): sheet from damage.declared_sheet, " + (
            "procs / actives / imbue of the case's declared kit (the trees, stances and weapon the post lists), boost state and target fortification as intervals"
            if case.get("declared_kit") else "no procs and no actives (the case lists no kit)"))
    if label and m["engine"] != label:
        notes.append(f"engine detected as {m['engine']}, case labelled {label}")
    if case.get("era") in PRE_REAPER_ERAS:
        notes.append("pre-U81.4 parse: other rule changes (doublestrike cap, proc nerfs) are not convertible")


def evaluate_parse(case: dict, model=None, loader=None) -> dict:
    """Compare one bronze case with the simulated parse. status: ok, not_dps, no_build, skipped, error."""
    row = {"id": case["id"], "name": case.get("name"), "era": case.get("era"), "engine_label": case.get("engine"),
           "build_ref": case.get("build_ref"), "status": "ok", "notes": []}
    obs, why = parse_observation(case)
    if obs is None:
        return dict(row, status=why)
    declared = not case.get("build_ref") and bool(case.get("declared_stats")) and case.get("engine") in _damage().ENGINES
    if not case.get("build_ref") and not declared:
        return dict(row, status="no_build", real=obs["real"])
    name, ov, problem = parse_conditions(case)
    if problem:
        return dict(row, status="skipped", real=obs["real"], notes=[problem])
    label = case.get("engine")
    targets = case_targets(case)
    row["input"] = "declared_stats" if declared else "build_ref"
    row["unit"] = unit_key(case)
    row["bound"], row["derived_from"] = obs.get("bound"), obs.get("derived_from")
    row["mixed_dates"] = mixed_date_sheet(case)
    if declared:
        row["build_ref"] = "declared:" + row["unit"]
    try:
        m = _parse_model_output(case, declared, name, ov, label, targets, model, loader)
    except Exception as exc:  # noqa: BLE001 - any failure of the model is recorded on the row (status "error"), the run continues
        return dict(row, status="error", real=obs["real"], notes=[f"{type(exc).__name__}: {exc}"])
    group = engine_group(label) or engine_group(m["engine"])
    kind = "spell" if group in ("spell", "ki") else "physical"
    skull = ov.get("skull", 0)
    era = _era_conversion(case, ov, skull, kind)
    notes = _parse_notes_head(row, era, skull)
    if not era["convertible"]:
        return dict(row, status="skipped", real=obs["real"], notes=notes)
    real_norm = obs["real"] * era["factor"]
    label_dps = m.get("dps_label_engine") if m.get("dps_label_engine") is not None else m["dps"]
    _parse_notes_tail(notes, case, declared, label, m)
    return dict(row, scenario=name, overrides=ov, skull=skull, engine=m["engine"], group=group,
                real=obs["real"], real_lo=obs["lo"], real_hi=obs["hi"], era_factor=era["factor"], real_norm=real_norm,
                model_dps=m["dps"], model_dps_label=label_dps, dps_rel=m.get("dps_rel"), confidence=m.get("confidence"),
                stages=m.get("stages"), targets=targets, target_mode=(case.get("conditions") or {}).get("target_mode"),
                model_interval=_interval_of(m), ratio=m["dps"] / real_norm if real_norm else None,
                ratio_label=label_dps / real_norm if real_norm else None,
                log_error=math.log(label_dps / real_norm) if (real_norm and label_dps and label_dps > 0) else None, notes=notes)


def _geo(xs):
    """Geometric mean of positive numbers."""
    return math.exp(sum(math.log(x) for x in xs) / len(xs))


def _per_build(rows: list, split_era: bool = False) -> list:
    """One entry per distinct (build, scenario, overrides) (and era when split_era): claims on the same build UNDER THE SAME
    CONDITIONS are averaged (geometric) and compared with the model value of those conditions. Two cases of one build with
    different skull, stances or scenario stay separate entries (the model value is a function of the conditions).
    Each entry keeps the ratio of every individual claim (``claim_ratios``) because averaging claims that disagree can
    hide the spread (two claims of 25k and 35k for one build average to 29.6k, whose ratio is not any claim's ratio).
    """
    by: dict = {}
    for r in rows:
        cond = (r.get("scenario"), json.dumps(r.get("overrides") or {}, sort_keys=True, default=_default))
        key = (r["build_ref"],) + cond + ((r["era"],) if split_era else ())
        by.setdefault(key, []).append(r)
    out = []
    for rs in by.values():
        ref = rs[0]["build_ref"]
        eras = {r["era"] for r in rs}
        label = [r["model_dps_label"] / r["real_norm"] for r in rs if r["real_norm"] and r["model_dps_label"]]
        out.append({"build_ref": ref, "ids": [r["id"] for r in rs], "group": rs[0]["group"], "era": rs[0]["era"] if len(eras) == 1 else "mixed",
                    "real": _geo([r["real_norm"] for r in rs]), "model": rs[0]["model_dps"],
                    "model_label": rs[0]["model_dps_label"], "n_claims": len(rs), "claim_ratios": label,
                    "scenario": rs[0].get("scenario"), "overrides": rs[0].get("overrides") or {}})
    return out


def _group_stats(builds: list) -> dict:
    """Ratio, scale factor and residual spread for a list of per-build entries (ratio uses the label-engine model DPS)."""
    n = len(builds)
    if not n:
        return {"n_builds": 0}
    ln = [math.log(b["model_label"] / b["real"]) for b in builds if b["model_label"] and b["model_label"] > 0]
    if not ln:
        return {"n_builds": n, "note": "model DPS is zero"}
    med = quantile(ln, 0.5)
    claims = [x for b in builds for x in b.get("claim_ratios", [])]
    resid = [x - med for x in ln]
    return {"n_builds": n, "anecdotal": n < SMALL_N,
            "median_ratio": math.exp(med), "scale_factor": math.exp(-med),   # multiply model DPS by this to match
            "residual_ln_mad": quantile([abs(x) for x in resid], 0.5),
            "residual_ln_max": max(abs(x) for x in resid), "residual_ln_range": max(resid) - min(resid),
            "min_ratio": math.exp(min(ln)), "max_ratio": math.exp(max(ln)),
            # per-claim spread: every individual claim, NOT averaged per build (the per-build ratios above are)
            "n_claims": len(claims), "claim_min_ratio": min(claims) if claims else None,
            "claim_max_ratio": max(claims) if claims else None}


def _rank_stats(builds: list) -> dict:
    """Spearman and Kendall (tau-a) of model vs real over per-build entries; None below 3 builds."""
    n = len(builds)
    if n < 3:
        return {"n_builds": n, "spearman": None, "kendall": None, "anecdotal": True}
    mod, real = [b["model_label"] for b in builds], [b["real"] for b in builds]
    return {"n_builds": n, "spearman": spearman(mod, real), "kendall": kendall_tau(mod, real), "anecdotal": n < SMALL_N}


def parse_metrics(rows: list) -> dict:
    """Absolute ratios, ranking agreement and single-scale-factor calibration, overall, per group and per era."""
    ok = stat_rows(rows)
    builds = _per_build(ok)
    out = {"n_cases": len(ok), "n_builds": len(builds), "overall": _group_stats(builds), "overall_rank": _rank_stats(builds),
           "by_group": {}, "by_era": {}, "calibration": {}}
    for g in GROUPS:
        bs = [b for b in builds if b["group"] == g]
        if bs:
            out["by_group"][g] = dict(_group_stats(bs), rank=_rank_stats(bs))
    era_builds = _per_build(ok, split_era=True)
    for era in sorted({b["era"] or "?" for b in era_builds}):
        out["by_era"][era] = _group_stats([b for b in era_builds if (b["era"] or "?") == era])
    out["multi_claim_builds"] = [{"build_ref": b["build_ref"], "ids": b["ids"], "n_claims": b["n_claims"],
                                  "claim_min_ratio": min(b["claim_ratios"]), "claim_max_ratio": max(b["claim_ratios"]),
                                  "averaged_ratio": b["model_label"] / b["real"] if b["real"] else None}
                                 for b in builds if b["n_claims"] > 1 and b["claim_ratios"]]
    out["engine_mismatch"] = [{"id": r["id"], "detected": r["engine"], "label": r["engine_label"]}
                              for r in ok if r["engine_label"] and r["engine"] != r["engine_label"]]
    # Calibration: one global factor vs one factor per group; the residual spread after each says whether a single
    # scale is enough. Under SMALL_N builds the comparison is anecdotal and is flagged as such.
    g_all = out["overall"]
    if builds and g_all.get("scale_factor"):
        ln_all = math.log(g_all["scale_factor"])
        res_global, res_group = [], []
        for b in builds:
            if not b["model_label"] or b["model_label"] <= 0:
                continue
            x = math.log(b["real"] / b["model_label"])
            res_global.append(x - ln_all)
            gs = out["by_group"].get(b["group"], {})
            res_group.append(x - (math.log(gs["scale_factor"]) if gs.get("scale_factor") else ln_all))
        out["calibration"] = {
            "global_scale_factor": g_all["scale_factor"],
            "global_residual_ln_max": max((abs(x) for x in res_global), default=None),
            "per_group_residual_ln_max": max((abs(x) for x in res_group), default=None),
            "per_group_factors": {g: s.get("scale_factor") for g, s in out["by_group"].items()},
            "single_factor_enough": None if len(builds) < SMALL_N else max(abs(x) for x in res_global) <= math.log(1.3),
            "anecdotal": len(builds) < SMALL_N,
            "note": ("Proposal only, not written into damage.py. A factor maps model units to reported DPS and mixes everything "
                     "the model leaves out (actives, buffs, procs, debuffs, target setup), not one cause."),
        }
    return out
