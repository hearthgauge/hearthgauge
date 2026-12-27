"""``report`` and ``compare``: the versioned JSON facade over ``ddoengine.score`` and ``ddoengine.simparse`` (milestone M1).

Rules enforced here (src#maint-app-decisions D2, D3, D5, D10):

* every number is a ``Number`` object ``{value, [lo, hi], evidence, absolute_reliable: false, unit}``; ``evidence`` is E/M/C/D;
* no percentile, no percentage, no absolute DPS (source values are in model units), no Spearman;
* the engine is chosen by the user; when they do not choose, the engine is *proposed* and labelled "engine proposed, to be confirmed";
* tank and heal are not scored (reason given); the group skull context is computed, labelled D and hidden by default (flag ``show_group``);
* skull evidence is labelled by role AND context (:func:`skull_evidence`): C only for the melee ``solo_current`` skull (the single
  calibration anchor), D everywhere else; ``score.py`` labels by role alone, so the service does not reuse its letter (milestone M2);
* what the tool does not rate is listed as explicit ``not_rated`` entries (``value: null`` plus a reason, no evidence letter, no verdict),
  and ``rating_matrix`` says per role and context whether a cell exists, is partial or is not rated (M2);
* same request, same output (no clock, no path, no random draw in the result).

The engine is not modified: a user-chosen engine overrides ``damage.detect_engine`` for the duration of the call (processes, never
threads, as the engine keeps module-level caches; a lock makes that explicit).
"""
from __future__ import annotations

import contextlib
import json
import re
import threading
from pathlib import Path

from . import SCHEMA_VERSION, SERVICE_VERSION
from .errors import ServiceError, scrub_paths
from .i18n import M, put, put_list
from .importer import load_build
from .rules import rules_block

ROOT = Path(__file__).resolve().parent.parent


def __getattr__(name: str):
    """``LEVELING_DIFFICULTY``: the one constant lives in ``ddoengine.leveling_score`` (owner, 2026-12-23: Reaper 1); read late so importing the service stays light."""
    if name == "LEVELING_DIFFICULTY":
        from ddoengine import leveling_score
        return leveling_score.LEVELING_DIFFICULTY
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


ROLES = ("melee", "ranged", "caster", "tank", "heal")
EVIDENCE = ("E", "M", "C", "D")
#: P_played is the HEADLINE scenario (owner decision Q4); P0, P_reaper and P_boss stay as the historical ones. The scenario of the as-played figures of the report.
HEADLINE_SCENARIO = "P_played"
SHARE_UNIT = "fraction of the figure (upper bound)"       # unit of the unsourced-share Number of the confidence block
SCORED_SCENARIOS = ("P_played", "P0", "P_reaper", "P_boss")
SKULL_TOLERANCE = 3          # [C] mean error 1.6 skull in melee (00-DECISION 2.2); quoted as "± 3 skulls"
EQUAL_EPS = 1e-9
LEVELING_ROLES = ("melee", "caster")       # leveling G is shown for these roles only (00-DECISION F5)
LEVELING_REAPER_ROLES = ("melee", "caster", "ranged")   # solo Reaper leveling reach: partial (D, uncalibrated) for these roles only
REAPER_POINTS = ("none", "some", "max")
BUILD_NAME_MAX = 120                       # a character name is a few words; the file is untrusted, so the report never carries more
K3_MASKED_LEVELS = (10, 11)                # K3 dips of levels 10-11 are undiagnosed (9 builds out of 12): masked, with the reason. [D] src#maint-audit-app-00-DECISION
NOT_RATED = (                              # (key, label message, reason message): what the tool does not rate, with the reason
    ("heal_rating", M("not_rated.heal.label"), M("not_rated.heal.reason")),
    ("tank_rating", M("not_rated.tank.label"), M("not_rated.tank.reason")),
    ("reaper_leveling", M("not_rated.reaper_leveling.label"), M("not_rated.reaper_leveling.reason")),
    ("solo_group_leveling", M("not_rated.solo_group_leveling.label"), M("not_rated.solo_group_leveling.reason")),
)
#: Display names of every engine the engine can emit (``damage.ENGINES``) and of the five roles; the keys are literal so that the catalogue
#: test finds them. ``test_every_engine_and_role_has_a_name`` fails when the engine gains an engine this table lacks.
ENGINE_NAMES = {
    "handwraps": M("engine.handwraps"), "bow": M("engine.bow"), "ki-caster": M("engine.ki-caster"), "thrower": M("engine.thrower"),
    "melee-twf": M("engine.melee-twf"), "melee-swf": M("engine.melee-swf"), "caster-cold": M("engine.caster-cold"),
    "melee-thf": M("engine.melee-thf"), "melee-snb": M("engine.melee-snb"), "caster": M("engine.caster"),
    "repeater": M("engine.repeater"), "dc-caster": M("engine.dc-caster"), "crossbow": M("engine.crossbow"),
    "warlock-eb": M("engine.warlock-eb"), "tank": M("engine.tank"), "healer": M("engine.healer"),
}
ROLE_NAMES = {"melee": M("role.melee"), "ranged": M("role.ranged"), "caster": M("role.caster"), "tank": M("role.tank"),
              "heal": M("role.heal")}
LEGEND = {k: M(f"legend.{k.lower()}") for k in "EMCD"}
NOTICES = (M("notice.comparator"), M("notice.units"), M("notice.intervals"))
_LOCK = threading.RLock()


# --------------------------------------------------------------------------- helpers
def _r(x):
    """Round to 6 significant digits so the JSON is compact and stable."""
    return float(f"{float(x):.6g}")


def num(value, evidence: str, unit, lo=None, hi=None, note=None) -> dict:
    """A figure with its evidence letter. ``absolute_reliable`` is always ``False`` (damage.ABSOLUTE_RELIABLE is False)."""
    if evidence not in EVIDENCE:
        raise ValueError(f"evidence letter {evidence!r} not in {EVIDENCE}")
    out = {"value": _r(value)}
    if lo is not None:
        out["lo"] = _r(lo)
    if hi is not None:
        out["hi"] = _r(hi)
    out.update({"evidence": evidence, "absolute_reliable": False})
    put(out, "unit", unit)
    if note:
        put(out, "note", note)
    return out


def worst(*letters: str) -> str:
    return max(letters, key=EVIDENCE.index)


def data_version(root: Path = ROOT) -> dict:
    """``data/DATA-VERSION.json`` (DDO Builder SHA, game update, refresh date) exactly as the data update script wrote it."""
    p = root / "data" / "DATA-VERSION.json"
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ServiceError("data_error", f"data version file unreadable ({exc.__class__.__name__})",
                           "python3 tools/update_data.py --refresh-version") from None
    return {k: v[k] for k in ("ddobuilder_sha", "game_update", "game_update_date", "refreshed_on")}


def freshness_stamp(today=None, root: Path = ROOT) -> dict:
    """The freshness stamp of the report (API-16): what the report was computed with, from ``data/DATA-VERSION.json`` and the ledger
    ``data/game-updates.json`` through ``service/freshness.py``. Without ``today`` nothing here reads a clock (same request, same
    output): ``state`` and ``days`` are ``None`` and the caller (the gateway, ``/v1/meta``) computes them per request. With ``today``
    (a ``datetime.date``) ``state`` is ``fresh``, ``behind`` or ``old`` and ``days`` as ``freshness.freshness`` says, and ``message`` (with
    ``message_key`` and ``message_params``) is the catalogue sentence of that state; both are ``None`` without a date.
    ``latest_known_update`` is the newest ledger entry, whatever its date; ``known_updates`` lists every entry (number, date) for
    a client that derives the state at view time. An unreadable ledger gives ``ledger_ok: false`` (the stamp
    still names the data update and its refresh date)."""
    from . import freshness as fr
    dv = data_version(root)
    out = {"data_update": str(dv["game_update"]), "refreshed_on": dv["refreshed_on"], "latest_known_update": None, "state": None,
           "days": None, "ledger_ok": True, "message": None, "message_key": None}
    try:
        updates = fr.load_updates(root)
    except fr.LedgerError:
        out["ledger_ok"] = False
        return out
    import datetime
    newest = fr.latest_on_or_before(updates, datetime.date.max)
    if newest:
        out["latest_known_update"] = {"number": newest["number"], "date": newest["date"]}
    # Every ledger entry, so a client that derives the state itself (state is null without a date) can take the entry
    # dated on or before its own today, as freshness.latest_on_or_before does, instead of the newest one that may be future-dated.
    out["known_updates"] = [{"number": e["number"], "date": e["date"]} for e in updates]
    if today is not None:
        res = fr.freshness(dv, updates, today)
        out["state"], out["days"] = res["state"], res["days"]
        put(out, "message", _freshness_message(res))
    return out


def _freshness_message(res: dict) -> "M | None":
    """The catalogue sentence for a computed freshness state (``freshness.fresh`` / ``behind`` / ``old``)."""
    state, latest = res["state"], res.get("latest_update") or {}
    if state == "behind" and latest:
        return M("freshness.behind", update=res["data_update"], latest=latest["number"], n=res["days"])
    if state == "old":
        return M("freshness.old", update=res["data_update"], n=res["days"])
    if state == "fresh":
        return M("freshness.fresh", update=res["data_update"], date=res["refreshed_on"])
    return None


def _role_of(engine: str) -> str:
    from ddoengine import score
    if engine == "healer":
        return "heal"
    return score.ROLE_OF_ENGINE.get(engine, "melee")


@contextlib.contextmanager
def _forced_engine(engine: str):
    """Make ``damage.detect_engine`` answer ``engine`` (family scores unchanged) for the duration of the block."""
    from ddoengine import damage
    orig = damage.detect_engine

    def forced(build, sheet, data=None):
        try:
            _, scores = orig(build, sheet, data)
        except damage.EngineUndetected:
            scores = {}
        return engine, scores

    damage.detect_engine = forced
    try:
        yield
    finally:
        damage.detect_engine = orig


def _as_build(x):
    if isinstance(x, (bytes, bytearray, memoryview)):
        return load_build(x)
    if hasattr(x, "class_levels") and hasattr(x, "race"):
        return x
    raise ServiceError("bad_request", f"build_or_bytes must be a Build or the bytes of a .DDOBuild file, got {type(x).__name__}",
                       "read the file in binary mode and pass its bytes")


def _resolve(proposed: str, engine, role, engines) -> tuple[str, str, str, str]:
    """-> (engine, engine_status, role, role_status) from the user's choices and the proposal."""
    if engine is not None and engine not in engines:
        raise ServiceError("bad_request", f"unknown engine {engine!r}", f"use one of {sorted(engines)}")
    if role is not None and role not in ROLES:
        raise ServiceError("bad_request", f"unknown role {role!r}", f"use one of {list(ROLES)}")
    if engine is None and role is not None:
        if _role_of(proposed) == role:
            engine, e_status = proposed, "proposed"
        elif role in ("tank", "heal"):
            engine, e_status = ("tank" if role == "tank" else "healer"), "chosen"
        else:
            cands = sorted(e for e in engines if _role_of(e) == role)
            raise ServiceError("bad_request", f"role {role!r} does not fit the proposed engine {proposed!r}",
                               f"choose the engine explicitly, one of {cands}")
    elif engine is None:
        engine, e_status = proposed, "proposed"
    else:
        e_status = "chosen"
    derived = _role_of(engine)
    if role is None:
        role, r_status = derived, "derived_from_engine"
    else:
        r_status = "chosen"
        if role != derived:
            raise ServiceError("bad_request", f"role {role!r} contradicts engine {engine!r} (role {derived!r})",
                               f"choose a {role} engine: {sorted(e for e in engines if _role_of(e) == role)}")
    return engine, e_status, role, r_status


def put_legend() -> dict:
    """Legend of the matrix cells: ``legend`` (texts) and ``legend_key``."""
    keys = {"exists": "matrix.legend.exists", "partial": "matrix.legend.partial", "not_rated": "matrix.legend.not_rated"}
    return {"legend": {k: M(v).text() for k, v in keys.items()}, "legend_key": dict(keys)}


_NOT_SCORED = {"tank": M("not_scored.tank"), "heal": M("not_scored.heal")}



# --------------------------------------------------------------------------- M2: evidence by role and context, not-rated, matrix
def skull_evidence(role: str, context: str) -> str:
    """Evidence letter of a held-skull value. C only where the calibration anchor is: melee, ``solo_current``. Anything else is D.

    ``score.py`` assigns C by role alone (``surv_level``); the group context of a melee build is therefore not C here.
    """
    return "C" if (role == "melee" and context == "solo_current") else "D"


def _not_rated(role: str | None = None) -> list[dict]:
    """The explicit not-rated entries. ``reaper_leveling`` is dropped for the roles that have the partial D cell (melee, caster, ranged)."""
    return [dict(put(put({"key": k}, "label", lab), "reason", why), status="not_rated", value=None, evidence=None)
            for k, lab, why in NOT_RATED if not (k == "reaper_leveling" and role in LEVELING_REAPER_ROLES)]


def _cell(status: str, evidence: str | None, reason: M) -> dict:
    return put({"status": status, "evidence": evidence}, "reason", reason)


_TANK_NR = M("cell.tank_nr")
_HEAL_NR = M("cell.heal_nr")
_LEV_ROLE_NR = M("cell.level_role_nr")
_REAPER_LEV_NR = M("cell.reaper_lev_nr")
_REAPER_LEV_PARTIAL = M("cell.reaper_lev_partial")
_GROUP_LEV_NR = M("cell.group_lev_nr")


def rating_matrix(role: str) -> dict:
    """Rating matrix: role x (endgame Reaper solo / group, leveling difficulty casual..elite, leveling Reaper, leveling group).

    Per cell ``status`` is ``exists`` (shown with a label), ``partial`` (shown but weaker: D, or hidden by default) or ``not_rated``
    (nothing shown; ``evidence`` is ``None``). The matrix describes what THIS tool outputs, not what the engine could compute.
    """
    cols = ["endgame_reaper_solo", "endgame_reaper_group", "leveling_difficulty", "leveling_reaper", "leveling_group"]
    anchor = _cell("exists", "C", M("cell.anchor", tolerance=SKULL_TOLERANCE))
    d_solo = _cell("partial", "D", M("cell.d_solo"))
    d_group = _cell("partial", "D", M("cell.d_group"))
    rl = _cell("partial", "D", _REAPER_LEV_PARTIAL)
    lev = _cell("exists", "D", M("cell.leveling"))
    rows = {
        "melee": [anchor, d_group, lev, rl, _cell("not_rated", None, _GROUP_LEV_NR)],
        "caster": [d_solo, d_group, lev, rl, _cell("not_rated", None, _GROUP_LEV_NR)],
        "ranged": [d_solo, d_group, _cell("not_rated", None, _LEV_ROLE_NR), rl, _cell("not_rated", None, _GROUP_LEV_NR)],
        "tank": [_cell("not_rated", None, _TANK_NR), _cell("not_rated", None, _TANK_NR), _cell("not_rated", None, _TANK_NR),
                 _cell("not_rated", None, _REAPER_LEV_NR), _cell("not_rated", None, _GROUP_LEV_NR)],
        "heal": [_cell("not_rated", None, _HEAL_NR), _cell("not_rated", None, _HEAL_NR), _cell("not_rated", None, _HEAL_NR),
                 _cell("not_rated", None, _REAPER_LEV_NR), _cell("not_rated", None, _GROUP_LEV_NR)],
    }
    return {"columns": cols, "rows": {r: dict(zip(cols, [dict(c) for c in cells])) for r, cells in rows.items()}, "role": role,
            **put_legend()}


def _leveling_block(build, role: str, engine: str, requested: bool) -> dict:
    """Leveling G for melee and caster only; everything else is ``not_rated`` or ``not_requested`` with ``G: null`` and a reason."""
    base = {"status": "not_rated", "difficulty": None, "G": None, "levels": [], "masked_levels": list(K3_MASKED_LEVELS),
            "dead_zones": [], "reason": None, "notes": [], "notes_key": []}
    if role not in LEVELING_ROLES:
        return put(dict(base), "reason", M("leveling.reason.role"))
    if not requested:
        return put(dict(base, status="not_requested"), "reason", M("leveling.reason.not_requested"))
    from ddoengine import leveling_score
    r = leveling_score.score_levels(build, role=role, engine=engine, difficulty=leveling_score.LEVELING_DIFFICULTY)
    unit = M("unit.leveling_index")
    levels = []
    for x in r.per_level:
        if x.level in K3_MASKED_LEVELS:
            levels.append(put({"level": x.level, "S_final": None, "driver": None, "masked": True}, "reason", M("leveling.k3_mask")))
        else:
            lv = {"level": x.level, "S_final": num(x.S_final, "D", unit, lo=x.S_lo, hi=x.S_hi), "driver": x.driver or "",
                  "masked": False, "reason": None}
            if x.interpolated:      # derived between evaluated levels (the reaper block drops these); optional key, schema 1.3 / 1.4 readers ignore it
                lv["interpolated"] = True
            levels.append(lv)
    zones = []
    for z in r.dead_zones:
        lo, hi = z["levels"]
        parts = [(int(lo), int(hi), False)]
        if leveling_score._masked_dead_zone(z):    # same rule as the engine, K3 over levels 10-11; only those two levels are hidden
            a, b = K3_MASKED_LEVELS
            parts = [(x, y, m) for x, y, m in ((int(lo), a - 1, False), (max(int(lo), a), min(int(hi), b), True), (b + 1, int(hi), False))
                     if x <= y]
        for x, y, masked in parts:
            zones.append(put({"levels": [x, y], "driver": None if masked else (z["driver"] or ""), "masked": masked},
                             "reason", M("leveling.k3_mask") if masked else None))
    return put_list(dict(base, status="computed", difficulty=leveling_score.LEVELING_DIFFICULTY, levels=levels, dead_zones=zones,
                         G=num(r.G, "D", unit, lo=r.interval.get("G_lo"), hi=r.interval.get("G_hi"))), "notes",
                    [M("leveling.note.d_evidence"), M("leveling.note.g_includes_masked"), M("leveling.note.difficulty")])


def _reaper_band_label(lo: int, hi: int) -> str:
    """"R2 to R4" over the damage-anchor range (one value when the interval is a point); 0 = not even R1, -1 = not even Elite."""
    from ddoengine import reaper_leveling as RL
    return RL.reach_interval_label(lo, hi)


def _leveling_reaper_block(build, role: str, engine: str, requested: bool, profile: str, skull_scores: bool) -> dict:
    """Solo Reaper leveling (spec src#maint-app-reaper-leveling-spec): ``reach_reaper`` per level band, evidence D, ``uncalibrated``,
    ``validated: false``; per-skull level scores only on request. Melee, caster and ranged only; group stays ``not_rated``. No verdict,
    no letter above D, no percentage, no absolute DPS."""
    base = {"status": "not_rated", "context": "solo", "group": "not_rated", "points_profile": None, "hirelings": "none",
            "uncalibrated": True, "validated": False, "evidence": None, "reason": None, "reach_rule": None, "bands": [],
            "skull_scores": None, "flags": [], "notes": [], "notes_key": []}
    if role not in LEVELING_REAPER_ROLES:
        return put(dict(base), "reason", _REAPER_LEV_NR)
    if not requested:
        return put(dict(base, status="not_requested", points_profile=profile), "reason", M("reaper.reason.not_requested"))
    from ddoengine import leveling_score
    r = leveling_score.score_levels(build, role=role, engine=engine, difficulty="R1", reach=True, reaper_points=profile)
    blk = r.to_dict()["reaper_leveling"]
    unit = M("unit.reach")
    bands = []
    for key, v in blk["reach_by_band"].items():
        lo, hi = (int(x) for x in key.split("-"))
        bands.append({"levels": [lo, hi], "label": _reaper_band_label(v["reach_lo"], v["reach_hi"]), "validated": False,
                      "reach": num(v["reach"], "D", unit, note=M("note.uncalibrated")),
                      "reach_lo": num(v["reach_lo"], "D", unit, note=M("note.high_anchor")),
                      "reach_hi": num(v["reach_hi"], "D", unit, note=M("note.low_anchor")),
                      "limiting_level": int(v["limiting_level"]),
                      "by_level": [{"level": int(L), "reach": num(sk, "D", unit), "reach_lo": num(v["levels_lo"][L], "D", unit),
                                    "reach_hi": num(v["levels_hi"][L], "D", unit)}
                                   for L, sk in sorted(v["levels"].items(), key=lambda t: int(t[0]))]})
    scores = None
    if skull_scores:
        s_unit = M("unit.leveling_index_at_skull")
        scores = []
        for sk in range(1, 11):
            rr = r if sk == 1 else leveling_score.score_levels(build, role=role, engine=engine, difficulty=f"R{sk}", reaper_points=profile)
            scores.append({"skull": f"R{sk}", "validated": False,
                           "levels": [{"level": x.level, "S_final": num(x.S_final, "D", s_unit, lo=x.S_lo, hi=x.S_hi)}
                                      for x in rr.per_level if not x.interpolated]})
    return put_list(dict(base, status="computed", points_profile=profile, evidence="D", reach_rule=blk["reach_rule"], bands=bands,
                         skull_scores=scores, flags=[str(f) for f in blk["flags"]]), "notes",
                    [M("reaper.note.model"), M("reaper.note.reach_rule"), M("reaper.note.interval"), M("reaper.note.points", profile=profile),
                     M("reaper.note.k3"), M("reaper.note.not_modelled")])


# --------------------------------------------------------------------------- report
def _score_build(build, scenario: str, names: list, engine, role):
    """Score ``build`` under the lock. Returns ``(proposed, chosen, engine_status, role, role_status, ambiguous, scored, results, sim, played)``;
    ``sim`` is the simulated parse of the requested scenario, ``played`` the one of the headline scenario P_played (the same object when it is the
    requested one); ``results``, ``sim`` and ``played`` are empty / ``None`` for a tank or heal role (not scored)."""
    from ddoengine import damage, scenario as scenario_mod, score, simparse
    with _LOCK:
        sheets = {n: score.compute_sheet(build, scenario_mod.get(n)) for n in names}
        try:
            proposed, fam_scores = damage.detect_engine(build, sheets[scenario])
        except damage.EngineUndetected:
            proposed, fam_scores = None, {}
        if proposed is None and engine is None:     # a skeleton import: no evidence of an engine. An explicit engine still prices it.
            raise ServiceError("bad_request", "engine undetected: the build has no tree, destiny, weapon, feat or name evidence",
                               "pass the engine explicitly (engine=...), or give the build its enhancements, feats or gear")
        chosen, e_status, role_v, r_status = _resolve(proposed, engine, role, damage.ENGINES)
        ranked = sorted((v for v in fam_scores.values() if isinstance(v, (int, float))), reverse=True)
        ambiguous = len(ranked) >= 2 and ranked[0] > 0 and ranked[1] / ranked[0] >= score.THRESHOLDS["engine_ambiguity_ratio"]
        scored = role_v not in ("tank", "heal")
        results, sim, played = {}, None, None
        if scored:
            ctx = _forced_engine(chosen) if chosen != proposed else contextlib.nullcontext()
            with ctx:
                if chosen != proposed:
                    sheets = {n: score.compute_sheet(build, scenario_mod.get(n)) for n in names}
                for n in names:
                    if n != HEADLINE_SCENARIO:
                        results[n] = score.score_scenario(build, n, sheet=sheets[n], engine=chosen)
                sim = simparse.simulate(build, scenario, dps_basis="sheet") if scenario != HEADLINE_SCENARIO else None
                # the headline run: the build-aware basis (procs, actives, owned imbues, auto toggles) with its as-played columns; its own score block
                # (``dps_as_played``) is the P_played result, so the scenario is priced once
                played = simparse.simulate(build, HEADLINE_SCENARIO, clean_room=False)     # the report shows no clean-room column: skip that child run
                sim = sim or played
                results[HEADLINE_SCENARIO] = played["score"]
    return proposed, chosen, e_status, role_v, r_status, ambiguous, scored, results, sim, played


def _fill_scored(rep: dict, results: dict, sim: dict, names: list, scenario: str, role_v: str, show_group: bool,
                 spell_priced: bool = False) -> None:
    """Fill the scenario summaries, detail, skull held, confidence and warnings of a scored report."""
    for n in names:
        r = results[n]
        ap = r.get("dps_as_played")
        entry = {
            "dps_rel": num(r["dps_rel"]["mid"], r["dps_rel"]["level"], M("unit.relative_index"),
                           lo=r["dps_rel"]["lo"], hi=r["dps_rel"]["hi"]),
            "skull_solo_current": _skull(r["skull_held"]["contexts"]["solo_current"], skull_evidence(role_v, "solo_current")),
        }
        if n == HEADLINE_SCENARIO:
            # the headline: dps_rel is the BUILD-AWARE ratio (as played); the sheet-only ratio stays beside it, labelled (fallback / secondary scale)
            entry["headline"] = True
            if ap and ap.get("mid") is not None and str(ap.get("basis") or "build") != "build":
                # damage.relative fell back to the sheet-only figure: it IS dps_rel, so no "as played" note and no duplicate beside it
                entry["dps_rel"]["note"] = "sheet-only fallback: the as-played pricing failed, so this figure does not price procs, actives or toggles"
                entry["basis"] = str(ap["basis"])
            elif ap and ap.get("mid") is not None:
                entry["dps_rel_sheet_only"] = entry["dps_rel"]
                entry["dps_rel"] = num(ap["mid"], ap.get("level") or "D", M("unit.relative_index"), lo=ap["lo"], hi=ap["hi"],
                                       note="as played: procs, actives, owned imbues and toggles priced; read inside one engine only")
                entry["basis"] = str(ap.get("basis") or "build")
            else:
                entry["basis"] = "sheet"
        rep["scenarios"][n] = entry
    from .ledger import readable
    main = results[scenario]
    rows = sorted(sim["sources"], key=lambda s: (-s["dps"], s["name"]))
    rep["detail"] = {
        "scenario": scenario,
        "sources": [{"rank": i, "name": readable(s["name"]), "element": s["element"], "note": _source_note(s, spell_priced),
                     "value": num(s["dps"], _source_evidence(s, spell_priced), M("unit.model"))} for i, s in enumerate(rows, 1)],
        "unmodelled": [str(u) for u in sim["assumptions"]["unmodelled"]],
        "ehp": {k: num(main["ehp"][k], main["ehp"]["level"], M("unit.ehp", skull=main["skull_setting"]))
                for k in ("mix", "phys", "mag")},
    }
    group = main["skull_held"]["contexts"]["group"]
    rep["skull_held"] = {
        "solo_current": _skull(main["skull_held"]["contexts"]["solo_current"], skull_evidence(role_v, "solo_current")),
        "group": put(dict(_skull(group, skull_evidence(role_v, "group")), hidden_by_default=not show_group, validated=False), "note",
                     M("note.group.shown" if show_group else "note.group.hidden")),
    }
    rep["confidence"] = _confidence(main["confidence"]["level"], main["confidence"]["reasons"])
    seen = []
    for w in main["warnings"] + sim["assumptions"]["sheet_warnings"]:
        w = _public_warning(w)
        if w and w not in seen:
            seen.append(w)
    rep["warnings"] = seen


def report(build_or_bytes, *, scenario: str = "P_reaper", engine: str | None = None, role: str | None = None,
           show_group: bool = False, leveling: bool = False, leveling_reaper: bool = False, reaper_points: str = "none",
           reaper_skull_scores: bool = False, today=None) -> dict:
    """Versioned JSON report of a build (see ``service/report.schema.json``).

    ``build_or_bytes``: a ``Build`` or the bytes of a ``.DDOBuild`` (size cap 4 MB, DTD/entity declarations rejected).
    ``scenario``: a scenario name of ``ddoengine.scenario.names()``; it is the one detailed (sources, EHP); the three
    historical scenarios P0, P_reaper, P_boss are always summarised. ``engine`` / ``role``: the user's choice; when omitted the
    engine is *proposed* and labelled "engine proposed, to be confirmed". ``show_group``: show the group-context skull (always D, "not validated";
    hidden by default). ``leveling``: also compute the leveling G (melee and caster only, about 10 s). ``leveling_reaper``: also compute the solo
    Reaper leveling reach per level band (melee, caster, ranged; about 30 s; evidence D, uncalibrated, validated false), with ``reaper_points``
    ``none``, ``some`` or ``max``; ``reaper_skull_scores`` adds the level scores of each skull R1..R10 (about 90 s). ``today`` (a ``datetime.date``,
    default ``None``): when given the ``freshness`` stamp also carries the state (``fresh``, ``behind``, ``old``) at that date; the report
    itself never reads a clock. Raises :class:`ServiceError`.
    """
    if reaper_points not in REAPER_POINTS:
        raise ServiceError("bad_request", f"unknown reaper_points {reaper_points!r}", f"use one of {list(REAPER_POINTS)}")
    if (reaper_points != "none" or reaper_skull_scores) and not leveling_reaper:
        raise ServiceError("bad_request", "reaper_points and reaper_skull_scores need leveling_reaper", "pass --leveling-reaper (leveling_reaper=True)")
    from ddoengine import scenario as scenario_mod, score
    if scenario not in scenario_mod.names():
        raise ServiceError("bad_request", f"unknown scenario {scenario!r}", f"use one of {scenario_mod.names()}")
    build = _as_build(build_or_bytes)
    names = list(SCORED_SCENARIOS) + ([scenario] if scenario not in SCORED_SCENARIOS else [])
    proposed, chosen, e_status, role_v, r_status, ambiguous, scored, results, sim, played = _score_build(build, scenario, names, engine, role)
    lev = _leveling_block(build, role_v, chosen, leveling) if scored else _leveling_block(build, role_v, chosen, False)
    levr = (_leveling_reaper_block(build, role_v, chosen, leveling_reaper, reaper_points, reaper_skull_scores) if scored
            else _leveling_reaper_block(build, role_v, chosen, False, reaper_points, False))
    rep = {
        "schema_version": SCHEMA_VERSION, "service_version": SERVICE_VERSION, "kind": "report",
        "absolute_reliable": False,
        "engine_version": score.engine_version(),
        "data_version": data_version(),
        "freshness": freshness_stamp(today),
        "request": {"scenario": scenario, "engine": engine, "role": role, "leveling_reaper": bool(leveling_reaper),
                    "reaper_points": reaper_points if leveling_reaper else None, "reaper_skull_scores": bool(reaper_skull_scores)},
        "build": {"name": (build.name or "")[:BUILD_NAME_MAX], "race": build.race or "", "level": int(build.level or 0),
                  "classes": [{"name": k, "levels": int(v)} for k, v in sorted(dict(build.class_levels).items())]},
        "engine": put(put({"value": chosen, "status": e_status, "proposed": proposed, "proposal_ambiguous": bool(ambiguous)}, "label",
                          M("engine.label.chosen" if e_status == "chosen" else "engine.label.proposed")), "name", ENGINE_NAMES.get(chosen)),
        "role": put(put({"value": role_v, "status": r_status}, "label", M("role.label.chosen" if r_status == "chosen" else "role.label.derived")),
                    "name", ROLE_NAMES.get(role_v)),
        "scored": scored,
        "skull_held": None, "leveling": lev, "leveling_reaper": levr, "not_rated": _not_rated(role_v), "rating_matrix": rating_matrix(role_v),
        "rules": rules_block(build),
        "not_scored": None if scored else put({}, "reason", _NOT_SCORED[role_v]),
        "scenarios": {}, "detail": None, "confidence": _confidence("low", []) if not scored else None,
        "warnings": [],
        **{k: (list(v) if isinstance(v, list) else v) for k, v in _AS_PLAYED_EMPTY.items()},
    }
    put_list(rep, "notices", list(NOTICES))
    rep["evidence_legend"] = {k: v.text() for k, v in LEGEND.items()}
    rep["evidence_legend_key"] = {k: v.key for k, v in LEGEND.items()}
    nr = {"status": "not_rated", "value": None, "evidence": None}
    if not scored:
        from ddoengine import buildmodel
        struct = buildmodel.structure_completeness(build)
        rep["detection"] = _detection({"inputs": {"structure_complete": struct["complete"],
                                                  "reasons": [f"structure not parsed: {r}" for r in struct["reasons"]]}},
                                      proposed, chosen, e_status, bool(ambiguous))
        rep["skull_held"] = {"solo_current": put(dict(nr), "reason", _NOT_SCORED[role_v]), "group": put(dict(nr), "reason", _NOT_SCORED[role_v])}
        return rep
    from . import ledger as ledger_mod
    _fill_scored(rep, results, sim, names, scenario, role_v, show_group, ledger_mod.spell_engine(chosen))
    _as_played(rep, build, sim, chosen, proposed, results[scenario], played)
    return rep


#: The as-played fields of a report that is not scored (tank, heal): present, empty, so the shape does not depend on the role.
_AS_PLAYED_EMPTY = {
    "unpriced_share_low": None, "unpriced_share_high": None, "excluded_share": None, "play_source": None, "gear_source": None,
    "spell_model_used": None, "stale": False, "stale_reasons": [], "detection": None, "comparison": None,
    "dps_played": None, "dps_best_sourced": None, "dps_best_incl_fallback": None,
}
_LEVEL_ORDER = ("low", "medium")


def _engine_number(v):
    """A DPS the engine returned (a number, or a dict with ``value`` / ``dps`` and optional ``lo`` / ``hi`` / ``level``) as a ``Number`` (D when
    the engine gives no letter); ``None`` when absent. Placeholder until the engine session's spells/ return them."""
    if v is None:
        return None
    if isinstance(v, dict):
        val = v.get("value", v.get("dps", v.get("mid")))
        if val is None:
            return None
        return num(val, v.get("level") if v.get("level") in EVIDENCE else "D", M("unit.model"), lo=v.get("lo"), hi=v.get("hi"))
    return num(v, "D", M("unit.model"))


def _headline_dps(sim: dict):
    """The headline figure (P_played, the as-played DPS) of a simulated parse as a ``Number`` with its interval (the simparse as-played interval: Archer's
    Focus, helpless what-if, the damage model's rate / fortification / Doubleshot readings). Level D: the point is the conservative reading."""
    iv = (sim.get("as_played") or {}).get("interval") or {}
    return num(sim["dps"], "D", M("unit.model"), lo=iv.get("low"), hi=iv.get("high"),
               note="as played (P_played): the point is the conservative reading, the upper end holds the readings no source settles") if sim.get("dps") is not None else None


def _play_source(sim: dict, engine: str) -> str:
    """How the play behind the figure was chosen: ``declared`` (a rotation or spell list given to the model), ``documented`` (a rotation of
    data/spells/rotations.json), ``inferred`` (the engine read the build's owned actives, imbues and procs) or ``default`` (no play information)."""
    from . import ledger as ledger_mod
    ov = sim.get("overrides") or {}
    pin = str(ov.get("rotation") or ov.get("known_spells") or "")
    if ov.get("rotation") or ov.get("known_spells"):
        return "declared" if pin == "auto" or isinstance(ov.get("rotation"), (list, tuple)) else "documented"
    if ledger_mod.spell_engine(engine):
        return "default"
    raw = " ".join(str(x) for x in (sim.get("assumptions") or {}).get("model_raw") or [])
    # Only a real owned line counts: the engine always prints "0 active(s) owned" and "procs.py: 0 quantified proc(s)" and a fixed
    # "procs, imbues and actives stay at level C/D" line, so a zero count or the bare word "proc" is no play information.
    return "inferred" if re.search(r"\b[1-9]\d* active\(s\) owned|\b[1-9]\d* quantified proc|Imbue owned by the build", raw) else "default"


def _detection(sim: dict, proposed, chosen: str, e_status: str, ambiguous: bool) -> dict:
    """The engine the build points to (``inferred_engine``: a proposal, never a certainty, so the report avoids the word the engine block avoids) and,
    when the build is a skeleton import, why it is excluded from any ranking (``unparsed_structure``) or flagged."""
    inp = sim.get("inputs") or {}
    reasons = [scrub_paths(str(r)) for r in (sim.get("confidence") or {}).get("reasons", []) if str(r).startswith("structure not parsed")]
    reasons += [scrub_paths(str(r)) for r in (inp.get("reasons") or []) if str(r).startswith("structure not parsed") and str(r) not in reasons]
    excluded = inp.get("structure_complete") is False or inp.get("level") == "unrated"
    flags = []
    if inp.get("weapon_missing"):
        flags.append("weapon_missing: the engine prices a weapon the build does not name (default weapon type)")
    if inp.get("level") == "poor" and not inp.get("weapon_missing"):
        flags.append("gear_poor: little or no gear parsed")
    return {"inferred_engine": proposed, "status": "none" if proposed is None else ("ambiguous" if ambiguous else "inferred"),
            "used_engine": chosen, "excluded": bool(excluded), "exclusion_reason": "unparsed_structure" if excluded else None,
            "reasons": reasons, "flags": flags}


LEDGER_SHARE_UNIT = "fraction of the figure"


def _share_num(v):
    """A ledger share (a float, or ``{value, basis}`` for the excluded share) as a ``Number`` at D: shares of unpriced mechanics are D-level
    bounds and the excluded share is the D-parameter part of the figure. ``None`` stays ``None``."""
    if v is None:
        return None
    if isinstance(v, dict):
        return num(v["value"], "D", LEDGER_SHARE_UNIT, note=str(v.get("basis") or "") or None)
    return num(v, "D", LEDGER_SHARE_UNIT)


def _ledger_public(led: dict) -> dict:
    """The ledger as the report shows it: every figure of ``totals`` and ``confidence`` is a ``Number`` and every entry share carries
    ``absolute_reliable`` and its unit (the report contract: no bare figure); the counts stay integers. ``service.ledger`` keeps plain floats
    for the ranking tools."""
    out = dict(led)
    out["entries"] = [dict(e, share=dict(e["share"], absolute_reliable=False, unit=LEDGER_SHARE_UNIT)) if e.get("share") else dict(e)
                      for e in led["entries"]]
    t = dict(led["totals"])
    t["figure"] = num(t["figure"], "D", M("unit.model"))
    for k in ("priced_share", "unpriced_share_low", "unpriced_share_high", "excluded_share"):
        t[k] = _share_num(t[k])
    out["totals"] = t
    c = dict(led["confidence"])
    c["upper_unpriced_share"] = _share_num(c["upper_unpriced_share"])
    out["confidence"] = c
    return out


def _as_played(rep: dict, build, sim: dict, chosen: str, proposed, main: dict, played: dict | None = None) -> None:
    """Fill the as-played fields (W2: ledger, unpriced shares, confidence flag, play and gear source, stale, detection, comparison columns) and
    fold the ledger confidence into ``rep['confidence']`` (it can only lower the level: Q2, the flag replaces the gate). ``sim`` is the run of the requested
    scenario (the one ``detail`` and the ledger describe, so their totals agree); ``played`` the P_played run (default ``sim``): the headline figure, its
    interval and the headline confidence flag read it."""
    from . import ledger as ledger_mod
    from ddoengine import scenario as scenario_mod, score
    played = played or sim
    with _LOCK:
        stances = score.compute_sheet(build, scenario_mod.get(sim["scenario"]))["context"]["stances"]
    led = ledger_mod.build_ledger(build, sim, chosen, sheet_stances=stances)
    stale, stale_reasons, bwarn = ledger_mod.stale_info(build)
    inp = sim.get("inputs") or {}
    gear = sim.get("gear_source") or inp.get("gear_source") or "own"      # the run-level value can be "auto" (set picked by the engine); inputs only own/kit
    spells = ledger_mod.spell_engine(chosen)
    if not spells:
        used = "none"
    elif sim.get("spell_model_failed"):
        used = "legacy_single_filler"
    else:
        used = "spells"
    tot = led["totals"]
    rep.update({
        "unpriced_share_low": _share_num(tot["unpriced_share_low"]), "unpriced_share_high": _share_num(tot["unpriced_share_high"]),
        "excluded_share": _share_num(tot["excluded_share"]), "play_source": _play_source(sim, chosen), "gear_source": gear, "spell_model_used": used,
        "stale": stale, "stale_reasons": stale_reasons,
        "detection": _detection(sim, proposed, chosen, rep["engine"]["status"], bool(rep["engine"]["proposal_ambiguous"])),
        "dps_played": _engine_number(played.get("dps_played")) or _headline_dps(played), "dps_best_sourced": _engine_number(sim.get("dps_best_sourced")),
        "dps_best_incl_fallback": _engine_number(sim.get("dps_best_incl_fallback")),
        "comparison": {"headline_scenario": played.get("scenario"), "dps_rel_scope": "intra_engine_only", "gear_band": "kit" if gear == "kit" else "own",
                       "kit_engine": chosen if gear == "kit" else None,
                       "dps_model_units": num(played["dps"], "D", M("unit.model"), note="one column across engines: model units, same scenario and target; "
                                              "dps_rel has one reference per engine and cannot be read across engines"),
                       "play_note": "dps_rel is the ratio to the engine's own reference; compare builds of different engines on dps_model_units only "
                                    "when both have the same gear_band and a comparable ledger"},
    })
    rep["detail"]["ledger"], rep["detail"]["build_warnings"] = _ledger_public(led), bwarn      # detail stays private in a share (gateway allow-list)
    conf = rep["confidence"]
    lc = led["confidence"]
    # The headline flag reads the same fields as the ranking (``score.headline_confidence``, tools/rank_builds.py): the damage model's
    # ``interval.upper_unsourced_share`` (None until the damage session writes it), the ledger's unpriced_share_high, the interval flag and the unmeasured rate.
    di = played.get("damage_interval") or {}
    iv = (played.get("as_played") or {}).get("interval") or {}
    # the headline flag is the ranking's (tools/rank_builds.ledger_upper_of): the ledger of the P_played run, not of the requested scenario, whose
    # ledger stays in detail (its totals agree with detail.sources)
    if played is sim:
        led_played = led
    else:
        with _LOCK:         # the P_played sheet's own stances: the scenario's declared list is [] there and would count every stance as off
            p_stances = score.compute_sheet(build, scenario_mod.get(played["scenario"]))["context"]["stances"]
        led_played = ledger_mod.build_ledger(build, played, chosen, sheet_stances=p_stances)
    p_inp = played.get("inputs") or {}
    hc = score.headline_confidence(
        upper_share=di.get("upper_unsourced_share"), ledger_share=led_played["totals"]["unpriced_share_high"], interval_flag=iv.get("flag"),
        rank_point_unsafe=bool((played.get("rate_source") or {}).get("rank_point_unsafe")), overlaps=None,
        kit=(p_inp.get("gear_source") or gear) == "kit", stale=stale, input_level=str(p_inp.get("level") or inp.get("level") or "good"))
    cap = lambda lv: "medium" if lv == "high" else lv           # noqa: E731 - a report never says 'high': the model is not calibrated (ceiling medium)
    level = min(conf["level"], cap(lc["level"]), cap(hc["level"]), key=_LEVEL_ORDER.index)
    conf["level"] = level           # the ledger reasons live in detail.ledger.confidence.reasons: confidence.reasons stays catalogued text
    conf["ledger_level"] = lc["level"]
    share = None if hc["upper_unsourced_share"] is None else num(hc["upper_unsourced_share"], "D", SHARE_UNIT)
    conf.update({"headline_level": hc["level"], "upper_unsourced_share": share, "interval_flag": iv.get("flag"),
                 "rank_point_unsafe": bool((played.get("rate_source") or {}).get("rank_point_unsafe"))})
    rep["detail"]["headline_confidence"] = {"level": hc["level"], "reasons": hc["reasons"], "upper_unsourced_share": share,
                                            "ledger_share": _share_num(led_played["totals"]["unpriced_share_high"]),
                                            "upper_source": _upper_source(di.get("upper_unsourced_share"), led_played["totals"]["unpriced_share_high"]),
                                            "interval": {"low": num(iv["low"], "D", M("unit.model")), "high": num(iv["high"], "D", M("unit.model")),
                                                         "flag": iv.get("flag"), "basis": scrub_paths(str(iv.get("basis") or ""))} if iv else None}


def _upper_source(di_share, ledger_share) -> str:
    """Which input ``score.headline_confidence`` took the upper share from: the larger of the two counts, a tie goes to the damage interval."""
    if di_share is not None and (ledger_share is None or di_share >= ledger_share):
        return "damage_interval"
    return "ledger"


def _num(x: str):
    """A number quoted in an engine sentence, as a JSON number; the text itself when it is not one (``None``)."""
    try:
        return json.loads(x)
    except ValueError:
        return x


#: Engine confidence sentences (``score.confidence``) -> catalogue message. The engine writes English text; the service recognises each
#: sentence and swaps in the catalogue one, so the reason has a key and parameters. Sentences that quote the build name (the engine
#: contradiction checks) lose the name: it is user data and the report is shareable. An unrecognised sentence stays free text with no key.
_REASON_RULES = (
    (re.compile(r"^gear coverage low \(ratio ([^,]+), lines ([^)]+)\)$"),
     lambda m: M("confidence.gear_coverage", ratio=_num(m[1]), lines=_num(m[2]))),
    (re.compile(r"^engine detection ambiguous\b"), lambda m: M("confidence.engine_ambiguous")),
    (re.compile(r"^gear is the hypothetical reference kit of engine (\S+) \(level D\); the build's own gear had (\S+) line\(s\), ratio (\S+)$"),
     lambda m: M("confidence.gear_kit", engine=m[1], lines=_num(m[2]), ratio=_num(m[3]))),
    (re.compile(r"^engine (\S+) priced without a weapon \(no weapon_main on the sheet\)$"), lambda m: M("confidence.no_weapon", engine=m[1])),
    (re.compile(r"^skill grid missing: maximum skill ranks assumed$"), lambda m: M("confidence.no_skill_grid")),
    (re.compile(r"^engine (\S+) contradicts the build name \(.*\bsays tank\): ", re.S), lambda m: M("confidence.contradicts_tank", engine=m[1])),
    (re.compile(r"^engine (\S+) \(melee\) contradicts the build name \(.*\bsays caster\)$", re.S),
     lambda m: M("confidence.contradicts_caster", engine=m[1])),
    (re.compile(r"^engine (\S+) \(caster\) contradicts the build name \(.*\bsays melee\)$", re.S),
     lambda m: M("confidence.contradicts_melee", engine=m[1])),
    (re.compile(r"^engine (\S+) \(melee\) but (\d+)/(\d+) class levels are caster classes$"),
     lambda m: M("confidence.class_mix", engine=m[1], caster_levels=int(m[2]), total=int(m[3]))),
    (re.compile(r"^DPS interval wide \(upper/lower = ([^)]+)\)$"), lambda m: M("confidence.interval_wide", ratio=_num(m[1]))),
    (re.compile(r"^engine (\S+): the DPS model does not describe the build's role$"),
     lambda m: M("confidence.role_not_modelled", engine=m[1])),
    (re.compile(r"^skull thresholds are calibrated on a single melee anchor; role '([^']+)' is an extrapolation$"),
     lambda m: M("confidence.single_anchor", role=m[1])),
    (re.compile(r"^model not calibrated on post-81\.4 parses: relative numbers only$"), lambda m: M("confidence.not_calibrated")),
)


def reason_message(text) -> "M | str":
    """The catalogue message of one engine confidence reason, or the (path-scrubbed) text when the sentence is not known."""
    text = str(text)
    for rx, make in _REASON_RULES:
        m = rx.match(text)
        if m:
            return make(m)
    if "build name" in text:  # an unmatched contradiction sentence: never let the build name through
        text = re.sub(r"build name \(.*\)", "build name (...)", text, flags=re.S)
    return scrub_paths(text)


def _confidence(level: str, reasons) -> dict:
    """``{level, reasons, reasons_key, reasons_params}``: the three lists are parallel (``None`` key and ``{}`` params for free text)."""
    msgs = [reason_message(r) for r in reasons]
    out = put_list({"level": level}, "reasons", msgs)
    out["reasons_params"] = [dict(m.params) if isinstance(m, M) else {} for m in msgs]
    return out


def _public_warning(w) -> str | None:
    """A warning as it may leave the service: no filesystem path, and nothing about the optional KB reference corpus.

    The KB reference (``dps_rel_kb``) is not part of the report (src#maint-release-v1-plan-02-repo 5.3). When ``data/builds`` is absent
    the engine reports the pinned reference as failing to load, with the server's absolute path in the message; that warning is dropped here
    (it says nothing about the user's build) and any other absolute path is replaced by ``<path>``.
    """
    w = str(w)
    if "dps_rel_kb" in w and "pinned KB reference" in w:
        return None
    return scrub_paths(w)


def _skull(triple, evidence: str) -> dict:
    """The ``± 3 skulls`` tolerance is the melee-anchor error (evidence C); outside it the value is a hypothesis and gets no tolerance claim."""
    lo, mid, hi = triple
    note = M("note.skull_tolerance", tolerance=SKULL_TOLERANCE) if evidence == "C" else M("note.skull_no_tolerance")
    return num(mid, evidence, M("unit.skull"), lo=lo, hi=hi, note=note)


_PER_CAST = re.compile(r",?\s*[\d][\d,.]*/cast")


def _source_note(s: dict, spell_priced: bool = False) -> str:
    """Engine note of a source without per-cast damage figures: those are absolute model damage and carry no evidence letter.

    For a spell-priced caster the stale "NOT MODELLED: no rotation of actives" of the ``Actives`` row becomes what is true: the spell actives are
    priced in the spell rows and the other owned actives are listed as unpriced in the ledger."""
    note = _PER_CAST.sub("", s.get("note") or "").strip(" ,")
    if spell_priced and str(s.get("name", "")).startswith("Actives") and "NOT MODELLED" in note:
        return "spell actives are priced in the spell rows; other owned actives are not in the figure (see the ledger)"
    return note


def _source_evidence(s: dict, spell_priced: bool = False) -> str:
    """A row the engine says it does not model is a zero that is not a measurement: never above D.

    ``spell_priced``: the engine prices its damage through ``spells/`` (a caster whose spell model ran). Its ``Actives`` row is then a zero by
    construction (the actives are priced inside the spell rows) and the engine's "NOT MODELLED" note is stale for it: the row keeps its letter.
    """
    if "NOT MODELLED" in (s.get("note") or "") and not (spell_priced and str(s.get("name", "")).startswith("Actives")):
        return "D"
    if str(s.get("name", "")).startswith("Actives") and not s.get("dps"):
        return "D"          # a zero Actives term (caster_actives off, or no actives priced) is not a measurement
    return s["level"]


# --------------------------------------------------------------------------- compare
def _direction(a: float, b: float) -> str:
    if abs(a - b) <= EQUAL_EPS * max(abs(a), abs(b), 1.0):
        return "equal"
    return "b_higher" if b > a else "a_higher"


def _reach_span(band: dict) -> tuple:
    """The reach interval of a band, as the label shows it."""
    return (band["reach_lo"]["value"], band["reach_hi"]["value"])


def _compare_leveling_reaper(a: dict, b: dict) -> dict:
    """Per level band, the direction of the change of ``reach_reaper`` between A and B (never a ratio, never a verdict). Evidence D, uncalibrated."""
    out = {"status": "not_compared", "evidence": None, "uncalibrated": True, "validated": False, "reason": None, "bands": []}
    la, lb = a.get("leveling_reaper"), b.get("leveling_reaper")
    if not la or not lb or la["status"] != "computed" or lb["status"] != "computed":
        return put(out, "reason", M("compare.reaper.not_computed"))
    if la["points_profile"] != lb["points_profile"]:
        return put(out, "reason", M("compare.reaper.profiles", a=la["points_profile"], b=lb["points_profile"]))
    ba = {tuple(x["levels"]): x for x in la["bands"]}
    bb = {tuple(x["levels"]): x for x in lb["bands"]}
    for k in sorted(set(ba) & set(bb)):
        out["bands"].append({"levels": list(k), "direction": _direction(ba[k]["reach"]["value"], bb[k]["reach"]["value"]),
                             "label_a": ba[k]["label"], "label_b": bb[k]["label"], "evidence": "D",
                             "intervals_differ": _reach_span(ba[k]) != _reach_span(bb[k])})
    return put(dict(out, status="compared", evidence="D"), "reason", M("compare.reaper.compared"))


def _basis_mismatch(a: dict, b: dict) -> bool:
    """True when the headline dps_rel of the two reports is not on the same build-aware basis (a sheet-only fallback is another scale)."""
    sc = a["detail"]["scenario"]
    ba, bb = a["scenarios"][sc].get("basis"), b["scenarios"][sc].get("basis")
    return ba != bb or (ba is not None and ba != "build")


def compare(build_a, build_b, *, scenario: str = "P_reaper", engine: str | None = None, role: str | None = None,
            leveling_reaper: bool = False, reaper_points: str = "none") -> dict:
    """Relative comparison of two builds (``service/compare.schema.json``): direction and rank of the change per source, never a ratio.

    Each argument is a ``Build``, the bytes of a ``.DDOBuild`` or a ``report`` dict. Builds are compared only under the same engine
    and scenario (the relative index has one reference per engine, 00-DECISION 2.2); otherwise ``comparable`` is ``False`` with the reason.
    """
    reps = []
    for x in (build_a, build_b):
        reps.append(x if isinstance(x, dict) and x.get("kind") == "report"
                    else report(x, scenario=scenario, engine=engine, role=role, leveling_reaper=leveling_reaper, reaper_points=reaper_points))
    a, b = reps
    out = {"schema_version": SCHEMA_VERSION, "service_version": SERVICE_VERSION, "kind": "comparison", "absolute_reliable": False,
           "engine_version": a["engine_version"], "data_version": a["data_version"],
           "scenario": a["request"]["scenario"], "comparable": False, "reason": None, "engine": a["engine"]["value"],
           "overall": None, "skull_solo_current": None, "leveling_reaper": None, "sources": [], "only_in_a": [], "only_in_b": []}
    put_list(out, "notices", list(NOTICES) + [M("notice.compare_direction")])
    why = None
    if not (a["scored"] and b["scored"]):
        why = M("compare.reason.not_scored")
    elif a["engine"]["value"] != b["engine"]["value"]:
        why = M("compare.reason.engines", a=a["engine"]["value"], b=b["engine"]["value"])
    elif a["detail"]["scenario"] != b["detail"]["scenario"]:
        why = M("compare.reason.scenarios")
    elif a["engine_version"] != b["engine_version"] or a["data_version"] != b["data_version"]:
        why = M("compare.reason.versions")
    elif _basis_mismatch(a, b):
        why = M("compare.reason.basis")
    put(out, "reason", why)
    if why:
        return out
    out["comparable"] = True
    out["leveling_reaper"] = _compare_leveling_reaper(a, b)
    sc = a["detail"]["scenario"]
    da, db = a["scenarios"][sc]["dps_rel"], b["scenarios"][sc]["dps_rel"]
    overlap = not (da["hi"] < db["lo"] or db["hi"] < da["lo"])
    out["overall"] = {"direction": _direction(da["value"], db["value"]), "intervals_overlap": overlap,
                      "evidence": worst(da["evidence"], db["evidence"])}
    ka, kb = a["skull_held"]["solo_current"], b["skull_held"]["solo_current"]
    evidence_skull = worst(ka["evidence"], kb["evidence"])      # the tolerance exists only at level C (melee anchor)
    out["skull_solo_current"] = {"direction": _direction(ka["value"], kb["value"]),
                                 "within_tolerance": evidence_skull == "C" and abs(ka["value"] - kb["value"]) <= SKULL_TOLERANCE,
                                 "evidence": evidence_skull}
    def _pair(rows_a, rows_b):  # duplicate names are real (two proc rows of one name): pair them by closest value, not by position
        by_a, by_b = {}, {}
        for r in rows_a:
            by_a.setdefault(r["name"], []).append(r)
        for r in rows_b:
            by_b.setdefault(r["name"], []).append(r)
        pairs, lone_a, lone_b = [], [], []
        for name in sorted(set(by_a) | set(by_b)):
            xs, ys = by_a.get(name, []), by_b.get(name, [])
            cand = sorted((abs(x["value"]["value"] - y["value"]["value"]), i, k) for i, x in enumerate(xs) for k, y in enumerate(ys))
            used_a, used_b = set(), set()
            for _, i, k in cand:
                if i not in used_a and k not in used_b:
                    used_a.add(i)
                    used_b.add(k)
                    pairs.append((name, xs[i], ys[k]))
            lone_a += [name] * (len(xs) - len(used_a))
            lone_b += [name] * (len(ys) - len(used_b))
        return pairs, lone_a, lone_b
    pairs, lone_a, lone_b = _pair(a["detail"]["sources"], b["detail"]["sources"])
    deltas = [abs(rb["value"]["value"] - ra["value"]["value"]) for _, ra, rb in pairs]
    order = sorted(range(len(pairs)), key=lambda i: (-deltas[i], pairs[i][0]))
    for i in order:
        name, ra, rb = pairs[i]
        out["sources"].append({"name": name, "direction": _direction(ra["value"]["value"], rb["value"]["value"]),
                               "delta_rank": 1 + sum(1 for d in deltas if d > deltas[i]),     # competition ranking: ties share a rank
                               "rank_a": ra["rank"], "rank_b": rb["rank"],
                               "evidence": worst(ra["value"]["evidence"], rb["value"]["evidence"])})
    out["only_in_a"] = sorted(lone_a)
    out["only_in_b"] = sorted(lone_b)
    return out
