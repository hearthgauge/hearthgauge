"""Worker warm-up: compute a few public sample builds before the first visitor's job (standard library only until the engine is imported).

What it does and does not do (measured on the 4-core ARM target, rb4 load, one worker core, other jobs on the machine). The worker has already reported the health fixture
in its own process (the self-check of ``worker.main``), so data and tables are loaded; what a first job still pays is the first use of each engine path: a caster
without the option 1.58 s cold, 1.11 s after the warm-up; a melee 1.09 s and a ranged 0.81 s, no gain (noise); with the option no gain either (a caster 12.6 s cold,
11.1 s warmed; a melee 3.7 s both). One workbench state is then run per sample (the first state of a
worker took 2.4 s against 0.3 s for the next one, development machine, 2026-12-24). The reports of the warm-up cost 5 to 6 s of one core and 37 MB (125 to 163 MB). The 20 s that a first caster analysis with the leveling option can
take is NOT a start-up cost: it is the rotation solver of 36 levels, 10 to 22 s for each new caster build, and it is only faster for the very same input (the public
sorcerer sample: 21.9 s then 5.9 s in one process, the solver memoises on its inputs). So the plan runs every sample WITHOUT the option (melee, caster, ranged, the
health fixture), then WITH it for the samples that are not casters (melee, ranged), and leaves the caster with the option out: 20 s of start for nothing a visitor's
build could use. Nothing here changes a figure: the reports are thrown away, only the module state they build stays.

Bounded: a run starts only while the budget lasts, and a ``SIGALRM`` timer ends a run that overruns it (``JobTimeout`` of the worker).
"""
from __future__ import annotations

import os
import signal
import time
from typing import Callable, Optional

DEFAULT_BUDGET_S = 20.0
MAX_BUDGET_S = 120.0       # a typo such as 1e9 or inf must not turn the warm-up into an open-ended start (setitimer also refuses inf)
WARMUP_DIR = "health/warmup"


def default_budget(env=None) -> float:
    """Warm-up budget in seconds: ``HEARTHGAUGE_WARMUP_S`` when it is a number (0 = no warm-up, capped at 120), else 20."""
    raw = (os.environ if env is None else env).get("HEARTHGAUGE_WARMUP_S", "")
    try:
        v = float(raw)
    except ValueError:
        return DEFAULT_BUDGET_S
    if v != v:                                            # "nan"
        return DEFAULT_BUDGET_S
    return min(MAX_BUDGET_S, max(0.0, v))


def sample_files(root: str, rel: dict) -> list:
    """The builds to warm with: the files of ``health/warmup/`` in name order, then the health fixture."""
    out = []
    d = os.path.join(root, rel.get("warmup_dir") or WARMUP_DIR)
    try:
        out = sorted(os.path.join(d, n) for n in os.listdir(d) if n.endswith(".DDOBuild"))
    except OSError:
        pass
    fx = os.path.join(root, rel.get("health_fixture") or "health/fixture.DDOBuild")
    if os.path.isfile(fx):
        out.append(fx)
    return out


def warm_up(root: str, rel: dict, budget_s: float, *, alarm_exc: type, should_stop: Optional[Callable[[], bool]] = None,
            clear: Optional[Callable[[], None]] = None, between: Optional[Callable[[], float]] = None, now: Callable[[], float] = time.monotonic) -> dict:
    """Run the sample reports; returns ``{"runs": n, "skipped": n, "ms": int, "stopped": "done"|"budget"|"stop"}``.
    ``alarm_exc`` is the exception the caller's SIGALRM handler raises (the worker's ``JobTimeout``); it must already be installed.
    ``between`` is called before each run and serves the waiting jobs; the seconds it returns do not count against the budget."""
    import service
    from ddoengine._gc import relaxed_gc
    files = sample_files(root, rel)
    t0 = now()
    runs, planned, why = 0, len(files), "done"
    roles: dict = {}

    def one(path: str, lev: bool, workbench: bool = False) -> bool:
        """False = stop the warm-up (budget or stop request)."""
        nonlocal runs, why, t0
        if between is not None:
            t0 += between()
        left = budget_s - (now() - t0)
        if should_stop is not None and should_stop():
            why = "stop"
            return False
        if left <= 0.5:
            why = "budget"
            return False
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError:
            return True
        try:
            signal.setitimer(signal.ITIMER_REAL, left)
            try:
                with relaxed_gc():
                    if workbench:
                        from service.bench import bench
                        rep = bench(raw, {"v": 1, "view": "state", "build": {"kind": "file"}})
                    else:
                        rep = service.report(raw, leveling=lev)
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
            runs += 1
            if not lev and not workbench:
                roles[path] = ((rep.get("role") or {}).get("value"))
        except alarm_exc:
            why = "budget"
            return False
        except Exception:  # noqa: BLE001 - a sample that fails must not stop the worker: the first real job then pays the cost
            return True
        finally:
            if clear is not None:
                clear()
        return True

    for path in files:
        if not one(path, False):
            break
    else:
        lev_files = [p for p in files if roles.get(p) in ("melee", "ranged") and os.path.basename(p) != "fixture.DDOBuild"]
        # the workbench has its own code paths (gear view, explanations): one state per sample, before the longer leveling runs
        bench_files = [p for p in files if os.path.basename(p) != "fixture.DDOBuild"]
        planned += len(bench_files) + len(lev_files)
        for path, lev, workbench in [(p, False, True) for p in bench_files] + [(p, True, False) for p in lev_files]:
            if not one(path, lev, workbench):
                break
    return {"runs": runs, "skipped": planned - runs, "ms": int((now() - t0) * 1000), "stopped": why}
