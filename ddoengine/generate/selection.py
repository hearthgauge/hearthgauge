"""Pareto machinery and choice of the picks: dominance, NSGA-II survivor selection, hypervolume, finalists, role rankings and
``select_proposals``. Pure functions over entry dicts; depends on ``params`` only."""
from __future__ import annotations

import collections
import math

from .. import moves
from .params import EPS_DEDUP, LAMBDA_VIOLATION, LOWGEAR_FLOOR, MIN_PICK_DISTANCE, NICHE_MAX, REFUSALS_PER_CHARACTER, ROLES, STURDY_FLOOR


def fscore(res: dict) -> float:
    """Local search quantity ``W_mid - 3 x violation`` (design 4.3, D12)."""
    return float(res["scalar"]) - LAMBDA_VIOLATION * float(res["violation"])


def _vec(res: dict, mode: str) -> list:
    v = res["vector_lo" if mode == "lo" else "vector"]
    return [0.0 if x is None else float(x) for x in v]


def _objective_index(res: dict, name: str) -> int:
    order = list(res.get("order") or ("dps", "ehp", "gear"))
    return order.index(name) if name in order else 0


def _improvised(cand) -> bool:
    return bool(moves.improvised_components(cand))


def _niche(cand) -> tuple:
    """Niche key of design 9.2 C: (class split signature, frozenset of main trees: class / racial / universal with >= 6 AP)."""
    b = cand.build
    ap = collections.Counter()
    for e in b.enhancements or []:
        ap[e.get("tree")] += int(e.get("ap") or 0)
    return (tuple(sorted((b.class_levels or {}).items())), frozenset(t for t, v in ap.items() if v >= 6))


# --------------------------------------------------------------------------- dominance, ranking, hypervolume
def entry_dominates(a: dict, b: dict, mode: str = "lo") -> bool:
    """Deb constrained domination on entries: feasible beats infeasible, infeasible compare by violation, feasible by Pareto
    on ``vector_lo`` (``mode="lo"``) or ``vector`` (``mode="mid"``), all objectives maximised."""
    ra, rb = a["res"], b["res"]
    fa, fb = bool(ra["feasible"]), bool(rb["feasible"])
    if fa != fb:
        return fa
    if not fa:
        return ra["violation"] < rb["violation"]
    va, vb = _vec(ra, mode), _vec(rb, mode)
    return all(x >= y for x, y in zip(va, vb)) and any(x > y for x, y in zip(va, vb))


def nondominated_sort(entries: list, mode: str = "lo") -> list:
    """Fast non-dominated sort (Deb): list of fronts, each a list of entries in input order."""
    n = len(entries)
    dominated_by = [[] for _ in range(n)]
    count = [0] * n
    feas = [bool(e["res"]["feasible"]) for e in entries]
    viol = [e["res"]["violation"] for e in entries]
    vec = [_vec(e["res"], mode) if f else None for e, f in zip(entries, feas)]

    def dom(i, j):      # entry_dominates(entries[i], entries[j], mode) on the vectors read once
        if feas[i] != feas[j]:
            return feas[i]
        if not feas[i]:
            return viol[i] < viol[j]
        a, b = vec[i], vec[j]
        return all(x >= y for x, y in zip(a, b)) and any(x > y for x, y in zip(a, b))
    for i in range(n):
        for j in range(i + 1, n):
            if dom(i, j):
                dominated_by[i].append(j)
                count[j] += 1
            elif dom(j, i):
                dominated_by[j].append(i)
                count[i] += 1
    fronts, current = [], [i for i in range(n) if count[i] == 0]
    while current:
        fronts.append([entries[i] for i in current])
        nxt = []
        for i in current:
            for j in dominated_by[i]:
                count[j] -= 1
                if count[j] == 0:
                    nxt.append(j)
        current = sorted(nxt)
    return fronts


def crowding(front: list, mode: str = "lo") -> dict:
    """NSGA-II crowding distance per fingerprint within one front (boundary members get infinity)."""
    out = {e["cand"].fp: 0.0 for e in front}
    if len(front) <= 2:
        return {k: math.inf for k in out}
    vecs = {e["cand"].fp: _vec(e["res"], mode) for e in front}
    for m in range(len(next(iter(vecs.values())))):
        order = sorted(front, key=lambda e: (vecs[e["cand"].fp][m], e["cand"].fp))
        lo, hi = vecs[order[0]["cand"].fp][m], vecs[order[-1]["cand"].fp][m]
        if hi - lo <= 1e-12:
            continue        # an objective constant across the front has no boundary: it must not hand out infinities (loop 91)
        out[order[0]["cand"].fp] = out[order[-1]["cand"].fp] = math.inf
        for k in range(1, len(order) - 1):
            out[order[k]["cand"].fp] += (vecs[order[k + 1]["cand"].fp][m] - vecs[order[k - 1]["cand"].fp][m]) / (hi - lo)
    return out


def rank_and_crowd(entries: list, mode: str = "lo") -> tuple:
    """``(fronts, {fp: (rank, crowding)})`` for a set of entries."""
    fronts = nondominated_sort(entries, mode)
    info = {}
    for r, f in enumerate(fronts):
        cr = crowding(f, mode)
        for e in f:
            info[e["cand"].fp] = (r, cr[e["cand"].fp])
    return fronts, info


def _hv2(points: list) -> float:
    pts = sorted(points, key=lambda p: (-p[0], -p[1]))
    hv, ymax = 0.0, 0.0
    for i, (x, y) in enumerate(pts):
        ymax = max(ymax, y)
        nx = pts[i + 1][0] if i + 1 < len(pts) else 0.0
        hv += (x - nx) * ymax
    return hv


def hypervolume(points: list) -> float:
    """Exact hypervolume (maximisation, reference point at the origin) of 1 to 3 dimensional points."""
    pts = [tuple(p) for p in points if all(v > 0 for v in p)]
    if not pts:
        return 0.0
    d = len(pts[0])
    if d == 1:
        return max(p[0] for p in pts)
    if d == 2:
        return _hv2(pts)
    if d != 3:
        raise ValueError("hypervolume supports 1 to 3 objectives. Fix: reduce the objective vector.")
    pts.sort(key=lambda p: -p[2])
    hv = 0.0
    for i, p in enumerate(pts):
        nz = pts[i + 1][2] if i + 1 < len(pts) else 0.0
        hv += (p[2] - nz) * _hv2([(q[0], q[1]) for q in pts[:i + 1]])
    return hv


def hv_points(entries: list, mode: str = "lo") -> list:
    """Hypervolume input of feasible ``entries``: their objective vectors with the inactive objectives dropped. An objective that is ``None`` in
    a vector (the gear objective when ``weights[2] == 0``) is not an objective of the run; reading it as 0.0 would empty :func:`hypervolume`."""
    raw = [e["res"]["vector_lo" if mode == "lo" else "vector"] for e in entries if e["res"]["feasible"]]
    keep = [m for m in range(len(raw[0])) if all(v[m] is not None for v in raw)] if raw else []
    return [tuple(float(v[m]) for m in keep) for v in raw]


def pareto_front(entries: list, mode: str = "lo") -> list:
    """Feasible non-dominated entries (unique fingerprints), ordered by descending ``scalar_lo`` then fingerprint."""
    feas = [e for e in entries if e["res"]["feasible"]]
    feas.sort(key=lambda e: (-_vec(e["res"], mode)[0], e["cand"].fp))
    front = []
    for e in feas:
        if not any(entry_dominates(f, e, mode) for f in front):
            front = [f for f in front if not entry_dominates(e, f, mode)] + [e]
    front.sort(key=lambda e: (-e["res"]["scalar_lo"], e["cand"].fp))
    return front


def select_survivors(entries: list, size: int, mode: str, *, stats: collections.Counter | None = None) -> list:
    """(mu + lambda) survivor selection of design 9.2 C.

    Order: non-domination rank, then crowding; skipped (deferred) are objective-epsilon duplicates (0.5% of the range), members
    beyond the niche cap (6 per niche) and improvised members beyond 25% of ``size``. Deferred members refill the population only
    when it would otherwise be short (counted in ``stats`` as ``cap_relaxed``)."""
    stats = stats if stats is not None else collections.Counter()
    uniq, seen = [], set()
    for e in entries:
        if e["cand"].fp not in seen:
            seen.add(e["cand"].fp)
            uniq.append(e)
    fronts, info = rank_and_crowd(uniq, mode)
    order = [e for f in fronts for e in sorted(f, key=lambda e: (-info[e["cand"].fp][1], e["cand"].fp))]
    vecs = {e["cand"].fp: _vec(e["res"], mode) for e in uniq}
    dim = len(next(iter(vecs.values()))) if vecs else 0
    # the epsilon range comes from the feasible entries (the only ones the duplicate test compares); an infeasible junk vector must not widen it
    fvecs = [vecs[e["cand"].fp] for e in uniq if e["res"]["feasible"]] or list(vecs.values())
    rng_ = [max(0.05 * max(abs(v[m]) for v in fvecs), max(v[m] for v in fvecs) - min(v[m] for v in fvecs))
            for m in range(dim)] if vecs else []
    cap_imp = int(math.floor(moves.IMPROVISED_MAX_SHARE * size))
    chosen, deferred = [], {"dup": [], "niche": [], "improvised": []}
    niches = collections.Counter()
    n_imp = 0
    for e in order:
        if len(chosen) >= size:
            break
        v = vecs[e["cand"].fp]
        if e["res"]["feasible"] and any(c["res"]["feasible"] and all(abs(v[m] - vecs[c["cand"].fp][m]) <= EPS_DEDUP * rng_[m]
                                                                      for m in range(dim)) for c in chosen):
            deferred["dup"].append(e)
            continue
        nk = _niche(e["cand"])
        if niches[nk] >= NICHE_MAX:
            deferred["niche"].append(e)
            continue
        imp = _improvised(e["cand"])
        if imp and n_imp >= cap_imp:
            deferred["improvised"].append(e)
            continue
        chosen.append(e)
        niches[nk] += 1
        n_imp += int(imp)
    if len(chosen) < size:
        for kind in ("niche", "improvised", "dup"):
            for e in deferred[kind]:
                if len(chosen) >= size:
                    break
                chosen.append(e)
                stats["cap_relaxed:" + kind] += 1
    stats["deferred:dup"] += len(deferred["dup"])
    stats["deferred:niche"] += len(deferred["niche"])
    stats["deferred:improvised"] += len(deferred["improvised"])
    return chosen


# --------------------------------------------------------------------------- finalists and phase D: gear polish
def distinct_by_vector(front: list) -> list:
    """Drop front members whose objective vectors (lower bounds) equal an earlier member's to 1e-9: they differ only in components the
    model never reads (neutral drift). Among equals the one without improvised components, then the lower fingerprint, is kept."""
    kept, vecs = [], []
    for e in sorted(front, key=lambda e: (_improvised(e["cand"]), e["cand"].fp)):
        v = _vec(e["res"], "lo")
        if any(all(abs(a - b) <= 1e-9 * max(1.0, abs(b)) for a, b in zip(v, w)) for w in vecs):
            continue
        kept.append(e)
        vecs.append(v)
    kept.sort(key=lambda e: (-e["res"]["scalar_lo"], e["cand"].fp))
    return kept


def character_reps(entries: list, k: int, *, kept: list | None = None, distance: float = MIN_PICK_DISTANCE) -> list:
    """Up to ``k`` feasible entries that are different characters: highest ``scalar_lo`` first (fingerprint breaks ties), an entry is taken when
    it is at least ``distance`` (``moves.structural_distance``) from every one already taken. ``kept`` entries count as taken (they are not
    returned). This is the order in which the selection would meet the characters if every front member were a variant of the best one: the
    best build of each race, class split, tree set and destiny set the search reached, however many variants the Pareto front holds."""
    taken = list(kept or [])
    out = []
    for e in sorted((e for e in entries if e["res"]["feasible"]), key=lambda e: (-e["res"]["scalar_lo"], e["cand"].fp)):
        if len(out) >= k:
            break
        if all(moves.structural_distance(e["cand"], t["cand"]) >= distance for t in taken):
            taken.append(e)
            out.append(e)
    return out


def pick_finalists(entries: list, n: int, min_n: int = 0, characters: int = 0) -> list:
    """Up to ``n`` front members, diverse: the best of every objective first, then max-min structural distance (ties: ``scalar_lo``).

    When the Pareto front (distinct objective vectors) has fewer than ``min_n`` members (a small front is common when two objectives
    move together), the next non-dominated ranks of the remaining feasible entries are appended until ``min_n``. Each entry gets
    ``front_rank`` (0 = the Pareto front). Deviation from the design, which draws finalists from the front only (generator notes of the maintainers).

    ``characters`` (round 4): the finalists must contain at least that many builds that are ``MIN_PICK_DISTANCE`` apart structurally. A front
    of one character (thrower premium: 5 distinct vectors, all one Dwarf Alchemist 6 / Fighter 3 / Barbarian 11) leaves the selection nothing to
    replace a refused pick with, while the archive holds the same build in other races and splits a few percent below the front. Missing
    characters are taken from the whole archive by :func:`character_reps` (best ``scalar_lo`` first) and replace the tail of the front members,
    so the list never grows beyond ``n``; their ``front_rank`` is their true non-dominated rank. With a front that already offers the
    characters nothing changes."""
    rest = [e for e in entries if e["res"]["feasible"]]
    front = []
    for rank in range(6):
        level = distinct_by_vector(pareto_front(rest, "lo"))
        for e in level:
            e["front_rank"] = rank
        front += level
        if len(front) >= max(min_n, 1):
            break
        taken = {e["cand"].fp for e in pareto_front(rest, "lo")}    # the whole front, neutral twins included: they must not return as the next rank
        rest = [e for e in rest if e["cand"].fp not in taken]
        if not rest:
            break
    if len(front) <= n:
        chosen = front
    else:
        chosen = []
        raw = [e["res"]["vector_lo"] for e in front]
        for m in range(len(_vec(front[0]["res"], "lo"))):
            if all(v[m] is None for v in raw):                   # inactive objective (gear with weights[2] == 0): no best member
                continue
            b = max(front, key=lambda e: (_vec(e["res"], "lo")[m], e["cand"].fp))
            if b not in chosen:
                chosen.append(b)
        chosen = chosen[:n]
        rest = [e for e in front if e not in chosen]
        while len(chosen) < n and rest:
            best = max(rest, key=lambda e: (min(moves.structural_distance(e["cand"], c["cand"]) for c in chosen), e["res"]["scalar_lo"], e["cand"].fp))
            chosen.append(best)
            rest.remove(best)
    if characters:
        chosen = _with_characters(chosen, entries, n, characters)
    return chosen


def _with_characters(chosen: list, entries: list, n: int, k: int) -> list:
    """``chosen`` completed to ``k`` characters (see :func:`pick_finalists`), at most ``n`` entries."""
    have = []                                                    # a maximal set of finalists that are different characters, best scalar_lo first
    for e in sorted(chosen, key=lambda e: (-e["res"]["scalar_lo"], e["cand"].fp)):
        if all(moves.structural_distance(e["cand"], h["cand"]) >= MIN_PICK_DISTANCE for h in have):
            have.append(e)
    if len(have) >= k:
        return chosen
    extra = character_reps([e for e in entries if e["cand"].fp not in {c["cand"].fp for c in chosen}], k - len(have), kept=have)
    if not extra:
        return chosen
    feas = [e for e in entries if e["res"]["feasible"]]
    for e in extra:                                              # the true non-dominated rank, for the report ("finalist from rank N")
        e.pop("front_rank", None)
    ranks = {}
    for r, f in enumerate(nondominated_sort(feas, "lo")):
        for e in f:
            ranks[e["cand"].fp] = r
    for e in extra:
        e["front_rank"] = ranks.get(e["cand"].fp, 0)
    keep = {e["cand"].fp for e in have}                          # the characters already there stay whatever the trimming
    tail = [e["cand"].fp for e in chosen if e["cand"].fp not in keep]
    keep |= set(tail[:max(0, n - len(extra) - len(keep))])
    return [e for e in chosen if e["cand"].fp in keep] + extra


def _dps_lo(e: dict) -> float:
    r = e["res2"]
    return float(r["vector_full_lo"][_objective_index(r, "dps")])


def _ehp(e: dict) -> float:
    r = e["res2"]
    return float(r["vector_full"][_objective_index(r, "ehp")])


def _independence(e: dict) -> float:
    g = e["res2"].get("gear") or {}
    return float(g.get("independence") if g.get("independence") is not None else 0.0)


def _tier1_lo(e: dict) -> float:
    return float(e["res2"]["dps"]["lo"])


def _novelty_fraction(e: dict) -> float:
    n = e["res2"].get("novelty") or {}
    return float(n.get("fraction") or 0.0)


def final_rank_eligible() -> bool:
    """Ranking by ``final_lo`` is allowed only from trust rung T1 (``scoring.calibration_report()["eligible_rung"]``, design 3.5): below it the final
    score is reported and never ranks."""
    from .. import scoring
    return scoring.calibration_report().get("eligible_rung", "T0") != "T0"


def _final_lo(e: dict) -> float:
    v = e["res2"].get("scalar_final")
    return float(v) if v is not None else -1.0


def role_rankings(front: list, kb_lo_median: float | None, final: bool = False) -> dict:
    """Candidate order per role (design 9.3). ``front`` entries carry their tier-2 result in ``res2`` (feasible ones only)."""
    if not front:
        return {r: [] for r in ROLES}
    peak_v = max(_dps_lo(e) for e in front)
    key_fp = lambda e: e["cand"].fp
    if final and final_rank_eligible():
        ranked = {"peak": sorted(front, key=lambda e: (-_final_lo(e), -_dps_lo(e), -e["res2"]["scalar_full"], key_fp(e)))}
    else:
        ranked = {"peak": sorted(front, key=lambda e: (-_dps_lo(e), -e["res2"]["scalar_full"], key_fp(e)))}
    ranked["sturdy"] = sorted([e for e in front if _dps_lo(e) >= STURDY_FLOOR * peak_v], key=lambda e: (-_ehp(e), -_dps_lo(e), key_fp(e)))
    ranked["lowgear"] = sorted([e for e in front if _dps_lo(e) >= LOWGEAR_FLOOR * peak_v], key=lambda e: (-_independence(e), -_dps_lo(e), key_fp(e)))
    vecs = {key_fp(e): [float(x or 0.0) for x in e["res2"]["vector_full_lo"]] for e in front}
    dim = len(next(iter(vecs.values())))
    lo = [min(v[m] for v in vecs.values()) for m in range(dim)]
    hi = [max(v[m] for v in vecs.values()) for m in range(dim)]

    def knee_distance(e):       # distance to the ideal point in min-max normalised space: the knee minimises it
        v = vecs[key_fp(e)]
        return math.sqrt(sum(((hi[m] - v[m]) / (hi[m] - lo[m]) if hi[m] - lo[m] > 1e-12 else 0.0) ** 2 for m in range(dim)))
    ranked["balanced"] = sorted(front, key=lambda e: (knee_distance(e), key_fp(e)))
    ranked["wildcard"] = sorted([e for e in front if kb_lo_median is None or _tier1_lo(e) >= kb_lo_median],
                                key=lambda e: (-_novelty_fraction(e), -_dps_lo(e), key_fp(e)))
    return ranked


def _role_metric(e: dict, role: str) -> float | None:
    """The figure a role ranks by (higher is better); ``None`` for roles whose order is implied by ``vector_full_lo`` dominance (balanced knee)."""
    base = role.split("-")[0]
    if base == "peak":
        return _dps_lo(e)
    if base == "sturdy":
        return _ehp(e)
    if base == "lowgear":
        return _independence(e)
    if base == "wildcard":
        return _novelty_fraction(e)
    return None


def _dominated_by_pick(e: dict, role: str, chosen: list) -> str | None:
    """Role of the first pick that beats ``e`` on every ``vector_full_lo`` objective (one at least strictly) and is at least as good on the
    metric of ``role``; ``None`` when no pick does. A dominating pick has a knee distance no larger, so ``balanced`` needs no metric."""
    ve = [float(x or 0.0) for x in e["res2"]["vector_full_lo"]]
    me = _role_metric(e, role)
    for c in chosen:
        vc = [float(x or 0.0) for x in c["entry"]["res2"]["vector_full_lo"]]
        if len(vc) != len(ve) or not (all(x >= y for x, y in zip(vc, ve)) and any(x > y for x, y in zip(vc, ve))):
            continue
        mc = _role_metric(c["entry"], role)
        if me is None or (mc is not None and mc >= me):
            return c["role"]
    return None


def select_proposals(front: list, intent, *, evals: dict | None = None, accept=None, kb_lo_median: float | None = None) -> list:
    """Choose ``intent.n_proposals`` members of the tier-2-ranked ``front`` (design 9.3).

    ``front`` = entries with ``res2`` (tier-2 EvalResult). Roles in order: peak, sturdy, lowgear, balanced, wildcard; picks must be
    at least ``MIN_PICK_DISTANCE`` apart structurally. ``accept(entry, role) -> (ok, info)`` applies the gates (legal, audit, export);
    a refused entry is replaced by the next of the role; ``info["entry"]`` may replace the entry (quarantine). An accepted entry that an
    earlier pick dominates on ``vector_full_lo`` while matching it on the role metric is skipped for the next of the role; when only such
    entries are left the first is delivered with the ``dominated_by_pick`` and ``review`` flags (loop 126). Two passes over the
    roles at most. ``evals`` (a dict) receives ``withheld`` (refused entries with the reason) and ``short``. Returns
    ``[{"role","entry","info"}]``."""
    ranked = role_rankings([e for e in front if e.get("res2") and e["res2"].get("vector_full")], kb_lo_median, final=getattr(intent, "final", False))
    chosen, used, refused, tried, close = [], set(), {}, collections.Counter(), set()
    refused_entries, variants, seen = [], set(), {}
    n = intent.n_proposals
    rounds = 0
    for rnd in range(2):
        before = len(chosen)
        for role in ROLES:
            if len(chosen) >= n:
                break
            if rnd == 0 and any(c["role"] == role for c in chosen):
                continue
            fallback = None                                           # first accepted candidate of the role that an earlier pick dominates
            for e in ranked[role]:
                fp = e["cand"].fp
                if fp in used or fp in refused:
                    continue
                if any(moves.structural_distance(e["cand"], c["entry"]["cand"]) < MIN_PICK_DISTANCE for c in chosen):
                    close.add(fp)
                    continue
                if sum(1 for r_ in refused_entries if moves.structural_distance(e["cand"], r_["cand"]) < MIN_PICK_DISTANCE) >= REFUSALS_PER_CHARACTER:
                    variants.add(fp)                                  # a variant of a character the gates already refused twice: next non-variant
                    continue
                if fp in seen:                                            # accepted in an earlier visit and dominated then: the gates are not asked twice
                    ok, info = True, seen[fp]
                else:
                    tried[role] += 1
                    ok, info = accept(e, role) if accept else (True, {})
                if not ok:
                    refused[fp] = {"fp": fp, "role": role, "reason": info.get("reason", "refused"), "audit": audit_figures(info.get("audit"))}
                    refused_entries.append(e)
                    continue
                final = info.get("entry", e)
                if any(moves.structural_distance(final["cand"], c["entry"]["cand"]) < MIN_PICK_DISTANCE for c in chosen):
                    refused[fp] = {"fp": fp, "role": role, "reason": "too close to an earlier pick after quarantine"}
                    continue
                dom = _dominated_by_pick(final, role, chosen)
                if dom is not None:
                    seen[fp] = info
                    if fallback is None:
                        fallback = (e, final, info, dom)
                    continue
                used.add(fp)
                used.add(final["cand"].fp)
                chosen.append({"role": role if rnd == 0 else role + "-2", "entry": final, "info": info})
                break
            else:
                if fallback is not None:
                    e, final, info, dom = fallback
                    flags = list(final["res2"].get("flags") or [])
                    final = dict(final, res2=dict(final["res2"], flags=flags + [f for f in ("dominated_by_pick", "review") if f not in flags]))
                    info = dict(info, dominated_by_pick=dom)
                    used.add(e["cand"].fp)
                    used.add(final["cand"].fp)
                    chosen.append({"role": role if rnd == 0 else role + "-2", "entry": final, "info": info})
        rounds += len(chosen) > before
    if evals is not None:
        evals["withheld"] = list(refused.values())
        evals["tried"] = dict(tried)                                  # candidates handed to the gates, per role (finding B10)
        evals["too_close"] = len(close - used)                        # candidates skipped by the structural distance rule (section 6 item 10)
        evals["skipped_variants"] = len(variants - used)              # candidates not handed to the gates: variants of a character refused twice
        evals["short"] = len(chosen) < n
        evals["rounds"] = rounds                                      # passes over the roles that added at least one pick (0 to 2)
    return chosen


def audit_figures(audit) -> dict | None:
    """The figures behind an audit refusal (round 4, M4-7): the candidate's DPS_rel and the median of the engine's published builds in the
    default world, how many published builds set that median, and the candidate's RWP. ``None`` when the audit has none."""
    if not audit or audit.get("candidate_default") is None:
        return None
    return {"candidate": audit.get("candidate_default"), "median": audit.get("kb_median_default"), "n_anchors": len(audit.get("anchors") or []),
            "n_pool": len((audit.get("baseline") or {}).get("changes") or {}) or None, "rwp": audit.get("rwp")}
