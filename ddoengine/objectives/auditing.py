"""The robust-win-probability audit (Latin-hypercube model worlds, pairwise outranking against the KB baseline) and the acceptance
measurements behind ``--acceptance-objective`` (KB pool ranking, decomposition check, timings, label AUC).
Depends on ``envelope``, ``evaluation``, ``results``, ``sheets``, ``identity`` and ``base``.
"""
from __future__ import annotations

import dataclasses
import json
import math
import os
import random
import statistics
import sys
import time
from pathlib import Path

from . import envelope as _envelope
from . import identity as _identity
from . import sheets as _sheets
from .base import N_WORLDS, ROOT, RWP_MIN, _legal_module, kendall_tau, spearman
from .sheets import _GEAR_CACHE, _canonical, get_scenario, robust_ehp, role_of
from .intent_model import Intent, _intent
from .identity import Memo, _access_key, versions_key
from .envelope import BASELINES, _conformed_sheet, _kb_sheet, conformed_kb_build, declared_access
from .core import _CASTER_ONLY, _CASTER_PARAMS, _ENGINE_ONLY, _KIT_MEMO, _ref_extra
from .results import decompose
from .evaluation import _POOL_ERRORS, evaluate_many, shutdown_pool


# --------------------------------------------------------------------------- audit (robust win probability)
def _world_axes(engine: str) -> list:
    from .. import damage
    caster = damage.ENGINES[engine]["kind"] == "caster"
    out = []
    for name, (lo, hi) in damage.PARAM_RANGES.items():
        if name == "n_targets":
            continue
        if name in _ENGINE_ONLY and engine not in _ENGINE_ONLY[name]:
            continue
        if caster and name not in _CASTER_PARAMS:
            continue
        if not caster and name in _CASTER_ONLY:
            continue
        out.append((name, lo, hi))
    return out


def sample_worlds(engine: str, n: int = N_WORLDS, rng_seed: int = 0) -> list:
    """``n`` model worlds by Latin hypercube over ``damage.PARAM_RANGES`` (continuous ranges uniform in each stratum, discrete
    alternatives chosen by the stratum's half). Deterministic for a seed. Each world is a ``params`` dict for damage.evaluate."""
    rng = random.Random(f"worlds:{engine}:{rng_seed}")
    axes = _world_axes(engine)
    cols = {}
    for name, lo, hi in axes:
        perm = list(range(n))
        rng.shuffle(perm)
        cols[name] = [(perm[i] + rng.random()) / n for i in range(n)]
    worlds = []
    for i in range(n):
        w = {}
        for name, lo, hi in axes:
            u = cols[name][i]
            num = all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (lo, hi))
            w[name] = (lo + u * (hi - lo)) if num else (lo if u < 0.5 else hi)
        worlds.append(w)
    return worlds




def _audit_sheets(intent, baseline: str, acc, ids) -> dict:
    """Sheet of every pool / anchor build: priced as it would be under the run (``conformed``) or as published."""
    if baseline == "conformed":
        return {bid: _conformed_sheet(bid, intent, acc, intent.scenario) for bid in ids}
    return {bid: _kb_sheet(bid, intent.scenario) for bid in ids}


def _world_ratios(damage, engine: str, sc: dict, ref_sheet, cand_sheet, sheets: dict):
    """``ratios(params)``: (candidate DPS / reference DPS, {KB id: DPS / reference DPS}) in the world ``params``, None when the reference is zero."""
    def ratios(params):
        refs = {}      # the reference depends on the world and on the spell-model flag only: priced once per flag, not once per sheet

        def one(sheet):
            """DPS / reference DPS of ``sheet``, the reference priced by the rule of ``damage._relative`` (same spell model as the sheet)."""
            ev = damage.evaluate(sheet, engine, sc, params=params)
            extra = _ref_extra(ev.get("details"), False)
            key = bool(extra)
            if key not in refs:
                refs[key] = damage.evaluate(ref_sheet, engine, sc, params=dict(params, **extra))["dps_total"]
            ref = refs[key]
            return ev["dps_total"] / ref if ref > 0 else None
        cand = one(cand_sheet)
        if cand is None:
            return None
        kb = {bid: one(s) for bid, s in sheets.items()}
        if any(v is None for v in kb.values()):
            return None
        return cand, kb
    return ratios


def _outrank_sweep(worlds: list, ratios, pool_ids: list, anchor_ids: list, base_vec: list) -> tuple:
    """Run ``ratios`` over ``worlds[1:]``: (wins against the pool median, wins against the best anchor, Kendall taus, per-world rows,
    outranking counts per anchor, number of usable worlds (at least 1))."""
    wins, beats_best, taus, rows = 0, 0, [], []
    outrank = dict.fromkeys(anchor_ids, 0)
    n_done = 0
    for w in worlds[1:]:
        r = ratios(w)
        if r is None:
            continue
        n_done += 1
        cand, kb = r
        med = statistics.median(kb[bid] for bid in pool_ids)
        wins += cand >= med
        best = max((kb[a] for a in anchor_ids), default=None)
        if best is not None and cand >= best:
            beats_best += 1
        for a in anchor_ids:
            outrank[a] += cand > kb[a]
        vec = [cand] + [kb[a] for a in anchor_ids]
        tau = kendall_tau(base_vec, vec)
        if tau is not None:
            taus.append(tau)
        rows.append({"params": w, "candidate": cand, "kb_median": med, "margin": cand / med if med > 0 else None})
    n_done = max(n_done, 1)
    return wins, beats_best, taus, rows, outrank, n_done


def _param_correlation(engine: str, rows: list) -> dict:
    """Spearman correlation of each numeric model parameter with the candidate's margin over the pool median, across worlds."""
    corr = {}
    for name, lo, hi in _world_axes(engine):
        xs = [r["params"][name] for r in rows if isinstance(r["params"].get(name), (int, float)) and not isinstance(r["params"].get(name), bool)]
        if len(xs) == len(rows) and rows:
            c = spearman(xs, [r["margin"] or 0.0 for r in rows])
            if c is not None:
                corr[name] = c
    return corr


def _baseline_block(baseline: str, intent, acc, pool_ids: list, kb0: dict, pub_median) -> dict:
    """The ``baseline`` entry of the audit report: which comparison was used and the medians it implies."""
    return {"mode": baseline, "access_key": _access_key(acc) if baseline == "conformed" else None, "content": intent.content,
            "kb_median_published_default": pub_median if baseline == "conformed" else statistics.median(kb0[bid] for bid in pool_ids),
            "changes": ({bid: len(conformed_kb_build(bid, intent, acc)[1]) for bid in pool_ids}
                        if baseline == "conformed" else None)}


def audit(build, intent, anchors=None, *, n_worlds: int = N_WORLDS, rng_seed: int = 0, access=None,
          baseline: str = "conformed") -> dict:
    """Robust win probability of a build against the engine's KB pool across ``n_worlds`` model worlds (design D19).

    In each world (Latin hypercube over the sourced and default ranges of ``damage.PARAM_RANGES``) the sheet-only DPS_rel of the
    build and of every adequate KB build of the engine is recomputed against the reference of THAT world. ``rwp`` = share of
    worlds in which the build is at least the KB median of the world; the delivery gate is ``rwp >= RWP_MIN``. Also reported
    (not gated): Kendall tau between the default-world ranking and each world's ranking of {build + anchors} (mean),
    pairwise outranking probability against each anchor, the share of worlds in which the build beats the best anchor, and the
    worst world with the parameter most correlated with a loss. ``anchors`` = KB ids (default: the engine's endgame-labelled
    builds). The model worlds are level-D alternatives: this is a sensitivity test, not a confidence interval.

    ``baseline`` (B2): ``"conformed"`` (default) prices every pool build as it would be under the run (``kb_baseline``: the run's
    ``access`` or, without one, the declarations of ``build``, then the Intent's content), so a build conformed to vip is compared
    with vip-conformed published builds; ``"published"`` keeps the old comparison with the builds as published (gear, gifts and
    trees the run may not own), used by the tests and to show the difference. The report carries both medians in ``baseline``.
    """
    from .. import damage, cache
    if baseline not in BASELINES:
        raise ValueError(f"unknown baseline {baseline!r}. Fix: use one of {', '.join(BASELINES)}.")
    intent = _intent(intent)
    engine = intent.engine
    env = _envelope.kb_envelope(engine, scenario=intent.scenario)
    if env is None or env["n"] < 1:
        raise ValueError(f"no adequate KB build for engine {engine!r}. Fix: audit only supports engines with a KB pool.")
    sc = get_scenario(intent.scenario)
    b = _canonical(build, intent)
    cand_sheet = _sheets.compute_sheet(b, sc, cache.load())
    ref_sheet = damage.ENGINES[engine]["ref"]
    pool_ids = list(env["ids"])
    anchor_ids = [a for a in (anchors if anchors is not None else env["anchors"])]
    acc = (access if access is not None else declared_access(b)) if baseline == "conformed" else None
    ids = sorted(set(pool_ids) | set(anchor_ids))
    sheets = _audit_sheets(intent, baseline, acc, ids)
    worlds = [{}] + sample_worlds(engine, n_worlds, rng_seed)
    ratios = _world_ratios(damage, engine, sc, ref_sheet, cand_sheet, sheets)
    default = ratios({})
    if default is None:
        raise ValueError("reference DPS is zero in the default world. Fix: check damage.ENGINES reference profile.")
    cand0, kb0 = default
    pub_median = None
    if baseline == "conformed":
        pub = _world_ratios(damage, engine, sc, ref_sheet, cand_sheet, {bid: _kb_sheet(bid, intent.scenario) for bid in pool_ids})({})
        pub_median = statistics.median(pub[1][bid] for bid in pool_ids)
    base_vec = [cand0] + [kb0[a] for a in anchor_ids]
    wins, beats_best, taus, rows, outrank, n_done = _outrank_sweep(worlds, ratios, pool_ids, anchor_ids, base_vec)
    worst = min(rows, key=lambda r: (r["margin"] if r["margin"] is not None else float("inf"))) if rows else None
    corr = _param_correlation(engine, rows)
    worst_param = min(corr, key=lambda k: (corr[k], k)) if corr else None
    rwp = wins / n_done
    return {"rwp": rwp, "rwp_min": RWP_MIN, "gate_ok": rwp >= RWP_MIN, "n_worlds": n_done, "engine": engine,
            "candidate_default": cand0, "kb_median_default": statistics.median(kb0[bid] for bid in pool_ids),
            "baseline": _baseline_block(baseline, intent, acc, pool_ids, kb0, pub_median),
            "anchors": anchor_ids, "outranking_probability": {a: outrank[a] / n_done for a in anchor_ids},
            "beats_best_anchor_share": (beats_best / n_done) if anchor_ids else None,
            "kendall_tau_mean": (sum(taus) / len(taus)) if taus else None, "kendall_tau_min": min(taus) if taus else None,
            "worst_world": worst, "worst_param": worst_param, "param_correlation": corr,
            "level": "D", "note": "sensitivity over level-D model alternatives, not a confidence interval"}




# --------------------------------------------------------------------------- acceptance measurements (CLI --acceptance-objective)
def _load_kb(bid: str):
    from .. import buildmodel
    return buildmodel.load(str(buildmodel.BUILDS_DIR / f"{bid}.json"))


def kb_pool_ranking(scenario: str = "P_reaper", min_pool: int = 4, tier2: bool = True, pools: dict | None = None) -> dict:
    """Rank the complete KB pool of every engine with ``min_pool`` or more builds (``score.kb_pools("P0")``) on this objective.

    For each engine: W (tier-1 scalar, mid), W_lo, O1 alone and the sheet-only ``damage.relative`` midpoint are ranked (rank 1 =
    best); the pinned ``score.REFERENCE_BUILDS`` build is located (rank from top, pool size) and judged against the frozen
    criterion of D20 (rank <= floor(n/2) + 1; strict top half <= ceil(n/2) reported next to it). Spearman of O1, W and the
    tier-2 DPS_eff / core / total against the relative midpoint. Legality is not applied (published builds are measured
    as they are); the verdict floor still shows in each row's ``feasible``.
    """
    from .. import score
    pools = pools if pools is not None else score.kb_pools("P0")
    report = {"scenario": scenario, "engines": {}, "criterion": "rank_from_top <= floor(n/2) + 1 on W (D20); strict: <= ceil(n/2)"}
    all_o1, all_rel = [], []
    for eng, lst in sorted(pools.items()):
        if len(lst) < min_pool:
            continue
        ids = [i for _, i in lst]
        intent = Intent(engine=eng, scenario=scenario)
        builds = [_load_kb(i) for i in ids]
        memo = Memo(persist=False)
        r1 = evaluate_many(builds, intent, "screen", workers=1, memo=memo, legal_gate=False)
        rows = []
        for i, bid in enumerate(ids):
            r = r1[i]
            rows.append({"id": bid, "name": builds[i].name, "dps_total_p0": lst[i][0], "rel_mid": r["dps"]["raw"]["mid"],
                         "o1": r["vector"][0], "o2": r["vector"][1], "o3": r["vector"][2], "W": r["scalar"], "W_lo": r["scalar_lo"],
                         "verdict": r["verdict"]["verdict"], "flags": r["flags"], "engine_detected": r["engine_detected"]})
        if tier2:
            r2 = evaluate_many(builds, intent, "full", workers=1, memo=memo, legal_gate=False, sweeps=False, ablation=False)
            for row, r in zip(rows, r2):
                f = r["dps"]["full"]
                row.update({"eff": f["eff"], "core": f["core"], "total_full": sum(f["terms"].values()), "ratio_kb": f["ratio_kb"],
                            "d_share": f["d_share"]})

        def rank_of(key, bid, rows=rows):         # bound per engine: called within this iteration only
            order = sorted(rows, key=lambda x: (-x[key], x["id"]))
            return 1 + [x["id"] for x in order].index(bid)

        n = len(rows)
        pin = score.REFERENCE_BUILDS.get(eng)
        ent = {"n": n, "pin": pin, "pin_in_pool": pin in ids, "rows": rows}
        if pin in ids:
            ent["pin_rank"] = {k: rank_of(k, pin) for k in ("W", "W_lo", "o1", "rel_mid")}
            ent["pin_rank"]["dps_total_p0"] = rank_of("dps_total_p0", pin)
            ent["pin_name"] = next(x["name"] for x in rows if x["id"] == pin)
            ent["criterion_ok"] = ent["pin_rank"]["W"] <= n // 2 + 1
            ent["strict_top_half"] = ent["pin_rank"]["W"] <= math.ceil(n / 2)
        rel = [x["rel_mid"] for x in rows]
        ent["spearman"] = {"o1_vs_rel_mid": spearman([x["o1"] for x in rows], rel), "W_vs_rel_mid": spearman([x["W"] for x in rows], rel),
                           "W_lo_vs_rel_mid": spearman([x["W_lo"] for x in rows], rel)}
        if tier2:
            for k in ("eff", "core", "total_full", "ratio_kb"):
                ent["spearman"][f"{k}_vs_rel_mid"] = spearman([x[k] for x in rows], rel)
        report["engines"][eng] = ent
        all_o1 += [x["o1"] for x in rows]
        all_rel += rel
    sp = [e["spearman"]["o1_vs_rel_mid"] for e in report["engines"].values() if e["spearman"]["o1_vs_rel_mid"] is not None]
    report["spearman_o1_vs_rel_mean"] = (sum(sp) / len(sp)) if sp else None
    if tier2:
        sp2 = [e["spearman"]["eff_vs_rel_mid"] for e in report["engines"].values() if e["spearman"].get("eff_vs_rel_mid") is not None]
        report["spearman_eff_vs_rel_mean"] = (sum(sp2) / len(sp2)) if sp2 else None
    return report


def decomposition_check(candidate: str = "eaa2c167", baseline_engine: str = "melee-twf", scenario: str = "P_reaper") -> dict:
    """Decompose the DPS gain of a KB build over the pinned reference of an engine (default eaa2c167 over the melee-twf pin)."""
    from .. import score
    pin = score.REFERENCE_BUILDS[baseline_engine]
    intent = Intent(engine=baseline_engine, scenario=scenario)
    memo = Memo(persist=False)
    cand_path = next(p for p in _identity._kb_paths() if p.stem.startswith(candidate))
    cb, bb = _load_kb(cand_path.stem), _load_kb(pin)
    rc, rb = evaluate_many([cb, bb], intent, "full", workers=1, memo=memo, legal_gate=False, sweeps=False, ablation=False)
    d = decompose(rc, rb)
    d["candidate"], d["baseline"] = cand_path.stem, pin
    d["candidate_name"], d["baseline_name"] = cb.name, bb.name
    return d


def measure_timings(workers: int = 4, n: int = 96, engine: str = "melee-swf") -> dict:
    """Seconds per tier-1 evaluation of ``n`` distinct level-36 KB builds (legality gate off, intent engine fixed): a cold process
    (import + cache.load + first evaluation, measured in a subprocess), cold builds in a warm process (memo and gear cache
    empty), warm (gear cache hot, memo empty) and with ``workers`` pool workers (wall time of the batch once the workers are
    started and warmed; start-up is reported apart)."""
    import subprocess
    ids = [p.stem for p in _identity._kb_paths()][:n]
    code = ("import time,sys;t=time.perf_counter();from ddoengine import objectives as o;from ddoengine.objectives import base;base.LEGAL_BACKEND='fallback';"
            "b=o._load_kb(sys.argv[1]);it=o.Intent(engine=sys.argv[2]);r=o.evaluate(b,it,legal_gate=False);print(time.perf_counter()-t)")
    out = subprocess.run([sys.executable, "-c", code, ids[0], engine], capture_output=True, text=True, cwd=str(ROOT),
                         env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=str(ROOT)))
    cold_process = float(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 and out.stdout.strip() else None
    intent = Intent(engine=engine)
    builds = [_load_kb(i) for i in ids]
    _GEAR_CACHE.clear()
    _KIT_MEMO.clear()
    t = time.perf_counter()
    evaluate_many(builds, intent, "screen", workers=1, memo=Memo(persist=False), legal_gate=False)
    cold_build = (time.perf_counter() - t) / len(builds)
    t = time.perf_counter()
    evaluate_many(builds, intent, "screen", workers=1, memo=Memo(persist=False), legal_gate=False)
    warm = (time.perf_counter() - t) / len(builds)
    t = time.perf_counter()
    gated = evaluate_many(builds, intent, "screen", workers=1, memo=Memo(persist=False), legal_gate=True)
    warm_gate = (time.perf_counter() - t) / len(builds)
    gate_backend = gated[0]["legal"]["backend"] if gated else None
    shutdown_pool()
    t = time.perf_counter()
    evaluate_many(builds[:workers], intent, "screen", workers=workers, memo=Memo(persist=False), legal_gate=False)
    start = time.perf_counter() - t
    t = time.perf_counter()
    evaluate_many(builds, intent, "screen", workers=workers, memo=Memo(persist=False), legal_gate=False)
    pooled = time.perf_counter() - t
    return {"engine": engine, "n_builds": len(builds), "cold_process_first_eval_s": cold_process, "cold_build_warm_process_s": cold_build,
            "warm_s": warm, "warm_with_legal_gate_s": warm_gate, "legal_backend": gate_backend, "pool_workers": workers, "pool_startup_and_first_batch_s": start, "pool_wall_s_for_batch": pooled,
            "pool_s_per_eval": pooled / len(builds), "pool_evals_per_s": len(builds) / pooled if pooled else None,
            "pool_speedup_vs_warm": (warm * len(builds)) / pooled if pooled else None,
            "pool_speedup_vs_cold": (cold_build * len(builds)) / pooled if pooled else None, "pool_errors": list(_POOL_ERRORS)}


def label_auc(scenario: str = "P_reaper", skull: int = 6) -> dict:
    """M4-11 guard: AUC of the composite ln(DPS_rel_lo) + ln(EHP) against the endgame labels of the KB, with every build's gear
    replaced by its engine kit (and, beside it, with the build's own gear). The gear-neutral AUC is the one that says something
    about the skeleton; the own-gear AUC mostly measures gear completeness (design section 11, M4-11)."""
    from .. import damage, gear, score
    labels = score.load_viability_labels()
    sc = get_scenario(scenario)
    from .. import cache
    data = cache.load()
    kits = gear.load_kits()
    rows = []
    for p in _identity._kb_paths():
        lab = labels.get(p.stem)
        if not lab or lab.get("endgame") not in (0, 1):
            continue
        b = _load_kb(p.stem)
        if b.level != 36:
            continue
        sheet = _sheets.compute_sheet(b, sc, data)
        eng, _ = damage.detect_engine(b, sheet)
        if eng is None:          # round 8: a blank KB build has no engine to price: no AUC row
            continue
        kit = kits.get(eng)
        vals = {}
        for tag, bb in (("own", b), ("kit", dataclasses.replace(b, gear_text=gear.kit_text(kit, eng)) if kit else None)):
            if bb is None:
                continue
            sh = sheet if tag == "own" else _sheets.compute_sheet(bb, sc, data)
            rel = damage.relative(sh, eng, sc)
            best, _ = robust_ehp(sh, role_of(eng))
            vals[tag] = math.log(max(rel["dps_rel_lo"] or 1e-6, 1e-6)) + math.log(max(best.get(skull, 1e-6), 1e-6))
        rows.append({"id": p.stem, "engine": eng, "label": lab["endgame"], **vals})

    def auc(key):
        pos = [r[key] for r in rows if r["label"] == 1 and key in r]
        neg = [r[key] for r in rows if r["label"] == 0 and key in r]
        if not pos or not neg:
            return None
        wins = sum((a > b) + 0.5 * (a == b) for a in pos for b in neg)
        return wins / (len(pos) * len(neg))

    return {"n": len(rows), "n_pos": sum(r["label"] == 1 for r in rows), "n_neg": sum(r["label"] == 0 for r in rows),
            "auc_kit": auc("kit"), "auc_own": auc("own"), "threshold": 0.70, "level": "D",
            "note": "labels are author claims (small n); own-gear AUC measures gear completeness more than skeleton validity"}


def acceptance_objective(quick: bool = False, out: str | Path | None = None) -> dict:
    """Run the objective-side acceptance measurements: M4-4 reference rank (+ Spearman), M4-6 decomposition on eaa2c167 against
    the melee-twf pin, M4-11 label AUC, timings. ``quick`` skips the slow timing and AUC runs. Returns (and optionally writes) a dict."""
    rep = {"versions_key": versions_key(), "legal_backend": "legal" if _legal_module() else "standin", "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    rep["m4_4_reference_rank"] = kb_pool_ranking(tier2=not quick)
    rep["m4_6_decomposition"] = decomposition_check()
    if not quick:
        rep["m4_11_label_auc"] = label_auc()
        rep["timings"] = measure_timings()
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
    return rep


def format_ranking(rep: dict) -> str:
    """Plain-text table of ``kb_pool_ranking``."""
    lines = [f"Reference rank on W (scenario {rep['scenario']}); criterion: {rep['criterion']}"]
    for eng, e in rep["engines"].items():
        pr = e.get("pin_rank")
        head = f"{eng:<11} n={e['n']:<2} pin={'-' if not pr else pr['W']}/{e['n']}"
        if pr:
            head += (f"  W {pr['W']}  W_lo {pr['W_lo']}  O1 {pr['o1']}  rel {pr['rel_mid']}  dps_total(P0) {pr['dps_total_p0']}"
                     f"  criterion {'OK' if e['criterion_ok'] else 'FAIL'}  strict-top-half {'yes' if e['strict_top_half'] else 'no'}")
        lines.append(head)
        sp = e["spearman"]
        lines.append("    spearman vs rel_mid: " + ", ".join(f"{k.replace('_vs_rel_mid', '')}={v:.3f}" for k, v in sp.items() if v is not None))
    return "\n".join(lines)
