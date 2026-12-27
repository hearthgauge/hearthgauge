"""Moteur de degats (contrat §8) : DPS mono-cible modelise, indice relatif a un moteur de reference.

Module PUR : il lit une StatSheet (contrat §5) et un Scenario (contrat §6), jamais d'XML de build.
Reecriture a partir de src#maint-formules-degats (formules, constantes, contradictions §11) et de
src#maint-synthese (§2.2 decisions « defaut », §5.3 indice de DPS). Aucune dependance externe.

Niveaux de preuve (contrat) : E exact, M modelise, C calibre, D defaut suppose. Chaque terme du resultat porte
son niveau dans ``levels`` ; chaque parametre de ``PARAMS`` porte le sien. Le terme « actives » est de niveau C et
n'est PAS modelise tant qu'aucune rotation d'actives n'est fournie : le rapport le dit (``assumptions``).

Ce que le DPS retourne n'est PAS un DPS de parse (voir synthese §5.3 : rapport x20 entre auto-attaque et
declarations) : seul le rapport a la reference du MEME moteur (``relative``) a un sens.

PACKAGE MAP (split of the former damage.py, no behaviour change). Every old name stays reachable as ``damage.<name>``.

  params.py        constants, MODEL_VERSION, PARAMS / PARAM_RANGES, all_params, default_params, resolve_params
  core.py          small helpers (_f, _clamp, eff_ds), Reaper, AttackRates cadences, target model (_target), weapon_hit,
                   hit_rolls, alacrity, sheet deltas (_numeric_delta, _apply_delta), _g
  engines.py       ENGINES table, sheet_from_benchmark, declared_sheet
  spell_models.py  spell_base, spell_crit_expect, _spells_module_term, _sheet_spell_term (+ its memo), Eldritch Blast, ki terms
  weapons.py       style rate, plain weapon, off-hand, imbues, proc and actives DPS, build_offhand_chance
  physical.py      _physical, _extras, multi_target_factor, _build_derived
  evaluation.py    pieces of evaluate(): _auto_toggles, _apply_wellspring, _physical_interval, _spell_interval, _ki_annotate
  hybrid.py        weapon side of a build that swings and casts (weapon_engine, weapon_side): options for the spell rotation
  detect.py        classify_engine, detect_engine, EngineUndetected, role arbitration
  __init__.py      this file: the stance memo (state + helpers), evaluate(), relative(), and the re-exports

Entry points: evaluate, relative, detect_engine, classify_engine, declared_sheet, resolve_params, default_params,
stance_memo (context manager), build_offhand_chance, weapon_hit.

Why the stance memo, evaluate and relative live here and not in a submodule: ``damage._stance_memo`` and ``damage.STANCE_MEMO_ENABLED`` are
read or rebound from other modules and tests, ``damage._stance_values`` is replaced by tests, and ``damage.evaluate`` is patched while
``relative`` runs: a module-level name that is rebound from outside must be looked up in the namespace that is rebound, so those
definitions share the package namespace. The submodules import the stance helpers from here (``from . import _procs_of``): they are
defined before the submodules are imported.
"""
from __future__ import annotations
# ruff: noqa: F401, E402   (the imports below are the re-exports of the old module namespace; the submodules are imported after the stance helpers)

import copy

from ..ki import KI_ENGINES        # WP15: one list of the ki engines (also used by evaluation.py)
from .params import (
    ROOT, ABSOLUTE_RELIABLE, RELATIVE_ONLY_NOTICE, ATTACK_RATES_XML, TERMS, MODEL_VERSION, THROWER_WIKI_SPEED,
    THROWER_WIKI_APM, THROWER_ALAC_EFFECT, PARAMS, _ALT_PARAMS, PARAM_RANGES, all_params, unsourced, _plain_copy,
    default_params, resolve_params
)
from .core import (
    _f, rr_factor, eff_ds, eff_ds_model, _vals, _by_element, _clamp, _pct_or_frac, reaper_mult, local_reaper, _FALLBACK_RATES,
    _RATES_CACHE, _STYLE_XML, attack_rates, base_apm, ranged_base_apm, _DR_ALIAS, _norm_bypass, _weapon_dr_bypass, vuln_from_hits,
    VULN_SOURCES, owned_vuln_sources, build_vuln_rate, _target, _dr_factor, _weapon, weapon_hit, hit_rolls, _ALAC_KIND,
    _alacrity, _numeric_delta, _apply_delta, _g, CREATURE_IMMUNITIES, UNHOLY_AVATAR, unholy_avatar, implied_immunities,
    PIERCING, PIERCING_FEATS, ELEMENT_ALIASES, norm_type, piercing_owned, bypass_source, bypass_relevant
)


#: Scenario keys that ``stats.compute`` never reads (checked by ``tests/engine/test_stance_memo.py``, which records every read of a real
#: computation): they are left out of the memo key of a stance trial, so two trials that differ only by them share one stats run.
#: Anything not listed here stays in the key, so a key the stats engine starts reading later can never produce a stale hit.
_STANCE_KEY_IGNORED = frozenset({
    "hit_chance", "n_targets", "difficulty", "monster_level", "target", "content", "fight_s", "window_s", "rotation", "ac_mob_attack",
    "ac_mob_model", "p_hit_mode", "range_m", "sneak_frac", "helpless_frac", "ally_heal_hps", "burst", "cantrips", "sp_regen", "skull",
    "missing_weapon", "notes", "engine",
    # [C] engine loop 13, recorded reads, 2026-12-11: ``damage_params`` (the damage model's parameter overrides and, from ``gearsets.session._kit_sheet``, the
    # candidate gear's ``sp_drain_per_s``) is read by ``damage.resolve_params`` and the spell pricing, never by ``stats.compute`` (recorded on
    # the 1,469 trial computes of the endgame_bow bench: no read of the key or of anything inside it). Left in the key, every gear candidate
    # had its own drain figure and so its own stats run: 1,469 misses of 22,848 trials, 13 distinct once it is out.
    "damage_params"})
_STANCE_MEMO_MAX = 4096
_stance_memo: dict | None = None        # None: memoisation off (the default); a dict while ``stance_memo()`` is active
_stance_memo_depth = 0
STANCE_MEMO_ENABLED = True              # switch for the before / after identity check (tools/check_leveling_memo.py)


class stance_memo:
    """Context manager: memoise ``_stance_values`` for the duration of one scoring run (reentrant).

    The memo is only valid while the ``Build`` objects it saw are not mutated, which holds inside ``leveling_score.score_levels`` (builds are
    read only there) but not for a long-lived process, hence the scope: outside the context nothing is cached and behaviour is unchanged."""

    def __enter__(self):
        global _stance_memo, _stance_memo_depth
        if _stance_memo_depth == 0 and STANCE_MEMO_ENABLED:
            _stance_memo = {}
        _stance_memo_depth += 1
        return self

    def __exit__(self, *exc):
        global _stance_memo, _stance_memo_depth
        _stance_memo_depth -= 1
        if _stance_memo_depth == 0:
            _stance_memo = None
        return False


#: Memo of the reference side of ``relative`` (engine loop 31): ``evaluate(ref_sheet, ...)["dps_total"]`` of the ~15 ``_ALT_PARAMS`` alternatives. The reference sheet
#: is the engine's fixed one, so across the builds of a search the same (engine, scenario, rotation, parameters) are priced again for every build (18,496 reference
#: evaluations of a budget-40 generator run, 16 distinct). Live only while a :class:`reference_memo` scope is open (the generator opens one per run and per pool
#: worker), so nothing is cached in a long-lived process or under a test that patches the model. The value is a float; the key is the canonical text of every
#: argument (:func:`_canon`); an argument of another type than plain data means no memo for that call. The dict is mutated, never rebound.
_REF_MEMO: dict = {}
_REF_MEMO_STATE = {"depth": 0}
_REF_MEMO_MAX = 4096                    # [D] entries kept (a float and a ~1 KB key each), engine loop 31, 2026-12-13
REF_MEMO_ENABLED = True                 # switch for the identity test


class reference_memo:
    """Context manager: memoise the reference-sheet DPS of ``relative`` while it is open (re-entrant; emptied when the outermost scope closes)."""

    def __enter__(self):
        _REF_MEMO_STATE["depth"] += 1
        return self

    def __exit__(self, *exc):
        _REF_MEMO_STATE["depth"] -= 1
        if _REF_MEMO_STATE["depth"] <= 0:
            _REF_MEMO_STATE["depth"] = 0
            _REF_MEMO.clear()
        return False


def _canon(x) -> str:
    """Canonical text of plain data (dict / list / tuple / set / str / int / float / bool / None), the type kept in the text (``1``, ``'1'``, ``1.0``, ``True``
    differ; a tuple is not a list); ``TypeError`` for anything else, so a caller never keys on an object whose ``repr`` is an address."""
    t = type(x)
    if x is None or t is bool or t is int or t is float or t is str:
        return repr(x)
    if t is dict:
        return "{" + ",".join(sorted(f"{_canon(k)}:{_canon(v)}" for k, v in x.items())) + "}"
    if t is list:
        return "[" + ",".join(_canon(v) for v in x) + "]"
    if t is tuple:
        return "(" + ",".join(_canon(v) for v in x) + ",)"
    if t is set or t is frozenset:
        return t.__name__ + "{" + ",".join(sorted(_canon(v) for v in x)) + "}"
    raise TypeError(t.__name__)


def _ref_total(ref_sheet: dict, engine: str, scenario, rotation, params: dict, scope_key: str | None) -> float:
    """``evaluate(ref_sheet, engine, scenario, rotation, params)["dps_total"]``, memoised inside a ``reference_memo`` scope. ``scope_key``: the
    canonical text of ``(engine, scenario, rotation, reference sheet)`` that ``_relative`` builds once per call (None: not canonical, no memo)."""
    if scope_key is None or not _REF_MEMO_STATE["depth"] or not REF_MEMO_ENABLED:
        return evaluate(ref_sheet, engine, scenario, rotation, params)["dps_total"]
    try:
        key = (scope_key, _canon(params))
    except TypeError:
        return evaluate(ref_sheet, engine, scenario, rotation, params)["dps_total"]
    hit = _REF_MEMO.get(key)
    if hit is None:
        hit = evaluate(ref_sheet, engine, scenario, rotation, params)["dps_total"]
        if len(_REF_MEMO) >= _REF_MEMO_MAX:
            _REF_MEMO.clear()
        _REF_MEMO[key] = hit
    return hit


def reference_key(engine: str, scenario, rotation, ref_sheet) -> str | None:
    """Scope key of :func:`reference_dps` (the canonical text of its fixed arguments), computed once by a caller that prices many parameter sets;
    None outside a :class:`reference_memo` scope or for an argument that is not plain data."""
    if not _REF_MEMO_STATE["depth"]:
        return None
    try:
        return _canon((engine, scenario, rotation, ref_sheet))
    except TypeError:
        return None


def reference_dps(ref_sheet: dict, engine: str, scenario, rotation, params: dict, scope_key: str | None) -> float:
    """``evaluate(ref_sheet, engine, scenario, rotation, params)["dps_total"]`` of the engine's reference sheet, shared inside a ``reference_memo`` scope
    (``scope_key`` from :func:`reference_key`; None: priced every time)."""
    return _ref_total(ref_sheet, engine, scenario, rotation, params, scope_key)


def _stance_key(build, sc2: dict) -> tuple:
    """Memo key of a stance trial: the build object, then every scenario entry the stats engine may read, with the stance set sorted."""
    items = []
    for k in sorted(sc2, key=str):
        if k in _STANCE_KEY_IGNORED:
            continue
        v = sc2[k]
        if k == "toggles":
            canon = _toggles_key(v, sc2.get("stances"))
            if canon is not None:
                items.append((k, canon))
                continue
        items.append((k, tuple(sorted(map(str, v))) if isinstance(v, (set, frozenset)) else repr(v)))
    return id(build), tuple(items)


def _toggles_key(toggles, stances):
    """Key form of a trial's ``toggles`` list: the set of names that are NOT already in the scenario's ``stances`` (None: not the plain case).

    [C] engine loop 23, recorded reads, 2026-12-08: ``stats`` reads ``toggles`` in one place only (``StancesMixin.toggle_stances``, called by
    ``auto_stances`` as ``stances |= toggle_stances()``): the list is turned into a set and unioned with ``sc["stances"]``, so the order, the
    duplicates and the names that ``stances`` already holds change nothing (the ``toggles_list`` flag is set for every list, empty or not). A trial
    of ``_stance_values`` always puts its chosen names in both lists, so ``["Rage"]`` and ``["Rage", "Reaper"]`` with ``Reaper`` already a scenario
    stance are one stats run. Only plain string lists are folded; any other shape keeps its ``repr`` in the key."""
    if not isinstance(toggles, list) or not isinstance(stances, (set, frozenset)):
        return None
    if not all(type(t) is str for t in toggles) or not all(type(t) is str for t in stances):
        return None
    return ("set", tuple(sorted({t for t in toggles if t not in stances})))


def _stance_values(build, sc: dict, stances_on: list, name: str | None, *, shared: bool = False) -> dict:
    """Sheet values of ``build`` with the stances ``stances_on`` (+ ``name``) on, from the stats engine (read only). Module level so tests can replace it.

    Inside a ``stance_memo()`` scope the result is memoised by (build, scenario entries the stats engine reads, stance set, toggle list): the
    trials of one level repeat across the ``n_targets`` / hit-chance variants of the damage evaluation and across difficulties. A hit returns
    a deep copy, so a caller can never alter a cached sheet. ``shared=True`` (performance, same values) returns the cached object itself: only
    for a caller that reads the result and keeps no reference into it (``_auto_toggles`` feeds it to ``_numeric_delta``, which builds new dicts of
    numbers). The memo stores the ``values`` dict of the stats run as it is (nothing else holds it), so a miss copies it once, not twice."""
    from .. import stats as stats_mod
    sc2 = dict(sc)
    chosen = list(stances_on) + ([name] if name else [])
    sc2["stances"] = set(sc.get("stances") or ()) | set(chosen)
    tg = sc.get("toggles")
    sc2["toggles"] = (list(tg) if isinstance(tg, (list, tuple, set)) else []) + chosen
    memo = _stance_memo
    if memo is None:
        return stats_mod.compute(build, sc2)["values"]
    key = _stance_key(build, sc2)
    hit = memo.get(key)
    if hit is None:
        if len(memo) >= _STANCE_MEMO_MAX:
            memo.clear()
        hit = memo[key] = (build, stats_mod.compute(build, sc2)["values"])   # the build reference keeps id(build) from being reused
    return hit[1] if shared else copy.deepcopy(hit[1])


_STANCE_VALUES_IMPL = _stance_values


def _stance_trial(build, sc: dict, stances_on: list, name: str | None) -> dict:
    """``_stance_values`` for the read-only caller ``_auto_toggles`` (no copy of a memoised hit); a replacement of ``_stance_values`` (tests) is called as is."""
    fn = _stance_values
    if fn is _STANCE_VALUES_IMPL:
        return fn(build, sc, stances_on, name, shared=True)
    return fn(build, sc, stances_on, name)


def _procs_of(procs_mod, build, sheet: dict, data):
    """``procs.procs_for(build, sheet, data)`` for ``_extras``. Inside a ``stance_memo()`` scope (builds are read only there) the list is
    kept per (build, data, stances of the sheet context and of the build): it depends on nothing else (the gear comes from the build's
    text), and ``proc_dps`` only reads it. Outside the scope, or for a build with embedded item copies, it is computed every time."""
    memo = _stance_memo
    if memo is None or build is None or (getattr(build, "raw", None) or {}).get("embedded_items"):
        return procs_mod.procs_for(build, sheet, data)
    ctx = (sheet or {}).get("context") or {}
    try:
        stances = frozenset(ctx.get("stances") or ()) | frozenset(getattr(build, "stances", None) or ())
    except TypeError:
        return procs_mod.procs_for(build, sheet, data)
    key = ("procs", id(build), id(data), stances, getattr(build, "gear_text", None), getattr(build, "level", None))
    hit = memo.get(key)
    if hit is not None and hit[0] is build and hit[1] is data:
        return hit[2]
    found = procs_mod.procs_for(build, sheet, data)
    if len(memo) >= _STANCE_MEMO_MAX:
        memo.clear()
    memo[key] = (build, data, found)
    return found


def _trial_delta(a: dict, b: dict):
    """``_numeric_delta(a, b)`` of two stance trials. Inside a ``stance_memo()`` scope ``_stance_trial`` hands out the memoised value
    objects themselves, so the delta of the same pair is the same: it is kept in the memo under the identities of the pair (both
    objects are held by the entry, so the ids cannot be reused). The delta is read only (``_apply_delta`` copies what it writes)."""
    memo = _stance_memo
    if memo is None or _stance_values is not _STANCE_VALUES_IMPL:
        return _numeric_delta(a, b)
    key = ("delta", id(a), id(b))
    hit = memo.get(key)
    if hit is not None and hit[0] is a and hit[1] is b:
        return hit[2]
    d = _numeric_delta(a, b)
    if len(memo) >= _STANCE_MEMO_MAX:
        memo.clear()
    memo[key] = (a, b, d)
    return d


# Submodules that read the stance helpers above (``from . import _procs_of`` ...) come after them.
from .engines import _profile_sheet, _E, _DEFAULT_ROTATIONS, ENGINES, sheet_from_benchmark, _SPELL_ELEMENTS, declared_sheet, _SPELLS_DECLARED
from .spell_models import (
    spell_base, _KI_SPELLS, _spells_pkg, spell_crit_expect, _caster_level, _sp_eff, _HEAL_ONLY_SP, _best_element, _spell_term,
    _declared_stub, _scenario_window, _spells_module_term, _SHEET_REF_CLASS, _SHEET_REF_SPELL, _SHEET_MEMO,
    _SHEET_MEMO_MAX, NO_INTERVAL_KEY, _sheet_expand, _hashable, _sheet_spell_term, _sp_duty, _eb_term, _ki_term, rotation_memo, _ROTATION_MEMO
)
from .weapons import (
    _style_rate, _PLAIN_CACHE, _plain_weapon_local, _plain_plus, _missing_weapon, _offhand, _ds_offhand, _off_damage_bonus,
    bash_rate_per_min, _shield_dice, IMBUES_PATH, _IMBUE_TABLE, imbue_table, _norm_item, owned_imbues, _imbue_spec,
    imbue_stance_names, owned_unpriced_imbues, with_imbue_stance, imbue_stance,
    _OH_CACHE, build_offhand_chance, _imbues, _imbue_stat, _imbue_hit, _imbue_crit_hit, _proc_dps, _actives_dps,
    _dual_shooter_shots
)
from .physical import _physical, _rate_source, _levels_for, _extras, multi_target_factor, _build_derived, _main_weapon
from .evaluation import (
    _phys_total, _auto_toggles, _apply_wellspring, _physical_interval, _ki_annotate, _spell_interval, _wants_auto_toggles,
    _link_build_vulnerability, _caster_term, _closing_notes, _dps_interval
)
from . import hybrid
from .detect import (
    TREE_FAMILY, NAME_HINTS, TITLE_HINT_WEIGHT, DETECT_PARAMS, _CASTING_CLASSES, _SKIRMISH_CLASSES, _STYLE_CHAIN,
    MELEE_STYLE, _WEAPON_FAMILY, _STYLE_WORDS, _weapon_family, _melee_style, _item_ap, _add_title_hints, CASTER_FAMILIES,
    _NON_DAMAGE_SP, CASTER_SP_RATIO, CASTER_SP_FLOOR, CASTER_SCORE_SHARE, TANK_SENTINEL_AP, TANK_SHIELD, _destiny_ap,
    _damage_spell_power, _arbitrate_role, EngineUndetected, undetected_message, _caster_dominant, _style_chain_depth,
    _lift, _class_prior, classify_engine, detect_engine
)


_NESTED_SKIP = ("n_targets", "immunity_bypass", "negative_immunity_bypass")


def _nested_scenario(sc: dict, rot: dict | None, params: dict | None) -> dict:
    """Scenario handed to the nested evaluate calls of actives.py / procs.py (they re-enter without a build and without ``params``).

    The caller's overrides ride in ``damage_params`` (layer order of ``resolve_params``: scenario, rotation params, ``params``), so the nested buffed totals
    are priced under the same parameters as the outer baseline they are divided by. ``n_targets`` of the rotation / ``params`` layers is not forwarded (the
    nested runs price a single target and the outer ``n_targets`` is applied by ``_extras``); the immunity bypasses are resolved by ``evaluate`` itself
    (engine loop 125)."""
    extra: dict = {}
    for src in ((rot or {}).get("params"), params):
        for k, v in (src or {}).items():
            if k not in _NESTED_SKIP:
                extra[k] = v
    if not extra:
        return sc
    return dict(sc, damage_params={**(sc.get("damage_params") or {}), **extra})


def evaluate(sheet: dict, engine: str, scenario: dict | None = None, rotation: dict | None = None,
             params: dict | None = None, *, build=None, data=None, trace: dict | None = None) -> dict:
    """DPS mono-cible modelise d'une StatSheet pour un moteur (contrat §8).

    Renvoie {"engine","dps_auto","per_hit","hits_per_s","terms":{auto,sneak,imbue,procs,actives,spell},"dps_total",
    "assumptions","levels", ...}. per_hit = degat moyen d'un coup d'arme apres cible (avant Doublestrike) ou d'un
    lancer ; dps_auto = hits_per_s x per_hit (+ bash de bouclier). « actives » vaut 0 et reste C tant qu'aucune
    rotation d'actives n'est fournie. `rotation` = {"spells","ki","eb","actives","procs","imbues","params"} ; `params` :
    surcharges de PARAMS ; scenario['damage_params'] aussi.

    Sans ``build`` le resultat est le modele de la feuille seule (celui de score.py / relative()). Avec ``build`` (revision
    06/11/2026) s'ajoutent les procs de procs.py, la rotation d'actives de actives.py (nette du temps d'auto-attaque
    deplace) et, pour ``n_targets`` > 1 (parametre, 1 par defaut), le terme « aoe » : le total reste la somme de ``terms``.

    ``trace`` (optional dict, filled in place, the result does not change): the inputs that were priced: ``vals`` (effective sheet values),
    ``sheet``, ``scenario``, ``target``, ``params``, ``engine``, ``spec``, ``rotation`` and, for a weapon engine, ``weapon`` (the chain terms).
    """
    if engine is None:
        raise EngineUndetected(undetected_message())
    if engine not in ENGINES:
        raise ValueError(f"moteur inconnu : {engine!r} (voir damage.ENGINES)")
    spec = ENGINES[engine]
    sc = scenario or {}
    if rotation is None and isinstance(sc.get("rotation"), dict):
        rotation = sc["rotation"]
    rot = rotation if rotation is not None else spec["rotation"]
    P = resolve_params(rot, sc, params)
    if P["negative_immunity_bypass"] is None:
        # Unholy Avatar strips an undead's Negative immunity only after a damaging Negative SPELL: a caster engine that owns it (with a shroud); a
        # weapon rotation casts none, so a physical engine keeps the immunity (core.UNHOLY_AVATAR)
        P["negative_immunity_bypass"] = bool(build is not None and spec["kind"] == "caster" and unholy_avatar(build)["active"])
    if P["immunity_bypass"] is None:
        choice = _infer_immunity_bypass(sheet, engine, spec, sc, rotation, params, P, build, data)
        if isinstance(choice, dict) and "dps_total" in choice:
            if trace is not None:      # the chosen click set is priced once more, only to fill the trace
                chosen = {k: choice["params"][k] for k in ("immunity_bypass", "negative_immunity_bypass")}
                evaluate(sheet, engine, scenario, rotation, dict(params or {}, **chosen), build=build, data=data, trace=trace)
            return choice                    # physical engine: the best click choice, already evaluated
        P["immunity_bypass"] = choice
    elif not isinstance(P["immunity_bypass"], dict):
        P["immunity_bypass"] = _bypass_sources_for(P["immunity_bypass"], build)
    if P["immunity_bypass"] or P["negative_immunity_bypass"]:
        # actives.py and procs.py re-enter evaluate WITHOUT a build (ability and rider pricing): they read the bypasses from the scenario, so the
        # whole rotation prices the same target (else an ability is priced against the immune target while its displaced time costs the bypassed rate)
        sc = dict(sc, damage_params=dict(sc.get("damage_params") or {}, immunity_bypass=P["immunity_bypass"],
                                         negative_immunity_bypass=P["negative_immunity_bypass"]))
    vals = _vals(sheet)
    A: list = []
    L: dict = {}
    A_t: list = []
    tgt = _target(sc, vals, P, A_t)
    if build is not None and spec["kind"] in ("melee", "ranged"):
        vals = _build_derived(vals, build, sc, spec, P, tgt, data, A, L)
    toggles_on: list = []
    if _wants_auto_toggles(sc, spec, P):
        vals, toggles_on = _auto_toggles(vals, engine, spec, tgt, P, rot, sc, build, A, (sheet.get("context") or {}).get("stances") or (), data)
        if toggles_on:
            sheet = dict(sheet, values=vals) if isinstance(sheet.get("values"), dict) else vals
    sc, vuln_linked = _link_build_vulnerability(build, sc, vals, engine, spec, tgt, P, rot, A)
    if toggles_on or vuln_linked:     # round 7: the target factors read the sheet's Fortification Bypass, which a toggled stance (Might in Order ...) or the Vulnerability the build applies can change
        A_t = []
        tgt = _target(sc, vals, P, A_t)
    A.extend(A_t)
    if spec["kind"] == "caster":
        sheet, vals = _apply_wellspring(sheet, vals, sc, A, "passive")
        clicks = sorted(s.get("feat") for s in (tgt.get("immunity_bypass") or {}).values() if s.get("click"))
        if clicks:
            A.append(f"Piercing clicks ({', '.join(clicks)}) NOT charged and NOT applied to spells: the spell path (spells.formula.target_immunities) strips "
                     "only the Unholy Avatar Negative bypass, so an immune spell part still prices 0 (engine session) [D]")
    terms = dict.fromkeys(TERMS, 0.0)
    if spec["kind"] == "caster":
        side = None
        if P["weapon_mix"] and build is not None and rotation is None and P["spells_module"] is not False:
            side = hybrid.weapon_side(evaluate, sheet, vals, sc, params, build, data, int(P["n_targets"]))
        Pc = dict(P, spells_params=dict(P["spells_params"] or {}, weapon_options=side["options"])) if side else P
        sheet, vals, r = _caster_term(sheet, vals, rot, spec, engine, tgt, Pc, A, L, build, sc, rotation)
        terms["spell"] = r["dps"]          # of a hybrid build: the whole solved fight, its weapon rows included (split in details.weapon_mix)
        # The caster term rests on an ASSUMED rotation (spell list, cast time, Quicken, SP use) on every path: the spells.py rotation, the
        # legacy default rotation, the EB shots per minute and the ki budget are all level D, so the term carries D (worst level of what
        # contributes, CONTRACT.md). It used to default to M, which made decompose() read a 0.00 D share for every caster gain
        # [D, review finding F09, 2026-11-06]
        L["spell"] = "D"
        terms["actives"] = _actives_dps(rot, 0.0, 0.0, tgt, P, A)
        per_hit, hits_s = r["per_hit"], r["hits_per_s"]
        # ``spell_model_used`` is False when the caster term is a legacy path (single-filler of a sheet-only call or of a build for which
        # spells.py found no damage spell: Paladin ee6a93b8; or the EB / ki terms). Such a number is on a different scale from the
        # spells.py rotation numbers (B3, src#maint-notes-damage), so a consumer that pools build-aware caster DPS can tell them apart without
        # parsing the assumption text.
        extra = {"sp_duty": r["duty"], "spells": r.get("spells"), "cycle_s": r.get("cycle_s"), "spell_model": r.get("spell_model"),
                 "spell_model_used": r.get("spell_model") is not None, "spell_sheet_model": r.get("sheet_model") is not None}
        if side and r.get("spell_model"):
            extra["weapon_mix"] = hybrid.summary(side, r["spell_model"])
        if (r.get("sheet_model") or {}).get("rotation"):       # only when a rotation was given: the default details keep their keys
            extra["sheet_rotation"] = r["sheet_model"]["rotation"]
    else:
        r = _physical(vals, engine, spec, tgt, P, rot, A, L, **({} if trace is None else {"trace": trace}))
        for k in ("auto", "sneak", "imbue", "procs", "actives"):
            terms[k] = r[k]
        single_only = {el: s for el, s in (tgt.get("immunity_bypass") or {}).items() if not s.get("aoe")}
        if single_only and int(P["n_targets"]) > 1:
            # a single-target Piercing feat strips only the clicked target: the extra targets of the area term keep the immunity, so their imbue
            # is the imbue priced against the target without those bypasses
            P_x = dict(P, immunity_bypass={el: s for el, s in tgt["immunity_bypass"].items() if s.get("aoe")}, negative_immunity_bypass=False)
            tgt_x = _target(sc, vals, P_x, [])
            r["imbue_extra_targets"] = _physical(vals, engine, spec, tgt_x, P_x, rot, [], {})["imbue"]
            tgt = dict(tgt, extra_targets={"immunities": tgt_x["immunities"], "resistances": tgt_x["resistances"]})
        per_hit, hits_s, extra = r["per_hit"], r["hits_per_s"], r["details"]
    extras = None
    if build is not None:
        base = {"terms": dict(terms), "dps_total": sum(terms.values()), "dps_auto": terms["auto"], "details": extra, "hits_per_s": hits_s}
        # procs.py / actives.py re-run evaluate() on copies of the sheet WITHOUT a build: hand them the sheet carrying the build-derived
        # off-hand chance and imbue, so their baseline rates and rider ratios agree with this evaluation
        esheet = dict(sheet, values=vals) if isinstance(sheet.get("values"), dict) else vals
        extras = _extras(build, data, esheet, engine, spec, _nested_scenario(sc, rot, params), rot, P, vals, tgt, terms, r if spec["kind"] != "caster" else {"details": {}},
                         base, A)
    actives_done = _closing_notes(A, rot, extras, tgt, sc)
    if "weapon_mix" in extra:
        A[:] = hybrid.notes(A)
    total = sum(terms.values())
    flags: list = []
    evidence = None
    interval = _dps_interval(vals, engine, spec, sc, tgt, P, rot, r, total, build)
    if engine in KI_ENGINES:
        A.append("ki engine: no scoreable claim exists (0 ki claims in the repository), result flagged ki_unvalidated, evidence D; only rank-order is meaningful "
                 "[design 1.2 I]")
    procs_out = (extras or {}).get("procs") or {}
    out = {"engine": engine, "kind": spec["kind"], "dps_auto": terms["auto"], "per_hit": per_hit, "hits_per_s": hits_s,
           "terms": terms, "dps_total": total, "assumptions": list(dict.fromkeys(A)),
           "levels": _levels_for(spec, rot, P, L), "details": extra, "params": P, "extras": extras, "model_version": MODEL_VERSION,
           "unmodelled": [] if actives_done else ["actives"], "absolute_reliable": ABSOLUTE_RELIABLE,
           "interval": interval, "toggles_on": toggles_on, "rate_source": (extra or {}).get("rate_source"), "flags": flags,
           "evidence": evidence, "procs_unpriced": procs_out.get("procs_unpriced"), "proc_dps_interval": procs_out.get("proc_dps_interval"),
           "vuln_linked": vuln_linked}
    if engine in KI_ENGINES:
        out = _ki_annotate(out, r if spec["kind"] == "caster" else None, total)
    if trace is not None:
        if spec["kind"] == "caster" and side:
            trace["weapon_side"] = side
        trace.update(vals=vals, sheet=sheet, scenario=sc, target=tgt, params=Pc if spec["kind"] == "caster" else P, engine=engine, spec=spec, rotation=rot)
    return out


def _bypass_sources_for(raw, build) -> dict:
    """``{element: source}`` of a forced ``immunity_bypass`` list: the owned Piercing feat (with its click) when the build has one, else 'forced'."""
    owned = piercing_owned(build) if build is not None else {}
    out = {}
    for el in raw or ():
        el = norm_type(el)
        out[el] = bypass_source(el, owned[el]) if el in owned else bypass_source(el, "forced")
    return out


def _infer_immunity_bypass(sheet, engine, spec, sc, rotation, params, P, build, data):
    """Resolve ``P['immunity_bypass']`` (None) from the build's Piercing feats: ``{}`` when no owned feat matters against this target; a caster gets
    every relevant owned one (``{element: source}``; the spell path does not price the click nor read immunities yet); a physical engine evaluates every subset of the relevant
    elements with the click time charged and returns the best evaluation itself (``dps_total`` in it), the others in ``immunity_bypass_choice``."""
    if build is None:
        return {}
    t = (sc or {}).get("target") or {}
    owned = piercing_owned(build)
    # Unholy Avatar strips the undead's own Negative immunity for free: Piercing Negativity is then redundant, but not against a stated one
    ua_neg = bool(P.get("negative_immunity_bypass")) and bypass_relevant(t, "negative", "unholy_avatar")
    rel = sorted(el for el, kind in owned.items() if bypass_relevant(t, el, "piercing") and not (el == "negative" and ua_neg))
    if not rel:
        return {}
    if spec["kind"] == "caster":
        return {el: bypass_source(el, owned[el]) for el in rel}
    from itertools import combinations
    runs = []
    for k in range(len(rel) + 1):
        for sub in combinations(rel, k):
            p2 = dict(params or {}, immunity_bypass={el: bypass_source(el, owned[el]) for el in sub})
            runs.append((list(sub), evaluate(sheet, engine, sc, rotation, p2, build=build, data=data)))
    best_sub, best = max(runs, key=lambda x: (x[1]["dps_total"], -len(x[0])))     # ties: fewer clicks
    others = [{"elements": sub, "dps_total": o["dps_total"]} for sub, o in runs]
    best["immunity_bypass_choice"] = {"chosen": best_sub, "options": others, "level": "M",
                                      "note": "each subset of the owned Piercing feats the target makes useful, priced with its click time; the best is kept"}
    listing = "; ".join("%s: %.1f" % (",".join(x["elements"]) or "none", x["dps_total"]) for x in others)
    best["assumptions"] = list(best["assumptions"]) + [
        f"Piercing click choice: {', '.join(best_sub) or 'no click'} kept among {len(runs)} option(s) ({listing}) [M]"]
    return best


def relative(sheet: dict, engine: str, scenario: dict | None = None, rotation: dict | None = None,
             params: dict | None = None, *, build=None, data=None) -> dict:
    """DPS_rel = dps_total(build) / dps_total(reference du moteur) et DPS_idx = place x DPS_rel avec intervalle (synthese §5.3).

    Reference et build sont evalues avec les memes formules, scenario, rotation et parametres. L'intervalle de DPS_rel
    est l'enveloppe des alternatives de PARAMS (un parametre a la fois) ; celui de DPS_idx combine la fourchette de
    place (lo, hi) et celle de DPS_rel. Pas de DPS absolu : voir synthese §5.3.

    Without ``build`` (default, the published path) the build side is the sheet-only model and ``basis`` is ``"sheet"``. With ``build`` the build side
    is ``evaluate(build=...)``: procs, actives, SLAs, owned imbues, the caster spells rotation and the auto toggles; the reference stays the sheet-only
    reference of the engine (it has no build), so the ratio carries the priced actives and procs the reference does not have (C7, finding
    dps-rel-excludes-actives-procs). ``basis`` is ``"build"``, ``sheet_only`` keeps the former figure beside it as a labelled fallback and
    ``excluded_share`` is the share of the build-aware DPS that the sheet-only figure leaves out. If the build-aware evaluation raises, the result is
    the sheet-only one with ``basis`` ``"sheet (fallback: ...)"`` (never silent).
    """
    if engine is None:
        raise EngineUndetected(undetected_message())
    if build is not None:
        so = relative(sheet, engine, scenario, rotation, params)
        try:
            with stance_memo(), rotation_memo():    # the ~15 alternatives re-run the same stance trials and spell rotation: one per distinct input
                out = _relative(sheet, engine, scenario, rotation, params, build, data)
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:   # a build the build-aware path cannot price keeps the sheet-only number, labelled
            return dict(so, basis=f"sheet (fallback: {type(exc).__name__}: {str(exc)[:80]})", sheet_only=None, excluded_share=None)
        full = out["dps_build"]
        share = max(0.0, 1.0 - so["dps_build"] / full) if full and full > 0 else None
        so_view = {k: so[k] for k in ("dps_rel", "dps_rel_lo", "dps_rel_hi", "dps_idx", "dps_build", "terms_build")}
        return dict(out, basis="build", sheet_only=so_view, excluded_share=share)
    return dict(_relative(sheet, engine, scenario, rotation, params, None, None), basis="sheet", sheet_only=None, excluded_share=None)


#: Alternatives of ``_ALT_PARAMS`` that a sheet-only evaluation of an engine kind never reads (engine loop 43, 2026-12-15): ``relative`` takes ``dps_rel`` for them
#: instead of pricing both sides again, so ``alternatives``, ``dps_rel_lo`` and ``dps_rel_hi`` are the same numbers. [M] reads of the source: ``spell_crit_form``, ``ki`` and
#: ``eb`` are read only by the caster terms (``spell_models``, ``ki.py``) that ``evaluate`` calls for ``kind == "caster"``; the physical-only keys (``imbue_crits``,
#: ``offhand_ds_mode``, ``alacrity_passive_cap``, ``cycle_bonus``, ``ds_model``) only by ``physical.py`` and its interval, which a caster never runs. ``dr_applies_to`` is not listed
#: for a caster: ``_actives_dps`` of a rotation that carries actives reads it. Proof by use: ``tests/engine/test_damage_cpu43.py`` evaluates every engine with a value that
#: raises when used. Only a call without ``build`` is shortcut (the build side reads ``ds_model`` and the procs / actives tables).
_INERT_BY_KIND = {
    "melee": frozenset({"spell_crit_form", "ki", "eb"}),
    "ranged": frozenset({"spell_crit_form", "ki", "eb"}),
    "caster": frozenset({"imbue_crits", "offhand_ds_mode", "cycle_bonus", "ds_model"}),
}
_INERT_SPELL_STYLE = frozenset({"ki", "eb"})        # a spell-style caster has neither the ki term nor the Eldritch Blast term
_INERT_NOT_KI = frozenset({"alacrity_passive_cap"})  # loop 91: the ki generation reads the melee alacrity through damage._alacrity (passive cap)
INERT_ALTS_ENABLED = True                           # switch for the identity test


def _inert_alt_names(spec: dict) -> frozenset:
    """Names of the ``_ALT_PARAMS`` alternatives that cannot change the sheet-only ratio of an engine spec."""
    names = _INERT_BY_KIND.get(spec["kind"], frozenset())
    if spec["kind"] == "caster" and spec["style"] != "ki":
        names = names | _INERT_NOT_KI
    return names | _INERT_SPELL_STYLE if (spec["kind"] == "caster" and spec["style"] == "spell") else names


def _relative(sheet: dict, engine: str, scenario: dict | None, rotation: dict | None, params: dict | None, build, data) -> dict:
    """The ratio to the reference of ``relative``; ``build`` None = sheet-only build side."""
    spec = ENGINES[engine]
    ref_sheet = spec["ref"]
    kw = {"build": build, "data": data} if build is not None else {}
    mine = evaluate(sheet, engine, scenario, rotation, params, **kw)
    # a caster priced by the sheet spell model (spells.sheet_rotation) is divided by the reference priced by the same model, "same formulas" (above);
    # a caster that fell back to the legacy filler keeps the legacy reference
    md = mine.get("details") or {}
    ref_extra = {"spells_sheet_ref": "model"} if (md.get("spell_sheet_model") or (build is not None and md.get("spell_model_used"))) else {}
    ref = evaluate(ref_sheet, engine, scenario, rotation, dict(params or {}, **ref_extra))
    ratios = []
    try:       # the reference side does not depend on the build: its DPS is shared between the builds of a ``reference_memo`` scope
        scope_key = _canon((engine, scenario, rotation, ref_sheet)) if _REF_MEMO_STATE["depth"] else None
    except TypeError:
        scope_key = None
    # a hybrid build solves its rotation again for every alternative (the swings change): only the total is read, so no interval and no best-legal pass
    quick = {"interval_enabled": "never", "spells_params": dict((params or {}).get("spells_params") or {}, **{NO_INTERVAL_KEY: True})} if md.get("weapon_mix") else {}

    def ratio(extra):
        merged = dict(params or {}, **extra)
        a = evaluate(sheet, engine, scenario, rotation, dict(merged, **quick), **kw)["dps_total"]
        b = _ref_total(ref_sheet, engine, scenario, rotation, dict(merged, **ref_extra), scope_key)
        return a / b if b > 0 else None
    rel = mine["dps_total"] / ref["dps_total"] if ref["dps_total"] > 0 else None
    alts = {}
    inert = _inert_alt_names(spec) if build is None and INERT_ALTS_ENABLED else ()
    for name, extra in _ALT_PARAMS:
        r = rel if name in inert else ratio(extra)      # a parameter this engine never reads cannot move either side of the ratio
        if r is not None:
            ratios.append(r)
            alts[f"{name}={list(extra.values())[0]}"] = r
    lo = min(ratios + ([rel] if rel is not None else [])) if (ratios or rel is not None) else None
    hi = max(ratios + ([rel] if rel is not None else [])) if (ratios or rel is not None) else None
    place = spec["place"]
    idx = {k: (place[p] * v if v is not None else None) for k, p, v in (("mid", "mid", rel), ("lo", "lo", lo), ("hi", "hi", hi))}
    return {"engine": engine, "dps_rel": rel, "dps_rel_lo": lo, "dps_rel_hi": hi, "dps_idx": idx["mid"],
            "dps_idx_lo": idx["lo"], "dps_idx_hi": idx["hi"], "place": dict(place), "dps_build": mine["dps_total"],
            "dps_ref": ref["dps_total"], "terms_build": mine["terms"], "terms_ref": ref["terms"], "alternatives": alts,
            "assumptions": mine["assumptions"], "levels": mine["levels"], "unmodelled": mine["unmodelled"],
            "absolute_reliable": ABSOLUTE_RELIABLE, "notice": RELATIVE_ONLY_NOTICE}
