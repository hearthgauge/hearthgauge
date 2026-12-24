"""Gold-case report and the ``python -m ddoengine.stats`` command line. Depends on ``api`` and ``consts``."""
from __future__ import annotations

import copy

from .api import compute
from .consts import PARAM_RANGES, PARAMS


#: Local fallback of the posted-parse conditions (design S1) while ``scenario.P_parse`` does not exist; the three roles of ``--gold``.
#: Reaper investment of a typical R10 player (melee: Grim Barricade 45 + Dread Adversary 35, caster: Dire Thaumaturge 80), Martial Sphere
#: Doublestrike on (Fortification / MRR stances off: "all" over-corrects fort 366 -> 396 against the declared 377), offensive toggles on,
#: Builder quirks off, metamagics for casters. Level D; only quantifies the gap, never a default.
def parse_conditions() -> dict:
    """``GOLD_WHATIF`` read from ``scenario`` (design S1: one copy of the parse profile, owned by WP2).

    The Reaper trees and metamagic hypotheses per role are ``scenario.PARSE_WHATIF`` (same objects, copied); the keys common to every role
    (``epic_past_life_stances``, ``rare``, ``toggles``, ``builder_fidelity``) are those of ``scenario.EXTRA_PROFILES["P_parse"]``. A role
    ``none`` (Axlett: no assumption, metamagics = dedicated variant of the sheet) stays empty."""
    from .. import scenario as scenario_mod
    prof = scenario_mod.EXTRA_PROFILES["P_parse"]
    common = {k: copy.deepcopy(prof[k]) for k in ("epic_past_life_stances", "rare", "toggles", "builder_fidelity") if k in prof}
    out = {role: ({**common, **copy.deepcopy(extra)} if extra else {}) for role, extra in scenario_mod.PARSE_WHATIF.items()}
    return out


GOLD_WHATIF = parse_conditions()


GOLD_KIND = {"b7f87373": "caster", "53f237bc": "none"}      # les autres cas d'or sont de mêlée


def gold_report(ids=None, directory=None) -> list:
    """Compare la feuille de base puis la feuille « hypothèses » aux valeurs notées des cas d'or ; liste de lignes.

    Chaque ligne : ``{case, stat, declared, base, whatif, base_ok, whatif_ok}``. Sert à src#maint-notes-stats.
    """
    import json
    from pathlib import Path

    from .. import buildmodel, validate
    root = Path(__file__).resolve().parent.parent.parent
    folder = Path(directory) if directory else root / "data" / "validation"
    rows = []
    for cid in ids or ("96f13b28", "c44e9a0f", "eaa2c167", "48dfa698", "53f237bc", "b7f87373"):
        case = json.loads((folder / f"{cid}.json").read_text(encoding="utf-8"))
        build = buildmodel.load(str(root / case["build_ref"]))
        extra = GOLD_WHATIF[GOLD_KIND.get(cid, "melee")]
        sheets = [compute(build, validate.build_scenario(case["conditions"])),
                  compute(build, validate.build_scenario({**case["conditions"], **extra}))]
        for name, entry in (case.get("stats") or {}).items():
            if entry.get("scored") is False:
                continue
            key = entry.get("key", name)
            out = {"case": cid, "stat": name, "declared": entry["v"]}
            for tag, sheet in zip(("base", "whatif"), sheets):
                _, raw = validate.resolve_key(sheet["values"], key) if key else (False, None)
                model = validate._num(raw)
                out[tag] = model
                out[f"{tag}_ok"] = bool(model is not None and validate.compare(entry, model, name, key)["passed"])
            rows.append(out)
    return rows


def main(argv=None) -> int:
    """Diagnostic CLI: ``python -m ddoengine.stats <build> [--scenario P0] [--show stat ...]``."""
    import argparse
    import json

    from .. import buildmodel, scenario as scenario_mod
    ap = argparse.ArgumentParser(prog="python -m ddoengine.stats", description="Stat sheet of a build.")
    ap.add_argument("build", nargs="?", help="ddobuildhub id, JSON path or build.txt")
    ap.add_argument("--gold", action="store_true", help="base / what-if table of the 6 gold cases (src#maint-notes-stats)")
    ap.add_argument("--scenario", default="P0")
    ap.add_argument("--stance", action="append", default=[], help="scenario stance (repeatable)")
    ap.add_argument("--show", nargs="*", default=[], help="print the breakdown of these stats")
    ap.add_argument("--level", type=int, default=None, help="evaluate the build at this character level (1..36, round 7 S2)")
    ap.add_argument("--toggles", default=None, help="scenario toggles: none, auto or a comma-separated list of stance names")
    ap.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                    help="override a PARAMS entry for this run (repeatable; value read as JSON, e.g. swf_alacrity=true)")
    ap.add_argument("--params", action="store_true", help="print PARAMS with evidence level, source and sweep range, then exit")
    args = ap.parse_args(argv)
    if args.params:
        for name, (val, lvl, src) in PARAMS.items():
            print(f"[{lvl}] {name} = {val!r}  range={PARAM_RANGES.get(name)}\n      {src}")
        return 0
    if args.gold:
        for r in gold_report():
            f = lambda x: "—" if x is None else f"{x:g}"       # noqa: E731
            print(f"{r['case']}  {r['stat']:<18} declared {f(r['declared']):>10}  base {f(r['base']):>8} "
                  f"{'ok' if r['base_ok'] else '--'}  what-if {f(r['whatif']):>8} {'ok' if r['whatif_ok'] else '--'}")
        return 0
    if not args.build:
        ap.error("build requis (ou --gold)")
    build = buildmodel.load(args.build)
    over = {"stances": set(args.stance)} if args.stance else {}
    if args.toggles:
        over["toggles"] = args.toggles if args.toggles in ("none", "auto") else [t.strip() for t in args.toggles.split(",") if t.strip()]
    sc = scenario_mod.get(args.scenario, **over)
    params = {}
    for item in args.param:
        name, _, raw = item.partition("=")
        if name not in PARAMS:
            ap.error(f"unknown parameter {name!r}. Fix: run with --params to list the names")
        try:
            params[name] = json.loads(raw)
        except ValueError:
            params[name] = raw
    sheet = compute(build, sc, level=args.level, params=params or None)
    for key, val in sheet["values"].items():
        if isinstance(val, dict) and key in ("spell_power", "spell_crit", "spell_crit_damage", "skills", "skill_totals"):
            val = {k: round(x, 1) for k, x in val.items() if x}
        print(f"{key:24} {val}")
    for stat in args.show:
        print(f"--- {stat}")
        for c in sheet["breakdowns"].get(stat, []):
            flag = "" if c.get("applied", True) else "  [x]"
            print(f"  {c['points'] if c.get('applied', True) else 0:>8g}  {c['bonus']:<18} {c['source']}{flag}")
    print(json.dumps(sheet["context"], ensure_ascii=False, default=str)[:600])
    for w in sheet["warnings"][:20]:
        print("!", w)
    return 0
