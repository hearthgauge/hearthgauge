"""Run the engine test suite, whole or as one shard of N, with per-module timings.

    python tools/run_tests.py                 # every tests/engine/test_*.py module and every
                                              # tests/agent/test_*.py module (named agent.test_x), one process
    python tools/run_tests.py --shard 1/2     # the first of two balanced shards
    python tools/run_tests.py --modules test_legal,test_moves
    python tools/run_tests.py --list --shard 2/2
    python tools/run_tests.py --public        # only the modules of the public repository, with DDO_PUBLIC=1 (see PUBLIC_MODULES)
    python tools/run_tests.py --public --quick   # same without the slow test_service (pull requests and the weekly run keep it)

Shards are balanced with the per-module durations in tools/test-weights.json (longest first, each module
to the lightest shard; deterministic). Every module prints one line
``MODULE <name> <seconds>s <ok|FAIL> tests=N failures=F errors=E skipped=S``; the last line is
``SUITE shard=i/n tests=N failures=F errors=E seconds=T``. Exit code 0 only if every module passed.
Runs from the repository root (it sets the working directory and sys.path itself).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEIGHTS = ROOT / "tools" / "test-weights.json"
DEFAULT_WEIGHT = 20.0

#: Engine test modules the public repository ships (the test lines of tools/public/allowlist.txt; a private test keeps the two in step).
#: ``--public`` runs these, plus every ``tests/api`` and ``tests/infra`` module present, with ``DDO_PUBLIC=1`` so the markers of tests/engine/markers.py skip.
PUBLIC_MODULES = ("test_service", "test_cache", "test_corrections", "test_effects", "test_ki",
                  "test_leveling_presentation", "test_parity", "test_reaper", "test_spells", "test_survival", "test_sustain",
                  "test_update_data", "test_synthetic_fixtures", "test_report_schema13")
#: Top-level (``tests/test_*.py``) and ``tests/web`` modules the public repository ships (wave 2; the private-only ones stay out).
PUBLIC_EXTRA_PREFIXES = ("api.", "infra.", "web.", "top.test_validation_", "top.test_dataops_", "top.test_freshness")
SLOW_PUBLIC = ("test_service",)          # 389 s on 3.12.3 (repo-split R7): pull requests and weekly only


def all_modules() -> list[str]:
    engine = sorted(p.stem for p in (ROOT / "tests" / "engine").glob("test_*.py"))
    agent = sorted(f"agent.{p.stem}" for p in (ROOT / "tests" / "agent").glob("test_*.py"))
    extra = [f"{sub}.{p.stem}" for sub in ("api", "web", "infra") for p in sorted((ROOT / "tests" / sub).glob("test_*.py"))]
    top = sorted(f"top.{p.stem}" for p in (ROOT / "tests").glob("test_*.py"))   # release tooling tests in tests/
    return engine + agent + extra + top


def public_modules(quick: bool = False) -> list[str]:
    """The modules of the public subset that exist in this tree, in run order; ``quick`` drops the slow ones."""
    present = set(all_modules())
    names = [m for m in PUBLIC_MODULES if m in present and not (quick and m in SLOW_PUBLIC)]
    return names + sorted(m for m in present if m.startswith(PUBLIC_EXTRA_PREFIXES))


def dotted(name: str) -> str:
    """Importable name of a module: bare names are engine tests; ``agent.<x>``, ``api.<x>``, ``web.<x>``, ``infra.<x>`` live in tests/<sub>; ``top.<x>`` is tests/<x>.py."""
    if name.startswith("top."):
        return "tests." + name[4:]
    return f"tests.{name}" if name.startswith(("agent.", "api.", "web.", "infra.")) else f"tests.engine.{name}"


def shard(modules: list[str], index: int, count: int) -> list[str]:
    weights = json.loads(WEIGHTS.read_text(encoding="utf-8")) if WEIGHTS.exists() else {}
    bins = [[0.0, []] for _ in range(count)]
    for name in sorted(modules, key=lambda m: (-float(weights.get(m, DEFAULT_WEIGHT)), m)):
        target = min(range(count), key=lambda i: (bins[i][0], i))
        bins[target][0] += float(weights.get(name, DEFAULT_WEIGHT))
        bins[target][1].append(name)
    return sorted(bins[index - 1][1])


def _raise_open_files(want: int = 8192) -> None:
    """The API tests open hundreds of sockets and databases in one process; the usual limit of 1024 open files is too low for a whole run."""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        top = want if hard == resource.RLIM_INFINITY else min(want, hard)
        if soft != resource.RLIM_INFINITY and soft < top:
            resource.setrlimit(resource.RLIMIT_NOFILE, (top, hard))
    except (ImportError, ValueError, OSError):       # Windows has no such module; a refused change leaves the limit as it is
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", default="1/1", help="i/n")
    ap.add_argument("--modules", default="", help="comma-separated module names (overrides --shard)")
    ap.add_argument("--exclude", default="", help="comma-separated module names to leave out")
    ap.add_argument("--public", action="store_true", help="only the public subset, with DDO_PUBLIC=1 (markers skip private-data tests)")
    ap.add_argument("--quick", action="store_true", help="with --public: leave out the slow modules (test_service)")
    ap.add_argument("--list", action="store_true", help="print the modules and exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    i, n = (int(x) for x in args.shard.split("/"))
    if not 1 <= i <= n:
        ap.error("--shard must be i/n with 1 <= i <= n")
    excluded = {m.strip() for m in args.exclude.split(",") if m.strip()}
    if args.quick and not args.public:
        ap.error("--quick needs --public")
    if args.public:
        os.environ["DDO_PUBLIC"] = "1"
    pool = [m for m in (public_modules(args.quick) if args.public else all_modules()) if m not in excluded]
    explicit = [m.strip() for m in args.modules.split(",") if m.strip()]
    mods = [m for m in explicit if m not in excluded] if explicit else shard(pool, i, n)
    if args.list:
        print("\n".join(mods))
        return 0

    os.chdir(ROOT)
    _raise_open_files()
    sys.path.insert(0, str(ROOT))
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    timings = {}
    t_all = time.monotonic()
    with _relaxed_gc():
        _run_modules(mods, args, totals, timings)
    print("TIMINGS " + json.dumps(timings, sort_keys=True), flush=True)
    print(f"SUITE shard={i}/{n} tests={totals['tests']} failures={totals['failures']} errors={totals['errors']} "
          f"skipped={totals['skipped']} seconds={time.monotonic() - t_all:.1f}", flush=True)
    return 0 if totals["failures"] == 0 and totals["errors"] == 0 else 1


def _relaxed_gc():
    """The cyclic collector at the relaxed thresholds of ``ddoengine._gc`` for the whole run (every module in this process); a no-op without it.

    Engine loop 47, 2026-12-15: the engine allocates hundreds of thousands of containers per sheet while the caches hold millions, so the default
    thresholds (700, 10, 10) spend 10-25 % of the CPU in collections (loop 46 measured it for ``generate.run``). Only the timing of the collection of
    cyclic garbage moves: no test result changes (the tests that assert a threshold set their own and restore it; a test asserting finalizer or weakref timing must do the same, the thresholds being process-wide)."""
    try:
        from ddoengine._gc import relaxed_gc
    except ImportError:          # a tree without the module (a slimmed public export): the default thresholds
        import contextlib
        return contextlib.nullcontext()
    return relaxed_gc()


def _run_modules(mods, args, totals, timings) -> None:
    """Run each module in order, print its ``MODULE`` line and add its counts to ``totals`` / ``timings``."""
    for name in mods:
        t0 = time.monotonic()
        try:
            suite = unittest.defaultTestLoader.loadTestsFromName(dotted(name))
            res = unittest.TextTestRunner(stream=sys.stderr, verbosity=2 if args.verbose else 1).run(suite)
            counts = (res.testsRun, len(res.failures) + len(res.unexpectedSuccesses), len(res.errors),
                      len(res.skipped))
        except Exception as exc:  # noqa: BLE001 - import error: count it as one error
            print(f"error loading {name}: {exc!r}", file=sys.stderr)
            counts = (0, 0, 1, 0)
        dt = time.monotonic() - t0
        timings[name] = round(dt, 1)
        for key, value in zip(("tests", "failures", "errors", "skipped"), counts):
            totals[key] += value
        verdict = "ok" if counts[1] == 0 and counts[2] == 0 else "FAIL"
        print(f"MODULE {name} {dt:.1f}s {verdict} tests={counts[0]} failures={counts[1]} "
              f"errors={counts[2]} skipped={counts[3]}", flush=True)
        _release_descriptors()


#: Open descriptors above which the runner collects cyclic garbage between two modules [D] engine loop 49, 2026-12-15: well under the VM's
#: soft limit of 1024 (``ulimit -n``), far above the 10-30 a clean module leaves open.
FD_COLLECT_AT = 256


def _release_descriptors() -> None:
    """Collect cyclic garbage between two modules when many descriptors are open.

    Engine loop 49: under the relaxed thresholds of ``_relaxed_gc`` the sockets, SQLite connections and files that tests leave in reference cycles
    (gateway servers, stores) are finalised much later, and on the VM (soft limit 1024) a shard reached EMFILE ("Too many open files") in
    ``api.test_shares`` and failed to load the next 30 modules. A full collection only when the count is high keeps the CPU gain of the relaxed
    thresholds; without ``/proc`` (not Linux) it collects every time."""
    try:
        n_open = len(os.listdir("/proc/self/fd"))
    except OSError:
        n_open = FD_COLLECT_AT
    if n_open >= FD_COLLECT_AT:
        import gc
        gc.collect()


if __name__ == "__main__":
    sys.exit(main())
