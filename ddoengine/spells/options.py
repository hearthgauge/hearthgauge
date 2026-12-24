"""The priced options of a rotation: SP economy (cost reduction, pool, regen, windows, Wellspring), hit counts, build_options.
Depends on params, tables, spellbook, formula.
"""
from __future__ import annotations

import hashlib
import math
import pickle
import re
import sys
from itertools import islice
from contextlib import contextmanager
from .params import _defaults
from .tables import compendium, dot_stacks, rules, tables
from .spellbook import _MEMO_AOE_HITS, _cooldown, _is_zone, _sp_cost, is_cantrip, target_allows
from .formula import _halves_on_save, _matches, _mech_rows, _scale_all, _scenario_flag, _spell_elements, _target, _uptime, cast_time_s, effective_cl, spell_hit, spell_mults, tree_overrides, tree_riders, zones_on


#: [D] engine loop 14, 2026-12-11: the PARAMS that set only the cast times (``cast_s``, ``cast_uptime``, ``cast_class_s``: read by ``cast_time_s`` / ``_uptime``, never by
#: ``spell_hit``), left out of the pricing key below so that the re-solves of the cast-time axes of a sensitivity interval share the damage of the options of the base run.
_TIMING_KEYS = ("cast_s", "cast_uptime", "cast_class_s")
#: [D] engine loop 49, 2026-12-15: the PARAMS key of the monster life that caps a DoT (``dot_life_s``). Left out of :func:`_pricing_key`: only :func:`_option_damage` reads it, and only for an option whose ``entry["dot"]`` is a
#: non-aura DoT, so the keys of such a spell (:func:`_dot_priced`) and the damage memo of a DoT (:func:`_priced`) carry it, and the keys of every other spell do not: a leveling evaluation re-solves the same sheet under several
#: lives and priced every spell again for each. Output identical: ``tests/engine/test_perf_cache.py`` (the DoT-life identity test).
_LIFE_KEY = "dot_life_s"
#: [D] engine loop 57, 2026-12-15: the PARAMS no pricing reads, left out of :func:`_pricing_key`: ``_eb_ratio`` (the shot ratio of a re-priced variant, read by the variant arithmetic of ``spell_rotation`` only),
#: ``inevitable_dot`` (the Inevitable DoT stacking mode, read by the Eldritch Blast shot and the assumptions text only), ``_ws_u`` (the Wellspring uptime handed to the Eldritch Blast shot; the options mix their own
#: from the window) and the Eldritch Blast stream / mantle / proc settings (``eb_*``, ``mantle_proc_chance``, ``attune_chance``, ``inevitable_tick_s``: read by ``eldritch`` and ``spell_rotation``, which price their own
#: rows). The sensitivity variants that set them (a re-solve per axis) then share every priced option with the base run. ``tests/engine/test_perf_cache.py`` parses the pricing modules for these names.
_UNREAD_KEYS = ("_eb_ratio", "inevitable_dot", "_ws_u",
                "eb_form_pct", "eb_shots_per_s", "eb_dice_override", "eb_shots_per_s_override", "eb_essence", "eb_soul_eater", "eb_mantles", "eb_mantle_chance", "eb_shape", "eb_imbue_light",
                "eb_declared_riders", "mantle_proc_chance", "attune_chance", "inevitable_tick_s")
#: [D] engine loop 57, 2026-12-15: PARAMS ``master_x_per_target`` is read by :func:`_option_damage` only for a spell with a Master of X rider (``per_epic_level`` row of the tree riders): it is left out of
#: :func:`_pricing_key` and carried by the per-spell keys of the spells that have such a rider (:func:`_master_x_of`) and by the whole-pool key.
_MASTER_X_KEY = "master_x_per_target"
#: Module state of the pricing memo (mutated, never rebound): ``memo`` is None outside a scope, else the dict of :func:`price_scope` (or the memo of the open stance-memo scope, see
#: :func:`_hold_store`); ``hold`` is ``(token, memo)`` of that memo, or None.
_PRICE_SCOPE: dict = {"memo": None, "hold": None}
#: [D] engine loop 30, 2026-12-13: entries the memo of a stance-memo scope keeps when it is trimmed (at most twice that many are alive, about 5 KB an entry). The four rotations of one
#: level evaluation are priced one after the other and make 700 to 1,000 entries together (owner's Pale Master, 29 levels); the same hit count over a 7-level run with 6,000, 2,500 and 1,200
#: kept, 600 loses 10 % of the hits (measured in engine loop 30).
_HOLD_MAX = 2000
#: [D] engine loop 30, 2026-12-13: switch of the pricing memo that outlives ``spell_rotation`` calls (``False``: the memo lives in the scopes only, as before loop 30; the identity tests flip it).
PRICE_HOLD_ENABLED = True
#: The module whose open ``stance_memo`` scope holds the memo. Looked up in ``sys.modules`` (not imported: this package imports only itself).
_DAMAGE_MODULE = __package__.rpartition(".")[0] + ".damage"


def _hold_store():
    """Engine loop 30: the pricing memo of the open ``damage.stance_memo`` scope, or None. The scoring runs (``leveling_score``, the gear-set search, ``buildopt``, ``topgear``) open one
    around everything they evaluate, and read the builds, the tables and the rules only inside it (the stance memo itself relies on that): the four rotations of one level evaluation (single
    target and pack, burst and sustained windows, ``leveling_criteria.criteria_from_sheet``) then price an option once when its inputs are equal (:func:`_pricing_key`), also the lean calls that
    open no :func:`price_scope` of their own. One plain dict per outermost stance-memo scope (the scope's own dict is the token: a later scope has another one, a call outside any scope
    drops the memo). Bounded here, between two builds, never inside one: past ``2 * _HOLD_MAX`` entries the oldest (insertion order) leave down to ``_HOLD_MAX``."""
    h = _PRICE_SCOPE["hold"]
    token = None
    if PRICE_HOLD_ENABLED:
        dm = sys.modules.get(_DAMAGE_MODULE)
        token = getattr(dm, "_stance_memo", None) if dm is not None else None
    if token is None:
        if h is not None:
            _PRICE_SCOPE["hold"] = None
        return None
    if h is None or h[0] is not token:
        h = _PRICE_SCOPE["hold"] = (token, {})
    d = h[1]
    if len(d) > 2 * _HOLD_MAX:
        for k in list(islice(d, len(d) - _HOLD_MAX)):
            del d[k]
    return d


@contextmanager
def price_scope():
    """A scope in which ``_options_of_spell`` shares the damage pricing (:func:`_option_damage`) of options whose inputs are equal: ``spell_rotation`` opens one around a
    run with a sensitivity interval, so that the re-solves that change only cast times price nothing again. Nested scopes share the outer memo. The memo lives only
    inside the scope (the spell tables, rules and PARAMS are not edited while a rotation runs; a test that edits them does it between rotations), except inside an open
    ``damage.stance_memo`` scope, where it is that scope's bounded store (:func:`_hold_store`)."""
    outer = _PRICE_SCOPE["memo"]
    if outer is None:
        held = _hold_store()
        _PRICE_SCOPE["memo"] = {} if held is None else held
    try:
        yield
    finally:
        if outer is None:
            _PRICE_SCOPE["memo"] = None


#: [D] engine loop 30, 2026-12-13: the scenario entries no pricing reads, left out of the pricing key. ``leveling_criteria._dps`` stamps the window it asks for (``fight_s`` and ``window_s``),
#: the pack size (``n_targets``: the caller's ``n_targets`` argument is the one pricing reads, through the hit count of each spell, see :func:`_options_of_spell`) and the request for
#: no sensitivity interval (``damage_params["spells_params"]["_no_interval"]``, ``damage.spell_models.NO_INTERVAL_KEY``) on a copy of the scenario, so that the four rotations of one level
#: evaluation, equal in everything else, carried four keys. The window is an input of the pricing through the ``T`` argument of ``build_options`` (in the keys that read it), never through
#: these entries (``resolve_window`` reads ``window_s`` only when the caller gave none, and the core receives the resolved window).
_SCEN_UNPRICED = ("fight_s", "window_s", "n_targets")
_NO_INTERVAL = "_no_interval"
#: [D] engine loop 35, 2026-12-14: the leveling criteria also stamp ``damage.spell_models.DOT_TRASH_HP_KEY`` (the HP the call kills) in the same ``spells_params``. Pricing reads the DoT life
#: only through PARAMS ``dot_life_s`` (already in the key), never through this request, so it is left out like :data:`_NO_INTERVAL`: single-target and pack calls of one level keep sharing entries.
_DOT_TRASH_HP = "_dot_trash_hp"
_UNPRICED_SPELLS_PARAMS = (_NO_INTERVAL, _DOT_TRASH_HP)


def _priced_scenario(scenario):
    """``scenario`` without the entries of :data:`_SCEN_UNPRICED` and without the no-interval and DoT-HP requests (an emptied ``spells_params`` and ``damage_params`` go with it: every reader of the
    pricing path takes ``(scenario.get("damage_params") or {})``). The caller's dict is never edited; the other entries keep their order."""
    if not isinstance(scenario, dict):
        return scenario
    out = scenario
    for k in _SCEN_UNPRICED:
        if k in out:
            if out is scenario:
                out = dict(scenario)
            del out[k]
    dp = out.get("damage_params")
    if isinstance(dp, dict) and isinstance(dp.get("spells_params"), dict) and any(k in dp["spells_params"] for k in _UNPRICED_SPELLS_PARAMS):
        if out is scenario:
            out = dict(scenario)
        sp = {k: v for k, v in dp["spells_params"].items() if k not in _UNPRICED_SPELLS_PARAMS}
        if sp:
            out["damage_params"] = dict(dp, spells_params=sp)
        else:
            rest = {k: v for k, v in dp.items() if k != "spells_params"}
            if rest:
                out["damage_params"] = rest
            else:
                del out["damage_params"]
    return out


_SKIP_KEYS = frozenset(_TIMING_KEYS + _UNREAD_KEYS + (_LIFE_KEY, _MASTER_X_KEY))


def _master_x_rows(names) -> list:
    """The Master of X riders (tree riders rows with ``per_epic_level``) of the owned ``names``: the only rows for which :func:`_option_damage` reads PARAMS ``master_x_per_target``."""
    return [r for r in _mech_rows("riders") if r.get("per_epic_level") and r["enh"] in names] if names else []


#: Module state of :func:`_master_x_of` (mutated, never rebound; emptied past 4096 entries): (the rider rows, spell name, id of its row) -> (has such a rider, its row, the rider rows: kept alive so that the ids stay valid).
_MX_REL: dict = {}


def _master_x_of(env: dict, name: str, e: dict):
    """The value of PARAMS ``master_x_per_target`` for a spell that has a Master of X rider (it prices a rider's share by it), else None (the spell's damage does not read it)."""
    rows = env.get("mxr")
    if not rows:
        return None
    k = (env["mxid"], name, id(e))
    rel = _MX_REL.get(k)
    if rel is None:
        if len(_MX_REL) > 4096:
            _MX_REL.clear()
        rel = _MX_REL[k] = (any(_matches(r, name, e) for r in rows), e, rows)
    return bool(env["P"].get(_MASTER_X_KEY, False)) if rel[0] else None


def _pricing_key(sheet, P: dict, scenario, ambush, ruin_intensified, names) -> bytes:
    """Digest of everything ``_option_damage`` reads that is the same for every option of one ``_build_options_core`` call: the sheet without its ``breakdowns`` (the
    per-source rows, 95 % of its size; nothing in ``ddoengine.spells`` reads them: this package imports only itself), the PARAMS without the cast-time ones, the scenario
    without the entries of :data:`_SCEN_UNPRICED` (:func:`_priced_scenario`), the Magical Ambush spec (its closure is a function of sheet, PARAMS and scenario, which are in the key, and
    of ``dice`` and ``scale``), Ruin Intensified and the owned names. NOT the target count (engine loop 30: it reaches the pricing only through the hit count of each spell, which the
    per-spell keys of :func:`_options_of_spell` carry, and the whole-pool key of :func:`_build_options_core` carries the count itself). A pickle (exact: an int and a float, ``-0.0`` and
    ``0.0`` differ; nested dicts in insertion order, an equal input built in another order, or sharing objects another way, only misses); an input that cannot be pickled raises and
    the caller prices without the memo."""
    sh = {k: v for k, v in sheet.items() if k != "breakdowns"} if "breakdowns" in sheet else sheet
    pp = sorted(((k, v) for k, v in P.items() if k not in _SKIP_KEYS), key=lambda kv: kv[0])
    amb = None if ambush is None else (ambush.get("dice"), ambush.get("scale"))
    return hashlib.sha256(pickle.dumps((sh, pp, _priced_scenario(scenario), amb, bool(ruin_intensified), sorted(names) if names else names), 5)).digest()


def _dot_priced(name: str, e: dict, names, R: dict) -> bool:
    """Whether the damage of the spell ``name`` (row ``e``) may read PARAMS ``dot_life_s``: it has a DoT (its own, a zone's under ``zone_pack``, a persistent aura's, or a tree override's), the
    only entries :func:`_option_damage` applies the life to. Conservative: True when in doubt (the keys then carry the life, as before loop 49)."""
    if e.get("dot") or _is_zone(e) or name in (R.get("auras") or {}):
        return True
    return bool(names) and any(r.get("dot") is not None for r in tree_overrides(names, name))


class OptionList(list):
    """List of priced options with the SP economy that priced them in ``.economy`` ({window_s, sp_regen, sp_regen_passive, sp_cost_reduction, sparks_sp, wellspring})."""
    economy: dict


def metamagic_delta(vals: dict, P: dict) -> dict:
    """The character's extra SP per metamagic from the sheet's ``metamagic_cost`` (feat cost + MetamagicCost<X> reductions, summed); it replaces the
    rules.json cost of that metamagic. {} when PARAMS ``metamagic_cost_from_sheet`` is False."""
    if not P.get("metamagic_cost_from_sheet", True):
        return {}
    mm = vals.get("metamagic_cost")
    out = {str(k): float(v) for k, v in mm.items()} if isinstance(mm, dict) else {}
    red = vals.get("metamagic_cost_reduction")
    if isinstance(red, dict) and red:
        R = rules()
        for k, v in red.items():                 # reduction without the feat's own row: rules.json cost + reduction
            base = (R["metamagic"].get(k) or {}).get("cost")
            if k == "Accelerate":
                base = R["cast_time"]["accelerate_sp"]["v"]
            if base is not None and k not in out:
                out[str(k)] = float(base) + float(v)
    return out


def _meta_efficiency(vals: dict, P: dict):
    e = P.get("efficient_metamagic")
    return e if e is not None else (vals.get("efficient_metamagic") or None)


def sp_cost_reduction(vals: dict, P: dict) -> float:
    """Summed fractional SP cost reduction: PARAMS['sp_cost_reduction'] (declared, fraction) + sheet ``sp_cost_pct`` + ``sp_cost_reduction`` (design 5.1, both in
    PERCENT in the Builder data: Fatesinger 3 / 6 / 10 %, Facets augment 10 %), capped at PARAMS['sp_cost_cap']. The two effect types are added (D: the game's
    stacking rule is not in the repository). Absent sheet keys -> 0."""
    pct = float(vals.get("sp_cost_pct") or 0.0) + float(vals.get("sp_cost_reduction") or 0.0)
    return max(0.0, min(P["sp_cost_cap"], float(P["sp_cost_reduction"] or 0.0) + pct / 100.0))


def sp_pool(vals: dict, P: dict) -> float:
    """SP pool of the window: PARAMS['sp_pool'], else ``sp_max`` (design S14; the +110 Wellspring passive and Magical Training +80 are already inside), else ``sp``."""
    if P["sp_pool"] is not None:
        return float(P["sp_pool"])
    v = vals.get("sp_max")
    if v in (None, ""):
        v = vals.get("sp")
    return float(v or 0.0)


def resolve_window(P: dict, scenario: dict | None, window_s: float | None = None, default: float = 60.0) -> float:
    """Window of a call: explicit argument > PARAMS['window_s'] > scenario['window_s'] > ``default``. No window is ever rescaled into another (design Q1)."""
    for x in (window_s, P.get("window_s"), (scenario or {}).get("window_s")):
        if x:
            return float(x)
    return float(default)


def _drained(regen: float, pool: float, window_s: float, P: dict) -> float:
    """``regen`` minus PARAMS['sp_drain_per_s'] (SP a leveling plan spends outside the rotation), floored so that the window budget
    ``pool + regen x window_s`` never falls below 0. Identity when the drain is 0 (the default)."""
    drain = float(P.get("sp_drain_per_s") or 0.0)
    if drain <= 0 or window_s <= 0:
        return regen
    return max(regen - drain, -float(pool) / float(window_s))


def resolve_regen(vals: dict, P: dict, scenario: dict | None, window_s: float, sp_regen: float | None = None) -> tuple:
    """(stated regen per second, passive regen per second) for a window. Stated: the argument, else scenario['sp_regen'] when > 0, else PARAMS['sp_regen_per_s'] when
    > 0, else 0 in a window shorter than ``sustained_window_s`` and ``sp_regen_sustained_per_s`` (D 15) from it on. Passive: sheet ``sp_regen`` (E, items)."""
    passive = float(vals.get("sp_regen") or 0.0)
    if sp_regen is not None:
        return float(sp_regen), passive
    sc = float((scenario or {}).get("sp_regen") or 0.0)
    if sc > 0:
        return sc, passive
    if P["sp_regen_per_s"]:
        return float(P["sp_regen_per_s"]), passive
    return (P["sp_regen_sustained_per_s"] if window_s >= P["sustained_window_s"] - 1e-9 else 0.0), passive


def wellspring_uptime(T: float, P: dict) -> float:
    """Fraction of a window of ``T`` seconds covered by Wellspring of Power: used on cooldown from t = 0, ``duration`` seconds per ``cooldown`` [E text, D usage]."""
    d, c = P["wellspring_duration_s"] * (P["wellspring_pull_mult"] if P.get("_ws_pull") else 1.0), P["wellspring_cooldown_s"]
    if T <= 0:
        return 0.0
    n = int((T - 1e-9) // c) + 1
    return min(1.0, sum(min(d, T - k * c) for k in range(n)) / T)


def wellspring_temp_sp(T: float, P: dict, scen: dict | None) -> float:
    """Temporary SP that Pull from the Wellspring grants inside a window of ``T`` seconds: ``wellspring_temp_sp_per_level`` x character level per activation, one
    activation per ``wellspring_cooldown_s`` from t = 0 [E text, D usage]. A grant lasts the doubled duration, so one that starts late in the window only counts for
    the part of its duration that still fits (what can still be spent). 0 without the feat, without Pull or without a known character level."""
    if T <= 0 or not P.get("_ws_pull") or not wellspring_active(scen, P):
        return 0.0
    grant = float(P["wellspring_temp_sp_per_level"]) * float(P.get("_char_level") or 0.0)
    d, c = P["wellspring_duration_s"] * P["wellspring_pull_mult"], P["wellspring_cooldown_s"]
    n = int((T - 1e-9) // c) + 1
    return grant * sum(min(d, T - k * c) / d for k in range(n))


def wellspring_active(scenario: dict | None, P: dict) -> bool:
    """PARAMS ``wellspring`` when set; else on when the build owns the feat (``P['_ws_owned']``, set by spell_rotation, PARAMS wellspring_from_feat) or the scenario boosts ask."""
    if P["wellspring"] is not None:
        return bool(P["wellspring"])
    return bool(P.get("wellspring_from_feat") and P.get("_ws_owned")) or _scenario_flag(scenario, "boosts", "wellspring")


def spell_cdr(names: set, P: dict) -> tuple:
    """(fraction off spell cooldowns, [(source, fraction)]) from PARAMS spell_cooldown_reduction or the owned enhancements (see PARAMS)."""
    if P.get("spell_cooldown_reduction") is not None:
        f = float(P["spell_cooldown_reduction"])
        return f, [("PARAMS spell_cooldown_reduction", f)] if f else []
    parts = []
    if any(n.endswith("Dragonspeed") for n in names) and P.get("tree_procs", True) is not False:
        parts.append(("Dragonspeed (Draconic Destiny Mantle on)", 0.10))
    if "Shadowdancer: Shadowcaster / Shadowcaster" in names:     # only the Shadowcaster selection: Shadowstriker (same item) gives Doublestrike and Doubleshot [E tree text]
        parts.append(("Shadowcaster", 0.10))
    return min(0.5, sum(x for _, x in parts)), parts


def _sparks_sp(sheet: dict, P: dict, R: dict) -> float:
    """SP restored per cantrip hit: Sparks of Magic 1 (+1 per Mental Toughness feat), only when the sheet's feat list has Magical Training [E text]; PARAMS override."""
    if P["sparks_sp_per_cantrip"] is not None:
        return float(P["sparks_sp_per_cantrip"])
    names = ((sheet or {}).get("context") or {}).get("feat_names") if isinstance(sheet, dict) else None
    if not isinstance(names, dict) or "Magical Training" not in names:
        return 0.0
    n = sum(1 for k in R["cantrip"]["mental_toughness_feats"] if k in names)
    return float(R["cantrip"]["sparks_base"]["v"] + n)


def build_options(sheet: dict, owned: dict, *, params: dict | None = None, n_targets: int = 1, scenario: dict | None = None,
                  ambush: dict | None = None, allowed_metas=None, ruin_intensified: bool = False,
                  sp_regen: float | None = None, window_s: float | None = None, cantrips: bool | None = None, names: set | None = None,
                  want: frozenset | set | None = None) -> list:
    """One option per (spell, metamagic set, quicken [, accelerate]): damage, cast time, SP cost, cooldown, shared cooldown group.

    Round 7 (design 2.4 Q1-Q9), all keyword-only with defaults that reproduce the old numbers:
    * SP economy: costs use ``sp_cost_pct`` / ``sp_cost_reduction`` of the sheet and Efficient Metamagic; ``window_s`` and ``sp_regen`` resolve the window and the regeneration
      (returned in ``.economy``); ``cantrips=True`` (or PARAMS / scenario ``cantrips``) adds a 0 SP cantrip filler option.
    * Wellspring of Power (PARAMS ``wellspring`` or scenario boosts): every option is priced on the sheet with +150 Universal Spell Power and +20 % Spell Critical
      Damage and on the plain sheet, mixed by the uptime of the window (``wellspring_uptime``).
    * cast time per spell class (``cast_time_s``), Accelerate as an option when ``accelerate_factor`` < 1, per-spell CL, multipliers of ``names`` (owned enhancement names),
      touch / save / SR factors, hit counts by spell shape, zone uptime.

    ``want`` (engine loop 18, no output change for the options it names): the indexes of the options the caller reads. A spell none of whose options is named is not priced:
    its options come back as ``{"skipped": True, "damage": 0.0, "extra": []}`` placeholders, so that the list keeps its length and its indexes. ``None`` prices everything."""
    P = _defaults(params)
    R = rules()
    vals = sheet.get("values", sheet)
    T = resolve_window(P, scenario, window_s)
    if cantrips is None:
        cantrips = bool(P["cantrips"] or (scenario or {}).get("cantrips"))
    on = wellspring_active(scenario, P)
    if on:
        u = wellspring_uptime(T, P)
        sheet_on = dict(sheet) if "values" in sheet else {}
        v2 = dict(vals)
        v2["spell_power"] = _scale_all(vals.get("spell_power"), P["wellspring_usp"])
        v2["spell_crit_damage"] = _scale_all(vals.get("spell_crit_damage"), P["wellspring_scd"])
        sheet_on = dict(sheet, values=v2) if "values" in sheet else v2
        P2 = dict(P, wellspring=False)
        o0 = _build_options_core(sheet, owned, P2, n_targets, scenario, ambush, allowed_metas, ruin_intensified, names, cantrips, want, T)
        o1 = _build_options_core(sheet_on, owned, P2, n_targets, scenario, ambush, allowed_metas, ruin_intensified, names, cantrips, want, T)
        opts = OptionList()
        for a, b in zip(o0, o1):
            c = a                                           # engine loop 58 (no output change): the rows of ``o0`` are fresh copies nobody else holds (the pricing memo stores its own), edited in place
            c["damage"] = (1 - u) * a["damage"] + u * b["damage"]
            c["extra"] = [dict(x, damage=(1 - u) * x["damage"] + u * y["damage"]) for x, y in zip(a["extra"], b["extra"])]
            if a.get("aura") and b.get("aura"):             # persistent aura (engine loop 20): the rate per aura second follows the same Wellspring mix as the damage
                c["aura"] = ((1 - u) * a["aura"][0] + u * b["aura"][0], a["aura"][1])
            opts.append(c)
        wl = {"on": True, "uptime": u, "usp": P["wellspring_usp"], "scd": P["wellspring_scd"]}
    else:
        opts = OptionList(_build_options_core(sheet, owned, P, n_targets, scenario, ambush, allowed_metas, ruin_intensified, names, cantrips, want, T))
        wl = {"on": False, "uptime": 0.0}
    stated, passive = resolve_regen(vals, P, scenario, T, sp_regen)
    opts.economy = {"window_s": T, "sp_regen": stated, "sp_regen_passive": passive, "sp_cost_reduction": sp_cost_reduction(vals, P),
                    "sparks_sp": _sparks_sp(sheet, P, R) if cantrips else 0.0, "wellspring": wl, "cantrips": bool(cantrips),
                    "efficient_metamagic": _meta_efficiency(vals, P), "metamagic_cost": metamagic_delta(vals, P)}
    return opts


#: Module state (mutated, never rebound): ``(shape regex, description)`` -> whether the regex matches, for :func:`_hit_count` (engine loop 30).
_MEMO_SHAPE: dict = {}


def _is_aoe_hits(e: dict, R: dict) -> bool:
    """Area spell for the purpose of n_targets (rules.json aoe_hits_regex, wider than the cost-rule regex ``aoe_regex``)."""
    desc = e.get("desc", "")
    hit = _MEMO_AOE_HITS.get(desc)
    if hit is None:
        hit = _MEMO_AOE_HITS[desc] = bool(re.search(R["aoe_hits_regex"], desc, re.I))
    return hit


def zone_pack_on(P: dict, scenario: dict | None, n_targets: int) -> bool:
    """Whether the zone spells are priced as an area damage-over-time on a pack (engine loop 39, PARAMS ``zone_pack``): a call of two or more targets that does not already price the
    zones as a static target (``zones_on``). A one-target call is never concerned."""
    return bool(P.get("zone_pack")) and n_targets > 1 and not zones_on(P, scenario)


def _zone_dot(name: str, e: dict, P: dict, cl: float = 20.0, R: dict | None = None) -> dict | None:
    """The damage-over-time a zone spell without one gets under ``zone_pack``: ``{interval, duration}`` from its compendium page (``dot_interval_s`` / ``dot_duration_s``), else the
    sourced timing row of rules.json ``zone.timing`` (duration fixed or per caster level to a cap at ``cl``, interval when a source states it, engine loop 41), else the PARAMS
    ``zone_tick_s`` / ``zone_duration_s`` defaults; None for the zones of ``zone_pass_through`` (one hit per monster) and for a spell that has a dot of its own (Ice Storm, Evard's)."""
    if e.get("dot") or name in (P.get("zone_pass_through") or ()):
        return None
    c = compendium().get(name) or {}
    t = (((R if R is not None else rules()).get("zone") or {}).get("timing") or {}).get(name) or {}
    dur = c.get("dot_duration_s")
    if not dur and t.get("duration_s"):
        dur = t["duration_s"]
    if not dur and t.get("per_cl_s"):
        dur = float(t.get("duration_base_s") or 0.0) + float(t["per_cl_s"]) * min(float(cl), float(t.get("cl_cap") or cl))
    iv = c.get("dot_interval_s") or t.get("interval_s")
    return {"interval": float(iv or P["zone_tick_s"]), "duration": float(dur or P["zone_duration_s"])}


def _hit_count(e: dict, n_targets: int, R: dict, cl: float | None = None, zones: bool = False) -> float:
    """Expected targets hit by one cast of an area spell by shape (rules.json shapes): chain 3, line 3 (D), cone / sphere every target (D).
    ``cl``: the caster level of the cast, used by the spells listed in ``shapes.cap_per_cl`` (Death Auras: one target per caster level [E, 2026-12-12]).
    ``zones`` (engine loop 39, :func:`zone_pack_on`): a zone spell reaches every target of the pack [M] (a ground effect the pack stands in or walks through), except the zones of rules.json ``zone.hits`` (engine loop 42: ``per_tick`` monsters)."""
    if n_targets <= 1:
        return 1.0
    if zones and _is_zone(e):
        hr = ((R.get("zone") or {}).get("hits") or {}).get(e.get("name")) or {}
        ph = None if hr.get("part") else hr.get("per_tick")
        return float(min(n_targets, ph)) if ph else float(n_targets)    # engine loop 42: Call Lightning Storm strikes one random monster per tick (rules.json zone.hits, C)
    capcl = R["shapes"].get("cap_per_cl") or {}
    if cl is not None and e.get("name") in capcl and e.get("name") in R["shapes"]["names"]:
        return float(min(n_targets, max(1, int(cl))))
    if e.get("area") is not None:                       # tree spells state their shape (tree_mechanics.json): area hits every target up to max_targets
        return float(min(n_targets, e.get("max_targets") or n_targets)) if e["area"] else 1.0
    if e.get("name") in R["shapes"]["names"]:           # area stated by a source, not by the text (rules.json shapes.names): every target
        return float(n_targets)
    if not _is_aoe_hits(e, R):
        return 1.0
    desc = e.get("desc", "")
    for shape in ("chain", "line"):
        rx = R["shapes"]["regex"][shape]
        hit = _MEMO_SHAPE.get((rx, desc))
        if hit is None:                                  # engine loop 30: the shape regexes were searched at every call (20 us a search); the key holds the pattern, a rules edit changes it
            hit = _MEMO_SHAPE[(rx, desc)] = bool(re.search(rx, desc, re.I))
        if hit:
            cap = R["shapes"][shape]["cap"]
            return float(min(n_targets, cap))
    return float(n_targets)


def _legal_metamagics(e: dict, own: dict, P: dict, allowed: set) -> set:
    """Metamagics the spell may take: its own list (damage ones and Quicken), plus all four for Epic Strikes when allowed, limited to the build's ``allowed``."""
    legal = {m for m in e["metamagics"] if m in ("Empower", "Maximize", "Intensify", "Quicken")}
    if own["via"] == "epic" and P["epic_strike_metamagics"]:
        legal |= {"Empower", "Maximize", "Intensify", "Quicken"}
    legal &= allowed
    if is_cantrip(own, e):                                  # [M] owner in-game observation, 2026-12-07: Quicken does not apply to a cantrip (its metamagics cost 0 SP)
        legal.discard("Quicken")
    return legal


def aura_active_s(window_s: float | None, duration: float) -> float:
    """Seconds one cast of a persistent aura is active inside the rotation window (engine loop 19, [D] 2026-12-12): a cast covers the window up to its ``duration``; a longer
    window is covered by ``n = ceil(T / duration)`` casts (the cooldown floor is the duration), each credited ``T / n`` so that the casts never add up to more than the window."""
    T = float(window_s) if window_s else 60.0
    n = max(1, math.ceil(T / float(duration) - 1e-9))
    return T / n


def aura_dot(name: str, cl: float, R: dict) -> dict | None:
    """The dot of a persistent aura at caster level ``cl``: {interval, duration, aura}. Duration = base + per CL (to the page cap) from rules.json ``auras`` [E page text];
    interval from compendium.json ``dot_interval_s`` [D, sources conflict]; None for a spell that is not listed or has no interval."""
    a = (R.get("auras") or {}).get(name)
    iv = (compendium().get(name) or {}).get("dot_interval_s") if a else None
    if not a or not iv:
        return None
    return {"interval": float(iv), "duration": float(a["base_s"]) + float(a["per_cl_s"]) * min(float(cl), float(a["cl_cap"])), "aura": True}


def _option_damage(env: dict, name: str, e: dict, cl: float, ms: tuple, entry: dict, mx: float, riders=()) -> tuple:
    """Damage of one option (spell + metamagic set): the cast from ``spell_hit``, Ruin Intensified, Magical Ambush, targets hit, DoT ticks, zone uptime.
    ``env`` holds sheet, P, R, scenario, ambush, n_targets, ruin_intensified. Returns (damage, hit, ambush extras, targets hit)."""
    sheet, P, R, scenario = env["sheet"], env["P"], env["R"], env["scenario"]
    ambush, n_targets, ruin_intensified = env["ambush"], env["n_targets"], env["ruin_intensified"]
    full = bool(env.get("pfull"))                           # P is the complete dict of build_options (engine loop 24): spell_hit does not rebuild it
    tgt = env.get("tgt")
    if tgt is None and full:                                # the scenario is the same for every spell of one build_options call: its target factors are read once
        tgt = env["tgt"] = _target(scenario)
    hs = None                                               # engine loop 30: the casts priced by ``spell_hit`` (the spell and its riders) do not depend on the target count: shared by the builds
    pm, hk = env.get("pmemo"), env.get("hk")                # of a scope or hold that differ in it (the pack and the single-target rotation of one evaluation); ``hk`` is set by _options_of_spell
    if pm is not None and hk is not None:
        ent = pm.get(("hit",) + hk)
        if ent is None:
            ent = pm[("hit",) + hk] = ({}, e)               # the row is kept alive with the entry: its id is in the key
        hs = ent[0]
    h = hs.get("h") if hs is not None else None
    if h is None:
        h = spell_hit(name, sheet, cl, metas=ms, params=P, entry=entry, scenario=scenario, mult=mx, _full=full, _tgt=tgt)
        if hs is not None:
            hs["h"] = h
    dmg = h["damage"] * float(entry.get("hits") or 1)       # tree spells that strike several times (Shard Storm 6 shards), Meteor Swarm's 4 meteors
    tm = _hit_count(e, n_targets, R, effective_cl(sheet.get("values", sheet), name, entry, cl, P), zones=zone_pack_on(P, scenario, n_targets))
    extra = []
    for ri, rd in enumerate(riders):                        # per-cast riders (Coated Thorns ...) at the spell's CL, its metamagics
        parts = rd.get("parts")
        if rd.get("per_epic_level"):                        # Master of X epic feats: (1d6+4) x epic / legendary levels, in the spell's own element
            if rd.get("direct_only") and (entry.get("dot") or _is_zone(e) or (compendium().get(name) or {}).get("dot_interval_s")):   # dot_interval_s without a dot = an aura: persistent
                continue
            ep = max(0, int(P.get("_char_level") or 0) - 20)
            el = next((x for x in rd["elements"] if x in _spell_elements(e)), None)
            if not ep or el is None:
                continue
            n_, s_, f_ = rd["per_epic_level"]
            parts = [{"damage": el, "power": el, "base": [n_ * ep, s_, f_ * ep], "bonus": None, "step": None}]
        rh = hs.get(ri) if hs is not None else None
        if rh is None:
            rh = spell_hit(name, sheet, cl, metas=ms if rd.get("metamagics", True) else (), params=P,
                           entry={**entry, "parts": parts, "max_cl": rd.get("max_cl") or entry.get("max_cl"), "save": None},
                           scenario=scenario, _full=full, _tgt=tgt)
            if rd.get("once_per_cast") and rh.get("projectiles"):
                rh = dict(rh, damage=rh["damage"] / max(1, rh["projectiles"]))
            if hs is not None:
                hs[ri] = rh
        share = 1.0
        if rd.get("per_epic_level") and tm > 1 and not P.get("master_x_per_target", False):
            share = 1.0 / tm                                # 'once per cast' (U81.4 notes): one target of an area cast gets the rider; dmg is multiplied by tm below
        dmg += rh["damage"] * share
        extra.append({"name": rd["name"], "damage": rh["damage"]})
    if name in ("Ruin", "Greater Ruin") and ruin_intensified:
        dmg *= 1.0 + R["ruin"]["intensified_extra_fraction"]["v"]
    if ambush and not e.get("dot") and name not in ("Ruin", "Greater Ruin"):
        a = ambush["per_proj"](ms) * h["projectiles"]
        dmg += a
        extra.append({"name": "Magical Ambush", "damage": a})
    dmg *= tm
    if tm > 1 and entry.get("dot") and _is_zone(e) and zone_pack_on(P, scenario, n_targets):
        ph = ((R.get("zone") or {}).get("hits") or {}).get(name) or {}
        pe = ph.get("part")
        if pe and h["parts"]:                               # engine loop 42: one element of the zone strikes one random monster every ``every_s`` (Storm of Vengeance lightning), the rest ticks on the whole pack
            tot = sum(x["damage"] for x in h["parts"])
            f = sum(x["damage"] for x in h["parts"] if x["element"] == pe) / tot if tot > 0 else 0.0
            dmg *= (1.0 - f) + f * min(tm, float(ph.get("per_tick") or 1)) / tm * entry["dot"]["interval"] / float(ph["every_s"])
    fk = R["fork"]["names"].get(name)
    if fk:                                                  # Lightning Bolt: each struck target forks once with chance p, replicating the hit [M] (rules.json fork)
        dmg *= 1.0 + fk["p"]
    if entry.get("dot"):
        d = entry["dot"]
        if d.get("aura"):                                   # persistent aura (engine loop 19): the ticks of one cast over its share of the window, see aura_active_s
            dmg *= max(1.0, aura_active_s(env.get("T"), d["duration"]) / d["interval"])
        else:
            life = float(P.get("dot_life_s") or 0.0)
            if life > 0:                                    # engine loop 35: a DoT ticks only while its target lives (PARAMS dot_life_s, set by the leveling criteria for trash)
                nt = min(d["duration"], life) / d["interval"]
            else:
                nt = max(1.0, d["duration"] / d["interval"])
            if "first tick" in str((entry.get("save") or {}).get("type") or "").lower() and h.get("save_factor"):
                sf = float(h["save_factor"])             # engine loop 41: the save of Wall of Fire halves the first tick only: the other ticks of the window are whole
                dmg *= (1.0 - (1.0 - sf) / max(nt, 1.0)) / sf
            dmg *= nt * float(d.get("per_cast") or 1)     # ``per_cast``: instances one cast applies (Greater Creeping Cold: 2 stacks)
    if _is_zone(e) and zones_on(P, scenario):
        dmg *= P["zone_uptime"]
    return dmg, h, extra, tm


def cast_overrides(P: dict, R: dict) -> dict:
    """Measured cast seconds per spell or SLA key: rules.json ``cast_time.overrides`` ({name: seconds} or {name: {"v": seconds}}) updated by PARAMS ``cast_s_overrides``. Empty by default."""
    out = {k: float(v["v"] if isinstance(v, dict) else v) for k, v in ((R.get("cast_time") or {}).get("overrides") or {}).items()}
    out.update({k: float(v) for k, v in (P.get("cast_s_overrides") or {}).items()})
    return out


def cast_override_key(key: str, name: str, P: dict, R: dict) -> str | None:
    """The key of ``cast_overrides`` that applies to the option ``key`` (an 'X (SLA)' pool key first, then the spell name), or None."""
    if not P.get("cast_s_overrides") and not (R.get("cast_time") or {}).get("overrides"):
        return None                                        # the default: empty maps, nothing to build
    ov = cast_overrides(P, R)
    return key if key in ov else (name if name in ov else None)


def _option_timing(env: dict, name: str, e: dict, own: dict, base_cast: float, q: bool, ac: bool, entry: dict | None = None) -> tuple:
    """Cooldown and cast time of one option (Quicken halves the cast time, Accelerate scales it). Returns (cooldown, cast_s)."""
    P, R = env["P"], env["R"]
    cdn = _cooldown(name, e, own, R, P)
    if P.get("_cdr") and own.get("via") not in ("epic", "tree_proc") and name not in R["epic_strike"]["names"] and not e.get("epic_strike") and name != "Arcane Initiate":
        cdn *= 1.0 - P["_cdr"]                                 # spell cooldown reduction (spell_cdr), before the DoT renewal floor
    entry = entry if entry is not None else e
    if entry.get("dot") and not entry["dot"].get("stack"):     # a DoT with N stacks can be renewed every duration / N s (N from the tree text or the
        dur, pc, nst = float(entry["dot"]["duration"]), float(entry["dot"].get("per_cast") or 1), dot_stacks(name, entry)
        cdn = max(cdn, dur * pc / nst)     # compendium page, else 1: one instance at a time); a cast that applies ``per_cast`` instances fills them that much sooner; Consume stacks freely (tree text)
        if own.get("base") and own.get("peer_class") and nst > 1:
            # an SLA of a spell the class also casts applies the SAME debuff: the stacks are one budget [E page 'Stacks up to N times', M the split]. The class spell is priced first
            # (its own floor and cooldown); the SLA renews only into the stacks it leaves, so the two pools together never hold more than N (engine loop 34 review)
            cc = _cooldown(name, e, {"via": "class", "class": own["peer_class"]}, R, P)
            if P.get("_cdr"):
                cc *= 1.0 - P["_cdr"]
            used = dur * pc / max(cc, dur * pc / nst)
            cdn = max(cdn, dur * pc / max(nst - used, 0.05))
    elif not entry.get("dot") and name in (P.get("zone_pass_through") or ()) and _is_zone(e) and zone_pack_on(P, env["scenario"], env["n_targets"]):
        zd = (((R.get("zone") or {}).get("timing") or {}).get(name) or {}).get("duration_s")
        if zd:
            cdn = max(cdn, float(zd))                          # engine loop 42: a pass-through zone with a sourced duration hits each monster once per copy, so it renews after that duration (Lightning Motes 16 s, M), not on its cooldown
    cs = base_cast * (R["metamagic"]["Quicken"]["cast_factor"] if q else 1.0) * (P["accelerate_factor"] if ac else 1.0)
    return cdn, cs


def _cantrip_metas(mm: dict, P: dict, allowed: set) -> tuple:
    """Damage metamagics a cantrip takes for free [E] owner in-game check, 2026-12-07 (0 SP; Quicken never applies): the build's allowed ones that the model spell lists.
    Which damage metamagics a real cantrip accepts is not sourced [D], so the model spell (Magic Missile) decides; ``cantrip_free_metamagics`` False restores the bare filler."""
    if not P.get("cantrip_free_metamagics"):
        return ()
    return tuple(sorted(m for m in mm.get("metamagics") or () if m in ("Empower", "Maximize", "Intensify") and m in allowed))


def _cantrip_option(spells: dict, sheet: dict, P: dict, R: dict, scenario: dict | None, clmax: float, allowed: set = frozenset()) -> dict:
    """The free-filler cantrip option (placeholder damage: a fraction of one Magic Missile missile, with the free metamagics the build owns)."""
    mm = spells["Magic Missile"]
    cl = clmax
    metas = _cantrip_metas(mm, P, allowed)
    h = spell_hit("Magic Missile", sheet, cl, metas=metas, params=P, entry=mm, scenario=scenario)
    per = h["damage"] / max(1, h["projectiles"]) * P["cantrip_frac_of_missile"]
    return {"spell": "Cantrip", "via": "cantrip", "metas": list(metas), "damage": per, "cast_s": R["cantrip"]["cast_s"]["v"] * P["cast_s"] / R["cast_time"]["default"]["v"] / _uptime(P),
            "cast_class": "cantrip", "sp": 0.0, "cooldown": 0.0, "group": "cantrip", "projectiles": 1, "cl": h["cl_eff"], "targets": 1.0, "extra": [],
            "dot": False, "rank": None, "must": False}


def _check_option_count(want, n_opt: int, out: list) -> None:
    """The ``want`` path counts a spell's options by formula before pricing it: the loops of :func:`_options_of_spell` must yield exactly that many (engine loop 18)."""
    if len(out) != n_opt:
        raise RuntimeError(f"option count {len(out)} differs from the counted {n_opt}. Fix: keep n_opt in _options_of_spell in step with its metamagic / Quicken / Accelerate loops.")


def _options_of_spell(env: dict, key: str, own: dict, e: dict, cl: float, allowed: set, red: float, eff, names, acc: bool) -> list:
    """Every priced option (metamagic set x Quicken x Accelerate) of one owned spell: [{spell, via, metas, damage, cast_s, sp, cooldown, ...}].
    ``key`` is the pool key (an SLA that shares its spell with the class is 'Name (SLA)', ``own['base']`` the spell): the option and its cooldown group carry the key."""
    P, R = env["P"], env["R"]
    name = own.get("base", key)
    out = []
    pmemo = env.get("pmemo")
    sla = own["via"] in ("sla", "epic")
    want = env.get("want")
    legal = None
    if want is not None:                                        # engine loop 18: only the options of ``want`` are read: a spell with none of them is not priced
        legal = _legal_metamagics(e, own, P, allowed)
        dmg_metas = tuple(sorted(m for m in legal if m != "Quicken"))
        n_opt = (2 if dmg_metas else 1) * (2 if "Quicken" in legal else 1) * (2 if acc and "Accelerate" in (e.get("metamagics") or ()) else 1)
        pos = env["pos"]
        env["pos"] = pos + n_opt
        if not any(i in want for i in range(pos, pos + n_opt)):
            return [{"skipped": True, "damage": 0.0, "extra": []} for _ in range(n_opt)]
    okey = repr(own) if pmemo is not None else None             # the owned row as given (before the tree overrides below), for the pricing memo (read only past the ``want`` skip: engine loop 24)
    tkey = None
    # the window prices a persistent aura: part of its memo keys (engine loop 19); a tree SLA row whose dot carries the aura marker (Greater Death Aura, engine loop 22) is one too
    is_aura = name in (R.get("auras") or {}) or bool((e.get("dot") or {}).get("aura"))
    tw = env.get("T") if is_aura else None
    if pmemo is not None:
        # the same spell of another build of the scope whose inputs differ only in the cast-time PARAMS (the cast-time axes of a sensitivity interval): everything but the cast
        # time is the stored row; the cast time is rebuilt below from this build's PARAMS (engine loop 18). The key holds every input of this function that is not a
        # function of the pricing key alone: the pool key, the spell, its owned row, the caster level, the spell row (kept alive by the memo), the allowed metamagics,
        # the cost reduction, the efficiency, the accelerate flag and the metamagic cost table
        tail = env.get("tail")                                  # (allowed, frozenset(allowed), repr(eff), repr(mm_delta)) of the build, taken once by _build_options_core (engine loop 24)
        if tail is None or tail[0] is not allowed:
            tail = (allowed, frozenset(allowed), repr(eff), repr(env.get("mm_delta")))
        ntk = _hit_count(e, env["n_targets"], R, (effective_cl(env["sheet"].get("values", env["sheet"]), name, e, cl, P) if "sheet" in env else cl), zones=zone_pack_on(P, env["scenario"], env["n_targets"])) if "n_targets" in env else None      # engine loop 30: the target count reaches the pricing only through the hit count of the spell
        dk = env.get("dl") if _dot_priced(name, e, names, R) else None       # the monster life, only for a spell whose damage may read it (engine loop 49)
        mxk = env["mxk"] = _master_x_of(env, name, e)                       # the Master of X share setting, only for a spell with such a rider (engine loop 57)
        bkey = ("opts", env["pkey"], key, okey, cl, id(e), tw, tail[1], red, acc, tail[2], tail[3], dk, mxk)
        tkey = bkey + (ntk,)
        hk = (env["pkey"], key, None, okey, cl, id(e))                  # the casts priced by ``spell_hit`` (``_option_damage``): no window, no hit count (engine loop 30); ``ms`` goes in at index 2
        tpl = pmemo.get(tkey)
        if tpl is None and ntk is not None:
            base = pmemo.get(bkey)                                      # the same spell priced for another hit count (the pack against one target): only the damage rows move
            if base is not None:
                pmemo[tkey] = tpl = _template_for_hits(env, base, name, e, cl, hk, tw, ntk)
        if tpl is not None:
            out = _template_out(tpl, key, name, e, own, P, R)
            if env.get("core_tpl") is not None:
                env["core_tpl"].append((None, key, None, e, cl) if tw is not None else (tpl, key, name, e, {"via": own.get("via")}))
            if want is not None:
                _check_option_count(want, n_opt, out)
            return out
    own_in = own
    if legal is None:                                           # (a template hit above never needs them: engine loop 30)
        legal = _legal_metamagics(e, own, P, allowed)
        dmg_metas = tuple(sorted(m for m in legal if m != "Quicken"))
    entry = dict(e)
    if name == "Enervation" and (e.get("dot") or {}).get("interval") and float(P.get("enervation_dot_s") or 0) > 0:
        entry["dot"] = dict(e["dot"], duration=max(float(e["dot"]["interval"]), float(P["enervation_dot_s"])))     # the inferred duration is a switch (PARAMS enervation_dot_s, level M)
    if own["via"] == "class" and int(own.get("level") or 0) > 0 and not own.get("free"):
        entry["spell_level"] = int(own["level"])                # the DC of a class spell is priced at its own level (target_save_chance)
    if own["via"] == "class" and own.get("class"):
        entry["dc_class"] = own["class"]                        # the casting class whose DC prices the save (target_save_chance, engine loop 129)
    if float(own.get("max_cl") or 0) > 0 and sla:           # the Builder rows hold 0 or -1 for "no own ceiling" (Arcanotechnician Lightning Bolt): only a positive value is a cap, engine loop 96
        entry["max_cl"] = int(own["max_cl"])
    mults = spell_mults(names, name, P) if names else []
    mx = 1.0
    for _n, x, _ev in mults:
        mx *= x
    own = dict(own)
    for ov in tree_overrides(names, name):                 # tree upgrades of this spell (Gaping Maw dice, At Its Core x2, ceilings) [E tree text]
        for k in ("parts", "max_cl", "dot", "hits"):
            if ov.get(k) is not None:
                entry[k] = ov[k]
        for k in ("cooldown_s", "sp"):
            if ov.get(k) is not None:
                own[{"cooldown_s": "cooldown", "sp": "sp_fixed"}[k]] = ov[k]
        mx *= float(ov.get("mult", 1.0))
    if not entry.get("dot") and _is_zone(e) and zone_pack_on(P, env["scenario"], env["n_targets"]):
        entry["dot"] = _zone_dot(name, e, P, cl, R)         # engine loop 39: a zone of a pack call ticks like an area DoT (None for a pass-through wall: one hit); capped by dot_life_s, renewed after its duration
        if entry["dot"] is None:
            del entry["dot"]
        zs = ((R.get("zone") or {}).get("save") or {}).get(name)
        if zs and not _halves_on_save(e.get("save")):
            entry["save"] = {"type": zs["type"], "versus": zs["versus"]}     # engine loop 41: the save of a zone tick, priced by the existing save model (Half types only)
    if not entry.get("dot"):
        ad = aura_dot(name, cl, R)                         # Death Aura / Lesser Death Aura: a persistent aura, priced over the window (engine loop 19)
        if ad:
            entry["dot"] = ad
    riders = tree_riders(names, name, e)
    base_cast, cclass = cast_time_s(name, e, own, P, R)
    cast_ov = cast_override_key(key, name, P, R)
    if cast_ov is not None:                                # a measured cast time (PARAMS cast_s_overrides / rules.json cast_time.overrides) replaces the class constant
        base_cast, cclass = cast_overrides(P, R)[cast_ov] / _uptime(P), "override"
    can_acc = acc and "Accelerate" in (e.get("metamagics") or ())
    rows = []
    # engine loop 57 (no output change): what is the same for every option of this spell is read once: the cooldown does not depend on the metamagic set, Quicken or Accelerate, and the fields below do not either
    cdn_one = None
    sp_pre = {}                                             # engine loop 58 (no output change): ``_sp_cost`` fills it with the base cost and the free flag of this spell at the first option, and reads them for the others
    qf_, af_ = R["metamagic"]["Quicken"]["cast_factor"], P["accelerate_factor"]
    ki_v = float((R.get("ki_spells") or {}).get("names", {}).get(name, 0.0))
    group_v = "epic_strike" if (name in R["epic_strike"]["names"] or e.get("epic_strike")) else key
    dot_b = bool(e.get("dot"))
    maxc_v = int(P["arcane_initiate_uses"]) if name == "Arcane Initiate" else None
    for ms in ([dmg_metas, ()] if dmg_metas else [()]):
        od = None
        for q in ([False, True] if "Quicken" in legal else [False]):
            for ac in ([False, True] if can_acc else [False]):
                # the damage of a cast depends on the damage metamagics only, not on Quicken or Accelerate: priced once per metamagic set (engine loop 12, no output
                # change: the options after the first get their own copy of the ``extra`` rows)
                if od is None:
                    if pmemo is not None:
                        # the same inputs in another build of the same scope (engine loop 14): the stored result, its ``extra`` rows copied (the memo keeps ``e`` alive so that its id is not reused)
                        od = _priced(env, pmemo, hk[:2] + (ms,) + hk[3:], tw, ntk, name, e, cl, ms, entry, mx, riders)
                    else:
                        od = _option_damage(env, name, e, cl, ms, entry, mx, riders)
                    dmg, h, extra, tm = od
                else:
                    dmg, h, tm = od[0], od[1], od[3]
                    extra = [dict(x) for x in od[2]]
                if cdn_one is None:
                    cdn, cs = _option_timing(env, name, e, own, base_cast, q, ac, entry)
                    cdn_one = (cdn,)
                else:
                    cdn, cs = cdn_one[0], base_cast * (qf_ if q else 1.0) * (af_ if ac else 1.0)       # the cast time of ``_option_timing``
                dot_ = entry.get("dot")
                aura = None
                if dot_ and dot_.get("aura"):              # persistent aura (engine loop 20): (damage per second of aura, duration); the solver credits each cast the seconds it covers
                    aura = (dmg / max(dot_["interval"], aura_active_s(env.get("T"), dot_["duration"])), dot_["duration"])
                out.append({"spell": key, "via": own["via"], "metas": list(ms) + (["Quicken"] if q else []) + (["Accelerate"] if ac else []), "damage": dmg,
                            "cast_s": cs, "cast_class": cclass,
                            "sp": _sp_cost(name, e, own, R, red, ms, sla, q, eff=eff, accelerate=ac, delta=env.get("mm_delta"), pre=sp_pre),
                            "cooldown": cdn, "ki": ki_v,
                            "group": group_v, "projectiles": h["projectiles"],
                            "cl": h["cl_eff"], "targets": tm, "extra": extra, "dot": dot_b, "rank": own.get("rank"), "must": bool(own.get("must")),
                            "max_casts": maxc_v})
                if aura is not None:
                    out[-1]["aura"] = aura
                if tkey is not None:
                    rows.append((q, ac, out[-1]))
    if want is not None:
        _check_option_count(want, n_opt, out)
    if tkey is not None:
        pmemo[tkey] = tpl = ([(q, ac, dict(r, metas=list(r["metas"]), extra=[dict(x) for x in r["extra"]])) for q, ac, r in rows], e, (entry, mx, riders))
        pmemo[bkey] = tpl                                       # the base of the rows of another hit count (:func:`_template_for_hits`); ``entry`` and ``riders`` are never edited
        if env.get("core_tpl") is not None:
            env["core_tpl"].append((None, key, None, e, cl) if tw is not None else (tpl, key, name, e, {"via": own_in.get("via")}))   # cast_time_s reads only the route of the owned row
    return out


def _priced(env: dict, pmemo, hk: tuple, tw, ntk, name: str, e: dict, cl: float, ms: tuple, entry: dict, mx: float, riders) -> tuple:
    """``_option_damage`` of one metamagic set through the memo of the scope: ``(damage, hit, extra rows copied, targets hit)``. The stored result is keyed on the pricing inputs, the
    window of a persistent aura (``tw``) and the hit count of the spell (``ntk``, engine loop 14 / 30); the casts it prices (``env["hk"]``) do not depend on either."""
    d_ = entry.get("dot")
    mk = hk + (tw, ntk, env["dl"] if d_ and not d_.get("aura") else None, env.get("mxk"))       # a DoT's ticks follow the monster life (engine loop 49: the life left the pricing key); the Master of X share (engine loop 57)
    hit = pmemo.get(mk)
    if hit is None:
        env["hk"] = hk
        try:
            od = _option_damage(env, name, e, cl, ms, entry, mx, riders)
        finally:
            env.pop("hk", None)
        pmemo[mk] = (od[0], od[1], [dict(x) for x in od[2]], od[3], e)
        return od
    return (hit[0], hit[1], [dict(x) for x in hit[2]], hit[3])


def _template_for_hits(env: dict, base: tuple, name: str, e: dict, cl: float, hk: tuple, tw, ntk) -> tuple:
    """The template of one spell for the hit count ``ntk`` from the template ``base`` of the same spell priced for another one (engine loop 30). The rows differ only in the damage
    (and its rate per second for a persistent aura), the targets hit and the ``extra`` rows: the metamagic set of a row is its ``metas`` without Quicken and Accelerate, its damage is the
    priced one of that set (:func:`_priced`: the casts ``spell_hit`` priced are reused), the other fields are the base's (the SP cost, the cooldown and the cast time do not read the hit count)."""
    entry, mx, riders = base[2]
    ods = {}
    rows = []
    for q, ac, row in base[0]:
        ms = tuple(m for m in row["metas"] if m != "Quicken" and m != "Accelerate")
        od = ods.get(ms)
        if od is None:
            od = ods[ms] = _priced(env, env["pmemo"], hk[:2] + (ms,) + hk[3:], tw, ntk, name, e, cl, ms, entry, mx, riders)
        dmg, _h, extra, tm = od
        r = dict(row, metas=list(row["metas"]), extra=[dict(x) for x in extra])
        r["damage"], r["targets"] = dmg, tm
        if "aura" in r:
            dot_ = entry["dot"]
            r["aura"] = (dmg / max(dot_["interval"], aura_active_s(env.get("T"), dot_["duration"])), dot_["duration"])
        rows.append((q, ac, r))
    return (rows, e, base[2])


def _template_out(tpl: tuple, key: str, name: str, e: dict, own: dict, P: dict, R: dict) -> list:
    """The options of one spell from its stored template (``tpl[0]`` rows of (Quicken, Accelerate, option)): fresh copies, the cast time rebuilt from this build's PARAMS
    (the one field of a template that depends on them, engine loop 18)."""
    base_cast, cclass = cast_time_s(name, e, own, P, R)
    cast_ov = cast_override_key(key, name, P, R)
    if cast_ov is not None:
        base_cast, cclass = cast_overrides(P, R)[cast_ov] / _uptime(P), "override"
    qf, af = R["metamagic"]["Quicken"]["cast_factor"], P["accelerate_factor"]
    out = []
    for q, ac, row in tpl[0]:
        d = dict(row)
        d["metas"] = list(row["metas"])
        d["extra"] = [dict(x) for x in row["extra"]]
        d["cast_s"] = base_cast * (qf if q else 1.0) * (af if ac else 1.0)
        d["cast_class"] = cclass
        out.append(d)
    return out


def _build_options_core(sheet, owned, P, n_targets, scenario, ambush, allowed_metas, ruin_intensified, names, cantrips, want=None, T=None) -> list:
    spells, _ = tables()
    R = rules()
    vals = sheet.get("values", sheet)
    allowed = set(allowed_metas if allowed_metas is not None else P["metamagics"])
    clmap = vals.get("caster_level") or {}
    clmax = max((float(x) for x in clmap.values()), default=20.0) if isinstance(clmap, dict) else float(clmap or 20)
    red = sp_cost_reduction(vals, P)
    eff = _meta_efficiency(vals, P)
    acc = P["accelerate_factor"] < 1.0
    env = {"sheet": sheet, "P": P, "R": R, "scenario": scenario, "ambush": ambush, "n_targets": n_targets, "ruin_intensified": ruin_intensified,
           "mm_delta": metamagic_delta(vals, P), "want": want, "pos": 0, "T": T, "pfull": True, "mxr": _master_x_rows(names), "mxk": None}
    env["mxid"] = tuple(map(id, env["mxr"]))
    pmemo = _PRICE_SCOPE["memo"]
    if pmemo is None:
        pmemo = _hold_store()
    if pmemo is not None:
        try:
            env["pmemo"], env["pkey"] = pmemo, _pricing_key(sheet, P, scenario, ambush, ruin_intensified, names)
            env["dl"] = P.get(_LIFE_KEY)
        except Exception:                                       # noqa: BLE001 - an input the key cannot read is priced without the memo
            env.pop("pmemo", None)
    opts = []
    ck = None
    if "pmemo" in env and want is None:
        # engine loop 24 (no output change): the options of the WHOLE owned list of another build of the scope whose inputs differ only in the cast-time PARAMS (the cast-time axes
        # of a sensitivity interval re-solve the same pool 4 times per rotation): the per-spell templates of ``_options_of_spell`` replayed without the per-spell filters and keys. The key holds the
        # pricing key (sheet, PARAMS without the cast-time ones, targets, scenario, ambush, Ruin, owned names: everything the zone / target filters and the caster levels read),
        # the target count (engine loop 30: it left the pricing key), the owned rows as given, the allowed metamagics, the cost reduction, the efficiency, the metamagic cost table, the accelerate flag (NOT the window, engine loop 30: a persistent aura is priced again at the window of the build that replays the pool, the other options read none); the spell and rule tables
        # are the loaded objects (not edited while a scope is open, as for the per-spell memo). Only a build with no ``want`` (every option priced) takes this path.
        try:
            env["tail"] = (allowed, frozenset(allowed), repr(eff), repr(env["mm_delta"]))
            ck = ("core", env["pkey"], env["dl"], bool(P.get(_MASTER_X_KEY, False)) if env["mxr"] else None, n_targets, tuple([(k, repr(o)) for k, o in owned.items()]), env["tail"][1], red, env["tail"][2], env["tail"][3], acc, id(spells), id(R))
            hit = pmemo.get(ck)
        except Exception:                                       # noqa: BLE001 - an input the key cannot read takes the per-spell path
            ck, hit = None, None
        if hit is not None:
            for tpl, key, name, e, own in hit[0]:
                if tpl is None:                                 # a persistent aura is priced for the window of THIS build (engine loop 30): ``own`` is its caster level
                    opts.extend(_options_of_spell(env, key, owned[key], e, own, allowed, red, eff, names, acc))
                else:
                    opts.extend(_template_out(tpl, key, name, e, own, P, R))
            if cantrips:
                opts.append(_cantrip_option(spells, sheet, P, R, scenario, clmax, allowed))
            return opts
        if ck is not None:
            env["core_tpl"] = []
    for key, own in owned.items():
        name = own.get("base", key)
        e = own.get("entry") or spells.get("Magic Missile" if name == "Arcane Initiate" else name)
        if not e or name in R["exclude_dps"]["names"] or (_is_zone(e) and not zones_on(P, scenario) and not zone_pack_on(P, scenario, n_targets)) or not target_allows(name, scenario):
            continue
        cl = float(clmap[own["class"]]) if isinstance(clmap, dict) and own.get("class") in clmap else clmax
        per = next((o["per"] for o in tree_overrides(names, name) if o.get("per")), None) or e.get("per")     # a tree upgrade can change the scaling (Gaping Maw: per Caster Level) [E tree text]
        if per == "character level" and P.get("_char_level"):
            cl = float(P["_char_level"])                       # tree texts that scale 'per Character Level' (Dragon Breath, Primal spells)
        elif P.get("_cl_elem"):                                # element-keyed caster level bonuses (tree_mechanics.json cl_bonus: Season's Herald)
            cl += max((P["_cl_elem"].get(x, 0.0) for x in _spell_elements(e)), default=0.0)
        opts.extend(_options_of_spell(env, key, own, e, cl, allowed, red, eff, names, acc))
    if ck is not None:
        pmemo[ck] = (env["core_tpl"], spells, R)             # the tables are kept alive with the entry: their ids are in the key (a hold outlives a patched table)
    if cantrips:
        opts.append(_cantrip_option(spells, sheet, P, R, scenario, clmax, allowed))
    return opts
