"""Command line of ``python -m ddoengine.objectives`` (evaluate one build, ``--kb-envelope``, ``--acceptance-objective``).
Depends on the other submodules.
"""
from __future__ import annotations

import json
import sys
import time

from . import envelope as _envelope
from . import sheets as _sheets
from .base import KB_MIN_POOL, TIERS
from .sheets import get_scenario
from .intent_model import Intent
from .envelope import _envelope_key, _load_env
from .evaluation import evaluate
from .auditing import acceptance_objective, audit, format_ranking


# --------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    """``python -m ddoengine.objectives <build_ref> --engine E [--tier full]`` | ``--kb-envelope`` | ``--acceptance-objective``."""
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ddoengine.objectives", description="Objective evaluation of a build (generator M4).")
    ap.add_argument("build", nargs="?", help="ddobuildhub id, JSON path or build.txt")
    ap.add_argument("--engine", help="damage engine (default: detected)")
    ap.add_argument("--tier", default="screen", choices=TIERS)
    ap.add_argument("--scenario", default="P_reaper")
    ap.add_argument("--skull", type=int, default=6)
    ap.add_argument("--no-legal", action="store_true", help="skip the legality gate (measure a published build as it is)")
    ap.add_argument("--no-sweeps", action="store_true", help="tier full: skip the world / fortification sweeps and the item ablation")
    ap.add_argument("--kb-envelope", action="store_true", help="(re)build the KB envelope for --scenario and print the pools")
    ap.add_argument("--full", action="store_true", help="with --kb-envelope: also build the build-aware pools (slow)")
    ap.add_argument("--audit", action="store_true", help="robust win probability of the build over model worlds")
    ap.add_argument("--acceptance-objective", action="store_true", help="reference rank, Spearman, decomposition, label AUC, timings")
    ap.add_argument("--quick", action="store_true", help="with --acceptance-objective: skip timings and AUC")
    ap.add_argument("--out", help="with --acceptance-objective: write the report json here")
    args = ap.parse_args(argv)
    if args.kb_envelope:
        t = time.time()
        doc = _envelope.kb_envelope("*", force=True, scenario=args.scenario)
        sc = _load_env()["scenarios"][args.scenario]
        print(f"envelope key {_envelope_key()} scenario {args.scenario}: {sc['n_rows']} level-36 builds, "
              f"{doc['n'] if doc else 0} in adequate pools ({time.time() - t:.0f} s)")
        for eng, e in sc["engines"].items():
            print(f"  {eng:<12} n={e['n']:<2} DPS_rel median {e['dps_rel']['median']:.2f} max {e['dps_rel']['max']:.2f} "
                  f"anchors {len(e['anchors'])} well-known {len(e['well_known'])} {'supported' if e['n'] >= KB_MIN_POOL else 'UNSUPPORTED'}")
        if args.full:
            for eng, e in sc["engines"].items():
                if e["n"] >= KB_MIN_POOL:
                    _envelope.kb_envelope(eng, scenario=args.scenario, full=True)
                    print(f"  full pool built for {eng}")
        return 0
    if args.acceptance_objective:
        rep = acceptance_objective(quick=args.quick, out=args.out)
        print(format_ranking(rep["m4_4_reference_rank"]))
        d = rep["m4_6_decomposition"]
        print(f"\nDecomposition {d['candidate'][:8]} over {d['baseline'][:8]} ({d['unit']}): total {d['total_gain']:+.3f}, core {d['core_gain']:+.3f}, "
              f"C {d['c_gain']:+.3f}, D {d['d_gain']:+.3f}, D share {d['d_share_of_gain']}")
        if "timings" in rep:
            print("\nTimings: " + json.dumps(rep["timings"], default=str))
            print("Label AUC: " + json.dumps(rep["m4_11_label_auc"], default=str))
        return 0
    if not args.build:
        ap.error("a build reference is required (or --kb-envelope / --acceptance-objective)")
    from .. import buildmodel, damage
    b = buildmodel.load(args.build)
    engine = args.engine
    if engine is None:
        from .. import cache
        sheet = _sheets.compute_sheet(b, get_scenario(args.scenario), cache.load())
        engine = damage.detect_engine(b, sheet)[0]
        if engine is None:          # round 8: no evidence of an engine: refuse with the Fix line instead of a KeyError
            print(f"cannot evaluate build {b.name!r}: " + damage.undetected_message(), file=sys.stderr)
            return 2
    intent = Intent(engine=engine, scenario=args.scenario, skull=args.skull)
    if args.audit:
        print(json.dumps(audit(b, intent), indent=1, default=str))
        return 0
    res = evaluate(b, intent, args.tier, legal_gate=not args.no_legal, sweeps=not args.no_sweeps)
    keep = ("fingerprint", "tier", "feasible", "violation", "violations", "engine", "engine_detected", "vector", "vector_lo", "vector_hi",
            "scalar", "flags", "order")
    summary = {k: res[k] for k in keep if k in res}
    summary["dps"] = {k: v for k, v in res["dps"].items() if k not in ("full", "terms", "levels")}
    summary["ehp"] = {k: v for k, v in res["ehp"].items() if k != "grid"}
    summary["gear"], summary["verdict"] = res["gear"], {k: v for k, v in res["verdict"].items() if k != "bounds"}
    summary["timings"] = res["timings"]
    if res["dps"].get("full"):
        f = res["dps"]["full"]
        summary["full"] = {k: f[k] for k in ("core", "d_raw", "d_counted", "d_share", "eff", "ratio_kb", "kbref", "robust", "worlds", "slots")}
        summary["vector_full"] = res.get("vector_full")
    print(json.dumps(summary, indent=1, default=str))
    return 0
