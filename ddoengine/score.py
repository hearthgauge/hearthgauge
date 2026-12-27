"""Normed build score: DPS_rel, DPS interval, EHP, skulls held and a viability verdict, per scenario.

``score(build)`` combines ``stats.compute`` (stat sheet), ``damage.relative`` (DPS relative to a reference of the
same engine) and ``survival.evaluate`` (EHP, skulls held, guards) under the normed scenarios of ``scenario.py``
(P0, P_reaper, P_boss). It is deterministic: no randomness, no clock, no network.

What the numbers mean
---------------------
* ``dps_rel`` is the modelled DPS divided by the DPS of a REFERENCE of the same engine, both computed with the same
  formulas, scenario, rotation and parameters (damage/, src#maint-synthese §5.3). It is NOT a parse and the
  engine model has no calibration on post-81.4 parses (``damage.ABSOLUTE_RELIABLE`` is False).
* ``dps_rel`` is relative to the synthetic reference profile of ``damage.ENGINES[engine]['ref']`` (the scale on
  which survival.py's skull thresholds are calibrated). The former secondary figure ``dps_rel_kb`` (vs a pinned
  community build) was removed in v1: the report path reads no corpus.
* The DPS interval ``[dps_rel_lo, dps_rel_hi]`` is the envelope of the model's own uncertain choices
  (``damage._ALT_PARAMS``: imbue crits, off-hand doublestrike cap, spell crit form, alacrity cap, attack cycle, helpless,
  ki and EB variants, sneak uptime 0/1, DR on all terms), taken one parameter at a time. It is not a symmetric +-x %.
* Evidence levels follow the contract: E exact, M modelled, C calibrated, D default. A number carries the WORST level
  of the terms that contribute to it.

Verdict thresholds (``THRESHOLDS``, level C since the 06/11/2026 calibration)
-----------------------------------------------------------------------------
The verdict is the worst of a survival axis and a damage axis (damage axis skipped for tank and healer engines), capped
by the hard guards of the guard policy and by the gear-adequacy rule. It lists its ``reasons``. The skull and DPS_rel bounds
were fitted on a TRAIN split of author-claim labels and checked on a held-out TEST split (src#maint-viability-labels,
src#maint-notes-viability, ``python -m ddoengine.score --viability``); ``LEGACY_THRESHOLDS`` keeps the previous level-D guesses.
"""
from __future__ import annotations

import functools
import hashlib
import json
import re
from pathlib import Path
import warnings

from . import damage, gear, reaper, scenario as scenario_mod, stats, survival

ROOT = Path(__file__).resolve().parent.parent
PKG = Path(__file__).resolve().parent

from . import buildmodel as _buildmodel

DEFAULT_SCENARIOS = ("P0", "P_reaper", "P_boss")
LEVEL_ORDER = {"E": 0, "M": 1, "C": 2, "D": 3}

# --------------------------------------------------------------------------- verdict thresholds
#: Thresholds of the verdict BEFORE the 06/11/2026 calibration (all level D guesses). Kept so the "before" columns of the
#: calibration report can be re-derived (``verdict(..., thresholds=LEGACY_THRESHOLDS)``) and so a caller can ask for the old
#: behaviour. The legacy behaviour also needs ``guard_policy="legacy"`` and ``gear_cap=False``, which this dict sets.
LEGACY_THRESHOLDS = {
    "skull_viable_mid": 6, "skull_viable_lo": 4, "skull_dead_mid": 3, "skull_dead_hi": 4,
    "dps_rel_viable": 0.5, "dps_rel_dead_hi": 0.25, "guard_policy": "legacy", "gear_cap": False,
}

#: [C] Verdict thresholds CALIBRATED on build labels (src#maint-viability-labels, notes in src#maint-notes-viability): fitted
#: on the TRAIN split (sha256 of the build id, 70 %) of the 107 KB builds under P_reaper, evaluated on the held-out TEST
#: split. They are the pooled-over-roles fit; THRESHOLDS_BY_ROLE overrides them for a role only when that role has enough
#: labelled builds in TRAIN (none does at the time of writing). Re-derive with ``python -m ddoengine.score --viability``.
#: What they mean: "viable" = the build's modelled solo-current skull and DPS_rel are at least those of the builds whose
#: authors present them as endgame and that rank above every build the authors present as leveling-only; it is NOT
#: "holds Reaper 6". Evidence level C (calibrated on named data, small n: read the residuals in src#maint-notes-viability).
THRESHOLDS = {
    # Survival axis, on the solo_current skull interval (lo, mid, hi) of survival.evaluate.
    "skull_viable_mid": 2,
    "skull_viable_lo": 0,
    "skull_dead_mid": 0,
    "skull_dead_hi": 1,
    # Damage axis, on DPS_rel (vs the synthetic reference of the engine). hi = upper bound of the model's interval.
    # [C] 0.6 -> 0.5 on 06/11/2026 (F1 fix, damage._best_element no longer prices Positive / Repair / Rust as a nuke): the endgame-labelled
    # healer df77d066 fell from DPS_rel 1.34 to 0.56 and the pooled TRAIN fit moved to a single plateau at 0.5 (cost 0.0645, the same minimum
    # as before; held-out TEST cost 0.4306 and the adequate false-viable set [ee6a93b8] unchanged). Only two KB builds change verdict
    # (df77d066, b8f11c19: fragile -> viable). Re-derive with ``python -m ddoengine.score --viability``.
    # [C] 08/11/2026, round 4 (tier 1 prices the caster spell list, damage.MODEL_VERSION 3.4-caster-sheet): the TRAIN refit was
    # re-run and KEPT at 0.5. TRAIN no longer has a unique minimum: dps_rel_viable 0.5 and 0.6 both cost 0.0484 (3 endgame
    # builds called not viable, 0 fragile; plateau of 3 grid points {0.5/0.5, 0.6/0.5, 0.6/0.6} for viable/dead_hi), and no
    # labelled adequate-gear TRAIN build has a DPS_rel in [0.5, 0.6), so TRAIN cannot tell them apart; the 0.6 of
    # ``fit_thresholds`` is the median tie-break of the plateau, not a finding. Held-out TEST (adequate gear, n=11) prefers 0.5
    # (cost 0.403 against 0.431: 415f0e34, an endgame-labelled caster at DPS_rel 0.57, would go from viable to fragile), and
    # 0.6 would also move b8f11c19 (warlock-eb, unlabelled, 0.51) from viable to fragile: 44 viable -> 42 of the 107 KB builds.
    # TEST was used as a check, not as the reason: the reason is that nothing in TRAIN supports moving. Evidence: src#maint-notes-viability
    # "Round 4 refit decision". Re-derive with ``python -m ddoengine.score --viability``.
    # [C] 17/11/2026, round 7 integration (spells.py windows / per-spell CL, damage D1-D12, stats exports; MODEL_VERSION 3.5-r7-weapon): the TRAIN refit moved. The
    # shipped 0.5 / 0.5 costs 0.149 on the adequate TRAIN labels, the minimum is 0.0484 on a plateau {0.6/0.6, 0.7/0.6}; the LOWEST of the plateau is
    # shipped (0.6 / 0.6, the same choice as the round 4 decision: nothing in TRAIN supports going higher). Held-out TEST is a check, not the reason.
    # The generator's feasibility gate moves with it: the negative control must be re-measured (src#maint-round7-integration).
    "dps_rel_viable": 0.6,
    "dps_rel_dead_hi": 0.6,
    # Hard-guard policy: "legacy" = survival.py's HP/PRR floor and role ranges cap at fragile (player norms, level D);
    # "fort" = only the sourced crit-immunity floor below caps at fragile, for the roles in ``fort_hard_roles``;
    # "none" = every guard is informative only.
    "guard_policy": "fort",
    # [M] Fortification needed so that a CR-37 monster that has sneak dice cannot crit: wiki Fortification, crit chance
    # = 1 - (fort - bypass)/100 with bypass = monster CR, hence fort >= 100 + CR. CR 37 = Legendary quest ceiling used as
    # scenario.P_boss target cr (36) + 1. 'Legendary Power' (quest level >= 35) adds an unquantified amount: a lower bound.
    "fort_floor": 137.0,
    "fort_hard_roles": ("melee", "tank"),
    # A verdict "not viable" needs adequate gear: with missing gear every number is a lower bound, and a lower bound
    # cannot prove that a build is not viable (it can only prove that it is). True = cap at fragile in that case.
    "gear_cap": True,
    # Engines judged on survival only (their job is not damage).
    "damage_exempt_engines": ("tank", "healer"),
    # Gear coverage under which every number is a lower bound (stats.py coverage["gear"]).
    "gear_ratio_min": 0.8,
    "gear_lines_min": 15,
    # Engine ambiguity: second-best family score / best family score above this = ambiguous.
    "engine_ambiguity_ratio": 0.75,
    # Interval width: dps_rel_hi / dps_rel_lo above this = wide.
    "interval_wide_ratio": 2.0,
}
#: [C] Per-role overrides of THRESHOLDS (role in melee / ranged / caster / tank), filled by the calibration only when a
#: role has at least VIABILITY_ROLE_MIN_POS positive and VIABILITY_ROLE_MIN_NEG negative labelled TRAIN builds.
THRESHOLDS_BY_ROLE: dict = {}
VIABILITY_ROLE_MIN_POS = 8
VIABILITY_ROLE_MIN_NEG = 5
#: Evidence level of the verdict when the fitted viable bounds decide (C). It is worse when something else decided:
#: D for a "not viable" call by the dead bounds (3 TRAIN negatives with adequate gear do not identify them), for an
#: engine exempt from the damage/survival axes (only level-D guards decide), for a legacy guard, for the fortification
#: floor (it rests on the default CR 37, level D) and for a gear-cap override. See ``verdict``.
VERDICT_LEVEL = "C"

# Legacy hard guards (guard_policy "legacy"): defensive guards that CAP the verdict at "fragile" when they fail
# (survival.run_guards names, matched by prefix). Player norms, not game rules (level D): see src#maint-notes-viability.
HARD_GUARDS = {
    "melee": ("plancher PV et PRR", "fourchette de défense"),
    "ranged": ("plancher PV et PRR",),
    "tank": ("plancher PV et PRR", "fourchette de défense"),
    "caster": ("fourchette de défense",),
}
#: English names of the survival.py guards (their own names are French), matched by prefix.
GUARD_NAMES_EN = {
    "plancher PV et PRR": "HP/PRR floor", "fourchette de défense": "defence range", "immunité aux crits": "crit immunity",
    "fort bypass offensif": "offensive fort bypass", "MRR sous le cap": "MRR under armour cap", "Intimidate du tank": "tank Intimidate",
}


#: English text of the survival.py guards (their own rule and source strings are French), matched by guard-name prefix [D].
GUARD_TEXT_EN = {
    "plancher PV et PRR": ("HP >= 2000 and PRR >= 200",
                           "community-author-32, 08/12/2025, forum thread 24634 [player] (low bar for ranged DPS, applied to every role)"),
    "immunité aux crits": ("Fortification >= 310 %",
                           "community-author-24, Google Doc quoted by the survival/heal research note section 8.2 [player] (player norm, not a formula)"),
    "fort bypass offensif": ("Fort Bypass >= 175 (range 175-200)",
                             "forum thread 31059, 10/2026 (community players) [player]"),
    "MRR sous le cap": ("MRR <= armour cap (50 cloth, 100 light)", "wiki Magical_Resistance_Rating, copy of 04/03/2026 (U78)"),
    "Intimidate du tank": ("Intimidate >= 120", "forum thread 28077 [player] (barbarian tank)"),
}
#: English source of the role-range guard ('fourchette de défense'), by role.
RANGE_SOURCE_EN = {
    "melee": "defence research note section 4.2 / synthesis section 5.5: capable R10 melee DPS, HP 5000-7000, PRR 285-400, "
             "MRR 130-170, dodge 30-48 %, fort 310-380 % [player] (values of builds that hold, not an official threshold)",
    "caster": "defence research note section 4.2: pure casters HP 3000-4500, PRR 100-220, MRR capped at 100 in light armour [player]",
    "tank": "defence research note section 4.2: raid tanks HP 7000-9000, PRR 400-500+, MRR 260-300+, fort 420 [player]",
}


def guard_rule_source_en(g: dict) -> tuple:
    """(rule, source) of a survival guard in English. Unknown guards fall back to their own text."""
    name = g.get("name", "")
    for fr, (rule, src) in GUARD_TEXT_EN.items():
        if name.startswith(fr):
            if fr == "MRR sous le cap" and "pas de cap" in str(g.get("rule")):
                rule = "no cap (medium/heavy armour)"
            return rule, src
    if name.startswith("fourchette de défense"):
        role = name[name.find("(") + 1:name.find(")")] if "(" in name else ""
        rule = g.get("rule")
        if not str(rule).isascii():
            rule = "no range for this role"
        elif str(rule).startswith("pas de fourchette"):
            rule = "no range for this role"
        return rule, RANGE_SOURCE_EN.get(role, "-")
    return g.get("rule"), g.get("source")


def guard_name_en(name: str) -> str:
    """English name of a survival guard ('fourchette de défense (melee)' -> 'defence range (melee)')."""
    for fr, en in GUARD_NAMES_EN.items():
        if name.startswith(fr):
            return en + name[len(fr):]
    warnings.warn(f"survival guard {name!r} has no English name in GUARD_NAMES_EN: add one", stacklevel=2)
    return name


ROLE_OF_ENGINE = {
    "tank": "tank", "healer": "caster", "caster": "caster", "caster-cold": "caster", "dc-caster": "caster",
    "warlock-eb": "caster", "ki-caster": "melee",
    "bow": "ranged", "crossbow": "ranged", "repeater": "ranged", "thrower": "ranged",
}

# --------------------------------------------------------------------------- KB references
#: Minimum number of complete KB builds of an engine to define a KB reference.
KB_MIN_POOL = 3
#: A KB build is "complete" (usable as reference) when level 36, gear lines >= KB_MIN_LINES and resolved ratio >= 0.95.
KB_MIN_LINES = 30
KB_MIN_RATIO = 0.95
#: Reference real builds, pinned (data/builds ids) and RE-PINNED on 06/11/2026 after the review of wave 2 [D]. Rule: among
#: the complete KB builds of the engine (``kb_candidates``), the one with the LOWER MEDIAN modelled DPS_total under P0.
#: The KB is made of published end-game builds of mixed quality, so the reference is a "typical published build", not a
#: meta ceiling. Used by the private KB tools only (catalog seeds, objectives); the report path never reads them.
#: The pins are FROZEN: they do not follow a growing KB or an engine change by themselves (the first pin of 06/11 had
#: drifted two engines off the median within hours, as stats.py and gear.py changed). Re-derive with
#: ``python -m ddoengine.score --references``; TestReferences.test_pinned_references_follow_the_rule fails when a pin
#: drifts more than REFERENCE_RANK_TOLERANCE ranks from the lower median.
REFERENCE_BUILDS: dict[str, str] = {
    # engine: (data/builds id)  pool size and model DPS_total under P0 at re-pin time (06/11/2026)
    "caster": "e1294b38-b13e-4c12-a6c8-222250f8c2e6",      # pool 13, 10594 (re-pinned 29/11/2026, round 8 engine package E: Harm cap + half-damage save default and the structural ki / melee / tank engine rules moved df77d066 12004 -> 6850 and the pool; before: df77d066 (17/11/2026, round 7 integration))
    "handwraps": "e963f69e-c3a4-4a1a-9727-b62ff7908a4b",   # pool 4, 6517 : "Razorclaw Shifter: Barbarianx20"
    "ki-caster": "d386b9ea-5b78-4880-8dfe-bb167ec66025",   # pool 5, 1666 (pinned 29/11/2026, round 8: ki casters are one engine since package E; the ki model is unvalidated, so this is a typical KB ki build, not a calibration anchor)
    "melee-snb": "c44e9a0f-e2ec-407b-9f4d-e40c9c378dff",   # pool 7, 4160 : lower median of the pool
    "melee-swf": "70060d2d-8719-4c99-ab82-643ff4f177c0",   # pool 8, 4684 : "SWF Rapier Barb"
    "melee-thf": "e1cb50dc-6a2c-4d43-bd20-23d1883f35aa",   # pool 3, 2290 : lower median of the pool
    "melee-twf": "48dfa698-3632-4188-9cbd-fdae36dcf3e3",   # pool 4, 6827 : "The Full Meta Alchemist"
    "tank": "0ba4de0c-8ea6-4b29-8207-138155fb9ee4",        # pool 5, 1023 (pinned 29/11/2026, round 8: shield kit rule of package E; a Bard tank, lower median of 5)
    "thrower": "2d9797bb-0d5d-43c1-b1cd-fb2bcdf6b0f5",     # pool 3, 3666 : "WIP: Sunflask thrower endgame raider"
    "warlock-eb": "053fdb9a-adb4-4453-b01a-9f7f86d15ae7",  # pool 4, 776 : "Leveling Duergar ES Warlock"
    # No reference (fewer than KB_MIN_POOL complete builds): bow, crossbow, repeater, caster-cold, healer, and dc-caster since 2026-12-24 (its pin 8baa3f7d was
    # rebuilt by its author as a plain caster: pool 2). For them dps_rel_kb is None and only the synthetic reference is used.
}
#: Allowed distance (in ranks of the sorted pool) between a pin and the lower median before the test calls it drifted [D].
REFERENCE_RANK_TOLERANCE = 1

#: Directory of the KB builds, captured at import so pinned references resolve even if buildmodel.BUILDS_DIR is patched.
KB_DIR = _buildmodel.BUILDS_DIR


def compute_sheet(build, sc: dict) -> dict:
    """StatSheet of a build; imported .DDOBuild files use ddobuild_import.compute (embedded item fallbacks) when available."""
    if (build.raw or {}).get("embedded_items"):
        try:
            from . import ddobuild_import
            return ddobuild_import.compute(build, sc)
        except ImportError:
            pass
    return stats.compute(build, sc)


# --------------------------------------------------------------------------- small helpers
#: Modules whose content can change a score or a simulated parse (validate.py, generate.py... cannot). Pinned by ``tools/engine_pin.py`` (not hashed
#: into ``engine_version`` any more: see ENGINE_REVISION). Bump REPORT_REVISION by hand when what the engine feeds the report changes in text or shape without
#: another ENGINE_FILES edit (the service layer, ``reaper_leveling`` labels, the message catalogue). 2026-11-21: "1.3" = schema 1.3 of the
#: report (English messages with ``*_key`` fields, ``rules`` block, ``freshness`` stamp; API-14, API-15, API-16). 2026-11-21: "1.3.1" = the same
#: schema with catalogued confidence reasons (``reasons_key``), ``freshness.message_key``, engine and role names, parameterised ``rule.meta.*``.
REPORT_REVISION = "1.4.1"
ENGINE_FILES = ("buildmodel", "cache", "corrections", "damage", "ddobuild_import", "effects", "gear", "itemdamage", "reaper", "scenario", "score",
                "simparse", "stats", "survival")
#: Tracked data files outside data/cache that an ENGINE_FILES module reads at run time to produce a figure (video round 2026-11-20: the local
#: corrections of upstream data; engine loop 88, 2026-12-16: the gear alias and extra-item tables, the reference kits, the survival anchors, the
#: per-family DPS factors, the weapon imbue table and the target profiles). ``tests/engine/test_engine_version_coupling.py`` scans the data paths
#: of the ENGINE_FILES modules and fails on a file that is neither listed here nor exempted there with a reason.
ENGINE_DATA_FILES = (
    ROOT / "data" / "data-corrections.json",
    ROOT / "data" / "gear-aliases.json",
    ROOT / "data" / "items-extra.json",
    ROOT / "data" / "gear-reference-kits.json",
    ROOT / "data" / "anchors.json",
    ROOT / "data" / "calibration" / "family-dps-factors.json",
    ROOT / "data" / "actives" / "imbues.json",
    ROOT / "data" / "spells" / "compendium.json",
) + tuple(sorted((ROOT / "data" / "targets").glob("*.json")))


#: Explicit revision of what the engine computes. ``engine_version()`` hashes it, no longer the bytes of ENGINE_FILES, so moving or renaming code
#: does not invalidate the caches and the published stamps. Bump it by hand, in the same commit, when a score, a sheet or a parse changes on
#: purpose. ``tests/engine/test_engine_version_coupling.py`` fails when ENGINE_FILES change without ``tools/engine_pin.py update`` and when
#: the golden of ``tools/engine_digest.py`` was computed under another revision.
ENGINE_REVISION = "2026-12-27.67"

#: Stamps published before the decoupling, kept while nothing they depend on has moved: ``{(ENGINE_REVISION, data fingerprint): stamp}``.
#: ``2e3c731e5904ee43`` is the byte-hash stamp of the ``feature-freeze-1`` engine on the data of 2026-11-18 (fingerprint ``b9f52a6f92aeabfa``).
#: The published rankings, KB rows and gear sets carry it, so they stay fresh through a pure refactor. A revision bump or a data refresh leaves
#: this table and gives a new hash, as intended. Never add an entry by hand except to pin a stamp that is already published.
LEGACY_STAMPS = {("2026-12-02.1", "b9f52a6f92aeabfa"): "2e3c731e5904ee43"}


def data_fingerprint() -> str:
    """Hash of the data the engine reads (the DDO Builder data behind data/cache and the files of ENGINE_DATA_FILES), 16 hex. Two installations
    with the same data give the same hash: file dates, the build time of the cache and the line endings of the checkout do not count."""
    h = hashlib.sha256()
    meta = ROOT / "data" / "cache" / "meta.json"
    if meta.exists():
        doc = json.loads(meta.read_text(encoding="utf-8"))
        sources = {k: [v.get("files"), v.get("bytes")] for k, v in (doc.get("fingerprint") or {}).items()}
        h.update(json.dumps([doc.get("version"), sources, doc.get("counts")], sort_keys=True).encode())
    for f in ENGINE_DATA_FILES:              # an edit of any of these must invalidate scores and parse caches
        if f.exists():
            h.update(f.name.encode())
            h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


@functools.lru_cache(maxsize=1)
def engine_version() -> str:
    """Hash of ENGINE_REVISION and of the data the engine reads: changes when the model is bumped on purpose or when its data change, not
    when the source files are reorganised. A pair listed in LEGACY_STAMPS returns its published stamp unchanged."""
    fp = data_fingerprint()
    legacy = LEGACY_STAMPS.get((ENGINE_REVISION, fp))
    if legacy:
        return legacy
    h = hashlib.sha256()
    h.update(b"engine-revision:" + ENGINE_REVISION.encode())
    h.update(fp.encode())
    return h.hexdigest()[:16]


def worst(levels) -> str:
    """Worst evidence level (E < M < C < D) of an iterable; 'D' if empty."""
    levels = [x for x in levels if x in LEVEL_ORDER]
    return max(levels, key=LEVEL_ORDER.get) if levels else "D"


def _dps_rel_level(rel: dict) -> str:
    """Worst level among the DPS terms that are non zero in the build or in the reference."""
    terms = {k for k in set(rel["terms_build"]) | set(rel["terms_ref"]) if rel["terms_build"].get(k) or rel["terms_ref"].get(k)}
    return worst(rel["levels"].get(k, "D") for k in terms) if terms else "D"


# --------------------------------------------------------------------------- EHP
def ehp_at(sheet: dict, skull: int, role: str | None = None) -> dict:
    """EHP (mixed, physical, magical) at a skull 0..10 with the survival.py formulas; skull 0 = Reaper off (T = 1)."""
    p = survival.resolve_params({"role": role} if role else None)
    inp = survival.read_inputs(sheet, p)
    hp_tot = inp["hp"] + inp["temp_hp"]
    m = survival.mitigation(inp, skull, p["phi"], p)
    t = reaper.dmg_taken(skull)
    return {"skull": skull, "mix": hp_tot / (t * m["mix"]), "phys": hp_tot / (t * m["phys"]),
            "mag": hp_tot / (t * m["mag"]), "hp_total": hp_tot, "phi": p["phi"], "level": "C"}


def _ehp_curve(sheet: dict, skulls, role: str | None, surv: dict) -> list:
    """``[ehp_at(sheet, s, role) for s in skulls]``, read from the tables of ``surv`` (the ``survival.evaluate`` result of the same sheet and
    role: same params, same formulas) with the sheet inputs read once; a skull outside the tables goes through ``ehp_at``."""
    p = survival.resolve_params({"role": role} if role else None)
    inp = survival.read_inputs(sheet, p)
    hp_tot = inp["hp"] + inp["temp_hp"]
    return [{"skull": s, "mix": surv["ehp"][s], "phys": surv["ehp_phys"][s], "mag": surv["ehp_mag"][s], "hp_total": hp_tot,
             "phi": p["phi"], "level": "C"} if s in surv["ehp"] else ehp_at(sheet, s, role) for s in skulls]


# --------------------------------------------------------------------------- verdict
_RANK = {"viable": 0, "fragile": 1, "not viable": 2}


def thresholds_for(engine: str, thresholds: dict | None = None) -> dict:
    """Effective thresholds: THRESHOLDS, then the calibrated override of the engine's role, then the caller's overrides."""
    role = ROLE_OF_ENGINE.get(engine, "melee")
    return {**THRESHOLDS, **THRESHOLDS_BY_ROLE.get(role, {}), **(thresholds or {})}


def survival_axis(skull: tuple, th: dict) -> str:
    """Survival axis ('viable' | 'fragile' | 'not viable') from the solo_current skull interval (lo, mid, hi)."""
    lo, mid, hi = skull
    if mid < th["skull_dead_mid"] or hi < th["skull_dead_hi"]:
        return "not viable"
    if mid >= th["skull_viable_mid"] and lo >= th["skull_viable_lo"]:
        return "viable"
    return "fragile"


def damage_axis(dps: dict, th: dict) -> str:
    """Damage axis from DPS_rel {"mid","lo","hi"}: None is 'fragile' (no reference), hi under the dead bound is 'not viable'."""
    if dps.get("mid") is None:
        return "fragile"
    if dps["hi"] < th["dps_rel_dead_hi"]:
        return "not viable"
    return "viable" if dps["mid"] >= th["dps_rel_viable"] else "fragile"


def _failed_hard_guards(role: str, guards: list, th: dict, exempt: bool = False) -> tuple:
    """(hard failures, soft failures) among the guards under the guard policy of ``th``: lists of (guard, text).

    ``exempt`` = tank/healer engine: no labelled build can calibrate them (2 tank and 3 healer engines in the KB), so
    their legacy role guards (level D) stay hard whatever the policy.
    """
    policy = th.get("guard_policy", "legacy")
    hard, soft = [], []
    legacy = HARD_GUARDS.get(role, ()) if (policy == "legacy" or exempt) else ()
    for g in guards:
        if g.get("ok") is not False:
            continue
        if legacy and g["name"].startswith(legacy):
            hard.append((g, f"{guard_name_en(g['name'])} ({guard_rule_source_en(g)[0]})"))
        else:
            soft.append((g, guard_name_en(g["name"])))
    if policy == "fort" and role in th.get("fort_hard_roles", ()):
        for g in guards:
            val = g.get("value")
            if g["name"].startswith("immunité aux crits") and isinstance(val, (int, float)) and val < th["fort_floor"]:
                hard.append((g, f"crit immunity: Fortification {val:g} % < {th['fort_floor']:g} % (= 100 + CR 37, wiki Fortification)"))
                soft = [x for x in soft if x[0] is not g]
    return hard, soft


def _verdict_survival_axis(engine, th, surv, tank, role, exempt, guards, reasons: list):
    """Survival axis of the verdict: ``(s_ax, guards)``; appends its reasons (a tank verdict also relaxes the non-crit guards)."""
    lo, mid, hi = surv
    use_tank = bool(tank) and role == "tank" and tank.get("scored")
    if use_tank:
        # Round 7 (design 2.6 E7): a tank is judged by what a tank does, EHP_time and TTL at the raid skull
        # (survival.tank_verdict); the static hp / prr / mrr / fort ranges are warnings, not a verdict.
        s_ax = tank["verdict"]
        reasons.append(f"tank: EHP_time {tank['ehp_time']:,.0f} (needs {tank['threshold']:,.0f}) and TTL {tank['ttl']:.1f} s (needs {tank['t_pull']:.1f} s) "
                       f"at R{tank['skull']} -> {s_ax}")
        if tank.get("guard_warnings"):
            reasons.append("static role ranges (warnings only, level D): " + "; ".join(tank["guard_warnings"]))
        guards = [dict(g, ok=True) if g.get("ok") is False and not str(g.get("name", "")).startswith("immunité aux crits") else g for g in guards]
    elif exempt:
        # [D] For tank/healer the skull margin scales with the build's own DPS (survival.margins), which is not the
        # role's job: the axis starts at "viable" and only the role guards below can lower it.
        s_ax = "viable"
        reasons.append(f"survival: skull held R{lo}/R{mid}/R{hi} is NOT used for engine {engine} (margin scales with DPS); "
                       "role guards decide")
    else:
        s_ax = survival_axis(surv, th)
        if s_ax == "not viable":
            reasons.append(f"survival: skull held R{lo}/R{mid}/R{hi} (lo/mid/hi) is under R{th['skull_dead_mid']} mid or R{th['skull_dead_hi']} hi")
        elif s_ax == "viable":
            reasons.append(f"survival: skull held R{lo}/R{mid}/R{hi} reaches R{th['skull_viable_mid']} mid (lo >= R{th['skull_viable_lo']})")
        else:
            reasons.append(f"survival: skull held R{lo}/R{mid}/R{hi} is between the dead and viable thresholds")
    return s_ax, guards


def _verdict_damage_axis(engine, th, dps, exempt, reasons: list) -> str:
    """Damage axis of the verdict; appends its reason."""
    if exempt:
        d_ax = "viable"
        reasons.append(f"damage: not judged for engine {engine}")
    else:
        d_ax = damage_axis(dps, th)
        if dps.get("mid") is None:
            reasons.append("damage: DPS_rel unavailable (reference DPS is zero)")
        elif d_ax == "not viable":
            reasons.append(f"damage: DPS_rel upper bound {dps['hi']:.2f} < {th['dps_rel_dead_hi']}")
        elif d_ax == "fragile":
            reasons.append(f"damage: DPS_rel {dps['mid']:.2f} < {th['dps_rel_viable']}")
        else:
            reasons.append(f"damage: DPS_rel {dps['mid']:.2f} >= {th['dps_rel_viable']}")
    return d_ax


def _verdict_gear_cap(overall: str, gear_ok: bool, th: dict, exempt: bool, reasons: list) -> str:
    """Cap at fragile when the gear is unresolved (numbers are lower bounds); appends the reason."""
    if not gear_ok and th.get("gear_cap") and exempt and overall == "viable":
        overall = "fragile"
        reasons.append("gear unresolved or missing: no axis was measured for this engine (guards only): capped at fragile (unproven)")
    elif not gear_ok:
        if th.get("gear_cap") and overall == "not viable":
            overall = "fragile"
            reasons.append("gear unresolved or missing: DPS, EHP and skull are lower bounds, which cannot prove a build is not "
                           "viable: capped at fragile (unproven)")
        else:
            reasons.append("gear unresolved or missing: DPS, EHP and skull are lower bounds, the verdict may be too severe")
    return overall


def verdict(engine: str, dps: dict, surv: dict, guards: list, coverage: dict | None = None,
            thresholds: dict | None = None, tank: dict | None = None) -> dict:
    """Viability verdict ('viable' | 'fragile' | 'not viable') with the reasons, from DPS and survival results.

    ``dps``: {"mid","lo","hi"} of DPS_rel; ``surv``: skull interval (lo, mid, hi) of solo_current; ``guards``:
    survival.run_guards output. Survival axis and damage axis are combined by taking the worse one; thresholds are the
    calibrated ones (see THRESHOLDS), overridable.
    """
    th = thresholds_for(engine, thresholds)
    reasons = []
    lo, mid, hi = surv
    role = ROLE_OF_ENGINE.get(engine, "melee")
    exempt = engine in th["damage_exempt_engines"]
    s_ax, guards = _verdict_survival_axis(engine, th, surv, tank, role, exempt, guards, reasons)
    failed, soft = _failed_hard_guards(role, guards, th, exempt)
    if failed:
        reasons.append("hard guard failed: " + "; ".join(t for _, t in failed))
        if s_ax == "viable":
            s_ax = "fragile"
    if soft:
        reasons.append("soft guard failed (no effect on the verdict): " + "; ".join(t for _, t in soft))
    d_ax = _verdict_damage_axis(engine, th, dps, exempt, reasons)
    overall = max((s_ax, d_ax), key=_RANK.get)
    level_reasons = []
    if exempt:
        level_reasons.append("tank/healer: only the legacy role guards decide")
    if th.get("guard_policy") == "legacy":
        level_reasons.append("legacy guard policy")
    if failed:
        level_reasons.append("a hard guard decided (legacy floor or fortification floor on default CR 37)")
    if not exempt and "not viable" in (s_ax, d_ax):
        level_reasons.append("dead bounds decided (fitted on 3 TRAIN negatives)")
    cov = (coverage or {}).get("gear") or {}
    gear_ok = _gear_ok(cov, th)
    overall = _verdict_gear_cap(overall, gear_ok, th, exempt, reasons)
    return {"verdict": overall, "survival_axis": s_ax, "damage_axis": d_ax, "reasons": reasons,
            "level": "D" if level_reasons else VERDICT_LEVEL, "level_reasons": level_reasons, "gear_adequate": gear_ok,
            "thresholds": {k: th[k] for k in th}}


def _guard_en(g: dict) -> dict:
    """A survival guard with English name, rule and source (the French originals are not exported)."""
    rule, src = guard_rule_source_en(g)
    return dict(g, name_en=guard_name_en(g["name"]), rule=rule, source=src)


def _gear_ok(cov: dict, th: dict) -> bool:
    """True when the gear coverage is good enough for the numbers not to be lower bounds."""
    ratio, lines = cov.get("ratio"), cov.get("lines")
    if not (ratio is not None and lines is not None and ratio >= th["gear_ratio_min"] and lines >= th["gear_lines_min"]):
        return False
    rk = cov.get("reference_kit")
    if rk and rk.get("applied", True):
        return False    # a reference kit (gear.resolve_reference_kit, level D) is an assumption, not proven gear
    return gear.gear_grade_ok(cov)    # also requires an endgame grade when the coverage carries a profile


# --------------------------------------------------------------------------- confidence
#: Name keywords and classes used to flag an engine that contradicts the build's declared role [D] (heuristic; the fix of
#: the detection itself belongs to damage.detect_engine, not to this module).
_TANK_NAME = re.compile(r"\btank(?:y|ing|s)?\b|\boff-?tank\b", re.I)    # [D] 'tanky' added round 8 (audit: a 'Tanky ...' title was not read as a tank name)
_CASTER_NAME = re.compile(r"\bcasters?\b|\bnuker\b|\bmage\b|\bwizard\b|\bsorc(?:erer)?\b", re.I)
_MELEE_NAME = re.compile(r"\bmelee\b|\bTWF\b|\bTHF\b|\bSWF\b|\bSnB\b", re.I)
_CASTER_CLASSES = {"Wizard", "Sorcerer", "Favored Soul", "Cleric", "Druid", "Artificer", "Warlock", "Bard"}


def engine_contradictions(build, engine: str) -> list:
    """Reasons why the detected engine contradicts the build's name or class mix (empty when consistent or no build) [D]."""
    if build is None:
        return []
    out, role = [], ROLE_OF_ENGINE.get(engine, "melee")
    name = getattr(build, "name", "") or ""
    classes = dict(getattr(build, "class_levels", None) or {})
    caster_levels = sum(v for k, v in classes.items() if k in _CASTER_CLASSES)
    total = sum(classes.values()) or 1
    caster_kind = (damage.ENGINES.get(engine) or {}).get("kind") == "caster"    # a ki caster is a caster-kind engine with a melee guard role
    if _TANK_NAME.search(name) and role != "tank":
        out.append(f"engine {engine} contradicts the build name ('{name}' says tank): the damage axis may wrongly condemn a tank")
    if _CASTER_NAME.search(name) and role == "melee" and not caster_kind:
        out.append(f"engine {engine} (melee) contradicts the build name ('{name}' says caster)")
    if _MELEE_NAME.search(name) and role == "caster" and not _CASTER_NAME.search(name):
        out.append(f"engine {engine} (caster) contradicts the build name ('{name}' says melee)")
    if role == "melee" and not caster_kind and caster_levels / total >= 0.5 and not (_TANK_NAME.search(name) or _MELEE_NAME.search(name)):
        out.append(f"engine {engine} (melee) but {caster_levels}/{total} class levels are caster classes")
    return out


#: Quality levels of the INPUT of a score (``input_quality``), best first. ``kit``: the gear is the hypothetical reference kit (level D), not the build's;
#: ``unrated``: the feat or enhancement list did not parse, so nothing may be published for the build.
INPUT_LEVELS = ("good", "partial", "kit", "poor", "unrated")


def _input_level(struct, kit_applied: bool, lines, weapon_missing: bool, adequate: bool) -> str:
    """Input-quality level (``INPUT_LEVELS``): unrated, kit, poor, partial or good."""
    if struct is not None and not struct["complete"]:
        return "unrated"
    if kit_applied:
        return "kit"
    if not lines or weapon_missing:
        return "poor"
    if not adequate:
        return "partial"
    return "good"


def input_quality(sheet: dict, engine: str, build=None, thresholds: dict | None = None) -> dict:
    """How good is what the numbers were computed FROM (gear page, parsed structure, skill grid), apart from how good the model is (IMP-6).

    Returns ``{"level", "reasons", "gear_lines", "gear_ratio", "gear_adequate", "gear_source", "weapon_engine", "weapon_missing", "structure_complete"}``.
    Levels (``INPUT_LEVELS``): ``unrated`` (the build's structure did not parse: ``buildmodel.structure_completeness``), ``poor`` (no gear line at
    all, or a melee / ranged engine priced without a weapon), ``kit`` (priced on the reference kit of the engine, level D), ``partial`` (gear present
    but under ``gear.gear_adequate``), ``good``. For a kit sheet the gear figures are those of the build's own gear that the kit replaced.
    """
    th = dict(THRESHOLDS, **(thresholds or {}))
    cov = (sheet.get("coverage") or {}).get("gear") or {}
    kit = cov.get("reference_kit") or {}
    kit_applied = bool(kit.get("hypothetical")) and kit.get("applied", True)
    own = dict(kit.get("replaced") or {}) if kit_applied else cov
    lines, ratio = own.get("lines"), own.get("ratio")
    adequate = bool(lines is not None and ratio is not None and ratio >= th["gear_ratio_min"] and lines >= th["gear_lines_min"]
                    and gear.gear_grade_ok(own))
    spec = damage.ENGINES.get(engine) or {}
    weapon_engine = spec.get("kind") in ("melee", "ranged")
    weapon_missing = bool(weapon_engine and not (sheet.get("values") or {}).get("weapon_main"))
    struct = _buildmodel.structure_completeness(build) if build is not None else None
    reasons: list = []
    if struct is not None and not struct["complete"]:
        reasons.extend(f"structure not parsed: {r}" for r in struct["reasons"])
    if kit_applied:
        reasons.append(f"gear is the hypothetical reference kit of engine {kit.get('engine')} (level D); the build's own gear had "
                       f"{lines} line(s), ratio {ratio}")
    elif not adequate:
        reasons.append(f"gear coverage low (ratio {ratio}, lines {lines})")
    if weapon_missing:
        reasons.append(f"engine {engine} priced without a weapon (no weapon_main on the sheet)")
    if any("skill grid missing" in str(w) for w in (sheet.get("warnings") or [])):
        reasons.append("skill grid missing: maximum skill ranks assumed")
    level = _input_level(struct, kit_applied, lines, weapon_missing, adequate)
    return {"level": level, "reasons": reasons, "gear_lines": lines, "gear_ratio": ratio, "gear_adequate": adequate,
            "gear_source": "kit" if kit_applied else "own", "weapon_engine": weapon_engine, "weapon_missing": weapon_missing,
            "structure_complete": None if struct is None else struct["complete"]}


def confidence(sheet: dict, engine: str, scores: dict, rel: dict, thresholds: dict | None = None, build=None) -> dict:
    """Confidence label ('low' | 'medium') and reasons. Never 'high' while damage.ABSOLUTE_RELIABLE is False.

    ``build`` (optional) enables the engine-contradiction check (name and class mix against the detected engine) and the structure check.
    IMP-6: the label is the worst of two assessments that are also returned apart, so a reader can tell a gearless row from a model
    extrapolation: ``input_quality`` (``input_quality()``: gear, parsed structure, skill grid) and ``model_calibration`` (engine ambiguity or
    contradiction, wide interval, a role the DPS model does not describe, skull thresholds calibrated on one melee anchor, no calibration on
    parses). ``reasons`` is their concatenation (input first).
    """
    th = dict(THRESHOLDS, **(thresholds or {}))
    iq = input_quality(sheet, engine, build, thresholds)
    model: list = []
    ranked = sorted((v for v in (scores or {}).values() if isinstance(v, (int, float))), reverse=True)
    if len(ranked) >= 2 and ranked[0] > 0 and ranked[1] / ranked[0] >= th["engine_ambiguity_ratio"]:
        model.append(f"engine detection ambiguous (family scores {scores})")
    model.extend(engine_contradictions(build, engine))
    lo, hi = rel.get("dps_rel_lo"), rel.get("dps_rel_hi")
    if lo is not None and hi is not None and hi > 0 and (lo <= 0 or hi / lo > th["interval_wide_ratio"]):
        model.append("DPS interval wide (upper/lower = unbounded)" if lo <= 0 else f"DPS interval wide (upper/lower = {hi / lo:.1f})")
    if engine in ("tank", "healer"):
        model.append(f"engine {engine}: the DPS model does not describe the build's role")
    role = ROLE_OF_ENGINE.get(engine, "melee")
    if role != "melee":
        # survival.py calibrates theta on ONE melee anchor (anchor-01, a Ravager DL): skull held is extrapolated for other roles
        model.append(f"skull thresholds are calibrated on a single melee anchor; role '{role}' is an extrapolation")
    level = "low" if (iq["reasons"] or model) else "medium"
    extrapolated = bool(model)
    if not damage.ABSOLUTE_RELIABLE:
        model.append("model not calibrated on post-81.4 parses: relative numbers only")
    return {"level": level, "reasons": iq["reasons"] + model, "input_quality": iq,
            "model_calibration": {"level": "extrapolated" if extrapolated else "uncalibrated", "reasons": model}}


# --------------------------------------------------------------------------- KB references
def kb_pools(scenario_name: str = "P0") -> dict:
    """Complete KB builds of every engine in one pass: {engine: [(dps_total, build_id)]} sorted by DPS (slow: loads the whole KB)."""
    from . import buildmodel
    sc = scenario_mod.get(scenario_name)
    pools: dict = {}
    for f in sorted(buildmodel.BUILDS_DIR.glob("*.json")):
        b = buildmodel.load(str(f))
        if b.level != 36:
            continue
        sh = stats.compute(b, sc)
        cov = sh["coverage"]["gear"]
        if (cov.get("lines") or 0) < KB_MIN_LINES or (cov.get("ratio") or 0) < KB_MIN_RATIO:
            continue
        eng, _ = damage.detect_engine(b, sh)
        if eng is None:          # round 8: no evidence of an engine (blank KB build): in no pool
            continue
        pools.setdefault(eng, []).append((damage.evaluate(sh, eng, sc)["dps_total"], f.stem))
    return {eng: sorted(lst) for eng, lst in pools.items()}


def kb_candidates(engine: str, scenario_name: str = "P0") -> list:
    """Complete KB builds of an engine as [(dps_total, build_id)] sorted by DPS (slow: loads the whole KB)."""
    return kb_pools(scenario_name).get(engine, [])


def derive_references(scenario_name: str = "P0") -> dict:
    """Re-derive the reference rule over the whole KB: {engine: {'build_id', 'pool': n, 'dps_total'}} (pool >= KB_MIN_POOL)."""
    out = {}
    for eng, lst in sorted(kb_pools(scenario_name).items()):
        if len(lst) >= KB_MIN_POOL:
            dps, bid = lst[(len(lst) - 1) // 2]
            out[eng] = {"build_id": bid, "pool": len(lst), "dps_total": dps}
    return out


# --------------------------------------------------------------------------- cross-engine calibration (C7)
FAMILY_DPS_PATH = ROOT / "data" / "calibration" / "family-dps-factors.json"
#: How ``place`` (damage.ENGINES[...]['place']) must be read wherever it is printed: a prior on the engine's usual rank, never a reason for an order.
PLACE_LABEL = ("place is a prior on the engine's usual standing [D], shown beside the number; it never orders builds inside an engine (it is one constant "
               "per engine) and is never a cross-engine claim")


def load_family_factors(path: Path | None = None) -> dict | None:
    """The per-engine-family DPS factors of data/calibration/family-dps-factors.json (tools/validation/calibrate_families.py), or None when absent."""
    try:
        return json.loads((path or FAMILY_DPS_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def family_calibration(engine: str, doc: dict | None = None) -> dict:
    """Factor of an engine family: ``{factor, factor_lo, factor_hi, flag, n_parses, stale}``.

    A family with parses has the median parse / median top-3 model factor with its spread (level C, parses are level D). A family without parses has
    ``flag`` 'calibration: none' and the interval [1, largest factor of any calibrated family]: low = not priced (raw model units), high = the upper
    reading (the engine is as under-priced as the most under-priced calibrated family) [D, 2026-12-06]. ``stale`` is True when the model that fitted the
    factors (``model_basis.engine_version``) is not the live one: re-run tools/validation/calibrate_families.py after regenerating the rankings."""
    doc = doc if doc is not None else load_family_factors()
    if not doc:
        return {"factor": 1.0, "factor_lo": 1.0, "factor_hi": 1.0, "flag": "calibration: none (factor file missing)", "n_parses": 0, "stale": False}
    fam = (doc.get("families") or {}).get(engine)
    stale = bool(doc.get("model_basis", {}).get("engine_version")) and doc["model_basis"]["engine_version"] != engine_version()
    if fam is None or fam.get("flag", "").startswith("calibration: none"):
        top = max([f["factor"] for f in (doc.get("families") or {}).values() if not f.get("flag", "").startswith("calibration: none")] or [1.0])
        return {"factor": 1.0, "factor_lo": 1.0, "factor_hi": top, "flag": "calibration: none", "n_parses": 0, "stale": stale}
    return {"factor": fam["factor"], "factor_lo": fam["factor_lo"], "factor_hi": fam["factor_hi"], "flag": fam["flag"], "n_parses": fam["n_parses"], "stale": stale}


def dps_calibrated(engine: str, dps: float, dps_lo: float | None = None, dps_hi: float | None = None, doc: dict | None = None) -> dict:
    """Cross-engine comparable DPS ``dps_cal`` = model DPS x family factor, with its interval, the raw model kept (``dps_raw``).

    ``dps_cal_lo`` = model lower bound x factor_lo (rank on it); ``dps_cal_hi`` = model upper bound x factor_hi. The units are 'posted-parse DPS' (level C
    factor from level D parses): an order of magnitude, never an absolute DPS. ``flag`` names the calibration state of the family."""
    c = family_calibration(engine, doc)
    lo = dps if dps_lo is None else dps_lo
    hi = dps if dps_hi is None else dps_hi
    return {"dps_raw": dps, "dps_cal": dps * c["factor"], "dps_cal_lo": lo * c["factor_lo"], "dps_cal_hi": hi * c["factor_hi"], "factor": c["factor"],
            "flag": c["flag"] + ("; stale (model changed since the fit)" if c["stale"] else ""), "n_parses": c["n_parses"], "level": "C" if c["n_parses"] else "D"}


# --------------------------------------------------------------------------- scenario scoring
def refusal_reason(build, sheet: dict | None = None, scenario_name: str = "P0") -> str | None:
    """Why a build cannot be scored, or ``None`` when it can (round 8, audit EG-6: the classifier answers ``(None, {})`` when no tree, weapon,
    feat or name evidence names an engine). The reason carries the build's name and a ``Fix:`` line; no number may be published for such a build."""
    if sheet is None:
        sheet = compute_sheet(build, scenario_mod.get(scenario_name))
    engine, _ = damage.detect_engine(build, sheet)
    if engine is None:
        return f"cannot score build {getattr(build, 'name', None) or '?'!r}: " + damage.undetected_message()
    return None


def _engine_or_refuse(build, sheet: dict, engine: str | None) -> tuple[str, dict]:
    """(engine, engine_scores) of a build; an explicit ``engine`` wins. Raises ``damage.EngineUndetected`` (message: build name + ``Fix:`` line) when
    none is evidenced, before any figure is computed (the callers of ``score_scenario``, ``ehp_summary`` and ``timeline_summary`` all go through it)."""
    detected, scores = damage.detect_engine(build, sheet)
    if engine is None:
        engine = detected
    if engine is None:
        raise damage.EngineUndetected(f"cannot score build {getattr(build, 'name', None) or '?'!r}: " + damage.undetected_message())
    return engine, scores


#: Thresholds of the headline confidence flag on the SUM of the upper bounds of the unsourced shares (fraction of the figure). They equal the ledger's
#: (service/ledger.py HIGH_MAX / MEDIUM_MAX) so the ranking and the report give the same flag. [D] plan standard-and-plan.md 2c, owner Q2, 2026-12-06
HEADLINE_CONF = {"high_max": 0.10, "medium_max": 0.25}
HEADLINE_CONF_LEVELS = ("low", "medium", "high")


def interval_overlaps(upper: float | None, next_lower: float | None) -> bool:
    """Does ``upper`` (a build's upper bound) reach ``next_lower`` (another build's lower bound)? Called on a pair of neighbours with the lower-ranked build's upper
    bound and the higher-ranked build's lower bound: then their order is not settled by the intervals. False when either is unknown."""
    return upper is not None and next_lower is not None and float(upper) >= float(next_lower)


def headline_confidence(*, upper_share: float | None, interval_flag: str | None = None, rank_point_unsafe: bool = False, overlaps: bool | None = None,
                        kit: bool = False, stale: bool = False, input_level: str | None = None, ledger_share: float | None = None) -> dict:
    """Confidence flag ``{level, reasons, upper_unsourced_share, order}`` of a headline figure, computed on UPPER bounds (owner decision Q2: the flag replaces
    any 'not comparable' output and any gate).

    ``upper_share``: ``result['interval']['upper_unsourced_share']`` of the damage model (the fraction of the figure that unsourced mechanics may add);
    when None the ledger's ``unpriced_share_high`` (``ledger_share``) is used, and when both are given the larger one counts. The base level is
    ``high`` up to ``HEADLINE_CONF['high_max']``, ``medium`` up to ``medium_max``, else ``low``; any positive upper share is an unsourced mechanic and lowers
    it one step. ``interval_flag`` 'wide' (simparse), ``rank_point_unsafe`` (repeater, bow, thrower rate) and ``overlaps`` (a neighbour's upper bound reaches the build's lower
    bound: the order of the pair is not settled) cap it at ``medium``; a reference-kit gear, a stale build or a poor / unrated input cap it at
    ``low``. ``order`` is 'settled' / 'overlaps' / None (not ranked)."""
    shares = [float(x) for x in (upper_share, ledger_share) if x is not None]
    share = max(shares) if shares else None
    reasons = []
    if share is None:
        idx = 1
        reasons.append("no upper bound on the unsourced share is available: medium at most")
    else:
        idx = 2 if share <= HEADLINE_CONF["high_max"] else (1 if share <= HEADLINE_CONF["medium_max"] else 0)
        if share > HEADLINE_CONF["high_max"]:
            reasons.append(f"unsourced mechanics may add up to {share:.0%} of the figure (upper bound, D)")
        if share > 0:
            idx = max(0, idx - 1)
            reasons.append("the upper share comes from unsourced mechanics (D interval): one step down")
    if interval_flag == "wide":
        idx = min(idx, 1)
        reasons.append("the upper bound is far above the headline (interval flag wide)")
    if rank_point_unsafe:
        idx = min(idx, 1)
        reasons.append("the rate is unmeasured: the point must not order builds, read the interval")
    if overlaps:
        idx = min(idx, 1)
        reasons.append("an adjacent build's upper bound reaches this build's lower bound: the order of the pair is not settled")
    if kit:
        idx = 0
        reasons.append("priced on the hypothetical reference kit (D)")
    if stale:
        idx = 0
        reasons.append("stale build: a selection or rank does not match the current data")
    if input_level in ("poor", "unrated") and not kit:
        idx = 0
        reasons.append(f"input quality {input_level}")
    return {"level": HEADLINE_CONF_LEVELS[idx], "reasons": reasons, "upper_unsourced_share": share,
            "order": None if overlaps is None else ("overlaps" if overlaps else "settled")}


def _tank_view(build, sc: dict, sheet: dict, engine: str, given: bool) -> tuple:
    """``(sheet, scenario)`` the tank verdict reads: a tank engine priced with its owned Defensive Combat Stance, as ``objectives`` (``role_sheet``) and
    ``simparse`` price it (engine loop 127: the verdict used the stance-less sheet). Unchanged when the caller gave the sheet, for a non-tank engine, when the
    scenario already decides the stance and for a tank that owns none. Replicates ``objectives.sheets.role_sheet`` (an import of it would add an edge to the
    import-graph ratchet): ``auto`` becomes True and the sheet is recomputed; Battle Guard stacks default to the P_played value."""
    if given or ROLE_OF_ENGINE.get(engine, "melee") != "tank" or sc.get("defensive_stance") not in (None, "auto"):
        return sheet, sc
    stacks = sc.get("battle_guard_stacks")
    sc1 = dict(sc, defensive_stance="auto", battle_guard_stacks=scenario_mod.EXTRA_PROFILES["P_played"]["battle_guard_stacks"] if stacks is None else stacks)
    if sc.get("defensive_stance") is None or stacks is None:
        sheet = compute_sheet(build, sc1)
    if "defensive_stance_unresolved" not in ((sheet.get("values") or {}).get("assumed") or []):
        return sheet, sc1
    sc2 = dict(sc1, defensive_stance=True)
    return compute_sheet(build, sc2), sc2


def score_scenario(build, name: str = "P_reaper", *, sheet: dict | None = None, engine: str | None = None,
                   overrides: dict | None = None, thresholds: dict | None = None, dps_basis: str = "sheet", data=None) -> dict:
    """Score of one build under one normed scenario (see module docstring for the structure).

    ``dps_basis`` "sheet" (default: the published scale on which the verdict thresholds were fitted) or "build": the result then also carries
    ``dps_as_played``, the DPS_rel of ``damage.relative(build=...)`` (procs, actives, SLAs, owned imbues, auto toggles) beside the sheet-only ``dps_rel``,
    with the share the sheet-only figure leaves out. The verdict, the skull and the confidence stay on the sheet-only scale (their thresholds are
    fitted on it); only the reported comparison column changes."""
    if dps_basis not in ("sheet", "build"):
        raise ValueError(f"unknown dps_basis {dps_basis!r}. Fix: use 'sheet' or 'build'.")
    sc = scenario_mod.get(name, **(overrides or {}))
    sheet_given = sheet is not None
    if sheet is None:
        sheet = compute_sheet(build, sc)
    engine, scores = _engine_or_refuse(build, sheet, engine)
    rel = damage.relative(sheet, engine, sc)
    as_played = None
    if dps_basis == "build":
        ap = damage.relative(sheet, engine, sc, build=build, data=data)
        as_played = {"mid": ap["dps_rel"], "lo": ap["dps_rel_lo"], "hi": ap["dps_rel_hi"], "dps": ap["dps_build"], "basis": ap["basis"],
                     "excluded_share": ap["excluded_share"], "sheet_only": ap["sheet_only"], "level": "D",
                     "note": "build-aware numerator over the sheet-only reference of the engine: the reference carries no actives or procs, so read it "
                             "inside one engine only; the cross-engine column is dps_cal (family_calibration)"}
    role = ROLE_OF_ENGINE.get(engine, "melee")
    idx = rel["dps_idx"] if rel["dps_idx"] is not None else 0.0
    sc_r7 = dict(sc, dps_idx=idx)        # the r7 report prices the skull on the build's own dps_idx, as the headline does (not the legacy default 45)
    sh_t, sc_t = _tank_view(build, sc_r7, sheet, engine, sheet_given)       # a tank is priced with its owned stance everywhere (engine loop 138); dps_rel and the verdict stay sheet-only
    surv = survival.evaluate(sh_t, sc_t, idx, {"role": role})
    skull = {ctx: list(v) if v else None for ctx, v in surv["skull"].items()}
    sk = surv["skull"]["solo_current"] or (0, 0, 0)
    mid, lo, hi = rel["dps_rel"], rel["dps_rel_lo"], rel["dps_rel_hi"]
    # [C] only for a melee role (the single calibration anchor is a melee build, a Ravager DL); other roles extrapolate [D].
    surv_level = "C" if role == "melee" else "D"
    curve_skulls = (0, 1, 3, 6, 10)
    ehp, *curve_rows = _ehp_curve(sh_t, (sc["skull"], *curve_skulls), role, surv)
    if surv_level == "D":
        ehp = dict(ehp, level="D")
    ehp_curve = {f"R{s}": row["mix"] for s, row in zip(curve_skulls, curve_rows)}
    tank = survival.tank_verdict(sh_t, sc_t) if role == "tank" else None
    v = verdict(engine, {"mid": mid, "lo": lo, "hi": hi}, sk, surv["guards"], sheet.get("coverage"), thresholds, tank=tank)
    spec = damage.ENGINES[engine]
    ehp_rep = tank["report"] if tank else survival.ehp_report(sheet, sc_r7)
    r7_surv = {k: ehp_rep.get(k) for k in ("ehp_phys", "ehp_mag", "ehp_elem", "ttl", "ehp_time", "skull_interval", "interval", "sustain",
                                           "assumptions", "evidence", "reaper_points_assumed", "skull", "flags")}
    if tank:
        r7_surv["tank"] = {k: tank[k] for k in ("verdict", "ehp_time", "ttl", "threshold", "t_pull", "skull", "guard_warnings")}
    return {
        "scenario": name, "skull_setting": sc["skull"], "engine": engine, "engine_scores": scores, "role": role,
        "dps_rel": {"mid": mid, "lo": lo, "hi": hi, "level": _dps_rel_level(rel),
                    "reference": f"synthetic profile '{spec['ref_profile']}' of damage.ENGINES['{engine}']",
                    "interval": "envelope of damage._ALT_PARAMS alternatives, one parameter at a time",
                    "alternatives": rel["alternatives"]},
        "dps_idx": {"mid": rel["dps_idx"], "lo": rel["dps_idx_lo"], "hi": rel["dps_idx_hi"], "place": rel["place"]["mid"],
                    "place_lo": rel["place"]["lo"], "place_hi": rel["place"]["hi"], "level": "C", "place_label": PLACE_LABEL},
        "dps_as_played": as_played,
        "dps_model": {"value": rel["dps_build"], "reference": rel["dps_ref"], "terms": rel["terms_build"],
                      "absolute_reliable": rel["absolute_reliable"], "note": rel["notice"]},
        "ehp": ehp, "ehp_by_skull": ehp_curve, "ehp_report": r7_surv,
        "skull_held": {"contexts": skull, "headline": list(sk), "context": "solo_current", "level": surv_level},
        "guards": [_guard_en(g) for g in surv["guards"]], "verdict": v,
        "confidence": confidence(sheet, engine, scores, rel, thresholds, build=build),
        "levels": {"dps_rel": _dps_rel_level(rel), "dps_idx": "C", "ehp": surv_level, "skull_held": surv_level, "verdict": v["level"]},
        "assumptions": {"damage": rel["assumptions"], "survival": surv["assumptions"]},
        "warnings": list(sheet.get("warnings") or []),
        "coverage_gear": (sheet.get("coverage") or {}).get("gear"),
    }


def score(build, scenarios=DEFAULT_SCENARIOS, *, sheets: dict | None = None, overrides: dict | None = None,
          thresholds: dict | None = None, final=None) -> dict:
    """Normed score of a Build under each scenario name of `scenarios` (default P0, P_reaper, P_boss).

    Returns {"build": {...}, "engine_version", "scenarios": {name: score_scenario(...)}}. `sheets` may carry
    precomputed StatSheets by scenario name; `overrides` are scenario.get overrides applied to every scenario.
    """
    out = {"build": {"name": build.name, "source": build.source, "url": build.url, "level": build.level,
                     "race": build.race, "classes": dict(build.class_levels)},
           "engine_version": engine_version(), "scenarios": {}}
    engine = None
    for name in scenarios:
        res = score_scenario(build, name, sheet=(sheets or {}).get(name), engine=engine, overrides=overrides,
                             thresholds=thresholds)
        engine = engine or res["engine"]
        out["scenarios"][name] = res
    out["engine"] = engine
    if final:
        # Round 7 (design 3.5): the final score ranks; the W scalar of objectives stays the search signal.  ``final`` is True or a dict of
        # scoring.final_score keyword arguments (role, w_end, ...).  Added only when asked, so the legacy output is unchanged.
        from . import scoring
        kw = dict(final) if isinstance(final, dict) else {}
        verdict_name = None
        for nm in ("P_reaper", *scenarios):
            r = out["scenarios"].get(nm)
            if r:
                verdict_name = r["verdict"]["verdict"]
                break
        kw.setdefault("verdict", verdict_name)
        kw.setdefault("engine", engine)
        out["final"] = scoring.final_score(build, **kw).to_dict()
    return out


# --------------------------------------------------------------------------- round 7 reports (ddoeval, ddoagent)
def ehp_summary(build, scenario_name: str = "P_reaper", *, skull: int | None = None, overrides: dict | None = None) -> dict:
    """``survival.ehp_report`` of a Build under a scenario (design 2.6 E9) with the evidence letter of every figure and the tank verdict for a tank.

    Keys: ``ehp_phys``, ``ehp_mag``, ``ehp_elem``, ``ttl``, ``ehp_time``, ``skull_interval`` ([lo, hi] Reaper skulls held), ``interval`` (EHP under the
    other readings of the D-level rules), ``sustain``, ``assumptions``, ``evidence`` (letter by figure), ``role``, ``engine`` and ``tank`` (role tank only).
    Every number is level D until the monster model is sourced: quote intervals, never the point value alone."""
    sc = scenario_mod.get(scenario_name, **(overrides or {}))
    sheet = compute_sheet(build, sc)
    engine, _ = _engine_or_refuse(build, sheet, None)
    role = ROLE_OF_ENGINE.get(engine, "melee")
    idx = damage.relative(sheet, engine, sc)["dps_idx"]
    sc = dict(sc, dps_idx=idx if idx is not None else 0.0)     # the build's own dps_idx, as score_scenario passes it (not the legacy default 45)
    sh_t, sc_t = _tank_view(build, sc, sheet, engine, False)
    tank = survival.tank_verdict(sh_t, sc_t, skull=skull) if role == "tank" else None
    rep = tank["report"] if tank else survival.ehp_report(sheet, sc, skull=skull)
    out = dict(rep, scenario=scenario_name, engine=engine, role=role)
    if tank:
        out["tank"] = {k: tank[k] for k in ("verdict", "ehp_time", "ttl", "threshold", "t_pull", "skull", "guard_warnings")}
    return out


def timeline_summary(build, scenario_name: str = "P_boss", *, engine: str | None = None, n: int = 100, seed: int = 0,
                     duration: float = 120.0, target_hp: float | None = None) -> dict:
    """Burst and sustained DPS of a Build from the event timeline (``timeline.report``): ``burst`` = mean DPS of the first 15 s and 30 s,
    ``sustained`` = mean DPS over ``duration`` seconds with ``p10`` / ``p90`` of the runs, ``closed_form_dps`` for comparison, time to kill, evidence D.
    DPS is in model units: quote ratios and intervals, not absolute damage."""
    from . import timeline
    if engine is None:      # round 8: a build with no evidence of an engine is refused with its Fix line, before any simulation
        engine, _ = _engine_or_refuse(build, compute_sheet(build, scenario_mod.get(scenario_name)), None)
    rep = timeline.report(build, scenario_name, engine=engine, n=n, seed=seed, duration=duration, target_hp=target_hp)
    rep["burst"] = {"first_15s": rep.get("dps_first_15"), "first_30s": rep.get("dps_first_30")}
    rep["sustained"] = {"mean": rep.get("mean_dps"), "p10": rep.get("p10"), "p90": rep.get("p90"), "duration_s": rep.get("duration"),
                        "first_60s": rep.get("dps_first_60")}
    return rep


def render_ehp(rep: dict) -> str:
    """Plain-text rendering of ``ehp_summary``: every figure with its evidence letter, the skull interval and the tank verdict."""
    ev = rep.get("evidence") or {}
    iv = rep.get("interval") or {}
    L = [f"EHP REPORT scenario {rep.get('scenario')} engine {rep.get('engine')} role {rep.get('role')} (skull {rep.get('skull')})",
         f"  EHP physical   {rep['ehp_phys']:>12,.0f}  [{ev.get('ehp_phys', 'D')}]" + (f"   range {iv['ac_mob_model'][0]:,.0f} to {iv['ac_mob_model'][1]:,.0f} over the monster hit model"
                                                                                  if isinstance(iv.get("ac_mob_model"), (list, tuple)) else ""),
         f"  EHP magical    {rep['ehp_mag']:>12,.0f}  [{ev.get('ehp_mag', 'D')}]",
         f"  EHP over time  {rep['ehp_time']:>12,.0f}  [{ev.get('ehp_time', 'D')}]",
         f"  time to live   {rep['ttl']:>12.1f} s [{ev.get('ttl', 'D')}]"]
    if rep.get("skull_interval"):
        L.append(f"  skull held     R{rep['skull_interval'][0]} to R{rep['skull_interval'][1]}  [{ev.get('skull_interval', 'D')}]")
    for el, v in sorted((rep.get("ehp_elem") or {}).items()):
        L.append(f"    elemental {el:<10} {v:>10,.0f}")
    if rep.get("tank"):
        t = rep["tank"]
        L.append(f"  tank verdict   {t['verdict']}: EHP_time needs {t['threshold']:,.0f}, TTL needs {t['t_pull']:.1f} s at R{t['skull']}"
                 + (f"; static ranges (warnings only): {'; '.join(t['guard_warnings'])}" if t.get("guard_warnings") else ""))
    if rep.get("reaper_points_assumed"):
        L.append("  Reaper points were assumed (the sheet has none)")
    L.append("  assumptions:")
    L += [f"   - {a}" for a in (rep.get("assumptions") or [])]
    return "\n".join(L)


# --------------------------------------------------------------------------- viability calibration
#: Author-claim labels of the KB builds (src#maint-viability-labels): tags, claims with quote and source.
LABELS_PATH = ROOT / "research" / "viability-labels.json"
#: Share of builds (sha256 of the build id modulo 100 under this value) that go to the TRAIN split; the rest is TEST [D].
TRAIN_PCT = 70
#: Reaper level from which a claim counts as endgame evidence (R1-R2 are Elite-equivalent pressure) [D].
CLAIM_MIN_R = 4
#: Cost of a verdict against a label: right = 0, "fragile" = 0.5 (abstains), wrong = 1; classes weigh the same [D].
_COST = {("viable", 1): 0.0, ("fragile", 1): 0.5, ("not viable", 1): 1.0,
         ("not viable", 0): 0.0, ("fragile", 0): 0.5, ("viable", 0): 1.0}


def split_of(build_id: str) -> str:
    """'train' or 'test', deterministic from the build id (sha256 modulo 100 < TRAIN_PCT)."""
    return "train" if int(hashlib.sha256(build_id.encode()).hexdigest(), 16) % 100 < TRAIN_PCT else "test"


def derive_label(entry: dict) -> dict:
    """Binary endgame label of a labels entry from its author tags and claims.

    endgame 0/1/None, basis 'claim' (explicit statement of the author, quote in the entry) | 'tag' (the author's
    play_stage tag only) | 'none'. Rules: an explicit 'not_endgame' claim gives 0; a claim of Reaper >= CLAIM_MIN_R at the
    level cap or of raid content (confidence medium or high) gives 1; else the End Game tag gives 1, a Leveling or
    Hardcore tag without End Game gives 0 (basis 'tag': level D, no claim stands behind a Hardcore-only label; the
    fit only uses it because dropping it would leave too few negatives, see src#maint-notes-viability); else None (unknown). Also the primary role from the party_role tags.
    """
    claims, tags = entry.get("claims") or [], entry.get("tags") or {}
    stage = tags.get("play_stage") or []
    out = {"endgame": None, "basis": "none"}
    if any(c["kind"] == "not_endgame" for c in claims):
        out = {"endgame": 0, "basis": "claim"}
    elif any(c["scope"] == "cap" and c["confidence"] in ("medium", "high")
             and ((c["kind"] == "reaper" and c["value"] >= CLAIM_MIN_R) or c["kind"] == "content") for c in claims):
        out = {"endgame": 1, "basis": "claim"}
    elif "End Game" in stage:
        out = {"endgame": 1, "basis": "tag"}
    elif "Leveling" in stage or "Hardcore" in stage:
        out = {"endgame": 0, "basis": "tag"}
    roles = tags.get("party_role") or []
    if "DPS" in roles:
        role = "dps"
    elif "Tank" in roles:
        role = "tank"
    elif "Healer" in roles:
        role = "healer"
    elif "Support" in roles:
        role = "support"
    else:
        role = "unknown"
    out["role"] = role
    out["role_confidence"] = "high" if len([r for r in roles if r in ("DPS", "Tank", "Healer")]) == 1 else "medium"
    return out


def load_viability_labels(path=None) -> dict:
    """Labels file as {build_id: entry} with the derived fields (``derive_label``) merged into each entry."""
    data = json.loads(Path(path or LABELS_PATH).read_text(encoding="utf-8"))
    return {bid: dict(e, **derive_label(e)) for bid, e in data["builds"].items()}


def check_label_quotes(labels: dict | None = None, builds_dir=None) -> list:
    """Problems found in the labels: a quote that is not a verbatim substring of its build page, or 15 words or more.

    The build page text is the title, description, notes and comments of the KB build file <id>.json (case and spaces ignored).
    """
    labels = labels or load_viability_labels()
    bdir = Path(builds_dir or KB_DIR)
    problems = []

    def norm(t):
        return re.sub(r"\s+", " ", t).lower().strip()

    for bid, e in labels.items():
        if not e.get("claims"):
            continue
        d = json.loads((bdir / f"{bid}.json").read_text(encoding="utf-8"))
        parts = [d.get("name") or "", d.get("description") or "", re.sub(r"<[^>]+>", " ", d.get("other_notes") or "")]
        for c in d.get("comments") or []:
            parts.append((c.get("text") or c.get("body") or "") if isinstance(c, dict) else str(c))
        page = norm(" ".join(parts))
        for c in e["claims"]:
            if norm(c["quote"]) not in page:
                problems.append((bid, c["quote"], "quote not found on the build page"))
            if len(c["quote"].split()) >= 15:
                problems.append((bid, c["quote"], "quote is 15 words or longer"))
    return problems


def viability_rows(scenario_name: str = "P_reaper", labels: dict | None = None) -> list:
    """One row per labelled KB build: label, split, engine, role, skull, DPS_rel, guards, gear coverage (slow: scores the KB).

    Each row carries what ``verdict`` needs (``engine``, ``dps``, ``skull``, ``guards``, ``coverage``) so a threshold set
    can be evaluated without recomputing the model.
    """
    from . import buildmodel
    labels = labels or load_viability_labels()
    rows = []
    for bid, e in sorted(labels.items()):
        b = buildmodel.load(str(KB_DIR / f"{bid}.json"))
        try:
            r = score_scenario(b, scenario_name)
        except damage.EngineUndetected:      # round 8: a blank KB build has no engine to judge: no row (it is reported by detect_engine as (None, {}))
            continue
        rows.append({"id": bid, "name": e["name"], "y": e["endgame"], "basis": e["basis"], "split": split_of(bid),
                     "label_role": e["role"], "engine": r["engine"], "role": r["role"],
                     "skull": tuple(r["skull_held"]["headline"]),
                     "dps": {"mid": r["dps_rel"]["mid"], "lo": r["dps_rel"]["lo"], "hi": r["dps_rel"]["hi"]},
                     "guards": [{k: g.get(k) for k in ("name", "ok", "value", "rule", "source")} for g in r["guards"]],
                     "coverage": {"gear": r["coverage_gear"]}, "verdict_now": r["verdict"]["verdict"],
                     "claims": [c for c in e["claims"] if c["kind"] == "reaper"]})
    return rows


def row_verdict(row: dict, thresholds: dict | None = None) -> str:
    """Verdict of a ``viability_rows`` row under a threshold set (None = the current THRESHOLDS)."""
    return verdict(row["engine"], row["dps"], row["skull"], row["guards"], row["coverage"], thresholds)["verdict"]


def balanced_cost(rows: list, thresholds: dict | None = None, verdicts: list | None = None) -> float | None:
    """Mean over the two label classes of the mean verdict cost (``_COST``); labelled rows only; None if a class is empty."""
    per = {0: [], 1: []}
    for i, r in enumerate(rows):
        if r["y"] is None:
            continue
        v = verdicts[i] if verdicts is not None else row_verdict(r, thresholds)
        per[r["y"]].append(_COST[(v, r["y"])])
    if not per[0] or not per[1]:
        return None
    return (sum(per[0]) / len(per[0]) + sum(per[1]) / len(per[1])) / 2


def adequate_gear(row: dict, th: dict | None = None) -> bool:
    """True when the row's gear coverage is good enough for its numbers not to be lower bounds."""
    return _gear_ok((row["coverage"] or {}).get("gear") or {}, th or THRESHOLDS)


def _grid():
    """Threshold grid of the fit: skull viable/dead (lo = viable - 2, hi = dead + 1) and the two DPS_rel bounds [D grid]."""
    for vm in range(1, 9):
        for dm in range(0, vm - 1):
            for dv in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0):
                for dd in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6):
                    if dd <= dv:
                        yield {"skull_viable_mid": vm, "skull_viable_lo": max(0, vm - 2), "skull_dead_mid": dm,
                               "skull_dead_hi": dm + 1, "dps_rel_viable": dv, "dps_rel_dead_hi": dd}


def fit_thresholds(rows: list, base: dict | None = None) -> dict:
    """Thresholds minimising ``balanced_cost`` on the labelled, adequate-gear rows given (pass TRAIN rows only).

    Deterministic grid search (``_grid``). The minimum is usually a plateau, so the answer is the grid point nearest to the
    per-parameter median of all minimisers (not an arbitrary end of the plateau). Returns {"thresholds", "cost", "n",
    "n_pos", "n_neg", "plateau", "minimisers"} (``minimisers`` = every grid point at the minimum cost: the pick is only a
    tie-break among them, so a shipped threshold set that belongs to it is as well supported by the labels as the pick);
    thresholds is None when a class is empty.
    """
    base = dict(base or {})
    use = [r for r in rows if r["y"] is not None and adequate_gear(r)]
    n_pos, n_neg = sum(1 for r in use if r["y"] == 1), sum(1 for r in use if r["y"] == 0)
    if not n_pos or not n_neg:
        return {"thresholds": None, "cost": None, "n": len(use), "n_pos": n_pos, "n_neg": n_neg, "plateau": 0}
    scored = [(balanced_cost(use, dict(base, **t)), t) for t in _grid()]
    best = min(c for c, _ in scored)
    plateau = [t for c, t in scored if abs(c - best) < 1e-9]
    keys = sorted(plateau[0])
    med = {k: sorted(t[k] for t in plateau)[len(plateau) // 2] for k in keys}
    pick = min(plateau, key=lambda t: (sum(abs(t[k] - med[k]) / (1 if "skull" in k else 0.1) for k in keys),
                                       sorted(t.items())))
    return {"thresholds": pick, "cost": best, "n": len(use), "n_pos": n_pos, "n_neg": n_neg, "plateau": len(plateau),
            "minimisers": sorted(plateau, key=lambda t: sorted(t.items()))}


def confusion(rows: list, thresholds: dict | None = None, verdicts: list | None = None) -> dict:
    """Counts {(label, verdict): n} over the labelled rows, plus summary rates (see src#maint-notes-viability for the definitions)."""
    cm: dict = {}
    for i, r in enumerate(rows):
        if r["y"] is None:
            continue
        v = verdicts[i] if verdicts is not None else row_verdict(r, thresholds)
        cm[(r["y"], v)] = cm.get((r["y"], v), 0) + 1
    n = sum(cm.values())
    decisive = sum(c for (y, v), c in cm.items() if v != "fragile")
    right = sum(c for (y, v), c in cm.items() if (v, y) in (("viable", 1), ("not viable", 0)))
    alive = sum(c for (y, v), c in cm.items() if (v != "not viable") == (y == 1))
    return {"cm": cm, "n": n, "abstain": (n - decisive) / n if n else None,
            "decisive_accuracy": right / decisive if decisive else None,
            "alive_accuracy": alive / n if n else None}


def calibrate_viability(rows: list | None = None) -> dict:
    """Full calibration: fit on TRAIN (pooled and per role), evaluate before/after on TRAIN and TEST. Slow without ``rows``.

    ``before`` = LEGACY_THRESHOLDS; ``after_fitted_only`` = the fitted thresholds with the legacy guards and no gear cap;
    ``after`` = the shipped THRESHOLDS (fitted thresholds + fort guard + gear cap). Also lists the TEST misclassifications.
    """
    rows = rows if rows is not None else viability_rows()
    train = [r for r in rows if r["split"] == "train"]
    out = {"pooled": fit_thresholds(train), "by_role": {}}
    for role in ("melee", "caster", "ranged", "tank"):
        f = fit_thresholds([r for r in train if r["role"] == role])
        f["supported"] = f["n_pos"] >= VIABILITY_ROLE_MIN_POS and f["n_neg"] >= VIABILITY_ROLE_MIN_NEG
        out["by_role"][role] = f
    fitted = out["pooled"]["thresholds"] or {}
    out["eval"] = {}
    for name, th in (("before", LEGACY_THRESHOLDS), ("after_fitted_only", dict(LEGACY_THRESHOLDS, **fitted, gear_cap=False)),
                     ("after", None)):
        for split in ("train", "test"):
            sub = [r for r in rows if r["split"] == split]
            adq = [r for r in sub if adequate_gear(r)]
            vs = [row_verdict(r, th) for r in sub]
            va = [row_verdict(r, th) for r in adq]
            out["eval"][(name, split)] = {"all": confusion(sub, verdicts=vs), "adequate": confusion(adq, verdicts=va),
                                          "cost_all": balanced_cost(sub, verdicts=vs),
                                          "cost_adequate": balanced_cost(adq, verdicts=va)}
    out["test_errors"] = [{"id": r["id"], "name": r["name"], "label": r["y"], "basis": r["basis"], "engine": r["engine"],
                           "skull": r["skull"], "dps_mid": r["dps"]["mid"], "verdict": row_verdict(r),
                           "before": row_verdict(r, LEGACY_THRESHOLDS), "gear_adequate": adequate_gear(r)}
                          for r in rows if r["split"] == "test" and r["y"] is not None
                          and (row_verdict(r), r["y"]) in (("viable", 0), ("not viable", 1))]
    return out


def format_viability_report(cal: dict) -> str:
    """English text of a ``calibrate_viability`` result: fits, before/after tables, TEST misclassifications."""
    L = ["Viability calibration (labels: src#maint-viability-labels, split: sha256(build id) % 100 < "
         f"{TRAIN_PCT} = train)", ""]
    p = cal["pooled"]
    L.append(f"Pooled fit on TRAIN (adequate gear, labelled): n={p['n']} (positive {p['n_pos']}, negative {p['n_neg']}), "
             f"cost {p['cost']}, plateau of {p['plateau']} equal minima")
    L.append(f"  fitted: {p['thresholds']}")
    if p.get("minimisers"):
        shipped = {k: THRESHOLDS[k] for k in p["thresholds"]}
        L.append(f"  shipped THRESHOLDS are one of the {len(p['minimisers'])} minimisers: {shipped in p['minimisers']}; "
                 f"dps_rel_viable over the minimisers: {sorted({t['dps_rel_viable'] for t in p['minimisers']})}")
    for role, f in cal["by_role"].items():
        L.append(f"  role {role:6s}: n={f['n']} pos {f['n_pos']} neg {f['n_neg']} supported={f['supported']} fit={f['thresholds']}")
    L.append("  shipped THRESHOLDS: " + str({k: THRESHOLDS[k] for k in ("skull_viable_mid", "skull_viable_lo", "skull_dead_mid", "skull_dead_hi",
                                                                      "dps_rel_viable", "dps_rel_dead_hi", "guard_policy", "fort_floor", "gear_cap")}))
    L.append("")
    L.append("label x verdict counts (rows: label 1 = endgame, 0 = not endgame; columns: viable / fragile / not viable)")
    for key, v in cal["eval"].items():
        for stratum in ("all", "adequate"):
            c = v[stratum]
            cm = c["cm"]
            cells = "  ".join(f"y={y}: " + "/".join(str(cm.get((y, x), 0)) for x in ("viable", "fragile", "not viable")) for y in (1, 0))
            dec = "-" if c["decisive_accuracy"] is None else f"{c['decisive_accuracy']:.2f}"
            cost = v["cost_all" if stratum == "all" else "cost_adequate"]
            L.append(f"  {key[0]:18s} {key[1]:5s} {stratum:8s} n={c['n']:3d}  {cells}  abstain {c['abstain']:.2f}  "
                     f"decisive-acc {dec}  alive-acc {c['alive_accuracy']:.2f}  cost {'-' if cost is None else format(cost, '.3f')}")
    L.append("")
    L.append("TEST misclassifications under the shipped thresholds (viable for a not-endgame label, or not viable for an endgame label):")
    for e in cal["test_errors"]:
        L.append(f"  {e['id'][:8]} {e['name'][:36]:36s} label {e['label']} ({e['basis']}) engine {e['engine']} skull {e['skull']} "
                 f"dps {e['dps_mid']:.2f} -> {e['verdict']} (before: {e['before']})")
    return "\n".join(L)


def main(argv=None) -> int:
    """CLI: ``python -m ddoengine.score <build_id> [--json]``, ``--references`` (re-derive the KB references) or ``--viability``
    (refit and report the verdict calibration on src#maint-viability-labels; scores the whole KB, about 20 s)."""
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if "--references" in argv:
        print(json.dumps(derive_references(), indent=1))
        return 0
    if "--viability" in argv:
        cal = calibrate_viability()
        print(format_viability_report(cal))
        return 0
    refs = [a for a in argv if not a.startswith("--")]
    if not refs:
        print(__doc__)
        return 1
    from . import buildmodel
    res = score(buildmodel.load(refs[0]))
    if "--json" in argv:
        print(json.dumps(res, indent=1, default=str))
        return 0
    print(f"{res['build']['name']}  engine={res['engine']}")
    for n, s in res["scenarios"].items():
        d, k = s["dps_rel"], s["skull_held"]["headline"]
        print(f"  {n:9s} DPS_rel {d['mid']:.2f} [{d['lo']:.2f}-{d['hi']:.2f}] ({d['level']})  EHP {s['ehp']['mix']:.0f}  "
              f"skull R{k[0]}/R{k[1]}/R{k[2]}  {s['verdict']['verdict']}  conf={s['confidence']['level']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
