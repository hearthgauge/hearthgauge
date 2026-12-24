"""Sheet-only caster price (tier 1 of the generator): class levels and metamagics read from a sheet, sheet_rotation. Depends on spellbook, eldritch, options, solver, rotation.
"""
from __future__ import annotations

from .params import _defaults
from .tables import rules
from .spellbook import apply_rotation, owned_spells, resolve_rotation
from .eldritch import _override_dice, eb_aura_alternative, eb_best_essence, eb_shape_table
from .options import _drained, build_options, resolve_regen, sp_pool
from .solver import solve_fluid, sp_binding
from .rotation import _SheetBuild, _ambush_spec, _eb_shots, spell_rotation


def sheet_class_levels(sheet: dict) -> dict:
    """Spell-casting class levels of a StatSheet (``context.class_levels``, without the Epic / Legendary pseudo classes), {} when the sheet has none
    (synthetic reference profile, declared stats)."""
    ctx = (sheet or {}).get("context") if isinstance(sheet, dict) else None
    cl = (ctx or {}).get("class_levels") or {}
    unlock = rules()["unlock_spell_level"]
    return {c: int(n) for c, n in cl.items() if c in unlock and c != "_doc" and n}


def sheet_metamagics(sheet: dict) -> tuple | None:
    """Damage metamagics a StatSheet owns, from ``context.feat_names`` ("Empower Spell"...): a tuple in the order of ``PARAMS['metamagics']``,
    or None when the sheet carries no feat list (synthetic reference profile, declared stats: then the default metamagics apply)."""
    ctx = (sheet or {}).get("context") if isinstance(sheet, dict) else None
    names = (ctx or {}).get("feat_names")
    if not isinstance(names, dict):
        return None
    return tuple(m for m in ("Empower", "Maximize", "Intensify", "Quicken") if f"{m} Spell" in names)


def _default_loader(ref):
    from .. import simparse                       # lazy: test_spells needs no simparse import at module level (design 5.3.3)
    return simparse.load_build(ref)


def _sheet_full_result(build, sheet: dict, duration: float, n_targets: int, scenario: dict | None, params: dict | None, mm: tuple) -> dict:
    """``sheet_rotation`` when a build is known: the full ``spell_rotation`` result in the sheet-only shape, with ``mode: "full"``."""
    r = spell_rotation(build, sheet, float(duration), n_targets, scenario=scenario, params=params, interval=False, _fast=True)
    top = sorted(((x["spell"], x["dps"]) for x in r["per_spell"]), key=lambda kv: -kv[1])[:5]
    return {"dps": r["dps"], "duration": float(duration), "sp": {"pool": r["sp"]["pool"], "used": r["sp"]["used"], "budget": r["sp"]["budget"], "limited": r["sp"]["limited"]},
            "top": [(k, v / r["dps"] if r["dps"] else 0.0) for k, v in top], "n_options": len(r["per_spell"]), "owned": len(r["owned"]), "metamagics": list(mm),
            "mode": "full", "signature": []}


def _sheet_eb_option(duck, sheet: dict, P: dict, R: dict, vals: dict, scenario: dict | None, class_levels: dict, n_targets: int, opts: list, sig: list) -> str | None:
    """Signature option of a Warlock / Acolyte of the Skin sheet: the best Eldritch Blast shape with the sheet-model enhancement dice, appended to ``opts`` and ``sig``.
    Returns the other shape to try when the table kept the Aura (``eb_aura_alternative``, engine loop 104), else None."""
    _override_dice(P["eb_dice_override"]) or _override_dice(vals.get("eb_dice_override"))
    shots, _src = _eb_shots(P, R, vals)
    ess = eb_best_essence(duck, sheet, params=P, scenario=scenario, class_levels=class_levels)
    dd = dict(ess["shot"]["dice"])
    if not dd.get("override"):
        pri = rules()["eb"]["sheet_model_enh_dice"]
        extra6 = P["sheet_enh_dice"] if P["sheet_enh_dice"] is not None else pri["d6"]
        dd["d6"] = dd["d6"] + int(extra6)
        dd["d8"] = dd["d8"] + int(pri["d8"])
    shp = eb_shape_table(duck, sheet, params=P, scenario=scenario, n_targets=n_targets, shots_per_s=shots, dice=dd, essence=ess["shot"]["essence"])
    ch = shp["choice"]
    if ch["shot"]["damage"] > 0:
        opts.append({"spell": "Eldritch Blast", "via": "eb", "metas": [], "damage": ch["shot"]["damage"] * ch["targets"], "cast_s": ch["period_s"], "cast_class": "eb", "sp": 0.0,
                     "cooldown": 0.0, "group": "eb", "projectiles": 1, "cl": 0, "targets": ch["targets"], "extra": [], "dot": False, "rank": None, "must": False})
        sig.append("Eldritch Blast")
    return eb_aura_alternative(shp, P)


def sheet_rotation(sheet: dict, class_levels: dict, *, metamagics=None, duration: float = 30.0, scenario: dict | None = None,
                   params: dict | None = None, n_targets: int = 1, only=None, signature: bool = True, build=None, build_ref=None, loader=None) -> dict:
    """Sheet-only caster rotation (tier 1 of the generator): the spells the class levels unlock, priced from the sheet and solved as a fluid LP.

    Uses what a StatSheet carries: Spell Power, spell crit chance and damage of the ELEMENT of every spell (a Pale Master's Necrotic Ray is priced with
    Negative Spell Power, a Water Savant's Polar Ray with Cold), caster level per class (or ``spell_cl`` per spell when the sheet exports it) and the Epic / Legendary
    Knowledge cap (``level``), the metamagic feats of the sheet's feat list (a build without Maximize Spell loses +100 Spell Power, one without Quicken the faster cast), the SP
    pool (``sp_max`` / ``sp``), ``sp_cost_pct`` / ``sp_cost_reduction``, the window regeneration and the scenario target (MRR, Reaper, vulnerability).

    Round 7 (design Q9): **signature options** (``signature=True``) that a sheet and its class levels do show: the Eldritch Blast stream for Warlock / Acolyte of the Skin
    levels (dice from the class and Epic / Legendary tables of the feat list; enhancement dice, Consume / Stricken and mantles stay invisible), Magical Ambush for Arcane
    Trickster levels with sneak dice (scale 50 % of Force Spell Power: Master of Trickery is invisible), Arcane Initiate when the feat list has the past life. What it still
    cannot see: enhancement / destiny SLAs (Moon's Shadow, Epic Strikes), Ruin feats, documented rotations (all in ``spell_rotation``).
    **Build known**: with ``build`` (or ``build_ref`` loaded through ``loader``, default ``simparse.load_build`` imported lazily) the full ``spell_rotation`` prices the
    build and its result is returned in the same shape with ``mode: "full"``.

    ``only``: restrict the pool to these spell names (the engine reference profile prices its default rotation spell only).
    **Rotation given** (``params['sheet_rotation_spells']``, its own key: the generic ``rotation`` that leveling plans put in the scenario does not restrict the sheet model; a spell-name list, a registry key or a spec of ``spellbook.resolve_rotation``; default None = unchanged): the pool is the
    OWNED CLASS spells the rotation names (``apply_rotation``, same ``not_owned`` / ``unmatched`` reporting, returned under ``rotation``); Eldritch Blast and Magical Ambush
    stay only when the rotation names them. It prices from the sheet alone, so it has no SLAs, tree procs or Epic Strikes (the build model has them).

    Returns {dps, duration, sp {pool, used, budget, limited}, top [(spell, share)], n_options, owned, metamagics, mode, signature: [names]}."""
    P = _defaults(params)
    R = rules()
    vals = sheet.get("values", sheet)
    if build is None and build_ref is not None:
        build = (loader or _default_loader)(build_ref)
    mm = tuple(metamagics) if metamagics is not None else tuple(P["metamagics"])
    if build is not None:
        return _sheet_full_result(build, sheet, duration, n_targets, scenario, params, mm)
    duck = _SheetBuild(sheet, class_levels)
    sig: list = []
    own_all = owned_spells(duck if (signature and not only) else None, class_levels)       # signature: the feat list shows Arcane Initiate
    rot = resolve_rotation(P["sheet_rotation_spells"], P["rotation_policy"]) if P.get("sheet_rotation_spells") is not None else None
    own, rep = apply_rotation(own_all, rot, P, R)
    own = dict(own)
    named = set(rot["names"]) if rot is not None else set()      # a given rotation keeps the signature options it names only
    if only:
        own = {k: v for k, v in own.items() if k in set(only)}
    T = float(duration)
    amb = None
    if signature and not only and P["ambush_in_sheet_model"] and class_levels.get("Arcane Trickster") and (rot is None or "Magical Ambush" in named):
        amb = _ambush_spec(duck, sheet, P, scenario)
        if amb:
            sig.append("Magical Ambush")
    if "Arcane Initiate" in own:
        sig.append("Arcane Initiate")
    opts = build_options(sheet, own, params=P, n_targets=n_targets, scenario=scenario, allowed_metas=mm, ambush=amb, window_s=T)
    alt_shape = None
    if signature and not only and (class_levels.get("Warlock") or class_levels.get("Acolyte of the Skin")) and (rot is None or "Eldritch Blast" in named):
        alt_shape = _sheet_eb_option(duck, sheet, P, R, vals, scenario, class_levels, n_targets, opts, sig)
    pool = sp_pool(vals, P)
    pool = pool if pool > 0 else 1e12
    stated, passive = resolve_regen(vals, P, scenario, T, None)
    pool_s = pool + P["burst_sp"]
    regen_s = _drained(stated + passive, pool_s, T, P)
    sol = solve_fluid(opts, T, pool_s, regen_s)
    if alt_shape:                    # the Aura blocks the caster 5 s per cast: keep the shape whose solved plan is higher (engine loop 104)
        opts2 = [o for o in opts if o.get("via") != "eb"]
        _sheet_eb_option(duck, sheet, dict(P, eb_shape=alt_shape), R, vals, scenario, class_levels, n_targets, opts2, [])
        sol2 = solve_fluid(opts2, T, pool_s, regen_s)
        if sol2["damage"] > sol["damage"]:
            opts, sol = opts2, sol2
    _sp_budget = (pool_s if pool < 1e11 else pool) + regen_s * T           # the budget the solver used: burst SP and the plan's drain included (engine loop 90)
    per: dict = {}
    for i, x in sol["casts"].items():
        o = opts[i]
        dm = o["aura"][0] * min(o["aura"][1], T) if o.get("aura") else o["damage"]      # a persistent aura is credited its window seconds (engine loop 104)
        per[o["spell"]] = per.get(o["spell"], 0.0) + dm * x / T
    top = sorted(per.items(), key=lambda kv: -kv[1])[:5]
    dps = sol["damage"] / T
    out = {"dps": dps, "duration": T, "sp": {"pool": pool, "used": sol["sp_used"], "budget": _sp_budget, "limited": sp_binding(sol, _sp_budget)},
           "top": [(k, v / dps if dps else 0.0) for k, v in top], "n_options": len(opts), "owned": len(own), "metamagics": list(mm), "mode": "sheet", "signature": sig,
           "regen": {"stated": stated, "passive": passive}}
    if rot is not None:                       # key present only for a given rotation: the default result keeps its exact shape
        out["rotation"] = {"mode": rep["mode"], "source": rep["source"], "kept": list(rep["kept"]), "not_owned": list(rep["not_owned"]), "unmatched": list(rep["unmatched"])}
    return out
