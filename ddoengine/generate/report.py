"""Output documents of a run: per-proposal JSON (``_proposal_json``), diversity block and the text report (``format_report``).
Depends on ``gates``, ``selection``, ``runstate`` and ``params``."""
from __future__ import annotations

import collections
import re

from .. import legal, moves, objectives
from .params import D_SHARE_MIN_GAIN, LOWGEAR_FLOOR, MIN_PICK_DISTANCE, NEAR_IDENTICAL_DISTANCE, SEED_GATE_DEFAULT, STURDY_FLOOR
from .selection import _improvised, _niche
from .runstate import _Run, jsonable
from .gates import _seed_tier2, below_seed_tier1, d_share_report, published_comparison, seed_comparison


# --------------------------------------------------------------------------- how different the delivered proposals really are (section 6 item 10)
ROLE_NOTES = {"peak": "highest tier-2 DPS (lower bound) of the finalists",
              "sturdy": f"highest EHP among finalists with DPS >= {STURDY_FLOOR:.0%} of the peak",
              "lowgear": f"highest gear independence among finalists with DPS >= {LOWGEAR_FLOOR:.0%} of the peak",
              "balanced": "closest to the ideal point on DPS, EHP and gear independence (the knee of the finalists)",
              "wildcard": "most components absent from every published build of the engine, with DPS at or above the published median"}


def role_note(role: str) -> str:
    """What a role maximises, in words (a ``-2`` suffix marks the second selection pass: same rule, next candidate)."""
    base = str(role).split("-")[0]
    return ROLE_NOTES.get(base, "") + (" (second pass)" if str(role).endswith("-2") else "")


def _chosen_trees(build) -> tuple:
    """Enhancement trees and destinies a build puts at least 6 AP into: the features of ``moves.structural_distance``."""
    out = {}
    for group, tag in ((build.enhancements, "tree"), (build.destinies, "destiny")):
        ap = collections.Counter()
        for e in group or []:
            ap[e.get("tree")] += int(e.get("ap") or 0)
        out[tag] = {t for t, v in ap.items() if v >= 6}
    return out["tree"], out["destiny"]


def _worn_items(build) -> set:
    return {m.group(1).strip() for m in re.finditer(r"^\{(.+?)\}", build.gear_text or "", re.M)}


def diversity_report(picks: list, n_finalists: int = 0, n_structures: int = 0, n_too_close: int = 0) -> dict:
    """How different the delivered proposals are (section 6 item 10 of the acceptance run).

    ``moves.structural_distance`` (Jaccard distance on race, class split, trees and destinies with >= 6 AP) is applied between every two picks
    by ``select_proposals`` with the minimum ``MIN_PICK_DISTANCE``. With 7 to 10 features per build that minimum is one tree or one destiny, so
    the rule keeps two picks from being the same build but not from being one character with another destiny. This block measures it for
    the delivered picks and says so: per pair the distance, whether race and class split are the same, the trees and destinies that
    differ, and the share of feats and worn items they have in common. ``near_identical`` = same race and class split and a distance below
    ``NEAR_IDENTICAL_DISTANCE``. ``n_finalists`` / ``n_structures`` (distinct race + class split among the finalists) and ``n_too_close``
    (candidates skipped by the distance rule) say whether the closeness comes from the rule or from a front that holds one structure."""
    pairs = []
    builds = [p["entry"]["cand"].build for p in picks]
    for i in range(len(picks)):
        for j in range(i + 1, len(picks)):
            a, b = builds[i], builds[j]
            ta, da = _chosen_trees(a)
            tb, db = _chosen_trees(b)
            fa, fb = collections.Counter(f["name"] for f in a.feats or []), collections.Counter(f["name"] for f in b.feats or [])
            ia, ib = _worn_items(a), _worn_items(b)
            same_race, same_split = a.race == b.race, dict(a.class_levels or {}) == dict(b.class_levels or {})
            dist = moves.structural_distance(a, b)
            pairs.append({"a": i + 1, "b": j + 1, "distance": dist, "same_race": same_race, "same_split": same_split,
                          "trees_only_a": sorted(ta - tb), "trees_only_b": sorted(tb - ta), "destinies_only_a": sorted(da - db),
                          "destinies_only_b": sorted(db - da),
                          "feat_overlap": (sum((fa & fb).values()) / max(1, sum((fa | fb).values()))),
                          "item_overlap": (len(ia & ib) / max(1, len(ia | ib))),
                          "near_identical": bool(same_race and same_split and dist < NEAR_IDENTICAL_DISTANCE)})
    return {"rule": f"select_proposals refuses a pick closer than {MIN_PICK_DISTANCE} (moves.structural_distance) to an earlier one",
            "min_distance_enforced": MIN_PICK_DISTANCE, "min_distance_observed": min((x["distance"] for x in pairs), default=None),
            "pairs": pairs, "n_finalists": n_finalists, "n_structures_in_finalists": n_structures, "skipped_too_close": n_too_close,
            "near_identical_pairs": sum(1 for x in pairs if x["near_identical"])}


def diversity_text(div: dict, ids: list) -> list:
    """Report lines for :func:`diversity_report` (``ids`` = the proposal ids in order, ``01-peak`` ...)."""
    if not div or not div["pairs"]:
        return []
    obs = div["min_distance_observed"]
    lines = [f"Diversity: the distance rule (>= {div['min_distance_enforced']}) is applied between every two picks; smallest distance delivered {obs:.2f}; "
             f"{div['skipped_too_close']} candidate(s) were skipped for being too close to an earlier pick; the {div['n_finalists']} finalists hold "
             f"{div['n_structures_in_finalists']} distinct race + class split combination(s)."]
    for x in div["pairs"]:
        diff = []
        for key, label in (("trees", "tree"), ("destinies", "destiny")):
            ea, eb = x[f"{key}_only_a"], x[f"{key}_only_b"]
            if ea or eb:
                diff.append(f"{label} {', '.join(ea) or '-'} against {', '.join(eb) or '-'}")
        same = ("same race and class split" if x["same_race"] and x["same_split"] else "same race, other class split" if x["same_race"]
                else "other race, same class split" if x["same_split"] else "other race and class split")
        lines.append(f"  {ids[x['a'] - 1]} vs {ids[x['b'] - 1]}: distance {x['distance']:.2f}, {same}; "
                     + ("differ in " + "; ".join(diff) if diff else "same trees and destinies") + f"; {x['feat_overlap']:.0%} of feats and {x['item_overlap']:.0%} of worn items in common"
                     + ("  <- near-identical" if x["near_identical"] else ""))
    if div["near_identical_pairs"]:
        why = ("the finalists hold only one race + class split, so the front did not offer a different character" if div["n_structures_in_finalists"] <= 1
               else "the finalists did hold other characters, but they were weaker or were refused by a gate (see the withheld picks)")
        lines.append(f"  {div['near_identical_pairs']} pair(s) are variants of one character (they pass the {div['min_distance_enforced']} rule because they differ "
                     f"in a tree or a destiny): {why}. The roles differ in what they maximise, not in who the character is.")
    return lines


# --------------------------------------------------------------------------- outputs
def _front_rows(run: _Run, front: list) -> list:
    rows = []
    for e in front:
        r = e["res"]
        row = {"fingerprint": e["cand"].fp, "vector": r["vector"], "vector_lo": r["vector_lo"], "vector_hi": r["vector_hi"], "scalar": r["scalar"],
               "scalar_lo": r["scalar_lo"], "flags": r["flags"], "verdict": r["verdict"]["verdict"], "levels": r["dps"].get("level"),
               "niche": {"split": dict(_niche(e["cand"])[0]), "trees": sorted(_niche(e["cand"])[1])}, "phase": e["phase"], "root": e.get("root"),
               "improvised": _improvised(e["cand"])}
        if e.get("res2"):
            r2 = e["res2"]
            row["tier2"] = {"vector_full": r2.get("vector_full"), "vector_full_lo": r2.get("vector_full_lo"), "vector_full_hi": r2.get("vector_full_hi"),
                            "scalar_full": r2.get("scalar_full"), "feasible": r2.get("feasible"), "flags": r2.get("flags")}
        rows.append(row)
    return rows


def _leveling_keys(pkg: dict, stem: str) -> dict:
    """The ``leveling`` summary (and its sidecar path) of a proposal; absent when the run has no spec, so legacy proposal JSON is unchanged (LQ-13)."""
    lev = pkg.get("leveling")
    if lev is None:
        return {}
    if "error" in lev:
        return {"leveling": {"error": lev["error"], "flags": lev["flags"]}}
    return {"leveling": lev["summary"] | {"sidecar": f"proposals/{stem}.leveling.json"}}


def _round7_keys(pkg: dict, res2: dict, stem: str) -> dict:
    """Round 7 additions of a proposal JSON, present only when asked (``--leveling-v2``, ``--final``): legacy proposal JSON is unchanged."""
    out: dict = {}
    lv = pkg.get("leveling_v2")
    if lv is not None:
        out["leveling_v2"] = ({"error": lv["error"], "flags": lv["flags"]} if "error" in lv
                              else lv["summary"] | {"sidecar": f"proposals/{stem}.leveling-v2.json"})
    fin = (res2 or {}).get("final")
    if fin:
        out["final"] = {k: fin.get(k) for k in ("final", "final_lo", "final_hi", "G_r", "S_end", "gates", "binding_cap", "evidence", "flags", "trust", "role", "w_end")}
    return out


def _flag_review(flags: list, name: str) -> None:
    """Append ``name`` to ``flags`` and, unless it was already there, the ``review`` flag after it."""
    had_review = "review" in flags
    flags.append(name)
    if not had_review:
        flags.append("review")


def _seed_decomposition(run: _Run, pkg: dict, res2: dict):
    """``objectives.decompose`` of the pick against its seed at tier 2 (None without a seed or without tier-2 DPS on either side)."""
    seed_res2 = _seed_tier2(run, pkg["seed_id"]) if pkg["seed_id"] else None
    dec = None
    if seed_res2 is not None and (seed_res2.get("dps") or {}).get("full") and (res2.get("dps") or {}).get("full"):
        dec = objectives.decompose(res2, seed_res2)
    return dec


def _tier2_vs_seed(run: _Run, e: dict, pkg: dict, dec, flags: list):
    """The ``tier2_vs_seed`` block of a proposal; adds the below/dominated-by-seed flags to ``flags`` in place."""
    cmp = seed_comparison(run, e, pkg["seed_id"], dec)
    t2 = None
    if cmp:
        t2 = {k: cmp[k] for k in ("ratio_kb", "seed_ratio_kb", "unit", "delta", "rel_delta", "tolerance", "total_gain", "objective_delta")}
        t2["below"], t2["dominated"] = cmp["below"], cmp["dominated"]
        # finding B11: a pick priced below its own seed at tier 2 is never delivered unflagged
        if cmp["below"] and "below_seed_at_tier2" not in flags:
            _flag_review(flags, "below_seed_at_tier2")
        if cmp["dominated"] and "dominated_by_seed_at_tier2" not in flags:
            _flag_review(flags, "dominated_by_seed_at_tier2")     # only reachable with seed_gate = flag
    return t2


def _informational_flags(run: _Run, e: dict, req: dict, flags: list) -> list:
    """Flags that describe the build without being a defect (requirements, half-effect feats, focus off rotation, unused feats), added to
    ``flags`` in place. Returns the foci that sit off the rotation (empty unless the engine is a caster)."""
    flags += [f for f in req["flags"] if f not in flags]                  # informational (finding F13): they do not set review
    for row in legal.alignment_half_feats(e["cand"].build, run.data):    # round 3, finding 16: informational, the objective prices the stance
        if "feat_half_effect" not in flags:
            flags.append("feat_half_effect")
    off_foci = []
    if run.intent.engine in ("caster", "dc-caster"):                      # round 4 (expert review): disclosed, not moved; informational, no review
        try:
            off_foci = moves.focus_off_rotation(e["cand"].build, run.ctx)
        except Exception:                                                 # noqa: BLE001 - an unreadable rotation discloses nothing
            off_foci = []
        if off_foci and "focus_off_rotation" not in flags:
            flags.append("focus_off_rotation")
    held = {f.get("name") for f in e["cand"].build.feats or []}
    if (set(legal.dead_feats(run.intent.engine, run.data)) & held or legal.class_threshold_issues(e["cand"].build)) and "feat_unused_by_engine" not in flags:
        _flag_review(flags, "feat_unused_by_engine")
    return off_foci


def _gain_over_seed(pkg: dict, e: dict, seed_res1, scalar_delta, pc, dec, dshare: dict, t2) -> dict:
    """The ``gain_over_seed`` block of a proposal."""
    return {
        "seed_id": pkg["seed_id"], "seed_scalar": seed_res1["scalar"] if seed_res1 else None, "scalar": e["res"]["scalar"],
        "scalar_delta": scalar_delta, "vs_published": pc,
        "seed_vector": seed_res1["vector"] if seed_res1 else None,
        "decomposition": dec, "d_share_of_gain": dshare["share"], "d_share_raw": dshare["raw"], "d_share_status": dshare["status"],
        "tier2_vs_seed": t2, "d_share_gt_50": dshare["flag"]}


def _proposal_json(run: _Run, i: int, pick: dict) -> dict:
    e, info = pick["entry"], pick["info"]
    pkg = info["package"]
    res2 = e["res2"]
    dec = _seed_decomposition(run, pkg, res2)
    flags = list(res2["flags"])
    if info.get("below_audit_gate"):
        _flag_review(flags, "below_audit_gate")
    if info.get("below_anchor_median"):
        _flag_review(flags, "below_anchor_median")
    dshare = d_share_report(dec)                                                                  # finding B4: n/a below D_SHARE_MIN_GAIN
    if dshare["flag"] and "d_share_gt_50" not in flags:
        _flag_review(flags, "d_share_gt_50")
    t2 = _tier2_vs_seed(run, e, pkg, dec, flags)
    seed_res1 = run.evaluated.get(run.st["seed_cands"][pkg["seed_id"]].fp)["res"] if pkg["seed_id"] in run.st["seed_cands"] else None
    scalar_delta = (e["res"]["scalar"] - seed_res1["scalar"]) if seed_res1 else None
    if below_seed_tier1(scalar_delta) and "below_seed_at_tier1" not in flags:
        _flag_review(flags, "below_seed_at_tier1")            # finding F18
    pc = published_comparison(run, e, pkg["seed_id"])
    if pc and pc["dominated_by"] and "dominated_by_published" not in flags:
        _flag_review(flags, "dominated_by_published")         # finding F3
    req = pkg["requires"]
    off_foci = _informational_flags(run, e, req, flags)
    review = "review" in flags
    stem = f"{i:02d}-{pick['role']}"
    return {
        "id": stem, "role": pick["role"], "fingerprint": e["cand"].fp, "front_rank": e.get("front_rank"), "run_id": run.rid, "engine": run.intent.engine,
        "is_seed_copy": bool(pkg["seed_id"] in run.st["seed_cands"] and run.st["seed_cands"][pkg["seed_id"]].fp == e["cand"].fp),
        "eval_tier1": e["res"], "eval_tier2": res2, "vector_tier1": e["res"]["vector"], "vector_tier2": res2.get("vector_full"),
        "vector_tier2_lo": res2.get("vector_full_lo"), "verdict": res2["verdict"], "flags": flags, "review": review,
        "legal": {"ok": pkg["legal"]["ok"], "errors": pkg["legal"]["errors"], "warnings": pkg["legal"]["warnings"], "budgets": pkg["legal"].get("budgets")},
        "export_checks": pkg["checks"], "audit": info.get("audit"),
        "provenance": pkg["prov"]["records"], "origin_share": pkg["prov"]["origin_share"], "seed_id": pkg["seed_id"],
        "quarantine": {k: v for k, v in (info.get("quarantine") or {}).items() if k != "ablations"},
        "gain_over_seed": _gain_over_seed(pkg, e, seed_res1, scalar_delta, pc, dec, dshare, t2),
        "requires": req, "focus_off_rotation": off_foci, "novelty": res2.get("novelty"), "access": run.access.to_dict() if hasattr(run.access, "to_dict") else jsonable(run.access),
        "limitations": list(run.limitations), "files": {
            "build": f"proposals/{stem}.build.txt", "parse_txt": f"proposals/{stem}.parse.txt", "parse_json": f"proposals/{stem}.parse.json",
            "audit": f"audit/{stem}.audit.json" if info.get("audit") else None}} | _leveling_keys(pkg, stem) | _round7_keys(pkg, res2, stem)


def _report_header(result: dict, run: dict) -> list:
    """Title, intent, budget, gate modes and the standing caveats (the first block of ``report.txt``)."""
    return [f"Build generator report: {result['run_id']}", "=" * 78,
            f"Engine {run['intent']['engine']}  content {run['intent']['content']}  past lives {run['intent']['past_lives']}  tomes {run['intent']['tomes']}  "
            f"scenario {run['intent']['scenario']} skull {run['intent']['skull']}  min verdict {run['intent']['min_verdict']}",
            f"Budget {run['counts']['budget']} tier-1 evaluations, used {run['counts']['evals']}; workers {run['workers']}; rng seed {run['intent']['rng_seed']}; "
            f"wall time {run['timing']['wall_s']:.1f} s; memo hit rate {run['counts']['memo_hit_rate']:.2f}",
            f"Delivered {len(result['proposals'])} of {run['intent']['n_proposals']} requested proposals" + ("  (SHORT: " + run["short_reason"] + ")" if result["short"] else ""),
            ("AUDIT GATE IN FLAG MODE: picks with RWP < 0.8 are delivered with the flag below_audit_gate (all of them are in the review queue)."
             if run["options"].get("audit_gate") == "flag" else "Audit gate enforced: picks with RWP < 0.8 are withheld."),
            ("Seed gate in FLAG mode: a pick the tier-2 model prices at or below its own seed on every objective is delivered with dominated_by_seed_at_tier2 + review."
             if run["options"].get("seed_gate", SEED_GATE_DEFAULT) == "flag" else
             "Seed gate enforced: a pick the tier-2 model prices at or below its own seed on every objective (DPS, EHP, gear independence, 2% resolution) is withheld; "
             "a pick below its seed on DPS that buys EHP or gear independence is delivered with below_seed_at_tier2 + review."),
            f"D share of a gain is reported as n/a when the total gain over the seed is under {D_SHARE_MIN_GAIN} KB-median units, i.e. 2% (no flag, no share).",
            "Absolute DPS is not validated; every figure is relative to the engine reference or the engine KB median and holds within one engine only.",
            "'Gain over seed' below is measured against seed@run (the repaired, migrated seed); 'vs published' compares with the builds as published, "
            "normalised to this run's Access.", ""]


def _report_seeds(run: dict) -> list:
    """Seeds refused by the catalog, then one line per seed (seed@run and seed@published)."""
    L = []
    if run.get("seeds_rejected"):
        L.append("Seeds refused by the catalog (not searched)")
        L += [f"  {x['id']}: {x['reason']}" for x in run["seeds_rejected"][:12]]
        if len(run["seeds_rejected"]) > 12:
            L.append(f"  ... and {len(run['seeds_rejected']) - 12} more (run.json: seeds_rejected)")
        L.append("")
    L.append("Seeds (seed@run = migrated seed as searched; seed@published = KB build as published)")
    for s in run["seeds"]:
        r = s.get("run")
        pub = s.get("published")
        line = (f"  {s['id']} {s['source']:9s} " + ("" if not s.get("gear_source") else f"gear={s['gear_source']} ")
                + ("REPAIRED-from-illegal " if s.get("repaired_from_illegal") else "") + f"notes={s['migration_notes']:2d} "
                + (f"access-changes={s['access_changes']['n']} " if s.get("access_changes") else ""))
        if r:
            line += f"run O=({', '.join(f'{x:.3f}' for x in r['vector'] if x is not None)}) W={r['scalar']:+.3f} {r['verdict']}" + ("" if r["feasible"] else " INFEASIBLE")
        else:
            line += ("(donor, not searched)" if not s.get("rejected") else "(not searched: " + s["rejected"] + ")") if not s.get("searched") else ""
        if pub:
            line += f" | published O=({', '.join(f'{x:.3f}' for x in pub['vector'] if x is not None)}) W={pub['scalar']:+.3f} {pub['verdict']}"
        L.append(line)
    return L


def _report_pool(run: dict) -> list:
    """The published builds of this engine, when the run saw a pool (empty list otherwise)."""
    pool = run.get("published_pool") or []
    L = []
    if pool:
        L += ["", "Published builds of this engine (tier 1; figures normalised to this run's Access; W = scalar of the objective vector)"]
        for row in pool[:8]:
            n = row.get("norm") or row
            use = "usable" if row["accessible"] else "NOT usable: " + str(row.get("why_not"))[:70]
            L.append(f"    {row['id']} W={n['scalar']:+.3f} (as published {row['scalar']:+.3f}) O=({', '.join(f'{x:.3f}' for x in n['vector'] if x is not None)}) "
                     f"{n['verdict']:10s} {use}; {row['name'][:40]}")
    return L


def _report_search(run: dict) -> list:
    """Phase timings, search statistics and, when present, the per-phase diagnostics."""
    L = ["", "Search", "  phases (s): " + ", ".join(f"{k} {v:.1f}" for k, v in run["timing"]["phases"].items()),
         f"  local search: {run['search']['local']}", f"  NSGA-II: {run['search']['nsga']}", f"  gear polish: {run['search']['polish']}",
         "  best feasible W trace (evals, W): " + ", ".join(f"({a}, {b:+.3f})" for a, b in run["search"]["trace_sample"] if b is not None),
         f"  elitism (best W never decreases): {run['search']['elitism_ok']};  front best W >= best seed W: {run['search']['front_beats_seed']}",
         "  operator success (children, improved): " + ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(run["search"]["operators"].items())),
         f"  illegal after repair: {run['counts']['illegal_after_repair']}; tier-2 calls {run['counts']['tier2_calls']}; audits {run['counts']['audits']}; "
         f"quarantine evaluations {run['counts']['quarantine_evals']}"]
    dg = run.get("diagnostics")
    if dg:
        fin = dg["final"]
        L += [f"  candidates: {fin['evaluated']} evaluated, {fin['feasible']} feasible in {fin['distinct_structures_feasible']} structures; tier-1 front {fin['tier1_front']} "
              f"({fin['front_distinct_vectors']} distinct vectors in {fin['front_distinct_vectors_structures']} structures); finalists {fin['finalists']} in "
              f"{fin['finalists_structures']} structures ({fin['finalists_beyond_front']} from beyond the front); picks {fin['picks']}; refused by gate "
              f"{fin['refused_by_gate'] or 'none'}; skipped as too close to an earlier pick {fin['too_close']}"]
        for ph, d in dg["phases"].items():
            if d.get("child_attempts"):
                L.append(f"  {ph}: {d['child_attempts']} child attempts -> {d.get('child_made', 0)} made, {d.get('child_none', 0)} no child, "
                         f"{d.get('child_already_evaluated', 0)} already evaluated; of {d.get('evaluated', 0)} evaluated: {d.get('infeasible', 0)} infeasible, "
                         f"{d.get('same_structure_as_parent', 0)} same structure as the parent, {d.get('dominated_by_parent', 0)} worse than the parent on every objective")
    return L


def _report_reference_rank(run: dict) -> list:
    """The D20 reference-rank block (empty list when the run has none)."""
    rr = run.get("reference_rank")
    L = []
    if rr:
        L += ["", "Reference rank (D20, rank from top on tier-1 scalar W among the KB pool; rank 1 = best)"]
        if rr.get("pin_rank"):
            L.append(f"  engine {rr['engine']}: pool {rr['n']}, pin {rr['pin']} ({rr.get('pin_name')}) rank on W {rr['pin_rank']['W']}, on DPS only {rr['pin_rank']['o1']}; "
                     f"criterion (<= floor(n/2)+1 = {rr['n'] // 2 + 1}) {'OK' if rr['criterion_ok'] else 'FAIL'}; strict top half {'yes' if rr['strict_top_half'] else 'no'}")
            for r in sorted(rr["rows"], key=lambda r: -r["W"]):
                L.append(f"    {r['id'][:8]} W={r['W']:+.3f} O1={r['o1']:.3f} O2={r['o2']:.3f} O3={r['o3']:.3f} {r['verdict']:10s} {r['name'][:46]}")
        else:
            L.append("  " + str(rr.get("note")))
    return L


def _report_vs_published(vp: dict) -> str:
    """The 'vs published' line of one proposal."""
    sp, bp = vp.get("seed_published"), vp["best_published"]
    return ("      vs published: " + (f"{vp['gain_vs_seed_published']:+.3f} W over seed@published {sp['id']} ({vp['gain_vs_seed_normalised']:+.3f} normalised); " if sp else "")
            + f"{vp['delta_vs_best_published']:+.3f} W against the best published build {bp['id']} (W {bp['scalar']:+.3f}, "
            + ("usable" if bp["accessible"] else "not usable under this Access: " + str(bp.get("why_not"))[:60]) + ")"
            + ("; DOMINATED on vector_lo by " + ", ".join(f"{d['id']}" + ("" if d["accessible"] else " (not usable here)") for d in vp["dominated_by"]) if vp["dominated_by"] else ""))


def _report_decomposition(g: dict, d: dict) -> str:
    """The 'gain over seed' line of one proposal, with the D share and why it may be n/a."""
    share = "n/a" if g["d_share_of_gain"] is None else format(g["d_share_of_gain"], ".2f")
    why_na = {"gain_below_resolution": " (total gain under the 2% resolution: not meaningful)", "total_gain_not_positive": " (no positive gain)",
              "d_masks_core_loss": " (a D gain hides a core loss)"}.get(g.get("d_share_status"), "")
    return (f"      gain over seed {g['seed_id']} (unit {d['unit']}): total {d['total_gain']:+.3f} = core E+M {d['core_gain']:+.3f}, C {d['c_gain']:+.3f}, D {d['d_gain']:+.3f}; "
            f"D share {share}{why_na}" + ("  <- d_share_gt_50, in review queue" if g["d_share_gt_50"] else ""))


def _report_tier2_lines(p: dict, t2: dict) -> list:
    """The tier-2 lines of one proposal: DPS ratio against the seed, then objective deltas."""
    L = []
    what = "tier-2 DPS ratio to the KB median" if t2.get("unit", "kb_median") == "kb_median" else "tier-2 credited model DPS (no KB reference for this engine)"
    L.append(f"      {what}: {t2['ratio_kb']:.3f} (seed {t2['seed_ratio_kb']:.3f}, {t2['rel_delta']:+.1%}); uncapped gain {t2['total_gain']:+.3f}"
             + ("  <- priced below its seed at tier 2 (mandatory review): the tier-1 search cannot see procs and actives" if "below_seed_at_tier2" in p["flags"] else ""))
    if t2.get("objective_delta"):
        L.append("      tier-2 objectives against the seed: " + ", ".join(f"{k} {v:+.1%}" for k, v in t2["objective_delta"].items() if v is not None)
                 + ("  <- the seed is at least as good on all of them (flag dominated_by_seed_at_tier2)" if t2.get("dominated") else ""))
    return L


def _report_audit_line(a: dict) -> str:
    """The audit line of one proposal."""
    bb, kt = a.get("beats_best_anchor_share"), a.get("kendall_tau_mean")
    return (f"      audit: RWP {a['rwp']:.2f} (vs the pool median) over {a['n_worlds']} worlds, beats best anchor in {'n/a' if bb is None else format(bb, '.0%')}, "
            f"outranks {'n/a' if a.get('anchor_share_beaten') is None else format(a['anchor_share_beaten'], '.0%')} of the anchors, "
            f"Kendall tau {'n/a' if kt is None else format(kt, '.2f')}, worst parameter {a['worst_param']}")


def _report_leveling_lines(lv: dict) -> list:
    """The leveling lines of one proposal (an error line when the block holds an error)."""
    L = []
    if "error" in lv:
        L.append(f"      leveling: not available ({lv['error']})")
    else:
        L.append(f"      leveling ({lv['spec']['profile']}, life {lv['cell']['life']}, gear {lv['gear_policy']}, trust rung {lv['trust_rung']}, report only; "
                 f"online level {lv['online_level']}, weakest {lv['weakest_dimension']}; flags {', '.join(lv['flags'])}):")
        for b in lv["bands"]:
            zones = ", ".join(f"{z['lo']}-{z['hi']}" for z in b["dead_zones"]) or "none"
            L.append(f"        band {b['lo']}-{b['hi']} target {b['target']}: mean Comfort lo {b['mean_lo']}, min {b['min_lo']}, "
                     f"{'pass' if b['pass'] else 'fail'}; dead zones {zones}")
        L.append("        Comfort lo by level: " + " ".join(f"{k}:{v:.2f}" if v is not None else f"{k}:n/a" for k, v in lv["comfort_lo"].items())
                 + f"   (sidecar {lv['sidecar']})")
    return L


def _fmt_vec(v) -> str:
    """An objective vector as ``a, b, c`` with 3 decimals; an inactive objective (``None``, gear when ``weights[2] == 0``) prints as ``n/a``."""
    return ", ".join("n/a" if x is None else f"{x:.3f}" for x in v)


def _report_proposal(p: dict) -> list:
    """Every line of one proposal in ``report.txt``."""
    L = []
    g = p["gain_over_seed"]
    v1, v2, v2l = p["vector_tier1"], p["vector_tier2"], p["vector_tier2_lo"]
    note = (" (UNCHANGED seed copy, no search gain)" if p["is_seed_copy"] else "") + (
        f" (finalist from non-dominated rank {p['front_rank']}, not the Pareto front)" if p.get("front_rank") else "")
    L.append(f"  {p['id']}  fp {p['fingerprint'][:10]}  seed {p['seed_id']}{note}  verdict {p['verdict']['verdict']} ({p['verdict']['level']})  flags {', '.join(p['flags']) or '-'}")
    if p.get("role_note"):
        L.append(f"      role: {p['role_note']}")
    L.append(f"      tier-1 O1/O2/O3 = {_fmt_vec(v1)} (O2 assumes {p['requires']['past_lives_total']} past lives);  "
             f"tier-2 robust (mid) = {_fmt_vec(v2)}, (lo) = {_fmt_vec(v2l)}")
    L.append(f"      requires: {p['requires']['line']}")
    vp = g.get("vs_published")
    if vp:
        L.append(_report_vs_published(vp))
    if below_seed_tier1(g.get("scalar_delta")):
        L.append(f"      WARNING: tier-1 W is {g['scalar_delta']:+.3f} below seed@run (flag below_seed_at_tier1)")
    d = g["decomposition"]
    if d:
        L.append(_report_decomposition(g, d))
    t2 = g.get("tier2_vs_seed")
    if t2:
        L += _report_tier2_lines(p, t2)
    a = p.get("audit")
    if a and a.get("rwp") is not None:
        L.append(_report_audit_line(a))
    if p.get("leveling"):
        L += _report_leveling_lines(p["leveling"])
    quarantine, checks = p["quarantine"], p["export_checks"]
    n_reverted = len(quarantine.get("reverted", []))
    n_ddodata_errors = len(checks["ddodata_errors"] or [])
    L.append(f"      origin share {p['origin_share']}; quarantine: {quarantine.get('improvised', 0)} improvised, {n_reverted} reverted; "
             f"checks: fingerprint {checks['fingerprint_equal']}, vector diff {checks['vector_max_rel_diff']:.1e}, ddodata errors {n_ddodata_errors}")
    return L


def _report_tail(result: dict, run: dict) -> list:
    """Withheld lines, diversity text, review queue, limitations and the reproduce command."""
    L = []
    if result["withheld"]:
        L += ["", "Withheld (considered and refused by a gate; one line per role, with the number of candidates tried)"]
        L += [f"  {x['role']}: {x['tried']} candidate(s) tried, {x['refused']} refused, {x['delivered']} delivered; "
              + "; ".join(f"{r['reason']} (x{r['count']})" for r in x["reasons"]) for x in run.get("refusals") or []]
    L += [""] + diversity_text(run.get("diversity") or {}, [p["id"] for p in result["proposals"]])
    L += ["", f"Review queue: {len(result['review_queue'])} proposal(s) flagged; d_share_gt_50: {sum(1 for p in result['proposals'] if p['gain_over_seed']['d_share_gt_50'])}",
          "Limitations: " + ", ".join(run["limitations"]), "",
          f"Reproduce: python -m ddoengine.generate --engine {run['intent']['engine']} --budget-evals {run['counts']['budget']} --rng {run['intent']['rng_seed']} "
          f"--access {run['intent']['content']} --out <dir>" + (f" --leveling {run['intent']['leveling']['profile']}" if run["intent"].get("leveling") else "")]
    return L


def format_report(result: dict) -> str:
    """English ``report.txt`` of a run: intent and access, seeds, search statistics, reference rank (D20), proposals, withheld, flags."""
    run = result["run"]
    L = _report_header(result, run)
    if run.get("why_short"):
        L += run["why_short"] + [""]
    L += _report_seeds(run)
    L += _report_pool(run)
    L += _report_search(run)
    L += _report_reference_rank(run)
    L += ["", "Proposals"]
    for p in result["proposals"]:
        L += _report_proposal(p)
    L += _report_tail(result, run)
    return "\n".join(L)
