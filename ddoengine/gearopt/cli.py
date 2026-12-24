"""Markdown rendering of a result (``render_md``) and the command line (``main``; ``python -m ddoengine.gearopt``).

Depends on ``base``, ``model``, ``report`` and ``search``.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .. import criteria
from .base import SPELL_ELEMENTS, SPELL_SCHOOLS, mob_save
from .buildswap import replace_gear_block
from .model import SolverMissing
from .report import _pct
from .search import optimise, optimise_leveling


def render_md(result: dict) -> str:
    """Markdown report of a result: the set, the per-slot justification with engine figures, floors, sets, solver status."""
    L: list = []
    _md_header(L, result)
    _md_quick(L, result)
    _md_slots(L, result)
    _md_checks(L, result)
    _md_fil_sets(L, result)
    _md_mrr(L, result)
    _md_notes(L, result)
    return "\n".join(L) + "\n"


def _md_header(L: list, r: dict) -> None:
    """Title, objective, DPS scale, rank-only and DC notes, solver status."""
    L.append(f"# Gear set: {r['build']}")
    L.append("")
    L.append(f"Engine `{r['engine']}`, role `{r['role']}`, level {r['level']}, content `{r['content']}`, scenario `{r.get('scenario', 'P_reaper')}`. Objective {r['objective']['formula']} "
             f"with exponents {r['objective']['exponents']} (evidence D). J = {r['J']['value']:.4g}, figures {r['J']['parts']}.")
    o = r["objective"]
    sc_ = r.get("dps_scales") or {}
    if sc_.get("dps_search") is not None:
        L.append("")
        L.append(f"DPS scale: J is evaluated in scenario `{sc_['scenario']}` (a legendary raid boss at Reaper 6: damage dealt x0.303), model DPS "
                 f"{sc_['dps_search']:,.0f}; the same set on the plain dummy (`P_dummy`, the scale of `rankings.md`) is {sc_['dps_P_dummy']:,.0f}. "
                 "Compare sets with sets of the same scenario only.")
    if r.get("rank_only"):
        L.append("")
        L.append("rank_only: the model of this engine is not validated; read the set as a ranking of items, not as a value.")
    if o.get("dc_school"):
        L.append("")
        L.append(f"DC: school {o['dc_school']}, DC {o.get('dc_value')}, landing chance {_pct(r['J']['parts'].get('dc'))} against a mob save of "
                 f"{mob_save(r['level'], o.get('dc_skull', 6)):.1f} (skull {o.get('dc_skull')}; calibration C/D, see `src#maint-criteres-roles`).")
    _md_rotation(L, r)
    s = r["solver"]
    L.append("")
    if r.get("quick") is not None:
        L.append(f"Result: quick mode ({r['quick']['budget_s']:g} s budget), not the full search (distance and changes in the Quick mode section below).")
    elif s.get("proven_optimal", s.get("status") == "OPTIMAL"):
        L.append(f"Result: exact for the model's search space (every round OPTIMAL), then checked by a plain single-slot swap search "
                 f"({(r.get('local_search') or {}).get('passes', '?')} pass(es)).")
    else:
        L.append(f"Result: best found, not proven optimal (gap {_pct(s.get('worst_gap_J', s.get('gap_J')))} on the linear model, round statuses "
                 f"{', '.join(s.get('statuses') or [str(s.get('status'))])}); 'exact' only describes the model's search space.")
    L.append("")
    L.append(f"Solver: {s['status']} (last round), gap on the linear model {_pct(s.get('gap_J'))}, {s['rounds']} round(s), OR-Tools {s['ortools']}; "
             f"{r.get('evaluations', '?')} engine evaluations in {r.get('seconds', '?')} s.")


def _md_quick(L: list, r: dict) -> None:
    """The ``--quick`` section: start, end, distance to the full search and the changes that matter most (absent without the flag)."""
    q = r.get("quick")
    if not q:
        return
    L.append("")
    L.append("## Quick mode")
    L.append("")
    L.append(f"Start: {q['start']}. J {q['J_start']:.4g} -> {q['J_final']:.4g} (x{q['J_ratio']:.3f}); wearable: {'yes' if q['legal'] else 'NO'}; "
             f"never below the start: {'yes' if q['score_not_below_start'] else 'NO'}. {q['rounds']} round(s), {q['seconds_so_far']} s of {q['budget_s']:g} s"
             f"{', stopped: ' + q['stopped'] if q.get('stopped') else ''}; solver {q['solver_status']}.")
    L.append("")
    L.append(f"Distance to the full search: {q['distance']}. Run without --quick for the proof and the per-slot justification.")
    unmet = [f"{f['stat']} {f['value']} < {f['min']}" for f in r.get("floors", ()) if f.get("pass") is False]
    if unmet:
        L.append("")
        L.append(f"Floors not met by this set: {'; '.join(unmet)}. A longer run (or none of --quick) may meet them.")
    tc = q["top_changes"]
    L.append("")
    if not tc["steps"]:
        L.append("No change to the start set raises the score.")
        return
    L.append(f"Changes that matter most ({len(tc['steps'])} of {tc['all_changes']}, best first, each applied on top of the previous ones):")
    L.append("")
    for i, st in enumerate(tc["steps"], 1):
        why = " (J falls a little: the change meets a floor, the score rises)" if st["J_ratio"] < 1.0 else ""
        L.append(f"{i}. {st['slot']}: {st['from']} -> {st['to']} (J x{st['J_ratio']:.3f}, cumulative x{st['J_ratio_cumulative']:.3f}){why}")
    if tc.get("rest"):
        rest = tc["rest"]
        L.append(f"{len(tc['steps']) + 1}. the other {len(rest['changes'])} change(s) ({', '.join(rest['changes'])}) together: J x{rest['J_ratio']:.3f}, cumulative x{rest['J_ratio_cumulative']:.3f}")


def _md_rotation(L: list, r: dict) -> None:
    """The DPS model line of a result priced by the build model (nothing for the default sheet model)."""
    rot = r.get("rotation")
    if not rot:
        return
    priced = ", ".join(f"{n} {d:,}" for n, d in rot.get("spells_priced") or ()) or "none"
    given = f"rotation given: {', '.join(map(str, rot['given']))}" if isinstance(rot.get("given"), list) else (
        "rotation given as a spec" if rot.get("given") else f"no rotation given (engine pool: {rot.get('mode') or 'unknown'})")
    L.append("")
    L.append(f"DPS model: build model with the gear text cleared; {given}; spells priced at the result (DPS each): {priced}. "
             f"Main element {r.get('main_element')}.")


def _md_slots(L: list, r: dict) -> None:
    """The slot table, the per-slot justification and the filigrees."""
    L.append("")
    L.append("## Slots")
    L.append("")
    L.append("| Slot | Item | Augments | J lost without it [D] | Score lost without it [D] | Moves [per stat letter] |")
    L.append("|---|---|---|---|---|---|")
    for slot, row in r["slots"].items():
        mv = ", ".join(f"{m['stat']} {m['delta']:+g} [{m['evidence']}]" for m in row.get("moves", []))
        L.append(f"| {slot} | {row['item']} | {', '.join(row['augments']) or '-'} | {_pct(row.get('delta_J'))} | {_pct(row.get('delta_score'))} | {mv or '-'} |")
    L.append("")
    L.append("A negative figure means the engine prefers the runner-up on that measure. The result is chosen on the score "
             "(log J minus the floor penalty), so a slot can lose J on purpose to meet a floor.")
    L.append("")
    L.append("## Justification")
    L.append("")
    for slot, row in r["slots"].items():
        L.append(f"- **{slot}**: {row['justification']}")
    L.append("")
    L.append("## Filigrees")
    L.append("")
    for f in r["filigrees"]:
        L.append(f"- {f['name']}: J lost without it {_pct(f.get('delta_J'))} [D]")


def _md_checks(L: list, r: dict) -> None:
    """Floors, caps and active sets."""
    L.append("")
    L.append("## Floors")
    L.append("")
    for f in r["floors"]:
        L.append(f"- {f['stat']} >= {f['min']}: {f['value']} {'pass' if f['pass'] else 'FAIL' if f['pass'] is not None else 'NOT EVALUATED'} "
                 f"({f.get('source')}, level {f.get('level')})")
    L.append("")
    L.append("## Caps")
    L.append("")
    for c in r.get("caps", []):
        state = ("not applicable" if not c.get("applies", True) else "n/a" if c["over"] is None else "OVER" if c["over"] else "under")
        sign = '<=' if c.get('direction') == 'lower' else '>='
        condition = ', ' + c['condition'] if c.get('condition') else ''
        modelled = 'modelled' if c.get('modelled') else c.get('note', 'not modelled')
        L.append(f"- {c['stat']} {sign} cap {c['cap']} ({c['kind']}{condition}): {c['value']} {state}; {modelled}")
    L.append("")
    L.append("## Sets")
    L.append("")
    for st in r["sets_active"]:
        L.append(f"- {st['set']} ({st['pieces']} pieces): tiers {st['tiers']} {st['text']}")
    L.append("")


def _md_mrr(L: list, r: dict) -> None:
    """The MRR coupling line (only with ``--mrr-coupling``)."""
    c = r.get("mrr_coupling")
    if not c:
        return
    L.append("")
    if "raw_ref" not in c:
        L.append(f"MRR coupling: not applied ({c.get('reason')})")
        return
    cap = "no cap in force" if c["cap_ref"] is None else f"cap {c['cap_ref']:g}"
    if c.get("armour_rule") is not None:
        cap = ("the reference has no cap" if c["cap_ref"] is None else f"the reference's cap {c['cap_ref']:g}") + \
            ", the cap follows the worn armour (Cloth / Light stances only)"
    L.append(f"MRR coupling: effective MRR priced exactly (reference raw {c['raw_ref']:g}, {cap}; {c['slope_at_ref'] * 100:.3f}% J per point at the reference)")


def _md_fil_sets(L: list, r: dict) -> None:
    """The ``--fil-sets`` section: every forced set-tier probe with its J delta against the incumbent (absent without the flag)."""
    fs = r.get("fil_sets")
    if not fs:
        return
    L.append("## Filigree set probes (--fil-sets)")
    L.append("")
    if fs.get("note"):
        L.append(f"- {fs['note']}")
    else:
        L.append(f"- capacity {fs['capacity']} ({fs['sentient_slots']} sentient + {fs['artifact_slots']} artifact), budget {fs['budget']}, "
                 f"{len(fs['probes'])} probes ({fs.get('pairs_tried', 0)} pairs), {fs.get('unprobed_tiers', 0)} tiers left unprobed; "
                 f"adopted: {fs['adopted'] or 'none (the search result stays)'}")
        L.append("")
        L.append("| probe | J vs incumbent | forced | adopted |")
        L.append("|---|---|---|---|")
        for p in fs["probes"]:
            L.append(f"| {p['plan']} | {p['J_delta_pct']:+.2f}% (score {p['score_delta']:+.4f}) | {len(p['forced'])} | {'yes' if p['adopted'] else ''} |")
    L.append("")


def _md_notes(L: list, r: dict) -> None:
    """Pruning of the intrinsic slots, warnings, wear rules and what the model does not price."""
    if r.get("pruning"):
        L.append("## Pruning of the intrinsic slots")
        L.append("")
        for slot, p in r["pruning"].items():
            L.append(f"- {slot}: {p['pool']} candidates after dominance, {p['shortlist']} kept (best {p['per_kind_limit']} per kind by {p['ranked_by']}); "
                     "the others are never evaluated")
        L.append("")
    if r.get("warnings"):
        L.append("## Warnings")
        L.append("")
        for w in r["warnings"]:
            L.append(f"- {w}")
        L.append("")
    L.append("## Wear rules")
    L.append("")
    for n in r["wear"] + r["wear_dropped"]:
        L.append(f"- {n}")
    if r["unpriced"] or r["unmodelled"]:
        L.append("")
        L.append("## Not priced by the model (the engine still counts what it can)")
        L.append("")
        for n in r["unpriced"]:
            L.append(f"- {n}")
        for u in r["unmodelled"]:
            L.append(f"- effect {u['effect']} x{u['count']}")


def _add_rotation_args(ap) -> None:
    """The opt-in rotation / DPS-model / seeding options (all default to today's behaviour)."""
    g = ap.add_argument_group("rotation-aware pricing and seeding (opt-in)")
    g.add_argument("--rotation", default=None, help="the build's spells, comma-separated (DDO names, same grammar as buildopt), e.g. "
                   "'Scorching Ray,Delayed Blast Fireball': prices the DPS with the build model on that rotation only (implies --dps-model build)")
    g.add_argument("--dps-model", default=None, choices=("sheet", "build", "sheet-rotation"), help="sheet (default): the sheet-only spell model that casts every class "
                   "spell; build: damage.evaluate with the build (its ## Rotation / ## Spells, SLAs, tree procs), about 10x slower; sheet-rotation: the "
                   "sheet model restricted to the owned class spells of --rotation (fast, no SLAs / tree procs / Epic Strikes)")
    g.add_argument("--fast-rotation", action="store_true", help="with --rotation, price it with the fast sheet-rotation model instead of the build model "
                   "(same as --dps-model sheet-rotation); without this flag --rotation keeps implying the build model")
    g.add_argument("--main-element", default=None, choices=SPELL_ELEMENTS, help="main element of the spell_power.* floors (default: the element of the "
                   "build model's highest-DPS spell, else of the Cannith baseline)")
    g.add_argument("--seed-gear", action="store_true", help="start from the build's own gear text instead of the Cannith baseline")


def _quick_seconds(text: str) -> float:
    """argparse type of ``--quick``: a finite number of seconds, at least the minimum budget (a clear message, no traceback)."""
    import argparse
    from .quick import budget_of
    try:
        return budget_of(float(text))
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e) if "Fix:" in str(e) else f"{text!r} is not a number of seconds. Fix: pass e.g. --quick 90.") from None


def _add_quick_args(ap) -> None:
    """The opt-in time-boxed mode (default off: the output is unchanged without it)."""
    ap.add_argument("--quick", nargs="?", const=90.0, default=None, type=_quick_seconds, metavar="SECONDS",
                    help="time-boxed answer (default 90 s on 4 cores): starts from the build's own gear, one wall-clock CP-SAT solve per round, no single-slot swap "
                    "search, no per-slot justification; always a wearable set not worse than the start; reports the distance to the full search and the 3 changes "
                    "that matter most. Progress lines on stderr. Without it nothing changes")


def _add_filsets_args(ap) -> None:
    """The opt-in forced filigree set-tier probing pass (default off: the result is unchanged without it)."""
    g = ap.add_argument_group("filigree set probing (opt-in)")
    g.add_argument("--fil-sets", action="store_true", help="after the search, force each filigree set tier the model may miss (and pairs of "
                   "sets), score it with the real evaluator and keep the best if it beats the result; every probe is reported")
    g.add_argument("--fil-sets-max", type=int, default=None, metavar="N", help="at most N probes (default 48, about 0.3 s each)")


def _add_mrr_args(ap) -> None:
    """The opt-in exact MRR / MRR cap coupling (default off: the result is unchanged without it)."""
    ap.add_argument("--mrr-coupling", action="store_true", help="price the effective MRR min(MRR, MRR cap) exactly in the CP-SAT model "
                    "(a move that raises both, e.g. a filigree set giving MRRCap with MRR pieces, is valued); adds a little solve time")


def _filsets_kw(args) -> dict:
    """The ``optimise`` keywords of the filigree set probing options that were given."""
    kw: dict = {}
    if args.fil_sets:
        kw["fil_sets"] = True
        if args.fil_sets_max is not None:
            kw["fil_sets_max"] = args.fil_sets_max
    return kw


def _mrr_kw(args) -> dict:
    """The ``optimise`` keyword of the MRR coupling option when given."""
    return {"mrr_coupling": True} if args.mrr_coupling else {}


def _rotation_kw(args) -> dict:
    """The ``optimise`` keywords of the rotation / seeding options that were given."""
    kw: dict = {}
    if args.rotation:
        kw["rotation"] = [x.strip() for x in args.rotation.split(",") if x.strip()]
    if args.dps_model:
        kw["dps_model"] = args.dps_model
    elif args.fast_rotation and args.rotation:
        kw["dps_model"] = "sheet-rotation"
    if args.main_element:
        kw["element"] = args.main_element
    if args.seed_gear:
        kw["seed_gear"] = True
    return kw


def _parse_levels(ap, args) -> list:
    """The ``--levels`` list as ints (argparse error with a ``Fix:`` line when invalid); ``[]`` when the option is absent."""
    if args.levels is None:
        return []
    try:
        levels = [int(x) for x in args.levels.split(",") if x.strip()]
    except ValueError:
        levels = []
    if not levels or any(not 1 <= lv <= 36 for lv in levels):
        ap.error(f"--levels {args.levels!r} is not a comma list of levels in 1..36. Fix: pass e.g. --levels 4,8,12.")
    if args.leveling:
        ap.error("--levels and --leveling are mutually exclusive. Fix: use --leveling for the standard bands or --levels for an explicit list.")
    return levels


def _base_build_path(ap, args) -> str:
    """The build.txt that ``--write-build`` edits (``--base-build``, else the positional build when it is a .txt file)."""
    path = args.base_build or (args.build if args.build.lower().endswith(".txt") else None)
    if not path:
        ap.error("--write-build needs a build.txt to edit. Fix: pass --base-build BUILD.txt (the positional build is not a .txt file).")
    return path


def _default_level(args, build) -> int:
    """``--level`` when given, else the build's own level for a ``.DDOBuild`` (a level-34 character must not be offered level-35 items), else 36."""
    if args.level is not None:
        return args.level
    if str(args.build).lower().endswith(".ddobuild"):
        lv = int(getattr(build, "level", 0) or 0)
        if 1 <= lv <= 36:
            return lv
    return 36


def _out_path(out: str, suffix: str) -> str:
    """``OUT.txt`` + ``-L12`` -> ``OUT-L12.txt``."""
    if not suffix:
        return out
    stem, dot, ext = out.rpartition(".")
    return f"{stem}{suffix}.{ext}" if dot and "/" not in ext else out + suffix


def _write_build(base_path: str, out: str, result: dict, say, load) -> None:
    """Write ``base_path`` with its Gear block swapped for ``result['gear_text']`` to ``out``, then check it loads back."""
    with open(base_path, encoding="utf-8", newline="") as f:
        text = f.read()
    new = replace_gear_block(text, result.get("gear_text") or "")
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    try:
        load(out)
        say(f"wrote {out} (reloads with buildmodel.load)")
    except Exception as e:  # noqa: BLE001 - report, the file stays for inspection
        say(f"wrote {out} but it does not reload: {e}")


def _optimise_levels(build, levels: list, args, kw: dict, base_path, load) -> list:
    """One :func:`optimise` per level (``band_level`` set), saving ``--out-json`` and ``--write-build`` after each level."""
    out = []
    for lv in levels:
        kw["progress"](f"=== level {lv}")
        r = optimise(build, level=lv, **kw)
        r["band_level"] = lv
        out.append(r)
        clean = [{k: v for k, v in x.items() if not k.startswith("_")} for x in out]
        if args.out_json:
            with open(args.out_json, "w", encoding="utf-8") as f:
                json.dump(clean, f, indent=1, default=str)
        if base_path:
            try:
                _write_build(base_path, _out_path(args.write_build, f"-L{lv}"), clean[-1], kw["progress"], load)
            except (ValueError, OSError) as e:       # a level that cannot be written does not lose the following levels
                kw["progress"](f"level {lv}: --write-build failed, continuing: {e}")
    return out


def main(argv=None) -> int:
    import argparse
    from .. import buildmodel
    ap = argparse.ArgumentParser(prog="python -m ddoengine.gearopt", description="Exact gear optimiser (CP-SAT over every combination).")
    ap.add_argument("build", help="ddobuildhub id, JSON path or build.txt")
    ap.add_argument("--role", default=None, choices=criteria.roles())
    ap.add_argument("--level", type=int, default=None, help="character level the set is built for (default: the build's own level for a .DDOBuild, "
                    "so that no item above it is proposed; 36 for every other build)")
    ap.add_argument("--content", default=None, choices=criteria.CONTENTS, help="content (default solo_r4_r7; leveling with --levels)")
    ap.add_argument("--leveling", action="store_true", help="one optimisation per leveling band")
    ap.add_argument("--rare", action="store_true", help="count the rare effects of filigrees")
    ap.add_argument("--scenario", default=None, help="endgame scenario (default P_endgame: Reaper points of a typical endgame "
                    "character; P_reaper for a character with few Reaper points)")
    ap.add_argument("--dc-school", default=None, choices=SPELL_SCHOOLS, help="school of the DC objective (default: the build's best school "
                    "with its own gear); also turns the dc term on for a role that has none")
    ap.add_argument("--objective", default=None, help="override exponents, e.g. 'dps=0.5,dc=2'")
    ap.add_argument("--no-craft", action="store_true", help="exclude every Cannith Crafted item (a character with no crafting level)")
    ap.add_argument("--exclude-sources", default="", help="comma list of item source classes to refuse (raid, event, craft, store, exchange)")
    # ---- account profile (opt-in; ddoengine/accountprofile.py, docs/account-profile.example.json)
    ap.add_argument("--profile", metavar="FILE", default=None, help="account profile JSON: owned packs, allowed source kinds, rare chests, augment / filigree policy")
    ap.add_argument("--no-raid", action="store_true", help="profile shortcut: no raid item, augment or filigree (implies --augments strict and by-menu filigrees unless given)")
    ap.add_argument("--no-rare-chest", action="store_true", help="profile shortcut: refuse (Rare)-only chest items and augment drops")
    ap.add_argument("--only-packs", default=None, metavar="'A|B'", help="profile shortcut: items only from these packs (or level-up rewards)")
    ap.add_argument("--only-quests", default=None, metavar="'A|B'", help="profile shortcut: items only from these quests (or level-up rewards)")
    ap.add_argument("--ban-augment", default=None, metavar="REGEX", help="profile shortcut: refuse augments whose name matches")
    ap.add_argument("--ban-filigree", default=None, metavar="REGEX", help="profile shortcut: refuse filigrees whose name matches")
    ap.add_argument("--augments", default=None, choices=("lenient", "strict", "generic", "packs"), help="profile shortcut: augment source policy")
    ap.add_argument("--time-limit", type=float, default=60.0, help="CP-SAT seconds per round")
    ap.add_argument("--k-best", type=int, default=5)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--md", metavar="OUT", default=None, help="write the markdown report")
    _add_rotation_args(ap)
    _add_filsets_args(ap)
    _add_mrr_args(ap)
    _add_quick_args(ap)
    # --- opt-in build writing and explicit leveling levels (see the gearopt notes, "CLI: --write-build and --levels") ---
    ap.add_argument("--levels", metavar="L1,L2,...", default=None, help="one optimisation per listed level (1..36), content leveling unless "
                    "--content is given; excludes --leveling")
    ap.add_argument("--write-build", metavar="OUT.txt", default=None, help="write the build with its ## Gear block replaced by the result's "
                    "gear_text (suffix -L<level> per level with --levels, -<band start> with --leveling)")
    ap.add_argument("--base-build", metavar="BUILD.txt", default=None, help="build.txt whose other sections --write-build keeps "
                    "(default: the positional build when it is a .txt file)")
    ap.add_argument("--out-json", metavar="FILE", default=None, help="with --levels: rewrite this JSON list after each level")
    args = ap.parse_args(argv)
    levels = _parse_levels(ap, args)
    if args.out_json and not levels:
        ap.error("--out-json needs --levels (it rewrites the list of per-level results). Fix: add --levels L1,L2,... or use --json.")
    if args.write_build:
        base_path = _base_build_path(ap, args)
    try:
        build = buildmodel.load(args.build)
    except (OSError, ValueError, SyntaxError, KeyError) as e:      # missing, empty or truncated file, unknown id: one line, no traceback
        text = str(e) if "Fix:" in str(e) else f"{type(e).__name__}: {e}. Fix: give the path of an existing, complete .DDOBuild or build.txt file."
        print(f"cannot read {args.build}: {text}", file=sys.stderr)
        return 2
    say = lambda m: print(m, file=sys.stderr)          # noqa: E731
    obj = None
    if args.objective:
        obj = {k.strip(): float(v) for k, v in (x.split("=", 1) for x in args.objective.split(",") if x.strip())}
    content = args.content or ("leveling" if levels else "solo_r4_r7")
    kw = dict(role=args.role, content=content, rare=args.rare, scenario=args.scenario, dc_school=args.dc_school, objective=obj, no_craft=args.no_craft,
              exclude_sources=tuple(x.strip() for x in args.exclude_sources.split(",") if x.strip()), time_limit=args.time_limit, k_best=args.k_best, rounds=args.rounds,
              workers=args.workers, progress=say)
    kw.update(_rotation_kw(args))
    kw.update(_filsets_kw(args))
    kw.update(_mrr_kw(args))
    if args.quick is not None:
        kw["quick"] = args.quick
        kw["workers"] = args.workers or 4
    if args.md:                                         # fail before the search, not after it: the report folder must exist
        try:
            Path(args.md).resolve().parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            print(f"cannot write {args.md}: {e}. Fix: give --md a path in a folder you can write to.", file=sys.stderr)
            return 2
    kw["advise"] = True                                 # the CLI shows the advisory warnings the library keeps off by default
    if any((args.profile, args.no_raid, args.no_rare_chest, args.only_packs, args.only_quests, args.ban_augment, args.ban_filigree, args.augments)):
        from . import profile_filter as pf
        try:
            kw["profile"] = pf.from_options(
                pf.load(args.profile), no_raid=args.no_raid, no_rare_chest=args.no_rare_chest, only_packs=args.only_packs,
                only_quests=args.only_quests, ban_augment=args.ban_augment, ban_filigree=args.ban_filigree, augments=args.augments)
        except pf.ProfileError as e:
            print(e, file=sys.stderr)
            return 2
    try:
        if levels:
            results = _optimise_levels(build, levels, args, kw, base_path if args.write_build else None, buildmodel.load)
        elif args.leveling:
            results = optimise_leveling(build, **kw)
        else:
            results = [optimise(build, level=_default_level(args, build), **kw)]
    except SolverMissing as e:
        print(e, file=sys.stderr)
        return 2
    clean = [{k: v for k, v in r.items() if not k.startswith("_")} for r in results]
    if args.write_build and not levels:
        for r in clean:
            band = r.get("band")
            try:
                _write_build(base_path, _out_path(args.write_build, f"-{band[0]}" if args.leveling and band else ""), r, say, buildmodel.load)
            except (ValueError, OSError) as e:
                say(f"--write-build failed: {e}. Fix: check that the base build and the output path are readable and writable.")
                return 2
    if args.json:
        print(json.dumps(clean if (args.leveling or levels) else clean[0], indent=1, default=str))
    md = "\n".join(render_md(r) for r in clean)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(md)
    if not args.json:
        print(md)
    return 0
