"""Request validation helpers of the gateway (03-api.md 5.4). Pure functions, stdlib only, no engine import.

Everything here is cheap and content-free: no XML parsing, no decompression. The importer in the worker sandbox stays the authority.
"""
from __future__ import annotations

import json
import re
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
        raise ApiError("input_rejected", "This file is not a DDO Builder file.", "Upload the .DDOBuild file that DDO Builder wrote, unchanged.")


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
