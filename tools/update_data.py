#!/usr/bin/env python3
"""Update the DDO Builder data and refresh the data version file (axis 05 section 5.1, steps 1 to 6).

    python3 tools/update_data.py --dry-run                 print the plan, change nothing, no network
    python3 tools/update_data.py --sha <40 hex>            run the steps at that DDO Builder commit
    python3 tools/update_data.py --latest                  same, at the upstream HEAD (git ls-remote)
    python3 tools/update_data.py --refresh-version         only rewrite data/DATA-VERSION.json from the
                                                           pinned SHA and the game-update ledger
    python3 tools/update_data.py --game-update 82.1        stamp this ledger entry (must exist in the ledger)
    python3 tools/update_data.py --with-corpus             private checkout only: also run the steps that read
                                                           the private notes, the wiki and the build corpus
    python3 tools/update_data.py --regen-gearsets          also run tools/gen_gearsets.py (about 2.8 h of CPU)

Steps (1, waiting for the upstream publication, is external):
  2. fetch the XML at the target commit into data/ddobuilder
  3. pin the commit in tools/ddobuilder.sha (written last, with the version file: a failing step 4 to 6 leaves the old pin)
  4. rebuild the derived cache (python3 -m ddoengine.cache --force)
  5. check the CC sources file (with --with-corpus: also item sources and the monster table check;
     gear sets on request)
  6. with --with-corpus: revalidate against the known builds (python3 -m ddoengine.legal --audit-kb)
Then data/DATA-VERSION.json is rewritten (DDO Builder SHA, game update, date) together with a drift report
(cache counts before and after). The game update and its date come from the ledger data/game-updates.json
(never from the private notes): --game-update if given, else the stamp already in the version file when the SHA did
not change, else the latest ledger entry on or before the Builder commit date; otherwise the script stops and
asks for --game-update (it never guesses). The script runs on a clean public tree. Steps 7 to 10 of the axis
(release notes, rules outside the XML, DPS recalibration, reference builds) stay manual: the script says so.

The data version file is the single place that says which data a report was computed on; read it with
``read_version()``. ``--dry-run`` never writes and never touches the network; its only subprocess is the read-only local ``git show`` that
dates the Builder commit (``commit_date``), so that it previews the same game update as the real run.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "service"))
import freshness  # noqa: E402  (the ledger loader, service/freshness.py; loaded alone, without the service package)

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM = "https://github.com/Maetrim/DDOBuilderV2.git"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
VERSION_REL = "data/DATA-VERSION.json"
SCHEMA = 1
# Mandatory keys of the version file (a test pins them).
KEYS = ("schema", "ddobuilder_sha", "game_update", "game_update_date", "refreshed_on")


class UpdateError(Exception):
    """User-facing failure; the message ends with a 'Fix:' sentence."""


def read_pinned_sha(root: Path = ROOT) -> str:
    p = root / "tools" / "ddobuilder.sha"
    if not p.exists():
        raise UpdateError(f"{p} is missing. Fix: restore tools/ddobuilder.sha from git.")
    sha = p.read_text(encoding="utf-8").strip()
    if not SHA_RE.match(sha):
        raise UpdateError(f"{p} does not hold a 40-hex commit. Fix: write the DDO Builder commit SHA in it.")
    return sha


def commit_date(sha: str, root: Path = ROOT) -> str | None:
    """ISO date of the DDO Builder commit in data/ddobuilder, or None when the checkout is not available."""
    r = subprocess.run(["git", "-C", str(root / "data" / "ddobuilder"), "show", "-s", "--format=%cs", sha],
                       capture_output=True, text=True)
    out = r.stdout.strip()
    return out if r.returncode == 0 and re.match(r"^\d{4}-\d{2}-\d{2}$", out) else None


def display_date(iso: str) -> str:
    """ISO ledger date -> the DD/MM/YYYY form of DATA-VERSION.json (kept for the report schema and the samples)."""
    y, m, d = iso.split("-")
    return f"{d}/{m}/{y}"


def resolve_game_update(root: Path, sha: str, explicit: str | None = None, on_or_before: str | None = None) -> tuple[str, str]:
    """(update number, ledger date as DD/MM/YYYY) for the data at `sha`. Order: --game-update; the stamp already in
    the version file when the SHA is unchanged; the latest ledger entry on or before the commit date. Never guesses."""
    try:
        updates = freshness.load_updates(root)
        by_number = {e["number"]: e for e in updates}
        if explicit:
            if explicit not in by_number:
                raise UpdateError(f"update {explicit!r} is not in {freshness.LEDGER_REL}. Fix: add the entry from the official "
                                  "release notes (number, date, notes_url), then rerun.")
            e = by_number[explicit]
        else:
            e = None
            try:
                cur = json.loads((root / VERSION_REL).read_text(encoding="utf-8"))
                if cur.get("ddobuilder_sha") == sha and cur.get("game_update") in by_number:
                    e = by_number[cur["game_update"]]
            except (OSError, ValueError):
                pass
            if e is None and on_or_before:
                e = freshness.latest_on_or_before(updates, freshness.parse_date(on_or_before, "commit date"))
            if e is None:
                raise UpdateError("cannot tell which game update the data at this commit belongs to. "
                                  "Fix: pass --game-update <number> (an entry of data/game-updates.json).")
    except freshness.LedgerError as err:
        raise UpdateError(str(err)) from None
    return e["number"], display_date(e["date"])


def build_version(root: Path = ROOT, today: str | None = None, game_update: str | None = None,
                  on_or_before: str | None = None, sha: str | None = None) -> dict:
    sha = sha or read_pinned_sha(root)
    update, update_date = resolve_game_update(root, sha, game_update, on_or_before)
    return {
        "schema": SCHEMA,
        "ddobuilder_sha": sha,
        "game_update": update,
        "game_update_date": update_date,
        "refreshed_on": today or datetime.date.today().isoformat(),
    }


def read_version(root: Path = ROOT) -> dict:
    """The data version of this checkout. Raises UpdateError when the file is missing or malformed."""
    p = root / VERSION_REL
    if not p.exists():
        raise UpdateError(f"{p} is missing. Fix: python3 tools/update_data.py --refresh-version.")
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise UpdateError(f"{p} is not valid JSON ({e}). Fix: python3 tools/update_data.py --refresh-version.")
    missing = [k for k in KEYS if k not in v]
    if missing or not SHA_RE.match(str(v.get("ddobuilder_sha", ""))):
        raise UpdateError(f"{p} lacks {missing or 'a valid ddobuilder_sha'}. Fix: python3 tools/update_data.py --refresh-version.")
    return v


def write_version(root: Path = ROOT, today: str | None = None, game_update: str | None = None,
                  on_or_before: str | None = None) -> dict:
    v = build_version(root, today, game_update, on_or_before)
    (root / VERSION_REL).write_text(json.dumps(v, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return v


def cache_counts(root: Path = ROOT) -> dict:
    p = root / "data" / "cache" / "meta.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("counts", {})
    except (OSError, json.JSONDecodeError):
        return {}


def drift(before: dict, after: dict) -> dict:
    """Per-kind change of the cache counts: {kind: [before, after]} for the kinds that moved."""
    return {k: [before.get(k), after.get(k)] for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)}


def plan(sha: str | None, regen_gearsets: bool = False, root: Path = ROOT, with_corpus: bool = False) -> list[dict]:
    """The ordered steps as data: {step, title, cmd (argv list, None for a file write)}.
    The corpus steps (they read the private notes, the wiki or the build corpus) exist only with with_corpus."""
    py = sys.executable or "python3"
    d = root / "data" / "ddobuilder"
    steps = [
        {"step": 2, "title": "fetch the XML at the target commit", "cmd": ["git", "-C", str(d), "fetch", "origin"]},
        {"step": 2, "title": "check out the target commit", "cmd": ["git", "-C", str(d), "-c", "advice.detachedHead=false", "checkout", sha or "<target sha>"]},
        {"step": 3, "title": "pin the commit in tools/ddobuilder.sha (written with the version file, once steps 4 to 6 pass)", "cmd": None},
        {"step": 4, "title": "rebuild the derived cache", "cmd": [py, "-m", "ddoengine.cache", "--force"]},
    ]
    if with_corpus:
        steps.append({"step": 5, "title": "regenerate item sources (private corpus)", "cmd": [py, "tools/classify_item_sources.py"]})
    steps.append({"step": 5, "title": "check the CC sources file", "cmd": [py, "tools/build_cc_sources.py", "--check"]})
    if with_corpus:
        steps.append({"step": 5, "title": "check the monster table (private corpus)", "cmd": [py, "tools/build_monsters.py", "--check-table"]})
    if regen_gearsets:
        steps.append({"step": 5, "title": "regenerate the gear sets (about 2.8 h CPU)", "cmd": [py, "tools/gen_gearsets.py"]})
    if with_corpus:
        steps.append({"step": 6, "title": "revalidate against the known builds (private corpus)", "cmd": [py, "-m", "ddoengine.legal", "--audit-kb"]})
    steps.append({"step": 6, "title": "rewrite data/DATA-VERSION.json", "cmd": None})
    return steps


MANUAL = ("Steps 7 to 10 stay manual: add the new game update to data/game-updates.json from the official release notes "
          "(the version file reads the update from it), rules outside the XML, DPS recalibration, reference builds. "
          "Regenerate the gear sets (--regen-gearsets) and the catalogue before publishing numbers computed on the new data.")


def latest_upstream_sha() -> str:
    r = subprocess.run(["git", "ls-remote", UPSTREAM, "HEAD"], capture_output=True, text=True)
    sha = r.stdout.split()[0] if r.returncode == 0 and r.stdout.split() else ""
    if not SHA_RE.match(sha):
        raise UpdateError(f"cannot read the upstream HEAD ({r.stderr.strip() or 'no output'}). Fix: pass --sha <commit>.")
    return sha


def run_plan(sha: str, regen_gearsets: bool, root: Path = ROOT, today: str | None = None,
             game_update: str | None = None, with_corpus: bool = False) -> dict:
    """Execute the steps. Stops at the first failing command (a check that fails is a failure)."""
    before = cache_counts(root)
    if game_update:  # fail before touching anything when the requested entry does not exist
        resolve_game_update(root, read_pinned_sha(root), game_update)
    pin = root / "tools" / "ddobuilder.sha"
    for s in plan(sha, regen_gearsets, root, with_corpus):
        print(f"[step {s['step']}] {s['title']}", flush=True)
        if s["cmd"] is not None:
            r = subprocess.run(s["cmd"], cwd=root)
            if r.returncode != 0:
                moved = ("; the checkout in data/ddobuilder may already be at the new commit and the cache may be half rebuilt"
                         if s["step"] >= 4 else "")
                raise UpdateError(f"step {s['step']} failed ({' '.join(s['cmd'])}, exit {r.returncode}). "
                                  f"Fix: read the output above; tools/ddobuilder.sha and the version file were not rewritten{moved}.")
    # Engine loop 109: the pin used to be written at step 3, so a failing rebuild or check left a new pin next to the old version file.
    version = build_version(root, today, game_update, commit_date(sha, root), sha=sha)    # may stop: nothing written yet
    pin.write_text(sha + "\n", encoding="utf-8")
    (root / VERSION_REL).write_text(json.dumps(version, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"version": version, "drift": drift(before, cache_counts(root))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print the plan; no write, no subprocess, no network")
    ap.add_argument("--sha", help="DDO Builder commit to move to (40 hex)")
    ap.add_argument("--latest", action="store_true", help="move to the upstream HEAD")
    ap.add_argument("--refresh-version", action="store_true", help="only rewrite data/DATA-VERSION.json")
    ap.add_argument("--regen-gearsets", action="store_true")
    ap.add_argument("--game-update", help="ledger entry (data/game-updates.json) to stamp, e.g. 82.1")
    ap.add_argument("--with-corpus", action="store_true", help="private checkout only: also run the steps that read the private notes and the corpus")
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = Path(a.root)
    try:
        if a.sha and not SHA_RE.match(a.sha):
            raise UpdateError(f"{a.sha!r} is not a 40-hex commit. Fix: pass the full SHA.")
        if a.dry_run:
            target = a.sha or ("<upstream HEAD, resolved at run time>" if a.latest else read_pinned_sha(root))
            print(f"DRY RUN: nothing is changed. Target DDO Builder commit: {target}")
            for s in plan(a.sha, a.regen_gearsets, root, a.with_corpus):
                print(f"  step {s['step']}: {s['title']}" + (f"\n      $ {' '.join(s['cmd'])}" if s["cmd"] else ""))
            try:
                if a.latest and not a.sha:
                    print("Would write: the upstream HEAD is only known at run time, so the version file is not previewed.")
                else:
                    sha = a.sha or read_pinned_sha(root)
                    print("Would write:", build_version(root, game_update=a.game_update, sha=sha,
                                                        on_or_before=commit_date(sha, root)))
            except UpdateError as e:
                print(f"Would stop before writing the version file: {e}")
            print(MANUAL)
            return 0
        if a.refresh_version:
            print(json.dumps(write_version(root, game_update=a.game_update,
                                           on_or_before=commit_date(read_pinned_sha(root), root)), indent=1))
            return 0
        if not (a.sha or a.latest):
            raise UpdateError("no target. Fix: pass --sha <commit>, --latest, --refresh-version or --dry-run.")
        res = run_plan(a.sha or latest_upstream_sha(), a.regen_gearsets, root, game_update=a.game_update,
                       with_corpus=a.with_corpus)
        print("Version:", json.dumps(res["version"]))
        print("Drift (cache counts, before -> after):", json.dumps(res["drift"]) if res["drift"] else "none")
        print(MANUAL)
        return 0
    except UpdateError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
