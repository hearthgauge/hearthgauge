"""Turns a chosen build into an exportable package: component provenance and evidence levels, requirements summary, generated name,
leveling blocks and ``_export_package``. Depends on ``params`` and ``runstate``."""
from __future__ import annotations

import collections
import contextlib
import dataclasses
import math
import os

from .. import cache as _cache
from .. import export, legal, moves, objectives
from .params import ALL_TERMS, COMPONENT_TERMS, HINT_WORDS, LEVEL_ORDER
from .runstate import _Run, jsonable


# --------------------------------------------------------------------------- provenance aggregation
def _origin_kind(origin: str) -> str:
    kind = (origin or "").split(":", 1)[0]
    return kind if kind in ("kb", "template", "screened", "improvised", "repair", "intent") else ("kb" if kind == "seed" else "other")


def component_evidence(component: str, origin: str, has_ablation: bool, levels: dict | None, terms: dict | None) -> tuple:
    """``(evidence level, basis)`` of one provenance record (finding F10).

    A component copied from a published build (``kb:``, ``seed:``, ``template:``, ``intent``) with no ablation claims no modelled gain:
    its evidence is ``E`` (legality, basis ``legality``). Any other component (improvised, screened, repair, or one with an ablation)
    gets the worst level among the damage terms its kind can move (``COMPONENT_TERMS``) that are non-zero in this build's tier-2 result
    (basis ``terms:...``); ``D`` when none of them is measured. The map is a coarse level-D approximation, written in the generator notes of the maintainers."""
    kind = _origin_kind(origin)
    if kind in ("kb", "template", "intent") and not has_ablation:
        return "E", "legality"
    mapped = [t for t in COMPONENT_TERMS.get(component, ALL_TERMS) if (terms or {}).get(t) and (levels or {}).get(t) in LEVEL_ORDER]
    if not mapped:
        return "D", "terms:none"
    return max((levels[t] for t in mapped), key=LEVEL_ORDER.get), "terms:" + ",".join(mapped)


def aggregate_provenance(cand, ablations: dict | None = None, evidence: str = "D", *, levels: dict | None = None, terms: dict | None = None) -> dict:
    """Provenance of a candidate in the format of design section 8: records with ids and evidence level, ``origin_share`` weighted
    by AP spent (trees, destinies) or one unit (feats and the rest), and the seed id (largest share of ``kb:<id8>`` weight).

    With ``levels`` and ``terms`` (the tier-2 ``levels`` / ``terms``) each record gets its own evidence level and ``basis``
    (``component_evidence``); without them every record carries the build-wide ``evidence`` (legacy form)."""
    b = cand.build
    ap = collections.Counter()
    for e in list(b.enhancements or []) + list(b.destinies or []):
        ap[e.get("tree")] += int(e.get("ap") or 0)
    recs, share, by_seed = [], collections.Counter(), collections.Counter()
    for i, p in enumerate(sorted(cand.prov, key=lambda p: (p.component, p.subject))):
        w = float(ap.get(p.subject, 0)) if p.component in ("tree", "destiny") else 1.0
        w = w if w > 0 else 1.0
        kind = _origin_kind(p.origin)
        share[kind] += w
        if p.origin.startswith(("kb:", "seed:")):
            by_seed[p.origin.split(":", 1)[1][:8]] += w
        key = moves.component_key(p.component, p.subject)
        abl = ablations.get(key) if ablations and key in ablations else None
        if levels is not None:
            ev, basis = component_evidence(p.component, p.origin, abl is not None, levels, terms)
        else:
            ev, basis = evidence, "build"
        rec = {"id": f"p{i + 1:04d}", "component": p.component, "subject": p.subject, "origin": p.origin, "op": p.op,
               "parents": list(p.parents), "evidence": ev, "evidence_basis": basis, "detail": jsonable(p.detail)}
        if abl is not None:
            rec["ablation"] = abl
        recs.append(rec)
    total = sum(share.values()) or 1.0
    fl = lambda k: math.floor(share.get(k, 0.0) / total * 1e4 + 1e-9) / 1e4     # round 4: truncated, so the six shares never add up to more than 1 (rounding gave 1.0001)
    return {"records": recs, "origin_share": {k: fl(k) for k in ("kb", "template", "screened", "improvised", "repair")},
            "origin_share_other": fl("other"), "by_seed": dict(by_seed)}


def _worst_level(levels: dict, terms: dict) -> str:
    got = [levels.get(k) for k, v in (terms or {}).items() if v and levels.get(k) in LEVEL_ORDER]
    return max(got, key=LEVEL_ORDER.get) if got else "D"


def content_requirements_extra(build, data=None) -> tuple:
    """Requirements the past lives and tomes do not show (round 3, findings 12 and 13): ``(lines, flags)``.

    * An iconic race whose first class is not its iconic class (a Dhampir Dark Bargainer that starts as a Wizard) is reachable only by a
      Lesser Reincarnation after level 15, which has its own DP cost and, for an archetype, an unlock (Compendium Iconic_Races: the class of
      the first level cannot be changed by a Lesser Reincarnation before level 15; maintainer game-knowledge note on iconic reincarnation, section
      0.6 and the table of 7.4: 0 to 1 595 DP). [D] 2026-11-07
    * An Alter Dark Gift (and its level-30 upgrade) is the Shrine to the Mists gift: Chill of Ravenloft (paid saga) for the Offering to
      the Dark Powers, not before the heroic saga (about level 8), a Greater Offering at 30 for the upgrade, lost on a True Reincarnation;
      the Builder puts the slot at level 4 by convention (maintainer game-knowledge note on dark gifts, rules 2, 4, 5, 7). [D] 2026-11-07"""
    D = data if data is not None else _cache.load()
    lines, flags = [], []
    if not getattr(build, "race", None):
        return lines, flags
    race = D.races.get(build.race) or {}
    ic = race.get("iconic_classes") or []
    first = (build.classes_by_level or [None])[0]
    if ic and first and first not in ic and (D.classes.get(first) or {}).get("base_class") not in ic:
        lines.append(f"{build.race} starts as {'/'.join(ic)} in the game; this build is {first} from level 1: a Lesser Reincarnation after "
                     f"level 15 (heart of Wood +0 to +5, 0 to 1 595 DP, plus the archetype unlock if any) is needed to get there "
                     f"(iconiques-reincarnation.md sections 0.6, 7.4)")
        flags.append("iconic_class_override")
    gifts = [f for f in build.feats or [] if f.get("slot") in ("Alter Dark Gift", "Dark Gift Upgrade")]
    if gifts:
        names = ", ".join(sorted({f["name"] for f in gifts}))
        lines.append(f"{names}: Dark Gift from the Shrine to the Mists (Chill of Ravenloft saga, paid, for the Offering to the Dark Powers; "
                     f"not before the heroic saga, about level 8; the level-30 upgrade needs a Greater Offering; lost on a True Reincarnation); "
                     f"the level-4 slot is the Builder's convention (dark-gifts.md rules 2, 4, 5, 7)")
        flags.append("needs_dark_gift_shrine")
    return lines, flags


def requires_summary(build, access=None) -> dict:
    """What a player must already have for the build to be makeable (finding F13): past lives, tomes, destiny point bonus.

    Read from the exported build's own declarations (``legal.apply_access`` wrote them from the run's Access). Level D: the
    sources of tomes and the sale dates come from a maintainer game-knowledge note on VIP and F2P access and can change."""
    lives = build.past_lives or {}
    per = {cat: sum(int(n) for n in (lives.get(cat) or {}).values()) for cat in export.PAST_LIFE_ORDER}
    kinds = {cat: len(lives.get(cat) or {}) for cat in export.PAST_LIFE_ORDER}
    tomes = build.tomes or {}
    ability = {a: int(tomes[a]) for a in export.ABILITIES if tomes.get(a)}
    racial, universal = int(tomes.get("racial_ap") or 0), int(tomes.get("universal_ap") or 0)
    bonus = int(tomes.get("destiny_points") or 0)
    total_lives = sum(per.values())
    flags = []
    if ability or racial or universal or bonus:
        flags.append("assumes_endgame_tomes")
    if total_lives:
        flags.append("assumes_past_lives")
    parts = []
    if total_lives:
        parts.append(f"{per['class']} class lives, {per['race']} racial lives ({kinds['race']} races), {per['iconic']} iconic lives, "
                     f"{per['epic']} epic lives")
    else:
        parts.append("no past lives")
    parts.append("ability tomes " + (", ".join(f"{a[:3].upper()} +{v}" for a, v in ability.items()) if ability else "none"))
    parts.append(f"{racial} racial AP tome(s), {universal} universal AP tome(s)")
    parts.append(f"destiny points bonus {bonus} (total {76 + bonus} DP)")
    note = ("Tomes are Store purchases or Total Favor rewards; VIP does not give them. The 4th universal AP tome (Terror of Demogorgon) is "
            "on sale from 2027-01 (maintainer game-knowledge note on VIP and F2P access, level D).") if universal >= 4 else None
    extras, xflags = content_requirements_extra(build)
    flags += [f for f in xflags if f not in flags]
    return {"extras": extras, "past_lives_total": total_lives, "past_lives": per, "past_life_kinds": kinds, "ability_tomes": ability, "racial_ap_tomes": racial,
            "universal_ap_tomes": universal, "destiny_points_bonus": bonus, "destiny_points_total": 76 + bonus,
            "point_buy": getattr(build, "point_buy", None), "flags": flags, "line": "; ".join(parts), "note": note, "level": "D"}


def _name_hints(name: str) -> tuple:
    from .. import damage
    import re
    return tuple(fam for fam, pat in damage.NAME_HINTS if re.search(pat, name or "", re.I))


def generated_name(build, evaluated_name: str | None, role: str, rid: str) -> str:
    """Name of a delivered build, taken from the final build (race and class split), not from the seed (finding F12).

    The title is an evaluation input (``damage.NAME_HINTS``: words such as "tank", "bow" or "cold" change the detected family, and
    ``objectives.fingerprint`` carries the title hints), so the hint families that must survive are those of ``evaluated_name`` = the
    name of the candidate AS EVALUATED (``cand.build.name``), never those of the seed the provenance attributes it to (finding B1: a
    cold-start candidate evaluated as "cold thrower ..." was exported with the hints of its KB seed "Warforged Knife Thrower", the
    fingerprint changed and 7 candidates were withheld with ``fingerprint_equal``). The run id in the "[generated ...]" suffix is a second source of hint
    words: it starts with the engine name, and "thrower-s1-..." fires the thrower hint on a candidate evaluated without it (found when the first fix
    still withheld 8 candidates of the thrower run), so it is shortened when it would add a hint. The hint word is appended only for a family the
    evaluated name had and the description lacks; a description that would ADD a hint the candidate was not evaluated with (a class
    named "Inquisitive" or "Arcane Archer") falls back to the race only, so the delivered name never carries a hint word that was
    not part of the evaluation. The seed's own name goes to the provenance block."""
    want = _name_hints(evaluated_name or "")
    # the run id ends up in the title and starts with the engine name: "thrower-s1-..." matches the thrower hint (\bthrowers?\b), "bow-s1-..." the
    # bow hint, "tank-..." and "healer-..." theirs. The id is therefore tried as is, then without the engine prefix, then replaced by "run".
    tails = [rid] + [t for t in (rid.split("-", 1)[-1], "run") if t != rid]
    for base in (export.describe_build(build), export.describe_build(build, classes=False), "Generated build"):
        name = base + "".join(" " + HINT_WORDS[f] for f in want if f not in _name_hints(base))
        for tail in tails:
            full = f"{name} [generated {role} {tail}]"
            if _name_hints(full) == want:
                return full
    return f"{export.describe_build(build, classes=False)} [generated {role} run]"


def leveling_v2_block(run: _Run, build) -> dict | None:
    """Round 7 (design 3.6): the leveling v2 report of one finalist (``leveling_score.score_levels``, checkpoint levels, gear cannith, first life).
    Report only: it never prunes or ranks.  A failure is reported, never hidden, and never blocks a proposal; None when the option is off."""
    if not run.opt.get("leveling_v2"):
        return None
    from .. import leveling_score
    role = {"tank": "tank", "healer": "healer"}.get(run.intent.role)
    try:
        rep = leveling_score.score_levels(build, role=role, difficulty=leveling_score.LEVELING_DIFFICULTY)
        d = rep.to_dict()
    except Exception as exc:      # noqa: BLE001 - reported in the proposal, never hidden
        return {"error": f"{type(exc).__name__}: {exc}", "flags": ["leveling_v2_unavailable"]}
    summary = {"schema": d.get("schema"), "role": d.get("role"), "G": d.get("G"), "G_r": d.get("G_r"), "G_min_band": d.get("G_min_band"),
               "G_tiers": d.get("G_tiers"), "weak_bands": d.get("weak_bands"), "dead_zones": d.get("dead_zones"), "flags": d.get("flags"),
               "interval": d.get("interval"), "evidence": d.get("evidence")}
    return {"result": d, "summary": summary, "text": rep.render_text()}


def leveling_block(run: _Run, build) -> dict | None:
    """Round 6 W-F: the report-only leveling stage of one finalist (design 5.1 phase 1; trust rung T0, the violation is computed and never used to
    prune). Returns ``{"result", "plan", "notes", "summary"}`` or ``{"error": ...}`` (a failure is reported, never hidden, and never blocks a proposal);
    None when the intent has no spec."""
    spec = run.intent.leveling
    if spec is None:
        return None
    from .. import leveling
    try:
        res = leveling.evaluate_levels(build, spec, tier="full", engine=run.intent.engine, past_lives=run.intent.past_lives,
                                       content=run.intent.content, workers=1)
        plan = leveling.plan_rows(build, spec, past_lives=run.intent.past_lives, content=run.intent.content)
    except Exception as exc:      # noqa: BLE001 - report-only: the proposal is delivered, the failure is in its JSON
        return {"error": f"{type(exc).__name__}: {exc}", "flags": ["leveling_unavailable"]}
    bands = [{k: b.get(k) for k in ("lo", "hi", "mean_lo", "min_lo", "pass", "reason", "online_level", "first_ok_level", "dead_levels")}
             | {"target": (b.get("target") or {}).get("name"), "dead_zones": b.get("dead_zones") or []} for b in res.get("bands") or []]
    acc_lev, acc_fin = res.get("access_leveling"), run.access.to_dict() if hasattr(run.access, "to_dict") else None
    summary = {"spec": res["spec"], "spec_key": res["spec_key"], "trust_rung": res["trust_rung"], "use_effective": res["use_effective"],
               "use_note": res.get("use_note"), "gear_policy": res["gear_policy"], "gear": res["gear"], "cell": res["cell"],
               "access_final": {"past_lives": run.intent.past_lives, "tomes": run.intent.tomes, "content": run.intent.content, "access": acc_fin},
               "access_leveling": acc_lev, "bands": bands, "online_level": res.get("online_level"), "weakest_dimension": res.get("weakest_dimension"),
               "violation": res.get("violation"), "violation_use": res.get("violation_use"), "flags": list(res["flags"]),
               "reference": {k: (res.get("reference") or {}).get(k) for k in ("engine", "kind", "status", "n")},
               "comfort_lo": {str(r["level"]): (r.get("comfort") or {}).get("lo") for r in res["levels"]}}
    return {"result": res, "plan": plan, "summary": summary, "notes": export.leveling_notes(res, plan)}


def _ddodata_check(run: _Run, cand, text: str) -> dict:
    """Run ``ddodata`` on a temporary copy of the exported text; returns the ``ddodata_*`` entries of the checks."""
    tmp = run.state_dir / f"_check-{cand.fp[:10]}-{os.getpid()}.build.txt"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(text, encoding="utf-8", newline="\n")
    try:
        dd = export.ddodata_check(tmp)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()
    return {"ddodata_errors": dd["errors"], "ddodata_warnings": len(dd["warnings"])}


def _check_export(run: _Run, entry: dict, cand, text: str, reloaded) -> tuple:
    """M4-1 / M4-3: the written text must reload to the same build and the same vector, and stay legal. Returns ``(checks, legal_report)``."""
    checks = {"fingerprint_equal": objectives.fingerprint(reloaded) == cand.fp}
    again = objectives.evaluate(reloaded, run.intent, access=run.access, memo=objectives.Memo(persist=False))
    v0, v1 = list(entry["res"]["vector"]), list(again["vector"])
    checks["vector_max_rel_diff"] = max((abs(a - b) / max(abs(a), 1e-12) for a, b in zip(v0, v1) if a is not None and b is not None), default=0.0)
    checks["vector_equal_1e-9"] = checks["vector_max_rel_diff"] <= 1e-9
    lg = legal.check(reloaded, run.data, run.access, detail="full")
    checks["legal_reloaded_ok"] = bool(lg["ok"])
    if run.opt.get("ddodata"):
        checks.update(_ddodata_check(run, cand, text))
    else:
        checks["ddodata_errors"] = None
    return checks, lg


def _export_failure(checks: dict) -> str | None:
    """The reason string when the export checks fail, None when they all pass."""
    if checks["fingerprint_equal"] and checks["vector_equal_1e-9"] and checks["legal_reloaded_ok"] and not checks["ddodata_errors"]:
        return None
    why = [k for k in ("fingerprint_equal", "vector_equal_1e-9", "legal_reloaded_ok") if not checks[k]]
    if checks["ddodata_errors"]:
        why.append("ddodata: " + "; ".join(checks["ddodata_errors"][:2]))
    return "export checks failed: " + ", ".join(why)


def _simulate_export(run: _Run, reloaded) -> dict | None:
    """The simulated parse of the reloaded build (None when the ``simulate`` option is off)."""
    sim = None
    if run.opt.get("simulate"):
        from .. import simparse
        try:
            rep = simparse.simulate(reloaded, run.intent.scenario)
            sim = {"report": rep, "text": simparse.render(rep)}
        except Exception as exc:      # noqa: BLE001 - a parse failure is reported, not hidden
            sim = {"report": None, "text": f"simulated parse failed: {type(exc).__name__}: {exc}"}
    return sim


def _export_package(run: _Run, entry: dict, role: str, info: dict) -> tuple:
    """Everything a proposal needs, plus the export checks of M4-1 / M4-3. Returns ``(ok, package_or_reason)``."""
    cand, res2 = entry["cand"], entry["res2"]
    full = (res2.get("dps") or {}).get("full") or {}
    levels, terms = full.get("levels") or {}, full.get("terms") or {}
    # records of the components that are in the exported build, and only those (finding F6): the final candidate may have been
    # reverted by the quarantine, so its provenance is cleaned and completed before it is written
    cand_p = moves._finalize(moves._reconcile(cand.prov, cand, run.ctx, "export"))
    prov = aggregate_provenance(cand_p, (info.get("quarantine") or {}).get("ablations"), _worst_level(levels, terms), levels=levels, terms=terms)
    seeds_in_run = set(run.st["seed_ids"])
    ranked = [(w, sid) for sid, w in prov["by_seed"].items() if sid in seeds_in_run]
    seed_id = max(ranked)[1] if ranked else entry.get("root")
    seed_cand = run.st["seed_cands"].get(seed_id)
    seed_name = seed_cand.build.name if seed_cand is not None else None
    req = requires_summary(cand.build, run.access)
    meta = {"records": prov["records"], "origin_share": prov["origin_share"], "seed_id": seed_id, "seed_name": seed_name,
            "requires": req, "limitations": list(run.limitations)}
    # A generated build must not impersonate its KB seed: no source URL, date or update, and no Id (stats.py / simparse.py would pick the
    # seed's documented spell rotation from it). Its name describes the exported build (race, class split); the seed, with its own
    # name, is in the Notes block; the fingerprint ignores all of these fields (the title hint families of the EVALUATED candidate name are kept, see generated_name and finding B1).
    raw = {k: v for k, v in (cand.build.raw or {}).items() if k != "id"}
    build = dataclasses.replace(cand.build, name=generated_name(cand.build, cand.build.name, role, run.rid), url=None, date=None, game_update=None,
                                raw=raw, source=f"generated by ddoengine.generate {run.rid}")
    lev = leveling_block(run, cand.build)
    lev2 = leveling_v2_block(run, cand.build)
    notes = (lev or {}).get("notes") if lev and "error" not in lev else ([f"Leveling: not available ({lev['error']})"] if lev else None)
    try:
        text = export.to_buildtxt(build, gear=cand.gear, provenance=meta, intent=run.intent, access=run.access, notes=notes, verify=True)
    except export.ExportError as exc:
        return False, f"export failed: {exc}"
    reloaded = export.load_exported(text)
    checks, lg = _check_export(run, entry, cand, text, reloaded)
    why = _export_failure(checks)
    if why is not None:
        return False, why
    sim = _simulate_export(run, reloaded)
    return True, {"text": text, "meta": meta, "prov": prov, "seed_id": seed_id, "checks": checks, "legal": lg, "sim": sim,
                  "reloaded_name": build.name, "requires": req, "leveling": lev, "leveling_v2": lev2}
