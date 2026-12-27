"""Pieces of evaluate(): automatic stance toggles (_auto_toggles), wellspring, the physical and spell DPS intervals, ki annotation.
Depends on core, physical and the stance helpers of the package root.
"""
from __future__ import annotations

import copy

from .params import PARAM_RANGES, RELATIVE_ONLY_NOTICE
from .core import _apply_delta, _f, _target, build_vuln_rate, owned_vuln_sources, reaper_mult, vuln_from_hits
from .physical import _physical
from .spell_models import _eb_term, _sheet_spell_term, _spell_term, _spells_module_term
from . import _stance_trial, _trial_delta


def _phys_total(vals: dict, engine: str, spec: dict, tgt: dict, P: dict, rot: dict) -> float:
    r = _physical(vals, engine, spec, tgt, P, rot, [], {}, False)
    return r["auto"] + r["sneak"] + r["imbue"] + r["procs"] + r["actives"]


def _apply_stance_delta(vals: dict, delta: dict) -> dict:
    """``_apply_delta`` for a stance trial: the summed off-hand strike chance stays a probability (0..1), as the stats engine exports it (engine loop 125)."""
    out = _apply_delta(vals, delta)
    oc = out.get("offhand_chance")
    if isinstance(oc, (int, float)) and not isinstance(oc, bool) and not 0.0 <= oc <= 1.0:
        out["offhand_chance"] = min(1.0, max(0.0, float(oc)))
    return out


def _actives_module():
    """``ddoengine.actives``, imported late (it imports ``damage``)."""
    from .. import actives
    return actives


#: Stance group of the metamagics: "you gain 125 Spell Power while casting spells affected by Intensify Spell". A weapon hit casts no spell, so its imbue
#: does not read that Spell Power [E Feats.xml, Epic.class.xml]
SPELL_ONLY_GROUP = "Metamagics"
WELLSPRING_STANCE = "Wellspring of Power"


def _scaled(delta: dict, factor: float) -> dict:
    """A stance delta (numbers, nested dicts of numbers) held for a share ``factor`` of the fight."""
    return {k: _scaled(v, factor) if isinstance(v, dict) else v * factor for k, v in delta.items()}


def _auto_toggles(vals: dict, engine: str, spec: dict, tgt: dict, P: dict, rot: dict, sc: dict, build, A: list, sheet_on=(), data=None) -> tuple:
    """Scenario ``toggles: 'auto'`` (design D3): evaluate every mutually exclusive offensive stance group once and keep the best stance of each.

    Candidates are the ``stances_available`` rows (sheet key, producer stats.py) with ``offensive`` true, grouped by ``group``; a stance already
    in the scenario list is skipped. So that each effect counts once (engine loop 148), a stance that is on in the sheet (``sheet_on``: the sheet's
    context stances) is skipped, so is every other member of its group (the ``User`` group holds independent switches), and so is a timed boost that
    the actives rotation prices per use (``actives.timed_click_labels``: Multitude of Missiles, Whirling Blades); the trials keep the sheet's stances on.
    A candidate's effect is the numeric difference of two stats-engine runs (with and without it) when a build is available, else the row's optional ``delta`` dict (dotted keys allowed). It is kept only when it raises the physical DPS. Returns
    ``(vals, [{"name", "group", "gain"}])``; the list is the result's ``toggles_on``. A metamagic is never a candidate (it empowers spells only), and
    Wellspring of Power (30 s every 3 minutes) counts for its share of the window."""
    rows = [r for r in (vals.get("stances_available") or []) if isinstance(r, dict) and r.get("offensive")]
    if not rows:
        A.append("toggles 'auto': the sheet carries no offensive stances_available (stats.py S1 / S2 pending): no stance switched on [D]")
        return vals, []
    have = set(sc.get("toggles") or ()) if isinstance(sc.get("toggles"), (list, tuple, set)) else set()
    held = [r for r in (vals.get("stances_available") or []) if isinstance(r, dict) and r.get("name") in set(sheet_on)]
    base_on = sorted(r["name"] for r in held)
    have |= set(base_on)
    taken = {r.get("group") for r in held} - {None, "", "User"}
    clicks: set = set()
    if build is not None and hasattr(build, "feats"):
        actives_mod = _actives_module()
        clicks = actives_mod.timed_click_labels(build, data)
    groups: dict = {}
    for r in rows:
        if r.get("name") == "Blocking":          # [E] a character that blocks does not attack
            continue
        if r.get("group") == SPELL_ONLY_GROUP:
            continue
        if r.get("name") in have or r.get("group") in taken or (clicks and clicks & actives_mod.stance_labels(r.get("name"))):
            continue
        groups.setdefault(r.get("group") or r.get("name"), []).append(r)
    on: list = []
    cur = vals
    base_stats = None
    for gname in sorted(groups, key=str):
        base_score = _phys_total(cur, engine, spec, tgt, P, rot)
        best = None
        for r in groups[gname]:
            delta = None
            if build is not None:
                try:
                    if base_stats is None:
                        base_stats = _stance_trial(build, sc, base_on + [x["name"] for x in on], None)
                    delta = _trial_delta(_stance_trial(build, sc, base_on + [x["name"] for x in on], r["name"]), base_stats)
                except Exception as exc:  # noqa: BLE001 - a stance the stats engine cannot evaluate is skipped and reported in A, whatever it raised
                    A.append(f"toggles 'auto': stance {r['name']!r} could not be evaluated ({type(exc).__name__}): skipped [D]")
                    continue
            elif isinstance(r.get("delta"), dict):
                delta = r["delta"]
            if not delta:
                continue
            if r["name"] == WELLSPRING_STANCE:
                delta = _scaled(delta, _actives_module().wellspring_effect(_f(sc.get("window_s"), _f(sc.get("fight_s"), 30.0)))["uptime"])
            score = _phys_total(_apply_stance_delta(cur, delta), engine, spec, tgt, P, rot)
            if score > base_score * (1 + 1e-9) and (best is None or score > best[0]):
                best = (score, r, delta)
        if best is not None:
            cur = _apply_stance_delta(cur, best[2])
            if best[1]["name"] == "Action Boost" and best[2].get("alacrity"):      # read by actives: a boost click's Action Boost alacrity does not stack with it
                cur["action_boost_alacrity_up"] = best[2]["alacrity"]
            base_stats = None
            on.append({"name": best[1]["name"], "group": gname, "gain": best[0] / base_score - 1.0})
            A.append(f"toggle stance {best[1]['name']!r} ({gname}) kept: +{best[0] / base_score - 1.0:.1%} physical DPS [M]")
    if not on:
        A.append("toggles 'auto': no offensive stance raises the physical DPS (or none carries a numeric effect) [D]")
    if on:
        cur = dict(cur, toggled_stances=[x["name"] for x in on])       # read by actives: a click whose buff a stance already gives is not priced again
    return cur, on


def _apply_wellspring(sheet: dict, vals: dict, sc: dict, A: list, parts: str = "all") -> tuple:
    """Wellspring of Power (design Q3, Epic.class.xml): +150 Universal Spell Power and +20 % Spell Critical Damage for 30 s every 180 s, amortised
    over the window by the uptime, and a passive +110 Maximum Spell Points (added only when the sheet's ``breakdowns["sp"]`` does not already carry the applied feat row). Applied only when the scenario ``boosts`` dict carries ``wellspring``
    true. Returns ``(sheet, vals)`` (copies).

    ``parts`` (integration, round 7): ``"all"`` (default), ``"passive"`` (the +110 Maximum SP only) or ``"active"`` (the +150 Universal Spell Power and
    +20 % Spell Critical Damage only). ``spells.py`` prices the active part itself (``PARAMS wellspring_*``, from the scenario ``boosts``), so ``evaluate`` applies
    ``"passive"`` before it and ``"active"`` only on the legacy caster paths (single filler, EB, ki) that do not go through ``spells.py``: the active part is never
    priced twice."""
    boosts = sc.get("boosts")
    if not isinstance(boosts, dict) or not boosts.get("wellspring"):
        return sheet, vals
    actives_mod = _actives_module()
    window = _f(sc.get("window_s"), _f(sc.get("fight_s"), 30.0))
    eff = actives_mod.wellspring_effect(window)
    v = copy.deepcopy(vals)
    usp, scd = eff["universal_spell_power"] * eff["uptime"], eff["spell_crit_damage_pct"] * eff["uptime"]
    if parts in ("all", "active"):
        sp = v.get("spell_power")
        v["spell_power"] = {k: _f(x) + usp for k, x in sp.items()} if isinstance(sp, dict) else _f(sp) + usp
        v["universal_spell_power"] = _f(v.get("universal_spell_power")) + usp
        cd = v.get("spell_crit_damage")
        v["spell_crit_damage"] = {k: _f(x) + scd for k, x in cd.items()} if isinstance(cd, dict) else _f(cd) + scd
        A.append(f"Wellspring of Power priced [E, Epic.class.xml]: +{eff['universal_spell_power']:g} Universal Spell Power and +{eff['spell_crit_damage_pct']:g} % Spell "
                 f"Critical Damage for {eff['duration_s']:g} s every {eff['cooldown_s']:g} s, uptime {eff['uptime']:.0%} over a {window:g} s window")
    if parts in ("all", "passive"):
        bd = sheet.get("breakdowns") if isinstance(sheet, dict) else None
        rows = bd.get("sp") if isinstance(bd, dict) else None
        counted = any(isinstance(r, dict) and r.get("applied") and r.get("origin") == "feat" and "Wellspring of Power" in str(r.get("source", ""))
                      for r in (rows or []))
        if counted:       # the stats sheet already holds the feat's unconditional SpellPoints row: adding it again counted the +110 twice
            A.append(f"Wellspring of Power passive: +{eff['sp_max']:g} Maximum Spell Points already in the sheet's SP total (not added again)")
        else:
            for key in ("sp_max", "sp"):
                if v.get(key) is not None:
                    v[key] = _f(v[key]) + eff["sp_max"]
            A.append(f"Wellspring of Power passive: +{eff['sp_max']:g} Maximum Spell Points (not an SP refill)")
    return (dict(sheet, values=v) if isinstance(sheet.get("values"), dict) else v), v


def _term_sum(o: dict) -> float:
    """Sum of the five physical terms of a ``_physical`` result."""
    return o["auto"] + o["sneak"] + o["imbue"] + o["procs"] + o["actives"]


def _run_structural_drivers(run, vals: dict, spec: dict, sc: dict, tgt: dict, P: dict) -> None:
    """Drivers that depend on the engine style and the target: Doublestrike model, fortification range, SWF alacrity, shield bash, Dual Shooter."""
    alt = "mainhand_cap_100" if P["ds_model"] == "u814_soft_200" else "u814_soft_200"
    if spec["kind"] == "melee" and not spec["style"] == "handwraps":
        run("ds_model", dict(P, ds_model=alt))
    if tgt.get("fort_range"):
        t = (sc or {}).get("target") or {}
        for fr in tgt["fort_range"]:
            run("fortification_range", None, _target(dict(sc, target=dict(t, fortification=fr)), vals, P, []))
    if spec["style"] == "swf" and not P["swf_alacrity"]:
        run("swf_alacrity", dict(P, swf_alacrity=True))
    if spec["style"] == "snb" and vals.get("shield_bash_pct") is not None and P["shield_bash_cooldown_s"] > 0:
        run("shield_bash_reading", dict(P, shield_bash_cooldown_s=0.0))
    if spec["style"] == "snb" and vals.get("shield_bash_hit") is not None:
        run("shield_bash_damage", None, None, None, {k: v for k, v in vals.items() if k != "shield_bash_hit"})      # the engine's own [W] bash formula instead of the declared figure      # the declared 'Shield Bash 73 %' read as the share of attacks that bash (no cooldown): level D
    if vals.get("dual_shooter") and spec["style"] == "crossbow":
        lo_hi = PARAM_RANGES["dual_shooter_shots"]
        for v_ in lo_hi:
            run("dual_shooter_shots", dict(P, dual_shooter_shots=v_))


def _run_alacrity_optional(vals: dict, engine: str, spec: dict, tgt: dict, P: dict, rot: dict, b: float, drivers: dict) -> None:
    """One driver per optional alacrity source of the sheet (a stance not listed, a boost)."""
    for oname, opt in (vals.get("alacrity_optional") or {}).items():          # sourced alacrity whose uptime the case does not state (a stance not listed, a boost)
        abc = dict(vals.get("alacrity_by_class") or {})
        for fam, amt in (opt.get("by_class") or {}).items():
            abc[fam] = _f(abc.get(fam)) + _f(amt)
        try:
            o = _physical(dict(vals, alacrity_by_class=abc), engine, spec, tgt, P, rot, [], {})
        except Exception:  # noqa: BLE001 - an alternative the engine cannot evaluate is not a driver
            continue
        d = _term_sum(o) - b
        row = drivers.setdefault(f"alacrity_{oname}", {"lo": 0.0, "hi": 0.0})
        row["lo"], row["hi"] = min(row["lo"], d), max(row["hi"], d)


def _run_rate_and_confirm(run, base: dict, P: dict) -> None:
    """Drivers of the attack-rate range and of the hit rule (nat 20 confirmation, residual attack bonus)."""
    rs = base["details"].get("rate_source") or {}
    if P["apm_override"] is None and rs.get("apm_lo") is not None and rs["apm_lo"] != rs["apm_hi"]:
        run("rate", dict(P, _apm_probe=rs["apm_lo"]))
        run("rate", dict(P, _apm_probe=rs["apm_hi"]))
    if base["details"].get("hit_mode") == "ac":
        run("confirm_nat20_auto", dict(P, confirm_nat20_auto=not P["confirm_nat20_auto"]))
        run("attack_bonus_residual", dict(P, attack_bonus_extra=PARAM_RANGES["attack_bonus_extra"][1]))


def _interval_result(drivers: dict, total: float) -> dict:
    """Interval dict of ``_physical_interval``: the widest single driver (lo / hi), the sum of all drivers (lo_all / hi_all) and each driver."""
    lows = [d["lo"] for d in drivers.values()]
    highs = [d["hi"] for d in drivers.values()]
    return {"default": total, "lo": total + (min(lows) if lows else 0.0), "hi": total + (max(highs) if highs else 0.0),
            "lo_all": total + sum(lows), "hi_all": total + sum(highs),
            "drivers": {k: {"lo": total + v["lo"], "hi": total + v["hi"]} for k, v in drivers.items()},
            "basis": "one driver at a time on the weapon / sneak / imbue / rotation terms; procs and actives of a build are not re-priced; "
                     "lo_all / hi_all add the independent drivers", "evidence": "D"}


def _physical_interval(vals: dict, engine: str, spec: dict, sc: dict, tgt: dict, P: dict, rot: dict, base: dict, total: float) -> dict:
    """DPS interval of a physical engine (design D4 / D5 / D10 / D12): one driver at a time, each re-running ``_physical`` (procs / actives of a
    build are not re-priced, so the envelope is on the weapon, sneak, imbue and rotation-supplied terms)."""
    b = _term_sum(base)
    drivers: dict = {}

    def run(name, P2=None, tgt2=None, key=None, vals2=None):
        try:
            o = _physical(vals2 or vals, engine, spec, tgt2 or tgt, P2 or P, rot, [], {})
        except Exception:  # noqa: BLE001 - an alternative the engine cannot evaluate is not a driver
            return
        d = _term_sum(o) - b
        row = drivers.setdefault(name, {"lo": 0.0, "hi": 0.0})
        row["lo"], row["hi"] = min(row["lo"], d), max(row["hi"], d)
    _run_structural_drivers(run, vals, spec, sc, tgt, P)
    _run_alacrity_optional(vals, engine, spec, tgt, P, rot, b, drivers)
    _run_rate_and_confirm(run, base, P)
    return _interval_result(drivers, total)


def _ki_annotate(out: dict, ki_r: dict | None, total: float) -> dict:
    """``ki.annotate`` (WP15): flags, evidence D, ``rank_only`` and the ki interval. ``ki.annotate`` writes the interval as a pair; here it is merged
    into the dict shape of the other engines (the envelope of what the physical interval and the ki envelope say)."""
    from .. import ki as ki_mod
    pre = out.get("interval")
    probe = dict(out)
    if isinstance(ki_r, dict) and ki_r.get("interval"):
        probe["ki_term"] = {"interval": ki_r["interval"]}
    res = ki_mod.annotate(probe, out["engine"])
    res.pop("ki_term", None)
    pair = res.get("interval")
    if isinstance(pair, (list, tuple)) and len(pair) == 2:
        los, his = [float(pair[0])], [float(pair[1])]
        if isinstance(pre, dict) and pre.get("lo") is not None:
            los.append(float(pre["lo"]))
            his.append(float(pre["hi"]))
        res["interval"] = dict(pre if isinstance(pre, dict) else {}, default=total, lo=min(los), hi=max(his), evidence="D",
                               basis="ki.annotate envelope" + (" and the physical interval" if isinstance(pre, dict) else ""))
    return res


def _spell_interval(r: dict, total: float) -> dict | None:
    """Interval and windows of a spells.py caster term (design 1.2 B / C): ``spells.spell_rotation`` varies the D axes of the spell part (fortification
    on / off, sustained regeneration, EB rate), the rest of ``total`` (actives) is added as a constant. None when the term has no spell model."""
    sm = r.get("spell_model") if isinstance(r, dict) else None
    iv = (sm or {}).get("interval")
    if not isinstance(iv, dict) or iv.get("lo") is None:
        return None
    rest = total - float(sm["dps"])
    axes = iv.get("axes") or {}
    kept = {k: v for k, v in axes.items() if k not in SPELL_SENSITIVITY_AXES}
    pts = [float(sm["dps"])] + [float(v["dps"]) for v in kept.values() if isinstance(v, dict) and v.get("dps") is not None]
    sens = {k: dict(axes[k], dps=rest + float(axes[k]["dps"]), evidence="D", in_interval=False, why=SPELL_SENSITIVITY_AXES[k])
            for k in SPELL_SENSITIVITY_AXES if isinstance(axes.get(k), dict) and axes[k].get("dps") is not None}
    return {"default": total, "lo": rest + min(pts), "hi": rest + max(pts), "evidence": iv.get("evidence", "D"),
            "basis": "spells.spell_rotation interval (spell part) without the sensitivity axes; actives added as a constant", "axes": axes,
            "sensitivities": sens, "fort_on_off": iv.get("fort_on_off"), "window": sm.get("window"), "windows": sm.get("windows"),
            "drivers": sorted(kept)}


#: Axes of the spell interval reported as sensitivities only, outside lo / hi (lead research 2026-12-06, owner rule: nothing distorted by an
#: unsourced rule). [D] fort_on: no current source says spell crits pay the target's fortification; the old evidence (2018 Steam thread, pre-2014
#: forum posts) says they ignore it, and the natural 100 % fortification of undead / constructs concerns weapon crits. Weapon crits keep paying it.
SPELL_SENSITIVITY_AXES = {
    "fort_on": "no current source says spell crits pay fortification (old evidence: they ignore it); weapon crits still pay it",
}


def _wants_auto_toggles(sc: dict, spec: dict, P: dict) -> bool:
    """True when the scenario asks for ``toggles: 'auto'`` on a melee / ranged engine and the parameter allows it."""
    _tg = sc.get("toggles")
    return spec["kind"] in ("melee", "ranged") and (_tg == "auto" or (isinstance(_tg, (list, tuple, set)) and "auto" in _tg)) and P["toggles_auto"]


def _link_build_vulnerability(build, sc: dict, vals: dict, engine: str, spec: dict, tgt: dict, P: dict, rot: dict, A: list) -> tuple:
    """Vulnerability the build itself applies (owned sources): returns ``(scenario carrying the pooled vulnerability, vuln_linked or None)``."""
    vuln_linked = None
    if build is not None and spec["kind"] in ("melee", "ranged") and P["build_vuln"]:
        vsrc = owned_vuln_sources(build, sc)
        if vsrc:
            r0 = _physical(vals, engine, spec, tgt, P, rot, [], {})
            h, vrows = build_vuln_rate(vsrc, r0, P)
            v_link = vuln_from_hits(h, P)
            t0 = dict((sc or {}).get("target") or {})
            v_base = tgt["vuln"]
            v_tot = min(P["vuln_cap"], v_base + v_link)       # one pool of 20 stacks: the scenario's uptime-weighted vuln and the build's own add up under the cap
            sc = dict(sc or {}, target=dict(t0, vuln=v_tot, vulnerability=v_tot))
            vuln_linked = {"stacks_per_s": h, "vuln_from_build": v_link, "vuln_total": v_tot, "sources": vrows}
            sources = ', '.join(x['source'] for x in vrows)
            stacks = min(20.0, 3.0 * h)
            A.append(f"Vulnerability applied by the build ({sources}): {h:.2f} stack-applying events/s -> {stacks:.1f} stacks "
                     f"(1 %, 3 s, max 20) = +{v_link:.1%} damage on the target, total vuln {v_tot:.1%} [M: wiki Vulnerability + Builder tree text, Little's law]")
    return sc, vuln_linked


def _caster_term(sheet, vals: dict, rot: dict, spec: dict, engine: str, tgt: dict, P: dict, A: list, L: dict, build, sc: dict, rotation):
    """Caster term of ``evaluate``: spells.py rotation, sheet-only spell model, then the legacy paths. Returns ``(sheet, vals, r)``
    (the wellspring step of the legacy paths can replace sheet and vals)."""
    r = _spells_module_term(sheet, vals, rot, spec, engine, tgt, P, A, L, build, sc, rotation is not None)
    if r is None and build is None and rotation is None and spec["style"] == "spell":
        r = _sheet_spell_term(sheet, vals, tgt, P, A, L, engine, sc)
    if r is None:
        sheet, vals = _apply_wellspring(sheet, vals, sc, A, "active")       # legacy paths: spells.py did not price the active part
        if spec["style"] == "eb":
            r = _eb_term(vals, rot, tgt, P, A, L)
        elif spec["style"] == "ki":
            from .. import ki as ki_mod          # WP15: same return keys as the legacy _ki_term, plus interval / windows / flags
            r = ki_mod.term(vals, rot, tgt, P, A, L, build=build)
        else:
            r = _spell_term(vals, rot, tgt, P, A, L)
    return sheet, vals, r


def _closing_notes(A: list, rot: dict, extras, tgt: dict, sc: dict) -> bool:
    """Assumption lines closing an evaluation (relative-only notice, actives not modelled, target). Returns ``actives_done``."""
    A.append(RELATIVE_ONLY_NOTICE)
    actives_done = bool((rot or {}).get("actives")) or bool(extras and extras["actives"])
    if not actives_done:
        A.append("'actives' term (level C) NOT MODELLED: no active rotation supplied (no build passed, or a caster). Priced here: auto-attack, sneak, imbue "
                 "and the procs / rotation the caller supplied; NOT priced: the build's own special attacks, action boosts, target debuffs and owned imbues "
                 "(pass build= to price them; they then carry intervals in result['interval']). A caster's actives are priced inside spells/ (the spell "
                 "rotation), never in this term. Total DPS is not a parse DPS; only the ratio to the same engine's reference is interpretable.")
    A.append(f"cible : DR {tgt['dr']:.0%}, PRR {tgt['prr']:.0f}, MRR {tgt['mrr']:.0f}, "
             f"Reaper R{tgt['skull']} (x{reaper_mult(tgt['skull'], (sc.get('content') or 'quests')):.3f}), vulnerabilite {tgt['vuln']:.0%} ; "
             "monstre Legendary Elite non mesure [D, synthese §2.2 #11]")
    return actives_done


#: Interval drivers whose range comes from an unsourced (level D) mechanic: their upper ends make ``upper_unsourced_share`` (owner decision Q2: the
#: confidence flag is computed on the UPPER bounds). 'rate' is the unmeasured ranged attack rate, 'dual_shooter_shots' the unsourced shot count.
UNSOURCED_DRIVERS = ("rate", "dual_shooter_shots", "actives_unsourced", "procs_unsourced", "ranged_special_doubleshot", "imbue_choice", "imbue_on_crit",
                     "immunity_bypass_duration")


def _merge_unsourced(interval: dict | None, extra: dict | None, total: float) -> dict | None:
    """Adds the build-level drivers (``physical._unsourced_drivers``) to ``result['interval']`` in the shape of the existing ones (absolute DPS lo / hi),
    refreshes lo / hi / lo_all / hi_all and sets ``upper_unsourced_share`` = (sum of the upper deltas of the unsourced drivers) / point and
    ``unsourced_drivers``. The point (``default``) is untouched. A caster's interval (drivers as a name list) only gets the widest single driver."""
    extra = extra or {}
    if interval is None:
        if not extra:
            return None
        interval = _interval_result({}, total)
    drivers = interval.get("drivers")
    if isinstance(drivers, dict):
        for name, row in extra.items():
            drivers[name] = {"lo": total + row["lo"], "hi": total + row["hi"]}
            if row.get("in_point"):
                drivers[name]["in_point"] = row["in_point"]
        lows = [v["lo"] - total for v in drivers.values()]
        highs = [v["hi"] - total for v in drivers.values()]
        interval.update({"lo": total + min(lows + [0.0]), "hi": total + max(highs + [0.0]), "lo_all": total + sum(lows), "hi_all": total + sum(highs)})
        names = [n for n in UNSOURCED_DRIVERS if n in drivers]
        # the upper reading's unsourced DPS = its upper delta + the unsourced part the point already holds (procs defaults, an undeclared damage imbue)
        upper = sum(max(0.0, drivers[n]["hi"] - total) + max(0.0, drivers[n].get("in_point", 0.0)) for n in names)
    else:                                                 # caster interval: names only, the extra drivers are kept apart
        if extra:
            interval["unsourced_driver_values"] = {k: {"lo": total + v["lo"], "hi": total + v["hi"]} for k, v in extra.items()}
            interval["drivers"] = sorted(set(drivers or []) | set(extra))
            interval["lo"] = min(interval["lo"], total + min(v["lo"] for v in extra.values()))
            interval["hi"] = max(interval["hi"], total + max(v["hi"] for v in extra.values()))
        names = [n for n in UNSOURCED_DRIVERS if n in extra]
        upper = sum(max(0.0, extra[n]["hi"]) + max(0.0, extra[n].get("in_point", 0.0)) for n in names)
    interval["unsourced_drivers"] = names
    interval["upper_unsourced_share"] = upper / total if total > 0 else 0.0
    if extra:
        interval["basis"] = str(interval.get("basis") or "") + "; build-level unsourced drivers (actives, procs, Doubleshot on specials, imbue choice, on-crit burst) added around the point"
    return interval


def _dps_interval(vals: dict, engine: str, spec: dict, sc: dict, tgt: dict, P: dict, rot: dict, r: dict, total: float, build):
    """DPS interval of ``evaluate``: physical engines (when enabled), else the spell interval of a caster."""
    interval = None
    if spec["kind"] != "caster" and P["interval_enabled"] != "never" and (build is not None or P["interval_enabled"] == "always"):
        interval = _physical_interval(vals, engine, spec, sc, tgt, P, rot, r, total)
    if spec["kind"] == "caster" and interval is None:
        interval = _spell_interval(r, total)
    if spec["kind"] != "caster":          # the build-level drivers come from physical._extras (a caster's actives are inside its spell interval)
        interval = _merge_unsourced(interval, r.get("_interval_extras") if isinstance(r, dict) else None, total)
    return interval
