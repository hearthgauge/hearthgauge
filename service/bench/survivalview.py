"""View "survival": every skull for the present gear, what the guards ask, healing, elements and Reaper points.

The effective hit points and the skull held are those of the "defence" block of view "state" and of the report (same sheet, same
formulas); time to live, the monster, healing and elements come from ``survival.ehp_report``. Nothing here computes a new figure:
margins are the engine's margins divided by the engine's own thresholds."""
from __future__ import annotations

import dataclasses

from . import buffs, conditions, exportview, state, texts

DEFAULT_SKULL = 6
_HEAL = (("self", "Your own healing"), ("regen", "Regeneration and fast healing"), ("lifesteal", "Life your weapons steal"),
         ("potion", "Cure potions, one every two fights"), ("ally", "Heals from allies"))
_STATS = {"hp": "Hit Points", "prr": "PRR", "mrr_eff": "MRR", "dodge_eff": "Dodge", "fortification": "Fortification",
          "ac": "Armor Class"}
_REAPER_STATS = (("hp", "Hit Points"), ("prr", "PRR"), ("mrr_eff", "MRR"), ("ac", "Armor Class"), ("dodge_eff", "Dodge"),
                 ("fortification", "Fortification"), ("healing_amp", "Healing Amplification"), ("melee_power", "Melee Power"),
                 ("ranged_power", "Ranged Power"), ("spell_penetration", "Spell Penetration"))


def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0


def _sheet(build, engine: str, skull: int, on: tuple, cond: dict) -> tuple:
    """``(sheet, scenario)`` of the "defence" block at ``skull``."""
    from ddoengine import scenario, score
    sc = scenario.get("P_reaper", skull=skull, **conditions.sheet_overrides(cond))
    if on:
        sc["stances"] = set(sc["stances"]) | set(on)
    sheet, sc_t = score._tank_view(build, sc, score.compute_sheet(build, sc), engine, False)
    return sheet, sc_t


def _margins(build, engine: str, role: str, on: tuple, cond: dict) -> tuple:
    """``(skull held (lo, mid, hi), {skull: (margin, lo, hi)})`` on the basis of the report's skull held."""
    from ddoengine import scenario, score, survival
    sheet, sc = _sheet(build, engine, DEFAULT_SKULL, on, cond)
    scored = score.score_scenario(build, "P_reaper", sheet=sheet, engine=engine,
                                  overrides=dict(buffs.overrides(cond), stances=set(sc["stances"])))
    idx = scored["dps_idx"]["mid"] or 0.0
    p = survival.resolve_params({"role": role})
    inp = survival.read_inputs(sheet, p)
    content = sc.get("content", "quests")
    theta = p["theta"][content]["solo_current"]
    at = {phi: survival.margins(inp, content, idx, phi, p, float(sc.get("fight_s", p["fight_s"])))
          for phi in sorted({*p["phi_grid"], p["phi"]})}
    out = {}
    for s in range(1, 11):
        mid = at[p["phi"]][s] / theta[survival.phi_key(p["phi"])]["mid"]
        out[s] = (mid, min([m[s] / theta[survival.phi_key(k)]["max"] for k, m in at.items()] + [mid]),
                  max([m[s] / theta[survival.phi_key(k)]["min"] for k, m in at.items()] + [mid]))
    held = scored["skull_held"]["contexts"]["solo_current"]
    return tuple(held), out


def _held_note(role: str, evidence: str) -> str:
    from ..report import SKULL_TOLERANCE
    base = ("The rule behind it comes from one melee character played on live servers. Expect it to be off by "
            f"about {SKULL_TOLERANCE} skulls either way.")
    if evidence != "C":
        base = (f"A hint only: the rule behind it comes from one melee character, and applying it to a {role} build is an "
                "extrapolation.")
    return base


def _band(held: tuple, evidence: str) -> tuple:
    """``(lo, solo, hi)`` of the range the Overview states for a held skull (``bandView`` of ``web/src/verdict.js`` and ``coarse``
    of ``bands.js``), so that the two places give one answer. Evidence C: the report's margin of skulls, from R1 up; any other: the
    low, middle or high part of the scale. A skull under R1 is 0 ("no skull")."""
    from ..report import SKULL_TOLERANCE
    solo = held[1]
    if evidence != "C":
        lo, hi = (0, 0) if solo < 1 else (1, 3) if solo < 3.5 else (4, 6) if solo < 6.5 else (7, 10)
        return lo, solo, hi
    return (0 if solo < 1 else max(1, solo - SKULL_TOLERANCE)), solo, min(10, max(1, solo + SKULL_TOLERANCE))


def _sentence(band: tuple, evidence: str) -> str:
    """The headline of the range, in the words of the Overview."""
    lo, solo, hi = band
    if solo < 1:
        return "Below R1" if evidence != "C" else "Most likely below R1"
    if evidence != "C" and hi >= 10:
        return f"R{lo} or more"
    return f"R{lo} to R{hi}"


def _emptied(run: state.Run) -> str:
    """The hand whose emptying the damage of view "state" counts as no hits, else "". The margin rule prices the sheet alone, which
    would take a stand-in weapon, or a second copy of the main hand, instead."""
    from ddoengine import damage
    if run.trace["spec"]["kind"] == "caster":
        return ""
    if "Weapon1" in run.removed:
        return "main hand"
    return "off hand" if "Weapon2" in run.removed and damage.ENGINES[run.engine]["style"] == "twf" else ""


def guards(sheet: dict, role: str) -> list:
    """What the survival guards of the engine ask of this kind of character: one row per stat."""
    from ddoengine import survival
    v = sheet["values"]
    rows: list = []

    def add(label: str, have, need, ok, kind: str) -> None:
        if have is not None:
            rows.append({"label": label, "have": round(_num(have), 1), "need": round(_num(need), 1), "ok": bool(ok), "kind": kind})

    for key, need in (("hp", 2000), ("prr", 200)):
        add(f"{_STATS[key]}: the floor for Reaper", v.get(key), need, _num(v.get(key)) >= need, "floor")
    who = {"melee": "melee", "caster": "caster", "tank": "tank"}.get(role)
    ranges = dict(survival._ROLE_RANGES.get(role) or ())
    fort_need = ranges.pop("fortification", 310)         # one Fortification row: the role's figure is never under the crit one
    for key, need in ranges.items():
        have = v.get(key, v.get(key.replace("_eff", "")))
        add(f"{_STATS[key]}: what {who} builds that hold high skulls have", have, need, _num(have) >= need, "role")
    fort = v.get("fortification")
    label = ("Fortification: no critical hits taken" if fort_need <= 310 else
             f"Fortification: what {who} builds that hold high skulls have (310 already stops critical hits)")
    add(label, fort, fort_need, _num(fort) >= fort_need, "crit")
    if role not in ("caster", "healer"):
        bypass = v.get("fort_bypass")
        add("Fortification Bypass: to hurt recent Reaper bosses", bypass, 175, _num(bypass) >= 175, "offence")
    mrr_row = survival.guard_mrr_under_cap(sheet)
    value = mrr_row["value"]
    if isinstance(value, dict) and value.get("cap"):
        add("MRR: no more than your armor lets you use (the excess is lost)", value["mrr"], value["cap"], mrr_row["ok"], "cap")
    if role == "tank":
        got = survival.guard_tank_intimidate(sheet, role)["value"]
        add("Intimidate: to keep the monsters on you", got, 120, _num(got) >= 120, "role")
    return rows


def _healing(rep: dict, skull: int) -> tuple:
    from ddoengine import reaper
    parts = rep["sustain"].get("received_parts") or {}
    rows = [{"source": label, "per_s": round(_num(parts.get(key)), 1), "evidence": "D"} for key, label in _HEAL if _num(parts.get(key)) > 0]
    note = (f"Hit Points restored each second in a fight at skull {skull}, after the Reaper penalty (your own healing counts for "
            f"{reaper.self_heal_combat(skull) * 100:g} %) and your healing amplification. Heals you trigger by hand beyond your "
            "usual ones are not counted.")
    return rows, note


def _elements(sheet: dict, rep: dict, magical: float) -> list:
    """One row per element. Its effective hit points are the magical ones (``magical``, the figure of the "defence" block) times
    what the report says resistance and absorption spare on a hit of this skull, so both are on one basis."""
    from ddoengine import survival
    res = {str(k).title(): _num(x) for k, x in (sheet["values"].get("energy_res") or {}).items()}
    absorb = {str(k).title(): _num(x) for k, x in (sheet["values"].get("energy_abs") or {}).items()}
    out = []
    for el in survival.ELEMENTS:
        immune = absorb.get(el, 0.0) >= 100
        out.append({"element": el, "resist": round(res.get(el, 0.0)), "absorb": round(min(100.0, absorb.get(el, 0.0)), 1),
                    "ehp": None if immune else round(magical * rep["ehp_elem"][el] / rep["ehp_mag"]), "immune": immune})
    return out


def _points(build, engine: str, role: str, skull: int, on: tuple, sheet: dict, held: tuple | None, from_file: bool,
            cond: dict) -> dict:
    from ddoengine import score
    spent = sum(int(e.get("ap") or e.get("ranks") or 0) for e in build.reaper or [])
    subject = "Your file" if from_file else "This build"
    if not spent:
        return {"reaper_points": 0, "changes": [],
                "note": f"{subject} holds no Reaper points, so none are counted. A character who has spent Reaper points is "
                        "tougher than these figures.", "note_code": "no_reaper_points"}
    bare = dataclasses.replace(build, reaper=[])
    without, _ = _sheet(bare, engine, skull, on, cond)
    rows = []
    for key, label in _REAPER_STATS:
        a, b = _num(without["values"].get(key)), _num(sheet["values"].get(key))
        if round(a, 1) != round(b, 1):
            rows.append({"label": label, "without": round(a, 1), "with": round(b, 1)})
    a, b = score.ehp_at(without, skull, role), score.ehp_at(sheet, skull, role)
    for key, label in (("phys", "Physical effective hit points"), ("mag", "Magical effective hit points")):
        if round(a[key]) != round(b[key]):
            rows.append({"label": label, "without": round(a[key]), "with": round(b[key])})
    if held is not None:
        bare_held = _margins(bare, engine, role, on, cond)[0]
        if bare_held[1] != held[1]:
            rows.append({"label": "Skull held", "without": bare_held[1], "with": held[1]})
    note = f"{subject} holds {spent} Reaper points, and they are counted."
    if not rows:
        note += " They change none of the figures of this page (Reaper bonuses need a high enough level)."
    return {"reaper_points": spent, "changes": rows, "note": note,
            "note_code": "reaper_points_counted" if rows else "reaper_points_change_nothing"}


def survival(raw, request: dict) -> dict:
    """The ``view: "survival"`` document."""
    from ddoengine import damage, reaper, score, survival as surv

    from ..report import skull_evidence
    w = exportview.wanted(raw, request)
    with damage.stance_memo(), damage.rotation_memo():
        run = state.run(w.build, w.cond, w.engine, w.removed)
        build, engine = run.build, run.engine
        role = score.ROLE_OF_ENGINE.get(engine, "melee")
        skull = w.cond["skull"] or DEFAULT_SKULL
        sheet, sc = _sheet(build, engine, skull, run.on, w.cond)
        unrated_kind = engine in ("tank", "healer") or role == "tank"
        emptied = _emptied(run)
        rated = not unrated_kind and not emptied
        held, margins, held_doc = None, {}, None
        if rated:
            held, margins = _margins(build, engine, role, run.on, w.cond)
            evidence = skull_evidence(role, "solo_current")
            held = _band(held, evidence)
            held_doc = {"solo": held[1], "lo": held[0], "hi": held[2], "evidence": evidence, "note": _held_note(role, evidence),
                        "note_code": "held_margin" if evidence == "C" else "held_hint",
                        "mode": "band" if evidence == "C" else "around", "sentence": _sentence(held, evidence)}
        skulls, chosen = [], None
        for s in range(1, 11):
            ehp = score.ehp_at(sheet, s, role)
            rep = surv.ehp_report(sheet, dict(sc, engine=engine), skull=s)
            if s == skull:
                chosen = rep
            mon = rep["monster"]
            hit = mon["dmg_per_hit"] * reaper.dmg_taken(s)
            ttl = rep["ttl"]
            taken = reaper.dmg_taken(s)
            row = {"skull": s, "held": None, "state": "not rated", "margin": None, "margin_lo": None, "margin_hi": None,
                   "ehp_phys": round(ehp["phys"]), "ehp_mag": round(ehp["mag"]),
                   "ehp_phys_at_skull": round(ehp["phys"] * taken), "ehp_mag_at_skull": round(ehp["mag"] * taken),
                   "time_to_live_s": None if ttl >= surv.PARAMS["ttl_cap_s"] else round(ttl, 1),
                   "heal_per_s": round(rep["heal_in_dps"], 1), "incoming_per_s": round(rep["incoming_dps"]),
                   "monster": {"hp": None, "hit": round(hit), "damage": round(mon["swings_per_s"] * hit), "dc": round(mon["dc"]),
                               "attack": round(mon["attack_bonus"]), "chance_to_hit": round(100 * rep["p_hit_m"])}}
            if rated:
                mid, lo, hi = margins[s]
                row.update(held=s <= held[1], state="held" if s <= held[0] else "depends" if s <= held[2] else "not held",
                           margin=round(mid, 3), margin_lo=round(lo, 3), margin_hi=round(hi, 3))
            skulls.append(row)
        from_file = (request.get("build") or {}).get("kind", "file") == "file" and w.original is w.opened
        points = _points(build, engine, role, skull, run.on, sheet, held, from_file, w.cond)
        magical = score.ehp_at(sheet, skull, role)["mag"]

    healing, healing_note = _healing(chosen, skull)
    level = chosen["monster"]["cr"]
    notes = [
        texts.say("stand_in_monster", f"The monster is a stand-in of level {level:g}, the same for every build: its hits grow with the skull. Time to live and the "
        "monster's figures are rough; use them to compare versions of a build."),
        texts.say("ehp_basis", "Physical and magical effective hit points are the Overview's figures: damage counted before the Reaper damage multiplier, "
        "so they shrink as the skull rises. The monster's hit is counted after that multiplier: compare it with the figures "
        "\"against the monster's hit\", the same health after the multiplier. Those are averages that include your chances to avoid "
        "a hit, so a hit that lands can take more than they suggest."),
        texts.say("element_basis", f"Elements are shown at skull {skull} on the same basis as magical effective hit points. Resistance comes off every hit, so "
        "it helps less as the monster hits harder. With no resistance and no absorption an element matches the magical figure."),
    ]
    if rated:
        notes.insert(0, texts.say("margin_meaning", "A margin of 1 is the least the model asks to hold a skull, and 2 is twice that. It weighs how much you can "
                        "take against how hard the monsters hit and how fast you kill, so more damage raises it too."))
    elif unrated_kind:
        notes.insert(0, texts.say("tank_not_rated", "The site does not rate tank or healer builds, so no skull is said to be held."))
    else:
        notes.insert(0, texts.say("empty_hand_not_rated",
                                  f"The {emptied} is empty, so no skull is rated: the rating rule cannot count a hand that deals nothing. "
                                  "Put a weapon back to see it."))
    notes += w.left_out
    return {"kind": "bench-survival", "schema": 1, "engine_version": score.engine_version(), "skull": skull, "role": role,
            "skulls": skulls, "held": held_doc, "guards": guards(sheet, role),
            "guards_note": "Levels that players who run high skulls aim for, not rules of the game.",
            "guards_note_code": "guards_are_aims",
            "healing": healing, "healing_note": healing_note, "healing_note_code": "healing_basis", "elements": _elements(sheet, chosen, magical), "points": points,
            "notes": notes, "note_codes": texts.codes(notes)}
