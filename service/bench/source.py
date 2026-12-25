"""Where the build of a request comes from: an uploaded file, an example shipped with the site, a library build, or nothing (kind
``new``), and the character the request puts on it (:mod:`character`)."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from collections import Counter, OrderedDict
from pathlib import Path

from ..errors import ServiceError
from ..importer import check_bytes, check_counts, load_build
from . import character, texts
from .weight import check_gear_weight

ROOT = Path(__file__).resolve().parent.parent.parent
#: Example folders, first one that exists wins: the site's samples (with index.json), else the synthetic fixtures of a checkout.
SAMPLES = ROOT / "web" / "src" / "samples"
FIXTURES = ROOT / "tests" / "engine" / "fixtures" / "synthetic-samples"
_ID = re.compile(r"[0-9a-f]{8}")
#: longest name of a life, build or gear set in ``build.contents``; longest gear set name a pick may give
NAME_MAX, PICK_NAME_MAX = 100, 200
_PICK_KEYS = ("life", "build", "gear_set")


def pick_of(spec) -> dict | None:
    """``build.pick`` of a request, checked and without its null keys; None when it names nothing."""
    pick = spec.get("pick") if isinstance(spec, dict) else None
    if pick is None:
        return None
    fix = "Choose a life, a build and a gear set from those listed."
    if not isinstance(pick, dict) or any(k not in _PICK_KEYS for k in pick):
        raise ServiceError("bad_request", "build.pick takes life, build and gear_set.", fix)
    out = {k: v for k, v in pick.items() if v is not None}
    for key, value in out.items():
        number = type(value) is int and 0 <= value <= 1000
        if not (number or (key == "gear_set" and isinstance(value, str) and 0 < len(value) <= PICK_NAME_MAX)):
            raise ServiceError("bad_request", f"build.pick.{key} is not one of the file's.", fix)
    return out or None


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


# --------------------------------------------------------------------------- which life, build and gear set of a file

def _tree(raw: bytes):
    """The ``Character`` element of a ``.DDOBuild``; None for a build.txt or a file the importer will refuse in its own words."""
    from ddoengine import cache
    if not raw.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        return None
    try:
        return cache.parse_xml_bytes(raw).find("Character")
    except Exception:  # noqa: BLE001 - not readable XML: the importer says so
        return None


def _chosen(character, pick: dict) -> tuple:
    """``(lives, life index, build index, gear set names, gear set index or None)`` of ``pick``: what it leaves out is what DDO Builder
    has active. A number or name the file does not have is ``bad_request``."""
    from ddoengine import ddobuild_import as imp

    def missing(what: str, count: int) -> ServiceError:
        return ServiceError("bad_request", f"This file has no such {what}: it holds {count}, counted from 0 in build.pick.",
                            f"Choose a {what} from those listed.")

    lives = character.findall("Life")
    if not lives:
        raise ServiceError("input_rejected", "This file holds no character.", "Export the character again from DDO Builder.")
    active = max(0, min(imp._int(character, "ActiveLifeIndex"), len(lives) - 1))
    li = pick.get("life", active)
    if li >= len(lives):
        raise missing("life", len(lives))
    builds = lives[li].findall("Build")
    if not builds:
        raise ServiceError("bad_request", "This life of the file holds no build.", "Choose another life.")
    bi = pick.get("build")
    if bi is None:
        bi = len(builds) - 1
        if li == active and character.find("ActiveBuildIndex") is not None:
            bi = max(0, min(imp._int(character, "ActiveBuildIndex"), len(builds) - 1))
    elif bi >= len(builds):
        raise missing("build", len(builds))
    names = imp._unique_set_names(builds[bi].findall("EquippedGear"))
    wanted, at = pick.get("gear_set"), None
    if isinstance(wanted, str):
        hits = [i for i, n in enumerate(names) if n.lower() == imp._set_name(wanted).lower()]
        if not hits:
            raise missing("gear set", len(names))
        at = hits[0]
    elif wanted is not None:
        if wanted >= len(names):
            raise missing("gear set", len(names))
        at = wanted
    return lives, li, bi, names, at


def _contents(character, pick: dict) -> dict | None:
    """``build.contents``: the lives and builds of the file, the gear sets of the build picked; None when there is one of each."""
    from ddoengine import ddobuild_import as imp
    lives, li, bi, names, at = _chosen(character, pick)
    if len(lives) < 2 and len(lives[0].findall("Build")) < 2 and len(names) < 2:
        return None
    listed = []
    for life in lives:
        race = imp._txt(life, "Race")[:NAME_MAX]
        builds = []
        for one in life.findall("Build"):
            classes = Counter(imp._txt(t, "Class")[:NAME_MAX] for t in one.findall("LevelTraining")[:imp.MAX_LEVEL])
            builds.append({"name": imp._txt(one, "Name")[:NAME_MAX], "race": race,
                           "classes": [{"name": k, "levels": v} for k, v in sorted(classes.items())
                                       if k and k != "Unknown" and k not in imp.PSEUDO_CLASSES],
                           "level": max(0, min(imp._int(one, "Level"), imp.MAX_LEVEL))})
        listed.append({"name": imp._txt(life, "Name")[:NAME_MAX], "builds": builds})
    return {"lives": listed, "gear_sets": [n[:PICK_NAME_MAX] for n in names],
            "pick": {"life": li, "build": bi, "gear_set": None if at is None else names[at][:PICK_NAME_MAX]}}


def _only_set(build, name: str):
    """``build`` with the gear text of the set ``name`` alone, so that nothing picks another one (the engine takes a set with a weapon
    when the active one has none). The file's list of sets stays."""
    from ddoengine import gear
    out, inside = [], False
    for line in (build.gear_text or "").splitlines():
        if gear._HEADER_RE.match(line):
            inside = line == f"[{name}]"
        if inside:
            out.append(line)
    return dataclasses.replace(build, gear_text="\n".join(out) + "\n", raw={**(build.raw or {}), "gear_set": name})


def _load_file(raw: bytes, pick: dict | None):
    """The build of the file, the one of ``pick`` when given, with ``raw["file_contents"]`` when the file holds several."""
    check_gear_weight(check_bytes(raw))
    if pick is None:
        build = load_build(raw)
        character = _tree(raw) if "life_index" in (build.raw or {}) else None
    else:
        check_counts(raw)
        character = _tree(raw)
        if character is None:
            load_build(raw)             # an unreadable file is refused in the importer's words
            raise ServiceError("bad_request", "This file holds one build only: there is nothing to choose.", "Send it without build.pick.")
        _, li, bi, names, at = _chosen(character, pick)
        from .writer import activate
        build = load_build(activate(raw, li, bi))
        if at is not None:
            build = _only_set(build, build.raw["gear_sets"][at])
    if character is not None:
        contents = _contents(character, pick or {})
        if contents:
            build.raw = {**build.raw, "file_contents": contents}
    return build


#: Parsed files of the last requests, by content hash and pick: the workbench sends the same file with every change.
_PARSED: OrderedDict = OrderedDict()
_PARSED_MAX = 4


def parsed_key(raw: bytes, pick: dict | None = None) -> tuple:
    """The key of one parsed file: its content and what was picked in it."""
    return hashlib.sha256(raw).digest(), json.dumps(pick, sort_keys=True)


def _parsed(raw: bytes, pick: dict | None = None):
    """:func:`_load_file`, kept for the next request with the same bytes and pick. The build is never changed in place."""
    key = parsed_key(raw, pick)
    build = _PARSED.get(key)
    if build is None:
        build = _PARSED[key] = _load_file(raw, pick)
        if len(_PARSED) > _PARSED_MAX:
            _PARSED.popitem(last=False)
    else:
        _PARSED.move_to_end(key)
    return build


def load(raw, spec) -> object:
    """The :class:`Build` named by ``request['build']`` (``spec``), reading ``raw`` for an uploaded file."""
    spec = spec or {"kind": "file"}
    if not isinstance(spec, dict) or spec.get("kind") not in ("file", "library", "example"):
        raise ServiceError("bad_request", "build.kind must be file, library, example or new", "send one of the four kinds")
    kind, ident = spec["kind"], str(spec.get("id") or "")
    pick = pick_of(spec)
    if kind == "file":
        if not raw:
            raise ServiceError("bad_request", "no build file in the request", "send the .DDOBuild file after the first line")
        return _parsed(raw, pick)
    if kind == "library":
        if pick:
            raise ServiceError("bad_request", "A library build holds one version only.", "Send it without build.pick.")
        return _library(ident.lower())
    path = _examples().get(ident)
    if path is None:
        raise ServiceError("bad_request", "This example does not exist.", "Choose one of the examples offered.")
    return _parsed(path.read_bytes(), pick)


def load_request(raw, request: dict) -> tuple:
    """``(build as opened, build with the character of the request)``: the same object twice when the character changes nothing.
    A build of kind ``new`` is made from the character alone."""
    spec, wanted = request.get("build"), request.get("character")
    if isinstance(spec, dict) and spec.get("kind") == "new":
        if pick_of(spec):
            raise ServiceError("bad_request", "A new build holds one version only.", "Send it without build.pick.")
        made = character.blank(wanted)
        return made, made
    opened = load(raw, spec)
    return opened, character.apply(opened, wanted)
