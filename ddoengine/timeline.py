"""Event-driven time axis for the damage model (Round 7, WP4; design section 2.3).

    python -m ddoengine.timeline <build_id_or_path> [--scenario P_boss] [--engine E] [--n 200] [--duration 60] [--seed 0]
                                 [--target-hp N] [--json]

``damage.evaluate`` returns a closed-form average rate. This module turns the same numbers into a stochastic, time-ordered
simulation so the engine can answer the questions an average cannot: damage in the first 15 / 30 / 60 s of a fight, the spread
between two attempts, the time to kill a target of a given HP, and the effect of cooldowns and boost windows.

Design rules
------------
* The closed form stays the reference. Every stream below is built so that its **mean equals the closed-form term** it replaces
  (hit damage, doublestrike, sneak, imbue, procs, shield bash, actives net of the displaced auto-attack time, spell casts), which
  is what ``Summary.closed_form_dps`` is compared with in the tests. What the simulation adds is the time structure: the 4-swing
  attack cycle, Bernoulli crits / doublestrikes / sneaks / procs, cooldown-limited actives scheduled by a greedy rule with their
  animation time and boost windows, spell casts limited by cooldowns and the SP budget of the solved rotation, a target with HP.
* Public API (frozen, design 5.3.1): ``simulate(sheet, engine, scenario, *, seed=0, duration=60.0, target_hp=None, rotation=None)
  -> Timeline`` and ``run_many(sheet, engine, scenario, *, n=200, seed=0, duration=60.0, target_hp=None) -> Summary``.
  Keyword-only additions (all defaulted): ``build`` (procs, actives and spell ownership need the Build, exactly as in
  ``damage.evaluate``), ``params`` (damage/ parameter overrides), ``tl_params`` (this module's PARAMS), ``model`` (a prepared
  model, so ``run_many`` evaluates the closed form once).
* Deterministic: one ``random.Random`` per run, seeded ``seed`` (``simulate``) or ``seed + i`` (``run_many``, run i).
* stdlib only. Reads ``damage`` through ``evaluate`` and its frozen private helpers, ``spells`` read-only, nothing else is mutated.

Evidence letters (E exact, M measured, C community, D hypothesis) are in PARAMS; every D constant has a PARAM_RANGES entry.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from dataclasses import dataclass, field

from . import damage

# --------------------------------------------------------------------------- parameters
#: name -> (value, evidence letter, source). Overridable per call through ``tl_params``.
PARAMS: dict = {
    "cycle_shape": ((0.0, 0.0, 1.0, 2.0), "D",
                    "swings 3 and 4 of the attack cycle deal +10 % / +20 % (damage.PARAMS cycle_bonus 1.075, synthese 2.2 #9); the shape is relative so a "
                    "different cycle_bonus rescales it and the mean multiplier stays equal to cycle_bonus"),
    "swing_delay_spread": (0.0, "D",
                           "AttackRates.xml gives only the mean attacks per minute (E); the uneven delays inside a 4-swing cycle are not in any "
                           "repository file, so the delays are equal by default. Spread s makes the four delays (1-s, 1, 1, 1+s) x mean"),
    "default_target_hp": (1_500_000.0, "C", "data/targets/legendary_raid_boss.json hp 1.5M (forum threads 23069, 23591, 30652, 31124; src#maint-dps-ground-truth 2)"),
    "ttk_exact_horizon_s": (120.0, "D", "physical engines are simulated exactly up to this length to find a kill time; beyond it the remainder is "
                            "extrapolated at the closed-form rate (spell engines: the solved window, because the SP budget does not refill)"),
    "sneak_bernoulli": (True, "D", "sneak attack lands on a Bernoulli(sneak_frac) draw per hit, amount scaled to keep the closed-form mean (damage.PARAMS sneak_frac D)"),
    "melee_oh_phase": (0.5, "D", "the off-hand swing follows the main-hand swing by this fraction of the swing interval (alternating hands)"),
    "action_gap_s": (0.0, "D", "idle seconds between an active's animation and the next decision (global cooldown reaction time)"),
    "active_hit_s": (0.5, "D", "an active's damage lands this fraction of its animation after it starts"),
    "vuln_ramp": (False, "D", "Vulnerability stacks build up from the build's own hits: 1 % per stack, 3 s duration, 20 stacks (wiki Vulnerability, E for the rule); "
                  "off by default because the scenario vuln is an uptime-weighted constant already in the closed form"),
    "vuln_stack_s": (3.0, "E", "wiki Vulnerability: each stack lasts 3 s"),
    "vuln_stack_pct": (1.0, "E", "wiki Vulnerability: 1 % per stack"),
    "vuln_max_stacks": (20, "E", "wiki Vulnerability: up to 20 stacks"),
    "windows": ((), "D", "extra damage windows [(start_s, end_s, multiplier)] (helpless, boss vulnerable phases): none by default"),
    "tail_floor_dps": (1.0, "D", "extrapolated kill time never divides by less than this rate"),
}

#: D constants swept by ``--sensitivity`` style studies: name -> (lo, hi).
PARAM_RANGES: dict = {
    "swing_delay_spread": (0.0, 0.25),
    "melee_oh_phase": (0.0, 1.0),
    "action_gap_s": (0.0, 1.0),
    "active_hit_s": (0.0, 1.0),
    "ttk_exact_horizon_s": (60.0, 300.0),
    "tail_floor_dps": (0.1, 10.0),
}

MAX_HORIZON_S = 3600.0
#: Tolerance on the two ends of an animation window. actives.py reports ``animation_s`` rounded to 4 decimals and, by default, it is one swing slot (60 / APM):
#: without it the swing at the end of a rounded-up window was lost too (two swings per active on a 36 / min repeater, engine loop 148).
ANIM_EPS_S = 1e-3
Event = tuple          # (t: float, kind: str, amount: float, source: str)


def resolve_tl_params(over: dict | None = None) -> dict:
    """PARAMS values with ``over`` applied; an unknown key raises ValueError ending with a ``Fix:`` line."""
    out = {k: v[0] for k, v in PARAMS.items()}
    for k, v in (over or {}).items():
        if k not in PARAMS:
            raise ValueError(f"unknown timeline parameter {k!r}.\nFix: use one of {sorted(PARAMS)}")
        out[k] = v
    return out


# --------------------------------------------------------------------------- result types
@dataclass
class Timeline:
    """One simulated fight: ``events`` are (t, kind, amount, source) sorted by t, ``per_second[i]`` is the damage in [i, i+1)."""
    events: list
    per_second: list
    seed: int
    duration: float
    total: float = 0.0
    killed_at: float | None = None
    target_hp: float | None = None
    closed_form_dps: float = 0.0
    by_source: dict = field(default_factory=dict)
    assumptions: list = field(default_factory=list)

    def dps(self, t0: float = 0.0, t1: float | None = None) -> float:
        """Mean damage per second over [t0, t1) (default: the whole duration)."""
        t1 = self.duration if t1 is None else t1
        if t1 <= t0:
            return 0.0
        return sum(a for (t, _k, a, _s) in self.events if t0 <= t < t1) / (t1 - t0)

    def to_dict(self) -> dict:
        return {"seed": self.seed, "duration": self.duration, "total": self.total, "killed_at": self.killed_at, "target_hp": self.target_hp,
                "closed_form_dps": self.closed_form_dps, "by_source": dict(self.by_source), "per_second": list(self.per_second),
                "events": [list(e) for e in self.events], "assumptions": list(self.assumptions)}


@dataclass
class Summary:
    """Result of ``run_many``. All the fields of the contract (design 5.3.1) are floats except ``time_to_kill`` (dict of floats) and ``assumptions``."""
    mean_dps: float
    p10: float
    p90: float
    dps_first_15: float
    dps_first_30: float
    dps_first_60: float
    time_to_kill: dict
    variance: float
    closed_form_dps: float
    assumptions: list
    n: int = 0
    seed: int = 0
    duration: float = 60.0
    engine: str = ""
    target_hp: float = 0.0
    extrapolated_fraction: float = 0.0
    by_source: dict = field(default_factory=dict)
    evidence: str = "D"

    def to_dict(self) -> dict:
        return {"mean_dps": self.mean_dps, "p10": self.p10, "p90": self.p90, "dps_first_15": self.dps_first_15, "dps_first_30": self.dps_first_30,
                "dps_first_60": self.dps_first_60, "time_to_kill": dict(self.time_to_kill), "variance": self.variance,
                "closed_form_dps": self.closed_form_dps, "assumptions": list(self.assumptions), "n": self.n, "seed": self.seed,
                "duration": self.duration, "engine": self.engine, "target_hp": self.target_hp,
                "extrapolated_fraction": self.extrapolated_fraction, "by_source": dict(self.by_source), "evidence": self.evidence}


# --------------------------------------------------------------------------- model preparation
@dataclass
class Model:
    """Everything the stochastic run needs, extracted once from one ``damage.evaluate`` call."""
    kind: str                 # "physical" | "caster" | "stream"
    engine: str
    window: float             # seconds the closed form was priced over (fight_s = window_s)
    closed_form: float
    tp: dict                  # resolved timeline parameters
    hp: float
    hp_source: str
    assumptions: list
    base_dps: float = 0.0
    physical: dict = field(default_factory=dict)
    actives: dict = field(default_factory=dict)
    spells: dict = field(default_factory=dict)
    sustained_dps: float | None = None
    vuln: float = 0.0


def _f(x, d: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _target_hp(sc: dict, tp: dict, target_hp: float | None) -> tuple:
    if target_hp is not None:
        if not target_hp > 0:
            raise ValueError("target_hp must be > 0.\nFix: pass a positive number of hit points or None for the scenario's target")
        return float(target_hp), "argument"
    hp = (sc.get("target") or {}).get("hp")
    if isinstance(hp, dict):
        hp = hp.get("value")
    if hp is not None and _f(hp) > 0:
        return _f(hp), "scenario target"
    return float(tp["default_target_hp"]), "default_target_hp [C]"


def _crit_mix(d: dict, P_confirm: float, p_fort: float) -> tuple:
    """(q, Mc): probability that a hit is a confirmed crit and the mean crit multiple, backed out of damage.weapon_hit's mean so that
    (1-q) + q Mc == hit_mh / (scaled_mh x p_hit). ``hit_mh`` is the mean per attack roll (a miss counts 0), so the per-hit baseline is ``p_hit``
    (0.95 in constant mode), not 1; ``_prepare_physical`` prices the stream at ``scaled_mh x p_hit`` per roll."""
    scaled = _f(d.get("scaled_mh"))
    hit = _f(d.get("hit_mh"))
    q = max(0.0, min(1.0, _f(d.get("crit_p")) * P_confirm * p_fort))
    p_hit = _f(d.get("p_hit"), 0.95)
    if scaled <= 0 or q <= 0 or hit <= 0 or p_hit <= 0:
        return 0.0, 1.0
    mc = 1.0 + (hit / (scaled * p_hit) - 1.0) / q
    if mc < 1.0:          # no confirmed-crit gain on the sheet (fortification, crit-immune target) or a rounding hair below it: no crit variance then
        return 0.0, 1.0
    return q, mc


def _physical_riders(terms: dict, hit_rate: float, sneak_p: float) -> list:
    """Per-hit riders (sneak, imbue, area) of the physical stream, from the closed-form terms."""
    riders = []
    if hit_rate > 0:
        if terms.get("sneak", 0) > 0:
            p = sneak_p if sneak_p > 0 else 1.0
            riders.append({"name": "sneak", "kind": "rider", "p": p, "amount": terms["sneak"] / hit_rate / p})
        if terms.get("imbue", 0) > 0:
            riders.append({"name": "imbue", "kind": "rider", "p": 1.0, "amount": terms["imbue"] / hit_rate})
        if terms.get("aoe", 0) > 0:
            riders.append({"name": "aoe", "kind": "rider", "p": 1.0, "amount": terms["aoe"] / hit_rate})
    return riders


def _physical_procs(ev: dict, hit_rate: float) -> list:
    """Structured procs of the closed form as per-hit Bernoulli draws."""
    procs = []
    for pr in (((ev.get("extras") or {}).get("procs") or {}).get("by_proc") or []):
        tps, dps = _f(pr.get("triggers_per_s")), _f(pr.get("dps"))
        if tps > 0 and dps > 0 and hit_rate > 0:
            # lam triggers per hit (can exceed 1 when a proc fires on every doublestrike repeat): floor(lam) + Bernoulli(frac), amount keeps the mean
            procs.append({"name": str(pr.get("name")), "lam": tps / hit_rate, "amount": dps / tps, "trigger": pr.get("trigger")})
    return procs


def _physical_bash(d: dict, apm: float, P: dict):
    """Shield bash as a per-attack Bernoulli (None without bash damage)."""
    bash = None
    if _f(d.get("bash_dps")) > 0 and apm > 0:
        bashes = _f(d.get("bashes_min")) or min(60.0, apm * _f(P.get("bash_chance"), 0.3))      # round 7: the closed form's own bash rate (cooldown, declared chance)
        if bashes > 0:
            bash = {"p": min(1.0, bashes / apm), "amount": _f(d["bash_dps"]) * 60.0 / bashes}
    return bash


def _prepare_physical(ev: dict, sc: dict, P: dict, p_fort: float, tp: dict, A: list, sneak_frac=None) -> tuple:
    d = ev.get("details") or {}
    terms = ev["terms"]
    p_oh = _f(d.get("p_oh"))
    # details["attacks_s"] counts swings that hit (x rel_hit): divide it back to get the real swing rate
    attacks_s = _f(d.get("attacks_s")) / max(_f(d.get("p_hit"), 0.95), 1e-9)
    apm = attacks_s * 60.0 / (1.0 + p_oh) if attacks_s > 0 else 0.0
    hits_mh_min, hits_oh_min = _f(d.get("hits_mh_min")), _f(d.get("hits_oh_min"))
    ds_mh = max(0.0, hits_mh_min / apm - 1.0) if apm > 0 else 0.0
    ds_oh = max(0.0, hits_oh_min / (apm * p_oh) - 1.0) if apm > 0 and p_oh > 0 else 0.0
    k_w = _f(d.get("k_weapon"), 1.0)
    hit_mh, hit_oh = _f(d.get("hit_mh")), _f(d.get("hit_oh"))
    q, mc = _crit_mix(d, _f(P.get("p_confirm"), 1.0), p_fort)
    cycle = _f(P.get("cycle_bonus"), 1.0) if ev.get("kind") == "melee" else 1.0
    shape = tuple(tp["cycle_shape"])
    mean_shape = sum(shape) / len(shape)
    # pattern_i = 1 + a x shape_i with a chosen so that mean(pattern) == cycle (the closed form multiplies the weapon term by cycle)
    a = (cycle - 1.0) / mean_shape if mean_shape > 0 else 0.0
    pattern = [1.0 + a * s for s in shape]
    hit_rate = (hits_mh_min + hits_oh_min) / 60.0
    scaled_mh = _f(d.get("scaled_mh"))
    # q > 0: the stream is per roll, so the non-crit amount is scaled_mh x p_hit and base x (1 + q (mc - 1)) == hit_mh x k_w (mean of the closed form)
    base_mh = (scaled_mh * _f(d.get("p_hit"), 0.95) if scaled_mh > 0 and q > 0 else hit_mh) * k_w
    oh_ratio = hit_oh / hit_mh if hit_mh > 0 else 0.0
    sneak_p = max(0.0, min(1.0, _f(P.get("sneak_frac") if sneak_frac is None else sneak_frac, 0.5))) if tp["sneak_bernoulli"] else 1.0
    riders = _physical_riders(terms, hit_rate, sneak_p)
    procs = _physical_procs(ev, hit_rate)
    if not procs and terms.get("procs", 0) > 0 and hit_rate > 0:      # sheet / rotation procs without a structured list: one lump per hit
        riders.append({"name": "procs", "kind": "proc", "p": 1.0, "amount": terms["procs"] / hit_rate})
    bash = _physical_bash(d, apm, P)
    if terms.get("auto", 0) <= 0 and not riders and not procs:
        A.append("no auto-attack damage in the closed form: only actives (if any) are simulated")
    return {"apm": apm, "p_oh": p_oh, "ds_mh": ds_mh, "ds_oh": ds_oh, "q": q, "mc": mc, "pattern": pattern, "base_mh": base_mh,
            "oh_ratio": oh_ratio, "riders": riders, "procs": procs, "bash": bash, "hit_rate": hit_rate, "cycle": cycle}, d


def _restore_displaced_procs(phys: dict, ev: dict, P: dict, actives: dict) -> None:
    """Undo the second cut of the proc rate by displaced swings: the closed-form proc rows are already net of ``auto_time_lost_frac``
    (``procs_displaced_by_actives``) and ``_run_physical`` suspends those swings again, but only when it schedules an ability."""
    lost = _f((((ev.get("extras") or {}).get("actives") or {}).get("view") or {}).get("auto_time_lost_frac"))
    if phys["procs"] and actives.get("abilities") and P.get("procs_displaced_by_actives") and 0.0 < lost < 1.0:
        for pr in phys["procs"]:
            pr["lam"] /= 1.0 - lost


def _prepare_actives(ev: dict, base_dps: float, tp: dict, A: list) -> dict:
    act = (ev.get("extras") or {}).get("actives")
    if not act:
        return {}
    view = act.get("view") or {}
    anim = _f(act.get("animation_s"), 0.5)
    abil = []
    passive_gain = 0.0
    passive_names = []
    for aid, v in (view.get("abilities") or {}).items():
        cd = _f(v.get("cooldown_s"))
        gain = _f(v.get("buff_gain_frac"))
        upm = _f(v.get("uses_per_min"))
        if v.get("passive") and gain > 0 and upm <= 0 and cd <= 0:
            # a no-cooldown uptime-weighted debuff or buff (Horizon Walker Marking): no use, no animation, a permanent multiplier of gain x uptime on the
            # hit stream, as the closed form prices it (actives.py passive_dps = gain x uptime x base DPS); not an ability window
            passive_gain += gain * max(0.0, min(1.0, _f((v.get("debuff") or {}).get("uptime"), 1.0)))
            passive_names.append(v.get("name") or aid)
            continue
        cd_raw = cd
        buff_dps = _f(v.get("dps_from_buff"))
        dur = 0.0
        if gain > 0 and base_dps > 0 and upm > 0 and buff_dps > 0:
            dur = buff_dps * 60.0 / (gain * base_dps * upm)       # derived from the amortised buff (fallback when actives.py gives no length)
            if cd_raw > 0:
                dur = min(dur, cd_raw)
            if _f(v.get("duration_s")) > 0:                       # actives.py exposes the buff length (integration, round 7): it wins over the derived one
                dur = min(_f(v["duration_s"]), cd_raw) if cd_raw > 0 else _f(v["duration_s"])
        if upm > 0:        # the closed form's scheduler also pays ki / SP and shared groups: its sustained rate is the longest period it implies
            cd = max(cd, 60.0 / upm)
        dmg = _f(v.get("dmg_per_use"))
        value = dmg + gain * base_dps * dur - anim * base_dps
        if value <= 0:
            continue
        abil.append({"id": aid, "name": v.get("name") or aid, "kind": v.get("kind"), "cooldown": max(cd, 0.0), "group": v.get("group") or None,
                     "damage": dmg, "gain": gain, "duration": dur, "value": value, "amortised": bool(v.get("amortised")),
                     "level": v.get("level")})
    if passive_gain > 0:
        A.append(f"passive uptime-weighted buffs ({', '.join(passive_names)}): a constant +{passive_gain:.1%} on every auto-attack hit, rider and proc "
                 "(gain x uptime of the actives view), not scheduled as an ability and not applied to active strike damage")
    if abil:
        A.append(f"actives: {len(abil)} scheduled greedily on cooldown (best net value first, {anim:.2f} s animation each, auto-attack suspended "
                 "during the animation, buffs as multiplicative-additive windows); animation length and cooldown groups are level D in actives.py")
    return {"abilities": abil, "anim": anim, "passive_gain": passive_gain}


def _spell_tables():
    """``(spell table, Quicken cast factor, epic strike names, element lookup)`` of spells.py (the lookup is ``spells._tab``: Pierce / Bludgeon / Slash
    read the sheet's physical key); a flat cast model when it cannot be read."""
    try:
        from . import spells as spells_mod
        table = spells_mod.tables()[0]
        rules = spells_mod.rules()
        q_factor = float(rules["metamagic"]["Quicken"]["cast_factor"])
        epic = set(rules["epic_strike"]["names"])
        tab = spells_mod._tab
    except Exception:  # noqa: BLE001 - read-only callback; a failure leaves a flat cast model
        table, q_factor, epic = {}, 0.5, set()
        tab = lambda t, el: _f((t or {}).get(el) if isinstance(t, dict) else t)  # noqa: E731
    return table, q_factor, epic, tab


def _spell_opts(per, eb, vals, table, q_factor, epic, cast_base, form, p_fort, tab=None) -> list:
    """Castable options of the stochastic spell model: damage, cast time, cooldown, budget and crit mix per spell."""
    tab = tab or (lambda t, el: _f((t or {}).get(el) if isinstance(t, dict) else t))
    opts = []
    for r in per:
        name = r["spell"]
        ent = table.get(name.removesuffix(" (SLA)") if name != "Arcane Initiate" else "Magic Missile") or {}
        if r.get("via") == "eb" and eb:
            cast_s = 1.0 / max(_f(eb.get("shots_per_s"), 1.0), 1e-6)
            el = eb.get("blast_element") or "Force"
        else:
            cast_s = cast_base * (q_factor if "Quicken" in (r.get("metas") or []) else 1.0)
            if r.get("cast_s") is not None:        # the solver's own cast time (class constant, override, cast_uptime, Quicken / Accelerate): the budget was priced with it
                cast_s = _f(r.get("cast_s"))
            parts = ent.get("parts") or []
            el = (parts[0].get("power") or parts[0].get("damage") or "Force") if parts else "Force"
        c = max(0.0, min(1.0, _f(tab(vals.get("spell_crit") or {}, el)) / 100.0)) * p_fort
        if r.get("via") == "weapon":               # the swings of a hybrid build land at their average: no spell crit applies to them [D]
            c = 0.0
        scd = _f(tab(vals.get("spell_crit_damage") or {}, el))
        m = 2.0 if form == "wiki" else (1.0 + scd / 100.0 if form == "a" else (3.0 + scd / 100.0 if form == "mit" else 2.0 + scd / 100.0))
        e = 1.0 + c * (m - 1.0)
        opts.append({"name": name, "damage": _f(r.get("damage_per_cast")), "cast_s": max(cast_s, 1e-3), "cooldown": _f(r.get("cooldown_s")),
                     "budget": _f(r.get("casts")), "c": c, "m": m, "e": e if e > 0 else 1.0, "via": r.get("via"),
                     "group": "epic_strike" if (name in epic or ent.get("epic_strike")) else ("eb" if r.get("via") == "eb" else name), "element": el})
    return opts


def _spell_mantles(sm: dict, eb, per, window) -> list:
    """Mantle procs of the Eldritch Blast, expressed per EB shot."""
    mantles = []
    if eb:
        eb_casts = sum(_f(r.get("casts")) for r in per if r.get("via") == "eb")
        for r in (sm.get("mantles") or []):
            dps, dmg = _f(r.get("dps")), _f(r.get("damage_per_proc"))
            if dps > 0 and dmg > 0 and eb_casts > 0:
                per_shot = dps * window / eb_casts           # expected mantle damage per EB shot
                mantles.append({"name": r.get("name", "mantle"), "p": min(1.0, per_shot / dmg), "amount": dmg if per_shot < dmg else per_shot})
    return mantles


def _sustained_dps(sm: dict):
    """Sustained 180 s DPS of the spell model, when it carries one."""
    sustained = None
    dbd = sm.get("dps_by_duration") or {}
    for key in (180, "180", 180.0):
        if key in dbd:
            sustained = _f(dbd[key])
            break
    return sustained


def _prepare_spells(ev: dict, sheet: dict, sc: dict, tp: dict, window: float, A: list) -> dict:
    det = ev.get("details") or {}
    sm = det.get("spell_model") or {}
    per = [r for r in (sm.get("per_spell") or []) if not str(r.get("spell", "")).startswith("EB mantle")]
    if not per:
        return {}
    vals = sheet.get("values", sheet)
    table, q_factor, epic, tab = _spell_tables()
    cast_base = _f((ev.get("params") or {}).get("cast_s"), 1.0)
    crit = sm.get("crit") or {}
    form = crit.get("form", "v2")
    p_fort = _f(crit.get("p_fort"), 1.0) if crit.get("applies_to_fort") else 1.0
    eb = sm.get("eb") or None
    opts = _spell_opts([r for r in per if r.get("via") != "proc"], eb, vals, table, q_factor, epic, cast_base, form, p_fort, tab)
    procs = _spell_procs(per, window, opts)
    mantles = _spell_mantles(sm, eb, per, window)
    sustained = _sustained_dps(sm)
    A.append(f"spells: casts follow the solved rotation of spells.py over {window:g} s (count per spell, cooldowns, shared groups, cast times, "
             "Quicken halving); each cast draws a crit with the sheet's crit chance and the model's crit form [D]; DoTs land as one lump at the cast")
    return {"opts": opts, "mantles": mantles, "sustained": sustained, "procs": procs}


def _spell_procs(per, window, opts) -> list:
    """On-spellcast and tree procs (spells.tree_proc_rows / spellcast_proc_rows): no cast of their own; they ride on the casts, at most one per
    internal cooldown, as many in the window as spells prices (2026-12-06)."""
    procs = []
    for r in per:
        if r.get("via") != "proc":
            continue
        dmg = _f(r.get("damage_per_cast"))
        if dmg > 0 and _f(r.get("dps")) > 0:
            procs.append({"name": r["spell"], "amount": dmg, "n": _f(r.get("dps")) * window / dmg, "cooldown": _f(r.get("cooldown_s")),
                          "triggers": set(r.get("triggers") or ())})
    for pr in procs:
        # a tree proc fires only after a cast of one of the spells that trigger it (spells.tree_proc_rows ``triggers``); no list = any cast
        casts = sum(o["budget"] for o in opts if not pr["triggers"] or o["name"] in pr["triggers"])
        pr["p"] = 1.0 if pr["cooldown"] > 0 else min(1.0, pr["n"] / max(casts, 1e-9))
    return procs


def prepare(sheet: dict, engine: str, scenario: dict | None = None, *, build=None, rotation: dict | None = None, params: dict | None = None,
            duration: float = 60.0, target_hp: float | None = None, tl_params: dict | None = None) -> Model:
    """Run ``damage.evaluate`` once with the pricing window set to max(duration, 60) s and extract the stochastic model from it."""
    if not duration > 0:
        raise ValueError("duration must be > 0.\nFix: pass a positive number of seconds")
    tp = resolve_tl_params(tl_params)
    window = max(float(duration), 60.0)
    sc = dict(scenario or {})
    sc["fight_s"] = window
    sc["window_s"] = window
    ev = damage.evaluate(sheet, engine, sc, rotation, dict(params or {}), build=build)
    spec = damage.ENGINES[engine]
    A: list = [f"closed form priced over {window:g} s (fight_s = window_s = max(duration, 60)); the simulated mean is taken over the first {duration:g} s"]
    hp, hp_src = _target_hp(sc, tp, target_hp)
    P = ev.get("params") or {}
    p_fort = 1.0
    sneak_frac = None
    try:
        rot_used = rotation if rotation is not None else spec["rotation"]
        Pfull = damage.resolve_params(rot_used, sc, dict(params or {}))
        tgt = damage._target(sc, damage._vals(sheet), Pfull, [])
        p_fort = _f(tgt.get("p_fort"), 1.0)
        sneak_frac = tgt.get("sneak_frac")        # the resolved target value (scenario sneak_frac or helpless_frac), as the closed form prices it
    except Exception:  # noqa: BLE001 - private helpers may move; fortification then does not thin the crit stream
        p_fort = 1.0
    v = _f((sc.get("target") or {}).get("vuln"))
    v = v / 100.0 if v > 1 else v
    m = Model(kind="stream", engine=engine, window=window, closed_form=float(ev["dps_total"]), tp=tp, hp=hp, hp_source=hp_src, assumptions=A, vuln=v)
    terms = ev["terms"]
    if spec["kind"] == "caster":
        sp = _prepare_spells(ev, sheet, sc, tp, window, A)
        if sp:
            m.kind, m.spells = "caster", sp
            m.sustained_dps = sp.get("sustained")
        else:
            A.append("caster result without a structured spell list (ki or legacy rotation): damage is a uniform one-per-second stream of the closed-form rate")
        return m
    phys, _d = _prepare_physical(ev, sc, P, p_fort, tp, A, sneak_frac)
    m.kind, m.physical = "physical", phys
    m.base_dps = sum(_f(terms.get(k)) for k in ("auto", "sneak", "imbue", "procs", "aoe"))
    m.actives = _prepare_actives(ev, m.base_dps, tp, A)
    _restore_displaced_procs(phys, ev, P, m.actives)
    A.append(f"auto-attack: {phys['apm']:.1f} main-hand swings per minute (AttackRates.xml E for melee, ranged rates D), 4-swing cycle multipliers "
             f"{[round(x, 3) for x in phys['pattern']]} [D], hit crit probability {phys['q']:.3f} x {phys['mc']:.2f} (backed out of damage.weapon_hit), "
             f"doublestrike {phys['ds_mh']:.0%} main hand / {phys['ds_oh']:.0%} off hand")
    if m.vuln > 0 and tp["vuln_ramp"]:
        A.append("vulnerability ramps from 0 to the scenario value with the build's own hits (1 % per stack, 3 s, 20 stacks) [E rule, D application]")
    return m


# --------------------------------------------------------------------------- runs
def _plan_actives(m: Model, horizon: float) -> tuple:
    """Greedy cooldown schedule over [0, horizon): returns (uses, suspensions, buff windows), all deterministic."""
    ab = m.actives.get("abilities") or []
    anim = _f(m.actives.get("anim"), 0.5)
    if not ab:
        return [], [], []
    gap = m.tp["action_gap_s"]
    ready: dict = {}
    gready: dict = {}
    t, uses, susp, bufs = 0.0, [], [], []
    for _ in range(100000):
        if t >= horizon - 1e-9:
            break
        cands = [a for a in ab if ready.get(a["id"], 0.0) <= t + 1e-9 and (not a["group"] or gready.get(a["group"], 0.0) <= t + 1e-9)]
        if not cands:
            pend = [r for r in list(ready.values()) + list(gready.values()) if r > t + 1e-9]
            if not pend:
                break
            t = min(pend)
            continue
        best = max(cands, key=lambda a: a["value"])
        cd = max(best["cooldown"], anim)
        ready[best["id"]] = t + cd
        if best["group"]:
            gready[best["group"]] = t + cd
        uses.append((t + anim * m.tp["active_hit_s"], best))
        susp.append((t, t + anim))
        if best["gain"] > 0 and best["duration"] > 0:
            bufs.append((t + anim, t + anim + best["duration"], best["gain"]))
        t += anim + gap
    return uses, susp, bufs


def _run_physical(m: Model, rng: random.Random, horizon: float) -> list:
    ph = m.physical
    ev: list = []
    uses, susp, bufs = _plan_actives(m, horizon)
    for t, a in uses:
        ev.append((t, "active", a["damage"], "active:" + a["name"]))
    wins = list(m.tp["windows"] or ())
    ramp = bool(m.tp["vuln_ramp"]) and m.vuln > 0
    recent: list = []

    passive_gain = _f(m.actives.get("passive_gain"))

    def mult_at(t: float) -> float:
        k = 1.0 + passive_gain
        for (b0, b1, g) in bufs:
            if b0 <= t < b1:
                k += g
        for (w0, w1, wm) in wins:
            if w0 <= t < w1:
                k *= wm
        if ramp:
            stacks = min(int(m.tp["vuln_max_stacks"]), sum(1 for x in recent if t - x < m.tp["vuln_stack_s"]))
            k *= (1.0 + min(m.vuln, stacks * m.tp["vuln_stack_pct"] / 100.0)) / (1.0 + m.vuln)
        return k

    def suspended(t: float) -> bool:
        for (s0, s1) in susp:
            if s0 - ANIM_EPS_S <= t < s1 - ANIM_EPS_S:
                return True
        return False

    apm = ph["apm"]
    if apm <= 0:
        return ev
    dt = 60.0 / apm
    spread = m.tp["swing_delay_spread"]
    delays = (1.0 - spread, 1.0, 1.0, 1.0 + spread)
    pattern = ph["pattern"]
    base, q, mc = ph["base_mh"], ph["q"], ph["mc"]
    t_nom, i = 0.0, 0
    while True:
        t = t_nom
        if t >= horizon:
            break
        # a swing that falls inside an active's animation is replaced by the animation (the closed form's displaced auto-attack time)
        hands = []
        if not suspended(t):
            hands.append((t, 1.0, ph["ds_mh"], "mh"))
        if ph["p_oh"] > 0 and rng.random() < ph["p_oh"] and not suspended(t_nom + dt * m.tp["melee_oh_phase"]):
            hands.append((t_nom + dt * m.tp["melee_oh_phase"], ph["oh_ratio"], ph["ds_oh"], "oh"))
        for (th, scale, ds, src) in hands:
            if th >= horizon:
                continue
            n_hits = 1 + int(ds) + (1 if rng.random() < ds - int(ds) else 0)     # doublestrike above 100 % repeats more than once (D12 caps are WP3's)
            k = mult_at(th)
            for h in range(n_hits):
                crit = q > 0 and rng.random() < q
                amount = base * scale * pattern[i % 4] * (mc if crit else 1.0) * k
                ev.append((th, "auto", amount, src if h == 0 else "doublestrike"))
                if ramp:
                    recent.append(th)
                for r in ph["riders"]:
                    if r["p"] >= 1.0 or rng.random() < r["p"]:
                        ev.append((th, r["kind"], r["amount"] * k, r["name"]))
                for pr in ph["procs"]:
                    lam = pr["lam"]
                    cnt = int(lam) + (1 if rng.random() < lam - int(lam) else 0)
                    for _c in range(cnt):
                        ev.append((th, "proc", pr["amount"] * k, "proc:" + pr["name"]))
        if ph["bash"] and hands and rng.random() < ph["bash"]["p"]:
            ev.append((t, "auto", ph["bash"]["amount"] * mult_at(t), "bash"))
        t_nom += dt * delays[i % 4]
        i += 1
        if len(ev) > 5_000_000:
            raise RuntimeError("timeline produced more than 5M events.\nFix: shorten the duration or the target HP")
    return ev


def _run_caster(m: Model, rng: random.Random, horizon: float) -> list:
    sp = m.spells
    opts = sp["opts"]
    budget = []
    for o in opts:
        b = o["budget"]
        n = math.floor(b) + (1 if rng.random() < b - math.floor(b) else 0)
        budget.append(n)
    wins = list(m.tp["windows"] or ())
    ready: dict = {}
    done = [0] * len(opts)
    procs = sp.get("procs") or []
    p_left = [math.floor(pr["n"]) + (1 if rng.random() < pr["n"] - math.floor(pr["n"]) else 0) for pr in procs]
    p_ready = [0.0] * len(procs)
    ev: list = []
    t = 0.0
    for _ in range(200000):
        if t >= horizon - 1e-9:
            break
        # a spell gated by a cooldown longer than its cast goes before the cooldown-free filler: a cooldown window lost cannot be cast later.
        # Among the gated ones the least slack (window left minus the time its remaining casts need) goes first, then damage per cast second.
        best, bv = None, None
        for i, o in enumerate(opts):
            if done[i] >= budget[i] or ready.get(o["group"], 0.0) > t + 1e-9:
                continue
            gated = o["cooldown"] > o["cast_s"] + 1e-9
            slack = (m.window - t) - ((budget[i] - done[i] - 1) * o["cooldown"] + o["cast_s"]) if gated else 0.0
            key = (gated, -slack, o["damage"] / o["cast_s"])
            if bv is None or key > bv:
                best, bv = i, key
        if best is None:
            pend = [r for i, o in enumerate(opts) if done[i] < budget[i] for r in [ready.get(o["group"], 0.0)] if r > t + 1e-9]
            if not pend:
                break
            t = min(pend)
            continue
        o = opts[best]
        done[best] += 1
        ready[o["group"]] = t + max(o["cooldown"], o["cast_s"])
        te = t + o["cast_s"]
        base = o["damage"] / o["e"]
        amount = base * (o["m"] if (o["c"] > 0 and rng.random() < o["c"]) else 1.0)
        k = 1.0
        for (w0, w1, wm) in wins:
            if w0 <= te < w1:
                k *= wm
        if te < horizon:
            ev.append((te, "spell", amount * k, "spell:" + o["name"]))
            if o["via"] == "eb":
                for mt in sp["mantles"]:
                    if rng.random() < mt["p"]:
                        ev.append((te, "proc", mt["amount"] * k, "proc:" + mt["name"]))
            for j, pr in enumerate(procs):
                if pr["triggers"] and o["name"] not in pr["triggers"]:
                    continue
                if p_left[j] > 0 and p_ready[j] <= te + 1e-9 and rng.random() < pr["p"]:
                    p_left[j] -= 1
                    p_ready[j] = te + pr["cooldown"]
                    ev.append((te, "proc", pr["amount"] * k, "proc:" + pr["name"]))
        t = te
    return ev


def _run_stream(m: Model, rng: random.Random, horizon: float, cut: float | None = None) -> list:
    """Fallback for results without structure: the closed-form rate, one chunk per second at its midpoint.

    The last partial second is sized to its length, and ``cut`` (the fight duration) splits the second that contains it, so a window
    ending at ``cut`` holds exactly ``closed_form * cut`` damage."""
    edges = [float(s) for s in range(int(math.ceil(horizon)))] + [float(horizon)]
    if cut is not None and 0.0 < cut < horizon and cut != math.floor(cut):
        edges = sorted(set(edges + [float(cut)]))
    return [((a + b) / 2.0, "stream", m.closed_form * (b - a), "closed_form") for a, b in zip(edges, edges[1:]) if b > a]


def _horizon(m: Model, duration: float) -> float:
    if m.kind == "physical":
        return min(MAX_HORIZON_S, max(m.window, float(duration), m.tp["ttk_exact_horizon_s"]))
    return min(MAX_HORIZON_S, max(m.window, float(duration)))


def _events(m: Model, rng: random.Random, horizon: float, cut: float | None = None) -> list:
    ev = _run_physical(m, rng, horizon) if m.kind == "physical" else (_run_caster(m, rng, horizon) if m.kind == "caster" else _run_stream(m, rng, horizon, cut))
    ev.sort(key=lambda e: e[0])
    return ev


def _kill(ev: list, hp: float) -> float | None:
    acc = 0.0
    for (t, _k, a, _s) in ev:
        acc += a
        if acc >= hp:
            return t
    return None


def _extrapolate(m: Model, ev: list, horizon: float, hp: float) -> float:
    """Kill time for a run that did not kill inside the exact horizon: remaining HP at the closed-form rate (sustained rate for casters)."""
    done = sum(a for (_t, _k, a, _s) in ev)
    rate = m.sustained_dps if (m.kind == "caster" and m.sustained_dps) else m.closed_form
    return horizon + (hp - done) / max(rate, m.tp["tail_floor_dps"])


def simulate(sheet: dict, engine: str, scenario: dict | None = None, *, seed: int = 0, duration: float = 60.0, target_hp: float | None = None,
             rotation: dict | None = None, build=None, params: dict | None = None, tl_params: dict | None = None, model: Model | None = None) -> Timeline:
    """One stochastic fight of ``duration`` seconds (stops at the kill when ``target_hp`` is reached before the end).

    ``target_hp=None`` keeps the whole duration (a parse on a dummy that cannot die); pass the HP to get ``killed_at``."""
    m = model or prepare(sheet, engine, scenario, build=build, rotation=rotation, params=params, duration=duration, target_hp=target_hp, tl_params=tl_params)
    rng = random.Random(seed)
    ev = _events(m, rng, float(duration), float(duration))
    killed = None
    if target_hp is not None:
        killed = _kill(ev, float(target_hp))
        if killed is not None:
            ev = [e for e in ev if e[0] <= killed]
    ev = [e for e in ev if e[0] < duration]
    per = [0.0] * int(math.ceil(duration))
    by_src: dict = {}
    total = 0.0
    for (t, _k, a, s) in ev:
        idx = min(int(t), len(per) - 1)
        per[idx] += a
        total += a
        key = s.split(":")[0] if s.startswith(("proc:", "spell:", "active:")) else s
        by_src[key] = by_src.get(key, 0.0) + a
    return Timeline(events=ev, per_second=per, seed=seed, duration=float(duration), total=total, killed_at=killed,
                    target_hp=(float(target_hp) if target_hp is not None else None), closed_form_dps=m.closed_form, by_source=by_src,
                    assumptions=list(m.assumptions))


def _pct(xs: list, p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    k = (len(s) - 1) * p
    lo = int(math.floor(k))
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def run_many(sheet: dict, engine: str, scenario: dict | None = None, *, n: int = 200, seed: int = 0, duration: float = 60.0,
             target_hp: float | None = None, build=None, rotation: dict | None = None, params: dict | None = None,
             tl_params: dict | None = None, model: Model | None = None) -> Summary:
    """``n`` independent fights (run i seeded ``seed + i``): spread of the mean DPS, DPS of the first 15 / 30 / 60 s, time to kill.

    ``mean_dps`` is the mean over the runs of the damage in [0, duration) / duration; ``p10`` / ``p90`` and ``variance`` are across
    runs of that per-run mean. ``time_to_kill`` is for ``target_hp`` (default: the scenario target's HP, else the legendary raid boss
    1.5M [C]); a run that has not killed inside the exact horizon is extrapolated at the closed-form rate (reported in the assumptions)."""
    if n < 1:
        raise ValueError("n must be >= 1.\nFix: pass at least one run")
    m = model or prepare(sheet, engine, scenario, build=build, rotation=rotation, params=params, duration=duration, target_hp=target_hp, tl_params=tl_params)
    hp = m.hp
    hp_src = m.hp_source
    if target_hp is not None:
        if not target_hp > 0:
            raise ValueError("target_hp must be > 0.\nFix: pass a positive number of hit points or None for the scenario's target")
        hp, hp_src = float(target_hp), "argument"
    horizon = _horizon(m, duration)
    means, f15, f30, f60, ttks = [], [], [], [], []
    by_src: dict = {}
    extrap = 0
    d = float(duration)
    for i in range(n):
        rng = random.Random(seed + i)
        ev = _events(m, rng, horizon, d)
        s_dur = s15 = s30 = s60 = 0.0
        for (t, _k, a, s) in ev:
            if t < d:
                s_dur += a
                key = s.split(":")[0] if s.startswith(("proc:", "spell:", "active:")) else s
                by_src[key] = by_src.get(key, 0.0) + a
            if t < 15.0:
                s15 += a
            if t < 30.0:
                s30 += a
            if t < 60.0:
                s60 += a
        means.append(s_dur / d)
        f15.append(s15 / min(15.0, horizon))
        f30.append(s30 / min(30.0, horizon))
        f60.append(s60 / min(60.0, horizon))
        k = _kill(ev, hp)
        if k is None:
            k = _extrapolate(m, ev, horizon, hp)
            extrap += 1
        ttks.append(k)
    mean = sum(means) / n
    var = sum((x - mean) ** 2 for x in means) / (n - 1) if n > 1 else 0.0
    A = list(m.assumptions)
    A.append(f"seed {seed}, n={n}, duration {duration:g} s, exact horizon {horizon:g} s; run i uses random.Random(seed + i)")
    A.append(f"time to kill for {hp:,.0f} HP ({hp_src}); {extrap}/{n} runs extrapolated beyond the horizon at "
             + (f"{m.sustained_dps:,.0f} DPS (sustained 180 s rate of spells.py)" if (m.kind == 'caster' and m.sustained_dps) else f"{m.closed_form:,.0f} DPS (closed form)"))
    A.append("evidence: structure (cycle, delays, cooldown scheduling, animation) is level D; the stream means equal the closed-form terms (levels as in damage.py)")
    return Summary(mean_dps=mean, p10=_pct(means, 0.10), p90=_pct(means, 0.90), dps_first_15=sum(f15) / n, dps_first_30=sum(f30) / n,
                   dps_first_60=sum(f60) / n, time_to_kill={"median": _pct(ttks, 0.5), "p10": _pct(ttks, 0.10), "p90": _pct(ttks, 0.90)},
                   variance=var, closed_form_dps=m.closed_form, assumptions=A, n=n, seed=seed, duration=d, engine=engine, target_hp=hp,
                   extrapolated_fraction=extrap / n, by_source={k: v / (n * d) for k, v in sorted(by_src.items(), key=lambda kv: -kv[1])})


# --------------------------------------------------------------------------- build helpers and CLI
def from_build(build, scenario_name: str = "P_boss", engine: str | None = None, overrides: dict | None = None) -> tuple:
    """(sheet, engine, scenario) of a Build under a named scenario, the way simparse computes them."""
    from . import scenario as scenario_mod, score as score_mod
    sc = scenario_mod.get(scenario_name, **(overrides or {}))
    sheet = score_mod.compute_sheet(build, sc)
    eng = engine or damage.detect_engine(build, sheet)[0]
    return sheet, eng, sc


def report(build, scenario_name: str = "P_boss", *, engine: str | None = None, n: int = 200, seed: int = 0, duration: float = 60.0,
           target_hp: float | None = None, overrides: dict | None = None) -> dict:
    """Summary of ``run_many`` for a Build as a dict (used by ``simparse --timeline``)."""
    sheet, eng, sc = from_build(build, scenario_name, engine, overrides)
    s = run_many(sheet, eng, sc, n=n, seed=seed, duration=duration, target_hp=target_hp, build=build)
    out = s.to_dict()
    out["scenario"] = scenario_name
    return out


def render(rep: dict) -> str:
    """Plain-text rendering of ``Summary.to_dict()``."""
    ttk = rep["time_to_kill"]
    L = [f"TIMELINE (stochastic, n={rep['n']}, seed {rep['seed']}, {rep['duration']:g} s) engine {rep['engine']}"
         + (f", scenario {rep['scenario']}" if rep.get("scenario") else ""),
         f"  closed form DPS        {rep['closed_form_dps']:>12,.0f}",
         f"  simulated mean DPS     {rep['mean_dps']:>12,.0f}   p10 {rep['p10']:,.0f}  p90 {rep['p90']:,.0f}   (std {math.sqrt(max(rep['variance'], 0)):,.0f})",
         f"  DPS first 15 s         {rep['dps_first_15']:>12,.0f}",
         f"  DPS first 30 s         {rep['dps_first_30']:>12,.0f}",
         f"  DPS first 60 s         {rep['dps_first_60']:>12,.0f}",
         f"  time to kill {rep['target_hp']:,.0f} HP: median {ttk['median']:.1f} s  p10 {ttk['p10']:.1f}  p90 {ttk['p90']:.1f}"
         + (f"   ({rep['extrapolated_fraction']:.0%} of runs extrapolated)" if rep.get("extrapolated_fraction") else "")]
    if rep.get("by_source"):
        L.append("  by source (DPS): " + ", ".join(f"{k} {v:,.0f}" for k, v in list(rep["by_source"].items())[:8]))
    L.append("  assumptions:")
    for a in rep["assumptions"]:
        L.append("   - " + str(a))
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ddoengine.timeline", description="Event-driven DPS timeline of a build.")
    ap.add_argument("build", help="build id, data/builds file, build.txt or .DDOBuild path")
    ap.add_argument("--scenario", default="P_boss")
    ap.add_argument("--engine", default=None, help="damage engine (default: detected)")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--target-hp", type=float, default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from . import simparse
    try:
        build = simparse.load_build(args.build)
        rep = report(build, args.scenario, engine=args.engine, n=args.n, seed=args.seed, duration=args.duration, target_hp=args.target_hp)
    except (simparse.SimparseError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=1, default=str) if args.json else render(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
