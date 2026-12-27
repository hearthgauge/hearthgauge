"""The ``damage`` block: rows that add up to the total, the chain an expert can redo by hand, the range drivers, what is left out.

Every value comes from the result of ``damage.evaluate`` and from its ``trace``. For a caster with its build, the spell term is run
once more with the engine's pricing calls recorded (``capture``), so that every multiplier and every added part of a cast can be named
and redone by hand; nothing new is priced and no engine figure changes. The text of a spell step starts with the calculation that gives
its value (up to the first ``;``)."""
from __future__ import annotations

import contextlib
import math
import threading

from ..errors import ServiceError
from ..ledger import readable
from . import texts

GROUP_LABELS = (("auto", "Weapon hits"), ("sneak", "Sneak Attack"), ("imbue", "Imbue"), ("procs", "On-hit effects"),
                ("abilities", "Abilities"), ("spells", "Spells"), ("area", "Other targets"))


def r6(x) -> float:
    """Six significant digits, the rounding of the report."""
    return float(f"{float(x):.6g}")


def _f(x) -> float:
    return r6(x) if isinstance(x, (int, float)) and math.isfinite(x) else 0.0


def factor(label: str, value, text: str = "", evidence: str = "") -> dict:
    """One factor of a row."""
    return {"label": label, "value": _f(value), "text": text, "evidence": evidence}


def row(ident: str, name: str, kind: str, group: str, value: float, **extra) -> dict:
    """One damage row; ``group`` is used to build the groups and removed from the answer."""
    out = {"id": ident, "name": name, "kind": kind, "value": _f(value), "share": 0.0, "per_min": None, "per_use": None,
           "crit_chance": None, "crit_mult": None, "cooldown_s": None, "element": "", "evidence": "D", "note": "", "factors": [],
           "_group": group}
    out.update(extra)
    return out


def _target_named(trace: dict) -> list:
    """``[(label, factor)]``: what the target and the hit chance leave of weapon damage, one named factor each; their product is the
    model's own factor. Factors of 1 are left out."""
    w, tgt, P = trace["weapon"], trace["target"], trace["params"]
    vuln = 1.0 + float(tgt.get("vuln") or 0)
    helpless = 1.0 + float(tgt.get("helpless_frac") or 0) * float(tgt.get("helpless_bonus") or 0)
    reaper = tgt["glob"] / (vuln * helpless)
    hit = 1.0 if w.get("n_nt_hit") is not None else float(P.get("hit_chance", 1.0))
    base = tgt["glob"] * tgt["prr_f"] * hit
    dr = w["k_weapon"] / base if base else 0.0
    named = [("vulnerable target", vuln), ("target helpless part of the time", helpless), (f"Reaper skull {tgt.get('skull')}", reaper),
             ("target's Physical Resistance Rating", tgt["prr_f"]), ("target's damage reduction", dr), ("chance to hit", hit)]
    return [(label, value) for label, value in named if abs(value - 1.0) > 1e-9]


def _focus_note(trace: dict, key: str) -> str:
    """How much of the Ranged Power of the fight is Archer's Focus (the engine books it on Precise Shot)."""
    if key != "ranged_power" or not (trace["scenario"] or {}).get("archers_focus_stacks"):
        return ""
    rows = ((trace["sheet"].get("breakdowns") or {}).get(key)) or []
    points = sum(float(r.get("points") or 0) for r in rows if r.get("applied") and r.get("source") == "Feat: Precise Shot")
    return f"; this includes {_n(points)} from Archer's Focus stacks (Precise Shot)" if points else ""


def _weapon_rows(ev: dict, trace: dict) -> list:
    """Main hand, off hand, shield bash and the Doublestrike (or Doubleshot) share of the weapon term."""
    w = trace.get("weapon")
    total = ev["terms"]["auto"]
    if not w or not total:
        return []
    per = w["k_weapon"] / 60.0 * w["cycle"]
    main_raw = w["hits_min"] * w["hit"] * per
    off_raw = w["hits_off_min"] * w["hit_off"] * per
    raw = main_raw + off_raw + w["bash_dps"]
    if raw <= 0:
        return []
    scale = total / raw                               # below 1 only when an ability charges part of the swing time
    ds, ds_off = w["doublestrike"], w["doublestrike_off"]
    extra_main = main_raw * ds / (1 + ds)
    extra_off = off_raw * ds_off / (1 + ds_off) if off_raw else 0.0
    melee = w["melee"]
    main = w["main"]
    # per_min x per_use / 60 is the row value: the combo and the time lost to abilities are part of the damage per attack
    per_attack = w["k_weapon"] * w["cycle"] * scale
    common = []
    if w["cycle"] != 1:
        common.append(factor("Attack combo multiplier", w["cycle"]))
    if scale < 0.9999:
        common.append(factor("Share of the attack time left after abilities", scale))
    mult = [factor("Critical multiplier on 19 and 20", main["m1920"])] if main["m1920"] != main["mult"] else []
    out = [row("main_hand", "Main hand" if off_raw else "Weapon", "weapon", "auto", (main_raw - extra_main) * scale,
               per_min=_f(w["hits_min"] / (1 + ds)), per_use=_f(w["hit"] * per_attack), crit_mult=_f(main["mult"]), evidence="M",
               factors=[factor("Average damage per swing", w["hit"]), factor("Attacks per minute", w["apm"]),
                        ] + [factor(label[0].upper() + label[1:], value) for label, value in _target_named(trace)] + common + mult)]
    if off_raw:
        out.append(row("off_hand", "Off hand", "weapon", "auto", (off_raw - extra_off) * scale, evidence="M",
                       per_min=_f(w["hits_off_min"] / (1 + ds_off)), per_use=_f(w["hit_off"] * per_attack),
                       factors=[factor("Average damage per swing", w["hit_off"]), factor("Off-hand strike chance", w["p_off"])] + common))
    if w["bash_dps"]:
        out.append(row("shield_bash", "Shield bash", "weapon", "auto", w["bash_dps"] * scale))
    name = "Doublestrike" if melee else "Doubleshot"
    out.append(row("doublestrike", name, "doublestrike", "auto", (extra_main + extra_off) * scale, evidence="M",
                   factors=[factor(f"Effective {name}", ds * 100, f"{texts.number(round(ds * 100, 2))} %")]))
    return out


def counted_imbue(ev: dict, trace: dict) -> dict | None:
    """The one imbue the damage figure counts (the model's own pick), or None when it counts none."""
    if not (ev.get("terms") or {}).get("imbue") or not trace.get("weapon"):
        return None
    from ddoengine.damage import weapons
    got = weapons._imbues(trace["vals"], {}, trace["params"], trace["weapon"]["power"], tgt=trace["target"])
    return got[0] if got else None


def _sneak_rows(ev: dict, trace: dict) -> list:
    out = []
    vals, tgt, P = trace["vals"], trace["target"], trace["params"]
    if ev["terms"]["sneak"]:
        out.append(row("sneak", "Sneak Attack", "sneak", "sneak", ev["terms"]["sneak"], evidence="M",
                       factors=[factor("Sneak Attack dice", vals.get("sneak_dice") or 0), factor("Flat damage", vals.get("sneak_damage") or 0),
                                factor("Share of the time it applies", tgt.get("sneak_frac") or 0, evidence="D"),
                                factor("Average die", P.get("sneak_die") or 3.5, evidence="M")]))
    if ev["terms"]["imbue"]:
        choice = (ev.get("details") or {}).get("imbue_choice") or {}
        name = str((counted_imbue(ev, trace) or {}).get("name") or "")
        name = "" if name == "imbue_default" else name.split(": ")[-1].replace("_", " ").title()
        out.append(row("imbue", f"Imbue: {name}" if name else "Imbue", "imbue", "imbue", ev["terms"]["imbue"], evidence="D",
                       note=texts.say("imbue_assumed", "A damage imbue is assumed.") if choice.get("control_owned") else "",
                       factors=[factor("Imbue dice", vals.get("imbue_dice") or 0)]))
    return out


def _proc_rows(ev: dict, extras: dict) -> list:
    procs = extras.get("procs") or {}
    out, same = [], {}
    for i, p in enumerate(procs.get("by_proc") or []):
        if not p.get("dps"):
            continue
        _, where = texts.source_name(str(p.get("source") or ""))
        where = where.split(" [")[0]
        name = texts.humanise(p.get("name")) or "On-hit effect"
        rate = (p.get("triggers_per_s") or 0) * 60
        key = (name, where, str(p.get("damage_type") or ""))
        if key in same:                       # the same effect listed twice (two readings of one enchantment): one row, summed
            r = same[key]
            r["value"], r["per_min"] = _f(r["value"] + p["dps"]), _f(r["per_min"] + rate)
            r["per_use"] = _f(r["value"] * 60 / r["per_min"]) if r["per_min"] else None
            continue
        same[key] = row(f"proc{i}", name, "proc", "procs", p["dps"], per_min=_f(rate), per_use=_f(p.get("avg_damage") or 0),
                        element=key[2], evidence=p.get("evidence") if p.get("evidence") in ("E", "M", "C", "D") else "D",
                        note=texts.say("from_source", f"From {where}") if where else "")
        out.append(same[key])
    rest = ev["terms"]["procs"] - sum(r["value"] for r in out)
    if abs(rest) > 0.05:
        out.append(row("proc_rest", "Other on-hit effects", "proc", "procs", rest))
    return out


def _ability_rows(ev: dict, extras: dict) -> list:
    """One row per scheduled ability, its buff share, the displaced auto attacks as a negative row, and any cap adjustment."""
    act = extras.get("actives") or {}
    view = act.get("view") or {}
    out = []
    for i, (ident, a) in enumerate(sorted((view.get("abilities") or {}).items(), key=lambda kv: -(kv[1].get("dps_gross") or 0))):
        name = str(a.get("name") or ident.split("/")[-1])
        level = a.get("level") if a.get("level") in ("E", "M", "C", "D") else "D"
        if a.get("dps_gross"):
            out.append(row(f"ability{i}", name, "ability", "abilities", a["dps_gross"], per_min=_f(a.get("uses_per_min") or 0),
                           per_use=_f(a.get("dmg_per_use") or 0), cooldown_s=_f(a.get("cooldown_s") or 0), evidence=level,
                           note=texts.say("cooldown_assumed", "Cooldown assumed.") if a.get("cooldown_assumed") else ""))
        if a.get("dps_from_buff"):
            out.append(row(f"buff{i}", f"{name}: the boost it gives", "buff", "abilities", a["dps_from_buff"],
                           per_min=_f(a.get("uses_per_min") or 0), cooldown_s=_f(a.get("cooldown_s") or 0), evidence=level))
    if view.get("auto_dps_lost"):
        out.append(row("displaced", "Auto attacks replaced by abilities", "displaced", "abilities", -view["auto_dps_lost"], evidence="D",
                       factors=[factor("Share of attack time used by abilities", view.get("auto_time_lost_frac") or 0)]))
    rest = ev["terms"]["actives"] - sum(r["value"] for r in out)
    if abs(rest) > 0.5:                              # below that it is the rounding of the schedule's own figures
        out.append(row("ability_rest", "Ability adjustments (debuff caps, extra targets)", "ability", "abilities", rest))
    return out


def spell_hit_of(spell_row: dict, trace: dict):
    """``spells.spell_hit`` of one row of the rotation under the priced scenario, or None."""
    from ddoengine import spells
    try:
        return spells.spell_hit(spell_row["spell"].replace(" (SLA)", ""), trace["sheet"], spell_row["cl"], metas=spell_row["metas"],
                                scenario=trace["scenario"])
    except (KeyError, ValueError, TypeError, ZeroDivisionError):
        return None


# ---------------------------------------------------------------------------- the engine's own pricing of each cast, recorded
_RECORDING = threading.Lock()


@contextlib.contextmanager
def _recorded(log: dict):
    """Record the engine's pricing calls of one spell term into ``log``; every function is put back on the way out."""
    from ddoengine.spells import eldritch, options, rotation
    stack: list = []
    saved = []

    def wrap(module, name, make):
        saved.append((module, name, getattr(module, name)))
        setattr(module, name, make(getattr(module, name)))

    def option(real):
        def run(env, name, e, cl, ms, entry, mx, riders=()):
            stack.append([])
            try:
                out = real(env, name, e, cl, ms, entry, mx, riders)
            finally:
                hits = stack.pop()
            log["options"].append({"env": env, "name": name, "e": e, "cl": cl, "metas": list(ms), "entry": entry, "riders": riders,
                                   "damage": out[0], "hit": out[1], "extra": [dict(x) for x in out[2]], "targets": out[3], "rider_hits": hits[1:]})
            return out
        return run

    def option_hit(real):
        def run(*args, **kw):
            out = real(*args, **kw)
            if stack:
                stack[-1].append(out)
            return out
        return run

    def proc_hit(real):
        def run(name, sheet, cl, **kw):
            out = real(name, sheet, cl, **kw)
            log["procs"].append({"name": name, "hit": out, "cl": cl, "sheet": sheet, "scenario": kw.get("scenario"), "params": kw.get("params")})
            return out
        return run

    def shot(real):
        def run(build, sheet, **kw):
            out = real(build, sheet, **kw)
            log["shots"].append({"sheet": sheet, "result": out, "scenario": kw.get("scenario"), "params": kw.get("params")})
            return out
        return run

    def blast_sla(real):
        def run(build, sheet, **kw):
            out = real(build, sheet, **kw)
            log["slas"].append({"result": out, "form": kw.get("form_pct")})
            return out
        return run

    def sla_options(real):
        def run(build, sheet, P, R, scen, n_targets, eb, names):
            log["sla_env"] = {"sheet": sheet, "params": P, "scenario": scen, "targets": n_targets}
            return real(build, sheet, P, R, scen, n_targets, eb, names)
        return run

    def solved(real):
        def run(sol, opts, T):
            out = real(sol, opts, T)
            log["solved"].append({"opts": opts, "rows": [dict(x) for x in out], "window": T})
            return out
        return run

    def mantles(real):
        def run(build, sheet, P, pact, cl, scenario, **kw):
            log["mantle_env"] = {"build": build, "sheet": sheet, "params": P, "cl": cl, "scenario": scenario}
            return real(build, sheet, P, pact, cl, scenario, **kw)
        return run

    def cast_procs(real):
        def run(vals, casts_per_s, P, scenario, swinging=0.0):
            log["cast_procs"].append({"vals": vals, "params": P, "scenario": scenario})
            return real(vals, casts_per_s, P, scenario, swinging)
        return run

    with _RECORDING:
        hold = options.PRICE_HOLD_ENABLED
        try:
            options.PRICE_HOLD_ENABLED = False          # a price held from another call would not be recorded
            wrap(options, "_option_damage", option)
            wrap(options, "spell_hit", option_hit)
            wrap(eldritch, "spell_hit", proc_hit)
            wrap(eldritch, "_eb_shot", shot)
            wrap(rotation, "eb_shot", blast_sla)
            wrap(rotation, "_eb_sla_options", sla_options)
            wrap(rotation, "eb_mantles", mantles)
            wrap(rotation, "spellcast_proc_rows", cast_procs)
            wrap(rotation, "_option_rows", solved)
            yield
        finally:
            options.PRICE_HOLD_ENABLED = hold
            for module, name, real in reversed(saved):
                setattr(module, name, real)


def capture(ev: dict, trace: dict, build) -> dict | None:
    """The pricing calls behind ``ev``'s spell rows, recorded on a second run of the engine's own spell term; None without a build, for a
    weapon style, or when that run does not give the same figure (then nothing is claimed about the inside of a cast)."""
    model = (ev.get("details") or {}).get("spell_model")
    if build is None or not model:
        return None
    from ddoengine.damage import spell_models
    params = dict(trace["params"])
    params["spells_params"] = dict(params.get("spells_params") or {}, **{spell_models.NO_INTERVAL_KEY: True})
    log: dict = {"options": [], "procs": [], "shots": [], "slas": [], "cast_procs": [], "solved": [], "sla_env": None, "mantle_env": None}
    with _recorded(log):
        out = spell_models._spells_module_term(trace["sheet"], trace["vals"], trace["rotation"], trace["spec"], trace["engine"],
                                               trace["target"], params, [], {}, build, trace["scenario"], False)
    if out is None or abs(out["dps"] - ev["terms"]["spell"]) > 1e-6 * max(1.0, abs(ev["terms"]["spell"])):
        return None
    log["model"] = model
    return log


def _n4(x) -> str:
    return texts.number(round(float(x), 4), 4)


def _close(a: float, b: float, rel: float = 1e-6) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(a), abs(b))


class _Part:
    """One part of a cast (the spell, or something added to it): steps that each can be redone by hand, and the factors of its row."""

    def __init__(self, name: str | None):
        self.name, self.value, self.steps, self.factors, self.element = name, 0.0, [], [], ""

    def step(self, label: str, value: float, expr: str, words: str = "", evidence: str = "D", stats: tuple = ()) -> None:
        self.value = value
        self.steps.append(_step(label if not self.name else f"{self.name}: {label[0].lower()}{label[1:]}", value,
                                f"{expr}; {words}" if words else expr, evidence, stats))

    def times(self, label: str, factor_value: float, words: str = "", evidence: str = "D", stats: tuple = ()) -> None:
        """Multiply by a named factor; a factor of 1 changes nothing and is not listed."""
        if abs(factor_value - 1.0) < 1e-9:
            return
        self.factors.append(factor(label, factor_value, words or f"x {_n4(factor_value)}", evidence))
        self.step(label, self.value * factor_value, f"{_n4(self.value)} x {_n4(factor_value)}", words or label.lower(), evidence, stats)


def _spell_power_note(metas: list) -> str:
    return "Spell Power from " + texts.joined(m for m in metas if m not in ("Quicken", "Accelerate")) if metas else "no metamagic"


def _target_factors(scenario: dict, params: dict) -> dict:
    """The factors of the target that a cast meets, each by name."""
    from ddoengine.spells import formula
    tg = formula._target(scenario)
    vuln = 1.0 + formula.pooled_vuln(((scenario or {}).get("target") or {}).get("vuln"))
    return {"vuln": vuln, "reaper": tg["glob"] / vuln, "glob": tg["glob"], "debuff": float(params["debuff_mult"]), "skull": tg["skull"]}


def _add_target(part: _Part, scenario: dict, params: dict) -> None:
    f = _target_factors(scenario, params)
    part.times("Damage taken more by a vulnerable target", f["vuln"], f"1 + {_n4((f['vuln'] - 1) * 100)} % vulnerability")
    part.times(f"Reaper skull {f['skull']}: share of damage dealt", f["reaper"], "the Reaper penalty on your damage")
    part.times("Weakening effects on the target", f["debuff"])


def _element_table(sheet: dict, key: str, element: str) -> float:
    from ddoengine.spells import formula
    return formula._tab((sheet.get("values", sheet) or {}).get(key), element)


def _from_hit(name: str | None, pair: list, u: float, unit: str, cl: float, metas: list, scenario: dict, params: dict,
              once: bool = False) -> list:
    """The parts (one per damage type) of one ``spell_hit`` result; ``pair`` = (without, with) Wellspring of Power, ``u`` its share of the fight."""
    h0, h1 = pair[0], pair[-1]
    out = []
    shots = 1 if once else max(1, h0["projectiles"])
    rest = h0.get("save_factor", 1.0) * h0.get("touch", 1.0) * h0.get("sr", 1.0) * h0.get("mult", 1.0)
    for p0, p1 in zip(h0["parts"], h1["parts"]):
        el = str(p0["element"])
        part = _Part(name)
        part.element = el
        kind = f" ({el})" if len(h0["parts"]) > 1 else ""
        base, sp0, sp1, meta = p0["base"], p0["sp"], p1["sp"], p0["meta_sp"]
        part.factors.append(factor(f"Base damage per {unit}", base, f"average of the dice at caster level {_n4(cl)}", "E"))
        part.step(f"Base damage per {unit}{kind}", base, _n4(base), f"average of the dice at caster level {_n4(cl)}", "E")
        if shots > 1:
            part.factors.append(factor(f"{unit.title()}s per cast", shots, f"x {shots}", "M"))
            part.step(f"{unit.title()}s per cast{kind}", base * shots, f"{_n4(base)} x {shots}", f"{shots} {unit}s", "M")
        raw = base * shots
        powered = raw * (1 + (sp0 + meta) / 100.0)
        note = _spell_power_note(metas) if meta else "no added Spell Power"
        part.factors += [factor("Spell Power", sp0, f"{_n4(sp0)} {el} Spell Power", "E"),
                         factor("Spell Power from metamagics", meta, note, "E")]
        part.step(f"With {el} Spell Power", powered, f"{_n4(raw)} x (1 + ({_n4(sp0)} + {_n4(meta)}) / 100)", note, "E", (f"spell_power.{el}",))
        plain = powered * p0["e_crit"]
        part.factors.append(factor("Average critical multiplier", p0["e_crit"], f"x {_n4(p0['e_crit'])}", "D"))
        part.step(f"With critical casts{kind}", plain, f"{_n4(powered)} x {_n4(p0['e_crit'])}", "average over normal and critical casts",
                  "D", (f"spell_crit.{el}", f"spell_crit_damage.{el}"))
        mixed = plain
        boosted = raw * (1 + (sp1 + meta) / 100.0) * p1["e_crit"]
        if u > 0 and not _close(plain, boosted):
            mixed = (1 - u) * plain + u * boosted
            words = (f"Wellspring of Power is up {_n4(u * 100)} % of the fight and gives {_n4(sp1 - sp0)} Spell Power and a higher critical "
                     "multiplier while it is")
            part.factors.append(factor("Wellspring of Power, on average", mixed / plain if plain else 1.0, words, "E"))
            inside = f"{_n4(raw)} x (1 + ({_n4(sp1)} + {_n4(meta)}) / 100) x {_n4(p1['e_crit'])}"
            part.step(f"With Wellspring of Power{kind}", mixed,
                      inside if u > 0.9999 else f"(1 - {_n4(u)}) x {_n4(plain)} + {_n4(u)} x {inside}", words, "E")
        full = base * max(1, h0["projectiles"]) * (1 + (sp0 + meta) / 100.0) * p0["e_crit"]
        target = p0["damage"] / full if full else 0.0             # resistance, vulnerability, Reaper and target effects of this damage type
        part.times("Damage kept after the target's saving throw", h0.get("save_factor", 1.0),
                   f"the target saves {_n4(h0.get('save_chance', 0) * 100)} % of the time and then takes half")
        part.times("Chance a touch attack lands", h0.get("touch", 1.0))
        part.times("Chance to pass Spell Resistance", h0.get("sr", 1.0))
        part.times("Spell multiplier from your enhancements", h0.get("mult", 1.0))
        if target == 0:
            part.times("The target is immune to this damage", 0.0)
        else:
            f = _target_factors(scenario, params)
            resist = target / (f["glob"] * f["debuff"]) if f["glob"] * f["debuff"] else 1.0
            _add_target(part, scenario, params)
            part.times("Target's resistance rating, and effects that raise this damage type", resist if abs(resist - 1) > 1e-6 else 1.0)
        out.append(part)
    if not rest:
        for part in out:
            part.value = 0.0
    return out


def _ambush(dice: float, scale: float, per_projectile: float, shots: int, sheet: dict, metas: list, scenario: dict, params: dict,
            unit: str) -> _Part:
    """Magical Ambush: Force dice from the sneak dice on each projectile, with their own Spell Power scaling."""
    from ddoengine.spells import formula
    part = _Part("Magical Ambush")
    part.element = "Force"
    meta = formula._meta_sp(metas)
    sp = _element_table(sheet, "spell_power", "Force")
    ce = formula.crit_expect(_element_table(sheet, "spell_crit", "Force"), _element_table(sheet, "spell_crit_damage", "Force"),
                             params["spell_crit_form"],
                             formula._target(scenario)["p_fort"] if params["crit_applies_to_fort"] else 1.0) if params["ambush_crit"] else 1.0
    base = dice * 3.5
    part.factors.append(factor("Sneak Attack dice", dice, f"{_n4(dice)}d6 per {unit}", "E"))
    part.step(f"Dice on each {unit}", base, f"{_n4(dice)} x 3.5", f"{_n4(dice)}d6 Force from your Sneak Attack dice", "E", ("sneak_dice",))
    powered = base * (1 + scale * (sp + meta) / 100.0)
    words = f"{_n4(scale * 100)} % of Force Spell Power and of the metamagic Spell Power"
    part.factors += [factor("Share of Spell Power that applies", scale, words, "E"), factor("Spell Power", sp, f"{_n4(sp)} Force Spell Power", "E"),
                     factor("Spell Power from metamagics", meta, _spell_power_note(metas), "E")]
    part.step("With its share of Spell Power", powered, f"{_n4(base)} x (1 + {_n4(scale)} x ({_n4(sp)} + {_n4(meta)}) / 100)", words, "E",
              ("spell_power.Force",))
    part.factors.append(factor("Average critical multiplier", ce, f"x {_n4(ce)}", "D"))
    part.step("With critical casts", powered * ce, f"{_n4(powered)} x {_n4(ce)}", "Force critical chance and damage", "D",
              ("spell_crit.Force", "spell_crit_damage.Force"))
    rest = per_projectile / (powered * ce) if powered * ce else 1.0          # vulnerability, Reaper and effects on the target
    f = _target_factors(scenario, params)
    if _close(rest, f["glob"] * f["debuff"]):
        _add_target(part, scenario, params)
    elif rest == 0:
        part.times("The target is immune to this damage", 0.0)
    if shots > 1:
        part.factors.append(factor(f"{unit.title()}s per cast", shots, f"x {shots}", "M"))
        part.step(f"On all {unit}s", part.value * shots, f"{_n4(part.value)} x {shots}", f"{shots} {unit}s", "M")
    return part


def _unit_of(name: str) -> str:
    return "missile" if "Missile" in name or name == "Arcane Initiate" else "projectile"


def _mix_of(records: list, target: float, u: float, usp: float, key, sheet, scenario) -> tuple | None:
    """The two records (without, with Wellspring of Power) whose mix by ``u`` gives ``target``. The engine prices both under the same
    scenario, on two sheets ``usp`` Universal Spell Power apart. ``sheet``, ``scenario``: how to read them from a record."""
    if u <= 0:
        return next(((r, r) for r in records if _close(key(r), target)), None)
    power = [(sheet(r).get("values", sheet(r)) or {}).get("spell_power") or {} for r in records]
    for i, a in enumerate(records):
        for j, b in enumerate(records):
            if (i != j and _close((1 - u) * key(a) + u * key(b), target) and scenario(a) == scenario(b)
                    and power[i] and all(_close(power[j].get(el, 0), v + usp) for el, v in power[i].items())):
                return a, b
    return None


def _wellspring(cap: dict) -> tuple:
    """(share of the fight Wellspring of Power is up, the Universal Spell Power it gives)."""
    wl = ((cap["model"].get("economy") or {}).get("wellspring")) or {}
    return (float(wl.get("uptime") or 0.0), float(wl.get("usp") or 0.0)) if wl.get("on") else (0.0, 0.0)


def _cast_steps(parts: list, label: str, value: float, words: str) -> None:
    """Multiply every part by one factor of the whole cast, each in its own steps."""
    for part in parts:
        part.times(label, value, words)


def _aura_pair(row_: dict, records: list, u: float, cap: dict) -> tuple | None:
    """(record without, record with Wellspring of Power, seconds of the aura one cast is credited) for a persistent aura. The damage per
    second of aura is the one the engine's solver was given for this row."""
    from ddoengine.spells import options
    window = float(cap["model"].get("duration") or 60.0)
    rate = None
    for call in cap["solved"]:
        if _close(call["window"], window) and any(x["spell"] == row_["spell"] and x["metas"] == row_["metas"]
                                                    and _close(x["damage_per_cast"], row_["damage_per_cast"]) for x in call["rows"]):
            rate = next((o["aura"][0] for o in call["opts"] if o["spell"] == row_["spell"] and o["metas"] == row_["metas"] and o.get("aura")), None)
    if not rate:
        return None
    here = [r for r in records if (r["entry"].get("dot") or {}).get("aura") and _close(float(r["env"].get("T") or 0.0), window)]

    def per_second(r: dict) -> float:
        return r["damage"] / max(float(r["entry"]["dot"]["interval"]), options.aura_active_s(window, r["entry"]["dot"]["duration"]))

    for a in here:
        for b in here if u > 0 else [a]:
            if a["env"]["scenario"] == b["env"]["scenario"] and a["hit"]["parts"][0]["element"] == b["hit"]["parts"][0]["element"] \
                    and _close((1 - u) * per_second(a) + u * per_second(b), rate) and (u <= 0 or a is not b):
                seconds = row_["damage_per_cast"] / rate
                return (a, b, seconds) if 0 < seconds <= min(float(a["entry"]["dot"]["duration"]), window) * (1 + 1e-6) else None
    return None


def _ticks_of(off: dict, hit: dict, name: str) -> list:
    """``[(label, factor, words)]`` of a damage-over-time or ground effect that is not an aura: the ticks of one cast, as the engine counts them."""
    from ddoengine.spells import compendium, options
    env, entry, e = off["env"], off["entry"], off["e"]
    P, R, scenario = env["P"], env["R"], env["scenario"]
    out = []
    tm = float(off["targets"])
    dot = entry.get("dot")
    if not dot:
        return out
    if tm > 1 and options._is_zone(e) and options.zone_pack_on(P, scenario, env["n_targets"]):
        ph = ((R.get("zone") or {}).get("hits") or {}).get(name) or {}
        total = sum(x["damage"] for x in hit["parts"])
        if ph.get("part") and total > 0:
            f = sum(x["damage"] for x in hit["parts"] if x["element"] == ph["part"]) / total
            kept = (1.0 - f) + f * min(tm, float(ph.get("per_tick") or 1)) / tm * dot["interval"] / float(ph["every_s"])
            out.append(("One element strikes one target at a time", kept, f"its {ph['part']} damage does not hit every target each tick"))
    life = float(P.get("dot_life_s") or 0.0)
    if life > 0:
        nt, words = min(dot["duration"], life) / dot["interval"], f"the target lives {_n4(min(dot['duration'], life))} s"
    else:
        nt = max(1.0, dot["duration"] / dot["interval"])
        words = f"{_n4(dot['duration'])} s, one tick every {_n4(dot['interval'])} s"
    sf = float(hit.get("save_factor") or 0.0)
    if sf and "first tick" in str((entry.get("save") or {}).get("type") or "").lower():
        out.append(("The saving throw cuts the first tick only", (1.0 - (1.0 - sf) / max(nt, 1.0)) / sf, "the other ticks are whole"))
    out.append(("Damage over time: ticks per cast", nt, words))
    out.append(("Copies one cast puts on the target", float(dot.get("per_cast") or 1), "they tick side by side"))
    return out


def _option_cast(row_: dict, cap: dict) -> list | None:
    """The parts of a cast of a spell or spell-like ability, from the recorded pricing of its option."""
    from ddoengine.spells import options
    name = str(row_["spell"]).replace(" (SLA)", "")
    metas = [m for m in row_.get("metas") or [] if m not in ("Quicken", "Accelerate")]
    records = [r for r in cap["options"] if r["name"] in (name, row_["spell"]) and r["metas"] == metas]
    u, usp = _wellspring(cap)
    seconds = None
    if any((r["entry"].get("dot") or {}).get("aura") for r in records):
        found = _aura_pair(row_, records, u, cap)
        if found is None:
            return None
        off, on, seconds = found
    else:
        pair = _mix_of(records, row_["damage_per_cast"], u, usp, lambda r: r["damage"], lambda r: r["env"]["sheet"],
                       lambda r: r["env"]["scenario"])
        if pair is None:
            return None
        off, on = pair
    env, entry, e = off["env"], off["entry"], off["e"]
    P, R, scenario, sheet = env["P"], env["R"], env["scenario"], env["sheet"]
    hit = off["hit"]
    unit = _unit_of(name)
    hits = float(entry.get("hits") or 1)
    targets = float(off["targets"])
    parts = _from_hit(None, [off["hit"], on["hit"]], u, unit, hit["cl_eff"], metas, scenario, P)
    for part in parts:
        part.times("Strikes per cast", hits, f"the spell strikes {_n4(hits)} times")
    added = []
    for i, x in enumerate(off["extra"]):
        if x["name"] == "Magical Ambush":
            amb = env["ambush"]
            piece = _ambush(amb["dice"], amb["scale"], amb["per_proj"](tuple(metas)), hit["projectiles"], sheet, metas, scenario, P, unit)
            added.append((piece, x["damage"], False))
            continue
        rd = next((r for r in off["riders"] if r["name"] == x["name"]), {})
        rh0 = off["rider_hits"][i] if i < len(off["rider_hits"]) else None
        rh1 = on["rider_hits"][i] if i < len(on["rider_hits"]) else rh0
        if rh0 is None or rh1 is None:
            return None
        value = (1 - u) * x["damage"] + u * on["extra"][i]["damage"]
        share = 1.0 / targets if rd.get("per_epic_level") and targets > 1 and not P.get("master_x_per_target", False) else 1.0
        once = bool(rd.get("once_per_cast") and rh0.get("projectiles"))
        pieces = _from_hit(x["name"], [rh0, rh1], u, unit, rh0["cl_eff"], metas if rd.get("metamagics", True) else [], scenario, P, once)
        for piece in pieces:
            piece.times("Only one of the targets hit gets it", share, f"1 / {_n4(targets)} targets")
        if not _close(sum(p.value for p in pieces), value * share, 1e-3):
            return None
        added += [(piece, piece.value, True) for piece in pieces]
    spell_parts = parts + [p for p, _, rider in added if rider]
    every = parts + [p for p, _, _ in added]
    if name in ("Ruin", "Greater Ruin") and env.get("ruin_intensified"):
        _cast_steps(spell_parts, "Ruin Intensified", 1.0 + R["ruin"]["intensified_extra_fraction"]["v"], "the intensified extra damage")
    _cast_steps(every, "Targets hit by one cast", targets, f"{_n4(targets)} targets")
    fork = 1.0 + (R["fork"]["names"].get(name) or {}).get("p", 0.0)
    _cast_steps(every, "Lightning forks", fork, "expected extra copy of the hit")
    if seconds is None:
        for label, value, words in _ticks_of(off, hit, name):
            _cast_steps(every, label, value, words)
    else:
        interval = float(entry["dot"]["interval"])
        _cast_steps(every, "Ticks of the aura counted for one cast", seconds / interval,
                    f"x {_n4(seconds / interval)}: {_n4(seconds)} s of the aura are counted per cast on average, one tick every "
                    f"{_n4(interval)} s; a cast lasts {_n4(entry['dot']['duration'])} s")
    if options._is_zone(e) and options.zones_on(P, scenario):
        _cast_steps(every, "Time the target stays in the ground effect", float(P["zone_uptime"]), "share of its duration")
    return every


def _proc_cast(row_: dict, cap: dict) -> list | None:
    """The parts of one trigger of a tree effect (a proc that fires on casts, or a Mage Hand)."""
    name = str(row_["spell"]).replace("Tree proc: ", "")
    records = [r for r in cap["procs"] if name == r["name"] or name.startswith(r["name"] + " (")]
    value = row_["damage_per_cast"]
    for r in reversed(records):
        h, sheet, scenario, P = r["hit"], r["sheet"], r["scenario"], r["params"]
        if len(records) > 1 and name != r["name"] and not name.endswith(f"({h['parts'][0]['element']})"):
            continue
        parts = _from_hit(None, [h], 0.0, "hit", h["cl_eff"], [], scenario, P)
        if "Mage Hand" in name:
            amb = cap["model"].get("ambush")
            if not amb:
                return None
            return parts + [_ambush(float(amb["dice"]), float(amb["scale"]), value - h["damage"], 1, sheet, [], scenario, P, "use")]
        times = value / h["damage"] if h["damage"] else 1.0
        if abs(times - round(times)) > 1e-6:          # the engine multiplies a tree effect by whole strikes only: this record was priced
            continue                                  # for another scenario (a sensitivity axis)
        for part in parts:
            part.times("Strikes per trigger", float(round(times)), f"it strikes {round(times)} times")
        return parts
    return None


def _resisted(part: _Part, prefix: str, tg: dict, physical: bool, resisted: bool, save: float, immune: float) -> None:
    """What the target keeps of blast or pact dice: resistance rating, saving throw, immunity, each by name."""
    if resisted:
        rating = "Physical" if physical else "Magical"
        part.times(f"{prefix}target's {rating} Resistance Rating", tg["prr_f"] if physical else tg["mrr_f"])
    part.times(f"{prefix}saving throw", save, "the target saves part of the time and then takes half")
    part.times(f"{prefix}the target is immune to this damage", immune)


def _blast_parts(cap: dict, form: float, d6: float, want: float, element: str) -> list | None:
    """One Eldritch Blast shot by hand: blast dice and pact dice (the first part), then each rider. ``form``: the share of Spell Power
    of the blast dice, ``d6``: the pact dice, ``want``: the damage of the shot the parts must give, ``element``: that of its blast dice."""
    u, usp = _wellspring(cap)
    pair = _mix_of([r for r in cap["shots"] if _close(r["result"]["form_pct"], form) and r["result"]["dice"]["d6"] == d6
                    and r["result"]["blast_element"] == element],
                   want, u, usp, lambda r: r["result"]["damage"], lambda r: r["sheet"], lambda r: r["scenario"])
    if pair is None:
        return None
    off, on = pair
    from ddoengine.spells import eldritch, formula
    P = formula._defaults(off["params"])
    scenario = off["scenario"]
    tg = formula._target(scenario)
    r0, r1 = off["result"], on["result"]
    bel, pel = r0["blast_element"], r0["pact_element"]
    bkey = "Physical" if bel == "Pierce" else bel
    save = 1.0 - 0.5 * P["save_chance"]
    main = _Part(None)
    main.element = bel if bel == pel else f"{bel}/{pel}"

    def powered(label: str, raw: float, el: str, scale: float) -> _Part:
        """``raw`` dice of ``el`` with ``scale`` of their Spell Power, critical shots and Wellspring of Power."""
        read = []
        for r in pair:
            sp = _element_table(r["sheet"], "spell_power", el)
            read.append((sp, formula.crit_expect(_element_table(r["sheet"], "spell_crit", el), _element_table(r["sheet"], "spell_crit_damage", el),
                                                 P["spell_crit_form"], tg["p_fort"] if P["crit_applies_to_fort"] else 1.0)))
        (sp0, ce0), (sp1, ce1) = read[0], read[-1]
        piece = _Part(None)
        words = f"{_n4(scale * 100)} % of {el} Spell Power" if scale != 1 else f"{el} Spell Power"
        share = f"{_n4(scale)} x " if scale != 1 else ""
        piece.step(f"{label} with Spell Power", raw * (1 + scale * sp0 / 100.0), f"{_n4(raw)} x (1 + {share}{_n4(sp0)} / 100)", words,
                   "E", (f"spell_power.{el}",))
        plain = piece.value * ce0
        piece.step(f"{label} with critical shots", plain, f"{_n4(piece.value)} x {_n4(ce0)}", "average over normal and critical shots",
                   "D", (f"spell_crit.{el}", f"spell_crit_damage.{el}"))
        boosted = raw * (1 + scale * sp1 / 100.0) * ce1
        if u > 0 and not _close(plain, boosted):
            inside = f"{_n4(raw)} x (1 + {share}{_n4(sp1)} / 100) x {_n4(ce1)}"
            piece.step(f"{label} with Wellspring of Power", (1 - u) * plain + u * boosted,
                       inside if u > 0.9999 else f"(1 - {_n4(u)}) x {_n4(plain)} + {_n4(u)} x {inside}",
                       f"Wellspring of Power is up {_n4(u * 100)} % of the fight", "E")
        piece.factors += [factor("Spell Power", sp0, words, "E"), factor("Average critical multiplier", ce0, f"x {_n4(ce0)}", "D")]
        return piece

    def half(tag: str, dice: float, die: float, el: str, scale: float, got: float, physical: bool, resisted: bool, saved: float):
        """One kind of dice of the shot: what is left of it on the target, or None when it is not the engine's figure ``got``."""
        head = _Part(None)
        head.step(f"{tag} dice", dice * die, f"{_n4(dice)} x {die}", f"{_n4(dice)} dice of average {die}", "E")
        piece = powered(tag, dice * die, el, scale)
        _resisted(piece, f"{tag}: ", tg, physical, resisted, saved, formula.immune_f(tg, el))
        main.steps += head.steps + piece.steps
        main.factors += [factor(f"{tag} dice", dice, f"{_n4(dice)} dice of average {die}", "E")] + [
            factor(f"{f['label']} ({tag.lower()} dice)", f["value"], f["text"], f["evidence"]) for f in piece.factors]
        return piece.value if _close(piece.value, got, 1e-4) else None

    first = half("Blast", r0["dice"]["d8"], 4.5, bkey, form / 100.0, (1 - u) * r0["blast"] + u * r1["blast"], bel == "Pierce",
                 bel in ("Pierce", "Evil"), 1.0)
    second = half("Pact", r0["dice"]["d6"], 3.5, pel, 1.0, (1 - u) * r0["pact"] + u * r1["pact"], False, True, save)
    if first is None or second is None:
        return None
    main.step("Blast and pact dice together", first + second, f"{_n4(first)} + {_n4(second)}", "one shot, before vulnerability and Reaper")
    out = [main]
    for i, rider in enumerate(r0["riders"]):
        value = (1 - u) * rider["damage"] + u * r1["riders"][i]["damage"]
        label = rider["name"].split(" (")[0]
        if label.startswith("Greater Hunger"):
            g = eldritch.rules()["soul_eater"]["greater_hunger_rider"]
            el, raw, words = "Chaos", g["dice"] * (g["sides"] + 1) / 2.0, f"{g['dice']}d{g['sides']}"
        else:
            vals = off["sheet"].get("values", off["sheet"])
            count = float((r0["dice"].get("imbue") if r0["dice"].get("imbue") is not None else vals.get("imbue_dice")) or 0)
            el, raw, words = "Light", count * 3.5, f"{_n4(count)}d6 from your imbue dice"
        head = _Part(label)
        head.step("Average of its dice", raw, _n4(raw), f"{words}, added to each shot", "M")
        piece = powered("Its dice", raw, el, 1.0)
        _resisted(piece, "", tg, False, True, save, formula.immune_f(tg, el))
        if not _close(piece.value, value, 1e-4):
            return None
        rider_part = _Part(label)
        rider_part.element, rider_part.value = el, piece.value
        rider_part.steps = head.steps + [dict(x, label=f"{label}: {x['label'][0].lower()}{x['label'][1:]}") for x in piece.steps]
        rider_part.factors = [factor("Average of its dice", raw, f"{words}, added to each shot", "M")] + piece.factors
        out.append(rider_part)
    for part in out:
        _add_target(part, scenario, P)
    return out


def _blast_cast(row_: dict, cap: dict) -> list | None:
    """The parts of one Eldritch Blast shot of the rotation."""
    eb = cap["model"].get("eb") or {}
    if not eb:
        return None
    out = _blast_parts(cap, eb["form_pct"], eb["dice"]["d6"], eb["damage"], eb["blast_element"])
    if out is None:
        return None
    targets = float(eb.get("targets") or 1)
    _cast_steps(out, "Targets hit by one shot", targets, f"{_n4(targets)} targets")
    return out


def _blast_ability(row_: dict, cap: dict) -> list | None:
    """An ability built on Eldritch Blast: several blasts at its own Spell Power share, sometimes with dice of its own."""
    from ddoengine.spells import formula, rotation
    spec = next((x for x in rotation.EB_SLAS if x[1] == row_["spell"]), None)
    env = cap.get("sla_env")
    if spec is None or env is None:
        return None
    _, _, blasts, form, _, extra, area = spec
    records = [r for r in cap["slas"] if r["form"] == form]
    if not records:
        return None
    r = records[-1]["result"]
    out = _blast_parts(cap, r["form_pct"], r["dice"]["d6"], r["damage"], r["blast_element"])
    if out is None:
        return None
    _cast_steps(out, "Blasts per use", float(blasts), f"{blasts} blasts")
    if extra:
        n, sides, el = extra
        piece = _Part("Extra dice")
        piece.element = el
        sp = _element_table(env["sheet"], "spell_power", el)
        base = n * (sides + 1) / 2.0
        piece.step("Average", base, f"{n} x {(sides + 1) / 2.0}", f"{n}d{sides} {el}", "E")
        piece.step("With Spell Power", base * (1 + sp / 100.0), f"{_n4(base)} x (1 + {_n4(sp)} / 100)", f"{el} Spell Power", "E",
                   (f"spell_power.{el}",))
        tg = formula._target(env["scenario"])
        _resisted(piece, "", tg, False, True, 1.0, formula.immune_f(tg, el))
        _add_target(piece, env["scenario"], env["params"])
        piece.factors += [factor("Average of the dice", base, f"{n}d{sides}", "E"), factor("Spell Power", sp, f"{el} Spell Power", "E")]
        out.append(piece)
    targets = float(env["targets"]) if area else 1.0
    _cast_steps(out, "Targets hit by one use", targets, f"{_n4(targets)} targets")
    return out


def _item_cast(row_: dict, cap: dict) -> list | None:
    """An item effect that fires on spell casts, or a destiny mantle of Eldritch Blast."""
    from ddoengine import itemdamage
    from ddoengine.spells import eldritch, formula
    model = cap["model"]
    name = str(row_["spell"])
    if name.startswith("On-spellcast proc: "):
        pr = next((x for x in model.get("spellcast_procs") or [] if name.endswith(x["buff"]) and _close(x["damage"], row_["damage_per_cast"])), None)
        if pr is None:
            return None
        for env in reversed(cap["cast_procs"]):
            sp = _element_table(env["vals"], "spell_power", pr["scales"]) if pr["scales"] else 0.0
            tg = formula._target(env["scenario"])
            f = _target_factors(env["scenario"], env["params"])
            immune = formula.immune_f(tg, pr["element"])
            if not _close(pr["avg"] * pr.get("crit_f", 1.0) * pr.get("resist_f", 1.0) * (1 + sp / 100.0) * f["glob"] * f["debuff"] * immune, row_["damage_per_cast"]):
                continue
            part = _Part(None)
            part.element = pr["element"]
            row = itemdamage.EFFECTS.get(pr.get("effect"))
            origin, level = ("the game gives no figure; from players or the wiki", row["level"]) if row else ("from the item's description", "E")
            part.step("Average of its dice", pr["avg"], _n4(pr["avg"]), origin, level)
            part.factors.append(factor("Average of its dice", pr["avg"], origin, level))
            if pr["scales"]:
                part.factors.append(factor("Spell Power", sp, f"{_n4(sp)} {pr['scales']} Spell Power", "E"))
                part.step("With Spell Power", pr["avg"] * (1 + sp / 100.0), f"{_n4(pr['avg'])} x (1 + {_n4(sp)} / 100)",
                          f"{pr['scales']} Spell Power", "E", (f"spell_power.{pr['scales']}",))
            if pr.get("crits"):
                part.times("Average critical multiplier", pr["crit_f"])
                part.times("The target's MRR", pr["resist_f"])
            part.times("The target is immune to this damage", immune)
            _add_target(part, env["scenario"], env["params"])
            return [part]
        return None
    if name.startswith("EB mantle: "):
        m = next((x for x in model.get("mantles") or [] if name.endswith(x["name"])), None)
        env = cap.get("mantle_env")
        if m is None or env is None:
            return None
        sheet, P, scenario, el = env["sheet"], env["params"], env["scenario"], m["element"]
        vals = sheet.get("values", sheet)
        entry = next((x for x in eldritch.rules()["eb_mantles"]["entries"] if x["name"] == m["name"]), None)
        if entry is None:
            return None
        level = float(vals.get("level") or getattr(env["build"], "level", 36) or 36) if entry["per"] == "character level" else float(env["cl"])
        count, sides, flat = entry["dice"]
        dice = level * ((sides + 1) / 2.0 * count + flat)
        tg = formula._target(scenario)
        sp = _element_table(sheet, "spell_power", el)
        ce = formula.crit_expect(_element_table(sheet, "spell_crit", el), _element_table(sheet, "spell_crit_damage", el),
                                 P["spell_crit_form"], tg["p_fort"] if P["crit_applies_to_fort"] else 1.0)
        part = _Part(None)
        part.element = el
        part.step("Average of its dice", dice, f"{_n4(level)} x ({count} x {(sides + 1) / 2.0} + {flat})",
                  f"{count}d{sides}+{flat} per {entry['per']}", "E")
        part.step("With Spell Power", dice * (1 + sp / 100.0), f"{_n4(dice)} x (1 + {_n4(sp)} / 100)", f"{el} Spell Power", "E",
                  (f"spell_power.{el}",))
        part.times("Average critical multiplier", ce)
        _resisted(part, "", tg, False, True, 1.0, formula.immune_f(tg, el))
        _add_target(part, scenario, P)
        part.factors = [factor("Average of its dice", dice, "dice by level", "E"), factor("Spell Power", sp, f"{el} Spell Power", "E"),
                        factor("Average critical multiplier", ce, f"x {_n4(ce)}", "D")]
        return [part]
    return None


def cast_parts(row_: dict, cap: dict | None) -> list | None:
    """The named parts of one cast (or trigger) of a row of the rotation, adding up to its ``damage_per_cast``; None when they cannot
    be rebuilt to 0.5 %."""
    if cap is None:
        return None
    via, name = str(row_.get("via")), str(row_["spell"])
    if via == "weapon":
        return None                                   # priced by the weapon model, not by a spell formula
    if via == "eb" and name == "Eldritch Blast":
        parts = _blast_cast(row_, cap)
    elif via == "proc" and name.startswith("Tree proc: "):
        parts = _proc_cast(row_, cap)
    elif via == "proc" or name.startswith("EB mantle: "):
        parts = _item_cast(row_, cap)
    else:
        parts = _option_cast(row_, cap) or _blast_ability(row_, cap)
    if not parts or not _close(sum(p.value for p in parts), row_["damage_per_cast"], 0.005):
        return None
    return parts


#: name of the plain swings in the rotation of a build that also fights with its weapon (``damage.hybrid``)
SWINGS = "Weapon swings"


#: below this share of the damage, here and in the long fight, the weapon is not worth a line
MIN_MIX = 0.005
#: from this length on, the fight asked for is itself the long one: its own share is enough
LONG_FIGHT_S = 180.0


def mix_of(ev: dict) -> dict | None:
    """How a build that casts and swings shares its damage, None for any other: ``{weapon_share, long_weapon_share, spells_only}``."""
    m = (ev.get("details") or {}).get("weapon_mix")
    fight_s = float((((ev.get("details") or {}).get("spell_model")) or {}).get("duration") or 0.0)
    if not m or max(m["weapon_share"], m["long_share"] or 0.0) < MIN_MIX:
        return None
    return {"weapon_share": _f(m["weapon_share"]), "long_weapon_share": None if m["long_share"] is None or fight_s >= LONG_FIGHT_S else _f(m["long_share"]),
            "spells_only": _f(m["spells_only_dps"] or 0)}


def _per_minute(s: dict, duration: float) -> float:
    """Casts per minute, or triggers per minute for an effect that is not cast."""
    if s.get("casts"):
        return s["casts"] * 60.0 / duration
    per = s.get("damage_per_cast") or 0
    return s["dps"] * 60.0 / per if per else 0.0


def _swing_rows(s: dict, trace: dict) -> list:
    """The swings of a build that also casts: the rows of its weapon alone (hits, sneak attack, imbue, on-hit effects), for the time it swings."""
    side = trace["weapon_side"]
    share = s["dps"] / side["ev"]["dps_total"]
    out = rows_of(side["ev"], side["trace"])
    for r in out:
        r["value"] = _f(r["value"] * share)
        if r.get("per_min"):
            r["per_min"] = _f(r["per_min"] * share)
    return out


#: Rows a swing adds to its main hand (start of their id), in the words of the hand calculation.
_BROUGHT = (("off_hand", "off-hand hits"), ("shield_bash", "shield bash"), ("sneak", "sneak attack"), ("imbue", "imbue"), ("proc", "on-hit effects"),
            ("area", "hits on the targets around"))


def _swing_chain(s: dict, trace: dict, duration: float) -> list:
    """The hand calculation of those swings: the main hand as for a melee build, what else a swing brings, then the time spent swinging."""
    side = trace["weapon_side"]
    steps, full = _weapon_chain(side["ev"], side["trace"]), side["ev"]["dps_total"]
    if len(steps) < 2:
        return []
    main, slots = steps[-1]["value"], duration / side["swing_s"]
    steps[-1] = dict(steps[-1], label="Main hand damage per second, swinging all the time")
    ids = [r["id"] for r in rows_of(side["ev"], side["trace"])]
    names = ", ".join(words for start, words in _BROUGHT if any(i.startswith(start) for i in ids)) or "its smaller sources"
    steps.append(_step("With what else a swing brings", full, f"{_n(main, 3)} + {_n(full - main, 3)}; {names}", "D"))
    steps.append(_step("Weapon swings: damage per second", s["dps"], f"{_n(full, 3)} x {_n4(s['casts'])} / {_n4(slots)}; {_n4(s['casts'])} attacks between the "
                       f"casts, out of {_n4(slots)} in {_n4(duration)} s of swinging only", "D"))
    return steps


def _spell_rows(ev: dict, trace: dict, cap: dict | None = None) -> list:
    model = (ev.get("details") or {}).get("spell_model") or {}
    out = []
    duration = float(model.get("duration") or 60.0)
    for i, s in enumerate(sorted(model.get("per_spell") or [], key=lambda s: -s["dps"])):
        if str(s.get("via")) == "weapon":             # a build that swings between its casts
            if s["spell"] == SWINGS:
                out += _swing_rows(s, trace)
                continue
            out.append(row(f"spell{i}", s["spell"], "ability", "abilities", s["dps"], per_min=_f(_per_minute(s, duration)), per_use=_f(s["damage_per_cast"]), cooldown_s=_f(s.get("cooldown_s") or 0), evidence="D",
                           note=texts.say("between_casts", "Used between the casts, when it is worth more than a spell for the same time.")))
            continue
        parts = cast_parts(s, cap)
        chance, mult = None, None
        notes = [", ".join(s["metas"])] if s.get("metas") else []
        if str(s.get("via")) not in ("class", "proc", "eb"):
            notes.append("spell-like ability or granted spell")
        if str(s.get("via")) == "proc":
            notes.append("fires by itself when you cast")
        name = str(s["spell"]).replace("Tree proc: ", "")
        if any(r["name"] == name for r in out):          # the rotation casts the same spell a second way
            name += f" ({', '.join(s['metas']) if s.get('metas') else 'without metamagic'})"
        per_min = _f(_per_minute(s, duration))
        own = [p for p in parts or [] if not p.name]
        extras: dict = {}
        for p in parts or []:
            if p.name:
                extras.setdefault(p.name, []).append(p)
        element, factors = "", []
        if own:
            top = max(own, key=lambda p: p.value)
            element = "/".join(dict.fromkeys(p.element for p in own if p.element))
            factors = list(top.factors)
            if len(own) > 1:
                factors.append(factor(f"Share of the {top.element} damage in this spell", top.value / sum(p.value for p in own),
                                      "the factors above are those of this damage type"))
            el = top.element.split("/")[0]
            crit = (trace["vals"].get("spell_crit") or {})
            if el in crit:
                chance = _f(crit[el] / 100.0)
                if trace["params"].get("spell_crit_form") == "v2":
                    mult = _f(2 + ((trace["vals"].get("spell_crit_damage") or {}).get(el) or 0) / 100.0)
        value = s["dps"]
        added = []
        for k, (extra, group) in enumerate(extras.items()):
            per_use = sum(p.value for p in group)
            share = per_use / s["damage_per_cast"] if s["damage_per_cast"] else 0.0
            value -= s["dps"] * share
            added.append(row(f"spell{i}x{k}", f"{extra} on {name}", "spell", "spells", s["dps"] * share, per_min=per_min,
                             per_use=_f(per_use), element=max(group, key=lambda p: p.value).element, evidence="D",
                             note=texts.say("added_to_uses", f"Added to each use of {name}."), factors=list(max(group, key=lambda p: p.value).factors)))
        out.append(row(f"spell{i}", name, "spell", "spells", value, per_min=per_min,
                       per_use=_f(sum(p.value for p in own) if own else s["damage_per_cast"]), crit_chance=chance, crit_mult=mult,
                       cooldown_s=_f(s.get("cooldown_s") or 0), element=element, evidence="D", note=texts.say("spell_details", "; ".join(notes)) if notes else "", factors=factors))
        out += added
    rest = ev["terms"]["spell"] - sum(r["value"] for r in out)
    if abs(rest) > max(0.5, ev["terms"]["spell"] * 1e-4):
        out.append(row("spell_rest", "Other spell damage", "spell", "spells", rest))
    return out


def rows_of(ev: dict, trace: dict, cap: dict | None = None) -> list:
    """Every damage row of one evaluation; their values add up to ``dps_total``."""
    extras = ev.get("extras") or {}
    rows = _weapon_rows(ev, trace) + _sneak_rows(ev, trace) + _proc_rows(ev, extras) + _ability_rows(ev, extras) + _spell_rows(ev, trace, cap)
    auto = ev["terms"]["auto"]
    if auto < 0 and not any(r["_group"] == "auto" for r in rows):
        # no weapon hits, so what abilities displace can exceed them: one row for both
        into = next((r for r in rows if r["id"] == "displaced"), None)
        if into is None:
            rows.append(row("displaced", "Auto attacks replaced by abilities", "displaced", "abilities", auto))
        else:
            into["value"] = _f(into["value"] + auto)
    for i, a in enumerate(extras.get("aoe") or []):
        name = "On-hit effects on other targets" if "proc" in a["name"].lower() else "Weapon hits on other targets"
        rows.append(row(f"area{i}", name, "weapon" if "Weapon" in name else "proc", "area", a["dps"]))
    rest = ev["dps_total"] - sum(r["value"] for r in rows)
    if abs(rest) > max(0.001 * ev["dps_total"], 0.5):
        rows.append(row("rest", "Other damage", "ability", "abilities", rest))
    return rows


def _step(label: str, value, text: str, evidence: str, stats: tuple = ()) -> dict:
    return {"label": label, "value": _f(value), "text": text, "evidence": evidence, "stats": list(stats)}


def _n(x, digits: int = 2) -> str:
    return texts.number(round(float(x), digits), digits)


def _swing_text(w: dict) -> str:
    """The average swing as a calculation over the twenty faces of the attack roll, then what the faces are."""
    main = w["main"]
    faces = min(max(main["F"], 0.0), 19.0)
    top, other, normal = min(2.0, faces), max(0.0, faces - 2.0), 19.0 - faces
    if w.get("n_nt_hit") is not None:           # the target has an Armor Class: some faces miss
        normal = min(max(w["n_nt_hit"], 0.0), normal)
    hit = _n(w["scaled"], 3)
    crit = f"{hit} + {_n(w['seeker'])}"
    if main.get("cb") is not None:              # the weapon prints its own flat bonus for criticals
        die = main["n"] * (main["s"] + 1) / 2 + main.get("bd", 0.0)
        crit = _n((die * main["w"] + main["cb"]) * (1 + w["power"] / 100) * (1 + w["pct_phys"] / 100) + w["seeker"], 3)
    p = min(max(w["p_crit"], 0.0), 1.0)
    terms = [f"{_n(normal)} x {hit}"]
    notes = [f"{_n(normal)} faces of 20 hit without a threat"]
    for count, mult, name in ((other, main["mult"], "other threat faces"), (top, main["m1920"], "threat faces on 19 and 20")):
        if count:
            terms.append(f"{_n(count)} x ({_n(p, 4)} x ({crit}) x {_n(mult)} + {_n(1 - p, 4)} x {hit})")
            notes.append(f"{_n(count)} {name} at x{_n(mult)}")
    return (f"({' + '.join(terms)}) / 20; {', '.join(notes)}, a natural 1 misses; {_n(p * 100)} % of threats deal the critical, "
            f"with Seeker +{_n(w['seeker'])}")


def _weapon_chain(ev: dict, trace: dict) -> list:
    """The main hand, step by step."""
    w = trace.get("weapon")
    if not w:
        return []
    main, melee = w["main"], w["melee"]
    if not main["w"]:
        return [_step("No weapon is worn", 0, "weapon hits are counted as zero", "D")]
    die = main["n"] * (main["s"] + 1) / 2 + main.get("bd", 0.0)
    base = die * main["w"] + main["bonus"]
    power_name, power_key = ("Melee Power", "melee_power") if melee else ("Ranged Power", "ranged_power")
    ds_name, ds_key = ("Doublestrike", "doublestrike") if melee else ("Doubleshot", "doubleshot")
    dice = f"{main['n']:g}d{main['s']:g}" + (f"+{_n(main['bd'])}" if main.get("bd") else "")
    total = f"; {_n(main['bd'])} and {_n(main['bonus'])} make the weapon damage bonus of {_n(main['bd'] + main['bonus'])}" \
        if main.get("bd") else ""
    pct = f" x (1 + {_n(w['pct_phys'])} / 100)" if w["pct_phys"] else ""
    steps = [
        _step("Weapon damage before power", base, f"({dice}, average {_n(die)}) x {_n(main['w'])} + {_n(main['bonus'])}{total}", "E",
              ("weapon_dice", "damage_bonus")),
        _step(f"Normal hit with {power_name}", w["scaled"], f"{_n(base)} x (1 + {_n(w['power'])} / 100){pct}{_focus_note(trace, power_key)}",
              "E", (power_key,)),
        _step("Average swing, criticals included", w["hit"], _swing_text(w), "M",
              ("crit_faces", "crit_mult", "crit_mult_19_20", "seeker", "fort_bypass")),
        _step("Attacks per minute", w["apm"], f"{_n(w['apm_base'])} x (1 + {_n((w['apm'] / w['apm_base'] - 1) * 100 if w['apm_base'] else 0)}"
              " / 100); the second figure is your attack speed bonus", "E" if melee else "D", ("alacrity",)),
        _step(f"Hits per minute with {ds_name}", w["hits_min"], f"{_n(w['apm'])} x (1 + {_n(w['doublestrike'] * 100)} / 100)"
              + (f" x {_n(w['shots'])}; {_n(w['shots'])} is the shots per attack" if w["shots"] != 1 else ""), "M", (ds_key,)),
    ]
    dps = w["hits_min"] * w["hit"] * w["k_weapon"] * w["cycle"] / 60.0
    named = _target_named(trace) + ([("attack combo", w["cycle"])] if w["cycle"] != 1 else [])
    text = " x ".join([_n(w["hits_min"], 3), _n(w["hit"], 3)] + [_n(v, 4) for _, v in named]) + " / 60"
    if named:
        text += "; " + ", ".join(f"{_n(v, 4)} is the {label}" for label, v in named)
    steps.append(_step("Main hand damage per second", dps, text, "M"))
    return steps


def _spell_chain(ev: dict, trace: dict, cap: dict | None = None) -> list:
    """The first row of the rotation, step by step, down to its damage per second: the spell, then each thing added to it."""
    model = (ev.get("details") or {}).get("spell_model") or {}
    spells = sorted(model.get("per_spell") or [], key=lambda s: -s["dps"])
    if not spells:
        return []
    s = spells[0]
    if s["spell"] == SWINGS:
        return _swing_chain(s, trace, float(model.get("duration") or 60.0))
    name = str(s["spell"]).replace("Tree proc: ", "")
    duration = float(model.get("duration") or 60.0)
    unit = {"proc": "trigger", "weapon": "use"}.get(str(s.get("via")), "cast")
    times = (f"{_n4(s['casts'])} {unit}s" if s.get("casts") else
             f"{_n4(_per_minute(s, duration) * duration / 60.0)} triggers")
    parts = cast_parts(s, cap)
    if parts is None:
        return [_step(f"{name}: damage per {unit}", s["damage_per_cast"], f"{_n4(s['damage_per_cast'])}; as the {'weapon' if s.get('via') == 'weapon' else 'spell'} model counts it, "
                      "without the detail of its factors", "D"),
                _step(f"{name}: damage per second", s["dps"], f"{_n4(s['damage_per_cast'])} x {_per_second(s, duration)}; {times} in "
                      f"{_n4(duration)} s", "D")]
    out = []
    for p in parts:
        out += p.steps
    if len(parts) > 1:
        names = texts.joined(dict.fromkeys(p.name or f"{name}" + (f" ({p.element})" if p.element else "") for p in parts))
        out.append(_step(f"{name}: damage per {unit}, everything added", s["damage_per_cast"],
                         f"{' + '.join(_n4(p.value) for p in parts)}; {names}", "D"))
    out.append(_step(f"{name}: damage per second", s["dps"], f"{_n4(s['damage_per_cast'])} x {_per_second(s, duration)}; {times} in "
                     f"{_n4(duration)} s", "D"))
    return out


def _per_second(s: dict, duration: float) -> str:
    """'42 / 60': uses in the window over its length."""
    return f"{_n4(s['casts'] or _per_minute(s, duration) * duration / 60.0)} / {_n4(duration)}"


#: Names of the unsettled rules of the spell model that ``texts.driver_label`` has no words for.
_AXES = {
    "eb_rate_hi": "How fast Eldritch Blast fires", "eb_rate_hi_imbue": "How fast Eldritch Blast fires, with your imbue dice added to it",
    "target_mrr_hi": "The target's Magical Resistance Rating", "no_spiritual_retribution": "Whether your imbue dice add to Eldritch Blast",
    "debuff_lo": "Strength of the weakening effects on the target", "debuff_hi": "Strength of the weakening effects on the target",
    "fort_off": "Whether spell crits pay Fortification", "crit_form_v2": "How spell critical damage stacks (usual reading)",
    "sp_regen_lo": "Spell point regeneration", "sp_regen_hi": "Spell point regeneration", "known_spells": "Which spells are counted",
    "attune_chance_lo": "How often Attune the Arcane fires", "unsourced_cooldown_hi": "Spell cooldowns that no source gives",
    "inevitable_refresh": "Whether Inevitable stacks with itself", "no_weapon": "Casting only, without weapon hits between the spells",
}


def _driver_label(name: str, unnamed: dict) -> str:
    """The words of one axis; an axis with no words keeps a line of its own (``unnamed`` numbers them)."""
    if name in _AXES:
        return _AXES[name]
    label = texts.driver_label(name)
    if name in texts.DRIVERS:
        return label
    if name.startswith("alacrity_"):
        return f"{label}: {texts.humanise(name[len('alacrity_'):])}"
    return f"{label} ({unnamed.setdefault(name, len(unnamed) + 1)})"


def drivers_of(ev: dict) -> list:
    """The unsettled rules that move the figure, each with the figure it would give."""
    iv = ev.get("interval") or {}
    d = iv.get("drivers")
    out: dict = {}
    unnamed: dict = {}
    total = ev["dps_total"]
    if isinstance(d, dict):
        for name, v in d.items():
            out[_driver_label(name, unnamed)] = (v["lo"], v["hi"])
    else:
        rest = total - float(((ev.get("details") or {}).get("spell_model") or {}).get("dps") or total)
        for name, v in (iv.get("axes") or {}).items():
            if isinstance(v, dict) and v.get("dps") is not None:
                value = rest + v["dps"]
                label = _driver_label(name, unnamed)
                lo, hi = out.get(label, (total, total))
                out[label] = (min(lo, value), max(hi, value))
        for name, v in (iv.get("unsourced_driver_values") or {}).items():
            out[_driver_label(name, unnamed)] = (v["lo"], v["hi"])
    rows = [{"label": k, "lo": _f(min(lo, total)), "hi": _f(max(hi, total)), "note": ""} for k, (lo, hi) in out.items()]
    rows = [r for r in rows if r["hi"] - r["lo"] > max(total * 0.001, 0.5)]
    rows.sort(key=lambda r: r["lo"] - r["hi"])
    return rows[:8]


def range_of(ev: dict) -> tuple:
    """(low, high) of the figure; the figure itself when the model gives no range."""
    iv = ev.get("interval") or {}
    total = ev["dps_total"]
    return _f(min(iv.get("lo", total), total)), _f(max(iv.get("hi", total), total))


def ability_key(name) -> str:
    """An ability's name for comparison: without its tree prefix, case and underscores."""
    return str(name or "").split(": ")[-1].replace("_", " ").strip().casefold()


def proc_reason(p: dict) -> tuple:
    """``(code, sentence)`` of why an on-hit effect of the engine's lists is left out: the one reading of every view."""
    why = str(p.get("reason") or "")
    if why == "imbue":
        return "imbue", ""
    if why == "spell-only trigger":
        return "spell_trigger", "It fires on spells, which this build's figure does not cast."
    if why.endswith("attacks only"):
        return "other_attack", "It works with another kind of attack than yours."
    if why.startswith("one set of stacks"):
        return "already_counted", "Already counted: another item gives the same effect, and a second one adds no damage."
    if why.startswith(("needs ", "stance not active", "requires ", "only ")):
        return "condition_not_met", "Not active in this fight: its condition is not met."
    return "no_damage_figure", "Not counted: the model has no figure for its damage."


def _has_imbue_figure(name) -> bool:
    """True when the damage model can price the imbue called ``name``."""
    from ddoengine.damage import weapons
    return any(ability_key(n) == ability_key(name) for r in weapons.imbue_table() for n in (r["item"], *(r.get("alt_items") or ())))


def not_counted_of(ev: dict, item_lines: list, rows: list = (), stances_on=()) -> list:
    """What the figure leaves out: effects without an amount, abilities the model cannot price, and fixed limits of the model. What has
    its own damage row, or is a stance that is on, is not left out."""
    extras = ev.get("extras") or {}
    out, seen = [], set()

    imbue_names = [r["name"].removeprefix("Imbue: ") for r in rows if r["kind"] == "imbue"]
    shown = {r["name"].removeprefix("Imbue: ") for r in rows}

    def add(name, where, code, reason):
        if name and (name, where) not in seen and not {name, where} & shown:
            seen.add((name, where))
            out.append({"name": name, "where": where, "reason": reason, "code": code})

    procs = extras.get("procs") or {}
    active = ({ability_key(n) for n in imbue_names} if (ev.get("terms") or {}).get("imbue") else set())
    for p in list(procs.get("unquantified") or []) + list(procs.get("excluded") or []):
        if not isinstance(p, dict):
            continue
        code, reason = proc_reason(p)
        if code == "imbue" and ability_key(p.get("name")) in active:
            continue                                  # it has its own damage row
        if code == "imbue":
            code, reason = (("one_imbue", "Not counted: one imbue is active at a time, and another one is counted.") if active else
                            ("imbue_off", "Not counted: it is not switched on.") if _has_imbue_figure(p.get("name")) else
                            ("no_damage_figure", "Not counted: the model has no figure for its damage."))
        elif code not in ("condition_not_met", "spell_trigger", "other_attack", "already_counted"):
            code, reason = "no_damage_figure", "Not counted: the model has no figure for its damage."
        kind, where = texts.source_name(str(p.get("source") or ""))
        where = where.split(" [")[0]
        name = texts.humanise(p.get("name"))
        add(name, kind if where == name else where, code, reason)
    from ddoengine.damage import weapons
    counted = {ability_key(n) for n in imbue_names}
    on = {ability_key(n) for n in stances_on} | {ability_key(n) for r in weapons.imbue_table() if {ability_key(r["id"]), ability_key(r["item"])} & counted
                                                 for n in (r["item"], *(r.get("alt_items") or ()))}
    for a in (extras.get("actives") or {}).get("unpriced") or []:
        if ability_key(str(a.get("id") or "").split("/")[-1]) in on:
            continue                                  # a stance that is on: what it gives is in the figures
        add(str(a.get("id") or "").split("/")[-1], "ability", "no_ability_figure", "Not counted: the model has no figure for this ability.")
    for name, where in item_lines:
        add(name, where, "no_effect_figure", "Not counted: the model has no figure for this effect.")
    if (ev.get("details") or {}).get("spell_model"):
        add("Summoned creatures", "spells", "summons", "Their damage is not counted.")
        add("Cantrips", "spells", "cantrips", "The game data gives no damage for them.")
    add("Potions, clickies and party buffs", "conditions", "only_the_file", "Only what the build file holds is counted.")
    return out[:80]


def refuse_fallback(ev: dict) -> None:
    """Raise when the engine could not price the spell rotation and fell back on a one-filler stand-in: that figure is not shown."""
    if any("spells.py unavailable" in str(a) for a in ev.get("assumptions") or []):
        raise ServiceError("data_error", "the spell damage of this build could not be computed in these conditions, so no figure is shown",
                           "set the number of targets back to 1, or report this build")


def damage(ev: dict, trace: dict, item_lines: list, build=None, wider: tuple | None = None, stances_on=()) -> dict:
    """The ``damage`` block of the answer. ``build``: the priced build, needed to open the casts of a caster into their factors.
    ``wider``: ``state.full_range`` of the run, the range of the figure; without it the damage model's own envelope is given."""
    refuse_fallback(ev)
    cap = capture(ev, trace, build)
    rows = rows_of(ev, trace, cap)
    total = ev["dps_total"]
    for r in rows:
        r["share"] = _f(r["value"] / total) if total else 0.0
        r["note_code"] = getattr(r["note"], "code", "")
    groups = [{"key": k, "label": label, "value": _f(sum(r["value"] for r in rows if r["_group"] == k))} for k, label in GROUP_LABELS]
    groups = [g for g, (k, _) in zip(groups, GROUP_LABELS) if any(r["_group"] == k for r in rows)]
    for r in rows:
        del r["_group"]
        r["name"] = readable(r["name"])
    lo, hi = range_of(ev)
    drivers = drivers_of(ev)
    if wider:
        lo, hi = _f(wider[0]), _f(wider[1])
        extra = [{"label": label, "lo": _f(a), "hi": _f(b), "note": ""} for label, a, b in wider[2] if b - a > max(total * 0.001, 0.5)]
        drivers = sorted(drivers[:8 - len(extra)] + extra, key=lambda r: r["lo"] - r["hi"])
    spell = (ev.get("details") or {}).get("spell_model")
    mix = mix_of(ev)
    return {**({"mix": mix} if mix else {}), "total": {"value": r6(total), "lo": lo, "hi": hi, "evidence": "D"}, "groups": groups, "rows": rows,
            "chain": _spell_chain(ev, trace, cap) if spell else _weapon_chain(ev, trace), "drivers": drivers,
            "not_counted": not_counted_of(ev, item_lines, rows, stances_on)}
