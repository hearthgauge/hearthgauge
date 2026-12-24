"""The damage formula, one cast at a time: caster level, projectiles, base damage, crit expectation, saves, spell resistance,
touch attacks, cast time and spell_hit. Depends on params, tables, spellbook.
"""
from __future__ import annotations

import math
import re
from .. import monsters
from .params import _defaults
from .tables import rules, tables, tree_mech
from .spellbook import _is_aoe, _owns


# --------------------------------------------------------------------------- formula pieces
def knowledge_bonus(level: int) -> int:
    """Epic/Legendary Knowledge: +1 CL and +1 max CL at levels 22,24,26,28,30 and 32,34,36 [M]."""
    return sum(1 for lv in (22, 24, 26, 28, 30, 32, 34, 36) if level >= lv)


def _avg(d) -> float:
    return d[0] * (d[1] + 1) / 2.0 + d[2] if d else 0.0


def projectiles(spell: str, cl: int) -> int:
    """Independent hits per cast (missiles/rays/lances). MIT spellRules.ts:60-125 [M]; Arcane Initiate has 10 missiles."""
    cl = int(cl)
    if spell == "Magic Missile":
        return min(1 + max(cl - 1, 0) // 2, 5)
    if spell == "Arcane Initiate":
        return min(1 + max(cl - 1, 0) // 2, 10)
    if spell == "Force Missiles":
        return min(1 + cl // 4, 4)
    if spell == "Scorching Ray":
        return 3 if cl >= 11 else 2 if cl >= 7 else 1
    if spell == "Frost Lance":
        return 3 if cl >= 11 else 1 + max(cl - 3, 0) // 4
    return 1


def part_base(part: dict, cl: float, spell: str = "") -> float:
    """Average pre-power damage of one damage part at caster level `cl` (already capped by the caller).

    Builder XML convention: BaseDice once; BonusDice once per `PerCasterLevels` levels (per level when absent);
    PerCasterLevels before a lone BaseDice repeats it per step (Scorching Ray)."""
    cl = int(cl)
    step, base, bonus = part.get("step"), part.get("base"), part.get("bonus")
    if spell in ("Magic Missile", "Arcane Initiate"):                  # per missile: 1d2 + 3 + CL//2 [M MIT spellRules.ts:60]
        return 1.5 + (3 if cl <= 1 else 3 + cl // 2)
    if spell == "Force Missiles":
        return (cl // 2) * 3.5
    if bonus is None and base is not None and step:
        return (cl // step) * _avg(base) * float(part.get("share", 1.0))
    tot = _avg(base) if base else 0.0
    if bonus:
        tot += (cl // step if step else cl) * _avg(bonus)
    return tot * float(part.get("share", 1.0))                 # ``share``: the fraction of the dice that is this part's damage type (Flame Strike half Fire, half Light), default 1


def spell_base_damage(spell: str, cl: float, cap_bonus: int = 0, entry: dict | None = None) -> float:
    """Pre-Spell-Power, pre-crit average damage of one hit (sum over damage parts, one projectile)."""
    e = entry or tables()[0][spell]
    mc = e.get("max_cl") or 0
    eff = min(cl, mc + cap_bonus) if mc else cl
    return sum(part_base(p, eff, spell) for p in e["parts"])


def crit_expect(c_pct: float, scd_pct: float, form: str = "v2", p_fort: float = 1.0) -> float:
    """Expected crit multiplier. c in %, scd (spell critical damage) in %. v2: E = 1 + c(1 + SCD/100)."""
    c = max(0.0, min(1.0, c_pct / 100.0)) * max(0.0, min(1.0, p_fort))
    if form == "wiki":
        return 1.0 + c
    if form == "a":
        return 1.0 + c * (scd_pct / 100.0)
    if form == "mit":                                   # johngalt316 damage.ts:139-141 "a crit is (critMult + 2) times": E = 1 + c(SCD/100 + 2) [CODE], damage.py alternative
        return 1.0 + c * (2.0 + scd_pct / 100.0)
    return 1.0 + c * (1.0 + scd_pct / 100.0)


def crit_share(c_pct: float, scd_pct: float, form: str = "v2", p_fort: float = 1.0) -> float:
    """Share of the damage of a spell that comes from critical casts, for the same crit form and fortification factor as ``crit_expect``.

    A critical cast multiplies a normal one by m (v2: 2 + SCD/100, 'a': 1 + SCD/100, 'wiki': 2) so E = 1 + c(m - 1) and the crit share is c m / E.
    Level D: the crit multiplier has not been measured in game (src#maint-notes-spells section 3)."""
    c = max(0.0, min(1.0, c_pct / 100.0)) * max(0.0, min(1.0, p_fort))
    m = 2.0 if form == "wiki" else (1.0 + scd_pct / 100.0 if form == "a" else (3.0 + scd_pct / 100.0 if form == "mit" else 2.0 + scd_pct / 100.0))
    e = 1.0 + c * (m - 1.0)
    return c * m / e if e > 0 else 0.0


def _rr_factor(rr: float) -> float:
    """Share of damage kept by a resistance rating: 100/(100+RR) from 0 up; below 0 damage grows by |RR| %, factor 1 - RR/100 [E, wiki Physical Resistance Rating]."""
    return 100.0 / (100.0 + rr) if rr >= 0 else 1.0 - rr / 100.0


def _tab(table, element: str) -> float:
    if isinstance(table, dict):
        if element in _PHYS:
            element = "Physical"                         # the sheet exports one physical key; Pierce / Bludgeon / Slash parts read it [M, 2026-12-16]
        for k in (element, "Force" if element in ("Untyped", "Physical") else None):
            if k and k in table:
                return float(table[k] or 0.0)
        return 0.0
    return float(table or 0.0)


def _meta_sp(metas) -> float:
    m = rules()["metamagic"]
    return sum(m[x]["sp"] for x in metas if x in m)


_PHYS = ("Pierce", "Piercing", "Bludgeon", "Slash", "Physical")


def _max_cl_bonus(vals: dict, spell: str, school: str | None, P: dict, primer: str | None = None) -> float:
    """Bonus added to the spell's own max caster level (integration, round 7: ``stats`` exports ``spell_max_cl`` as BONUSES, not absolute ceilings).

    ``sheet['spell_max_cl']['*']`` is the class bonus (Epic / Legendary Knowledge, ``MaxCasterLevel``; absent: ``knowledge_bonus(level)``), the entry of the
    spell (then of its school) is a further bonus (``MaxCasterLevelSpell`` / ``MaxCasterLevelSchool``: Air Savant, Dragon Disciple...)."""
    tbl = vals.get("spell_max_cl")
    star = tbl.get("*") if isinstance(tbl, dict) else None
    base = float(star) if star is not None else float(_cap_bonus(vals, P))
    extra = _lookup(tbl, spell, school, star=False)
    if extra is None and primer:
        extra = _lookup(tbl, primer, None, star=False)
    return base + (float(extra) if extra is not None else 0.0)


def effective_cl(vals: dict, spell: str, e: dict, cl: float, P: dict) -> float:
    """Caster level a cast of ``spell`` is priced at: the sheet's per-spell ``spell_cl`` override, capped by the spell's ``max_cl`` plus its max CL bonus (engine loop 119: shared by ``spell_hit`` and the target cap of the Death Auras)."""
    pr = e.get("primer")
    ov = _lookup(vals.get("spell_cl"), spell, e.get("school"), star=False)
    if ov is None and pr:                                           # Bombardier primer bonus (Crimsonite / Gildleaf spells, Alchemist class text), engine loop 135 [E]
        ov = _lookup(vals.get("spell_cl"), pr, None, star=False)
    if ov is not None:
        cl = float(ov)
    mc = e.get("max_cl") or 0
    return min(cl, mc + _max_cl_bonus(vals, spell, e.get("school"), P, pr)) if mc else cl


def _cap_bonus(vals: dict, P: dict) -> int:
    if P.get("cap_bonus") is not None:
        return int(P["cap_bonus"])
    return knowledge_bonus(int(vals.get("level") or 36))


#: Element immunities a creature type implies, for the spell path: undead are HEALED by Negative energy (ddowiki Undead_type and Negative_energy,
#: U82.1, read 2026-12-06: "Damaged by positive energy, healed by negative energy"), priced as 0 damage [E rule, D: the healing is not subtracted].
#: Mirror of damage.core.CREATURE_IMMUNITIES in the physical damage path: the same key, enemy_types, and the same bypass flag,
#: scenario damage_params.negative_immunity_bypass (Pale Master Unholy Avatar in a Shroud form).
SPELL_CREATURE_IMMUNITIES = {"undead": ("negative",)}


#: Spell-side spellings of a damage type -> the engine name (lower case). The stated immunities of a scenario ("negative energy", "Negativity", "electricity") and the
#: spell table's own damage names (Bludgeon, Pierce, Slash) both go through :func:`spell_type`. Kept apart from ``damage.core.ELEMENT_ALIASES`` on purpose: the physical
#: path shares that table and its goldens are not touched by the spell path. Vocabulary: Feats.xml "Negativity" / "Electricity" [E], the rest is the spell table [E].
SPELL_TYPE_ALIASES = {"negative energy": "negative", "negativity": "negative", "electricity": "electric", "lightning": "electric", "positive energy": "positive",
                      "bludgeon": "bludgeoning", "pierce": "piercing", "slash": "slashing"}
_PHYSICAL_SPELL_TYPES = ("bludgeoning", "piercing", "slashing")


def spell_type(name) -> str:
    """Lower-case engine name of a damage type or immunity spelling (:data:`SPELL_TYPE_ALIASES`)."""
    k = str(name or "").strip().lower()
    return SPELL_TYPE_ALIASES.get(k, k)


def immune_to(tgt: dict, damage) -> bool:
    """True when the target (``_target()`` dict) is immune to this DAMAGE type: the spell part's damage type decides, never its Spell Power key (Meteor Swarm's Bludgeon
    part is not a Force part). ``Untyped`` never matches; a ``physical`` immunity covers bludgeoning, piercing and slashing [M]."""
    ty = spell_type(damage)
    if not ty or ty == "untyped" or not tgt.get("immune"):
        return False
    return ty in tgt["immune"] or (ty in _PHYSICAL_SPELL_TYPES and "physical" in tgt["immune"])


def immune_f(tgt: dict, damage) -> float:
    """0.0 against an immune damage type, else 1.0 (the factor riders, procs and the EB essence multiply by)."""
    return 0.0 if immune_to(tgt, damage) else 1.0


def target_immunities(scenario: dict | None) -> set:
    """Lower-case damage types the scenario target is immune to: its stated ``immunities`` plus those its ``enemy_types`` imply
    (:data:`SPELL_CREATURE_IMMUNITIES`), less ``negative`` when ``damage_params.negative_immunity_bypass`` is true (and Negative is not stated)."""
    sc = scenario or {}
    t = sc.get("target") or {}
    stated = {spell_type(i) for i in (t.get("immunities") or [])}
    implied = {imm for ty in (t.get("enemy_types") or ()) for imm in SPELL_CREATURE_IMMUNITIES.get(str(ty).strip().lower(), ())}
    if (sc.get("damage_params") or {}).get("negative_immunity_bypass"):
        implied.discard("negative")
    return stated | implied


# [M] same value as damage PARAMS["vuln_cap"] (wiki Vulnerability: 1 % per stack, 20 stacks), duplicated so the spell path adds no import, 2026-12-16
VULN_CAP = 0.20


def pooled_vuln(base, extra: float = 0.0) -> float:
    """Target vulnerability as a fraction, read like the weapon path (a value above 1 is percent, negatives floor at 0) and capped at VULN_CAP, with ``extra`` (a fraction) in the same pool."""
    v = float(base or 0.0)
    v = v / 100.0 if v > 1 else v
    return min(VULN_CAP, max(0.0, v) + max(0.0, float(extra or 0.0)))


def _reaper():
    """The ``reaper`` module (one late import for the skull helpers of this file)."""
    from .. import reaper
    return reaper


def _skull(scenario: dict | None) -> int:
    """Validated Reaper skull of a scenario (0 = off): ``reaper.check_skull``, so 6.7, True and "3" are refused instead of read as R6, R1, R3 (engine loop 119)."""
    try:
        return _reaper().check_skull((scenario or {}).get("skull") or 0)
    except ValueError as exc:
        raise ValueError(f"{exc}. Fix: give scenario['skull'] as an integer 0..10.") from None


def _target(scenario: dict | None) -> dict:
    """Target factors from a scenario dict: MRR/PRR, vulnerability, Reaper damage dealt, fortification."""
    t = (scenario or {}).get("target") or {}
    mrr, prr = float(t.get("mrr") or 0.0), float(t.get("prr") or 0.0)
    vuln = pooled_vuln(t.get("vuln"))
    skull = int((scenario or {}).get("skull") or 0)
    rm = 1.0
    if skull:
        # same table, clamp (skull 10 at most) and content normalisation as damage.core.reaper_mult, so a weapon and a spell see one Reaper multiplier [E]
        rm = float(_reaper().dmg_dealt(min(10, skull), "raids" if (scenario or {}).get("content") == "raids" else "quests"))
    fort = max(0.0, float(t.get("fortification") or 0.0))
    return {"mrr_f": _rr_factor(mrr), "prr_f": _rr_factor(prr), "glob": (1.0 + vuln) * rm,
            "p_fort": max(0.0, min(1.0, 1.0 - fort / 100.0)), "skull": skull, "immune": target_immunities(scenario)}


def _lookup(table, spell: str, school: str | None, star: bool = True):
    """Per-spell value of a ``{spell or school or "*": x}`` sheet table (design 5.1 ``spell_cl`` / ``spell_max_cl``): spell name first, then school, then ``"*"``
    (only when ``star``). None when the table is absent or has no matching key."""
    if not isinstance(table, dict):
        return None
    for k in (spell, school):
        if k and k in table and table[k] is not None:
            return table[k]
    if star and "*" in table and table["*"] is not None:
        return table["*"]
    return None


def _scale_all(table, add: float):
    """Copy of a per-element table with ``add`` added to every element (Universal Spell Power / Spell Critical Damage); a scalar just gains ``add``."""
    if isinstance(table, dict):
        d = {k: float(v or 0.0) + add for k, v in table.items() if not str(k).startswith("_")}
        for el in ("Force", "Untyped"):
            d.setdefault(el, add)
        return d
    return float(table or 0.0) + add


def _scenario_flag(scenario: dict | None, key: str, name: str) -> bool:
    """True when scenario[key] (dict {name: bool} as in the legacy profiles, or list of names as in the round-7 contract) enables ``name``."""
    b = (scenario or {}).get(key)
    if isinstance(b, dict):
        return bool(b.get(name))
    if isinstance(b, (list, tuple, set)):
        return name in b
    return False


def zones_on(P: dict, scenario: dict | None) -> bool:
    """Zone and ground-effect spells (Cloudkill, Ice Storm, Blade Barrier ...) are priced when PARAMS include_zones says so, else when the scenario's
    ``static_target`` is True (a target that does not move stays in them for their full duration; scenario key of the as-played scenarios, P_played
    sets it). Absent or False: excluded, as before."""
    if P.get("include_zones") is not None:
        return bool(P["include_zones"])
    return bool((scenario or {}).get("static_target"))


def _norm_saves(sv: dict | None) -> dict:
    """Target saves with the long names used by Spells.xml ('Fortitude', 'Reflex', 'Will') whatever the target spelling ('fort', 'ref', 'will')."""
    alias = {"fort": "Fortitude", "fortitude": "Fortitude", "ref": "Reflex", "reflex": "Reflex", "will": "Will"}
    return {alias.get(str(k).lower(), k): v for k, v in (sv or {}).items()}


def spell_mults(names: set, spell: str, P: dict | None = None) -> list:
    """Per-spell multipliers of rules.json ``spell_overrides`` that the build owns (an enhancement or selection name contains the row's ``enh``): [(name, x, evidence)].
    Shout +50 % and Greater Shout / Horn of Thunder +100 % need the Fatesinger selection 'Very Very Vocal' (E, tree text). Harmonic Resonance (target vulnerability,
    +10 % Sonic per stack, 3 stacks) is applied by spell_rotation to every Sonic part, not here."""
    out = []
    ov = rules().get("spell_overrides", {}).get(spell, {})
    for m in ov.get("mult", []):
        if _owns(names, m["enh"]):
            out.append((m["name"], float(m["x"]), m["ev"]))
    # Harmonic Resonance is no longer a per-spell multiplier: spell_rotation applies it to every Sonic part (rotation._harmonic_resonance)
    return out


#: Module state (mutated, never rebound), engine loop 57: ``section`` -> (the table list it was cut from, its length, the usable rows, the rows by ``spell``). The pricing reads these rows once per spell and per build, so the
#: filtered list is kept while ``tree_mech()`` hands back the same table (the tables are not edited while an evaluation runs: same rule as the memos of ``options``).
_MECH_ROWS: dict = {}


def _mech_rows(section: str) -> list:
    """The usable rows (dicts that are not switched ``off``) of one ``tree_mechanics.json`` section, in file order. The list is shared: read it, never edit it."""
    src = tree_mech().get(section, [])
    hit = _MECH_ROWS.get(section)
    if hit is None or hit[0] is not src or hit[1] != len(src):
        rows = [r for r in src if isinstance(r, dict) and not r.get("off")]
        by_spell: dict = {}
        for r in rows:
            by_spell.setdefault(r.get("spell"), []).append(r)
        hit = _MECH_ROWS[section] = (src, len(src), rows, by_spell)
    return hit[2]


def tree_overrides(names: set, spell: str) -> list:
    """tree_mechanics.json ``overrides`` rows for ``spell`` whose enhancement the build owns (Gaping Maw, At Its Core, Lunar Power ...)."""
    if not names:
        return []
    _mech_rows("overrides")
    return [r for r in _MECH_ROWS["overrides"][3].get(spell, ()) if r["enh"] in names]


def _spell_elements(e: dict) -> set:
    return {(p.get("power") or p.get("damage") or "") for p in e.get("parts", [])} | {p.get("damage") or "" for p in e.get("parts", [])}


def _matches(row: dict, spell: str, e: dict) -> bool:
    """A rider / proc row applies to a spell named in ``spells``, or whose name starts with one of ``prefixes``, or that deals one of ``elements``."""
    if row.get("any_spell") or spell in (row.get("spells") or ()):
        return True
    if any(spell.startswith(x) for x in (row.get("prefixes") or ())):
        return True
    els = row.get("elements")
    return bool(els) and bool(_spell_elements(e) & set(els))


def tree_riders(names: set, spell: str, e: dict) -> list:
    """Per-cast riders (``riders`` rows: extra dice on each cast of matching spells, e.g. Coated Thorns) the build owns."""
    if not names:
        return []
    return [r for r in _mech_rows("riders") if r["enh"] in names and _matches(r, spell, e)]


def active_uptime(duration: float, cooldown: float, T: float) -> float:
    """Share of a window of T s covered by an active of ``duration`` s every ``cooldown`` s, used from t = 0 [M arithmetic]."""
    if duration <= 0 or T <= 0:
        return 0.0
    n = int(math.ceil(T / max(cooldown, 1e-9))) if cooldown > 0 else 1
    return min(1.0, sum(min(duration, max(0.0, T - k * cooldown)) for k in range(n)) / T)


def apply_actives(sheet: dict, names: set, T: float, P: dict) -> tuple:
    """Sheet with the owned ``actives`` (tree clickies: Arcane Supremacy, Turn the Tide ...) added at their uptime over the window: + uptime x bonus to
    Spell Power, crit chance and crit damage of the listed elements (all when none). Damage is linear in Spell Power and in crit damage, so the
    uptime-weighted sheet prices the expected damage of a rotation that does not re-time casts into the buff (a lower bound: players burst inside it) [M].
    Returns (sheet, rows) with rows [{name, uptime, effects, ev, src}]."""
    rows = []
    if not names or not P.get("tree_actives", True):
        return sheet, rows
    vals = dict(sheet.get("values", sheet))
    changed = False
    for a in _mech_rows("actives"):
        if a["enh"] not in names:
            continue
        if a.get("needs_reaper") and not P.get("_reaper_on"):
            continue
        u = active_uptime(float(a["duration_s"]), float(a["cooldown_s"]), T)
        if u <= 0:
            continue
        eff = a.get("effects", {})
        els = a.get("elements")
        for key, stat in (("spell_power", "spell_power"), ("spell_crit", "spell_crit"), ("spell_crit_damage", "spell_crit_damage")):
            add = float(eff.get(key, 0.0)) * u
            if not add:
                continue
            tab = dict(vals.get(stat) or {})
            for el in list(tab):
                if not els or el in els:
                    tab[el] = float(tab[el]) + add
            vals[stat] = tab
            changed = True
        if eff.get("damage_taken_pct"):
            em = dict(vals.get("_elem_mult") or {})
            for el in (els or ["*"]):
                em[el] = em.get(el, 1.0) * (1.0 + float(eff["damage_taken_pct"]) / 100.0 * u)
            vals["_elem_mult"] = em
            changed = True
        rows.append({"name": a["name"], "uptime": u, "effects": eff, "elements": els, "ev": a.get("ev"), "src": a.get("src")})
    if not changed:
        return sheet, rows
    return (dict(sheet, values=vals) if "values" in sheet else vals), rows


def _uptime(P: dict) -> float:
    """Casting uptime clamped to (0.05, 1]: the divisor of every cast time (PARAMS['cast_uptime'], D)."""
    return max(0.05, min(1.0, float(P.get("cast_uptime", 1.0) or 1.0)))


#: Module state of :func:`cast_time_s` (mutated, never rebound; engine loop 24): {(name, description, the three class regexes): cast class} of a non-SLA spell.
_CAST_CLASS_MEMO: dict = {}


def cast_time_s(name: str, e: dict, own: dict, P: dict, R: dict) -> tuple:
    """(cast seconds, class) of one spell (design 2.4 Q2): rules.json cast_time per_spell, then class (instant SLA / projectile / channeled ray / area), then the default;
    PARAMS['cast_s'] scales all of them relative to the 1.0 s default, PARAMS['cast_class_s'] overrides a class, ``travel_s`` is added to projectiles, ``accelerate_factor``
    multiplies the sum. Every number is level D (no capture exists): the default behaviour is the old constant 1.0 s."""
    ct = R["cast_time"]
    scale = P["cast_s"] / ct["default"]["v"]
    desc = (e.get("desc") or "")
    if own.get("via") in ("sla", "epic"):
        cls = "instant_sla"
    else:
        # the class is a function of the name, the description and the three regexes it reads (engine loop 24, no output change): the key holds all of them
        ck = (name, desc, ct["class_regex"]["channeled_ray"], ct["class_regex"]["projectile"], R["aoe_regex"])
        cls = _CAST_CLASS_MEMO.get(ck)
        if cls is None:
            if re.search(ct["class_regex"]["channeled_ray"], name + " " + desc[:60], re.I):
                cls = "channeled_ray"
            elif re.search(ct["class_regex"]["projectile"], name, re.I):
                cls = "projectile"
            elif _is_aoe(e, R):
                cls = "area"
            else:
                cls = "default"
            _CAST_CLASS_MEMO[ck] = cls
    if name in ct["per_spell"]:
        base = float(ct["per_spell"][name]["v"])
    elif P["cast_class_s"] and cls in P["cast_class_s"]:
        base = float(P["cast_class_s"][cls])
    elif cls in ct["classes"]:
        base = float(ct["classes"][cls]["v"])
    else:
        base = float(ct["default"]["v"])
    t = base * scale + (P["travel_s"] if cls == "projectile" else 0.0)
    return t / _uptime(P), cls


def _halves_on_save(save) -> bool:
    """True when a successful save of the target reduces the damage of the spell: the DC type says "Half ..." or "Reduced Damage".

    The other types in Spells.xml (Daze, Stun, Negates, Death...) do not halve damage, so ``save_chance`` must not touch them. Before
    this check every spell with any ``save`` lost 50 % x save_chance (Sonic Blast: Daze, Will), which only mattered once save_chance > 0.
    [E] Spells.xml DCType strings (117 'Half Damage' + variants, 1 'Daze', 5 'Negates'...); the 50 % factor itself stays [D]."""
    t = str((save or {}).get("type") or "").lower() if isinstance(save, dict) else ""
    return "half" in t or "reduced damage" in t


def _sourced_saves(scenario: dict | None) -> dict:
    """The scenario target's saves (long names) when at least one is non-zero, else {}: an all-zero ``saves`` is the 'not sourced' marker of ``normalize_target``
    (data/targets), so it must not price a DC against a save of 0 (that gave the 5 % floor instead of ``save_chance_default``)."""
    sv = _norm_saves(((scenario or {}).get("target") or {}).get("saves"))
    return sv if any(float(v or 0) != 0.0 for v in sv.values()) else {}


def _mob_saves(scenario: dict | None) -> dict:
    """Saves of the modelled monster (``monsters.monster_at``, already holding the Reaper skull term) for ``mob_saves_from_level``; {} without a target level."""
    sc = scenario or {}
    t = sc.get("target") or {}
    lv = t.get("level") or t.get("cr") or sc.get("level")      # engine loop 123: the file profiles carry cr, not level
    if not lv:
        return {}
    row = monsters.monster_at(int(lv), f"R{_skull(sc)}" if sc.get("skull") else (sc.get("difficulty") or "hard"))
    return _norm_saves(row["saves"])


def spell_dc_level(entry: dict | None) -> int | None:
    """Spell level that prices the DC of a cast (10 + spell level + stat + bonuses, E): ``entry['spell_level']`` for a class spell; None for an SLA, an epic spell or a feat
    spell, which then keep the top-level DC of ``spell_dc_total`` [D: Spells.xml gives them no DC rule]."""
    lv = (entry or {}).get("spell_level")
    return int(lv) if lv and int(lv) > 0 else None


def target_save_chance(entry: dict, vals: dict, scenario: dict | None, P: dict | None = None, _sv: dict | None = None) -> float:
    """Chance that the target makes the saving throw of a spell, from the caster's spell DC against the target's save bonus of that kind, when the scenario
    target carries ``saves`` ({"Fortitude"|"fort": n, "Reflex"|"ref": n, "Will"|"will": n}): the target saves on d20 + bonus >= DC, so ``(21 + bonus - DC) / 20``
    clipped to 5 %..95 % (a natural 1 always fails and a natural 20 always succeeds; d20 rule, E). The DC is the school's row of ``spell_dc_total`` (design 5.1:
    10 + spell level + casting stat + bonuses) when the sheet exports it, else the legacy ``spell_dc`` bonus table. 0.0 when the scenario gives no save or the sheet
    no DC: no boss save is sourced for any target of this repository, so by default the DC does not price anything [D].
    With ``P`` (the spell parameters): the DC is priced at the spell's own level (``dc_per_spell_level``: ``spell_dc_total`` holds the top slot level, ``spell_dc_top``), and
    the target's save gains ``reaper_save_per_skull`` x ``scenario['skull']`` + ``boss_save_bonus``; with ``mob_saves_from_level`` an unsourced target takes the saves of
    ``monsters.monster_at`` instead. Without ``P`` none of these apply (the old numbers).
    ``_sv`` (engine loop 24, internal): ``_sourced_saves(scenario)`` of the same scenario when the caller already has it."""
    sv = _sv if _sv is not None else _sourced_saves(scenario)
    bonus = 0.0
    if not sv and P is not None and P["mob_saves_from_level"]:
        sv = _mob_saves(scenario)             # the monster row already includes the skull term
    elif sv and P is not None:
        bonus = float(P["reaper_save_per_skull"]) * _skull(scenario) + float(P["boss_save_bonus"])
    kind = str(((entry or {}).get("save") or {}).get("versus") or "")
    # a split kind ("Fortitude/Reflex", Thunder Snow): the target takes the better of the two saves (the highest bonus; the best-case save for the target) [M, 2026-12-16]
    kinds = [k for k in kind.split("/") if k in sv] if sv else []
    if not kinds:
        return 0.0
    kind = max(kinds, key=lambda k: float(sv[k]))
    school = (entry or {}).get("school") or ""
    dc = 0.0
    tot, top = vals.get("spell_dc_total"), float(vals.get("spell_dc_top") or 0.0)
    row = (vals.get("spell_dc_by_class") or {}).get((entry or {}).get("dc_class") or "")       # the casting class of the cast, not the primary one (engine loop 129)
    if isinstance(row, dict) and isinstance(row.get("dc"), dict):
        tot, top = row["dc"], float(row.get("top") or 0.0)
    if isinstance(tot, dict):
        dc = float(tot.get(school) or tot.get("All") or 0.0)
    if dc <= 0:
        dc_tab = vals.get("spell_dc")
        dc = _tab(dc_tab, school) if isinstance(dc_tab, dict) else 0.0
        if dc <= 0 and isinstance(dc_tab, dict):
            dc = float(dc_tab.get("All") or 0.0)
    if dc <= 0:
        return 0.0
    lv = spell_dc_level(entry)
    if P is not None and P["dc_per_spell_level"] and top and lv and isinstance(tot, dict) and dc == float(tot.get(school) or tot.get("All") or 0.0):
        dc = dc - top + lv * float(P["dc_per_spell_level"])
    return max(0.05, min(0.95, (21.0 + float(sv[kind]) + bonus - dc) / 20.0))


def resolve_save_chance(entry: dict, vals: dict, scenario: dict | None, P: dict, _sv: dict | None = None) -> float:
    """Chance the target saves against ``entry``: the explicit ``save_chance`` parameter, else the DC-against-save derivation when the scenario target carries
    ``saves``, else ``save_chance_default`` (D, 0.25: no boss save is sourced, so a spell that halves on a save never prices as 'every save fails'). 0.0 for a spell with no save."""
    if not (entry or {}).get("save"):
        return 0.0
    if P["save_chance"]:
        return float(P["save_chance"])
    sv = _sv if _sv is not None else _sourced_saves(scenario)       # ``_sv`` (engine loop 24, internal): the caller's ``_sourced_saves(scenario)``, read once per option build
    if sv or P["mob_saves_from_level"]:
        p = target_save_chance(entry, vals, scenario, P, sv)
        if p or sv:
            return p
    return float(P["save_chance_default"]) if _halves_on_save(entry.get("save")) else 0.0


def _casting_mod(sheet: dict) -> float:
    """Highest of INT / WIS / CHA modifiers from the sheet context (touch attack of a spell); 0 when the sheet carries no abilities."""
    ab = ((sheet or {}).get("context") or {}).get("abilities") if isinstance(sheet, dict) else None
    if not isinstance(ab, dict):
        return 0.0
    return max(((float(ab.get(k) or 10.0) - 10.0) // 2 for k in ("Intelligence", "Wisdom", "Charisma")), default=0.0)


def touch_chance(sheet: dict, scenario: dict | None, P: dict) -> float:
    """Chance that a touch spell hits: ``clamp((21 + BAB + casting_mod - touch_AC) / 20, .05, .95)`` (design 2.4 Q7; d20 rule E). touch_AC = target AC x
    PARAMS['touch_ac_frac'] (D). 1.0 when the target has no AC (every repository target but the WP2 profiles): the old behaviour."""
    ac = ((scenario or {}).get("target") or {}).get("ac")
    if ac is None:
        return 1.0
    vals = sheet.get("values", sheet) if isinstance(sheet, dict) else {}
    bab = float(vals.get("bab") or ((sheet or {}).get("context") or {}).get("bab") or 0.0)
    return max(0.05, min(0.95, (21.0 + bab + _casting_mod(sheet) - float(ac) * P["touch_ac_frac"]) / 20.0))


def sr_chance(vals: dict, cl: float, scenario: dict | None) -> float:
    """Chance that a spell gets past the target's spell resistance (rules.json ``sr``): ``clamp((21 + CL + spell_penetration - SR) / 20, .05, 1)``; 1.0 when
    the target carries no ``sr`` / ``spell_resistance`` (no repository target does) [D whether DDO adds CL]."""
    t = (scenario or {}).get("target") or {}
    sr = t.get("sr", t.get("spell_resistance"))
    if not sr:
        return 1.0
    pen = float(vals.get("spell_penetration") or 0.0)
    return max(0.05, min(1.0, (21.0 + float(cl) + pen - float(sr)) / 20.0))


_TOUCH = re.compile(r"\btouch attack\b|\bmelee touch\b|\branged touch\b", re.I)
_TOUCH_NAMES = re.compile(r"^(?!Inflict .*(?:, Mass$| Damage\b))(Harm|Inflict |Chill Touch|Ghoul Touch|Vampiric Touch|Disrupt|Shocking Grasp|Touch of)", re.I)


#: Module state of :func:`is_touch` (mutated, never rebound; engine loop 24): {(name, description): bool}. The answer is a function of those two strings and the two module
#: patterns above, so the key is complete; a spell table holds a few hundred distinct pairs.
_TOUCH_MEMO: dict = {}


def is_touch(name: str, e: dict) -> bool:
    """Spells that need a touch attack roll: description says so or the name is a touch spell (Harm, Inflict *, Chill Touch ...) [M]."""
    desc = e.get("desc") or ""
    k = (name, desc)
    hit = _TOUCH_MEMO.get(k)
    if hit is None:
        hit = _TOUCH_MEMO[k] = bool(_TOUCH.search(desc)) or bool(_TOUCH_NAMES.match(name or ""))
    return hit


def spell_hit(spell: str, sheet: dict, cl: float, *, metas=(), params: dict | None = None, entry: dict | None = None,
              scenario: dict | None = None, mult: float = 1.0, _full: bool = False, _tgt: dict | None = None) -> dict:
    """One cast, term by term (per cast, target from the scenario):

    damage = sum over parts of  base(CL_eff) x projectiles x (1 + (SP_element + SP_metamagics) / 100) x E_crit(element)
             x mitigation (MRR for elemental, PRR for physical, none for Force/Untyped) x (1 + vuln) x Reaper x debuff x save factor x touch x SR x mult.
    CL_eff = min(CL, ceiling): CL is ``sheet['spell_cl']`` of the spell (spell, then school) when the sheet exports it, else the caster level of the call
    (design 5.1, S8); the ceiling is the spell's own max CL plus the bonuses of ``sheet['spell_max_cl']`` (``'*'`` class bonus, then the spell / school entry; see
    ``_max_cl_bonus``), the Knowledge bonus when the sheet exports none.
    ``mult``: per-spell multiplier (Deathdefy rows of Shout, rules.json spell_overrides).
    ``_full`` / ``_tgt`` (engine loop 24, internal, no output change): ``params`` is already the complete ``_defaults`` dict of the caller (it is not rebuilt: ``_defaults`` of a complete
    dict is that dict), ``_tgt`` is ``_target(scenario)`` of the same scenario, computed once per option build instead of once per priced spell."""
    P = params if (_full and params is not None) else _defaults(params)
    e = entry or tables()[0][spell if spell != "Arcane Initiate" else "Magic Missile"]
    vals = sheet.get("values", sheet)
    tgt = _tgt if _tgt is not None else _target(scenario)
    school = e.get("school")
    eff = effective_cl(vals, spell, e, cl, P)
    n_proj = projectiles(spell, eff)
    msp = _meta_sp(metas)
    total, detail = 0.0, []
    for p in e["parts"]:
        el = p["power"] or p["damage"] or "Force"
        base = part_base(p, eff, spell)
        cap = (rules().get("flat_damage_cap", {}).get("names", {}).get(spell) or {}).get("max_base")
        if cap is not None:
            base = min(base, float(cap))                    # a stated maximum on the base damage (Harm 150) is not a caster-level ceiling that Knowledge lifts [E text]
        spv = _tab(vals.get("spell_power"), el) * (p.get("scale_pct", 100.0) / 100.0)      # e.g. Consume / Stricken 125 % Spell Power
        ce = crit_expect(_tab(vals.get("spell_crit"), el), _tab(vals.get("spell_crit_damage"), el), P["spell_crit_form"],
                         tgt["p_fort"] if P["crit_applies_to_fort"] else 1.0)
        if p["damage"] in _PHYS:
            mit = tgt["prr_f"]
        elif p["damage"] in ("Force", "Untyped", "Adamantine"):
            mit = 1.0
        else:
            mit = tgt["mrr_f"]
        em = vals.get("_elem_mult") or {}
        if immune_to(tgt, p["damage"] or el):
            mit = 0.0                                       # an immune target (undead vs Negative): 0 damage, the healing is not subtracted [D]
        val = base * n_proj * (1 + (spv + msp) / 100.0) * ce * mit * tgt["glob"] * P["debuff_mult"] * float(em.get(el, em.get("*", 1.0)))
        total += val
        detail.append({"element": el, "base": base, "sp": spv, "meta_sp": msp, "e_crit": ce, "damage": val})
    sv = None
    if _tgt is not None and (e or {}).get("save"):            # the scenario's sourced saves, read once with its target factors (engine loop 24)
        sv = _tgt.get("_sv")
        if sv is None:
            sv = _tgt["_sv"] = _sourced_saves(scenario)
    p_save = resolve_save_chance(e, vals, scenario, P, sv)
    save_f = 1.0 - 0.5 * p_save if _halves_on_save(e.get("save")) else 1.0
    touch_f = touch_chance(sheet, scenario, P) if is_touch(spell, e) else 1.0
    sr_f = sr_chance(vals, eff, scenario)
    mult = float(mult) * float(_lookup(vals.get("spell_mult"), spell, school, star=False) or 1.0)
    return {"spell": spell, "cl_eff": eff, "damage": total * save_f * touch_f * sr_f * mult, "parts": detail, "save_factor": save_f, "projectiles": n_proj,
            "save_chance": p_save, "touch": touch_f, "sr": sr_f, "mult": mult,
            "max_cl": e.get("max_cl") or None, "max_cl_ev": e.get("max_cl_ev")}      # the spell's own max CL (U81.4 row) and its evidence level, E / M (None: not a U81.4 row), engine loop 32
