"""Where a ranking or a scan of the slots that stopped at its budget goes on from (``request['cursor']``).

The cursor is all the state there is: the server keeps nothing for it, so any worker can go on. It is opaque to the page. A client
can only forge the order in which its own candidates are worked out; every figure of a row is computed from the game data."""
from __future__ import annotations

import base64
import hashlib
import json
import zlib

from ..errors import ServiceError

#: longest cursor accepted (characters) and longest document it may inflate to (bytes)
TEXT_MAX, BYTES_MAX = 40_000, 400_000


def stale() -> ServiceError:
    return ServiceError("bad_request", "This list can no longer be continued: the build, its gear or the site's data changed.",
                        "Run it again from the start.")


def key(raw: bytes | None, request: dict, *parts) -> str:
    """What the cursor belongs to: the file, the request without the cursor, the engine version and ``parts``."""
    from ddoengine import score
    asked = {k: v for k, v in request.items() if k != "cursor"}
    text = json.dumps([asked, hashlib.sha256(raw or b"").hexdigest(), score.engine_version(), list(parts)], sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def pack(doc: dict) -> str:
    """``doc`` as the opaque text of an answer."""
    data = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(zlib.compress(data, 6)).decode("ascii")


def unpack(text, expected: str) -> dict | None:
    """The document of the request's cursor, None without one; raises ``bad_request`` when it is not the one of ``expected``."""
    if text is None:
        return None
    if not isinstance(text, str) or len(text) > TEXT_MAX:
        raise stale()
    try:
        inflate = zlib.decompressobj()
        data = inflate.decompress(base64.urlsafe_b64decode(text.encode("ascii")), BYTES_MAX)
        if inflate.unconsumed_tail or not inflate.eof:
            raise ValueError("too long")
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, zlib.error, UnicodeError, RecursionError):
        raise stale() from None
    if not isinstance(doc, dict) or doc.get("k") != expected:
        raise stale()
    return doc
