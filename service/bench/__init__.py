"""The workbench: ``bench(raw, request)`` -> the document of one view of ``docs/bench.md``.

Modules: ``source`` (which build), ``character`` (the character a request puts on it), ``charview`` (view "character"), ``conditions`` (the fight), ``state`` (pricing, toggles, survival, rules), ``gearview`` (gear as
data, changes), ``gearlines`` (slots, sets, filigrees), ``explain`` (why an effect counts), ``damageview``, ``statsview``,
``assumptions``, ``texts`` (player-facing English), ``rank``, ``slots``, ``fight``, ``survivalview``, ``exportview`` (one
view each). Nothing here changes a figure of the engine."""
from __future__ import annotations

import re

from ..errors import ServiceError
from ..report import BUILD_NAME_MAX, ENGINE_NAMES, data_version
from . import assumptions, buffs, character, conditions, damageview, explain, gearlines, gearview, source, state, statsview, texts

SCHEMA = 1
__all__ = ["bench", "SCHEMA"]


def _engine_name(key: str) -> str:
    name = ENGINE_NAMES.get(key)
    return name.text() if name is not None else key


def _choices() -> list:
    from ddoengine import damage
    return [{"value": k, "name": _engine_name(k)} for k in damage.ENGINES if k not in ("tank", "healer")]


def _elements(run: state.Run) -> list:
    """Spell damage types to show one by one: those the rotation casts, else (for a caster) the three with the highest spell power."""
    used = []
    model = (run.ev.get("details") or {}).get("spell_model") or {}
    for s in sorted(model.get("per_spell") or [], key=lambda s: -s["dps"]):
        hit = damageview.spell_hit_of(s, run.trace)
        used += [str(p["element"]) for p in (hit or {}).get("parts") or []]
    used = list(dict.fromkeys(used))[:5]
    if run.trace["spec"]["kind"] == "caster" and len(used) < 2:
        power = run.sheet["values"].get("spell_power") or {}
        used = list(dict.fromkeys(used + sorted(power, key=lambda e: -power[e])[:3]))
    return used


#: damage types of weapons, which are no spell power to head the figures with
_PHYSICAL = frozenset({"Bludgeon", "Bludgeoning", "Slash", "Slashing", "Pierce", "Piercing", "Physical"})


def _headline_element(run: state.Run, elements: list) -> str:
    """The spell damage type of the Spell Power figure: the first of ``elements`` the sheet gives a spell power to. A target's MRR can
    put a weapon-like part of a spell ahead of the rest."""
    power = run.sheet["values"].get("spell_power") or {}
    return next((e for e in elements if e not in _PHYSICAL and (power.get(e) or 0) > 0), elements[0])


def _figure(key, group, label, value, evidence="D", unit="", lo=None, hi=None, digits=0, good="up") -> dict:
    value = damageview.r6(value)
    return {"key": key, "group": group, "label": label, "value": value, "lo": value if lo is None else damageview.r6(lo),
            "hi": value if hi is None else damageview.r6(hi), "unit": unit, "digits": digits, "evidence": evidence, "good": good}


def _figures(run: state.Run, damage_block: dict, defence: dict, elements: list) -> list:
    total = damage_block["total"]
    out = [_figure("dps", "damage", "Estimated DPS", total["value"], "D", "damage per second", total["lo"], total["hi"])]
    for r in defence["rows"][:2]:
        out.append(_figure(f"ehp_{r['key']}", "survival", f"{r['label']} effective hit points at skull {defence['skull']}", r["ehp"],
                           r["evidence"], "", r["lo"], r["hi"]))
    v, levels = run.sheet["values"], run.sheet["levels"]
    priced = run.trace["vals"]
    kind = run.trace["spec"]["kind"]
    if kind == "caster" and elements:
        el = _headline_element(run, elements)
        out.append(_figure("spell_power", "damage", f"{el} Spell Power", (priced.get("spell_power") or {}).get(el, 0),
                           levels.get("spell_power", "D")))
    elif kind != "caster":
        key, label, ds, ds_label = (("melee_power", "Melee Power", "doublestrike", "Doublestrike") if kind == "melee"
                                    else ("ranged_power", "Ranged Power", "doubleshot", "Doubleshot"))
        out.append(_figure(key, "damage", f"{label} in this fight", priced.get(key) or 0, levels.get(key, "D")))
        out.append(_figure(ds, "damage", f"{ds_label} in this fight", priced.get(ds) or 0, levels.get(ds, "D"), "%"))
    for key, label, vkey, unit in (("hp", "Hit Points", "hp", ""), ("prr", "PRR", "prr", ""), ("mrr", "MRR", "mrr_eff", ""),
                                   ("ac", "Armor Class", "ac", ""), ("dodge", "Dodge", "dodge_eff", "%"),
                                   ("fortification", "Fortification", "fortification", "%")):
        out.append(_figure(key, "defence", label, v.get(vkey) or 0, levels.get(vkey, "D"), unit))
    return out


def _left_out(data, view: dict, wanted: dict, held: dict) -> list:
    """Lines of ``gear.filigrees`` for the filigrees of ``wanted`` that ``held`` does not keep (each list loses its end)."""
    out = []
    for key, kind in (("weapon_filigrees", "weapon"), ("artifact_filigrees", "artifact")):
        for f in wanted[key][len(held[key]):]:
            text = " ".join(str((data.filigrees.get(f["name"]) or {}).get("description") or f["name"]).split())[:220]
            out.append({"kind": kind, "name": f["name"], "rare": f["rare"],
                        "lines": [{"text": text, "state": "inactive", "by": "", "stat": ""}]})
    return out


def _warnings(run: state.Run, notes: list = ()) -> list:
    """Sentences under the figures; ``notes``: what :func:`gearview.held` left out of a changed gear."""
    from ddoengine import damage
    out = list(notes)
    if run.engine in ("tank", "healer"):
        out.append(texts.say("tank_or_healer",
                             "The site does not rate tank or healer builds; this damage figure is the weapon or spell part only."))
    if "Weapon1" in run.removed and run.sheet["values"].get("weapon_main"):
        out.append(texts.say("off_hand_as_main", texts.OFF_HAND_COUNTED_AS_MAIN))
    held = run.stats.gear.weapon_main
    family = state.STYLE_FAMILIES.get(run.engine)
    if held and family and state.weapon_family(held) not in (None, family):
        out.append(texts.say("style_weapon_mismatch",
                             f"{held['name']} ({held.get('type')}) does not fit the fighting style chosen ({_engine_name(run.engine)}), "
                             "so you cannot get this damage figure with it. Change the fighting style or the weapon."))
    if run.trace["spec"]["kind"] != "caster" and not run.sheet["values"].get("weapon_main"):
        main = (run.trace.get("weapon") or {}).get("main")
        if "Weapon1" in run.removed:
            out.append(texts.say("no_weapon_zero",
                                 "No weapon is worn: weapon hits are counted as zero, so do not compare this figure with an armed one."))
        elif main:
            dice = f"{main['n']:g}d{main['s']:g} x {texts.number(main['w'])} + {texts.number(main['bonus'])}"
            plain = str(main.get("name") or "")
            if run.scenario.get("missing_weapon") == "plain" and plain.startswith("plain "):
                # no article and no level: "Handwraps" is a plural, and a plain item can be one of a higher level than the build
                said = (f"No weapon is worn: below level {character.LEVEL_CAP} the figures assume a weapon with no special effects "
                        f"({plain}, {dice}).")
            else:
                said = f"No weapon is worn: a stand-in weapon of the fighting style is assumed ({dice}), which can be stronger than a real one."
            out.append(texts.say("stand_in_weapon", said))
    if "Weapon2" in run.removed and damage.ENGINES[run.engine]["style"] == "twf":
        out.append(texts.say("off_hand_empty", "The off hand is empty: no off-hand hits are counted."))
    for w in run.sheet.get("warnings") or []:
        text = str(w)
        if "augment with no compatible slot:" in text:
            out.append(texts.say("augment_no_socket", "An augment fits no socket: " + text.split(":", 1)[1].strip()))
        elif text.startswith("gear.filigree_duplicate"):
            out.append(texts.say("filigree_twice", "A filigree is listed twice on the same item: the extra copy is ignored."))
        elif text.startswith("unknown set:"):
            out.append(texts.say("unknown_set", "A set is unknown to the game data: " + text.split(":", 1)[1].strip()))
    return list(dict.fromkeys(out))[:20]


#: a feat chosen for one damage type or kind of weapon
_WEAPON_FEAT = re.compile(r"^(Improved Critical|Weapon Focus|Weapon Specialization|Greater Weapon Focus|Greater Weapon Specialization): "
                          r"(Bludgeoning|Slashing|Piercing|Ranged|Thrown) Weapons$")


def _unfit_weapons(build, data, original: dict, gear: dict) -> list:
    """Said for a weapon put on that none of the build's weapon feats cover."""
    feats: dict = {}
    for f in build.feats or ():
        m = _WEAPON_FEAT.match(str(f.get("name") or ""))
        if m:
            feats.setdefault(m[2], []).append(m[1])
    out = []
    for slot in ("Weapon1", "Weapon2"):
        name = (gear["slots"].get(slot) or {}).get("item")
        if not feats or not name or name == (original["slots"].get(slot) or {}).get("item"):
            continue
        groups = ((data.items.get(name) or {}).get("weapon") or {}).get("groups") or []
        if not {"Bludgeoning", "Slashing", "Piercing"} & set(groups) or set(feats) & set(groups):
            continue                                  # not a weapon with a damage type, or one the feats cover
        kinds = texts.joined(sorted(feats))
        said = texts.say("weapon_feats_do_not_apply",
                         f"Your weapon feats are for {kinds} weapons: they do not apply to {name}.")
        if said not in out:
            out.append(said)
    return out


def bench(raw: bytes | None, request: dict) -> dict:
    """The document of ``request['view']`` ("state", "rank", "slots", "fill", "sets", "fight", "survival", "export" or "character") for ``request`` and the file bytes (None for a library build, an example or a new build).

    Raises :class:`service.errors.ServiceError` for a bad request or an unreadable file."""
    if not isinstance(request, dict):
        raise ServiceError("bad_request", "the request must be a JSON object", "send one JSON line before the file")
    if request.get("v", SCHEMA) != SCHEMA:
        raise ServiceError("bad_request", f"unknown request version {texts.shown(request.get('v'))}", f"send v {SCHEMA}")
    if request.get("view") == "rank":
        from .rank import rank
        return rank(raw, request)
    if request.get("view") == "fill":
        from .fill import fill
        return fill(raw, request)
    if request.get("view") == "sets":
        from .setplan import sets
        return sets(raw, request)
    if request.get("view") == "fight":
        from .fight import fight
        return fight(raw, request)
    if request.get("view") == "survival":
        from .survivalview import survival
        return survival(raw, request)
    if request.get("view") == "slots":
        from .slots import slots
        return slots(raw, request)
    if request.get("view") == "export":
        from .exportview import export
        return export(raw, request)
    if request.get("view") == "character":
        from .charview import view
        return view(raw, request)
    if request.get("view", "state") != "state":
        raise ServiceError("bad_request", f"unknown view {texts.shown(request.get('view'))} for this function", 'use view "state"')
    from ddoengine import cache, damage, score
    engine = request.get("engine")
    if engine is not None and (not isinstance(engine, str) or engine not in damage.ENGINES):
        raise ServiceError("bad_request", f"unknown fighting style {texts.shown(engine)}", "use a value of build.engine.choices")
    cond = conditions.normalise(request.get("conditions"))
    opened, build = source.load_request(raw, request)
    baseline = None if (request.get("build") or {}).get("kind") == "new" else opened
    data = gearview.item_data(build)

    wanted, view, removed = request.get("gear"), None, frozenset()
    checked, kept, left_out = None, None, []
    if wanted is not None:                      # the set the report prices is needed first: it is the one a change applies to
        set_name = _worn_set(build, engine)
        view = gearview.read(build, data, set_name)
        original = gearview.value_of(view)
        checked = gearview.check(wanted, original, data)
        removed = frozenset(s for s in ("Weapon1", "Weapon2") if s in original["slots"] and s not in checked["slots"])
        changed = gearview.apply(build, view, original, checked)
        if changed is not build:
            build, view = changed, None
            kept, left_out = gearview.held(checked, data, int(build.level or 36))

    with damage.stance_memo(), damage.rotation_memo():
        run = state.run(build, cond, engine, removed)
        wider = state.full_range(run, cond)
    build = run.build
    gear_set = getattr(run.stats.gear, "gear_set", None)
    if view is None or (gear_set is not None and gear_set != view["set"]):
        view = gearview.read(build, data, gear_set)
    ex = explain.Explainer(run.stats)
    slots, sets, filigrees, missed = gearlines.build(ex, data, view, run.ev, build.level)
    elements = _elements(run)
    damage_block = damageview.damage(run.ev, run.trace, missed, run.build, wider, state.stances_on(run))
    defence = state.survival_block(build, cond, run.engine, run.on)
    caster = run.trace["spec"]["kind"] == "caster"
    value = gearview.value_of(view)
    if left_out:            # still part of the gear: they count again when something can hold them
        value = dict(value, weapon_filigrees=checked["weapon_filigrees"], artifact_filigrees=checked["artifact_filigrees"])
        filigrees = filigrees + _left_out(data, view, checked, kept)
        filigrees.sort(key=lambda f: f["kind"] != "weapon")          # stable: each list keeps its order
    contents = (opened.raw or {}).get("file_contents")
    if contents:                # the set priced is the one said to be picked
        contents = dict(contents, pick=dict(contents["pick"], gear_set=view["set"] if view["set"] is not None else contents["pick"]["gear_set"]))
    dv = data_version()
    warnings = _warnings(run, left_out)
    if checked is not None:
        warnings += _unfit_weapons(build, data, original, checked)
    read = [k.split(".", 1)[1] for step in damage_block["chain"] for k in step["stats"] if k.startswith("spell_power.")]
    stats = statsview.build(ex, run.sheet, list(dict.fromkeys(elements + read)), caster, run.trace["vals"], [t["name"] for t in run.ev.get("toggles_on") or []],
                            tuple(b["stat"] for b in cond.get("bonus") or ()))
    for step in damage_block["chain"]:
        step["stats"] = [k for k in step["stats"] if k in stats]        # only stats this document holds
    return {
        "kind": "bench", "schema": SCHEMA, "engine_version": score.engine_version(),
        "data": {"game_update": str(dv["game_update"]), "refreshed_on": dv["refreshed_on"]},
        "build": {"name": (build.name or "")[:BUILD_NAME_MAX], "race": build.race or "", "level": int(build.level or 0),
                  "classes": [{"name": k, "levels": int(v)} for k, v in sorted(dict(build.class_levels).items())],
                  "engine": {"value": run.engine, "name": _engine_name(run.engine), "choices": _choices()},
                  **({"contents": contents} if contents else {})},
        "conditions": _conditions(run, ex, cond, stats, list(dict.fromkeys(elements + read)), defence["rows"]),
        "gear": {"value": value, "slots": slots, "sets": sets, "filigrees": filigrees, "filigree_limits": gearview.FILIGREE_LIMITS},
        "figures": _figures(run, damage_block, defence, elements),
        "damage": damage_block,
        "stats": stats,
        "defence": defence,
        "rules": state.rules_view(build, {s["slot"]: s["item"] for s in slots}, value, state.over_caps(build, cache.load(), baseline)),
        "assumptions": assumptions.assumptions(run.ev, run.trace, cond["fight_s"], cond),
        "warnings": warnings, "warning_codes": texts.codes(warnings),
        "clickies": buffs.clickies(run, ex),
    }


def _conditions(run: state.Run, ex, cond: dict, stats: dict, elements: list, defence: list) -> dict:
    """``conditions`` of the state answer: the values, what can be switched on and what has no effect here."""
    idle = [k for k in cond.get("debuffs") or () if state.without_effect(run, cond, "debuffs", k)]
    unused = [k for k in cond.get("foe") or {} if state.without_effect(run, cond, "foe", k)]
    notes = buffs.notes(cond, unused, idle, stats)
    return {"value": cond, "targets": conditions.target_list(), "toggles": state.toggle_rows(run, cond), "buffs": buffs.buff_rows(run, ex, cond, elements, defence),
            "debuffs": buffs.debuff_rows(cond), "guild": buffs.guild(run, ex, cond), "bonus_stats": buffs.bonus_stat_rows(),
            "bonus_types": list(buffs.bonus_types()), "notes": notes, "note_codes": texts.codes(notes)}


def _worn_set(build, engine: str | None) -> str | None:
    """Name of the gear set the report prices (the file's active set, or the one with a weapon when the active one has none)."""
    from ddoengine import gear
    names = gear.gear_sets(gear.parse(build.gear_text or ""))
    if len(names) <= 1:
        return names[0] if names else None
    return state.worn_set(build, engine)
