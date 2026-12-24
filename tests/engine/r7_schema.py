"""Round 7 shared-contract schemas (design section 5), stdlib only.

``check(obj, name)`` validates ``obj`` against the schema called ``name`` and raises ``SchemaError`` listing every
violation (path and reason), the last line being a ``Fix:`` line. ``errors(obj, name)`` returns the list instead.
``load(name)`` reads the committed fixture ``fixtures/r7_contracts/<name>.json``.

Schema language (python values):
  "int" "float" "num" "str" "bool" "null" "list" "dict" "any"   a JSON type ("float" and "num" accept int or float, never bool)
  "int|null"                                                     alternatives separated by "|"
  ("list", spec)        list of spec            ("map", spec)    dict with str keys and spec values
  ("enum", [v, ...])    one of the values       ("tuple", [spec, ...])   fixed-length list
  {"key": spec, "opt?": spec}                    object: every key required unless it ends with "?"; extra keys are allowed
                                                 (contracts are additive, design 5.3.3)
Bounds: ("num", lo, hi) accepts a number in [lo, hi].
"""
from __future__ import annotations

import json
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "r7_contracts"


class SchemaError(AssertionError):
    pass


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


_SIMPLE = {
    "int": lambda x: isinstance(x, int) and not isinstance(x, bool),
    "float": _is_num,
    "num": _is_num,
    "str": lambda x: isinstance(x, str),
    "bool": lambda x: isinstance(x, bool),
    "null": lambda x: x is None,
    "list": lambda x: isinstance(x, list),
    "dict": lambda x: isinstance(x, dict),
    "any": lambda x: True,
}

# ----------------------------------------------------------------------------- shared pieces
EVIDENCE = ("enum", ["E", "M", "C", "D"])
STRL = ("list", "str")
NUMMAP = ("map", "num")
INTMAP = ("map", "int")

ALACRITY_BY_CLASS = {k: "num" for k in ("all", "melee", "ranged", "thrown", "bow", "crossbow", "repeater", "spell")}

# 5.1 new sheet keys (inside sheet["values"]) plus the pre-existing ones every consumer relies on
SHEET_VALUES = {
    # pre-existing
    "hp": "num", "ac": "num", "prr": "num", "mrr": "num", "dodge": "num", "bab": "num", "alacrity": "num",
    "melee_power": "num", "ranged_power": "num", "doublestrike": "num", "save_fort": "num", "save_ref": "num",
    "save_will": "num", "spell_power": "num", "sp": "num", "healing_amp": "num", "fortification": "num",
    "temp_hp": "num", "weapon_main": {"name": "str", "group": "str", "dice_n": "int", "dice_s": "int",
                                      "damage_bonus": "num", "attack_bonus": "num", "dice_bonus": "int"},
    "weapon_off": {"name": "str", "group": "str", "dice_n": "int", "dice_s": "int",
                   "damage_bonus": "num", "attack_bonus": "num", "dice_bonus": "int"},
    # 5.1
    "alacrity_by_class": ALACRITY_BY_CLASS,
    "haste_pct": {"melee": "num", "ranged": "num"},
    "spell_dc_total": INTMAP,
    "spell_cl": INTMAP,
    "spell_max_cl": INTMAP,
    "spell_penetration": "int",
    "sp_cost_pct": "num", "sp_cost_reduction": "num",
    "sp_max": "int", "sp_regen": "num",
    "evasion": "bool", "no_nat1_fail": "bool",
    "energy_res": NUMMAP, "energy_abs": NUMMAP, "dr_flat": NUMMAP,
    "unconscious_range": "num", "dodge_temp": "num", "temp_hp_static": "num",
    "concealment": "num", "movement_speed_pct": "num",
    "shield_type": ("enum", [None, "buckler", "small", "large", "tower"]),
    "prr_raw": "num",
    "crit_damage_bonus": "num", "crit_confirm_bonus": "num", "song_ds": "num", "vorpal_range": "num",
    "ds_offhand_cap": ("enum", [50, 65]),
    "skill_totals": INTMAP,
    "threat": {"melee": "num", "ranged": "num", "spell": "num"},
    "taunt_sources": ("list", {"name": "str"}),
    "lifesteal_pct": "num", "hp_regen_hps": "num", "incoming_healing_amp": "num",
    "healing_amp_by_school": NUMMAP,
    "stances_available": ("list", {"name": "str", "group": "str", "offensive": "bool", "effects_summary": "str"}),
    "level": ("num", 1, 36),
    "assumed": STRL,
}

SCENARIO = {
    # existing keys (scenario.py)
    "name": "str", "stances": "list|dict|str", "buffs": "list", "skull": "int", "content": "str", "fight_s": "num",
    "builder_fidelity": "bool", "level": ("num", 1, 36), "boat": "bool", "rotation": "any", "notes": "str",
    "reaper_points": "dict", "rare": "bool|list|dict", "gear_set": "any", "boosts": "list|dict",
    "party": "list|dict", "debuffs": "list|dict",
    # new keys (5.2)
    "epic_past_life_stances": "str|list",
    "toggles": "str|list",
    "n_targets": "int",
    "helpless_frac": ("num", 0, 1),
    "vuln": ("num", 0, 0.20),
    "sneak_frac": "num|null",
    "range_m": "num|null",
    "target": "dict|str",
    "monster_level": "int|null",
    "difficulty": "str|null",
    "ac_mob_attack": "num|null",
    "temp_dodge_uptime": ("num", 0, 1),
    "ally_heal_hps": "num",
    "missing_weapon": ("enum", ["ref", "plain"]),
    "window_s": "num|null",
    "sp_regen": "num",
    "cantrips": "bool",
    "burst": "bool",
    "fortification_range": "list|null",
    "p_hit_mode": ("enum", ["const", "ac"]),
    "ac_mob_model": ("enum", ["d20", "wiki_ratio"]),
}

TARGET = {  # 5.3.2 normalised form plus the legacy derived keys
    "ac": "int|null", "hp": "int|null", "attack_bonus": "int|null", "level": "int|null",
    "saves": {"fort": "int", "ref": "int", "will": "int"},
    "prr": "int", "mrr": "int",
    "dr": {"amount": "int", "kind": "str", "bypass": STRL},
    "dr_frac": ("num", 0, 0.9),
    "vuln": ("num", 0, 0.20),
    "helpless_frac": ("num", 0, 1),
    "fortification": ("num", 0, 300),
    "fortification_range": "list|null",
    "fort_evidence": EVIDENCE,
    "evidence": ("map", EVIDENCE),
    "concealment": "num", "n_targets": "int", "immunities": STRL, "debuffs": "list",
}

MONSTER = {
    "level": "int", "difficulty": "str", "hp": "num", "ac": "num", "attack_bonus": "num", "dmg_per_hit": "num",
    "dps_in": "num", "saves": {"fort": "num", "ref": "num", "will": "num"},
    "dc": "num", "dc_trap": "num", "dc_cc_save": "num", "dc_taunt": "num",
    "n_pack": "int", "pack_hp": "num", "prr": "num", "mrr": "num", "fortification": "num",
    "evidence": ("map", EVIDENCE), "source": "str",
}

EHP_REPORT = {
    "ehp_phys": "num", "ehp_mag": "num", "ehp_elem": NUMMAP, "ttl": "num", "ehp_time": "num", "p_hit_m": ("num", 0, 1),
    "sustain": "dict", "skull_interval": ("tuple", ["int", "int"]),
    "interval": {"ac_mob_model": ("tuple", ["num", "num"]), "absorb_order": ("tuple", ["num", "num"]),
                 "neg_prr_form": ("tuple", ["num", "num"])},
    "assumptions": STRL, "evidence": ("map", EVIDENCE), "reaper_points_assumed": "bool",
}

SUSTAIN = {
    "temp_hp": "num", "self_heal_hps": "num", "regen_hps": "num", "lifesteal_hps": "num", "ally_heal_hps": "num",
    "heal_in_dps": "num", "potion_floor_hps": "num", "heal_output": "num",
    "evidence": "str", "assumptions": STRL, "flags": STRL,
}

TIMELINE_SUMMARY = {
    "mean_dps": "num", "p10": "num", "p90": "num", "dps_first_15": "num", "dps_first_30": "num", "dps_first_60": "num",
    "time_to_kill": {"median": "num", "p10": "num", "p90": "num"},
    "variance": "num", "closed_form_dps": "num", "assumptions": STRL,
}

CRITERIA_KEYS = ("K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8", "K9", "KT", "KH")

CRITERION_RESULT = {
    "key": ("enum", list(CRITERIA_KEYS)), "name": "str", "raw": "num", "unit": "str", "par": "num", "ratio": "num",
    "score": ("num", 0, 100), "lo": "num", "hi": "num", "evidence": EVIDENCE, "flags": STRL,
}

LEVEL_CRITERIA = {
    "level": ("num", 1, 36), "difficulty": "str", "role": "str",
    "results": {**{k: CRITERION_RESULT for k in CRITERIA_KEYS[:9]},
                "KT": ("null|dict"), "KH": ("null|dict")},
    "flags": STRL,
}

_LEVEL_CRIT_ROW = {"raw": "num", "unit": "str", "par": "num", "ratio": "num", "score": ("num", 0, 100), "evidence": EVIDENCE}

LEVELING_REPORT = {
    "schema": ("enum", ["leveling-v2"]),
    "build": "str", "role": "str", "difficulty": "str", "gear": "str", "life": "str", "version": "str", "par_version": "str",
    "levels": ("list", {"level": ("num", 1, 36), "S": ("num", 0, 100), "S_lo": ("num", 0, 100), "S_hi": ("num", 0, 100),
                        "S_final": ("num", 0, 100), "gated": "bool", "criteria": ("map", _LEVEL_CRIT_ROW), "flags": STRL}),
    "G": ("num", 0, 100),
    "G_tiers": {"heroic": "num|null", "epic": "num|null", "legendary": "num|null"},   # null: no level of the tier scored (partial report)
    "G_uniform": "num", "G_min_band": "num|null", "G_r": "num",
    "dead_zones": ("list", {"levels": ("tuple", ["int", "int"]), "driver": "str", "milestone": "str|null"}),
    "spikes": ("list", {"level": "int", "delta": "num", "milestone": "str|null"}),
    "weak_bands": ("list", {"band": ("tuple", ["int", "int"]), "mean": "num", "driver": "str"}),
    "assumptions": STRL, "flags": STRL,
    "interval": {"G_lo": "num", "G_hi": "num"}, "evidence": EVIDENCE,
}

_GEAR_ITEM = {"item": "str", "min_level": "int", "swap_at_ml": "int|null", "source": "str", "packs": STRL,
              "binding": "str", "confidence": EVIDENCE, "augments": "list", "filigree": "str|null"}

GEARSET = {
    "engine": "str", "role": "str", "band": ("tuple", ["int", "int"]) , "level_lo": "int", "level_hi": "int",
    "items": ("map", _GEAR_ITEM),
    "sets_active": ("list", {"set": "str", "pieces": "int", "tiers": ("list", "int")}),
    "weapon": {"main": "str|null", "off": "str|null"},
    "scores": {"S_band": ("num", 0, 100), "S_by_level": {"lo": "num", "mid": "num", "hi": "num"},
               "criteria": ("map", "num"), "dps_rel": "num", "ehp_rel": "num", "ehp_report_subset": "dict"},
    "delta_vs_cannith": "num", "delta_vs_curated": "num|null", "delta_vs_ref_kit": "num|null",
    "ref_kit_gap": "list",
    "flags": ("list", ("enum", ["thin_band", "model_hot_spot", "availability_D", "single_build_kit", "ki_unvalidated",
                                "rank_only", "par_gear_mismatch", "legendary_tier_unpriced", "ml35_set_unpriced"])),
    "evidence": EVIDENCE,
}

SHEET = {
    "values": SHEET_VALUES,
    "breakdowns": {"attack_bonus": ("list", {"source": "str", "amount": "num"})},
    "levels": "any", "warnings": "list", "coverage": "any", "context": "any",
}

SCHEMAS = {
    "sheet": SHEET, "scenario": SCENARIO, "target": TARGET, "monster": MONSTER, "ehp_report": EHP_REPORT,
    "sustain_profile": SUSTAIN, "timeline_summary": TIMELINE_SUMMARY, "criterion_result": CRITERION_RESULT,
    "level_criteria": LEVEL_CRITERIA, "leveling_report": LEVELING_REPORT, "gearset": GEARSET,
}

#: fixture file (without .json) -> schema name
FIXTURES = {
    "sheet": "sheet", "scenario": "scenario", "target": "target", "monster": "monster", "ehp_report": "ehp_report",
    "sustain_profile": "sustain_profile", "timeline_summary": "timeline_summary", "level_criteria": "level_criteria",
    "level_criteria_tank": "level_criteria", "level_criteria_healer": "level_criteria",
    "leveling_report": "leveling_report", "gearset": "gearset",
}


def _fmt(x):
    s = repr(x)
    return s if len(s) < 40 else s[:37] + "..."


def _walk(obj, spec, path, out):
    if isinstance(spec, str):
        alts = spec.split("|")
        for a in alts:
            if a not in _SIMPLE:
                raise ValueError(f"unknown type {a!r} in schema. Fix: use one of {sorted(_SIMPLE)}")
        if not any(_SIMPLE[a](obj) for a in alts):
            out.append(f"{path}: expected {spec}, got {type(obj).__name__} {_fmt(obj)}")
        return
    if isinstance(spec, tuple):
        kind = spec[0]
        if kind == "num":
            if not _is_num(obj):
                out.append(f"{path}: expected number, got {type(obj).__name__} {_fmt(obj)}")
            elif not spec[1] <= obj <= spec[2]:
                out.append(f"{path}: {obj} outside [{spec[1]}, {spec[2]}]")
        elif kind == "list":
            if not isinstance(obj, list):
                out.append(f"{path}: expected list, got {type(obj).__name__}")
            else:
                for i, v in enumerate(obj):
                    _walk(v, spec[1], f"{path}[{i}]", out)
        elif kind == "map":
            if not isinstance(obj, dict):
                out.append(f"{path}: expected dict, got {type(obj).__name__}")
            else:
                for k, v in obj.items():
                    if not isinstance(k, str):
                        out.append(f"{path}: non-string key {k!r}")
                    _walk(v, spec[1], f"{path}.{k}", out)
        elif kind == "enum":
            if obj not in spec[1]:
                out.append(f"{path}: {_fmt(obj)} not in {spec[1]}")
        elif kind == "tuple":
            if not isinstance(obj, list) or len(obj) != len(spec[1]):
                out.append(f"{path}: expected list of {len(spec[1])}, got {_fmt(obj)}")
            else:
                for i, (v, s) in enumerate(zip(obj, spec[1])):
                    _walk(v, s, f"{path}[{i}]", out)
        else:
            raise ValueError(f"unknown schema tuple {kind!r}. Fix: use num, list, map, enum or tuple")
        return
    if isinstance(spec, dict):
        if not isinstance(obj, dict):
            out.append(f"{path}: expected dict, got {type(obj).__name__}")
            return
        for k, s in spec.items():
            optional = k.endswith("?")
            key = k[:-1] if optional else k
            if key not in obj:
                if not optional:
                    out.append(f"{path}.{key}: missing key")
                continue
            _walk(obj[key], s, f"{path}.{key}", out)
        return
    raise ValueError(f"bad schema node {spec!r}. Fix: see the schema language in the module docstring")


def errors(obj, name: str) -> list[str]:
    if name not in SCHEMAS:
        raise KeyError(f"unknown schema {name!r}. Fix: use one of {sorted(SCHEMAS)}")
    out: list[str] = []
    _walk(obj, SCHEMAS[name], name, out)
    return out


def check(obj, name: str) -> None:
    errs = errors(obj, name)
    if errs:
        raise SchemaError("\n".join(errs[:30]) + f"\nFix: make the object satisfy schema '{name}' of tests/engine/r7_schema.py (design section 5).")


def load(name: str):
    """Read the committed fixture ``name`` (without extension)."""
    path = FIXTURE_DIR / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def check_all() -> dict[str, list[str]]:
    return {f: errors(load(f), s) for f, s in FIXTURES.items()}


if __name__ == "__main__":
    bad = {f: e for f, e in check_all().items() if e}
    for f, e in bad.items():
        print(f, *e, sep="\n  ")
    raise SystemExit(1 if bad else 0)
