"""Summary document (``catalog-summary.json``) and the ``python -m ddoengine.catalog`` command line.

Depends on every other submodule. Entry points: :func:`summary`, :func:`write_summary`, :func:`main`.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .. import damage, gear
from . import own as own_mod
from .core import CATALOG_VERSION, CatalogError, CONTENT_LEVELS, GEN_DIR, MIN_ENGINE_SEEDS, SEED_MIN_BEFORE_RELATED, _data
from .kb import _CATALOG, base_notices, _records, build_catalog, engine_sizes, kb_ids
from .access import _unaccessible, access_tables
from .candidates import pool_sizes
from .selection import seed_candidates, seed_report, seed_survey

def _package_doc() -> str:
    """Docstring of the ``ddoengine.catalog`` package (its first line is the CLI description)."""
    import importlib
    return importlib.import_module(__package__).__doc__ or ""


def summary(data=None) -> dict:
    """Pool sizes per engine (premium view = the whole KB), seed candidates per content tier and thin engines.

    This is the content of ``data/generated/catalog-summary.json``. An engine with fewer than ``MIN_ENGINE_SEEDS`` seed
    candidates at a tier is too thin to seed from the KB there: ``seed_report`` runs the cold start for it.
    """
    data = _data(data)
    build_catalog(data)
    sizes = engine_sizes()
    engines = {}
    for eng in sorted(damage.ENGINES):
        entry = dict(pool_sizes(eng, {"content": "premium"})) if eng in sizes else {"builds": 0, "adequate_builds": 0}
        entry.update(sizes.get(eng, {"builds": 0, "adequate": 0, "contradictions": 0, "thin": True}))
        entry["builds"] = entry.get("builds", 0)
        entry["seed_candidates"] = {t: len(seed_candidates(eng, {"content": t})) for t in CONTENT_LEVELS}
        entry["kit_candidates"] = {t: (len([r for r in kb_ids(eng) if not _records()[r]["adequate"]
                                           and not _unaccessible(_records()[r], {"content": t})])
                                       if gear.load_kits().get(eng) else 0) for t in CONTENT_LEVELS}
        entry["cold_start"] = {t: entry["seed_candidates"][t] + min(entry["kit_candidates"][t], SEED_MIN_BEFORE_RELATED
                                                                   - entry["seed_candidates"][t]) < MIN_ENGINE_SEEDS
                               for t in CONTENT_LEVELS}
        engines[eng] = entry
    return {"version": CATALOG_VERSION, "hash": _CATALOG["hash"], "engines": engines,
            "thin_engines": {t: sorted(e for e, v in engines.items() if v["cold_start"][t]) for t in CONTENT_LEVELS},
            "access": access_tables(data)}


def write_summary(data=None, survey: bool = False) -> Path:
    """Write ``data/generated/catalog-summary.json`` (stable name, rewritten on every build); ``survey`` adds the real seed counts."""
    doc = summary(data)
    if survey:
        doc["seed_survey"] = seed_survey(data=data)
    GEN_DIR.mkdir(parents=True, exist_ok=True)
    path = GEN_DIR / "catalog-summary.json"
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return path


def main(argv=None) -> int:
    """CLI: ``--build`` mines the KB and writes the summary; ``--pools ENGINE``; ``--seeds ENGINE [--content C]``."""
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ddoengine.catalog", description=_package_doc().split("\n")[0])
    ap.add_argument("--build", action="store_true", help="mine the KB (forced) and write data/generated/catalog-*.json")
    ap.add_argument("--summary", action="store_true", help="print pool sizes per engine")
    ap.add_argument("--survey", action="store_true", help="also count real seeds per engine and tier (legal-checked, about 30 s)")
    ap.add_argument("--pools", metavar="ENGINE")
    ap.add_argument("--seeds", metavar="ENGINE")
    ap.add_argument("--content", default="vip", choices=CONTENT_LEVELS)
    ap.add_argument("--own", action="store_true", help="list the builds of data/my-builds/ the catalog uses, and those it skipped with the reason")
    ap.add_argument("--add", metavar="FILE", help="copy a .DDOBuild, build.txt or ddobuildhub .json file into data/my-builds/ (see --name, --author, --source-url)")
    ap.add_argument("--remove", metavar="ID_OR_FILE", help="delete one build of data/my-builds/ (its id from --own, or its file name)")
    ap.add_argument("--name"), ap.add_argument("--author"), ap.add_argument("--source-url")
    ap.add_argument("--packs", default="", help="comma list of paid packs / universal trees the account owns beyond its tier (review F7)")
    args = ap.parse_args(argv)
    packs = tuple(x.strip() for x in args.packs.split(",") if x.strip())
    if args.add or args.remove:
        try:
            if args.add:
                got = own_mod.add_build(args.add, name=args.name, author=args.author, url=args.source_url)
                print(f"added {got['file']} as {got['id']} ({got['name']!r}, author {got['author']!r}, source {got['url']!r})")
                for w in got["warnings"][:5]:
                    print(f"  warning: {w}")
            if args.remove:
                print(f"removed {own_mod.remove_build(args.remove)}")
        except CatalogError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        args.own = True
    if args.own:
        doc = build_catalog(force=True)
        own = doc.get("own") or {"loaded": [], "skipped": []}
        for o in own["loaded"]:
            print(f"used     {o['id']}  {o['engine']:12} {o['name']!r} by {o['author']!r} ({o['file']}) {o['url'] or ''}")
        for o in own["skipped"]:
            print(f"skipped  {o['file']}: {o['reason']}")
        if not own["loaded"] and not own["skipped"]:
            print(f"no builds in {own_mod.OWN_DIR}. Fix: python -m ddoengine.catalog --add <file> (or python ddobh.py add <ddobuildhub link>).")
    if args.build:
        build_catalog(force=True)
        print(f"wrote {write_summary(survey=args.survey)}")
    if args.survey:
        if not args.build:                      # --build already wrote the summary with the survey
            print(f"wrote {write_summary(survey=True)}")
        doc = json.loads((GEN_DIR / "catalog-summary.json").read_text(encoding="utf-8"))
        for eng, tiers in doc.get("seed_survey", {}).items():
            print(f"{eng:12} " + "  ".join(f"{t}: {v['engine_seeds']} seeds (+{v['kit_gear']} kit, {v['related']} donors)"
                                           f"{' COLD' if v['cold_start'] else ''}" for t, v in tiers.items()))
    if args.pools:
        print(json.dumps(pool_sizes(args.pools, {"content": args.content, "packs": packs}), indent=1))
    if args.seeds:
        rep = seed_report({"engine": args.seeds, "content": args.content, "packs": packs, "rng_seed": 1})
        for s in rep["seeds"]:
            print(f"{s['source']:9} {s['id']}  {s['reason']}")
        for r in rep["rejected"]:
            print(f"rejected  {r['id']}  {r['reason']}")
        print(f"cold_start={rep['cold_start']} legal_available={rep['legal_available']}")
        if rep.get("hint"):
            print("hint: " + rep["hint"])
        for note in rep.get("notices", ()):
            print("notice: " + note)
    return 0
