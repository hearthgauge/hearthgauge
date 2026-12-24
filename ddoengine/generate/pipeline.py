"""Entry points of a run: :func:`run` (phases A to E, checkpoint/resume) and ``_finish`` (selection, gates, outputs).
Depends on every other submodule except ``cli``."""
from __future__ import annotations

import collections
import re
import time

from .. import objectives
from .._gc import relaxed_gc
from .params import CHARACTERS_PER_PICK, GENERATE_VERSION, LIMITATIONS, TIER2_MAX, _Halt
from .selection import character_reps, pareto_front, pick_finalists, select_proposals
from .runstate import _Run, _clear_dir, _write_json, _write_text
from .search import _phase_local, _phase_nsga, _phase_polish, _phase_seed, _setup, _tier2
from .explain import access_advice, explain_short, final_diagnostics, refusal_summary, short_reason_text
from .gates import _make_accept, reference_rank
from .report import _front_rows, _proposal_json, diversity_report, format_report, role_note


# --------------------------------------------------------------------------- the run
def run(intent, out_dir=None, *, resume: bool = False, log=None, options: dict | None = None, halt_after: int | None = None) -> dict:
    """Run the generator for an :class:`objectives.Intent` and write ``<out_dir>/<run-id>/`` (design section 10).

    Returns ``{"run_id","dir","proposals","front","short","cold_start","stats", ...}``. ``options`` overrides ``DEFAULT_OPTIONS``
    (``audit_worlds`` 0 disables the audit gate; ``sweeps``, ``simulate``, ``quarantine``, ``reference_rank``, ``published_seeds``,
    ``ddodata``, ``final_ablation``, ``n_seeds``, ``memo_path``). ``resume=True`` continues from the last checkpoint of the same
    run id; ``halt_after=N`` stops after N checkpoints (tests). Deterministic: ``workers`` and the memo change speed only."""
    with relaxed_gc():              # the whole run, seed phase included (engine loop 46)
        return _run_all(intent, out_dir, resume=resume, log=log, options=options, halt_after=halt_after)


def _run_all(intent, out_dir=None, *, resume: bool = False, log=None, options: dict | None = None, halt_after: int | None = None) -> dict:
    """Body of :func:`run`."""
    from .. import cache, damage
    if not isinstance(intent, objectives.Intent):
        intent = objectives.Intent.from_dict(intent)
    r = _Run(intent, out_dir, log=log, options=options, resume=resume, halt_after=halt_after)
    r.data = cache.load()
    r.memo = objectives.Memo(path=r.opt.get("memo_path")) if r.opt.get("memo_path") else objectives.Memo()
    r.counters = collections.Counter()
    r.limitations = list(LIMITATIONS)
    if intent.leveling is not None:                 # round 6 W-F (design 5.4): the order is derived by rule, report-only
        r.limitations = ["leveling_order_derived" if x == "leveling_order_not_generated" else x for x in r.limitations]
    r.seed_report = None
    r.rejected_seeds = []
    resumed = r.load_state()
    ref_scope = damage.reference_memo()                 # the reference side of every DPS_rel is priced once per distinct input of the run (engine loop 31)
    ref_scope.__enter__()
    try:
        if resumed:
            # rebuild the context from the stored seeds; seed_report is deterministic
            _setup(r)
            r.restore_ctx()
            r.log(f"resumed at phase {r.st['phase']} with {r.evals} evaluations")
        if r.st["phase"] == "seed":
            _phase_seed(r)
        if r.st["phase"] == "local":
            _phase_local(r)
        if r.st["phase"] == "nsga":
            _phase_nsga(r)
        if r.st["phase"] == "polish":
            _phase_polish(r)
        result = _finish(r)
    except _Halt:
        r.memo.flush()
        return {"run_id": r.rid, "halted": True, "evals": r.evals, "phase": r.st["phase"]}
    finally:
        ref_scope.__exit__(None, None, None)
        r.memo.flush()
        objectives.shutdown_pool(wait=True)      # joined, not abandoned: the exit hook of concurrent.futures no longer meets a half-closed pool
    return result


def _select_picks(r: _Run, finalists: list) -> tuple:
    """Tier 2 on the finalists, the KB baselines and the proposal selection. Returns ``(picks, ev, kb)``; ``kb`` holds the four
    ``kb_dps_*`` keys of ``run.json`` in their output order."""
    intent = r.intent
    picks, ev = [], {"withheld": [], "short": True}
    kb_lo = kb_max = kb_lo_published = None
    kb_basis = "as_published"
    if finalists:
        for e, res in zip(finalists, _tier2(r, finalists, ablation=False)):
            e["res2"] = res
        env = objectives.kb_envelope(intent.engine, scenario=intent.scenario)
        kb_lo_published = ((env or {}).get("dps_rel") or {}).get("lo_median")
        kb_max = ((env or {}).get("dps_rel") or {}).get("max")
        # round 4 (N1): the floor of the wildcard role and of M4-7c is the median of the engine's published builds AS THEY WOULD BE under this
        # run's content (objectives.kb_baseline, the baseline of the audit), not the as-published one that wears gear the run cannot own
        try:
            base = objectives.kb_baseline(intent, r.access)
        except Exception as exc:      # noqa: BLE001 - the as-published median stays the floor
            base = None
            r.log(f"conformed baseline not available: {type(exc).__name__}: {exc}")
        kb_lo = (base or {}).get("lo_median", kb_lo_published) if base else kb_lo_published
        kb_basis = "conformed" if base else "as_published"
        r.log("tier 2 done; selecting proposals")
        picks = select_proposals(finalists, intent, evals=ev, accept=_make_accept(r), kb_lo_median=kb_lo)
    kb = {"kb_dps_lo_median": kb_lo, "kb_dps_lo_median_basis": kb_basis, "kb_dps_lo_median_published": kb_lo_published, "kb_dps_rel_max": kb_max}
    return picks, ev, kb


def _numbered_proposals(r: _Run, picks: list) -> tuple:
    """The proposals' JSON, numbered with the unflagged ones first (design 9.3). Returns ``(picks, proposals)`` in the final order."""
    # unflagged proposals first (design 9.3), then by selection order
    picks.sort(key=lambda p: "review" in p["entry"]["res2"]["flags"])
    proposals = [_proposal_json(r, i + 1, p) for i, p in enumerate(picks)]
    # the flags set while the JSON is built (below_seed_at_tier1, dominated_by_published, ...) can put a proposal in the review queue: unflagged
    # proposals are numbered first (design 9.3), so renumber when the order changes
    order = sorted(range(len(picks)), key=lambda k: bool(proposals[k]["review"]))
    if order != list(range(len(picks))):
        picks = [picks[k] for k in order]
        proposals = [_proposal_json(r, i + 1, p) for i, p in enumerate(picks)]
    for p, pick in zip(proposals, picks):
        p["role_note"] = role_note(pick["role"])
    return picks, proposals


def _short_run_words(r: _Run, ev: dict, finalists: list, proposals: list) -> tuple:
    """B2 / B10 / B11 / section 6 item 10: the access that would help and the short run in plain words. Returns ``(advice, why_short)``."""
    advice = None
    if ev["short"] or not finalists:
        try:
            advice = access_advice(r, len(proposals), ev["withheld"])
        except Exception as exc:      # noqa: BLE001 - the advice is informational; the facts of the run stay
            r.log(f"access advice not available: {type(exc).__name__}: {exc}")
    why_short = explain_short(r, len(proposals), ev, advice) if (ev["short"] or not finalists) else []
    return advice, why_short


def _write_proposal_files(r: _Run, proposals: list, picks: list) -> None:
    """Replace the ``proposals`` and ``audit`` folders of the run with this run's files."""
    # a folder is the result of ONE run: files of an earlier run of the same id (more proposals, other roles) must not survive next to
    # this run's run.json (finding F03)
    for sub in ("proposals", "audit"):
        _clear_dir(r.dir / sub)
    for p, pick in zip(proposals, picks):
        pk = pick["info"]["package"]
        _write_text(r.dir / p["files"]["build"], pk["text"])
        _write_text(r.dir / p["files"]["parse_txt"], pk["sim"]["text"] if pk["sim"] else "simulation disabled")
        _write_json(r.dir / p["files"]["parse_json"], pk["sim"]["report"] if pk["sim"] and pk["sim"]["report"] else {"note": "not available"})
        if p["files"]["audit"]:
            _write_json(r.dir / p["files"]["audit"], p["audit"])
        _write_json(r.dir / f"proposals/{p['id']}.json", {k: v for k, v in p.items()})
        lv2 = pk.get("leveling_v2")
        if lv2 and "error" not in lv2:
            _write_json(r.dir / f"proposals/{p['id']}.leveling-v2.json", {"proposal": p["id"], "fingerprint": p["fingerprint"], "report": lv2["result"]})
            _write_text(r.dir / f"proposals/{p['id']}.leveling-v2.txt", lv2["text"])
        lev = pk.get("leveling")
        if lev and "error" not in lev:
            _write_json(r.dir / f"proposals/{p['id']}.leveling.json", {
                "proposal": p["id"], "fingerprint": p["fingerprint"], "summary": lev["summary"], "evaluation": lev["result"], "plan": lev["plan"],
                "plan_evidence": "D (suggested order, derived by rule, not searched)"})


def _review_queue(proposals: list) -> list:
    """One row per proposal that carries the ``review`` flag."""
    return [{"id": p["id"], "fingerprint": p["fingerprint"], "flags": p["flags"], "d_share_of_gain": p["gain_over_seed"]["d_share_of_gain"],
             "why": [f for f in p["flags"] if f != "review"] or ["review"], "requires": p["requires"]["line"]} for p in proposals if p["review"]]


def _short_reason(r: _Run, ev: dict, finalists: list, picks: list, entries: list) -> str:
    """The one-paragraph cause of a short run (empty string when the run delivered everything)."""
    st, intent = r.st, r.intent
    chars = None
    if ev["short"] and finalists:
        feas_all = [e for e in entries if e["res"]["feasible"]]
        found = character_reps(feas_all, len(feas_all))
        chars = {"feasible": len(feas_all), "found": len(found),
                 "finalists": len(character_reps(finalists, len(finalists)))}
    why_none = None
    if not finalists and entries:
        norm = lambda e: re.sub(r"\d+(?:\.\d+)?", "#", str((e["res"].get("violations") or ["?"])[0]))
        counts = collections.Counter(norm(e) for e in entries)
        near = min(entries, key=lambda e: (e["res"]["violation"], e["cand"].fp))
        why_none = {"n": len(entries), "reasons": sorted(((t, c) for t, c in counts.items()), key=lambda x: (-x[1], x[0])),
                    "closest": str((near["res"].get("violations") or ["?"])[0])}
    return short_reason_text(bool(st["seed_ids"]), len(finalists), len(picks), intent.n_proposals, ev["withheld"], ev.get("tried"), chars,
                             why_none) if ev["short"] or not finalists else ""


def _counts_doc(r: _Run, entries: list) -> dict:
    """The ``counts`` block of ``run.json``."""
    mst = dict(r.ctx.stats)
    return {"budget": r.budget, "evals": r.evals, "n_evaluated": len(entries), "tier2_calls": r.counters["tier2_calls"], "audits": r.counters["audits"],
            "adhoc_evals": r.counters["adhoc_evals"], "quarantine_evals": r.counters["quarantine_evals"],
            "memo_hit_rate": r.memo.hit_rate(), "memo_hits": r.memo.hits, "memo_misses": r.memo.misses,
            "illegal_after_repair": mst.get("illegal_after_repair", 0), "repair_calls": mst.get("repair_calls", 0),
            "operator_stats": {k: v for k, v in sorted(mst.items()) if k.startswith(("try:", "ok:", "commit:", "noop:", "rejected:", "dup_name:"))},
            "survivor_stats": r.st["counters"]}


def _search_doc(r: _Run, entries: list, front1: list) -> dict:
    """The ``search`` block of ``run.json``: local search, NSGA-II, polish, best-W trace and elitism check."""
    st = r.st
    best_seed = max((e["fs"] for e in entries if e["phase"] == "seed" and e["res"]["feasible"]), default=None)
    best_front = max((e["fs"] for e in front1), default=None)
    trace = [b for _, b in st["trace"] if b is not None]
    tr = st["trace"]
    sample = [tr[i] for i in sorted(set(list(range(0, len(tr), max(1, len(tr) // 8))) + [len(tr) - 1]))] if tr else []
    ls, ns = st["ls"] or {}, st["ns"] or {}
    return {"local": {k: ls.get(k) for k in ("round", "children", "accepted", "kicks")} | {
                "chains": [{k: c[k] for k in ("seed", "best", "step", "kicks", "failed_kicks", "alive")} for c in ls.get("chains", [])]},
            "nsga": {"generations": ns.get("gen"), "pop_size": ns.get("pop_size"), "stopped": ns.get("stopped"), "hypervolume": ns.get("hv", [])[-3:]},
            "polish": st["polish"], "trace_sample": sample, "elitism_ok": all(b2 >= b1 - 1e-12 for b1, b2 in zip(trace, trace[1:])),
            "front_beats_seed": (best_front is not None and best_seed is not None and best_front >= best_seed - 1e-12),
            "best_seed_fscore": best_seed, "best_front_fscore": best_front, "operators": st["ops"],
            "final_operator_weights": dict(r.ctx.weights)}


def _finish(r: _Run) -> dict:
    """Tier 2, selection, gates, outputs."""
    t = time.perf_counter()
    intent, st = r.intent, r.st
    entries = list(r.evaluated.values())
    front1 = pareto_front(entries, "lo")
    finalists = pick_finalists(entries, TIER2_MAX, min_n=3 * intent.n_proposals, characters=CHARACTERS_PER_PICK * intent.n_proposals)
    r.log(f"final: {len(entries)} evaluated, tier-1 front {len(front1)}, finalists {len(finalists)}")
    picks, ev, kb = _select_picks(r, finalists)
    picks, proposals = _numbered_proposals(r, picks)
    advice, why_short = _short_run_words(r, ev, finalists, proposals)
    n_struct = len({(e["cand"].build.race, tuple(sorted((e["cand"].build.class_levels or {}).items()))) for e in finalists})
    diversity = diversity_report(picks, len(finalists), n_struct, ev.get("too_close", 0))
    _write_proposal_files(r, proposals, picks)
    review = _review_queue(proposals)
    _write_json(r.dir / "review_queue.json", review)
    _write_json(r.dir / "front.json", {"run_id": r.rid, "n_evaluated": len(entries), "front": _front_rows(r, front1)})
    short_reason = _short_reason(r, ev, finalists, picks, entries)
    run_doc = {
        "run_id": r.rid, "generate_version": GENERATE_VERSION, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), "versions_key": objectives.versions_key(),
        "intent": intent.to_dict(), "access": r.access.to_dict(), "budget_profile": intent.budget, "workers": r.workers,
        "options": {k: v for k, v in r.opt.items() if k != "memo_path"}, "seeds": st["seed_info"], "cold_start": st["cold_start"],
        "counts": _counts_doc(r, entries),
        "search": _search_doc(r, entries, front1),
        "timing": {"wall_s": time.perf_counter() - r.t0, "phases": dict(st["phase_time"])},
        "short": bool(ev["short"]), "short_reason": short_reason, "why_short": why_short, "access_advice": advice,
        "refusals": refusal_summary(ev["withheld"], ev.get("tried")), "diversity": diversity, "limitations": list(r.limitations),
        **kb, "seeds_rejected": list(getattr(r, "rejected_seeds", [])),
        "published_pool": st.get("published_pool") or [],
        "diagnostics": final_diagnostics(r, entries, front1, finalists, picks, ev),
    }
    r.phase_clock("final", t)
    run_doc["timing"]["phases"] = dict(st["phase_time"])
    run_doc["timing"]["wall_s"] = time.perf_counter() - r.t0
    if r.opt.get("reference_rank"):
        try:
            run_doc["reference_rank"] = reference_rank(r)
        except Exception as exc:      # noqa: BLE001 - the table is informational
            run_doc["reference_rank"] = {"note": f"not available: {type(exc).__name__}: {exc}"}
    result = {"run_id": r.rid, "dir": str(r.dir), "proposals": proposals, "front": _front_rows(r, front1), "short": bool(ev["short"]),
              "cold_start": st["cold_start"], "stats": run_doc["counts"], "withheld": ev["withheld"], "review_queue": review, "run": run_doc}
    _write_json(r.dir / "run.json", run_doc)
    _write_text(r.dir / "report.txt", format_report(result))
    r.log(f"done: {len(proposals)} proposals, short={result['short']}, {run_doc['timing']['wall_s']:.1f} s")
    return result
