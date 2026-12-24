"""The KB envelope (per-engine maxima, medians, percentiles of the published builds) and the KB pool conformed to a run (baselines).
Depends on ``identity``, ``sheets``, ``intent_model`` and ``base``.
"""
from __future__ import annotations

import copy
import json
import os
import statistics
import time

from . import identity as _identity
from . import sheets as _sheets
from .base import CACHE_DIR, D_POLICIES, ENVELOPE_PATH, ENVELOPE_VERSION, KAPPA_D, KB_MIN_POOL, STAT_KEYS, W_D, _pct, tier2_params
from .sheets import _components, _stat_values, get_scenario, robust_ehp, role_of
from .intent_model import _intent
from .identity import _access_key, _engine_key, _kb_key


# --------------------------------------------------------------------------- KB envelope



def _envelope_key() -> str:
    """Envelope cache key: engine key (engine files, data files) + the KB listing hash + the envelope structure version."""
    return f"{_engine_key()}-{_kb_key()}-{ENVELOPE_VERSION}"


_ENV_MEM: dict = {"doc": None, "key": None}


def _load_env(force: bool = False) -> dict:
    """The envelope document (in-process copy, re-read when the key changed); empty and keyed when stale or absent."""
    key = _envelope_key()
    doc = _ENV_MEM["doc"]
    if doc is not None and _ENV_MEM["key"] == key and not force:
        return doc
    doc = None
    if not force and ENVELOPE_PATH.exists():
        try:
            d = json.loads(ENVELOPE_PATH.read_text(encoding="utf-8"))
            if d.get("key") == key:
                doc = d
        except (OSError, ValueError):
            doc = None
    if doc is None:
        doc = {"key": key, "scenarios": {}, "full": {}}
    _ENV_MEM.update(doc=doc, key=key)
    return doc


def _as_stored(obj):
    """``obj`` as the file keeps it (sorted keys, tuples as lists, floats exact): a cold run then reads the same document as a warm one (engine loop 46)."""
    return json.loads(json.dumps(obj, sort_keys=True))


def _save_env(doc: dict, drop_scenario: str | None = None) -> None:
    """Atomic write that merges what another process wrote meanwhile (same key only); ``drop_scenario`` (a forced refresh) is not merged back."""
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if ENVELOPE_PATH.exists():
            try:
                other = json.loads(ENVELOPE_PATH.read_text(encoding="utf-8"))
                if other.get("key") == doc["key"]:
                    for k in ("scenarios", "full"):
                        for kk, vv in (other.get(k) or {}).items():
                            if drop_scenario is not None and (kk == drop_scenario if k == "scenarios" else kk.split("|")[1:2] == [drop_scenario]):
                                continue
                            doc[k].setdefault(kk, vv)
            except (OSError, ValueError):
                pass
        tmp = ENVELOPE_PATH.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
        os.replace(tmp, ENVELOPE_PATH)
    except OSError:
        pass            # a read-only checkout still works: the envelope then lives in this process only


def _kb_row(path, sc, labels, data):
    from .. import buildmodel, damage, gear, score
    b = buildmodel.load(str(path))
    if b.level != 36:
        return None
    sheet = _sheets.compute_sheet(b, sc, data)
    cov = (sheet.get("coverage") or {}).get("gear") or {}
    eng, _ = damage.detect_engine(b, sheet)
    if eng is None:          # round 8: a blank KB build (no tree, feat, gear or name evidence) has no engine: it joins no pool
        return None
    sheet = _sheets.role_sheet(b, sc, eng, data, sheet=sheet)[0]     # a tank row is priced with its stance, as the candidate is (engine loop 117)
    rel = damage.relative(sheet, eng, sc)
    try:
        ehp, _ = robust_ehp(sheet, role_of(eng))
    except ValueError:
        ehp = {}
    raw = b.raw or {}
    lab = labels.get(path.stem) or {}
    return {"id": path.stem, "name": b.name, "engine": eng, "adequate": bool(gear.gear_adequate(cov)),
            "contradictions": score.engine_contradictions(b, eng),
            "rel": {"mid": rel["dps_rel"] or 0.0, "lo": rel["dps_rel_lo"] or 0.0, "hi": rel["dps_rel_hi"] or 0.0},
            "ehp": {str(k): v for k, v in ehp.items()}, "stats": _stat_values(sheet), "components": _components(b),
            "views": int(raw.get("views") or 0), "likes": int(raw.get("likes") or 0), "endgame": lab.get("endgame")}


def _summarise(rows: list) -> dict:
    """Envelope of one pool of KB rows (adequate gear, no engine contradiction)."""
    rel = {r["id"]: r["rel"]["mid"] for r in rows}
    vals = sorted(rel.values())
    med = statistics.median(vals)
    skulls = sorted({int(s) for r in rows for s in r["ehp"]})
    ehp = {}
    for s in skulls:
        xs = [r["ehp"][str(s)] for r in rows if str(s) in r["ehp"]]
        ehp[str(s)] = {"median": statistics.median(xs), "max": max(xs), "p10": _pct(xs, 10), "p90": _pct(xs, 90)}
    stats_env = {}
    for k in STAT_KEYS:
        xs = [r["stats"][k] for r in rows]
        stats_env[k] = {"p10": _pct(xs, 10), "p50": _pct(xs, 50), "p90": _pct(xs, 90), "max": max(xs)}
    comp: dict = {}
    for kind in ("feats", "enh", "dest", "gear", "split"):
        comp[kind] = sorted({x for r in rows for x in r["components"][kind]})
    return {"n": len(rows), "ids": sorted(rel),
            "dps_rel": {"values": rel, "median": med, "max": max(vals), "min": min(vals), "p10": _pct(vals, 10),
                        "p90": _pct(vals, 90), "lo_median": statistics.median([r["rel"]["lo"] for r in rows])},
            "dispersion": (max(vals) / med) if med > 0 else None, "ehp": ehp, "stats": stats_env, "components": comp,
            "anchors": sorted(r["id"] for r in rows if r["endgame"] == 1),
            "well_known": sorted(r["id"] for r in rows if r["views"] >= 1500 or r["likes"] >= 6)}


def _build_scenario_env(scenario_name: str) -> dict:
    """One pass over the KB for one scenario: the per-engine summaries of the adequate pools (about 20 s)."""
    from .. import cache, score
    data = cache.load()
    sc = get_scenario(scenario_name)
    try:
        labels = score.load_viability_labels()
    except (OSError, ValueError, KeyError):
        labels = {}
    paths = _identity._kb_paths()
    rows = [r for r in (_kb_row(p, sc, labels, data) for p in paths) if r]
    pool = [r for r in rows if r["adequate"] and not r["contradictions"]]
    engines = {eng: _summarise([r for r in pool if r["engine"] == eng]) for eng in sorted({r["engine"] for r in pool})}
    return {"engines": engines, "all": _summarise(pool) if pool else None, "n_rows": len(rows),
            "excluded": {r["id"]: ("gear" if not r["adequate"] else "engine_contradiction") for r in rows
                         if not (r["adequate"] and not r["contradictions"])},
            "engine_of": {r["id"]: r["engine"] for r in rows}, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "_listing": _identity._digest(paths)}


def _persistable(sc_doc: dict) -> bool:
    """Engine loop 25: a scenario envelope goes to the shared file only when it read at least one row and the KB listing it read
    is the one the file key names (``_kb_key`` is cached per process: a listing patched or rewritten after the key was taken
    would otherwise store a wrong pool, such as the ``n_rows`` 0 envelope found in ``data/cache`` on 2026-12-12)."""
    return bool(sc_doc.get("n_rows")) and sc_doc.get("_listing") == _identity._kb_key()


def _scenario_of_label(label: str) -> dict:
    if "@" in label:
        base, fort = label.split("@", 1)
        return get_scenario(base, fort=float(fort))
    return get_scenario(label)


def fort_label(fort: float) -> str:
    """Envelope label of a P_boss target fortification ('P_boss@175')."""
    return f"P_boss@{fort:g}"


def d_split(terms: dict) -> tuple[float, float]:
    """(core, D): core = auto + sneak + imbue + spell, D = procs + actives + aoe (uncapped; design 4.5 / D2)."""
    core = sum(float(terms.get(k) or 0.0) for k in ("auto", "sneak", "imbue", "spell"))
    d = sum(float(terms.get(k) or 0.0) for k in ("procs", "actives", "aoe"))
    return core, d


def credited(core: float, d: float, policy: str = "cap") -> tuple[float, float]:
    """(DPS_eff, credited D) under a D policy: ``cap`` = core + W_D * min(D, KAPPA_D * core), ``zero`` = core, ``full`` = core + D."""
    if policy == "zero":
        return core, 0.0
    if policy == "full":
        return core + d, d
    c = W_D * min(d, KAPPA_D * core)
    return core + c, c


def _build_full_env(engine: str, scenario_name: str, label: str) -> dict | None:
    """Build-aware DPS of the adequate KB pool of an engine under the scenario of ``label`` (slow: about 0.15 s per melee
    build, 1.5 s per caster build). The sheet is the one of ``scenario_name``: sheets of P_reaper and P_boss are identical."""
    from .. import buildmodel, cache, damage
    env = kb_envelope(engine, scenario=scenario_name)
    if env is None:
        return None
    data = cache.load()
    sc_base = get_scenario(scenario_name)
    sc = _scenario_of_label(label)
    out = {}
    for bid in env["ids"]:
        b = buildmodel.load(str(buildmodel.BUILDS_DIR / f"{bid}.json"))
        sheet = _sheets.role_sheet(b, sc_base, engine, data)[0]        # same stanced sheet as the candidate (engine loop 117)
        ev = damage.evaluate(sheet, engine, sc, build=b, params=tier2_params(damage, engine, sc))
        core, d = d_split(ev["terms"])
        out[bid] = {"core": core, "d": d, "terms": {k: float(v) for k, v in ev["terms"].items()}, "total": float(ev["dps_total"]),
                    "levels": {k: ev["levels"].get(k) for k in damage.TERMS}}
    effs = {pol: [credited(r["core"], r["d"], pol)[0] for r in out.values()] for pol in D_POLICIES}
    ratios = [r["d"] / r["core"] for r in out.values() if r["core"] > 0]
    return {"n": len(out), "by_id": out, "eff_median": {p: statistics.median(v) for p, v in effs.items()},
            "eff_max": {p: max(v) for p, v in effs.items()}, "total_median": statistics.median(r["total"] for r in out.values()),
            "d_over_core": {"p90": _pct(ratios, 90), "max": max(ratios) if ratios else 0.0,
                            "median": statistics.median(ratios) if ratios else 0.0},
            "dispersion": (max(effs["cap"]) / statistics.median(effs["cap"])) if statistics.median(effs["cap"]) > 0 else None}


def kb_envelope(engine: str, force: bool = False, *, scenario: str = "P_reaper", full=False, intent=None, access=None) -> dict | None:
    """KB envelope of an engine (design 4.6): median / max / p10 / p90 of the sheet-only DPS_rel, robust EHP per skull,
    sheet stat percentiles, component sets, anchors, well-known builds. ``engine="*"`` is the pool of all engines.

    The pool is the level-36 KB builds with adequate gear, the detected engine, and no ``score.engine_contradictions``.
    The first call per scenario scans the KB (about 20 s) and writes ``data/cache/generate/kb_envelope.json``; the file is
    keyed by the engine versions and rebuilt when they change. ``full=True`` (or a label such as ``"P_boss@175"``) adds
    ``env["full"][label]``: build-aware DPS of the pool (slow, see ``_build_full_env``). ``None`` when the engine has no
    adequate KB build.

    ``intent`` (B2): the envelope normalised to a run. The ``dps_rel`` block (median, lo_median, max, min, values) then describes
    the pool as it would be under the Intent's content and the run's ``access`` (``kb_baseline``); the as-published figures stay
    in ``dps_rel["published"]`` and the baseline summary in ``env["baseline"]``. Everything else (EHP, stats, components,
    anchors) is the as-published envelope. ``evaluate`` itself keeps using the as-published envelope for its trust region
    (``ENVELOPE_RHO`` x the published maximum): a conformed build cannot sit above it, so normalising the cap only moves it
    down, which would flag legitimate builds.
    """
    doc = _load_env(force)
    if force:
        doc["scenarios"].pop(scenario, None)
        for k in [k for k in doc["full"] if k.split("|")[1] == scenario]:
            doc["full"].pop(k)
    sc_doc = doc["scenarios"].get(scenario)
    if sc_doc is None:
        sc_doc = _as_stored(_build_scenario_env(scenario))
        doc["scenarios"][scenario] = sc_doc
        if _persistable(sc_doc):            # the shared file only; this process keeps what it read (a read-only tool view may see 0 rows)
            _save_env(doc, scenario if force else None)
    env = sc_doc["all"] if engine == "*" else sc_doc["engines"].get(engine)
    if env is None:
        return None
    if full and engine != "*":
        label = scenario if full is True else str(full)
        fkey = f"{engine}|{scenario}|{label}"
        if fkey not in doc["full"]:
            built = _build_full_env(engine, scenario, label)
            doc["full"][fkey] = None if built is None else _as_stored(built)
            _save_env(doc)
        env = dict(env, full={label: doc["full"][fkey]})
    if intent is not None and engine != "*":
        it = _intent(intent)
        if it.engine != engine:
            raise ValueError(f"intent is for engine {it.engine!r}, not {engine!r}. Fix: pass the Intent of the same engine.")
        bl = kb_baseline(it, access)
        if bl is not None:
            pub = dict(env["dps_rel"])
            env = dict(env, dps_rel=dict(pub, median=bl["median"], lo_median=bl["lo_median"], max=bl["max"], min=bl["min"],
                                         values=bl["values"], published=pub),
                       baseline={k: bl[k] for k in ("mode", "access_key", "content", "changes", "changed_share")})
    return env


def supported(engine: str, scenario: str = "P_reaper") -> bool:
    """True when at least ``KB_MIN_POOL`` adequate-gear KB builds of the engine exist (medians and envelopes are then usable)."""
    env = kb_envelope(engine, scenario=scenario)
    return bool(env and env["n"] >= KB_MIN_POOL)


def engine_of_kb(build_id: str, scenario: str = "P_reaper") -> str | None:
    """Detected engine of a KB build (full id or 8-character prefix; any level-36 build) from the envelope scan."""
    kb_envelope("*", scenario=scenario)
    table = _load_env()["scenarios"][scenario]["engine_of"]
    if build_id in table:
        return table[build_id]
    hits = [e for i, e in sorted(table.items()) if i.startswith(build_id)]
    return hits[0] if hits else None




_POOL_SHEETS: dict = {}


def _kb_sheet(bid: str, scenario_name: str):
    from .. import buildmodel, cache
    key = (bid, scenario_name, _engine_key())
    if key not in _POOL_SHEETS:
        b = buildmodel.load(str(buildmodel.BUILDS_DIR / f"{bid}.json"))
        _POOL_SHEETS[key] = _sheets.compute_sheet(b, get_scenario(scenario_name), cache.load())
    return _POOL_SHEETS[key]


# --------------------------------------------------------------------------- the KB pool conformed to a run (B2)
BASELINES = ("conformed", "published")
_CONFORMED: dict = {}
_BASELINES: dict = {}


def _conform_sig(intent) -> tuple:
    """The Intent fields ``catalog.conform`` reads: the content tier, the extra packs and the race restriction."""
    return (intent.content, tuple(sorted(intent.packs)), tuple(sorted(intent.races)) if intent.races else None)


def declared_access(build):
    """``legal.Access.from_build(build)``: what a build declares (tomes, AP tomes, destiny bonus, past lives, point buy), or ``None``
    when legal.py cannot be imported. The default normalisation of the audit baseline when the caller gives no Access."""
    try:
        from .. import legal
        return legal.Access.from_build(build)
    except Exception:           # noqa: BLE001 - without legal.py the baseline simply keeps the published declarations
        return None


def conformed_kb_build(bid: str, intent, access=None, data=None) -> tuple:
    """``(build, notes)``: the KB build ``bid`` as it would be under the run, i.e. what its seed becomes (B2).

    ``legal.apply_access(access)`` puts the declarations of the run on it (ability and AP tomes, destiny bonus, past lives, point
    buy), then ``catalog.conform(intent)`` brings it under the Intent's content (items of a pack the account does not own are
    replaced by the engine pool's usual usable item or removed, locked trees and the Alter Dark Gift are dropped, items the race
    cannot wear are repaired): the same two steps a seed goes through (``catalog.seed_report``). The build is NOT repaired
    afterwards (no feat refill, no AP re-spend): the baseline keeps the empty slots of the conformed build, which is a little
    pessimistic for it. ``notes`` are the ``migration_log``-shaped records of ``catalog.conform``. Cached per process."""
    from .. import buildmodel, cache, catalog
    intent = _intent(intent)
    key = (bid, _engine_key(), _conform_sig(intent), _access_key(access))
    hit = _CONFORMED.get(key)
    if hit is None:
        data = data or cache.load()
        b = buildmodel.load(str(buildmodel.BUILDS_DIR / f"{bid}.json"))
        if access is not None:
            try:
                from .. import legal
                b = legal.apply_access(b, access)
            except Exception:       # noqa: BLE001 - the published declarations stay
                pass
        b, notes = catalog.conform(b, intent, intent.engine, data)
        hit = (b, list(notes))
        _CONFORMED[key] = hit
    return hit


def _conformed_sheet(bid: str, intent, access, scenario_name: str):
    key = ("conformed", bid, scenario_name, _engine_key(), _conform_sig(intent), _access_key(access))
    if key not in _POOL_SHEETS:
        from .. import cache
        b, _notes = conformed_kb_build(bid, intent, access)
        _POOL_SHEETS[key] = _sheets.compute_sheet(b, get_scenario(scenario_name), cache.load())
    return _POOL_SHEETS[key]


def kb_baseline(intent, access=None, *, candidate=None) -> dict | None:
    """The adequate KB pool of ``intent.engine`` priced as it would be under the run (B2), next to the as-published pool.

    The audit gate asks "is this build at least as good as the median published build?". A build conformed to the vip content
    lost its Terror of Demogorgon gear, the Alter Dark Gift and the Vistani tree, so the as-published median (all of that included)
    is out of reach whatever the search does: measured on melee-twf at the default access, the conformed seeds sit at O1 0.65 to
    1.00 against a published median of 1.37, and the audit refused every pick (RWP 0.00). The baseline therefore applies to every
    pool build what the seed went through, see :func:`conformed_kb_build`. ``access`` is the run's Access; without it the
    declarations of ``candidate`` (``declared_access``) are used, and without either only the content is conformed.

    Returns ``None`` for an engine without a KB pool, else ``{"mode": "conformed", "engine", "n", "ids", "values" (sheet-only
    DPS_rel mid per id), "median", "lo_median", "max", "min", "published": {"median", "lo_median", "max", "values"}, "changes"
    (number of conform notes per id), "changed_share", "access_key", "content"}``. ``generate`` can use ``lo_median`` where it
    uses the engine's ``lo_median`` of the as-published envelope (the wildcard floor, M4-7c)."""
    from .. import cache, damage
    intent = _intent(intent)
    env = kb_envelope(intent.engine, scenario=intent.scenario)
    if env is None or env["n"] < 1:
        return None
    acc = access if access is not None else (declared_access(candidate) if candidate is not None else None)
    key = (intent.engine, intent.scenario, _engine_key(), _kb_key(), _conform_sig(intent), _access_key(acc))
    hit = _BASELINES.get(key)
    if hit is not None:
        return copy.deepcopy(hit)
    sc = get_scenario(intent.scenario)
    data = cache.load()
    vals, los, changes = {}, {}, {}
    for bid in env["ids"]:
        b, notes = conformed_kb_build(bid, intent, acc, data)
        rel = damage.relative(_sheets.compute_sheet(b, sc, data), intent.engine, sc)
        vals[bid], los[bid], changes[bid] = float(rel["dps_rel"] or 0.0), float(rel["dps_rel_lo"] or 0.0), len(notes)
    pub = env["dps_rel"]
    out = {"mode": "conformed", "engine": intent.engine, "n": len(vals), "ids": sorted(vals), "values": vals,
           "median": statistics.median(vals.values()), "lo_median": statistics.median(los.values()), "max": max(vals.values()),
           "min": min(vals.values()),
           "published": {"median": pub["median"], "lo_median": pub["lo_median"], "max": pub["max"], "values": dict(pub["values"])},
           "changes": changes, "changed_share": sum(1 for v in changes.values() if v) / len(changes),
           "access_key": _access_key(acc), "content": intent.content}
    _BASELINES[key] = out
    return copy.deepcopy(out)
