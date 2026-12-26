"""Early-damage proxy for solo-leveling quality of life (work item W-C3 of src#maint-leveling-qol, 3.5 and V12).

Why it exists: on a leveling snapshot without gear, ``damage.relative`` prices the melee sheet with the ENGINE REFERENCE weapon (a level-36
flat damage bonus of 200 for ``melee-thf``), so ``dps_rel`` is nearly flat (0.10 to 0.12 at levels 1-12) and the caster spell term is 0 at
level 1. This module prices what a low-level character really swings: weapon dice + ability modifier (+ a weapon plus) times a to-hit chance
for physical engines, and the per-cast damage of the best owned spell at the SNAPSHOT caster level, limited by the spell-point pool, for casters.

Contract (design 3.5): the result is the single-target stream ``S(L)`` NATIVE value (damage per second, unit D); it REPLACES the 60 s
rotation of ``damage.relative`` at snapshot levels, it is not added to ``dps_rel`` (it already contains sneak and imbue dice). The pool
reference, the ratio and the ``ref_min`` rule are in ``ratio`` below; the pre-registered dispersion guard V12 is ``dispersion``.

Public API
    single_target(sheet, engine, *, build=None, level=None, weapon=None, weapon_plus=0, scenario=None, params=None, mode=None) -> dict
    melee_stream(...) / caster_stream(...)         the two branches, same return shape (key ``v`` = damage per second)
    ratio(v, ref, ref_min=None) -> float | None    None = "n/a" (reference below ref_min)
    dispersion(values_by_checkpoint, threshold=CV_THRESHOLD, min_n=MIN_POOL) -> dict ; gate_levels(report) -> dict
    measure_v12(snapshot_fn, ...) -> dict          measurement over the Leveling-tagged KB builds (needs a snapshot function)
    target_ac(level) -> float

Only stdlib + ddoengine; ``damage``/``spells`` are imported lazily, so the module imports with no cost and no cycle.
Evidence letters: E exact, M modelled with a sourced rule, C calibrated, D assumption (CONTRACT.md; design header).
"""
from __future__ import annotations

import math
import statistics

# ----------------------------------------------------------------------------------------------- constants
CV_THRESHOLD = 0.15      # [D] V12 pre-registered threshold, src#maint-leveling-qol 3.5 and V12, 2026-11-07
MIN_POOL = 3             # [D] fewer than 3 builds at a checkpoint: no coefficient of variation is formed (design 3.6, LQ-9 spirit), 2026-11-12
REF_MIN_DPS = 1.0        # [D] ref_min for the damage-per-second stream: a pool median below 1 damage/s forms no ratio (design 3.5), 2026-11-12
T_PULL_S = 30.0          # [D] length of one pull in seconds (a caster is limited by this window or by its spell points), 2026-11-12
REST_S = {"casual": 300.0, "solo": 300.0, "normal": 900.0}   # [M] recurring rest interval in seconds; hard, elite and Reaper shrines are single use (no entry, see leveling_dims.REST_INTERVAL_MIN), 2026-12-16
DEFAULT_REST_S = 300.0   # [D] used when no difficulty is given, 2026-11-12
SNEAK_FRAC = 0.5         # [D] share of swings with sneak active, same value as damage.PARAMS["sneak_frac"] (ddoeval), 2026-11-12
THF_DAMAGE_MULT = 1.5    # [M] two-handed weapons add 1.5 x the Strength modifier to damage (wiki Two-handed fighting, not re-read this session), 2026-11-12
TWF_OFFHAND_ABILITY = 0.5  # [M] the off hand adds half of the ability modifier (damage.PARAMS offhand_stat_factor, wiki Two_weapon_fighting), 2026-11-12
AC_BASE = 10.0           # [D] placeholder target AC at level 0: no monster curve exists in the repository (design 0 and 3.6), 2026-11-12
AC_PER_LEVEL = 1.0       # [D] placeholder, identical for every build; 1 per level (a steeper 2 per level floors every gearless build at 5 % from level 8 and erases the dispersion, measured 2026-11-12); BAB + ability modifier grow about 1 per level, so the chance stays in the open range
P_HIT_MIN, P_HIT_MAX = 0.05, 0.95   # [E] a natural 1 always misses and a natural 20 always hits (d20 rule), 2026-11-12
FINESSE_ENGINES = ("melee-twf", "melee-swf", "handwraps")   # [D] these engines use the better of Strength and Dexterity for attack, 2026-11-12

#: Plain base weapon per style when neither the sheet nor the caller gives one (gear policy ``none``; W-B1/2 passes the real base item).
#: dice and critical profile are the usual base weapons [E] (wiki weapon lists, 2026-11-12); which base type stands for an engine is D.
DEFAULT_WEAPON = {
    "thf": {"name": "base great weapon (D)", "dice_n": 2, "dice_s": 6, "crit_faces": 2, "crit_mult": 2, "crit_mult_1920": 3},
    "twf": {"name": "base light weapon (D)", "dice_n": 1, "dice_s": 6, "crit_faces": 2, "crit_mult": 2, "crit_mult_1920": 3},
    "swf": {"name": "base one-hander (D)", "dice_n": 1, "dice_s": 8, "crit_faces": 2, "crit_mult": 2, "crit_mult_1920": 3},
    "snb": {"name": "base one-hander (D)", "dice_n": 1, "dice_s": 8, "crit_faces": 2, "crit_mult": 2, "crit_mult_1920": 3},
    "handwraps": {"name": "base handwraps (D)", "dice_n": 1, "dice_s": 6, "crit_faces": 2, "crit_mult": 2, "crit_mult_1920": 3},
    "bow": {"name": "base bow (D)", "dice_n": 1, "dice_s": 8, "crit_faces": 1, "crit_mult": 3, "crit_mult_1920": 3},
    "crossbow": {"name": "base crossbow (D)", "dice_n": 1, "dice_s": 8, "crit_faces": 2, "crit_mult": 2, "crit_mult_1920": 3},
    "repeater": {"name": "base repeater (D)", "dice_n": 1, "dice_s": 6, "crit_faces": 2, "crit_mult": 2, "crit_mult_1920": 3},
    "thrower": {"name": "base thrown weapon (D)", "dice_n": 1, "dice_s": 4, "crit_faces": 2, "crit_mult": 2, "crit_mult_1920": 3},
}

#: Caster branch number. ``pull``: best option sustained over ``T_PULL_S`` seconds, limited by cast time, cooldown and the spell-point pool
#: (casts per rest); ``rest``: damage the whole pool delivers in one rest interval (best damage per spell point first). Both are reported.
DEFAULT_CASTER_MODE = "pull"   # [D] picked with the V12 numbers of src#maint-notes-leveling-early, 2026-11-12


# ----------------------------------------------------------------------------------------------- helpers
def target_ac(level: float) -> float:
    """Placeholder target armour class at a quest level [D]; the same for every build (no monster curve is sourced)."""
    return AC_BASE + AC_PER_LEVEL * float(level)


def _f(x, d: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _mod(score) -> int:
    return int(math.floor((_f(score, 10.0) - 10.0) / 2.0))


def _vals(sheet: dict) -> dict:
    return sheet.get("values", sheet)


def p_hit(attack_bonus: float, level: float) -> float:
    """Chance to hit: d20 + attack bonus against the placeholder AC, clamped to 5 %..95 % [E d20 rule, D AC]."""
    need = target_ac(level) - attack_bonus            # roll needed on the d20
    return min(P_HIT_MAX, max(P_HIT_MIN, (21.0 - need) / 20.0))


def ratio(v, ref, ref_min: float | None = None):
    """``v / ref``, or None ("n/a") when the reference is below ``ref_min`` (design 3.5: no ratio against a vanishing reference) [D]."""
    lo = REF_MIN_DPS if ref_min is None else ref_min
    if v is None or ref is None or ref <= 0 or ref < lo:
        return None
    return v / ref


def base_weapon(final_sheet: dict) -> dict | None:
    """The plain base item of the FINAL build's main-hand weapon: dice and critical profile only (no enchantment, no named-item bonus).

    This is what gear policy ``none`` / ``cannith`` wears at low level (design 3.4: "the build's final weapon type as a plain base item");
    pass the result as ``weapon=`` to ``single_target``. None when the final sheet has no weapon (engine default is used) [E fields of the sheet]."""
    w = _vals(final_sheet).get("weapon_main")
    if not w:
        return None
    return {k: w[k] for k in ("name", "dice_n", "dice_s", "crit_faces", "crit_mult", "crit_mult_1920") if k in w}


def _level_of(sheet: dict, level) -> int:
    if level is not None:
        return int(level)
    return int(_f(_vals(sheet).get("level"), 1) or 1)


# ----------------------------------------------------------------------------------------------- melee / ranged branch
def melee_stream(sheet: dict, engine: str, *, level: int | None = None, weapon: dict | None = None, weapon_plus: float = 0.0,
                 params: dict | None = None) -> dict:
    """Single-target damage per second of a physical engine from weapon dice, ability modifier, to-hit chance and the sheet's rate terms.

    per hit  = (n(s+1)/2 + ability damage + weapon_plus) x (1 + power/100), critical threats through ``damage.weapon_hit``;
    hits/s   = base attacks per minute at the sheet BAB [E AttackRates.xml] x (1 + alacrity) x (1 + doublestrike) / 60, plus the off hand;
    dps      = hits x per hit x p_hit + sneak (dice x 3.5 + flat, on SNEAK_FRAC of the hits) + imbue dice (3.5 each).
    The level-36 flat bonuses of the reference profile (damage bonus 88-200, attack bonus 130) are deliberately absent."""
    from . import damage
    spec = damage.ENGINES[engine]
    kind, style = spec["kind"], spec["style"]
    if kind not in ("melee", "ranged"):
        raise ValueError(f"engine {engine!r} is not a physical engine. Fix: use caster_stream for caster engines.")
    vals = _vals(sheet)
    L = _level_of(sheet, level)
    P = damage.resolve_params(params=params)
    notes: list[str] = []
    w = dict(DEFAULT_WEAPON.get(style) or DEFAULT_WEAPON["swf"])
    source = "default"
    sheet_w = vals.get("weapon_main")
    if weapon:
        w.update(weapon)
        source = "caller"
    elif sheet_w:
        w.update({k: sheet_w[k] for k in ("name", "dice_n", "dice_s", "crit_faces", "crit_mult", "crit_mult_1920") if k in sheet_w})
        source = "sheet"
    if source == "default":
        extra = _f(vals.get("crit_mult_no_weapon"))        # all-weapons critical multiplier of a sheet without a weapon [M], see stats
        w.update(crit_mult=w["crit_mult"] + extra, crit_mult_1920=w["crit_mult_1920"] + extra)
        notes.append(f"weapon: {w['name']}: gear policy 'none' carries no weapon [D]")
    plus = _f(weapon_plus) + (_f(sheet_w.get("enchantment")) if (source == "sheet" and sheet_w) else 0.0)
    strm, dexm = _mod(vals.get("str")), _mod(vals.get("dex"))
    if kind == "melee":
        att_mod = max(strm, dexm) if engine in FINESSE_ENGINES else strm
        dmg_mod = strm * (THF_DAMAGE_MULT if style == "thf" else 1.0)
        power, ds_raw = _f(vals.get("melee_power")), _f(vals.get("doublestrike"))
    else:
        att_mod = dexm
        dmg_mod = float(strm) if style == "thrower" else 0.0
        power, ds_raw = _f(vals.get("ranged_power")), _f(vals.get("doubleshot"))
    attack = _f(vals.get("bab")) + att_mod + plus
    ph = p_hit(attack, L)
    # melee Doublestrike follows params ds_model like damage.physical (handwraps exempt from the main-hand cap); ranged Doubleshot keeps eff_ds
    ds = (damage.eff_ds_model(ds_raw, P["ds_model"], handwraps=style == "handwraps") if kind == "melee" else damage.eff_ds(ds_raw)) / 100.0
    wd = {"n": _f(w["dice_n"], 1.0), "s": _f(w["dice_s"], 6.0), "w": 1.0, "bonus": dmg_mod + plus, "F": _f(w["crit_faces"], 2.0),
          "mult": _f(w["crit_mult"], 2.0), "m1920": _f(w["crit_mult_1920"], _f(w["crit_mult"], 2.0) + 1.0)}
    hit_mh, _ = damage.weapon_hit(wd, power)
    A: list[str] = []
    if kind == "melee":
        apm = damage.base_apm(style, vals.get("bab"))
    else:
        apm = float(P["repeater_apm"]) if style == "repeater" else float(P["ranged_apm"][style])
    apm *= 1.0 + damage._alacrity(vals, P, style, A) / 100.0
    hits_mh = apm * (1.0 + ds)
    hits_oh, hit_oh = 0.0, 0.0
    if style in ("twf", "handwraps"):
        p_oh = min(1.0, _f(vals.get("offhand_chance"), 0.2))
        off_bonus = strm * (TWF_OFFHAND_ABILITY if style == "twf" else 1.0) + plus
        hit_oh, _ = damage.weapon_hit(dict(wd, bonus=off_bonus), power)
        # same off-hand Doublestrike rule as damage._offhand_hits: handwraps 100 % of the main hand, TWF the sheet ratio capped at 50 % / 65 %
        f_oh = 1.0 if style == "handwraps" else (0.65 if (P["perfect_twf"] or vals.get("perfect_twf")) else 0.5)
        if style == "twf":
            f_oh = max(f_oh, min(1.0, _f(vals.get("offhand_doublestrike")) / ds_raw if ds_raw > 0 else 0.0))
        cap = None
        if style == "twf" and P["ds_offhand_cap"]:
            cap = _f(vals.get("ds_offhand_cap"), 65.0 if f_oh >= 0.65 else 50.0) / 100.0
        ds_oh = damage._ds_offhand(style, f_oh, ds, P["offhand_ds_mode"], cap=cap)
        hits_oh = apm * p_oh * (1.0 + ds_oh)
    # weapon_hit without n_nt_hit is the mean per ATTACK ROLL (natural 1 = 0, 19/20 faces); ph also holds that natural-1 miss, so scale by ph / 0.95 (the per-roll mean at the ceiling) [E d20 rule, 2026-12-16]
    weapon_dps = (hits_mh * hit_mh + hits_oh * hit_oh) * (ph / P_HIT_MAX) / 60.0
    total_hits_s = (hits_mh + hits_oh) / 60.0
    sneak_dice, sneak_flat = _f(vals.get("sneak_dice")), _f(vals.get("sneak_damage"))
    sneak_dps = 0.0
    if sneak_dice > 0 or sneak_flat > 0:
        sneak_dps = total_hits_s * ph * SNEAK_FRAC * (sneak_dice * 3.5 + sneak_flat) * (1.0 + 1.5 * power / 100.0)
    imbue_dps = total_hits_s * ph * _f(vals.get("imbue_dice")) * 3.5 * (1.0 + power / 100.0)
    dps = weapon_dps + sneak_dps + imbue_dps
    return {"branch": kind, "engine": engine, "style": style, "level": L, "v": dps,
            "terms": {"weapon": weapon_dps, "sneak": sneak_dps, "imbue": imbue_dps},
            "p_hit": ph, "attack_bonus": attack, "target_ac": target_ac(L), "per_hit": hit_mh, "apm": apm, "hits_per_s": total_hits_s,
            "weapon": {"source": source, "name": w.get("name"), "dice": f"{wd['n']:g}d{wd['s']:g}", "plus": plus, "damage_mod": dmg_mod},
            "notes": notes, "evidence": "D"}


# ----------------------------------------------------------------------------------------------- caster branch
def caster_stream(sheet: dict, engine: str, build, *, level: int | None = None, scenario: dict | None = None, params: dict | None = None,
                  rest_s: float | None = None, mode: str | None = None, t_pull: float = T_PULL_S) -> dict:
    """Single-target damage per second of a caster from the per-cast damage of the owned spells AT THE SNAPSHOT caster level.

    ``build`` is the SNAPSHOT build (class levels and enhancements at L decide the spells and SLAs owned). Per option (spell x metamagic)
    ``spells.build_options`` gives damage per cast, spell points, cast time and cooldown (n_targets = 1: AoE is the ledger's job).
    mode ``pull``: ``max over options of damage x min(t_pull / max(cast_s, cooldown), SP pool / SP cost) / t_pull``;
    mode ``rest``: damage the pool delivers in ``rest_s`` seconds (best damage per spell point first, time-limited) divided by ``rest_s``."""
    from . import spells
    vals = _vals(sheet)
    L = _level_of(sheet, level)
    mode = mode or DEFAULT_CASTER_MODE
    rest = float(rest_s if rest_s is not None else DEFAULT_REST_S)
    pool = _f(vals.get("sp"), 0.0)
    notes: list[str] = []
    cls = dict(getattr(build, "class_levels", None) or {})
    own = spells.owned_spells(build, cls)
    opts = spells.build_options(sheet, own, params=params, n_targets=1, scenario=scenario)
    rows = []
    for o in opts:
        gap = max(o["cast_s"], o["cooldown"] or 0.0, 1e-6)
        casts_rest = (pool / o["sp"]) if o["sp"] > 0 else float("inf")
        rows.append({"spell": o["spell"], "metas": o["metas"], "damage": o["damage"], "sp": o["sp"], "gap_s": gap, "cl": o["cl"],
                     "casts_per_rest": casts_rest, "v_pull": o["damage"] * min(t_pull / gap, casts_rest) / t_pull})
    if engine == "warlock-eb":
        try:
            shot = spells.eb_shot(build, sheet, scenario=scenario, params=params)
            rate = _f(vals.get("eb_shots_per_s_override")) or 1.5       # [D] shots/s, spells.rules()["eb"] default
            rows.append({"spell": "Eldritch Blast", "metas": [], "damage": shot["damage"], "sp": 0.0, "gap_s": 1.0 / rate, "cl": None,
                         "casts_per_rest": float("inf"), "v_pull": shot["damage"] * rate})
        except Exception as exc:  # noqa: BLE001 - a snapshot without the EB dice: no stream from the blast, say so
            notes.append(f"Eldritch Blast not priced: {type(exc).__name__}: {exc}")
    v_pull = max((r["v_pull"] for r in rows), default=0.0)
    free = max((r["damage"] / r["gap_s"] for r in rows if r["sp"] <= 0), default=0.0)
    left, t_used, dmg_rest = pool, 0.0, 0.0
    for r in sorted((r for r in rows if r["sp"] > 0), key=lambda r: -(r["damage"] / r["sp"])):
        if left <= 0 or t_used >= rest:
            break
        n = min(left / r["sp"], (rest - t_used) / r["gap_s"])
        dmg_rest += n * r["damage"]
        left -= n * r["sp"]
        t_used += n * r["gap_s"]
    v_rest = max(dmg_rest / rest, free)
    best = max(rows, key=lambda r: r["v_pull"], default=None)
    if not rows:
        notes.append("no damaging spell owned at this snapshot: stream is 0")
    return {"branch": "caster", "engine": engine, "level": L, "mode": mode, "v": v_pull if mode == "pull" else v_rest,
            "v_pull": v_pull, "v_rest": v_rest, "sp_pool": pool, "rest_s": rest, "t_pull": t_pull,
            "best": ({k: best[k] for k in ("spell", "metas", "damage", "sp", "gap_s", "cl", "casts_per_rest")} if best else None),
            "damage_per_rest": dmg_rest, "n_options": len(rows), "notes": notes, "evidence": "D"}


# ----------------------------------------------------------------------------------------------- dispatcher
def single_target(sheet: dict, engine: str, *, build=None, level: int | None = None, weapon: dict | None = None, weapon_plus: float = 0.0,
                  scenario: dict | None = None, params: dict | None = None, mode: str | None = None, rest_s: float | None = None) -> dict:
    """The early single-target stream ``S`` for one snapshot (design 3.5): ``result["v"]`` is damage per second [D].

    Caster engines need the snapshot ``build``. ``healer`` has no spell damage model here (its `clear` is the AoE and heal ledgers) and
    returns v = 0 with a note."""
    from . import damage
    if damage.ENGINES[engine]["kind"] == "caster":
        if engine == "healer":
            return {"branch": "caster", "engine": engine, "level": _level_of(sheet, level), "v": 0.0,
                    "notes": ["healer: spell damage is not its clear source"], "evidence": "D"}
        if build is None:
            raise ValueError(f"caster engine {engine!r} without a build. Fix: pass the snapshot build (class levels and enhancements at L).")
        return caster_stream(sheet, engine, build, level=level, scenario=scenario, params=params, rest_s=rest_s, mode=mode)
    return melee_stream(sheet, engine, level=level, weapon=weapon, weapon_plus=weapon_plus, params=params)


# ----------------------------------------------------------------------------------------------- V12 dispersion
def cv(xs, min_n: int = MIN_POOL) -> float | None:
    """Coefficient of variation (sample standard deviation / mean) of the finite values; None below ``min_n`` values (never below 2: a sample deviation needs two) or for a mean <= 0."""
    ys = [float(x) for x in xs if x is not None and math.isfinite(x)]
    if len(ys) < max(2, int(min_n)):
        return None
    m = statistics.fmean(ys)
    if m <= 0:
        return None
    return statistics.stdev(ys) / m


def dispersion(values_by_checkpoint: dict, threshold: float = CV_THRESHOLD, min_n: int = MIN_POOL) -> dict:
    """V12 (pre-registered): per checkpoint ``{n, mean, cv, status}``; status ``ok`` (cv > threshold), ``no_signal`` (cv <= threshold)
    or ``n/a`` (fewer than ``min_n`` values, or a non-positive mean). ``values_by_checkpoint`` maps a level to the pool's native values
    (the CV of ``v / ref`` equals that of ``v``: the pool reference is one number per checkpoint)."""
    out = {}
    for k in sorted(values_by_checkpoint):
        ys = [float(x) for x in values_by_checkpoint[k] if x is not None and math.isfinite(x)]
        c = cv(ys, min_n)
        out[k] = {"n": len(ys), "mean": (statistics.fmean(ys) if ys else None), "cv": c,
                  "status": "n/a" if c is None else ("ok" if c > threshold else "no_signal")}
    return out


def gate_levels(report: dict) -> dict:
    """From a ``dispersion`` report: ``{"keep": levels ok, "drop": levels no_signal, "na": levels without enough builds}`` (the V12 gate rule)."""
    return {"keep": [k for k, r in report.items() if r["status"] == "ok"], "drop": [k for k, r in report.items() if r["status"] == "no_signal"],
            "na": [k for k, r in report.items() if r["status"] == "n/a"]}


# ----------------------------------------------------------------------------------------------- measurement
def leveling_pool(engine: str | None = None) -> list[str]:
    """id8 of the KB builds that carry the ``Leveling`` play_stage tag (design 3.6), optionally of one detected engine."""
    from . import buildmodel as bm, catalog
    out = []
    for bid in catalog.kb_ids(engine):
        try:
            tags = (bm.load(bid).raw or {}).get("tags") or []
        except Exception:  # noqa: BLE001 - one build or stat that cannot be read is skipped or reported, never aborts the measurement
            continue
        if any((t.get("label") if isinstance(t, dict) else t) == "Leveling" for t in tags):
            out.append(bid)
    return out


def measure_v12(snapshot_fn, builds: dict | None = None, levels=(1, 2, 3, 4, 6, 8, 10, 12), scenario_name: str = "P0",
                modes=("pull", "rest"), weapon_fn=None) -> dict:
    """Dispersion of the early stream over the Leveling-tagged KB builds, per detected engine.

    ``snapshot_fn(build, L) -> (snapshot_build, sheet)`` is supplied by the caller (W-A ``leveling_snapshot`` at wiring time; the research
    prototype ``src#maint-leveling-qol-engine_proto`` today), so this module imports no leveling sibling. ``weapon_fn(build) -> dict | None``
    gives the base weapon (default: ``base_weapon`` of the final build's sheet). ``builds``: ``{engine: [id8]}``
    (default ``leveling_pool`` per engine). Returns ``{engine: {"n", "proxy": {mode: dispersion}, "dps_build": dispersion, "hp": dispersion,
    "raw": {id8: {L: row}}}}``; ``dps_build`` is ``damage.relative(...)["dps_build"]`` (what the design measured as flat) for comparison."""
    from . import buildmodel as bm, catalog, damage, scenario
    from . import stats
    sc = scenario.get(scenario_name)
    if weapon_fn is None:
        weapon_fn = lambda b: base_weapon(stats.compute(b, sc))      # noqa: E731
    if builds is None:
        builds = {e: leveling_pool(e) for e in catalog.engine_sizes()}
    out = {}
    for eng, ids in builds.items():
        if not ids or eng not in damage.ENGINES:
            continue
        per = {"proxy": {m: {L: [] for L in levels} for m in modes}, "dps_build": {L: [] for L in levels}, "hp": {L: [] for L in levels}}
        raw = {}
        for bid in ids:
            b = bm.load(bid)
            try:
                wpn = weapon_fn(b)
            except Exception:  # noqa: BLE001 - one build or stat that cannot be read is skipped or reported, never aborts the measurement
                wpn = None
            raw[bid] = {}
            for L in levels:
                try:
                    bl, sheet = snapshot_fn(b, L)
                    rel = damage.relative(sheet, eng, sc)
                    row = {"dps_build": rel["dps_build"], "hp": _vals(sheet).get("hp")}
                    for m in modes:
                        row[m] = single_target(sheet, eng, build=bl, level=L, weapon=wpn, scenario=sc, mode=m)["v"]
                        per["proxy"][m][L].append(row[m])
                    per["dps_build"][L].append(row["dps_build"])
                    per["hp"][L].append(row["hp"])
                    raw[bid][L] = row
                except Exception as exc:  # noqa: BLE001 - one build or stat that cannot be read is skipped or reported, never aborts the measurement
                    raw[bid][L] = {"error": f"{type(exc).__name__}: {exc}"}
        out[eng] = {"n": len(ids), "proxy": {m: dispersion(per["proxy"][m]) for m in modes}, "dps_build": dispersion(per["dps_build"]),
                    "hp": dispersion(per["hp"]), "raw": raw}
    return out
