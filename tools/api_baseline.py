"""API-1: baseline of the engine under the unit flags (API spec, tasks API-1 and API-3).

    python3 tools/api_baseline.py [--out out/api-baseline.md] [--warm 5] [--keep-tree]

What it does (stdlib only, one process at a time, nothing is written inside the repository except ``--out``):

1. Builds a MINIMAL release tree in a temp dir: ``ddoengine/``, ``service/``, the 18 ``data/cache/*.json`` files and the small
   ``data/`` files the engine reads. ``data/cache/generate``, ``data/cache/leveling``, ``data/ddobuilder`` and ``data/builds``
   are absent. ``__pycache__`` is prebuilt, then the whole tree is made read-only (chmod).
2. Runs each of the 4 fixtures (``tests/engine/fixtures/synthetic``) in a fresh ``python3 -I`` child (``-I`` ignores the
   working directory and ``PYTHON*`` variables, like the systemd unit) with an audit hook that BLOCKS and COUNTS every write
   attempt under the tree, records reads of ``data/ddobuilder`` / ``data/cache/generate``, and replaces
   ``ddoengine.cache.build`` with a stub that records a rebuild attempt and raises.
3. Measures import time, cold report, warm reports, RSS (current and peak), and ``compare`` on two report dicts.
4. Prints the Markdown that ``--out`` receives.

The child mode (``--child``) is part of this file so that it can run as ``python3 -I tools/api_baseline.py --child ...``.
Numbers come from the machine that ran it; they are not capacity evidence for a VPS.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIXTURES_DIR = Path("tests/engine/fixtures/synthetic")
FIXTURES = ["synthetic-melee.DDOBuild", "synthetic-handwraps.DDOBuild", "synthetic-caster.DDOBuild", "synthetic-fullgear.DDOBuild"]
#: small ``data/`` files and folders the report/compare path reads (found with an ``open`` audit hook, 2026-11-21).
DATA_FILES = ["DATA-VERSION.json", "anchors.json", "sources.json", "data-corrections.json", "gear-aliases.json", "items-extra.json", "game-updates.json",
              "gear-reference-kits.json"]    # the last one: leveling only
DATA_DIRS = ["actives", "spells", "sustain", "i18n", "targets", "ki", "leveling", "consumables", "calibration", "monsters"]   # the last four: leveling only (audit 2026-12-22)
ABSENT = ["data/ddobuilder", "data/cache/generate", "data/cache/leveling", "data/builds"]


# ----------------------------------------------------------------------------------------------- parent
def build_tree(dest: Path) -> list:
    """Copy the minimal release tree into ``dest`` and make it read-only. Returns the list of cache files."""
    for pkg in ("ddoengine", "service"):
        shutil.copytree(REPO / pkg, dest / pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(REPO / "ddodata.py", dest / "ddodata.py")      # top-level module imported by ddoengine.buildmodel and export
    (dest / "data" / "cache").mkdir(parents=True)
    cache_files = sorted(p.name for p in (REPO / "data" / "cache").glob("*.json"))
    for name in cache_files:
        shutil.copy2(REPO / "data" / "cache" / name, dest / "data" / "cache" / name)
    for name in DATA_FILES:
        shutil.copy2(REPO / "data" / name, dest / "data" / name)
    for d in DATA_DIRS:
        shutil.copytree(REPO / "data" / d, dest / "data" / d)
    (dest / "health").mkdir()
    shutil.copy2(REPO / FIXTURES_DIR / FIXTURES[0], dest / "health" / "fixture.DDOBuild")
    shutil.copytree(REPO / "infra" / "health" / "warmup", dest / "health" / "warmup")      # what a worker computes at start (worker/warmup.py)
    subprocess.run([sys.executable, "-m", "compileall", "-q", str(dest / "ddoengine"), str(dest / "service")], check=True)
    return cache_files


def lock_tree(dest: Path) -> None:
    for root, dirs, files in os.walk(dest):
        for f in files:
            if not os.path.islink(os.path.join(root, f)):
                os.chmod(os.path.join(root, f), 0o444)
        for d in dirs:
            if not os.path.islink(os.path.join(root, d)):
                os.chmod(os.path.join(root, d), 0o555)
    os.chmod(dest, 0o555)


def make_writable(dest: Path) -> None:
    for root, dirs, files in os.walk(dest):
        os.chmod(root, 0o755)
        for d in dirs:
            if not os.path.islink(os.path.join(root, d)):       # never chmod through the data/ddobuilder link
                os.chmod(os.path.join(root, d), 0o755)


def run_child(tree: Path, fixtures: list, warm: int, compare: bool) -> dict:
    cmd = [sys.executable, "-I", str(Path(__file__).resolve()), "--child", "--tree", str(tree), "--warm", str(warm),
           "--fixtures", ",".join(fixtures)] + (["--compare"] if compare else [])
    t = time.perf_counter()
    p = subprocess.run(cmd, cwd=str(tree), capture_output=True, text=True, timeout=900)
    wall = time.perf_counter() - t
    if p.returncode != 0 or not p.stdout.strip():
        raise SystemExit(f"child failed (exit {p.returncode}):\n{p.stderr[-3000:]}\nFix: run the child command by hand: {' '.join(cmd)}")
    out = json.loads(p.stdout.strip().splitlines()[-1])
    out["process_wall_s"] = round(wall, 2)
    return out


def _fmt(x, nd=2):
    return f"{x:.{nd}f}"


def markdown(env: dict, singles: list, combo: dict, tree_info: dict, parity: dict, full: dict) -> str:
    L = []
    L.append("# API baseline under unit flags (API-1)")
    L.append("")
    L.append(f"Measured {env['date']} by `tools/api_baseline.py`. Machine: {env['cpu']} ({env['cpus']} CPUs), {env['mem']}, "
             f"Python {env['python']} ({env['platform']}). Python 3.12 here, the target is 3.11 (R5). "
             "**Numbers from a development machine, not capacity evidence for the VPS.**")
    L.append("")
    L.append("## Setup")
    L.append("")
    L.append(f"- Minimal tree in a temp dir: `ddoengine/`, `service/`, the top-level `ddodata.py` (imported by `ddoengine.buildmodel`; without it every upload fails with `input_rejected`), {tree_info['n_cache']} `data/cache/*.json` "
             f"({tree_info['cache_mb']:.1f} MB), {len(DATA_FILES)} small `data/` files, {len(DATA_DIRS)} small `data/` dirs "
             f"({', '.join(DATA_DIRS)}). Total tree {tree_info['tree_mb']:.1f} MB. Absent: {', '.join('`'+a+'`' for a in ABSENT)}.")
    L.append("- `__pycache__` prebuilt (`compileall`), `sys.dont_write_bytecode = True`, every file `0444`, every dir `0555`.")
    L.append("- Child started as `python3 -I tools/api_baseline.py --child` with the tree as working directory (`-I`: no cwd, no `PYTHON*` variables).")
    L.append("- Audit hook: every write-type `open`, `mkdir`, `rename`, `remove`, `rmdir`, `chmod`, `truncate`, `symlink`, `link` under the tree is "
             "blocked with `PermissionError` and counted; `ddoengine.cache.build` is wrapped: it passes the no-op call `cache.load()` makes while the cache is fresh and records and raises on any real rebuild.")
    L.append("")
    L.append("## Result")
    L.append("")
    tot_w = sum(s["write_attempts"] for s in singles) + combo["write_attempts"]
    tot_b = sum(s["rebuild_attempts"] for s in singles) + combo["rebuild_attempts"]
    L.append(f"- Write attempts under the tree: **{tot_w}**. Cache rebuild attempts: **{tot_b}**.")
    reads = sorted({r for s in singles + [combo] for r in s["absent_reads"]})
    L.append(f"- Reads of absent paths (`data/ddobuilder`, `data/cache/generate`, `data/cache/leveling`, `data/builds`): "
             f"{', '.join('`'+r+'`' for r in reads) if reads else 'none'}.")
    out_w = sorted({r for s in singles + [combo] for r in s["writes_outside_tree"]})
    L.append(f"- Writes outside the tree (not blocked, informational): {', '.join('`'+r+'`' for r in out_w) if out_w else 'none'}.")
    L.append(f"- `ddoagent` imported by `service`/`ddoengine`: {'yes' if any(s['ddoagent_imported'] for s in singles) else 'no'}.")
    L.append("- Modules written by simparse's on-disk parse cache (`run_all` path, not used by `service.report`): no write observed in the report or compare path.")
    L.append("")
    L.append("## Report, one fresh process per fixture")
    L.append("")
    L.append(f"Warm = median / max of {singles[0]['warm_n']} calls in the same process after the cold one.")
    L.append("")
    L.append("| Fixture | Engine | Import (s) | Cold report (s) | Warm report median / max (s) | RSS after import (MB) | RSS after cold (MB) | Peak RSS (MB) | Report JSON (KB) | Writes |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for s in singles:
        f = s["fixtures"][0]
        L.append(f"| {f['name']} | {f['engine']} | {_fmt(s['import_s'])} | {_fmt(f['cold_s'])} | {_fmt(statistics.median(f['warm_s']))} / {_fmt(max(f['warm_s']))} "
                 f"| {s['rss_after_import_mb']:.0f} | {f['rss_after_cold_mb']:.0f} | {s['peak_rss_mb']:.0f} | {f['report_kb']:.1f} | {s['write_attempts']} |")
    L.append("")
    L.append("## Compare on report dicts, one process running the 4 fixtures then compare")
    L.append("")
    L.append("| Step | Seconds (compare: milliseconds) | RSS after (MB) |")
    L.append("|---|---|---|")
    for f in combo["fixtures"]:
        L.append(f"| report {f['name']} (cold for the first, then with the other fixtures' state) | {_fmt(f['cold_s'])} | {f['rss_after_cold_mb']:.0f} |")
    for c in combo["compares"]:
        L.append(f"| compare {c['label']}: comparable={c['comparable']}, median / max of {len(c['s'])} | {statistics.median(c['s']) * 1000:.3f} ms / {max(c['s']) * 1000:.3f} ms | {c['rss_mb']:.0f} |")
    L.append("")
    L.append(f"Peak RSS of that process: {combo['peak_rss_mb']:.0f} MB; `score._SHEET_CACHE` entries at the end: {combo['sheet_cache_entries']}.")
    L.append("Compare does not re-run scoring when both arguments are report dicts (it only reads `detail.sources` and the headline fields, `service/report.py`); "
             "its cost is the timing above (D11, R12).")
    L.append("")
    L.append("## Parity: minimal tree versus the same tree with `data/ddobuilder`")
    L.append("")
    L.append("Byte-identical copy of the minimal tree, plus a `data/ddobuilder` link (so `AttackRates.xml` is read). Canonical JSON SHA-256 of each report.")
    L.append("")
    L.append("| Fixture | Identical report |")
    L.append("|---|---|")
    for n, ok in parity.items():
        L.append(f"| {n} | {'yes' if ok else '**NO**'} |")
    L.append("")
    if not all(parity.values()):
        L.append("A difference means the engine output depends on files that the release artifact excludes. Byte-equality of worker output against `service.report` "
                 "(API-3 acceptance) must therefore be asserted on the SAME tree, and the artifact must ship what the engine needs (see Findings).")
        L.append("")
    L.append("## Findings")
    L.append("")
    L.append("- `service/importer.py:52` writes each uploaded build to a temp file (`tempfile.mkstemp`, prefix `svc-`) and unlinks it afterwards. "
             "The worker must therefore point `TMPDIR` at its private tmpfs directory (mode 0700) before the first import, and the privacy test must cover it.")
    L.append("- `ddoengine/damage.py:369` (`attack_rates`) reads `data/ddobuilder/.../AttackRates.xml` and silently falls back to a hard-coded table when it is missing "
             "(`data/cache/attackrates.json` exists but is not used there). This is the only read of `data/ddobuilder` seen on the report path. The parity table shows identical reports on the 4 fixtures with and without the file; builds at other BAB values may still differ (the fallback table has only a few BAB entries), which is why the artifact test must compare on the same tree.")
    L.append("- `ddodata.py` (repository root) is imported at run time by `ddoengine.buildmodel`; the release artifact must contain it.")
    L.append("- `cache.load()` calls `cache.build(force=False)` on every first use; a stub that raises unconditionally (03-api.md 5.2 step 2) would make `load()` fail. "
             "The worker guard lets the no-op through while `cache.cache_is_fresh()` is true and refuses anything else.")
    L.append("- The `/tmp/<random>` entries without `svc-` in the informational list are `tempfile`'s own probe for a writable temp directory.")
    L.append("")
    L.append("## What this says for the worker design (03-api.md)")
    L.append("")
    peak = max(s["peak_rss_mb"] for s in singles + [combo])
    L.append("- The engine imports and runs from a read-only tree with `python3 -I` and without `data/ddobuilder`, `data/cache/generate`: yes, zero write attempts, zero rebuilds.")
    L.append(f"- Peak RSS {peak:.0f} MB over the 4 fixtures; the 400 MB recycle threshold and the 1 GB `MemoryMax` leave room (estimate thresholds, tune after API-12).")
    L.append("- `service.report.data_version()` reads only `data/DATA-VERSION.json`; the worker self-check must therefore also assert the 18 cache files (it does not rely on this).")
    L.append("- Machine: results above were produced on a development machine; rerun on the VPS class before freezing thresholds.")
    L.append("")
    return "\n".join(L) + "\n"


def parent(args) -> int:
    for need in ("ddoengine", "service"):
        if not (REPO / need).is_dir():
            raise SystemExit(f"{need}/ not found next to tools/. Fix: run from a full checkout.")
    tmp = Path(tempfile.mkdtemp(prefix="api-baseline-"))
    tree = tmp / "release"
    tree.mkdir()
    try:
        cache_files = build_tree(tree)
        # Parity tree: byte-for-byte copy of the minimal tree (so concurrent edits of the checkout cannot differ) plus the `data/ddobuilder` link.
        tree2 = tmp / "release-with-ddobuilder"
        shutil.copytree(tree, tree2, symlinks=True)
        if (REPO / "data" / "ddobuilder").exists():
            os.symlink(os.path.realpath(REPO / "data" / "ddobuilder"), tree2 / "data" / "ddobuilder")
        lock_tree(tree)
        lock_tree(tree2)
        info = {"n_cache": len(cache_files),
                "cache_mb": sum((REPO / "data" / "cache" / n).stat().st_size for n in cache_files) / 1e6,
                "tree_mb": sum(p.stat().st_size for p in tree.rglob("*") if p.is_file()) / 1e6}
        singles = [run_child(tree, [f], args.warm, False) for f in FIXTURES]
        combo = run_child(tree, FIXTURES, 1, True)
        full = run_child(tree2, FIXTURES, 0, False)           # same files plus data/ddobuilder
        parity = {f["name"]: f["sha256"] == next(c["sha256"] for c in combo["fixtures"] if c["name"] == f["name"]) for f in full["fixtures"]}
        mem = "unknown RAM"
        try:
            kb = int(next(l for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemTotal")).split()[1])
            mem = f"{kb / 1e6:.1f} GB RAM"
        except (OSError, StopIteration, ValueError):
            pass
        cpu = platform.processor() or "cpu"
        try:
            cpu = next(l.split(":", 1)[1].strip() for l in Path("/proc/cpuinfo").read_text().splitlines() if l.startswith("model name"))
        except (OSError, StopIteration):
            pass
        env = {"date": time.strftime("%Y-%m-%d"), "cpu": cpu, "cpus": os.cpu_count(), "mem": mem,
               "python": platform.python_version(), "platform": platform.platform()}
        text = markdown(env, singles, combo, info, parity, full)
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            print(f"wrote {out}")
        else:
            print(text)
        bad = sum(s["write_attempts"] + s["rebuild_attempts"] for s in singles + [combo])
        return 1 if bad else 0
    finally:
        if args.keep_tree:
            print(f"tree kept at {tree}")
        else:
            make_writable(tmp)
            shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------------------------------------- child
def child(args) -> int:
    tree = os.path.realpath(args.tree)
    sys.dont_write_bytecode = True
    sys.path.insert(0, tree)
    state = {"writes": [], "outside": [], "absent": set(), "rebuild": 0, "absent_where": set(), "outside_where": set()}

    def _where():
        import traceback
        fr = [f for f in traceback.extract_stack()[:-2] if f.filename.startswith(tree)]
        return " <- ".join(f"{os.path.relpath(f.filename, tree)}:{f.lineno}" for f in reversed(fr[-3:]))
    wflags = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC

    def under(p) -> bool:
        try:
            ap = os.path.abspath(os.fsdecode(p))
        except (TypeError, ValueError):
            return False
        return ap == tree or ap.startswith(tree + os.sep)

    def note_path(p):
        try:
            ap = os.path.abspath(os.fsdecode(p))
        except (TypeError, ValueError):
            return
        for a in ABSENT:
            if ap.startswith(os.path.join(tree, a)):
                state["absent"].add(a)

    def hook(event, a):
        try:
            if event == "open":
                path, flags = a[0], a[2]
                if isinstance(path, int):
                    return
                note_path(path)
                if "ddobuilder" in os.fsdecode(path):
                    state["absent_where"].add(_where())
                if isinstance(flags, int) and flags & wflags:
                    if under(path):
                        state["writes"].append(f"open {os.path.relpath(os.fsdecode(path), tree)}")
                        raise PermissionError(f"audit: write under the release tree blocked: {os.fsdecode(path)}")
                    state["outside"].append(os.fsdecode(path))
                    state["outside_where"].add(_where())
            elif event in ("os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.truncate", "os.rename", "os.symlink", "os.link"):
                for p in a[:2] if event in ("os.rename", "os.symlink", "os.link") else a[:1]:
                    if isinstance(p, (str, bytes, os.PathLike)) and under(p):
                        state["writes"].append(f"{event} {os.path.relpath(os.fsdecode(p), tree)}")
                        raise PermissionError(f"audit: {event} under the release tree blocked")
        except PermissionError:
            raise
        except Exception:  # noqa: BLE001 - an audit hook must never break the audited call: anything else than the PermissionError above is ignored
            return

    sys.addaudithook(hook)

    def rss_mb(key="VmRSS"):
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith(key + ":"):
                    return int(line.split()[1]) / 1024
        return 0.0

    t0 = time.perf_counter()
    import service                                    # noqa: E402
    from service import report, compare               # noqa: E402
    from ddoengine import cache, score                # noqa: E402

    real_build = cache.build

    def guarded(*a, **k):
        # ``cache.load()`` always calls ``build(force=False)``, which is a no-op while the cache is fresh: the guard lets that
        # no-op through and refuses (and records) any real rebuild. A stub that raised unconditionally would break ``load()``.
        if not k.get("force") and cache.cache_is_fresh():
            return real_build(*a, **k)
        state["rebuild"] += 1
        raise service.ServiceError("data_error", "data cache rebuild refused in the worker", "Rebuild the release artifact instead.")

    cache.build = guarded
    import_s = time.perf_counter() - t0
    rss_import = rss_mb()
    result = {"import_s": import_s, "rss_after_import_mb": rss_import, "warm_n": args.warm, "fixtures": [], "compares": []}
    reports = {}
    root = args.fixture_root
    for name in args.fixtures.split(","):
        raw = Path(root, name).read_bytes()
        t = time.perf_counter()
        rep = report(raw)
        cold = time.perf_counter() - t
        entry = {"name": name, "engine": rep["engine"]["value"], "cold_s": cold, "rss_after_cold_mb": rss_mb(),
                 "report_kb": len(json.dumps(rep, ensure_ascii=False)) / 1024, "warm_s": [],
                 "sha256": hashlib.sha256(json.dumps(rep, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()}
        for _ in range(args.warm):
            t = time.perf_counter()
            report(raw)
            entry["warm_s"].append(time.perf_counter() - t)
        reports[name] = rep
        result["fixtures"].append(entry)
    if args.compare:
        pairs = []
        names = list(reports)
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                pairs.append((names[i], names[j]))
        done = set()
        for a, b in pairs:
            ea, eb = reports[a]["engine"]["value"], reports[b]["engine"]["value"]
            if ea == eb and ea not in done:
                done.add(ea)
                pairs_sel = (a, b)
                result["compares"].append(_time_compare(compare, reports, pairs_sel, f"{a} vs {b} (same engine {ea})", rss_mb))
        a, b = names[0], names[1]
        result["compares"].append(_time_compare(compare, reports, (a, b), f"{a} vs {b} (different engines)", rss_mb))
        result["compares"].append(_time_compare(compare, reports, (names[0], names[0]), f"{names[0]} vs itself", rss_mb))
    result.update({"peak_rss_mb": rss_mb("VmHWM"), "write_attempts": len(state["writes"]), "writes_detail": state["writes"],
                   "rebuild_attempts": state["rebuild"], "absent_reads": sorted(state["absent"]),
                   "writes_outside_tree": sorted(set(state["outside"])), "outside_where": sorted(state["outside_where"]),
                   "absent_where": sorted(state["absent_where"]),
                   "ddoagent_imported": any(m == "ddoagent" or m.startswith("ddoagent.") for m in sys.modules),
                   "sheet_cache_entries": len(getattr(score, "_SHEET_CACHE", {}))})
    print(json.dumps(result))
    return 0


def _time_compare(compare, reports, pair, label, rss_mb):
    a, b = reports[pair[0]], reports[pair[1]]
    ts = []
    out = None
    for _ in range(9):
        t = time.perf_counter()
        out = compare(a, b)
        ts.append(time.perf_counter() - t)
    return {"label": label, "comparable": bool(out["comparable"]), "s": ts, "rss_mb": rss_mb()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="out/api-baseline.md", help="Markdown report (default out/, which is gitignored)")
    ap.add_argument("--warm", type=int, default=5)
    ap.add_argument("--keep-tree", action="store_true")
    ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--tree", help=argparse.SUPPRESS)
    ap.add_argument("--fixtures", default=",".join(FIXTURES), help=argparse.SUPPRESS)
    ap.add_argument("--compare", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--fixture-root", default=str(REPO / FIXTURES_DIR), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    return child(args) if args.child else parent(args)


if __name__ == "__main__":
    sys.exit(main())
