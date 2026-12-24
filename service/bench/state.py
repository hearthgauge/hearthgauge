"""Price one state: the sheet engine, the damage evaluation as the report does it (``P_played``), toggles, survival and rules."""
from __future__ import annotations

import dataclasses

from ..errors import ServiceError
from . import conditions as cond_mod
from . import damageview, texts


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
    return Run(build, sc, stats, sheet, chosen, proposed or chosen, ev, trace, removed=removed, priced=(priced, priced_sc, params),
               call=(ov, off, hidden))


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


def _on(run: Run) -> set:
    return set((run.sheet.get("context") or {}).get("stances") or ()) | {t["name"] for t in run.ev.get("toggles_on") or []}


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
        auto = _on(first)
        boosts = dict(first.scenario.get("boosts") or {})
        wanted = {k: v for k, v in toggles.items() if v != (k in auto if k in rows else bool(boosts.get(cond_mod.BOOST_TOGGLES[k])))}
        if not wanted:
            return first
        on = {k for k, v in wanted.items() if v and k in rows}
        off = {k for k, v in wanted.items() if not v and k in rows}
        ov2 = dict(ov)
        if on:
            ov2["stances"] = on | ({"Reaper"} if cond["skull"] else set())
        changed = {cond_mod.BOOST_TOGGLES[k]: v for k, v in wanted.items() if k in cond_mod.BOOST_TOGGLES}
        if changed:
            ov2["boosts"] = dict(scenario.get(cond_mod.SCENARIO)["boosts"], **changed)
        groups = {rows[k].get("group") for k in on} - {"", None, "User", "Stances"}       # one stance per exclusive group
        off |= {n for n, r in rows.items() if r.get("group") in groups and n not in on}
        declared = list(getattr(build, "stances", None) or [])
        if off & set(declared):
            build = dataclasses.replace(build, stances=[x for x in declared if x not in off])
        out = _price(build, ov2, engine or first.engine, tuple(sorted(off)), tuple(sorted(off | on)), removed)
        out.on = tuple(sorted(on))
        out.ev["_gains"] = {t["name"]: t["gain"] for t in first.ev.get("toggles_on") or []}
        out.ev["_auto"] = auto
        out.proposed = first.proposed
        return out


def _idle_imbues(state: Run) -> set:
    """Imbue stances whose switch changes no figure: the damage model counts the best imbue the build owns, switched on or not. With a
    control imbue (Paralyzing Arrows ...) the stances choose between it and the damage imbue, so every switch is kept."""
    vals = state.trace.get("vals") or {}
    if vals.get("_imbue_control"):
        return set()
    return {damageview.ability_key(c.get("name")) for c in vals.get("_imbue_candidates") or []}


def toggle_rows(state: Run, cond: dict) -> list:
    """``conditions.toggles`` of the answer: stances the build owns, then the boosts it owns."""
    ev, user = state.ev, cond["toggles"]
    on = _on(state)
    gains = ev.get("_gains") or {t["name"]: t["gain"] for t in ev.get("toggles_on") or []}
    out = []
    auto = ev.get("_auto", on)        # what is on with nothing switched by the request
    idle = _idle_imbues(state)
    for r in _listed(state.sheet):
        name = r["name"]
        if r.get("group") == "Imbue" and damageview.ability_key(name) in idle:
            continue
        is_on = name in on
        if name in user:
            is_on = user[name]
        if r.get("group") == "Iconic" and name != state.build.race and not is_on and name not in user:
            continue                  # the stance of another iconic race
        out.append({"name": name, "group": r.get("group") or "Stances", "on": bool(is_on), "auto": name not in user,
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
            out.append({"name": name, "group": "Boosts", "on": bool(user.get(name, boosts.get(flag))), "auto": name not in user,
                        "default": bool(scenario.get(cond_mod.SCENARIO)["boosts"].get(flag)), "gain": None})
    return out


def survival_block(build, cond: dict, engine: str, on: tuple = ()) -> dict:
    """``defence``: effective hit points at the chosen skull (6 when no skull is set), with the sheet, the role and the formula of the
    report's survival figures. ``on``: stances the request switched on; those it switched off are already gone from ``build``."""
    from ddoengine import scenario, score
    skull = cond["skull"] or 6
    sc = scenario.get("P_reaper", skull=skull)
    if on:
        sc["stances"] = set(sc["stances"]) | set(on)
    role = score.ROLE_OF_ENGINE.get(engine, "melee")
    sheet, _ = score._tank_view(build, sc, score.compute_sheet(build, sc), engine, False)      # as the report prices a tank
    ehp = score.ehp_at(sheet, skull, role)
    v = sheet["values"]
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


def rules_view(build, slots: dict, filigrees: dict | None = None) -> dict:
    """``rules``: the legality findings of the worn gear and the build, in a player's words, with the slot when the text names a worn
    item. ``notes`` are the findings the checker does not hold to be errors. ``budgets``: a point total it found exceeded.
    ``filigrees``: the gear value, to say when more filigrees are listed than there is room for: a note, as the checker holds it
    to be a warning and the pages of the library say the same."""
    from ..rules import rules_block
    from .gearview import FILIGREE_LIMITS
    block = rules_block(build)
    errors, notes, budgets, ranks = [], [], [], []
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
