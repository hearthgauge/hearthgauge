#!/usr/bin/env python3
"""Rebuild every table that is copied or computed from the DDO Builder data, in one command.

    python tools/rebuild_tables.py                   fetch the pinned DDO Builder data if missing, then rebuild the cache and the tables
    python tools/rebuild_tables.py --xml DIR         use the DDO Builder data you already downloaded (a folder with Output/DataFiles inside)
    python tools/rebuild_tables.py --check           change nothing; say what is missing or stale
    python tools/rebuild_tables.py --force           rebuild even when the cache looks fresh

DDO Builder (https://github.com/Maetrim/DDOBuilderV2) has no licence, so none of its data ships in this repository. Everything derived from
it is rebuilt here from your own download, at the commit pinned in ``tools/ddobuilder.sha``:

  1. data      ``data/ddobuilder``: the XML files, fetched by ``tools/fetch-ddobuilder.sh`` (or given with ``--xml``)
  2. cache     ``data/cache``: the parsed rules (``python -m ddoengine.cache``)
  3. tables    the derived tables the engine reads, built from the cache:
               ``data/actives/parsed_actives.json``, ``data/spells/spells.json``, ``data/spells/slas.json``, ``data/spells/dice_conflicts.json``,
               ``data/leveling/cc-sources.json``, ``data/sustain/sources.json``, and the ``classes`` field of ``data/spells/spell_slots.json``
  4. verify    every derived table has rows and every data file the engine hashes into its stamp is present

Each step prints OK or FAIL with its time; a failure ends with a ``Fix:`` line. Running it again is harmless. Python 3.11+, standard library only.
Exit codes: 0 done (or nothing to do), 1 a step failed or ``--check`` found a problem, 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DDOBUILDER = ROOT / "data" / "ddobuilder"
MARKER = ".ddobuilder-sha"
#: The tables computed from the DDO Builder data, with the command that builds each (``{py}`` is this interpreter).
TABLES = (
    ("data/actives/parsed_actives.json", ["{py}", "-m", "ddoengine.actives", "--build-tables"]),
    ("data/spells/spells.json", ["{py}", "-m", "ddoengine.spells", "--build-tables"]),
    ("data/spells/slas.json", None),                 # written by the spells command above
    ("data/spells/dice_conflicts.json", None),       # written by the spells command above
    ("data/leveling/cc-sources.json", ["{py}", "tools/build_cc_sources.py"]),
    ("data/sustain/sources.json", ["{py}", "tools/dataops/make_sustain.py"]),
    # Hand-written fields plus a ``classes`` field copied from the Builder class files: the file ships with ``classes`` empty (tools/public/blank.json).
    ("data/spells/spell_slots.json", ["{py}", "tools/validation/spell_slots_extract.py"]),
)


class StepError(Exception):
    """A step failed; the message ends with a ``Fix:`` line."""


def pinned_sha(root: Path = ROOT) -> str:
    """The DDO Builder commit pinned in ``tools/ddobuilder.sha``."""
    p = root / "tools" / "ddobuilder.sha"
    try:
        sha = p.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise StepError(f"cannot read {p}: {exc.strerror}.\nFix: restore tools/ddobuilder.sha from the repository.") from None
    if len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha):
        raise StepError(f"{p} does not hold a 40-character commit id.\nFix: restore tools/ddobuilder.sha from the repository.")
    return sha


def data_state(root: Path = ROOT) -> str:
    """'ok' when ``data/ddobuilder`` is at the pinned commit, 'other' when it holds another commit or none is recorded, 'missing' when absent."""
    d = root / "data" / "ddobuilder"
    if not (d / "Output" / "DataFiles").is_dir():
        return "missing"
    mark = d / MARKER
    return "ok" if mark.is_file() and mark.read_text(encoding="utf-8").strip() == pinned_sha(root) else "other"


def table_rows(path: Path) -> int | None:
    """Number of rows of a derived table (a list, or the main list or dict of a document); ``None`` when the file is missing or not JSON."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(d, list):
        return len(d)
    for key in ("rows", "spells", "conflicts", "sources", "heal_spells", "classes"):
        if isinstance(d, dict) and isinstance(d.get(key), (list, dict)):
            return len(d[key])
    return len(d) if isinstance(d, dict) else 0


def engine_data_files(root: Path = ROOT) -> list[str]:
    """Data files the engine hashes into its stamp (``score.ENGINE_DATA_FILES``), as paths relative to ``root``, read without importing the engine."""
    import ast
    src = (root / "ddoengine" / "score.py").read_text(encoding="utf-8")
    out: list[str] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "ENGINE_DATA_FILES" for t in node.targets):
            for tup in (n for n in ast.walk(node.value) if isinstance(n, ast.Tuple)):
                for elt in tup.elts:                      # each element is ROOT / "data" / "a" / "b.json"
                    parts, cur = [], elt
                    while isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div):
                        if isinstance(cur.right, ast.Constant) and isinstance(cur.right.value, str):
                            parts.append(cur.right.value)
                        cur = cur.left
                    if isinstance(cur, ast.Name) and cur.id == "ROOT" and len(parts) > 1 and parts[-1] == "data":
                        out.append("/".join(reversed(parts)))
    return out


def table_path(rel: str, root: Path = ROOT) -> Path:
    """Where a derived table lives: the slot rows go to ``data/cache`` when the tracked file ships without them (see the extractor)."""
    local = root / "data" / "cache" / Path(rel).name
    return local if rel == "data/spells/spell_slots.json" and not table_rows(root / rel) and local.is_file() else root / rel


def verify(root: Path = ROOT) -> list[str]:
    """Problems with the derived tables and the files the stamp reads; ``[]`` when all is in place."""
    bad = []
    for rel, _ in TABLES:
        n = table_rows(table_path(rel, root))
        if n is None:
            bad.append(f"{rel} is missing")
        elif n == 0:
            bad.append(f"{rel} has no rows")
    for rel in engine_data_files(root):
        if not (root / rel).is_file():
            bad.append(f"{rel} is missing (the engine reads it and would fall back silently, which changes figures)")
    if not (root / "data" / "cache" / "meta.json").is_file():
        bad.append("data/cache/meta.json is missing (the cache was not built)")
    return bad


def run(cmd: list[str], what: str, fix: str, env: dict | None = None) -> None:
    """Run ``cmd`` in the repository root; raise StepError with ``fix`` when it fails."""
    r = subprocess.run([sys.executable if c == "{py}" else c for c in cmd], cwd=ROOT, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-8:])
        raise StepError(f"{what} failed (exit {r.returncode}).\n{tail}\nFix: {fix}")


def _commit_of(folder: Path) -> str | None:
    """The DDO Builder commit of a downloaded folder: its ``.ddobuilder-sha`` marker, else ``git rev-parse HEAD``, else ``None`` (a zip download)."""
    mark = folder / MARKER
    if mark.is_file():
        return mark.read_text(encoding="utf-8").strip()
    if (folder / ".git").exists() and shutil.which("git"):
        r = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    return None


def step_data(xml: Path | None) -> str:
    """Make ``data/ddobuilder`` the pinned DDO Builder data: copy ``xml`` when given, else fetch it."""
    sha = pinned_sha()
    if xml is not None:
        if not (xml / "Output" / "DataFiles" / "Spells.xml").is_file():
            raise StepError(f"{xml} does not look like the DDO Builder data (no Output/DataFiles/Spells.xml).\n"
                            "Fix: pass the folder you cloned from https://github.com/Maetrim/DDOBuilderV2 (the one that contains Output).")
        have = _commit_of(xml)
        if have is not None and have != sha:
            raise StepError(f"{xml} is at commit {have[:7]} but this tree is pinned to {sha[:7]}; the tables would not match the published figures.\n"
                            f"Fix: run `git -C {xml} checkout {sha}` (or leave --xml out to fetch the pinned commit).")
        if xml.resolve() != DDOBUILDER.resolve():
            if DDOBUILDER.is_symlink():
                raise StepError("data/ddobuilder is a symbolic link; this command never writes through a link.\nFix: remove the link, then run again.")
            tmp = DDOBUILDER.with_name("ddobuilder.tmp")
            if tmp.exists():
                shutil.rmtree(tmp)
            shutil.copytree(xml, tmp, ignore=shutil.ignore_patterns(".git"))
            if DDOBUILDER.exists():
                shutil.rmtree(DDOBUILDER)
            tmp.rename(DDOBUILDER)
        if have == sha:
            (DDOBUILDER / MARKER).write_text(sha + "\n", encoding="utf-8")
            return f"copied from {xml} at {sha[:7]}"
        return f"copied from {xml}; its commit is unknown (zip download), so it is not checked against {sha[:7]}"
    if data_state() == "ok":
        return f"already at {sha[:7]}"
    if shutil.which("git") is None or shutil.which("bash") is None:
        raise StepError("git or bash is not available to fetch the DDO Builder data.\n"
                        "Fix: clone https://github.com/Maetrim/DDOBuilderV2 at the commit in tools/ddobuilder.sha yourself, then run "
                        "`python tools/rebuild_tables.py --xml <that folder>`.")
    run(["bash", "tools/fetch-ddobuilder.sh", "data/ddobuilder"], "the DDO Builder download",
        "check the network and that git can reach github.com, then run again (or use --xml with your own download).")
    return f"fetched at {sha[:7]}"


def step_cache(force: bool) -> str:
    """Build ``data/cache`` from the XML."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    run(["{py}", "-m", "ddoengine.cache"] + (["--force"] if force else []), "the cache build",
        "read the lines above; if the XML changed format, use the commit pinned in tools/ddobuilder.sha.", env)
    return "cache built"


def step_tables() -> str:
    """Build the derived tables, each after the cache."""
    for rel, cmd in TABLES:
        if cmd is not None:
            run(cmd, f"building {rel}", "read the lines above; the cache must be built first (step 2).")
    return f"{len(TABLES)} tables"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xml", metavar="DIR", help="DDO Builder data you already downloaded (a clone that contains Output/DataFiles)")
    ap.add_argument("--check", action="store_true", help="change nothing; report what is missing")
    ap.add_argument("--force", action="store_true", help="rebuild the cache even when it looks fresh")
    a = ap.parse_args(argv)
    if a.check:
        try:
            state = data_state()
        except StepError as e:
            print("FAIL data:", e)
            return 1
        problems = verify()
        if state != "ok":
            problems.insert(0, f"data/ddobuilder is {state} (the pinned commit is not in place)")
        for p in problems:
            print("FAIL", p)
        if problems:
            print("Fix: python tools/rebuild_tables.py")
            return 1
        print("OK: DDO Builder data, cache and derived tables are in place")
        return 0
    steps = (("data", lambda: step_data(Path(a.xml) if a.xml else None)), ("cache", lambda: step_cache(a.force)), ("tables", step_tables))
    for name, fn in steps:
        t0 = time.monotonic()
        try:
            msg = fn()
        except StepError as e:
            print(f"FAIL {name} ({time.monotonic() - t0:.0f}s): {e}")
            return 1
        print(f"OK   {name} ({time.monotonic() - t0:.0f}s): {msg}", flush=True)
    problems = verify()
    for p in problems:
        print("FAIL verify:", p)
    if problems:
        print("Fix: read the lines above, then run `python tools/rebuild_tables.py --force`.")
        return 1
    print("OK   verify: every derived table has rows and every data file of the stamp is present")
    return 0


if __name__ == "__main__":
    sys.exit(main())
