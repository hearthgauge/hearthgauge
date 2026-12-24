"""API-14 step 0: measured inventory of the French strings of the engine and the service.

    python3 tools/i18n_inventory.py [--json OUT.json] [--no-static] [--strict]

Two measurements (stdlib only, never rebuilds the cache):

* DYNAMIC: the report of every synthetic fixture (``tests/engine/fixtures/synthetic``) plus the request variants that switch the
  optional blocks on (leveling, leveling_reaper, show_group; per-skull scores with ``--skull-scores``) and one ``compare``; every string leaf of the JSON is
  classified. ``french`` = an accented French letter, or at least two words of the stopword list (so unaccented French is caught).
* STATIC: every string literal (``ast``; f-string pieces included) of ``ddoengine/*.py`` and ``service/*.py`` that is French.
  A literal is counted once per occurrence; the count is a measure of the work, not of what reaches a report.

``--strict`` exits 1 when a DYNAMIC French string remains (the CI check of API-14: no French string reaches a public field).
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ACCENT = re.compile(r"[àâäçéèêëîïôöùûüœÿÀÂÇÉÈÊÎÔÙÛ]")
STOPWORDS = frozenset("""le la les des du de un une et ou pour avec sans est sont dans par sur pas aucun aucune que qui ce cette au aux
non ni mais donc car si plus moins tout tous toute elle il ils leur leurs son sa ses mes nos vos ne se en entre vers chez selon
valeur valeurs niveau niveaux seulement afin ainsi comme fois peut doit sont etre être avoir fait faire hors contre sous
jamais encore deja déjà puis lors alors lorsque quand parce voir lire ligne fichier calcul calculé calculée""".split())
WORD = re.compile(r"[A-Za-zÀ-ÿ']+")


def is_french(text: str) -> bool:
    if not isinstance(text, str) or len(text) < 4:
        return False
    if ACCENT.search(text):
        return True
    words = [w.lower() for w in WORD.findall(text)]
    if len(words) < 3:
        return False
    return sum(1 for w in words if w in STOPWORDS) >= 2


# ------------------------------------------------------------------------------------------------ dynamic
def leaves(x, path="$"):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from leaves(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from leaves(v, f"{path}[]")
    elif isinstance(x, str):
        yield path, x


def dynamic_reports(skull_scores: bool = False) -> list[tuple[str, dict]]:
    from service import compare, load_build, report
    syn = ROOT / "tests" / "engine" / "fixtures" / "synthetic"
    out, builds = [], {}
    for p in sorted(syn.glob("synthetic-*.DDOBuild")):
        raw = p.read_bytes()
        builds[p.stem] = raw
        out.append((p.stem, report(load_build(raw))))
    names = sorted(builds)
    if names:
        first = builds[names[0]]
        out.append((names[0] + "+leveling", report(load_build(first), leveling=True)))
        out.append((names[0] + "+reaper", report(load_build(first), leveling_reaper=True, reaper_points="some", reaper_skull_scores=skull_scores)))
        out.append((names[0] + "+group", report(load_build(first), show_group=True)))
        caster = builds.get("synthetic-caster", first)
        out.append(("compare", compare(load_build(first), load_build(caster))))
        out.append(("compare-same-engine", compare(load_build(first), load_build(first))))
    return out


def dynamic(skull_scores: bool = False) -> dict:
    per_path: Counter = Counter()
    unique: dict = {}
    total = 0
    per_report = {}
    for name, rep in dynamic_reports(skull_scores):
        n = 0
        for path, text in leaves(rep):
            total += 1
            if is_french(text):
                n += 1
                per_path[path] += 1
                unique.setdefault(text, path)
        per_report[name] = n
    return {"strings_seen": total, "french_leaves": sum(per_report.values()), "french_unique": len(unique), "per_report": per_report,
            "by_path": dict(per_path.most_common()), "examples": dict(list(unique.items())[:400])}


# ------------------------------------------------------------------------------------------------ static
def literals(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
            yield node.lineno, text


def static() -> dict:
    per_file: dict = {}
    for pkg in ("ddoengine", "service"):
        for p in sorted((ROOT / pkg).glob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            doc_lines = set()
            for node in ast.walk(tree):                     # module/class/function docstrings are not report strings
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node, clean=False):
                    first = node.body[0]
                    doc_lines.add(first.lineno)
            seen = set()
            n = 0
            for ln, text in literals(tree):
                if (ln, text) in seen or ln in doc_lines:
                    continue
                seen.add((ln, text))
                if is_french(text):
                    n += 1
            if n:
                per_file[f"{pkg}/{p.name}"] = n
    return {"total": sum(per_file.values()), "per_file": dict(sorted(per_file.items(), key=lambda kv: -kv[1]))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", help="write the full result here")
    ap.add_argument("--no-static", action="store_true")
    ap.add_argument("--skull-scores", action="store_true", help="also compute the per-skull Reaper scores (about 90 s more)")
    ap.add_argument("--strict", action="store_true", help="exit 1 when a French string reaches a report")
    a = ap.parse_args(argv)
    res = {"dynamic": dynamic(a.skull_scores)}
    if not a.no_static:
        res["static"] = static()
    d = res["dynamic"]
    print(f"dynamic: {d['french_leaves']} French string leaves in {len(d['per_report'])} outputs ({d['french_unique']} distinct, of {d['strings_seen']} strings)")
    for k, v in d["per_report"].items():
        print(f"  {k}: {v}")
    if "static" in res:
        print(f"static: {res['static']['total']} French literals")
        for f, n in list(res["static"]["per_file"].items())[:25]:
            print(f"  {f}: {n}")
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return 1 if a.strict and d["french_leaves"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
