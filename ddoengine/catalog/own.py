"""The player's own builds: a gitignored folder ``data/my-builds/`` that the catalog reads in addition to ``data/builds``.

Depends on ``core`` only (plus the engine modules ``buildmodel`` and ``ddobuild_import``). Entry points: :func:`own_files`, :func:`own_id`,
:func:`load_own`, :func:`source_info`, :func:`add_build`, :func:`add_hub_page`.

Accepted files: ``.DDOBuild`` (DDO Builder character), ``.txt`` (``templates/build-template.txt``) and ``.json`` (a ddobuildhub build, the format of
``data/builds``). The file name does not matter: the catalog id of an own build is ``my-`` plus five hex digits of the SHA-1 of its bytes, so it
never collides with a KB id (eight hex digits) and it changes when the file does. Name, author and source URL of a file live in
``data/my-builds/sources.json`` (``{file name: {"name", "author", "url", "added"}}``); a ddobuildhub JSON also carries them itself, the manifest wins.

Nothing here prints: the catalog reports what it could not use in ``build_catalog()["own"]["skipped"]`` (file and reason, each reason ends with a
``Fix:`` sentence). With an empty or absent folder the catalog is exactly what it was before this module existed.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from .. import buildmodel
from .core import CatalogError, ROOT


OWN_DIR = ROOT / "data" / "my-builds"       # gitignored: the player's own builds
MANIFEST = "sources.json"                   # name, author and source URL per file
SUFFIXES = (".ddobuild", ".txt", ".json")
ID_PREFIX = "my-"
MAX_BYTES = 8_000_000                       # [D] a character file larger than this is not a build, 2026-12-22


def own_files() -> list[Path]:
    """Build files of the own folder, sorted by name (empty when the folder does not exist). Dot files, ``README*`` and the manifest are not builds."""
    d = Path(OWN_DIR)
    if not d.is_dir():
        return []
    return sorted(p for p in d.iterdir()
                  if p.is_file() and p.suffix.lower() in SUFFIXES and p.name != MANIFEST
                  and not p.name.startswith(".") and not p.name.lower().startswith("readme"))


def own_id(path) -> str:
    """Catalog id of an own build file: ``my-`` plus the first five hex digits of the SHA-1 of its bytes (eight characters, like a KB id8)."""
    return ID_PREFIX + hashlib.sha1(Path(path).read_bytes()).hexdigest()[:5]


def is_own_id(ref: str) -> bool:
    """True for a catalog id of an own build."""
    return bool(re.fullmatch(r"my-[0-9a-f]{5}", str(ref)))


def manifest() -> dict:
    """The sources manifest (``{}`` when absent; a damaged manifest is an error with a ``Fix:`` line, never a silent loss of the authors)."""
    p = Path(OWN_DIR) / MANIFEST
    if not p.exists():
        return {}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CatalogError(f"{p} is not readable JSON ({exc}). Fix: repair or delete the file; the builds next to it are kept.") from exc
    if not isinstance(doc, dict):
        raise CatalogError(f"{p} must hold a JSON object. Fix: repair or delete the file; the builds next to it are kept.")
    return doc


def _manifest_safe() -> dict:
    try:
        return manifest()
    except CatalogError:
        return {}


def source_info(path) -> dict:
    """``{"file", "name", "author", "url", "added"}`` of an own build (None for what is not known); the manifest wins over the file."""
    path = Path(path)
    info = {"file": path.name, "name": None, "author": None, "url": None, "added": None}
    if path.suffix.lower() == ".json":
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                info.update({k: doc.get(k) for k in ("name", "author", "url") if isinstance(doc.get(k), str)})
        except (OSError, ValueError):
            pass
    entry = _manifest_safe().get(path.name)
    for k, v in (entry.items() if isinstance(entry, dict) else ()):     # a hand-edited manifest may hold anything: keep text values only
        if k in info and isinstance(v, str) and v.strip():
            info[k] = v
    return info


def load_own(path, data=None):
    """Load an own build file (``.DDOBuild``, build.txt or ddobuildhub JSON) into a Build carrying the name, author and URL of :func:`source_info`."""
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"{path.name}: file larger than {MAX_BYTES} bytes. Fix: pass a character or build file.")
    suffix = path.suffix.lower()
    if suffix == ".ddobuild":
        # imported by name at run time, like ``core._sibling``: a static import would add an edge to the import graph (tools/import_graph.py ratchet)
        b = importlib.import_module(f"{__package__.rpartition('.')[0]}.ddobuild_import").load(path, data=data)
    elif suffix == ".json":
        b = buildmodel.load_ddobuildhub(json.loads(path.read_text(encoding="utf-8")), data)
    elif suffix == ".txt":
        b = buildmodel.load_buildtxt(str(path), data)
    else:
        raise ValueError(f"{path.name}: unknown build format {suffix!r}. Fix: use a .DDOBuild, .txt or ddobuildhub .json file.")
    info = source_info(path)
    if info["name"]:
        b.name = info["name"]
    if info["url"]:
        b.url = info["url"]
    if info["author"]:
        b.raw["author"] = info["author"]
    b.raw["own_file"] = path.name
    return b


# --------------------------------------------------------------------------- adding builds
def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()[:60] or "build"


def _write_manifest(doc: dict) -> None:
    d = Path(OWN_DIR)
    tmp = d / f".{MANIFEST}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(d / MANIFEST)


def _store(data: bytes, filename: str, name, author, url) -> Path:
    """Write ``data`` into the own folder as ``filename`` (never over a different file) and record its name, author and URL."""
    d = Path(OWN_DIR)
    d.mkdir(parents=True, exist_ok=True)
    doc = manifest()                  # first: a damaged manifest refuses the add before any file is written
    target = d / filename
    if target.exists() and target.read_bytes() != data:
        stem, suffix = target.stem, target.suffix
        n = 2
        while (d / f"{stem}-{n}{suffix}").exists():
            n += 1
        target = d / f"{stem}-{n}{suffix}"
    target.write_bytes(data)
    entry = {k: v for k, v in (("name", name), ("author", author), ("url", url)) if v}
    entry["added"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    doc[target.name] = entry
    _write_manifest(doc)
    return target


def add_build(src, *, name: str | None = None, author: str | None = None, url: str | None = None) -> dict:
    """Copy a build file into the own folder and check it loads. Returns ``{"id", "file", "name", "author", "url", "warnings"}``.

    A file that does not parse is refused and nothing is written. A build that parses but is not usable by the catalog (not level 36, illegal)
    is still stored: the catalog reports it as skipped with the reason, so the player can fix the file in place."""
    src = Path(src)
    if not src.is_file():
        raise CatalogError(f"{src} is not a file. Fix: pass the path of a .DDOBuild, .txt or ddobuildhub .json file.")
    if src.suffix.lower() not in SUFFIXES:
        raise CatalogError(f"{src.name}: unknown build format. Fix: pass a .DDOBuild, .txt or ddobuildhub .json file.")
    data = src.read_bytes()
    filename = (_slug(name) + src.suffix.lower()) if name else src.name
    probe = Path(OWN_DIR) / f".probe-{os.getpid()}{src.suffix.lower()}"
    Path(OWN_DIR).mkdir(parents=True, exist_ok=True)
    probe.write_bytes(data)
    try:
        b = load_own(probe)
    except Exception as exc:  # noqa: BLE001 - any parse failure is one message for the player
        raise CatalogError(f"{src.name} does not parse as a build: {type(exc).__name__}: {exc}. Fix: export the build again from DDO Builder "
                           "or ddobuildhub, or write it with templates/build-template.txt.") from exc
    finally:
        probe.unlink(missing_ok=True)
    name = name or b.name or None
    author = author or (b.raw or {}).get("author")
    url = url or b.url
    target = _store(data, filename, name, author, url)
    return {"id": own_id(target), "file": target.name, "name": name, "author": author, "url": url, "warnings": list(b.warnings or [])}


def add_hub_page(build: dict, url: str | None = None) -> dict:
    """Store one parsed ddobuildhub page (the dict ``ddobh.parse_build`` returns) as an own build, keeping its name, author and URL."""
    if not isinstance(build, dict) or not build.get("name"):
        raise CatalogError("the page holds no build. Fix: pass the link of one ddobuildhub build page.")
    slim = {k: v for k, v in build.items() if k != "comments"}
    data = json.dumps(slim, ensure_ascii=False, indent=1).encode("utf-8")
    filename = f"{_slug(build['name'])}-{str(build.get('id') or '')[:8]}.json".replace("-.json", ".json")
    probe = Path(OWN_DIR) / f".probe-{os.getpid()}.json"
    Path(OWN_DIR).mkdir(parents=True, exist_ok=True)
    probe.write_bytes(data)
    try:
        b = load_own(probe)
    except Exception as exc:  # noqa: BLE001 - one message for the player
        raise CatalogError(f"the page of {build['name']!r} does not parse as a build: {type(exc).__name__}: {exc}. "
                           "Fix: add the build from a file instead.") from exc
    finally:
        probe.unlink(missing_ok=True)
    target = _store(data, filename, build["name"], build.get("author"), url or build.get("url"))
    return {"id": own_id(target), "file": target.name, "name": build["name"], "author": build.get("author"),
            "url": url or build.get("url"), "warnings": list(b.warnings or [])}


def remove_build(ref: str) -> str:
    """Delete one own build by id or file name, and its manifest entry. Returns the file name removed."""
    for p in own_files():
        if p.name == ref or own_id(p) == ref:
            p.unlink()
            doc = _manifest_safe()
            if p.name in doc:
                del doc[p.name]
                _write_manifest(doc)
            return p.name
    raise CatalogError(f"no own build {ref!r}. Fix: list them with `python -m ddoengine.catalog --own`.")


__all__ = ["OWN_DIR", "add_build", "add_hub_page", "is_own_id", "load_own", "manifest", "own_files", "own_id", "remove_build", "source_info"]
