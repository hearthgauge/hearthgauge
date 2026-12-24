"""The search phases A to D (design 9.2): seed evaluation, LAHC local search, NSGA-II, gear polish and tier-2 evaluation of the front.
Depends on ``params``, ``selection``, ``runstate`` and ``explain`` (access-log summary)."""
from __future__ import annotations

import collections
import math
import random
import time

from .. import catalog, export, legal, moves, objectives
from .params import CHARACTERS_PER_PICK, CHILD_RETRIES, HV_MIN_GAIN, HV_PATIENCE, LAHC_HISTORY, LOCAL_BATCH, MAX_FAILED_KICKS, NSGA_POP, P_CROSS, RESCORE_EVERY, SPLIT_LOCAL, SPLIT_NSGA, SPLIT_SEED, STALL_STEPS, TIER2_MAX, _fix
from .selection import _vec, character_reps, hv_points, hypervolume, pick_finalists, rank_and_crowd, select_survivors
from .runstate import _Run
from .explain import summarize_access_log


# --------------------------------------------------------------------------- child generation
def _gear_ok_child(run: _Run, parent, child) -> bool:
    return run.intent.gear_search or child.gear.text() == parent.gear.text()


def _make_child(run: _Run, parent: dict, rng, pool: list | None = None, allow_cross: bool = False, phase: str = "search"):
    """One new, unevaluated, legal child of ``parent`` (mutation, or crossover with a member of ``pool``). ``(cand, ops)`` or ``None``.
    ``phase`` only labels the diagnostics (``run.dg``): what became of each attempt."""
    ctx = run.ctx
    for _ in range(CHILD_RETRIES):
        run.dg(phase, "child_attempts")
        if allow_cross and pool and len(pool) > 1 and rng.random() < P_CROSS:
            other = pool[int(rng.random() * len(pool)) % len(pool)]
            if other["cand"].fp == parent["cand"].fp:
                run.dg(phase, "child_cross_same_parent")
                continue
            kinds = [k for k in moves.CROSSOVER_KINDS if run.intent.gear_search or k != "x_gear"]
            kind = kinds[int(rng.random() * len(kinds)) % len(kinds)]
            child, ops = moves.crossover(parent["cand"], other["cand"], rng, ctx, kind), [kind]
        else:
            child, ops = moves.mutate_ex(parent["cand"], rng, ctx)
        if child is None:
            run.dg(phase, "child_none")
            continue
        if child.fp in run.evaluated:
            run.dg(phase, "child_already_evaluated")      # a move that lands on a build the search has already priced (also: normalised to it)
            continue
        if not _gear_ok_child(run, parent["cand"], child):
            run.dg(phase, "child_gear_blocked")
            continue
        run.dg(phase, "child_made")
        return child, ops
    run.dg(phase, "child_failed")
    return None


# --------------------------------------------------------------------------- phase A: seeds
def _published_scores(run: _Run, seeds: list) -> dict:
    """seed@published: the KB build as published (own gear, legality gate off), tier 1."""
    from .. import buildmodel
    out, builds, ids = {}, [], []
    for s in seeds:
        if s.get("source") == "cold":
            continue
        try:
            builds.append(buildmodel.load(s["id"]))
            ids.append(s["id"])
        except Exception:      # noqa: BLE001 - a missing KB file only removes the published figure
            continue
    if builds:
        res = objectives.evaluate_many(builds, run.intent, "screen", access=None, workers=1, memo=run.memo, legal_gate=False)
        for i, r in zip(ids, res):
            out[i] = {"vector": r["vector"], "scalar": r["scalar"], "verdict": r["verdict"]["verdict"], "engine_detected": r["engine_detected"],
                      "flags": r["flags"]}
    return out


def _preflight_export(run: _Run, primary: dict) -> None:
    """Fail at the start, not after the whole search, when the run's Access cannot be written to a build.txt (for example the past
    lives of ``--past-lives max`` that the loader cannot read back)."""
    cand = moves.seed_candidate(primary, run.ctx)
    if cand is None:
        return
    try:
        export.to_buildtxt(cand.build, gear=cand.gear, intent=run.intent, access=run.access, verify=True)
    except export.ExportError as exc:
        raise _fix(f"the access of this run cannot be exported to build.txt ({exc}).",
                   "use --past-lives keep-seed with an explicit --seeds list, or --past-lives none; "
                   "'max' needs catalog.past_lives_for to emit names that buildmodel.normalise_past_lives reads back.")


def _setup(run: _Run) -> tuple:
    """Seeds, Access and move context of the run (also used when resuming: ``seed_report`` is deterministic).

    The seeds that ``legal`` rejects (for example a published build 5 AP over budget) are asked for as well
    (``include_illegal``): they are not donors, but ``moves.seed_candidate`` repairs them and they may start a search chain.
    Returns ``(legal seeds, illegal seeds, primary seed, report)``."""
    n_seed = run.opt.get("n_seeds") or catalog.SEED_COUNT
    rep = catalog.seed_report(run.intent, n_seed, data=run.data, include_illegal=True)
    run.seed_report = rep
    seen_ids: set = set()
    uniq = [s for s in rep["seeds"] if not (s["id"] in seen_ids or seen_ids.add(s["id"]))]      # catalog may list a rejected seed twice
    good = [s for s in uniq if s.get("legal_ok", True)]
    bad = [s for s in uniq if not s.get("legal_ok", True)]
    # every seed the catalog refused is reported (run.json, report.txt); an EXPLICIT seed that is refused stops the run: a typo in
    # --seeds must not silently change the experiment (finding F08)
    run.rejected_seeds = list({(r["id"], r["reason"]): {"id": r["id"], "reason": r["reason"]} for r in rep.get("rejected") or []}.values())
    explicit = [catalog._seed_id(r) for r in run.intent.seeds or ()]
    lost = [r for r in run.rejected_seeds if r["id"] in explicit and r["id"] not in seen_ids]
    if lost:
        raise _fix("explicit seed(s) cannot be used: " + "; ".join(f"{r['id']}: {r['reason']}" for r in lost[:4]) + ".",
                   "correct the ids of --seeds (KB ids or build files) or relax --access / --race / --past-lives; nothing was searched.")
    if not good:
        why = " ".join(filter(None, [(rep.get("hint") or "").split(" Fix:")[0], *[f"{r['id']}: {r['reason'].split(' Fix:')[0]}." for r in run.rejected_seeds[:3]]]))
        raise _fix(f"no seed for engine {run.intent.engine!r} at content {run.intent.content!r}." + (f" {why}" if why else ""),
                   "pick an engine of a build you added (python -m ddoengine.catalog --own), add a level-36 build of that engine "
                   "(python -m ddoengine.catalog --add FILE), widen --access, or pass --seeds with KB ids.")
    primary = next((s for s in good if s["source"] in ("user", "reference", "kb", "cold")), good[0])
    run.access = legal.access_from_intent(run.intent, primary["build"])
    run.ctx = moves.make_context(run.intent, run.access, good, run.data)
    if not run.intent.gear_search:
        for op in ("gear_swap", "weapon_retarget", "augment_swap", "filigree_swap"):
            run.ctx.weights[op] = 0.0
    return good, bad, primary, rep


def _published_pool(run: _Run) -> list:
    """The engine's published KB builds as figures for the report (finding F3, F6b): each as published (own past lives and tomes,
    legality gate off, ``vector``/``vector_lo``/``scalar``) and conformed to the run (``objectives.conformed_kb_build``, the function the
    audit baseline uses: ``legal.apply_access`` puts the run's past lives and tomes on the build, then ``catalog.conform`` brings its items,
    trees and Alter Dark Gift under the run's content, exactly what a seed goes through), so ``dominated_by_published`` and the DPS floor of
    M4-7c compare like with like at vip and f2p (round 4, N1: ``apply_access`` alone left Terror of Demogorgon gear and premium trees on
    the published side that the run cannot use). ``accessible`` / ``why_not`` come from the catalog's refusals. Tier 1 only, never part
    of the budget."""
    from .. import buildmodel
    ids = list(catalog.kb_ids(run.intent.engine, adequate=True))
    builds, keep = [], []
    for i in ids:
        try:
            builds.append(buildmodel.load(i))
            keep.append(i)
        except Exception:      # noqa: BLE001 - a missing KB file only removes the published figure
            continue
    if not builds:
        return []
    raw = objectives.evaluate_many(builds, run.intent, "screen", access=None, workers=1, memo=run.memo, legal_gate=False)
    env = objectives.kb_envelope(run.intent.engine, scenario=run.intent.scenario)
    long_id = {i[:8]: i for i in (env or {}).get("ids", [])}       # catalog ids are id8, conformed_kb_build reads the KB build file of the full id
    normed_builds, n_changes = [], {}
    for k, (bid, b) in enumerate(zip(keep, builds)):
        try:
            nb, notes = objectives.conformed_kb_build(long_id.get(bid, bid), run.intent, run.access, run.data)
            n_changes[k] = len(notes)
            normed_builds.append(nb)
        except Exception:      # noqa: BLE001 - the as-published figure stays, the normalised one is missing
            normed_builds.append(None)
    ok = [(i, b) for i, b in enumerate(normed_builds) if b is not None]
    normed = dict(zip([i for i, _ in ok], objectives.evaluate_many([b for _, b in ok], run.intent, "screen", access=run.access, workers=1,
                                                                    memo=run.memo, legal_gate=False))) if ok else {}
    refused = {r["id"]: r["reason"] for r in getattr(run, "rejected_seeds", [])}
    rows = []
    for k, (bid, b, r) in enumerate(zip(keep, builds, raw)):
        short = bid[:8]
        row = {"id": short, "name": b.name, "vector": r["vector"], "vector_lo": r["vector_lo"], "scalar": r["scalar"], "scalar_lo": r["scalar_lo"],
               "verdict": r["verdict"]["verdict"], "accessible": short not in refused, "why_not": refused.get(short)}
        n = normed.get(k)
        if n is not None:
            row["norm"] = {"vector": n["vector"], "vector_lo": n["vector_lo"], "scalar": n["scalar"], "scalar_lo": n["scalar_lo"],
                           "verdict": n["verdict"]["verdict"], "basis": "conformed", "conform_notes": n_changes.get(k)}
        rows.append(row)
    rows.sort(key=lambda x: (-(x.get("norm") or x)["scalar"], x["id"]))
    return rows


def _phase_seed(run: _Run) -> None:
    t = time.perf_counter()
    run.log(f"seeds: engine {run.intent.engine}, content {run.intent.content}, past lives {run.intent.past_lives}")
    seeds, illegal, primary, rep = _setup(run)
    mv0 = dict(run.ctx.stats)
    run.st["cold_start"] = bool(rep["cold_start"])
    _preflight_export(run, primary)
    cands, infos = [], []
    cap = run.opt.get("n_seeds")
    for s in seeds + [x for x in illegal if x["source"] in ("user", "reference", "kb", "cold")]:
        repaired = not s.get("legal_ok", True)
        info = {"id": s["id"], "source": s["source"], "gear_source": s.get("gear_source"), "reason": s.get("reason"),
                "migration_notes": len(s.get("migration_log") or []), "searched": False}
        if repaired:
            info["repaired_from_illegal"] = s.get("legal_error")
        if s.get("access_log"):
            info["access_changes"] = summarize_access_log(s["access_log"])      # what conforming to the run's content took from this seed (B2)
        infos.append(info)
        if s["source"] == "related":
            continue
        if cap and len(cands) >= cap:
            info["skipped"] = f"beyond --seeds {cap}"
            continue
        if s["source"] == "cold":
            # cold-start assemblies keep their donor's declarations: bring them under the run's Access (repair does the rest)
            s = dict(s, build=legal.apply_access(s["build"], run.access))
        c = moves.seed_candidate(s, run.ctx)
        if c is None:
            info["rejected"] = "seed_candidate returned None (illegal after repair)"
            continue
        info["searched"], info["fp"] = True, c.fp
        cands.append((s, c))
    alloc = max(1, math.ceil(SPLIT_SEED * run.budget))
    if len(cands) > alloc:
        for s, c in cands[alloc:]:
            next(i for i in infos if i["id"] == s["id"])["searched"] = False
        cands = cands[:alloc]
    run.evaluate([{"cand": c, "parent": None, "ops": [], "root": s["id"]} for s, c in cands], "seed")
    if run.opt.get("published_seeds"):
        pub = _published_scores(run, [s for s, _ in cands])
        for i in infos:
            i["published"] = pub.get(i["id"])
        try:
            run.st["published_pool"] = _published_pool(run)
        except Exception as exc:      # noqa: BLE001 - the comparison table is informational
            run.st["published_pool"] = []
            run.log(f"published pool not available: {type(exc).__name__}: {exc}")
    for i in infos:
        if i.get("fp"):
            e = run.evaluated.get(i["fp"])
            if e:
                i["run"] = {"vector": e["res"]["vector"], "scalar": e["res"]["scalar"], "fscore": e["fs"], "feasible": e["res"]["feasible"],
                            "verdict": e["res"]["verdict"]["verdict"], "violations": e["res"]["violations"], "flags": e["res"]["flags"]}
    run.st["seed_info"] = infos
    run.st["seed_ids"] = [s["id"] for s, _ in cands]
    run.st["seed_cands"] = {s["id"]: c for s, c in cands}
    run.trace()
    run.log(f"seeds evaluated: {len(cands)} searched, {sum(1 for _, c in cands if run.evaluated[c.fp]['res']['feasible'])} feasible, "
            f"{len(seeds) - len(cands)} donors/skipped; cold_start={run.st['cold_start']}")
    run.dg_moves("seed", mv0)
    run.phase_clock("seed", t)
    # no searched seed (for example a role whose seeds all fail the engine lock or repair): there is nothing to search; the run ends
    # with the documented short result instead of crashing in the later phases (finding F01)
    run.st["phase"] = "local" if cands else "final"
    run.checkpoint(force=True)


# --------------------------------------------------------------------------- phase B: late acceptance local search
def _init_local_chains(run: _Run) -> dict:
    """The local-search state: one LAHC chain per engine seed."""
    st = run.st
    chains = []
    for i, sid in enumerate(st["seed_ids"]):
        e = run.evaluated[st["seed_cands"][sid].fp]
        chains.append({"id": i, "seed": sid, "cur": e["cand"].fp, "best": e["fs"], "hist": [e["fs"]] * LAHC_HISTORY, "step": 0,
                       "stall": 0, "kicks": 0, "failed_kicks": 0, "alive": True, "since_kick": None, "pre_kick": None})
    return {"round": 0, "chains": chains, "empty_rounds": 0, "kicks": 0, "accepted": 0, "children": 0}


def _kick_job(run: _Run, c: dict, cur: dict, rng) -> dict | None:
    """A plateau-rescue child for chain ``c`` (transplant or class shift). When neither operator gives a new legal child the failed kick is
    recorded on the chain (which may die) and None is returned."""
    child, ops = None, ["kick"]
    for name in (("transplant", "class_shift") if (c["kicks"] % 2 == 0) else ("class_shift", "transplant")):
        out = moves.OPERATORS[name](cur["cand"], rng, run.ctx)
        if out is not None and out.fp not in run.evaluated and _gear_ok_child(run, cur["cand"], out):
            child, ops = out, ["kick:" + name]
            break
    if child is None:
        c["kicks"] += 1
        c["failed_kicks"] += 1
        c["stall"] = 0
        c["alive"] = c["failed_kicks"] < MAX_FAILED_KICKS
        return None
    return {"chain": c, "cand": child, "ops": ops, "parent": cur["cand"].fp, "root": cur["root"], "kick": True}


def _local_round_jobs(run: _Run, ls: dict, alive: list, end: int) -> list:
    """The children of one local-search round, split over the live chains (LOCAL_BATCH in all, never a function of the workers)."""
    base, extra = divmod(LOCAL_BATCH, len(alive))          # independent of run.workers: D24 (finding F02); LOCAL_BATCH in all (loop 91)
    jobs, idx = [], 0
    room = end - run.evals
    for ci, c in enumerate(alive):
        cur = run.evaluated[c["cur"]]
        kick = c["stall"] >= STALL_STEPS
        per = max(1, base + (1 if ci < extra else 0))
        for j in range(per):
            if len(jobs) >= room:
                break
            rng = random.Random(f"{run.intent.rng_seed}:local:{ls['round']}:{idx}")
            idx += 1
            if kick and j == 0:
                job = _kick_job(run, c, cur, rng)
                if job is not None:
                    jobs.append(job)
                    break           # the kick replaces the chain's current build: a sibling of the old one would overwrite it (loop 91)
                continue
            made = _make_child(run, cur, rng, phase="local")
            if made is None:
                continue
            child, ops = made
            if any(x["cand"].fp == child.fp for x in jobs):
                run.dg("local", "child_dup_in_batch")
                continue
            jobs.append({"chain": c, "cand": child, "ops": ops, "parent": cur["cand"].fp, "root": cur["root"], "kick": False})
    return jobs


def _apply_local_result(run: _Run, ls: dict, job: dict, e: dict) -> None:
    """Fold one evaluated child into its chain: LAHC acceptance, history, stall and kick bookkeeping."""
    c = job["chain"]
    cur = run.evaluated[c["cur"]]
    ls["children"] += 1
    improved = e["fs"] > cur["fs"] + 1e-12
    run.credit([o for o in job["ops"] if not o.startswith("kick")], improved)
    if job["kick"]:
        c["kicks"] += 1
        ls["kicks"] += 1
        c["pre_kick"], c["since_kick"] = c["best"], e["fs"]
        c["cur"], c["hist"], c["stall"] = e["cand"].fp, [e["fs"]] * LAHC_HISTORY, 0
        return
    slot = c["step"] % LAHC_HISTORY
    if e["fs"] >= cur["fs"] or e["fs"] >= c["hist"][slot]:
        c["cur"] = e["cand"].fp
        ls["accepted"] += 1
    c["hist"][slot] = run.evaluated[c["cur"]]["fs"]
    c["step"] += 1
    if c["since_kick"] is not None:
        c["since_kick"] = max(c["since_kick"], e["fs"])
    if e["fs"] > c["best"] + 1e-9:
        c["best"], c["stall"] = e["fs"], 0
        c["failed_kicks"] = 0 if c["since_kick"] is not None else c["failed_kicks"]
    else:
        c["stall"] += 1
        if c["since_kick"] is not None and c["stall"] >= STALL_STEPS and c["since_kick"] <= (c["pre_kick"] or 0.0) + 1e-9:
            c["failed_kicks"] += 1
            c["stall"] = 0
            if c["failed_kicks"] >= MAX_FAILED_KICKS:
                c["alive"] = False


def _phase_local(run: _Run) -> None:
    t = time.perf_counter()
    mv0 = dict(run.ctx.stats)
    end = round((SPLIT_SEED + SPLIT_LOCAL) * run.budget)
    st = run.st
    if st["ls"] is None:
        st["ls"] = _init_local_chains(run)
    ls = st["ls"]
    while run.evals < end:
        alive = [c for c in ls["chains"] if c["alive"]]
        if not alive or ls["empty_rounds"] >= 5:
            break
        jobs = _local_round_jobs(run, ls, alive, end)
        if not jobs:
            ls["empty_rounds"] += 1
            ls["round"] += 1
            continue
        ls["empty_rounds"] = 0
        entries = run.evaluate(jobs, "local", ls["round"])
        for job, e in zip(jobs, entries):
            _apply_local_result(run, ls, job, e)
        ls["round"] += 1
        run.trace()
        b = run.best_feasible()
        run.log(f"local round {ls['round']}: evals {run.evals}/{end}, best W {b['fs']:+.4f}" if b else f"local round {ls['round']}: evals {run.evals}/{end}, no feasible")
        run.checkpoint()
    run.dg_moves("local", mv0)
    run.phase_clock("local", t)
    run.st["phase"] = "nsga"
    run.checkpoint(force=True)


# --------------------------------------------------------------------------- phase C: NSGA-II
def _phase_nsga(run: _Run) -> None:
    t = time.perf_counter()
    mv0 = dict(run.ctx.stats)
    end = round((SPLIT_SEED + SPLIT_LOCAL + SPLIT_NSGA) * run.budget)
    st = run.st
    stats = collections.Counter(st["counters"])
    pop_size = max(8, min(NSGA_POP, (end - run.evals) // 3 if end > run.evals else 8))
    if st["ns"] is None:
        pop = select_survivors(list(run.evaluated.values()), pop_size, "lo", stats=stats)
        st["ns"] = {"gen": 0, "pop": [e["cand"].fp for e in pop], "hv": [], "stall": 0, "empty": 0, "pop_size": pop_size, "stopped": None}
    ns = st["ns"]
    pop_size = ns["pop_size"]
    while run.evals < end:
        if not ns["pop"]:
            ns["stopped"] = "empty population"
            break
        if ns["empty"] >= 3:
            ns["stopped"] = "no new children"
            break
        gen = ns["gen"]
        mode = "lo" if (gen + 1) % RESCORE_EVERY == 0 else "mid"
        pop = [run.evaluated[fp] for fp in ns["pop"]]
        _fronts, info = rank_and_crowd(pop, mode)
        lam = min(pop_size, end - run.evals)
        jobs = []
        for i in range(lam):
            rng = random.Random(f"{run.intent.rng_seed}:nsga:{gen}:{i}")

            def pick(rng=rng, pop=pop, info=info):
                a = pop[int(rng.random() * len(pop)) % len(pop)]
                b = pop[int(rng.random() * len(pop)) % len(pop)]
                ka, kb = (info[a["cand"].fp][0], -info[a["cand"].fp][1], a["cand"].fp), (info[b["cand"].fp][0], -info[b["cand"].fp][1], b["cand"].fp)
                return a if ka <= kb else b
            parent = pick()
            made = _make_child(run, parent, rng, pool=pop, allow_cross=True, phase="nsga")
            if made is None:
                continue
            child, ops = made
            if any(j["cand"].fp == child.fp for j in jobs):
                run.dg("nsga", "child_dup_in_batch")
                continue
            jobs.append({"cand": child, "ops": ops, "parent": parent["cand"].fp, "root": parent["root"], "pscore": parent["fs"]})
        if not jobs:
            ns["empty"] += 1
            ns["gen"] += 1
            continue
        ns["empty"] = 0
        entries = run.evaluate(jobs, "nsga", gen)
        for job, e in zip(jobs, entries):
            run.credit([o for o in job["ops"] if o not in moves.CROSSOVER_KINDS], e["fs"] > job["pscore"] + 1e-12)
            if job["ops"] and job["ops"][0] in moves.CROSSOVER_KINDS:
                st["ops"].setdefault(job["ops"][0], [0, 0, 0])
                o = st["ops"][job["ops"][0]]
                o[0] += 1
                o[1] += int(e["fs"] > job["pscore"] + 1e-12)
        merged = pop + entries
        new_pop = select_survivors(merged, pop_size, mode, stats=stats)
        ns["pop"] = [e["cand"].fp for e in new_pop]
        feas = [_vec(e["res"], "lo") for e in new_pop if e["res"]["feasible"]]
        hv = hypervolume(hv_points(new_pop, "lo"))
        prev = ns["hv"][-1] if ns["hv"] else 0.0
        ns["hv"].append(hv)
        gain = (hv - prev) / prev if prev > 0 else (1.0 if hv > 0 else 0.0)
        ns["stall"] = ns["stall"] + 1 if gain < HV_MIN_GAIN else 0
        ns["gen"] += 1
        run.trace()
        b = run.best_feasible()
        run.log(f"nsga gen {gen}: evals {run.evals}/{end}, pop {len(new_pop)}, feasible {len(feas)}, hv {hv:.4f} ({gain:+.2%}), "
                f"best W {b['fs']:+.4f}" if b else f"nsga gen {gen}: no feasible")
        st["counters"] = dict(stats)
        run.checkpoint()
        if ns["stall"] >= HV_PATIENCE:
            ns["stopped"] = f"hypervolume stalled for {HV_PATIENCE} generations"
            break
    if ns["stopped"] is None:
        ns["stopped"] = "budget"
    st["counters"] = dict(stats)
    run.dg_moves("nsga", mv0)
    run.phase_clock("nsga", t)
    run.st["phase"] = "polish"
    run.checkpoint(force=True)


def _gear_variants(run: _Run, cand, slot: str, limit: int) -> list:
    """Legal one-slot gear variants of ``cand`` from the engine's KB pool (augments re-fitted), at most ``limit``."""
    ctx = run.ctx
    plan = cand.gear
    if slot == "Weapon2" and plan.entry("Weapon1") and moves._two_handed(ctx, plan.entry("Weapon1").item):
        return []
    cur = plan.entry(slot)
    rows = [r for r in catalog.gear_pool(ctx.engine, slot, ctx.intent)
            if (cur is None or r["item"] != cur.item) and r["item"] not in moves._worn(plan) and int(r.get("min_level") or 0) <= 36]
    out = []
    for row in rows[:limit]:
        texts = [a for a, _f in sorted(row["augments"].items(), key=lambda kv: (-kv[1], kv[0]))] + list(cur.augments if cur else ())
        augs = moves._fit_augments(ctx, row["item"], texts)
        new = moves._put_item(plan, slot, row["item"], augs, ctx)
        origin = f"template:kit-{ctx.engine}" if row["source"] == "kit" else moves._kb_origin(ctx, row.get("ids") or [], "gear_polish")
        rec = moves._rec("gear", slot, origin, "polish:gear", moves._parent_ids(cand), item=row["item"], was=cur.item if cur else None,
                         source=row["source"])
        child = moves._commit(cand, cand.build, new, [rec], ctx, "gear_swap")
        if child is not None:
            out.append(moves._finalize(child))
    return out


def _graft_polished(run: _Run, target, source, slots: set):
    """``target`` (a candidate) wearing the items ``source`` (a polished candidate) chose in ``slots``, or ``None`` when nothing changes or the
    result is not legal. The gear pass is a property of the engine's item pool, not of one character, so what it found for the best build is
    offered to every other character at the price of one evaluation each (round 4)."""
    ctx = run.ctx
    got = moves._graft_gear(target, random.Random(0), ctx, "polish:graft", source.gear, lambda s_: f"seed:{run.intent.engine}-polish", slots=set(slots))
    if got is None:
        return None
    new, recs = got
    child = moves._commit(target, target.build, new, recs, ctx, "gear_swap")
    return moves._finalize(child) if child is not None else None


def _phase_polish(run: _Run) -> None:
    from .. import gear as gearmod
    t = time.perf_counter()
    mv0 = dict(run.ctx.stats)
    st = run.st
    if st["polish"] is None:
        st["polish"] = {"members": 0, "slots": 0, "improved": 0, "evals": 0, "skipped": None, "grafted": 0, "graft_improved": 0, "graft_evals": 0}
    pol = st["polish"]
    if not run.intent.gear_search:
        pol["skipped"] = "gear_search=False"
    else:
        end = run.budget
        room = end - run.evals
        slots = list(gearmod.PROFILE_SLOTS)
        k_chars = CHARACTERS_PER_PICK * run.intent.n_proposals
        reserve = min(max(0, k_chars - 1), room // 4)          # evaluations kept for the other characters (one each)
        members = pick_finalists(list(run.evaluated.values()), TIER2_MAX)
        members.sort(key=lambda e: (-e["res"]["scalar_lo"], e["cand"].fp))
        if room < len(slots):
            pol["skipped"] = f"only {room} evaluations left"
        else:
            lead_end = end - reserve
            n_members = max(1, min(len(members), (room - reserve) // (len(slots) * 3)))
            per_slot = max(3, min(12, (room - reserve) // max(1, n_members * len(slots))))
            polished = []                                       # (start entry, final entry, slots the pass changed)
            for e in members[:n_members]:
                cur = e
                pol["members"] += 1
                changed = set()
                for slot in slots:
                    if run.evals >= lead_end:
                        break
                    variants = _gear_variants(run, cur["cand"], slot, per_slot)
                    variants = [v for v in variants if v.fp not in run.evaluated][:max(0, lead_end - run.evals)]
                    if not variants:
                        continue
                    pol["slots"] += 1
                    before = run.evals
                    entries = run.evaluate([{"cand": v, "parent": cur["cand"].fp, "ops": ["polish"], "root": cur["root"]} for v in variants], "polish")
                    pol["evals"] += run.evals - before
                    best = max(entries, key=lambda x: (x["fs"], x["cand"].fp))
                    if best["fs"] > cur["fs"] + 1e-9:
                        cur = best
                        changed.add(slot)
                        pol["improved"] += 1
                polished.append((e, cur, changed))
                run.log(f"polish member {pol['members']}/{n_members}: W {e['fs']:+.4f} -> {cur['fs']:+.4f}")
            # the items the pass found go to the other characters of the archive too: without this the one polished build, a few percent
            # above every other character, dominates them all at tier 1 and the selection has only variants of it to choose from
            src = max((x for x in polished if x[2]), key=lambda x: (x[1]["fs"] - x[0]["fs"], x[1]["cand"].fp), default=None)
            if src is not None and k_chars > 1 and run.evals < end:
                feas = [x for x in run.evaluated.values() if x["res"]["feasible"]]
                reps = character_reps(feas, k_chars, kept=[x[1] for x in polished])
                jobs = []
                for r_ in reps:
                    if run.evals + len(jobs) >= end:
                        break
                    child = _graft_polished(run, r_["cand"], src[1]["cand"], src[2])
                    if child is not None and child.fp not in run.evaluated and all(j["cand"].fp != child.fp for j in jobs):
                        jobs.append({"cand": child, "parent": r_["cand"].fp, "ops": ["polish:graft"], "root": r_["root"]})
                if jobs:
                    before = run.evals
                    out = run.evaluate(jobs, "polish")
                    pol["graft_evals"] += run.evals - before
                    pol["grafted"] += len(out)
                    pol["graft_improved"] += sum(1 for j, x in zip(jobs, out) if x["fs"] > run.evaluated[j["parent"]]["fs"] + 1e-9)
                run.log(f"polish graft: {len(jobs)} character(s), {pol['graft_improved']} improved")
            run.trace()
    run.dg_moves("polish", mv0)
    run.phase_clock("polish", t)
    run.st["phase"] = "final"
    run.checkpoint(force=True)


# --------------------------------------------------------------------------- tier 2, selection, gates
def _tier2(run: _Run, entries: list, *, ablation: bool = False) -> list:
    results = objectives.evaluate_many([e["cand"].build for e in entries], run.intent, "full", access=run.access, workers=run.workers,
                                       memo=run.memo, sweeps=run.opt["sweeps"], ablation=ablation)
    run.counters["tier2_calls"] += len(entries)
    return results
