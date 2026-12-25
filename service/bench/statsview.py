"""The ``stats`` block: about 60 figures of the sheet, each with its sources and the named steps that complete the sum."""
from __future__ import annotations

from . import texts
from .explain import Explainer

#: key -> (label, group, unit, value key of the sheet, breakdown keys)
_PLAIN = [
    ("melee_power", "Melee Power", "offence", "", "melee_power", ("melee_power",)),
    ("ranged_power", "Ranged Power", "offence", "", "ranged_power", ("ranged_power",)),
    ("doublestrike", "Doublestrike", "offence", "%", "doublestrike", ("doublestrike",)),
    ("doubleshot", "Doubleshot", "offence", "%", "doubleshot", ("doubleshot",)),
    ("strikethrough", "Strikethrough", "offence", "%", "strikethrough", ("strikethrough",)),
    ("alacrity", "Attack speed bonus", "offence", "%", "alacrity_main", ("alacrity_main",)),
    ("fort_bypass", "Fortification Bypass", "offence", "%", "fort_bypass", ("fort_bypass",)),
    ("sneak_dice", "Sneak Attack dice", "offence", "d6", "sneak_dice", ("sneak_dice",)),
    ("sneak_damage", "Sneak Attack flat damage", "offence", "", "sneak_damage", ("sneak_damage",)),
    ("imbue_dice", "Imbue dice", "offence", "", "imbue_dice", ("imbue_dice",)),
    ("helpless_damage", "Damage against helpless targets", "offence", "%", "helpless_damage", ("helpless_damage",)),
    ("seeker", "Seeker", "offence", "", "seeker", ("seeker", "seeker_dc")),
    ("universal_spell_power", "Universal Spell Power", "spell", "", "universal_spell_power", ("universal_spell_power",)),
    ("sp", "Spell Points", "spell", "", "sp", ("sp",)),
    ("spell_penetration", "Spell Penetration", "spell", "", "spell_penetration", ("spell_penetration",)),
    ("hp", "Hit Points", "defence", "", "hp", ("hp",)),
    ("ac", "Armor Class", "defence", "", "ac", ("ac",)),
    ("prr", "PRR", "defence", "", "prr", ("prr",)),
    ("mrr", "MRR", "defence", "", "mrr_eff", ("mrr",)),
    ("dodge", "Dodge", "defence", "%", "dodge_eff", ("dodge",)),
    ("fortification", "Fortification", "defence", "%", "fortification", ("fortification",)),
    ("concealment", "Concealment", "defence", "%", "concealment", ("concealment",)),
    ("incorporeality", "Incorporeality", "defence", "%", "incorporeality", ("incorporeality",)),
    ("healing_amp", "Healing Amplification", "defence", "", "healing_amp", ("healing_amp",)),
    ("negative_healing_amp", "Negative Healing Amplification", "defence", "", "negative_healing_amp", ("negative_healing_amp",)),
    ("repair_amp", "Repair Amplification", "defence", "", "repair_amp", ("repair_amp",)),
    ("movement_speed", "Movement speed", "defence", "%", "movement_speed_pct", ("movement_speed_pct",)),
    ("save_fort", "Fortitude save", "saves", "", "save_fort", ("save_fort",)),
    ("save_ref", "Reflex save", "saves", "", "save_ref", ("save_ref",)),
    ("save_will", "Will save", "saves", "", "save_will", ("save_will",)),
]
_LEVEL_KEY = {"alacrity": "alacrity_main", "mrr": "mrr", "dodge": "dodge", "movement_speed": "movement_speed_pct"}
SKILLS = ("Balance", "Bluff", "Concentration", "Diplomacy", "Disable Device", "Haggle", "Heal", "Hide", "Intimidate", "Jump", "Listen",
          "Move Silently", "Open Lock", "Perform", "Repair", "Search", "Spellcraft", "Spot", "Swim", "Tumble", "Use Magic Device")
_STEP = {"sp": "sp", "hp": "hp", "ac": "ac", "save_fort": "save", "save_ref": "save", "save_will": "save"}


def _num(x) -> float:
    v = round(float(x), 4)
    return int(v) if v == int(v) else v


def _rows(ex: Explainer, raw: list) -> list:
    """Breakdown rows of the engine -> rows of the answer."""
    out = []
    for r in raw:
        source = str(r.get("source") or "")
        if source == "(base_extra)":
            continue
        kind, _ = texts.source_name(source)
        if ex.is_augment(source):
            kind = "augment"
        entry = None
        for cand in ex.by_key.get((source, r.get("type"), r.get("bonus")), ()):
            entry = cand
            break
        if r.get("applied"):
            state = "counted"
        elif r.get("dominated_by"):
            state = "beaten"
        else:
            state = "inactive"
        if not r.get("amount") and not r.get("points"):
            continue
        why = ""
        if state == "inactive":
            if str(r.get("reason") or "").startswith("percent ignored"):
                why = "a temporary percentage is not added"
            else:
                why = ex.why(entry) if entry is not None else "its condition is not met"
        bonus = str(r.get("bonus") or "").strip()
        out.append({"source": ex.name_of(source), "kind": kind, "slot": ex.gear_slots.get(source, ""),
                    "type": "" if bonus in ("Not Set",) else bonus, "amount": _num(r.get("amount") or 0),
                    "stacks": int(r.get("stacks") or 1), "points": _num(r.get("points") or 0) if state == "counted" else 0,
                    "state": state, "by": ex.name_of(r["dominated_by"]) if state == "beaten" else "", "why": why})
    order = {"counted": 0, "beaten": 1, "inactive": 2}
    out.sort(key=lambda x: (order[x["state"]], -x["points"], -x["amount"], x["source"]))
    return out


def _stat(label, group, unit, value, evidence, rows, steps, rest_label="Other rules of the sheet") -> dict:
    """One stat; the step ``rest_label`` holds what the counted rows and the named steps do not explain."""
    value = _num(value)
    rest = value - sum(r["points"] for r in rows) - sum(s["value"] for s in steps)
    if abs(rest) > 1e-6:
        steps = steps + [{"label": rest_label, "value": _num(rest)}]
    return {"label": label, "group": group, "value": value, "unit": unit, "evidence": evidence or "D", "steps": steps, "rows": rows}


def _pool_rows(ex: Explainer, *queries) -> list:
    """Rows of a total the sheet keeps no breakdown of, asked the way the engine asks it."""
    out = []
    for types, affects in queries:
        out += ex.e.pool.total(types, ex.e.ctx, affects).contributions
    return out


#: stat key -> sheet value the damage evaluation may raise by switching something on
_IN_FIGHT = {"melee_power": "melee_power", "ranged_power": "ranged_power", "doublestrike": "doublestrike", "doubleshot": "doubleshot",
             "alacrity": "alacrity_main", "fort_bypass": "fort_bypass", "sneak_dice": "sneak_dice", "sneak_damage": "sneak_damage",
             "imbue_dice": "imbue_dice", "helpless_damage": "helpless_damage", "seeker": "seeker"}


#: stat key -> key of the weapon the damage evaluation may raise
_IN_FIGHT_WEAPON = {"weapon_dice": "w", "attack_bonus": "attack_bonus", "damage_bonus": "damage_bonus", "crit_faces": "crit_faces",
                    "crit_mult": "crit_mult"}


def _in_fight(out: dict, values: dict, priced: dict, switched: list) -> None:
    """Make the stats agree with the damage chain: what the fight switches on beyond the sheet is one named step."""
    label = "Switched on in this fight" + (": " + texts.joined(switched) if switched else "")
    for key, vkey in _IN_FIGHT.items():
        stat, a, b = out.get(key), values.get(vkey), priced.get(vkey)
        if stat is None or not isinstance(a, (int, float)) or not isinstance(b, (int, float)) or abs(b - a) < 1e-9:
            continue
        _raise_stat(stat, label, b - a)
    mine, theirs = values.get("weapon_main") or {}, priced.get("weapon_main") or {}
    for key, wkey in _IN_FIGHT_WEAPON.items():
        stat, a, b = out.get(key), mine.get(wkey), theirs.get(wkey)
        if stat is not None and isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(b - a) >= 1e-9:
            _raise_stat(stat, label, b - a)
    # the multiplier of the 19 and 20 faces: the weapon's own, else one more than the others
    if "crit_mult" in out and theirs:
        base = theirs.get("crit_mult") or 0
        top = theirs.get("crit_mult_1920") or base + 1
        out["crit_mult_19_20"] = _stat("Critical multiplier on 19 and 20", "weapon", "x", top, out["crit_mult"]["evidence"], [],
                                       [{"label": "Critical multiplier", "value": _num(base)}], "Added on 19 and 20")


def _raise_stat(stat: dict, label: str, delta: float) -> None:
    stat["steps"].append({"label": label, "value": _num(delta)})
    stat["value"] = _num(stat["value"] + delta)


def build(ex: Explainer, sheet: dict, elements: list, caster: bool, priced: dict, switched: list, named: tuple = ()) -> dict:
    """``stats`` of the answer. ``elements``: the spell damage types this build uses or raises, shown one by one; ``priced`` and
    ``switched``: the values the damage evaluation used and the toggles it switched on; ``named``: stats shown even when this build
    would not list them (a bonus of the request names them)."""
    from ddoengine.stats.helpers import _item_in
    values, levels, breakdowns = sheet["values"], sheet["levels"], sheet["breakdowns"]
    out: dict = {}
    for key, name in texts.ABILITY_NAMES.items():
        out[key] = _stat(name, "abilities", "", values.get(key) or 0, levels.get(key), _rows(ex, breakdowns.get(key) or []), [],
                         texts.STEP_LABELS["ability"])
    for key, label, group, unit, vkey, bkeys in _PLAIN:
        value = values.get(vkey)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        if not caster and key in ("spell_penetration", "universal_spell_power") and not value:
            continue
        rows = []
        for b in bkeys:
            rows += _rows(ex, breakdowns.get(b) or [])
        steps = []
        if key == "mrr" and values.get("mrr", 0) - value > 1e-9:
            steps = [{"label": "Lowered to the MRR cap", "value": _num(value - values["mrr"])}]
        if key == "dodge" and values.get("dodge", 0) - value > 1e-9:
            steps = [{"label": "Lowered to the Dodge cap", "value": _num(value - values["dodge"])}]
        rest = texts.STEP_LABELS.get(_STEP.get(key, ""), "Other rules of the sheet")
        out[key] = _stat(label, group, unit, value, levels.get(_LEVEL_KEY.get(key, vkey)), rows, steps, rest)
    _weapon(ex, sheet, out)
    _in_fight(out, values, priced, switched)
    elements = list(dict.fromkeys(list(elements) + [k.split(".", 1)[1] for k in named
                                                     if k.startswith(("spell_power.", "spell_crit.", "spell_crit_damage."))]))
    _spells(ex, sheet, elements, caster, out, _item_in, named)
    _skills(ex, values, levels, out, _item_in, named)
    return out


def _weapon(ex: Explainer, sheet: dict, out: dict) -> None:
    w = sheet["values"].get("weapon_main")
    if not w:
        return
    ev = sheet["levels"].get("weapon_main")
    bd = sheet["breakdowns"]
    out["weapon_dice"] = _stat("Weapon damage multiplier [W]", "weapon", "", w.get("w") or 0, ev, [], [], "From the weapon and its bonuses")
    out["attack_bonus"] = _stat("Attack bonus", "weapon", "", w.get("attack_bonus") or 0, ev, _rows(ex, bd.get("attack_bonus") or []), [])
    out["damage_bonus"] = _stat("Weapon damage bonus", "weapon", "", w.get("damage_bonus") or 0, ev,
                                _rows(ex, bd.get("weapon_main.damage_bonus") or []), [], "Ability modifier, enchantment and weapon rules")
    out["crit_faces"] = _stat("Critical threat faces out of 20", "weapon", "", w.get("crit_faces") or 0, ev, [], [],
                              "From the weapon and its bonuses")
    out["crit_mult"] = _stat("Critical multiplier", "weapon", "x", w.get("crit_mult") or 0, ev, [], [], "From the weapon and its bonuses")


def _spells(ex: Explainer, sheet: dict, elements: list, caster: bool, out: dict, item_in, named: tuple = ()) -> None:
    values, levels, bd = sheet["values"], sheet["levels"], sheet["breakdowns"]
    power, crit, damage = (values.get(k) or {} for k in ("spell_power", "spell_crit", "spell_crit_damage"))
    skills = values.get("skills") or {}
    universal = _rows(ex, bd.get("universal_spell_power") or [])
    from ddoengine.stats.consts import SPELL_POWER_SKILL
    for el in elements:
        if el not in power:
            continue
        rows = _rows(ex, bd.get(f"spell_power.{el}") or []) + universal
        skill = SPELL_POWER_SKILL.get(el, "Spellcraft")
        steps = [{"label": f"{skill} skill", "value": _num(skills.get(skill) or 0)}]
        out[f"spell_power.{el}"] = _stat(f"{el} Spell Power", "spell", "", power[el], levels.get("spell_power"), rows, steps,
                                         "Taken from another damage type's spell power, or another rule")
        names = ("Light", "Light/Alignment") if el.startswith("Light") else (el,)
        for key, label, table, types, universal_type, level in (
                ("spell_crit", "Spell Critical Chance", crit, {"SpellLore"}, {"UniversalSpellLore"}, "spell_crit"),
                ("spell_crit_damage", "Spell Critical Damage", damage, {"SpellCriticalDamage"}, {"UniversalSpellCriticalDamage"},
                 "spell_crit_damage")):
            rows = _rows(ex, _pool_rows(ex, (types, item_in(*names)), (universal_type, None)))
            out[f"{key}.{el}"] = _stat(f"{el} {label}", "spell", "%", table.get(el) or 0, levels.get(level), rows, [])
    if caster or any(k.startswith("spell_dc.") for k in named):
        dc = values.get("spell_dc") or {}
        global_rows = _rows(ex, bd.get("spell_dc.Global") or [])
        for school, value in dc.items():
            if school in ("Fear", "Rune Arm") or not (value and caster) and f"spell_dc.{school}" not in named:
                continue
            rows = _rows(ex, bd.get(f"spell_dc.{school}") or []) + global_rows
            out[f"spell_dc.{school}"] = _stat(f"{school} DC bonus", "spell", "", value, levels.get("spell_dc"), rows, [])
        for cls, value in (values.get("caster_level") or {}).items():
            out[f"caster_level.{cls}"] = _stat(f"{cls} caster level", "spell", "", value, levels.get("caster_level"), [], [],
                                               "Class levels and bonuses")


def _skills(ex: Explainer, values: dict, levels: dict, out: dict, item_in, named: tuple = ()) -> None:
    from ddoengine.stats.consts import SKILL_ABILITY
    skills, engine = values.get("skills") or {}, ex.e
    for skill in SKILLS:
        total = skills.get(skill)
        ranks = engine.ranks.get(skill) or 0
        if total is None or not (ranks or skill in ("Intimidate", "Spellcraft") and total or f"skill.{skill}" in named):
            continue
        ability = SKILL_ABILITY.get(skill)
        names = (skill, ability) if ability else (skill,)
        rows = _rows(ex, _pool_rows(ex, ({"SkillBonus"}, item_in(*names))))
        steps = [{"label": "Ranks", "value": _num(ranks)}]
        if ability:
            steps.append({"label": f"{ability} modifier", "value": _num(engine.mod(ability))})
        out[f"skill.{skill}"] = _stat(skill, "skills", "", total, levels.get("skills"), rows, steps,
                                      "Armor penalty, tomes, ability-wide bonuses and negative levels")
