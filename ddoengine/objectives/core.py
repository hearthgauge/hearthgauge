"""``_evaluate_core``: the access- and weights-independent part of an EvalResult (legality, O1 DPS, O2 EHP, verdict, O3 kit, guards, tier 2),
with its building blocks: the reference-kit objective, the world sweep, the ablation, the ``full`` block, flags and novelty.
Depends on ``envelope``, ``sheets``, ``identity``, ``intent_model`` and ``base``.
"""
from __future__ import annotations

import dataclasses
import json
import os
import time
from collections import OrderedDict

from . import envelope as _envelope
from . import sheets as _sheets
from .base import (
    BOSS_FORTS, EHP_FLOOR_FRAC, ENGINE_DISPERSION, ENVELOPE_RHO, FLAGS_REVIEW_EXCLUDED, GAP_FRAGILE, GLASS_UNSUPPORTED_DPS, KB_MIN_POOL,
    NOVEL_FRACTION, STAT_KEYS, STAT_OUTSIDE, TIER2_PARAMS, _compress, tier2_params,  # noqa: F401 (TIER2_PARAMS: kept importable from here)
)
from .sheets import role_sheet, _components, _gear_result, _legal_gate, _spell_power_max, _stat_values, gear_requirement_errors, get_scenario, robust_ehp, role_of
from .intent_model import Intent, content_use
from .identity import fingerprint, versions_key
from .envelope import _scenario_of_label, credited, d_split, fort_label


# --------------------------------------------------------------------------- the kit objective (O3)
_KIT_MEMO: OrderedDict = OrderedDict()


#: Counters of the candidate-sheet reuse (``reused``: the kit sheet was the candidate's own, ``computed``: it was computed, ``checked``: check-mode comparisons).
KIT_SHEET_STATS = {"reused": 0, "computed": 0, "checked": 0}


def _same_gear(a, b) -> bool:
    """True when two resolved gears are the same object or compare equal field by field (``GearResult`` is a dataclass: ``==`` covers every field a sheet reads)."""
    return a is b or (a is not None and b is not None and a == b)


def _kit_sheet(build, kb, sc, data, cand):
    """Sheet of the kit build ``kb``: the candidate's own sheet when ``cand`` proves it is the same computation, else ``compute_sheet``.

    ``cand`` is ``(build, scenario, sheet)`` of the candidate as ``compute_sheet`` returned it (reuse needs the same build object and scenario object). ``kb`` is ``build`` with another
    ``gear_text`` only (``dataclasses.replace``) and ``stats.compute`` reads the text only when no ``GearResult`` is given (``resolve_gear``), so
    when both resolve to equal gears, with the same scenario, the sheets are equal. The candidate sheet is read only by ``damage.relative`` here.
    Set ``DDO_KIT_SHEET_CHECK=1`` to compute the kit sheet too and raise on any difference."""
    if cand is not None and cand[0] is build and cand[1] is sc:
        raw = getattr(build, "raw", None) or {}
        if not raw.get("embedded_items") and getattr(build, "gear_text", None):
            gk, gc = _sheets._gear_result(kb, sc, data), _sheets._gear_result(build, sc, data)
            if gk is not None and _same_gear(gk, gc):
                sheet = cand[2]
                if os.environ.get("DDO_KIT_SHEET_CHECK"):
                    KIT_SHEET_STATS["checked"] += 1
                    fresh = _sheets.compute_sheet(kb, sc, data)
                    if fresh != sheet:
                        raise AssertionError("kit sheet differs from the candidate sheet with equal gear. Fix: keep the kit path on compute_sheet "
                                             "for this case and find the field that differs (stats.compute reads something besides the GearResult).")
                KIT_SHEET_STATS["reused"] += 1
                return sheet
    KIT_SHEET_STATS["computed"] += 1
    return _sheets.compute_sheet(kb, sc, data)


def _kit_objective(build, intent, sc, data, cand=None) -> dict:
    """DPS_rel of the same skeleton with the engine's reference kit as gear (design D3), memoised per skeleton.

    The kit goes in through ``gear_text`` (not through ``scenario["reference_kit"]``, which leaves procs on the build's own
    gear). An engine without a kit is evaluated with no gear at all and flagged ``kit_unavailable``.
    """
    from .. import damage, gear
    engine = intent.engine
    key = (fingerprint(build, skeleton=True), versions_key(), intent.eval_key())
    if key in _KIT_MEMO:
        _KIT_MEMO.move_to_end(key)
        return dict(_KIT_MEMO[key])
    kit = gear.load_kits().get(engine)
    text = gear.kit_text(kit, engine) if kit else None
    kb = dataclasses.replace(build, gear_text=text)
    sheet = _kit_sheet(build, kb, sc, data, cand)
    rel = damage.relative(sheet, engine, sc)
    out = {"available": bool(kit), "mid": rel["dps_rel"] or 0.0, "lo": rel["dps_rel_lo"] or 0.0, "hi": rel["dps_rel_hi"] or 0.0}
    _KIT_MEMO[key] = out
    while len(_KIT_MEMO) > 20000:
        _KIT_MEMO.popitem(last=False)
    return dict(out)


# --------------------------------------------------------------------------- tier 2: build-aware model, worlds, ablation
_ENGINE_ONLY = {"thrower_81_4_factor": ("thrower",), "thrower_apm_cap": ("thrower",), "repeater_apm": ("repeater",),
                "bash_chance": ("melee-snb", "tank"), "bash_w": ("melee-snb", "tank"), "perfect_twf": ("melee-twf", "handwraps"),
                "offhand_ds_mode": ("melee-twf", "handwraps"), "ki": ("ki-caster",), "eb": ("warlock-eb",)}
_CASTER_ONLY = ("spell_crit_form",)
_CASTER_PARAMS = ("spell_crit_form", "alacrity_passive_cap", "helpless_mode", "dr_applies_to", "eb", "ki")
#: Alternatives of the procs / actives tables swept one at a time in tier 2 (level D: no source gives a range) [D] 2026-11-06.
_EXTRA_WORLDS = (("procs.dr_applies", {"procs_params": {"dr_applies": True}}),
                 ("procs.assume_conditions", {"procs_params": {"assume_conditions": True}}),
                 ("actives.riders_off", {"actives_params": {"riders_on_actives": False}}),
                 ("actives.ability_offhand_off", {"actives_params": {"ability_offhand": False}}),
                 ("actives.doublestrike_none", {"actives_params": {"ability_doublestrike": "none"}}),
                 ("actives.doublestrike_all", {"actives_params": {"ability_doublestrike": "all"}}),
                 ("include_actives=False", {"include_actives": False}),
                 ("include_procs=False", {"include_procs": False}))


def world_table(engine: str) -> list:
    """One-at-a-time model worlds for ``engine``: [(label, params)] from damage._ALT_PARAMS, damage.PARAM_RANGES endpoints
    (``n_targets`` excluded: the sweep is single target) and the procs / actives alternatives above. Parameters that cannot
    change the engine's number (thrower factors for a bow...) are left out."""
    from .. import damage
    spec = damage.ENGINES[engine]
    caster = spec["kind"] == "caster"
    seen, out = set(), []

    def add(label, params):
        k = json.dumps(params, sort_keys=True, default=str)
        if k not in seen:
            seen.add(k)
            out.append((label, params))

    def relevant(name):
        if name in _ENGINE_ONLY:
            return engine in _ENGINE_ONLY[name]
        if caster:
            return name in _CASTER_PARAMS
        return name not in _CASTER_ONLY

    for name, extra in damage._ALT_PARAMS:
        if relevant(name):
            add(f"alt:{name}={list(extra.values())[0]}", dict(extra))
    for name, (lo, hi) in damage.PARAM_RANGES.items():
        if name == "n_targets" or not relevant(name):
            continue
        for v in (lo, hi):
            if v != damage.PARAMS[name][0]:          # the default world is the mid world: do not evaluate it twice
                add(f"range:{name}={v}", {name: v})
    if not caster:            # procs and actives are not priced for caster engines (damage.PARAMS caster_actives, procs.py)
        for label, extra in _EXTRA_WORLDS:
            add(label, extra)
    return out


def _eff_of(terms: dict, policy: str) -> float:
    core, d = d_split(terms)
    return credited(core, d, policy)[0]


def _ref_extra(details: dict | None, with_build: bool = True) -> dict:
    """Reference-side params of ``damage._relative``: a build priced by the spell model is divided by a reference priced by the same model."""
    md = details or {}
    return {"spells_sheet_ref": "model"} if (md.get("spell_sheet_model") or (with_build and md.get("spell_model_used"))) else {}


def _worlds(b, intent, sheet, sc, eff0: float, ref0: float) -> dict:
    """Tier-2 world sweep: the build-aware DPS_eff in each world divided by the synthetic reference of the SAME world (AG7)."""
    from .. import damage
    engine = intent.engine
    ref_sheet = damage.ENGINES[engine]["ref"]
    r0 = eff0 / ref0 if ref0 > 0 else None
    ref_key = damage.reference_key(engine, sc, None, ref_sheet)       # the reference side does not depend on the build: priced once per world and run
    rows, failed = [], []
    for label, params in world_table(engine):
        try:
            ev = damage.evaluate(sheet, engine, sc, build=b, params=tier2_params(damage, engine, sc, params))
            base = {k: v for k, v in params.items() if k not in ("procs_params", "actives_params")}
            ref = damage.reference_dps(ref_sheet, engine, sc, None, dict(base, **_ref_extra(ev.get("details"))), ref_key)
        except (ValueError, KeyError, TypeError) as exc:
            failed.append(f"{label}: {type(exc).__name__}: {str(exc)[:80]}")
            continue
        eff = _eff_of(ev["terms"], intent.d_policy)
        rows.append({"world": label, "eff": eff, "ref": ref, "ratio": (eff / ref) if ref > 0 else None})
    ratios = [r["ratio"] for r in rows if r["ratio"] is not None]
    if r0 is None or not ratios:
        return {"n": len(rows), "lo": None, "mid": r0, "hi": None, "worst": None, "failed": failed}
    lo, hi = min(ratios + [r0]), max(ratios + [r0])
    worst = min(rows, key=lambda r: (r["ratio"] if r["ratio"] is not None else float("inf"), r["world"]))
    return {"n": len(rows), "lo": lo, "mid": r0, "hi": hi, "lo_factor": lo / r0, "hi_factor": hi / r0,
            "worst": {"world": worst["world"], "ratio": worst["ratio"]}, "failed": failed}


def _ablation(b, intent, sc, data, eff0: float, scale: float) -> list:
    """Leave-one-item-out: [(slot, item, delta)] of the 3 items whose removal loses the most DPS_eff (delta in KB-median units)."""
    from .. import damage, gear, stats
    base = _gear_result(b, sc, data)
    if base is None or not b.gear_text:
        return []
    entries = gear.parse(b.gear_text)
    chosen = base.gear_set
    by_name = {rec["item"]: slot for slot, rec in base.slots.items()}
    rows = []
    for i, e in enumerate(entries):
        if e.get("slot_header") != chosen or not e.get("item"):
            continue
        sub = entries[:i] + entries[i + 1:]
        gr = gear.resolve(sub, int(b.level or 36), data, gear_set=chosen, rare=sc.get("rare", False), guess=sc.get("gear_guess"))
        sh = stats.compute(b, sc, gear=gr)
        ev = damage.evaluate(sh, intent.engine, sc, build=b, params=tier2_params(damage, intent.engine, sc))
        delta = (eff0 - _eff_of(ev["terms"], intent.d_policy)) / scale
        matched = gear.match_item(e["item"], data)[0]
        rows.append((by_name.get(matched, "?"), e["item"], delta))
    rows.sort(key=lambda r: (-r[2], r[0], r[1]))
    return rows[:3]


def _d_stats(sheet: dict) -> dict:
    """Numeric value of every sheet stat whose evidence level is D (spell_power, temp_hp, skills, intimidate...): decompose lists the ones that moved."""
    out = {}
    for k, lv in (sheet.get("levels") or {}).items():
        if lv != "D":
            continue
        v = sheet["values"].get(k)
        if k == "spell_power":
            out[k] = _spell_power_max(sheet["values"])
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = float(v)
        elif isinstance(v, dict):
            nums = [x for x in v.values() if isinstance(x, (int, float))]
            out[k] = float(sum(nums)) if nums else 0.0
    return out


def _full_block(b, intent, sheet, sc, rel, env_ok: bool, data, sweeps: bool) -> dict:
    """Everything tier 2 adds (design 4.2 step 9), JSON-safe."""
    from .. import damage
    engine = intent.engine
    ev = damage.evaluate(sheet, engine, sc, build=b, params=tier2_params(damage, engine, sc))
    core, d = d_split(ev["terms"])
    eff, d_counted = credited(core, d, intent.d_policy)
    levels = {k: ev["levels"].get(k) for k in damage.TERMS}
    kbenv = _envelope.kb_envelope(engine, scenario=intent.scenario, full=True) if env_ok else None
    kb = ((kbenv or {}).get("full") or {}).get(intent.scenario)
    kbref = kb["eff_median"][intent.d_policy] if kb else None
    ref0 = rel["dps_ref"] or 0.0
    ref_ratio = eff / ref0 if ref0 > 0 else None
    ratio_kb = eff / kbref if kbref else None
    per = {intent.scenario: {"total": float(ev["dps_total"]), "terms": {k: float(v) for k, v in ev["terms"].items()},
                             "levels": levels, "eff": eff, "ratio": ratio_kb if ratio_kb is not None else ref_ratio}}
    block = {"primary": intent.scenario, "core": core, "d_raw": d, "d_counted": d_counted, "d_share": (d_counted / eff) if eff > 0 else 0.0, "eff": eff,
             "ratio_kb": ratio_kb, "ref_ratio": ref_ratio, "kbref": kbref, "per_scenario": per, "levels": levels,
             "terms": {k: float(v) for k, v in ev["terms"].items()}, "worlds": None, "slots": None,
             "d_stats": _d_stats(sheet),
             "kb_d_over_core": (kb or {}).get("d_over_core"), "kb_dispersion": (kb or {}).get("dispersion"), "robust": None, "assumptions": list(ev["assumptions"])[:12]}
    robust, robust_name = per[intent.scenario]["ratio"], intent.scenario
    if sweeps:
        for fort in sorted(set(BOSS_FORTS) | set(intent.boss_forts)):
            label = fort_label(fort)
            scf = _scenario_of_label(label)
            evf = damage.evaluate(sheet, engine, scf, build=b, params=tier2_params(damage, engine, scf))
            corf, df = d_split(evf["terms"])
            efff, _ = credited(corf, df, intent.d_policy)
            fenv = _envelope.kb_envelope(engine, scenario=intent.scenario, full=label) if env_ok else None
            medf = (((fenv or {}).get("full") or {}).get(label) or {}).get("eff_median", {}).get(intent.d_policy)
            ratio_f = efff / medf if medf else None
            per[label] = {"total": float(evf["dps_total"]), "terms": {k: float(v) for k, v in evf["terms"].items()},
                          "levels": {k: evf["levels"].get(k) for k in damage.TERMS}, "eff": efff, "ratio": ratio_f}
            if ratio_f is not None and robust is not None and ratio_f < robust:
                robust, robust_name = ratio_f, label
        block["worlds"] = _worlds(b, intent, sheet, sc, eff, ref0)
    block["robust"] = {"value": robust, "scenario": robust_name}
    return block


def _ablate(b, intent, sc, data, block: dict) -> None:
    scale = block["kbref"] or block["eff"] or 1.0
    block["slots"] = _ablation(b, intent, sc, data, block["eff"], scale)


# --------------------------------------------------------------------------- evaluate
FLAG_ORDER = ("above_kb_envelope", "engine_dispersion", "engine_unsupported", "fragile_to_assumptions", "d_share_gt_50",
              "glass_cannon", "stat_outside_kb", "novel", "kit_unavailable", "interval_degenerate", "gear_inadequate", "engine_mismatch", "engine_ambiguous",
              "caster_rotation_D", "final_uncalibrated", "leveling_dead_zone", "final_gated", "final_unavailable", "review")


def _ordered_flags(flags) -> list:
    s = set(flags) - {"review"}
    out = [f for f in FLAG_ORDER if f in s and f != "review"] + sorted(s - set(FLAG_ORDER))
    if any(f not in FLAGS_REVIEW_EXCLUDED for f in out):
        out.append("review")
    return out


def _novelty(build, env) -> dict | None:
    if not env:
        return None
    comp = _components(build)
    known = env["components"]
    by_kind, absent, total = {}, 0, 0
    for kind, items in comp.items():
        ks = set(known.get(kind, ()))
        miss = [x for x in items if x not in ks]
        by_kind[kind] = {"n": len(items), "absent": len(miss)}
        absent += len(miss)
        total += len(items)
    return {"fraction": (absent / total) if total else 0.0, "n": total, "absent": absent, "by_kind": by_kind}


def _illegal_core(res: dict, t: dict, lg: dict) -> dict:
    zero = {"mid": 0.0, "lo": 0.0, "hi": 0.0}
    res.update({"evaluated": False, "dps": dict(zero, ref=None, gap=0.0, level="D", capped=False, raw=dict(zero), terms={}, levels={},
                                                full=None),
                "ehp": {"value": 0.0, "ratio": 0.0, "grid": {}, "skull": None, "level": "C"},
                "gear": {"kit_available": False, "dps_kit_rel": 0.0, "independence": 0.0, "top_items": None},
                "verdict": {"verdict": "not viable", "level": "D", "reasons": ["not evaluated: the build is illegal"],
                            "clipped": False, "gear_ok": False, "skull": (0, 0, 0), "bounds": None},
                "obj": {"dps": dict(zero), "ehp": 0.0, "gear": dict(zero)}, "flags": [], "novelty": None})
    t["total"] = sum(t.values())
    res["timings"] = t
    return res



def _core_legality(b, intent: Intent, access, data, legal_gate: bool) -> tuple[dict, dict]:
    """(legality verdict, scenario): the gate (when on), then the item race / construct / feat requirements (review F3)."""
    if legal_gate:
        lg = _legal_gate(b, access, data)
    else:
        lg = {"ok": True, "errors": [], "warnings": [], "violation": 0.0, "backend": "skipped"}
    sc = get_scenario(intent.scenario)
    if legal_gate and lg["ok"]:
        errs = gear_requirement_errors(b, sc, data)         # review F3: item race / construct / feat requirements
        if errs:
            lg = dict(lg, ok=False, errors=list(lg["errors"]) + errs, violation=float(lg["violation"]) + len(errs))
    return lg, sc


def _core_o1(damage, score, sheet, sc: dict, engine: str, env, env_ok: bool, flags: set, t: dict) -> tuple:
    """O1: sheet-only DPS_rel compressed above the envelope. Returns (rel, raw, cap1, o1, dps); sets timings["damage"] and the
    flags ``above_kb_envelope`` / ``fragile_to_assumptions``. ``damage`` and ``score`` are the late-imported engine modules."""
    clock = time.perf_counter
    t0 = clock()
    rel = damage.relative(sheet, engine, sc)
    t["damage"] = clock() - t0
    raw = {"mid": float(rel["dps_rel"] or 0.0), "lo": float(rel["dps_rel_lo"] or 0.0), "hi": float(rel["dps_rel_hi"] or 0.0)}
    cap1 = ENVELOPE_RHO * env["dps_rel"]["max"] if env_ok else None
    comp = {k: _compress(v, cap1) for k, v in raw.items()}
    o1 = {k: v[0] for k, v in comp.items()}
    capped = comp["mid"][1]
    if capped or comp["hi"][1]:
        flags.add("above_kb_envelope")
    gap = (raw["mid"] - raw["lo"]) / raw["mid"] if raw["mid"] > 0 else 0.0
    if gap > GAP_FRAGILE:
        flags.add("fragile_to_assumptions")
    terms_b = {k: float(v) for k, v in rel["terms_build"].items()}
    dps = {**o1, "ref": float(rel["dps_ref"] or 0.0), "gap": gap, "level": score._dps_rel_level(rel), "capped": bool(capped),
           "raw": raw, "terms": terms_b, "levels": {k: rel["levels"].get(k) for k in terms_b}, "full": None, "idx": rel["dps_idx"]}
    return rel, raw, cap1, o1, dps


def _core_ehp(sheet, role: str, intent: Intent, env, env_ok: bool, flags: set) -> tuple[dict, float, dict | None]:
    """O2: robust EHP at the intent skull against the KB pool. Returns (ehp block, compressed ratio o2, envelope the ratio was taken against)."""
    skull = intent.skull
    try:
        best, grid = robust_ehp(sheet, role)
        e_val = best.get(skull, 0.0)
        grid_s = {k: v.get(skull) for k, v in grid.items()}
    except ValueError:
        e_val, grid_s = 0.0, {}
        flags.add("no_hp")
    base_env = env if env_ok else _envelope.kb_envelope("*", scenario=intent.scenario)
    stat_e = ((base_env or {}).get("ehp") or {}).get(str(skull))
    if stat_e and stat_e["median"] > 0:
        ratio_raw = e_val / stat_e["median"]
        cap2 = ENVELOPE_RHO * stat_e["max"] / stat_e["median"]
        o2, c2 = _compress(ratio_raw, cap2)
        if c2:
            flags.add("above_kb_envelope")
    else:
        ratio_raw, o2, c2 = 0.0, 0.0, False
    floor = (EHP_FLOOR_FRAC * stat_e["p10"]) if (stat_e and stat_e.get("p10")) else None
    ehp = {"value": e_val, "ratio": o2, "ratio_raw": ratio_raw, "capped": bool(c2), "grid": grid_s, "skull": skull, "level": "C",
           "pool": "engine" if env_ok else "all-engines", "floor": floor}
    return ehp, o2, base_env


def _core_verdict(gear, score, survival, sheet, sc: dict, engine: str, role: str, env_ok: bool, rel: dict, raw: dict, cap1, flags: set) -> dict:
    """The verdict block (DPS clipped at the envelope: AG14); sets the flags ``no_hp`` and ``gear_inadequate``.
    ``gear``, ``score`` and ``survival`` are the late-imported engine modules."""
    clipped = bool(env_ok and cap1 and raw["hi"] > cap1)
    idx = float(rel["dps_idx"] or 0.0)
    if clipped and raw["mid"] > cap1:
        idx *= cap1 / raw["mid"]
    vd = {k: (min(v, cap1) if clipped else v) for k, v in raw.items()}
    try:
        surv = survival.evaluate(sheet, sc, idx, {"role": role})
        sk = tuple(surv["skull"]["solo_current"] or (0, 0, 0))
        guards = surv["guards"]
    except ValueError:
        sk, guards = (0, 0, 0), []
        flags.add("no_hp")
    tank = survival.tank_verdict(sheet, sc) if role == "tank" else None      # round 7, design 2.6 E7: a tank is judged on EHP_time and TTL
    ver = score.verdict(engine, vd, sk, guards, sheet.get("coverage"), tank=tank)
    th = ver["thresholds"]
    exempt = engine in th["damage_exempt_engines"]
    verdict = {"verdict": ver["verdict"], "level": ver["level"], "reasons": list(ver["reasons"]), "clipped": clipped,
               "gear_ok": bool(ver["gear_adequate"]), "survival_axis": ver["survival_axis"], "damage_axis": ver["damage_axis"],
               "skull": sk, "bounds": {"skull_viable_mid": th["skull_viable_mid"], "dps_rel_viable": th["dps_rel_viable"],
                                       "exempt": bool(exempt)}}
    if tank:
        verdict["tank"] = {k: tank[k] for k in ("verdict", "ehp_time", "ttl", "threshold", "t_pull", "skull", "guard_warnings")}
    cov = (sheet.get("coverage") or {}).get("gear") or {}
    if not (ver["gear_adequate"] and gear.gear_adequate(cov)):
        flags.add("gear_inadequate")
    return verdict


def _core_kit(b, intent: Intent, sc: dict, data, need_kit: bool, cap1, o1: dict, flags: set, cand=None) -> tuple[dict | None, dict]:
    """O3: gear-robust DPS (the skeleton priced with the engine's reference kit). Returns (kit objective or None, gear block)."""
    gear_obj, gear_res = None, {"kit_available": None, "dps_kit_rel": None, "independence": None, "top_items": None}
    if need_kit:
        k = _kit_objective(b, intent, sc, data, cand)
        kc = {x: _compress(k[x], cap1)[0] for x in ("mid", "lo", "hi")}
        gear_obj = kc
        gear_res = {"kit_available": k["available"], "dps_kit_rel": kc["mid"], "dps_kit_rel_lo": kc["lo"], "dps_kit_rel_hi": kc["hi"],
                    "independence": min(1.0, max(0.0, kc["mid"] / o1["mid"])) if o1["mid"] > 0 else 0.0, "top_items": None}
        if not k["available"]:
            flags.add("kit_unavailable")
    return gear_obj, gear_res


def _core_guards(b, sheet, env, env_ok: bool, base_env, raw: dict, flags: set) -> tuple[dict, dict, dict | None]:
    """Guards from the KB envelope (stat outside the KB, glass cannon, novelty, dispersion). Returns (stat values, stats outside, novelty)."""
    sv = _stat_values(sheet)
    if env_ok:
        st = env["stats"]
        out_of = {k: [sv[k], st[k]["max"]] for k in STAT_KEYS if st[k]["max"] > 0 and sv[k] > STAT_OUTSIDE * st[k]["max"]}
        if out_of:
            flags.add("stat_outside_kb")
        pct = env["dps_rel"]
        if raw["mid"] > pct["p90"] and any(sv[k] < st[k]["p10"] for k in ("hp", "prr", "mrr_eff")):
            flags.add("glass_cannon")
        nov = _novelty(b, env)
        if nov and nov["fraction"] > NOVEL_FRACTION:
            flags.add("novel")
        if (env.get("dispersion") or 0) > ENGINE_DISPERSION:
            flags.add("engine_dispersion")
    else:
        out_of, nov = {}, None
        # Review F5: no engine pool, but the glass-cannon guard must not switch off with it. The all-engines KB pool gives the
        # defence percentiles and the engine reference (DPS_rel 1.0) the offence line.
        st_all = (base_env or {}).get("stats")
        if st_all and raw["mid"] > GLASS_UNSUPPORTED_DPS and any(sv[k] < st_all[k]["p10"] for k in ("hp", "prr", "mrr_eff")):
            flags.add("glass_cannon")
    return sv, out_of, nov


def _core_tier2(b, intent: Intent, sheet, sc: dict, rel: dict, env_ok: bool, data, sweeps: bool, ablation: bool,
                dps: dict, gear_res: dict, flags: set) -> None:
    """Tier 2: attach the ``full`` block to ``dps`` (and the top ablated items to ``gear_res``); may add ``engine_dispersion``."""
    block = _full_block(b, intent, sheet, sc, rel, env_ok, data, sweeps)
    if ablation and sweeps:
        _ablate(b, intent, sc, data, block)
        if block["slots"]:
            gear_res["top_items"] = list(block["slots"])
    dps["full"] = block
    if (block.get("kb_dispersion") or 0) > ENGINE_DISPERSION:
        flags.add("engine_dispersion")


def _attach_obj_full(res: dict) -> None:
    """``res["obj_full"]``: the tier-2 DPS interval (robust mid times the world factors); flags ``interval_degenerate`` when there is no world sweep."""
    f = res["dps"]["full"]
    o1f = f["robust"]["value"]
    o1f = o1f if o1f is not None else (f["ref_ratio"] or 0.0)
    w = f["worlds"] or {}
    # Review F06: the world factors (lowest / highest world ratio over the default-world ratio, so lo_factor <= 1 <= hi_factor)
    # multiply the SAME robust base as the mid; mixing the robust mid with the un-robust primary-scenario ratio gave
    # lo == mid whenever a fortification sweep was binding and a one-sided interval.
    lo_factor, hi_factor = w.get("lo_factor"), w.get("hi_factor")
    degenerate = lo_factor is None or hi_factor is None          # no world sweep (sweeps=False) or no usable world: lo == mid == hi
    lo_factor = min(1.0, lo_factor) if lo_factor is not None else 1.0
    hi_factor = max(1.0, hi_factor) if hi_factor is not None else 1.0
    res["obj_full"] = {"dps": {"mid": o1f, "lo": o1f * lo_factor, "hi": o1f * hi_factor}, "degenerate": degenerate}
    if degenerate:
        res["flags"] = _ordered_flags(set(res["flags"]) | {"interval_degenerate"})


def _evaluate_core(b, intent: Intent, fp: str, full: bool, need_kit: bool, access, data, legal_gate: bool, sweeps: bool,
                   ablation: bool) -> dict:
    """The access- and weights-independent part of an EvalResult (see ``_finalize`` for the intent-dependent part)."""
    from .. import damage, gear, score, survival
    clock = time.perf_counter
    t = dict.fromkeys(("legal", "stats", "damage", "survival", "kit", "full"), 0.0)
    engine = intent.engine
    res = {"fingerprint": fp, "tier": "full" if full else "screen", "engine": engine, "engine_detected": None, "evaluated": True,
           "versions": versions_key()}
    t0 = clock()
    lg, sc = _core_legality(b, intent, access, data, legal_gate)
    t["legal"] = clock() - t0
    res["legal"] = lg
    if not lg["ok"]:
        return _illegal_core(res, t, lg)
    flags: set = set()
    t0 = clock()
    sheet = _sheets.compute_sheet(b, sc, data)
    sheet0, sc0 = sheet, sc
    sheet, sc, res["role_stance"] = role_sheet(b, sc, engine, data, sheet=sheet)     # a tank is priced with its Defensive Combat Stance (D role, E numbers)
    detected, _scores = damage.detect_engine(b, sheet)
    t["stats"] = clock() - t0
    res["engine_detected"] = detected
    res["engine_scores"] = dict(_scores)
    spec = damage.ENGINES[engine]
    role = role_of(engine)
    env = _envelope.kb_envelope(engine, scenario=intent.scenario)
    env_ok = bool(env and env["n"] >= KB_MIN_POOL)
    if not env_ok:
        flags.add("engine_unsupported")
    rel, raw, cap1, o1, dps = _core_o1(damage, score, sheet, sc, engine, env, env_ok, flags, t)
    t0 = clock()
    ehp, o2, base_env = _core_ehp(sheet, role, intent, env, env_ok, flags)
    verdict = _core_verdict(gear, score, survival, sheet, sc, engine, role, env_ok, rel, raw, cap1, flags)
    t["survival"] = clock() - t0
    t0 = clock()
    gear_obj, gear_res = _core_kit(b, intent, sc, data, need_kit, cap1, o1, flags, (b, sc, sheet) if (sheet is sheet0 and sc is sc0) else None)
    t["kit"] = clock() - t0
    sv, out_of, nov = _core_guards(b, sheet, env, env_ok, base_env, raw, flags)
    if spec["kind"] == "caster":
        flags.add("caster_rotation_D")
    if full:
        t0 = clock()
        # the world and fortification sweeps and the ablation price ONE build ~25 times: its stance trials and proc list repeat (``damage.stance_memo``,
        # builds are read only here). Not ``rotation_memo``: keying a caster rotation hashes the whole sheet (68 ms) and costs more than the no-interval re-run it saves
        with damage.stance_memo():
            _core_tier2(b, intent, sheet, sc, rel, env_ok, data, sweeps, ablation, dps, gear_res, flags)
        t["full"] = clock() - t0
    res["content"] = content_use(b, sc, data)
    if full and intent.final:
        _attach_final(res, b, intent, verdict, gear_res, flags, engine)
    res.update({"dps": dps, "ehp": ehp, "gear": gear_res, "verdict": verdict, "flags": _ordered_flags(flags),
                "obj": {"dps": o1, "ehp": o2, "gear": gear_obj}, "novelty": nov, "stat_outside": out_of,
                "stat_values": sv, "timings": dict(t, total=sum(t.values()))})
    if full:
        _attach_obj_full(res)
    return res


def _attach_final(res: dict, b, intent: Intent, verdict: dict, gear_res: dict, flags: set, engine: str) -> None:
    """Round 7 (design 3.5): ``scoring.final_score`` of the build, ``res["final"]`` (schema final-v1) and ``res["scalar_final"]`` (= ``final_lo``,
    the ranking value; None when unavailable).  The legacy W scalar is untouched.  Flags of the score that matter to a reader are appended."""
    from .. import scoring
    fs = scoring.final_score(b, role=intent.role if intent.role in ("tank", "healer") else None, verdict=verdict["verdict"],
                             kit_independence=gear_res.get("independence"), engine=engine).to_dict()
    res["final"] = fs
    res["scalar_final"] = fs["final_lo"]
    for name in ("leveling_dead_zone", "final_gated", "final_unavailable"):
        if name in fs["flags"]:
            flags.add(name)
    if fs["evidence"].get("overall") in ("D", None):
        flags.add("final_uncalibrated")
