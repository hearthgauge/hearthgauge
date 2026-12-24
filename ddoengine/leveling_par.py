"""Par curves, score mapping, checkpoints and the monster stand-in of the leveling criteria v2 (round 7, WP9).

Design: ``src#maint-round7-design`` 3.1 (levels and checkpoints), 3.2 (score map, par) and 3.6 (par-curve schema, ``PAR_VERSION``).
Notes, measurements and the requests for integration: ``src#maint-notes-leveling-v2``.

Public API
    LEVEL_CAP, BANDS, CHECKPOINTS, TIER_OF(level)      level constants (one place; read from ``leveling_snapshot.SNAPSHOT_LEVELS``)
    score_map(r)                                        ``70 + 30 log2 r`` below par, a soft cap tending to 100 above it (round 8, LV-05)
    par(k, level, difficulty="hard", role=None)         the par value of criterion ``k`` (curve x difficulty multiplier)
    PAR_VERSION                                         ``"v1-<gear policy>-<hash of par-curves.json>"`` (design 3.6)
    par_gear_mismatch(gear)                             True when a report scored with ``gear`` is not comparable with the curves
    checkpoints(build=None, full=False)                 base checkpoints plus milestone arrivals and the level before (3.1)
    monster(level, difficulty)                          ``monsters.monster_at`` when WP2 is merged, else the documented stand-in
    POLARITY, UNITS, NAMES                              per-criterion metadata shared with ``leveling_criteria``

Every constant lives in ``PARAMS`` with an evidence letter (``PARAM_EVIDENCE``), a source (``PARAM_SOURCES``) and, for level D, a range
(``PARAM_RANGES``) that ``leveling_score --sensitivity`` sweeps. Nothing here is fitted to a claim: the par curves are written by
``tools/fit_par.py`` (fit two thirds of the labelled units only, holdout frozen in ``validation/leveling-holdout.json``).
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CURVES_PATH = ROOT / "data" / "leveling" / "par-curves.json"

# ----------------------------------------------------------------------------------------------------------- level constants
from . import leveling_snapshot as _snap

LEVEL_CAP: int = max(_snap.SNAPSHOT_LEVELS)       # [E] level cap 36 (Update 81.4), read from leveling_snapshot.SNAPSHOT_LEVELS (design 3.1)
HEROIC_CAP = 20                                   # [E] heroic levels 1-20
EPIC_CAP = 30                                     # [E] epic levels 21-30, legendary 31-36
BANDS = ((1, 4), (5, 9), (10, 14), (15, 19), (20, 20), (21, 27), (28, 31), (32, 36))   # design 3.4 and 4.1 (same bands as the gear sets)
CHECKPOINTS = (1, 3, 5, 7, 9, 12, 15, 18, 20, 24, 28, 30, 32, 34, 36)                  # design 3.1, 15 base checkpoints
DIFFICULTIES = ("casual", "normal", "hard", "elite")                                   # design 3.1, L1-30 content
ENDGAME_DIFFICULTIES = tuple(f"R{n}" for n in range(1, 11))                            # design 3.1, endgame profile
ROLES = ("melee", "ranged", "caster", "tank", "healer", "trapsmith")                   # design 3.3


def TIER_OF(level: int) -> str:
    """``"heroic"`` (1-20), ``"epic"`` (21-30) or ``"legendary"`` (31-36)."""
    level = int(level)
    return "heroic" if level <= HEROIC_CAP else "epic" if level <= EPIC_CAP else "legendary"


# ----------------------------------------------------------------------------------------------------------- PARAMS
PARAMS: dict = {
    "score_slope": 30.0,            # score_map slope per doubling of the ratio
    "score_soft": 1.0,              # score_map above par: 1 = soft cap (tends to 100, keeps ranking), 0 = the hard clamp at ratio 2 (legacy, every faster build ties)
    "score_center": 70.0,           # score at par (r = 1)
    "save_floor": 0.05,             # natural 20 always passes
    "save_ceil": 0.95,              # natural 1 always fails (1.0 with ``no_nat1_fail``)
    "reflex_pass_factor": 0.5,      # fraction of a passed Reflex save that still hurts (0 with Evasion)
    "risk_w_fort": 0.3, "risk_w_ref": 0.3, "risk_w_will": 0.4,        # K4 weights of the three saves
    "risk_floor": 0.02,             # K4: ratio denominator floor
    "dc_pm": 3.0,                   # K4 / K9 interval: monster DC (or save) +- this
    "cc_p_floor": 0.05, "cc_p_ceil": 0.95,                            # K9 land probability clamps
    "k6_cap": 2.0,                  # K6 X cap
    "k6_net_floor": 0.05,           # K6: the net spend rate (rate - regeneration) is never below this share of the rate (the pool does not refill faster than it is spent)
    "k5_pull_s": 30.0,              # K5 / K3: seconds of one pull (same as sustain fight_s and consumables pull_s): HP/s x this = HP given back in a pull
    "k5_temp_share": 1.0,           # K5: share of the static temporary HP counted once per pull (they are re-applied each pull by False Life / clickies)
    "k5_gap_s": 15.0,               # K5: seconds of downtime between two pulls (walking to the next pack) in which an out-of-combat heal source (the Death Aura
                                    # of a Pale Master in a Pale Shroud) refills HP; 0 switches the out-of-combat heal off. [D] engine loop 26, 2026-12-08, no log measures it
    "k3_exposure_caster": 1.0,      # [D] K3: share of the melee intake a build whose engine is a caster still takes (1.0 = off, every monster of the pack hits it, the behaviour before engine loop 48)
    "k3_exposure_ranged": 1.0,      # [D] K3: same for a ranged-weapon engine (1.0 = off)
    "k3_ranged_share": 0.25,        # [D] K3: share of the monster intake that is ranged or area (archers, casters, breath, traps): it hits a kiting build whatever its distance; only (1 - share) is avoided
    "k3_heal_lump": 1.0,            # K3: weight of the per-pull heal lump in the effective pool (1 = the lump counts in full, 0 = heals invisible to K3)
    "k6_rate_window_s": 180.0,      # K6: window (s) over which the SP spend rate of the rotation is read (the sustained window of K1; the 30 s burst
                                    # window lets the solver empty the whole pool and flips discretely with the pool size)
    "pull_s_min": 10.0, "pull_s_max": 60.0,                           # K6: pull length bounds (seconds)
    "pulls_needed_casual": 4.0, "pulls_needed_normal": 7.0, "pulls_needed_hard": 10.0, "pulls_needed_elite": 10.0,
    "pace_per_source": 0.05, "pace_cap": 0.15,                        # K7: flagged jump / fly / teleport sources
    "k7_na_tol": 0.02,              # K7: a pace within this share of par with no mobility source is the kit's common pace: K7 does not apply (LV-05)
    "k8_w_disable": 0.35, "k8_w_openlock": 0.25, "k8_w_search": 0.25, "k8_w_umd": 0.15,
    "par_p": 0.75,                  # K8 par pass probability
    "k8_gate_search": 0.0,          # K8 gate: 1 lets Search alone make a trapsmith, 0 (default) gates on Disable Device / Open Lock only [C] ddowiki.com Search / Disable Device pages (search summaries), 2026-12-15
    "k8_knock": 1.0,                # K8: 1 credits Knock as an Open Lock check (caster level + casting modifier) for a build that already passes the gate, 0 ignores it [C] ddowiki.com Knock page (search summary), 2026-12-15
    "k8_min_p": 0.25,               # K8: best pass probability of Disable Device / Open Lock / Search below this = no trap skill, K8 does not apply (LV-08)
    "tank_threat_margin": 1.3,      # KT: a tank must out-threat a par melee by this factor
    "party_spread": 1.5,            # KH: party intake spread factor
    "mono_lo": 0.8, "mono_hi": 1.25,                                  # interval multipliers on monster HP / AC / ATK (design 3.4)
    "potion_floor_hp_frac_per_s": 0.01,                               # K5 fallback when sustain.profile is absent
    "aoe_ratio_cap": 16.0,          # K2: ratio cap (was 2: with the soft cap of score_map a faster clear keeps ranking up to 16x par)
    "taunt_default_hate": 1500.0, "taunt_default_cd_s": 6.0,          # KT: skill taunt with no source row
    "legal_cap": 40.0,              # score ceiling of an illegal level (3.8), read by leveling_score
    "monster_hp20": 9800.0, "monster_hp_exp": 2.2, "monster_hp_floor": 30.0,   # stand-in monster model (D)
    "monster_ac_per_level": 2.6, "monster_ac_base": 10.0,
    "monster_atk_per_level": 2.0, "monster_atk_base": 4.0,
    "monster_dmg_per_level": 4.75, "monster_swings_per_s": 2.2,
    "monster_save_base": 8.0, "monster_dc_base": 18.0, "monster_dc_trap_base": 10.0, "monster_dc_taunt_base": 8.0,
    "monster_prr_per_level": 1.5, "monster_mrr_per_level": 1.0,
    "monster_pack_base": 4.0, "monster_pack_per_10_levels": 1.0,
    "dot_trash_cap": 1.0,           # 1 = a damage-over-time (spell, weapon proc or active) ticks only while its monster lives (spells PARAMS dot_life_s = monster HP over the build's DPS), 0 = the full duration
    "zones_in_packs": 1.0,          # 1 = the ground zones of a caster (Acid Fog, Cloudkill, Incendiary Cloud, Wall of Fire, Ice Storm ...) are priced in a pack call (two or more monsters) as an area damage-over-time (spells PARAMS zone_pack), 0 = dropped as before; a one-monster call never prices them; the life cap is that of dot_trash_cap, so with dot_trash_cap 0 a zone is credited its whole duration
}

PARAM_EVIDENCE: dict = {k: "D" for k in PARAMS}
PARAM_EVIDENCE.update({"score_center": "E", "save_floor": "M", "save_ceil": "M", "cc_p_floor": "M", "cc_p_ceil": "M", "legal_cap": "D",
                       "monster_ac_per_level": "M", "monster_ac_base": "M", "dot_trash_cap": "M", "zones_in_packs": "M"})
PARAM_SOURCES: dict = {k: "design 3.2 (hypothesis, no sourced datum)" for k in PARAMS}
PARAM_SOURCES.update({
    "score_slope": "design 3.2 score_map", "score_center": "design 3.2 score_map (definition: par = 70)",
    "save_floor": "wiki Saving throw: a natural 20 always passes (design 3.2 K4)", "save_ceil": "wiki Saving throw: a natural 1 always fails (design 3.2 K4)",
    "reflex_pass_factor": "design 3.2 K4 g = 0.5; E4: Evasion zeroes a passed save",
    "k6_rate_window_s": "calage K3 (src#maint-app-calage-k3): reuses the sustained 180 s window of K1; D, chosen to remove the discrete flip of the 30 s burst window (K6 no longer falls with Reaper points for the one build tested), not for its effect on reach; K6 still depends on the pool through the solver (calage-k3.md section 6)",
    "pulls_needed_casual": "leveling_dims.CASTS_NEEDED_RANGE (4, 10)", "pulls_needed_hard": "leveling_dims.CASTS_NEEDED_RANGE (4, 10)",
    "monster_ac_per_level": "design 2.6 E2 ac_mob_model 2.6 per level (wiki ratio)", "monster_ac_base": "design 2.6 E2",
    "mono_lo": "design 3.4 intervals", "mono_hi": "design 3.4 intervals", "legal_cap": "design 3.8",
    "monster_hp20": "stand-in anchored on tests/engine/fixtures/r7_contracts/monster.json (synthetic, level D)",
    "par_p": "design 3.2 K8", "tank_threat_margin": "design 3.2 KT (D)", "party_spread": "design 3.2 KH (D)",
    # round 8 (audit S1..S7, LV-05, LV-08): every constant below is D (a hypothesis with a sweep range), none is fitted to a claim
    "score_soft": "audit LV-05: a switch, not a measured quantity; 1 = soft cap above par (slope of the log law kept at par), 0 = the legacy hard clamp at ratio 2",
    "k6_net_floor": "audit S1: the pool is never refilled faster than it is spent; a numerical guard on pool / (cost - regeneration), swept 0.02 to 0.15",
    "k5_pull_s": "audit S4: one pull lasts 30 s, the same D as sustain.PARAMS fight_s and consumables pull_s (data/consumables/baseline.json)",
    "k5_temp_share": "audit S4: static temporary HP (False Life, clickies) are re-applied each pull; 1 counts them once per pull, 0 ignores them. K5 par was fitted at 1",
    "k5_gap_s": "engine loop 26 (owner in-game fact 2026-12-07: Death Aura heals the Pale Master in the shroud and is used between pulls): D, the walk between two packs; 0 = off",
    "k3_exposure_caster": "engine loop 48 [D, 2026-12-15]: kiting avoids the counter-attacks of melee monsters (source level C, an unfetched search summary of https://ddowiki.com/page/Warlock_tactics, the page answers 403: kiting is avoiding the enemy counter-attacks while attacking, but 'even with proper positioning and kiting you will still get hit frequently'); no measured fraction exists, so the default stays 1.0 (off) and the sweep is 0.3-1.0",
    "k3_exposure_ranged": "engine loop 48 [D, 2026-12-15]: same source (level C, unfetched search summary) as k3_exposure_caster, an archer keeps more distance than a caster; default 1.0 (off), sweep 0.4-1.0",
    "k3_ranged_share": "engine loop 48 [D, 2026-12-15]: no source for the ranged share of leveling monsters; the monster table has no attack-type column; 0.25 with a 0.1-0.5 sweep",
    "k3_heal_lump": "audit S4: 1 counts the HP the heals give back in one pull as extra effective pool in K3, 0 makes heals invisible to K3 (the pre-round-8 behaviour)",
    "k7_na_tol": "audit LV-05: K7 within this share of par with no mobility source is the pace every build of the kit has (Haste clickie), so it carries no information",
    "k8_gate_search": "engine loop 45 (2026-12-15): Search finds a trap or a secret door but disarms nothing; a switch (1 / 0), C: ddowiki.com summaries only; avoiding a trap once found is not modelled, so 0 stays an assumption",
    "k8_knock": "engine loop 45 (2026-12-15): Knock opens locks as a Rogue with Open Lock = caster level + casting modifier (ddowiki.com Knock page, search summary); a switch (1 / 0), C",
    "k8_min_p": "audit LV-08: best pass chance of Disable Device / Open Lock / Search under which the build is taken not to handle traps and locks",
    "dot_trash_cap": "engine loop 35 (2026-12-14): trash dies in seconds, so a DoT lasting 16 s on it delivers a fraction; a switch (1 / 0), M: the lifetime is the stand-in monster HP over the build's own DPS",
    "zones_in_packs": "engine loop 39 (2026-12-14): a pack stands in a zone (ddocompendium.com pages of Acid Fog, Incendiary Cloud, Ice Storm, Wall of Fire: 2 s ticks, 30 s); a switch (1 / 0), M: the whole pack is hit, for the DoT life of dot_trash_cap",
    "aoe_ratio_cap": "audit LV-05: K2 ratio cap, raised from 2 now that score_map is a soft cap (a pack cleared 16 times faster than par is not scored beyond that)",
})
PARAM_RANGES: dict = {
    "score_slope": (20.0, 40.0), "reflex_pass_factor": (0.3, 0.7),
    "risk_w_fort": (0.2, 0.4), "risk_w_ref": (0.2, 0.4), "risk_w_will": (0.3, 0.5), "risk_floor": (0.01, 0.05), "dc_pm": (2.0, 5.0),
    "k6_cap": (1.5, 3.0), "k6_net_floor": (0.02, 0.15), "k5_pull_s": (20.0, 60.0), "k5_temp_share": (0.0, 1.0), "k3_heal_lump": (0.0, 1.0), "k3_exposure_caster": (0.3, 1.0), "k3_exposure_ranged": (0.4, 1.0), "k3_ranged_share": (0.1, 0.5), "k5_gap_s": (0.0, 45.0), "k6_rate_window_s": (90.0, 300.0), "pull_s_min": (5.0, 20.0), "pull_s_max": (30.0, 120.0),
    "pulls_needed_casual": (2.0, 6.0), "pulls_needed_normal": (4.0, 10.0), "pulls_needed_hard": (4.0, 10.0), "pulls_needed_elite": (4.0, 12.0),
    "pace_per_source": (0.02, 0.10), "pace_cap": (0.10, 0.30), "k7_na_tol": (0.0, 0.05),
    "par_p": (0.6, 0.9), "k8_min_p": (0.1, 0.5), "k8_gate_search": (0.0, 1.0), "k8_knock": (0.0, 1.0), "tank_threat_margin": (1.1, 1.6), "party_spread": (1.0, 2.5),
    "mono_lo": (0.7, 0.9), "mono_hi": (1.1, 1.5), "potion_floor_hp_frac_per_s": (0.005, 0.02), "aoe_ratio_cap": (4.0, 32.0), "score_soft": (0.0, 1.0), "dot_trash_cap": (0.0, 1.0), "zones_in_packs": (0.0, 1.0),
    "taunt_default_hate": (500.0, 4000.0), "taunt_default_cd_s": (3.0, 15.0),
    "monster_hp20": (6000.0, 16000.0), "monster_hp_exp": (1.8, 2.6), "monster_hp_floor": (15.0, 60.0),
    "k8_w_disable": (0.25, 0.45), "k8_w_openlock": (0.15, 0.35), "k8_w_search": (0.15, 0.35), "k8_w_umd": (0.05, 0.25),
    "legal_cap": (30.0, 50.0), "monster_atk_per_level": (1.5, 2.5), "monster_atk_base": (0.0, 8.0),
    "monster_dmg_per_level": (3.5, 6.0), "monster_swings_per_s": (1.5, 3.0), "monster_save_base": (4.0, 12.0),
    "monster_dc_base": (14.0, 22.0), "monster_dc_trap_base": (6.0, 14.0), "monster_dc_taunt_base": (4.0, 12.0),
    "monster_prr_per_level": (1.0, 2.0), "monster_mrr_per_level": (0.5, 1.5),
    "monster_pack_base": (2.0, 6.0), "monster_pack_per_10_levels": (0.5, 2.0),
}

# ----------------------------------------------------------------------------------------------------------- criteria metadata
NAMES = {
    "K1": "Single-target kill speed", "K2": "AoE clear", "K3": "Survivability", "K4": "Saves", "K5": "Sustain per minute",
    "K6": "Resource sustain", "K7": "Mobility / pace", "K8": "Utility", "K9": "Crowd control", "KT": "Threat", "KH": "Party heal",
}
UNITS = {"K1": "s", "K2": "s", "K3": "hits", "K4": "risk", "K5": "ratio", "K6": "x", "K7": "x", "K8": "p", "K9": "p", "KT": "x", "KH": "x"}
#: "lower" = a smaller raw value is better (r = par / X); "higher" = a larger one is (r = X / par)
POLARITY = {"K1": "lower", "K2": "lower", "K3": "higher", "K4": "lower", "K5": "higher", "K6": "higher", "K7": "higher", "K8": "higher",
            "K9": "higher", "KT": "higher", "KH": "higher"}
#: criteria whose ratio is the raw value itself (par is 1 by definition, design 3.2 K6 / KT)
UNIT_PAR = ("K6", "KT")


def ratio(k: str, raw: float, par_value: float, *, floor: float | None = None) -> float:
    """Design 3.2: ``par / X`` for a lower-is-better criterion, ``X / par`` otherwise. ``floor`` bounds the K4 denominator."""
    if k in UNIT_PAR:
        return float(raw)
    if par_value is None or par_value <= 0:
        return 0.0
    if POLARITY[k] == "lower":
        den = max(float(raw), floor) if floor is not None else float(raw)
        return par_value / den if den > 0 else float(PARAMS["aoe_ratio_cap"]) * 2.0
    return float(raw) / par_value


def score_map(r: float, slope: float | None = None) -> float:
    """``s = 70 + 30 log2(r)`` below par (r = 1 -> 70, 0.5 -> 40, 0.2 -> about 0, r <= 0 -> 0, never a math error); ABOVE par a soft cap (audit LV-05): the
    curve ``s = 100 - 30 r^-a`` with ``a = slope / (ln 2 x 30)`` has the slope of the log law at par and tends to 100 without reaching it
    (r = 2 -> 89, 4 -> 96, 8 -> 98.5, 16 -> 99.6), so a faster pack clear keeps ranking where the old clamp gave every ratio >= 2 the same 100.
    ``PARAMS['score_soft'] = 0`` restores the hard clamp ``min(100, 70 + 30 log2 r)``. ``slope`` overrides ``PARAMS['score_slope']`` (the aggregator's sweep)."""
    if r is None or r <= 0 or math.isnan(r):
        return 0.0
    if math.isinf(r):
        return 100.0
    sl = PARAMS["score_slope"] if slope is None else float(slope)
    c = PARAMS["score_center"]
    if r > 1.0 and PARAMS["score_soft"]:
        a = sl / (math.log(2.0) * (100.0 - c))
        return 100.0 - (100.0 - c) * r ** (-a)
    return min(100.0, max(0.0, c + sl * math.log2(r)))


# ----------------------------------------------------------------------------------------------------------- par curves
_CURVES: dict | None = None


def _load_curves(path: Path | None = None) -> dict:
    global _CURVES
    if path is not None:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    if _CURVES is None:
        with open(CURVES_PATH, encoding="utf-8") as f:
            _CURVES = json.load(f)
    return _CURVES


def clear_cache() -> None:
    global _CURVES
    _CURVES = None


def pchip_eval(points, x: float) -> float:
    """Monotone cubic (Fritsch-Carlson) interpolation of ``points`` ``[[x, y], ...]`` (sorted by x); flat outside the range."""
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    n = len(xs)
    if n == 0:
        raise ValueError("empty par curve. Fix: regenerate data/leveling/par-curves.json with tools/fit_par.py.")
    if n == 1 or x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    m = [0.0] * n
    if n == 2:
        m = [d[0], d[0]]
    else:
        for i in range(1, n - 1):
            if d[i - 1] * d[i] > 0:
                w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
                m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
        m[0] = _end_slope(h[0], h[1], d[0], d[1])
        m[-1] = _end_slope(h[-1], h[-2], d[-1], d[-2])
    i = bisect.bisect_right(xs, x) - 1
    t = (x - xs[i]) / h[i]
    h00, h10, h01, h11 = 2 * t**3 - 3 * t**2 + 1, t**3 - 2 * t**2 + t, -2 * t**3 + 3 * t**2, t**3 - t**2
    return h00 * ys[i] + h10 * h[i] * m[i] + h01 * ys[i + 1] + h11 * h[i] * m[i + 1]


def _end_slope(h0: float, h1: float, d0: float, d1: float) -> float:
    m = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
    if m * d0 <= 0:
        return 0.0
    if d0 * d1 <= 0 and abs(m) > 3 * abs(d0):
        return 3 * d0
    return m


def _diff_key(difficulty: str) -> str:
    d = str(difficulty or "hard").lower()
    if d in DIFFICULTIES:
        return d
    if d.startswith("r") and d[1:].isdigit():
        return "elite"          # [D] an R-skull endgame difficulty reads the elite multiplier (design 3.1)
    raise ValueError(f"unknown difficulty {difficulty!r}. Fix: use one of {DIFFICULTIES} or R1..R10.")


def par(k: str, level: int, difficulty: str = "hard", role: str | None = None, *, curves: dict | None = None) -> float:
    """Par value of criterion ``k`` at ``level`` and ``difficulty`` (curve value x difficulty multiplier).

    ``role`` is accepted for the contract of design 5.3 and ignored: the nine criteria are role-independent absolute quantities (the role only
    changes the weights, design 3.3). KT is tank-only and KH healer-only, they have their own curve."""
    c = curves if curves is not None else _load_curves()
    if k not in c["curves"]:
        raise KeyError(f"no par curve for {k!r}. Fix: use one of {sorted(c['curves'])}.")
    base = pchip_eval(c["curves"][k]["points"], max(1, min(LEVEL_CAP, int(level))))
    mult = (c.get("difficulty_multipliers") or {}).get(k, {})
    return base * float(mult.get(_diff_key(difficulty), 1.0))


def par_gear_policy(curves: dict | None = None) -> str:
    return (curves if curves is not None else _load_curves()).get("gear_policy", "cannith")


def _version() -> str:
    try:
        c = _load_curves()
    except FileNotFoundError:
        return "v1-cannith-missing"
    raw = json.dumps(c["curves"], sort_keys=True) + json.dumps(c.get("difficulty_multipliers", {}), sort_keys=True)
    return f"v1-{c.get('gear_policy', 'cannith')}-{hashlib.sha1(raw.encode()).hexdigest()[:8]}"


PAR_VERSION: str = _version()       # embeds the gear policy and a hash of the curves (design 3.6)


def par_gear_mismatch(gear: str | None) -> bool:
    """True when a report scored with the gear policy ``gear`` must carry flag ``par_gear_mismatch`` (design 3.6)."""
    return (gear or "cannith") != par_gear_policy()


# ----------------------------------------------------------------------------------------------------------- checkpoints (3.1)
def milestone_levels(build) -> dict:
    """``{level: label}`` of the milestone arrivals of the FINAL build (a spec feature, a class tier, a key spell, a main enhancement).

    Read from ``leveling_dims.milestones``; a build that cannot be read gives an empty dict (the base checkpoints still apply)."""
    out: dict = {}
    if build is None:
        return out
    try:
        from . import leveling_dims
        m = leveling_dims.milestones(build)
    except Exception:  # noqa: BLE001 - a build whose ledger cannot be read gives no extra checkpoints
        return out
    for key, v in m.items():
        if isinstance(v, dict) and isinstance(v.get("level"), int):
            out.setdefault(int(v["level"]), v.get("source") or key)
    for key, v in (m.get("key_features") or {}).items():
        if isinstance(v, dict) and isinstance(v.get("level"), int):
            out.setdefault(int(v["level"]), v.get("source") or key)
    for key in ("aoe_events", "heal_events"):
        for r in m.get(key) or []:
            if isinstance(r, dict) and isinstance(r.get("level"), int):
                out.setdefault(int(r["level"]), r.get("name") or key)
    first_class: dict = {}
    for lv, cls in enumerate(getattr(build, "classes_by_level", []) or [], start=1):
        first_class.setdefault(cls, lv)
    for cls, lv in first_class.items():      # the first level of each class, as leveling_score.milestones_of adds it
        out.setdefault(lv, f"class {cls}")
    return {L: s for L, s in out.items() if 1 <= L <= LEVEL_CAP}


def checkpoints(build=None, full: bool = False) -> tuple:
    """Level checkpoints (design 3.1): the 15 base ones plus every milestone arrival and the level before it; ``full`` = all 36 levels."""
    if full:
        return tuple(range(1, LEVEL_CAP + 1))
    s = set(CHECKPOINTS)
    for L in milestone_levels(build):
        s.add(L)
        if L > 1:
            s.add(L - 1)
    return tuple(sorted(s))


# ----------------------------------------------------------------------------------------------------------- monster stand-in
MONSTER_FALLBACK_FLAG = "monster_fallback_D"
_DIFF_SCALE_FALLBACK = {      # [D] hp / dmg multipliers, ac / atk / dc additive; the sourced table is WP2's ``difficulty_scale``
    "casual": {"hp": 0.5, "ac": -8.0, "atk": -6.0, "dmg": 0.5, "dc": -4.0},
    "normal": {"hp": 0.75, "ac": -4.0, "atk": -3.0, "dmg": 0.75, "dc": -2.0},
    "hard": {"hp": 1.0, "ac": 0.0, "atk": 0.0, "dmg": 1.0, "dc": 0.0},
    "elite": {"hp": 1.5, "ac": 6.0, "atk": 5.0, "dmg": 1.5, "dc": 4.0},
}

from . import monsters as _monsters


def fallback_monster(level: int, difficulty: str = "hard") -> dict:
    """Documented stand-in for ``monsters.monster_at`` (same keys, level D, ``source`` says so). Anchored on the WP0 monster fixture
    (level 20 hard: hp 9800, ac 62, attack 44, 95 per hit, 6 in a pack); every constant is in ``PARAMS``. Used only when ``monsters.monster_at`` rejects its arguments."""
    P = PARAMS
    L = max(1, min(LEVEL_CAP, int(level)))
    dk = str(difficulty or "hard").lower()
    rskull = int(dk[1:]) if dk.startswith("r") and dk[1:].isdigit() else 0
    sc = _DIFF_SCALE_FALLBACK[_diff_key(dk)]
    hp = max(P["monster_hp_floor"], P["monster_hp20"] * (L / 20.0) ** P["monster_hp_exp"]) * sc["hp"]
    dmg = P["monster_dmg_per_level"] * L * sc["dmg"]
    if rskull:
        from . import reaper
        dmg *= reaper.dmg_taken(rskull)
    n_pack = int(round(P["monster_pack_base"] + P["monster_pack_per_10_levels"] * L / 10.0))
    sv = P["monster_save_base"] + L
    ev = {k: "D" for k in ("hp", "ac", "attack_bonus", "dmg_per_hit", "dps_in", "saves", "dc", "dc_trap", "dc_cc_save", "dc_taunt", "n_pack",
                           "prr", "mrr", "fortification")}
    return {
        "level": L, "difficulty": difficulty, "skull": rskull, "hp": float(hp), "ac": P["monster_ac_base"] + P["monster_ac_per_level"] * L + sc["ac"],
        "attack_bonus": P["monster_atk_base"] + P["monster_atk_per_level"] * L + sc["atk"], "dmg_per_hit": float(dmg),
        "dps_in": float(dmg * P["monster_swings_per_s"]),
        "saves": {"fort": sv, "ref": sv - 4.0, "will": sv - 6.0},
        "dc": P["monster_dc_base"] + L + sc["dc"], "dc_trap": P["monster_dc_trap_base"] + L + sc["dc"],
        "dc_cc_save": sv + 0.8 * L, "dc_taunt": P["monster_dc_taunt_base"] + L + sc["dc"],
        "n_pack": n_pack, "pack_hp": float(hp) * n_pack, "prr": P["monster_prr_per_level"] * L, "mrr": P["monster_mrr_per_level"] * L,
        "fortification": 0.0, "evidence": ev, "source": f"leveling_par.fallback_monster ({MONSTER_FALLBACK_FLAG}, level D stand-in)",
    }


def monster(level: int, difficulty: str = "hard", *, anchor: str = "quest") -> dict:
    """``monsters.monster_at(level, difficulty)`` (WP2), else :func:`fallback_monster` for a level or difficulty it rejects. Check ``source`` for the origin.

    ONE damage anchor for the whole leveling score (audit LV-06): Casual to Elite read the QUEST anchor of ``reaper_leveling`` (Elite hit
    ``dmg_quest_hit`` of an ordinary quest monster at ``dmg_quest_level``), exactly like the R1..R10 rows of the Reaper path, so that R1 is never easier than
    Elite. Before, the Reaper path used 900 at level 24 and these rows the raid anchor (R10 raid mobs, 36 000 base at level 34: 1 616 at level 24), so
    R1 hit 33 % softer than Elite. ``anchor="raid"`` returns the former raid-anchored row (and an R-n difficulty, the endgame profile, keeps it: that content
    IS a raid). The K3 par was refitted on the quest anchor (``tools/fit_par.py --only K3,K5,KH``)."""
    d = str(difficulty).lower()
    try:
        if anchor == "quest" and d in DIFFICULTIES:
            from . import reaper_leveling as RL
            row = dict(_monsters.monster_at(int(level), d, params=RL.quest_params()))
            row.setdefault("flags", [])
            row.setdefault("evidence", {})
            return RL._quest_row(row, True)
        return _monsters.monster_at(int(level), difficulty)
    except (ValueError, KeyError):
        pass
    return fallback_monster(level, difficulty)


def monster_is_fallback(m: dict) -> bool:
    return MONSTER_FALLBACK_FLAG in str(m.get("source", ""))
