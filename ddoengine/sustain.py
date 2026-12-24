"""Sustain and healing output (round 7, WP7; design 2.6 E5 and the numerator of KH, 3.2).

``profile(sheet, scenario)`` turns the sustain keys of a StatSheet (design S14) into HP per second:

    heal_in_dps = (self_heal * amp_self + regen + lifesteal * amp_ls + potion * amp_self) * reaper.self_heal_combat(s)
                  + ally_heal_hps * reaper.heal_other(s)

Order, stated once and tested: the Reaper factor multiplies the base heal and the amplification multiplies that result
(``heal * factor * (1 + amp / 100)``). Two distinct Reaper factors (``reaper.py``, the single source of the tables, nothing is
copied here): in-combat self healing (own heals, regen, lifesteal, potions) uses ``self_heal_combat``; healing given to others
and the heals an ally healer casts on the owner use ``heal_other`` (skull 10: 0.04 versus 0.64). Temp HP is kept out of both
the amplification and the Reaper factor (wiki Temporary hit points). Every tick has a minimum of 1 HP (U40).

The module reads the sheet only through the S14 keys (``lifesteal_pct``, ``hp_regen_hps``, ``incoming_healing_amp``,
``healing_amp_by_school``, ``temp_hp_static``, ``sp_max``, ``sp_regen``) plus the legacy ``healing_amp``, ``sp``, ``spell_power``,
``spell_cl``, ``spell_max_cl``, ``hp``, ``level`` and ``self_heal``; it never reads raw effects. A sheet that carries none of the
S14 keys yields a zero profile with the flag ``sustain_keys_absent``.

``heal_output`` (HP per second delivered to others by the build's heal spells, before the Reaper factor) is the numerator of the
healer criterion KH: the best mix of cure spells under two constraints, the SP budget (``sp_max + sp_regen * window``) and the
window length (cast time), priced with spell power (``spell_power`` Positive, 50 % for Heal and Mass Heal, E) and the caster level
of the sheet. Healing amplification is NOT applied to heals given to others (wiki Healing amplification: it acts on the
recipient); ``PARAMS["hamp_on_ally_heals"]`` can turn it on to read the design wording literally.

Constants live in ``PARAMS = {name: (value, evidence, source)}``; every D constant has a ``PARAM_RANGES`` entry.
CLI: ``python3 -m ddoengine.sustain <ref> [--skull N] [--dps X] [--incoming X] [--json]``.
"""
from __future__ import annotations

import itertools
import json
import math
import sys
from pathlib import Path

from . import reaper

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "sustain" / "sources.json"

#: S14 keys: a sheet with none of them gets the zero profile.
S14_KEYS = ("lifesteal_pct", "hp_regen_hps", "incoming_healing_amp", "healing_amp_by_school", "temp_hp_static", "sp_max", "sp_regen")

PARAMS: dict[str, tuple] = {
    "min_tick": (1.0, "E", "U40: damage and heal per tick have a minimum of 1 (design 2.6 E2/E5)"),
    "tick_s": (1.0, "D", "regeneration / fast-healing tick period in seconds: the game's tick is not in the repository, 1 s keeps hp_regen_hps as a per-second rate"),
    "window_s": (30.0, "D", "default window for heal_output when the scenario gives none (design 3.2: burst window 30 s)"),
    "fight_s": (30.0, "D", "pull length used to price the cure potion floor, same as survival nominal fight_s"),
    "potions_per_pull": (0.5, "D", "cure potions priced as 1 per 2 pulls (src#maint-round7-audit-leveling K5 baseline floor); no consumable data in the repository"),
    "heal_cast_time_s": (2.0, "D", "seconds per heal cast: not in the cache; 2 s keeps the cast-time bound from beating the SP bound in the default window"),
    "mass_targets": (1.5, "D", "effective party members healed by a Mass spell, equal to the KH party_spread (3.2); overheal on undamaged members is not modelled"),
    "self_share": (0.25, "D", "share of a healer's single-target output that lands on the healer itself when the sheet carries no self_heal; used only in that case"),
    "incoming_amp_weight": (1.0, "D", "weight of incoming_healing_amp as extra healing amplification on cures (1 = additive with HAMP); the stat's exact stacking is not documented"),
    "hamp_on_ally_heals": (0.0, "E", "0 = healing amplification does not apply to heals given to others (wiki Healing amplification: it acts on the recipient); 1 = design wording"),
    "hamp_on_potions": (1.0, "E", "potions are cures received: HAMP applies (wiki Healing amplification); E5 literal formula leaves potions un-amplified"),
    "eps_hps": (1e-6, "E", "numeric floor of the denominator of TTL"),
    "ttl_cap_s": (3600.0, "D", "time to live reported when healing covers the whole intake (net <= 0): no death within an hour of the model, flag sustain_exceeds_intake"),
    "heal_tree_slas": (0.0, "D", "1 = heal_output also prices the tree heal SLAs the build owns (Radiant Servant Cure Moderate Wounds / Positive Energy Burst / Positive Energy Aura, Exalted Angel Healing Pillar / Chain Cure / Mass Cure Moderate Wounds) as cooldown-limited options; 0 = the class cure list only, the output of before 2026-12-08"),
    "tree_heal_overheal": (0.0, "D", "share of a tree heal that lands on full-health allies (overheal); 0 like the cure list, which does not model it either, 2026-12-08"),
    "tree_heal_chain_targets": (2.0, "D", "effective allies healed by one Chain Cure (primary bolt plus arcs, each a similar bolt), 2026-12-08: the XML states no count of arcs"),
    "tree_heal_chain_power_share": (0.5, "D", "share of Positive spell power Chain Cure takes: the XML says 'reduced benefit from Spell Power' without a figure, 2026-12-08"),
    "tree_heal_aura_tick_s": (1.0, "D", "seconds between two ticks of the Positive Energy Aura: the XML gives 'Cooldown: 6 seconds' and no tick period, 1 s keeps the figure per second (2026-12-08)"),
    "tree_heal_aura_uptime": (1.0, "D", "share of the window the Positive Energy Aura is up and allies stand in it: the XML states no duration (2026-12-08)"),
    "tree_heal_channel_cd_s": (30.0, "D", "cooldown of the Positive Energy Burst Channel Divinity: the tree XML gives none (Positive Energy Aura states 6 s), 2026-12-08"),
    "default_dps_out": (0.0, "D", "dps_out assumed when a build has lifesteal but no DPS is supplied and damage.evaluate is unavailable: 0 (lifesteal then contributes nothing, flag dps_out_absent)"),
}

PARAM_RANGES: dict[str, tuple] = {
    "tick_s": (1.0, 6.0),
    "window_s": (30.0, 180.0),
    "fight_s": (20.0, 60.0),
    "potions_per_pull": (0.25, 1.0),
    "heal_cast_time_s": (1.0, 3.0),
    "mass_targets": (1.0, 3.0),
    "self_share": (0.1, 0.5),
    "incoming_amp_weight": (0.0, 1.0),
    "default_dps_out": (0.0, 0.0),
    "heal_tree_slas": (0.0, 1.0),
    "tree_heal_overheal": (0.0, 0.5),
    "tree_heal_chain_targets": (1.0, 4.0),
    "tree_heal_chain_power_share": (0.25, 1.0),
    "tree_heal_channel_cd_s": (6.0, 60.0),
    "tree_heal_aura_tick_s": (1.0, 6.0),
    "tree_heal_aura_uptime": (0.25, 1.0),
    "ttl_cap_s": (600.0, 3600.0),
}

_SOURCES: dict | None = None


def sources() -> dict:
    """Parsed data/sustain/sources.json (cached)."""
    global _SOURCES
    if _SOURCES is None:
        with open(DATA_PATH, encoding="utf-8") as f:
            _SOURCES = json.load(f)
    return _SOURCES


def _p(params: dict | None, name: str) -> float:
    if params and name in params:
        return float(params[name])
    return float(PARAMS[name][0])


def _num(x, default: float = 0.0) -> float:
    if isinstance(x, bool) or x is None:
        return default
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _values(sheet: dict | None) -> dict:
    if not sheet:
        return {}
    return sheet.get("values", sheet) if isinstance(sheet.get("values", sheet), dict) else {}


# --------------------------------------------------------------------------- pieces
def tick_floor(amount: float, p: dict | None = None) -> float:
    """Per-tick amount with the U40 minimum: a positive amount below ``min_tick`` heals ``min_tick``; 0 stays 0."""
    amount = _num(amount)
    if amount <= 0:
        return 0.0
    return max(amount, _p(p, "min_tick"))


def apply_heal(base: float, factor: float, amp_pct: float) -> float:
    """The one ordering of E5: Reaper factor on the base heal, then the amplification on that heal (``base * factor * (1 + amp / 100)``)."""
    return _num(base) * float(factor) * max(0.0, 1.0 + _num(amp_pct) / 100.0)  # a heal received is never negative (amp <= -100 % gives 0)


def regen_heal(regen: float, factor: float, p: dict | None = None) -> float:
    """Regeneration received per second: the U40 minimum of ``min_tick`` per real tick applies AFTER the Reaper factor (a source slower than ``tick_s`` ticks once per ``1 / regen`` s)."""
    regen = _num(regen)
    if regen <= 0:
        return 0.0
    period = max(_p(p, "tick_s"), 1.0 / regen)
    return tick_floor(regen * period * float(factor), p) / period


def lifesteal_heal(lifesteal: float, factor: float, amp_pct: float, hits_per_s: float | None, p: dict | None = None) -> float:
    """Lifesteal received per second: factor and amplification first, then the U40 minimum of ``min_tick`` per hit when ``hits_per_s`` is known."""
    out = apply_heal(lifesteal, factor, amp_pct)
    if lifesteal > 0 and hits_per_s:
        out = tick_floor(out / float(hits_per_s), p) * float(hits_per_s)
    return out


def hamp(values: dict, school: str = "Positive") -> float:
    """Healing amplification in percent for ``school``: ``healing_amp_by_school[school]`` when present (a total), else the legacy ``healing_amp``."""
    by = values.get("healing_amp_by_school") or {}
    if isinstance(by, dict) and school in by:
        return _num(by[school])
    return _num(values.get("healing_amp"))


def _spell_power(values: dict, school: str = "Positive") -> float:
    sp = values.get("spell_power")
    if isinstance(sp, dict):
        return _num(sp.get(school))
    return _num(sp)


def _cl_lookup(table, spell: str, school: str, fallback: float) -> float:
    if isinstance(table, dict):
        for k in (spell, school, "*"):
            if k in table and table[k] is not None:
                return _num(table[k], fallback)
    elif table is not None:
        return _num(table, fallback)
    return fallback


def spell_amount(spell: str, cls: str, caster_level: float, power_pct: float, *, max_cl=None) -> float:
    """Average HP of one cast of cache cure ``spell``: dice at caster level (capped), times ``1 + power * share / 100``.

    Dice follow the cache (``base`` once, ``bonus`` per ``per_caster_levels`` levels); Heal and Mass Heal take 50 % of the spell power (E).
    """
    row = sources()["spells"][spell]
    by = row["by_class"].get(cls) or next(iter(row["by_class"].values()))
    cap = max_cl if max_cl else by.get("max_cl")
    c = min(caster_level, cap) if cap else caster_level
    tot = 0.0
    for d in row["dice"]:
        avg = d["n"] * (d["s"] + 1) / 2.0 + (d.get("bonus") or 0)
        tot += avg if d["kind"] == "base" else (c // (d.get("per_caster_levels") or 1)) * avg
    return tot * (1.0 + power_pct * row.get("spell_power_share", 1.0) / 100.0)


SP_COST_CAP = 0.75    # [D] mirrors spells.PARAMS['sp_cost_cap'] (a late import here would grow the import-graph ratchet; a test pins the equality), 2026-12-16


def sp_cost_reduction(values: dict) -> float:
    """Fractional SP cost reduction of the sheet: ``sp_cost_pct`` + ``sp_cost_reduction`` (PERCENT in the Builder data), capped at SP_COST_CAP; same rule as ``spells.sp_cost_reduction`` with the default parameters."""
    pct = _num(values.get("sp_cost_pct")) + _num(values.get("sp_cost_reduction"))
    return max(0.0, min(SP_COST_CAP, pct / 100.0))


def _available_spells(heal_spells, cls: str, class_level: float) -> list[dict]:
    """Heal spells usable at ``class_level``: names given by the caller (all names of the cure line when None) gated by the first class level (E)."""
    src = sources()["spells"]
    names = list(heal_spells) if heal_spells is not None else list(src)
    out = []
    for n in names:
        if isinstance(n, dict):
            n = n.get("name")
        row = src.get(n)
        if not row:
            continue
        by = row["by_class"].get(cls)
        if not by:
            continue
        if by["first_class_level"] <= class_level:
            out.append({"name": n, "cls": cls, "cost": float(by["cost"]), "mass": bool(row["mass"]), "max_cl": by.get("max_cl"),
                        "school": row["school"], "cost_ev": by.get("cost_ev", "E")})
    return out


def _best_mix(spells: list[dict], budget_sp: float, window: float, cast_s: float) -> tuple[float, list]:
    """Maximise the total amount under ``sum(cost n) <= budget_sp`` and ``sum(cast_s n) <= window`` (casts n >= 0, real-valued).

    A two-constraint LP: its optimum lies on a vertex, so every single spell at its tighter bound and every binding pair is tried
    (deterministic, no solver). Returns (total HP over the window, [(spell name, casts)]).
    """
    best = (0.0, [])
    sp_cap = max(budget_sp, 0.0)
    for s in spells:
        n = min(sp_cap / s["cost"], window / cast_s) if s["cost"] > 0 else window / cast_s
        if n * s["amount"] > best[0]:
            best = (n * s["amount"], [(s["name"], n)])
    for i, a in enumerate(spells):
        for b in spells[i + 1:]:
            det = a["cost"] * cast_s - b["cost"] * cast_s
            if abs(det) < 1e-12:
                continue
            # a.cost*na + b.cost*nb = SP ; cast*(na + nb) = window  ->  na + nb = window / cast
            tot_n = window / cast_s
            na = (sp_cap - b["cost"] * tot_n) / (a["cost"] - b["cost"])
            nb = tot_n - na
            if na < 0 or nb < 0:
                continue
            val = na * a["amount"] + nb * b["amount"]
            if val > best[0]:
                best = (val, [(a["name"], na), (b["name"], nb)])
    return best

# --------------------------------------------------------------------------- owned tree heals (opt-in, PARAMS heal_tree_slas)
#: Tree heal SLAs and clickies, one row per enhancement. ``key`` is the build's ``item`` (or ``item / selection``); ``trees`` maps the build's tree name to the
#: class that casts it (None = any class). Numbers are read from the DDO Builder tree XML ("E"): sp / cd from the SpellInfo ``Amount`` (``0 sp max_cl cd``), dice from
#: the item description; ``spell`` rows reuse the cure dice of data/sustain/sources.json. Targets, overheal, the Chain Cure power share and the Channel Divinity
#: cooldown / SP are D (PARAMS). Caster-level cap rule for every row: the SpellInfo ``Amount`` cap when it is non-zero, else the cap of the description text;
#: when both exist and differ (Mass Cure Moderate Wounds: 15 vs 30) the Amount is kept and the cap evidence is D (``cap_ev``), otherwise E.
TREE_HEALS: tuple[dict, ...] = (
    {"name": "Radiant Servant: Cure Moderate Wounds", "key": "Radiant Servant: Cure Moderate Wounds", "trees": {"Radiant Servant": "Cleric", "Radiant Servant (Pal)": "Sacred Fist"},
     "spell": "Cure Moderate Wounds", "sp": 4.0, "cd": 6.0, "mass": False, "src": "Cleric_RadiantServant.tree.xml RSCore2: Amount '0 4 0 6'; dice of sources.json; Amount cap 0 = none stated, so the text cap CL 10 applies"},
    {"name": "Radiant Servant: Positive Energy Burst", "key": "Radiant Servant: Positive Energy Burst", "trees": {"Radiant Servant": "Cleric", "Radiant Servant (Pal)": "Sacred Fist"},
     "dice": ({"kind": "base", "n": 1, "s": 8, "bonus": 0}, {"kind": "bonus", "n": 0, "s": 0, "bonus": 1}), "per": "class_level", "sp": 0.0, "cd": None, "mass": True,
     "src": "RSCore3 description: 1d8 plus 1 per Cleric level (the Sacred Fist tree text says Paladin level; priced at the levels of the casting class, Sacred Fist for that tree) to all nearby allies; no SP or cooldown in the XML (D: SP 0, cooldown PARAMS tree_heal_channel_cd_s)"},
    {"name": "Radiant Servant: Positive Energy Aura", "key": "Radiant Servant: Positive Energy Aura", "trees": {"Radiant Servant": "Cleric", "Radiant Servant (Pal)": "Sacred Fist"},
     "aura": True, "src": "RSPositiveEnergyAura: 1 HP per 3 Cleric levels per tick (the Sacred Fist tree: same text, priced at Sacred Fist levels); tick period and duration not stated (D params tree_heal_aura_tick_s / tree_heal_aura_uptime), no SP, no spell power; targets = mass_targets (D), not the 'number of targets equal to Cleric level' of the text"},
    {"name": "Exalted Angel: Healing Pillar", "key": "Exalted Angel: Holy Strike / Healing Pillar", "trees": {"Exalted Angel": None},
     "dice": ({"kind": "base", "n": 3, "s": 6, "bonus": 6}, {"kind": "bonus", "n": 0, "s": 0, "bonus": 1}), "max_cl": 15.0, "sp": 5.0, "cd": 6.0, "mass": False, "school": "Conjuration", "cap_ev": "E",
     "src": "ExaltedAngel.tree.xml Healing Pillar: 3d6+6 plus 1 per CL (max 15), Amount '0 5 15 6'"},
    {"name": "Exalted Angel: Chain Cure", "key": "Exalted Angel: Heavenly Magic / Chain Cure", "trees": {"Exalted Angel": None},
     "dice": ({"kind": "bonus", "n": 1, "s": 6, "bonus": 3},), "max_cl": 20.0, "sp": 40.0, "cd": 9.0, "mass": "chain", "school": "Conjuration", "cap_ev": "E",
     "src": "ExaltedAngel.tree.xml Chain Cure: 1d6+3 per CL (max 20), Amount '0 40 20 9'; reduced spell power (D share)"},
    {"name": "Exalted Angel: Mass Cure Moderate Wounds", "key": "Exalted Angel: Noble Affinity / Mass Cure Moderate Wounds", "trees": {"Exalted Angel": None},
     "dice": ({"kind": "base", "n": 2, "s": 6, "bonus": 4}, {"kind": "bonus", "n": 0, "s": 0, "bonus": 1}), "max_cl": 15.0, "text_max_cl": 30.0, "cap_ev": "D", "sp": 35.0, "cd": 9.0, "mass": True, "school": "Conjuration",
     "src": "ExaltedAngel.tree.xml Mass Cure Moderate Wounds: 2d6+4 plus 1 per CL, Amount '0 35 15 9' (the text says CL 30: conflicting caps, the Amount 15 is kept by the rule 'SpellInfo Amount when non-zero, else the text cap', evidence D)"},
)


def owned_enh(build) -> list:
    """The ``(tree, key)`` pairs of the enhancements and destinies of ``build`` (key = ``item`` or ``item / selection``), the ownership test of ``TREE_HEALS``."""
    out = []
    for e in list(getattr(build, "enhancements", []) or []) + list(getattr(build, "destinies", []) or []):
        item, sel = e.get("item"), e.get("selection")
        if item:
            out.append((e.get("tree"), item))
            if sel:
                out.append((e.get("tree"), f"{item} / {sel}"))
    return out


def _heal_cl_table(v: dict, cls: str):
    """``spell_cl`` seen by the heal class ``cls``: the sheet's ``'*'`` entry is the primary caster's level, so when ``cls`` casts at a lower level (its own
    ``caster_level[cls]``) that level replaces ``'*'`` and the per-spell entries shift by the same difference. Unchanged when ``cls`` is a top caster or unknown."""
    tbl, own = v.get("spell_cl"), v.get("caster_level")
    if not (isinstance(tbl, dict) and isinstance(own, dict) and tbl.get("*") is not None and own.get(cls) is not None):
        return tbl
    if _num(own[cls]) >= max(_num(x) for x in own.values()):
        return tbl
    d = _num(own[cls]) - _num(tbl["*"])
    return {k: (_num(x) + d if x is not None else x) for k, x in tbl.items()}


def _cap_bonus(v: dict, name: str, school: str) -> float:
    tbl = v.get("spell_max_cl")
    if not isinstance(tbl, dict):
        return 0.0
    return _num(tbl.get("*")) + _cl_lookup({k: x for k, x in tbl.items() if k != "*"}, name, school, 0.0)


def tree_heal_options(owned, sheet_values: dict, cls: str, class_level: float, power_pct: float, params: dict | None = None) -> list[dict]:
    """The tree heals ``owned`` (``owned_enh``) prices for class ``cls`` at ``class_level``, in the shape of ``heal_output``'s mix: ``name``, ``amount`` (HP per cast over
    all targets, after spell power and overheal), ``cost`` (SP), ``cooldown_s``, ``targets``, ``hps_const`` (aura rows, HP per second), ``ev`` and ``src``; the caller adds
    ``max_n`` (casts per window <= window / max(cooldown, cast time)). Dice are E (tree XML), targets and overheal D; the caster level is the sheet's ``spell_cl`` for
    the spell (character level for an SLA of no class) with the XML cap."""
    v = sheet_values
    keys = set(owned)
    out = []
    keep = 1.0 - _p(params, "tree_heal_overheal")
    for row in TREE_HEALS:
        tree = next((t for t, k in sorted(keys, key=lambda x: str(x)) if k == row["key"] and t in row["trees"]), None)
        if tree is None:
            continue
        cls_of = row["trees"][tree]
        if cls_of and cls_of != cls:
            continue
        mass = row.get("mass")
        targets = _p(params, "tree_heal_chain_targets") if mass == "chain" else (_p(params, "mass_targets") if mass else 1.0)
        base = {"name": row["name"], "targets": targets, "ev": {"amount": "E", "targets": "D", "overheal": "D", **({"max_cl": row["cap_ev"]} if "cap_ev" in row else {})},
                "src": row["src"]}
        if row.get("aura"):
            hps = (math.floor(class_level / 3.0) / max(_p(params, "tree_heal_aura_tick_s"), 1e-9) * _p(params, "tree_heal_aura_uptime")
                   * _p(params, "mass_targets") * keep)
            out.append(dict(base, amount=0.0, cost=0.0, cooldown_s=0.0, hps_const=hps,
                            ev={"amount": "E", "tick": "D", "uptime": "D", "targets": "D (mass_targets)", "overheal": "D"}))
            continue
        if row.get("spell"):
            cl = _cl_lookup(_heal_cl_table(v, cls), row["spell"], "Conjuration", class_level)
            cap0 = (sources()["spells"][row["spell"]]["by_class"].get(cls) or {}).get("max_cl", 10)
            amount = spell_amount(row["spell"], cls, cl, power_pct, max_cl=cap0 + _cap_bonus(v, row["spell"], "Conjuration"))
            cd, sp = row["cd"], row["sp"]
        else:
            school = row.get("school", "Conjuration")
            if row.get("per") == "class_level":
                cl, cap = class_level, None
            else:
                cl = _cl_lookup(_heal_cl_table(v, cls), row["name"], school, _num(v.get("level"), class_level))
                cap = row["max_cl"] + _cap_bonus(v, row["name"], school)
            c = min(cl, cap) if cap else cl
            tot = 0.0
            for d in row["dice"]:
                avg = d["n"] * (d["s"] + 1) / 2.0 + d["bonus"]
                tot += avg if d["kind"] == "base" else math.floor(c) * avg
            share = _p(params, "tree_heal_chain_power_share") if mass == "chain" else 1.0
            amount = tot * (1.0 + power_pct * share / 100.0)
            cd = row["cd"] if row["cd"] is not None else _p(params, "tree_heal_channel_cd_s")
            sp = row["sp"]
        out.append(dict(base, amount=amount * targets * keep, cost=float(sp), cooldown_s=float(cd), hps_const=0.0))
    return out


def _best_mix_capped(spells: list[dict], capped: list[dict], budget_sp: float, window: float, cast_s: float) -> tuple[float, list]:
    """``_best_mix`` with the ``capped`` options bounded above by ``max_n`` casts. A vertex of the LP puts each capped option at 0, at its bound or in the basis,
    so the 3^k states are tried (k <= 5); the uncapped ``spells`` go through ``_best_mix`` on the SP and time left. Deterministic, no solver."""
    best = (0.0, [])
    for states in itertools.product((0, 1, 2), repeat=len(capped)):     # 0 = unused, 1 = at its bound, 2 = free (bounded afterwards)
        sp, win, val, fixed = max(budget_sp, 0.0), window, 0.0, []
        free = []
        for o, st in zip(capped, states):
            if st == 1:
                sp -= o["cost"] * o["max_n"]
                win -= cast_s * o["max_n"]
                val += o["amount"] * o["max_n"]
                fixed.append((o["name"], o["max_n"]))
            elif st == 2:
                free.append(o)
        if sp < -1e-9 or win < -1e-9:
            continue
        v, mix = _best_mix(list(spells) + free, max(sp, 0.0), max(win, 0.0), cast_s)
        caps = {o["name"]: o["max_n"] for o in free}
        if any(n > caps.get(nm, math.inf) + 1e-9 for nm, n in mix):
            continue
        if val + v > best[0]:
            best = (val + v, fixed + mix)
    return best


def heal_output(sheet: dict, scenario: dict | None = None, *, heal_spells=None, heal_class: str | None = None,
                class_level: float | None = None, params: dict | None = None, owned=None) -> dict:
    """HP per second delivered to others by cure spells over the window (before the Reaper factor), with the mix chosen.

    Returns {"hps", "window_s", "mix", "sp_total", "n_spells", "flags", "assumptions"}. 0 with the flag ``no_heal_spells`` when no
    spell is known (a non-healer engine and no ``heal_spells`` argument or scenario key).

    Opt-in ``PARAMS["heal_tree_slas"]`` with ``owned`` (``owned_enh(build)``): the tree heal SLAs of ``TREE_HEALS`` the build owns join the mix as cooldown-limited
    options (casts <= window / max(cooldown, cast time), own SP cost); ``hps`` then includes them and the key ``tree_heals`` reports ``hps_class_list`` (the figure
    without them, with the same ``hamp_on_ally_heals`` multiplier as ``hps``), the options and the aura. Off (default) the result is the same dict as before, without that key.
    """
    sc = scenario or {}
    v = _values(sheet)
    flags, notes = [], []
    engine = sc.get("engine")
    dflt = sources()["engine_defaults"].get(engine or "", {})
    names = heal_spells if heal_spells is not None else sc.get("heal_spells")
    cls = heal_class or sc.get("heal_class") or dflt.get("heal_class")
    if names is None and not dflt:
        return {"hps": 0.0, "window_s": 0.0, "mix": [], "sp_total": 0.0, "n_spells": 0, "flags": ["no_heal_spells"], "assumptions": []}
    if not cls:
        cls = "Cleric"
        notes.append("heal class assumed Cleric (D)")
    lvl = class_level if class_level is not None else sc.get("heal_class_level")
    if lvl is None:
        lvl = _num(v.get("level"), 36.0)
        notes.append(f"class level assumed = character level {lvl:g} (single-class healer, D)")
    window = _num(sc.get("window_s"), _p(params, "window_s")) or _p(params, "window_s")
    cast_s = _p(params, "heal_cast_time_s")
    sp_max = _num(v.get("sp_max")) or _num(v.get("sp"))
    pool = sp_max + _num(v.get("sp_regen")) * window + _num(sc.get("sp_regen")) * window
    power = _spell_power(v, "Positive")
    spells = _available_spells(names, cls, float(lvl))
    keep = 1.0 - sp_cost_reduction(v)
    if keep != 1.0:
        for s in spells:
            s["cost"] *= keep                            # SP side only: the cast time is unchanged
    tree_opts = []
    if owned and _p(params, "heal_tree_slas"):
        tree_opts = tree_heal_options(owned, v, cls, float(lvl), power, params)
    if not spells and not tree_opts:
        return {"hps": 0.0, "window_s": window, "mix": [], "sp_total": pool, "n_spells": 0, "flags": ["no_heal_spells"], "assumptions": notes}
    for s in spells:
        cl = _cl_lookup(_heal_cl_table(v, cls), s["name"], s["school"], float(lvl))
        tbl = v.get("spell_max_cl")                       # BONUSES on the spell's own max CL ('*' class bonus, then the spell / school entry)
        bonus = (_num(tbl.get("*")) if isinstance(tbl, dict) else 0.0) + (_cl_lookup({k: x for k, x in tbl.items() if k != "*"}, s["name"], s["school"], 0.0)
                                                                          if isinstance(tbl, dict) else 0.0)
        cap = s["max_cl"]
        s["amount"] = spell_amount(s["name"], cls, cl, power, max_cl=((cap + bonus) if cap else None))
        if s["mass"]:
            s["amount"] *= _p(params, "mass_targets")
        if s["cost_ev"] != "E":
            flags.append(f"cost_estimated:{s['name']}")
    if pool <= 0:
        flags.append("no_sp_pool")
    total, mix = _best_mix(spells, pool, window, cast_s)
    tree_info = None
    if tree_opts:
        class_total, aura = total, 0.0
        capped = []
        for o in tree_opts:
            if o["hps_const"]:
                aura += o["hps_const"] * window
            else:
                o["max_n"] = window / max(o["cooldown_s"], cast_s)
                capped.append(o)
        total, mix = _best_mix_capped(spells, capped, pool, window, cast_s)
        total += aura
        m = 1.0 + _p(params, "hamp_on_ally_heals") * hamp(v) / 100.0          # the same multiplier as hps, so hps == hps_class_list + aura_hps
        tree_info = {"hps_class_list": class_total * m / window if window > 0 else 0.0, "aura_hps": aura * m / window if window > 0 else 0.0,
                     "options": [{k: o[k] for k in ("name", "amount", "cost", "cooldown_s", "targets", "ev", "src") if k in o}
                                 | {"hps_cap": (o["amount"] / max(o["cooldown_s"], cast_s)) if not o["hps_const"] else o["hps_const"]} for o in tree_opts]}
        flags.append("tree_heal_slas")
        notes.append("tree heal SLAs priced (opt-in): dice E, target counts and overheal D")
    total_raw = total                                  # before the hamp_on_ally_heals multiplier: the healer's own share is taken from this one
    if hamp_on := _p(params, "hamp_on_ally_heals"):
        total *= 1.0 + hamp_on * hamp(v) / 100.0
        notes.append("hamp_on_ally_heals on: design wording (healing amplification applied to heals given)")
    out = {"hps": total / window if window > 0 else 0.0, "hps_pre_hamp": total_raw / window if window > 0 else 0.0, "window_s": window, "mix": [(n, round(k, 3)) for n, k in mix],
           "sp_total": pool, "n_spells": len(spells), "flags": flags, "assumptions": notes}
    if tree_info is not None:
        out["tree_heals"] = tree_info
    return out


def potion_floor(values: dict, level: float, params: dict | None = None) -> float:
    """Cure-potion floor in HP per second (before amplification and Reaper): one potion per 2 pulls, priced as its tier's cure spell at CL = level."""
    tier = None
    for t in sources()["potions"]["tiers"]:
        if level >= t["min_level"]:
            tier = t
    if not tier:
        return 0.0
    row = sources()["spells"][tier["spell"]]
    cls = "Cleric" if "Cleric" in row["by_class"] else next(iter(row["by_class"]))
    heal = spell_amount(tier["spell"], cls, level, 0.0)       # potions carry no spell power
    return heal * _p(params, "potions_per_pull") / _p(params, "fight_s")


def _zero(flags: list, assumptions: list) -> dict:
    return {"temp_hp": 0.0, "self_heal_hps": 0.0, "regen_hps": 0.0, "lifesteal_hps": 0.0, "ally_heal_hps": 0.0, "heal_in_dps": 0.0,
            "potion_floor_hps": 0.0, "heal_output": 0.0, "evidence": "D", "assumptions": assumptions, "flags": flags}


# --------------------------------------------------------------------------- public API
def _regen_hps(v: dict, params) -> float:
    """HP regeneration per second, base rate (the U40 minimum of one HP per tick applies after the Reaper factor, see ``regen_heal``)."""
    return max(0.0, _num(v.get("hp_regen_hps")))


VAMPIRISM_ICD_MIN_HP = 3.0     # [E] ItemBuffs.xml: Vampirism 2 (3 hp) and 3 (4.5 hp) have a 1 s internal cooldown, Lesser / 1 do not, 2026-12-16


def _weapon_lifesteal_hps(per_hit: dict, rates: dict) -> tuple:
    """``(hp_per_s, procs_per_s)`` of the weapon Vampirism buffs: per hand ``hp_per_hit x weapon hits per second``, at most one proc per second on Vampirism 2 and 3 (1 s internal
    cooldown); ``procs_per_s`` is the same capped rate summed over the hands, the hit rate of the U40 per-hit minimum."""
    tot = procs = 0.0
    for hand in ("main", "off"):
        hp, r = _num(per_hit.get(hand)), max(0.0, _num(rates.get(hand)))
        if hp > 0 and r > 0:
            r = min(r, 1.0) if hp >= VAMPIRISM_ICD_MIN_HP else r
            tot += hp * r
            procs += r
    return tot, procs


def _lifesteal_hps(sheet, sc, v, dps_out, hits_per_s, params, flags: list, notes: list) -> tuple:
    """Lifesteal HP/s. With ``lifesteal_hp_per_hit`` (the Vampirism buffs, E) it is ``hp per hit x WEAPON hits per second`` per hand (hits from ``damage.evaluate`` of the
    scenario engine, else ``hits_per_s``; a spell engine hits with no weapon, so 0); otherwise (sheet without it, or no hit rate) ``lifesteal_pct`` of the build's DPS
    (argument, scenario, ``damage.evaluate``, default); fills ``flags`` / ``notes``.
    Returns ``(hp_per_s, procs_per_s)``: the second is the (internal-cooldown capped) weapon hit rate the first used, ``None`` on the DPS-share fallback."""
    ls_frac = _num(v.get("lifesteal_pct")) / 100.0
    if ls_frac <= 0:
        return 0.0, None
    per_hit = v.get("lifesteal_hp_per_hit")
    per_hit = per_hit if isinstance(per_hit, dict) and any(_num(x) > 0 for x in per_hit.values()) else None
    d = dps_out if dps_out is not None else sc.get("dps_out")
    ev = None
    if sc.get("engine") and (per_hit or d is None):
        try:
            from . import damage
            ev = damage.evaluate(sheet, sc["engine"], sc)
        except Exception as exc:                          # noqa: BLE001 - any failure degrades to the dps_out path, never raises into scoring
            notes.append(f"damage.evaluate failed: {type(exc).__name__}")
    if per_hit:
        rates = None
        main_only = _num(per_hit.get("main")) > 0
        if ev is not None:
            det = ev.get("details") or {}
            if ev.get("kind") == "caster":
                rates = {"main": 0.0, "off": 0.0}
            elif "hits_mh_min" in det:
                rates = {"main": _num(det["hits_mh_min"]) / 60.0, "off": _num(det.get("hits_oh_min")) / 60.0}
            elif ev.get("hits_per_s") is not None:
                rates = {"main": _num(ev["hits_per_s"]), "off": 0.0 if main_only else _num(ev["hits_per_s"])}
        hps = hits_per_s if hits_per_s is not None else sc.get("hits_per_s")
        if rates is None and hps is not None:
            rates = {"main": _num(hps), "off": 0.0 if main_only else _num(hps)}
        if rates is not None:
            lifesteal, procs = _weapon_lifesteal_hps(per_hit, rates)
            notes.append(f"lifesteal {lifesteal:.2f} hp/s = hp per hit x weapon hits per second")
            return lifesteal, procs
    if d is None and ev is not None:
        d = ev.get("dps_total")
        notes.append("dps_out from damage.evaluate")
    if d is None:
        d = _p(params, "default_dps_out")
        flags.append("dps_out_absent")
    notes.append(f"lifesteal {ls_frac * 100:g} % of {float(d):.0f} dps_out")
    return ls_frac * float(d), None


def profile(sheet: dict, scenario: dict | None = None, *, incoming_dps: float | None = None, dps_out: float | None = None,
            hits_per_s: float | None = None, skull: int | None = None, heal_spells=None, params: dict | None = None, owned=None) -> dict:
    """Sustain profile of a sheet (design 2.6 E5). ``owned`` (``owned_enh(build)``) with ``params={"heal_tree_slas": 1}`` prices the owned tree heal SLAs in ``heal_output``.

    Keys (floats unless noted): ``temp_hp`` (static, outside HAMP and Reaper), ``self_heal_hps``, ``regen_hps``, ``lifesteal_hps``
    (bases, before Reaper and amplification), ``ally_heal_hps`` (scenario input, before Reaper), ``potion_floor_hps``,
    ``heal_output`` (HP/s given to others, before Reaper, numerator of KH), ``heal_in_dps`` (final, with Reaper and amplification),
    ``evidence`` (str), ``assumptions`` and ``flags`` (list of str). Added keys: ``heal_in_self_dps``, ``heal_in_ally_dps``,
    ``skull``, ``reaper_self``, ``reaper_other``, ``amp_self_pct``, ``amp_lifesteal_pct``, ``heal_mix``, ``evidence_by_term`` and, when
    ``incoming_dps`` is given, ``incoming_dps``, ``net_in_dps``, ``ttl_s``, ``ehp_time``, ``x_self`` (self heal / intake, the K5 ratio).

    ``dps_out`` (the build's DPS, lifesteal base) comes from the argument, then ``scenario["dps_out"]``, then ``damage.evaluate`` when the
    scenario names an ``engine``; ``skull`` from the argument then ``scenario["skull"]`` (0 = Reaper off). Deterministic, no I/O besides sources.json.
    """
    sc = scenario or {}
    v = _values(sheet)
    flags: list[str] = []
    notes: list[str] = []
    if not any(k in v for k in S14_KEYS):
        return _zero(["sustain_keys_absent"], ["the sheet carries none of the S14 sustain keys: zero profile (ask the sheet producer for them)"])
    missing = [k for k in S14_KEYS if k not in v]
    if missing:
        notes.append("S14 keys absent, read as 0: " + ", ".join(missing))
    s = reaper.check_skull(skull if skull is not None else (sc.get("skull") or 0))
    f_self, f_other = reaper.self_heal_combat(s), reaper.heal_other(s)

    level = _num(v.get("level"), _num(sc.get("level"), 36.0))
    # amplifications (percent)
    inc = _num(v.get("incoming_healing_amp")) * _p(params, "incoming_amp_weight")
    amp_cure = hamp(v, "Positive") + inc
    amp_ls = _num(v.get("incoming_healing_amp"))
    # --- bases
    out = heal_output(sheet, sc, heal_spells=heal_spells, params=params, owned=owned)
    flags += [f for f in out["flags"] if f != "no_heal_spells" or heal_spells is not None]
    notes += out["assumptions"]
    self_heal = _num(v.get("self_heal"))
    kit_on = "potion_heal_hps" in v          # the consumables baseline was applied to this sheet (consumables.apply): the heals are explicit
    if not self_heal and out["hps"] > 0 and not kit_on:
        # a healer's own cures when the sheet exports no self_heal (the key would already hold the pull-based figure otherwise)
        self_heal = out.get("hps_pre_hamp", out["hps"]) * _p(params, "self_share")   # amplified once, in apply_heal
        notes.append("self_heal_hps = heal_output x self_share (sheet has no self_heal)")
    regen = _regen_hps(v, params)
    lifesteal, ls_procs = _lifesteal_hps(sheet, sc, v, dps_out, hits_per_s, params, flags, notes)
    # consumable heals: the explicit baseline of data/consumables (potions, wands, scrolls, clickies) when the sheet carries it, else the legacy cure-potion floor
    potion = _num(v.get("potion_heal_hps")) if kit_on else potion_floor(v, level, params)
    temp = _num(v.get("temp_hp_static")) + _num(sources()["engine_defaults"].get(sc.get("engine") or "", {}).get("temp_hp"),
                                                _num(sources()["temp_hp_default"]["v"]))
    ally = _num(sc.get("ally_heal_hps"))

    # --- E5 sum: factor on the base, amplification on that result
    amp_pot = amp_cure if _p(params, "hamp_on_potions") else inc
    hps_hit = ls_procs if ls_procs is not None else (hits_per_s if hits_per_s is not None else sc.get("hits_per_s"))      # U40: 1 HP per tick / per hit, after factor and amplification; the weapon path's own capped hit rate first
    self_part = (apply_heal(self_heal, f_self, amp_cure) + regen_heal(regen, f_self, params)
                 + lifesteal_heal(lifesteal, f_self, amp_ls, hps_hit, params) + apply_heal(potion, f_self, amp_pot))
    ally_part = apply_heal(ally, f_other, 0.0)
    heal_in = self_part + ally_part

    res = {"temp_hp": temp, "self_heal_hps": self_heal, "regen_hps": regen, "lifesteal_hps": lifesteal, "ally_heal_hps": ally,
           "heal_in_dps": heal_in, "potion_floor_hps": potion, "heal_output": out["hps"], "evidence": "D",
           "assumptions": notes, "flags": flags,
           "heal_in_self_dps": self_part, "heal_in_ally_dps": ally_part, "lifesteal_hits_per_s": _num(hps_hit), "skull": s, "reaper_self": f_self, "reaper_other": f_other,
           "amp_self_pct": amp_cure, "amp_lifesteal_pct": amp_ls, "heal_mix": out["mix"],
           "evidence_by_term": {"heal_spells": "E", "spell_power": "E", "hamp": "E", "reaper": "E", "regen": "D", "lifesteal": "D",
                                "potion": "D", "temp_hp": "D"}}
    if incoming_dps is not None:
        inc_dps = max(0.0, float(incoming_dps))
        hp = _num(v.get("hp")) + temp
        net = inc_dps - heal_in
        ttl = min(_p(params, "ttl_cap_s"), hp / max(_p(params, "eps_hps"), net)) if hp > 0 else 0.0
        res.update({"incoming_dps": inc_dps, "net_in_dps": net, "ttl_s": ttl, "ehp_time": ttl * inc_dps,
                    "x_self": self_part / inc_dps if inc_dps > 0 else None})
        if net <= 0:
            res["flags"] = flags + ["sustain_exceeds_intake"]
    return res


# --------------------------------------------------------------------------- CLI
def _load_sheet(ref: str) -> tuple[dict, dict, object]:
    """``(sheet, scenario, build)`` of a ref; ``build`` is None for a sheet .json."""
    p = Path(ref)
    if p.suffix.lower() == ".json" and p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        return d, {}, None
    from . import simparse, stats, scenario as scn
    build = simparse.load_build(ref)
    sc = scn.get("P0")
    return stats.compute(build, sc), sc, build


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="ddoengine.sustain", description="Print the sustain profile of a build (ddobuildhub id, build file) or of a sheet .json.")
    ap.add_argument("ref")
    ap.add_argument("--skull", type=int, default=0)
    ap.add_argument("--dps", type=float, default=None, help="dps_out for lifesteal (default: damage.evaluate when --engine is given)")
    ap.add_argument("--engine", default=None)
    ap.add_argument("--incoming", type=float, default=None, help="incoming DPS: adds ttl_s, ehp_time and x_self")
    ap.add_argument("--window", type=float, default=None)
    ap.add_argument("--heal-tree-slas", action="store_true", help="price the tree heal SLAs the build owns (PARAMS heal_tree_slas, D, off by default); needs a build ref, not a sheet .json")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        sheet, sc, build = _load_sheet(a.ref)
    except Exception as exc:                            # noqa: BLE001
        print(f"error: cannot load {a.ref!r}: {type(exc).__name__}: {exc}\nFix: pass a ddobuildhub id, a data/builds file or a sheet .json", file=sys.stderr)
        return 2
    sc = dict(sc)
    if a.engine:
        sc["engine"] = a.engine
    if a.window:
        sc["window_s"] = a.window
    params = owned = None
    if a.heal_tree_slas:
        if build is None:
            print("error: --heal-tree-slas needs a build, a sheet .json carries no enhancements\nFix: pass a ddobuildhub id or a build file", file=sys.stderr)
            return 2
        params, owned = {"heal_tree_slas": 1.0}, owned_enh(build)
    res = profile(sheet, sc, incoming_dps=a.incoming, dps_out=a.dps, skull=a.skull, params=params, owned=owned)
    if a.json:
        print(json.dumps(res, indent=1, sort_keys=True, default=str))
    else:
        for k in ("temp_hp", "self_heal_hps", "regen_hps", "lifesteal_hps", "potion_floor_hps", "ally_heal_hps", "heal_output", "heal_in_dps"):
            print(f"{k:18s} {res[k]:10.2f}")
        print("skull", res.get("skull"), "reaper self/other", res.get("reaper_self"), res.get("reaper_other"))
        for k in ("ttl_s", "x_self"):
            if k in res:
                print(f"{k:18s} {res[k]:10.2f}")
        print("evidence", res["evidence"], "flags", res["flags"])
        for n in res["assumptions"]:
            print(" -", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
