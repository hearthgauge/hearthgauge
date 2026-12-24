"""Character sheets and the legality gate: the gear and scenario caches, ``compute_sheet``, role metrics, the robust EHP grid, the
legality gate (``legal.check`` or the stand-in) and the item requirement checks (race, construct, feats).
Depends on ``base`` and the engine modules (late imports).
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
from collections import OrderedDict

from .base import EHP_BYPASS, EHP_PHI, STAT_KEYS, _legal_module


# --------------------------------------------------------------------------- sheets, gear cache, EHP
_GEAR_CACHE: OrderedDict = OrderedDict()
_GEAR_CACHE_MAX = 96
_SC_CACHE: dict = {}
_SURV_P: dict = {}


def get_scenario(name: str, **overrides) -> dict:
    """A private copy of a normed scenario (cached by name and overrides)."""
    from .. import scenario
    key = (name, json.dumps(overrides, sort_keys=True, default=str))
    if key not in _SC_CACHE:
        _SC_CACHE[key] = scenario.get(name, **overrides)
    return copy.deepcopy(_SC_CACHE[key])


def _gear_result(build, sc, data, merged_items=False):
    """Resolved GearResult of the build's gear text, cached by text hash (what stats.py would resolve itself), or ``None``."""
    from .. import gear
    text = getattr(build, "gear_text", None)
    raw = getattr(build, "raw", None) or {}
    if not text or (raw.get("embedded_items") and not merged_items):
        return None
    gs = sc.get("gear_set")
    if gs is None and not raw.get("gear_set") and not merged_items:
        gs = "auto"
    if merged_items:        # ``data`` carries the embedded items: resolved on the spot, never stored in the shared cache (stats.sources does the same)
        entries = gear.parse(text)
        return gear.resolve(entries, int(build.level or 36), data, gear_set=gs, rare=sc.get("rare", False), guess=sc.get("gear_guess")) if entries else None
    key = (hashlib.sha1(text.encode()).hexdigest(), int(build.level or 36), str(gs), bool(sc.get("rare", False)), str(sc.get("gear_guess")))
    hit = _GEAR_CACHE.get(key)
    if hit is not None:
        _GEAR_CACHE.move_to_end(key)
        return hit
    entries = gear.parse(text)
    if not entries:
        return None
    res = gear.resolve_shared(text, entries, int(build.level or 36), data, gear_set=gs, rare=sc.get("rare", False), guess=sc.get("gear_guess"))
    _GEAR_CACHE[key] = res
    while len(_GEAR_CACHE) > _GEAR_CACHE_MAX:
        _GEAR_CACHE.popitem(last=False)
    return res


def _gear_with_embedded(build, sc, data):
    """``(GearResult or None, data)`` of the worn gear for the requirement and content gates. A build with ``embedded_items`` (a .DDOBuild import)
    is resolved on a copy of ``data`` whose items are merged with the embedded copies, as ``stats.sources`` does (engine loop 117); other builds
    take the cached ``_gear_result`` unchanged."""
    emb = (getattr(build, "raw", None) or {}).get("embedded_items") or {}
    if not emb or not getattr(build, "gear_text", None):
        return _gear_result(build, sc, data), data
    merged = copy.copy(data)
    merged.items = {**(getattr(data, "items", None) or {}), **emb}
    return _gear_result(build, sc, merged, merged_items=True), merged


def compute_sheet(build, sc, data=None):
    """StatSheet with the per-process GearResult cache (identical to ``score.compute_sheet``; checked by a test)."""
    from .. import cache, score, stats
    raw = getattr(build, "raw", None) or {}
    if raw.get("embedded_items"):
        return score.compute_sheet(build, sc)
    data = data or cache.load()
    return stats.compute(build, sc, gear=_gear_result(build, sc, data))


def _slim(build):
    """Copy of the build without the page metadata that no evaluation reads (keeps skills grid, skill tomes, spell list and rotation text, gear set, embedded items, id)."""
    raw = getattr(build, "raw", None) or {}
    keep = {k: raw[k] for k in ("skills_grid", "skill_tomes", "spells_text", "rotation_text", "embedded_items", "gear_set", "id") if k in raw}
    return dataclasses.replace(build, raw=keep, warnings=[], stances=[])


def _canonical(build, intent):
    out = _slim(build)
    return dataclasses.replace(out, level=intent.level)


def role_of(engine: str) -> str:
    """Survival role of an engine (score.ROLE_OF_ENGINE)."""
    from .. import score
    return score.ROLE_OF_ENGINE.get(engine, "melee")


def _surv_params(role: str) -> dict:
    from .. import survival
    if role not in _SURV_P:
        _SURV_P[role] = survival.resolve_params({"role": role})
    return _SURV_P[role]


def robust_ehp(sheet: dict, role: str) -> tuple[dict, dict]:
    """(minimum EHP per skull over the (phi, bypass) grid, grid {"phi|bypass": {skull: ehp}}) [phi: C, bypass: D].

    Skulls 1..10 come from ``survival.ehp_tables``; skull 0 (Reaper off, the questionnaire's "Elite (without Reaper)") is priced here with the same
    mitigation parts and ``reaper.dmg_taken(0) = 1`` (no Reaper bypass), because the survival tables deliberately hold skulls 1..10 only."""
    from .. import reaper, survival
    p = _surv_params(role)
    inp = survival.read_inputs(sheet, p)
    grid: dict = {}
    best: dict = {}
    hp_tot = inp["hp"] + inp["temp_hp"]
    for phi in EHP_PHI:
        for byp in EHP_BYPASS:
            pb = dict(p, bypass_mob=byp)
            mix, _, _ = survival.ehp_tables(inp, pb, phi)
            row = {0: hp_tot / (reaper.dmg_taken(0) * survival._mit_dict(survival._mit_parts(inp, 0, pb), phi)["mix"])}
            row.update({int(s): float(v) for s, v in mix.items()})
            grid[f"{phi:g}|{byp:g}"] = {s: float(v) for s, v in row.items()}
            for s, v in row.items():
                best[s] = min(best.get(s, float("inf")), float(v))
    return best, grid


def role_sheet(build, sc: dict, engine: str, data=None, sheet=None) -> tuple:
    """``(sheet, scenario, note)`` of a build priced as its role plays it: a tank engine gets its own Defensive Combat Stance (Sacred / Stalwart Defense: +10 PRR/MRR,
    +150 % threat, E) and the scenario's ``battle_guard_stacks`` (D 3, range 0..5) instead of the stance-less sheet. Other roles are returned unchanged.

    The resolution is that of ``simparse._resolve_role_stance`` (replicated here, not imported: a late import would grow the import-graph ratchet): ``defensive_stance`` becomes True when the build owns a stance.
    ``note`` is None when nothing applies (not a tank, no stance owned, or the scenario already says True / False). Evidence: stance numbers E, role and stacks D."""
    if role_of(engine) != "tank" or sc.get("defensive_stance") not in (None, "auto"):
        return (sheet if sheet is not None else compute_sheet(build, sc, data)), sc, None
    if sc.get("defensive_stance") is None or sc.get("battle_guard_stacks") is None:      # P_dummy and the other clean-room profiles carry neither key
        sc = dict(sc, defensive_stance="auto", battle_guard_stacks=ROLE_METRIC_PARAMS["battle_guard_stacks"][0] if sc.get("battle_guard_stacks") is None
                  else sc["battle_guard_stacks"])
        sheet = None
    sheet = sheet if sheet is not None else compute_sheet(build, sc, data)
    # replicates simparse._resolve_role_stance (importing simparse here would add a late import edge to the import-graph ratchet): the role is the tank,
    # so an unresolved "auto" becomes True and the sheet is recomputed; the note has the same keys
    if "defensive_stance_unresolved" not in ((sheet.get("values") or {}).get("assumed") or []):
        return sheet, sc, None
    sc2 = dict(sc, defensive_stance=True)
    sheet2 = compute_sheet(build, sc2, data)
    on = [a for a in (sheet2.get("values") or {}).get("assumed") or [] if str(a).startswith("defensive_stance=")]
    return sheet2, sc2, {"applied": bool(on), "engine": engine, "stance": on[0].split("=", 1)[1] if on else None,
                         "battle_guard_stacks": sc2.get("battle_guard_stacks"), "level": "E stance numbers, D role and Battle Guard stacks"}


#: Parameters of :func:`role_metrics`: (value, evidence letter, source).
ROLE_METRIC_PARAMS = {
    "battle_guard_stacks": (3, "D", "steady-state Battle Guard stacks of a tank whose scenario sets none (same value as scenario P_played: Shield Attack every 6 s gives 1-2 stacks "
                                    "that last 12 s, UnyieldingSentinel / Vanguard XML; range 0..5), 2026-12-06"),
    "skull": (6, "D", "Reaper skull at which tanks and healers are compared: the same R6 as the 'Reaper 6' column of tools/rank_builds.py; the figures are "
                      "ranks inside a role, so the skull only has to be the same for every build"),
    "heal_tree_slas": (False, "D", "price the owned tree heal SLAs (Radiant Servant, Exalted Angel) in the healer figure: off by default, switched by the scenario key heal_tree_slas, 2026-12-08"),
    "ehp_cap": (1.0e9, "D", "EHP reported for a sheet that mitigates every hit (survival raises ZeroDivisionError; gearopt.EHP_CAP plays the same role)"),
}


def role_metrics(sheet: dict, sc: dict, engine: str, skull: int | None = None, class_levels: dict | None = None, build=None) -> dict:
    """Role figures on which tanks and healers are ranked, instead of the DPS-derived skull (RK-4): ``ehp`` (robust EHP at ``skull``: the minimum
    over the (phi, bypass) grid of ``robust_ehp``), ``ehp_time`` (``survival.ehp_report`` at the scenario, the figure the gear optimiser maximises
    for a tank), ``heal_hps`` (``sustain.heal_output``, HP per second delivered by cure spells) and ``threat`` (sheet melee threat). The primary
    metric of a role is ``criteria.primary_metric``. ``class_levels`` ({class: levels} of the build) makes the heal figure the best cure line the build
    really has (its own class and class level; 0 when none of its classes casts cures); without it the Cleric line at character level is assumed
    (``sustain`` default, D). Evidence D (role objectives are design choices, EHP phi is C, bypass D); every figure is only comparable between builds
    priced on the same gear source. With ``build`` a tank is priced with its Defensive Combat Stance and Battle Guard stacks (``role_sheet``; ``stance`` in the
    result says what was applied); without it a sheet that still has ``defensive_stance_unresolved`` is flagged ``stance_unresolved`` instead."""
    from .. import survival, sustain
    stance = None
    if build is not None:
        sheet, sc, stance = role_sheet(build, sc, engine, sheet=sheet)
    skull = int(ROLE_METRIC_PARAMS["skull"][0] if skull is None else skull)
    role = role_of(engine)
    robust, _ = robust_ehp(sheet, role)
    cap = ROLE_METRIC_PARAMS["ehp_cap"][0]
    try:
        ehp_time = float(survival.ehp_report(sheet, sc, skull=skull)["ehp_time"] or 0.0)
    except ZeroDivisionError:
        ehp_time = cap
    heal, heal_class = 0.0, None
    # opt-in (scenario key heal_tree_slas, D, default off): the owned tree heal SLAs join the heal mix; the class-list figure stays under heal_hps_class_list
    tree_on = bool(sc.get("heal_tree_slas", ROLE_METRIC_PARAMS["heal_tree_slas"][0])) and build is not None
    hp = {"heal_tree_slas": 1.0} if tree_on else None
    owned = sustain.owned_enh(build) if tree_on else None
    tree_best = None
    try:
        if class_levels:
            for cls, lv in class_levels.items():
                r = sustain.heal_output(sheet, dict(sc, engine="healer"), heal_class=cls, class_level=float(lv), params=hp, owned=owned)
                h = float(r["hps"] or 0.0)
                if h > heal:
                    heal, heal_class, tree_best = h, cls, r
        else:
            r = sustain.heal_output(sheet, dict(sc, engine="healer"), params=hp, owned=owned)
            heal, heal_class, tree_best = float(r["hps"] or 0.0), "Cleric (assumed)", r
    except (KeyError, ValueError):
        heal = 0.0
    th = (sheet.get("values") or {}).get("threat")
    extra = {}
    if tree_on:
        ti = (tree_best or {}).get("tree_heals")
        extra = {"heal_hps_class_list": float(ti["hps_class_list"]) if ti else heal, "heal_tree": ti}
    return {**extra, "skull": skull, "ehp": float(robust.get(skull, 0.0)), "ehp_time": min(ehp_time, cap), "heal_hps": heal, "heal_class": heal_class,
            "threat": float(th.get("melee", 0.0) if isinstance(th, dict) else (th or 0.0)), "evidence": "D", "stance": stance,
            "stance_unresolved": bool("defensive_stance_unresolved" in ((sheet.get("values") or {}).get("assumed") or []) and role == "tank")}


def _spell_power_max(values: dict) -> float:
    from .. import damage
    try:
        return float(damage._damage_spell_power(values))
    except Exception:       # noqa: BLE001 - defensive: an odd sheet must not break the stat guard
        sp = values.get("spell_power")
        return max((float(x) for x in sp.values()), default=0.0) if isinstance(sp, dict) else float(sp or 0.0)


def _stat_values(sheet: dict) -> dict:
    v = sheet["values"]
    out = {}
    for k in STAT_KEYS:
        if k == "spell_power":
            out[k] = _spell_power_max(v)
        else:
            x = v.get(k)
            out[k] = float(x) if isinstance(x, (int, float)) else 0.0
    return out


def _components(build) -> dict:
    """Sets of components used by the novelty fraction (feat / enhancement item / destiny item / gear item / class split)."""
    from .. import gear
    items = []
    try:
        items = sorted({e["item"] for e in gear.parse(build.gear_text or "") if e.get("item")})
    except Exception:       # noqa: BLE001 - an unparsable gear text only leaves the gear items out of the novelty sets
        pass
    split = "/".join(f"{k}:{v}" for k, v in sorted((build.class_levels or {}).items()))
    return {"feats": sorted({str(f.get("name")) for f in build.feats or []}),
            "enh": sorted({f"{e.get('tree')}|{e.get('item')}" for e in build.enhancements or []}),
            "dest": sorted({f"{e.get('tree')}|{e.get('item')}" for e in build.destinies or []}),
            "gear": items, "split": [split]}




# --------------------------------------------------------------------------- legality gate
def _ap_of(entry: dict) -> int:
    ap = entry.get("ap")
    if isinstance(ap, (int, float)):
        return int(ap)
    costs = entry.get("costs") or [1]
    return sum(costs[min(i, len(costs) - 1)] for i in range(int(entry.get("ranks") or 0)))


def _standin_legal(build, data) -> dict:
    """Small legality check used when ``ddoengine/legal.py`` is absent (or LEGAL_BACKEND forces it).

    Rules (evidence M, design section 3.3, permissive for undeclared inputs like legal's ``audit`` mode): at most 20 heroic
    levels in at most 3 known classes, no archetype next to its base class, point-buy cost within the pool, heroic AP
    ``class + max(0, universal - U) + max(0, racial - R) <= 80`` and destiny points <= 76 + bonus. It does NOT check feats,
    prerequisites, trees, ranks or gear: it exists so that this module is testable alone, not to replace legal.py.
    """
    from .. import buildmodel as bm
    errors: list[str] = []
    warnings: list[str] = []
    over = 0.0
    cl = {k: int(v) for k, v in (build.class_levels or {}).items()}
    total = sum(cl.values())
    if total > 20:
        errors.append(f"[class.levels_total] {total} heroic levels (max 20)")
        over += min(1.0, (total - 20) / 20.0)
    if len(cl) > 3:
        errors.append(f"[class.max3] {len(cl)} classes (max 3)")
        over += 1.0
    for c in cl:
        info = data.classes.get(c)
        if info is None:
            errors.append(f"[class.unknown] {c}")
        elif info.get("base_class") and info["base_class"] in cl:
            errors.append(f"[class.archetype_with_base] {c} with {info['base_class']}")
    if build.base_stats:
        cost = sum(bm.POINT_COST.get(int(v), 99) for v in build.base_stats.values())
        pool = int(build.point_buy or 36)
        if cost > pool:
            errors.append(f"[stats.point_buy] {cost} points spent for a pool of {pool}")
            over += min(1.0, (cost - pool) / max(pool, 1))
    spent = {"class": 0, "universal": 0, "racial": 0}
    for e in build.enhancements or []:
        kind = (data.trees.get(e.get("tree")) or {}).get("kind")
        if kind in spent:
            spent[kind] += _ap_of(e)
    tomes = build.tomes or {}
    racial = bm.racial_ap_total(build) + (0 if "racial_ap" in tomes or "racial_ap_total" in tomes else bm.MAX_RACIAL_TOME_AP)
    universal = min(int(tomes.get("universal_ap", bm.MAX_UNIVERSAL_AP)), bm.MAX_UNIVERSAL_AP)
    need = spent["class"] + max(0, spent["universal"] - universal) + max(0, spent["racial"] - racial)
    if need > bm.HEROIC_AP:
        errors.append(f"[ap.budget] {need} heroic AP needed for {bm.HEROIC_AP} available "
                      f"(class {spent['class']}, universal {spent['universal']}/{universal}, racial {spent['racial']}/{racial})")
        over += min(1.0, (need - bm.HEROIC_AP) / bm.HEROIC_AP)
    dp_spent = sum(_ap_of(e) for e in build.destinies or [])
    bonus = min(int(tomes.get("destiny_points", 15)), 15)
    if dp_spent > bm.DESTINY_DP_BASE + bonus:
        errors.append(f"[dp.budget] {dp_spent} destiny points for {bm.DESTINY_DP_BASE + bonus} available")
        over += min(1.0, (dp_spent - bm.DESTINY_DP_BASE - bonus) / (bm.DESTINY_DP_BASE + bonus))
    if not build.destinies:
        warnings.append("[tree.destiny_none] no destiny tree")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "violation": float(len(errors)) + over,
            "backend": "standin"}


def _legal_gate(build, access, data) -> dict:
    """{"ok","errors","warnings","violation","backend"} from ``legal.check(..., detail="fast")`` or the stand-in."""
    legal = _legal_module()
    if legal is None:
        return _standin_legal(build, data)
    try:
        rep = legal.check(build, data, access, detail="fast")
    except Exception as exc:        # noqa: BLE001 - an illegal-by-crash build must not be scored, and the crash is reported
        return {"ok": False, "errors": [f"[legal.crash] {type(exc).__name__}: {exc}"], "warnings": [], "violation": 1.0,
                "backend": "legal"}
    over = 0.0
    bud = rep.get("budgets") or {}
    if not rep.get("ok"):
        # budget overshoot only (universal / racial AP beyond their tomes are paid from the heroic pool, so only that pool is read)
        try:
            d = (bud.get("ap") or {}).get("heroic") or {}
            if d.get("avail") is not None and d.get("spent", 0) > d["avail"]:
                over += min(1.0, (d["spent"] - d["avail"]) / max(d["avail"], 1))
            elif d.get("avail") is None and ((bud.get("ap") or {}).get("free") or 0) < 0:
                over += min(1.0, -bud["ap"]["free"] / 80.0)      # no heroic pool reported: ``free`` is the same overshoot, counted once
            d = bud.get("dp") or {}
            if d.get("avail") is not None and d.get("spent", 0) > d["avail"]:
                over += min(1.0, (d["spent"] - d["avail"]) / max(d["avail"], 1))
            d = bud.get("point_buy") or {}
            if d.get("pool") is not None and d.get("spent", 0) > d["pool"]:
                over += min(1.0, (d["spent"] - d["pool"]) / max(d["pool"], 1))
        except (TypeError, AttributeError, KeyError):
            pass
    errors = list(rep.get("errors") or [])
    return {"ok": bool(rep.get("ok")), "errors": errors, "warnings": list(rep.get("warnings") or []),
            "violation": float(len(errors)) + over, "backend": "legal"}


# --------------------------------------------------------------------------- item requirements (review F3)
def _race_is_construct(race, data) -> bool:
    info = (getattr(data, "races", None) or {}).get(race) or {}
    if info.get("is_construct") is not None:
        return bool(info["is_construct"])
    return race in ("Warforged", "Bladeforged")            # [D] fallback when the race record has no flag, as effects._is_construct


def item_requirements_unmet(item: dict | None, race: str | None, feats: dict | None, data) -> list:
    """Texts of the unmet ``requirements`` of an item definition for a race and an owned-feat multiset (empty list = wearable).

    The item requirement types in the cache are ``Race``, ``RaceConstruct`` (a construct race), ``NotConstruct`` and
    ``FeatAnySource`` (E, 8887 items); ``all`` must hold, every ``one_of`` group needs one member, no member of a ``none_of``
    group may hold. ``race=None`` leaves the race-type requirements unevaluated; ``feats=None`` leaves ``FeatAnySource``
    unevaluated (the caller does not know the feats). An unknown requirement type is not evaluated (permissive).
    """
    req = (item or {}).get("requirements")
    if not req:
        return []

    def holds(q: dict):
        t, names = q.get("type"), list(q.get("item") or [])
        if t == "Race":
            return None if race is None else race in names
        if t == "RaceConstruct":
            return None if race is None else _race_is_construct(race, data)
        if t == "NotConstruct":
            return None if race is None else not _race_is_construct(race, data)
        if t == "FeatAnySource":
            return None if feats is None else any(feats.get(n, 0) >= (q.get("value") or 1) for n in names)
        return None

    def text(q: dict) -> str:
        names = ", ".join(q.get("item") or []) or "-"
        return f"{q.get('type')} {names}"

    out = []
    for q in req.get("all") or []:
        if holds(q) is False:
            out.append(text(q))
    for group in req.get("one_of") or []:
        verdicts = [holds(q) for q in group]
        if group and None not in verdicts and not any(verdicts):
            out.append("one of: " + "; ".join(text(q) for q in group))
    for group in req.get("none_of") or []:
        hit = [q for q in group if holds(q) is True]
        if hit:
            out.append("none of: " + "; ".join(text(q) for q in hit))
    return out


def _owned_feats(build, data) -> dict | None:
    """Feat multiset of a build for ``FeatAnySource`` checks: declared picks plus what legal grants (race, class, enhancements); ``None`` when unknown."""
    legal = _legal_module()
    if legal is None or not hasattr(legal, "granted_feats"):
        return None
    try:
        owned = dict(legal.granted_feats(build, int(build.level or 36), data))
    except Exception:           # noqa: BLE001 - unknown feats leave FeatAnySource unevaluated rather than rejecting a legal build
        return None
    for f in build.feats or []:
        name = f.get("name")
        owned[name] = owned.get(name, 0) + 1
    return owned


def _needs_feats(item: dict | None) -> bool:
    """Does an item definition carry a ``FeatAnySource`` requirement (the only one :func:`item_requirements_unmet` judges against the owned feats)?"""
    req = (item or {}).get("requirements")
    if not req:
        return False
    groups = [req.get("all") or []] + list(req.get("one_of") or []) + list(req.get("none_of") or [])
    return any(q.get("type") == "FeatAnySource" for g in groups for q in g)


def gear_requirement_errors(build, sc, data) -> list:
    """``[item.req]`` errors for the worn items whose race / construct / feat requirements the build fails (review F3).

    ``legal.check_gear`` does not read item requirements, and the gear pools mix items worn by every race, so this is the
    backstop on the single path every candidate takes: a Docent on a Gnome or a construct-only armor on a Dwarf makes the
    build illegal, never scored. All 107 KB builds pass it (surveyed 2026-11-06, 66 requirement-bearing items worn).
    """
    gr, data = _gear_with_embedded(build, sc, data)
    if gr is None:
        return []
    items = getattr(data, "items", {}) or {}
    rows = [(slot, rec, rec.get("data") or items.get(rec.get("item"))) for slot, rec in sorted(gr.slots.items())]
    feats = _owned_feats(build, data) if any(_needs_feats(d) for _s, _r, d in rows) else None      # engine loop 51: the owned feats are read by FeatAnySource only
    errors = []
    for slot, rec, idef in rows:
        miss = item_requirements_unmet(idef, build.race, feats, data)
        if miss:
            errors.append(f"[item.req] {rec.get('item')} ({slot}) cannot be worn by a {build.race}: " + "; ".join(miss))
    return errors
