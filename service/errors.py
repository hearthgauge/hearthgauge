"""Errors of the service facade. Every message ends with a ``Fix:`` line, as the repository's tools do."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
import contextlib

#: The closed set of codes the engine raises. The gateway maps each to an HTTP status (src#maint-release-v1-plan-03-api 5.12).
CODES = ("bad_request", "incompatible_answers", "input_rejected", "unsupported_engine", "data_error")

# A path segment; directory segments may hold single spaces between words ("Documents and Settings", "John Doe").
_SEG = r"[\w.\-~@+]+(?: [\w.\-~@+]+)*"
# POSIX absolute paths with at least two segments, and Windows drive paths. URLs (preceded by ":" or "/") and relative names are kept.
_PATH = re.compile(r"(?<![\w:/.])(?:[A-Za-z]:[\\/](?:" + _SEG + r"[\\/])*[^\s'\"),;\\/]*|/(?:" + _SEG + r"/)+[\w.\-~@+]*)")


def _known_roots() -> list:
    """Local directories that must never reach a client, whatever the characters in them (longest first)."""
    roots = {str(Path(__file__).resolve().parent.parent), str(Path.home()), tempfile.gettempdir()}
    with contextlib.suppress(OSError):
        roots.add(os.getcwd())
    out = set()
    for r in roots:
        r = r.rstrip("\\/")
        if len(r) > 3:
            out.update({r, r.replace("\\", "/"), r.replace("/", "\\")})
    return sorted(out, key=len, reverse=True)


def scrub_paths(text: str) -> str:
    """Replace absolute filesystem paths in ``text`` with ``<path>`` (URLs and relative names such as ``data/app/x.json`` are kept).

    Known local roots (repository, home, temp dir, working dir) are replaced first, so a space in them cannot leak a tail."""
    text = str(text)
    for r in _known_roots():
        text = text.replace(r, "<path>")
    return _PATH.sub("<path>", text)


#: Rejection messages that quote engine exception text derived from the uploaded file; ``public()`` keeps only the constant part.
_INPUT_DERIVED = re.compile(r"^(not a readable DDO Builder file)\s*\(.*\)\s*$", re.S)


class ServiceError(ValueError):
    """Raised for a rejected input or an invalid request. ``code`` is stable and is one of :data:`CODES`:

    * ``bad_request``: an option or argument is not valid (unknown scenario, engine or role, wrong type).
    * ``incompatible_answers``: questionnaire answers contradict each other.
    * ``input_rejected``: the uploaded file is not a valid, safe DDO Builder build.
    * ``unsupported_engine``: the build or engine is outside what the engine can compute.
    * ``data_error``: the engine's own data failed to load (server-side fault, not the caller's).

    ``str(e)`` is ``"<message>\\nFix: <fix>"`` (unchanged for existing callers); :meth:`public` gives the same content as a dict
    that is safe to return to a client: ``message`` has no ``Fix:`` line and no filesystem path.
    """

    def __init__(self, code: str, message: str, fix: str):
        if code not in CODES:
            raise ValueError(f"unknown ServiceError code {code!r}; use one of {CODES}")
        super().__init__(f"{message}\nFix: {fix}")
        self.code = code
        self.message = message
        self.fix = fix

    def public(self) -> dict:
        """``{"code", "message", "fix"}``, JSON-ready, with absolute filesystem paths replaced by ``<path>``."""
        message = self.message
        if self.code == "input_rejected":       # never forward exception text derived from the uploaded file
            message = _INPUT_DERIVED.sub(r"\1", message)
        return {"code": self.code, "message": scrub_paths(message), "fix": scrub_paths(self.fix)}
