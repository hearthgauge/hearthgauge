"""Structural distance, ``check_candidate``, the quarantine ablation of improvised components (``ablation_variant``, ``ablate``) and the
measurement CLI (``measure``, ``main``). Depends on ``search``, ``seeds`` and ``commit``."""
from __future__ import annotations

import collections
import dataclasses
import random
import time

from .. import catalog, legal, objectives

from .constants import ABLATION_MIN, CROSSOVER_KINDS, MoveError
from .core import (
    Prov, Candidate, _judged, make_context, _feat_entry, _sorted_feats, _tree_group, _tree_entries, _drop_tree,
    _tree_ap, _wishes, _rebuild, improvised_components,
)
from .gate import _gear_ok, _is_legal, _intent_violation, _fit_augments, _put_item
from .repair_feats import _fill_empty_slots
from .commit import _apply_fill, _edit_size
from .seeds import seed_candidate
from .search import OPERATORS, crossover, mutate

def _features(x) -> set:
    b = x.build if isinstance(x, Candidate) else x
    f = {("race", b.race), ("split", tuple(sorted((b.class_levels or {}).items())))}
    f |= {("cls", c) for c in (b.class_levels or {})}
    for group, tag in ((b.enhancements, "tree"), (b.destinies, "dest")):
        ap = collections.Counter()
        for e in group or []:
            ap[e.get("tree")] += int(e.get("ap") or 0)
        f |= {(tag, t) for t, v in ap.items() if v >= 6}               # [D] a tree counts as chosen from 6 AP, same as catalog, 2026-11-06
    return f


def structural_distance(a, b) -> float:
    """Jaccard distance on (race, class split signature and classes, trees with >= 6 AP, destinies with >= 6 DP)."""
    fa, fb = _features(a), _features(b)
    u = fa | fb
    return 1.0 - len(fa & fb) / len(u) if u else 0.0


def check_candidate(cand: Candidate, ctx) -> bool:
    """Fresh strict legality of a candidate (build and gear), independent of any cache of the moves."""
    rep = legal.check(_judged(cand.build), ctx.data, ctx.access, detail="full")
    if not rep["ok"] or cand.build.gear_text != cand.gear.text():
        return False
    if _intent_violation(cand.build, ctx):                      # must_classes / fixed alignment hold on every exported candidate (F13)
        return False
    return _gear_ok(cand.gear, cand.build, ctx)


def _drop_items(build, tree: str, internals, ctx):
    g = _tree_group(ctx, tree)
    gone = set(internals)
    for inn in list(gone):
        gone |= {i for t, i in legal.dependents(tree, inn, ctx.data) if t == tree}
    return dataclasses.replace(build, **{g: [e for e in getattr(build, g) if not (e.get("tree") == tree and e.get("internal") in gone)]})


def _revert_feat(b, d: dict, subj: str, ctx):
    """Revert an improvised feat: back to the feat it replaced (``seed``), else to the best legal filler of its slot (``removal``).
    Returns ``(build, how)``, or ``None`` when the feat is not in the build."""
    vs = "removal"
    name, _, lv = subj.rpartition("@")
    entries = [f for f in b.feats if not (f["name"] == name and int(f["level"]) == int(lv))]
    if len(entries) == len(b.feats):
        return None
    old = d.get("replaced") or d.get("was")
    if old and old in ctx.data.feats:
        slot = next((f.get("slot") for f in b.feats if f["name"] == name and int(f["level"]) == int(lv)), None)
        entries.append(_feat_entry(b, int(lv), old, slot))
        vs = "seed"
    nb = dataclasses.replace(b, feats=_sorted_feats(entries))
    if vs == "removal":
        # round 3 (B5 residual: handwraps 01-peak delivered with an empty Standard slot at 18): a feat that came from filling a slot goes
        # back to the best legal filler of that slot, never to an empty slot (the variant is what the run may deliver)
        filled = dataclasses.replace(nb, feats=_sorted_feats(_fill_empty_slots(nb, list(nb.feats), ctx, [], avoid={name})))
        if ctx.check(filled)["ok"]:
            nb = filled
    return nb, vs


def _revert_tree(b, d: dict, subj: str, ctx):
    """Revert an improvised tree or destiny record: the previous selection, the added elements removed, or an installed template tree
    removed. Returns ``(build, how)``, or ``None`` when the record does not say how."""
    vs = "removal"
    added = d.get("added") or []
    if d.get("was") and d.get("now"):                       # selection_swap: put the previous selection back
        entries = [dict(e, selection=d["was"]) if (e.get("item") == d.get("item") and e.get("selection") == d["now"]) else e
                   for e in _tree_entries(b, subj, ctx)]
        nb, _res = _rebuild(b, subj, _wishes(entries, subj, ctx), ctx, budget=_tree_ap(_tree_entries(b, subj, ctx)))
        vs = "seed"
    elif added:
        nb = _drop_items(b, subj, added, ctx)
    elif d.get("replaced") is not None and "ap" in d:        # an installed template tree: remove it
        nb = _drop_tree(b, subj, ctx)
    else:
        return None
    return nb, vs


def _revert_gear(plan, d: dict, subj: str, ctx):
    """Revert an improvised gear slot: the item it replaced (``seed``) or an empty slot (``removal``). ``None`` when the slot is empty."""
    cur = plan.entry(subj)
    if cur is None:
        return None
    was = d.get("was")
    if was and was in ctx.data.items:
        return _put_item(plan, subj, was, _fit_augments(ctx, was, list(cur.augments)), ctx), "seed"
    return plan.replace_slot(subj, None), "removal"


def _revert_stats(b, d: dict):
    """Revert a stat move (a point or an ability raise). Returns ``(build, "seed")``, or ``None`` when the record does not say which."""
    base, ups = dict(b.base_stats or {}), {int(k): v for k, v in (b.ability_level_ups or {}).items()}
    if "point" in d and "from" in d:
        for a, v in d["from"].items():                      # undo the move's whole delta (the freed points were spent on several abilities);
            base[a] = base.get(a, v) + v - d["to"][a]       # a later stat move on the same build stays, and a lone move gives the parent back
    elif "point" in d:
        a, c = d["point"]
        base[a] += 1
        base[c] -= 1
    elif "raise" in d:
        lv, old, _new = d["raise"]
        ups[int(lv)] = old
    else:
        return None
    return dataclasses.replace(b, base_stats=base, ability_level_ups=dict(sorted(ups.items()))), "seed"


def _revert_filigrees(plan, d: dict):
    """Revert a filigree swap: the previous filigree back in place of the new one. ``None`` when the record has no previous one."""
    was = d.get("was")
    if not was:
        return None
    return dataclasses.replace(plan, filigrees=tuple(was if f == d.get("now") else f for f in plan.filigrees),
                               artifact_filigrees=tuple(was if f == d.get("now") else f for f in plan.artifact_filigrees)), "seed"


def ablation_variant(cand: Candidate, prov: Prov, ctx) -> tuple[Candidate | None, str]:
    """The candidate with one improvised component reverted: to the value it replaced (``seed``) when the record knows it,
    else removed (``removal``). Returns ``(variant | None, "seed" | "removal" | "")``; ``None`` when the variant is not legal or
    the component cannot be reverted (race, class split). The variant carries the parent's provenance."""
    b, plan, d = cand.build, cand.gear, prov.detail
    comp, subj = prov.component, prov.subject
    nb, np_, vs = b, plan, "removal"
    if comp == "feat":
        got = _revert_feat(b, d, subj, ctx)
        if got is None:
            return None, ""
        nb, vs = got
    elif comp in ("tree", "destiny"):
        got = _revert_tree(b, d, subj, ctx)
        if got is None:
            return None, ""
        nb, vs = got
    elif comp == "gear":
        got = _revert_gear(plan, d, subj, ctx)
        if got is None:
            return None, ""
        np_, vs = got
    elif comp == "stats":
        got = _revert_stats(b, d)
        if got is None:
            return None, ""
        nb, vs = got
    elif comp == "filigrees":
        got = _revert_filigrees(plan, d)
        if got is None:
            return None, ""
        np_, vs = got
    else:
        return None, ""
    if nb.gear_text != np_.text():
        nb = dataclasses.replace(nb, gear_text=np_.text())
    var = Candidate(nb, np_, cand.prov, objectives.fingerprint(nb))
    if var.fp == cand.fp or not _is_legal(nb, np_, ctx):
        return None, ""
    var, _flog, _rows = _apply_fill(var, ctx)                 # B6: a reverted tree element frees points; the variant a run may deliver spends them
    if var.fp == cand.fp:
        return None, ""
    return var, vs


def ablate(cand: Candidate, ctx, score=None) -> list[dict]:
    """Design 7.2 quarantine. For every improvised component, evaluate the candidate without it and store
    ``dF = W(candidate) - W(variant)``; ``kept`` is ``dF >= ABLATION_MIN`` ("novelty must pay"). ``score(build) -> float`` defaults
    to the tier-1 scalar of ``objectives.evaluate`` for the context's intent. Rows: ``{"component","subject","origin","dF","vs",
    "kept","variant"}``; ``dF`` is ``None`` (``kept`` True) when the component cannot be reverted legally."""
    if score is None:
        score = lambda build: objectives.evaluate(build, ctx.intent, access=ctx.access)["scalar"]
    base = None
    rows = []
    for p in improvised_components(cand):
        var, vs = ablation_variant(cand, p, ctx)
        row = {"component": p.component, "subject": p.subject, "origin": p.origin, "dF": None, "vs": vs or None, "kept": True, "variant": None}
        if var is not None:
            if base is None:
                base = score(cand.build)
            row["dF"] = float(base - score(var.build))
            row["kept"] = row["dF"] >= ABLATION_MIN
            row["variant"] = var
        rows.append(row)
    return rows


def _percentile(xs, p):
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))]


def measure(engine: str, n_moves: int = 1000, seed: int = 1, content: str = "premium", *, p_cross: float = 0.2,
            pool_cap: int = 40, scored_seeds: bool = True) -> dict:
    """Run ``n_moves`` random moves (a mutation of 1..3 operators, or a crossover with probability ``p_cross``) on the seeds of an
    engine and report acceptance, rejection, time per move and diversity. Deterministic for a given ``seed`` (times excepted).

    Classification of one move: ``accepted_direct`` (legal child, no repair step touched it), ``accepted_after_repair`` (legal
    child with at least one repair record), ``rejected`` (no legal child: preconditions failed, no-op, duplicate-name purchase, frozen
    gene, or illegal after repair). The parent pool starts with the engine's seeds and takes accepted children (cap ``pool_cap``).
    ``scored_seeds=False`` fills the seeds by KB weight (no objective evaluation: a test of the moves, not of the seed fill)."""
    intent = objectives.Intent(engine=engine, content=content)
    rep = catalog.seed_report(intent, cold=False)
    parents = [s for s in rep["seeds"] if s["source"] in ("user", "reference", "kb", "cold")]
    if not parents:
        raise MoveError(f"no engine seed for {engine!r} at content {content!r}. Fix: pick an engine with KB seeds (melee-swf, caster, ...).")
    access = legal.access_from_intent(intent, parents[0]["build"])
    ctx = make_context(intent, access, rep["seeds"])
    if not scored_seeds:
        ctx.fill_score = lambda b: 0.0
    try:
        pool = [c for c in (seed_candidate(s, ctx) for s in parents) if c is not None]
    finally:
        ctx.fill_score = None
    n_seeds = len(pool)
    rng = random.Random(f"{seed}:{engine}:measure")
    kinds = collections.Counter()
    times, t_acc, t_rej = [], [], []
    fps, sigs = [], set()
    dist_parent, edit = [], []
    children = []
    illegal = 0
    for _ in range(n_moves):
        parent = pool[rng.randrange(len(pool))]
        is_x = len(pool) > 1 and rng.random() < p_cross
        t0 = time.perf_counter()
        if is_x:
            other = pool[rng.randrange(len(pool))]
            child = crossover(parent, other, rng, ctx)
        else:
            child = mutate(parent, rng, ctx)
        dt = time.perf_counter() - t0
        times.append(dt)
        if child is None:
            kinds["rejected"] += 1
            t_rej.append(dt)
            continue
        if not check_candidate(child, ctx):
            illegal += 1
        repaired = any(p.op == "repair" and p not in parent.prov for p in child.prov)
        kinds["accepted_after_repair" if repaired else "accepted_direct"] += 1
        t_acc.append(dt)
        fps.append(child.fp)
        sigs.add(tuple(sorted(_features(child))))
        dist_parent.append(structural_distance(parent, child))
        edit.append(_edit_size(parent, child))
        children.append(child)
        pool.append(child)
        if len(pool) > pool_cap:
            pool.pop(n_seeds + rng.randrange(len(pool) - n_seeds))
    pair = []
    for i in range(min(200, len(children) * 2)):
        if len(children) < 2:
            break
        a, b = children[rng.randrange(len(children))], children[rng.randrange(len(children))]
        pair.append(structural_distance(a, b))
    n_acc = kinds["accepted_direct"] + kinds["accepted_after_repair"]
    st = ctx.stats
    per_op = {}
    for n in sorted(set(OPERATORS) | set(CROSSOVER_KINDS)):
        tried = st.get("try:" + n, 0)
        if not tried:
            continue
        committed = st.get("commit:" + n, 0)
        per_op[n] = {"tried": tried, "no_precondition": tried - committed, "committed": committed, "ok": st.get("ok:" + n, 0),
                     "noop": st.get("noop:" + n, 0), "dup_name": st.get("dup_name:" + n, 0), "rejected_illegal": st.get("rejected:" + n, 0),
                     "frozen": sum(v for k, v in st.items() if k.startswith(f"frozen:{n}:")),
                     "edit_mean": round(st.get("edit:" + n, 0) / max(1, st.get("ok:" + n, 0)), 2),
                     "ms_mean": round(1000 * ctx.timing.get(n, 0.0) / tried, 2)}
    return {
        "engine": engine, "content": content, "seed": seed, "moves": n_moves, "seeds": n_seeds,
        "accepted_direct": kinds["accepted_direct"], "accepted_after_repair": kinds["accepted_after_repair"],
        "accepted_share": n_acc / n_moves, "after_repair_share_of_accepted": kinds["accepted_after_repair"] / max(1, n_acc),
        "rejected": kinds["rejected"], "rejected_share": kinds["rejected"] / n_moves, "illegal_children": illegal,
        "illegal_after_repair": st.get("illegal_after_repair", 0), "repair_calls": st.get("repair_calls", 0),
        "ms_per_move_mean": 1000 * sum(times) / len(times), "ms_per_move_median": 1000 * _percentile(times, 0.5),
        "ms_per_move_p90": 1000 * _percentile(times, 0.9),
        "ms_accepted_mean": 1000 * sum(t_acc) / max(1, len(t_acc)), "ms_rejected_mean": 1000 * sum(t_rej) / max(1, len(t_rej)),
        "diversity": {"unique_fingerprints": len(set(fps)), "unique_share": len(set(fps)) / max(1, n_acc),
                      "unique_structures": len(sigs), "mean_distance_to_parent": sum(dist_parent) / max(1, len(dist_parent)),
                      "mean_pairwise_distance": sum(pair) / max(1, len(pair)), "mean_edit_size": sum(edit) / max(1, len(edit)),
                      "median_edit_size": _percentile(edit, 0.5), "p90_edit_size": _percentile(edit, 0.9)},
        "per_operator": per_op,
        "gear_tolerated": sorted(f"{c}:{s}" for c, s in ctx.gear_tolerated),
    }


def _print_measure(rows: list) -> None:
    print("engine        moves  ok-direct  ok-repaired  rejected  ms/move(mean/med/p90)  unique-fp  d(parent)  d(pairs)  edit(mean)")
    for r in rows:
        d = r["diversity"]
        print(f"{r['engine']:12s} {r['moves']:6d} {r['accepted_direct']:9d} {r['accepted_after_repair']:12d} {r['rejected']:9d}  "
              f"{r['ms_per_move_mean']:6.1f}/{r['ms_per_move_median']:5.1f}/{r['ms_per_move_p90']:6.1f}   "
              f"{d['unique_share']:8.3f}  {d['mean_distance_to_parent']:8.3f}  {d['mean_pairwise_distance']:7.3f}  {d['mean_edit_size']:8.2f}")
    for r in rows:
        print(f"\n{r['engine']}: per operator application (tried / no precondition / committed / ok / noop / dup-name / illegal after repair / frozen / mean edit size / ms)")
        for n, o in r["per_operator"].items():
            print(f"  {n:16s} {o['tried']:5d} {o['no_precondition']:5d} {o['committed']:5d} {o['ok']:5d} {o['noop']:4d} {o['dup_name']:4d} "
                  f"{o['rejected_illegal']:4d} {o['frozen']:4d} {o['edit_mean']:6.2f} {o['ms_mean']:7.2f}")


def main(argv=None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(prog="python -m ddoengine.moves", description="Measure the move operators of the build generator.")
    ap.add_argument("--measure", action="store_true", help="run the acceptance / time / diversity measurement")
    ap.add_argument("--engines", default="melee-swf,melee-twf,melee-thf,caster,melee-snb")
    ap.add_argument("--moves", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--content", default="premium")
    ap.add_argument("--json", default=None, help="write the full report as JSON")
    args = ap.parse_args(argv)
    if not args.measure:
        ap.print_help()
        return 2
    rows = [measure(e, args.moves, args.seed, args.content) for e in args.engines.split(",")]
    _print_measure(rows)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, indent=1, sort_keys=True)
    return 0
