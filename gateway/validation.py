"""Request validation helpers of the gateway (03-api.md 5.4). Pure functions, stdlib only, no engine import.

Everything here is cheap and content-free: no XML parsing, no decompression. The importer in the worker sandbox stays the authority.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from typing import Optional

ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
OPTION_KEYS = ("scenario", "engine", "role", "leveling")
OPTION_DEFAULTS = {"scenario": "P_reaper", "engine": None, "role": None, "leveling": None}
LEVELING_VALUES = ["on"]      # the only value: "on" asks for the leveling block, anything else (or no option) leaves it out
OPTIONS_MAX_BYTES = 512
CONTENT_TYPES = ("application/octet-stream", "text/xml", "application/xml")


class ApiError(Exception):
    """An error with a catalogue ``code`` (``gateway/errors.py``). ``message``/``fix`` override the table text; both are content-free."""

    def __init__(self, code: str, message: Optional[str] = None, fix: Optional[str] = None, *, reason: Optional[str] = None,
                 retry_after: Optional[int] = None, kind: Optional[str] = None, close: bool = False):
        super().__init__(code)
        self.code, self.message, self.fix, self.reason = code, message, fix, reason
        self.retry_after, self.kind, self.close = retry_after, kind, close


def check_content_type(value: Optional[str]) -> None:
    ct = (value or "").split(";", 1)[0].strip().lower()
    if ct not in CONTENT_TYPES:
        raise ApiError("bad_request", "This content type is not accepted.", "Send the file as application/octet-stream.", kind="content_type")


LINK_PREFIXES = (b"http://", b"https://", b"www.")
LINK_LOOKAHEAD = 64          # only the first bytes are inspected: an XML build starts with "<" and is never caught


def check_not_link(raw: bytes) -> None:
    """A body that is a link (``http://``, ``https://``, ``www.``) answers ``link_not_supported`` (contracts/errors.md).

    One UTF-8 BOM and leading ASCII whitespace are skipped. The link is never fetched, never logged and never echoed.
    """
    head = raw[:LINK_LOOKAHEAD + 8]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    head = head.lstrip(b" \t\r\n")[:LINK_LOOKAHEAD].lower()
    if head.startswith(LINK_PREFIXES):
        raise ApiError("link_not_supported", reason="link")


def check_is_xml(raw: bytes) -> None:
    """The site takes DDO Builder files only: a body whose first character (after one BOM and white space) is not ``<`` is refused here.

    The importer would also read a ``build.txt`` (the text a generator writes); the public site does not need that path, so it stays closed.
    """
    head = raw[:64]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    if not head.lstrip(b" \t\r\n\x0b\x0c")[:1] == b"<":
        raise ApiError("input_rejected", "This file is not a DDO Builder file.", "In DDO Builder choose File, then Save, and use that .DDOBuild file here.")


def check_upload(raw: bytes) -> None:
    """Link check first, then cheap checks with the importer's own wording: empty, size cap, NUL, UTF-16 BOM, not UTF-8, DTD/entity declarations (4 MB), then XML only."""
    from service.errors import ServiceError
    from service.importer import check_bytes
    check_not_link(raw)
    try:
        check_bytes(raw)
    except ServiceError as exc:
        pub = exc.public()
        raise ApiError(pub["code"], pub["message"], pub["fix"]) from None
    check_is_xml(raw)


def parse_json_object(raw: bytes, allowed: tuple, required: tuple = ()) -> dict:
    """UTF-8 JSON body that must be an object with only ``allowed`` keys (unknown keys: ``bad_request``)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):      # RecursionError: 60,000 nested brackets fit in 64 KB
        raise ApiError("bad_request", "The request body is not valid JSON.", "Send a UTF-8 JSON object.") from None
    if not isinstance(data, dict):
        raise ApiError("bad_request", "The request body must be a JSON object.", "Send a UTF-8 JSON object.")
    unknown = [k for k in data if k not in allowed]
    if unknown:
        raise ApiError("bad_request", "The request body has an unknown field.", "Remove fields that the API reference does not list.")
    for k in required:
        if k not in data:
            raise ApiError("bad_request", f"The field {k!r} is required.", "Add the missing field.")
    return data


def check_id(value, what: str = "id") -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ApiError("bad_request", f"The {what} is not valid.", "Use the id exactly as the API returned it.")
    return value


def parse_options(raw: Optional[str], enums: dict) -> dict:
    """``X-Options`` -> canonical options: only ``scenario``, ``engine``, ``role``, ``leveling``; defaults removed; values checked against ``enums``
    (``{"scenario": [...], "engine": [...], "role": [...]}``, an empty list means "not checked here")."""
    if raw is None or raw.strip() == "":
        return {}
    if len(raw.encode("utf-8", "replace")) > OPTIONS_MAX_BYTES:
        raise ApiError("bad_request", "The options header is too long.", "Remove the option.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ApiError("bad_request", "The options header is not valid JSON.", "Send a JSON object or remove the header.") from None
    if not isinstance(data, dict):
        raise ApiError("bad_request", "The options header must be a JSON object.", "Send a JSON object or remove the header.")
    out = {}
    for k, v in data.items():
        if k not in OPTION_KEYS:
            raise ApiError("bad_request", "Option not available in this version.", "Remove the option.")
        if v is not None and not isinstance(v, str):
            raise ApiError("bad_request", f"The option {k!r} must be a string.", "Use one of the values listed by /v1/meta.")
        if v is not None and enums.get(k) and v not in enums[k]:
            raise ApiError("bad_request", f"The option {k!r} has an unknown value.", "Use one of the values listed by /v1/meta.")
        if v is not None and v != OPTION_DEFAULTS[k]:      # an explicit null means "no choice": same key as no option
            out[k] = v
    return dict(sorted(out.items()))


def canonical_options(options: dict) -> str:
    return json.dumps(dict(sorted(options.items())), separators=(",", ":"))


def analysis_id(body: bytes, options: dict) -> str:
    """Identity of one analysis for the follow-up rule of the limits: the upload bytes and the options WITHOUT ``leveling``.

    The first request of a visitor and its leveling follow-up give the same id, so the follow-up is not charged a second time.
    """
    import hashlib
    rest = {k: v for k, v in options.items() if k != "leveling"}
    h = hashlib.sha256(b"analysis\0")
    h.update(hashlib.sha256(body).digest())
    h.update(canonical_options(rest).encode())
    return h.hexdigest()[:32]


# ------------------------------------------------------------------------------------------- POST /v1/bench (docs/bench.md)
BENCH_VIEWS = ("state", "rank", "slots", "fight", "survival", "export", "ddobuild")     # "ddobuild" answers with a file, not a document
BENCH_KINDS = ("file", "library", "example")
BENCH_WHAT = ("item", "augment", "filigree")
BENCH_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
#: the longest item name of the game data is 119 characters (2026-12-24)
BENCH_NAME_MAX = 200
BENCH_SHORT_MAX = 64
BENCH_SLOTS_MAX = 24
BENCH_AUGMENTS_MAX = 24
BENCH_FILIGREES_MAX = 24
BENCH_TOGGLES_MAX = 60          # the cap of service.bench.conditions
BENCH_TYPES_MAX = 64
BENCH_NAMES_MAX = 6000           # rank.only and rank.skip; the 64 KB of the request line is the tighter limit
BENCH_LEVEL_MAX = 60
BENCH_RANK_LIMIT_MAX = 50
BENCH_CURSOR_MAX = 40_000           # the cap of service.bench.cursor


def _refuse(what: str) -> "ApiError":
    """400 for one field of a bench request. ``what`` is a field path written here, never text taken from the request."""
    return ApiError("bad_request", f"The request line is not valid: {what}.", "Send the request as the API reference describes it.")


def _obj(value, what: str, keys: tuple, required: tuple = ()) -> dict:
    if not isinstance(value, dict):
        raise _refuse(f"{what} must be an object")
    if any(k not in keys for k in value):
        raise _refuse(f"{what} has an unknown key")
    for k in required:
        if k not in value:
            raise _refuse(f"{what}.{k} is missing")
    return value


def _list(value, what: str, limit: int) -> list:
    if not isinstance(value, list) or len(value) > limit:
        raise _refuse(f"{what} must be a list of at most {limit} entries")
    return value


def _text(value, what: str, limit: int = BENCH_NAME_MAX, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (not value and not empty):
        raise _refuse(f"{what} must be a text of at most {limit} characters")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value):
        raise _refuse(f"{what} has a control character")
    return value


def _number(value, what: str, lo: float, hi: float, whole: bool = False):
    if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)) or not lo <= value <= hi or (isinstance(value, float) and not math.isfinite(value)):
        raise _refuse(f"{what} must be a {'whole number' if whole else 'number'} from {lo} to {hi}")
    return value


def _bool(value, what: str) -> bool:
    if not isinstance(value, bool):
        raise _refuse(f"{what} must be true or false")
    return value


def _bench_gear(gear) -> None:
    _obj(gear, "gear", ("slots", "weapon_filigrees", "artifact_filigrees"), ("slots",))
    slots = gear["slots"]
    if not isinstance(slots, dict) or len(slots) > BENCH_SLOTS_MAX:
        raise _refuse(f"gear.slots must be an object of at most {BENCH_SLOTS_MAX} slots")
    for name, slot in slots.items():
        _text(name, "a slot name", BENCH_SHORT_MAX)
        if slot is None:                  # an emptied slot
            continue
        _obj(slot, "a gear slot", ("item", "augments"), ("item",))
        _text(slot["item"], "item", empty=True)
        for aug in _list(slot.get("augments", []), "augments", BENCH_AUGMENTS_MAX):
            if aug is None:
                continue
            _obj(aug, "an augment", ("name", "level", "socket"), ("name",))
            _text(aug["name"], "augment name", empty=True)
            if aug.get("level") is not None:
                _number(aug["level"], "augment level", 0, BENCH_LEVEL_MAX, whole=True)
            if aug.get("socket") is not None:
                _text(aug["socket"], "augment socket", BENCH_SHORT_MAX, empty=True)
    for key in ("weapon_filigrees", "artifact_filigrees"):
        for fil in _list(gear.get(key, []), key, BENCH_FILIGREES_MAX):
            if fil is None:
                continue
            _obj(fil, "a filigree", ("name", "rare"), ("name",))
            _text(fil["name"], "filigree name", empty=True)
            _bool(fil.get("rare", False), "filigree rare")


def _bench_conditions(cond) -> None:
    _obj(cond, "conditions", ("target", "skull", "fortification", "targets", "fight_s", "helpless", "toggles"))
    if cond.get("target") is not None:
        _text(cond["target"], "conditions.target", BENCH_SHORT_MAX)
    for key, lo, hi, whole in (("skull", 0, 40, True), ("fortification", 0, 1000, False), ("targets", 1, 100, True), ("fight_s", 1, 3600, False)):
        if cond.get(key) is not None:
            _number(cond[key], f"conditions.{key}", lo, hi, whole)
    if cond.get("helpless") is not None and not isinstance(cond["helpless"], bool):
        _number(cond["helpless"], "conditions.helpless", 0, 100)
    toggles = cond.get("toggles")
    if toggles is not None:
        if not isinstance(toggles, dict) or len(toggles) > BENCH_TOGGLES_MAX:
            raise _refuse(f"conditions.toggles must be an object of at most {BENCH_TOGGLES_MAX} entries")
        for name, on in toggles.items():
            _text(name, "a toggle name")
            _bool(on, "a toggle")


def _bench_rank(rank) -> None:
    _obj(rank, "rank", ("slot", "what", "index", "types", "min_level", "no_raid", "limit", "only", "skip", "bare"), ("slot", "what"))
    for key in ("only", "skip"):                # the names the page's filters keep or leave out
        if rank.get(key) is not None:
            for name in _list(rank[key], f"rank.{key}", BENCH_NAMES_MAX):
                _text(name, "a name")
    _text(rank["slot"], "rank.slot", BENCH_SHORT_MAX)
    if rank["what"] not in BENCH_WHAT:
        raise _refuse("rank.what must be item, augment or filigree")
    if rank.get("index") is not None:
        _number(rank["index"], "rank.index", 0, BENCH_FILIGREES_MAX, whole=True)
    if rank.get("types") is not None:
        for t in _list(rank["types"], "rank.types", BENCH_TYPES_MAX):
            _text(t, "a type", BENCH_SHORT_MAX)
    if rank.get("min_level") is not None:
        _number(rank["min_level"], "rank.min_level", 0, BENCH_LEVEL_MAX, whole=True)
    if rank.get("no_raid") is not None:
        _bool(rank["no_raid"], "rank.no_raid")
    if rank.get("bare") is not None:
        _bool(rank["bare"], "rank.bare")
    if rank.get("limit") is not None:
        _number(rank["limit"], "rank.limit", 1, BENCH_RANK_LIMIT_MAX, whole=True)


def _no_twice(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise _refuse("a key is given twice")
    return out


def parse_bench(body: bytes, line_max: int, file_max: int):
    """``<one JSON line>\\n<file bytes>`` -> ``(request dict, file bytes)``; every key, type, length and count of the line is checked.

    The names are matched against the game data by the worker; the file part is checked by :func:`check_upload` by the caller."""
    cut = body.find(b"\n")
    if cut < 0:
        raise ApiError("bad_request", "The request has no request line.", "Send one line of JSON, a line break, then the file (nothing for a library or example build).")
    if cut > line_max:
        raise ApiError("payload_too_large", "The request line is larger than 64 KB.", "Send a smaller request.")
    if len(body) - cut - 1 > file_max:
        raise ApiError("payload_too_large")
    try:
        data = json.loads(body[:cut].decode("utf-8"), object_pairs_hook=_no_twice)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _refuse("it is not UTF-8 JSON") from None
    _obj(data, "the request", ("v", "view", "build", "gear", "conditions", "rank", "engine", "cursor"), ("v", "view", "build"))
    if data.get("cursor") is not None:                       # where a rank or a scan that stopped goes on from
        _text(data["cursor"], "cursor", BENCH_CURSOR_MAX)
    if data.get("engine") is not None:                       # the fighting style picked from build.engine.choices
        _text(data["engine"], "engine", BENCH_SHORT_MAX)
    if type(data["v"]) is not int or data["v"] != 1:
        raise _refuse("v must be 1")
    if data["view"] not in BENCH_VIEWS:
        raise _refuse("view must be one of " + ", ".join(BENCH_VIEWS))
    build = _obj(data["build"], "build", ("kind", "id"), ("kind",))
    if build["kind"] not in BENCH_KINDS:
        raise _refuse("build.kind must be file, library or example")
    if build.get("id") is not None:
        if not isinstance(build["id"], str) or (build["id"] and not BENCH_ID_RE.fullmatch(build["id"])):
            raise _refuse("build.id is not an id")
    raw = body[cut + 1:]
    if data["view"] == "ddobuild" and build["kind"] != "file":
        raise _refuse("view ddobuild writes back an uploaded file: build.kind must be file")
    if build["kind"] == "file":
        if not raw:
            raise _refuse("a file build needs the file after the request line")
    else:
        if raw:
            raise _refuse("a library or example build takes no file")
        if not build.get("id"):
            raise _refuse("build.id is missing")
    if data.get("gear") is not None:
        _bench_gear(data["gear"])
    if data.get("conditions") is not None:
        _bench_conditions(data["conditions"])
    if data.get("rank") is not None:
        _bench_rank(data["rank"])
    elif data["view"] == "rank":
        raise _refuse("rank is missing")
    return data, raw
