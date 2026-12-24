#!/usr/bin/env python3
"""One-command setup for a player (and for the player's Claude Code). Standard library only; Windows, macOS and Linux.

    python tools/player_setup.py            # python3 on macOS and Linux
    python tools/player_setup.py --check    # only report what is missing, change nothing
    python tools/player_setup.py mcp        # start the read-only MCP server with the project's Python (used by .mcp.json)

Steps (each prints OK / SKIP / WARN / FAIL with its time; every FAIL ends with a ``Fix:`` line; running it again is harmless):
  1. python    Python 3.11 or newer runs this script
  2. venv      ``.venv`` exists and works
  3. packages  ``requirements.txt`` is installed in ``.venv`` (OR-Tools; without it only the gear optimiser is unavailable)
  4. data      DDO Builder data at the commit in ``tools/ddobuilder.sha``, fetched from its author's own repository
               (only the parts the engine reads, as ``tools/fetch-ddobuilder.sh`` does); ``git`` if present, else a zip download
  5. cache     the derived cache in ``data/cache`` and the tables computed from it are built (``tools/rebuild_tables.py``)
  6. smoke     one report on a sample build, to prove the whole chain works

Exit codes: 0 everything usable (warnings allowed), 1 a step failed, 2 usage error.
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM = "https://github.com/Maetrim/DDOBuilderV2"
ZIP_URL = "https://codeload.github.com/Maetrim/DDOBuilderV2/zip/{sha}"
MIN_PYTHON = (3, 11)
MARKER = ".ddobuilder-sha"
# The parts of the upstream repository the engine reads; the same patterns as tools/fetch-ddobuilder.sh (a test keeps them equal).
SPARSE_PATTERNS = ("/Output/DataFiles/*.xml", "/Output/DataFiles/Classes/", "/Output/DataFiles/Races/", "/Output/DataFiles/EnhancementTrees/",
                   "/Output/DataFiles/FiligreeSets/", "/Output/DataFiles/Augments/", "/Output/DataFiles/Items/", "/Output/Example Builds/")
SAMPLE_GLOB = "Output/Example Builds/*.DDOBuild"
OK, SKIP, WARN, FAIL = "OK", "SKIP", "WARN", "FAIL"


class StepError(Exception):
    """A step failed; the message ends with a ``Fix:`` line."""


# --------------------------------------------------------------------------------------------------------------------------
# small pure helpers (unit tested)
# --------------------------------------------------------------------------------------------------------------------------

def check_python(version=None) -> None:
    """Raise StepError unless Python is 3.11 or newer."""
    v = tuple(sys.version_info[:3]) if version is None else tuple(version)
    if v < MIN_PYTHON:
        raise StepError(f"Python {v[0]}.{v[1]} is too old; this project needs {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer.\n"
                        "Fix: install Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH' on Windows), "
                        "then run this script again with that Python.")


def venv_python(root: Path = ROOT, platform: str | None = None) -> Path:
    """Path of the interpreter inside ``<root>/.venv`` (``Scripts/python.exe`` on Windows, ``bin/python`` elsewhere)."""
    plat = sys.platform if platform is None else platform
    return root / ".venv" / (Path("Scripts") / "python.exe" if plat.startswith("win") else Path("bin") / "python")


def pinned_sha(root: Path = ROOT) -> str:
    """The DDO Builder commit pinned in ``tools/ddobuilder.sha``."""
    path = root / "tools" / "ddobuilder.sha"
    try:
        sha = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise StepError(f"cannot read {path}: {exc.strerror}.\nFix: restore tools/ddobuilder.sha from the repository.") from None
    if len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha):
        raise StepError(f"{path} does not hold a 40-character commit id.\nFix: restore tools/ddobuilder.sha from the repository.")
    return sha


def wanted(member: str) -> bool:
    """True when a path inside the upstream repository (``Output/DataFiles/...``) is one of the parts we keep."""
    parts = member.lstrip("/").split("/")
    if len(parts) < 3 or parts[0] != "Output":
        return False
    if parts[1] == "Example Builds":
        return True
    if parts[1] != "DataFiles":
        return False
    if len(parts) == 3:
        return fnmatch.fnmatchcase(parts[2], "*.xml")
    return parts[2] in {p.split("/")[3] for p in SPARSE_PATTERNS if p.count("/") >= 4 and p.endswith("/")}


def data_ready(dest: Path, sha: str) -> bool:
    """True when ``dest`` holds the pinned data: our marker says so, or it is a checkout (a link, a clone) with the XML present."""
    if not (dest / "Output" / "DataFiles").is_dir():
        return False
    marker = dest / MARKER
    if marker.is_file():
        return marker.read_text(encoding="utf-8").strip() == sha
    return dest.is_symlink()            # a developer's shared checkout: used as is, never replaced


def mcp_config() -> dict:
    """The content of ``.mcp.json``: the read-only server, started through this script so the right Python is used on every system."""
    return {"mcpServers": {"ddo": {"command": "python3", "args": ["tools/player_setup.py", "mcp"]}}}


# --------------------------------------------------------------------------------------------------------------------------
# steps
# --------------------------------------------------------------------------------------------------------------------------

def _run(cmd, cwd: Path = ROOT, timeout: int = 1800, env: dict | None = None) -> subprocess.CompletedProcess:
    full = dict(os.environ, PYTHONIOENCODING="utf-8")
    if env:
        full.update(env)
    return subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, env=full)


def _tail(text: str, n: int = 12) -> str:
    return "\n".join(text.strip().splitlines()[-n:])


def step_venv(root: Path = ROOT):
    py = venv_python(root)
    if py.is_file() and _run([py, "-c", "import sys; print(sys.version_info[:2] >= (3, 11))"], root, 60).stdout.strip() == "True":
        return SKIP, ".venv already works"
    if (root / ".venv").exists() and not py.is_file():
        raise StepError(f"{root / '.venv'} exists but has no interpreter ({py}).\nFix: delete the .venv folder by hand, then run this script again.")
    r = _run([sys.executable, "-m", "venv", root / ".venv"], root, 300)
    if r.returncode != 0 or not py.is_file():
        raise StepError("could not create .venv:\n" + _tail(r.stderr or r.stdout) +
                        "\nFix: on Debian or Ubuntu run 'sudo apt install python3-venv', then run this script again.")
    return OK, f"created {root / '.venv'}"


def step_packages(root: Path = ROOT, skip: bool = False):
    py = venv_python(root)
    if skip:
        return SKIP, "--skip-packages"
    probe = _run([py, "-c", "import ortools; print(ortools.__version__)"], root, 120)
    if probe.returncode == 0:
        return SKIP, f"OR-Tools {probe.stdout.strip()} already installed"
    r = _run([py, "-m", "pip", "install", "--disable-pip-version-check", "-r", root / "requirements.txt"], root, 1200)
    if r.returncode != 0:
        return WARN, ("OR-Tools could not be installed, so only the exact gear optimiser is unavailable; everything else works.\n"
                      + _tail(r.stderr or r.stdout, 6) + "\nFix: use Python 3.11 to 3.13 on a 64-bit system, then run this script again.")
    return OK, "installed requirements.txt"


def _fetch_git(dest: Path, sha: str) -> None:
    tmp = dest.with_name(dest.name + f".tmp.{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        steps = [["git", "clone", "-q", "-c", "core.autocrlf=false", "--filter=blob:none", "--no-checkout", UPSTREAM + ".git", tmp],
                 ["git", "-C", tmp, "sparse-checkout", "set", "--no-cone", *SPARSE_PATTERNS],
                 ["git", "-C", tmp, "-c", "advice.detachedHead=false", "checkout", "-q", sha]]
        for cmd in steps:
            r = _run(cmd, dest.parent, 1800)
            if r.returncode != 0:
                raise StepError("git failed: " + _tail(r.stderr or r.stdout, 6) +
                                "\nFix: check the internet connection and that https://github.com is reachable, then run this script again.")
        (tmp / MARKER).write_text(sha + "\n", encoding="utf-8")
        _replace(tmp, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _fetch_zip(dest: Path, sha: str) -> None:
    tmp = dest.with_name(dest.name + f".tmp.{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    zpath = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as fh:
            zpath = Path(fh.name)
            try:
                with urllib.request.urlopen(ZIP_URL.format(sha=sha), timeout=120) as resp:
                    shutil.copyfileobj(resp, fh)
            except OSError as exc:
                raise StepError(f"download failed: {exc}.\nFix: check the internet connection, or install git and run this script again.") from None
        base = tmp.resolve()
        with zipfile.ZipFile(zpath) as zf:
            for info in zf.infolist():
                _, _, rel = info.filename.partition("/")          # drop the "DDOBuilderV2-<sha>/" prefix
                if info.is_dir() or not wanted(rel):
                    continue
                target = (tmp / rel).resolve()
                if base not in target.parents:                       # never write outside the target (zip-slip)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
        (tmp / MARKER).write_text(sha + "\n", encoding="utf-8")
        _replace(tmp, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if zpath is not None:
            zpath.unlink(missing_ok=True)


def _replace(tmp: Path, dest: Path) -> None:
    """Swap ``tmp`` in for ``dest`` (an old, partial or outdated real folder only; a link is never touched)."""
    if dest.is_symlink():
        raise StepError(f"{dest} is a link; refusing to replace it.\nFix: remove the link by hand if you want a fresh download.")
    if dest.exists():
        shutil.rmtree(dest)
    tmp.rename(dest)


def step_data(root: Path = ROOT):
    sha = pinned_sha(root)
    dest = root / "data" / "ddobuilder"
    if data_ready(dest, sha):
        return SKIP, f"DDO Builder data already at {sha[:10]}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("git"):
        _fetch_git(dest, sha)
        how = "git"
    else:
        _fetch_zip(dest, sha)
        how = "zip download"
    if not (dest / "Output" / "DataFiles").is_dir():
        raise StepError("the download finished but Output/DataFiles is missing.\nFix: delete data/ddobuilder and run this script again.")
    return OK, f"fetched DDO Builder data at {sha[:10]} ({how}) from {UPSTREAM}"


def step_cache(root: Path = ROOT):
    """Build the cache and the derived tables unless ``rebuild_tables.py --check`` finds them all, then prove the cache loads."""
    py = venv_python(root)
    tables = root / "tools" / "rebuild_tables.py"
    linked = (root / "data" / "ddobuilder").is_symlink()             # a developer's shared data: the tables are the repository's own
    if not linked and _run([py, tables, "--check"], root, 300).returncode != 0:
        r = _run([py, tables], root, 1800)
        if r.returncode != 0:
            raise StepError("could not build the cache and the derived tables:\n" + _tail(r.stdout + r.stderr))
    code = ("import sys; from ddoengine import cache; assert cache.__file__.startswith(sys.argv[1]), cache.__file__; "
            "d = cache.load(); print('feats', len(d.feats))")
    r = _run([py, "-c", code, str(root)], root, 1800, {"PYTHONPATH": str(root)})
    if r.returncode != 0:
        raise StepError("could not build the cache:\n" + _tail(r.stderr or r.stdout) +
                        "\nFix: delete data/cache, then run this script again; if it repeats, delete data/ddobuilder too.")
    return OK, "cache built and loaded (" + _tail(r.stdout, 1) + ")"


def find_sample(root: Path = ROOT, given: str | None = None) -> Path:
    if given:
        p = Path(given)
        if not p.is_file():
            raise StepError(f"sample {given} not found.\nFix: pass the path of a .DDOBuild file.")
        return p
    found = sorted((root / "data" / "ddobuilder").glob(SAMPLE_GLOB))
    if not found:
        raise StepError("no sample .DDOBuild found in the DDO Builder data.\nFix: pass one with --sample FILE.DDOBuild.")
    return found[0]


def step_smoke(root: Path = ROOT, sample: str | None = None):
    py = venv_python(root)
    path = find_sample(root, sample)
    r = _run([py, "-m", "service", "report", path], root, 900, {"PYTHONPATH": str(root)})
    if r.returncode != 0:
        raise StepError("the smoke report failed:\n" + _tail(r.stderr or r.stdout) +
                        "\nFix: run this script again; if it repeats, delete data/cache and run it once more.")
    return OK, f"report on {path.name}:\n    " + "\n    ".join(r.stdout.strip().splitlines()[:4])


# --------------------------------------------------------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------------------------------------------------------

def run_mcp(root: Path = ROOT, argv=()) -> int:
    """Start ``python -m ddoagent.mcp_server`` with the project's Python; no cold generator run, answers only under data/agent/player."""
    py = venv_python(root)
    if not py.is_file():
        print("ddo: .venv is missing. Fix: run 'python3 tools/player_setup.py' once (python on Windows).", file=sys.stderr)
        return 1
    cmd = [str(py), "-m", "ddoagent.mcp_server", "--answer-dir", "data/agent/player", "--cold-budget", "0", *argv]
    env = dict(os.environ, PYTHONPATH=str(root))
    if os.name == "nt":
        return subprocess.call(cmd, cwd=str(root), env=env)
    os.chdir(root)
    os.execve(cmd[0], cmd, env)
    return 1                                     # unreachable


def check_only(root: Path = ROOT) -> int:
    """Report what is missing without changing anything."""
    problems = []
    try:
        check_python()
    except StepError as exc:
        problems.append(str(exc))
    py = venv_python(root)
    print(f"  python {sys.version.split()[0]}  venv {'present' if py.is_file() else 'MISSING'}")
    if not py.is_file():
        problems.append("no .venv.\nFix: run python tools/player_setup.py")
    try:
        sha = pinned_sha(root)
        ready = data_ready(root / "data" / "ddobuilder", sha)
        print(f"  DDO Builder data {'present' if ready else 'MISSING'} (pinned {sha[:10]})")
        if not ready:
            problems.append("DDO Builder data missing or outdated.\nFix: run python tools/player_setup.py")
    except StepError as exc:
        problems.append(str(exc))
    meta = root / "data" / "cache" / "meta.json"
    print(f"  cache {'present' if meta.is_file() else 'MISSING'}")
    if not meta.is_file():
        problems.append("cache not built.\nFix: run python tools/player_setup.py")
    for p in problems:
        print("FAIL " + p)
    return 1 if problems else 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "mcp":
        return run_mcp(ROOT, argv[1:])
    ap = argparse.ArgumentParser(prog="player_setup.py", description="Set up Hearthgauge for a player. Safe to run again.")
    ap.add_argument("--check", action="store_true", help="only report what is missing")
    ap.add_argument("--skip-packages", action="store_true", help="do not install requirements.txt (the gear optimiser will not work)")
    ap.add_argument("--no-smoke", action="store_true", help="skip the final sample report")
    ap.add_argument("--sample", metavar="FILE.DDOBUILD", help="build file for the smoke report (default: one of the DDO Builder example builds)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    if args.check:
        return check_only()
    start = time.monotonic()
    print(f"Hearthgauge setup in {ROOT}")
    try:
        check_python()
    except StepError as exc:
        print("FAIL python\n  " + str(exc).replace("\n", "\n  "))
        return 1
    print(f"OK   python {sys.version.split()[0]}")
    (ROOT / "out").mkdir(exist_ok=True)         # the documented commands redirect their logs to out/..., and the shell fails before Python runs if it is missing
    steps = [("venv", step_venv), ("packages", lambda r: step_packages(r, args.skip_packages)), ("data", step_data), ("cache", step_cache)]
    if not args.no_smoke:
        steps.append(("smoke", lambda r: step_smoke(r, args.sample)))
    for name, fn in steps:
        t0 = time.monotonic()
        print(f"...  {name}", flush=True)
        try:
            status, msg = fn(ROOT)
        except StepError as exc:
            print(f"FAIL {name} ({time.monotonic() - t0:.1f}s)\n  " + str(exc).replace("\n", "\n  "))
            return 1
        except subprocess.TimeoutExpired as exc:
            print(f"FAIL {name} ({time.monotonic() - t0:.1f}s)\n  timed out after {exc.timeout} s.\n  Fix: run this script again.")
            return 1
        print(f"{status:<4} {name} ({time.monotonic() - t0:.1f}s): {msg}")
    print(f"Done in {time.monotonic() - start:.1f}s. Next: open this folder in Claude Code and ask a question about your .DDOBuild file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
