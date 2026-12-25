"""Handlers that need the store, limits and passes (03-api.md 5.1): ``POST /v1/pass``, ``POST /v1/share``, ``GET|DELETE /v1/results/<id>``,
``POST /v1/links``, ``GET|DELETE /v1/links/<id>``, ``POST /v1/compare``. ``install(app)`` returns the handler slots for :class:`gateway.server.App`. Stdlib only, no engine import.
"""
from __future__ import annotations

import json
import re
import time

import sqlite3

from . import answers as answers_mod
from . import limits as limits_mod
from . import passes, share_filter, store as store_mod
from . import validation as val
from .jobs import Busy

HANDLE_RE = re.compile(r"^[a-z2-7]{26}$")
SHARE_RE = re.compile(r"^[a-z2-7]{12}$")
LINK_RE = re.compile(r"^[a-z2-7]{10}$")
# short links: every refusal keeps a code of the catalogue; these are its sentences
LINKS_CLOSED = ("Short links are closed for now.", "Copy the long link instead: it holds the same build.")
LINKS_FULL = ("No more short links can be stored right now.", "Copy the long link instead: it holds the same build.")
LINK_RATE = {"link": ("hour", "You have made too many short links this hour.", "Try again in {n} seconds, or copy the long link."),
             "link_day": ("day", "You have made too many short links today.", "Try again tomorrow, or copy the long link.")}
LINK_GONE = ("This short link has expired.", "Ask the person who sent it for a new one.")
LINK_FORBIDDEN = ("Wrong delete code.", "Use the delete code you received when you made the link.")
EXPIRES_POLICY = "90d_since_last_view"
RESULTS_CACHE = {"Cache-Control": "public, max-age=300"}     # D8: a deleted share leaves the edge within 5 minutes


def install(app) -> dict:
    from .server import Reply

    def h_pass(ctx):
        data = val.parse_json_object(ctx.body, ("token",), ("token",))
        token = data["token"]
        if not isinstance(token, str) or not token or len(token) > passes.TOKEN_MAX:
            raise val.ApiError("bad_request", "The verification token is not valid.", "Complete the check again and send its token.")
        app.rate("pass", ctx, app.cfg.limits["pass_per_hour"])
        verdict = app.verifier.verify(token)
        if verdict == passes.Verdict.FAIL:
            raise val.ApiError("pass_required", "The verification check failed.", "Complete the check again and retry.")
        degraded = verdict != passes.Verdict.OK              # siteverify unreachable: a stricter quota, not a refusal (D13)
        value, expires = app.signer.issue(app.caller_ip(ctx), degraded)
        app.count("pass_degraded" if degraded else "pass_issued")
        app.stats.event("pass_degraded" if degraded else "pass_issued")
        return Reply(200, {"pass": value, "expires": expires, "degraded": degraded})

    def resolve_handle(handle_id: str, rel, old_release: str = "release_mismatch"):
        """-> ``(cache key, report dict)``; 404 unknown, 410 expired, 409 from another release."""
        h = app.store.handle_get(handle_id)
        if h is None:
            raise val.ApiError("not_found")
        if time.time() - h["created"] > store_mod.HANDLE_TTL_S:
            raise val.ApiError("gone")
        row = app.store.cache_get(h["key"])
        if row is None or row["kind"] != "report":
            raise val.ApiError("gone")
        if row["release_id"] != rel.release_id:
            raise val.ApiError(old_release)
        return h["key"], row["payload"], h

    def h_share(ctx):
        data = val.parse_json_object(ctx.body, ("id",), ("id",))
        handle_id = val.check_id(data["id"], "id")
        if not HANDLE_RE.fullmatch(handle_id):
            raise val.ApiError("not_found")
        app.rate("share", ctx, app.cfg.limits["share_per_hour"])
        rel = app.current_release()
        h = app.store.handle_get(handle_id)
        if h is None:
            raise val.ApiError("not_found")
        if time.time() - h["created"] > store_mod.HANDLE_TTL_S:   # a handle past its 24 h TTL is gone, even when it already has a share
            raise val.ApiError("gone")
        if h["share_id"]:                                     # one share per handle: same id, the token was shown once
            return Reply(200, _share_body(h["share_id"], None))
        _key, report, _h = resolve_handle(handle_id, rel, old_release="gone")
        if app.store.result_count() >= app.cfg.limits["results_rows"]:
            app.count("busy")
            raise val.ApiError("busy", retry_after=60)
        made = app.store.share_create(handle_id, share_filter.strip_for_store(report), rel.release_id, app.versions_of(report, rel.release_id))
        if made is None:                                      # lost a race with a concurrent call for the same handle
            h = app.store.handle_get(handle_id)
            return Reply(200, _share_body(h["share_id"], None))
        app.count("share_created")
        return Reply(200, _share_body(made[0], made[1]))

    def _share_body(share_id, token):
        return {"share_id": share_id, "url_path": "/r/" + share_id, "delete_token": token, "expires_policy": EXPIRES_POLICY}

    def h_results_get(ctx):
        share_id = ctx.params[0]
        if not SHARE_RE.fullmatch(share_id):
            raise val.ApiError("not_found")
        row = app.store.share_get(share_id)
        if row is None:
            if app.store.tombstone(share_id) is not None:
                raise val.ApiError("gone")
            raise val.ApiError("not_found")
        versions = {"release_id": row["release_id"], "engine_version": row["engine_version"], "data_version": _maybe_json(row["data_version"]),
                    "schema_version": row["schema_version"]}
        return Reply(200, {"share_id": share_id, "report": share_filter.public_view(row["report"], app.allowlist), "versions": versions,
                           "created": row["created"]}, dict(RESULTS_CACHE))

    def h_results_delete(ctx):
        share_id = ctx.params[0]
        token = ctx.headers.get("X-Delete-Token")
        if not SHARE_RE.fullmatch(share_id):
            raise val.ApiError("not_found")
        if not token or len(token) > 128:
            raise val.ApiError("forbidden")
        outcome = app.store.share_delete(share_id, token)
        if outcome == "missing":
            raise val.ApiError("not_found")
        if outcome == "forbidden":
            raise val.ApiError("forbidden")
        app.count("share_deleted")
        return Reply(204)

    def h_links(ctx):
        lim = app.cfg.limits
        app.require_pass(ctx)
        packed = val.parse_link(ctx.body)
        if "links_closed" in app.flags.active():
            raise val.ApiError("busy", *LINKS_CLOSED, retry_after=600)
        tag = app.caller_tag(ctx)
        refused = app.limiter.hit_all(tag, [("link", lim["links_per_hour"], limits_mod.HOUR_S), ("link_day", lim["links_per_day"], limits_mod.DAY_S)])
        if refused is not None:
            app.count("rate_limited:" + refused[0])
            reason, message, fix = LINK_RATE[refused[0]]
            raise val.ApiError("rate_limited", message, fix, reason=reason, retry_after=refused[1])
        val.check_packed(packed)                             # every attempt is charged: unpacking is the only work done for it
        if app.store.link_count() >= lim["links_rows"]:
            app.limiter.refund(tag, ("link", "link_day"))
            app.count("busy")
            raise val.ApiError("busy", *LINKS_FULL, retry_after=3600)
        link_id, token = app.store.link_create(packed)
        app.count("link_created")
        return Reply(201, {"id": link_id, "delete_token": token})

    def h_link_get(ctx):
        link_id = ctx.params[0]
        if not LINK_RE.fullmatch(link_id):
            raise val.ApiError("not_found")
        packed = app.store.link_get(link_id)
        if packed is None:
            if app.store.tombstone(link_id) is not None:
                raise val.ApiError("gone", *LINK_GONE)
            raise val.ApiError("not_found")
        return Reply(200, {"w": packed}, dict(RESULTS_CACHE))

    def h_link_delete(ctx):
        link_id = ctx.params[0]
        token = ctx.headers.get("X-Delete-Token")
        if not LINK_RE.fullmatch(link_id):
            raise val.ApiError("not_found")
        if not token or len(token) > 128:
            raise val.ApiError("forbidden", *LINK_FORBIDDEN)
        outcome = app.store.link_delete(link_id, token)
        if outcome == "missing":
            raise val.ApiError("not_found")
        if outcome == "forbidden":
            raise val.ApiError("forbidden", *LINK_FORBIDDEN)
        app.count("link_deleted")
        return Reply(204)

    def resolve_any(value: str, rel):
        """Handle id (26 chars) or share id (12 chars) -> ``(cache key, report dict)`` of the CURRENT release."""
        if HANDLE_RE.fullmatch(value):
            key, report, _h = resolve_handle(value, rel)
            return key, report
        if not SHARE_RE.fullmatch(value):
            raise val.ApiError("not_found")
        row = app.store.share_get(value)
        if row is None:
            raise val.ApiError("gone" if app.store.tombstone(value) is not None else "not_found")
        if row["release_id"] != rel.release_id:
            raise val.ApiError("release_mismatch")
        key = store_mod.share_cache_key(value, rel.release_id)
        if app.store.cache_get(key, rel.release_id) is None:     # the stored copy becomes a cache row on demand (5.7)
            app.store.cache_put(key, "report", rel.release_id, row["report"])
        return key, row["report"]

    def h_compare(ctx):
        data = val.parse_json_object(ctx.body, ("a", "b"), ("a", "b"))
        id_a, id_b = val.check_id(data["a"], "a"), val.check_id(data["b"], "b")
        app.require_pass(ctx)
        tag = app.caller_tag(ctx)
        app.rate("compare", ctx, app.cfg.limits["compare_per_hour"])
        rel = app.current_release()
        key_a, rep_a = resolve_any(id_a, rel)
        key_b, rep_b = resolve_any(id_b, rel)
        key = store_mod.compare_key(key_a, key_b, rel.release_id)
        app.count("compare_total")
        hit = app.store.cache_get(key, rel.release_id, ttl=store_mod.COMPARE_TTL_S)
        if hit is not None and hit["kind"] == "comparison":
            return Reply(200, {"comparison": hit["payload"], "versions": app.versions_of(hit["payload"], rel.release_id)}, extra={"cache": "hit"})
        app.cache_only_gate()
        body = json.dumps({"a": rep_a, "b": rep_b}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        try:
            job = app.jobs.submit("compare", body, release_id=rel.release_id, key=key, tag=tag, gate=app.cpu_gate)
        except Busy as exc:
            app.count("busy")
            raise val.ApiError("busy", reason="queue", retry_after=exc.retry_after) from None
        return app.wait_reply(job, ctx)

    def _answers_fault(exc: BaseException) -> "val.ApiError":
        """A fault of answers.db (disk full, locked, unreadable): logged by class only, the connection is dropped, the shares are not touched."""
        app.answers.drop_connection()
        app.answers.fault_at = time.monotonic()
        app.count("answers_db_error")
        app.log(event="answers_db_error", level="error", error=exc.__class__.__name__)
        if isinstance(exc, sqlite3.OperationalError) and "full" in str(exc).lower():
            return val.ApiError("busy", "The answers file is full.", "Try again later.", retry_after=3600)
        return val.ApiError("internal_error")

    def h_answers_post(ctx):
        lim = app.cfg.limits
        pass_ = app.require_pass(ctx)
        book = app.questions.get()
        if book is None or not app.cfg.answers_key:                        # closed between the gate and here (a reload): the same answer as the gate
            raise val.ApiError("answers_closed")
        app.rate("answers", ctx, lim["answers_per_hour_degraded" if pass_.degraded else "answers_per_hour"])      # every attempt is charged, valid or not
        try:
            row = answers_mod.validate(answers_mod.parse_body(ctx.body), book)
        except val.ApiError:
            app.count("answers_rejected")
            raise
        ctx.body = b""
        tag = answers_mod.visitor_tag(app.cfg.answers_key, app.caller_ip(ctx))
        code = store_mod.new_delete_token()
        try:
            out = app.answers.add(row, tag=tag, data_version=_data_text(app.current_release().data_version), delete_hash=answers_mod.code_hash(code))
        except (sqlite3.Error, OSError) as exc:
            raise _answers_fault(exc) from None
        if out[0] == "daily":
            app.count("answers_daily_cap")
            midnight = (int(time.time() // 86400) + 1) * 86400
            raise val.ApiError("busy", "Today's answers limit is reached.", "Try again tomorrow.", retry_after=max(60, midnight - int(time.time())))
        if out[0] == "reports":
            app.count("answers_reports_cap")
            midnight = (int(time.time() // 86400) + 1) * 86400
            raise val.ApiError("busy", "Today's reports limit is reached.", "Try again tomorrow.", retry_after=max(60, midnight - int(time.time())))
        if out[0] == "network":
            app.count("answers_network_cap")
            midnight = (int(time.time() // 86400) + 1) * 86400
            raise val.ApiError("rate_limited", retry_after=max(60, midnight - int(time.time())))
        if out[0] in ("rows", "size"):
            app.count("answers_full")
            raise val.ApiError("busy", "The answers file is full.", "Try again later.", retry_after=3600)
        app.count("answers_stored")
        return Reply(201, {"id": out[1], "delete_code": code, "replaced": out[2]})

    def h_answers_delete(ctx):
        answer_id = ctx.params[0]
        if not answers_mod.ID_RE.fullmatch(answer_id):
            raise val.ApiError("not_found")
        app.rate("answers_delete", ctx, app.cfg.limits["answers_delete_per_hour"])
        token = ctx.headers.get("X-Delete-Token")
        if not token or len(token) > 128:
            raise val.ApiError("forbidden")
        try:
            outcome = app.answers.delete(answer_id, token) if app.answers.exists() else "missing"
        except (sqlite3.Error, OSError) as exc:
            raise _answers_fault(exc) from None
        if outcome == "missing":
            raise val.ApiError("not_found")
        if outcome == "forbidden":
            raise val.ApiError("forbidden")
        app.count("answers_deleted")
        return Reply(204)

    return {"answers_post": h_answers_post, "answers_delete": h_answers_delete, "pass_": h_pass, "share": h_share, "results_get": h_results_get, "results_delete": h_results_delete, "compare": h_compare,
            "links": h_links, "link_get": h_link_get, "link_delete": h_link_delete}


def _data_text(value) -> str:
    """The game data version of the release as text (the ddobuilder sha when the version is an object)."""
    if isinstance(value, dict) and isinstance(value.get("ddobuilder_sha"), str):
        return value["ddobuilder_sha"][:64]
    return store_mod.version_text(value)[:64]


def _maybe_json(text: str):
    if text[:1] in ("{", "["):
        try:
            return json.loads(text)
        except ValueError:
            pass
    return text
