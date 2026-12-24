"""Command line: argument parser, intent and options from arguments, acceptance checks (M4) and ``main``. Depends on ``pipeline``, ``params``, ``runstate``."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import objectives
from .params import BUDGET_PROFILES, GenerateError, OUT_DIR, SEED_GATE_DEFAULT, TIME_LIMIT_FAST_S
from .runstate import jsonable
from .pipeline import run


# --------------------------------------------------------------------------- acceptance (partial: the checks a run can answer by itself)
def acceptance_checks(res: dict) -> dict:
    """The per-run acceptance items (M4-1, 3, 6, 7, 8, 10, 12) answered from a ``run`` result.

    M4-6: the flag ``d_share_gt_50`` is present exactly when the reported share is >= 0.5 (checked on the number, not on the decompose
    flag) or a positive D gain hides a core loss (``d_share_status == "d_masks_core_loss"``), and every flagged proposal is in the review queue;
    a gain below ``D_SHARE_MIN_GAIN`` reports no share and carries no flag (finding B4). M4-8: every proposal whose RAW tier-1 O1 is above ``ENVELOPE_RHO`` x the engine
    KB maximum carries ``above_kb_envelope`` and ``review`` (an unflagged excess fails), and every flagged one is in the review queue.
    M4-12: the budget is honoured within 5% AND the wall time is within ``TIME_LIMIT_FAST_S`` scaled by budget / 1200 (at least 1)."""
    props, run = res["proposals"], res["run"]
    queue = {q["id"] for q in res.get("review_queue", [])}
    kb_max = run.get("kb_dps_rel_max")
    over = lambda p: (kb_max is not None and ((p.get("eval_tier1") or {}).get("dps") or {}).get("raw", {}).get("mid") is not None
                      and p["eval_tier1"]["dps"]["raw"]["mid"] > objectives.ENVELOPE_RHO * kb_max * (1 + 1e-9))
    share = lambda p: p["gain_over_seed"]["d_share_of_gain"]
    limit = TIME_LIMIT_FAST_S * max(1.0, res["stats"]["budget"] / BUDGET_PROFILES["fast"])
    wall = run["timing"]["wall_s"]
    return {
        "M4-1": all(p["legal"]["ok"] and not p["export_checks"]["ddodata_errors"] and p["export_checks"]["legal_reloaded_ok"] for p in props),
        "M4-3": all(p["export_checks"]["vector_equal_1e-9"] and p["export_checks"]["fingerprint_equal"] for p in props),
        "M4-6": all(("d_share_gt_50" in p["flags"]) == ((share(p) is not None and share(p) >= objectives.D_SHARE_FLAG)
                                                         or p["gain_over_seed"].get("d_share_status") == "d_masks_core_loss")
                    and (not ("d_share_gt_50" in p["flags"]) or p["id"] in queue) for p in props),
        "M4-7": {"delivered": len(props), "short": res["short"], "elitism": run["search"]["elitism_ok"],
                 "front_beats_seed": run["search"]["front_beats_seed"]},
        "M4-8": all((("above_kb_envelope" in p["flags"] and p["review"] and p["id"] in queue) if (over(p) or "above_kb_envelope" in p["flags"]) else True)
                    for p in props),
        "M4-10": all(p["provenance"] for p in props),
        "M4-12": res["stats"]["evals"] <= 1.05 * res["stats"]["budget"] and wall <= limit,
        "M4-12-detail": {"evals": res["stats"]["evals"], "budget": res["stats"]["budget"], "wall_s": wall, "wall_limit_s": limit},
    }


def acceptance_ok(checks: dict) -> bool:
    """True when every item of :func:`acceptance_checks` holds (M4-7 needs elitism and a front at least as good as the best seed)."""
    for k, v in checks.items():
        if k.endswith("-detail"):
            continue
        if k == "M4-7":
            if not (v["elitism"] and v["front_beats_seed"]):
                return False
        elif not v:
            return False
    return True


def acceptance(engines=None, quick: bool = False, out=None, *, intent_args: dict | None = None, options: dict | None = None, log=None) -> dict:
    """Per-run part of the M4 protocol (section 11): M4-1 legality and export, M4-3 vector round trip, M4-6 evidence share, M4-7
    quality gates, M4-8 envelope flags, M4-10 provenance, M4-12 budget and time. Runs ``run`` per supported engine with the ``fast``
    profile (``quick``: 200 evaluations) unless ``intent_args`` carries a ``budget``; ``intent_args`` (rng_seed, workers, content, races,
    ... any ``Intent`` field) and ``options`` (as for :func:`run`) are applied to every engine. The corpus-level items (M4-2, M4-3 on
    the KB, M4-4, M4-9, M4-11, M4-EXT) have their own commands (see the generator notes of the maintainers) and are reported as ``not_run`` here.
    ``report["all_ok"]`` is False when any check fails."""
    engines = list(engines) if engines else sorted(e for e in ("melee-twf", "melee-swf", "melee-snb", "caster", "handwraps", "warlock-eb", "dc-caster")
                                                    if objectives.supported(e))
    report = {"engines": {}, "not_run": ["M4-2", "M4-4", "M4-5", "M4-9", "M4-11", "M4-13", "M4-EXT"], "all_ok": True}
    for eng in engines:
        kw = dict(intent_args or {})
        kw.setdefault("rng_seed", 1)
        kw.setdefault("budget", 200 if quick else "fast")
        kw.setdefault("role", role_of_engine(eng))
        res = run(objectives.Intent(engine=eng, **kw), out_dir=out, options=options, log=log)
        checks = acceptance_checks(res)
        ok = acceptance_ok(checks)
        report["all_ok"] = report["all_ok"] and ok
        report["engines"][eng] = {"run_id": res["run_id"], "checks": checks, "ok": ok, "short": res["short"],
                                  "proposals": [p["id"] for p in res["proposals"]]}
    return report


# --------------------------------------------------------------------------- CLI
def _csv(v: str | None) -> tuple:
    return tuple(x.strip() for x in v.split(",") if x.strip()) if v else ()


def role_of_engine(engine: str) -> str:
    """``Intent.role`` implied by an engine: the tank and healer engines use the (ehp, dps, gear) objective order, every other engine dps."""
    return engine if engine in ("tank", "healer") else "dps"


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m ddoengine.generate", description="Generate build proposals for one DDO damage engine.")
    ap.add_argument("--engine", help="damage engine, e.g. melee-twf (required unless --acceptance)")
    ap.add_argument("--race", default=None, help="allowed race(s), comma separated")
    ap.add_argument("--classes", "--must-class", dest="classes", default=None, help="classes that must appear in the split, comma separated")
    ap.add_argument("--ban-class", default=None, help="classes that must not appear, comma separated")
    ap.add_argument("--access", "--content", dest="access", choices=("f2p", "vip", "premium"), default="vip")
    # "max" is not offered: catalog.past_lives_for("max") emits archetype names that buildmodel.normalise_past_lives cannot read back, so
    # every run stopped at the export preflight (finding F12). Intent(past_lives="max") stays valid for callers who fix that upstream.
    ap.add_argument("--past-lives", choices=("keep-seed", "none"), default="keep-seed")
    ap.add_argument("--tomes", choices=("endgame", "none", "seed"), default="endgame")
    ap.add_argument("--first-life", action="store_true", help="a first life: 28 points, no past lives (Intent.reincarnated=False; use with --past-lives none)")
    ap.add_argument("--past-lives-spec", default=None, metavar="JSON", help='the lives the player really has, {"class": {"Fighter": 3}}; sets past_lives=custom')
    ap.add_argument("--point-buy", type=int, default=None, help="point-buy pool 28..36 (default 36; 28 with --first-life)")
    ap.add_argument("--min-skull", type=float, default=None, help="skull the build must hold (0..10)")
    ap.add_argument("--alignment", default=None, help="fixed alignment, e.g. 'Lawful Good'")
    ap.add_argument("--packs", default=None, help="paid content owned beyond --access, comma separated (adventure packs, paid universal trees)")
    ap.add_argument("--role", choices=("dps", "tank", "healer"), default=None, help="objective order; default: tank and healer for those engines, else dps")
    ap.add_argument("--seeds", default=None, help="a positive number (how many seeds to search at most) or comma separated KB ids / paths")
    ap.add_argument("--budget-evals", type=int, default=None, help="tier-1 evaluation budget, a positive integer (overrides --budget)")
    ap.add_argument("--budget", choices=tuple(BUDGET_PROFILES), default=None, help="profile (default standard; with --acceptance: fast, or 200 evaluations with --quick)")
    ap.add_argument("--workers", type=int, default=None, help="pool size (speed only: results do not depend on it)")
    ap.add_argument("--rng", "--seed", dest="rng", type=int, default=1, help="rng seed of the run")
    ap.add_argument("--scenario", default="P_reaper")
    ap.add_argument("--skull", type=int, default=6)
    ap.add_argument("--min-verdict", choices=("viable", "fragile", "not viable"), default="viable")
    ap.add_argument("--n", type=int, default=4, help="number of proposals, 3..5")
    ap.add_argument("--no-gear-search", action="store_true")
    ap.add_argument("--leveling", default=None, metavar="PRESET",
                    help="report-only solo-leveling stage (trust rung T0): a preset of leveling.PRESETS (comfortable-from-1, late-bloomer, tr-train, hardcore, "
                         "epic-bridge, report); --past-lives none makes it first life; the violation is computed and never prunes")
    ap.add_argument("--leveling-band", action="append", default=None, metavar="LO-HI:TARGET",
                    help="replace the preset's bands (repeatable), e.g. 1-8:ok 9-20:easy")
    ap.add_argument("--leveling-gear", choices=("none", "cannith"), default=None, help="gear policy of the leveling snapshots (default: the preset's)")
    ap.add_argument("--leveling-difficulty", default=None, help="difficulty of the leveling reference: normal, hard, elite or r1..r10 (default: the preset's)")
    ap.add_argument("--final", action="store_true", help="round 7: compute the final score (leveling v2 + endgame, design 3.5) of every tier-2 result and report it in the proposals; "
                    "the finalist order uses it only from trust rung T1 (scoring.calibration_report), else the W scalar and DPS keep ranking")
    ap.add_argument("--leveling-v2", action="store_true", dest="leveling_v2", help="round 7: write the leveling v2 report (per-level scores, G, weak bands) of every proposal "
                    "(proposals/<id>.leveling-v2.json and .txt)")
    ap.add_argument("--audit-worlds", type=int, default=objectives.N_WORLDS, help="worlds of the audit gate (0 disables the gate)")
    ap.add_argument("--audit-gate", choices=("enforce", "flag"), default="enforce",
                    help="enforce: picks with RWP < 0.8 are withheld (design); flag: they are delivered with flag below_audit_gate and review")
    ap.add_argument("--anchor-gate", choices=("flag", "enforce", "off"), default="flag",
                    help="flag: a pick that robustly outranks fewer than half of the engine's anchors gets below_anchor_median and review; enforce: withheld")
    ap.add_argument("--dominated-gate", choices=("flag", "enforce"), default="flag",
                    help="flag: a proposal dominated on vector_lo by a viable published build gets the flag dominated_by_published and review; enforce: it is withheld")
    ap.add_argument("--seed-gate", choices=("enforce", "flag"), default=SEED_GATE_DEFAULT,
                    help="enforce: a pick the tier-2 model prices at or below its own seed on every objective is withheld; flag: it is delivered with "
                         "dominated_by_seed_at_tier2 and review (a pick that is only below its seed on DPS is always delivered, flagged below_seed_at_tier2 + review)")
    ap.add_argument("--no-sweeps", action="store_true", help="tier 2 without world and fortification sweeps (faster, weaker)")
    ap.add_argument("--no-reference-rank", action="store_true")
    ap.add_argument("--out", default=None, help=f"output directory (default {OUT_DIR})")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--json", action="store_true", help="print the run summary as JSON on stdout")
    ap.add_argument("--acceptance", action="store_true", help="per-run acceptance checks (slow); exit 1 when a check fails")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    return ap


def _bad(msg: str) -> GenerateError:
    return GenerateError(msg)


def _intent_fields(args, engine: str, *, acceptance_mode: bool = False) -> dict:
    """Intent fields from the shared CLI flags (the same for a normal run and for ``--acceptance``)."""
    if args.budget_evals is not None and args.budget_evals <= 0:
        raise _bad(f"--budget-evals must be a positive integer, got {args.budget_evals}. Fix: pass --budget-evals 400, or use --budget fast|standard|deep.")
    seeds, n_seeds = (), None
    if args.seeds:
        if args.seeds.isdigit():
            n_seeds = int(args.seeds)
            if n_seeds <= 0:
                raise _bad("--seeds 0 would search nothing. Fix: pass a positive number or KB ids.")
        else:
            seeds = _csv(args.seeds)
    if args.budget_evals is not None:
        budget = args.budget_evals
    elif args.budget:
        budget = args.budget
    else:
        budget = ("fast" if not args.quick else 200) if acceptance_mode else "standard"
    if acceptance_mode and args.quick and args.budget_evals is None and not args.budget:
        budget = 200
    fields = dict(
        scenario=args.scenario, skull=args.skull, races=_csv(args.race) or None, must_classes=_csv(args.classes), ban_classes=_csv(args.ban_class),
        content=args.access, past_lives=args.past_lives, tomes=args.tomes, min_verdict=args.min_verdict, n_proposals=args.n,
        gear_search=not args.no_gear_search, seeds=seeds, rng_seed=args.rng, budget=budget, workers=args.workers,
        role=args.role or role_of_engine(engine))
    if getattr(args, "final", False):
        fields["final"] = True
    if getattr(args, "first_life", False):                       # app M4 lot B
        fields.update(reincarnated=False, past_lives="none")
    if getattr(args, "past_lives_spec", None):
        try:
            fields.update(past_lives="custom", past_lives_spec=json.loads(args.past_lives_spec))
        except ValueError:
            raise _bad("--past-lives-spec is not valid JSON. Fix: pass e.g. '{\"class\": {\"Fighter\": 3}}'.") from None
    if getattr(args, "point_buy", None) is not None:
        fields["point_buy"] = args.point_buy
    if getattr(args, "min_skull", None) is not None:
        fields["min_skull"] = args.min_skull
    if getattr(args, "alignment", None):
        fields["alignment"] = args.alignment
    if getattr(args, "packs", None):
        fields["packs"] = _csv(args.packs)
    if getattr(args, "leveling", None):
        from .. import leveling
        if args.leveling not in leveling.PRESETS:
            raise _bad(f"unknown --leveling preset {args.leveling!r}. Fix: use one of {', '.join(sorted(leveling.PRESETS))}.")
        over = {}
        if args.leveling_band:
            over["bands"] = tuple(leveling._parse_band(b) for b in args.leveling_band)
        if args.leveling_gear:
            over["gear"] = args.leveling_gear
        if args.leveling_difficulty:
            over["difficulty"] = args.leveling_difficulty
        fields["leveling"] = leveling.LevelingSpec.make(args.leveling, **over)
    return {"intent": fields, "n_seeds": n_seeds}


def _options_from_args(args, n_seeds) -> dict:
    options = {"audit_worlds": args.audit_worlds, "audit_gate": args.audit_gate, "sweeps": not args.no_sweeps,
               "reference_rank": not args.no_reference_rank, "dominated_gate": args.dominated_gate, "anchor_gate": args.anchor_gate,
               "seed_gate": args.seed_gate}
    if getattr(args, "leveling_v2", False):
        options["leveling_v2"] = True
    if n_seeds:
        options["n_seeds"] = n_seeds
    return options


def main(argv=None) -> int:
    """CLI. Exit 0 ok, 1 an ``--acceptance`` check failed, 2 bad arguments, 3 short (fewer than n proposals; outputs still written),
    4 internal failure."""
    ap = build_parser()
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    log = None if args.quiet else (lambda m: print(m, file=sys.stderr, flush=True))
    try:
        if args.acceptance:
            engines = _csv(args.engine) or None
            probe = _intent_fields(args, (engines or ("melee-twf",))[0], acceptance_mode=True)
            fields = {k: v for k, v in probe["intent"].items() if k != "role"}
            rep = acceptance(engines, quick=args.quick, out=args.out, intent_args=fields, options=_options_from_args(args, probe["n_seeds"]), log=log)
            print(json.dumps(jsonable(rep), indent=1, sort_keys=True))
            return 0 if rep["all_ok"] else 1
        if not args.engine:
            print("--engine is required. Fix: pass --engine melee-twf (see damage.ENGINES).", file=sys.stderr)
            return 2
        parts = _intent_fields(args, args.engine)
        intent = objectives.Intent(engine=args.engine, **parts["intent"])
        options = _options_from_args(args, parts["n_seeds"])
    except (ValueError, GenerateError) as exc:
        print(f"bad arguments: {exc}", file=sys.stderr)
        return 2
    try:
        res = run(intent, args.out, resume=args.resume, log=log, options=options)
    except GenerateError as exc:
        print(f"generate failed: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:      # noqa: BLE001 - exit code 4 is the documented internal failure
        import traceback
        traceback.print_exc()
        print(f"internal failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4
    if args.json:
        slim = {k: res[k] for k in ("run_id", "dir", "short", "cold_start", "stats")}
        slim["short_reason"], slim["why_short"] = res["run"]["short_reason"], res["run"]["why_short"]
        slim["proposals"] = [{k: p[k] for k in ("id", "role", "fingerprint", "vector_tier1", "vector_tier2", "vector_tier2_lo", "flags", "seed_id")} |
                             {"verdict": p["verdict"]["verdict"], "d_share_of_gain": p["gain_over_seed"]["d_share_of_gain"]} for p in res["proposals"]]
        slim["front"] = [e["fingerprint"] for e in res["front"]]
        print(json.dumps(jsonable(slim), indent=1, sort_keys=True))
    else:
        print(f"{res['run_id']}: {len(res['proposals'])} proposals ({'SHORT' if res['short'] else 'complete'}) in {res['dir']}")
        if res["short"]:
            print("\n".join(res["run"]["why_short"] or ["Short: " + res["run"]["short_reason"]]))      # findings B2, B10: the cause in words, not an exit code
        if res["proposals"]:
            d = Path(res["dir"]) / "proposals"
            first = d / f"{res['proposals'][0]['id']}.build.txt"
            print(f"Next: each proposal is a build.txt in {d}; read {Path(res['dir']) / 'report.txt'} for the figures and what each one assumes.\n"
                  f"      Check one: python -m ddoengine.legal {first}   then   python -m service report {first}")
    return 3 if res["short"] else 0
