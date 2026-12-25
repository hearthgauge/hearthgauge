"""The fight conditions of a request: defaults, checks, the scenario overrides they mean, and the target list.

The defaults add no override at all, so the state of an unchanged build is priced exactly as the report prices it (``P_played``)."""
from __future__ import annotations

from ..errors import ServiceError
from . import buffs, texts

SCENARIO = "P_played"
#: key -> (data/targets file, label, note)
TARGETS = {
    "dummy": ("training_dummy", "Training dummy", "Fortification 100, nothing else. The default."),
    "trash": ("legendary_trash", "Legendary Elite monster", "A living monster with no Fortification."),
    "trash_crit_immune": ("legendary_trash_crit_immune", "Legendary Elite undead or construct", "Fortification 100."),
    "boss": ("legendary_raid_boss", "Raid boss", "Fortification 175 by default; player reports range from 100 to 185."),
    "purple": ("experiment_y", "Named boss (Experiment Y)", "Fortification 175, assumed."),
    "giant": ("horde_giant", "Named giant", "Fortification 175, assumed."),
    "ettin": ("ettin_test", "Ettin", "Fortification 175, assumed; single target."),
}
DEFAULTS = {"target": "dummy", "skull": 0, "fortification": None, "targets": 1, "fight_s": 60, "helpless": None, "toggles": {}}
#: keys without a default: absent or empty they are left out of the conditions, which then read as before (:mod:`buffs`)
OPTIONAL = ("buffs", "debuffs", "guild_level", "foe", "bonus")
#: toggle name -> boost flag of the scenario
BOOST_TOGGLES = {"Action Boost": "action_boost", "Haste Boost": "vistani_haste_boost", "Epic Moment": "epic_moment",
                 "Wellspring of Power": "wellspring"}


def _number(out: dict, key: str, lo: float, hi: float, integer: bool, optional: bool = False) -> None:
    v = out[key]
    if v is None and optional:
        return
    bad = isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi or (integer and v != int(v))
    if bad:
        raise ServiceError("bad_request", f"conditions.{key} must be {'a whole number' if integer else 'a number'} from {lo:g} to {hi:g}",
                           "send a value in that range")
    out[key] = int(v) if integer else float(v)


def normalise(value) -> dict:
    """The request's conditions completed with the defaults; raises ``bad_request`` on an unknown key or a value out of range."""
    if value is not None and not isinstance(value, dict):
        raise ServiceError("bad_request", "conditions must be an object", "send an object or nothing")
    value = value or {}
    unknown = sorted(set(value) - set(DEFAULTS) - set(OPTIONAL))
    if unknown:
        raise ServiceError("bad_request", f"unknown condition {texts.shown(unknown[0])}", f"use {sorted(DEFAULTS) + list(OPTIONAL)}")
    out = dict(DEFAULTS, **{k: v for k, v in value.items() if k in DEFAULTS})
    extra = buffs.normalise(value)
    if not isinstance(out["target"], str) or out["target"] not in TARGETS:
        raise ServiceError("bad_request", f"unknown target {texts.shown(out['target'])}", f"use one of {sorted(TARGETS)}")
    _number(out, "skull", 0, 10, True)
    _number(out, "fortification", 0, 400, False, optional=True)
    _number(out, "targets", 1, 20, True)
    _number(out, "fight_s", 10, 600, False)
    _number(out, "helpless", 0, 1, False, optional=True)
    toggles = out["toggles"] or {}
    if not isinstance(toggles, dict) or len(toggles) > 60 or not all(isinstance(k, str) and isinstance(v, bool) for k, v in toggles.items()):
        raise ServiceError("bad_request", "conditions.toggles must map names to true or false", 'send e.g. {"Rage": false}')
    out["toggles"] = dict(toggles)
    out["fight_s"] = int(out["fight_s"]) if out["fight_s"] == int(out["fight_s"]) else out["fight_s"]
    out.update(extra)
    return out


def overrides(cond: dict) -> dict:
    """``scenario.get('P_played', **...)`` overrides of the conditions, without the toggles; empty for the defaults."""
    ov: dict = {}
    if cond["target"] != DEFAULTS["target"]:
        ov["target_profile"] = TARGETS[cond["target"]][0]
    if cond["skull"]:
        ov["skull"] = cond["skull"]
    if cond["fortification"] is not None:
        ov["fort"] = cond["fortification"]
    if cond["targets"] != 1:
        ov["n_targets"] = cond["targets"]
    if cond["fight_s"] != DEFAULTS["fight_s"]:
        ov["fight_s"] = float(cond["fight_s"])
    if cond["helpless"] is not None:
        ov["target"] = {"helpless_frac": cond["helpless"]}
    extra = buffs.overrides(cond)
    if "target" in extra:
        extra["target"] = dict(ov.get("target") or {}, **extra["target"])
    ov.update(extra)
    return ov


def sheet_overrides(cond: dict) -> dict:
    """The overrides of the conditions that change the sheet of any scenario: buffs, own bonuses and guild level."""
    return {k: v for k, v in buffs.overrides(cond).items() if k in ("buffs", "guild_level")}


def target_list() -> list:
    """The targets the page offers."""
    return [{"key": k, "label": label, "note": note} for k, (_, label, note) in TARGETS.items()]
