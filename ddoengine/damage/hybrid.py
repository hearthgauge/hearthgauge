"""A build that swings a weapon and casts: the weapon side of a caster's fight, offered to the spell rotation.

A caster engine used to price spells only, so a Sorcerer with a weapon-fighting line, Improved Critical and Eldritch Knight strikes was shown as if
the weapon stayed on the belt. Here the matching weapon engine prices the build's plain swings (auto, sneak, imbue, weapon procs, extra targets) and its
special weapon attacks, and ``spells.rotation`` weighs them against the spells for the same second: a swing is a filler with no cost and no cooldown,
a special attack is an option with its own cooldown. The solver keeps the better of the plans with and without the weapon, so the figure is never below
the spells alone.

Levels: the prices are those of the weapon engine (same levels); that a cast takes the time of the swings it replaces is level D (no capture in the
repository says that a cast lets the swing go on).

Depends on core, detect, evaluation; ``evaluate`` hands itself over (it lives in the package namespace).
"""
from __future__ import annotations

import re

from .core import _f, _g
from .evaluation import _actives_module
from .detect import _melee_style, _style_chain_depth, _weapon_family

#: A caster is priced as a hybrid when it holds a real melee weapon and took at least this many feats of a weapon style, or an Improved Critical and this many
#: ranks in Eldritch Knight: a pure caster holds a weapon for its bonuses only, and may buy Eldritch Knight for its Spell Power [D, 2026-12-27; library: the
#: chain depths are 0-1 for pure casters, 2-4 for the hybrids; four casters with 15 to 22 ranks and no weapon feat never swing]
MIN_STYLE_CHAIN = 2
MIN_EK_RANKS = 15
#: Shortest time an option may take in the solver: a special attack that takes no action of its own still needs its click [D, 2026-12-27]
MIN_OPTION_S = 0.05


def weapon_engine(build, vals: dict) -> str | None:
    """The melee engine of the weapon side of a caster build, or None when the build does not fight with a weapon (see MIN_STYLE_CHAIN)."""
    weapon = vals.get("weapon_main") or {}
    if build is None or weapon.get("dice_n") is None or _weapon_family(weapon) in ("bow", "crossbow", "repeater", "thrower"):
        return None
    feats = " ".join(f.get("name", "") for f in _g(build, "feats", []) or [])
    ranks = sum(_f(e.get("ranks"), 1.0) for e in _g(build, "enhancements", []) or [] if str(e.get("tree") or "").startswith("Eldritch Knight"))
    if _style_chain_depth(feats) < MIN_STYLE_CHAIN and not (ranks >= MIN_EK_RANKS and "Improved Critical" in feats):
        return None
    return "handwraps" if _weapon_family(weapon) == "handwraps" else _melee_style(weapon, vals, build, feats)


def _option(name: str, damage: float, cast_s: float, cooldown: float, group: str, targets: float, sp: float = 0.0, ki: float = 0.0) -> dict:
    """One weapon option in the shape of ``spells.options`` (via 'weapon': never counted as a spell cast)."""
    o = {"spell": name, "via": "weapon", "metas": [], "damage": damage, "cast_s": max(cast_s, MIN_OPTION_S), "cast_class": "weapon", "sp": sp, "cooldown": cooldown,
         "group": group, "projectiles": 1, "cl": 0, "targets": targets, "extra": [], "dot": False, "rank": None, "must": False}
    return dict(o, ki=ki) if ki > 0 else o


def weapon_side(evaluate, sheet: dict, vals: dict, scenario: dict, params: dict | None, build, data, n_targets: int) -> dict | None:
    """The weapon side of a caster build: ``{engine, swing_dps, swing_s, options, ev, trace}``, None when it has none
    (``ev`` and ``trace``: the evaluation of the swings alone, for a reader that explains them).

    ``options`` starts with 'Weapon swings' (one swing slot of the weapon engine's plain DPS), then the special attacks that hit with the weapon
    (``actives.weapon_attacks``); spell-like actives stay with the spell model, which prices them already."""
    engine = weapon_engine(build, vals)
    if engine is None:
        return None
    trace: dict = {}
    plain = evaluate(sheet, engine, scenario, None, dict(params or {}, include_actives=False, interval_enabled="never"), build=build, data=data, trace=trace)
    dps = float(plain["dps_total"])
    if dps <= 0:
        return None
    side = dict(trace["sheet"], values=trace["vals"]) if isinstance(trace["sheet"].get("values"), dict) else {"values": trace["vals"]}
    base = dict(plain, terms=dict(plain["terms"]))
    anim_s, attacks = _actives_module().weapon_attacks(build, side, engine, data, scenario=trace["scenario"], baseline=base, n_targets=n_targets,
                                             params=dict(trace["params"]["actives_params"] or {}) or None)
    options = [_option("Weapon swings", dps * anim_s, anim_s, 0.0, "weapon", 1.0)]
    options[0]["open_dps"] = sum(u["impact_dps"] for u in plain.get("procs_unpriced") or [] if u.get("unsourced_semantics"))      # what the low end of the range leaves out
    for a in attacks:
        name = re.sub(r"^[^:(]*: ", "", a["name"])
        options.append(_option(name, a["dmg_multi"] if n_targets > 1 else a["dmg_single"], a["anim_s"], a["cooldown_s"],
                               a["group"] or f"weapon:{a['id']}", a["targets_hit_multi"] if n_targets > 1 else 1.0, a["sp_cost"], a["ki_cost"]))
    return {"engine": engine, "swing_dps": dps, "swing_s": anim_s, "options": options, "ev": plain, "trace": trace}


def summary(side: dict, model: dict) -> dict:
    """What the solved fight does with the weapon: ``{engine, swing_dps, weapon_dps, weapon_share, weapon_time_share, spells_only_dps, long_share}``;
    ``long_share`` is the weapon's share in the sustained window (None in a variant run, which solves no other window)."""
    rows = [r for r in model["per_spell"] if r["via"] == "weapon"]
    dps, total = sum(r["dps"] for r in rows), float(model["dps"])
    time_s = sum(r["casts"] * float(r.get("cast_s") or 0.0) for r in rows)
    long = (model.get("windows") or {}).get("sustained") or {}
    long_share = long["weapon_dps"] / long["dps"] if long.get("dps") and "weapon_dps" in long else None
    return {"engine": side["engine"], "swing_dps": side["swing_dps"], "weapon_dps": dps, "weapon_share": dps / total if total else 0.0, "long_share": long_share,
            "weapon_time_share": time_s / model["duration"] if model["duration"] else 0.0, "spells_only_dps": model.get("spells_only_dps"),
            "evidence": "D"}


#: Starts of the lines a pure caster carries, false for a build whose swings and special attacks are in the rotation
_CASTER_ONLY_NOTES = ("procs.py: weapon procs are not priced for caster engines", "'actives' term (level C) NOT MODELLED")


def notes(lines: list) -> list:
    """The assumption lines of a hybrid build: those that say its weapon is not priced are replaced by what is and is not."""
    return [x for x in lines if not str(x).startswith(_CASTER_ONLY_NOTES)] + [
        "hybrid build: weapon procs are in the weapon swings, special weapon attacks are in the rotation on their cooldown; NOT priced: weapon buffs with a "
        "click of their own and the debuffs its attacks put on the target [D]"]
