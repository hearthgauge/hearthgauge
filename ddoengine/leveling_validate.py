"""Validation harness V1..V13 of the solo-leveling QoL metric (work item W-E; design ``src#maint-leveling-qol`` section 4, acceptance LQ-10/11/16).

Report-only, trust rung T0. Everything that decides a verdict is a constant below, pinned in ``validation/leveling-pins.json`` by a drift test
(``tests/engine/test_leveling_validate.py``): the thresholds are frozen BEFORE the first run (``--freeze``), and no parameter of the metric is
ever tuned to make a test pass. Each test returns a record ``{id, name, verdict, value, threshold, chance_pass, ev, notes}`` with verdict one of
``pass | fail | underpowered | report-only | not-run | partial``. The chance-pass probability is the probability that the test passes on random
labels (exact enumeration when the space is small, else a seeded Monte Carlo).

Usage (from the repo root, ``PYTHONIOENCODING=utf-8 PYTHONPATH=.``)::

    python3 -m ddoengine.leveling_validate --freeze              # write validation/leveling-pins.json (once, before the first run)
    python3 -m ddoengine.leveling_validate --run [--only V1,V7] [--workers 8] [--write]
    python3 -m ddoengine.leveling_validate --report              # write src#maint-leveling-qol-validation from the stored results

Cross-module imports are lazy (parallel waves); stdlib only.
"""
from __future__ import annotations

import collections
import dataclasses
import itertools
import json
import math
import os
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINS_PATH = ROOT / "data" / "validation" / "leveling-pins.json"
RESULTS_PATH = ROOT / "data" / "validation" / "leveling-results.json"
REPORT_PATH = ROOT / "research" / "leveling-qol-validation.md"
LABELS_PATH = ROOT / "research" / "leveling-qol" / "labels.json"
MAETRIM_PATHS = (ROOT / "data" / "ddobuilder" / "Output" / "Example Builds" / "Maetrim_EndGameHandwrapsMonk.DDOBuild",
                 ROOT / "tests" / "engine" / "fixtures" / "ddo-builds" / "Maetrim_EndGameHandwrapsMonk.DDOBuild")
HARNESS_VERSION = 1

# --------------------------------------------------------------------------- pre-registered constants (pinned)
# Each carries its evidence letter and source, as in the M4 rule. They are frozen before the first run.
V1_MIN_PAIRS = 40            # [D] design 4 V1: gated only with at least 40 positive-negative pairs, 2026-11-07
V1_AUC = 0.75                # [D] design 4 V1, 2026-11-07
V1_BOOT_LOW = 0.5            # [D] design 4 V1: the lower end of an 80 % bootstrap interval must exceed 0.5, 2026-11-07
V1_BOOT_N = 2000             # [D] bootstrap resamples (seeded), 2026-11-13
V1_ALPHA = 0.05              # [D] design 4 V1: permutation p below 0.05, 2026-11-07
V1_LEVELS_CAP = 20           # [D] design 4 V1: levels 1..min(band_hi, 20), never the cap levels, 2026-11-07
V1_EXCLUDED_NEGATIVE = {"d57de54f": "invalidated by U81.4 (the label says 'DEAD Build! Do Not Attempt!' after Endless Fusilade was removed)"}   # [C] labels.md 4.3
V2_EXPECTED = {"b02b4037": (8,), "30ecc4b7": (9,), "8baa3f7d": (8,), "76fadfab": (8,), "bd066aac": (8,), "73888665": (8, 9), "d57de54f": (14,), "5004e5a4": (16,)}   # [E] labels.md 4.2: Magical Ambush is an ATr class level 8 auto-feat (ArcaneTrickster.class.xml)
V4_RANKS = (("9703e974", 1), ("b731f19d", 2), ("92d32ceb", 3), ("8d34b55b", 4), ("b817d32e", 5), ("99a0e87a", 6))   # [D] labels.md 4.4: author's OVERALL POWER rank, community-author-43 2026-10-13
V4_LEVELS = (1, 6)           # [D] design 4 V4: Comfort mean over levels 1-6, 2026-11-07
V5_FEAT_MIN = 33 / 35        # [D] design 4 V5 (a): feat multiset equal on at least 33 of the 35 snapshots, 2026-11-07
V6_TOLERANCE = 1             # [D] design 4 V6: within +-1 level of the community level, 2026-11-07
V6_MIN_OK = 8                # [D] design 4 V6 / LQ-6: at least 8 of 10, 2026-11-07
V7_PER_ENGINE = 100          # [D] design 4 V7: 100 random legal builds per engine, 2026-11-07
V7_MIN_BEAT = 0.80           # [D] design 4 V7 / LQ-11: the median Leveling-tagged KB build beats at least 80 % of the random builds, 2026-11-07
V7_STEPS = 50                # [D] moves.random_legal default number of operator draws, 2026-11-13
V7_LEVELS = (1, 20)          # [D] design 4 V7: Comfort mean over levels 1-20, 2026-11-07
V8_ITEMS = ("1a4666eb", "769585b7", "f1f30586", "ad21f5b4", "b6c41198")   # [C] labels.md 4.1, all pre-U81.4
V8_MIN_ABOVE = 4             # [D] design 4 V8: at least 4 of 5 above the pool median plus one MAD, 2026-11-07
V8_LEVELS = (1, 12)          # [D] design 4 V8, 2026-11-07
V9_GEAR_RHO = 0.8            # [D] design 4 V9 / LQ-10: Spearman none versus cannith at least 0.8, 2026-11-07
V9_ORDER_RHO = 0.9           # [D] design 4 V9: static versus ablation order at least 0.9 (ablation is not implemented in v1), 2026-11-07
V11_DELTA_MAX = 0.25         # [D] pre-registered 2026-11-13: a token injection must not move the band mean of C_lo by more than 0.25 Comfort units
V11_BUILDS = {"b02b4037": (1, 7), "2bc5ea30": (1, 20)}   # [C] design 4 V11 builds, band = the weak span of the label (labels.json scope_band)
V12_CV = 0.15                # [D] design 4 V12 pre-registered coefficient-of-variation threshold, 2026-11-07
V12_MELEE_LEVELS = (1, 12)   # [D] LQ-5 (d), 2026-11-07
V12_CASTER_LEVELS = (1, 3)   # [D] LQ-5 (d), 2026-11-07
LQ16_MAX_MISS = 0.10         # [D] LQ-16: the screen tier misses at most 10 % of the dead zones of length 2 or more, 2026-11-07
LQ16_MIN_LEN = 2             # [D] LQ-16, 2026-11-07
SPEC_PRESET = "comfortable-from-1"   # [D] the preset all tests run under: first life, no gear, f2p, normal, band 1-20 "ok", 2026-11-13
SEED = 20261113              # [D] seed of every random draw of the harness, 2026-11-13

#: V6 items. Selection rule: KB builds with at least ``min_levels`` levels of ``cls`` in their first 20 levels; value: median of ``metric`` over them; ``community``: (lo, hi).
V6_ITEMS = (   # [C] src#maint-leveling-qol-forum 3 (community levels), [E] ledger from classes.json / spells rules; selection rule fixed 2026-11-13
    {"id": "ATr-first-AoE", "cls": "Arcane Trickster", "min_levels": 20, "metric": "first_aoe_any", "community": (6, 6)},
    {"id": "ATr-Magical-Ambush", "cls": "Arcane Trickster", "min_levels": 20, "metric": "Magical Ambush", "community": (8, 8)},
    {"id": "Sorcerer-Fireball", "cls": "Sorcerer", "min_levels": 20, "metric": "first_aoe_core", "community": (5, 6)},
    {"id": "Alchemist-vial-AoE", "cls": "Alchemist", "min_levels": 15, "metric": "first_aoe_core", "community": (6, 6)},
    {"id": "Cleric-Holy-Smite", "cls": "Cleric", "min_levels": 17, "metric": "first_aoe_core", "community": (6, 7)},
    {"id": "Monk-Whirlwind-Attack", "cls": "Monk", "min_levels": 20, "metric": "first_aoe_core", "community": (6, 6)},
    {"id": "Druid-Blightcaster", "cls": "Druid", "min_levels": 20, "metric": "first_aoe_core", "community": (5, 6)},
    {"id": "Bow-DWS-Devastating-Shot", "cls": "Rogue", "min_levels": 11, "metric": "first_aoe_core", "community": (12, 12)},
    {"id": "Pale-Master-Death-Aura", "cls": "Pale Master", "min_levels": 10, "metric": "first_aoe_core", "community": (7, 7)},
    {"id": "Assassin-comes-online", "cls": "Assassin", "min_levels": 10, "metric": "first_aoe_core", "community": (12, 12)},
)
V7_ENGINES = ("caster", "melee-swf", "melee-twf", "warlock-eb")   # [D] engines with a leveling pool of 3 or more builds after leave-one-out (gate or report), 2026-11-13


def pins() -> dict:
    """The frozen constants as one JSON-safe dict (the drift test compares it with ``leveling-pins.json``)."""
    return {
        "harness_version": HARNESS_VERSION,
        "V1": {"min_pairs": V1_MIN_PAIRS, "auc": V1_AUC, "boot_low": V1_BOOT_LOW, "boot_n": V1_BOOT_N, "alpha": V1_ALPHA, "levels_cap": V1_LEVELS_CAP,
               "excluded_negative": sorted(V1_EXCLUDED_NEGATIVE)},
        "V2": {k: list(v) for k, v in sorted(V2_EXPECTED.items())},
        "V4": {"ranks": [list(x) for x in V4_RANKS], "levels": list(V4_LEVELS)},
        "V5": {"feat_min": V5_FEAT_MIN},
        "V6": {"tolerance": V6_TOLERANCE, "min_ok": V6_MIN_OK, "items": [dict(i, community=list(i["community"])) for i in V6_ITEMS]},
        "V7": {"per_engine": V7_PER_ENGINE, "min_beat": V7_MIN_BEAT, "steps": V7_STEPS, "levels": list(V7_LEVELS), "engines": list(V7_ENGINES)},
        "V8": {"items": list(V8_ITEMS), "min_above": V8_MIN_ABOVE, "levels": list(V8_LEVELS)},
        "V9": {"gear_rho": V9_GEAR_RHO, "order_rho": V9_ORDER_RHO},
        "V11": {"delta_max": V11_DELTA_MAX, "builds": {k: list(v) for k, v in sorted(V11_BUILDS.items())}},
        "V12": {"cv": V12_CV, "melee_levels": list(V12_MELEE_LEVELS), "caster_levels": list(V12_CASTER_LEVELS)},
        "LQ16": {"max_miss": LQ16_MAX_MISS, "min_len": LQ16_MIN_LEN},
        "preset": SPEC_PRESET, "seed": SEED,
    }


def freeze(path: Path = PINS_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pins(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


# --------------------------------------------------------------------------- statistics
def auc(pos: list, neg: list) -> float | None:
    """Mann-Whitney AUC (ties count 0.5); None when a class is empty."""
    if not pos or not neg:
        return None
    s = 0.0
    for p in pos:
        for n in neg:
            s += 1.0 if p > n else 0.5 if p == n else 0.0
    return s / (len(pos) * len(neg))


def chance_auc(values: list, n_neg: int, threshold: float, *, limit: int = 400_000, seed: int = SEED) -> dict:
    """AUC of every labelling of ``values`` with ``n_neg`` negatives (the null distribution); ``p_ge`` is the probability that a random labelling
    reaches ``threshold`` (the chance-pass). Exact when C(n, n_neg) <= limit, else a seeded Monte Carlo."""
    n = len(values)
    total = math.comb(n, n_neg)
    out = []
    if total <= limit:
        for neg_idx in itertools.combinations(range(n), n_neg):
            ns = set(neg_idx)
            out.append(auc([values[i] for i in range(n) if i not in ns], [values[i] for i in neg_idx]))
        mode = "exact"
    else:
        rng = random.Random(seed)
        for _ in range(limit):
            ns = set(rng.sample(range(n), n_neg))
            out.append(auc([values[i] for i in range(n) if i not in ns], [values[i] for i in ns]))
        mode = f"monte-carlo {limit}"
    return {"mode": mode, "n_labellings": total, "dist": out, "p_ge": sum(1 for a in out if a >= threshold - 1e-12) / len(out)}


def p_ge_observed(dist: list, observed: float) -> float:
    return sum(1 for a in dist if a >= observed - 1e-12) / len(dist)


def bootstrap_auc(pos: list, neg: list, n: int, seed: int = SEED, q: tuple = (0.10, 0.90)) -> tuple:
    rng = random.Random(seed)
    xs = sorted(auc([rng.choice(pos) for _ in pos], [rng.choice(neg) for _ in neg]) for _ in range(n))
    return xs[int(q[0] * (len(xs) - 1))], xs[int(q[1] * (len(xs) - 1))]


def rank(xs: list) -> list:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return r


def spearman(a: list, b: list) -> float | None:
    if len(a) != len(b) or len(a) < 3:
        return None
    ra, rb = rank(a), rank(b)
    ma, mb = statistics.fmean(ra), statistics.fmean(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return num / den if den else None


def binom_tail(n: int, k: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p)."""
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1))


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.fmean(xs) if xs else None


def _rec(vid: str, name: str, verdict: str, value, threshold: str, chance, ev: str, notes=None, **extra) -> dict:
    notes = [] if not notes else notes if isinstance(notes, list) else [notes]
    out = {"id": vid, "name": name, "verdict": verdict, "value": value, "threshold": threshold, "chance_pass": chance, "ev": ev, "notes": notes}
    out.update(extra)
    return out


# --------------------------------------------------------------------------- shared helpers
def cell(gear: str = "none"):
    from . import leveling_ref as lr
    return lr.Cell("first", gear, "f2p", 0)


def labels() -> list:
    return json.loads(LABELS_PATH.read_text(encoding="utf-8"))["builds"]


def _label_levels(lab: dict) -> tuple:
    band = lab.get("scope_band") or [1, 20]
    return 1, max(1, min(V1_LEVELS_CAP, int(band[1])))


def spec_for(lo: int = 1, hi: int = 20, target="ok", **over):
    from . import leveling as lv
    return lv.LevelingSpec.make(SPEC_PRESET, bands=(lv.Band(lo, hi, target),), **over)


def _pmap(fn, items: list, workers: int):
    if workers <= 1 or len(items) <= 1:
        return [fn(x) for x in items]
    import multiprocessing as mp
    with mp.get_context("fork").Pool(min(workers, len(items))) as pool:
        return pool.map(fn, items, chunksize=1)


def _engines() -> list:
    from . import catalog
    seen = set()
    for bid in catalog.kb_ids(contradictions=True):
        try:
            seen.add(catalog.engine_of(bid))
        except Exception:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
            continue
    return sorted(e for e in seen if e)


def warm_pools(gears=("none",), workers: int = 8) -> None:
    """Build every engine pool under the requested cells once in the parent (disk cache), so forked workers only read."""
    from . import leveling_ref as lr
    for g in gears:
        for eng in _engines():
            if lr.pool_ids(eng):
                lr.pool_raw(eng, cell(g), range(1, 37), workers=workers)


def comfort_mean(bid: str, c, lo: int, hi: int, workers: int = 1, variant: str = "lo") -> dict:
    from . import leveling_ref as lr
    cc = lr.comfort_curve(bid, c, list(range(lo, hi + 1)), workers=workers, variant=variant)
    vals = [v for v in cc["curve"].values() if v is not None]
    return {"mean": _mean(vals), "n_levels": len(vals), "engine": cc["engine"], "ref_status": cc["ref_status"], "ref_n": cc["ref_n"], "curve": cc["curve"]}


def _comfort_task(args):
    bid, cell_dict, lo, hi = args
    from . import leveling_ref as lr
    try:
        r = comfort_mean(bid, lr.Cell(**cell_dict), lo, hi)
        r.pop("curve", None)
        return bid, r
    except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
        return bid, {"error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------------- V1
def v1(workers: int = 1) -> dict:
    """Rank / sign: Comfort mean over levels 1..min(band_hi, 20) separates label-tier-A positives from the negatives."""
    from . import leveling_ref as lr
    c = cell("none")
    pos_ids, neg_ids, excluded = [], [], {}
    for b in labels():
        prof, tier = b.get("leveling_profile"), b.get("ground_truth_tier")
        if prof == "positive" and tier == "A":
            if b["id8"] in lr.EXCLUDED_ANCHORS:
                excluded[b["id8"]] = lr.EXCLUDED_ANCHORS[b["id8"]]
            else:
                pos_ids.append(b)
        elif prof == "negative":
            if b["id8"] in V1_EXCLUDED_NEGATIVE:
                excluded[b["id8"]] = V1_EXCLUDED_NEGATIVE[b["id8"]]
            else:
                neg_ids.append(b)
    items = [(b["id8"], c.to_dict(), *_label_levels(b)) for b in pos_ids + neg_ids]
    res = dict(_pmap(_comfort_task, items, workers))
    rows, usable_pos, usable_neg = [], [], []
    for b, role in [(x, "positive") for x in pos_ids] + [(x, "negative") for x in neg_ids]:
        r = res[b["id8"]]
        row = {"id8": b["id8"], "role": role, "tier": b.get("ground_truth_tier"), "pre_81_4": b.get("pre_81_4"), "author": b.get("author"), "levels": list(_label_levels(b))}
        if "error" in r:
            row.update(status="error", reason=r["error"])
        elif r["ref_status"] == "self":
            row.update(status="self", engine=r["engine"], reason=f"engine {r['engine']}: pool below 3 after leave-one-out (shape only, report-only)")
        elif r["mean"] is None:
            row.update(status="no_value", engine=r["engine"])
        else:
            row.update(status="usable", engine=r["engine"], ref_status=r["ref_status"], ref_n=r["ref_n"], mean=round(r["mean"], 4), n_levels=r["n_levels"])
            (usable_pos if role == "positive" else usable_neg).append(r["mean"])
        rows.append(row)
    used = [r for r in rows if r["status"] == "usable"]
    n_p, n_n = len(usable_pos), len(usable_neg)
    pairs = n_p * n_n
    out = {"rows": rows, "n_positive": n_p, "n_negative": n_n, "pairs": pairs, "excluded": excluded}
    if not pairs:
        return _rec("V1", "Rank / sign (AUC)", "underpowered", out, f"AUC >= {V1_AUC}, >= {V1_MIN_PAIRS} pairs", None, "C", "no usable pair")
    a = auc(usable_pos, usable_neg)
    lo, hi = bootstrap_auc(usable_pos, usable_neg, V1_BOOT_N)
    ch = chance_auc(usable_pos + usable_neg, n_n, V1_AUC)
    p_obs = p_ge_observed(ch["dist"], a)
    out.update(auc=round(a, 4), boot80=[round(lo, 4), round(hi, 4)], permutation_p=round(p_obs, 4), chance_mode=ch["mode"], n_labellings=ch["n_labellings"],
               mean_positive=round(statistics.fmean(usable_pos), 4), mean_negative=round(statistics.fmean(usable_neg), 4))
    crit = a >= V1_AUC and lo > V1_BOOT_LOW and p_obs < V1_ALPHA
    powered = pairs >= V1_MIN_PAIRS
    verdict = ("pass" if crit else "fail") if powered else "underpowered"
    pre = [r["id8"] for r in used if r.get("pre_81_4")]
    notes = [f"usable set {n_p} positive v {n_n} negative = {pairs} pairs (needs {V1_MIN_PAIRS} to gate); the criteria are printed but gate nothing",
             f"point criteria met: {crit} (AUC {a:.3f} >= {V1_AUC}: {a >= V1_AUC}; bootstrap low {lo:.3f} > {V1_BOOT_LOW}: {lo > V1_BOOT_LOW}; permutation p {p_obs:.3f} < {V1_ALPHA}: {p_obs < V1_ALPHA})",
             f"chance-pass of AUC >= {V1_AUC} on random labels of this set: {ch['p_ge']:.1%} ({ch['mode']}, {ch['n_labellings']} labellings)",
             f"{len(pre)} of {len(used)} usable builds predate U81.4 (label-based tests are tests against another patch)"]
    return _rec("V1", "Rank / sign: Comfort mean 1..min(band_hi,20), positives v negatives", verdict, out,
                f"AUC >= {V1_AUC}, 80% bootstrap low > {V1_BOOT_LOW}, permutation p < {V1_ALPHA}; gated only with >= {V1_MIN_PAIRS} pairs", round(ch["p_ge"], 4), "C", notes)


# --------------------------------------------------------------------------- V2
def v2() -> dict:
    """Exact thresholds: Magical Ambush arrival level on the Arcane Trickster family (a rule, E)."""
    from . import buildmodel as bm, leveling_dims as ld
    rows, ok = [], 0
    for bid, exp in sorted(V2_EXPECTED.items()):
        try:
            got = ((ld.milestones(bm.load(bid)).get("key_features") or {}).get("Magical Ambush") or {}).get("level")
        except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
            got = f"error {type(exc).__name__}: {exc}"
        hit = got in exp
        ok += bool(hit)
        rows.append({"id8": bid, "expected": list(exp), "ledger": got, "ok": hit})
    info = None
    try:
        from . import leveling as lv
        r = lv.evaluate_levels(bm.load("b02b4037"), spec_for(1, 7, "ok"), bid="b02b4037", tier="full", memo=False)
        b = r["bands"][0]
        info = {"mean_lo": b.get("mean_lo"), "dead_levels": b.get("dead_levels"), "longest_dead_run": b.get("longest_dead_run"), "pass": b.get("pass"),
                "reference_status": (r.get("reference") or {}).get("status") if isinstance(r.get("reference"), dict) else None}
    except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
        info = {"error": f"{type(exc).__name__}: {exc}"}
    verdict = "pass" if ok == len(rows) else "fail"
    notes = ["a unit test of the ledger (it tests code, not the Comfort metric): an exact class-level rule",
             "informative, not gated: the design expects at least 5 dead levels in 1-7 for b02b4037 ('incredibly lacking in power until level 8'); measured "
             + json.dumps(info, sort_keys=True) + (" (expectation NOT met; the engine has a `self` reference, so only the shape is measured)" if isinstance(info, dict) and (info.get("dead_levels") or 0) < 5 else "")]
    return _rec("V2", "Magical Ambush arrival level (Arcane Trickster family)", verdict, {"rows": rows, "ok": ok, "n": len(rows), "informative_b02b4037": info},
                "100 % exact", "< 1e-9 (a rule: each of %d arrival levels is one of about 20)" % len(rows), "E", notes)


# --------------------------------------------------------------------------- V3
def v3() -> dict:
    """Mid-range dip, report-only: 1a4666eb with the systemic window 20-23 and C(20) versus C(19)."""
    from . import buildmodel as bm, leveling as lv
    spec = lv.LevelingSpec.make(SPEC_PRESET, difficulty="elite", bands=(lv.Band(1, 36, "any"),), checkpoints=(16, 17, 18, 19, 20, 21, 22, 23, 24, 26, 28, 30))
    r = lv.evaluate_levels(bm.load("1a4666eb"), spec, bid="1a4666eb", tier="full", memo=False)
    rows = {x["level"]: x for x in r["levels"]}
    curve = {L: ((rows[L].get("comfort") or {}).get("lo")) for L in sorted(rows)}
    c19, c20 = curve.get(19), curve.get(20)
    dip = None if c19 is None or c20 is None else round(c20 - c19, 4)
    out = {"comfort_lo": curve, "c20_minus_c19": dip, "systemic_window": r["annotations"].get("systemic_window"), "flags": r["flags"]}
    notes = ["single source (Axlett 2026-08-08, pre-U81.4); cause per the author: monster AC and damage, Hard-to-Elite jump",
             "the scenario's DR cut is uniform and c = v/ref cancels it, so a dip can only come from build-specific sensitivity to a D parameter: not falsifiable, not a gate",
             f"measured C_lo(20) - C_lo(19) = {dip}; the window is annotated, not subtracted"]
    return _rec("V3", "Mid-range dip (1a4666eb, level 20)", "report-only", out, "none (D)", None, "D", notes)


# --------------------------------------------------------------------------- V4
def _v4_rows(res: dict) -> list:
    rows = []
    for bid, rk in V4_RANKS:
        r = res[bid]
        rows.append({"id8": bid, "author_rank": rk, "mean": None if "error" in r or r["mean"] is None else round(r["mean"], 4), "engine": r.get("engine"),
                     "ref_status": r.get("ref_status"), "error": r.get("error")})
    return rows


def _v4_chance(have: list, conc: int, tot: int):
    """Probability of at least ``conc`` concordant pairs under a random permutation of the usable means (None without pairs)."""
    if not tot:
        return None
    vals = [r["mean"] for r in have]
    hi_idx = [i for i, r in enumerate(have) if r["author_rank"] <= 3]
    lo_idx = [i for i, r in enumerate(have) if r["author_rank"] >= 4]
    cnt = n_perm = 0
    for perm in itertools.permutations(vals):
        n_perm += 1
        cnt += sum(1 for i in hi_idx for j in lo_idx if perm[i] > perm[j]) >= conc
    return cnt / n_perm


def v4(workers: int = 1) -> dict:
    """Ordinal set, report-only: community-author-43's six builds against the author's overall power rank."""
    c = cell("none")
    res = dict(_pmap(_comfort_task, [(bid, c.to_dict(), V4_LEVELS[0], V4_LEVELS[1]) for bid, _r in V4_RANKS], workers))
    rows = _v4_rows(res)
    # leave-one-out rule (c) of the design: an engine pool below 3 builds gives no cross-build claim, so a `self` reference (Comfort normalised to the
    # build's own shape) cannot be ordered against another build; those rows are listed and left out of the primary count.
    have = [r for r in rows if r["mean"] is not None and r["ref_status"] != "self"]
    hi_grp = [r for r in have if r["author_rank"] <= 3]
    lo_grp = [r for r in have if r["author_rank"] >= 4]
    conc = sum(1 for h in hi_grp for l in lo_grp if h["mean"] > l["mean"])
    tot = len(hi_grp) * len(lo_grp)
    rho = spearman([-r["author_rank"] for r in have], [r["mean"] for r in have])
    chance = _v4_chance(have, conc, tot)
    allsix = [r for r in rows if r["mean"] is not None]
    conc6 = sum(1 for h in allsix if h["author_rank"] <= 3 for l in allsix if l["author_rank"] >= 4 and h["mean"] > l["mean"])
    out = {"rows": rows, "usable": [r["id8"] for r in have], "concordant": conc, "pairs": tot, "spearman_power_rank": None if rho is None else round(rho, 4),
           "informative_all_six_concordant": conc6, "informative_all_six_pairs": 9}
    chance_shown = None if chance is None else round(chance, 3)
    notes = ["author ranks are OVERALL POWER ranks, not leveling-comfort ranks; all six are 32-point builds while the snapshot re-spends 28; evidence D; gates nothing",
             f"{len(have)} of 6 builds have a pool reference (the others sit on engines with a pool below 3 after leave-one-out and are not ordered): {conc} of {tot} concordant pairs (ranks 4-6 below ranks 1-3), Spearman {out['spearman_power_rank']}; chance of at least this many under a random permutation of these values: {chance_shown}",
             f"informative, all six including the self-normalised ones: {conc6} of 9 concordant (the design's 6-of-9 passes 35 % of the time at random)"]
    return _rec("V4", "community-author-43 six: agreement with the author's power rank", "report-only", out, "none (D)", None if chance is None else round(chance, 4), "D", notes)


# --------------------------------------------------------------------------- V5
def v5() -> dict:
    """Mechanics against the 35 real snapshots of the Maetrim file (feats, class order, ability raises, legality, heroic AP)."""
    from . import cache, ddobuild_import as di, legal, leveling_snapshot as ls
    path = next((p for p in MAETRIM_PATHS if p.exists()), None)
    if path is None:
        return _rec("V5", "Maetrim snapshots", "not-run", {}, "see design", None, "E", "the Maetrim .DDOBuild is not in the checkout")
    import xml.etree.ElementTree as ET
    root = ET.parse(path).getroot()
    levels = sorted({int(b.findtext("Level") or 0) for b in root.iter("Build")})
    n_snap = sum(1 for _ in root.iter("Build"))
    data = cache.load()
    audit = legal.Access.audit()
    final = di.load(path, life=0, level=levels[-1])
    feat_eq = class_eq = ability_eq = 0
    legal_bad, ap_bad, diffs = [], [], []
    for n in levels:
        real = di.load(path, life=0, level=n)
        s = ls.snapshot(final, min(n, final.level), gear="none", resolve_gear=False)
        a, b = collections.Counter(f["name"] for f in real.feats), collections.Counter(f["name"] for f in s.build.feats)
        feat_eq += a == b
        diffs.append(sum(((a - b) + (b - a)).values()))
        class_eq += real.classes_by_level == s.build.classes_by_level
        ability_eq += dict(real.ability_level_ups) == dict(s.build.ability_level_ups)
        used = legal.check(real, data, audit, detail="fast")["budgets"]["ap"]["heroic"]["spent"]
        if used > ls.heroic_ap(n):
            ap_bad.append((n, used, ls.heroic_ap(n)))
        if n <= 20:
            rep = ls.check_snapshot(s, data=data)
            bad = sorted({v["code"] for v in rep["violations"] if v["severity"] == "error" and v["code"].split(".")[0] in ("feat", "skill", "ability", "class")})
            if bad:
                legal_bad.append((n, bad))
    nl = len(levels)
    a_ok, b_ok, c_ok, d_ok = feat_eq / nl >= V5_FEAT_MIN, class_eq == nl and ability_eq == nl, not legal_bad, not ap_bad
    out = {"snapshots_in_file": n_snap, "distinct_levels": nl, "feat_equal": feat_eq, "class_order_equal": class_eq, "ability_raises_equal": ability_eq,
           "median_feat_symmetric_difference": sorted(diffs)[len(diffs) // 2], "legality_failures_heroic": legal_bad, "ap_over_budget": ap_bad,
           "a_ok": a_ok, "b_ok": b_ok, "c_ok": c_ok, "d_ok": d_ok}
    verdict = "pass" if (a_ok and b_ok and c_ok and d_ok) else "fail"
    notes = [f"(a) feat multiset equal on {feat_eq} of {nl} distinct levels ({n_snap} snapshots in the file), threshold {V5_FEAT_MIN:.1%}: {'met' if a_ok else 'MISSED'}",
             f"(b) class order equal {class_eq}/{nl}, ability raises equal {ability_eq}/{nl}: {'met' if b_ok else 'MISSED'}",
             f"(c) feat, skill, ability and class legality of our heroic snapshots: {'no error' if c_ok else legal_bad}",
             f"(d) heroic AP spent <= 4 x min(L,20) on the real snapshots: {'met' if d_ok else ap_bad}",
             "out of scope (reported, not gated): the AP order (no ground truth), the destiny budget, Reaper points",
             "the author retrained feats along the way, so a slot-level truncation of the final feat list cannot equal the real snapshots; not tuned"]
    return _rec("V5", "Mechanics against the Maetrim multi-snapshot file", verdict, out,
                f"(a) feats >= {V5_FEAT_MIN:.1%} of snapshots; (b) class order and ability raises all; (c) no legality error; (d) AP <= 4 x min(L,20)", None, "E", notes)


# --------------------------------------------------------------------------- V6
def v6() -> dict:
    """Spike levels of the community research against the milestone ledger (tests the ledger, not Comfort)."""
    from . import buildmodel as bm, catalog, leveling_dims as ld
    ledgers = {}
    for bid in catalog.kb_ids(contradictions=True):
        try:
            b = bm.load(bid)
            ledgers[bid] = (collections.Counter(b.classes_by_level[:20]), ld.milestones(b))
        except Exception:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
            continue
    rows, ok, tested = [], 0, 0
    for it in V6_ITEMS:
        vals = {}
        for bid, (cnt, m) in sorted(ledgers.items()):
            if cnt.get(it["cls"], 0) < it["min_levels"]:
                continue
            if it["metric"] in ("first_aoe_any", "first_aoe_core"):
                x = (m.get(it["metric"]) or {}).get("level")
            else:
                x = ((m.get("key_features") or {}).get(it["metric"]) or {}).get("level")
            if x is not None:
                vals[bid] = x
        lo, hi = it["community"]
        if not vals:
            rows.append({"id": it["id"], "status": "untested", "reason": f"no KB build with >= {it['min_levels']} {it['cls']} levels (and a ledger value) in its first 20 levels", "community": [lo, hi]})
            continue
        med = statistics.median(vals.values())
        dist = 0 if lo <= med <= hi else min(abs(med - lo), abs(med - hi))
        hit = dist <= V6_TOLERANCE
        tested += 1
        ok += bool(hit)
        rows.append({"id": it["id"], "status": "pass" if hit else "fail", "ledger_median": med, "distance": dist, "community": [lo, hi], "builds": vals})
    n = len(V6_ITEMS)
    out = {"rows": rows, "tested": tested, "ok": ok, "items": n}
    p_item = statistics.fmean((hi - lo + 1 + 2 * V6_TOLERANCE) / 36.0 for lo, hi in (i["community"] for i in V6_ITEMS))
    chance = binom_tail(n, V6_MIN_OK, p_item)
    verdict = "pass" if ok >= V6_MIN_OK else "fail"
    notes = [f"{ok} of {n} items within +-{V6_TOLERANCE} level of the community level ({tested} testable with the KB, {n - tested} untestable: no KB build of the class; untestable items count as not passed)",
             "the probes are KB builds picked by a class-share rule fixed in code, but the rule was written after reading the ledger of a dozen builds: the probe choice is not blind",
             "the ledger is E on class and spell data; the community levels are C; this tests the ledger, not Comfort",
             f"chance-pass (each item uniformly random over 36 levels, within +-{V6_TOLERANCE} of its window: p {p_item:.3f}, binomial, 8 of 10): {chance:.1e}"]
    return _rec("V6", "Milestone ledger against the community spike levels", verdict, out, f">= {V6_MIN_OK} of {n} within +-{V6_TOLERANCE} level", chance, "E", notes)


# --------------------------------------------------------------------------- V7
_V7_ENV: dict = {}


def _v7_env(engine: str):
    if engine not in _V7_ENV:
        from . import catalog, legal, moves, objectives
        intent = objectives.Intent(engine=engine, content="premium")
        rep = catalog.seed_report(intent, cold=False)
        parents = [s for s in rep["seeds"] if s["source"] in ("user", "reference", "kb")][:4]
        access = legal.access_from_intent(intent, parents[0]["build"])
        ctx = moves.make_context(intent, access, rep["seeds"])
        ctx.fill_score = lambda b: 0.0
        try:
            cands = [c for c in (moves.seed_candidate(s, ctx) for s in parents) if c is not None]
        finally:
            ctx.fill_score = None
        _V7_ENV[engine] = (ctx, cands)
    return _V7_ENV[engine]


def _v7_task(args):
    engine, seeds = args
    from . import leveling as lv, moves
    ctx, cands = _v7_env(engine)
    out = []
    spec = spec_for(*V7_LEVELS, "any")
    for sd in seeds:
        try:
            cand = moves.random_legal(cands[sd % len(cands)], random.Random(SEED + sd), ctx, steps=V7_STEPS)
            r = lv.evaluate_levels(cand.build, spec, bid=None, tier="full", engine=engine, memo=False)
            out.append({"seed": sd, "mean_lo": r["bands"][0].get("mean_lo"), "fp": cand.fp[:8]})
        except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
            out.append({"seed": sd, "error": f"{type(exc).__name__}: {exc}"})
    return engine, out


def _v7_engine(kb: dict, random_rows: list, error_rows: list) -> dict:
    """Per-engine summary of the negative control: the median KB build against the random legal builds of the engine."""
    kb_means = sorted(r["mean"] for r in kb.values() if r.get("mean") is not None)
    rvals = sorted(r["mean_lo"] for r in random_rows if r.get("mean_lo") is not None)
    if not kb_means or not rvals:
        return {"status": "no_data", "n_random": len(rvals), "n_kb": len(kb_means), "errors": error_rows[:3]}
    med = statistics.median(kb_means)
    beat = sum(1 for x in rvals if x < med) / len(rvals)
    return {"status": "ok", "n_kb": len(kb_means), "n_random": len(rvals), "n_errors": len(error_rows), "kb_median": round(med, 4),
            "random_median": round(statistics.median(rvals), 4), "random_p10": round(rvals[int(0.1 * (len(rvals) - 1))], 4),
            "random_p90": round(rvals[int(0.9 * (len(rvals) - 1))], 4), "beat_fraction": round(beat, 4),
            "tie_fraction": round(sum(1 for x in rvals if x == med) / len(rvals), 4),
            "mean_beat_fraction_over_kb_builds": round(statistics.fmean(sum(1 for x in rvals if x < m) / len(rvals) for m in kb_means), 4),
            "pass": beat >= V7_MIN_BEAT, "pool_status": next(iter(kb.values())).get("ref_status")}


def v7(workers: int = 8, per_engine: int = V7_PER_ENGINE, engines=V7_ENGINES) -> dict:
    """Negative control: random legal builds against the Leveling-tagged KB builds of the same engine, on the Comfort mean over levels 1-20."""
    from . import leveling_ref as lr
    c = cell("none")
    tasks = []
    for eng in engines:
        step = max(1, math.ceil(per_engine / max(1, workers)))
        tasks += [(eng, list(range(i, min(per_engine, i + step)))) for i in range(0, per_engine, step)]
    parts = _pmap(_v7_task, tasks, workers)
    rnd: dict = collections.defaultdict(list)
    errs: dict = collections.defaultdict(list)
    for eng, rows in parts:
        for r in rows:
            (errs if "error" in r else rnd)[eng].append(r)
    per = {}
    for eng in engines:
        kb_items = [(bid, c.to_dict(), *V7_LEVELS) for bid in lr.pool_ids(eng)]
        kb = dict(_pmap(_comfort_task, kb_items, workers))
        per[eng] = _v7_engine(kb, rnd[eng], errs[eng])
    for e, p in per.items():
        if p.get("status") == "ok" and p.get("pool_status") == "self":
            p["status"] = "self_reference"    # leave-one-out rule (c): a pool below 3 gives no cross-build claim; listed, not counted
    good = [e for e, p in per.items() if p.get("status") == "ok"]
    n_pass = sum(1 for e in good if per[e]["pass"])
    verdict = "pass" if good and n_pass == len(good) else "fail" if good else "not-run"
    notes = [f"{e}: the median KB build beats {per[e]['beat_fraction']:.0%} of {per[e]['n_random']} random legal builds (KB median {per[e]['kb_median']}, random median {per[e]['random_median']}, pool {per[e]['pool_status']})" for e in good]
    notes += [f"{e}: not counted, the KB pool of the engine is below 3 builds after leave-one-out (shape-only reference); the median KB build beats {p['beat_fraction']:.0%}" for e, p in per.items() if p.get("status") == "self_reference"]
    notes += ["random builds are scored against the full pool and KB builds against their leave-one-out pool, a small asymmetry that cannot explain a gap of this size",
              "random builds start from KB seeds and Comfort is HP-dominated at low levels: reported, cannot gate alone (LQ-11)",
              "chance-pass per engine: 20 % (if the KB median were exchangeable with the random builds, P(beat fraction >= 0.8) = 0.2)"]
    return _rec("V7", "Negative control: random legal builds (LQ-11)", verdict, {"per_engine": per, "per_engine_requested": per_engine},
                f"the median KB build beats >= {V7_MIN_BEAT:.0%} of random builds, per engine", 0.2, "M", notes)


# --------------------------------------------------------------------------- V8
def _reaper_verdict(bid: str) -> str:
    try:
        from . import buildmodel as bm, score
        return score.score_scenario(bm.load(bid), "P_reaper")["verdict"]["verdict"]
    except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
        return f"error {type(exc).__name__}"


def v8(workers: int = 1) -> dict:
    """The gap itself (in-sample, pre-U81.4 labels): five builds sold as excellent levelers against the Leveling pool, levels 1-12."""
    from . import leveling_ref as lr
    c = cell("none")
    lo, hi = V8_LEVELS
    rows, above = [], 0
    for bid in V8_ITEMS:
        own = comfort_mean(bid, c, lo, hi)
        eng = own["engine"]
        pm = [r["mean"] for r in (comfort_mean(b, c, lo, hi) for b in lr.pool_ids(eng) if b != bid) if r["mean"] is not None]
        if len(pm) < 3 or own["mean"] is None:
            rows.append({"id8": bid, "engine": eng, "status": "no_pool", "n_pool": len(pm), "own": own["mean"]})
            continue
        med = statistics.median(pm)
        mad = statistics.median(abs(x - med) for x in pm)
        a_mad = own["mean"] > med + mad
        above += a_mad
        rows.append({"id8": bid, "engine": eng, "ref_status": own["ref_status"], "n_pool": len(pm), "own": round(own["mean"], 4), "pool_median": round(med, 4),
                     "pool_mad": round(mad, 4), "above_median": own["mean"] > med, "above_median_plus_mad": a_mad, "reaper_verdict": _reaper_verdict(bid)})
    n_above_med = sum(1 for r in rows if r.get("above_median"))
    n = len(V8_ITEMS)
    notes = [f"{above} of {n} above the pool median plus one MAD, {n_above_med} of {n} above the median alone (criterion {V8_MIN_ABOVE} of {n})",
             "in-sample: these five motivated the heal, clear and pace dimensions, so the test cannot unlock a rung; pre-U81.4 labels; the Reaper verdict is printed per row",
             f"chance-pass without the margin: {binom_tail(n, V8_MIN_ABOVE, 0.5):.2%} (binomial, p = 0.5); with the margin it is lower",
             "known blind spot: temp_hp and self_heal are 0 in every KB sheet (Blood Tribute and Death Aura self-heals do not count)"]
    return _rec("V8", "The gap itself: Reaper-negative, community-positive builds (in-sample)", "report-only",
                {"rows": rows, "above_margin": above, "above_median": n_above_med, "criterion_met": above >= V8_MIN_ABOVE},
                f">= {V8_MIN_ABOVE} of {n} above pool median + 1 MAD (cannot gate)", round(binom_tail(n, V8_MIN_ABOVE, 0.5), 4), "C", notes)


# --------------------------------------------------------------------------- V9
def v9(workers: int = 8) -> dict:
    """Robustness: Spearman of the Comfort mean over the KB, gear none versus cannith; order static versus ablation (ablation is not implemented)."""
    from . import catalog, leveling as lv
    warm_pools(("none", "cannith"), workers)
    ids = list(catalog.kb_ids(contradictions=True))
    a = dict(_pmap(_comfort_task, [(b, cell("none").to_dict(), 1, 20) for b in ids], workers))
    g = dict(_pmap(_comfort_task, [(b, cell("cannith").to_dict(), 1, 20) for b in ids], workers))
    xs, ys = [], []
    per_eng = collections.defaultdict(lambda: ([], []))
    for b in ids:
        ra, rg = a.get(b, {}), g.get(b, {})
        if ra.get("mean") is None or rg.get("mean") is None or ra.get("ref_status") == "self" or rg.get("ref_status") == "self":
            continue
        xs.append(ra["mean"])
        ys.append(rg["mean"])
        per_eng[ra["engine"]][0].append(ra["mean"])
        per_eng[ra["engine"]][1].append(rg["mean"])
    rho = spearman(xs, ys)
    eng_rho = {e: (None if len(p[0]) < 4 else round(spearman(*p) or 0.0, 3)) for e, p in sorted(per_eng.items())}
    try:
        lv.LevelingSpec.make(SPEC_PRESET, order="ablation")
        order_note = "ablation order accepted"
    except ValueError as exc:
        order_note = str(exc).splitlines()[0][:200]
    n = len(xs)
    chance = None if rho is None else 0.5 * math.erfc(rho * math.sqrt(max(1, n - 1)) / math.sqrt(2))
    gear_ok = rho is not None and rho >= V9_GEAR_RHO
    out = {"n_builds": n, "n_total": len(ids), "spearman_none_vs_cannith": None if rho is None else round(rho, 4), "per_engine_rho": eng_rho,
           "order_static_vs_ablation": None, "order_note": order_note}
    notes = [f"gear none versus cannith: Spearman {out['spearman_none_vs_cannith']} on {n} builds with a pool reference (threshold {V9_GEAR_RHO}): {'met' if gear_ok else 'MISSED'}",
             f"order static versus ablation: NOT TESTABLE in v1 ({order_note})",
             "Comfort is relative to the pool under the same cell, so the cross-engine rank agreement mixes the engine pools; the per-engine values are printed"]
    if chance is not None:
        notes.append(f"chance-pass of rho >= {V9_GEAR_RHO} at n = {n}: about {chance:.1e} (normal approximation of the null)")
    return _rec("V9", "Robustness: gear policy and AP order", "partial" if gear_ok else "fail", out, f"Spearman >= {V9_GEAR_RHO} (gear) and >= {V9_ORDER_RHO} (order)", chance, "M", notes)


# --------------------------------------------------------------------------- V10, V13
def v10() -> dict:
    n_post = sum(1 for b in labels() if b.get("pre_81_4") is False and b.get("ground_truth_tier") == "A")
    return _rec("V10", "Prospective: post-U81.4 labels", "not-run", {"post_81_4_tier_A_labels": n_post}, ">= 10 new post-U81.4 labels with level, difficulty and death count or clear time", None, "C",
                [f"not part of round 6 (decision 2026-11-07: collect the labels later); the corpus has {n_post} post-U81.4 tier-A labels, none with a death count or a clear time",
                 "to freeze before the first prospective run: V1 repeated on the new labels with at least 40 pairs"])


def v13() -> dict:
    return _rec("V13", "Speed: rank agreement with timed anchors", "not-run", {}, "no test available", None, "D",
                "anchors (community-author-31, community-author-19) are self-timed and XP-potion dependent: Speed stays report-only")


# --------------------------------------------------------------------------- V11
def _inject(build, kind: str):
    """A token injection: one dip level at character level 1 in a class that brings a level-1 AoE spell (Wizard: Acid Spray) or a self-heal (Cleric: Cure Light Wounds)."""
    cbl = list(build.classes_by_level)
    cbl[0] = {"aoe": "Wizard", "heal": "Cleric"}[kind]
    return dataclasses.replace(build, classes_by_level=cbl)


def _v11_injection(base_b, kind: str, spec, base: dict, bb: dict, ms0: dict, lv, ld) -> dict:
    """Score the build with a token AoE or self-heal injected and compare it with the base band."""
    try:
        inj = _inject(base_b, kind)
        ms = ld.milestones(inj)
        r = lv.evaluate_levels(inj, spec, bid=None, tier="full", engine=base["engine"], memo=False)
        b = r["bands"][0]
        key = "first_aoe_any" if kind == "aoe" else "first_self_heal"
        return {"mean_lo": b["mean_lo"], "pass": b["pass"], "ledger_level": (ms.get(key) or {}).get("level"),
                "ledger_moved": (ms.get(key) or {}).get("level") != (ms0.get(key) or {}).get("level"),
                "delta": None if b["mean_lo"] is None or bb["mean_lo"] is None else round(b["mean_lo"] - bb["mean_lo"], 4),
                "flipped_to_ok": bool(b["pass"]) and not bool(bb["pass"])}
    except Exception as exc:  # noqa: BLE001 - one failed injection is recorded in the row (and makes the verdict not-run), never aborts the harness
        return {"error": f"{type(exc).__name__}: {exc}"}


def _v11_row(bid: str, lo: int, hi: int, bm_, lv, ld) -> dict:
    base_b = bm_.load(bid)
    spec = spec_for(lo, hi, "ok")
    base = lv.evaluate_levels(base_b, spec, bid=bid, tier="full", memo=False)
    bb = base["bands"][0]
    ms0 = ld.milestones(base_b)
    row = {"id8": bid, "band": [lo, hi], "engine": base["engine"], "reference_status": (base.get("reference") or {}).get("status") if isinstance(base.get("reference"), dict) else None,
           "base": {"mean_lo": bb["mean_lo"], "pass": bb["pass"], "target": bb["target"]["value"], "first_aoe": (ms0.get("first_aoe_any") or {}).get("level"),
                    "first_self_heal": (ms0.get("first_self_heal") or {}).get("level")}, "injections": {}}
    for kind in ("aoe", "heal"):
        row["injections"][kind] = _v11_injection(base_b, kind, spec, base, bb, ms0, lv, ld)
    return row


def v11() -> dict:
    """Adversarial injection: a token AoE and a token self-heal on the negative-labelled builds must not move them to `ok`."""
    from . import buildmodel as bm, leveling as lv, leveling_dims as ld
    rows = [_v11_row(bid, lo, hi, bm, lv, ld) for bid, (lo, hi) in sorted(V11_BUILDS.items())]
    flipped = [(r["id8"], k) for r in rows for k, v in r["injections"].items() if v.get("flipped_to_ok")]
    moved = [(r["id8"], k, v["delta"]) for r in rows for k, v in r["injections"].items() if v.get("delta") is not None and v.get("ledger_moved")]
    big = [(b, k, d) for b, k, d in moved if d > V11_DELTA_MAX]
    vacuous = [r["id8"] for r in rows if r["base"]["pass"]]
    errors = [(r["id8"], k) for r in rows for k, v in r["injections"].items() if "error" in v]
    if flipped or big:
        verdict = "fail"
    elif errors or not moved:
        verdict = "not-run"
    elif vacuous:
        verdict = "underpowered"
    else:
        verdict = "pass"
    notes = [f"flipped to ok: {flipped or 'none'}; moved Comfort by more than {V11_DELTA_MAX} (pre-registered bound): {big or 'none'}; errors: {errors or 'none'}",
             "injection = a one-level dip at character level 1 (Wizard: Acid Spray, an AoE; Cleric: Cure Light Wounds, a self-heal); an injection whose ledger level did not move is a no-op and is not counted in the delta check"]
    if vacuous:
        notes.insert(1, f"the literal criterion (does not reach `ok`) is VACUOUS for {vacuous}: those builds already pass `ok` before the injection, so only the delta bound can fail")
    return _rec("V11", "Adversarial injection: token AoE and token self-heal", verdict, {"rows": rows, "flipped": flipped, "big_delta": big, "vacuous": vacuous},
                f"neither injection reaches `ok`; delta <= {V11_DELTA_MAX} when the ledger moves", None, "M", notes)


# --------------------------------------------------------------------------- V12
def v12(workers: int = 8) -> dict:
    """Dispersion: coefficient of variation of each dimension over the pool at levels 1-12, and the guard that drops a dimension without signal."""
    from . import buildmodel as bm, leveling as lvm, leveling_ref as lr
    c = cell("none")
    per, blind = {}, []
    for eng in _engines():
        if len(lr.pool_ids(eng)) < 3:
            continue
        raw = lr.pool_raw(eng, c, range(1, 13), workers=workers)
        ref = lr.Reference(eng, c, raw, None)
        lv = {}
        for L in range(1, 13):
            d = ref.dispersion(L)
            if not d:
                continue
            lv[L] = {k: {"status": d[k]["status"], "cv": None if d[k].get("cv") is None else round(d[k]["cv"], 3)} for k in ("clear", "ehp")}
            if lv[L]["clear"]["status"] != "ok" and lv[L]["ehp"]["status"] != "ok":
                blind.append((eng, L))
        per[eng] = {"pool": len(raw), "no_signal_levels": {k: sorted(L for L, v in lv.items() if v[k]["status"] != "ok") for k in ("clear", "ehp")}, "levels": lv}
    live = {}
    for eng, p in sorted(per.items()):
        if p["pool"] < 5:
            continue
        bid = sorted(lr.pool_ids(eng))[0]
        r = lvm.evaluate_levels(bm.load(bid), spec_for(1, 12, "ok"), bid=bid, tier="full", memo=False)
        rows = {x["level"]: x for x in r["levels"]}
        loo = lr.Reference(eng, c, lr.pool_raw(eng, c, range(1, 13), workers=workers), bid)    # the reference the evaluation itself uses (leave-one-out)
        want = set()
        for L in range(1, 13):
            d = loo.dispersion(L)
            if d and (d["clear"]["status"] != "ok" or d["ehp"]["status"] != "ok"):
                want.add(L)
        reported = {L for L in want if rows.get(L) and (rows[L].get("dropped") or rows[L].get("na"))}
        live[eng] = {"build": bid, "levels_with_a_drop": sorted(want), "reported": sorted(reported), "flag": "dimension_dropped_no_signal" in r["flags"],
                     "ok": reported == want and (not want or "dimension_dropped_no_signal" in r["flags"])}
    mech_ok = bool(live) and all(v["ok"] for v in live.values())
    out = {"per_engine": per, "levels_without_any_signal": blind, "guard_live": live}
    notes = [f"{eng}: no signal (CV <= {V12_CV}) at clear levels {p['no_signal_levels']['clear']}, ehp levels {p['no_signal_levels']['ehp']}" for eng, p in per.items()]
    notes += [f"guard live on the {len(live)} engines with a gating pool: every level without signal is reported as dropped, and the flag is raised: {mech_ok}",
              f"levels where BOTH dimensions lack signal (Comfort undefined, reported n/a): {blind or 'none'}"]
    return _rec("V12", "Dispersion (pre-registered CV threshold) and the guard", "pass" if mech_ok else "fail", out,
                f"CV > {V12_CV}, or the dimension is dropped from the gate at that level and reported", None, "M", notes)


# --------------------------------------------------------------------------- LQ-16 screen versus full
def _zones(res: dict) -> list:
    out = []
    for z in res["bands"][0].get("dead_zones") or []:
        lo = z.get("lo", z.get("from", z.get("start")))
        hi = z.get("hi", z.get("to", z.get("end")))
        if lo is not None and hi is not None:
            out.append((int(lo), int(hi)))
    return out


def _lq16_task(bid):
    from . import buildmodel as bm, leveling as lv
    try:
        b = bm.load(bid)
        spec = spec_for(1, 20, "ok")
        full = lv.evaluate_levels(b, spec, bid=bid, tier="full", memo=False)
        scr = lv.evaluate_levels(b, spec, bid=bid, tier="screen", memo=False)
        ref = (full.get("reference") or {}).get("status") if isinstance(full.get("reference"), dict) else None
        return bid, {"engine": full["engine"], "ref_status": ref, "full": _zones(full), "screen": _zones(scr)}
    except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
        return bid, {"error": f"{type(exc).__name__}: {exc}"}


def lq16(workers: int = 8) -> dict:
    from . import catalog
    warm_pools(("none",), workers)
    res = dict(_pmap(_lq16_task, list(catalog.kb_ids(contradictions=True)), workers))
    per = collections.defaultdict(lambda: {"zones": 0, "missed": 0, "builds": 0})
    miss_list = []
    for bid, r in sorted(res.items()):
        if "error" in r or r.get("ref_status") == "self":
            continue
        e = per[r["engine"]]
        e["builds"] += 1
        for lo, hi in r["full"]:
            if hi - lo + 1 < LQ16_MIN_LEN:
                continue
            e["zones"] += 1
            if not any(not (s_hi < lo or s_lo > hi) for s_lo, s_hi in r["screen"]):
                e["missed"] += 1
                miss_list.append((bid, r["engine"], [lo, hi]))
    tot, mis = sum(e["zones"] for e in per.values()), sum(e["missed"] for e in per.values())
    rate = mis / tot if tot else None
    out = {"per_engine": {k: dict(v, miss_rate=None if not v["zones"] else round(v["missed"] / v["zones"], 3)) for k, v in sorted(per.items())},
           "zones": tot, "missed": mis, "miss_rate": None if rate is None else round(rate, 4), "missed_zones": miss_list,
           "errors": {b: r["error"] for b, r in res.items() if "error" in r}}
    verdict = "not-run" if rate is None else ("pass" if rate <= LQ16_MAX_MISS else "fail")
    notes = [f"{mis} of {tot} dead zones of length >= {LQ16_MIN_LEN} found by the full tier are missed by the screen tier ({'n/a' if rate is None else f'{rate:.1%}'}; limit {LQ16_MAX_MISS:.0%})",
             "a zone is found when a screen dead zone overlaps it; builds on engines with a self reference are excluded (no gate there)"]
    if rate is not None and tot:
        notes.append(f"granularity: with {tot} zones one zone moves the miss rate by {1 / tot:.1%}, so a verdict within one zone of the limit is fragile")
    return _rec("LQ-16", "Screen versus full tier: missed dead zones", verdict, out, f"miss rate <= {LQ16_MAX_MISS:.0%} of dead zones of length >= {LQ16_MIN_LEN}", None, "M", notes)


# =========================================================================== round 7 (WP10): validation of leveling v2
# The v1 tests above stay as they are (they validate the Comfort index). The v2 tests below validate ``leveling_score`` (criteria scores, G) and are
# reported on the frozen HOLDOUT only (design 1.2 E): ``validation/leveling-holdout.json``, written by WP0 before any par curve was fitted, rule
# ``sha1(unit_key) % 3 == 0``. The fit set is printed as information, never gated. Nothing is tuned to pass (rule 1.4). Results are printed and rendered
# to ``src#maint-round7-leveling-v2-eval``; the stored v1 results file is not touched (it belongs to WP8).
HOLDOUT_PATH = ROOT / "data" / "validation" / "leveling-holdout.json"
EVAL_PATH = ROOT / "research" / "round7" / "leveling-v2-eval.md"
V2_BANDS = ((1, 4), (5, 9), (10, 14), (15, 19), (20, 20))   # [D] the gear bands of design 3.4 cut at level 20 (V1 never scores the cap levels, V1_LEVELS_CAP)
V2_V1_MIN_PAIRS = V1_MIN_PAIRS      # [D] design 3.7: >= 40 pairs per (band, polarity)
V2_V7_MIN_BEAT = 0.80               # [D] design 1.2 E: the median KB build beats >= 80 % of random legal builds on G
V2_V7_ENGINES = ("caster", "melee-swf", "melee-twf")   # [D] design 1.2 E
V2_V7_MIN_KB = 3                    # [D] a median over fewer than 3 holdout KB builds is not a claim: underpowered
V2_V11_MAX_DELTA_G = 3.0            # [D] design 1.2 E / 3.7: a one-level token dip moves G by < 3 points
V2_LQ16_MIN_RECALL = 0.80           # [D] design 1.2 E: >= 80 % of the holdout dead zones
V2_LQ16_MIN_N = 5                   # [D] design 1.2 E: underpowered if n < 5
V2_V10_MIN_LABELS = 10              # [D] design 3.7: V10 needs >= 10 post-U81.4 labels
V2_LEVELS = tuple(range(1, V1_LEVELS_CAP + 1))   # [D] labels and dead zones live in levels 1-20


def unit_key(bid: str) -> str:
    """The unit of a build: the first 8 hex characters of its id (one character = one unit)."""
    return str(bid).split("/")[-1].replace(".json", "")[:8]


def is_holdout(key: str) -> bool:
    """The frozen rule of design 1.2 E: ``int(sha1(unit_key).hexdigest(), 16) % 3 == 0``."""
    import hashlib
    return int(hashlib.sha1(unit_key(key).encode("utf-8")).hexdigest(), 16) % 3 == 0


def holdout() -> dict:
    """The frozen holdout file (WP0). Raises with a Fix line when absent."""
    try:
        return json.loads(HOLDOUT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"cannot read {HOLDOUT_PATH}: {exc}. Fix: restore validation/leveling-holdout.json (written by WP0, never edited).") from exc


def holdout_consistent(doc: dict | None = None) -> list:
    """Units whose stored side disagrees with the rule (empty when the frozen file and the rule agree)."""
    doc = doc or holdout()
    return sorted(k for k, b in doc["builds"].items() if bool(b["holdout"]) != is_holdout(k))


def _split(label_rows: list, side: str) -> list:
    """Label rows on the holdout side (``side='holdout'``) or the fit side (``'fit'``)."""
    return [b for b in label_rows if is_holdout(b["id8"]) == (side == "holdout")]


def band_scores(levels: dict, bands=V2_BANDS, cap: int = V1_LEVELS_CAP) -> dict:
    """{band: mean S_final at the levels lo, mid, hi of the band} (the same ``leveling_score.band_mean`` that scores a gear set), levels <= ``cap``."""
    from . import leveling_score as ls
    out = {}
    for b in bands:
        if b[0] > cap:
            continue
        try:
            out[b] = ls.band_mean(levels, (b[0], min(b[1], cap)))
        except KeyError:
            continue
    return out


def v1_criteria_pure(levels_by_unit: dict, label_rows: list, *, side: str = "holdout", excluded=None, bands=V2_BANDS) -> dict:
    """V1 on criteria scores per (level band, polarity), pure: ``levels_by_unit`` is ``{id8: {level: S_final}}``. Positives are tier-A ``positive``
    labels, negatives ``negative`` labels (minus ``V1_EXCLUDED_NEGATIVE``); one character counts once. Per band: AUC of the band mean, pairs, and the
    v1 criteria (AUC >= 0.75, bootstrap low > 0.5, permutation p < 0.05); a band is gated only with >= 40 pairs, else ``underpowered``."""
    excluded = excluded if excluded is not None else {}
    pos, neg, skipped = [], [], {}
    for b in _split(label_rows, side):
        prof, tier, k = b.get("leveling_profile"), b.get("ground_truth_tier"), b["id8"]
        if prof == "positive" and tier == "A":
            (skipped.__setitem__(k, excluded[k]) if k in excluded else pos.append(k))
        elif prof == "negative":
            (skipped.__setitem__(k, V1_EXCLUDED_NEGATIVE[k]) if k in V1_EXCLUDED_NEGATIVE else neg.append(k))
    rows = []
    for band in bands:
        pv = [band_scores(levels_by_unit[k], (band,)).get(band) for k in pos if k in levels_by_unit]
        nv = [band_scores(levels_by_unit[k], (band,)).get(band) for k in neg if k in levels_by_unit]
        pv, nv = [x for x in pv if x is not None], [x for x in nv if x is not None]
        row = {"band": list(band), "n_positive": len(pv), "n_negative": len(nv), "pairs": len(pv) * len(nv)}
        if row["pairs"]:
            a = auc(pv, nv)
            lo, hi = bootstrap_auc(pv, nv, V1_BOOT_N)
            ch = chance_auc(pv + nv, len(nv), V1_AUC)
            p_obs = p_ge_observed(ch["dist"], a)
            crit = a >= V1_AUC and lo > V1_BOOT_LOW and p_obs < V1_ALPHA
            row.update(auc=round(a, 4), boot80=[round(lo, 4), round(hi, 4)], permutation_p=round(p_obs, 4), chance_pass=round(ch["p_ge"], 4), criteria_met=crit,
                       status="gated" if row["pairs"] >= V2_V1_MIN_PAIRS else "underpowered")
        else:
            row["status"] = "no_pair"
        rows.append(row)
    gated = [r for r in rows if r["status"] == "gated"]
    verdict = "underpowered" if not gated else "pass" if all(r["criteria_met"] for r in gated) else "fail"
    return {"side": side, "positives": pos, "negatives": neg, "skipped": skipped, "bands": rows, "verdict": verdict}


def beat_fraction(kb_values: list, random_values: list) -> dict:
    """Fraction of the random builds strictly below the median KB value (ties reported apart), as v7 does; None when either list is empty."""
    if not kb_values or not random_values:
        return {"status": "no_data", "n_kb": len(kb_values), "n_random": len(random_values)}
    med = statistics.median(kb_values)
    n = len(random_values)
    beat = sum(1 for x in random_values if x < med) / n
    return {"status": "ok", "n_kb": len(kb_values), "n_random": n, "kb_median": round(med, 4), "random_median": round(statistics.median(random_values), 4),
            "beat_fraction": round(beat, 4), "tie_fraction": round(sum(1 for x in random_values if x == med) / n, 4), "pass": beat >= V2_V7_MIN_BEAT}


def v7_verdict(per_engine: dict) -> str:
    """pass when every engine with >= 3 holdout KB builds passes; underpowered when none qualifies; fail otherwise."""
    good = [p for p in per_engine.values() if p.get("status") == "ok" and p["n_kb"] >= V2_V7_MIN_KB]
    if not good:
        return "underpowered"
    return "pass" if all(p["pass"] for p in good) else "fail"


def token_dip_check(rows: list, max_delta: float = V2_V11_MAX_DELTA_G) -> dict:
    """V11: ``rows`` = [{id8, kind, G_base, G_injected}]; every |delta G| must stay below ``max_delta`` points (design 3.7: < 3)."""
    big, ok = [], []
    for r in rows:
        d = r["G_injected"] - r["G_base"]
        r["delta_G"] = round(d, 4)
        (big if abs(d) >= max_delta else ok).append((r["id8"], r["kind"], round(d, 3)))
    return {"rows": rows, "moved_too_much": big, "within_bound": len(ok), "verdict": "not-run" if not rows else "fail" if big else "pass"}


def dead_zone_recall(zones: list, found: dict) -> dict:
    """LQ-16 v2: share of the labelled dead zones (``{unit_key, engine, levels}``) overlapped by a dead zone of ``leveling_score`` (``found``:
    ``{unit_key: [(lo, hi), ...]}``). ``underpowered`` when fewer than 5 zones."""
    rows, hit = [], 0
    for z in zones:
        lo, hi = z["levels"]
        f = found.get(z["unit_key"])
        ok = None if f is None else any(not (b < lo or a > hi) for a, b in f)
        hit += bool(ok)
        rows.append({"unit_key": z["unit_key"], "engine": z.get("engine"), "levels": [lo, hi], "found": ok})
    scored = [r for r in rows if r["found"] is not None]
    n = len(scored)
    rec = None if not n else sum(1 for r in scored if r["found"]) / n
    verdict = "not-run" if not n else "underpowered" if n < V2_LQ16_MIN_N else "pass" if rec >= V2_LQ16_MIN_RECALL else "fail"
    return {"n": n, "n_unscored": len(rows) - n, "recall": None if rec is None else round(rec, 4), "rows": rows, "verdict": verdict}


def legal_at_levels(build, levels=(1, 3, 5, 7, 9, 12, 15, 18, 20, 24, 28, 30, 32, 34, 36), check=None, snapshot=None, life: str = "seed") -> dict:
    """The per-checkpoint ``legal_at_level`` gate that replaces LQ-3a (design 3.7 / 3.8): ``legal.check(snapshot_at_L, at_level=L)`` at every checkpoint
    (the build as it stands at L, from ``leveling_snapshot.snapshot``; a final build judged at level 1 would fail on budgets by construction).
    ``check`` and ``snapshot`` are injectable. Returns ``{levels: {L: first error or None}, illegal: [L], capped_at: 40}``; an illegal level caps
    S_final(L) at 40 in ``leveling_score``."""
    if check is None:
        from . import legal
        check = legal.check
    if snapshot is None:
        from . import leveling_snapshot as lsn

        def snapshot(b, L):
            sn = lsn.snapshot(b, L, gear="none", life=life)
            return sn.build, sn.access
    out = {}
    for L in levels:
        b, acc = snapshot(build, L)
        rep = check(b, at_level=L, access=acc) if acc is not None else check(b, at_level=L)
        errs = list(rep.get("errors") or [])
        out[int(L)] = None if not errs else (errs[0] if isinstance(errs[0], str) else json.dumps(errs[0], sort_keys=True, default=str)[:200])
    bad = [L for L, e in out.items() if e]
    return {"levels": out, "illegal": bad, "n_checked": len(out), "capped_at": 40,
            "first_errors": {L: out[L] for L in bad[:3]}}


def post_u814_labels(label_rows: list | None = None) -> dict:
    """V10 precondition: the labelled builds that are not pre-U81.4 and carry a positive or negative profile."""
    rows = label_rows if label_rows is not None else labels()
    ok = [b["id8"] for b in rows if not b.get("pre_81_4") and b.get("leveling_profile") in ("positive", "negative")]
    return {"n": len(ok), "need": V2_V10_MIN_LABELS, "ids": sorted(ok), "verdict": "underpowered" if len(ok) < V2_V10_MIN_LABELS else "report-only"}


def v1_holdout_baseline(stored: dict | None = None) -> dict:
    """What the v1 Comfort results say on the holdout side only, from the stored v1 results file (no recomputation): V1 AUC on the usable holdout
    builds and the LQ-16 screen miss rate on the holdout zones. This is the 'before' side of the v1 / v2 comparison."""
    if stored is None:
        stored = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))["results"]
    doc = holdout()
    v1_rows = stored["V1"]["value"]["rows"]
    pos = [r["mean"] for r in v1_rows if r["status"] == "usable" and r["role"] == "positive" and is_holdout(r["id8"])]
    neg = [r["mean"] for r in v1_rows if r["status"] == "usable" and r["role"] == "negative" and is_holdout(r["id8"])]
    a = auc(pos, neg)
    missed = stored["LQ-16"]["value"]["missed_zones"]
    hz = [z for z in doc["zones"] if z["holdout"]]
    miss_h = [m for m in missed if is_holdout(m[0])]
    return {"v1_all": {"auc": stored["V1"]["value"].get("auc"), "pairs": stored["V1"]["value"].get("pairs")},
            "v1_holdout": {"n_positive": len(pos), "n_negative": len(neg), "pairs": len(pos) * len(neg), "auc": a,
                           "verdict": "no usable pair" if a is None else "underpowered"},
            "lq16_screen_holdout": {"zones": len(hz), "missed": len(miss_h), "recall": None if not hz else round(1 - len(miss_h) / len(hz), 4)},
            "lq16_screen_all": {"zones": stored["LQ-16"]["value"]["zones"], "missed": stored["LQ-16"]["value"]["missed"]},
            "v7_v1_all_builds": {e: p.get("beat_fraction") for e, p in stored["V7"]["value"]["per_engine"].items()},
            "note": "V7 and the stored Comfort values cannot be restricted to the holdout without re-running v1 (pool values are per engine)"}


# --------------------------------------------------------------------------- v2 runners (need the WP9 criteria evaluator)
def _score_module():
    from . import leveling_score
    return leveling_score


def _levels_of(bid: str, evaluator, levels=V2_LEVELS) -> dict:
    ls = _score_module()
    rep = ls.score_levels(bid, levels=list(levels), evaluator=evaluator)
    return rep.s_final()


def v1_v2(evaluator=None, label_rows=None) -> dict:
    """V1 v2 on the holdout (design 3.7): AUC per level band of the criteria score S_final, positives against negatives; the fit side is informational."""
    rows = label_rows if label_rows is not None else labels()
    from . import leveling_ref as lr
    out = {}
    for side in ("holdout", "fit"):
        ids = [b["id8"] for b in _split(rows, side) if b.get("leveling_profile") in ("positive", "negative")]
        lv = {}
        for k in ids:
            try:
                lv[k] = _levels_of(k, evaluator)
            except (ImportError, RuntimeError) as exc:
                return _rec("V1v2", "V1 on criteria scores (holdout)", "not-run", {"error": str(exc)}, "", None, "D", [str(exc)])
        out[side] = v1_criteria_pure(lv, rows, side=side, excluded=lr.EXCLUDED_ANCHORS)
    h = out["holdout"]
    notes = [f"holdout: {len(h['positives'])} positive and {len(h['negatives'])} negative builds; a band is gated only with >= {V2_V1_MIN_PAIRS} pairs, so the verdict is {h['verdict']}",
             "the fit side is printed as information only (never gated); polarity: tier-A positives against negatives, one character counted once"]
    return _rec("V1v2", "V1 on criteria scores per band and polarity (holdout)", h["verdict"], out, f"AUC >= {V1_AUC} per gated band, >= {V2_V1_MIN_PAIRS} pairs", None, "D", notes)


def random_builds(engine: str, n: int):
    """``n`` random legal builds of ``engine`` (the v1 V7 generator: KB seeds, ``moves.random_legal``, seeded). Yields Build objects."""
    ctx, cands = _v7_env(engine)
    from . import moves
    for sd in range(n):
        yield moves.random_legal(cands[sd % len(cands)], random.Random(SEED + sd), ctx, steps=V7_STEPS).build


def v7_v2(evaluator=None, per_engine: int = V7_PER_ENGINE, engines=V2_V7_ENGINES, generator=None, kb_ids_of=None) -> dict:
    """V7 v2 (negative control): the median holdout KB build of an engine against random legal builds, on G. ``generator(engine, n)`` and
    ``kb_ids_of(engine)`` are injectable (tests); defaults: :func:`random_builds` and the holdout KB builds of the frozen file."""
    ls = _score_module()
    gen = generator or random_builds
    doc = holdout() if kb_ids_of is None else None
    per = {}
    for eng in engines:
        ids = kb_ids_of(eng) if kb_ids_of else sorted(k for k, b in doc["builds"].items() if b["holdout"] and b["engine"] == eng)
        try:
            kb = [ls.score_levels(k, evaluator=evaluator).G for k in ids]
            rnd = [ls.score_levels(b, evaluator=evaluator, engine=eng).G for b in gen(eng, per_engine)]
        except (ImportError, RuntimeError) as exc:
            return _rec("V7v2", "V7 on G (holdout)", "not-run", {"error": str(exc)}, "", None, "D", [str(exc)])
        per[eng] = beat_fraction(kb, rnd)
    verdict = v7_verdict(per)
    notes = [f"{e}: the median holdout KB build (n={p.get('n_kb')}) beats {p.get('beat_fraction')} of {p.get('n_random')} random legal builds on G" for e, p in per.items() if p.get("status") == "ok"]
    return _rec("V7v2", "V7 negative control on G (holdout KB builds)", verdict, {"per_engine": per, "per_engine_requested": per_engine}, f"median KB beats >= {V2_V7_MIN_BEAT:.0%} of random builds per engine", 0.2, "D", notes)


def v11_v2(evaluator=None, builds=None) -> dict:
    """V11 v2: a one-level token dip (AoE or self-heal injected at character level 1, :func:`_inject`) moves G by less than 3 points."""
    from . import buildmodel as bm
    ls = _score_module()
    rows = []
    for bid, (lo, hi) in sorted((builds or V11_BUILDS).items()):
        try:
            base_b = bm.load(bid)
            g0 = ls.score_levels(base_b, evaluator=evaluator, engine=None).G
            for kind in ("aoe", "heal"):
                rows.append({"id8": bid, "kind": kind, "G_base": g0, "G_injected": ls.score_levels(_inject(base_b, kind), evaluator=evaluator).G})
        except (ImportError, RuntimeError) as exc:
            return _rec("V11v2", "V11 token dip on G", "not-run", {"error": str(exc)}, "", None, "D", [str(exc)])
    r = token_dip_check(rows)
    return _rec("V11v2", "V11 token dip on G", r["verdict"], r, f"|delta G| < {V2_V11_MAX_DELTA_G} points", None, "D",
                [f"moved too much: {r['moved_too_much'] or 'none'}"])


def lq16_v2(evaluator=None) -> dict:
    """LQ-16 v2: recall of the holdout dead zones (Comfort-v1 dead runs, frozen by WP0) by the dead zones of ``leveling_score`` (S_final < 45)."""
    ls = _score_module()
    doc = holdout()
    found = {}
    for k in sorted({z["unit_key"] for z in doc["zones"]}):
        try:
            found[k] = [tuple(z["levels"]) for z in ls.score_levels(k, levels=list(V2_LEVELS), evaluator=evaluator).dead_zones]
        except (ImportError, RuntimeError) as exc:
            return _rec("LQ16v2", "Dead-zone recall (holdout)", "not-run", {"error": str(exc)}, "", None, "D", [str(exc)])
    h = dead_zone_recall([z for z in doc["zones"] if z["holdout"]], found)
    a = dead_zone_recall(doc["zones"], found)
    notes = [f"holdout zones n={h['n']} (underpowered below {V2_LQ16_MIN_N}), recall {h['recall']}; all {a['n']} zones recall {a['recall']} (printed, not gated)"]
    return _rec("LQ16v2", "Dead-zone recall on the holdout", h["verdict"], {"holdout": h, "all": a}, f"recall >= {V2_LQ16_MIN_RECALL:.0%} of the holdout dead zones", None, "D", notes)


def lq3a_v2(build_refs=None) -> dict:
    """LQ-3a replaced by the per-checkpoint ``legal_at_level`` gate, run on the builds given (default: the two V11 KB builds). The Maetrim fixture of
    LQ-3a is a .DDOBuild import that has no race in the snapshot path (``race.unknown``), so it is not used here (listed in the NOTES)."""
    from . import buildmodel as bm
    refs = list(build_refs) if build_refs else sorted(V11_BUILDS)
    out = {}
    for r in refs:
        out[Path(str(r)).name] = legal_at_levels(bm.load(str(r)))
    n_illegal = sum(len(v["illegal"]) for v in out.values())
    return _rec("LQ3av2", "legal_at_level gate (replaces LQ-3a)", "report-only", out, "a ledger-only check is unsatisfiable for retrained builds; the gate judges each checkpoint", None, "E",
                [f"{sum(v['n_checked'] for v in out.values())} checkpoint checks, {n_illegal} illegal; an illegal level caps S_final at 40"])


def v10_v2() -> dict:
    r = post_u814_labels()
    return _rec("V10v2", "V10 post-U81.4 labels", r["verdict"] if r["verdict"] != "report-only" else "not-run", r,
                f">= {V2_V10_MIN_LABELS} post-U81.4 labels", None, "D",
                f"{r['n']} usable post-U81.4 positive / negative labels (need {r['need']}); the collection worklist is src#maint-round7-collection")


TESTS_V2 = {"V1v2": lambda ev: v1_v2(ev), "V7v2": lambda ev: v7_v2(ev), "V11v2": lambda ev: v11_v2(ev), "LQ16v2": lambda ev: lq16_v2(ev),
            "LQ3av2": lambda ev: lq3a_v2(), "V10v2": lambda ev: v10_v2()}


def run_v2(only=None, evaluator=None) -> dict:
    """Run the v2 tests (holdout only); each record carries its seconds. A test that cannot run says why instead of passing."""
    t00 = time.time()
    out = {}
    for n in [n for n in TESTS_V2 if not only or n in only]:
        t0 = time.time()
        try:
            out[n] = TESTS_V2[n](evaluator)
        except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
            out[n] = _rec(n, n, "not-run", {"error": f"{type(exc).__name__}: {exc}"}, "", None, "", f"harness error: {exc}")
        out[n]["seconds"] = round(time.time() - t0, 1)
    try:
        base = v1_holdout_baseline()
    except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
        base = {"error": str(exc)}
    return {"harness_version": HARNESS_VERSION, "holdout_consistent": not holdout_consistent(), "results": out, "v1_baseline_on_holdout": base,
            "aggregator_selfcheck": aggregator_selfcheck(),
            "seconds": round(time.time() - t00, 1)}


def aggregator_selfcheck() -> dict:
    """The aggregator against the WP0 fixture ``leveling_report.json`` (an exact application of design 3.4) and its speed: no engine needed."""
    fx = ROOT / "tests" / "engine" / "fixtures" / "r7_contracts" / "leveling_report.json"
    if not fx.exists():
        return {"status": "fixture absent"}
    ls = _score_module()
    rep = json.loads(fx.read_text(encoding="utf-8"))
    t0 = time.perf_counter()
    sf = {}
    for lv in rep["levels"]:
        lc = {"level": lv["level"], "role": "melee", "results": {k: dict(v, key=k, flags=[]) for k, v in lv["criteria"].items()}}
        sf[lv["level"]] = ls.level_score(lc, "melee").S_final
    dt = time.perf_counter() - t0
    a = ls.aggregate_scores(sf)
    return {"status": "ok", "levels": len(sf), "seconds_per_level": round(dt / len(sf), 5),
            "max_abs_diff_vs_fixture": round(max(abs(a["G"] - rep["G"]), abs(a["G_r"] - rep["G_r"]), abs(a["G_min_band"] - rep["G_min_band"]), abs(a["G_uniform"] - rep["G_uniform"])), 4),
            "G": round(a["G"], 3), "G_r": round(a["G_r"], 3), "G_min_band": round(a["G_min_band"], 3)}


def render_eval(doc: dict) -> str:
    """Markdown of the v2 evaluation (``src#maint-round7-leveling-v2-eval``)."""
    L = ["# Leveling v2 evaluation (round 7 WP10)", "",
         "Generated by `python3 -m ddoengine.leveling_validate --v2 --eval-report`. All v2 results are on the frozen holdout (`validation/leveling-holdout.json`, rule "
         "`sha1(unit_key) % 3 == 0`); the fit side is information only. Evidence letter D throughout (monster model is a placeholder).", "",
         f"Holdout file and rule agree: {doc['holdout_consistent']}.", "", "## v2 tests", "", "| test | verdict | threshold | seconds |", "|---|---|---|---|"]
    for k, r in doc["results"].items():
        L.append(f"| {k} | {r['verdict']} | {r['threshold'] or '-'} | {r.get('seconds', '-')} |")
    for k, r in doc["results"].items():
        L += ["", f"### {k}: {r['name']}", ""] + [f"- {n}" for n in r["notes"]]
    L += ["", "## Aggregator self-check (WP0 fixture, no engine)", "", "```json", json.dumps(doc.get("aggregator_selfcheck", {}), indent=1, sort_keys=True), "```"]
    L += ["", "## What is and is not measured yet", "",
          "- The nine criteria and the role criteria come from `leveling_criteria` (WP9), which is merged after this package. Until then V1v2, V7v2, V11v2 and LQ16v2 "
          "report `not-run` with the missing-module reason: no number is invented. After the merge run `python3 -m ddoengine.leveling_validate --v2 --eval-report`.",
          "- The holdout has 40 builds and 8 dead zones. The V1 polarity set on the holdout is tiny (see the v1 block below: 2 usable positives, no usable negative under v1), so V1v2 "
          "is expected to be `underpowered` (< 40 pairs per band), never `pass`.",
          "- Targets on the holdout (design 1.2 E): KB median beats >= 80 % of random legal builds on G for caster, melee-swf, melee-twf (v1 on all builds: 26 / 63 / 37 %); "
          "dead-zone recall >= 80 %; one-level token dip < 3 points of G."]
    b = doc.get("v1_baseline_on_holdout", {})
    L += ["", "## v1 Comfort index on the same holdout (before)", "", "```json", json.dumps(b, indent=1, sort_keys=True, default=str), "```", ""]
    return "\n".join(L)


# --------------------------------------------------------------------------- driver
TESTS = {"V1": lambda w: v1(w), "V2": lambda w: v2(), "V3": lambda w: v3(), "V4": lambda w: v4(w), "V5": lambda w: v5(), "V6": lambda w: v6(),
         "V7": lambda w: v7(w), "V8": lambda w: v8(w), "V9": lambda w: v9(w), "V10": lambda w: v10(), "V11": lambda w: v11(), "V12": lambda w: v12(w),
         "V13": lambda w: v13(), "LQ-16": lambda w: lq16(w)}


def rung(results: dict) -> dict:
    """The trust rung the results justify (design 4 ladder). Pure function of the records."""
    g = lambda k: (results.get(k) or {}).get("verdict")   # noqa: E731
    t0 = g("V2") == "pass" and g("V5") == "pass"
    powered = g("V1") in ("pass", "fail") or g("V10") in ("pass", "fail")
    t1 = t0 and all(g(k) == "pass" for k in ("V6", "V9", "V11", "V12")) and powered
    t2 = t1 and g("V1") == "pass" and g("V7") == "pass"
    justified = "T2" if t2 else "T1" if t1 else "T0" if t0 else "below T0"
    reasons = []
    if not t0:
        reasons.append("the T0 precondition (V2 and V5 pass) is not met as written: " + ", ".join(f"{k} = {g(k)}" for k in ("V2", "V5")))
    if not powered:
        reasons.append("no POWERED test (V1 needs >= 40 pairs, V10 needs >= 10 new labels): the ladder stops below T1")
    for k in ("V6", "V9", "V11", "V12"):
        if g(k) != "pass":
            reasons.append(f"{k} = {g(k)} (T1 needs pass)")
    return {"strict_ladder": justified, "operating": "T0", "reasons": reasons,
            "note": "v1 ships report-only (T0) by the maintainer's decision of 2026-11-07; 'strict_ladder' is what the results alone justify"}


def _stamp() -> str:
    try:
        from . import leveling_ref as lr
        return lr.stamp()
    except Exception:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
        return ""


def run(only=None, workers: int = 8, write: bool = False) -> dict:
    t00 = time.time()
    out = {}
    for n in [n for n in TESTS if not only or n in only]:
        t0 = time.time()
        try:
            out[n] = TESTS[n](workers)
        except Exception as exc:  # noqa: BLE001 - a failing build is reported in the result row, never aborts the harness
            import traceback
            out[n] = _rec(n, n, "not-run", {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-1500:]}, "", None, "", f"harness error: {exc}")
        out[n]["seconds"] = round(time.time() - t0, 1)
        print(f"{n}: {out[n]['verdict']} ({out[n]['seconds']} s)", file=sys.stderr, flush=True)
    results = out
    if write and only and RESULTS_PATH.exists():
        try:
            results = dict(json.loads(RESULTS_PATH.read_text(encoding="utf-8")).get("results", {}), **out)
        except ValueError:
            pass
    doc = {"harness_version": HARNESS_VERSION, "pins": pins(), "results": results, "rung": rung(results), "seconds": round(time.time() - t00, 1), "stamp": _stamp()}
    if write:
        RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        RESULTS_PATH.write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return doc


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ddoengine.leveling_validate", description="Validation harness V1..V13 of the solo-leveling QoL metric.")
    ap.add_argument("--freeze", action="store_true", help="write validation/leveling-pins.json (thresholds, before the first run)")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--only", default="", help="comma list, e.g. V1,V7")
    ap.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    ap.add_argument("--write", action="store_true", help="store the results in validation/leveling-results.json")
    ap.add_argument("--report", action="store_true", help="write src#maint-leveling-qol-validation from the stored results")
    ap.add_argument("--v2", action="store_true", help="run the leveling v2 tests on the frozen holdout (needs leveling_criteria; --only V1v2,V7v2,V11v2,LQ16v2,LQ3av2,V10v2)")
    ap.add_argument("--eval-report", action="store_true", help="with --v2: write src#maint-round7-leveling-v2-eval")
    a = ap.parse_args(argv)
    if a.v2:
        doc = run_v2({x.strip() for x in a.only.split(",") if x.strip()} or None)
        print(json.dumps({k: v["verdict"] for k, v in doc["results"].items()}, indent=1))
        if a.eval_report:
            EVAL_PATH.parent.mkdir(parents=True, exist_ok=True)
            EVAL_PATH.write_text(render_eval(doc), encoding="utf-8")
            print(EVAL_PATH)
        return 0
    if a.freeze:
        print(freeze())
    if a.run:
        doc = run({x.strip() for x in a.only.split(",") if x.strip()} or None, a.workers, a.write)
        print(json.dumps({k: {"verdict": v["verdict"], "chance_pass": v["chance_pass"]} for k, v in doc["results"].items()}, indent=1))
        print(json.dumps(doc["rung"], indent=1))
    if a.report:
        REPORT_PATH.write_text(render_report(json.loads(RESULTS_PATH.read_text(encoding="utf-8"))), encoding="utf-8")
        print(REPORT_PATH)
    return 0


def _fmt(x, nd: int = 3):
    if x is None:
        return "n/a"
    if isinstance(x, float):
        return f"{x:.{nd}g}" if abs(x) < 1e-3 and x != 0 else f"{x:.{nd}f}".rstrip("0").rstrip(".")
    return str(x)


def _headline(k: str, r: dict) -> str:
    """One short value string per test for the summary table."""
    v = r.get("value") or {}
    try:
        if k == "V1":
            return f"AUC {v['auc']} ({v['n_positive']} v {v['n_negative']}, {v['pairs']} pairs), p {v['permutation_p']}"
        if k == "V2":
            return f"{v['ok']}/{v['n']} exact"
        if k == "V3":
            return f"C_lo(20) - C_lo(19) = {_fmt(v['c20_minus_c19'])}"
        if k == "V4":
            return f"{v['concordant']}/{v['pairs']} concordant, Spearman {v['spearman_power_rank']}"
        if k == "V5":
            return f"feats {v['feat_equal']}/{v['distinct_levels']}, class {v['class_order_equal']}/{v['distinct_levels']}, abilities {v['ability_raises_equal']}/{v['distinct_levels']}, AP over budget {len(v['ap_over_budget'])}"
        if k == "V6":
            return f"{v['ok']}/{v['items']} within +-1 ({v['tested']} testable)"
        if k == "V7":
            return "; ".join(f"{e} {p['beat_fraction']:.0%}" for e, p in v["per_engine"].items() if p.get("status") == "ok")
        if k == "V8":
            return f"{v['above_margin']}/5 above median + MAD ({v['above_median']}/5 above median)"
        if k == "V9":
            return f"gear rho {v['spearman_none_vs_cannith']} (n {v['n_builds']}); order: not testable"
        if k == "V11":
            return "flipped to ok: " + (", ".join(f"{b}/{kind}" for b, kind in v["flipped"]) or "none") + f"; vacuous: {', '.join(v['vacuous']) or 'none'}"
        if k == "V12":
            return "guard live on " + ", ".join(f"{e} ({'ok' if g['ok'] else 'MISS'})" for e, g in v["guard_live"].items())
        if k == "LQ-16":
            return f"{v['missed']}/{v['zones']} dead zones missed ({_fmt(v['miss_rate'])})"
    except (KeyError, TypeError):
        pass
    return "see details" if not v.get("error") else "error: " + str(v["error"])[:80]


def _detail_V1(w, v: dict) -> None:
    """Detail section of test V1 of the validation report."""
    w("")
    w("| Build | Role | Engine | Reference | Comfort mean | Post-U81.4 |")
    w("|---|---|---|---|---|---|")
    for row in v["rows"]:
        post_81_4 = "yes" if not row.get("pre_81_4") else "no"
        w(f"| {row['id8']} | {row['role']} | {row.get('engine', '')} | {row.get('ref_status', row['status'])} | {row.get('mean', row.get('reason', ''))} | {post_81_4} |")
    w("")
    w("Excluded: " + "; ".join(f"{b} ({why})" for b, why in sorted(v["excluded"].items())) + ".")

def _detail_V2(w, v: dict) -> None:
    """Detail section of test V2 of the validation report."""
    w("")
    w("| Build | Expected | Ledger | OK |")
    w("|---|---|---|---|")
    for row in v["rows"]:
        w(f"| {row['id8']} | {'/'.join(map(str, row['expected']))} | {row['ledger']} | {'yes' if row['ok'] else 'NO'} |")

def _detail_V3(w, v: dict) -> None:
    """Detail section of test V3 of the validation report."""
    w("")
    w("C_lo by checkpoint: " + ", ".join(f"{L_}: {_fmt(c)}" for L_, c in v["comfort_lo"].items() if c is not None) + ".")

def _detail_V4(w, v: dict) -> None:
    """Detail section of test V4 of the validation report."""
    w("")
    w("| Author rank | Build | Engine | Reference | Comfort mean levels 1-6 |")
    w("|---|---|---|---|---|")
    for row in sorted(v["rows"], key=lambda x: x["author_rank"]):
        w(f"| {row['author_rank']} | {row['id8']} | {row['engine']} | {row['ref_status']} | {row['mean']} |")

def _detail_V6(w, v: dict) -> None:
    """Detail section of test V6 of the validation report."""
    w("")
    w("| Item | Community | Ledger (median of KB probes) | Distance | Probes | Status |")
    w("|---|---|---|---|---|---|")
    for row in v["rows"]:
        if row["status"] == "untested":
            w(f"| {row['id']} | {row['community'][0]}-{row['community'][1]} | - | - | none | untestable: {row['reason']} |")
        else:
            w(f"| {row['id']} | {row['community'][0]}-{row['community'][1]} | {row['ledger_median']} | {row['distance']} | " + ", ".join(f"{b}:{x}" for b, x in row["builds"].items()) + f" | {row['status']} |")

def _detail_V7(w, v: dict) -> None:
    """Detail section of test V7 of the validation report."""
    w("")
    w("| Engine | Pool | KB builds | Random builds | KB median | Random median (p10-p90) | KB median beats | Pass |")
    w("|---|---|---|---|---|---|---|---|")
    for e, p in v["per_engine"].items():
        if p.get("status") == "ok":
            w(f"| {e} | {p['pool_status']} | {p['n_kb']} | {p['n_random']} (errors {p['n_errors']}) | {p['kb_median']} | {p['random_median']} ({p['random_p10']}-{p['random_p90']}) | {p['beat_fraction']:.0%} | {'yes' if p['pass'] else 'NO'} |")
        elif p.get("status") == "self_reference":
            w(f"| {e} | self (not counted) | {p['n_kb']} | {p['n_random']} (errors {p['n_errors']}) | {p['kb_median']} | {p['random_median']} ({p['random_p10']}-{p['random_p90']}) | {p['beat_fraction']:.0%} | n/a |")
        else:
            w(f"| {e} | | {p.get('n_kb')} | {p.get('n_random')} | no data | | | |")

def _detail_V8(w, v: dict) -> None:
    """Detail section of test V8 of the validation report."""
    w("")
    w("| Build | Engine | Own mean 1-12 | Pool median | MAD | Above median | Above median + MAD | Reaper verdict |")
    w("|---|---|---|---|---|---|---|---|")
    for row in v["rows"]:
        w(f"| {row['id8']} | {row['engine']} | {row.get('own')} | {row.get('pool_median', '')} | {row.get('pool_mad', '')} | {row.get('above_median', '')} | {row.get('above_median_plus_mad', '')} | {row.get('reaper_verdict', '')} |")

def _detail_V9(w, v: dict) -> None:
    """Detail section of test V9 of the validation report."""
    w("")
    w("Per-engine Spearman (gear none v cannith): " + ", ".join(f"{e} {x}" for e, x in v["per_engine_rho"].items()) + ".")

def _detail_V11(w, v: dict) -> None:
    """Detail section of test V11 of the validation report."""
    w("")
    w("| Build | Engine | Reference | Base mean_lo (target) | Injection | mean_lo | Delta | Ledger level (moved) | Reaches ok |")
    w("|---|---|---|---|---|---|---|---|---|")
    for row in v["rows"]:
        for kind, inj in row["injections"].items():
            w(f"| {row['id8']} | {row['engine']} | {row['reference_status']} | {row['base']['mean_lo']} ({row['base']['target']}), pass {row['base']['pass']} | {kind} | {inj.get('mean_lo')} | {inj.get('delta')} | {inj.get('ledger_level')} ({inj.get('ledger_moved')}) | {inj.get('pass')} |")

def _detail_V12(w, v: dict) -> None:
    """Detail section of test V12 of the validation report."""
    w("")
    w("| Engine | Pool | Levels 1-12 where `ehp` has no signal | `clear` | Guard live on a pool build |")
    w("|---|---|---|---|---|")
    for e, p in v["per_engine"].items():
        g = v["guard_live"].get(e)
        guard = ("ok (" + g["build"] + ")") if g and g["ok"] else ("MISS" if g else "no gate (pool < 5)")
        w(f"| {e} | {p['pool']} | {p['no_signal_levels']['ehp'] or 'none'} | {p['no_signal_levels']['clear'] or 'none'} | {guard} |")

def _detail_LQ_16(w, v: dict) -> None:
    """Detail section of test LQ-16 of the validation report."""
    w("")
    w("| Engine | Builds | Dead zones (>= 2 levels) found by full | Missed by screen | Miss rate |")
    w("|---|---|---|---|---|")
    for e, p in v["per_engine"].items():
        w(f"| {e} | {p['builds']} | {p['zones']} | {p['missed']} | {_fmt(p['miss_rate'])} |")
    if v["missed_zones"]:
        w("")
        w("Missed zones: " + ", ".join(f"{b} ({e}) {z[0]}-{z[1]}" for b, e, z in v["missed_zones"]) + ".")

def _report_bottom_line(w, doc: dict, res: dict, rg: dict, order: list) -> None:
    """Report sections: title, status and section 1 (bottom line)."""
    w("# Solo-leveling QoL: validation V1 to V13 (work item W-E)")
    w("")
    w(f"Status: results of the harness `ddoengine/leveling_validate.py` (harness version {doc['harness_version']}, reference stamp `{doc.get('stamp', '')}`), "
      "generated by `python3 -m ddoengine.leveling_validate --run --write` then `--report`. Design: `src#maint-leveling-qol` section 4; acceptance LQ-10, LQ-11, LQ-16. "
      "Every threshold is a constant pinned in `validation/leveling-pins.json` BEFORE the first run (drift test `tests/engine/test_leveling_validate.py`); "
      "no parameter of the metric was tuned to make a test pass. Evidence letters as in the design (E exact rule, M modelled, C community-reported or calibrated, D assumption).")
    w("")
    w("## 1. Bottom line")
    w("")
    w(f"* **Trust rung the results justify: `{rg['strict_ladder']}`** by the strict ladder of the design; **operating rung: `{rg['operating']}` (report-only)**, as decided by the owner on 2026-11-07. "
      "No constraint and no objective use is allowed; `evaluate_levels` downgrades such a request and says so.")
    for x in rg["reasons"]:
        w(f"  * {x}")
    fails = [k for k in order if (res.get(k) or {}).get("verdict") == "fail"]
    if fails:
        w("* **Failed tests (reported, not hidden):** " + "; ".join(f"{k} ({_headline(k, res[k])})" for k in fails) + ".")
    w("* V1, the only label-based test able to unlock a rung, is **UNDERPOWERED**: its usable set is far below the 40 pairs the design asks for, "
      "and its chance-pass probability on random labels is printed below. Nothing about leveling quality can be claimed from it, in either direction.")
    w("* Everything the metric reports is a relative index (`no_monster_reference`): 1.0 means as strong as the typical Leveling-tagged KB build of the same engine, not comfortable in the game.")
    w("")


def _report_result_table(w, res: dict, order: list) -> None:
    """Report section 2: one row per test."""
    w("## 2. Result table")
    w("")
    w("| Test | What | Value | Threshold | Verdict | Chance-pass |")
    w("|---|---|---|---|---|---|")
    for k in order:
        r = res.get(k)
        if not r:
            w(f"| {k} | not run | | | not-run | |")
            continue
        ch = r.get("chance_pass")
        chs = "n/a" if ch is None else (ch if isinstance(ch, str) else (f"{ch:.1e}" if ch < 1e-3 else f"{ch:.1%}"))
        w(f"| {k} | {r['name']} | {_headline(k, r)} | {r['threshold']} | **{r['verdict']}** | {chs} |")
    w("")
    w("Verdicts: `pass` and `fail` apply a pre-registered criterion; `underpowered` means the test cannot fail or cannot gate with the data we have; `report-only` is never a gate by design (V3, V4, V8); "
      "`partial` means one of two criteria was measured and met, the other cannot be tested in v1; `not-run` says why.")
    w("")


def _report_tail(w, res: dict) -> None:
    """Report sections 4 to 7: negative control, screen versus full, what is established, how to reproduce."""
    w("")
    w("## 4. Negative control (V7, LQ-11) in one line")
    w("")
    v7r = res.get("V7")
    if v7r and v7r["verdict"] in ("pass", "fail"):
        w("; ".join(f"{e}: {p['beat_fraction']:.0%}" for e, p in v7r["value"]["per_engine"].items() if p.get("status") == "ok")
          + f" of random legal builds are beaten by the median Leveling-tagged KB build (threshold {V7_MIN_BEAT:.0%}, verdict **{v7r['verdict']}**). "
          "Reported, cannot gate alone: the random builds start from KB seeds and Comfort is HP-dominated at low levels.")
    else:
        w("not run.")
    w("")
    w("## 5. Screen versus full (LQ-16) in one line")
    w("")
    l16 = res.get("LQ-16")
    if l16 and l16["verdict"] != "not-run":
        w(f"{l16['value']['missed']} of {l16['value']['zones']} dead zones of length >= 2 found by the full tier are missed by the screen tier "
          f"({_fmt(l16['value']['miss_rate'])}; limit {LQ16_MAX_MISS:.0%}), verdict **{l16['verdict']}**; per engine in the table above.")
    else:
        w("not run.")
    w("")
    w("## 6. What is and is not established")
    w("")
    w("* Established (E): the milestone ledger reproduces the exact Magical Ambush levels (V2), the real class order and ability raises of the Maetrim file (V5 b), and its heroic AP budget (V5 d).")
    w("* Not established: that Comfort ranks community-good levelers above community-bad ones (V1 underpowered, V8 and V4 report-only), that a token AoE or self-heal cannot game it (see V11), "
      "or that the order and gear choices do not drive it (V9: the AP-order half is untestable in v1).")
    if (res.get("V7") or {}).get("verdict") == "fail":
        w("* **V7 fails on every counted engine** (the median Leveling-tagged KB build beats 26 % to 63 % of random legal builds, against the 80 % asked): Comfort, as built, does not separate "
          "the builds players level with from random legal builds of the same engine. The design predicted this risk (random builds start from KB seeds and Comfort is HP-dominated while the early-damage proxy has little spread); "
          "it is a reason for the metric to stay report-only, not a reason to retune it here.")
    if (res.get("V11") or {}).get("verdict") == "fail":
        w("* **V11 fails**: a one-level Wizard dip at level 1 (Acid Spray) lifts the negative-labelled b02b4037 across the `ok` line. That build sits on a `self` reference (shape only), so part of the move is the self-normalisation, "
          "but the metric is gameable by a token AoE as measured. The second build, 2bc5ea30, already passes `ok` before any injection (its label says it is weak: V1 sees the same), so the literal criterion is vacuous there.")
    if (res.get("V5") or {}).get("verdict") == "fail":
        w("* **V5 (a) fails** (feat multiset equal on 2 of 34 distinct levels, 94 % asked): the author of the Maetrim file retrained feats along the way, so truncating the final feat list cannot reproduce the real snapshots. "
          "Class order, ability raises, legality and the AP budget (b, c, d) are met. The T0 precondition `V2 and V5 pass` is therefore not met as written.")
    w("* Label limits: 17 of the 19 tier-A labels predate U81.4; the usable V1 set is 9 builds; four label builds sit on engines whose pool is below 3 and are shape-only.")
    w("* What would raise the rung: V10 (at least 10 post-U81.4 labels with level, difficulty and deaths or clear time) and a widened pool rule (design Q6); then V1 with at least 40 pairs.")
    w("")
    w("## 7. Reproduce")
    w("")
    w("```")
    w("PYTHONIOENCODING=utf-8 PYTHONPATH=. python3 -m ddoengine.leveling_validate --run --write   # about 15 minutes on 8 cores, pool caches warm")
    w("PYTHONIOENCODING=utf-8 PYTHONPATH=. python3 -m ddoengine.leveling_validate --report         # rewrites this file")
    w("PYTHONIOENCODING=utf-8 PYTHONPATH=. python3 -m unittest tests.engine.test_leveling_validate")
    w("```")
    w("")



_DETAIL_WRITERS = {
    "V1": _detail_V1,
    "V2": _detail_V2,
    "V3": _detail_V3,
    "V4": _detail_V4,
    "V6": _detail_V6,
    "V7": _detail_V7,
    "V8": _detail_V8,
    "V9": _detail_V9,
    "V11": _detail_V11,
    "V12": _detail_V12,
    "LQ-16": _detail_LQ_16,
}


def render_report(doc: dict) -> str:
    res, rg = doc["results"], doc["rung"]
    order = ["V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9", "V10", "V11", "V12", "V13", "LQ-16"]
    L = []
    w = L.append
    _report_bottom_line(w, doc, res, rg, order)
    _report_result_table(w, res, order)
    w("## 3. Details per test")
    for k in order:
        r = res.get(k)
        if not r:
            continue
        w("")
        w(f"### {k}. {r['name']}  ({r['verdict']}, evidence {r.get('ev') or '-'}, {r.get('seconds', 0)} s)")
        w("")
        for n in r["notes"]:
            w(f"* {n}")
        v = r.get("value") or {}
        writer = _DETAIL_WRITERS.get(k)
        if writer is not None:
            writer(w, v)
    _report_tail(w, res)
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
