"""Error table of the API: code -> HTTP status, default message and fix, envelope builder (03-api.md 5.12, decision D12).

This module is the single source. ``gateway/api-errors.json`` is generated from it (``python3 -m gateway.errors --write``) and
``tests/api/test_errors.py`` compares the table with the spec and with ``service.errors.CODES``. Stdlib only, no engine import.

Envelope: ``{"error": {"code", "message", "fix", "request_id", "reason"?}}``. ``message`` never contains the ``Fix:`` line
(that text is the separate ``fix`` field). ``{n}`` in a text is replaced by the retry delay in seconds.
"""
from __future__ import annotations

import json
import os
import sys
from typing import NamedTuple, Optional


class Entry(NamedTuple):
    status: int
    message: Optional[str]        # None: the text comes from the engine (``ServiceError.public()``)
    fix: Optional[str]
    source: str                   # engine | gateway | worker | gateway/worker | gateway (flag) | gateway (mode)
    retry_after: Optional[int] = None   # fixed Retry-After seconds, when the spec fixes one


#: Engine codes first (their HTTP status here; their texts are the engine's), then gateway codes. Order = order of the spec table.
TABLE: dict = {
    "bad_request": Entry(400, None, None, "engine or gateway"),
    "incompatible_answers": Entry(400, None, None, "engine"),
    "input_rejected": Entry(422, None, None, "engine or gateway"),
    "unsupported_engine": Entry(422, None, None, "engine"),
    "data_error": Entry(500, "The engine data failed to load.", "Try again later; this has been logged.", "engine"),
    "payload_too_large": Entry(413, "The upload is larger than 4 MB.",
                               "Upload the .DDOBuild file itself, not an archive or a screenshot.", "gateway"),
    "pass_required": Entry(401, "A verification pass is required.", "Complete the check and retry.", "gateway"),
    "rate_limited": Entry(429, "Too many requests from your network.", "Wait {n} seconds and try again.", "gateway"),
    "busy": Entry(503, "The service is busy.", "Try again in {n} seconds.", "gateway"),
    "job_timeout": Entry(504, "The calculation took too long and was stopped.",
                         "Try again; if it repeats, report the request id.", "worker/gateway"),
    "release_mismatch": Entry(409, "One of these results was computed with an older version.",
                              "Upload the older build again (for a shared comparison, upload both builds).", "gateway"),
    "release_changed": Entry(503, None, None, "worker"),
    "forbidden": Entry(403, "Wrong delete token.", "Use the delete link you received when you shared.", "gateway"),
    "not_found": Entry(404, "Not found.", "Check the link.", "gateway"),
    "gone": Entry(410, "This result has expired.", "Upload the build again.", "gateway"),
    "method_not_allowed": Entry(405, "Method not allowed.", "Check the method in the API reference.", "gateway"),
    "read_only": Entry(503, "Calculations are paused for maintenance. Saved reports and shared links still work.",
                       "Try again later; you can still open shared links.", "gateway (flag)", retry_after=600),
    "stopped": Entry(503, "This service is stopped.", "Check the project page for news.", "gateway (kill flag)"),
    "unmaintained": Entry(503, "This tool is no longer being updated and no longer analyses new builds. Existing shared results stay available.",
                          "Open a shared link, or see the project page.", "gateway (HEARTHGAUGE_MODE)"),
    "internal_error": Entry(500, "Unexpected failure.", "Try again; report the request id if it repeats.", "gateway/worker"),
    "link_not_supported": Entry(422, "This service reads a .DDOBuild file exported from DDO Builder, not a link.",
                                "Open the build in DDO Builder, choose File, then Save, and upload the .DDOBuild file itself.", "gateway"),
    "answers_closed": Entry(503, "Answers are closed for now.", "Try again later; nothing was stored.", "gateway (flag)", retry_after=600),
}
#: Codes added after the v1 spec table (Release 0). They come last and are not in ``03-api.md`` 5.12; ``contracts/errors.md`` describes them.
RELEASE0_CODES = ("link_not_supported", "answers_closed")

#: ``busy`` carries an optional machine field ``reason``; these are its values and their texts (5.12).
BUSY_REASONS = {
    "queue": ("The service is busy.", "Try again in {n} seconds."),
    "daily_cap": ("Today's free capacity is used up, results already computed still work.",
                  "Try again tomorrow, or open a shared link."),
    "daily_cap_leveling": ("Today's capacity for the level-by-level view is used up. The rest of the analysis still works.",
                           "Try the level-by-level view again tomorrow."),
}
#: ``rate_limited`` carries an optional machine field ``reason`` (which limit); these are its values and their texts. Without a reason the table text applies.
RATE_REASONS = {
    "hour": ("You have used all your analyses for this hour.", "Try again in {n} seconds."),
    "day": ("You have used all your analyses for today.", "Try again in {n} seconds, or tomorrow."),
    "leveling_hour": ("You have asked for the level-by-level view too often this hour. Your other results are not affected.",
                      "Ask for it again in {n} seconds."),
    "leveling_day": ("You have used all your level-by-level views for today. Your other results are not affected.",
                     "Ask for it again in {n} seconds, or tomorrow."),
    "inflight": ("Your earlier analyses are still running.", "Wait for them to finish, then try again in {n} seconds."),
}
#: Statuses other than the table default that the spec names (415 for a wrong content type).
STATUS_OVERRIDES = {("bad_request", "content_type"): 415}

INTERNAL_ONLY = ("release_changed",)      # never sent to a client as such: it surfaces as 503 busy with Retry-After and the client retries (the gateway keeps no copy of the upload, so it does not resubmit)


def engine_codes() -> tuple:
    """``service.errors.CODES`` (the closed set the engine raises). Imported lazily: ``service.errors`` does not import the engine."""
    from service.errors import CODES
    return tuple(CODES)


def check_engine_codes() -> None:
    """Fail loudly when the engine raises a code that the table does not map (a new code needs a status here)."""
    missing = [c for c in engine_codes() if c not in TABLE]
    if missing:
        raise RuntimeError(f"engine codes without an HTTP status: {missing}\nFix: add them to gateway/errors.py TABLE and to 03-api.md 5.12.")


def status_for(code: str, kind: Optional[str] = None) -> int:
    if (code, kind) in STATUS_OVERRIDES:
        return STATUS_OVERRIDES[(code, kind)]
    entry = TABLE.get(code)
    return entry.status if entry else 500


def _fill(text: Optional[str], n: Optional[int]) -> Optional[str]:
    if text is None or n is None:
        return text
    return text.replace("{n}", str(int(n)))


def envelope(code: str, request_id: str, *, message: Optional[str] = None, fix: Optional[str] = None,
             reason: Optional[str] = None, retry_after: Optional[int] = None, kind: Optional[str] = None):
    """-> ``(status, body, headers)``. An unknown code is turned into ``internal_error`` (never leaks a made-up code).

    ``message``/``fix`` override the table text (engine errors, option errors); a ``{n}`` is replaced by ``retry_after``.
    ``reason`` is only kept for ``busy`` (one of :data:`BUSY_REASONS`) and ``rate_limited`` (one of :data:`RATE_REASONS`).
    """
    if code not in TABLE:
        code, message, fix = "internal_error", None, None
    if code in INTERNAL_ONLY:            # release_changed surfaces as busy at once (no gateway-side retry); Retry-After tells the client to resend
        code, message, fix = "busy", None, None
    entry = TABLE[code]
    if code == "busy" and reason in BUSY_REASONS:
        message, fix = message or BUSY_REASONS[reason][0], fix or BUSY_REASONS[reason][1]
    elif code == "rate_limited" and reason in RATE_REASONS:
        message, fix = message or RATE_REASONS[reason][0], fix or RATE_REASONS[reason][1]
    elif code == "link_not_supported":
        reason = "link"
    else:
        reason = None
    text = message if message is not None else entry.message
    fx = fix if fix is not None else entry.fix
    if text is None:
        text, fx = TABLE["internal_error"].message, TABLE["internal_error"].fix
    ra = retry_after if retry_after is not None else entry.retry_after
    body = {"error": {"code": code, "message": _fill(text, ra), "fix": _fill(fx, ra), "request_id": request_id}}
    if reason:
        body["error"]["reason"] = reason
    headers = {}
    if ra is not None and code in ("rate_limited", "busy", "read_only", "answers_closed"):
        headers["Retry-After"] = str(int(ra))
    return status_for(code, kind), body, headers


def export() -> dict:
    """The table as JSON for FRONTEND and ``docs/api.md`` (``gateway/api-errors.json``)."""
    out = {"version": 1, "source": "gateway/errors.py (03-api.md 5.12)", "codes": {}, "busy_reasons": {}, "rate_limited_reasons": {}}
    for code, e in TABLE.items():
        item = {"status": e.status, "source": e.source, "message": e.message, "fix": e.fix}
        if e.retry_after is not None:
            item["retry_after"] = e.retry_after
        if code in INTERNAL_ONLY:
            item["internal"] = True
        out["codes"][code] = item
    for reason, (m, f) in BUSY_REASONS.items():
        out["busy_reasons"][reason] = {"message": m, "fix": f}
    for reason, (m, f) in RATE_REASONS.items():
        out["rate_limited_reasons"][reason] = {"message": m, "fix": f}
    return out


def render_json() -> str:
    return json.dumps(export(), indent=2, ensure_ascii=False, sort_keys=False) + "\n"


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--write"]:
        path = argv[1] if len(argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "api-errors.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(render_json())
        print(f"wrote {path}")
        return 0
    sys.stdout.write(render_json())
    return 0


if __name__ == "__main__":
    sys.exit(main())
