"""Role criteria for the gear optimiser (GEAROPT-DESIGN section 2).

Loads and validates ``data/role-criteria.json``: per role an objective (exponents of
J = dps^a * ehp^b * heal^c * threat^d * dc^e, design choices of level D), key stats, caps and floors per content.
Every number carries a source, an update and an evidence level. Pure stdlib.

    load_criteria("tank") -> dict    the role entry (deep copy)
    primary_metric("tank") -> "ehp"  the objective key a role is ranked on (largest exponent): tank ehp, healer heal, damage roles dps
    roles() -> list[str]             role names, file order
    contents() -> list[str]          content names, from lightest to heaviest
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "role-criteria.json"

ROLES = ("melee", "ranged", "caster", "dc_caster", "ki_caster", "tank", "healer", "support")
CONTENTS = ("leveling", "solo_r1_r3", "solo_r4_r7", "solo_r8_r10", "raid")
OBJECTIVE_KEYS = ("dps", "ehp", "heal", "threat", "dc")
LEVELS = ("A", "B", "C", "D")
CAP_KINDS = ("hard", "soft_half")

# Keys of compute_sheet(...)["values"] (checked on build b992d454, 2026-11-25). A criterion may address a dict entry
# with "key.sub" (spell_power.Positive, threat.melee) or the build's main element or school with "key.*".
SHEET_KEYS = frozenset("""ac alacrity alacrity_by_class alacrity_main alacrity_swf alacrity_swf_applied armor_type assumed bab cha
cha_base con con_base concealment crit_confirm_bonus crit_damage_bonus dex dex_base dodge dodge_cap dodge_eff dodge_temp
dodge_temp_available doubleshot doublestrike dr_flat dr_pct ds_offhand_cap eb_dice_gear energy_abs energy_res evasion
evasion_blocked fort_bypass fortification haste_pct healing_amp healing_amp_by_school helpless_damage hp hp_regen_hps
imbue_dice incoming_healing_amp incorporeality int int_base intimidate level lifesteal_hp_per_hit lifesteal_pct max_dex_bonus
melee_power movement_speed_pct mrr mrr_cap mrr_eff negative_healing_amp no_nat1_fail no_nat1_fail_by_save offhand_chance
offhand_doublestrike pct_phys prr prr_raw ranged_power repair_amp save_fort save_ref save_will seeker shield_type
skill_totals skills sneak_damage sneak_dice song_ds song_dshot sp sp_cost_pct sp_cost_reduction metamagic_cost metamagic_cost_reduction sp_max sp_regen spell_cl
spell_crit spell_crit_damage spell_dc spell_dc_top spell_dc_total spell_max_cl spell_penetration spell_power spellcast_procs
stances_available str str_base strikethrough taunt_sources temp_hp temp_hp_static threat unconscious_range
universal_spell_power vorpal_range weapon_main weapon_off wis wis_base caster_level""".split())

#: Sheet keys whose value is a dict (checked on four builds, 2026-11-25): a criterion on one of them must name a sub-key (``threat.melee``,
#: ``spell_power.Positive``) or use ``key.*`` (the build's main element, its best school for the DC keys, the ``*`` entry of
#: ``spell_max_cl``). A bare key would read nothing: the optimiser flattens dicts to ``key.sub``.
DICT_KEYS = frozenset("""alacrity_by_class caster_level metamagic_cost metamagic_cost_reduction dr_flat eb_dice_gear energy_abs energy_res haste_pct healing_amp_by_school
lifesteal_hp_per_hit no_nat1_fail_by_save skill_totals skills spell_cl spell_crit spell_crit_damage spell_dc spell_dc_total spell_max_cl
spell_power threat weapon_main weapon_off""".split())
#: Keys indexed by spell school (``key.*`` = the best school of the build); the others index elements or a literal ``*`` entry.
SCHOOL_KEYS = frozenset({"spell_dc", "spell_dc_total"})
CAP_DIRECTIONS = ("upper", "lower")

_CACHE: dict | None = None


def _fail(where: str, problem: str) -> ValueError:
    return ValueError(f"{PATH.name}: {where}: {problem}. Fix: edit data/role-criteria.json (or regenerate it) so that "
                      f"{where} follows the schema in ddoengine/GEAROPT-DESIGN.md section 2.")


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _check_stat(where: str, stat) -> None:
    if not isinstance(stat, str) or not stat:
        raise _fail(where, "stat is missing")
    root, _, sub = stat.partition(".")
    if root not in SHEET_KEYS:
        raise _fail(where, f"stat {stat!r} is not a sheet key")
    if root in DICT_KEYS and not sub:
        raise _fail(where, f"stat {stat!r} is a dict in the sheet and a bare key reads nothing; write {root}.<sub-key> or {root}.*")


def _check_sourced(where: str, e: dict, *, update_level: bool) -> None:
    src = e.get("source")
    if not isinstance(src, str) or not src.strip():
        raise _fail(where, "source is missing")
    if update_level:
        upd = e.get("update")
        if not isinstance(upd, str) or not upd.strip():
            raise _fail(where, "update is missing")
        if e.get("level") not in LEVELS:
            raise _fail(where, f"level must be one of {LEVELS}")
        if upd.lower().startswith("pre-81.4") and "pre-81.4" not in src.lower():
            raise _fail(where, "a pre-81.4 update must be marked 'pre-81.4' in the source field")
        if "pre-81.4" in src.lower() and not upd.lower().startswith("pre-81.4") and "pre-81.4" not in upd.lower() \
                and not src.startswith("pre-81.4"):
            raise _fail(where, "inconsistent pre-81.4 marking")


def _validate_objective(w: str, r: dict) -> None:
    obj = r.get("objective")
    if not isinstance(obj, dict) or set(obj) != set(OBJECTIVE_KEYS) or not all(_is_num(v) and v >= 0 for v in obj.values()) \
            or not any(v > 0 for v in obj.values()):
        raise _fail(w + ".objective", f"needs the exponents {OBJECTIVE_KEYS} as numbers >= 0, at least one > 0")
    if r.get("objective_level") != "D":
        raise _fail(w + ".objective_level", "objective exponents are design choices and must say level 'D'")


def _validate_key_stats(w: str, r: dict) -> None:
    ks = r.get("key_stats")
    if not isinstance(ks, list) or not ks:
        raise _fail(w + ".key_stats", "must be a non-empty list")
    for i, k in enumerate(ks):
        _check_stat(f"{w}.key_stats[{i}]", k.get("stat"))
        if not k.get("why"):
            raise _fail(f"{w}.key_stats[{i}]", "why is missing")
        _check_sourced(f"{w}.key_stats[{i}]", k, update_level=False)


def _validate_caps(w: str, r: dict) -> None:
    caps = r.get("caps")
    if not isinstance(caps, list) or not caps:
        raise _fail(w + ".caps", "must be a non-empty list")
    for i, c in enumerate(caps):
        cw = f"{w}.caps[{i}]"
        _check_stat(cw, c.get("stat"))
        if not _is_num(c.get("value")):
            raise _fail(cw, "value must be a number")
        if c.get("kind") not in CAP_KINDS:
            raise _fail(cw, f"kind must be one of {CAP_KINDS}")
        if c.get("direction", "upper") not in CAP_DIRECTIONS:
            raise _fail(cw, f"direction must be one of {CAP_DIRECTIONS} (lower: a value below the cap is wasted, threat reduction)")
        _check_sourced(cw, c, update_level=True)


def _validate_floors(w: str, r: dict) -> None:
    floors = r.get("floors")
    if not isinstance(floors, dict) or not floors:
        raise _fail(w + ".floors", "must be a non-empty dict content -> list")
    for content, rows in floors.items():
        if content not in CONTENTS:
            raise _fail(f"{w}.floors", f"unknown content {content!r}")
        if not isinstance(rows, list) or not rows:
            raise _fail(f"{w}.floors.{content}", "must be a non-empty list")
        for i, f in enumerate(rows):
            fw = f"{w}.floors.{content}[{i}]"
            _check_stat(fw, f.get("stat"))
            if not _is_num(f.get("min")):
                raise _fail(fw, "min must be a number")
            _check_sourced(fw, f, update_level=True)


def _validate_unmapped(w: str, r: dict) -> None:
    for i, u in enumerate(r.get("unmapped", [])):
        uw = f"{w}.unmapped[{i}]"
        if not u.get("criterion") or not u.get("value") or not u.get("why"):
            raise _fail(uw, "criterion, value and why are required")
        _check_sourced(uw, u, update_level=True)


def validate(doc: dict) -> None:
    """Raise ValueError (message ends with 'Fix:' text) when the document does not follow the schema."""
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("roles"), dict):
        raise _fail("root", "expected {'version': 1, 'roles': {...}}")
    missing = [r for r in ROLES if r not in doc["roles"]]
    extra = [r for r in doc["roles"] if r not in ROLES]
    if missing or extra:
        raise _fail("roles", f"missing {missing}, unknown {extra}")
    for role, r in doc["roles"].items():
        w = f"roles.{role}"
        _validate_objective(w, r)
        _validate_key_stats(w, r)
        _validate_caps(w, r)
        _validate_floors(w, r)
        _validate_unmapped(w, r)


def _load() -> dict:
    global _CACHE
    if _CACHE is None:
        try:
            doc = json.loads(PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise ValueError(f"cannot read {PATH}: {e}. Fix: restore data/role-criteria.json from git.") from e
        validate(doc)
        _CACHE = doc
    return _CACHE


def roles() -> list[str]:
    return list(_load()["roles"])


def contents() -> list[str]:
    return list(CONTENTS)


def primary_metric(role: str) -> str:
    """The objective key a role is ranked on: the one with the largest exponent of its objective (file order breaks ties), e.g. ``ehp`` for a
    tank, ``heal`` for a healer, ``dps`` for the damage roles. The rankings use it so that a tank is not ranked on DPS (RK-4). Level D, like the exponents."""
    obj = load_criteria(role)["objective"]
    return max(OBJECTIVE_KEYS, key=lambda k: (obj[k], -OBJECTIVE_KEYS.index(k)))


def load_criteria(role: str) -> dict:
    """The validated criteria of one role (a deep copy: callers may edit it)."""
    doc = _load()
    if role not in doc["roles"]:
        raise ValueError(f"unknown role {role!r}; known roles: {', '.join(doc['roles'])}. "
                         f"Fix: pass one of the known roles.")
    return copy.deepcopy(doc["roles"][role])
