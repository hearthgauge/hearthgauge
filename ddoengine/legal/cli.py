"""Command line: ``kb_builds``, ``audit_kb`` and ``main`` (``python -m ddoengine.legal``). Depends on ``rules``, ``access`` and ``checker``."""
from __future__ import annotations

import json
import sys

from .. import buildmodel as bm
from .. import cache
from .rules import MODES, ROOT
from .access import Access
from .checker import check
from .gear_check import check_gear
from .declared import check_declared


# --------------------------------------------------------------------------- command line

def kb_builds(data=None) -> list:
    """The KB builds (the KB build files (*.json)) loaded through :mod:`buildmodel`, sorted by file name."""
    out = []
    for f in sorted((ROOT / "data" / "builds").glob("*.json")):
        out.append(bm.load(str(f), data=data))
    return out


def audit_kb(mode: str = "audit", data=None, builds=None) -> dict:
    """Check every KB build in ``mode``. Returns ``{"mode","n","ok","rate","rows":[{"id","name","ok","codes","errors"}]}``."""
    D = data if data is not None else cache.load()
    acc = {"audit": Access.audit(), "lenient": None, "strict": Access.endgame()}[mode]
    rows = []
    for b in builds if builds is not None else kb_builds(D):
        r = check(b, D, acc)
        rows.append({"id": str((b.raw or {}).get("id", ""))[:8], "name": b.name, "ok": r["ok"],
                     "codes": sorted({v["code"] for v in r["violations"] if v["severity"] == "error"}), "errors": r["errors"]})
    n_ok = sum(r["ok"] for r in rows)
    return {"mode": mode, "n": len(rows), "ok": n_ok, "rate": n_ok / max(1, len(rows)), "rows": rows}


def main(argv=None) -> int:
    """CLI: ``python -m ddoengine.legal --audit-kb [--mode audit|lenient|strict] [--json]`` or ``<ref> ...`` to check builds.
    A ref prints ``N errors, M warnings: <name> ...`` first and the exit code is 1 when any build has an error."""
    import argparse
    ap = argparse.ArgumentParser(prog="python -m ddoengine.legal", description="DDO build legality checker")
    ap.add_argument("refs", nargs="*", help="build ids, build.txt or .DDOBuild paths to check")
    ap.add_argument("--audit-kb", action="store_true", help="check the 107 KB builds and print the pass rate")
    ap.add_argument("--mode", choices=MODES, default=None,
                    help="strictness; default: the build as its file declares it for refs (same answer as the report), audit for --audit-kb")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--gear", action="store_true", help="add the opt-in filigree carrier rules to the gear check")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    D = cache.load()
    if a.audit_kb:
        a.mode = a.mode or "audit"
        res = audit_kb(a.mode, D)
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            for r in res["rows"]:
                print(f"{r['id']} {'ok  ' if r['ok'] else 'FAIL'} {', '.join(r['codes'])}  {r['name'][:50]}")
            print(f"pass rate ({a.mode}): {res['ok']}/{res['n']} = {100 * res['rate']:.1f}%")
        return 0 if res["ok"] else 1
    bad = 0
    for ref in a.refs:
        try:
            if str(ref).lower().endswith(".ddobuild"):
                from .. import ddobuild_import
                b = ddobuild_import.load(ref, data=D)
            else:
                b = bm.load(ref, data=D)
        except (OSError, ValueError, KeyError, SyntaxError) as e:      # ParseError is a SyntaxError: a broken or missing file is an answer, not a traceback
            print(f"cannot read {ref}: {type(e).__name__}: {e}\nFix: give the path of an existing, complete .DDOBuild or build.txt file.", file=sys.stderr)
            return 2
        if a.mode is None:       # the default: the file as it declares itself, the same answer as ddodata.py check and the report
            r = check_declared(b, D, gear_filigrees=a.gear)
            label, extra = "declared", {}
        else:
            acc = {"audit": Access.audit(), "lenient": None, "strict": Access.endgame()}[a.mode]
            r = check(b, D, acc)
            if a.gear:
                g = check_gear(b, None, acc, D, filigrees=True)
                r = {**r, "ok": r["ok"] and g["ok"], "errors": r["errors"] + g["errors"], "warnings": g["warnings"] + r["warnings"]}   # gear first: the display cap below must not hide them
            label, extra = a.mode, {"budgets": r.get("budgets")}
        bad += not r["ok"]
        if a.json:
            print(json.dumps({"n_errors": len(r["errors"]), "n_warnings": len(r["warnings"]), "ok": r["ok"], "errors": r["errors"],
                              "warnings": r["warnings"], **extra}, ensure_ascii=False, indent=1, default=str))
        else:
            print(f"{len(r['errors'])} errors, {len(r['warnings'])} warnings: {b.name} ({label}) {'OK' if r['ok'] else 'ILLEGAL'}")
            for e in r["errors"]:
                print("  ERROR  ", e)
            for w in r["warnings"][:25]:
                print("  warning", w)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
