#!/usr/bin/env python3
"""Proof that a job sees the private data of one cycle run, and that what it sends back arrived whole. Stdlib only.

The data cycle sends its computing to crun, and crun may place a job on another machine (the VM) that gets a copy of the worktree. Three things
could go wrong without anyone noticing: the job reads another copy of data/cache (the shared one, or the one of an older run), a link hides the
shared data inside the worktree, or a file that the job wrote comes back damaged or only in part. This tool turns each of them into a failure:

    python3 tools/dataops/cycle_data.py stamp   --run ID --out FILE [--tree PATH ...] [--shared DIR]
        before submitting: write FILE (digest of every tree, a fresh nonce, the run id) and the marker data/ddobuilder/.cycle-private
    python3 tools/dataops/cycle_data.py verify  --manifest FILE
        first thing in the job, on whichever machine it lands: recompute the digests and compare; refuse links to outside the worktree
    python3 tools/dataops/cycle_data.py outputs --out FILE PATH ...
        last thing in the job: the digest of every file the job wrote (the list that crun must bring back)
    python3 tools/dataops/cycle_data.py check   --manifest FILE [--prune]
        after crun brought the files back: every file is there with the right size and sha256; with --prune a file of a listed folder that
        the job did not write is removed from our private copy (the job deleted it)

A tree digest is the sha256 of the sorted list "path, size, sha256 of the content". The ".git" folders are left out of the digest (crun never copies them).
Nothing here reads a secret or the network.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import time
import uuid
from pathlib import Path

DEFAULT_TREES = ["data/cache", "data/ddobuilder", "data/builds", "data/DATA-VERSION.json", "tools/ddobuilder.sha", "data/data-corrections.json"]
MARKER = "data/ddobuilder/.cycle-private"
SKIP_DIRS = {".git", "__pycache__"}
CHUNK = 1 << 20


class DataError(Exception):
    """A check failed. The message ends with 'Fix: ...'."""

    def __init__(self, message: str, fix: str):
        super().__init__(f"{message}. Fix: {fix}")


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def list_files(root: Path, rel: str) -> list[str]:
    """Relative paths (to ``root``) of the regular files under ``rel`` (a file or a folder), sorted, without .git and __pycache__."""
    p = root / rel
    if p.is_file():
        return [rel]
    out = []
    if p.is_dir():
        for dp, dn, fn in os.walk(p):
            dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
            for f in fn:
                full = Path(dp) / f
                if full.is_file() and not f.endswith(".pyc") and f != ".cycle-private":
                    out.append(str(full.relative_to(root)))
    return sorted(out)


def file_rows(root: Path, rel: str) -> list[list]:
    rows = []
    for f in list_files(root, rel):
        full = root / f
        rows.append([f, full.stat().st_size, _file_sha(full)])
    return rows


def tree_digest(rows: list[list], rel: str = "") -> str:
    """Digest of the rows; the paths are taken relative to the tree ``rel``, so the same content under two roots gives the same digest."""
    h = hashlib.sha256()
    cut = len(rel.rstrip("/")) + 1 if rel else 0
    for path, size, sha in rows:
        h.update(f"{path[cut:] if cut and path != rel else path}\t{size}\t{sha}\n".encode("utf-8"))
    return h.hexdigest()


def no_outside_links(root: Path, rel: str) -> list[str]:
    """Links under ``rel`` that point outside ``root`` (shared data hidden inside the worktree). A link is never allowed as ``rel`` itself."""
    bad = []
    p = root / rel
    if p.is_symlink():
        return [rel + " -> " + os.readlink(p)]
    if not p.is_dir():
        return bad
    rr = root.resolve()
    for dp, dn, fn in os.walk(p):
        dn[:] = [d for d in dn if d not in SKIP_DIRS]
        for name in dn + fn:
            q = Path(dp) / name
            if q.is_symlink():
                target = q.resolve()
                if rr not in target.parents and target != rr:
                    bad.append(f"{q.relative_to(root)} -> {os.readlink(q)}")
    return bad


def summarize(root: Path, trees: list[str]) -> dict:
    out = {}
    for t in trees:
        rows = file_rows(root, t)
        out[t] = {"digest": tree_digest(rows, t), "files": len(rows), "bytes": sum(r[1] for r in rows)}
    return out


# ------------------------------------------------------------------------------------------------ commands
def cmd_stamp(a) -> int:
    root = Path(".").resolve()
    trees = a.tree or DEFAULT_TREES
    for t in trees:
        bad = no_outside_links(root, t)
        if bad:
            raise DataError(f"{t} holds a link that leaves the worktree ({bad[0]})", "the cycle must work on a private copy: copy the folder instead of linking it")
    marker = root / MARKER
    marker.parent.mkdir(parents=True, exist_ok=True)
    if not marker.is_file() or json.loads(marker.read_text() or "{}").get("run") != a.run:
        marker.write_text(json.dumps({"run": a.run, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "root": str(root)}) + "\n")
    summary = summarize(root, trees)
    doc = {"run": a.run, "nonce": uuid.uuid4().hex, "stamped": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "root": str(root),
           "host": platform.node(), "trees": summary}
    if a.shared:
        shared = Path(a.shared)
        doc["shared"] = {t: tree_digest(file_rows(shared, t.split("/", 1)[1]), t.split("/", 1)[1])
                         for t in ("data/cache", "data/ddobuilder") if (shared / t.split("/", 1)[1]).exists() and t in trees}
        doc["private_differs_from_shared"] = {t: doc["shared"][t] != summary[t]["digest"] for t in doc["shared"]}
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(f"stamped run={a.run} nonce={doc['nonce'][:8]} " + " ".join(f"{t}={v['digest'][:12]}({v['files']})" for t, v in summary.items()))
    return 0


def cmd_verify(a) -> int:
    root = Path(".").resolve()
    man = json.loads(Path(a.manifest).read_text())
    for t in man["trees"]:
        bad = no_outside_links(root, t)
        if bad:
            raise DataError(f"{t} is a link that leaves the working folder here ({bad[0]})", "the job would read shared data: refuse")
    marker = root / MARKER
    got_marker = json.loads(marker.read_text()).get("run") if marker.is_file() else None
    if got_marker != man["run"]:
        raise DataError(f"the private-copy marker says run {got_marker!r}, the manifest says {man['run']!r}",
                        "this is not the private copy of that run (an older or a shared one): do not use it")
    now = summarize(root, list(man["trees"]))
    wrong = [t for t, v in man["trees"].items() if now[t]["digest"] != v["digest"]]
    if wrong:
        raise DataError("these trees differ from what the cycle stamped: " + ", ".join(f"{t} ({now[t]['files']} files, expected {man['trees'][t]['files']})" for t in wrong),
                        "the job reads another copy than the private one of the cycle: refuse")
    print("inputs verified: host=%s root=%s run=%s nonce=%s " % (platform.node(), root, man["run"], man["nonce"][:8])
          + " ".join(f"{t}={v['digest'][:12]}({v['files']} files)" for t, v in now.items())
          + " links=none marker=ok", flush=True)
    return 0


def cmd_outputs(a) -> int:
    root = Path(".").resolve()
    doc = {"written": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "host": platform.node(), "paths": {}}
    for p in a.paths:
        rel = p.rstrip("/")
        rows = file_rows(root, rel)
        kind = "dir" if (root / rel).is_dir() else "file"
        if not rows and kind == "file":
            raise DataError(f"{rel} was not written by the job", "the job did not finish the step: read its log")
        doc["paths"][rel] = {"kind": kind, "files": rows}
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, sort_keys=True) + "\n")
    print("outputs recorded: " + " ".join(f"{p}({len(v['files'])} files)" for p, v in doc["paths"].items()), flush=True)
    return 0


def check_outputs(root: Path, manifest: Path, prune: bool = False) -> dict:
    """Verify every listed file under ``root``; returns {"files": n, "pruned": [...]}. Raises DataError on a missing, short or damaged file."""
    doc = json.loads(manifest.read_text())
    n, pruned = 0, []
    for rel, spec in doc["paths"].items():
        want = {r[0]: r for r in spec["files"]}
        for f, size, sha in spec["files"]:
            full = root / f
            if not full.is_file():
                raise DataError(f"{f} is missing after the job came back", "crun pull the job's files again, or rerun the step")
            if full.stat().st_size != size or _file_sha(full) != sha:
                raise DataError(f"{f} differs from what the job wrote (size or sha256)", "the pull was cut or an older file won: rerun the step")
            n += 1
        if spec["kind"] == "dir":
            for f in list_files(root, rel):
                if f not in want:
                    if prune:
                        (root / f).unlink()
                        pruned.append(f)
                    else:
                        raise DataError(f"{f} is in {rel} here but the job did not write it", "run check with --prune: the job deleted it")
    return {"files": n, "pruned": pruned}


def cmd_check(a) -> int:
    res = check_outputs(Path(".").resolve(), Path(a.manifest), a.prune)
    print(f"outputs checked: {res['files']} files ok, {len(res['pruned'])} removed")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("stamp")
    p.add_argument("--run", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--tree", action="append")
    p.add_argument("--shared", help="the shared data folder (holds cache/ and ddobuilder/): its digests are recorded to show the private copy is another folder")
    p = sub.add_parser("verify")
    p.add_argument("--manifest", required=True)
    p = sub.add_parser("outputs")
    p.add_argument("--out", required=True)
    p.add_argument("paths", nargs="+")
    p = sub.add_parser("check")
    p.add_argument("--manifest", required=True)
    p.add_argument("--prune", action="store_true")
    a = ap.parse_args(argv)
    try:
        return {"stamp": cmd_stamp, "verify": cmd_verify, "outputs": cmd_outputs, "check": cmd_check}[a.cmd](a)
    except DataError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
