"""Seed selection for a run: ranking, diversification, related-engine donors, cold-start fallback, survey of real seeds per tier.

Depends on ``core``, ``kb``, ``access``, ``gearfit`` and ``adapt``. ``COLD_ATTEMPTS`` / ``COLD_KEEP`` are read here only (tests patch
``ddoengine.catalog.selection.COLD_ATTEMPTS``). Entry points: :func:`seed_report`, :func:`seeds`, :func:`seed_survey`, :func:`seed_candidates`.
"""
from __future__ import annotations

import dataclasses
import re
from collections import Counter

from .. import buildmodel, damage, gear, score, stats
from .. import scenario as scenario_mod
from .core import (
    CONTENT_LEVELS, CatalogError, MIN_ENGINE_SEEDS, RELATED_ENGINES, SEED_COUNT, SEED_MIN_BEFORE_RELATED, _data,
    _field, _objectives, _sibling,
)
from . import own as own_mod
from .kb import _CATALOG, base_notices, no_builds_message, _id8, _is_bare_id, _records, _seed_id, kb_ids, role_ids
from .access import _tier, _unaccessible, check_intent
from .gearfit import _gear_plan, _load_build, conform
from .adapt import _legal_prepare, _ns, cold_start_report


COLD_ATTEMPTS = 60                             # [D] spec 7.1 cold start assembles K = 60 candidates, 2026-11-06
COLD_KEEP = 6                                  # [D] spec 7.1 cold start keeps the top 6


def _features(rec: dict) -> set:
    """Structural features for diversification: race, classes, main trees (>= 6 AP), destinies."""
    ap: Counter = Counter()
    for e in rec["enh"]:
        ap[("tree", e[0])] += e[7]
    for e in rec["dest"]:
        ap[("dest", e[0])] += e[7]
    return {("race", rec["race"])} | {("cls", c) for c in rec["split"]} | {k for k, v in ap.items() if v >= 6}


def _distance(a: set, b: set) -> float:
    u = a | b
    return 1.0 - (len(a & b) / len(u)) if u else 0.0


def _quality(rec: dict) -> tuple:
    return (-rec["likes"], -rec["views"], rec["id"])


def _diversify(ids: list[str], n: int, first: str | None = None, chosen: list[str] | None = None) -> list[str]:
    """Deterministic farthest-first selection of up to ``n`` ids (quality, then id, break ties)."""
    by_id = _records()
    feats = {i: _features(by_id[i]) for i in ids}
    out = list(chosen or [])
    pool = [i for i in sorted(ids, key=lambda i: _quality(by_id[i])) if i not in out]
    if first and first in pool and not out:
        out.append(first)
        pool.remove(first)
    while pool and len(out) < n:
        if not out:
            pick = pool[0]
        else:
            pick = max(pool, key=lambda i: min(_distance(feats[i], feats[o] if o in feats else _features(by_id[o])) for o in out))
        out.append(pick)
        pool.remove(pick)
    return out


class _SeedPicker:
    """Mutable state and the selection stages of one :func:`seed_report` call (explicit, KB, kit, related), in spec 7.1 order."""

    def __init__(self, intent, engine: str, data, by_id: dict, legal, legal_ok: bool, include_illegal: bool, n: int):
        self.intent, self.engine, self.data, self.by_id = intent, engine, data, by_id
        self.legal, self.legal_ok, self.include_illegal, self.n = legal, legal_ok, include_illegal, n
        self.rejected: list[dict] = []
        self.seeds_out: list[dict] = []
        self.held: list[dict] = []
        self.access = None          # the access of the first accepted seed: it fixes past lives, tomes and AP declarations of the run

    def finish(self, rid: str, build, plan, source: str, reason: str, extra: dict | None = None) -> bool:
        """Normalise one candidate; append to seeds_out or rejected. Returns True when accepted."""
        intent, legal = self.intent, self.legal
        build, cnotes = conform(build, intent, self.engine, self.data)    # review F3, F7: content packs, Alter Dark Gift, race-incompatible gear
        if cnotes:
            plan = _gear_plan(build.gear_text) if build.gear_text else plan
        if not self.legal_ok:
            log = [{"op": "skip", "scope": "seed", "subject": rid, "reason": "legal.py unavailable: seed used as published",
                    "detail": {}}]
            self.seeds_out.append({"id": rid, "build": build, "gear": plan, "migration_log": log, "access_log": cnotes, "source": source,
                                   "reason": reason, **(extra or {})})
            return True
        first = self.access is None
        try:
            access = self.access if not first else legal.access_from_intent(_ns(intent), build)
        except Exception as exc:  # noqa: BLE001 - legal is a sibling under construction: the seed is rejected with the message
            self.rejected.append({"id": rid, "reason": f"legal.access_from_intent raised {type(exc).__name__}: {exc}"})
            return False
        b2, log, err = _legal_prepare(build, access, intent, legal)
        plan2 = _gear_plan(b2.gear_text) if b2.gear_text else plan
        rec = {"id": rid, "build": b2, "gear": plan2, "migration_log": log, "access_log": cnotes, "source": source, "reason": reason,
               **(extra or {})}
        if err:
            self.rejected.append({"id": rid, "reason": err})
            if self.include_illegal:
                self.held.append(dict(rec, legal_ok=False, legal_error=err))
            return False
        if first:
            self.access = access
        self.seeds_out.append(rec)
        return True

    def n_engine_seeds(self) -> int:
        return sum(1 for s in self.seeds_out if s["source"] in ("user", "reference", "kb"))

    def add_explicit(self) -> None:
        """Stage 1: explicit seeds (the user's choice: access is checked, engine and gear adequacy are not)."""
        intent, by_id = self.intent, self.by_id
        for ref in _field(intent, "seeds", ()) or ():
            rid = _seed_id(ref)
            if any(s["id"] == rid for s in self.seeds_out):
                if str(ref) != rid and not any(r["id"] == rid for r in self.rejected):
                    self.rejected.append({"id": rid, "reason": f"duplicate seed id {rid!r}: {ref} is not added again"})
                continue                # a repeated explicit id is one seed
            if rid in by_id and _is_bare_id(ref):
                why = _unaccessible(by_id[rid], intent)
                if why:
                    self.rejected.append({"id": rid, "reason": why})
                    continue
                build, plan = _load_build(rid)
                self.finish(rid, build, plan, "user", f"requested seed {rid} ({by_id[rid]['engine']}, '{by_id[rid]['name']}')")
            else:
                try:
                    build = own_mod.load_own(ref) if str(ref).lower().endswith(".ddobuild") else buildmodel.load(str(ref))
                except Exception as exc:  # noqa: BLE001 - any unreadable build file is reported as rejected, never raised
                    self.rejected.append({"id": str(ref), "reason": f"cannot load: {type(exc).__name__}: {exc}"})
                    continue
                self.finish(rid, build, _gear_plan(build.gear_text or ""), "user", f"requested seed {ref}")

    def _first_leveling_id(self, cands: list, first_id):
        """Round 6 W-F: with a leveling spec the first seed is the best Leveling-tagged build (design 5.5); ``first_id`` otherwise."""
        by_id = self.by_id
        try:
            from .. import leveling_early
            tagged = set(leveling_early.leveling_pool(self.engine))
            by_q = [c for c in sorted(cands, key=lambda i: _quality(by_id[i])) if c in tagged]
            first_id = by_q[0] if by_q else first_id
        except Exception:       # noqa: BLE001, S110 - a preference only; the legacy order stays
            pass
        return first_id

    def add_kb(self) -> list:
        """Stages 2-3: pinned reference first, then the engine's adequate KB builds, diversified; walk the whole order so that a
        rejected seed is replaced by the next one. Returns the accessible candidate ids (before selection)."""
        intent, engine, by_id = self.intent, self.engine, self.by_id
        cands, why_not = [], {}
        for rid in role_ids(engine, adequate=True):
            why = _unaccessible(by_id[rid], intent)
            if why:
                why_not[rid] = why
            else:
                cands.append(rid)
        ref_pin = score.REFERENCE_BUILDS.get(engine)
        ref_id = _id8(ref_pin) if ref_pin else None
        have = {s["id"] for s in self.seeds_out}
        cands = [c for c in cands if c not in have]
        first_id = ref_id if ref_id in cands else None
        if _field(intent, "leveling") is not None and cands:
            first_id = self._first_leveling_id(cands, first_id)
        for rid in _diversify(cands, len(cands), first=first_id):
            if len(self.seeds_out) >= self.n:
                break
            build, plan = _load_build(rid)
            rec = by_id[rid]
            source = "reference" if rid == ref_id else "kb"
            split_txt = "/".join(f"{c} {lv}" for c, lv in sorted(rec["split"].items(), key=lambda kv: (-kv[1], kv[0])))
            reason = (f"{'pinned reference' if source == 'reference' else ('own build' if rec.get('own') else 'KB build')} {rid} ({engine}, '{rec['name']}', "
                      f"{split_txt}, {rec['race']})")
            self.finish(rid, build, plan, source, reason)
        for rid, why in sorted(why_not.items()):
            self.rejected.append({"id": rid, "reason": why})
        return cands

    def add_kit(self) -> None:
        """Stage 3b: engine builds whose own gear is inadequate keep their skeleton and take the engine's reference kit (level D):
        gear is a gene the search optimises anyway, a skeleton of the right engine is worth more than a related donor."""
        intent, engine, by_id = self.intent, self.engine, self.by_id
        kit = gear.load_kits().get(engine)
        if self.n_engine_seeds() < SEED_MIN_BEFORE_RELATED and kit:
            sc = scenario_mod.get("P0")
            have = {s["id"] for s in self.seeds_out}
            pool2 = [rid for rid in role_ids(engine) if not by_id[rid]["adequate"] and rid not in have
                     and not _unaccessible(by_id[rid], intent)]
            for rid in _diversify(pool2, len(pool2)):
                if self.n_engine_seeds() >= SEED_MIN_BEFORE_RELATED or len(self.seeds_out) >= self.n:
                    break
                build, _ = _load_build(rid)
                plan = _gear_plan(gear.kit_text(kit, engine))
                build = dataclasses.replace(build, gear_text=plan.text())
                detected, _scores = damage.detect_engine(build, stats.compute(build, sc))
                if detected != engine and not _objectives().role_engine_ambiguous(engine, _scores):
                    self.rejected.append({"id": rid, "reason": f"engine {detected} after the reference kit replaced its gear"})
                    continue
                rec = by_id[rid]
                self.finish(rid, build, plan, "kb", f"{'own' if rec.get('own') else 'KB'} build {rid} ({engine}, '{rec['name']}') with the {engine} reference kit "
                            f"instead of its own inadequate gear ({rec['gear_lines']} lines, grade {rec['gear_grade']}); level D",
                            {"gear_source": "kit"})

    def add_related(self) -> None:
        """Stage 4: related engines (transplant / crossover donors) when fewer than 6 seeds."""
        intent, engine, by_id = self.intent, self.engine, self.by_id
        if len(self.seeds_out) < SEED_MIN_BEFORE_RELATED:
            have = {s["id"] for s in self.seeds_out}
            pool = [rid for other in RELATED_ENGINES.get(engine, ()) for rid in kb_ids(other, adequate=True)
                    if rid not in have and not _unaccessible(by_id[rid], intent)]
            added = 0
            for rid in _diversify(pool, len(pool)):
                if added >= SEED_MIN_BEFORE_RELATED or len(self.seeds_out) >= self.n:
                    break
                build, plan = _load_build(rid)
                rec = by_id[rid]
                if self.finish(rid, build, plan, "related", f"donor from related engine {rec['engine']} (build {rid}, "
                               f"'{rec['name']}'): used by transplant and crossover only"):
                    added += 1


def seed_report(intent, n: int = SEED_COUNT, *, data=None, include_illegal: bool = False, cold: bool = True) -> dict:
    """Select seeds for an Intent and report everything that was rejected and why.

    Returns ``{"seeds": [...], "rejected": [{"id","reason"}], "cold_start": bool, "legal_available": bool,
    "engine", "n_kb_candidates", "access_key"}``; each seed is ``{"id","build","gear","migration_log","source","reason"}``
    with source ``user`` (``intent.seeds``), ``reference`` (pinned ``score.REFERENCE_BUILDS``), ``kb``, ``related`` or ``cold``;
    ``access_log`` lists what :func:`conform` changed so that the seed fits the Intent's content (items of a pack the account does
    not own, items its race cannot wear, the Alter Dark Gift without the Chill of Ravenloft saga: review F3, F7);
    a ``kb`` seed carries ``gear_source: "kit"`` when its own gear was inadequate and the engine's reference kit replaced it.
    Order of selection (spec 7.1): explicit seeds; pinned reference; KB builds of the engine with adequate gear, accessible,
    diversified by race / classes / trees / destinies; accessible engine builds with inadequate gear wearing the engine's
    reference kit (only while fewer than 6 seeds); related-engine builds (donors for transplant and crossover, never
    searched as such) when fewer than 6; cold start when fewer than 3 engine seeds. When legal.py has ``migrate``, ``check``
    and ``access_from_intent`` each seed is migrated and strictly checked (rejected if not ok or more than ``SEED_MAX_LOG``
    notes); the first accepted seed fixes the past lives, tomes and AP declarations of the whole run (``keep-seed``) and all
    others are normalised to it. ``include_illegal=True`` appends the rejected-by-legal seeds (``legal_ok: False``,
    ``legal_error``) after the accepted ones, for a caller that can repair them (``moves.repair``); never searched as is.
    ``cold=False`` only reports that a cold start is needed (``cold_start: True``) without assembling candidates.
    """
    engine = _field(intent, "engine")
    if not engine or engine not in damage.ENGINES:
        raise CatalogError(f"unknown engine {engine!r}. Fix: set Intent.engine to one of {', '.join(sorted(damage.ENGINES))}.")
    data = _data(data)
    check_intent(intent, data)                                  # review F07: a typo is an error, not "no seed"
    by_id = _records()
    if not by_id and not (_field(intent, "seeds", ()) or ()):         # neither the base nor an own build: no legal start can be made
        raise CatalogError(no_builds_message())
    legal = _sibling("legal")
    legal_ok = legal is not None and all(hasattr(legal, f) for f in ("migrate", "check", "access_from_intent"))
    picker = _SeedPicker(intent, engine, data, by_id, legal, legal_ok, include_illegal, n)
    picker.add_explicit()                                       # 1. explicit seeds
    cands = picker.add_kb()                                     # 2-3. pinned reference, then the engine's adequate KB builds
    picker.add_kit()                                            # 3b. inadequate gear: the engine's reference kit
    picker.add_related()                                        # 4. related engines (donors)
    seeds_out, rejected = picker.seeds_out, picker.rejected
    for sk in (_CATALOG.get("doc") or {}).get("own", {}).get("skipped", ()):       # own builds the catalog could not use: said at every run, never silent
        rejected.append({"id": sk["file"], "reason": f"own build {sk['file']} skipped: {sk['reason']}"})

    # 5. cold start when the engine itself offers fewer than 3 seeds
    need_cold = picker.n_engine_seeds() < MIN_ENGINE_SEEDS
    cold_diag = None
    if need_cold and cold:
        cold_diag = cold_start_report(intent, n=COLD_ATTEMPTS, data=data)
        for cand in cold_diag["seeds"][:COLD_KEEP]:
            cand = dict(cand)
            cand.pop("dps_rel", None)
            seeds_out.append(cand)
    seeds_out.extend(picker.held)
    hint = None
    if need_cold and cold and not any(s["source"] in ("user", "reference", "kb", "cold") for s in seeds_out):
        hint = _no_seed_hint(intent, cold_diag)
    out = {"seeds": seeds_out, "rejected": rejected, "cold_start": need_cold, "legal_available": legal_ok, "engine": engine,
           "n_kb_candidates": len(cands), "access_key": picker.access.key() if picker.access is not None else None,
           "cold_diagnostics": cold_diag and {k: v for k, v in cold_diag.items() if k != "seeds"}, "hint": hint}
    notices = base_notices()
    if notices:                  # only without the scraped base: the report of a run that has it keeps its exact shape
        out["notices"] = notices
    return out


def _no_seed_hint(intent, diag: dict | None) -> str:
    """The advice for a run that has no seed at all, from what the cold start could not do (review F07)."""
    engine = _field(intent, "engine")
    d = diag or {}
    if not d.get("donors"):
        return (f"no KB build of {engine} or of its related engines is usable with content {_tier(intent)!r}. "
                f"Fix: widen --access, or pass --seeds with KB ids or a build file.")
    rej = d.get("rejections") or {}
    cons = d.get("constraints") or {}
    top = ", ".join(f"{k} x{v}" for k, v in sorted(rej.items(), key=lambda kv: -kv[1])[:3]) or "no attempt survived"
    asked = []
    if cons.get("races"):
        asked.append("races " + "/".join(cons["races"]))
    if cons.get("must_classes"):
        asked.append("classes " + "/".join(cons["must_classes"]))
    if asked:
        return (f"the cold start tried {d.get('attempts')} candidate(s) for {engine} with {' and '.join(asked)} and none passed the strict "
                f"check ({top}). Fix: relax one of the constraints, widen --access, or pass --seeds with a build file that already "
                f"has them.")
    return (f"the cold start tried {d.get('attempts')} candidate(s) for {engine} and none passed ({top}). "
            f"Fix: widen --access, or pass --seeds with KB ids or a build file.")


def seeds(intent, n: int = SEED_COUNT, *, data=None, include_illegal: bool = False) -> list[dict]:
    """Seed records for a run: ``[{"id","build","gear","migration_log","source","reason"}]`` (see :func:`seed_report`)."""
    return seed_report(intent, n, data=data, include_illegal=include_illegal)["seeds"]


def screen(engine: str, kind: str, force: bool = False) -> dict:
    """Optional single-change priors (D21, Wave 3): not implemented in this wave."""
    raise CatalogError("catalog.screen is optional (D21) and not implemented. "
                       "Fix: run generate without --screen; operator weights are 0.6 KB frequency + 0.4 uniform.")


# --------------------------------------------------------------------------- summary and CLI
def seed_survey(engines=None, tiers=CONTENT_LEVELS, *, data=None) -> dict:
    """Real seed counts per engine and content tier, after legal migration and strict check (cold start not assembled).

    ``{engine: {tier: {"engine_seeds", "kit_gear", "related", "rejected", "cold_start", "rejection_reasons"}}}``
    where ``engine_seeds`` counts user/reference/kb seeds and ``cold_start`` says the engine has fewer than 3 of them.
    """
    out: dict = {}
    for eng in (engines or sorted(damage.ENGINES)):
        out[eng] = {}
        for tier in tiers:
            rep = seed_report({"engine": eng, "content": tier, "rng_seed": 1}, data=data, cold=False)
            src = Counter(s["source"] for s in rep["seeds"])
            reasons = Counter(re.sub(r"[\s\d]+", " ", r["reason"]).strip()[:60] for r in rep["rejected"])
            out[eng][tier] = {"engine_seeds": src["user"] + src["reference"] + src["kb"],
                              "kit_gear": sum(1 for s in rep["seeds"] if s.get("gear_source") == "kit"),
                              "related": src["related"], "rejected": len(rep["rejected"]), "cold_start": rep["cold_start"],
                              "legal_available": rep["legal_available"],
                              "rejection_reasons": dict(reasons.most_common(5))}
    return out


def seed_candidates(engine: str, intent=None) -> list[str]:
    """Adequate-gear KB builds of an engine that the Intent's access allows (the upper bound of KB seeds)."""
    by_id = _records()
    return [rid for rid in kb_ids(engine, adequate=True) if not _unaccessible(by_id[rid], intent)]
