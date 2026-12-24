"""Gates on a candidate pick: quarantine of improvised components, comparison with its seed and with published builds, the audit gate
(``_gate``), the acceptance predicate (``_make_accept``) and the reference rank. Depends on ``packaging``, ``search``, ``runstate``, ``params``."""
from __future__ import annotations

import json

from .. import cache as _cache
from .. import moves, objectives
from .. import score as score_mod
from . import params
from .params import ANCHOR_MIN_SHARE, DOMINANCE_TOL, D_SHARE_MIN_GAIN, SEED_GATE_DEFAULT, SEED_TIER1_TOL, SEED_TIER2_ABS, SEED_TIER2_TOL
from .selection import fscore
from .runstate import _Run, _write_json
from .search import _tier2
from .packaging import _export_package


# --------------------------------------------------------------------------- quarantine, gates, packaging
def _adhoc_entry(run: _Run, cand, root, phase: str) -> dict:
    """Tier-1 entry for a candidate outside the budgeted search (quarantine variants): counted in ``counters``, not in the budget."""
    res = objectives.evaluate(cand.build, run.intent, access=run.access, memo=run.memo)
    run.counters["adhoc_evals"] += 1
    return {"cand": cand, "res": res, "fs": fscore(res), "phase": phase, "gen": 0, "parent": None, "ops": [], "root": root}


def _revert_provenance(before, var, rec, vs: str, row: dict, ctx):
    """Provenance of a candidate after one quarantine revert (finding F6).

    ``moves.ablation_variant`` hands back the variant with its PARENT's records: the reverted gene would stay in the records and the
    value that came back (the replaced feat, the previous gear item) would have none, so the exported provenance described a build
    that was not exported. The reverted record is dropped, every component the revert created (or whose key it kept: gear slot, tree,
    stats) gets a record ``repair:quarantine`` / ``quarantine:revert`` naming what was reverted, and the rest is reconciled."""
    key = rec.key
    keys_before = {moves.component_key(c, s_) for c, s_ in moves.components(before.build, before.gear)}
    kept = [p for p in var.prov if p.key != key]
    have = {p.key for p in kept}
    detail = {"reverted_from": rec.subject, "vs": vs or "removal", "dF": row.get("dF"), "dropped_origin": rec.origin}
    new = []
    for comp, subj in moves.components(var.build, var.gear):
        k = moves.component_key(comp, subj)
        if k not in have and (k == key or k not in keys_before):
            new.append(moves.Prov(comp, subj, "repair:quarantine", "quarantine:revert", tuple(rec.parents), dict(detail)))
    out = moves.Candidate(var.build, var.gear, tuple(kept) + tuple(new), var.fp)
    return moves._finalize(moves._reconcile(out.prov, out, ctx, "quarantine"))


def quarantine(run: _Run, entry: dict) -> tuple:
    """Design 7.2 quarantine: every improvised component is ablated (``moves.ablate``); components whose gain ``dF`` is below
    ``moves.ABLATION_MIN`` are reverted one by one (worst first). Returns ``(entry, info)``; ``info["ablations"]`` maps the component
    key to ``{"dF","vs","kept"}`` for the provenance records (``reverted`` is added for the components that were put back)."""
    cand = entry["cand"]
    info = {"improvised": 0, "reverted": [], "kept": [], "unrevertable": [], "ablations": {}, "abandoned": None}
    imp = moves.improvised_components(cand)
    info["improvised"] = len(imp)
    if not imp:
        return entry, info
    score = lambda b: fscore(objectives.evaluate(b, run.intent, access=run.access, memo=run.memo))
    rows = moves.ablate(cand, run.ctx, score=score)
    run.counters["quarantine_evals"] += 1 + sum(1 for r in rows if r["variant"] is not None)
    by_key = {}
    for r in rows:
        key = moves.component_key(r["component"], r["subject"])
        by_key[key] = r
        info["ablations"][key] = {"dF": r["dF"], "vs": r["vs"], "kept": bool(r["kept"])}
        (info["kept"] if r["kept"] else info["reverted"]).append(key) if r["dF"] is not None else info["unrevertable"].append(key)
    cur, done, cur_entry, blocked = cand, [], entry, []
    for r in sorted((r for r in rows if not r["kept"] and r["dF"] is not None), key=lambda r: (r["dF"], r["component"], r["subject"])):
        key = moves.component_key(r["component"], r["subject"])
        prov = moves.current_records(cur.prov).get(key)
        if prov is None or not prov.origin.startswith("improvised"):
            continue
        var, vs = moves.ablation_variant(cur, prov, run.ctx)
        if var is None:
            blocked.append(key)
            continue
        trial = _revert_provenance(cur, var, prov, vs, r, run.ctx)
        # Round 3 (finding 7): one revert at a time. The old code reverted every unpaid component in one batch and abandoned the whole batch
        # when the result was infeasible, so a Weapon Focus: Thrown Weapons with dF 0 stayed in a Dark Apostate that had lost Epic Spell Focus
        # for it. A revert that keeps the build feasible is taken, one that does not is left in place and recorded.
        new = _adhoc_entry(run, trial, entry["root"], "quarantine")
        if new["res"]["feasible"]:
            cur, cur_entry = trial, new
            done.append(key)
        else:
            blocked.append(key)
            info["ablations"][key]["revert_blocked"] = "infeasible without it: " + "; ".join(new["res"]["violations"][:1])
    info["reverted"] = done
    info["unrevertable"] = sorted(set(info["unrevertable"]) | set(blocked))
    if blocked and not done:
        info["abandoned"] = "every revert left the build infeasible: " + ", ".join(blocked[:3])
    for key in done:
        info["ablations"][key]["reverted"] = True
    if cur is cand:
        return entry, info
    return cur_entry, info


def _seed_tier2(run: _Run, seed_id: str):
    cache_ = run.__dict__.setdefault("_seed_t2", {})
    if seed_id not in cache_:
        cand = run.st["seed_cands"].get(seed_id)
        # same world sweeps as the picks (``run.opt["sweeps"]``): the seed's ``vector_full_lo`` must be the same quantity as a pick's (finding B11)
        cache_[seed_id] = (objectives.evaluate(cand.build, run.intent, "full", access=run.access, memo=run.memo, sweeps=bool(run.opt.get("sweeps", True)),
                                               ablation=False)
                           if cand is not None else None)
    return cache_[seed_id]


def gain_resolution(dec: dict | None) -> float:
    """The smallest total gain that means something, in the unit of ``dec`` (finding B4): ``D_SHARE_MIN_GAIN`` KB-median units when the engine has
    a KB reference; for an engine without one (``engine_unsupported``: ``kbref`` is None and the gains are model DPS) 2% of the seed's own
    uncapped DPS, the same 2% of a reference level."""
    if dec and dec.get("kbref") is None and dec.get("terms"):
        return D_SHARE_MIN_GAIN * sum(abs(t.get("baseline") or 0.0) for t in dec["terms"].values())
    return D_SHARE_MIN_GAIN


def d_share_report(dec: dict | None) -> dict:
    """The D share of a gain as it is REPORTED and flagged (finding B4).

    ``objectives.decompose`` returns the raw share ``d_gain / total_gain`` for any positive total, so a gain of +0.004 KB-median units
    that is all spell rotation reads "1.00" and is flagged ``d_share_gt_50``. Below ``D_SHARE_MIN_GAIN`` the share is reported as n/a
    (``None``) and does not set the flag; a positive D gain that hides a core loss (``d_masks_core_loss``) keeps the flag at any size,
    because that is exactly what the flag is for. ``status`` says which case applied: ``ok``, ``gain_below_resolution``,
    ``total_gain_not_positive``, ``d_masks_core_loss`` or ``no_decomposition``."""
    if not dec:
        return {"share": None, "raw": None, "flag": False, "status": "no_decomposition", "min_gain": D_SHARE_MIN_GAIN}
    raw, total, floor = dec.get("d_share_of_gain"), dec.get("total_gain") or 0.0, gain_resolution(dec)
    out = {"raw": raw, "total_gain": total, "min_gain": floor}
    if dec.get("d_masks_core_loss"):
        return dict(out, share=raw if (raw is not None and total >= floor) else None, flag=True, status="d_masks_core_loss")
    if raw is None:
        return dict(out, share=None, flag=False, status="total_gain_not_positive")
    if total < floor:
        return dict(out, share=None, flag=False, status="gain_below_resolution")
    return dict(out, share=raw, flag="d_share_gt_50" in (dec.get("flags") or []), status="ok")


def _seed_dominance(v, sv) -> tuple:
    """The comparable pairs of two lower-bound vectors and whether the seed (second) is at least as good on every pair, within
    ``SEED_TIER2_TOL``, and better by more than that on one. Returns ``(pairs, dominated)``."""
    pairs = [(float(x), float(y)) for x, y in zip(v or (), sv or ()) if x is not None and y is not None]
    dominated = bool(pairs) and all(x <= y * (1 + SEED_TIER2_TOL) for x, y in pairs) and any(x < y * (1 - SEED_TIER2_TOL) for x, y in pairs)
    return pairs, dominated


def seed_comparison(run: _Run, entry: dict, seed_id, dec: dict | None = None) -> dict | None:
    """Tier-2 comparison of a pick with the seed@run it descends from (finding B11). ``None`` when either has no build-aware result.

    * ``ratio`` / ``seed_ratio`` / ``delta``: the build-aware DPS ratio to the KB median, the quantity the flag ``below_seed_at_tier2`` has
      always used (the credited number: the D terms are capped).
    * ``total_gain``: the UNCAPPED gain of ``objectives.decompose`` (design 4.5), so a loss hidden by the D cap shows.
    * ``below``: the pick is priced below its seed: the ratio loss exceeds ``min(SEED_TIER2_TOL x seed ratio, SEED_TIER2_ABS)`` or the
      uncapped gain is below ``-SEED_TIER2_ABS``. Always flagged (``below_seed_at_tier2`` + ``review``).
    * ``dominated``: the seed is at least as good on EVERY tier-2 objective (each within ``SEED_TIER2_TOL``) and better by more than that
      on at least one: the pick offers nothing the seed does not. Withheld by ``seed_gate = enforce``, else flagged
      ``dominated_by_seed_at_tier2``. The lower-bound vectors are compared (design D5: dominance and ranking use ``vector_full_lo``); the seed is
      evaluated with the same world sweeps as the picks (``_seed_tier2``), otherwise its lower bound would be a different, higher
      quantity than the pick's (first version of this rule compared sweep picks with a sweep-free seed: DPS -28% on a pick whose
      credited ratio was -0.8%).
    The two builds use the same intent, access and scenario, so the figures are comparable."""
    res2 = entry.get("res2") or {}
    seed_res2 = _seed_tier2(run, seed_id) if seed_id else None
    if seed_res2 is None or not (seed_res2.get("dps") or {}).get("full") or not (res2.get("dps") or {}).get("full"):
        return None
    fa, fb = res2["dps"]["full"], seed_res2["dps"]["full"]
    a, b = fa.get("ratio_kb"), fb.get("ratio_kb")
    kb_units = a is not None and bool(b)
    if not kb_units:                  # engine without a KB reference (engine_unsupported): the credited model DPS, relative resolution only
        a, b = fa.get("eff"), fb.get("eff")
    if a is None or not b:
        return None
    if dec is None:
        dec = objectives.decompose(res2, seed_res2)
    delta = a - b
    tol = min(SEED_TIER2_TOL * b, SEED_TIER2_ABS) if kb_units else SEED_TIER2_TOL * b
    total = dec["total_gain"]
    below = delta < -tol or total < -(SEED_TIER2_ABS if kb_units else SEED_TIER2_TOL * b)
    v, sv = res2.get("vector_full_lo"), seed_res2.get("vector_full_lo")
    pairs, dominated = _seed_dominance(v, sv)
    names = ("DPS", "EHP", "gear") if run.intent.role == "dps" else ("EHP", "DPS", "gear")
    return {"ratio_kb": a, "seed_ratio_kb": b, "unit": "kb_median" if kb_units else "model_dps", "delta": delta, "rel_delta": a / b - 1.0, "tolerance": tol,
            "total_gain": total, "below": below,
            "dominated": dominated, "vector": list(v or ()), "seed_vector": list(sv or ()),
            "objective_delta": {n: (x / y - 1.0 if y else None) for n, (x, y) in zip(names, pairs)}}


def dominated_reason(seed_id, cmp: dict) -> str:
    """The text of a pick withheld by the seed gate: the seed and the three tier-2 figures against it."""
    d = cmp["objective_delta"]
    return (f"priced at or below its own seed {seed_id} on every tier-2 objective (" + ", ".join(
        f"{k} {v:+.1%}" for k, v in d.items() if v is not None) + f" against the seed, resolution {SEED_TIER2_TOL:.0%}): the seed is the better build")


def anchor_share_beaten(audit) -> float | None:
    """Share of the engine's anchors (endgame-labelled published builds) that the audited build outranks in at least ``RWP_MIN`` of the
    worlds (``audit["outranking_probability"]``). The audit gate itself compares with the median of the whole pool, which includes
    non-viable builds (a warlock pool's median O1 is 0.50): 13 of 19 audited proposals had RWP 1.00 and beat the best anchor in 0%
    (finding F3). ``None`` when the audit has no anchors."""
    probs = (audit or {}).get("outranking_probability") or {}
    if not probs:
        return None
    return sum(1 for v in probs.values() if v is not None and v >= objectives.RWP_MIN) / len(probs)


#: Engines whose damage is a weapon attack: a proposal must name the weapon. [M] damage.ENGINES families, 2026-11-07
WEAPON_ENGINES = frozenset({"bow", "crossbow", "handwraps", "melee-snb", "melee-swf", "melee-thf", "melee-twf", "repeater", "tank", "thrower"})


def weapon_issue(build, engine: str, data=None) -> str | None:
    """``weapon_not_chosen`` when a weapon engine's gear has no main-hand weapon (round 3, finding 3): the DPS would silently use the
    engine's reference weapon and the player would not be told what to wield; the exporter cannot know the engine, so the run refuses it."""
    if engine not in WEAPON_ENGINES:
        return None
    from .. import gear as gearmod
    D = data if data is not None else _cache.load()
    try:
        res = gearmod.resolve(gearmod.parse(build.gear_text or ""), level=int(build.level or 36), data=D)
    except Exception:                                                  # noqa: BLE001 - an unreadable gear names no weapon either
        return "weapon_not_chosen: the gear cannot be read"
    if not res.weapon_main:
        return ("weapon_not_chosen: the gear has no main-hand weapon, the DPS would use the engine's reference weapon and the build text "
                "would not tell the player what to wield")
    return None


def _gate(run: _Run, entry: dict) -> tuple:
    """Gates of design 9.3 that need no file: tier-2 feasibility, strict legality incl. gear, gear_ok, audit RWP."""
    cand0 = entry.get("cand")
    eng0 = getattr(getattr(run, "intent", None), "engine", None)
    why_w = weapon_issue(cand0.build, eng0, run.data) if (cand0 is not None and eng0) else None
    if why_w:
        return False, why_w, {}
    res2 = entry.get("res2")
    if not res2 or not res2.get("feasible"):
        return False, "tier-2 result infeasible: " + "; ".join((res2 or entry["res"])["violations"][:2]), {}
    if not moves.check_candidate(entry["cand"], run.ctx):
        return False, "legal.check(strict) or the gear check fails", {}
    if not (res2.get("verdict") or {}).get("gear_ok", True):
        return False, "verdict.gear_ok is false (gear coverage inadequate)", {}
    if run.opt.get("dominated_gate") == "enforce":
        dom = _dominated_by(run, entry["res"])
        if dom:
            return False, "dominated on vector_lo by the published build(s) " + ", ".join(d["id"] for d in dom[:3]), {}
    audit = None
    if run.opt["audit_worlds"]:
        try:
            audit = objectives.audit(entry["cand"].build, run.intent, access=run.access, n_worlds=run.opt["audit_worlds"])
            run.counters["audits"] += 1
        except ValueError as exc:
            audit = {"error": str(exc), "gate_ok": None, "rwp": None}
        extra = {"audit": audit}
        if audit.get("gate_ok") is False:
            if run.opt["audit_gate"] == "enforce":
                return False, f"audit gate: RWP {audit['rwp']:.2f} < {objectives.RWP_MIN}", {"audit": audit}
            extra["below_audit_gate"] = True
        share = anchor_share_beaten(audit)
        if share is not None:
            audit["anchor_share_beaten"], audit["anchor_gate_ok"] = share, share >= ANCHOR_MIN_SHARE
            if not audit["anchor_gate_ok"] and run.opt.get("anchor_gate", "flag") != "off":
                if run.opt.get("anchor_gate", "flag") == "enforce":
                    return False, f"anchor gate: outranks only {share:.0%} of the anchors robustly (< {ANCHOR_MIN_SHARE:.0%})", {"audit": audit}
                extra["below_anchor_median"] = True
        return True, "", extra
    return True, "", {"audit": audit}


def _final_foci(run: _Run, entry: dict) -> dict:
    """Round 3 (finding 8): a proposal of a casting engine gets its Spell Focus / Spell Specialty / Epic Spell Power picks moved to the schools
    and elements its own spell rotation casts (``moves.retarget_candidate``), then is evaluated again. The entry itself when nothing changes
    or the retargeted build is infeasible."""
    if getattr(getattr(run, "intent", None), "engine", None) not in ("caster", "dc-caster") or entry.get("cand") is None:
        return entry
    new = moves.retarget_candidate(entry["cand"], run.ctx)
    if new is None:
        return entry
    e2 = _adhoc_entry(run, new, entry["root"], "foci")
    if not e2["res"]["feasible"]:
        return entry
    e2["res2"] = _tier2(run, [e2], ablation=False)[0]
    return e2


def _make_accept(run: _Run):
    def accept(entry: dict, role: str):
        entry = _final_foci(run, entry)
        ok, why, extra = _gate(run, entry)
        if not ok:
            return False, {"reason": why, **extra}
        info = dict(extra)
        e = entry
        if run.opt["quarantine"]:
            e2, q = quarantine(run, entry)
            info["quarantine"] = q
            if e2 is not entry:
                e2 = _final_foci(run, e2)       # the reverts move gear and stats and so the rotation: the foci are read again on the build that ships
                e2["res2"] = _tier2(run, [e2], ablation=False)[0]
                ok, why, extra = _gate(run, e2)
                if not ok:
                    return False, {"reason": "after quarantine: " + why, **extra}
                info["audit"] = extra.get("audit")
                info["below_audit_gate"] = extra.get("below_audit_gate", False)
                info["below_anchor_median"] = extra.get("below_anchor_median", False)
                e = e2
        if run.opt["final_ablation"]:
            e["res2"] = _tier2(run, [e], ablation=True)[0]
        ok, pkg = _export_package(run, e, role, info)
        if not ok:
            return False, {"reason": pkg}
        cmp = seed_comparison(run, e, pkg["seed_id"])
        info["seed_cmp"] = cmp
        if cmp and cmp["dominated"] and run.opt.get("seed_gate", SEED_GATE_DEFAULT) == "enforce":
            return False, {"reason": dominated_reason(pkg["seed_id"], cmp)}          # finding B11: nothing the seed does not already offer
        info["package"], info["entry"] = pkg, e
        return True, info
    return accept


# --------------------------------------------------------------------------- published builds: comparison and dominance (F3, F6b)
def _pool_row(row: dict) -> dict:
    """The figures of a published-pool row that are comparable with a proposal: the build normalised to the run's Access
    (same past lives and tomes), else as published."""
    return row.get("norm") or row


def _dominates_lo(a, b) -> bool:
    a = [0.0 if x is None else float(x) for x in a]
    b = [0.0 if x is None else float(x) for x in b]
    return all(x >= y - DOMINANCE_TOL for x, y in zip(a, b)) and any(x > y + DOMINANCE_TOL for x, y in zip(a, b))


def _dominated_by(run: _Run, res: dict) -> list:
    """Viable published builds of the engine whose ``vector_lo`` (normalised to the run's Access) dominates this result's."""
    out = []
    for row in run.st.get("published_pool") or []:
        n = _pool_row(row)
        if n.get("verdict") == "viable" and _dominates_lo(n["vector_lo"], res["vector_lo"]):
            out.append({"id": row["id"], "name": row["name"], "vector_lo": n["vector_lo"], "accessible": row["accessible"], "why_not": row["why_not"]})
    return out


def published_comparison(run: _Run, entry: dict, seed_id) -> dict | None:
    """A proposal against the published builds of its engine (finding F3): gain over the seed AS PUBLISHED (and normalised to the run's
    Access), distance to the best published build, and the viable published builds that dominate it on ``vector_lo``. The
    figures are tier 1, same intent and Access, so they are comparable; ``seed@run`` (the repaired seed) is not the reference here."""
    pool = run.st.get("published_pool") or []
    if not pool:
        return None
    res = entry["res"]
    best = max(pool, key=lambda r: (_pool_row(r)["scalar"], r["id"]))
    seed = next((r for r in pool if seed_id and r["id"] == str(seed_id)[:8]), None)
    out = {"n_pool": len(pool), "proposal_scalar": res["scalar"],
           "best_published": {"id": best["id"], "name": best["name"], "scalar": _pool_row(best)["scalar"], "scalar_as_published": best["scalar"],
                              "vector": _pool_row(best)["vector"], "accessible": best["accessible"], "why_not": best["why_not"]},
           "delta_vs_best_published": res["scalar"] - _pool_row(best)["scalar"], "dominated_by": _dominated_by(run, res)}
    if seed is not None:
        out["seed_published"] = {"id": seed["id"], "scalar": seed["scalar"], "scalar_normalised": _pool_row(seed)["scalar"],
                                 "vector": seed["vector"], "vector_normalised": _pool_row(seed)["vector"]}
        out["gain_vs_seed_published"] = res["scalar"] - seed["scalar"]
        out["gain_vs_seed_normalised"] = res["scalar"] - _pool_row(seed)["scalar"]
    return out


# --------------------------------------------------------------------------- reference rank (D20) and gain bookkeeping
def reference_rank(run: _Run) -> dict:
    """D20 table for the run's engine: rank of the pinned reference build among the KB pool on the tier-1 scalar W (cached on disk)."""
    eng = run.intent.engine
    path = params.CACHE_DIR / f"refrank-{eng}-{objectives.versions_key()[:10]}.json"
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    pools = score_mod.kb_pools("P0")
    if eng not in pools or len(pools[eng]) < 4:
        out = {"engine": eng, "note": f"KB pool of {len(pools.get(eng, []))} complete builds: the D20 criterion needs >= 4"}
    else:
        rep = objectives.kb_pool_ranking(scenario="P_reaper", min_pool=4, tier2=False, pools={eng: pools[eng]})
        ent = rep["engines"].get(eng, {})
        out = {"engine": eng, "n": ent.get("n"), "pin": ent.get("pin"), "pin_name": ent.get("pin_name"), "pin_rank": ent.get("pin_rank"),
               "criterion_ok": ent.get("criterion_ok"), "strict_top_half": ent.get("strict_top_half"),
               "rows": [{k: r[k] for k in ("id", "name", "W", "W_lo", "o1", "o2", "o3", "verdict", "flags")} for r in ent.get("rows", [])],
               "criterion": rep["criterion"], "objective_weights": (1.0, 0.5, 0.25)}
    _write_json(path, out)
    return out


def below_seed_tier1(scalar_delta) -> bool:
    """True when a proposal's tier-1 W is below its seed@run's by more than ``SEED_TIER1_TOL`` (flag ``below_seed_at_tier1``, finding F18)."""
    return scalar_delta is not None and scalar_delta < -SEED_TIER1_TOL
