"""Where the build of a request comes from: an uploaded file, an example shipped with the site, or a library build."""
from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from pathlib import Path

from ..errors import ServiceError
from ..importer import check_bytes, load_build
from . import texts
from .weight import check_gear_weight

ROOT = Path(__file__).resolve().parent.parent.parent
#: Example folders, first one that exists wins: the site's samples (with index.json), else the synthetic fixtures of a checkout.
SAMPLES = ROOT / "web" / "src" / "samples"
FIXTURES = ROOT / "tests" / "engine" / "fixtures" / "synthetic-samples"
_ID = re.compile(r"[0-9a-f]{8}")


def _examples() -> dict:
    """``{id: path}`` of the examples present in this tree."""
    out: dict = {}
    for folder, index, key in ((SAMPLES, "index.json", "source"), (FIXTURES, "samples.json", "file")):
        try:
            rows = json.loads((folder / index).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = rows.get("samples", []) if isinstance(rows, dict) else rows
        for r in rows:
            if r.get(key) and r.get("id") and (folder / r[key]).is_file():
                out.setdefault(r["id"], folder / r[key])
    return out


def _documents(root: Path) -> set:
    """Ids of the library entries that have a page and no build file (written by ``tools/bench_builds.py``)."""
    try:
        return set((root / "data" / "bench-builds" / "documents.txt").read_text(encoding="utf-8").split())
    except (OSError, ValueError):
        return set()


def _library(ident: str, root: Path = ROOT):
    """The library build ``ident`` (8 hex characters): ``data/builds`` when present, else the reduced copy ``data/bench-builds``."""
    if not _ID.fullmatch(ident):
        raise ServiceError("bad_request", "a library build id is 8 characters (0-9, a-f)", "pick a build from the library")
    found = sorted((root / "data" / "builds").glob(f"{ident}*.json")) or sorted((root / "data" / "bench-builds").glob(f"{ident}.json"))
    if not found and ident in _documents(root):
        raise ServiceError("bad_request", "This library entry is a document with no build file.", f"Read it on its page: /build/{ident}.")
    if not found:
        raise ServiceError("bad_request", "This build is not in the library.", "Choose another one.")
    from ddoengine import buildmodel
    try:
        return buildmodel.load(str(found[0]))
    except (OSError, ValueError, KeyError):
        raise ServiceError("data_error", f"library build {ident!r} cannot be read", "report this build id") from None


#: Parsed files of the last requests, by content hash: the workbench sends the same file with every change.
_PARSED: OrderedDict = OrderedDict()
_PARSED_MAX = 4


def _parsed(raw: bytes):
    """``load_build(raw)``, kept for the next request with the same bytes. The build is never changed in place."""
    key = hashlib.sha256(raw).digest()
    build = _PARSED.get(key)
    if build is None:
        check_gear_weight(check_bytes(raw))
        build = _PARSED[key] = load_build(raw)
        if len(_PARSED) > _PARSED_MAX:
            _PARSED.popitem(last=False)
    else:
        _PARSED.move_to_end(key)
    return build


def load(raw, spec) -> object:
    """The :class:`Build` named by ``request['build']`` (``spec``), reading ``raw`` for an uploaded file."""
    spec = spec or {"kind": "file"}
    if not isinstance(spec, dict) or spec.get("kind") not in ("file", "library", "example"):
        raise ServiceError("bad_request", "build.kind must be file, library or example", "send one of the three kinds")
    kind, ident = spec["kind"], str(spec.get("id") or "")
    if kind == "file":
        if not raw:
            raise ServiceError("bad_request", "no build file in the request", "send the .DDOBuild file after the first line")
        return _parsed(raw)
    if kind == "library":
        return _library(ident.lower())
    path = _examples().get(ident)
    if path is None:
        raise ServiceError("bad_request", "This example does not exist.", "Choose one of the examples offered.")
    return load_build(path.read_bytes())
