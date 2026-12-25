"""``assumptions``: the parameters that move the figure of this build, with a clean label, value, evidence letter and range."""
from __future__ import annotations

from . import buffs, texts

_PHYSICAL = ("cycle_bonus", "hit_chance", "p_confirm")
_SPELL = ("cast_s", "cast_uptime", "spell_crit_form", "crit_applies_to_fort", "save_chance_default", "sp_regen_sustained_per_s",
          "debuff_mult")


def _keys(ev: dict, trace: dict) -> list:
    spec, vals = trace["spec"], trace["vals"]
    if spec["kind"] == "caster":
        return list(_SPELL)
    style, melee = spec["style"], spec["kind"] == "melee"
    keys = list(_PHYSICAL) if melee else ["hit_chance", "p_confirm"]
    if melee and style != "handwraps" and (vals.get("doublestrike") or 0) > 100:
        keys.append("ds_model")
    if ev["terms"]["sneak"]:
        keys += ["sneak_frac", "sneak_die"]
    if ev["terms"]["imbue"]:
        keys.append("imbue_crits")
    keys += {"bow": ["bow_81_4_factor", "ranged_special_doubleshot"], "thrower": ["thrower_81_4_factor", "ranged_special_doubleshot"],
             "repeater": ["repeater_apm", "ranged_special_doubleshot"], "crossbow": ["ranged_special_doubleshot"]}.get(style, [])
    if style == "crossbow" and vals.get("dual_shooter"):
        keys.append("dual_shooter_shots")
    if int(trace["params"].get("n_targets") or 1) > 1 and not melee:
        keys.append("ranged_multi_x")
    return keys


def _entry(key: str, value, level: str, rng) -> dict:
    label, group, note = texts.ASSUMPTIONS[key]
    shown = texts.param_value(value)
    bounds = ""
    if rng and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in rng):
        bounds = f"{texts.number(min(rng))} to {texts.number(max(rng))}"
    elif rng:
        bounds = " or ".join(dict.fromkeys(texts.param_value(x) for x in rng))
    return {"key": key, "label": label, "value": shown, "evidence": level if level in ("E", "M", "C", "D") else "D", "range": bounds,
            "note": note, "group": group}


def assumptions(ev: dict, trace: dict, fight_s, cond: dict | None = None) -> list:
    """The list of the answer, fight conditions first (those of ``cond`` that are switched on among them)."""
    from ddoengine import damage, spells
    out = [{"key": "fight_s", "label": "Length of the fight", "value": f"{texts.number(fight_s)} seconds", "evidence": "D",
            "range": "10 to 600", "note": "Cooldowns, boosts and spell points are spread over this time.", "group": "fight"}]
    out += buffs.assumption_rows(cond or {})
    params = trace["params"]
    if trace["spec"]["kind"] == "caster":
        table, ranges, given = spells.PARAMS, spells.PARAM_RANGES, params.get("spells_params") or {}
        for key in _keys(ev, trace):
            default = table[key][0]
            out.append(_entry(key, given.get(key, default), table[key][1], ranges.get(key)))
    else:
        for key in _keys(ev, trace):
            value = params.get(key, damage.PARAMS[key][0])
            if key == "sneak_frac":
                value = trace["target"].get("sneak_frac", value)
            out.append(_entry(key, value, damage.PARAMS[key][1], damage.PARAM_RANGES.get(key)))
    return out
