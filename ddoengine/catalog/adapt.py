"""Adapting a published KB build to an intent (``adapt_published``) and assembling cold-start candidates (``cold_start_report``).

Depends on ``core``, ``kb``, ``access`` and ``gearfit``; ``legal`` / ``objectives`` / ``export`` are reached through ``core._sibling``.
Entry points: :func:`adapt_published`, :func:`cold_start_report`, :func:`cold_start`.
"""
from __future__ import annotations

import dataclasses
import random
import re
from collections import Counter

from .. import damage, gear, stats
from .. import scenario as scenario_mod
from .core import CatalogError, RELATED_ENGINES, SEED_MAX_LOG, _data, _field, _objectives, _sibling
from .kb import _id8, _records, role_ids
from .access import _unaccessible, allowed_races, check_intent
from .gearfit import _gear_plan, _load_build, _record_gear_text, conform


def _ns(intent):
    """Attribute view of a dict Intent (legal.access_from_intent reads attributes); real Intents pass through."""
    import types
    return types.SimpleNamespace(**intent) if isinstance(intent, dict) else intent


def _legal_prepare(build, access, intent, legal):
    """Migrate a build to ``access`` and check it strictly; ``(build2, log, error_or_None)``."""
    if hasattr(legal, "migrate"):
        try:
            b2, log = legal.migrate(build, access)
        except Exception as exc:  # noqa: BLE001 - an unfinished legal.migrate must not hide the other seeds
            return build, [], f"legal.migrate raised {type(exc).__name__}: {exc}"
    else:                                                       # check-only mode while legal.migrate is missing
        b2, log = build, [{"op": "skip", "scope": "seed", "subject": "migrate", "reason": "legal.migrate unavailable",
                           "detail": {}}]
    try:
        rep = legal.check(b2, access=access)
    except Exception as exc:  # noqa: BLE001 - an unfinished legal.check is reported as the seed's error, never raised
        return b2, list(log), f"legal.check raised {type(exc).__name__}: {exc}"
    if not rep.get("ok"):
        return b2, list(log), "strict check failed: " + "; ".join(rep.get("errors", [])[:3])
    if len(log) > SEED_MAX_LOG:
        return b2, list(log), f"migration needs {len(log)} changes (> {SEED_MAX_LOG})"
    return b2, list(log), None


# --------------------------------------------------------------------------- published builds adapted to an Intent (app M4a)
def adapt_published(rid: str, intent, data=None, *, repair: bool = True) -> dict:
    """One published (KB) build adapted to an Intent, with no search and no evaluation: the access of the account (:func:`conform`), the fixed
    alignment, then ``legal.migrate`` and the strict ``legal.check`` of the access the Intent describes (``legal.access_from_intent``).

    When the migrated build still fails the strict check and ``repair`` is True, ``moves.repair`` (the generator's legal repair, R1..R7: stats,
    trees, feats, gear; nothing is scored or searched) is tried once; ``repaired`` says so and ``repair_log`` lists its changes.

    Returns ``{"id", "ok", "reason", "build", "access", "log", "access_log", "repaired", "repair_log", "record"}``. ``ok`` is True only when the
    adapted build passes the strict check (and, without repair, needed at most ``SEED_MAX_LOG`` changes); otherwise ``reason`` says why (the same
    wording as :func:`seed_report`'s ``rejected``), and ``build`` is the last state reached. Level D: "strict" means the rules of this project's XML tables, not DDO Builder.
    The record is looked up by id8 (any level-36 KB build, whatever its engine)."""
    data = _data(data)
    legal = _sibling("legal")
    rid = _id8(rid)
    rec = _records().get(rid)
    if rec is None:
        raise CatalogError(f"unknown KB build {rid!r}. Fix: pass an id from kb_ids().")
    out = {"id": rid, "ok": False, "reason": None, "build": None, "access": None, "log": [], "access_log": [], "repaired": False,
           "repair_log": [], "record": rec}
    why = _unaccessible(rec, intent)
    if why:
        out["reason"] = why
        return out
    build, _plan = _load_build(rid)
    build, cnotes = conform(build, intent, rec["engine"], data)
    out["access_log"] = cnotes
    want = _field(intent, "alignment", None)
    if want and build.alignment != want:
        allowed = legal.allowed_alignments(sorted(set(build.classes_by_level or [])), data)
        if want not in allowed:
            out["build"], out["reason"] = build, f"alignment {want} is not playable with the classes {'/'.join(sorted(rec['split']))}"
            return out
        build = dataclasses.replace(build, alignment=want)
        cnotes = cnotes + [{"op": "set", "scope": "alignment", "subject": want, "reason": "the Intent fixes the alignment",
                            "detail": {"was": rec["alignment"]}}]
        out["access_log"] = cnotes
    try:
        access = legal.access_from_intent(_ns(intent), build)
    except Exception as exc:                                   # noqa: BLE001 - one build must not hide the others
        out["build"], out["reason"] = build, f"legal.access_from_intent raised {type(exc).__name__}: {exc}"
        return out
    b2, log, err = _legal_prepare(build, access, intent, legal)
    out.update(build=b2, access=access, log=log, ok=err is None, reason=err)
    if err and repair and err.startswith("strict check failed"):
        from .. import export, moves
        plan = export.GearPlan.from_text(b2.gear_text or "")
        ctx = moves.MoveContext(intent if not isinstance(intent, dict) else _ns(intent), access, [{"id": rid, "build": b2, "gear": plan}], data=None)
        ctx.defer_fill = True                                  # no scored fill: the repair only restores legality
        fixed, rlog = moves.repair(moves.make_candidate(b2, plan), ctx)
        if fixed is not None and legal.check(fixed.build, access=access).get("ok"):
            out.update(build=fixed.build, ok=True, reason=None, repaired=True, repair_log=rlog)
    return out


# --------------------------------------------------------------------------- cold start
def _swap_race(build, race: str, data):
    """The build as another race: its racial tree entries are dropped (their AP are free again), nothing else changes.

    A bare operator for the cold start; the strict check decides whether the result is usable. ``moves.op_race_swap`` is the
    search-time version that also rebuilds the racial tree."""
    racial = {n for n, t in data.trees.items() if t.get("kind") == "racial"}
    return dataclasses.replace(build, race=race, enhancements=[e for e in build.enhancements if e.get("tree") not in racial])


def _shift_class(build, need: str, rng, data, legal=None, access=None, keep=()):
    """The build with the class ``need`` in its split: with 3 classes the smallest is replaced entirely, else the last 1..3
    levels of the main class move to ``need``. Class-tree entries whose tree is no longer accessible are dropped. Bare operator
    for the cold start (``moves.op_class_shift`` is the search-time version); the strict check decides whether it is usable.
    ``keep`` (the required classes) is never the class replaced; when every class of a 3-class split is kept the build is unchanged."""
    cl = dict(build.class_levels or {})
    if need in cl or not cl:
        return build
    cbl = list(build.classes_by_level or [])
    if len(cl) >= 3:
        victims = sorted(c for c in cl if c not in keep)
        if not victims:
            return build
        gone = min(victims, key=lambda c: (cl[c], c))
        cbl = [need if c == gone else c for c in cbl]
        ncl = {c: n for c, n in cl.items() if c != gone}
        ncl[need] = cl[gone]
    else:
        main = max(sorted(cl), key=lambda c: cl[c])
        k = min(cl[main] - 1, rng.choice((1, 2, 3)))
        if k < 1:
            return build
        idx = [i for i, c in enumerate(cbl) if c == main][-k:]
        for i in idx:
            cbl[i] = need
        ncl = dict(cl)
        ncl[main] -= k
        ncl[need] = k
    nb = dataclasses.replace(build, class_levels=ncl, classes_by_level=cbl)
    if legal is not None and hasattr(legal, "tree_access"):
        try:
            ok = set(legal.tree_access(nb, access, data).get("class") or [])
            kinds = {n for n, t in data.trees.items() if t.get("kind") == "class"}
            nb = dataclasses.replace(nb, enhancements=[e for e in nb.enhancements if e.get("tree") not in kinds or e.get("tree") in ok])
        except Exception:                                   # noqa: BLE001, S110 - an unfinished sibling: leave the entries to the strict check
            pass
    return nb


def _seed_name(base_id: str, dest_id: str, g_label: str) -> str:
    """Title of a cold-start seed: ids only, never a word of ``damage.NAME_HINTS``.

    The title is an evaluation input (``damage.detect_engine`` adds ``TITLE_HINT_WEIGHT`` to the family a word names). Round 2 named the
    seeds "cold <engine> ...": "cold" fires the ``caster-cold`` hint and the engine name fires its own (thrower, bow, ...), so every cold
    seed was evaluated under a hint it never earned (bug B1 of src#maint-generator-eval). The ids are hex, the label is "kit" or an id."""
    name = f"assembled {base_id}+{dest_id}+{g_label}"
    if any(re.search(pat, name, re.I) for _fam, pat in damage.NAME_HINTS):          # defensive: cannot happen with hex ids
        raise CatalogError(f"cold-start seed name {name!r} matches a damage.NAME_HINTS pattern. Fix: rename without hint words.")
    return name


def _cold_incoherent(build, legal, access, data) -> str | None:
    """Why an assembled cold seed mixes things that cannot work together, or None: a shield without its proficiency feat, armour or a shield
    the arcane caster cannot wear. The base build and the gear come from different donors, so the combination was never played (round 3,
    findings 2 and 6). The strict ``check_gear`` errors decide. Fighting-style chains the assembled weapons never use (a two-weapon chain
    with a shield and a waraxe, a martial-arts feat next to a shield) are NOT a reason to reject: ``moves.normalize`` retires those feats
    of every seed, and a cold start that rejected them found no seed for a required class (``test_cold_start_for_a_required_class``)."""
    try:
        rep = legal.check_gear(build, None, access, data)
    except Exception:                                                # noqa: BLE001 - an unreadable candidate is judged by the strict check
        return None
    bad = sorted({v["code"] for v in rep["violations"] if v["severity"] == "error"} & {"gear.shield_proficiency", "gear.arcane_failure"})
    return bad[0] if bad else None


class _ColdRun:
    """State and the per-candidate stages of one :func:`cold_start_report` call; every stage that drops a candidate counts it in
    ``rep["rejections"]`` and returns ``None``."""

    def __init__(self, intent, engine: str, data, by_id: dict, rng, legal, legal_ok: bool, want_races, must: tuple, sc, rep: dict):
        self.intent, self.engine, self.data, self.by_id, self.rng = intent, engine, data, by_id, rng
        self.legal, self.legal_ok, self.want_races, self.must, self.sc, self.rep = legal, legal_ok, want_races, must, sc, rep
        self.access = None          # strict-check access, built from the first candidate that needs it

    def assemble(self, base_id: str, dest_id: str, g_label: str, g_text: str):
        """Base build of ``base_id`` with the destinies of ``dest_id`` and the gear text ``g_text``: ``(candidate, log)``, or ``None`` over budget."""
        import copy
        by_id = self.by_id
        base_rec, dest_rec = by_id[base_id], by_id[dest_id]
        declared = base_rec["tomes"].get("destiny_points")
        cap = getattr(self.legal, "DESTINY_DP_BONUS_MAX", 15)      # [E] bonus Destiny Points maximum (91 total - 76 base), 2026-12-16
        bonus = min(int(declared if declared is not None else 15), cap)
        base = None
        if declared is not None and bonus < cap and hasattr(self.legal, "epic_past_life_dp"):
            # legal adds the Epic past-life and Fate Point DP to a declared bonus (legal.model), then caps it
            base, _plan = _load_build(base_id)
            epics = (base.past_lives or {}).get("epic", {})
            bonus = min(bonus + self.legal.epic_past_life_dp(epics) + self.legal.fate_point_dp(base, epics), cap)
        budget = 76 + bonus
        if sum(e[7] for e in dest_rec["dest"]) > budget:
            self.rep["rejections"]["budget"] += 1
            return None
        if base is None:
            base, _plan = _load_build(base_id)
        dest_build, _p2 = _load_build(dest_id)
        plan = _gear_plan(g_text)
        cand = dataclasses.replace(base, destinies=copy.deepcopy(dest_build.destinies), gear_text=plan.text(),
                                   name=_seed_name(base_id, dest_id, g_label))
        log = [{"op": "assemble", "scope": "seed", "subject": f"{base_id}+{dest_id}+{g_label}", "reason": "cold start",
                "detail": {"base": base_id, "destinies": dest_id, "gear": g_label}}]
        return cand, log

    def repair(self, cand, log: list):
        """Repair the race and the required classes the donors lack (appends to ``log``, counts in ``rep["repaired"]``)."""
        rep, rng, legal, legal_ok, intent = self.rep, self.rng, self.legal, self.legal_ok, self.intent
        if self.want_races and cand.race not in self.want_races:               # repair: race
            to = rng.choice(sorted(self.want_races))
            log.append({"op": "swap_race", "scope": "seed", "subject": f"{cand.race} -> {to}", "reason": "Intent.races",
                        "detail": {"was": cand.race}})
            cand = _swap_race(cand, to, self.data)
            rep["repaired"]["race"] += 1
        for need in self.must:                                            # repair: required classes
            if need not in (cand.class_levels or {}):
                if legal_ok and self.access is None:
                    self.access = legal.access_from_intent(_ns(intent), cand)
                before = dict(cand.class_levels)
                cand = _shift_class(cand, need, rng, self.data, legal if legal_ok else None, self.access, keep=self.must)
                log.append({"op": "shift_class", "scope": "seed", "subject": f"{need}", "reason": "Intent.must_classes",
                            "detail": {"was": before, "now": dict(cand.class_levels)}})
                rep["repaired"]["class"] += 1
        return cand

    def prepare(self, cand, log: list):
        """Conform the candidate to the content, then migrate and strictly check it: ``(candidate, access_notes, status)`` or ``None``."""
        rep, legal, intent, data = self.rep, self.legal, self.intent, self.data
        cand, cnotes = conform(cand, intent, self.engine, data)           # content packs, Alter Dark Gift, race-incompatible gear
        status = "unchecked"
        if self.legal_ok:
            try:
                if self.access is None:
                    self.access = legal.access_from_intent(_ns(intent), cand)
                cand, mlog, err = _legal_prepare(cand, self.access, intent, legal)
            except Exception as exc:  # noqa: BLE001 - legal is a sibling under construction: any failure rejects the candidate, with its message
                err, mlog = f"legal raised {type(exc).__name__}: {exc}", []
            if err:
                m = re.search(r"\[([\w.]+)\]", err)
                rep["rejections"]["legal:" + (m.group(1) if m else "other")] += 1
                return None
            log += mlog
            status = "checked"
            why = _cold_incoherent(cand, legal, self.access, data)
            if why:                                                  # round 3 (finding 6): donors of different weapon styles do not make a seed
                rep["rejections"]["incoherent:" + why] += 1
                return None
        return cand, cnotes, status

    def screen(self, cand):
        """Check the Intent's constraints and the detected engine: ``(sheet, detected_engine)`` or ``None`` (counted as rejected)."""
        rep, engine = self.rep, self.engine
        if (self.want_races and cand.race not in self.want_races) or any(c not in (cand.class_levels or {}) for c in self.must):
            rep["rejections"]["constraint"] += 1
            return None
        sheet = stats.compute(cand, self.sc)
        detected, dscores = damage.detect_engine(cand, sheet)
        if detected != engine and not _objectives().role_engine_ambiguous(engine, dscores):
            rep["rejections"]["engine"] += 1
            return None
        return sheet, detected


def cold_start_report(intent, n: int = 60, rng=None, *, data=None) -> dict:
    """:func:`cold_start` with its diagnostics: ``{"seeds", "donors", "attempts", "repaired", "rejections", "constraints"}``.

    ``rejections`` counts why candidates were dropped (``legal:<first error code>``, ``engine``, ``constraint``, ``budget``);
    ``constraints`` lists what the Intent asked for (races, required classes) and how many candidates met it."""
    engine = _field(intent, "engine")
    if not engine or engine not in damage.ENGINES:
        raise CatalogError(f"unknown engine {engine!r}. Fix: set Intent.engine to one of {', '.join(sorted(damage.ENGINES))}.")
    data = _data(data)
    check_intent(intent, data)
    by_id = _records()
    rng = rng if rng is not None else random.Random(f"cold:{_field(intent, 'rng_seed', 1)}:{engine}")
    legal = _sibling("legal")
    legal_ok = legal is not None and all(hasattr(legal, f) for f in ("migrate", "check", "access_from_intent"))
    family = [engine] + list(RELATED_ENGINES.get(engine, ()))
    # Review F07: donors come from every KB build the content tier allows. A donor of the wanted race or class never exists
    # when no KB build has it, so the race and the required classes are repaired on the candidate (_swap_race, _shift_class).
    donors = sorted({rid for e in family for rid in role_ids(e) if not _unaccessible(by_id[rid], intent, relax=True)})
    gear_src = [(rid, _record_gear_text(by_id[rid])) for rid in role_ids(engine, adequate=True)
                if not _unaccessible(by_id[rid], intent, relax=True)]
    kit = gear.load_kits().get(engine)
    if kit:
        gear_src.append(("kit", gear.kit_text(kit, engine)))
    want_races = set(allowed_races(intent, data)) if _field(intent, "races", None) else None
    must = tuple(_field(intent, "must_classes", ()) or ())
    rep = {"seeds": [], "donors": len(donors), "attempts": 0, "repaired": Counter(), "rejections": Counter(),
           "constraints": {"races": sorted(want_races) if want_races else None, "must_classes": list(must)}}
    if not donors or not gear_src:
        rep.update(repaired={}, rejections={})
        return rep
    sc = scenario_mod.get("P0")
    run = _ColdRun(intent, engine, data, by_id, rng, legal, legal_ok, want_races, must, sc, rep)
    out: list[dict] = []
    seen = set()
    attempts = 0
    while len(out) < n and attempts < 4 * n:
        attempts += 1
        base_id = rng.choice(donors)
        dest_id = rng.choice(donors)
        g_label, g_text = rng.choice(gear_src)
        key = (base_id, dest_id, g_label)
        if key in seen:
            continue
        seen.add(key)
        built = run.assemble(base_id, dest_id, g_label, g_text)
        if built is None:
            continue
        cand, log = built
        cand = run.repair(cand, log)
        prepared = run.prepare(cand, log)
        if prepared is None:
            continue
        cand, cnotes, status = prepared
        screened = run.screen(cand)
        if screened is None:
            continue
        sheet, detected = screened
        try:
            rel = damage.relative(sheet, engine, sc)
            dps_rel = float(rel.get("dps_rel") or 0.0)
        except Exception:  # noqa: BLE001 - a candidate the DPS model cannot rate keeps dps_rel 0.0 and sorts last
            dps_rel = 0.0
        out.append({"id": f"cold{len(out):03d}", "build": cand, "gear": _gear_plan(cand.gear_text), "migration_log": log,
                    "access_log": cnotes, "source": "cold", "legal": status, "dps_rel": dps_rel, "engine_detected": detected,
                    "reason": f"cold start: split/trees/feats of {base_id}, destinies of {dest_id}, gear of {g_label}"})
    out.sort(key=lambda s: (-s["dps_rel"], s["id"]))
    for i, s in enumerate(out):
        s["id"] = f"cold{i:03d}"
    rep.update(seeds=out, attempts=attempts, repaired=dict(rep["repaired"]), rejections=dict(rep["rejections"]))
    return rep


def cold_start(intent, n: int = 60, rng=None, *, data=None) -> list[dict]:
    """Assemble up to ``n`` candidates for an engine the KB cannot seed (fewer than 3 adequate builds), ranked by DPS_rel.

    Recipe (level D, deterministic given ``rng``): a base build (race, class split, trees, feats, stats) from the engine
    or a related engine's KB builds, destinies from another donor whose destiny AP fits the base's destiny budget, gear
    from the engine's own adequate KB builds or its reference kit (weapon retargeting is therefore not attempted: gear
    donors are never taken from another engine). Donors are filtered by the content tier only: when ``Intent.races`` or
    ``must_classes`` name something no donor has, the candidate's race is swapped / a class shift is applied (review F07).
    Items and the Alter Dark Gift the content does not cover are replaced or removed (:func:`conform`). Each candidate is
    migrated and strictly checked when legal.py exists (``legal: "checked"``, else ``"unchecked"``), then rejected unless it
    meets the constraints and ``damage.detect_engine`` still returns the Intent's engine. Sorted by tier-1 DPS_rel (mid)
    descending; ``dps_rel`` is kept in the record for the caller. :func:`cold_start_report` adds the diagnostics.
    """
    return cold_start_report(intent, n, rng, data=data)["seeds"]
