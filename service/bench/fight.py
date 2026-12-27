"""View "fight": how the damage of the state goes over time, how long named monsters live, what the abilities and on-hit effects do,
what is not priced, and, for a caster, spell points and control spells.

The fights are those of ``ddoengine.timeline`` (the same terms as the Estimated DPS, drawn hit by hit), on the sheet and the scenario
that view "state" prices. Control spells come from ``spells.control_axis``, the sensitivity axes from the damage result. No engine
figure is changed; the only figures made here are means, spreads and kill times of those fights."""
from __future__ import annotations

import json
from pathlib import Path

from ..errors import ServiceError
from . import damageview, exportview, state, texts

SCHEMA = 1
BURSTS = (15, 30, 60, 180)
SHORT_S, LONG_S = 60.0, 180.0
STEP_S = 5
#: Repeated fights: as many as keep the drawn events near ``EVENT_BUDGET``, within these bounds (the answer says how many were run).
MIN_FIGHTS, MAX_FIGHTS, EVENT_BUDGET = 20, 50, 40_000
#: Above this gap between the drawn fights and the Estimated DPS, the answer says so.
FAR = 0.1
#: Seconds after which a kill time is no longer given.
TOO_LONG_S = 3600.0
_EFFECTS = {"instakill": "Kills outright", "low_hd_death": "Kills only very weak creatures", "stun": "Stun", "daze": "Daze",
            "hold": "Hold", "dominate": "Domination", "dance": "Forced dance", "blind": "Blindness", "slow": "Slow",
            "knockdown": "Knockdown"}


def _r(x, digits: int = 1) -> float:
    return round(float(x), digits)


def _priced_inputs(run: state.Run, cond: dict) -> tuple:
    """``(sheet, scenario, params)`` that view "state" handed to the damage model for this run."""
    from ddoengine import damage
    sheet, sc = run.sheet, run.scenario
    hidden = set(run.on) | {k for k, v in cond["toggles"].items() if not v}
    if hidden:
        rows = [r for r in sheet["values"].get("stances_available") or [] if r["name"] not in hidden]
        sheet = dict(sheet, values=dict(sheet["values"], stances_available=rows))
    params = {"n_targets": max(1, int(sc.get("n_targets") or 1))}
    if "Weapon1" in run.removed:
        sc = dict(sc, missing_weapon="zero")
    if "Weapon2" in run.removed and damage.ENGINES[run.engine]["style"] == "twf":
        params["offhand_chance"] = 0.0
    return sheet, sc, params


def _fights(run: state.Run, cond: dict) -> tuple:
    """``(short fights, long fights, long model)``: event lists of repeated fights of one minute and of three minutes."""
    from ddoengine import timeline
    from ddoengine.damage import spell_models
    sheet, sc, params = _priced_inputs(run, cond)
    if run.trace["spec"]["kind"] == "caster":       # the fights read no sensitivity axis: the engine need not price them again
        params["spells_params"] = {spell_models.NO_INTERVAL_KEY: True}
    models = [timeline.prepare(sheet, run.engine, sc, build=run.build, params=params, duration=d) for d in (SHORT_S, LONG_S)]

    def one(model, duration: float, seed: int) -> list:
        return timeline.simulate(sheet, run.engine, sc, seed=seed, duration=duration, model=model).events

    short, long = [one(models[0], SHORT_S, 0)], [one(models[1], LONG_S, 0)]
    n = max(MIN_FIGHTS, min(MAX_FIGHTS, EVENT_BUDGET // max(1, len(short[0]) + len(long[0]))))
    for seed in range(1, n):
        short.append(one(models[0], SHORT_S, seed))
        long.append(one(models[1], LONG_S, seed))
    return short, long, models[1]


def _burst(short: list, long: list) -> list:
    from ddoengine import timeline
    out = []
    for seconds in BURSTS:
        runs = long if seconds > SHORT_S else short
        means = [sum(a for t, _k, a, _s in events if t < seconds) / seconds for events in runs]
        out.append({"seconds": seconds, "dps": _r(sum(means) / len(means)), "p10": _r(timeline._pct(means, 0.10)),
                    "p90": _r(timeline._pct(means, 0.90))})
    return out


def _over_time(long: list) -> list:
    bins = [0.0] * int(LONG_S // STEP_S)
    for events in long:
        for t, _k, a, _s in events:
            if t < LONG_S:
                bins[int(t // STEP_S)] += a
    return [{"t": (i + 1) * STEP_S, "dps": _r(v / STEP_S / len(long))} for i, v in enumerate(bins)]


def _targets(build) -> list:
    """``[(hit points, label)]`` of the monsters and named targets of the model that fit the build's level."""
    from ddoengine import monsters
    level = max(monsters.MIN_LEVEL, min(monsters.MAX_LEVEL, int(build.level or 1)))
    mob = monsters.monster_at(level, "elite")
    kind = "Legendary Elite" if level >= 30 else "Epic Elite" if level >= 20 else "Elite"
    out = [(mob["hp"], f"{kind} monster of level {level}"), (mob["pack_hp"], f"{mob['n_pack']} such monsters, one after another"),
           (mob["boss_hp"], f"Quest boss of level {level}")]
    if level >= 30:
        folder = Path(__file__).resolve().parent.parent.parent / "data" / "targets"
        for name, label in (("legendary_raid_boss", "Legendary raid boss"), ("experiment_y", "Named boss (Experiment Y)"),
                            ("ettin_test", "Ettin"), ("horde_giant", "Named giant")):
            try:
                hp = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))["fields"]["hp"]["value"]
            except (OSError, ValueError, KeyError):
                continue
            if hp:
                out.append((float(hp), label))
    return sorted(out, key=lambda x: x[0])


def _kill_time(short: list, long: list, rate: float, hp: float) -> float | None:
    """Seconds one fight takes to deal ``hp``: inside the one-minute fight, else the three-minute one, else at the sustained rate."""
    from ddoengine import timeline
    at = timeline._kill(short, hp)
    if at is None:
        at = timeline._kill(long, hp)
    if at is None:
        rest = hp - sum(a for _t, _k, a, _s in long)
        at = LONG_S + rest / rate if rate > 0 else None
    return at


def _time_to_kill(run: state.Run, short: list, long: list, model, damage_range: tuple) -> list:
    """Median kill time of the repeated fights; ``lo`` / ``hi`` add the range of the Estimated DPS to the spread between fights."""
    from ddoengine import timeline
    total, lo_dps, hi_dps = damage_range
    rate = model.sustained_dps or model.closed_form
    out = []
    for hp, label in _targets(run.build):
        times = [_kill_time(a, b, rate, hp) for a, b in zip(short, long)]
        row = {"hp": round(hp), "label": label, "seconds": None, "lo": None, "hi": None}
        if total > 0 and all(t is not None for t in times):
            mid = timeline._pct(times, 0.5)
            if mid <= TOO_LONG_S:
                row.update(seconds=_r(mid), lo=_r(timeline._pct(times, 0.10) * total / hi_dps if hi_dps else mid),
                           hi=_r(timeline._pct(times, 0.90) * total / lo_dps if lo_dps else mid))
        out.append(row)
    return out


def _ability(name: str, uses, cooldown, per_use, share, evidence: str, said: list) -> dict:
    return {"name": name, "uses_per_min": None if uses is None else _r(uses, 2), "cooldown_s": None if not cooldown else _r(cooldown, 2),
            "per_use": None if per_use is None else _r(per_use), "share": _r(share, 4),
            "evidence": evidence if evidence in ("E", "M", "C", "D") else "D", "note": " ".join(said), "note_codes": texts.codes(said)}


def _weapon_abilities(ev: dict, total: float) -> list:
    act = (ev.get("extras") or {}).get("actives") or {}
    view = (act.get("view") or {}).get("abilities") or {}
    out, seen = [], set()
    for ident, a in view.items():
        seen.add(ident)
        dps = (a.get("dps_gross") or 0) + (a.get("dps_from_buff") or 0)
        notes = []
        if a.get("passive") and not a.get("uses_per_min"):
            notes.append(texts.say("always_on", "Always on while you fight: counted as a lasting effect.") if dps else
                         texts.say("inside_another", "Counted inside another effect of the same kind, or adds nothing here."))
        elif not dps:
            notes.append(texts.say("no_gain", "Not counted: using it gives no more than the attacks it would replace."))
        elif a.get("dps_from_buff"):
            notes.append(texts.say("share_includes_boost", "The share includes what its boost adds to your attacks."))
        if a.get("cooldown_assumed"):
            notes.append(texts.say("cooldown_assumed", "Cooldown assumed."))
        out.append(_ability(str(a.get("name") or ident.split("/")[-1]), a.get("uses_per_min") or 0, a.get("cooldown_s"),
                            a.get("dmg_per_use") or None, dps / total if total else 0, a.get("level"), notes))
    unpriced = {str(x.get("id")) for x in act.get("unpriced") or []}
    counted = {(i.split("/")[0], i.split("/")[-1]) for i in seen if i.count("/") > 1}
    for x in act.get("owned") or []:
        ident = str(x.get("id"))
        if ident in seen or (ident.count("/") > 1 and (ident.split("/")[0], ident.split("/")[-1]) in counted):
            continue                                  # the same selection under a second name of the tree: already counted
        why = (texts.say("no_ability_figure", "Not counted: the model has no figure for this ability.") if ident in unpriced else
               texts.say("not_used", "Not counted: the model does not use it in this fight."))
        out.append(_ability(ident.split("/")[-1], None, None, None, 0, "D", [why]))
    out.sort(key=lambda r: (-r["share"], r["name"]))
    return out


def _cast_rows(model: dict, total: float, procs: bool) -> list:
    """``(row, per minute)`` of the spell rotation: the effects that fire by themselves, or the spells that are cast."""
    duration = float(model.get("duration") or SHORT_S)
    return [(s, damageview._per_minute(s, duration)) for s in sorted(model.get("per_spell") or [], key=lambda s: -s["dps"])
            if (str(s.get("via")) == "proc") == procs]


def _spell_abilities(model: dict, total: float) -> list:
    out, cast = [], set()
    for s, per_min in _cast_rows(model, total, False):
        cast.add(str(s["spell"]))
        if str(s.get("via")) == "weapon":
            out.append(_ability(str(s["spell"]), per_min, s.get("cooldown_s"), s.get("damage_per_cast"), s["dps"] / total if total else 0, "D",
                                [texts.say("between_casts", "Used between the casts, when it is worth more than a spell for the same time.")]))
            continue
        out.append(_ability(str(s["spell"]), per_min, s.get("cooldown_s"), s.get("damage_per_cast"), s["dps"] / total if total else 0,
                            "D", [texts.say("metamagics", f"With {texts.joined(s['metas'])}.")] if s.get("metas") else []))
    rotation = model.get("rotation") or {}
    removed, burst = set(rotation.get("removed") or []), set(rotation.get("burst_excluded") or [])
    for name in sorted(set(model.get("owned") or {}) - cast):
        why = (texts.say("kept_for_bursts", "Not counted: kept for short bursts, not part of a long fight.") if name in burst else
               texts.say("outside_rotation", "Not counted: not part of the rotation this figure follows.") if name in removed else
               texts.say("not_cast", "Not cast: other spells give more damage for the same time and spell points."))
        out.append(_ability(name, 0, None, None, 0, "D", [why]))
    return out


def _procs(ev: dict, model: dict | None, total: float) -> list:
    out = []
    for r in damageview._proc_rows(ev, ev.get("extras") or {}):
        if r["id"] == "proc_rest":
            continue
        out.append({"name": r["name"], "source": r["note"].removeprefix("From "), "per_min": r["per_min"], "per_hit": r["per_use"],
                    "share": _r(r["value"] / total, 4) if total else 0, "evidence": r["evidence"]})
    for s, per_min in _cast_rows(model, total, True) if model else []:
        name = str(s["spell"])
        source = ("Enhancement or destiny" if name.startswith(("Tree proc: ", "EB mantle: ")) else "Item")
        for prefix in ("Tree proc: ", "EB mantle: ", "On-spellcast proc: "):
            name = name.removeprefix(prefix)
        out.append({"name": texts.humanise(name), "source": source, "per_min": _r(per_min, 2), "per_hit": _r(s["damage_per_cast"]),
                    "share": _r(s["dps"] / total, 4) if total else 0, "evidence": "D"})
    out.sort(key=lambda r: (-r["share"], r["name"]))
    return out


def _unpriced(ev: dict, caster: bool) -> list:
    """What the figure leaves out, the largest possible effect first. The allowances are those of the report's coverage list: rough
    placeholders with no source, never counted."""
    from ..ledger import UNPRICED_HIGH
    extras = ev.get("extras") or {}
    found: dict = {}

    def add(name: str, code: str, reason: str, allowance: float) -> None:
        if name and name not in found:
            found[name] = {"name": name, "reason": reason, "code": code, "at_most_pct": None if not allowance else _r(100 * allowance)}

    act = extras.get("actives") or {}
    for a in act.get("unpriced") or []:
        utility = str(a.get("kind")) in ("utility", "action_boost")
        add(str(a.get("id") or "").split("/")[-1], "no_ability_figure", "Not counted: the model has no figure for this ability.",
            UNPRICED_HIGH["active_utility" if utility else "active_damage"])
    procs = extras.get("procs") or {}
    for p in procs.get("unquantified") or []:
        add(texts.humanise(p.get("name")), "proc_no_amount", "It fires in combat, but the game data gives no damage amount.",
            UNPRICED_HIGH["proc_no_amount"])
    for p in procs.get("excluded") or []:
        code, reason = damageview.proc_reason(p)
        if code in ("spell_trigger", "other_attack", "condition_not_met"):
            add(texts.humanise(p.get("name")), code, reason, 0)
    if caster:
        add("Summoned creatures", "summons", "Their damage is not counted.", UNPRICED_HIGH["unmodelled_term"])
        add("Cantrips", "cantrips", "The game data gives no damage for them.", UNPRICED_HIGH["active_utility"])
    add("Potions, clickies and party buffs", "only_the_file", "Only what the build file holds is counted.", 0)
    return sorted(found.values(), key=lambda r: (-(r["at_most_pct"] or 0), r["name"]))[:40]


def _mana(model: dict, long: list) -> dict | None:
    """Spell points over the three-minute fights: the pool, what comes back, what the casts drawn in the fights take."""
    sp, sustained = model.get("sp") or {}, (model.get("windows") or {}).get("sustained") or {}
    pool = float(sp.get("pool") or 0)
    if pool <= 0 or not sustained:
        return None
    regen = max(0.0, (float(sustained.get("sp_budget") or pool) - pool) / float(sustained.get("window_s") or LONG_S))
    cost = {str(s["spell"]): float(s.get("sp_per_cast") or 0) for s in model.get("per_spell") or []}
    usual = max(1e-9, sum(float(s.get("casts") or 0) for s in model.get("per_spell") or []))
    average = sum(float(s.get("sp_per_cast") or 0) * float(s.get("casts") or 0) for s in model.get("per_spell") or []) / usual
    marks = [i * STEP_S * 2 for i in range(int(LONG_S // (STEP_S * 2)) + 1)]
    totals, emptied = [0.0] * len(marks), []
    for events in long:
        left, at, i, empty = pool, 0.0, 0, None
        casts = [(t, cost.get(s.split(":", 1)[1], average)) for t, kind, _a, s in events if kind == "spell"]
        for t, price in casts + [(LONG_S + 1, 0.0)]:
            while i < len(marks) and marks[i] < t:
                totals[i] += min(pool, left + regen * (marks[i] - at))
                i += 1
            if i >= len(marks):
                break
            left = min(pool, left + regen * (t - at)) - price
            at = t
            if left < 0:
                left, empty = 0.0, t if empty is None else empty
        if empty is not None:
            emptied.append(empty)
    from ddoengine import timeline
    return {"pool": round(pool), "regen_per_s": _r(regen, 2), "used_per_s": _r(float(sustained.get("sp_used") or 0) / LONG_S, 2),
            "runs_out_s": round(timeline._pct(emptied, 0.5)) if 2 * len(emptied) > len(long) else None,
            "points": [{"t": t, "sp": round(v / len(long))} for t, v in zip(marks, totals)],
            "note": (f"{_r(regen, 1):g} spell points a second are assumed to come back in a long fight. Spell points from kills, potions "
                     "and shrines are not counted."), "note_code": "mana_regen_assumed"}


def _control(run: state.Run, cond: dict) -> tuple:
    """``(rows, note)`` of the spells that kill or disable on a failed saving throw."""
    from ddoengine import spells
    from ddoengine.spells import control
    _, sc, _ = _priced_inputs(run, cond)
    level = int(run.build.level or 36)
    note = texts.say("control_target", "The target is the one chosen in the conditions; its saving throws are stand-ins, rough.")
    if cond["target"] == "dummy":
        sc = control.trash_scenario(sc)
        sc["target"] = dict(sc["target"], level=level, enemy_types=[])
        note = texts.say("control_dummy_replaced",
                         f"A training dummy cannot be held or killed, so these are against an ordinary living monster of level {level}. "
                         "Its saving throws are stand-ins, rough.")
    found = spells.control_axis(run.build, run.trace["sheet"], sc, n_targets=max(1, int(sc.get("n_targets") or 1)))
    rows = []
    for c in found["control"]:
        words = []
        if c["rider"]:
            words.append(texts.say("rider", "A damage spell whose save only stops its side effect."))
        if c["versus"] is None:
            words.append(texts.say("by_hit_points", "No saving throw: it depends on the target's hit points."))
        elif c["p_effect"] is None:
            words.append(texts.say("no_dc", "No spell DC is known for it."))
        if c["immune"] == "boss":
            words.append(texts.say("immune_boss", "Never works on a boss."))
        elif c["immune"]:
            words.append(texts.say("immune_kind", f"Never works on this kind of target ({c['immune']})."))
        if c["casts_per_min"] is None:
            words.append(texts.say("cooldown_unknown", "Its cooldown is unknown."))
        rows.append({"spell": c["spell"], "effect": _EFFECTS.get(c["effect"], texts.humanise(c["effect"])),
                     "against": str(c["versus"] or "").replace("/", " then "), "dc": round(c["dc"]) if c["dc"] else None,
                     "save": round(c["target_save"]) if c["versus"] else None,
                     "lands": None if c["p_effect"] is None else _r(c["p_effect"], 3),
                     "casts_per_min": None if c["casts_per_min"] is None else _r(c["casts_per_min"], 1),
                     "per_min": None if c["effects_per_min"] is None else _r(c["effects_per_min"], 1), "note": " ".join(words),
                     "note_codes": texts.codes(words)})
    return rows, texts.say(note.code, note + " Each spell is counted as if cast alone, on cooldown; spell resistance is not counted.")


def _windows(model: dict) -> list:
    words = {"burst": "Short burst: no spell points come back", "sustained": "Long fight: spell points come back slowly"}
    out = []
    for key in ("burst", "sustained"):
        w = (model.get("windows") or {}).get(key)
        if w:
            out.append({"key": key, "label": words[key], "seconds": round(w["window_s"]), "dps": _r(w["dps"]),
                        "sp_used": round(w["sp_used"]), "sp_budget": round(w["sp_budget"]), "limited_by_spell_points": bool(w["limited"])})
    return out


def fight(raw: bytes | None, request: dict) -> dict:
    """The ``view: "fight"`` document for ``request`` and the file bytes (None for a library build or an example)."""
    from ddoengine import damage, score

    from . import _warnings
    wanted = exportview.wanted(raw, request)
    with damage.stance_memo(), damage.rotation_memo():
        run = state.run(wanted.build, wanted.cond, wanted.engine, wanted.removed)
        ev = run.ev
        damageview.refuse_fallback(ev)
        total = float(ev["dps_total"])
        lo, hi = (damageview.r6(v) for v in state.full_range(run, wanted.cond)[:2])
        try:
            short, long, model = _fights(run, wanted.cond)
        except ValueError:
            raise ServiceError("data_error", "the fight could not be played out for this build", "report this build") from None
        caster = run.trace["spec"]["kind"] == "caster"
        spell_model = (ev.get("details") or {}).get("spell_model") if caster else None
        spells = None
        if spell_model:
            control_rows, control_note = _control(run, wanted.cond)
            spells = {"windows": _windows(spell_model), "control": control_rows, "control_note": control_note,
                      "control_note_code": control_note.code,
                      "sensitivity": [{"label": d["label"], "lo": d["lo"], "hi": d["hi"], "evidence": "D"}
                                      for d in damageview.drivers_of(ev)],
                      "mana": _mana(spell_model, long)}
        abilities = _spell_abilities(spell_model, total) if spell_model else _weapon_abilities(ev, total)
        notes = [texts.say("fights_drawn",
                           f"{len(short)} fights of one minute and {len(long)} of three minutes were played out with chance on each hit; "
                           "the figures are their averages, and the low and high ones are those of one fight in ten."),
                 texts.say("fight_lengths",
                           "The first 15, 30 and 60 seconds come from the one-minute fights, the rest from the three-minute fights, where "
                           "boosts and spell points are spread over the longer time."),
                 texts.say("kill_time_basis",
                           "Time to kill uses the damage against the target of the conditions; only the hit points change from row to "
                           "row. Its low and high ends add the range of the Estimated DPS. Monster hit points are stand-ins, rough, and "
                           "the model does not raise them with Reaper skulls.")]
        burst = _burst(short, long)
        kills = _time_to_kill(run, short, long, model, (total, lo, hi))
        if total <= 0:
            notes.append(texts.say("no_kill_time", "No time to kill is given: the figure is zero or below."))
        elif any(k["seconds"] is None for k in kills):
            notes.append(texts.say("kill_time_too_long",
                                   f"A row without a time to kill would take over {texts.number(TOO_LONG_S / 3600)} hour."))
        warnings = _warnings(run, wanted.left_out)
        minute = next(b["dps"] for b in burst if b["seconds"] == SHORT_S)
        if total > 0 and abs(minute / total - 1) > FAR and wanted.cond["fight_s"] == SHORT_S:
            warnings.append(texts.say("fights_far_from_dps",
                                      f"Played out hit by hit, one minute averages {texts.number(round(abs(minute / total - 1) * 100))} % "
                                      f"{'under' if minute < total else 'over'} the Estimated DPS for this build: read the bursts and "
                                      "the times to kill as rough."))
        return {"kind": "bench-fight", "schema": SCHEMA, "engine_version": score.engine_version(), "fights": len(short),
                "dps": {"value": damageview.r6(total), "lo": lo, "hi": hi},
                "burst": burst, "over_time": _over_time(long),
                "time_to_kill": kills,
                "abilities": abilities, "procs": _procs(ev, spell_model, total), "unpriced": _unpriced(ev, caster),
                "spells": spells, "notes": notes, "note_codes": texts.codes(notes), "warnings": warnings,
                "warning_codes": texts.codes(warnings)}
