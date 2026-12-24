"""Ki DPS (round 7, WP15): ki spell damage, ki generation, burst vs sustained, interval and the ki contract.

``term(vals, rot, tgt, P, A, L)`` returns the same keys as ``damage._ki_term`` (``dps``, ``per_hit``, ``hits_per_s``, ``duty``) and adds
``interval`` ([lo, hi]), ``flags`` (["ki_unvalidated"] while fewer than ``min_claim_units`` independent characters with a scoreable ki claim
exist), ``evidence`` ("D"), the ki generation model, ki per special attack, a burst and a sustained window and the pool exhaustion time.

The headline is the legacy steady-state number (flat ``ki_per_s``, text dice, ``sum`` combination of the 150 % Melee Power and 100 % Spell
Power scalings), so a guarded delegation from ``damage._ki_term`` (WP3) leaves every existing number unchanged. Everything that is a hypothesis
(rate of ki generation, scaling form, dice conflict, crit form, crit against fortification, the Orchid Blossom ki gain, the starting pool) is
swept in the interval and listed in ``PARAMS`` / ``PARAM_RANGES`` with an evidence letter (E exact, M measured, C community, D hypothesis).
Nothing is fitted to a claim: the repository has zero scoreable ki claims (``data/ki/claims.json``, worklist in ``src#maint-notes-ki``).

Stdlib only; ``damage`` is imported lazily (it will import this module), never at import time.

    python3 -m ddoengine.ki [--json] [--engine ki-caster|handwraps] [--refresh-claims]
"""
from __future__ import annotations

import copy
import functools
import itertools
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "ki"
KI_ENGINES = ("handwraps", "ki-caster")
FLAG = "ki_unvalidated"
EVIDENCE = "D"

#: name -> (default, evidence letter, source). Every D constant has a PARAM_RANGES entry (design 1.3.1).
PARAMS: dict = {
    "ki_per_s": (5.0, "D", "headline flat ki production per second; same value as damage.PARAMS['ki']['ki_per_s'], no source in the repository"),
    "ki_model": ("flat", "D", "'flat' = ki_per_s (headline, legacy); 'derived' = ki_per_hit x hits per second + ki_passive_per_s (the interval always spans both)"),
    "ki_per_hit": (1.0, "D", "ki gained per melee hit; sorts-et-ki.md 4.4 says only 'le Ki se genere au corps a corps', no number"),
    "ki_passive_per_s": (0.0, "D", "ki per second from passives (enhancements, items); no number in the repository"),
    "p_hit": (0.95, "D", "fraction of swings that land (natural 20 always hits, natural 1 always misses: the 0.95 cap is E, the real fraction depends on the target AC)"),
    "melee_style": ("thf", "D", "weapon style whose attack rate feeds the ki generation (staff = thf, handwraps = handwraps); AttackRates.xml rates are E"),
    "ki_pool": (100.0, "D", "ki available at the start of a window; same as actives.PARAMS['ki_pool'] (D)"),
    "burst_s": (30.0, "M", "burst window; design 1.2 C (30 s)"),
    "sustained_s": (180.0, "M", "sustained window; design 1.2 C (180 s, also the Wellspring of Power cooldown)"),
    "orchid_gain": (25.0, "C", "ki gained per Orchid Blossom cast (formules-degats section 7, community); used by the interval upper bound"),
    "orchid_gain_headline": (0.0, "D", "ki gain of Orchid Blossom applied to the headline; 0 keeps the legacy number (damage._KI_SPELLS prices it at cost 0)"),
    "aoe_cap": (6.0, "D", "enemies one cast of an area ki spell (Incinerating Wave) reaches at most, however many are in the pack (audit F5: ki.term ignored n_targets); the spell text gives a wave with no radius, "
                          "so 6 is the width of a clustered pack, swept 3..10; applied as min(n_targets, aoe_cap) to the spells flagged 'hits': 'area' in data/ki/ki.json"),
    "master_x": (False, "M", "OPT-IN since 2026-12-08 (engine loop 9 lead decision: one forum source for a +200 % move of every ki caster at 1 target, and the spells path scales the same riders differently; owner to confirm in game). Master of Fire and Light / Force (and the other Master of X epic feats) proc on ki spells: forum 'Ki Caster Framework' (community-author-40, 2026-11-04, a player who tested it: 'Master of Fire & Light, as well as Master of Force are excellent riders in all Ki Caster builds'; "
                            "'Riders on ki spells also receive the 150% MP scaling'), the ki notes ('Master of X on ki spells'); the Feats.xml and compendium texts say 'damaging spells' and are silent on ki spells"),
    "master_x_per_target": (False, "D", "an area ki cast gives the rider to one target (the literal 'once per cast' of the U81.4 notes), same default as the spells path axis master_x_per_target; True = every target hit"),
    "min_claim_units": (3, "E", "design 1.4: a parameter may be calibrated, and the ki_unvalidated flag lifted, only with >= 3 independent units"),
}

#: D constants swept by the interval (corner enumeration over lo / hi).
PARAM_RANGES: dict = {
    "ki_per_s": (1.0, 10.0),
    "ki_per_hit": (0.5, 3.0),
    "ki_passive_per_s": (0.0, 2.0),
    "p_hit": (0.5, 0.95),
    "ki_pool": (0.0, 200.0),
    "orchid_gain_headline": (0.0, 25.0),
    "aoe_cap": (3.0, 10.0),
    "master_x_per_target": (False, True),             # not swept by the interval (only the area spell is affected); documented range of the D reading
}

#: Master of X riders read from the spells path's data (data/spells/tree_mechanics.json, ``riders`` rows with ``per_epic_level``): no import of ddoengine.spells.
@functools.lru_cache(maxsize=1)
def _master_rows() -> tuple:
    try:
        rows = json.loads((ROOT / "data" / "spells" / "tree_mechanics.json").read_text(encoding="utf-8")).get("riders", [])
    except (OSError, ValueError):
        return ()
    return tuple(r for r in rows if isinstance(r, dict) and r.get("per_epic_level") and not r.get("off"))


def master_riders(build) -> list:
    """Master of X riders a build owns as ``[(average damage per cast, elements)]``: (1d6+4) x epic / legendary levels (level - 20) [E U81.4 notes], once per cast.

    Empty without a build, below level 21 or without the feats. Ownership reads the build's feats as ``Feat: <name>`` like ``spells.rotation``."""
    if build is None:
        return []
    ep = max(0, int(float(getattr(build, "level", 0) or 0)) - 20)
    if not ep:
        return []
    have = {f"Feat: {f.get('name')}" for f in (getattr(build, "feats", None) or []) if isinstance(f, dict) and f.get("name")}
    out = []
    for r in _master_rows():
        if r["enh"] in have:
            n, sides, flat = r["per_epic_level"]
            out.append((ep * (n * (sides + 1) / 2.0 + flat), tuple(r["elements"])))
    return out

_COMBINE = ("sum", "prod")
#: Share of the spell power bonus in the interval's readings of the ki scaling: Update 82.2 (https://www.ddo.com/update-notes/ddo-update-82-2-release-notes, 2026-12-09)
#: "150% melee power that is then multiplied by 25% of spell power". The sentence fixes the 25 %, not how it combines with the melee term (sum or product),
#: so the interval spans both combinations at the headline's share; since engine loop 56 the headline is the literal reading, product at 25 % (damage.PARAMS['ki'], level C) [C] ddo.com Update 82.2 notes, 2026-12-08
SP_PCT_U822 = 25.0
_DICE = ("text", "xml")
_CRIT_FORMS = ("v2", "mit", "wiki")


# --------------------------------------------------------------------------- parameters and data
def default_params() -> dict:
    """Copy of the default value of every ki parameter."""
    return {k: copy.deepcopy(v[0]) for k, v in PARAMS.items()}


def resolve(overrides: dict | None = None, cfg: dict | None = None) -> dict:
    """Effective ki parameters: defaults, then the damage ``P['ki']`` dict (its ki_per_s), then ``overrides``. Unknown keys raise."""
    out = default_params()
    for src in (cfg, overrides):
        for key, value in (src or {}).items():
            if key in ("combine", "mp_pct", "sp_pct"):
                continue                      # scaling keys of damage.PARAMS['ki'], read separately
            if key not in PARAMS:
                raise ValueError(f"unknown ki parameter {key!r} (see ki.PARAMS)")
            out[key] = copy.deepcopy(value)
    return out


@functools.lru_cache(maxsize=None)
def _spells_data(name: str) -> dict:
    """data/spells/<name> as a dict (empty if absent): the files that own a ki spell's cost (rules.json), cooldown (compendium.json) and ceiling (rules.json)."""
    try:
        return json.loads((ROOT / "data" / "spells" / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@functools.lru_cache(maxsize=1)
def spell_table() -> dict:
    """data/ki/ki.json spells (cost, cooldown, max caster level, text dice per caster level): the one table every ki price reads.

    A number that data/spells already owns is read from there by the spell's ``xml_name`` and is not repeated in ki.json (engine loop 50): the Ki
    cost of ``rules.json ki_spells.names``, the cooldown of ``compendium.json`` (ki.json keeps the value as the fallback when that file is absent, as in the public export) and the maximum caster level of the ``rules.json max_cl_u814`` row
    (Ki Bolt 25). Orchid Blossom, the area spells' ceiling (20) and Ki Explosion's cost and cooldown have no other source and stay in ki.json.
    """
    spells = json.loads((DATA / "ki.json").read_text(encoding="utf-8"))["spells"]
    rules, comp = _spells_data("rules.json"), _spells_data("compendium.json")
    costs = (rules.get("ki_spells") or {}).get("names") or {}
    ceilings = (rules.get("max_cl_u814") or {}).get("rows") or {}
    cds = comp.get("spells") or {}
    for spec in spells.values():
        xml = spec.get("xml_name")
        if not xml:
            continue
        if xml in costs:
            spec["ki_cost"] = float(costs[xml])
        if (cds.get(xml) or {}).get("cooldown_s") is not None:
            spec["cooldown_s"] = float(cds[xml]["cooldown_s"])
        if (ceilings.get(xml) or {}).get("v"):
            spec["max_cl"] = int(ceilings[xml]["v"])
    for key, spec in spells.items():
        for field in ("ki_cost", "cooldown_s"):
            if spec.get(field) is None:
                raise ValueError(f"ki spell {key!r} has no {field}: neither data/ki/ki.json nor data/spells has it. Fix: add {field} to data/ki/ki.json for {key}.")
    return spells


@functools.lru_cache(maxsize=1)
def _xml_parts() -> dict:
    """spell -> [(avg per caster level, element)] from the Spells.xml tags in data/spells/spells.json (empty if absent)."""
    out: dict = {}
    try:
        rows = json.loads((ROOT / "data" / "spells" / "spells.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    want = {t["xml_name"]: k for k, t in spell_table().items() if t.get("xml_name")}
    for row in rows:
        key = want.get(row.get("name"))
        if not key:
            continue
        parts = []
        for p in row.get("parts") or []:
            b = p.get("bonus")
            if b and p.get("damage"):
                parts.append((b[0] * (b[1] + 1) / 2.0 + b[2], p["damage"]))
        if parts:
            out[key] = parts
    return out


# [D] Whether a maximum-caster-level bonus lifts the U81.4 cap of a ki spell (reading A) or the cap is hard (reading B), 2026-12-08. The official U81.4 / U82.x
# notes are silent; the only ki data point (a forum thread of 2026-11-06) predates U82.2, which reset Ki Bolt to 25 and the area ki spells to 20, and the
# post-U82.2 point is a Druid, not a ki spell. Off by default: the model keeps the hard caps. The spells path (spells/) adds the bonus, as before.
KI_MAX_CL_BONUS_APPLIES = False


def _cl_ceiling() -> int:
    """Upper bound of the sheet's caster level before the per-spell ceiling: the highest ``max_cl`` of the table, or none when the bonus applies (each spell then applies its own ``max_cl`` + ``max_cl_bonus``)."""
    if KI_MAX_CL_BONUS_APPLIES:
        return 10 ** 6
    return max(int(t.get("max_cl") or 20) for t in spell_table().values())


def max_cl_bonus(vals: dict, name: str) -> float:
    """Maximum-caster-level bonus of the sheet for ki spell ``name``: 0 while ``KI_MAX_CL_BONUS_APPLIES`` is False (level D, hard caps), else the spells rule.

    When on, this is ``spells.formula._max_cl_bonus`` read on the spell's ``xml_name`` (one rule for the spells path and the ki path), so the ceiling is ``max_cl`` + this bonus."""
    if not KI_MAX_CL_BONUS_APPLIES:
        return 0.0
    return float(_damage()._spells_pkg()._max_cl_bonus(vals, spell_table()[name].get("xml_name") or name, None, {}))


def _components(name: str, cl: int, dice: str, bonus: float = 0.0) -> list:
    """[(average damage before scaling, tuple of possible elements)] of one cast of ``name`` at caster level ``cl``.

    ``bonus`` is ``max_cl_bonus`` of the sheet: the ceiling is the spell's own ``max_cl`` plus it."""
    spec = spell_table()[name]
    cl = min(cl, int(spec.get("max_cl") or cl) + bonus) if spec.get("max_cl") else cl      # per-spell ceiling: 25 single target, 20 area (U82.2), see data/ki/ki.json
    if dice == "xml" and name in _xml_parts():
        return [(avg * cl, (el,)) for avg, el in _xml_parts()[name]]
    return [(c["avg"] * cl, tuple(c["elements"])) for c in spec["text_dice_per_cl"]]


# --------------------------------------------------------------------------- ki generation
def _damage():
    """The ``damage`` package, imported on first use (it imports this module lazily): one late import for the helpers that need it."""
    from . import damage
    return damage


def _alacrity_melee(vals: dict, P: dict | None = None) -> float:
    """Melee alacrity %: the shared ``damage._alacrity`` (legacy scalar clamp at 0, ``haste_in_alacrity``, floor and passive cap), so the derived
    ki rate uses the engine's own melee swing rate."""
    d = _damage()
    if P is None:
        P = d.resolve_params(d.ENGINES["ki-caster"]["rotation"], {}, None)
    return d._alacrity(vals, P, "melee-thf", [])


def generation(vals: dict, kp: dict, P: dict | None = None) -> dict:
    """Ki per second from hits and passives.

    ``derived`` = ki_per_hit x (APM x (1 + alacrity) / 60 x p_hit) + ki_passive_per_s with APM from AttackRates.xml at the sheet BAB [E table, D rest].
    ``headline`` follows ``ki_model`` ('flat' by default). ``lo`` / ``hi`` are the corners of PARAM_RANGES.
    """
    d = _damage()
    style = kp["melee_style"] if kp["melee_style"] in d._STYLE_XML else "thf"
    apm = d.base_apm(style, vals.get("bab")) * (1.0 + _alacrity_melee(vals, P) / 100.0)

    def derived(per_hit, passive, p_hit):
        return per_hit * apm / 60.0 * p_hit + passive

    lo_r, hi_r = PARAM_RANGES["ki_per_hit"], PARAM_RANGES["ki_passive_per_s"]
    p_lo, p_hi = PARAM_RANGES["p_hit"]
    der = derived(kp["ki_per_hit"], kp["ki_passive_per_s"], kp["p_hit"])
    flat = float(kp["ki_per_s"])
    head = der if kp["ki_model"] == "derived" else flat
    cands = [flat, der, derived(lo_r[0], hi_r[0], p_lo), derived(lo_r[1], hi_r[1], p_hi), PARAM_RANGES["ki_per_s"][0], PARAM_RANGES["ki_per_s"][1]]
    return {"model": kp["ki_model"], "headline": head, "flat": flat, "derived": der, "lo": min(cands), "hi": max(cands),
            "apm": apm, "hits_per_s": apm / 60.0 * kp["p_hit"], "ki_per_hit": kp["ki_per_hit"], "passive_per_s": kp["ki_passive_per_s"],
            "style": style, "evidence": "D"}


# --------------------------------------------------------------------------- damage per cast
def _option_damage(vals: dict, tgt: dict, P: dict, cfg: dict, name: str, cl: int, *, combine: str, dice: str, form: str, fort: bool,
                   riders=(), riders_only: bool = False, memo: dict | None = None) -> float:
    """Damage of one cast of a ki spell; ``riders`` ([(avg, elements)] from ``master_riders``) add once per cast, in the spell's own element, at the
    spell's scaling [M forum]; ``riders_only`` returns just that part.

    ``memo`` (a dict private to one ``term`` call, where ``vals``, ``tgt``, ``P``, ``cl`` and the rotation do not change) caches the pieces that equal
    inputs price again (the spell's components, the per-element spell power and crit expectation, whole results); None uses a throwaway dict."""
    if memo is None:
        memo = {}                                             # a throwaway memo: one pricing path for every caller
    sp_pct, mp_pct = float(cfg.get("sp_pct", 100.0)), float(cfg.get("mp_pct", 150.0))
    key = ("dmg", name, combine, dice, form, fort, sp_pct, mp_pct, tuple((a, tuple(e)) for a, e in riders), riders_only)
    hit = memo.get(key)
    if hit is not None:
        return hit
    d = _damage()
    mp = d._f(vals.get("melee_power"))
    p_fort = tgt.get("p_fort", 1.0) if fort else 1.0
    ck = ("comps", name, dice)
    cached = memo.get(ck)
    if cached is None:
        bonus = max_cl_bonus(vals, name)
        full = _components(name, cl, dice, bonus)
        cached = memo[ck] = (full, {e for _a, els in full for e in els})
    full, spell_els = cached
    dmg = 0.0
    comps = [] if riders_only else list(full)
    for rd_avg, rd_els in riders:
        el = next((e for e in rd_els if e in spell_els), None)
        if el is not None:
            comps.append((rd_avg, (el,)))
    for avg, els in comps:
        ek = ("el", els)
        el = memo.get(ek)
        if el is None:
            el = memo[ek] = max(els, key=lambda e: d._by_element(vals.get("spell_power"), e))
        spk = ("sp", el)
        sp = memo.get(spk)
        if sp is None:
            sp = memo[spk] = d._sp_eff(vals, el, P, ())
        eck = ("ec", el, p_fort, form)
        ec = memo.get(eck)
        if ec is None:
            c = d._by_element(vals.get("spell_crit"), el)
            ec = memo[eck] = d.spell_crit_expect(c * p_fort / 100.0, d._by_element(vals.get("spell_crit_damage"), el), form)
        scale = (1 + sp_pct / 100 * sp / 100 + mp_pct / 100 * mp / 100) if combine == "sum" \
            else (1 + sp_pct / 100 * sp / 100) * (1 + mp_pct / 100 * mp / 100)
        dmg += avg * scale * ec
    res = memo[key] = dmg * tgt["mrr_f"] * tgt["glob"]
    return res


def _allocate(options: list, rate: float, gain_pct: float, *, window: float | None = None, pool: float = 0.0) -> dict:
    """Greedy ki allocation. ``window`` None = steady state (legacy); else a window of that many seconds starting with ``pool`` ki.

    options: dicts with dmg, cost, cd, name, gain (ki gained per cast, already scaled by the Orchid parameter).
    """
    income_cast = sum(o["gain"] / o["cd"] for o in options)           # ki per second gained by casting the gainers on cooldown
    T = window
    budget = rate + income_cast if T is None else pool + (rate + income_cast) * T
    dps, casts_s, spent, per = 0.0, 0.0, 0.0, {}
    for o in sorted(options, key=lambda o: -(o["dmg"] / o["cost"] if o["cost"] else float("inf"))):
        cap = 1.0 / o["cd"]
        cap_total = cap if T is None else cap * T
        n = cap_total
        if o["cost"] > 0:
            n = min(cap_total, max(0.0, budget) / o["cost"])
            budget -= n * o["cost"]
        r = n if T is None else n / T
        dps += r * o["dmg"]
        casts_s += r
        spent += r * o["cost"]
        per[o["name"]] = {"casts_per_s": r, "dps": r * o["dmg"], "ki_per_s": r * o["cost"], "cooldown_limited": o["cost"] <= 0 or abs(n - cap_total) < 1e-12}
    return {"dps": dps, "casts_s": casts_s, "ki_spent_per_s": spent, "per_spell": per, "income_cast": income_cast}


def n_targets(P: dict, tgt: dict) -> int:
    """Enemies hit: the evaluation parameter ``n_targets`` (damage.PARAMS, what simparse --targets sets), else the normalised target's count."""
    return max(1, int((P or {}).get("n_targets") or 1), int((tgt or {}).get("n_targets") or 1))


def hit_count(spec: dict, n: int, kp: dict) -> float:
    """Enemies one cast reaches: 1 for a single-target spell, min(n_targets, aoe_cap) for an area spell ('hits': 'area' in ki.json) [D]."""
    return float(min(n, max(1.0, float(kp["aoe_cap"])))) if spec.get("hits") == "area" and n > 1 else 1.0


def _options(vals, tgt, P, cfg, names, cl, kp, *, combine, dice, form, fort, gain, riders=(), memo: dict | None = None) -> list:
    tab = spell_table()
    sk = None
    if memo is not None:                                      # the gain-free part of the options is equal for equal pricing inputs
        sk = ("opts", tuple(names), combine, dice, form, fort, float(cfg.get("sp_pct", 100.0)), float(cfg.get("mp_pct", 150.0)),
              tuple((a, tuple(e)) for a, e in riders))
        static = memo.get(sk)
    else:
        static = None
    if static is None:
        static = []
        for nm in names:
            t = tab[nm]
            n_hit = hit_count(t, n_targets(P, tgt), kp)
            base = _option_damage(vals, tgt, P, cfg, nm, cl, combine=combine, dice=dice, form=form, fort=fort, memo=memo) * n_hit
            if riders:                                        # Master of X: once per cast (one target of an area cast) unless master_x_per_target
                base += _option_damage(vals, tgt, P, cfg, nm, cl, combine=combine, dice=dice, form=form, fort=fort, riders=riders, riders_only=True, memo=memo) \
                    * (n_hit if kp.get("master_x_per_target") else 1.0)
            static.append((nm, base, n_hit, float(t["ki_cost"]), float(t["cooldown_s"]), bool(t.get("ki_gain"))))
        if sk is not None:
            memo[sk] = static
    return [{"name": nm, "dmg": base, "targets": n_hit, "cost": cost, "cd": cd, "gain": float(gain) if has_gain else 0.0}
            for nm, base, n_hit, cost, cd, has_gain in static]


def _check_names(names) -> list:
    tab = spell_table()
    names = list(names)
    for nm in names:
        if nm not in tab:
            raise KeyError(f"unknown ki spell {nm!r}; known: {', '.join(sorted(tab))}")
    return names


# --------------------------------------------------------------------------- term
def _owns_orchid(build) -> bool:
    """True when the build's enhancements hold Orchid Blossom (Grandmaster of Flowers)."""
    if build is None:
        return False
    for e in list(getattr(build, "enhancements", None) or []) + list(getattr(build, "destinies", None) or []):
        if any(str(k or "").endswith("Orchid Blossom") for k in (e.get("item"), e.get("selection"))):
            return True
    return False


# --------------------------------------------------------------------------- term memo
#: Sheet fields ``term`` reads (generation, melee and spell power, crit); the caster level enters the key as the resolved ``cl``.
_TERM_VALS = ("melee_power", "spell_power", "universal_spell_power", "spell_crit", "spell_crit_damage", "bab", "alacrity_by_class", "alacrity", "haste_pct")
_TERM_TGT = ("p_fort", "mrr_f", "glob", "n_targets")                       # target fields read by the pricing and ``n_targets``
_TERM_P = ("ki", "spell_crit_form", "n_targets", "universal_in_elements",
           "haste_in_alacrity", "alacrity_floor", "alacrity_passive_cap", "ranged_alacrity_effect", "thrown_alacrity_ceiling", "swf_alacrity", "swf_alacrity_pct")  # P fields read ('caster_level_default' enters through ``cl``)
_TERM_MEMO_MAX = 512                                       # [D] bounded process-wide memo, oldest entry out first (a score holds about 24 distinct terms), 2026-12-16
_TERM_MEMO: dict = {}


def clear_term_memo() -> None:
    """Empty the process-wide ``term`` memo."""
    _TERM_MEMO.clear()


def _freeze(v):
    """Hashable, type-tagged image of a sheet value: equal images mean equal inputs down to int / float / bool and the sign of zero."""
    if isinstance(v, dict):
        return ("d",) + tuple((k, _freeze(x)) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return ("l",) + tuple(_freeze(x) for x in v)
    if isinstance(v, float):
        return v if v != 0.0 else ("z", math.copysign(1.0, v))
    if isinstance(v, (bool, int)):
        return (type(v).__name__, v)
    return v


def _clone(v):
    """Copy of a result built of dicts, lists and tuples (the leaves are immutable)."""
    if isinstance(v, dict):
        return {k: _clone(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clone(x) for x in v]
    if isinstance(v, tuple):
        return tuple(_clone(x) for x in v)
    return v


def _term_key(vals, rot, tgt, P, build, with_interval, d):
    """(key, tables) of one ``term`` call, or None when the call is not memoisable (bonus on, unreadable inputs)."""
    if KI_MAX_CL_BONUS_APPLIES:
        return None                                        # the bonus reads more of the sheet (spells rules): not keyed
    tab, parts = spell_table(), _xml_parts()
    r_ki = (rot or {}).get("ki")
    cl = d._caster_level(vals, P, _cl_ceiling())
    riders = tuple(master_riders(build))
    key = (id(tab), id(parts), with_interval, _freeze(r_ki), _freeze(d._DEFAULT_ROTATIONS["ki-caster"]["ki"]),
           tuple(_freeze(P.get(k)) for k in _TERM_P), cl, tuple(_freeze(vals.get(k)) for k in _TERM_VALS),
           tuple(_freeze(tgt.get(k)) for k in _TERM_TGT), _owns_orchid(build), riders,
           _freeze({k: v[0] for k, v in PARAMS.items()}), _freeze(PARAM_RANGES), SP_PCT_U822, _COMBINE, _DICE, _CRIT_FORMS)
    hash(key)
    return key, (tab, parts)


def term(vals, rot, tgt, P, A, L, *, with_interval: bool = True, build=None) -> dict:
    """Ki spell term of a caster sheet (memoised per process on exactly the values it reads, see ``_term_key``); see ``_term_compute``."""
    d = _damage()
    try:
        got = _term_key(vals, rot, tgt, P, build, with_interval, d)
    except Exception:                                      # unreadable input: the unmemoised path raises its own error
        got = None
    if got is None:
        return _term_compute(vals, rot, tgt, P, A, L, with_interval=with_interval, build=build)
    key, tables = got
    hit = _TERM_MEMO.get(key)
    if hit is not None and hit[0][0] is tables[0] and hit[0][1] is tables[1]:
        res = _clone(hit[2])
        res["flags"] = flags_for("ki-caster")
        A.extend(hit[1])
        return res
    notes: list = []
    res = _term_compute(vals, rot, tgt, P, notes, L, with_interval=with_interval, build=build)
    A.extend(notes)
    if len(_TERM_MEMO) >= _TERM_MEMO_MAX:
        try:
            _TERM_MEMO.pop(next(iter(_TERM_MEMO)), None)
        except (RuntimeError, StopIteration):                  # another thread resized the dict: skip the eviction, the bound is soft
            pass
    _TERM_MEMO[key] = (tables, tuple(notes), _clone(res))
    return res


def _resolve_rotation(cfg: dict, extra: dict, ki_over: dict) -> dict:
    """Ki parameters of a rotation call: ``P['ki']`` ki_per_s, the cfg keys and the rotation's ``ki_params``, all through ``resolve`` so a mistyped key raises (engine loop 117)."""
    given = extra.get("ki_params") or {}
    scaling = ("combine", "mp_pct", "sp_pct")
    bad = [("ki_params", k) for k in given if k not in PARAMS] + [("params", k) for k in cfg if k not in PARAMS and k not in scaling]
    if bad:
        raise ValueError(f"unknown ki parameter {bad[0][1]!r} in the rotation's {bad[0][0]} (see ki.PARAMS). Fix: use one of {sorted(PARAMS)}")
    return resolve({**ki_over, **given}, {"ki_per_s": cfg.get("ki_per_s", 5.0)})


def _term_compute(vals, rot, tgt, P, A, L, *, with_interval: bool = True, build=None) -> dict:
    """Ki spell term of a caster sheet; same call and return keys as ``damage._ki_term`` plus the round 7 fields.

    Added keys: ``interval`` [lo, hi] (dps), ``flags``, ``evidence`` "D", ``ki`` (generation model), ``ki_per_special`` (per spell: ki cost, ki
    gain, damage, damage per ki), ``windows`` {burst, sustained: {seconds, dps}}, ``pool_exhaustion_s`` (None when the pool never runs out),
    ``interval_axes`` (what the interval spans). The headline is the steady-state value of the legacy model.
    """
    from . import damage as d
    cfg = dict(P.get("ki") or {"ki_per_s": 5.0, "combine": "prod", "mp_pct": 150.0, "sp_pct": 25.0})
    names = (rot or {}).get("ki") or d._DEFAULT_ROTATIONS["ki-caster"]["ki"]
    extra: dict = {}
    if isinstance(names, dict):
        cfg.update(names.get("params", {}))
        extra = {k: v for k, v in names.items() if k == "ki_params"}
        names = names.get("spells") or d._DEFAULT_ROTATIONS["ki-caster"]["ki"]
    names = _check_names(names)
    owned_orchid = _owns_orchid(build)
    if owned_orchid and "orchid_blossom" not in names and list(names) == list(d._DEFAULT_ROTATIONS["ki-caster"]["ki"]):
        names = list(names) + ["orchid_blossom"]            # the build owns it: it is cast (audit finding ki-model-bypasses-fidelity-wave)
    ki_over = {k: v for k, v in cfg.items() if k in PARAMS}
    kp = _resolve_rotation(cfg, extra, ki_over)
    combine = cfg.get("combine", "sum")
    form = P.get("spell_crit_form", "v2")
    cl = d._caster_level(vals, P, _cl_ceiling())
    gen = generation(vals, kp, P)
    gain_head = kp["orchid_gain_headline"]
    if owned_orchid and "orchid_gain_headline" not in ki_over and "orchid_gain_headline" not in (extra.get("ki_params") or {}):
        gain_head = kp["orchid_gain"]                       # an owner gains its 25 ki per cast in the headline too (C, formules-degats section 7)
    riders = master_riders(build) if kp["master_x"] else []
    memo: dict = {}                                         # one evaluation: vals, tgt, P, cl and names are fixed below
    opts = _options(vals, tgt, P, cfg, names, cl, kp, combine=combine, dice="text", form=form, fort=False, gain=gain_head, riders=riders, memo=memo)
    head = _allocate(opts, gen["headline"], gain_head)
    dps = head["dps"]
    # windows (headline parameters): the pool makes the burst window higher than the sustained one
    burst_s, sus_s = kp["burst_s"], kp["sustained_s"]
    burst = _allocate(opts, gen["headline"], gain_head, window=burst_s, pool=kp["ki_pool"])["dps"]
    sus = _allocate(opts, gen["headline"], gain_head, window=sus_s, pool=kp["ki_pool"])["dps"]
    demand = sum(o["cost"] / o["cd"] for o in opts)
    net = demand - gen["headline"] - head["income_cast"]
    exhaust = (kp["ki_pool"] / net) if net > 1e-12 else None
    per_special = {o["name"]: {"ki_cost": o["cost"], "ki_gain": o["gain"], "damage": o["dmg"], "targets": o["targets"], "cooldown_s": o["cd"],
                               "damage_per_ki": (o["dmg"] / o["cost"]) if o["cost"] else None} for o in opts}
    lo, hi = dps, dps
    axes: list = []
    if with_interval:
        sp_head = float(cfg.get("sp_pct", 100.0))
        sp_vals = tuple(dict.fromkeys((sp_head, min(sp_head, SP_PCT_U822))))      # [C] U82.2: the interval spans the headline share and the 25 % share
        cfg_ivs = [dict(cfg, sp_pct=v) for v in sp_vals]
        lo, hi = dps, max(dps, burst)
        rate_lo, rate_hi = gen["lo"], gen["hi"]
        pool_hi = max(kp["ki_pool"], PARAM_RANGES["ki_pool"][1])
        gain_hi = max(gain_head, kp["orchid_gain"])
        forms = list(dict.fromkeys((form,) + _CRIT_FORMS))
        for cfg_iv, combine_v, dice_v, form_v, fort_v in itertools.product(cfg_ivs, _COMBINE, _DICE, forms, (False, True)):
            for riders_v in ((riders, []) if riders else (riders,)):      # M-level single-source claim: the lower bound also reads 'no rider'
                o_lo = _options(vals, tgt, P, cfg_iv, names, cl, kp, combine=combine_v, dice=dice_v, form=form_v, fort=fort_v, gain=gain_head, riders=riders_v, memo=memo)
                lo = min(lo, _allocate(o_lo, rate_lo, gain_head)["dps"])
            o_hi = _options(vals, tgt, P, cfg_iv, names, cl, kp, combine=combine_v, dice=dice_v, form=form_v, fort=fort_v, gain=gain_hi, riders=riders, memo=memo)
            hi = max(hi, _allocate(o_hi, rate_hi, gain_hi)["dps"],
                     _allocate(o_hi, rate_hi, gain_hi, window=burst_s, pool=pool_hi)["dps"])
        axes = ["ki_per_s %.2f..%.2f" % (rate_lo, rate_hi), "combine sum|prod at SP %s %% (U82.2)" % "|".join("%g" % v for v in sp_vals), "dice text|xml", "crit form " + "|".join(forms),
                "crit vs fortification off|on", "orchid gain %g..%g" % (gain_head, gain_hi), "burst window with pool up to %g" % pool_hi] + (["Master of X riders on|off"] if riders else [])
    A.append(f"ki: {', '.join(names)}; ki production {gen['headline']:.2f}/s [D, model '{gen['model']}'; flat {gen['flat']:.1f}, derived from hits "
             f"{gen['derived']:.2f}, range {gen['lo']:.2f}..{gen['hi']:.2f}]; scaling '{combine}' of {cfg.get('mp_pct', 150):g} % MP and "
             f"{cfg.get('sp_pct', 25):g} % SP [C, U82.2]; damage metamagics do not apply [E XML]; "
             f"area spells (hits 'area' in ki.json) reach min(n_targets, {kp['aoe_cap']:g}) enemies, {n_targets(P, tgt)} targeted [D]; "
             + ("Master of X riders on ki spells (%s): (1d6+4) x epic levels once per cast, spell scaling [M forum 2026-11-04; E dice]; " % ", ".join("+%.0f %s" % (a, "/".join(e)) for a, e in riders) if riders else "")
             + f"evidence D, flag {FLAG}")
    return {"dps": dps, "per_hit": dps / max(head["casts_s"], 1e-9), "hits_per_s": head["casts_s"], "duty": 1.0,
            "interval": [lo, hi], "flags": flags_for("ki-caster"), "evidence": EVIDENCE, "ki": gen, "ki_per_special": per_special,
            "ki_spent_per_s": head["ki_spent_per_s"], "windows": {"burst": {"seconds": burst_s, "dps": burst}, "sustained": {"seconds": sus_s, "dps": sus}},
            "pool_exhaustion_s": exhaust, "interval_axes": axes, "per_spell": head["per_spell"],
            "master_x": [{"avg": a, "elements": list(e)} for a, e in riders]}


def window_dps(vals, rot, tgt, P, seconds: float, *, pool: float | None = None, rate: float | None = None, build=None) -> float:
    """DPS over a window of ``seconds`` that starts with ``pool`` ki (default the ki_pool parameter); monotone: non-increasing in ``seconds``,
    non-decreasing in ``pool`` and ``rate``. Reads ``rot["ki"]`` like ``term`` (list, or dict {spells, params, ki_params}; ``build`` adds an owned Orchid)."""
    from . import damage as d
    cfg = dict(P.get("ki") or {"ki_per_s": 5.0, "combine": "prod", "mp_pct": 150.0, "sp_pct": 25.0})
    names = (rot or {}).get("ki") or d._DEFAULT_ROTATIONS["ki-caster"]["ki"]
    extra: dict = {}
    if isinstance(names, dict):
        cfg.update(names.get("params", {}))
        extra = {k: v for k, v in names.items() if k == "ki_params"}
        names = names.get("spells") or d._DEFAULT_ROTATIONS["ki-caster"]["ki"]
    names = _check_names(names)
    owned_orchid = _owns_orchid(build)
    if owned_orchid and "orchid_blossom" not in names and list(names) == list(d._DEFAULT_ROTATIONS["ki-caster"]["ki"]):
        names = list(names) + ["orchid_blossom"]
    ki_over = {k: v for k, v in cfg.items() if k in PARAMS}
    kp = _resolve_rotation(cfg, extra, ki_over)
    cl = d._caster_level(vals, P, _cl_ceiling())
    gen = generation(vals, kp, P)
    gain_head = kp["orchid_gain_headline"]
    if owned_orchid and "orchid_gain_headline" not in ki_over and "orchid_gain_headline" not in (extra.get("ki_params") or {}):
        gain_head = kp["orchid_gain"]
    riders = master_riders(build) if kp["master_x"] else []
    opts = _options(vals, tgt, P, cfg, names, cl, kp, combine=cfg.get("combine", "sum"), dice="text", form=P.get("spell_crit_form", "v2"),
                    fort=False, gain=gain_head, riders=riders, memo={})
    return _allocate(opts, gen["headline"] if rate is None else rate, gain_head, window=float(seconds),
                     pool=kp["ki_pool"] if pool is None else pool)["dps"]


# --------------------------------------------------------------------------- claims and the contract of design 1.2 I
def _claims_path() -> Path:
    return DATA / "claims.json"


def refresh_claims(src: Path | None = None, out: Path | None = None) -> dict:
    """Rebuild data/ki/claims.json from src#maint-parses-collectes: every ki-caster / handwraps claim with the reasons it is not scoreable.

    A claim is scoreable when it has a character sheet or build (plan_url or stats shown), a named target or a duration, a measured (not oral)
    figure, and a metric of dps or per hit. Units are counted by build id (plan_url) else author, so repeated posts of one character count once.
    """
    src = src or ROOT / "research" / "parses-collectes.json"
    rows = json.loads(src.read_text(encoding="utf-8")).get("entries", [])
    claims = []
    for e in rows:
        b = e.get("build") or {}
        if b.get("engine") not in KI_ENGINES:
            continue
        reasons = []
        if not b.get("plan_url") and not b.get("stats_shown"):
            reasons.append("no_sheet")
        tgt = str(e.get("target") or "").lower()
        if not e.get("duration_s") and ("non pr" in tgt or "inconnu" in tgt or not tgt):
            reasons.append("no_target_or_duration")
        if e.get("measurement_class") not in ("measured",):
            reasons.append("oral_or_estimate:%s" % e.get("measurement_class"))
        if e.get("metric") not in ("dps", "per_hit"):
            reasons.append("metric:%s" % e.get("metric"))
        unit = (b.get("plan_url") or "").rsplit("/", 1)[-1] or f"{e.get('author')}"
        claims.append({"engine": b.get("engine"), "unit_key": unit, "author": e.get("author"), "date": e.get("date"), "metric": e.get("metric"),
                       "value": e.get("value"), "url": e.get("url"), "target": e.get("target"), "scoreable": not reasons, "reasons": reasons})
    units = sorted({c["unit_key"] for c in claims if c["scoreable"]})
    doc = {"_doc": "Ki claims of src#maint-parses-collectes (WP15). Regenerate with python3 -m ddoengine.ki --refresh-claims.",
           "claims": claims, "n_claims": len(claims), "scoreable_units": units, "n_scoreable_units": len(units)}
    (out or _claims_path()).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return doc


def claims() -> dict:
    try:
        return json.loads(_claims_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"claims": [], "n_claims": 0, "scoreable_units": [], "n_scoreable_units": 0}


def validated() -> bool:
    """True when >= min_claim_units independent characters have a scoreable ki claim (design 1.4)."""
    return claims().get("n_scoreable_units", 0) >= PARAMS["min_claim_units"][0]


def is_ki_engine(engine: str) -> bool:
    return engine in KI_ENGINES


def flags_for(engine: str) -> list:
    """['ki_unvalidated'] for a ki engine until validated(); [] for any other engine."""
    return [FLAG] if is_ki_engine(engine) and not validated() else []


def gear_set_policy(engine: str) -> dict:
    """Publication rules of design 1.2 I for a gear set of ``engine`` (leveling and endgame)."""
    ki = is_ki_engine(engine)
    ranked_only = bool(flags_for(engine))
    return {"engine": engine, "ki_engine": ki, "flags": flags_for(engine), "rank_only": ranked_only,
            "publish_absolute_dps": not ranked_only, "publish_delta_vs_kit_pct": not ranked_only,
            "cross_ranking_with_non_ki": not ki, "evidence": EVIDENCE if ki else None}


def objective_flags(engine: str) -> list:
    """Flags K1, K2 and the gear objective carry for ``engine``."""
    return flags_for(engine)


def annotate(result: dict, engine: str | None = None) -> dict:
    """Add ``flags`` / ``evidence`` / ``interval`` to a ``damage.evaluate`` result of a ki engine (returned copy; other engines unchanged).

    ki-caster: the interval is the one of ``term`` (found in result['ki_term'] when delegated, else recomputed is not possible without the
    sheet, so it falls back to the generic envelope below). handwraps and any result without ``ki_term``: envelope from the actives term, the only
    part of a handwraps result that depends on ki: lo = total without actives, hi = total plus the share of actives a ki rate at the top of
    PARAM_RANGES could add (capped at 2x the actives term) [D].
    """
    engine = engine or result.get("engine")
    out = dict(result)
    if not is_ki_engine(engine):
        return out
    out["flags"] = list(dict.fromkeys(list(result.get("flags") or []) + flags_for(engine)))
    out["evidence"] = EVIDENCE
    terms = result.get("terms") or {}
    total = float(result.get("dps_total") or 0.0)
    kt = result.get("ki_term")
    if isinstance(kt, dict) and kt.get("interval"):
        spell = float(terms.get("spell") or 0.0)
        out["interval"] = [total - spell + kt["interval"][0], total - spell + kt["interval"][1]]
    else:
        act = float(terms.get("actives") or 0.0)
        mult = min(2.0, PARAM_RANGES["ki_per_s"][1] / PARAMS["ki_per_s"][0])
        out["interval"] = [total - act, total + act * (mult - 1.0)]
        if act <= 0.0:
            out["interval_note"] = "degenerate: the actives term is 0 (no build / no active rotation), so the ki-fed specials are not priced; ki rate unknown [D]"
    out["rank_only"] = bool(flags_for(engine))
    return out


def worklist() -> list:
    """Collection items C2 for src#maint-round7-collection (WP8 integrates them)."""
    return [
        "C2.1 ki-caster parse: character sheet screenshot (melee power, spell power Fire / Force, crit, caster level, ki pool) + ki spell rotation + target (name, HP, difficulty) + a >= 30 s combat log or timed kill, >= 3 characters",
        "C2.2 handwraps parse: same, with weapon, doublestrike, ki specials used",
        "C2.3 ki per second measurement: stand next to a training dummy for 60 s of melee and read the ki bar (hits landed, ki gained) for staff and handwraps; this fixes ki_per_hit, ki_passive_per_s and p_hit",
        "C2.4 one Ki Bolt and one Incinerating Wave hit in the combat log with the sheet: settles the dice conflict (text 1d6+1d4 and 1d6+3 against tags 1d6+1d6 and 1d3+1) and the sum / product scaling",
        "C2.5 Orchid Blossom: ki gained per cast and cooldown, read in game",
    ]


# --------------------------------------------------------------------------- CLI
def _reference_rows(engines) -> list:
    from . import damage as d
    rows = []
    for eng in engines:
        spec = d.ENGINES[eng]
        sheet = spec["ref"]
        sc = {}
        res = d.evaluate(sheet, eng, sc)
        row = {"engine": eng, "dps_total": res["dps_total"], "flags": flags_for(eng), "evidence": EVIDENCE}
        if eng == "ki-caster":
            P = d.resolve_params(spec["rotation"], sc, None)
            vals = d._vals(sheet)
            tgt = d._target(sc, vals, P, [])
            t = term(vals, spec["rotation"], tgt, P, [], {})
            row.update({k: t[k] for k in ("dps", "interval", "ki", "windows", "pool_exhaustion_s", "ki_per_special")})
        else:
            row["interval"] = annotate(res, eng)["interval"]
        rows.append(row)
    return rows


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python3 -m ddoengine.ki", description="Ki DPS model (interval, ki generation, claims status).")
    ap.add_argument("--engine", choices=KI_ENGINES)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--refresh-claims", action="store_true", help="rebuild data/ki/claims.json from src#maint-parses-collectes")
    a = ap.parse_args(argv)
    if a.refresh_claims:
        doc = refresh_claims()
        print(f"claims.json: {doc['n_claims']} ki claims, {doc['n_scoreable_units']} scoreable units")
        return 0
    rows = _reference_rows([a.engine] if a.engine else KI_ENGINES)
    cl = claims()
    out = {"engines": rows, "claims": {"n": cl["n_claims"], "scoreable_units": cl["n_scoreable_units"], "needed": PARAMS["min_claim_units"][0]},
           "validated": validated(), "worklist": worklist()}
    if a.json:
        print(json.dumps(out, indent=1, ensure_ascii=False))
        return 0
    print(f"ki claims: {cl['n_claims']} (scoreable units {cl['n_scoreable_units']} / {PARAMS['min_claim_units'][0]} needed) -> flags {flags_for('ki-caster') or 'none'}")
    for r in rows:
        lo, hi = r["interval"]
        print(f"{r['engine']:10s} reference dps {r['dps_total']:12,.0f}  interval [{lo:,.0f} .. {hi:,.0f}]  evidence {r['evidence']}  flags {r['flags']}")
        if "ki" in r:
            k = r["ki"]
            print(f"           ki/s headline {k['headline']:.2f} (derived {k['derived']:.2f}, range {k['lo']:.2f}..{k['hi']:.2f}); burst {r['windows']['burst']['dps']:,.0f} "
                  f"sustained {r['windows']['sustained']['dps']:,.0f}; pool lasts {r['pool_exhaustion_s'] if r['pool_exhaustion_s'] is None else round(r['pool_exhaustion_s'], 1)} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
