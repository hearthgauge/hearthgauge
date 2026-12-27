"""The physical engine: _physical (auto / sneak / imbue / procs / actives terms), rate source, _extras (procs and actives wiring from a build),
multi_target_factor and _build_derived. Depends on core, engines, weapons and the stance memo helpers of the package root.
"""
from __future__ import annotations

from .params import PARAM_RANGES
from .core import _STYLE_XML, _alacrity, _clamp, _dr_factor, _f, _g, _weapon, eff_ds, eff_ds_model, hit_rolls, ranged_base_apm, weapon_hit, type_factor
from .engines import ENGINES
from .weapons import (
    _actives_dps, _ds_offhand, _dual_shooter_shots, _imbue_crit_hit, _imbue_hit, _imbue_spec, _imbues, _missing_weapon,
    _off_damage_bonus, _offhand, _proc_dps, _shield_dice, _style_rate, bash_rate_per_min, build_offhand_chance,
    imbue_stance_names, owned_imbues, owned_unpriced_imbues, with_imbue_stance
)
from . import _procs_of


def _main_weapon(vals: dict, engine: str, tgt: dict, P: dict, A: list) -> dict:
    """Main-hand weapon of the sheet, or the engine's reference weapon (``missing_weapon`` policy) when the sheet has none."""
    ref_w = ENGINES[engine]["ref"]["values"]["weapon_main"] if engine in ENGINES else None
    if not vals.get("weapon_main"):
        ref_w = _missing_weapon(engine, tgt.get("missing_weapon") or "ref", ref_w, P, A, vals.get("level"))
        if ref_w is ENGINES.get(engine, {}).get("ref", {}).get("values", {}).get("weapon_main"):
            A.append("Sheet without weapon_main: the engine's reference weapon is used [D]")
    main = _weapon(vals.get("weapon_main"), ref_w, P=P)
    extra = 0.0 if vals.get("weapon_main") or tgt.get("missing_weapon") == "zero" else _f(vals.get("crit_mult_no_weapon"))
    if extra:
        main["mult"] += extra
        main["m1920"] += extra
        A.append(f"Critical multiplier {extra:+g} of the build (all weapons) added to the stand-in weapon [M]")
    return main


def _hit_rule(vals: dict, main: dict, tgt: dict, P: dict, A: list, L: dict) -> tuple:
    """Hit rolls of the main hand against the target: returns ``(mode, cb, hr, ac_mode, pconf, pc)``; notes the AC hit rule when it applies.
    (``weapon_hit`` has no side effect, so its call can follow this block.)"""
    mode = {"const": "const", "ac": "ac"}.get(tgt.get("p_hit_mode"))
    cb = _f(vals.get("crit_confirm_bonus"))
    hr = hit_rolls(main, tgt["ac"], P, confirm_bonus=cb, mode=mode)
    ac_mode = hr["mode"] == "ac"
    if tgt.get("p_hit_mode") == "ac" and not ac_mode:
        A.append("p_hit_mode 'ac' requested but the target has no AC or the weapon no attack bonus: the constant hit chance is used [D]")
    pconf = (hr["p_confirm"] if ac_mode else P["p_confirm"])
    if tgt.get("crit_immune"):
        pconf = 0.0                        # critical-hit immunity: no confirmed crit, so no crit multiplier and no on-crit rider (imbue crit die, on-crit procs)
    pc = pconf * tgt["p_fort"]
    if ac_mode:
        A.append(f"Hit rule (wiki Critical_hit) vs AC {tgt['ac']:.0f}: {hr['n_thr']} threat face(s) auto-hit, {hr['n_nt_hit']:.0f} other face(s) beat the AC, "
                 f"P_hit {hr['p_hit']:.0%}, confirmation roll {hr['p_confirm']:.0%} (nat 1 fails) [M, E rule / D target AC]")
        L["hit"] = "M"
    return mode, cb, hr, ac_mode, pconf, pc


def _offhand_hits(spec: dict, vals: dict, main: dict, tgt: dict, P: dict, A: list, power: float, pct_phys: float, seeker: float, cb: float,
                  mode, ds_raw: float, ds: float, apm: float) -> tuple:
    """Off-hand side of ``_physical``: returns ``(p_oh, hits_oh, hit_oh, rel_oh, ds_oh)`` (strikes per main-hand swing, off-hand hits per minute, hit damage, off-hand hit probability, off-hand Doublestrike)."""
    p_oh, f_oh, off = _offhand(spec, vals, main, P, A)
    hits_oh, hit_oh, rel_oh, ds_oh = 0.0, 0.0, 0.95, 0.0
    if off is not None and p_oh > 0:
        _off_damage_bonus(spec, vals, main, off, P, A)
        hr_oh = hit_rolls(off, tgt["ac"], P, confirm_bonus=cb, mode=mode)
        pc_oh = (hr_oh["p_confirm"] if hr_oh["mode"] == "ac" else P["p_confirm"]) * tgt["p_fort"]
        hit_oh, _ = weapon_hit(off, power, pct_phys, seeker, pc_oh, n_nt_hit=hr_oh["n_nt_hit"])
        rel_oh = hr_oh["p_hit"] if hr_oh["mode"] == "ac" else 0.95      # the off-hand weapon rolls its own attack bonus
        if spec["style"] == "twf":
            sheet_f = _f(vals.get("offhand_doublestrike")) / ds_raw if ds_raw > 0 else 0.0
            f_oh = max(f_oh, min(1.0, sheet_f))
        cap = None
        if spec["style"] == "twf" and P["ds_offhand_cap"]:
            cap = _f(vals.get("ds_offhand_cap"), 65.0 if f_oh >= 0.65 else 50.0) / 100.0
        ds_oh = _ds_offhand(spec["style"], f_oh, ds, P["offhand_ds_mode"], cap=cap)
        hits_oh = apm * p_oh * (1 + ds_oh)
    return p_oh, hits_oh, hit_oh, rel_oh, ds_oh


def _shield_bash(spec: dict, vals: dict, main: dict, P: dict, A: list, power: float, pct_phys: float, seeker: float, pc: float, hr: dict,
                 apm: float, ds: float, k_w: float, cycle: float) -> tuple:
    """Shield bash of a sword-and-board engine: returns ``(bash_dps, bashes_per_min)``."""
    bash_dps, bashes = 0.0, 0.0
    if spec["style"] == "snb" and P["snb_bash"]:
        n, s_ = _shield_dice(vals)
        bash_w = dict(main, n=n, s=s_, w=P["bash_w"], bonus=main["bonus"] + main.get("bd", 0.0), bd=0.0)
        hit_b, _ = weapon_hit(bash_w, power, pct_phys, seeker, pc, n_nt_hit=hr["n_nt_hit"])
        if vals.get("shield_bash_hit") is not None:      # the post's own average damage per bash (declared, level C): replaces the engine's [W] formula, still scaled by the target factors below
            hit_b = _f(vals["shield_bash_hit"])
        declared_p = vals.get("shield_bash_pct")
        p_bash = _clamp(_f(declared_p) / 100.0, 0.0, 1.0) if declared_p is not None else P["bash_chance"]
        bashes = bash_rate_per_min(apm, p_bash, P["shield_bash_cooldown_s"])
        bash_dps = bashes * hit_b * (1 + (ds if P["bash_doublestrike"] else 0.0)) * k_w / 60.0 * cycle
        A.append(f"Shield bash {n}d{s_}: {bashes:.1f} bashes/min (attempt chance {p_bash:.0%} [{'declared sheet' if declared_p is not None else 'D'}], "
                 f"cooldown {P['shield_bash_cooldown_s']:g} s [M], no Doublestrike); Improved Shield Bash / Shield Mastery are not read from the sheet")
    return bash_dps, bashes


def _sneak_dps(vals: dict, tgt: dict, P: dict, A: list, melee: bool, total_hits: float, cycle: float, rel_hit: float) -> float:
    """Sneak attack term of ``_physical``."""
    dice, flat = _f(vals.get("sneak_dice")), _f(vals.get("sneak_damage"))
    sneak = 0.0
    if dice > 0 or flat > 0:
        p_sneak = _f(tgt.get("p_sneak", 1.0))   # a partial target (tests, direct callers) has no fortification gate
        reach = P["sneak_range_m"] + max(0.0, _f(vals.get("sneak_range")))   # the build's SneakAttackRange enhancements add metres [E, tree XML]
        if not melee and tgt.get("range_m") is not None and _f(tgt["range_m"]) > reach:
            p_sneak = 0.0
            A.append(f"Ranged sneak attack needs a target within {reach:g} m (range_m {_f(tgt['range_m']):g}): no sneak damage [M, wiki Sneak_attack]")
        one = (dice * P["sneak_die"] + flat) * (1 + 1.5 * max(_f(vals.get("melee_power")), _f(vals.get("ranged_power"))) / 100.0)
        sneak = one * tgt["sneak_frac"] * p_sneak * tgt["glob"] * tgt["prr_f"] * _dr_factor(tgt, P, "sneak") * total_hits / 60.0 * cycle * rel_hit
        A.append(f"Sneak: {dice:g}d6 + {flat:g} flat, scales 1 + 1.5 x max(MP,RP); active {tgt['sneak_frac']:.0%} of the time [D]; "
                 "does not crit, suffers PRR and fortification [M wiki Sneak_attack]")
    return sneak


def _imbue_dps(vals: dict, rot: dict, tgt: dict, P: dict, A: list, L: dict, main: dict, power: float, pct_phys: float, seeker: float,
               pc: float, hr: dict, hit_mh: float, scaled_mh: float, crit_threat: float, pconf: float, rel_hit: float, total_hits: float,
               cycle: float) -> float:
    """Imbue term of ``_physical`` (with the warning when imbue dice are on the sheet but no imbue is priced)."""
    imbue = 0.0
    ims = _imbues(vals, rot, P, power, tgt=tgt)
    if ims:
        # imbue_crits: the imbue is multiplied like the weapon but without the Seeker bonus (a weapon-crit rider, not a multiplier) [D]
        hit_noseek, _ = weapon_hit(main, power, pct_phys, 0.0, pc, n_nt_hit=hr["n_nt_hit"]) if seeker else (hit_mh, scaled_mh)
        rel_mh = hr["p_hit"] if hr["mode"] == "ac" else 0.95      # main-hand hit probability: weapon_hit is per attack roll, the imbue factors per hit
        crit_f = hit_noseek / (scaled_mh * rel_mh) if (P["imbue_crits"] and scaled_mh > 0 and rel_mh > 0) else 1.0
        resist = tgt["mrr_f"] if P["imbue_resist"] == "mrr" else tgt["prr_f"]
        crit_prob = crit_threat * pconf / rel_mh
        per_hit_imbue = sum(_imbue_hit(im, vals, power) * crit_f + crit_prob * _imbue_crit_hit(im, vals, power) for im in ims)
        imbue = per_hit_imbue * resist * tgt["glob"] * _dr_factor(tgt, P, "imbue") * total_hits / 60.0 * cycle * rel_hit
        owned = vals.get("_imbue_candidates") is not None and P["use_build_imbues"] \
            and not (rot.get("imbues") or (vals.get("weapon_main") or {}).get("imbues"))
        if owned and ims and ims[0].get("name") != "imbue_default":
            L["imbue"] = "M"
            A.append(f"Imbue owned by the build: {ims[0]['name']} ({ims[0]['n']:g}d{ims[0]['s']:g}, {ims[0]['pct']:g} % {ims[0]['scaling']}) "
                     f"+ {_f(vals.get('imbue_dice')):g} bonus dice [M, wiki Imbue]; only one imbue is active, the best one is kept [D]")
        A.append(f"Imbue: {len(ims)} imbue(s), {'critical hits' if P['imbue_crits'] else 'no crit'} [D, contradiction §2.2 #7], "
                 f"mitigation {P['imbue_resist'].upper()}, multiplied by Doublestrike")
    if not ims and _f(vals.get("imbue_dice")) > 0:
        why = (f"no build was passed and imbue_sheet_only='{P['imbue_sheet_only']}'" if vals.get("_imbue_candidates") is None
               else f"the build owns no listed imbue and imbue_unowned='{P['imbue_unowned']}'")
        A.append(f"WARNING: the sheet has {_f(vals.get('imbue_dice')):g} imbue bonus dice but no imbue is priced ({why}): the dice add nothing. "
                 "Gear imbues (Rune Arm) are priced by procs.py as damage procs [D]")
    return imbue


def _imbue_choice_report(vals: dict, rot: dict, tgt: dict, P: dict, L: dict, main: dict, power: float, pct_phys: float, seeker: float, pc: float,
                         hr: dict, hit_mh: float, scaled_mh: float, crit_threat: float, pconf: float, rel_hit: float, total_hits: float,
                         cycle: float, imbue: float) -> dict | None:
    """details['imbue_choice']: the imbue term under both readings when the build owns a control imbue (None otherwise). The helpless
    time a paralysis would give is NOT priced here: it stays a what-if scenario (helpless_frac), never part of this DPS."""
    ic = vals.get("_imbue_control")
    if not ic:
        return None
    other = "damage" if ic["choice"] == "control" else "control"
    v2 = dict(vals, _imbue_control=dict(ic, choice=other), _imbue_candidates=list(ic["damage_candidates"]) if other == "damage" else [])
    alt = _imbue_dps(v2, rot, tgt, P, [], dict(L), main, power, pct_phys, seeker, pc, hr, hit_mh, scaled_mh, crit_threat, pconf, rel_hit, total_hits, cycle)
    dmg, ctl = (imbue, alt) if ic["choice"] == "damage" else (alt, imbue)
    return {"choice": ic["choice"], "mode": ic["mode"], "declared": ic["declared"], "control_owned": ic["owned"], "level": "D",
            "imbue_dps_damage": dmg, "imbue_dps_control": ctl, "imbue_dps_lo": min(dmg, ctl), "imbue_dps_hi": max(dmg, ctl),
            "disagreement": ic["choice"] == "damage" and ic["mode"] == "auto",
            "note": "Imbue stance group is exclusive (tree XML Group Imbue); helpless time from paralysis is a what-if (scenario helpless_frac), not priced"}


def _imbue_oncrit_report(vals: dict, rot: dict, tgt: dict, P: dict, L: dict, main: dict, power: float, pct_phys: float, seeker: float, pc: float,
                         hr: dict, hit_mh: float, scaled_mh: float, crit_threat: float, pconf: float, rel_hit: float, total_hits: float,
                         cycle: float, imbue: float) -> dict | None:
    """details['imbue_oncrit']: the Arcane Archer on-critical burst as an interval. Low = the point (the burst is not priced: the XML gives a dice range
    and no scaling rule), high = the same imbue term with the burst at the top of its range, multiplied like the imbue dice. None when no active imbue
    carries an unsourced burst (or the target is crit-immune) [D, imbues.json on_crit_unsourced, 2026-12-06]."""
    ims = _imbues(vals, rot, P, power, tgt=tgt)
    if not any(_f(im.get("on_crit_hi_n")) > 0 and _f(im.get("on_crit_n")) <= 0 for im in ims):
        return None
    hi = _imbue_dps(dict(vals, _imbue_oncrit_hi=True), rot, tgt, P, [], dict(L), main, power, pct_phys, seeker, pc, hr, hit_mh, scaled_mh, crit_threat, pconf,
                    rel_hit, total_hits, cycle)
    if hi <= imbue + 1e-12:
        return None
    return {"lo": imbue, "hi": hi, "delta_hi": hi - imbue, "level": "D", "imbues": [im["name"] for im in ims],
            "note": "On Critical: 1d10 to 3d10 force / elemental damage 'based on weapon critical multiplier' (Arcane Archer tree text): the point prices 0, "
                    "the high end prices 3d10 times the imbue dice and scaling (the per-die reading, unverified)"}


def _physical(vals, engine, spec, tgt, P, rot, A, L, reports: bool = True, trace: dict | None = None) -> dict:
    """Termes auto / sneak / imbue / procs / actives pour un moteur de melee ou de distance.

    Round 7: dice bonus inside [W] (D1), alacrity families (D2), threat-face hit rule and confirmation roll when the target has an AC (D4), DR /
    fortification of the normalised target (D5), ``missing_weapon`` (D6), derived sneak share and range gate (D9), rate source (D10), Doublestrike
    models and the off-hand cap (D12). With a target without ``ac`` and a sheet without the new keys every number is the old one."""
    melee = spec["kind"] == "melee"
    power = _f(vals.get("melee_power" if melee else "ranged_power"))
    ds_raw = _f(vals.get("doublestrike" if melee else "doubleshot"))
    handwraps = spec["style"] == "handwraps"
    ds = (eff_ds_model(ds_raw, P["ds_model"], handwraps=handwraps) if melee else eff_ds(ds_raw)) / 100.0
    pct_phys, seeker = _f(vals.get("pct_phys")), _f(vals.get("seeker"))
    main = _main_weapon(vals, engine, tgt, P, A)
    mode, cb, hr, ac_mode, pconf, pc = _hit_rule(vals, main, tgt, P, A, L)
    hit_mh, scaled_mh = weapon_hit(main, power, pct_phys, seeker, pc, n_nt_hit=hr["n_nt_hit"])
    rel_hit = hr["p_hit"] if ac_mode else 0.95       # riders (sneak, imbue, procs) roll per swing like the auto term: the natural 1 always misses (19/20 ceiling)
    apm_base = _style_rate(spec, vals, P, A, L)
    apm = apm_base * (1 + _alacrity(vals, P, spec["style"], A) / 100.0)
    if spec["style"] == "thrower" and P["thrower_apm_cap"] is not None and P["apm_override"] is None and apm > P["thrower_apm_cap"]:
        A.append(f"Throw rate {apm:.0f}/min capped at {P['thrower_apm_cap']:g} (wiki Attack_speed: 42 throws per 30 s from 75 % thrown speed) [M]")
        apm = float(P["thrower_apm_cap"])
    k_w = tgt["glob"] * tgt["prr_f"] * _dr_factor(tgt, P, "weapon") * (1.0 if ac_mode else P["hit_chance"])
    # one critical-threat probability (faces capped at 19, so at least a 20 is not a threat-only roll) shared by the on-crit procs, the Elemental Soul
    # crit die and the details; fortification does not enter: on-crit enchantments keep firing when the crit damage is negated [E, wiki Fortification],
    # and the Elemental Soul die is an on-crit effect of the same family [D]
    crit_threat = _clamp(main["F"], 0.0, 19.0) / 20.0
    shots = _dual_shooter_shots(vals, spec, main, P, A)
    hits_mh = apm * (1 + ds) * shots
    p_oh, hits_oh, hit_oh, rel_oh, ds_oh = _offhand_hits(spec, vals, main, tgt, P, A, power, pct_phys, seeker, cb, mode, ds_raw, ds, apm)
    cycle = P["cycle_bonus"] if melee else 1.0
    if melee and cycle != 1.0:
        A.append(f"Attack cycle +10 %/+20 % (3rd/4th): x{cycle:.3f} on auto/sneak/imbue [D, synthese §2.2 #9]")
    bash_dps, bashes = 0.0, 0.0
    if spec["style"] == "snb" and P["snb_bash"]:
        bash_dps, bashes = _shield_bash(spec, vals, main, P, A, power, pct_phys, seeker, pc, hr, apm, ds, k_w, cycle)
    total_hits = hits_mh + hits_oh
    weapon_dps = (hits_mh * hit_mh + hits_oh * hit_oh) * k_w / 60.0 * cycle
    per_hit = (hits_mh * hit_mh + hits_oh * hit_oh) / max(total_hits, 1e-9) * k_w
    out = {"per_hit": per_hit, "hits_per_s": total_hits / 60.0, "apm": apm}
    rel_mix = (hits_mh * rel_hit + hits_oh * rel_oh) / total_hits if total_hits > 0 else rel_hit   # hit-weighted: each hand rolls its own hit chance
    sneak = _sneak_dps(vals, tgt, P, A, melee, total_hits, cycle, rel_mix)
    imbue = _imbue_dps(vals, rot, tgt, P, A, L, main, power, pct_phys, seeker, pc, hr, hit_mh, scaled_mh, crit_threat, pconf, rel_mix, total_hits, cycle)
    imbue_choice = imbue_oncrit = None
    if reports:
        imbue_choice = _imbue_choice_report(vals, rot, tgt, P, L, main, power, pct_phys, seeker, pc, hr, hit_mh, scaled_mh, crit_threat, pconf, rel_mix,
                                            total_hits, cycle, imbue)
        imbue_oncrit = _imbue_oncrit_report(vals, rot, tgt, P, L, main, power, pct_phys, seeker, pc, hr, hit_mh, scaled_mh, crit_threat, pconf, rel_mix,
                                            total_hits, cycle, imbue)
    attacks_s = apm * (1 + p_oh) * shots / 60.0          # every Dual Shooter shot is an attack of its own for the weapon procs
    attacks_hit_s = (apm * shots * rel_hit + apm * p_oh * shots * rel_oh) / 60.0      # landed attacks per second, per-hand hit chance
    procs = _proc_dps(vals, rot, attacks_hit_s, tgt, P, power, A)
    actives = _actives_dps(rot, hit_mh, ds, tgt, P, A)
    rate_source = _rate_source(spec, P, apm_base, vals, L)
    if trace is not None:
        trace["weapon"] = {"main": main, "power": power, "pct_phys": pct_phys, "seeker": seeker, "p_crit": pc, "scaled": scaled_mh, "hit": hit_mh,
                           "hit_off": hit_oh, "apm_base": apm_base, "apm": apm, "doublestrike": ds, "doublestrike_off": ds_oh, "shots": shots,
                           "p_off": p_oh, "hits_min": hits_mh, "hits_off_min": hits_oh, "k_weapon": k_w, "cycle": cycle, "weapon_dps": weapon_dps,
                           "bash_dps": bash_dps, "melee": melee, "p_hit": rel_hit, "n_nt_hit": hr["n_nt_hit"]}
    out.update({"auto": weapon_dps + bash_dps, "sneak": sneak, "imbue": imbue, "procs": procs, "actives": actives,
                "details": {"hit_mh": hit_mh, "hit_oh": hit_oh, "hits_mh_min": hits_mh, "hits_oh_min": hits_oh, "ds_eff": ds * 100, "ds_oh": ds_oh,
                            "scaled_mh": scaled_mh, "bash_dps": bash_dps, "bashes_min": bashes, "k_weapon": k_w,
                            "attacks_s": attacks_s * rel_hit, "attacks_hit_s": attacks_hit_s, "p_oh": p_oh, "crit_p": crit_threat / rel_hit,
                            "dual_shooter_shots": shots, "p_confirm_eff": pconf, "hit_mode": hr["mode"], "p_hit": hr["p_hit"], "n_threat_faces": hr["n_thr"],
                            # the values this evaluation priced the weapon hit with (stance toggles and build-derived values included): simparse's crit block
                            "crit_inputs": {"weapon_main": vals.get("weapon_main"), "weapon_off": vals.get("weapon_off"), "power": power, "pct_phys": pct_phys,
                                            "seeker": seeker, "pc": pc, "imbues": {k: vals.get(k) for k in ("_imbue_candidates", "_imbue_control", "imbue_dice")},
                                            **({"crit_mult_no_weapon": vals["crit_mult_no_weapon"]} if vals.get("crit_mult_no_weapon") else {})},
                            "rate_source": rate_source, "imbue_choice": imbue_choice, "imbue_oncrit": imbue_oncrit, "ds_model": P["ds_model"], "dice_bonus_in_w": bool(main.get("bd"))}})
    return out


def _rate_source(spec: dict, P: dict, apm_base: float, vals: dict, L: dict) -> dict:
    """Where the base attack rate comes from and its interval (design D10): melee = AttackRates.xml [E]; ranged = level D parameters, with the
    documented alternative as the other end (repeater 30 to 90 bursts, thrower 81.4 factor 1.0 to 1.3); bow / crossbow have no alternative on file."""
    if P["apm_override"] is not None:
        return {"level": "D", "source": "apm_override", "apm": apm_base, "apm_lo": apm_base, "apm_hi": apm_base}
    if spec["kind"] == "melee":
        return {"level": "E", "source": "AttackRates.xml (" + _STYLE_XML.get(spec["style"], spec["style"]) + f", BAB {vals.get('bab')})",
                "apm": apm_base, "apm_lo": apm_base, "apm_hi": apm_base}
    lo = hi = apm_base
    style = spec["style"]
    if style == "repeater":
        rng = PARAM_RANGES["repeater_apm"]
        lo, hi = min(rng), max(rng)
        src = "repeater_apm D (jg rangedCalc.ts 30 per-bolt vs MIT 30 bursts x 3 = 90; no combat log)"
    elif style == "thrower":
        rng = PARAM_RANGES["thrower_81_4_factor"]
        lo, hi = apm_base / P["thrower_81_4_factor"] * min(rng), apm_base / P["thrower_81_4_factor"] * max(rng)
        src = "ranged_apm thrower D (wiki 40 throws per 30 s at 60 %; 81.4 +30 % unknown, factor range 1.0-1.3)"
    elif style == "bow":
        rng = PARAM_RANGES["bow_81_4_factor"]
        lo, hi = (ranged_base_apm(style, vals.get("bab"), dict(P, bow_81_4_factor=f)) for f in (min(rng), max(rng)))
        src = (f"bow D (Base Attack Bonus {vals.get('bab')}; Update 49 notes give the rate before 81.4, the 81.4 notes a baseline bonus with no figure: low = no gain, "
               "high = +30 % at the cap, a player's guide of 2026-10-06, NOT a count) [D 2026-12-27]")
    else:
        src = f"ranged_apm {style} D (jg rangedCalc.ts / MIT pre-81.4; no alternative figure on file, no combat log)"
    out = {"level": "D", "source": src, "apm": apm_base, "apm_lo": lo, "apm_hi": hi}
    if hi != lo:
        # Q2 / Q3: a rate with no measurement must not set a rank by its point. The flag is computed on the UPPER bound: the ratio hi / lo
        # says how far the point can be from the truth in either direction, and consumers (rankings, reports) read the interval, not the point.
        out.update({"unmeasured": True, "rank_point_unsafe": True, "ratio_hi_lo": round(hi / lo, 3) if lo > 0 else None,
                    "post_81_4": style in ("bow", "thrower")})
    return out


def _levels_for(spec: dict, rot: dict, P: dict, out: dict) -> dict:
    """Niveaux de preuve par terme (chaque terme garde sa part D ou C, voir assumptions)."""
    lv = {"auto": "M", "sneak": "M", "imbue": "D", "procs": "D", "actives": "D", "aoe": "D", "spell": "M"}
    lv["target"] = "D"
    lv["doublestrike"] = "M"
    lv["crit"] = "M"
    lv.update(out)
    return lv


def _extras(build, data, sheet: dict, engine: str, spec: dict, sc: dict, rot: dict, P: dict, vals: dict, tgt: dict,
            terms: dict, r: dict, base: dict, A: list) -> dict:
    """:func:`_extras_run`, then a guard on the displaced procs. The actives scheduler prices a special attack against auto, sneak and imbue only,
    while the proc attack rate is scaled by the swings the schedule displaces afterwards (``procs_displaced_by_actives``), a cost the scheduler
    never saw: on a proc build the larger area schedule of n targets can then total less than the single-target schedule (or than no actives).
    With that param on and procs priced, the candidates are the schedule of the asked view, the single-target schedule (n > 1) and no actives;
    the highest total is kept, so adding a target or an ability never lowers the total [D 2026-12-16]. When a scheduled ability is worth less than the
    swings and the procs it replaces, the same schedules chosen with the proc cost are candidates too (``_sheds_procs``) [D 2026-12-26]."""
    t1, A1, r1 = dict(terms), list(A), dict(r)
    extras = _extras_run(build, data, sheet, engine, spec, sc, rot, P, vals, tgt, t1, r1, base, A1)
    act = extras.get("actives")
    if act and extras.get("procs") and P["include_procs"] and P["procs_displaced_by_actives"] and act["view"].get("auto_time_lost_frac", 0.0) > 0:
        n_t = extras["n_targets"]
        cands = [("none", dict(P, include_actives=False))] + ([("single", P)] if n_t > 1 else [])
        best = sum(t1.values())
        while cands:
            mode, Pc = cands.pop(0)
            t0, A0, r0 = dict(terms), list(A), dict(r)
            e0 = _extras_run(build, data, sheet, engine, spec, sc, rot, Pc, vals, tgt, t0, r0, base, A0, actives_view=mode)
            if mode == "none":
                proc_dps = e0["procs"]["total"]
                aware = dict(P, actives_params=dict(P["actives_params"] or {}, displaced_proc_dps=proc_dps))
                sheds = _sheds_procs(act["view"], proc_dps)
                if sheds:
                    cands += [("procs", aware)] + ([("single", aware)] if n_t > 1 else [])
            elif Pc is P and not sheds and _sheds_procs(e0["actives"]["view"], proc_dps):
                cands.append(("single", aware))       # worth it on n targets, not on one: the schedule kept for one target stays a candidate
            if sum(t0.values()) > best + 1e-9:
                best = sum(t0.values())
                e0["actives_displacement_guard"] = {"kept": mode, "total_asked_view": sum(t1.values()), "total_kept": best, "level": "D"}
                A0.append(f"actives.py: the {n_t}-target schedule ({sum(t1.values()):.0f} DPS) displaces more weapon swings and procs than it gains; "
                          f"kept '{mode}' ({best:.0f} DPS) so the total does not fall below the smaller schedule [D]")
                t1, A1, r1, extras = t0, A0, r0, e0
    terms.clear(); terms.update(t1)
    A[:] = A1
    r.clear(); r.update(r1)
    return extras


def _sheds_procs(view: dict, proc_dps: float) -> bool:
    """True when the schedule holds an ability worth less than the swings and the procs its animation replaces (``proc_dps``: the procs without actives)."""
    frac = view.get("auto_time_lost_frac") or 0.0
    if frac <= 0 or proc_dps <= 0:
        return False
    window_s = view["time_lost_s"] / frac             # a schedule that fills the window (frac capped at 1) reads a longer one: the test then errs on the side of trying
    rate = view["auto_dps_lost"] / frac + proc_dps
    return any(a["anim_time_s"] > 0 and a["dps_gross"] + a["dps_from_buff"] < rate * a["anim_time_s"] / window_s for a in view["abilities"].values())


def _extras_run(build, data, sheet: dict, engine: str, spec: dict, sc: dict, rot: dict, P: dict, vals: dict, tgt: dict,
                terms: dict, r: dict, base: dict, A: list, actives_view: str | None = None) -> dict:
    """Procs (procs.py), actives (actives.py) and the extra-target term for a build; mutates ``terms`` and ``A``.

    Called by ``evaluate`` only when a build is passed. Both modules re-enter ``damage.evaluate`` WITHOUT a build (baseline
    rates, buff pricing), so there is no recursion. Returns the structured rows simparse prints (``extras``).
    """
    n_t = max(1, int(P["n_targets"]))
    extras: dict = {"n_targets": n_t, "procs": None, "actives": None, "aoe": []}
    melee = spec["kind"] == "melee"
    physical = spec["kind"] in ("melee", "ranged")
    d = r.get("details") or {}
    lost_frac = 0.0
    if (physical or P["caster_actives"]) and P["include_actives"] and not rot.get("actives"):
        from .. import actives as actives_mod
        a_params = dict(P["actives_params"] or {})
        ds_pair = None
        price_memo: dict = {}      # engine loop 21: the nested damage.evaluate runs of the buff / debuff pricing, shared by the rotation_for calls below (same sheet, scenario and baseline)
        if spec["kind"] == "ranged" and "ability_doublestrike" not in a_params:
            # ranged special attacks: Update 49 gives Doubleshot to every attack and players show it on two of them, none names Hunt's End (actives.py keeps
            # the melee 'Cleave only' rule): parameter + both readings reported [M 2026-12-27]
            mode = P["ranged_special_doubleshot"]
            a_params["ability_doublestrike"] = "all" if mode == "all" else None
            if a_params["ability_doublestrike"] is None:
                del a_params["ability_doublestrike"]
            if P["ranged_special_doubleshot_report"]:
                other = {k: v for k, v in a_params.items() if k != "ability_doublestrike"} if mode == "all" else dict(a_params, ability_doublestrike="all")
                try:
                    ro = actives_mod.rotation_for(build, sheet, engine, data, scenario=sc, baseline=base, n_targets=n_t, params=other, price_memo=price_memo)
                    vo = ro["single"] if n_t == 1 else ro["multi"]
                    ds_pair = {"mode": mode, "other_mode": "cleave" if mode == "all" else "all", "other_extra_dps_net": vo["extra_dps_net"],
                               "level": "D", "unsourced": "Hunt's End, Shoot First, Epic Strikes, Caustic Shot, Elemental Inferno, Death From Above",
                               "note": "upper bound: every weapon-hit special multiplies by (1 + Doubleshot); dice-only damage is untouched"}
                except Exception as exc:  # noqa: BLE001 - the second reading is a report, never a reason to drop the priced one
                    ds_pair = {"mode": mode, "error": f"{type(exc).__name__}: {exc}"}
        ri = actives_mod.rotation_intervals(build, sheet, engine, data, scenario=sc, baseline=base, n_targets=n_t, params=a_params or None,
                                            price_memo=price_memo)
        res = ri["point"]                    # the point is exactly what rotation_for gave before: the interval only adds the low / high readings
        ikey = "single" if (n_t == 1 or actives_view == "single") else "multi"      # 'single': the guard of _extras prices the single-target schedule on n targets
        view = res[ikey]
        act_iv = {"low": ri[ikey]["low"], "point": ri[ikey]["point"], "high": ri[ikey]["high"], "view": ikey, "flags": ri["flags"],
                  "single": dict(ri["single"]), "multi": dict(ri["multi"]), "upper_extra_dps_single": ri.get("upper_extra_dps_single", ri["single"]["high"]),
                  "upper_relative_gain_single": ri.get("upper_relative_gain_single", 0.0), "unsourced_share_single": ri.get("unsourced_share_single", 0.0),
                  "level": "D"}
        if ds_pair and "other_extra_dps_net" in ds_pair:
            lo_hi = sorted((view["extra_dps_net"], ds_pair["other_extra_dps_net"]))
            ds_pair.update({"actives_lo": lo_hi[0], "actives_hi": lo_hi[1], "delta_hi": lo_hi[1] - view["extra_dps_net"],
                            "delta_lo": lo_hi[0] - view["extra_dps_net"]})
        terms["actives"] += view["extra_dps_net"]
        lost_frac = view["auto_time_lost_frac"]
        extras["actives"] = {"view": view, "n_targets": n_t, "animation_s": res["animation_s"], "unpriced": res["unpriced"],
                             "owned": res["owned"], "assumptions": res["assumptions"], "levels": res["levels"],
                             "auto_multi_target_factor": res["auto_multi_target_factor"], "doubleshot_interval": ds_pair,
                             "interval": act_iv}
        if res.get("dot_priced"):
            extras["actives"]["dot_priced"] = True     # engine loop 36: a damage-over-time die is in the rotation (the leveling criteria then price it for the monster's life)
        _cap_actives_vulnerability(extras["actives"], view, tgt, P, base, terms, A)
        A.append(f"actives.py: {len(res['owned'])} active(s) owned, {len(view['abilities'])} scheduled over {res['window_s']:.0f} s on {n_t} target(s); "
                 f"net of {view['auto_time_lost_frac']:.0%} auto-attack time displaced; animation {res['animation_s']:.2f} s per use is level D")
    elif not physical and P["include_actives"]:
        A.append("actives.py: not added for caster engines (damage param caster_actives=False)")
    click_frac = _charge_bypass_clicks(extras, tgt, terms, r, A) if physical else 0.0
    if physical and n_t > 1 and extras.get("actives") and tgt.get("extra_targets") and actives_view != "single":
        _actives_extra_targets(actives_mod, build, data, sheet, engine, sc, tgt, n_t, extras, terms, base, A, a_params or None)
    if physical and n_t > 1:                # multi-target (D8): auto / sneak / imbue hits reach 1 + (n - 1) x targets [D]
        f = multi_target_factor(vals, spec, P, n_t)
        imbue_x = r.get("imbue_extra_targets", terms["imbue"])      # a single-target Piercing feat leaves the extra targets immune
        part = (terms["auto"] + terms["sneak"] + imbue_x) * (1.0 - lost_frac)
        if f > 1.0 and part > 0:
            x_rule = "min(1, strikethrough/100 + cleave_share) (melee)" if melee else f"ranged_multi_x {P['ranged_multi_x']:g}"
            extras["aoe"].append({"name": f"Weapon hits on {f - 1:.2f} more target(s): m(n) = 1 + (n-1) x, x = " + x_rule
                                  + " (hypothetical: no parse declares its targets)",
                                  "dps": part * (f - 1.0), "level": "D"})
    if physical and P["include_procs"]:
        from .. import procs as procs_mod
        found = _procs_of(procs_mod, build, sheet, data)
        attacks_s = d.get("attacks_hit_s", d["attacks_s"])      # landed swings with each hand's own hit chance (details attacks_s stays main-hand x rel_hit: the timeline divides it back)
        if P["procs_displaced_by_actives"] and lost_frac > 0:
            # a special attack replaces an auto swing, and weapon procs roll per swing: same displacement as sneak / imbue / actives [D]
            attacks_s *= 1.0 - lost_frac
        if click_frac > 0:
            attacks_s *= 1.0 - click_frac   # the Piercing clicks take swing time too (_charge_bypass_clicks)
        p_oh = d["p_oh"]
        off = vals.get("weapon_off")
        offhand_frac = (p_oh / (1.0 + p_oh)) if (off and off.get("dice_n") is not None) else 0.0
        # on-crit enchantments still fire when fortification negates the crit damage [E, wiki Fortification: "continue to work even if
        # the critical hit itself is negated"]: the crit rate handed to procs is the confirmed-threat rate, without p_fort
        out = procs_mod.proc_dps(found, attacks_s, attacks_s * d["crit_p"] * (0.0 if tgt.get("crit_immune") else d.get("p_confirm_eff", P["p_confirm"])), vals, tgt,
                                 kind=spec["kind"], vorpals_per_s=attacks_s / max(d.get("p_hit") or 0.95, 1e-9) * procs_mod.VORPAL_ROLL * tgt["p_fort"] * d.get("p_confirm_eff", P["p_confirm"]), offhand_frac=offhand_frac,
                                 ds_main=d["ds_eff"] / 100.0, ds_oh=d.get("ds_oh", d["ds_eff"] / 100.0), build_level=int(_g(build, "level", 36) or 36), scenario=sc, params=P["procs_params"] or None)
        _procs_vs_target(out, tgt)
        terms["procs"] += out["total"]
        extras["procs"] = out
        if n_t > 1:                         # area procs hit every enemy once (the text gives no target cap) [D]
            ex = tgt.get("extra_targets")
            area = sum((row.get("dps_before_typed", row["dps"]) * type_factor(ex, row.get("damage_type")) if ex else row["dps"])
                       for row in out["by_proc"] if row.get("aoe")) * (n_t - 1)
            if area > 0:
                extras["aoe"].append({"name": f"Area procs on {n_t - 1} more target(s) (hypothetical: no parse declares its targets)", "dps": area, "level": "D"})
        A.append(f"procs.py: {len(out['by_proc'])} quantified proc(s), {len(out['unquantified'])} without a damage amount (counted 0), "
                 f"{len(out['excluded'])} excluded; chance defaults, scaling and mitigation are level D (src#maint-notes-procs)")
    elif not physical:
        A.append("procs.py: weapon procs are not priced for caster engines (spell rotation only)")
    terms["aoe"] += sum(x["dps"] for x in extras["aoe"])
    if extras.get("immunity_bypass"):
        extras["immunity_bypass"]["weapon_dps_charged"] = (terms["auto"] + terms["sneak"] + terms["imbue"] + terms["procs"]
                                                           + sum(x["dps"] for x in extras["aoe"]))
    if physical:
        r["_interval_extras"] = _unsourced_drivers(extras, d)         # read by evaluation._dps_interval (the same ``r`` is handed to it)
    return extras


def _charge_bypass_clicks(extras: dict, tgt: dict, terms: dict, r: dict, A: list) -> float:
    """Charge the Piercing clicks of ``tgt['immunity_bypass']`` to the rotation; returns the share of weapon time they take (0 without a click).
    Each click takes one action slot (the actives animation, else one attack-round slot 60 / APM) every duration [D: action slot and duration].
    Called before the area rows and the procs: auto, sneak and imbue lose that share here, the caller scales the proc attack rate by it (so the
    proc rows and their interval agree with the procs term) and the area rows follow from the scaled terms. ``extras['immunity_bypass']`` keeps the
    share, the share at the low end of the duration range and the SP use; the DPS cost is filled in by :func:`_unsourced_drivers`."""
    clicks = {el: s for el, s in (tgt.get("immunity_bypass") or {}).items() if s.get("click")}
    if not clicks:
        return 0.0
    act = extras.get("actives") or {}
    anim = act.get("animation_s") or (60.0 / r["apm"] if r.get("apm") else 1.0)
    frac = min(1.0, sum(anim / s["click"]["duration_s"] for s in clicks.values()))
    frac_lo = min(1.0, sum(anim / min(s["click"]["duration_range_s"]) for s in clicks.values()))
    for k in ("auto", "sneak", "imbue"):
        terms[k] *= 1.0 - frac
    if "imbue_extra_targets" in r:
        r["imbue_extra_targets"] *= 1.0 - frac
    sp_s = sum(s["click"]["sp_cost"] / s["click"]["duration_s"] for s in clicks.values())
    extras["immunity_bypass"] = {"clicks": {el: s.get("feat") for el, s in clicks.items()}, "anim_s": anim, "time_frac": frac, "time_frac_low_duration": frac_lo,
                                 "sp_per_s": sp_s, "level": "D"}
    A.append(f"Piercing clicks ({', '.join(s.get('feat') or el for el, s in sorted(clicks.items()))}): one {anim:.2f} s action every duration takes "
             f"{frac:.1%} of the weapon time (auto, sneak, imbue, procs, area rows; {sp_s * 60:.0f} SP per minute) [D: action slot, duration 8-15 s for "
             "the single-target feat]")
    return frac


def _actives_extra_targets(actives_mod, build, data, sheet: dict, engine: str, sc: dict, tgt: dict, n_t: int, extras: dict, terms: dict, base: dict,
                           A: list, a_params: dict | None = None) -> None:
    """A single-target Piercing feat strips only the clicked target, but the nested evaluations of actives.py share one target. Re-price the area
    view with only the area-wide bypasses and keep the primary target's gain: multi = multi(extra targets immune) + single(bypassed) - single(immune).
    ``actives_mod`` is the module ``_extras`` already imported late (no second late import)."""
    aoe_only = {el: s for el, s in (tgt.get("immunity_bypass") or {}).items() if s.get("aoe")}
    sc_x = dict(sc, damage_params=dict(sc.get("damage_params") or {}, immunity_bypass=aoe_only))
    act = extras["actives"]
    try:
        rx = actives_mod.rotation_for(build, sheet, engine, data, scenario=sc_x, baseline=base, n_targets=n_t, params=a_params)
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:    # the correction is a refinement: keep the priced view, say so
        A.append(f"actives.py: area actives keep the stripped extra targets (re-pricing failed: {type(exc).__name__}) [D]")
        return
    single_gain = act["interval"]["single"]["point"] - rx["single"]["extra_dps_net"]
    fixed = rx["multi"]["extra_dps_net"] + single_gain
    adj = min(0.0, fixed - act["view"]["extra_dps_net"])
    if adj < 0:
        terms["actives"] += adj
        act["extra_targets_immune_adj"] = adj
        A.append(f"actives.py: the single-target Piercing feat leaves {n_t - 1} extra target(s) immune: area actives {adj:+.1f} DPS (primary target "
                 "bypassed, extra targets priced against the immune target) [M]")


def _unsourced_drivers(extras: dict, d: dict) -> dict:
    """Interval drivers of the build-level terms, ``{name: {"lo": delta, "hi": delta}}`` in DPS around the point (the point itself never moves):
    ``actives_unsourced`` (actives.rotation_intervals low / high), ``procs_unsourced`` (default-chance and unsourced-semantics riders at 0 for the low end),
    ``ranged_special_doubleshot`` (the other Doubleshot reading), ``imbue_choice`` (a damage imbue the build may not run) and ``imbue_on_crit``
    (Arcane Archer burst), ``immunity_bypass_duration`` (Piercing clicks at the 8 s reading). Only drivers that exist are returned [D, 2026-12-06]."""
    out: dict = {}
    act = extras.get("actives") or {}
    iv = act.get("interval")
    if iv and (iv["high"] - iv["point"] > 1e-9 or iv["point"] - iv["low"] > 1e-9):
        out["actives_unsourced"] = {"lo": iv["low"] - iv["point"], "hi": iv["high"] - iv["point"], "flags": sorted(iv.get("flags") or {})}
    ds = act.get("doubleshot_interval") or {}
    if ds.get("delta_hi") is not None and (ds["delta_hi"] > 1e-9 or ds["delta_lo"] < -1e-9):
        out["ranged_special_doubleshot"] = {"lo": ds["delta_lo"], "hi": ds["delta_hi"]}
    pr = (extras.get("procs") or {}).get("proc_dps_interval")
    if isinstance(pr, dict) and pr.get("lo") is not None and pr.get("hi") is not None and pr["hi"] - pr["lo"] > 1e-9:
        out["procs_unsourced"] = {"lo": pr["lo"] - pr["hi"], "hi": 0.0, "in_point": pr["hi"] - pr["lo"]}   # the point already holds the unsourced share
    ic = d.get("imbue_choice")
    if ic and ic.get("choice") == "damage" and not ic.get("declared"):
        out["imbue_choice"] = {"lo": -(ic["imbue_dps_hi"] - ic["imbue_dps_lo"]), "hi": 0.0, "in_point": ic["imbue_dps_hi"] - ic["imbue_dps_lo"]}
    oc = d.get("imbue_oncrit")
    if oc:
        out["imbue_on_crit"] = {"lo": 0.0, "hi": oc["delta_hi"]}
    ib = extras.get("immunity_bypass")
    if ib:
        keep = 1.0 - ib["time_frac"]
        for k in ("imbue_choice", "imbue_on_crit"):      # those deltas were priced on the uncharged imbue
            if k in out:
                out[k] = {kk: (v * keep if kk in ("lo", "hi", "in_point") else v) for kk, v in out[k].items()}
        weapon = ib.get("weapon_dps_charged", 0.0) / keep if keep > 0 else 0.0
        ib["dps_cost"] = weapon * ib["time_frac"]
        ib["dps_cost_low_duration"] = weapon * ib["time_frac_low_duration"]
        if ib["dps_cost_low_duration"] - ib["dps_cost"] > 1e-9:
            out["immunity_bypass_duration"] = {"lo": ib["dps_cost"] - ib["dps_cost_low_duration"], "hi": 0.0}
    return out


def _procs_vs_target(out: dict, tgt: dict) -> None:
    """Typed defences of the target on the priced procs of ``procs.proc_dps``: an immune damage type is 0, a resistance scales the row (``out`` is edited
    in place, total and the proc DPS interval follow). A target with no immunity / resistance changes nothing."""
    if not (tgt.get("immunities") or tgt.get("resistances")):
        return
    # default-chance / unsourced-semantics rows (``procs._unpriced_worklist``) are in the upper end ("priced + defaults") only: their change moves hi,
    # a sourced row moves both ends
    defaults = {(u.get("name"), u.get("source")) for u in (out.get("procs_unpriced") or []) if u.get("reason") == "default_chance"}
    delta, delta_sourced = 0.0, 0.0
    for row in out["by_proc"]:
        k = type_factor(tgt, row.get("damage_type"))
        if k != 1.0:
            d = row["dps"] * (k - 1.0)
            delta += d
            if (row.get("name"), row.get("source")) not in defaults:
                delta_sourced += d
            row["dps_before_typed"], row["dps"], row["typed_factor"] = row["dps"], row["dps"] * k, k
    if delta:
        out["total"] += delta
        iv = out.get("proc_dps_interval")
        if isinstance(iv, dict):
            for key, dv in (("lo", delta_sourced), ("priced_only", delta_sourced), ("hi", delta), ("priced_plus_defaults", delta)):
                if iv.get(key) is not None:
                    iv[key] += dv
        out["notes"] = list(out.get("notes") or []) + [f"typed target defences changed the proc DPS by {delta:+.1f} (immunities {list(tgt.get('immunities') or [])}, "
                                                       f"resistances {dict(tgt.get('resistances') or {})}) [M]"]


def _cap_actives_vulnerability(act: dict, view: dict, tgt: dict, P: dict, base: dict, terms: dict, A: list) -> None:
    """One Vulnerability pool: the target's total (scenario + the build's own stack sources, already in ``tgt['vuln']``) plus the Vulnerability of the
    priced active debuffs (Jade Strike ...) cannot exceed ``vuln_cap`` (20 stacks of 1 %, wiki Vulnerability). ``actives.debuff_gain`` caps each
    debuff against the pool on its own, so two debuffs together could pass it: the excess is taken out of the actives term, never added [M, 2026-12-06]."""
    pool, cap = tgt["vuln"], P["vuln_cap"]
    room = max(0.0, cap - pool)
    v_sum, dps_vuln = 0.0, 0.0
    for ab in (view.get("abilities") or {}).values():
        d = ab.get("debuff")
        if not d or not d.get("vuln") or not d.get("gain_vuln"):
            continue
        if d.get("passive"):
            up = d["uptime"]
        else:
            dur = min(float(d.get("duration_s") or 0.0), float(ab.get("cooldown_s") or 0.0)) or 0.0
            up = min(float(d["uptime"]), float(ab.get("uses_per_min") or 0.0) / 60.0 * dur)
        v_sum += d["vuln"] * d["p_apply"] * up
        dps_vuln += d["gain_vuln"] * up * base["dps_total"]
    out = {"pool": pool, "cap": cap, "room": room, "debuff_vuln_mean": v_sum, "trimmed_dps": 0.0, "level": "M"}
    if v_sum > room + 1e-12 and base["dps_total"] > 0:
        capped = base["dps_total"] * room / (1.0 + pool)
        out["trimmed_dps"] = max(0.0, dps_vuln - capped)
        if out["trimmed_dps"] > 0:
            terms["actives"] -= out["trimmed_dps"]
            iv = act.get("interval")
            if iv:
                # the point and the high reading lose the point's excess (the high reading overflows at least as much, so the result stays an upper
                # bound); the low reading has no debuff gain (save 0, duration 0, passive uptime 0) and nothing to trim: it is only kept <= the point
                t = out["trimmed_dps"]
                for key in ("point", "high", "upper_extra_dps_single"):
                    iv[key] -= t
                iv["low"] = min(iv["low"], iv["point"])
                iv["upper_relative_gain_single"] = iv["upper_extra_dps_single"] / base["dps_total"]
                for sub in ("single", "multi"):
                    for key in ("point", "high"):
                        iv[sub][key] -= t
                    iv[sub]["low"] = min(iv[sub]["low"], iv[sub]["point"])
            A.append(f"Vulnerability pool: target {pool:.1%} + active debuffs {v_sum:.1%} would pass the {cap:.0%} cap (20 stacks of 1 %): "
                     f"{out['trimmed_dps']:.0f} DPS of the debuff gain removed [M, wiki Vulnerability]")
    act["vuln_cap"] = out


def multi_target_factor(vals: dict, spec: dict, P: dict, n: int) -> float:
    """Weapon-hit multiplier over ``n`` targets (design D8): melee ``m(n) = 1 + min(n - 1, min(strikethrough, 400) / 100 + cleave_share)``
    (Cleave / Great Cleave through the exported ``strikethrough``; extra targets hit are capped by the targets present), single-target ranged ``m(n) = 1 + (n - 1) x``, ``x = ranged_multi_x`` (D, range 0 to 0.10)."""
    n = max(1, int(n))
    if spec["kind"] == "melee":
        # src#maint-formules-degats 3.5: T_hit = 1 + min(ST, 400) / 100 capped by the available targets: the extra targets are a pool, not a chance per target
        extra = min(n - 1, max(0.0, min(_f(vals.get("strikethrough")), 400.0) / 100.0 + P["cleave_share"]))
        return 1.0 + extra
    return 1.0 + (n - 1) * max(0.0, P["ranged_multi_x"])


def _derive_offhand_chance(out: dict, build, sc: dict, spec: dict, P: dict, data, A: list, L: dict) -> None:
    """Fills ``out["offhand_chance"]`` from the build's OffHandAttackBonus effects when the sheet has none (two-weapon styles)."""
    if spec["style"] in ("twf", "handwraps") and P["use_build_offhand_chance"] and P["offhand_chance"] is None             and out.get("offhand_chance") is None:
        oh_errors: list = []
        oc = build_offhand_chance(build, sc, data or None, oh_errors)
        if oh_errors:
            A.append(f"Off-hand strike chance of the build could not be read ({oh_errors[0][:120]}): 100 % assumed [D]")
        if oc is not None:
            out["offhand_chance"] = oc
            L["offhand_chance"] = "M"
            A.append(f"Off-hand strike chance {oc:.0%}: sum of the build's OffHandAttackBonus effects (stats engine run on scenario {(sc or {}).get('name') or 'P0'}), "
                     "capped at 100 % [M, Feats.xml + wiki Two_weapon_fighting]")


def _derive_dual_shooter(out: dict, build, sc: dict, spec: dict, A: list) -> None:
    """Sets ``out["dual_shooter"]`` for a crossbow build that owns the enhancement or has the stance on."""
    if spec["style"] == "crossbow" and not out.get("dual_shooter"):
        owned = any((e.get("item") == "Inquisitive: Dual Shooter" and not e.get("unresolved") and (e.get("ranks") or 1) > 0)
                    for e in (getattr(build, "enhancements", None) or []))
        stance = "Dual Shooter" in (list(getattr(build, "stances", None) or []) + list((sc or {}).get("stances") or []))
        if owned or stance:
            out["dual_shooter"] = True
            A.append("Dual Shooter detected from the build (" + ("Inquisitive: Dual Shooter enhancement" if owned else "stance") + ") [M]")


def _derive_weapon_dr_bypass(out: dict, data) -> None:
    """D5: the weapon DRBypass list comes from the item data when the sheet lacks it (written into ``out``)."""
    wm = out.get("weapon_main")
    if wm and not (wm.get("dr_bypass") or out.get("dr_bypass")):      # D5: the weapon DRBypass list comes from the item data when the sheet lacks it
        try:
            from .. import cache
            it = (data or cache.load()).items.get(wm.get("name"))
            by = ((it or {}).get("weapon") or {}).get("dr_bypass")
            if by:
                out["weapon_main"] = dict(wm, dr_bypass=list(by))
        except Exception:  # noqa: BLE001, S110 - the item cache is best-effort here: without it the sheet keeps its own (empty) DRBypass list
            pass


def _derive_owned_imbues(out: dict, build, spec: dict, P: dict, tgt: dict, A: list, sc: dict | None = None) -> None:
    """Imbue candidates the build owns (``out["_imbue_candidates"]``), narrowed to the sheet's declared active imbue, then to
    the imbue stance that is on in the build or the scenario (one at a time in the game). No such stance: the best owned imbue is priced."""
    if P["use_build_imbues"]:
        # a sneak-only imbue fires only when a sneak attack lands: same fortification / immunity and ranged range gates as _sneak_dps
        p_sneak = _f(tgt.get("p_sneak", 1.0))   # a partial target (tests, direct callers) has no fortification gate
        if spec["kind"] != "melee" and tgt.get("range_m") is not None and _f(tgt["range_m"]) > P["sneak_range_m"] + max(0.0, _f(out.get("sneak_range"))):
            p_sneak = 0.0
        rows = owned_imbues(build)
        cands = [im for im in (_imbue_spec(o, spec, tgt["sneak_frac"] * p_sneak) for o in rows) if im]
        wanted = out.get("active_imbue")      # stats.py key, absent until another task exports it: sheet.get guard
        if wanted:
            names = {str(w).lower() for w in ([wanted] if isinstance(wanted, str) else wanted)}
            picked = [c for c in cands if str(c.get("name", "")).lower() in names]
            if picked:
                cands = picked
                A.append(f"active imbue declared by the sheet ({', '.join(sorted(names))}): only that imbue is priced [M]")
            else:
                A.append(f"sheet active imbue {sorted(names)} is not among the owned imbues: all owned imbues stay candidates [D]")
        owned = {s["name"] for o in rows for s in o.get("stances") or ()}
        listed = (sc or {}).get("toggles")          # "auto", or the stances a plan switches on
        declared = {*(getattr(build, "stances", None) or ()), *((sc or {}).get("stances") or ()),
                    *(listed if isinstance(listed, (list, tuple, set, frozenset)) else ())} & imbue_stance_names()
        on = sorted(declared & (owned | owned_unpriced_imbues(build)))       # a stance the build cannot switch on says nothing
        if P["imbue_choice"] == "none":
            out["_imbue_candidates"] = []
            A.append("Imbue choice: no imbue is switched on (imbue_choice='none') [D]")
            return
        if on and P["imbue_choice"] == "auto":
            picked = with_imbue_stance(cands, on)
            if picked or not _control_declared(build, sc, _control_imbues_owned(build, P)):
                out["_imbue_candidates"] = picked
                A.append(f"Imbue choice: the stance {', '.join(on)} is on, so that imbue alone is priced"
                         + ("" if picked else ": it adds no damage the model counts with this weapon") + " [E, exclusive stance group Imbue]")
                return
        out["_imbue_candidates"] = cands
        _derive_imbue_choice(out, build, sc, P, cands, A)


def _control_imbues_owned(build, P: dict) -> list:
    """Names of the control imbues (``control_imbues``: Paralyzing / Terror / Banishing Arrows) the build owns as enhancements."""
    want = {_norm_name(n) for n in P["control_imbues"]}
    out = []
    for e in (getattr(build, "enhancements", None) or []):
        if e.get("unresolved") or (e.get("ranks") or 1) <= 0:
            continue
        nm = _norm_name(e.get("item"))
        if nm in want and e.get("item") not in out:
            out.append(e.get("item"))
    return out


def _norm_name(x) -> str:
    """Casefolded imbue / enhancement name without its 'Tree: ' prefix."""
    return str(x or "").split(": ")[-1].strip().casefold()


def _control_declared(build, sc: dict, names: list) -> str | None:
    """Where the build declares a control imbue (stance, scenario stance, build name or description), or None. Only the exact imbue name
    ('Paralyzing Arrows') or its 'para arrow' shorthand counts, so a mention of 'paralysis' alone does not."""
    stances = [_norm_name(s) for s in (list(getattr(build, "stances", None) or []) + list((sc or {}).get("stances") or []))]
    for n in names:
        if _norm_name(n) in stances:
            return f"stance {_norm_name(n)}"
    text = " ".join(str(t or "") for t in (getattr(build, "name", None), (getattr(build, "raw", None) or {}).get("description"))).casefold()
    for n in names:
        key = _norm_name(n)
        short = key.split()[0][:4]                      # 'para', 'terr', 'bani'
        if key in text or (short + " arrow") in text:
            return f"build text names {_norm_name(n)}"
    return None


def _derive_imbue_choice(out: dict, build, sc: dict, P: dict, cands: list, A: list) -> None:
    """Sets ``out['_imbue_control']`` when the build owns a control imbue: the exclusive Imbue stance group means the damage imbue and the
    control imbue are alternatives. ``imbue_choice`` 'auto' follows the build's declaration and flags the other reading [D 2026-12-06]."""
    names = _control_imbues_owned(build, P)
    if not names:
        return
    declared = _control_declared(build, sc, names)
    mode = P["imbue_choice"]
    choice = "control" if mode == "control" or (mode == "auto" and declared) else "damage"
    out["_imbue_control"] = {"owned": names, "declared": declared, "choice": choice, "mode": mode, "damage_candidates": list(cands)}
    if choice == "control":
        out["_imbue_candidates"] = []
        A.append(f"Imbue choice: the build owns {', '.join(names)} ({declared or 'imbue_choice=control'}); the Imbue stance group is exclusive, "
                 "so no damage imbue is priced; the damage-imbue reading is in details['imbue_choice'] [D]")
    else:
        A.append(f"FLAG imbue choice: the build owns {', '.join(names)} (Imbue stance group, exclusive with the damage imbue) but does not declare it: "
                 "the best damage imbue is priced; if the control imbue is the one played, the imbue term is 0 (details['imbue_choice']) [D]")


def _build_derived(vals: dict, build, sc: dict, spec: dict, P: dict, tgt: dict, data, A: list, L: dict) -> dict:
    """Copy of ``vals`` with what the sheet does not carry but the build does (level M): off-hand strike chance and owned imbues.

    The sheet is never mutated, so sheet-only callers (score.py, relative()) keep their numbers; the caller who passes a build gets
    the build's own off-hand chance (stats.py does not export it) and the imbue the build can actually use."""
    out = dict(vals)
    _derive_offhand_chance(out, build, sc, spec, P, data, A, L)
    _derive_dual_shooter(out, build, sc, spec, A)
    _derive_weapon_dr_bypass(out, data)
    _derive_owned_imbues(out, build, spec, P, tgt, A, sc)
    return out
