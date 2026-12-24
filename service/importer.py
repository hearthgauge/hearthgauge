"""Import of a ``.DDOBuild`` from bytes with the hostile-input rules of a service (milestone M1).

``ddoengine.ddobuild_import.load`` reads a ``Path`` and caps the file at 16 MB; it checks for a DTD in the first 4 KB only. Here the
check runs on the whole payload before any parsing, the cap is lower (the largest known real file is 2.3 MB), and the file must be
UTF-8 (a UTF-16 payload would hide ``<!DOCTYPE`` from a byte search). The validated bytes are then handed to the engine importer
through a private temporary file, so the engine code is not changed.
"""
from __future__ import annotations

import codecs
import os
import re
import tempfile

from .errors import ServiceError
import contextlib

MAX_BYTES = 4 * 1024 * 1024        # [D] 1.7x the largest known real file (2.3 MB); the engine importer allows 16 MB
#: What a file may hold once parsed, counted on the XML tree before any calculation (a 2 MB file of 20,000 feats cost about 36 s of worker time).
#: [M] measured on the 21 real files of the repository and the player files on this machine, 2026-12-23: lives 10, builds 35, feats 879, enhancements 2,760,
#: gear sets 46, items 813, elements 46,458 (largest file 2.19 MB); each limit is 4 to 20 times the largest real value.
MAX_COUNTS = {"lives": 60, "builds": 300, "feats": 5000, "enhancements": 15000, "gear_sets": 400, "items": 6000, "elements": 400000}
_FORBIDDEN = (b"<!doctype", b"<!entity", b"<!element", b"<!attlist", b"<?xml-stylesheet")
_FORBIDDEN_RE = re.compile(b"|".join(re.escape(t) for t in _FORBIDDEN), re.IGNORECASE)      # searched on the bytes, case-insensitive: no lower-cased copy
_LEAD_RE = re.compile(rb"(?:\xef\xbb\xbf)?[ \t\r\n\x0b\x0c]*")
_UTF8_CHUNK = 1 << 16


def check_bytes(raw) -> bytes:
    """Validate a ``.DDOBuild`` payload and return it as ``bytes``. Raises :class:`ServiceError` (``input_rejected``)."""
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ServiceError("bad_request", f"expected bytes, got {type(raw).__name__}", "pass the file content read in binary mode")
    raw = bytes(raw)                                # no copy when it already is bytes
    if not raw:
        raise ServiceError("input_rejected", "empty file", "pass a non-empty .DDOBuild file")
    if len(raw) > MAX_BYTES:
        raise ServiceError("input_rejected", f"file of {len(raw)} bytes exceeds the {MAX_BYTES}-byte cap",
                           "export the build again from DDO Builder; real files are under 2.5 MB")
    if b"\x00" in raw:
        raise ServiceError("input_rejected", "NUL byte in an XML file", "pass a text .DDOBuild file")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise ServiceError("input_rejected", "UTF-16 payload", "save the file as UTF-8 (DDO Builder writes UTF-8)")
    try:
        _check_utf8(raw)
    except UnicodeDecodeError:
        raise ServiceError("input_rejected", "payload is not valid UTF-8", "pass the file DDO Builder wrote, unchanged") from None
    found = _FORBIDDEN_RE.search(raw)
    if found:
        raise ServiceError("input_rejected", f"{found.group(0).decode().lower()!r} declarations are not accepted in a .DDOBuild file",
                           "remove the DTD/entity declarations; DDO Builder never writes them")
    head = raw[:800].decode("utf-8-sig", "ignore").lower()[:200]      # a cut inside a character at the end of the slice is dropped
    if "encoding" in head and "utf-8" not in head:
        raise ServiceError("input_rejected", "XML declaration announces a non-UTF-8 encoding", "save the file as UTF-8")
    return raw


def _check_utf8(raw: bytes) -> None:
    """Raises UnicodeDecodeError when ``raw`` is not valid UTF-8, decoding 64 KB at a time (a whole-file ``decode`` holds a text copy of up to 4x the size)."""
    dec = codecs.getincrementaldecoder("utf-8")()
    view = memoryview(raw)
    for i in range(0, len(raw), _UTF8_CHUNK):
        dec.decode(view[i:i + _UTF8_CHUNK])
    dec.decode(b"", final=True)


def count_parts(root) -> dict:
    """What an XML tree holds, by the names of MAX_COUNTS: Life, Build, TrainedFeat, TrainedEnhancement, EquippedGear, equipped items (a slot with a Name), all elements."""
    c = dict.fromkeys(MAX_COUNTS, 0)
    tags = {"Life": "lives", "Build": "builds", "TrainedFeat": "feats", "TrainedEnhancement": "enhancements", "EquippedGear": "gear_sets"}
    for el in root.iter():
        c["elements"] += 1
        k = tags.get(el.tag)
        if k:
            c[k] += 1
        if el.tag == "EquippedGear":
            c["items"] += sum(1 for slot in el if slot.find("Name") is not None)
    return c


def check_counts(raw: bytes) -> None:
    """Refuse (``input_rejected``) a file that holds more lives, builds, feats, enhancements, gear sets or items than any real file (``MAX_COUNTS``)."""
    from ddoengine import cache
    try:
        counts = count_parts(cache.parse_xml_bytes(raw))
    except Exception:  # noqa: BLE001 - the importer reports a malformed file with its own words
        return
    for key, limit in MAX_COUNTS.items():
        if counts[key] > limit:
            what = key.replace("_", " ")
            raise ServiceError("input_rejected", f"the file holds {counts[key]} {what}; the limit is {limit}",
                               "export the character again from DDO Builder; a real file holds far fewer")


def load_build(raw):
    """``.DDOBuild`` bytes -> :class:`ddoengine.buildmodel.Build`. Raises :class:`ServiceError` for a hostile or unreadable file."""
    raw = check_bytes(raw)
    start = _LEAD_RE.match(raw).end()               # first character after the BOM and white space, without copying the file
    if raw[start:start + 8].decode("utf-8", "ignore").lstrip()[:1] != "<":
        return _load_buildtxt(raw)                  # a build.txt (what ``ddoengine.generate`` writes), not DDO Builder XML
    from ddoengine import ddobuild_import
    check_counts(raw)
    fd, path = tempfile.mkstemp(suffix=".DDOBuild", prefix="svc-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        try:
            return _without_temp_name(ddobuild_import.load(path), os.path.splitext(os.path.basename(path))[0])
        except ServiceError:
            raise
        except Exception as exc:  # noqa: BLE001 - ET.ParseError, ValueError of the engine importer, missing tags
            raise ServiceError("input_rejected", f"not a readable DDO Builder file ({type(exc).__name__}: {str(exc).replace(path, '<file>')[:160]})",
                               "export the character again from DDO Builder (.DDOBuild)") from None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)


def _without_temp_name(build, stem: str):
    """A file whose life has no name is called "<race> (<file stem>)" by the engine importer, and the stem here is our private temporary file.
    Name it by its race and classes instead ("Aasimar Monk 20"); a name the player wrote is never touched. Nothing else changes."""
    if str(build.name or "").endswith(f" ({stem})"):
        classes = sorted((dict(build.class_levels or {})).items(), key=lambda kv: (-kv[1], kv[0]))
        text = " / ".join(f"{c} {n}" for c, n in classes if n)
        build.name = " ".join(x for x in (build.race, text) if x) or "Unnamed build"
    return build


def _load_buildtxt(raw: bytes):
    """build.txt bytes (already checked by :func:`check_bytes`) -> Build, read the way the generator re-reads its own export."""
    from ddoengine import export
    try:
        # the trailing newline is load-bearing: load_exported reads a one-line text under 400 characters as a FILE PATH, so without it an
        # uploaded "/etc/hostname" would read a file of the server
        build = export.load_exported(raw.decode("utf-8-sig").rstrip("\n") + "\n")
        if not any(c and c != "Unknown" for c in (build.classes_by_level or [])):
            raise ValueError("no Classes line")
        return build
    except Exception as exc:  # noqa: BLE001 - a text file that is not a build.txt
        raise ServiceError("input_rejected", f"not a readable build file ({type(exc).__name__}: {str(exc)[:160]})",
                           "pass a .DDOBuild from DDO Builder or a build.txt written by ddoengine.generate") from None
