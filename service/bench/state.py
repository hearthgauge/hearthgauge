"""Price one state: the sheet engine, the damage evaluation as the report does it (``P_played``), toggles, survival and rules."""
from __future__ import annotations

import collections
import dataclasses

from ..errors import ServiceError
from . import conditions as cond_mod
from . import buffs, character, damageview, texts


def sheet_engine(build, sc: dict, off: tuple = ()):
    """``(engine object, sheet)``: the sheet ``score.compute_sheet`` gives, with the engine kept to explain it. ``off``: stances the
    automatic choice must not switch on."""
    from ddoengine import cache, ddobuild_import
    from ddoengine.stats.engine import _Engine
    gear = None
    if (build.raw or {}).get("embedded_items"):
        sc, gear = ddobuild_import.file_scenario(build, sc), ddobuild_import.gear_result(build)
    params = None
    if off:
        from ddoengine.stats.consts import PARAMS
        params = {"toggle_exclude": tuple(PARAMS["toggle_exclude"][0]) + tuple(off)}
    engine = _Engine(build, cache.load(), sc, gear, params)
    engine.run()
    return engine, engine.sheet()


def _below_zero():
    raise ServiceError("bad_request", "these bonuses take Hit Points, resistance or damage below what a character can have",
                       "make the amounts you take away smaller")


def _check_sheet(values: dict, sc: dict) -> None:
    """Refuse a sheet only a player's own negative bonus can give: no Hit Points left, or a resistance rating that turns damage around."""
    if not buffs.has_own(sc):
        return
    if (values.get("hp") or 0) <= 0 or min(values.get("prr") or 0, values.get("mrr_eff") or 0) <= -100:
        _below_zero()


@dataclasses.dataclass
class Run:
    """One priced state."""
    build: object
    scenario: dict
    stats: object
    sheet: dict
    engine: str
    proposed: str
    ev: dict
    trace: dict
    on: tuple = ()          # stances the request switched on
    removed: frozenset = frozenset()    # weapon slots the request emptied
    priced: tuple = ()      # (sheet, scenario, params) handed to the damage model
    call: tuple = ()        # (overrides, off, hidden) of the pricing


def _price(build, ov: dict, engine: str | None, off: tuple = (), hidden: tuple = (), removed: frozenset = frozenset()) -> Run:
    """The simparse path of ``P_played`` (role stance, weapon set), then one damage evaluation with its trace. ``off``: stances kept
    off; ``hidden``: stances the damage model's own automatic choice must leave alone."""
    from ddoengine import damage, simparse
    name = cond_mod.SCENARIO
    ov, _, _, sc = simparse._resolve_scenario(build, name, simparse.DEFAULT_DURATION, dict(ov), None, None, 1)
    stats, sheet = sheet_engine(build, sc, off)
    try:
        ov, sc2, sheet2, _ = simparse._resolve_role_stance(build, name, ov, sc, sheet, engine)
        ov, sc2, sheet2, _ = simparse._prefer_weapon_set(build, name, ov, sc2, sheet2, engine)
        if sc2 is not sc:
            sc = sc2
            stats, sheet = sheet_engine(build, sc, off)
        proposed = damage.detect_engine(build, sheet)[0]
    except damage.EngineUndetected:
        proposed = None
    chosen = engine or proposed
    if chosen is None:
        raise ServiceError("bad_request", "the build gives no sign of how it fights (no tree, weapon or feat)",
                           "pick the fighting style, or add enhancements or a weapon to the build")
    if chosen in STYLE_FAMILIES and "Weapon1" not in removed and int(build.level or character.LEVEL_CAP) < character.LEVEL_CAP:
        # [D] below the cap an empty hand is the plain weapon of the style at that level: the endgame one would make any real weapon a loss
        sc = dict(sc, missing_weapon="plain")
    trace: dict = {}
    targets = max(1, int(sc.get("n_targets") or 1))
    priced = sheet
    if hidden:
        rows = [r for r in sheet["values"].get("stances_available") or [] if r["name"] not in hidden]
        priced = dict(sheet, values=dict(sheet["values"], stances_available=rows))
    params = {"n_targets": targets}
    priced_sc = sc
    if "Weapon1" in removed:          # an emptied slot deals nothing: the stand-in weapon of the model can beat a real one
        priced_sc = dict(sc, missing_weapon="zero")
    if "Weapon2" in removed and damage.ENGINES[chosen]["style"] == "twf":      # else the off hand is taken as a copy of the main hand
        params["offhand_chance"] = 0.0
    ev = damage.evaluate(priced, chosen, priced_sc, params=params, build=build, trace=trace)
    if ev["dps_total"] < 0 and buffs.has_own(sc):
        _below_zero()
    _check_sheet(sheet["values"], sc)
    return Run(build, sc, stats, sheet, chosen, proposed or chosen, ev, trace, removed=removed, priced=(priced, priced_sc, params),
               call=(ov, off, hidden))


#: fighting style -> the weapon family it attacks with; a style not listed (casters, warlocks) takes any weapon
STYLE_FAMILIES = {"bow": "bow", "crossbow": "crossbow", "repeater": "crossbow", "thrower": "thrown", "handwraps": "handwraps",
                  "melee-thf": "melee", "melee-twf": "melee", "melee-swf": "melee", "melee-snb": "melee", "tank": "melee"}


def weapon_family(weapon: dict) -> str | None:
    """``"bow"``, ``"crossbow"`` (repeating ones too), ``"thrown"``, ``"melee"`` or ``"handwraps"`` of the weapon block of an item
    (``type`` and ``groups``); None when the data says none of them."""
    kind, groups = str(weapon.get("type") or ""), set(weapon.get("groups") or ())
    if kind == "Handwraps":
        return "handwraps"
    if "Crossbow" in kind:
        return "crossbow"
    return next((family for group, family in (("Bow", "bow"), ("Thrown", "thrown"), ("Melee", "melee")) if group in groups), None)


def full_range(run: Run, cond: dict) -> tuple:
    """``(low, high, rows)``: the range the report gives the headline figure (``simparse`` as-played interval), for this state, and
    the two readings behind it that the damage model's own drivers do not name (rows of ``damage.drivers``).

    Same three sources as the report: the damage model's combined envelope, Archer's Focus at no stack (one more pricing, ranged
    builds with stacks only) and a target left helpless by the build's own abilities (one more damage evaluation: the sheet does not
    change). The what-if is left out when the request sets the helpless share itself."""
    from ddoengine import damage, simparse
    from ddoengine.damage import spell_models
    total = run.ev["dps_total"]
    iv = run.ev.get("interval") or {}
    low = min(total, iv.get("lo_all", iv.get("lo", total)))
    high = max(total, iv.get("hi_all", iv.get("hi", total)))
    rows = []
    with damage.stance_memo(), damage.rotation_memo():
        if any(str(a).startswith("archers_focus_stacks=") for a in run.sheet["values"].get("assumed") or []):
            ov, off, hidden = run.call
            zero = _price(run.build, dict(ov, archers_focus_stacks=0), run.engine, off, hidden, run.removed).ev["dps_total"]
            low = min(low, zero)
            rows.append(("Archer's Focus not built up", min(zero, total), max(zero, total)))
        sources = simparse.helpless_sources(run.build) if cond["helpless"] is None else []
        if sources:
            sheet, sc, params = run.priced
            sc = dict(sc, target=dict(sc["target"], helpless_frac=simparse.helpless_whatif_frac(sources)))
            params = dict(params, interval_enabled="never")          # only the figure is read
            if run.trace["spec"]["kind"] == "caster":
                params["spells_params"] = {spell_models.NO_INTERVAL_KEY: True}
            helpless = damage.evaluate(sheet, run.engine, sc, params=params, build=run.build)["dps_total"]
            high = max(high, helpless)
            rows.append(("Target helpless part of the time", min(helpless, total), max(helpless, total)))
    return low, high, rows


def without_effect(run: Run, cond: dict, key: str, sub: str) -> bool:
    """True when the damage figure of ``run`` is the same without the debuff or the foe value ``sub`` of ``conditions[key]``."""
    from ddoengine import damage, scenario
    less = [x for x in cond[key] if x != sub] if key == "debuffs" else {k: v for k, v in cond[key].items() if k != sub}
    other = dict(cond, **{key: less})
    sheet, sc, params = run.priced
    sc = dict(sc, target=scenario.get(cond_mod.SCENARIO, **cond_mod.overrides(other))["target"])
    with damage.stance_memo(), damage.rotation_memo():
        dps = damage.evaluate(sheet, run.engine, sc, params=params, build=run.build)["dps_total"]
    return abs(dps - run.ev["dps_total"]) < 1e-9


def offered_stances(build) -> set:
    """Names of the stances the sheet of ``build`` offers."""
    from ddoengine import simparse
    sc = simparse._resolve_scenario(build, cond_mod.SCENARIO, simparse.DEFAULT_DURATION, {}, None, None, 1)[3]
    return {r["name"] for r in sheet_engine(build, sc)[1]["values"].get("stances_available") or []}


def worn_set(build, engine: str | None) -> str | None:
    """The gear set the report prices, found with one sheet (two when the weapon rule switches), without a damage evaluation."""
    from ddoengine import damage, scenario, simparse
    sc = scenario.get(cond_mod.SCENARIO)
    stats, sheet = sheet_engine(build, sc)
    try:
        _, sc2, _, _ = simparse._prefer_weapon_set(build, cond_mod.SCENARIO, {}, sc, sheet, engine)
    except damage.EngineUndetected:
        sc2 = sc
    return sc2.get("gear_set") or getattr(stats.gear, "gear_set", None)


def _listed(sheet: dict) -> list:
    """The stances a player can switch, without Reaper (the skull condition switches it)."""
    return [r for r in (sheet["values"].get("stances_available") or []) if r["name"] != "Reaper"]


#: groups whose stances can be on together
FREE_GROUPS = frozenset({"", None, "User", "Stances", "Metamagics"})
#: stances without a group that exclude each other (``IncompatibleStance`` of DDO Builder's Stances.xml; Rage, listed there too, is left alone)
COMBAT_MODES = frozenset({"Power Attack", "Precision", "Combat Expertise", "Defensive Fighting", "Resilience"})


def imbue_on(run: Run) -> str | None:
    """The imbue stance the figure stands for: the one switched on (saved in the build or by the request), else the one of the imbue the
    damage model counts, else None."""
    from ddoengine.damage import weapons
    listed = [r["name"] for r in _listed(run.sheet) if r.get("group") == "Imbue"]
    params = run.trace.get("params") or {}
    if not listed or params.get("imbue_choice") == "none":
        return None
    asked = set(getattr(run.build, "stances", None) or ()) | set(run.scenario.get("stances") or ())
    said = [n for n in listed if n in asked]
    if said:
        return said[0]
    vals = run.trace.get("vals") or {}
    control = vals.get("_imbue_control") or {}
    if control.get("choice") == "control":
        names = {damageview.ability_key(n) for n in control.get("owned") or ()}
        return next((n for n in listed if damageview.ability_key(n) in names), None)
    counted = damageview.counted_imbue(run.ev, run.trace)
    if counted:                                        # the row may name the stance of another tree: only those of this build
        counted = dict(counted, stances=[s for s in counted.get("stances") or () if s["name"] in listed])
    name = weapons.imbue_stance(counted, vals) if counted else None
    return name if name in listed else None


def stances_on(run: Run) -> set:
    """The stances that are on. One imbue at a time: the one the figure stands for, whatever the sheet switched on by itself."""
    on = set((run.sheet.get("context") or {}).get("stances") or ()) | {t["name"] for t in run.ev.get("toggles_on") or []}
    imbues = {r["name"] for r in _listed(run.sheet) if r.get("group") == "Imbue"}
    return (on - imbues) | ({imbue_on(run)} - {None})


def run(build, cond: dict, engine: str | None = None, removed: frozenset = frozenset()) -> Run:
    """Price ``build`` under the conditions. A toggle that repeats the automatic choice changes nothing; another one switches that
    stance or boost on or off and leaves the rest of the automatic choice as it is. ``removed``: weapon slots the request emptied."""
    from ddoengine import damage, scenario
    ov = cond_mod.overrides(cond)
    toggles = cond["toggles"]
    with damage.stance_memo(), damage.rotation_memo():
        first = _price(build, ov, engine, removed=removed)
        if not toggles:
            return first
        rows = {r["name"]: r for r in _listed(first.sheet)}
        unknown = sorted(set(toggles) - set(rows) - set(cond_mod.BOOST_TOGGLES))
        if unknown:
            raise ServiceError("bad_request", f"unknown toggle {texts.shown(unknown[0])} for this build", "use a name of conditions.toggles")
        auto = stances_on(first)
        boosts = dict(first.scenario.get("boosts") or {})
        wanted = {k: v for k, v in toggles.items() if v != (k in auto if k in rows else bool(boosts.get(cond_mod.BOOST_TOGGLES[k])))}
        off = {k for k, v in toggles.items() if not v and k in rows}          # also one that would only come on once another is off
        if not wanted and not off - auto:
            return first
        on = {k for k, v in wanted.items() if v and k in rows}
        ov2 = dict(ov)
        if on:
            ov2["stances"] = on | ({"Reaper"} if cond["skull"] else set())
        changed = {cond_mod.BOOST_TOGGLES[k]: v for k, v in wanted.items() if k in cond_mod.BOOST_TOGGLES}
        if changed:
            ov2["boosts"] = dict(scenario.get(cond_mod.SCENARIO)["boosts"], **changed)
        groups = {rows[k].get("group") for k in on} - FREE_GROUPS          # one stance per exclusive group
        kept_on = on | {k for k, v in toggles.items() if v}
        off |= {n for n, r in rows.items() if r.get("group") in groups and n not in kept_on}
        if on & COMBAT_MODES:
            off |= {n for n in COMBAT_MODES & set(rows) if n not in kept_on}
        imbues = {n for n, r in rows.items() if r.get("group") == "Imbue"}
        if off & imbues & auto and not on & imbues:        # the imbue in use is switched off, and no other one is on
            ov2["damage_params"] = dict(first.scenario.get("damage_params") or {}, imbue_choice="none")
        declared = list(getattr(build, "stances", None) or [])
        if off & set(declared):
            build = dataclasses.replace(build, stances=[x for x in declared if x not in off])
        out = _price(build, ov2, engine or first.engine, tuple(sorted(off)), tuple(sorted(off | on)), removed)
        out.on = tuple(sorted(on))
        out.ev["_gains"] = {t["name"]: t["gain"] for t in first.ev.get("toggles_on") or []}
        out.ev["_auto"] = auto
        out.proposed = first.proposed
        return out


def toggle_rows(state: Run, cond: dict) -> list:
    """``conditions.toggles`` of the answer: stances the build owns, then the boosts it owns."""
    ev, user = state.ev, cond["toggles"]
    on = stances_on(state)
    gains = ev.get("_gains") or {t["name"]: t["gain"] for t in ev.get("toggles_on") or []}
    out = []
    auto = ev.get("_auto", on)        # what is on with nothing switched by the request
    for r in _listed(state.sheet):
        name = r["name"]
        is_on = name in on
        if name in user:
            is_on = user[name]
        if r.get("group") == "Iconic" and name != state.build.race and not is_on and name not in user:
            continue                  # the stance of another iconic race
        out.append({"name": name, "label": texts.STANCE_LABELS.get(name, name), "group": r.get("group") or "Stances", "on": bool(is_on), "auto": name not in user,
                    "default": name in auto, "gain": round(gains[name], 4) if name in gains else None})
    owned = ((ev.get("extras") or {}).get("actives") or {}).get("owned") or []
    have = {"Haste Boost": any("Vistani" in str(a.get("id")) and a.get("kind") == "action_boost" for a in owned),
            "Epic Moment": any("Epic Moment" in str(a.get("id")) for a in owned),
            "Wellspring of Power": "Wellspring of Power" in (state.sheet["context"].get("feat_names") or {})}
    boosts = state.scenario.get("boosts") or {}
    listed = {r["name"] for r in out}
    for name, has in have.items():
        if (has or name in user) and name not in listed:
            from ddoengine import scenario
            flag = cond_mod.BOOST_TOGGLES[name]
            out.append({"name": name, "label": name, "group": "Boosts", "on": bool(user.get(name, boosts.get(flag))), "auto": name not in user,
                        "default": bool(scenario.get(cond_mod.SCENARIO)["boosts"].get(flag)), "gain": None})
    return out


def survival_block(build, cond: dict, engine: str, on: tuple = ()) -> dict:
    """``defence``: effective hit points at the chosen skull (6 when no skull is set), with the sheet, the role and the formula of the
    report's survival figures. ``on``: stances the request switched on; those it switched off are already gone from ``build``."""
    from ddoengine import scenario, score
    skull = cond["skull"] or 6
    sc = scenario.get("P_reaper", skull=skull, **cond_mod.sheet_overrides(cond))
    if on:
        sc["stances"] = set(sc["stances"]) | set(on)
    role = score.ROLE_OF_ENGINE.get(engine, "melee")
    sheet, _ = score._tank_view(build, sc, score.compute_sheet(build, sc), engine, False)      # as the report prices a tank
    v = sheet["values"]
    _check_sheet(v, sc)
    ehp = score.ehp_at(sheet, skull, role)
    parts = [{"label": label, "value": round(float(v.get(k) or 0), 2)} for label, k in
             (("Hit Points", "hp"), ("Armor Class", "ac"), ("PRR", "prr"), ("MRR", "mrr_eff"), ("Dodge %", "dodge_eff"),
              ("Concealment %", "concealment"), ("Fortification %", "fortification"))]
    level = ehp["level"] if role == "melee" else "D"
    rows = []
    for key, label in (("phys", "Physical"), ("mag", "Magical"), ("mix", "Physical and magical")):
        value = round(float(ehp[key]))
        rows.append({"key": key, "label": label, "ehp": value, "lo": value, "hi": value, "evidence": level,
                     "parts": parts if key == "phys" else []})
    note = (f"Survival is counted with Reaper on at skull {skull}, with the stances saved in the build and those you switch on here. "
            "What the damage figure switches on by itself is not applied, and Reaper bonuses are, so Hit Points, Armor Class and the "
            "other figures below can differ from the stats.")
    return {"skull": skull, "note": note, "note_code": "survival_basis", "rows": rows}


#: Words of the legality checker that mean nothing to a player, and what is said instead.
_PLAIN = ((", DDO Builder's formula", ""), (" (judged on the declared ranks)", ""), (" not found in the cache", " is not in the game data this site uses"),
          ("; not declared, so not counted:", "; the file does not state these, so they are not counted:"), ("feat slot(s) empty:", "empty feat slot:"),
          ("no gear lines", "The file lists no gear."))


def _plain(text: str) -> str:
    for old, new in _PLAIN:
        text = text.replace(old, new)
    return text[:1].upper() + text[1:]


def homeless_last(build, data=None):
    """``build`` for the checker: the feats whose slot kind the character no longer has at their level are listed last, so that they
    do not take the slot of a feat that still has its own (a change of race drops the Human bonus slot, not Power Attack)."""
    from ddoengine import legal
    free = collections.Counter((s["level"], s["type"]) for s in legal.feat_slots(build, data))
    kept, homeless = [], []
    for f in build.feats or []:
        key = (f.get("level"), f.get("slot"))
        if not key[0] or not key[1] or f.get("special"):
            kept.append(f)
        elif free[key] > 0:
            free[key] -= 1
            kept.append(f)
        else:
            homeless.append(f)
    return dataclasses.replace(build, feats=kept + homeless) if homeless else build


def class_skill_levels(build, data, skill: str, heroic: int) -> list:
    """For each of the first ``heroic`` levels of ``build``: whether the class taken there has ``skill``."""
    from ddoengine.stats.base import _SKILL_ALIASES
    names = (skill,) + tuple(_SKILL_ALIASES.get(skill, ()))
    return [any(n in ((data.classes.get(x) or {}).get("class_skills") or ()) for n in names)
            for x in list(build.classes_by_level or [])[:heroic]]


def _over_ranks(build, data) -> dict:
    """``{skill: (excess, first level, ranks, cap)}`` of the skills with more ranks than level + 3 (half of it before a class has had
    the skill)."""
    grid = (build.raw or {}).get("skills_grid")
    out: dict = {}
    for skill, points in (grid.items() if isinstance(grid, dict) else ()):
        total, had = 0, False
        for at, own in enumerate(class_skill_levels(build, data, skill, min(int(build.level or 0), character.HEROIC))):
            had = had or own
            spent = points[at] if at < len(points or ()) else 0
            total += (spent if isinstance(spent, (int, float)) else 0) * (1 if own else 0.5)
            cap = at + 4 if had else (at + 4) / 2
            if total > cap:
                worst = out.get(skill)
                if worst is None:
                    out[skill] = (total - cap, at + 1, total, cap)
                elif total - cap > worst[0]:
                    out[skill] = (total - cap,) + worst[1:]
    return out


def over_caps(build, data, opened=None) -> list:
    """The findings the checker does not make, in its form: a level above the game's cap and skill ranks above the highest a level
    allows. ``opened``: the build as opened, whose own excess of ranks is what its file says and not a change to report."""
    out = []
    if int(build.level or 0) > character.LEVEL_CAP:
        out.append({"code": "level.cap", "subject": "level", "detail": {"have": int(build.level), "max": character.LEVEL_CAP}})
    before = {} if opened is None else _over_ranks(opened, data)
    for skill, (excess, level, ranks, cap) in _over_ranks(build, data).items():
        if skill not in before or excess > before[skill][0]:
            out.append({"code": "skill.cap", "subject": skill,
                        "detail": {"level": level, "ranks": texts.number(ranks), "max": texts.number(cap)}})
    return [dict(v, message="", severity="error") for v in out]


def rules_view(build, slots: dict, filigrees: dict | None = None, extra: tuple = ()) -> dict:
    """``rules``: the legality findings of the worn gear and the build, in a player's words, with the slot when the text names a worn
    item. ``notes`` are the findings the checker does not hold to be errors. ``budgets``: a point total it found exceeded.
    ``filigrees``: the gear value, to say when more filigrees are listed than there is room for: a note, as the checker holds it
    to be a warning and the pages of the library say the same."""
    from ..rules import rules_block
    from .gearview import FILIGREE_LIMITS
    block = rules_block(homeless_last(build) if build is not None else build)
    errors, notes, budgets, ranks = [], [], [], []
    for v in extra:                                     # :func:`over_caps`
        said = texts.problem(v["code"], dict(v["detail"], subject=v["subject"]))
        errors.append({"text": str(said), "slot": "", "code": said.code})
    for kind, a in (("weapon", "a weapon"), ("artifact", "an artifact")):
        used = sum(1 for f in (filigrees or {}).get(f"{kind}_filigrees") or [] if f)
        if used > FILIGREE_LIMITS[kind]:
            notes.append({"text": f"{used} {kind} filigrees are listed, and {a} holds at most {FILIGREE_LIMITS[kind]}.", "slot": "Filigrees",
                          "code": "filigree.count"})
    if block["status"] == "not_checked":
        return {"ok": True, "errors": errors,
                "notes": notes + [{"text": "The rules were not checked for this build.", "slot": "", "code": "rules_not_checked"}]}
    for c in block["checks"]:
        text, params = c["text"].split("\nFix:")[0].strip(), c["params"]
        if c["severity"] == "info" or c["code"].startswith("meta."):
            continue
        subject = str(params.get("subject") or "")
        slot = subject if subject in slots else next((s for s, item in slots.items() if item and item in text), "")
        if c["code"] == "dp.budget" and "spent" in params:
            budgets.append({"label": "Destiny points", "used": params["spent"], "limit": params["avail"]})
        if c["code"] == "item.rank_legacy":
            ranks.append(f"{text.rsplit(': ', 1)[0]} ({params.get('declared')} of {params.get('max')})")
            continue
        (errors if c["severity"] == "error" else notes).append({"text": _plain(text), "slot": slot, "code": c["code"]})
    if ranks:
        notes.append({"text": "More ranks than the game now allows, counted as the file has them: " + ", ".join(ranks) + ".", "slot": "",
                      "code": "item.rank_legacy"})
    out = {"ok": not errors, "errors": errors[:40], "notes": notes[:40]}
    if budgets:
        out["budgets"] = budgets
    return out
