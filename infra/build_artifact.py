#!/usr/bin/env python3
"""Build the PRIVATE release artifact ``hearthgauge-<release-id>.tar.gz`` plus its ``.sha256``. Stdlib only.

    python3 infra/build_artifact.py --cache-from data/cache                       # package a cache that already exists
    python3 infra/build_artifact.py --ddobuilder-dir DIR                          # build the cache in a scratch copy first
    python3 infra/build_artifact.py --fetch --ddobuilder-dir DIR ...              # also clone the pinned upstream XML (network)
    python3 infra/build_artifact.py --profile expert --cache-from data/cache      # the read-only MCP host: release tree + ddoagent/ + web/kb/
    python3 infra/build_artifact.py --profile expert --dry-run                    # list what the profile would pack, build nothing

What it does, in order: refuse an unsafe output path, refuse a working tree with uncommitted changes (the tarball packs the working tree while the default
release id names HEAD only; ``--allow-dirty`` builds anyway and writes ``"dirty": true`` in RELEASE.json, which the gateway ignores), assemble the tree listed in ``infra/artifact-manifest.json`` (code,
the 18 ``data/cache`` files, the small data files, game-updates.json, data/i18n, the health fixture) without ``data/ddobuilder`` or ``data/cache/generate``, compile
the bytecode, run ``worker_main.py --describe``, write ``RELEASE.json`` (union schema, validated here), run the worker self-check on
the assembled tree, then write a deterministic tarball and its sha256.

The ``expert`` profile (manifest ``profiles.expert``) packs the same tree plus ``ddoagent/`` (without eval, prompts and notes) and the
static KB export ``web/kb/``, and refuses in addition the scraped corpora and the maintainers' inbox (the list is
``never_in_artifact_extra`` of the manifest). Its archive is ``hearthgauge-expert-<id>.tar.gz`` (top directory ``hearthgauge-expert-<id>``) and its RELEASE.json
carries ``"profile": "expert"``; ``deploy.sh --profile expert`` is the only script that installs it.

The artifact stays private. The default output is ``~/hearthgauge-releases/``; this script never uploads anything and refuses an output
path that is inside a git work tree or inside a directory a public workflow uploads. It never writes into the repository's
``data/cache``: a cache build, when requested, happens in a scratch copy (``--cache-from`` skips it entirely).
"""
from __future__ import annotations

import argparse
import compileall
import py_compile
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MANIFEST = Path(__file__).resolve().parent / "artifact-manifest.json"
BUILDER_VERSION = "1"
CODE_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "tests", ".git")

#: key -> type check of the union schema (03-api 5.11). ``None`` allowed only for the keys in NULLABLE.
REQUIRED = ("release_id", "built_at", "builder_version", "refreshed_on", "engine_version", "data_version", "schema", "schema_versions",
            "scenarios", "engines", "roles", "cache_files", "health_fixture", "artifact_sha256", "fixture_sha256", "ddobuilder_sha",
            "freshness_inputs", "behavior_fingerprint", "freeze_id", "claims_state", "skull_tolerance", "calibrated_on_update",
            "latest_game_update")
NULLABLE = {"refreshed_on", "freshness_inputs", "behavior_fingerprint", "freeze_id", "claims_state", "skull_tolerance",
            "calibrated_on_update", "latest_game_update"}


class BuildError(Exception):
    def __init__(self, message: str, fix: str):
        super().__init__(message)
        self.message, self.fix = message, fix


# ------------------------------------------------------------------------------------------------ safety
def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def workflow_upload_paths(repo: Path) -> list[Path]:
    """Directories named by ``path:`` entries of any workflow that uploads an artifact."""
    out = []
    wf = repo / ".github" / "workflows"
    if not wf.is_dir():
        return out
    for f in sorted(wf.glob("*.y*ml")):
        text = f.read_text(encoding="utf-8", errors="replace")
        if "upload-artifact" not in text and "upload-pages-artifact" not in text and "action-gh-release" not in text:
            continue
        for m in re.finditer(r"^\s*(?:-\s*)?path:\s*['\"]?([^\s'\"#|>]+)", text, re.M):
            raw = Path(m.group(1))
            out.append(raw.resolve() if raw.is_absolute() else (repo / raw).resolve())
    return out


def check_output_dir(out_dir: Path, repo: Path = REPO) -> None:
    """Raise BuildError when the output directory could end up public."""
    out = out_dir.resolve()
    for parent in [out, *out.parents]:
        if (parent / ".git").exists():
            raise BuildError(f"output directory {out} is inside a git work tree",
                             "use a directory outside every repository, for example ~/hearthgauge-releases (the artifact is private)")
    for p in workflow_upload_paths(repo):
        if _inside(out, p) or _inside(p, out):
            raise BuildError(f"output directory {out} overlaps a directory a public workflow uploads ({p})",
                             "choose a directory no workflow uploads from")


PROFILES = ("release", "expert")


# ------------------------------------------------------------------------------------------------ assembly
def load_manifest(path: Path = MANIFEST, profile: str = "release") -> dict:
    """The manifest for ``profile``: the base lists, extended by ``profiles.<name>`` (``code_dirs``, ``tree_dirs``, ``never_in_artifact_extra``).

    The result has the extra keys ``profile``, ``archive_prefix`` (``hearthgauge-``), ``tree_dirs`` (repo paths copied as they are),
    ``profile_code_dirs`` and ``code_ignore`` (extra ignore patterns for the profile's own code directories)."""
    m = json.loads(path.read_text(encoding="utf-8"))
    for key in ("code_dirs", "code_files", "data_files", "data_dirs", "cache_file_count", "never_in_artifact", "health_fixture"):
        if key not in m:
            raise BuildError(f"manifest lacks {key}", "restore infra/artifact-manifest.json")
    if profile not in PROFILES:
        raise BuildError(f"unknown profile {profile!r}", "use --profile release or --profile expert")
    m = dict(m, profile=profile, archive_prefix="hearthgauge-", tree_dirs=[], profile_code_dirs=[], code_ignore=[])
    m["tree_files"] = list(m.get("tree_files", []))        # single repo files copied as they are (the public question file of player answers)
    for key in ("optional_data_files", "optional_data_dirs", "optional_tree_dirs"):   # copied when present, a warning otherwise (what the workbench shows)
        m[key] = list(m.get(key, []))
    if profile != "release":
        extra = (m.get("profiles") or {}).get(profile)
        if not extra:
            raise BuildError(f"the manifest has no profile {profile}", "restore infra/artifact-manifest.json")
        m["archive_prefix"] = extra["archive_prefix"]
        m["tree_dirs"] = list(extra.get("tree_dirs", []))
        m["profile_code_dirs"] = list(extra.get("code_dirs", []))
        m["code_ignore"] = list(extra.get("code_ignore", []))
        m["never_in_artifact"] = list(m["never_in_artifact"]) + list(extra.get("never_in_artifact_extra", []))
    return m


def plan(repo: Path, manifest: dict) -> list:
    """What the profile packs, top level only: ``(kind, repo-relative path, file count or None when the source is missing)``."""
    out = []
    items = ([("code", d + "/") for d in manifest["code_dirs"] + manifest["profile_code_dirs"]] + [("code", f) for f in manifest["code_files"]]
             + [("data", f"data/{f}") for f in manifest["data_files"]] + [("data", f"data/{d}/") for d in manifest["data_dirs"]]
             + [("tree", d + "/") for d in manifest["tree_dirs"]] + [("tree", f) for f in manifest.get("tree_files", [])]
             + [("data", f"data/{f}") for f in manifest.get("optional_data_files", [])]
             + [("data", f"data/{d}/") for d in manifest.get("optional_data_dirs", [])]
             + [("tree", d + "/") for d in manifest.get("optional_tree_dirs", [])])
    for kind, rel in items:
        src = repo / rel
        if src.is_dir():
            out.append((kind, rel, sum(1 for p in src.rglob("*") if p.is_file() and "__pycache__" not in p.parts)))
        elif src.is_file():
            out.append((kind, rel, 1))
        else:
            out.append((kind, rel, None))
    out.append(("cache", "data/cache/", None))
    return out


def cache_names(cache_dir: Path, expected: int) -> list[str]:
    names = sorted(p.name for p in cache_dir.glob("*.json") if p.is_file())
    if len(names) != expected:
        raise BuildError(f"{cache_dir} holds {len(names)} cache files, expected {expected}",
                         "build the cache first (python3 -c 'from ddoengine import cache; cache.build()' in a scratch copy) or pass the right --cache-from")
    for n in names:
        if (cache_dir / n).stat().st_size == 0:
            raise BuildError(f"cache file {n} is empty", "rebuild the cache")
    return names


def assemble(repo: Path, dest: Path, manifest: dict, cache_dir: Path, fixture: Path) -> list[str]:
    """Copy the release tree into ``dest`` (which must not exist). Returns the cache file names."""
    if dest.exists():
        raise BuildError(f"{dest} already exists", "pass an empty scratch directory")
    names = cache_names(cache_dir, int(manifest["cache_file_count"]))
    dest.mkdir(parents=True)
    for d in manifest["code_dirs"]:
        if not (repo / d).is_dir():
            raise BuildError(f"code directory {d} is missing from {repo}", "run from a complete checkout")
        shutil.copytree(repo / d, dest / d, ignore=CODE_IGNORE)
    profile_ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests", ".git", *manifest.get("code_ignore", []))
    for d in manifest.get("profile_code_dirs", []):
        if not (repo / d).is_dir():
            raise BuildError(f"code directory {d} is missing from {repo}", "run from a complete checkout")
        shutil.copytree(repo / d, dest / d, ignore=profile_ignore)
    for d in manifest.get("tree_dirs", []):
        if not (repo / d).is_dir() or not any((repo / d).rglob("*.json")):
            raise BuildError(f"{d} is missing or empty in {repo}", "generate the KB export first: python3 tools/kb_public.py --out web/kb")
        shutil.copytree(repo / d, dest / d, ignore=CODE_IGNORE, symlinks=True)     # a link is kept as a link: write_tarball refuses it, nothing is followed out of the export
    for f in manifest["code_files"]:
        shutil.copy2(repo / f, dest / f)
    for f in manifest.get("tree_files", []):
        if (repo / f).is_file():
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo / f, dest / f)
        else:      # not an error: the gateway closes the answers route when the question file is absent (meta says "answers": "closed")
            sys.stderr.write(f"warning {f} is not in {repo}; the artifact is built without it and the answers route will be closed\nFix: add the file, then build again.\n")
    (dest / "data" / "cache").mkdir(parents=True)
    for n in names:
        shutil.copy2(cache_dir / n, dest / "data" / "cache" / n)
    for f in manifest["data_files"]:
        shutil.copy2(repo / "data" / f, dest / "data" / f)
    for d in manifest["data_dirs"]:
        shutil.copytree(repo / "data" / d, dest / "data" / d, ignore=CODE_IGNORE)
    for f in manifest.get("optional_data_files", []):
        if (repo / "data" / f).is_file():
            shutil.copy2(repo / "data" / f, dest / "data" / f)
        else:
            sys.stderr.write(f"warning data/{f} is not in {repo}; the workbench of this artifact cannot say which pack an item is from\n"
                             "Fix: add the file, then build again.\n")
    for rel in [f"data/{d}" for d in manifest.get("optional_data_dirs", [])] + list(manifest.get("optional_tree_dirs", [])):
        if (repo / rel).is_dir():
            shutil.copytree(repo / rel, dest / rel, ignore=CODE_IGNORE, symlinks=True)     # as for tree_dirs: a link is refused when packing
        else:
            sys.stderr.write(f"warning {rel} is not in {repo}; the workbench of this artifact opens no build from it\nFix: add the folder, then build again.\n")
    if not fixture.is_file():
        raise BuildError(f"health fixture {fixture} not found", "restore infra/health/fixture.DDOBuild or pass --fixture <path of the synthetic health build>")
    target = dest / manifest["health_fixture"]
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fixture, target)
    if manifest.get("warmup_dir") and (repo / manifest.get("warmup_source", "")).is_dir():   # the sample builds a worker computes at start (worker/warmup.py)
        shutil.copytree(repo / manifest["warmup_source"], dest / manifest["warmup_dir"], ignore=CODE_IGNORE)
    for forbidden in manifest["never_in_artifact"]:
        if os.path.lexists(dest / forbidden):
            raise BuildError(f"{forbidden} ended up in the artifact tree", "fix infra/artifact-manifest.json")
    return names


def tree_digest(root: Path, skip: tuple[str, ...] = ("RELEASE.json",)) -> str:
    """sha256 over the sorted ``path NUL file-sha256`` lines of the tree (the tarball hash cannot live inside the tarball)."""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_file() and rel not in skip:
            h.update(rel.encode() + b"\0" + hashlib.sha256(p.read_bytes()).hexdigest().encode() + b"\n")
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------ RELEASE.json
def make_release(describe: dict, *, release_id: str, built_at: str, cache_files: list[str], health_fixture: str, artifact_sha256: str,
                 fixture_sha256: str, ddobuilder_sha: str, extra: dict | None = None) -> dict:
    schema = dict(describe.get("schema") or {})
    rel = {"release_id": release_id, "built_at": built_at, "builder_version": BUILDER_VERSION, "refreshed_on": None,
           "engine_version": describe.get("engine_version"), "data_version": describe.get("data_version"), "schema": schema,
           "schema_versions": dict(schema), "scenarios": list(describe.get("scenarios") or []), "engines": list(describe.get("engines") or []),
           "roles": list(describe.get("roles") or []), "cache_files": list(cache_files), "health_fixture": health_fixture,
           "artifact_sha256": artifact_sha256, "fixture_sha256": fixture_sha256, "ddobuilder_sha": ddobuilder_sha,
           "freshness_inputs": None, "behavior_fingerprint": None, "freeze_id": None, "claims_state": None, "skull_tolerance": None,
           "calibrated_on_update": None, "latest_game_update": None}
    rel.update(extra or {})
    return rel


def computed_release_fields(repo: Path) -> dict:
    """RELEASE.json fields that can be computed from the checkout: ``latest_game_update`` (newest entry of data/game-updates.json by
    date) and ``refreshed_on`` (data/DATA-VERSION.json). The other optional fields (freshness_inputs, behavior_fingerprint, freeze_id,
    claims_state, skull_tolerance, calibrated_on_update) stay null unless ``--extra-json`` supplies them: they come from the validation
    freeze, not from the checkout."""
    out: dict = {}
    try:
        ups = json.loads((repo / "data" / "game-updates.json").read_text(encoding="utf-8")).get("updates") or []
        dated = [u for u in ups if isinstance(u, dict) and u.get("number") and u.get("date")]
        if dated:
            out["latest_game_update"] = max(dated, key=lambda u: u["date"])["number"]
    except (OSError, ValueError, AttributeError):
        pass
    try:
        refreshed = json.loads((repo / "data" / "DATA-VERSION.json").read_text(encoding="utf-8")).get("refreshed_on")
        if isinstance(refreshed, str) and refreshed:
            out["refreshed_on"] = refreshed
    except (OSError, ValueError, AttributeError):
        pass
    return out


def validate_release(rel: dict, cache_file_count: int = 18) -> list[str]:
    """Problems with a RELEASE.json dict against the union schema (empty list = valid)."""
    bad = []
    for k in REQUIRED:
        if k not in rel:
            bad.append(f"missing key {k}")
        elif rel[k] is None and k not in NULLABLE:
            bad.append(f"{k} is null")
    if bad:
        return bad
    for k in ("release_id", "built_at", "builder_version", "health_fixture", "ddobuilder_sha"):
        if not isinstance(rel[k], str) or not rel[k]:
            bad.append(f"{k} must be a non-empty string")
    for k in ("artifact_sha256", "fixture_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(rel[k])):
            bad.append(f"{k} must be a lowercase sha256 hex digest")
    if not isinstance(rel["schema"], dict) or not {"report", "compare"} <= set(rel["schema"]):
        bad.append("schema must be an object with report and compare")
    if rel["schema_versions"] != rel["schema"]:
        bad.append("schema_versions must equal schema")
    for k in ("scenarios", "engines", "roles", "cache_files"):
        if not isinstance(rel[k], list) or not rel[k]:
            bad.append(f"{k} must be a non-empty list")
    if isinstance(rel["cache_files"], list) and len(rel["cache_files"]) != cache_file_count:
        bad.append(f"cache_files must list exactly {cache_file_count} files")
    if rel["freshness_inputs"] is not None and not isinstance(rel["freshness_inputs"], dict):
        bad.append("freshness_inputs must be an object or null")
    return bad


# ------------------------------------------------------------------------------------------------ steps that run code
def run_worker(tree: Path, python: str, flag: str) -> subprocess.CompletedProcess:
    return subprocess.run([python, "-I", str(tree / "worker" / "worker_main.py"), flag], capture_output=True, text=True, timeout=600)


def describe_tree(tree: Path, python: str) -> dict:
    r = run_worker(tree, python, "--describe")
    if r.returncode != 0:
        raise BuildError("worker_main.py --describe failed on the assembled tree: " + (r.stdout + r.stderr).strip()[-300:],
                         "fix the tree (missing code or data file) and rebuild")
    return json.loads(r.stdout)


def selfcheck_tree(tree: Path, python: str) -> str:
    r = run_worker(tree, python, "--selfcheck-only")
    if r.returncode != 0:
        raise BuildError("the worker self-check failed on the assembled tree: " + (r.stdout + r.stderr).strip()[-300:],
                         "add the missing file to infra/artifact-manifest.json or rebuild the cache")
    return r.stdout.strip()


def build_cache_in_scratch(repo: Path, ddobuilder_dir: Path, scratch: Path, python: str) -> Path:
    """Build the data cache in a scratch copy of the engine, never in the repository. Returns the scratch cache directory."""
    if not (ddobuilder_dir / "Output" / "DataFiles").is_dir():
        raise BuildError(f"{ddobuilder_dir} has no Output/DataFiles", "pass --ddobuilder-dir with the upstream XML at the pinned commit, or use --fetch")
    shutil.copytree(repo / "ddoengine", scratch / "ddoengine", ignore=CODE_IGNORE)
    shutil.copy2(repo / "ddodata.py", scratch / "ddodata.py")
    (scratch / "data").mkdir()
    os.symlink(ddobuilder_dir.resolve(), scratch / "data" / "ddobuilder")
    code = "import sys; sys.path.insert(0, %r); from ddoengine import cache; cache.build(force=True)" % str(scratch)
    r = subprocess.run([python, "-c", code], capture_output=True, text=True, cwd=str(scratch), timeout=3600)
    if r.returncode != 0:
        raise BuildError("the cache build failed in the scratch copy: " + (r.stdout + r.stderr).strip()[-300:], "check the upstream XML commit and the engine")
    return scratch / "data" / "cache"


def fetch_ddobuilder(repo: Path, dest: Path) -> None:
    r = subprocess.run(["bash", str(repo / "tools" / "fetch-ddobuilder.sh"), str(dest)], capture_output=True, text=True)
    if r.returncode != 0:
        raise BuildError("fetching the upstream XML failed: " + r.stderr.strip()[-200:], "check network access and tools/ddobuilder.sha")


def pack_item_elements(repo: Path, tree: Path, manifest: dict, cache_dir: Path, ddobuilder_dir: Path | None, python: str) -> str:
    """Put the manifest's item-element file in the assembled ``tree``: made from the DDO Builder item files when a checkout is at hand,
    else copied from next to the cache. Returns "built", "copied" or "" (neither: a warning, the artifact cannot write such a file)."""
    rel = manifest.get("item_elements")
    if not rel:
        return ""
    target = tree / rel
    for root in (ddobuilder_dir, repo / "data" / "ddobuilder"):
        items = root / "Output" / "DataFiles" / "Items" if root else None
        if items and items.is_dir():
            code = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from ddoengine import cache; "
                    "from service.bench import itemfiles; "
                    "names = {n: i.get('file') or n for n, i in cache.load().items.items()}; "
                    "print(itemfiles.write(Path(sys.argv[2]), names, Path(sys.argv[3])))")
            r = subprocess.run([python, "-B", "-I", "-c", code, str(tree), str(items.resolve()), str(target)],
                               capture_output=True, text=True, timeout=1800)
            if r.returncode != 0 or r.stdout.strip() in ("", "0"):
                raise BuildError(f"{rel} could not be made from {items}: " + (r.stdout + r.stderr).strip()[-300:],
                                 "check that the DDO Builder checkout is the one the cache was built from")
            return "built"
    ready = cache_dir / Path(rel).name
    if ready.is_file():
        shutil.copy2(ready, target)
        return "copied"
    sys.stderr.write(f"warning {rel} cannot be made: no DDO Builder checkout and none next to the cache; the downloaded .DDOBuild of this artifact "
                     "cannot hold an item the upload does not have\nFix: pass --ddobuilder-dir, then build again.\n")
    return ""


# ------------------------------------------------------------------------------------------------ packaging
def write_tarball(tree: Path, out_file: Path, top: str) -> str:
    """Deterministic ``.tar.gz`` (sorted entries, zero mtime and ids, fixed modes). Returns its sha256."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for p in [tree, *sorted(tree.rglob("*"))]:
            rel = p.relative_to(tree).as_posix()
            name = top if rel == "." else f"{top}/{rel}"
            info = tarfile.TarInfo(name)
            info.mtime, info.uid, info.gid, info.uname, info.gname = 0, 0, 0, "root", "root"
            if p.is_symlink():
                raise BuildError(f"symbolic link {rel} in the tree", "the artifact holds regular files only")
            if p.is_dir():
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            else:
                data = p.read_bytes()
                info.size, info.mode = len(data), 0o755 if os.access(p, os.X_OK) and p.suffix in (".sh",) else 0o644
                tar.addfile(info, io.BytesIO(data))
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
        gz.write(buf.getvalue())
    return hashlib.sha256(out_file.read_bytes()).hexdigest()


def dirty_files(repo: Path) -> list[str] | None:
    """Paths `git status` reports as changed or untracked (ignored files do not count); None when repo is not a git work tree or git is unavailable."""
    try:
        r = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return [ln[3:] for ln in r.stdout.splitlines() if ln.strip()]


def default_release_id(repo: Path, ddobuilder_sha: str) -> str:
    try:
        sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=9", "HEAD"], capture_output=True, text=True, timeout=20).stdout.strip() or "nogit"
    except (OSError, subprocess.SubprocessError):
        sha = "nogit"
    return f"{datetime.datetime.now(datetime.timezone.utc):%Y%m%d}-{sha}-{ddobuilder_sha[:7]}"


def build(args) -> Path:
    repo = Path(args.repo).resolve()
    out_dir = Path(args.out_dir).expanduser()
    check_output_dir(out_dir, repo)                                   # before any work
    dirty = dirty_files(repo)
    if dirty and not getattr(args, "allow_dirty", False):
        raise BuildError(f"the working tree of {repo} is not clean ({len(dirty)} paths, e.g. {', '.join(dirty[:3])}); the artifact packs the working tree but its id names HEAD only",
                         "commit or stash the changes and build from the commit you ship, or pass --allow-dirty (RELEASE.json then says dirty: true)")
    profile = getattr(args, "profile", "release") or "release"
    manifest = load_manifest(profile=profile)
    ddobuilder_sha = (repo / "tools" / "ddobuilder.sha").read_text().strip()
    release_id = args.release_id or default_release_id(repo, ddobuilder_sha)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", release_id):
        raise BuildError(f"bad release id {release_id!r}", "use letters, digits, dot, dash and underscore (max 64)")
    extra = json.loads(Path(args.extra_json).read_text(encoding="utf-8")) if args.extra_json else {}
    fixture = Path(args.fixture) if args.fixture else repo / manifest.get("health_fixture_source", manifest["health_fixture"])
    extra = {**computed_release_fields(repo), **extra}
    if profile != "release":
        extra["profile"] = profile
    if dirty:
        extra["dirty"] = True                                         # --allow-dirty: the files are not what HEAD names; the gateway ignores the key
    with tempfile.TemporaryDirectory(prefix="release-build-") as work:
        work = Path(work)
        if args.cache_from:
            cache_dir = Path(args.cache_from)
        else:
            if not args.ddobuilder_dir:
                raise BuildError("neither --cache-from nor --ddobuilder-dir was given", "pass --cache-from <existing cache dir> or --ddobuilder-dir <upstream XML dir>")
            if args.fetch:
                fetch_ddobuilder(repo, Path(args.ddobuilder_dir))
            cache_dir = build_cache_in_scratch(repo, Path(args.ddobuilder_dir), work / "cache-scratch", args.python)
        tree = work / "tree"
        names = assemble(repo, tree, manifest, cache_dir, fixture)
        pack_item_elements(repo, tree, manifest, cache_dir, Path(args.ddobuilder_dir) if args.ddobuilder_dir else None, args.python)
        # hash-based pycs with a fixed co_filename prefix: independent of mtimes and of the scratch path, so two builds of the same inputs are byte-identical
        compileall.compile_dir(str(tree), ddir="/srv/hearthgauge/current", quiet=2, force=True, invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
        describe = describe_tree(tree, args.python)
        rel = make_release(describe, release_id=release_id, built_at=args.built_at or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                           cache_files=names, health_fixture=manifest["health_fixture"], artifact_sha256=tree_digest(tree),
                           fixture_sha256=hashlib.sha256(fixture.read_bytes()).hexdigest(), ddobuilder_sha=ddobuilder_sha, extra=extra)
        problems = validate_release(rel, int(manifest["cache_file_count"]))
        if problems:
            raise BuildError("RELEASE.json is invalid: " + "; ".join(problems), "fix the inputs (--extra-json) or the builder")
        (tree / "RELEASE.json").write_text(json.dumps(rel, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        if not args.skip_selfcheck:
            print(selfcheck_tree(tree, args.python))
        stem = f"{manifest['archive_prefix']}{release_id}"
        out_file = out_dir.expanduser() / f"{stem}.tar.gz"
        digest = write_tarball(tree, out_file, stem)
    out_file.with_name(out_file.name + ".sha256").write_text(f"{digest}  {out_file.name}\n", encoding="utf-8")
    return out_file


def dry_run(args) -> int:
    """Print what ``--profile`` would pack (top level, with file counts) and fail only when a planned path is on the never-list."""
    repo = Path(args.repo).resolve()
    manifest = load_manifest(profile=args.profile)
    rows = plan(repo, manifest)
    bad = [rel for _k, rel, _n in rows if rel.rstrip("/") in manifest["never_in_artifact"]]
    print(f"profile {manifest['profile']}: archive {manifest['archive_prefix']}<release-id>.tar.gz")
    for kind, rel, count in rows:
        note = f"  ({count} files)" if count is not None else "" if kind == "cache" else "  (not in this checkout)"
        print(f"include {kind:5} {rel}{note}")
    for rel in manifest["never_in_artifact"]:
        print(f"refuse  {rel}")
    if bad:
        print(f"error planned paths on the never-list: {bad}\nFix: fix infra/artifact-manifest.json", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=str(REPO), help="checkout to package (default: this one)")
    ap.add_argument("--out-dir", default="~/hearthgauge-releases", help="private output directory (default ~/hearthgauge-releases)")
    ap.add_argument("--release-id", help="default: <UTC date>-<git short sha>-<upstream sha prefix>")
    ap.add_argument("--cache-from", help="directory with the 18 cache JSON files (skips the cache build)")
    ap.add_argument("--ddobuilder-dir", help="upstream XML checkout at tools/ddobuilder.sha (cache is built in a scratch copy)")
    ap.add_argument("--fetch", action="store_true", help="clone the pinned upstream XML into --ddobuilder-dir first (network)")
    ap.add_argument("--fixture", help="health fixture build (default: infra/health/fixture.DDOBuild in the checkout)")
    ap.add_argument("--extra-json", help="JSON file with extra RELEASE.json fields (freshness_inputs, behavior_fingerprint, ...)")
    ap.add_argument("--python", default=sys.executable, help="interpreter for describe, self-check and the cache build")
    ap.add_argument("--profile", choices=PROFILES, default="release", help="release (default) or expert (release tree + ddoagent/ + web/kb/, for the read-only MCP host)")
    ap.add_argument("--allow-dirty", action="store_true", help="build although the working tree has uncommitted changes (marked dirty: true in RELEASE.json)")
    ap.add_argument("--dry-run", action="store_true", help="list what the profile would pack and build nothing")
    ap.add_argument("--built-at", help=argparse.SUPPRESS)
    ap.add_argument("--skip-selfcheck", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.dry_run:
        try:
            return dry_run(args)
        except BuildError as exc:
            print(f"error {exc.message}\nFix: {exc.fix}", file=sys.stderr)
            return 1
    try:
        out = build(args)
    except BuildError as exc:
        print(f"error {exc.message}\nFix: {exc.fix}", file=sys.stderr)
        return 1
    print(f"artifact {out}")
    print(f"sha256 {out.with_name(out.name + '.sha256').read_text().split()[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
