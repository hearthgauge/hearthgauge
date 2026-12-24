"""``evaluate`` (one build, memoised), ``evaluate_many`` (memo, dedup by fingerprint) and the shared spawn process pool behind it (workers,
task entry, shutdown, envelope prewarm). Owns ``_POOL``, ``_POOL_WORKERS`` and ``_POOL_ERRORS``.
Depends on ``core``, ``results``, ``envelope``, ``identity``, ``intent_model`` and ``base``.
"""
from __future__ import annotations

import atexit
import math
import os

from . import base as _base
from . import envelope as _envelope
from .base import BOSS_FORTS, TIERS
from .sheets import _canonical
from .intent_model import Intent, _intent
from .identity import Memo, _LOCAL_MEMO, _access_key, fingerprint, versions_key
from .envelope import fort_label
from .core import _evaluate_core
from .results import _finalize


def _tier_variants(tier: str, need_kit: bool, legal_gate: bool, sweeps: bool, ablation: bool) -> tuple[str, list]:
    """(memo variant of this request, variants whose stored result satisfies it).

    Stored states: ``screen`` / ``screen+kit`` and ``full`` (sweeps and ablation), ``full!na`` (sweeps, no ablation),
    ``full!ns`` (neither); ``!nl`` is appended when the legality gate was skipped. A richer row satisfies a poorer request."""
    nl = "" if legal_gate else "!nl"
    if tier == "full":
        state = "full" if (sweeps and ablation) else ("full!na" if sweeps else "full!ns")
        sat = {"full": ["full"], "full!na": ["full!na", "full"], "full!ns": ["full!ns", "full!na", "full"]}[state]
        return state + nl, [x + nl for x in sat]
    mine = "screen+kit" if need_kit else "screen"
    sat = [mine] + (["screen+kit"] if not need_kit else []) + ["full", "full!na", "full!ns"]
    return mine + nl, [x + nl for x in sat]


def evaluate(build, intent, tier: str = "screen", *, access=None, memo: Memo | None = None, data=None,
             legal_gate: bool = True, sweeps: bool = True, ablation: bool = True) -> dict:
    """EvalResult (design 2.3) of ``build`` under ``intent`` at ``tier`` ("screen" or "full").

    Order: canonical copy, memo lookup, legality gate (an illegal build gets no engine call), sheet, engine lock, O1, O2,
    verdict, O3, guards, then (tier "full" only) the build-aware model, world and fortification sweeps and the item
    ablation. The result is a pure function of (fingerprint, versions_key, intent.eval_key(), access.key(), tier); the memo only
    changes speed. A "full" row satisfies a "screen" request. ``legal_gate=False`` skips legality (measuring the objective
    on published builds); ``sweeps=False`` / ``ablation=False`` drop the expensive tier-2 parts.
    """
    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r}. Fix: use 'screen' or 'full'.")
    intent = _intent(intent)
    b = _canonical(build, intent)
    fp = fingerprint(b)
    need_kit = tier == "full" or intent.weights[2] > 0
    mine, sat = _tier_variants(tier, need_kit, legal_gate, sweeps, ablation)
    memo = memo if memo is not None else _LOCAL_MEMO
    stem = f"{fp}|{versions_key()}|{intent.eval_key()}|{_access_key(access)}|"
    hit = memo.get_any([stem + variant for variant in sat])
    if hit is not None:
        return _finalize(hit, intent, tier)
    from .. import cache
    data = data or cache.load()
    core = _evaluate_core(b, intent, fp, tier == "full", need_kit, access, data, legal_gate, sweeps, ablation)
    memo.put(stem + mine, core)
    return _finalize(core, intent, tier)




# --------------------------------------------------------------------------- evaluate_many (spawn process pool)
_POOL = None
_POOL_WORKERS = 0
_POOL_ERRORS: list = []


def default_workers() -> int:
    """``min(6, cpu_count // 2)`` (design D25; throughput saturates near 6 workers), at least 1."""
    return max(1, min(6, (os.cpu_count() or 2) // 2))


def _init_worker() -> None:
    """Pool initializer: load the data cache and warm the gear index so the first task is not charged for it."""
    from .. import cache, damage, gear
    cache.load()
    damage.reference_memo().__enter__()      # held for the life of the worker: the reference-sheet DPS of ``damage.relative`` is priced once per distinct input
    try:
        gear.match_item("x")
    except Exception:       # noqa: BLE001 - warm-up only
        pass


def _eval_task(payload: tuple) -> list:
    """Worker entry (top-level for spawn): evaluate a chunk of builds, return [(index, core)] of plain dicts."""
    intent_d, tier, access, legal_gate, sweeps, ablation, backend, chunk = payload
    _base.LEGAL_BACKEND = backend
    intent = Intent.from_dict(intent_d)
    from .. import cache
    data = cache.load()
    need_kit = tier == "full" or intent.weights[2] > 0
    out = []
    for idx, b, fp in chunk:
        out.append((idx, _evaluate_core(b, intent, fp, tier == "full", need_kit, access, data, legal_gate, sweeps, ablation)))
    return out


def shutdown_pool(wait: bool = False) -> None:
    """Stop the shared process pool (it is also stopped at interpreter exit). ``wait=True`` joins the workers and the manager thread, so
    nothing is left for the exit hook of ``concurrent.futures`` (which then failed with ``OSError: Bad file descriptor`` on a closed pipe)."""
    global _POOL, _POOL_WORKERS
    if _POOL is not None:
        try:
            _POOL.shutdown(wait=wait, cancel_futures=True)
        except Exception:       # noqa: BLE001 - shutting down a pool that may already be broken must not raise
            pass
    _POOL, _POOL_WORKERS = None, 0


atexit.register(shutdown_pool)


def _get_pool(workers: int):
    global _POOL, _POOL_WORKERS
    import concurrent.futures
    import multiprocessing
    if _POOL is None or _POOL_WORKERS != workers:
        shutdown_pool()
        _POOL = concurrent.futures.ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                                                       initializer=_init_worker)
        _POOL_WORKERS = workers
    return _POOL


def _prewarm_envelopes(intent: Intent, tier: str, sweeps: bool) -> None:
    """Build the KB envelopes in the parent before the workers need them (otherwise each worker would scan the KB)."""
    _envelope.kb_envelope(intent.engine, scenario=intent.scenario)
    _envelope.kb_envelope("*", scenario=intent.scenario)
    if tier == "full":
        _envelope.kb_envelope(intent.engine, scenario=intent.scenario, full=True)
        if sweeps:
            for fort in sorted(set(BOSS_FORTS) | set(intent.boss_forts)):
                _envelope.kb_envelope(intent.engine, scenario=intent.scenario, full=fort_label(fort))




def evaluate_many(builds, intent, tier: str = "screen", *, access=None, workers: int | None = None, memo: Memo | None = None,
                  legal_gate: bool = True, sweeps: bool = True, ablation: bool = True) -> list:
    """``evaluate`` over many builds; results are in the order of ``builds``.

    The parent answers from the memo, deduplicates by fingerprint and sends only the misses to a shared spawn-based
    ``ProcessPoolExecutor`` (``workers`` or ``intent.workers`` or ``default_workers()``; 1 worker or a single miss runs in
    process). Every result is a pure function of its inputs, so 1 and N workers give identical numbers (timings differ).
    """
    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r}. Fix: use 'screen' or 'full'.")
    intent = _intent(intent)
    builds = list(builds)
    memo = memo if memo is not None else _LOCAL_MEMO
    need_kit = tier == "full" or intent.weights[2] > 0
    mine, sat = _tier_variants(tier, need_kit, legal_gate, sweeps, ablation)
    results: list = [None] * len(builds)
    todo: dict = {}                 # fingerprint -> (build, [indices])
    for i, raw in enumerate(builds):
        b = _canonical(raw, intent)
        fp = fingerprint(b)
        stem = f"{fp}|{versions_key()}|{intent.eval_key()}|{_access_key(access)}|"
        hit = memo.get_any([stem + v for v in sat])
        if hit is not None:
            results[i] = _finalize(hit, intent, tier)
        elif fp in todo:
            todo[fp][1].append(i)
        else:
            todo[fp] = (b, [i])
    if todo:
        n_workers = workers or intent.workers or default_workers()
        items = [(fp, b, idxs) for fp, (b, idxs) in todo.items()]
        cores: dict = {}
        if n_workers <= 1 or len(items) <= 1:
            from .. import cache
            data = cache.load()
            for fp, b, idxs in items:
                cores[fp] = _evaluate_core(b, intent, fp, tier == "full", need_kit, access, data, legal_gate, sweeps, ablation)
        else:
            _prewarm_envelopes(intent, tier, sweeps)
            size = 1 if tier == "full" else max(1, min(8, math.ceil(len(items) / (n_workers * 3))))
            chunks = [items[k:k + size] for k in range(0, len(items), size)]
            pool = _get_pool(n_workers)
            futures = []
            for ch in chunks:
                payload = (intent.to_dict(), tier, access, legal_gate, sweeps, ablation, _base.LEGAL_BACKEND,
                           [(fp, b, fp) for fp, b, _ in ch])
                futures.append((ch, pool.submit(_eval_task, payload)))
            for ch, fut in futures:
                try:
                    for fp, core in fut.result():
                        cores[fp] = core
                except Exception as exc:        # noqa: BLE001 - a broken pool is replaced and the chunk redone in process
                    _POOL_ERRORS.append(f"{type(exc).__name__}: {exc}")
                    shutdown_pool()
                    from .. import cache
                    data = cache.load()
                    for fp, b, _ in ch:
                        cores[fp] = _evaluate_core(b, intent, fp, tier == "full", need_kit, access, data, legal_gate, sweeps, ablation)
        for fp, b, idxs in items:
            core = cores[fp]
            memo.put(f"{fp}|{versions_key()}|{intent.eval_key()}|{_access_key(access)}|{mine}", core)
            for i in idxs:
                results[i] = _finalize(core, intent, tier)
    if getattr(memo, "persist", False):
        memo.flush()
    return results
