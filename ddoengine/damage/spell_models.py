"""Spell damage terms: spell_base, spell_crit_expect, the spells-module term for a build, the sheet-only spell model (_sheet_spell_term
with its memo), the Eldritch Blast and ki terms. Depends on params, core and engines.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping

from .params import PARAMS
from .core import _by_element, _clamp, _f
from .engines import ENGINES, _DEFAULT_ROTATIONS, _SPELLS_DECLARED, _SPELL_ELEMENTS

#: Memo of ``spells.spell_rotation`` for a BUILD, live only inside a :class:`rotation_memo` scope (``damage.relative(build=...)`` and
#: ``simparse.simulate`` open one): the build-aware DPS_rel interval evaluates the build under about fifteen ``_ALT_PARAMS`` alternatives, and
#: most of them do not change any input of the spell rotation. The key holds every argument of the call (build identity, sheet, values, fight
#: and window lengths, targets, scenario, class levels, extra owned spells, spell params), so a hit is the same rotation; a hit is a deep copy.
#: The dict is mutated (filled, cleared), never rebound. ``ROTATION_MEMO_ENABLED`` False turns it off (identity test).
_ROTATION_MEMO: dict = {}
_ROTATION_MEMO_STATE = {"depth": 0}
ROTATION_MEMO_ENABLED = True


class rotation_memo:
    """Context manager: memoise the build spell rotation while it is open (re-entrant; the memo is emptied when the outermost scope closes)."""

    def __enter__(self):
        _ROTATION_MEMO_STATE["depth"] += 1
        return self

    def __exit__(self, *exc):
        _ROTATION_MEMO_STATE["depth"] -= 1
        if _ROTATION_MEMO_STATE["depth"] <= 0:
            _ROTATION_MEMO_STATE["depth"] = 0
            _ROTATION_MEMO.clear()
        return False


#: [D] engine loop 28, 2026-12-12: key of ``scenario["damage_params"]["spells_params"]`` that asks the build rotation for no sensitivity interval (the caller reads only
#: the DPS and the SP rate of the result, as the sustained windows of ``leveling_criteria._dps``). Removed before the call: it never reaches the spell parameters.
NO_INTERVAL_KEY = "_no_interval"

#: [M] engine loop 35, 2026-12-14: key of ``spells_params`` that asks the build rotation to credit a damage-over-time spell only while its monster lives: the value is the HP
#: of what the call kills (``leveling_criteria._dps``). A rotation that casts a DoT is priced again with ``spells`` PARAMS ``dot_life_s`` = that HP over the DPS of the first
#: pricing. Removed before the call, like ``NO_INTERVAL_KEY``.
DOT_TRASH_HP_KEY = "_dot_trash_hp"


def _tree_dot_names(spells_mod) -> frozenset:
    """Names of the rows the rotation casts that tick over time but have no ``dot`` in the spell table (engine loop 40): the Soul Eater Consume, a row a tree gives (built by
    ``spells._soul_eater_entries`` from ``rules.json`` ``soul_eater``, outside ``tables()``). Every other tree row with a DoT (Carrion Swarm, Greater Death Aura) is a table row."""
    ents = spells_mod._soul_eater_entries({"consume": True, "stricken": True, "steps": 0})
    return frozenset(k for k, v in ents.items() if (v.get("dot") or {}).get("duration") and not (v["dot"].get("aura")))


def _rotation_dots(r: dict, spells_mod, zones: bool = False, tree: bool = True) -> bool:
    """True when the rotation result casts a per-target damage-over-time spell (a persistent aura is not one: it is not capped). ``zones`` (engine loop 39, PARAMS ``zone_pack`` in a pack
    call): a zone spell is one too, it ticks like an area damage-over-time. ``tree`` (engine loop 40): so is a tree row that has no ``dot`` in the spell table (Consume,
    :func:`_tree_dot_names`), so the capped second pricing no longer depends on another DoT being cast in the first one."""
    spl, _ = spells_mod.tables()
    auras = spells_mod.rules().get("auras") or {}
    tdots = _tree_dot_names(spells_mod) if tree else frozenset()
    for p in r.get("per_spell") or ():
        nm = str(p.get("spell") or "").replace(" (SLA)", "")
        if ((spl.get(nm) or {}).get("dot") or (zones and spl.get(nm) and spells_mod._is_zone(spl[nm])) or nm in tdots) and nm not in auras and float(p.get("casts") or 0) > 0:
            return True
    return False


def _victim_rate(r: dict, spells_mod, n_targets: int, zones: bool = False) -> float:
    """Damage per second that ONE monster of a pack of ``n_targets`` takes from the rotation result ``r`` while it is the one being fought (engine loop 37): an area row
    spreads its damage over the ``spells.options._hit_count`` targets it hits (its ``dps`` / hits), a single-target row (and any row that is not a known spell: procs,
    mantles) lands whole on it (``zones``, engine loop 39: a zone spell is an area row, it reaches the whole pack). Between ``dps / n_targets`` (every row an area spell) and ``dps`` (none)."""
    spl, _ = spells_mod.tables()
    R = spells_mod.rules()
    total = 0.0
    for p in r.get("per_spell") or ():
        nm = str(p.get("spell") or "").replace(" (SLA)", "")
        e = spl.get(nm)
        hits = float(spells_mod._hit_count(e, n_targets, R, p.get("cl"), zones=zones)) if e else 1.0
        total += float(p.get("dps") or 0.0) / max(hits, 1.0)
    return total


def _dot_life_s(r: dict, spells_mod, n_targets: int, dot_hp: float, zones: bool = False) -> float:
    """Seconds a monster lives after a damage-over-time spell lands on it, from the first pricing ``r`` of a call that kills ``dot_hp`` of HP (``n_targets`` monsters).
    One monster: ``dot_hp`` over the DPS (engine loop 35). A pack (engine loop 37, [M] 2026-12-14): the mean monster HP (``dot_hp / n_targets``) over what one monster
    takes (``_victim_rate``): a pack under an area rotation dies together (the life of loop 35, ``dot_hp`` over the DPS), a pack under single-target spells dies one
    monster after the other, so a DoT on one of them is not credited the whole pack's life. Never longer than the loop 35 life, never shorter than a ``n_targets``-th of it."""
    dps = max(float(r["dps"]), 1e-9)
    if n_targets <= 1:
        return dot_hp / dps
    rate = _victim_rate(r, spells_mod, n_targets, zones)
    return min(dot_hp / dps, (dot_hp / n_targets) / max(rate, 1e-9))


def _rotation_key(build, sheet, vals, fight_s, n_targets, sc, cls_levels, extra, sp_params, window) -> tuple | None:
    """Memo key of one ``spells.spell_rotation`` call (None: memo off or an unhashable argument)."""
    if not ROTATION_MEMO_ENABLED or _ROTATION_MEMO_STATE["depth"] <= 0:
        return None
    try:
        key = (id(build), _hashable({k: v for k, v in sheet.items() if k != "values"}) if isinstance(sheet, dict) else None, _hashable(vals),
               fight_s, int(n_targets), _hashable(sc), _hashable(cls_levels), _hashable(tuple(extra or ())), _hashable(sp_params), window)
        hash(key)
    except TypeError:
        return None
    return key


# --------------------------------------------------------------------------- sorts (modeles de base)
def spell_base(name: str, cl: int) -> tuple:
    """(degats moyens de dés par lancer, element par defaut, cout SP) d'un sort modele [M pre-81.4, MIT spellRules] a CL `cl`."""
    cl = int(cl)
    if name == "magic_missile":
        return min(5, 1 + cl // 2) * (1.5 + 3 + cl // 2), "Force", 2
    if name == "scorching_ray":
        return (1 if cl < 7 else 2 if cl < 11 else 3) * min(cl // 2, 10) * 9.5, "Fire", 3
    if name == "polar_ray":
        return min(cl, 25) * 13.5, "Cold", 9
    if name == "chain_lightning":
        return min(cl, 20) * 9.5, "Electric", 7        # [D] 7 SP : niveau 6 + 1
    return 250.0, "Force", 5                           # sort generique [D]


def _ki():
    """``ddoengine.ki``, imported on first use (it imports this package lazily, never at import time)."""
    from .. import ki
    return ki


class _KiSpells(Mapping):
    """nom -> (composantes ``parts(cl)`` = [(degats moyens, elements possibles)], cout ki, recharge s), read from ``ki.spell_table()`` (data/ki/ki.json).

    One ki model (engine loop 50): the dice, the per-spell maximum caster level (Ki Bolt 25, area spells 20), the cost and the cooldown are the ones of
    ``ddoengine.ki``; nothing is repeated here. Built on first use (``ki`` imports this package lazily, never at import time).
    """

    @staticmethod
    def _table() -> dict:
        return _ki().spell_table()

    def __getitem__(self, name):
        spec = self._table()[name]
        return (lambda cl, bonus=0.0, _n=name: _ki()._components(_n, cl, "text", bonus)), spec["ki_cost"], spec["cooldown_s"]

    def __iter__(self):
        return iter(self._table())

    def __len__(self):
        return len(self._table())


_KI_SPELLS = _KiSpells()


def spell_crit_expect(c: float, scd: float, form: str = "v2") -> float:
    """Esperance du multiplicateur de critique de sort. v2 : M = 2 + SCD/100, E = 1 + c(M-1) ; c en fraction."""
    c = _clamp(c, 0.0, 1.0)
    if form == "mit":
        return 1.0 + c * (scd / 100.0 + 2.0)
    if form == "wiki":
        return 1.0 + c
    if form == "a":
        return 1.0 + c * (scd / 100.0)
    return 1.0 + c * (1.0 + scd / 100.0)


def _caster_level(vals: dict, P: dict, cap: int) -> int:
    cl = vals.get("caster_level")
    cl = max((_f(x) for x in cl.values()), default=0.0) if isinstance(cl, dict) else _f(cl)
    return int(min(cap, cl if cl > 0 else P["caster_level_default"]))


def _sp_eff(vals: dict, element: str, P: dict, metas: tuple) -> float:
    sp = _by_element(vals.get("spell_power"), element)
    if not P["universal_in_elements"]:
        sp += _f(vals.get("universal_spell_power"))
    return sp + sum(P["metamagic_sp"][m] for m in metas)


#: Spell-power rows that never price a damage nuke when the rotation says "best": Positive and Repair only heal (and hurt undead /
#: constructs), Rust is the repair-line row of the same kind. A rotation that NAMES the element (or ``among=``) still gets it
#: [M, ddowiki Spell power: Positive heals the living, Repair heals constructs; review finding F1, 2026-11-06].
_HEAL_ONLY_SP = ("Positive", "Repair", "Rust")


def _best_element(vals: dict, P: dict, metas: tuple, form: str, among=None) -> str:
    """Element qui maximise (1+SP/100) x esperance de critique, parmi les elements qui font des degats (pas Positive / Repair / Rust).

    ``among`` (liste explicite de la rotation) n'est jamais filtree."""
    sp = vals.get("spell_power")
    if among:
        names = list(among)
    elif isinstance(sp, dict) and sp:
        names = [e for e in sp if e not in _HEAL_ONLY_SP] or list(sp)
    else:
        names = ["Force"]
    def score(e):
        e_crit = spell_crit_expect(_by_element(vals.get("spell_crit"), e) / 100, _by_element(vals.get("spell_crit_damage"), e), form)
        return (1 + _sp_eff(vals, e, P, metas) / 100) * e_crit
    return max(names, key=score)


def _spell_term(vals, rot, tgt, P, A, L) -> dict:
    """Rotation de sorts : DPS = sum(degats_i n_i)/T_cycle, T_cycle = max(sum temps de lancer, max cooldown_j/n_j), limite par les SP."""
    entries = rot.get("spells") or _DEFAULT_ROTATIONS["caster"]["spells"]
    total, cast_time, cd_bound, sp_cost, casts, e_list = 0.0, 0.0, 0.0, 0.0, 0.0, []
    rows: list = []      # structured per-spell results, exposed in details["spells"] (simparse reads them, not the notes)
    for ent in entries:
        metas = tuple(ent.get("metamagics", P["metamagics"]))
        n = _f(ent.get("count"), 1.0)
        quick = ent.get("quicken", P["quicken"])
        base, el_default, sp = spell_base(ent.get("spell", "generic"), _caster_level(vals, P, 25))
        if ent.get("base") is not None:
            base = _f(ent["base"])
        el = ent.get("element") or el_default
        if el == "best":
            el = _best_element(vals, P, metas, P["spell_crit_form"])
        e_crit = spell_crit_expect(_by_element(vals.get("spell_crit"), el) / 100, _by_element(vals.get("spell_crit_damage"), el), P["spell_crit_form"])
        dmg = base * (1 + _sp_eff(vals, el, P, metas) / 100) * e_crit * tgt["mrr_f"] * tgt["glob"]
        cast = _f(ent.get("cast_s"), P["cast_s"]) * (0.5 if quick else 1.0)
        total += dmg * n
        cast_time += cast * n
        cd_bound = max(cd_bound, _f(ent.get("cooldown_s")) / max(n, 1e-9))
        sp_cost += (_f(ent.get("sp"), sp) + sum(P["metamagic_cost"][m] for m in metas) + (10 if quick else 0)) * n
        casts += n
        e_list.append(f"{ent.get('spell', 'generic')}[{el}]")
        rows.append({"spell": ent.get("spell", "generic"), "element": el, "count": n, "damage": dmg})
    cycle = max(cast_time, cd_bound, 1e-9)
    dps = total / cycle
    duty = _sp_duty(vals, sp_cost / cycle, tgt, P, A)
    A.append("sorts : " + ", ".join(e_list) + f" ; cycle {cycle:.2f} s ; metamagies {', '.join(P['metamagics']) or 'aucune'} ; "
             "degats de base des sorts = modele MIT pre-81.4 [M], rotation par defaut [D]")
    L["spell_crit"] = PARAMS["spell_crit_form"][1]
    return {"dps": dps * duty, "per_hit": total / max(casts, 1e-9), "hits_per_s": casts / cycle, "duty": duty,
            "spells": rows, "cycle_s": cycle}


def _declared_stub(cls_levels: dict, level, feats=(), enhancements=()):
    """Minimal duck-typed build for spells.spell_rotation when a case declares stats only (class levels, level, owned feats/enhancements)."""
    from types import SimpleNamespace
    return SimpleNamespace(name="declared-stats", class_levels=dict(cls_levels or {}), level=int(level or 36),
                           feats=[{"name": f} for f in feats], enhancements=[{"item": e, "tree": None} for e in enhancements],
                           destinies=[], reaper=[])


def _scenario_window(sc) -> float | None:
    """``scenario["window_s"]`` (design 5.2: the spell window of the call) as a float, None when absent; handed to ``spells`` as the explicit window."""
    w = (sc or {}).get("window_s")
    try:
        return float(w) if w else None
    except (TypeError, ValueError):
        return None


def _declared_spell_inputs(engine: str, vals: dict, P: dict, A: list, cls_levels, extra, sp_params: dict) -> tuple:
    """No build: the declared class levels and owned feats of the engine (``_SPELLS_DECLARED``) become a stub build for spells.py.
    Returns ``(class levels, extra spells, stub)``; ``sp_params`` is completed in place."""
    d = _SPELLS_DECLARED.get(engine)
    if cls_levels is None and d:
        cls_levels = d[0]
    if extra is None and d:
        extra = d[1]
    feats, enh = (d[2], d[3]) if d else ((), ())
    if P["spells_declared_owned"] is not None:
        feats = P["spells_declared_owned"].get("feats", ())
        enh = P["spells_declared_owned"].get("enhancements", ())
    stub = _declared_stub(cls_levels, vals.get("level"), feats, enh)
    if feats:
        sp_params.setdefault("metamagics", ("Empower", "Maximize", "Intensify", "Quicken"))    # a stub's feat list must not restrict them
    A.append("spells.py [D] declared stats, no build: class levels " + ", ".join(f"{k} {v}" for k, v in (cls_levels or {}).items())
             + (f"; assumed owned: {', '.join(list(feats) + list(enh))}" if (feats or enh) else ""))
    if "Arcane Trickster" in (cls_levels or {}) and "magical_ambush" not in sp_params:
        sp_params["magical_ambush"] = True       # [E] ArcaneTrickster.class.xml feat; a declared ATr sheet carries its sneak dice
    return cls_levels, extra, stub


def _spells_pkg():
    """``ddoengine.spells``, imported on first use (the one late import of this module; ``ki.max_cl_bonus`` reaches the spells rule through it)."""
    from .. import spells as spells_mod
    return spells_mod


def _spells_rotation(build, sheet: dict, vals: dict, tgt: dict, P: dict, A: list, sc: dict, cls_levels, extra, sp_params: dict, stub, interval: bool = True, dot_hp: float = 0.0):
    """``spells.spell_rotation`` of the build (or stub), or None when spells.py is unavailable (the caller falls back to the legacy rotation).
    ``interval=False`` (engine loop 28, see ``NO_INTERVAL_KEY``) runs the rotation as a variant run (``interval=False, _fast=True``: the headline window only, no sensitivity interval and no burst / sustained summaries): the DPS, the per-spell rows and the SP use are those of the full call, ``windows`` is empty and ``interval`` None."""
    try:
        spells_mod = _spells_pkg()
        if P["spells_documented_rotation"] and "rotation" not in sp_params and stub is None and sp_params.get("known_spells") != "best_legal":
            bid = (getattr(build, "raw", None) or {}).get("id")
            doc = spells_mod.documented_rotation(str(bid)) if bid else None
            if doc:
                sp_params["rotation"] = doc["key"]
                A.append(f"spells.py [M] documented rotation '{doc['key']}' restricts the spell pool ({doc.get('source', '')[:90]})")
        window = _scenario_window(sc)

        def priced(spp: dict, full: bool = True) -> dict:
            full = full and interval              # full=False: the variant run of ``interval=False`` whatever the call asks (the first pricing of a DoT rotation, below)
            key = _rotation_key(build, sheet, vals, tgt["fight_s"], P["n_targets"], sc, cls_levels, extra, spp if full else dict(spp, **{NO_INTERVAL_KEY: True}), window)
            hit = _ROTATION_MEMO.get(key) if key is not None else None
            if hit is not None:
                return copy.deepcopy(hit[1])
            r = spells_mod.spell_rotation(build, dict(sheet, values=vals) if isinstance(sheet.get("values"), dict) else vals, tgt["fight_s"],
                                          int(P["n_targets"]), scenario=sc, class_levels=cls_levels, extra_owned=tuple(extra or ()),
                                          params=spp or None, window_s=window, **({} if full else {"interval": False, "_fast": True}))
            if key is not None:
                _ROTATION_MEMO[key] = (build, copy.deepcopy(r))       # the build reference keeps id(build) from being reused while the scope is open
            return r

        # engine loop 36: the first pricing of a DoT call only feeds the life of the second (its DPS and which spells it casts), which a variant run gives bit for bit (the
        # headline solve is the same, only the burst / sustained windows and the sensitivity interval are skipped); the full run is made only when no DoT is cast
        # (its headline solve is then a solver-memo hit). Exact reformulation, no model level (2026-12-14); checked by tests/engine/test_leveling_cpu36.py
        def run(spp: dict, zones: bool) -> dict:
            r = priced(spp, full=dot_hp <= 0)
            if dot_hp > 0 and interval and not _rotation_dots(r, spells_mod, zones):
                r = priced(spp)
            elif dot_hp > 0 and _rotation_dots(r, spells_mod, zones):
                # engine loop 35: the monsters of the call (``dot_hp`` of HP) live that HP over the DPS of this first pricing; a DoT ticks only that long. The second pricing is slower than the
                # first, so the life is a lower bound (never credits more DoT than the fixed point would)
                n_t = int(P["n_targets"])
                life = _dot_life_s(r, spells_mod, n_t, dot_hp, zones)
                r2 = priced(dict(spp, dot_life_s=life))
                if zones and not _rotation_dots(r, spells_mod, False, False) and not _rotation_dots(r2, spells_mod, True, False):
                    # engine loop 39: the zone only won in the uncapped first pricing and is out of the life-capped rotation: the call casts no zone, so it is priced as before the zones
                    # (without this the zone's trigger would also life-cap an unrelated spell such as Consume, which has no ``dot`` row, and move builds that cast no zone)
                    return run({k: v for k, v in spp.items() if k != "zone_pack"}, False)
                r = r2
                r["dot_life_s"] = life
                r.setdefault("assumptions", []).append({"level": "M", "text": f"damage over time credited for {life:.2f} s per cast (monster HP {dot_hp:.0f} over the first-pass DPS, one monster's share of it in a pack), not its full duration: PARAMS dot_life_s"})
            return r

        # engine loop 39: the zones of a pack call are priced as area DoTs, capped like them
        return run(sp_params, bool(sp_params.get("zone_pack")) and int(P["n_targets"]) > 1)
    except (ImportError, OSError, KeyError, ValueError) as exc:
        # engine loop 148: no stand-in figure for a failure of the spell model (the legacy single filler gave Warlocks with several targets a wrong DPS that looked real)
        raise SpellModelError(f"spells.py could not price this rotation ({type(exc).__name__}: {exc}).\n"
                              "Fix: correct the input named in the message; report a KeyError as an engine bug.") from exc


def _spells_module_result(r: dict, A: list, L: dict) -> dict:
    """Term dict (same keys as ``_spell_term`` plus ``spell_model``) of a spells.py rotation result."""
    for x in r["assumptions"]:
        A.append(f"spells.py [{x['level']}] {x['text']}")
    L["spell_crit"] = "D"
    L["spell_rotation"] = "D"
    rows = [{"spell": p["spell"], "element": None, "count": p["casts"], "damage": p["damage_per_cast"], "dps": p["dps"],
             "sp": p["sp_per_cast"], "metas": list(p["metas"]), "via": p["via"], "cl": p["cl"]} for p in r["per_spell"]]
    casts = sum(p["casts"] for p in r["per_spell"])
    return {"dps": r["dps"], "per_hit": r["dps"] * r["duration"] / max(casts, 1e-9), "hits_per_s": casts / r["duration"],
            "duty": 1.0, "spells": rows, "cycle_s": r["duration"], "spell_model": r}


class SpellModelError(ValueError):
    """The spell model failed on a build it should price. A ``ValueError``, so ``relative`` labels its result ``sheet (fallback: ...)``."""


def _spells_module_term(sheet, vals, rot, spec, engine, tgt, P, A, L, build, sc, rotation_given: bool):
    """Spell DPS from ddoengine/spells.py (None when the legacy path must be used). Returns the same keys as _spell_term plus
    ``spell_model`` (per-spell rows, SP use, assumptions) for simparse."""
    mode = P["spells_module"]
    # a ki engine with its build goes through spells/ too (since the engine fidelity wave it prices Ki Bolt, tree procs and mantles for a ki-caster);
    # ki.term stays the path of a sheet-only call and the fallback when spells/ finds no damage spell [2026-12-06]
    if mode is False or rotation_given or (spec["style"] == "ki" and build is None):
        return None
    cls_levels, extra = P["spells_class_levels"], P["spells_extra_owned"]
    sp_params = dict(P["spells_params"] or {})
    interval = not sp_params.pop(NO_INTERVAL_KEY, False)
    dot_hp = float(sp_params.pop(DOT_TRASH_HP_KEY, 0.0) or 0.0)
    if spec["style"] == "ki":
        # the damage model's Ki knob feeds the spells path's Ki budget unless spells_params already sets it (engine loop 117; defaults 5 and 100 are equal)
        for _k in ("ki_per_s", "ki_pool"):
            if _k in (P.get("ki") or {}):
                sp_params.setdefault(_k, P["ki"][_k])
    if (sc or {}).get("spell_rule") == "best_legal":   # one spell rule for every build of a ranking (spells.rotation._best_legal_rule) [D]
        sp_params.setdefault("known_spells", "best_legal")
    stub = None
    if build is None:
        if mode == "auto" and cls_levels is None:
            return None            # sheet-only call (score.py, relative(), gold validation): legacy rotation, numbers unchanged
        cls_levels, extra, stub = _declared_spell_inputs(engine, vals, P, A, cls_levels, extra, sp_params)
        build = stub
    r = _spells_rotation(build, sheet, vals, tgt, P, A, sc, cls_levels, extra, sp_params, stub, interval, dot_hp)
    if r is None:
        return None
    if r["dps"] <= 0:
        A.append("spells.py found no castable damage spell for this build/sheet: legacy single-filler rotation used")
        return None
    return _spells_module_result(r, A, L)


#: Default spell-casting class of the REFERENCE profile of each spell-style engine under ``spells_sheet_model`` (a synthetic profile has no class levels),
#: and the spell its default rotation casts (``_DEFAULT_ROTATIONS``: scorching_ray / polar_ray / magic_missile). Wizard owns all three, the healer
#: reference included (its default rotation is magic_missile) [D, 2026-11-07].
_SHEET_REF_CLASS = {"caster": "Wizard", "caster-cold": "Wizard", "dc-caster": "Wizard", "healer": "Wizard"}
_SHEET_REF_SPELL = {"scorching_ray": "Scorching Ray", "polar_ray": "Polar Ray", "magic_missile": "Magic Missile"}
_SHEET_MEMO: dict = {}
_SHEET_MEMO_MAX = 4096


def _sheet_expand(vals: dict, engine: str, P: dict) -> tuple:
    """(sheet values, class levels, metamagics, spell names) of a synthetic reference profile for the sheet spell model. The reference casts the spell of the
    engine's DEFAULT rotation (``ENGINES[engine]["rotation"]``, the same one the legacy model prices) with the metamagics ``P["metamagics"]`` (no Quicken
    unless ``P["quicken"]``), the declared Spell Power / crit / crit damage (one row) copied to every element as ``declared_sheet`` does, and the caster
    level of a level-36 character (class level 20 + Knowledge, ``spells.knowledge_bonus(36)``): the SAME formulas as the build side, so the ratio is
    "this sheet against the reference profile on its default rotation" and the unit of DPS_rel stays the one of the engine reference [D]."""
    from .. import spells as spells_mod
    cls = _SHEET_REF_CLASS.get(engine, "Wizard")
    v = dict(vals)
    for key in ("spell_power", "spell_crit", "spell_crit_damage"):
        t = vals.get(key)
        if isinstance(t, dict) and t:
            ref = next(iter(t.values()))
            v[key] = {e: ref for e in _SPELL_ELEMENTS}
    v["level"] = 36
    v["caster_level"] = {cls: 20 + spells_mod.knowledge_bonus(36)}
    rot = (ENGINES[engine].get("rotation") or {}).get("spells") or []
    names = tuple(sorted({_SHEET_REF_SPELL[r["spell"]] for r in rot if r.get("spell") in _SHEET_REF_SPELL}))
    mm = tuple(m.capitalize() for m in P["metamagics"]) + (("Quicken",) if P["quicken"] else ())
    return v, {cls: 20}, mm, names


def _hashable(x):
    """A memo-key form of a sheet value (dict / list / set become sorted tuples)."""
    t = type(x)
    if t is str or t is int or t is float or x is None or t is bool:      # a scalar is its own key (engine loop 43: most calls of a ~1.2 M per 1,300 relative)
        return x
    if isinstance(x, dict):
        return tuple(sorted((str(k), _hashable(v)) for k, v in x.items()))
    if isinstance(x, (list, tuple)):
        return tuple(_hashable(v) for v in x)
    if isinstance(x, (set, frozenset)):
        return tuple(sorted(str(v) for v in x))
    return x


def _sheet_memo_key(v: dict, classes: dict, mm: tuple, only: tuple, window, tgt: dict, P: dict, sp_params: dict, sc2: dict) -> tuple:
    """Memo key of ``_sheet_spell_term``: every number the sheet spell model reads (see the term for what it covers)."""
    vv = v if isinstance(v, dict) else {}
    key = (window, tuple(_hashable(vv.get(k)) for k in ("sp_max", "sp_cost_pct", "sp_cost_reduction", "sp_regen", "spell_cl", "spell_max_cl")),
           tuple(sorted(classes.items())), mm, only, round(tgt["fight_s"], 3), int(P["n_targets"]), _hashable(sp_params),
           tuple(sorted((v.get("caster_level") or {}).items())) if isinstance(v.get("caster_level"), dict) else v.get("caster_level"),
           v.get("level"), v.get("sp"), tuple(sorted((v.get("spell_power") or {}).items())), tuple(sorted((v.get("spell_crit") or {}).items())),
           tuple(sorted((v.get("spell_crit_damage") or {}).items())), round(tgt["mrr"], 3), round(tgt["prr"], 3), round(tgt["vuln"], 4), tgt["skull"], round(float(((sc2.get("target") or {}).get("fortification")) or 0.0), 3),
           (sc2.get("content") or "quests"), tuple(sorted(str(t) for t in ((sc2.get("target") or {}).get("enemy_types") or []))),
           # spell DC and the target's saves only matter together (spells.target_save_chance): both are part of the key so that the day a target carries `saves` no stale price is served
           tuple(sorted((v.get("spell_dc") or {}).items())) if isinstance(v.get("spell_dc"), dict) else v.get("spell_dc"),
           tuple(sorted(((sc2.get("target") or {}).get("saves") or {}).items())),
           # the DC is priced per spell level from spell_dc_total - spell_dc_top (spell_dc_total alone also holds the stat modifier, spell_dc only the bonus table)
           tuple(sorted((v.get("spell_dc_total") or {}).items())) if isinstance(v.get("spell_dc_total"), dict) else v.get("spell_dc_total"), v.get("spell_dc_top"),
           # the casting class of a spell prices its own DC (spells.target_save_chance, engine loop 129)
           repr(sorted((v.get("spell_dc_by_class") or {}).items())) if isinstance(v.get("spell_dc_by_class"), dict) else None)
    return key


def _sheet_inputs(sheet, vals: dict, engine: str, P: dict, synthetic: bool, spells_mod) -> tuple | None:
    """``(values, class levels, metamagics, only)`` priced by the sheet spell model, or None when it does not apply."""
    if synthetic:
        if P["spells_sheet_ref"] != "model":
            return None
        v, classes, mm, only = _sheet_expand(vals, engine, P)
    else:
        v, classes, mm, only = vals, spells_mod.sheet_class_levels(sheet), spells_mod.sheet_metamagics(sheet), ()
        if not classes:
            return None
    return v, classes, mm, only


def _sheet_rotation(sheet, v: dict, key: tuple, classes: dict, mm: tuple, only: tuple, window, tgt: dict, P: dict, sc2: dict, sp_params: dict,
                    spells_mod) -> dict:
    """``spells.sheet_rotation`` of the sheet, served from ``_SHEET_MEMO`` under ``key``."""
    try:
        hit = _SHEET_MEMO.get(key)
    except TypeError:                     # an unhashable value in spells_params: no memo
        key, hit = None, None
    if hit is None:
        r = spells_mod.sheet_rotation(dict(sheet, values=v) if isinstance(sheet, dict) and isinstance(sheet.get("values"), dict) else v, classes, metamagics=mm,
                                      duration=window or tgt["fight_s"], scenario=sc2, params=sp_params, n_targets=int(P["n_targets"]), only=only)
        hit = r
        if key is not None:
            if len(_SHEET_MEMO) >= _SHEET_MEMO_MAX:
                _SHEET_MEMO.clear()
            _SHEET_MEMO[key] = r
    return hit


def _sheet_model_note(A: list, L: dict, hit: dict, classes: dict, synthetic: bool) -> None:
    """Assumption line and evidence levels of a priced sheet spell model."""
    class_list = ", ".join(f"{c} {n}" for c, n in sorted(classes.items()))
    metamagics = ', '.join(hit['metamagics']) or 'none'
    reference = " (reference profile: declared Spell Power copied to every element, level-36 caster level)" if synthetic else ""
    binding = 'binding' if hit['sp']['limited'] else 'not binding'
    top = ", ".join(f"{n} {s:.0%}" for n, s in hit["top"][:3])
    A.append("sheet-only spell model (spells.sheet_rotation, fluid LP) [M]: class spells of " + class_list
             + f"; metamagics {metamagics}" + reference
             + (f"; rotation given: {', '.join(hit['rotation']['kept'])}" if hit.get("rotation") else "")
             + f"; SP {hit['sp']['pool']:.0f} over {hit['duration']:.0f} s ({binding}); top: "
             + top + "; cast time, cooldown guesses and the spell list ownership (no SLAs / Epic Strikes) are level D")
    L["spell_crit"] = PARAMS["spell_crit_form"][1]
    L["spell_rotation"] = "D"


def _sheet_spell_term(sheet, vals, tgt, P, A, L, engine, sc):
    """Sheet-only price of a spell-style caster: the class spell list of the sheet through ``spells.sheet_rotation`` (see its docstring), or None when the
    sheet model does not apply (parameter off, a build or an explicit rotation was given, no spell-casting class). Memoised on the numbers it reads."""
    mode = P["spells_sheet_model"]
    if mode is False:
        return None
    from .. import spells as spells_mod
    ctx = (sheet or {}).get("context") if isinstance(sheet, dict) else None
    if not ctx:
        return None                    # a flat values dict (no context): the legacy rotation, numbers unchanged
    synthetic = bool(ctx.get("synthetic"))
    inputs = _sheet_inputs(sheet, vals, engine, P, synthetic, spells_mod)
    if inputs is None:
        return None
    v, classes, mm, only = inputs
    sp_params = dict(P["spells_params"] or {})
    sp_params.pop(DOT_TRASH_HP_KEY, None)               # the sheet model is not a leveling monster: no DoT life (engine loop 35)
    if synthetic:
        # the reference profile is a fixed yardstick, 'one cast of its default spell per second': per-class compendium cooldowns
        # (2026-12-06, spells.compendium_cooldown) are not applied to it, so dps_rel only moves with the build's own figure [D]
        sp_params.setdefault("ignore_compendium_cooldowns", True)
    sp_params.setdefault("spell_crit_form", P["spell_crit_form"])
    sp_params.setdefault("sp_regen_per_s", P["sp_regen_per_s"])
    sc2 = dict(sc or {})
    window = _scenario_window(sc2)
    key = _sheet_memo_key(v, classes, mm, only, window, tgt, P, sp_params, sc2)
    hit = _sheet_rotation(sheet, v, key, classes, mm, only, window, tgt, P, sc2, sp_params, spells_mod)
    if hit["dps"] <= 0:
        return None
    _sheet_model_note(A, L, hit, classes, synthetic)
    # rows in the shape simparse reads for a sheet-only spell term (damage x count / cycle = the DPS of the row), top five spells only
    rows = [{"spell": n, "element": None, "count": 1.0, "damage": s * hit["dps"] * hit["duration"], "share": s} for n, s in hit["top"]]
    return {"dps": hit["dps"], "per_hit": hit["dps"], "hits_per_s": 1.0, "duty": 1.0, "spells": rows, "cycle_s": hit["duration"], "sheet_model": hit}


def _sp_duty(vals: dict, sp_per_s: float, tgt: dict, P: dict, A: list) -> float:
    """Part du combat soutenable avec la reserve de SP : min(1, (pool + regen x T) / (SP/s x T))."""
    pool = vals.get("sp")
    pool = _f(pool) if pool is not None else P["sp_pool_default"]
    if pool is None or sp_per_s <= 0:
        return 1.0
    duty = _clamp((pool + P["sp_regen_per_s"] * tgt["fight_s"]) / (sp_per_s * tgt["fight_s"]), 0.0, 1.0)
    if duty < 1.0:
        A.append(f"limite par les SP : {sp_per_s:.0f} SP/s sur {tgt['fight_s']:.0f} s pour une reserve de {pool:.0f} -> {duty:.0%} du DPS de cycle")
    return duty


def _eb_term(vals, rot, tgt, P, A, L) -> dict:
    """Eldritch Blast : [nd8 x 4,5 x (1 + form%/100 x SP_Force/100) + n_d6 x 3,5 x (1 + SP_pacte/100)] x E_crit, x tirs/min."""
    eb = dict(P["eb"], **(rot.get("eb") or {}))
    ov = vals.get("eb_dice_override")           # declared dice (declared_sheet), absent on a build sheet
    if isinstance(ov, dict) and not (rot.get("eb") or {}).get("d8"):
        eb["d8"], eb["pact_d6"] = ov.get("d8", eb["d8"]), ov.get("d6", eb["pact_d6"])
    if vals.get("eb_shots_per_s_override") and not (rot.get("eb") or {}).get("apm"):
        eb["apm"] = 60.0 * _f(vals["eb_shots_per_s_override"])
    el, pel = eb["element"], eb["pact_element"]
    blast = eb["d8"] * 4.5 * (1 + eb["form_pct"] / 100 * _sp_eff(vals, el, P, ()) / 100)
    pact = eb["pact_d6"] * 3.5 * (1 + _sp_eff(vals, pel, P, ()) / 100)
    e_crit = spell_crit_expect(_by_element(vals.get("spell_crit"), el) / 100, _by_element(vals.get("spell_crit_damage"), el), P["spell_crit_form"])
    per = (blast + pact) * e_crit * tgt["mrr_f"] * tgt["glob"]
    A.append(f"Eldritch Blast : {eb['d8']}d8 + {eb['pact_d6']}d6 pacte, forme {eb['form_pct']:.0f} % du SP Force, {eb['apm']:.0f} tirs/min "
             "(des, scaling et cadence = parametres D ; non affecte par metamagies ni caster level)")
    return {"dps": per * eb["apm"] / 60.0, "per_hit": per, "hits_per_s": eb["apm"] / 60.0, "duty": 1.0}


def _ki_term(vals, rot, tgt, P, A, L) -> dict:
    """Sorts ki : degats de des x (1 + SP/100 + 1,5 MP/100) [somme, D] ou produit ; DPS limite par la production de ki."""
    cfg = dict(P["ki"])
    names = rot.get("ki") or _DEFAULT_ROTATIONS["ki-caster"]["ki"]
    if isinstance(names, dict):
        cfg.update(names.get("params", {}))
        names = names.get("spells") or _DEFAULT_ROTATIONS["ki-caster"]["ki"]
    ki = _ki()
    cl = _caster_level(vals, P, ki._cl_ceiling())          # each spell then applies its own maximum caster level (ki._components)
    mp = _f(vals.get("melee_power"))
    options = []
    for nm in names:
        parts, cost, rech = _KI_SPELLS[nm]
        dmg = 0.0
        for avg, els in parts(cl, ki.max_cl_bonus(vals, nm)):
            el = max(els, key=lambda e: _by_element(vals.get("spell_power"), e))
            sp = _sp_eff(vals, el, P, ())
            c = _by_element(vals.get("spell_crit"), el)
            ec = spell_crit_expect(c / 100, _by_element(vals.get("spell_crit_damage"), el), P["spell_crit_form"])
            scale = (1 + cfg["sp_pct"] / 100 * sp / 100 + cfg["mp_pct"] / 100 * mp / 100) if cfg["combine"] == "sum" \
                else (1 + cfg["sp_pct"] / 100 * sp / 100) * (1 + cfg["mp_pct"] / 100 * mp / 100)
            dmg += avg * scale * ec
        options.append((dmg * tgt["mrr_f"] * tgt["glob"], cost, rech, nm))
    budget, dps, casts_s = cfg["ki_per_s"], 0.0, 0.0
    for dmg, cost, rech, nm in sorted(options, key=lambda o: -(o[0] / o[1] if o[1] else float("inf"))):
        rate = 1.0 / rech
        if cost > 0:
            rate = min(rate, budget / cost)
            budget -= rate * cost
        dps += rate * dmg
        casts_s += rate
    A.append(f"ki : {', '.join(names)} ; production de ki {cfg['ki_per_s']:.1f}/s [D] ; combinaison '{cfg['combine']}' de {cfg['mp_pct']:g} % MP et {cfg['sp_pct']:g} % SP "
             "[C, U82.2] ; metamagies de degats non applicables")
    return {"dps": dps, "per_hit": dps / max(casts_s, 1e-9), "hits_per_s": casts_s, "duty": 1.0}
