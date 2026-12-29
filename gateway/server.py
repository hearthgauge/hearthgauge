"""HTTP server of the gateway (03-api.md 5.1, 5.4, 5.5, decisions D1, D5, D9, D12, D16): routing, body reader, headers, CORS, request id.

``ThreadingHTTPServer`` + stdlib only; never imports ``ddoengine``. Routes live in the single dict :data:`ROUTES`
(``tests/api/test_routes.py`` compares it with the table of 5.1). The core implements ``POST /v1/report``, ``GET /v1/jobs/<job>``,
``GET /v1/meta``, ``GET /healthz`` and the CORS preflight. The routes that need the store, limits, passes or flags
(``pass``, ``share``, ``compare``, ``results``, ``hit`` and the pass/limit checks) are :class:`App` handler slots filled by API-5/6/7/17;
until then each answers 500 ``internal_error`` "Not available in this build." (``hit`` answers 204 and counts nothing).
"""
from __future__ import annotations

import datetime
import hmac
import io
import base64
import json
import os
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional

from . import errors as err
from . import validation as val
from .config import Config, Release, load_release
from . import limits as limits_mod
from . import answers as answers_mod
from . import worlds as worlds_mod
from . import flags as flags_mod, freshness_meta, passes, share_filter, store as store_mod
from .hit import VisitorCounter
from .jobs import SERVICE_FAILURES, Busy, Job, JobTable
from .spool import Spool
import contextlib

#: The public route table: ``"METHOD template" -> (handler slot, body kind)``. Body kinds: ``raw`` (4 MB cap; ``bench`` adds its 64 KB request line), ``json`` (64 KB cap), ``answers`` (4 KB cap, JSON), ``none``.
ROUTES = {
    "POST /v1/report": ("report", "raw"),
    "GET /v1/jobs/<job>": ("job_get", "none"),
    "DELETE /v1/jobs/<job>": ("job_delete", "none"),
    "POST /v1/pass": ("pass_", "json"),
    "POST /v1/share": ("share", "json"),
    "GET /v1/results/<share_id>": ("results_get", "none"),
    "DELETE /v1/results/<share_id>": ("results_delete", "none"),
    "POST /v1/links": ("links", "json"),
    "GET /v1/links/<link_id>": ("link_get", "none"),
    "DELETE /v1/links/<link_id>": ("link_delete", "none"),
    "POST /v1/compare": ("compare", "json"),
    "POST /v1/bench": ("bench", "raw"),
    "GET /v1/meta": ("meta", "none"),
    "GET /v1/servers": ("servers", "none"),
    "POST /v1/hit": ("hit", "json"),
    "POST /v1/answers": ("answers_post", "answers"),
    "DELETE /v1/answers/<id>": ("answers_delete", "none"),
    "GET /healthz": ("healthz", "none"),
}
_PATTERNS = [(m.split(" ", 1)[0], re.compile(re.sub(r"<[a-z_]+>", "([^/]+)", m.split(" ", 1)[1])), m) for m in ROUTES]
ALLOWED_HEADERS = ("Content-Type", "X-Pass", "X-Options", "X-Delete-Token")
EXPOSE_HEADERS = "X-Request-Id, Retry-After, X-Release-Id, Content-Disposition"
JOB_ID_RE = re.compile(r"^j_[a-z2-7]{26}$")
POLL_AFTER_MS = 1000
SERVER_NAME = "gateway"
BENCH_INFLIGHT_WAIT_S = 1.0        # how long a workbench request waits for the visitor's previous one before it is refused
#: texts of the workbench refusals (the reason codes are those of the report limits)
BENCH_HOUR = ("You have made too many changes this hour.", "Try again in {n} seconds.")
BENCH_DAY = ("You have made too many changes today.", "Try again in {n} seconds, or tomorrow.")
RANK_HOUR = ("You have asked for too many rankings and slot scans this hour.", "Try again in {n} seconds.")
DOWNLOAD_HOUR = ("You have downloaded too many build files this hour.", "Try again in {n} seconds.")
BENCH_CPU = {"hour": ("The workbench has used your share of calculation for this hour.", "Try again in {n} seconds."),
             "day": ("The workbench has used your share of calculation for today.", "Try again in {n} seconds, or tomorrow.")}
BENCH_INFLIGHT = ("Your previous change is still being calculated.", "Try again in a second.")
RANK_CLOSED = ("Rankings of a slot are not available yet.", "Pick an item from the list and compare the figures.")
#: views that take seconds: one at a time per visitor and on the server, and one budget per visitor for all of them
SLOW_VIEWS = ("rank", "slots", "fill", "sets", "ddobuild")
SCAN_VIEWS = ("slots",)            # asked by the page itself after each change: served after the other slow views, with places of their own
#: the name of a downloaded build as the worker gives it; anything else is replaced
FILE_NAME_RE = re.compile(r"[A-Za-z0-9-]{1,60}\.DDOBuild")
FILE_NAME = "build-workbench.DDOBuild"
#: the engine side of views "rank", "slots", "fill" and "sets"; a release without this file refuses them
RANK_MODULE = ("service", "bench", "rank.py")


class Reply:
    __slots__ = ("status", "body", "headers", "close", "extra")

    def __init__(self, status: int, body=None, headers: Optional[dict] = None, close: bool = False, extra: Optional[dict] = None):
        self.status, self.body, self.headers, self.close = status, body, headers or {}, close
        self.extra = extra or {}                           # content-free fields for the request log line (cache state)


class Ctx:
    """What a handler sees: method, route params, headers, the already-read body and the request id. Never logged."""
    __slots__ = ("app", "method", "path", "params", "headers", "body", "request_id", "route", "slot")

    def __init__(self, app, method, path, params, headers, request_id, route):
        self.app, self.method, self.path, self.params, self.headers = app, method, path, params, headers
        self.request_id, self.route, self.body = request_id, route, b""
        self.slot = None                                   # the report-body slot (``App.take_report_slot``), until the body is handed to the spool

    def release_body(self) -> None:
        """The upload is checked and spooled (or refused): its slot goes back. Safe to call twice."""
        if self.slot is not None:
            self.slot.release()
            self.slot = None


def match_route(method: str, path: str):
    """-> ``("ok", template, params)`` | ``("method", allowed methods)`` | ``("none",)``."""
    allowed = []
    for m, rx, template in _PATTERNS:
        hit = rx.fullmatch(path)
        if hit:
            if m == method:
                return ("ok", template, hit.groups())
            allowed.append(m)
    if allowed:
        return ("method", sorted(set(allowed)))
    return ("none",)


def _data_version_text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        sha = value.get("ddobuilder_sha")
        if isinstance(sha, str):
            return sha
    return json.dumps(value, sort_keys=True, separators=(",", ":"))[:64]


class App:
    """State shared by every request: config, release, spool, job table, handler slots, counters hook, log sink."""

    def __init__(self, cfg: Config, release: Release, *, log_sink: Optional[Callable[[str], None]] = None, mode: Optional[str] = None,
                 verifier=None):
        self.cfg, self.release = cfg, release
        self.mode = cfg.mode if mode is None else mode          # HEARTHGAUGE_MODE (maintenance); the runtime flags are in ``self.flags``
        self.flags = flags_mod.Flags(cfg.flags_dir)
        self.stats = flags_mod.RequestStats()
        self.visitors = VisitorCounter()
        self.spool = Spool(cfg.spool)
        self.log_sink = log_sink or (lambda line: (sys.stdout.write(line + "\n"), sys.stdout.flush()))
        self.store = store_mod.Store(cfg.db)
        self.limiter = limits_mod.Limiter()
        self.callers = limits_mod.Slots(0, cfg.limits["concurrent_per_caller"])          # requests in flight per visitor tag, from the headers to the sent answer
        self.report_bodies = limits_mod.Slots(cfg.limits["report_bodies_total"], cfg.limits["report_bodies_per_caller"])   # report bodies being read and checked
        # workbench bodies have slots of their own, so that they never stop an upload; a request that waits for the visitor's previous one gives its
        # body slot back and holds one of the few waiting places instead (one per visitor and kind of job)
        self.bench_bodies = limits_mod.Slots(cfg.limits["bench_bodies_total"], cfg.limits["report_bodies_per_caller"])
        self.bench_waiting = limits_mod.Slots(cfg.limits["bench_waiting"], 1)
        self.bench_cpu = limits_mod.CpuMeter()
        self.rank_offered = os.path.isfile(os.path.join(cfg.release_dir, *RANK_MODULE))
        # a missing pass_key is refused at start by main.py (check_runtime_secrets); tests and library users get an ephemeral key
        self.signer = passes.PassSigner((cfg.pass_key or os.urandom(32).hex()).encode())
        self.verifier = verifier or (passes.OffVerifier() if cfg.turnstile == "off" else
                                     passes.TurnstileVerifier(cfg.turnstile_secret or "", allowed_hosts=passes.origin_hosts(cfg.allowed_origins)))
        self.breaker = limits_mod.CpuBreaker(cfg.limits["daily_cpu_s"], leveling_budget_s=cfg.limits["daily_cpu_leveling_s"],
                                             seed_ms=max(0, self.store.counter("cpu_ms") - self.store.counter("cpu_ms_leveling") - self.store.counter("cpu_ms_bench")),
                                             leveling_seed_ms=self.store.counter("cpu_ms_leveling"),
                                             bench_budget_s=cfg.limits["daily_cpu_bench_s"], bench_seed_ms=self.store.counter("cpu_ms_bench"))
        self.allowlist = share_filter.load_allowlist(cfg.release_dir, log=self.log)
        self.questions = answers_mod.QuestionBook(cfg.release_dir)
        self.answers = answers_mod.AnswersStore(cfg.answers_db, max_bytes=cfg.limits["answers_db_bytes"], max_rows=cfg.limits["answers_rows"],
                                                daily_cap=cfg.limits["answers_per_day"], report_cap=cfg.limits.get("answers_reports_per_day"),
                                                network_cap=cfg.limits["answers_per_network_day"])      # opened on first use: a fault in this file never stops the gateway
        self.worlds = worlds_mod.Worlds(log=self.log)
        self.today = lambda: datetime.datetime.now(datetime.timezone.utc).date()      # tests replace it
        self.jobs = JobTable(self.spool, queue_limit=cfg.limits["queue_depth"], job_wall_s=cfg.limits["job_wall_s"],
                             log=self.log, workers=cfg.workers, on_done=self.on_job_done)
        self._ip_warned = 0.0
        self.handlers: dict = {name: self._not_available for name, _ in ROUTES.values()}
        self.bench_wait_s = BENCH_INFLIGHT_WAIT_S
        self.handlers.update({"report": self.h_report, "bench": self.h_bench, "job_get": self.h_job_get, "job_delete": self.h_job_delete, "meta": self.h_meta, "servers": self.h_servers, "healthz": self.h_healthz,
                              "hit": self.h_hit})
        from . import handlers as store_handlers      # share, results, compare, pass (needs Reply/Ctx of this module)
        self.handlers.update(store_handlers.install(self))
        self._health_lock = threading.Lock()
        self._health_memo: Optional[tuple] = None
        self._release_lock = threading.Lock()

    # ------------------------------------------------------------------ plumbing
    def log(self, **kw) -> None:
        kw.setdefault("level", "info")
        line = {"ts": round(time.time(), 3), "level": kw.pop("level")}
        line.update(kw)
        with contextlib.suppress(Exception):  # a failing log sink must never fail a request
            self.log_sink(json.dumps(line, separators=(",", ":"), ensure_ascii=False, default=str))

    def reload_release(self) -> None:
        """SIGHUP: re-read ``RELEASE.json`` (changed gateway code needs a restart)."""
        try:
            new = load_release(self.cfg.release_dir)
        except Exception as exc:  # noqa: BLE001 - SIGHUP handler: a bad release keeps the current one
            self.log(event="release_reload_failed", level="error", error=exc.__class__.__name__)
            return
        with self._release_lock:
            self.release = new
            self.allowlist = share_filter.load_allowlist(self.cfg.release_dir, log=self.log)
            self.rank_offered = os.path.isfile(os.path.join(self.cfg.release_dir, *RANK_MODULE))
        self.questions.refresh()
        with self._health_lock:
            self._health_memo = None      # the memoised /healthz names the old release: the next call must run a worker job
        self.log(event="release_reloaded", release_id=new.release_id)

    def current_release(self) -> Release:
        with self._release_lock:
            return self.release

    # ------------------------------------------------------------------ counters, caller, pass, limits
    def count(self, key: str, n: int = 1) -> None:
        try:
            self.store.incr(key, n)
        except Exception as exc:  # noqa: BLE001 - a counter must never fail a request
            self.log(event="counter_failed", level="warn", error=exc.__class__.__name__)

    def caller_ip(self, ctx: Ctx) -> Optional[str]:
        ip = ctx.headers.get("CF-Connecting-IP")
        if not ip and time.monotonic() - self._ip_warned > 60:
            self._ip_warned = time.monotonic()
            self.log(event="ip_header_missing", level="warn")   # one shared ``unknown`` bucket (5.7)
        return ip

    def caller_tag(self, ctx: Ctx) -> str:
        return self.limiter.tag(self.caller_ip(ctx))

    def answers_closed_reason(self) -> Optional[str]:
        """Why ``POST /v1/answers`` is closed, or ``None`` when it is open: the flag ``answers_closed``, no ``answers_key`` credential, or no usable question file."""
        if "answers_closed" in self.flags.active():
            return "flag"
        if not self.cfg.answers_key:
            return "no_key"
        if not self.questions.get():
            return "no_questions"
        fault = self.answers.fault_at
        if fault is not None and time.monotonic() - fault < answers_mod.FAULT_PAUSE_S:
            return "fault"           # answers.db failed a moment ago: not hammered, and the page is told the route is closed
        return None

    def answers_state(self) -> str:
        """What ``/v1/meta`` tells the page. Also ``closed`` when today's total is used up, so the page stops inviting answers until 00:00 UTC (a post still gets the 503 ``busy``)."""
        return "open" if self.answers_closed_reason() is None and not self.answers.day_full() else "closed"

    def answers_gate(self) -> None:
        """Before the body is read: the route is closed (503 ``answers_closed``) rather than broken."""
        if self.answers_closed_reason() is not None:
            self.count("answers_refused_closed")
            raise val.ApiError("answers_closed", close=True)

    def take_report_slot(self, ctx: Ctx, slots: Optional[limits_mod.Slots] = None) -> None:
        """Before a report body is read: the visitor's refused-upload budget is not used up, then one of the few slots for bodies being read and checked
        (global, and per visitor tag when the header is there). Refusals close the connection: nothing was read."""
        tag = self.caller_tag(ctx)
        cap = self.cfg.limits["refused_uploads_per_hour"]
        if cap > 0 and self.limiter.used("refused_upload", tag) >= cap:
            self.count("rate_limited:refused_upload")
            raise val.ApiError("rate_limited", retry_after=60, close=True)
        got = (self.report_bodies if slots is None else slots).take(tag if ctx.headers.get("CF-Connecting-IP") else None)
        if got == "total":
            self.count("busy")
            raise val.ApiError("busy", reason="queue", retry_after=2, close=True)
        if got == "key":
            self.count("rate_limited:upload_slot")
            raise val.ApiError("rate_limited", reason="inflight", retry_after=2, close=True)
        ctx.slot = got

    def note_refused_upload(self, tag: str) -> None:
        """An upload that ``check_upload`` refused: it costs the visitor one of the hourly refused-upload events (``refused_uploads_per_hour``)."""
        self.limiter.hit("refused_upload", tag, max(1, self.cfg.limits["refused_uploads_per_hour"]))

    def require_pass(self, ctx: Ctx) -> passes.Pass:
        p = self.signer.verify(ctx.headers.get("X-Pass"), self.caller_ip(ctx))
        if p is None:
            raise val.ApiError("pass_required")
        return p

    def rate(self, bucket: str, ctx: Ctx, limit: int) -> None:
        """Charge one event to the caller's hourly ``bucket``; 429 ``rate_limited`` with ``Retry-After`` when over ``limit``."""
        retry = 3600 if limit <= 0 else self.limiter.hit(bucket, self.caller_tag(ctx), limit)
        if retry is not None:
            self.count("rate_limited:" + bucket)
            raise val.ApiError("rate_limited", retry_after=retry)

    def cpu_gate(self, lane: str = "plain") -> None:
        """Refuse a cache miss when the daily CPU share of its lane (``plain`` or ``leveling``) is used up."""
        if self.breaker.tripped(lane=lane):
            self.count("busy")
            midnight = (int(time.time() // 86400) + 1) * 86400
            raise val.ApiError("busy", reason="daily_cap_leveling" if lane == "leveling" else "daily_cap", retry_after=max(60, midnight - int(time.time())))

    def charge(self, tag: str, charges: list) -> None:
        """Charge several windows at once (all or none): ``[(bucket, limit, window_s, reason)]``; 429 ``rate_limited`` with the reason of the longest wait."""
        refused = self.limiter.hit_all(tag, [(b, lim, w) for b, lim, w, _r in charges])
        if refused is not None:
            bucket, retry = refused
            self.count("rate_limited:" + bucket)
            raise val.ApiError("rate_limited", reason=next(r for b, _l, _w, r in charges if b == bucket), retry_after=retry)

    def effective_mode(self) -> str:
        return flags_mod.effective_mode(self.flags.active(), self.mode)

    def cache_only_gate(self) -> None:
        """Flag ``cache_only`` (spike mode): a cache miss is refused as 503 ``busy`` with reason ``queue``; hits never reach this."""
        if "cache_only" in self.flags.active():
            self.count("busy")
            raise val.ApiError("busy", reason="queue", retry_after=self.jobs.retry_after())

    def versions_of(self, payload: dict, release_id: Optional[str] = None) -> dict:
        r = self.current_release()
        return {"release_id": release_id or r.release_id, "engine_version": payload.get("engine_version", r.engine_version),
                "data_version": payload.get("data_version", r.data_version), "schema_version": payload.get("schema_version", r.report_schema)}

    def on_job_done(self, job: Job, result: dict, primary: bool) -> None:
        """Dispatcher thread, before waiters wake: cache row once per run, one handle per caller, counters, CPU."""
        if job.kind == "bench":
            self._bench_done(job, result)
            return
        if result.get("ok"):
            if job.kind == "report":
                if primary and job.key:
                    self.store.cache_put(job.key, "report", job.release_id or self.release.release_id, result["report"])
                if job.key:
                    job.handle = self.store.handle_mint(job.key)
            elif job.kind == "compare" and primary and job.key:
                self.store.cache_put(job.key, "comparison", job.release_id or self.release.release_id, result["comparison"])
        elif job.kind == "report":
            code = ((result.get("error") or {}).get("code")) or "internal_error"
            self.count("report_error:" + (code if code in err.TABLE else "internal_error"))
        cpu = result.get("cpu_ms")                                        # failed jobs burn worker CPU too (timeouts are never cached)
        if primary and job.kind in ("report", "compare") and isinstance(cpu, (int, float)):
            lane = "leveling" if job.lane == "leveling" else "plain"
            self.breaker.add(cpu, lane=lane)
            self.count("cpu_ms", int(cpu))
            if lane == "leveling":
                self.count("cpu_ms_leveling", int(cpu))

    def _bench_done(self, job: Job, result: dict) -> None:
        """A workbench result is kept as bytes only (no parsed document, no cache row, no handle); its CPU goes to the workbench share."""
        cpu = result.get("cpu_ms")
        if isinstance(cpu, (int, float)):
            self.breaker.add(cpu, lane="bench")
            self.count("cpu_ms", int(cpu))
            self.count("cpu_ms_bench", int(cpu))
        elif ((result.get("error") or {}).get("code")) == "job_timeout":      # stopped by the gateway: no figure, charge the wall limit
            cpu = self.cfg.limits["job_wall_s"] * 1000
        if isinstance(cpu, (int, float)) and job.tag:
            self.bench_cpu.add(job.tag, cpu)
        if result.get("ok") and "bench_file" in result:          # a download: the bytes and a name for them
            result["bench"] = base64.b64decode(result.pop("bench_file"))
            name = str(result.get("file_name") or "")
            result["file_name"] = name if FILE_NAME_RE.fullmatch(name) else FILE_NAME
        elif result.get("ok"):
            result.pop("file_name", None)
            result["bench"] = result.pop("bench_json").encode("utf-8")
        else:
            code = (result.get("error") or {}).get("code") or "internal_error"
            self.count("bench_error:" + (code if code in err.TABLE else "internal_error"))

    @staticmethod
    def _file_headers(job: Job) -> dict:
        """Headers of a finished job whose answer is a file to save; nothing for a document."""
        name = (job.result or {}).get("file_name")
        if not name:
            return {}
        return {"Content-Type": "application/octet-stream", "Content-Disposition": f'attachment; filename="{name}"'}

    def version_headers(self) -> dict:
        r = self.release
        return {"X-Release-Id": r.release_id, "X-Engine-Version": r.engine_version,
                "X-Data-Version": _data_version_text(r.data_version), "X-Schema-Version": r.report_schema}

    def enums(self) -> dict:
        r = self.release
        return {"scenario": r.scenarios, "engine": r.engines, "role": r.roles, "leveling": val.LEVELING_VALUES}

    def versions(self, result: Optional[dict] = None) -> dict:
        r, result = self.release, result or {}
        return {"release_id": r.release_id, "engine_version": result.get("engine_version", r.engine_version),
                "data_version": result.get("data_version", r.data_version), "schema_version": result.get("schema_version", r.report_schema)}

    # ------------------------------------------------------------------ handlers
    def _not_available(self, ctx: Ctx) -> Reply:
        raise val.ApiError("internal_error", "Not available in this build.", "Try again after the next release.")

    def h_hit(self, ctx: Ctx) -> Reply:
        """Visitor beacon (5.14): 204 on success; DNT and GPC are not counted; own hourly bucket (same limit as ``/v1/pass``), so it never spends a visitor's pass budget."""
        h = ctx.headers
        if (h.get("DNT") or "").strip() == "1" or (h.get("Sec-GPC") or "").strip() == "1":
            return Reply(204)
        self.rate("hit", ctx, self.cfg.limits["pass_per_hour"])
        outcome = self.visitors.note(self.caller_ip(ctx), h.get("User-Agent"))
        if outcome == "new":
            self.count("visitors" if self.cfg.access_mode == "public" else "visitors_staging")
        elif outcome == "capped":
            self.count("visitors_capped")
        return Reply(204)

    def h_meta(self, ctx: Ctx) -> Reply:
        body = self.release.meta(self.cfg, self.effective_mode())
        body["freshness"] = freshness_meta.stamp(self.cfg.release_dir, self.today())
        body["answers"] = self.answers_state()
        return Reply(200, body, {"Cache-Control": "public, max-age=60"})

    def h_servers(self, ctx: Ctx) -> Reply:  # noqa: ARG002 - nothing of the request is used
        rows = self.worlds.current()
        if rows is None:
            raise val.ApiError("busy", "The game's status service did not answer.", "Try again in {n} seconds.", retry_after=worlds_mod.EVERY_S)
        return Reply(200, {"worlds": rows}, {"Cache-Control": "public, max-age=60"})

    def _done_payload(self, job: Job) -> dict:
        res = job.result or {}
        if job.kind == "bench":
            return res.get("bench")                        # the document itself, already JSON
        if job.kind == "compare":
            return {"comparison": res.get("comparison"), "versions": self.versions(res)}
        return {"id": job.handle, "report": res.get("report"), "versions": self.versions(res)}

    def _error_reply(self, job: Job, ctx: Ctx) -> Reply:
        e = (job.result or {}).get("error") or {}
        retry = self.jobs.retry_after() if e.get("code") in ("busy", "release_changed") else None
        status, body, headers = err.envelope(e.get("code", "internal_error"), ctx.request_id, message=e.get("message"), fix=e.get("fix"),
                                             retry_after=retry)
        return Reply(status, body, headers)

    def h_report(self, ctx: Ctx) -> Reply:
        lim = self.cfg.limits
        pass_ = self.require_pass(ctx)
        tag = self.caller_tag(ctx)
        try:
            val.check_upload(ctx.body)                     # 422 input_rejected with the importer's wording
        except val.ApiError:
            self.note_refused_upload(tag)
            raise
        options = val.parse_options(ctx.headers.get("X-Options"), self.enums())
        options["today"] = self.today().isoformat()        # the freshness state is computed for this UTC date; part of the cache key
        if self.jobs.inflight_for(tag, "report") >= lim["inflight_reports_per_ip"]:
            self.count("rate_limited:inflight")
            raise val.ApiError("rate_limited", reason="inflight", retry_after=2)
        analysis = val.analysis_id(ctx.body, options)
        followup = "leveling" in options and self.limiter.take_analysis(tag, analysis)
        if followup:
            self.count("report_leveling_followup")         # the same visitor paid for this upload a moment ago: one analysis, one charge
        rel = self.current_release()
        key = store_mod.report_key(ctx.body, val.canonical_options(options), rel.engine_version, rel.data_version, rel.report_schema, rel.release_id)
        hit = self.store.cache_get(key, rel.release_id)
        charges = [] if followup else [("report", lim["report_per_hour_degraded" if pass_.degraded else "report_per_hour"], limits_mod.HOUR_S, "hour"),
                                       ("report_day", lim["report_per_day"], limits_mod.DAY_S, "day")]          # cache hits are charged too
        if "leveling" in options and hit is None:          # the long job: its own hourly and daily buckets, charged even for the free follow-up; a stored answer costs none
            charges += [("leveling", lim["leveling_per_hour"], limits_mod.HOUR_S, "leveling_hour"),
                        ("leveling_day", lim["leveling_per_day"], limits_mod.DAY_S, "leveling_day")]
        try:
            self.charge(tag, charges)
        except val.ApiError:
            if followup:
                self.limiter.give_back_analysis(tag, analysis)    # refused by a leveling window: the free mark is not spent
            raise
        if not followup and "leveling" not in options:
            self.limiter.note_analysis(tag, analysis)

        def give_back() -> None:                           # the service failed the follow-up (busy, timeout, internal): an honest retry is not charged, once per charge
            if followup and self.limiter.give_back_analysis(tag, analysis):
                self.limiter.refund(tag, [c[0] for c in charges])     # the leveling windows: same rule, bounded by the once per charge above
                self.count("report_leveling_followup_given_back")

        def admit() -> None:                               # under the submit lock: a burst of simultaneous uploads cannot pass the early check together
            if self.jobs.inflight_for(tag, "report") >= lim["inflight_reports_per_ip"]:
                self.count("rate_limited:inflight")
                self.limiter.refund(tag, [c[0] for c in charges])
                if followup:
                    self.limiter.give_back_analysis(tag, analysis)
                raise val.ApiError("rate_limited", reason="inflight", retry_after=2)
            self.cpu_gate("leveling" if "leveling" in options else "plain")
        self.count("report_total")
        if hit is not None:
            self.count("report_cache_hit")
            ctx.release_body()
            body = {"id": self.store.handle_mint(key), "report": hit["payload"], "versions": self.versions_of(hit["payload"], rel.release_id)}
            return Reply(200, body, extra={"cache": "hit"})
        try:
            self.cache_only_gate()
            job = self.jobs.submit("report", ctx.body, release_id=rel.release_id, options=options, key=key, tag=tag, gate=admit,
                                   refund=give_back if followup else None)
        except Busy as exc:
            self.count("busy")
            give_back()
            raise val.ApiError("busy", reason="queue", retry_after=exc.retry_after) from None
        except val.ApiError as exc:
            if exc.code in SERVICE_FAILURES:
                give_back()
            raise
        ctx.body = b""                                     # the spool file is now the only copy
        ctx.release_body()
        return self.wait_reply(job, ctx)

    def wait_reply(self, job: Job, ctx: Ctx, hold: bool = True) -> Reply:
        """Shared by report and compare: wait up to ``wait_s`` for the job, then 200, the job's error, or 202 with a job id."""
        extra = {"cache": "joined" if job.joined else "miss"}
        job.event.wait(self.cfg.limits["wait_s"] if hold else 0)
        if job.state == "done":
            body = self._done_payload(job)
            headers = self._file_headers(job)
            if job.kind == "bench":
                self.jobs.discard(job)                     # delivered: nothing of it stays
            return Reply(200, body, headers=headers, extra=extra)
        if job.state == "error":
            r = self._error_reply(job, ctx)
            r.extra = extra
            return r
        return Reply(202, {"job": job.id, "state": job.state, "position": self.jobs.position(job), "poll_after_ms": POLL_AFTER_MS}, extra=extra)

    def h_bench(self, ctx: Ctx) -> Reply:
        """The workbench (docs/bench.md): one request line and the file; computed each time, never cached, never shareable."""
        lim = self.cfg.limits
        self.require_pass(ctx)
        tag = self.caller_tag(ctx)
        try:
            request, raw = val.parse_bench(ctx.body, lim["max_body_json"], lim["max_body_report"])
            if raw:
                val.check_upload(raw)
        except val.ApiError:
            self.note_refused_upload(tag)
            raise
        ctx.body = b""
        ctx.release_body()                                 # read and checked: the slot is not held while waiting
        view = request["view"]
        if view in ("rank", "slots", "fill", "sets") and not self.rank_offered:       # not charged, no job
            raise val.ApiError("bad_request", *RANK_CLOSED)
        lane, low = "rank" if view in SLOW_VIEWS else "bench", view in SCAN_VIEWS
        allowed = lim["bench_inflight_per_ip"]             # states and ranks are counted apart: a running rank does not block a gear change

        def refuse_inflight():
            self.count("rate_limited:bench_inflight")
            raise val.ApiError("rate_limited", BENCH_INFLIGHT[0], BENCH_INFLIGHT[1], reason="inflight", retry_after=1)

        deadline = time.monotonic() + self.bench_wait_s
        waiting = None
        try:
            while True:                                    # no queue of its own: wait a moment for the previous one, else 429
                mine = self.jobs.active("bench", lane, tag)
                if len(mine) < allowed:
                    break
                left = deadline - time.monotonic()
                if left <= 0 or not mine:
                    refuse_inflight()
                if waiting is None:
                    waiting = self.bench_waiting.take(tag + ":" + lane)
                    if isinstance(waiting, str):           # every waiting place is taken, or the visitor already has one waiting
                        waiting = None
                        refuse_inflight()
                mine[0].event.wait(left)
        finally:
            if waiting is not None:
                waiting.release()
        for window, key, reason in ((limits_mod.HOUR_S, "bench_cpu_s_per_hour", "hour"), (limits_mod.DAY_S, "bench_cpu_s_per_day", "day")):
            retry = self.bench_cpu.retry_after(tag, lim[key], window)
            if retry is not None:
                self.count("rate_limited:bench_cpu")
                message, fix = BENCH_CPU[reason]
                raise val.ApiError("rate_limited", message, fix, reason=reason, retry_after=retry)
        if view == "ddobuild":                              # each kind of request has its own count: editing a character never uses up the downloads
            charges = [("download", lim["download_per_hour"], limits_mod.HOUR_S, DOWNLOAD_HOUR)]
        elif view == "character":                          # the rules alone, a few hundredths of a second
            charges = [("character", lim["character_per_hour"], limits_mod.HOUR_S, BENCH_HOUR)]
        elif lane == "rank":
            charges = [("rank", lim["rank_per_hour"], limits_mod.HOUR_S, RANK_HOUR)]
        else:
            charges = [("bench", lim["bench_per_hour"], limits_mod.HOUR_S, BENCH_HOUR), ("bench_day", lim["bench_per_day"], limits_mod.DAY_S, BENCH_DAY)]
        refused = self.limiter.hit_all(tag, [(b, n, w) for b, n, w, _t in charges])
        if refused is not None:
            bucket, retry = refused
            self.count("rate_limited:" + bucket)
            message, fix = next(t for b, _n, _w, t in charges if b == bucket)
            raise val.ApiError("rate_limited", message, fix, reason="day" if bucket == "bench_day" else "hour", retry_after=retry)

        def admit() -> None:                               # under the submit lock: simultaneous requests cannot pass together
            if len(self.jobs.active("bench", lane, tag)) >= allowed:
                refuse_inflight()
            if lane == "rank" and sum(j.low == low for j in self.jobs.active("bench", "rank")) >= max(1, lim["scan_waiting" if low else "rank_waiting"]):
                self.count("busy")
                raise val.ApiError("busy", reason="queue", retry_after=max(10, self.jobs.retry_after()))
            self.cpu_gate("bench")

        rel = self.current_release()
        line = json.dumps(request, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.count("rank_total" if lane == "rank" else "bench_total")
        try:
            self.cache_only_gate()                         # nothing of the workbench is cached: in spike mode it is all refused
            job = self.jobs.submit("bench", line + b"\n" + raw, release_id=rel.release_id, tag=tag, lane=lane, low=low, gate=admit)
        except Busy as exc:
            self.limiter.refund(tag, [c[0] for c in charges])
            self.count("busy")
            raise val.ApiError("busy", reason="queue", retry_after=exc.retry_after) from None
        except val.ApiError:
            self.limiter.refund(tag, [c[0] for c in charges])
            raise
        job.charged = tuple(c[0] for c in charges)
        raw = line = b""                                   # the spool file is now the only copy
        # a rank with others ahead is told its place at once, without holding the connection
        reply = self.wait_reply(job, ctx, hold=lane != "rank" or self.jobs.position(job) == 0)
        reply.extra["view"] = view
        return reply

    def h_job_get(self, ctx: Ctx) -> Reply:
        job_id = ctx.params[0]
        job = self.jobs.get(job_id) if JOB_ID_RE.fullmatch(job_id) else None
        if job is None:
            raise val.ApiError("not_found")
        if job.state in ("queued", "running"):
            return Reply(200, {"state": job.state, "position": self.jobs.position(job), "poll_after_ms": POLL_AFTER_MS})
        if job.state == "done":
            if job.kind == "bench":
                self.jobs.delivered(job)
                if self._file_headers(job):
                    return Reply(200, self._done_payload(job), headers=self._file_headers(job))
                return Reply(200, b'{"state":"done",' + self._done_payload(job)[1:])
            return Reply(200, dict(self._done_payload(job), state="done"))
        e = (job.result or {}).get("error") or {}
        retry = self.jobs.retry_after() if e.get("code") in ("busy", "release_changed") else None
        _status, body, _h = err.envelope(e.get("code", "internal_error"), ctx.request_id, message=e.get("message"), fix=e.get("fix"),
                                         retry_after=retry)
        return Reply(200, {"state": "error", "error": body["error"]})

    def h_job_delete(self, ctx: Ctx) -> Reply:
        """A visitor who stops waiting leaves the line: a workbench job that has not started is dropped, a running one goes its way."""
        job_id = ctx.params[0]
        job = self.jobs.get(job_id) if JOB_ID_RE.fullmatch(job_id) else None
        if job is None or job.kind != "bench":
            raise val.ApiError("not_found")
        # what never ran is not counted, up to a number of times an hour: asking and leaving is not free for ever
        if self.jobs.cancel(job) and self.limiter.hit_all(job.tag, [("bench_left", self.cfg.limits["bench_per_hour"], limits_mod.HOUR_S)]) is None:
            self.limiter.refund(job.tag, job.charged)
        return Reply(204)

    def h_healthz(self, ctx: Ctx) -> Reply:
        """Runs a ``health`` job through a worker (the worker reads its own synthetic fixture); memoised 30 s (failures 5 s)."""
        now = time.monotonic()
        with self._health_lock:
            memo = self._health_memo
            if memo is None or now >= memo[0]:
                ok, reason = self._run_health()
                self._health_memo = (now + (30 if ok else 5), ok, reason)
                memo = self._health_memo
        _until, ok, reason = memo
        body = {"ok": ok, "release_id": self.release.release_id, "queue_depth": self.spool.queue_depth(),
                "workers_alive": self.spool.workers_alive(), "mode": self.effective_mode()}
        last = self.jobs.last_job_done
        body["last_job_age_s"] = None if last is None else round(time.time() - last, 1)
        body["db_ok"] = self.store.ping()
        if ok:
            return Reply(200, body)
        body["reason"] = reason
        return Reply(503, body)

    def _run_health(self):
        if self.spool.workers_alive() == 0:
            return False, "no_worker"
        try:
            job = self.jobs.submit("health", b"", release_id=self.release.release_id)
        except Busy:
            return False, "queue"
        if not job.event.wait(5.0):
            return False, "worker_stuck"
        if job.state != "done":
            return False, "worker_error"
        return True, None


class _DeadlineRaw(io.RawIOBase):
    """The raw side of the request stream. While ``deadline`` is set, every recv waits at most until then: the per-recv timeout alone lets a client drip one byte every 9 s."""

    def __init__(self, sock):
        self._sock, self.deadline = sock, None

    def readable(self):
        return True

    def readinto(self, b):
        if self.deadline is not None:
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("request header deadline")
            self._sock.settimeout(min(10.0, left))
        return self._sock.recv_into(b)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = SERVER_NAME
    sys_version = ""
    timeout = 10                                           # per-recv socket timeout (5.4 item 3)
    HEADER_DEADLINE = 10.0                                 # total time for the request line and the headers, counted from the first byte

    def setup(self):
        super().setup()
        self._raw = _DeadlineRaw(self.connection)
        self.rfile = io.BufferedReader(self._raw)

    def handle_one_request(self):
        try:
            self.rfile.peek(1)                      # wait for the first byte (an idle keep-alive connection is cut by the recv timeout)
        except (socket.timeout, TimeoutError, OSError):
            self.close_connection = True
            return
        self._raw.deadline = time.monotonic() + self.HEADER_DEADLINE
        super().handle_one_request()

    # ---- quiet by default: one structured line per request, written by _finish
    def log_message(self, fmt, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        """Protocol-level errors of the stdlib parser (malformed request line, oversized headers, unknown method) as JSON envelopes."""
        mapping = {400: "bad_request", 404: "not_found", 405: "method_not_allowed", 408: "bad_request", 411: "bad_request",
                   413: "payload_too_large", 414: "bad_request", 431: "bad_request", 501: "method_not_allowed"}
        code_name = mapping.get(code, "internal_error")
        status, body, headers = err.envelope(code_name, self._rid(), message=("The request could not be read." if code_name == "bad_request" else None),
                                             fix=("Send a well-formed HTTP request." if code_name == "bad_request" else None))
        if code == 501:
            headers["Allow"] = "GET, HEAD, POST, DELETE, OPTIONS"
        self.close_connection = True
        self._send(Reply(status, body, headers, close=True), route="-", t0=time.monotonic(), bytes_in=0)

    def _rid(self) -> str:
        rid = getattr(self, "_request_id", None)
        if rid is None:
            rid = self._request_id = "r_" + __import__("os").urandom(8).hex()
        return rid

    # ---- verbs
    def do_GET(self): self._dispatch("GET")
    def do_HEAD(self): self._dispatch("GET")                # same status and headers as GET; _send never writes the body for HEAD
    def do_POST(self): self._dispatch("POST")
    def do_DELETE(self): self._dispatch("DELETE")
    def do_OPTIONS(self): self._dispatch("OPTIONS")

    def handle_expect_100(self):
        self._expect_100 = True                            # answered only once the headers pass validation (a 413 must not invite the body)
        return True

    def parse_request(self):
        self._request_id = None
        self._expect_100 = False
        try:
            return super().parse_request()
        finally:
            self._raw.deadline = None                     # headers are in: the body has its own 20 s deadline
            try:
                self.connection.settimeout(self.timeout)
            except OSError:
                pass

    @property
    def app(self) -> App:
        return self.server.app

    # ---- core
    def _dispatch(self, method: str) -> None:
        t0 = time.monotonic()
        rid = self._rid()
        app = self.app
        bytes_in = 0
        route = "-"
        held = None                                       # this caller's concurrency slot; ``ctx`` is None until the route is known
        ctx = None
        try:
            if method == "OPTIONS":
                if self._has_body():                      # an undrained body would be parsed as the next request on a keep-alive connection
                    raise val.ApiError("bad_request", "A preflight request must not have a body.", "Remove the body.", close=True)
                self._send(Reply(204), route="OPTIONS *", t0=t0, bytes_in=0)
                return
            cf_ip = self.headers.get("CF-Connecting-IP")
            if cf_ip:                                     # no header (local tests, the health probe): no per-caller cap
                got = app.callers.take(app.limiter.tag(cf_ip))
                if isinstance(got, str):
                    app.count("rate_limited:concurrent")
                    raise val.ApiError("rate_limited", retry_after=1, close=True)
                held = got
            path = self.path.split("?", 1)[0].split("#", 1)[0]
            # staging gate: every route except OPTIONS needs the token, else 404 (does not advertise the service)
            if app.cfg.access_mode == "staging":
                supplied = (self.headers.get("X-Staging-Token") or "").encode("utf-8", "replace")
                expected = (app.cfg.staging_token or "").encode("utf-8")
                if not expected or not hmac.compare_digest(supplied, expected):
                    raise val.ApiError("not_found", close=self._has_body())
            found = match_route(method, path)
            if found[0] == "ok":
                refused = flags_mod.refusal(app.flags.active(), app.mode, found[1])
                if refused:                               # kill / HEARTHGAUGE_MODE / read_only (5.9), before any body is read
                    if refused != "stopped":
                        app.count("read_only_rejected" if refused == "read_only" else "unmaintained_rejected")
                    raise val.ApiError(refused, close=self._has_body())
            if found[0] == "none":
                raise val.ApiError("not_found", close=self._has_body())
            if found[0] == "method":
                e = val.ApiError("method_not_allowed", close=self._has_body())
                e.allow = ", ".join(found[1] + ["OPTIONS"])
                raise e
            _, template, params = found
            route = template
            handler_name, body_kind = ROUTES[template]
            ctx = Ctx(app, method, path, params, self.headers, rid, template)
            if self.headers.get("Transfer-Encoding") is not None:
                raise val.ApiError("bad_request", "Chunked uploads are not supported.", "Send the file with a Content-Length header.", close=True)
            if body_kind != "none":
                if handler_name in ("report", "bench"):
                    val.check_content_type(self.headers.get("Content-Type"))
                if handler_name in ("report", "answers_post", "bench"):
                    try:
                        if handler_name == "answers_post":
                            app.answers_gate()            # closed: the same answer for everybody, nothing read
                        app.require_pass(ctx)             # before the body is read and before 100 Continue: no 4 MB upload for an unauthenticated caller
                        if handler_name in ("report", "bench"):
                            # few bodies read at once (the workbench apart from reports), and a visitor's refused uploads are budgeted
                            app.take_report_slot(ctx, app.bench_bodies if handler_name == "bench" else None)
                    except val.ApiError as exc:
                        exc.close = True
                        raise
                cap = app.cfg.limits[{"raw": "max_body_report", "answers": "max_body_answers"}.get(body_kind, "max_body_json")]
                if handler_name == "bench":
                    cap += app.cfg.limits["max_body_json"] + 1          # the request line and its line break
                ctx.body = self._read_body(cap, body_kind, 20.0 if body_kind == "raw" or app.cfg.limits["small_body_s"] <= 0 else float(app.cfg.limits["small_body_s"]))
                bytes_in = len(ctx.body)
            elif self._has_body():
                raise val.ApiError("bad_request", "This request must not have a body.", "Remove the body.", close=True)
            reply = app.handlers[handler_name](ctx)
            if body_kind != "none" or self.headers.get("Content-Length"):
                reply.close = True                        # a POST/DELETE connection is closed after the answer (no pipelining after a body)
            self._send(reply, route=route, t0=t0, bytes_in=bytes_in)
        except val.ApiError as exc:
            status, body, headers = err.envelope(exc.code, rid, message=exc.message, fix=exc.fix, reason=exc.reason,
                                                 retry_after=exc.retry_after, kind=exc.kind)
            allow = getattr(exc, "allow", None)
            if allow:
                headers["Allow"] = allow
            self._send(Reply(status, body, headers, close=exc.close or method == "POST"), route=route, t0=t0, bytes_in=bytes_in, code=exc.code)
        except (socket.timeout, TimeoutError, ConnectionError):
            self.close_connection = True
            app.log(event="request_aborted", request_id=rid, route=route, method=method, level="warn")
        except Exception as exc:  # noqa: BLE001 - request boundary: any handler bug becomes a 500 envelope
            app.log(event="handler_exception", level="error", request_id=rid, route=route, method=method, error=exc.__class__.__name__,
                    frames=_frames(exc))
            status, body, headers = err.envelope("internal_error", rid)
            self._send(Reply(status, body, headers, close=True), route=route, t0=t0, bytes_in=bytes_in, code="internal_error")
        finally:
            if ctx is not None:
                ctx.release_body()
            if held is not None:
                held.release()

    def _has_body(self) -> bool:
        cl = self.headers.get("Content-Length")
        return self.headers.get("Transfer-Encoding") is not None or (cl is not None and cl.strip() not in ("", "0"))

    @staticmethod
    def _too_large(kind: str) -> "val.ApiError":
        """413 with the wording of the cap that was exceeded: 4 MB upload (``raw``) or 64 KB JSON body."""
        if kind == "json":
            return val.ApiError("payload_too_large", "The request body is larger than 64 KB.", "Send a smaller JSON body.", close=True)
        if kind == "answers":
            return val.ApiError("payload_too_large", "The request body is larger than 4 KB.", "Shorten the note and send again.", close=True)
        return val.ApiError("payload_too_large", close=True)

    def _read_body(self, cap: int, kind: str = "raw", total_s: float = 20.0) -> bytes:
        """5.4 items 1-3: Content-Length required and integer; over the cap -> 413 WITHOUT reading; 64 KB chunks, 10 s per recv, ``total_s`` in all
        (20 s for an upload, ``small_body_s`` for a small JSON body)."""
        raw = self.headers.get("Content-Length")
        if raw is None:
            raise val.ApiError("bad_request", "A Content-Length header is required.", "Send the file with a Content-Length header.", close=True)
        raw = raw.strip()
        if not re.fullmatch(r'[0-9]{1,12}', raw):
            raise val.ApiError("bad_request", "The Content-Length header is not valid.", "Send the file with a valid Content-Length header.", close=True)
        length = int(raw)
        if length > cap:
            raise self._too_large(kind)
        if self._expect_100:
            self.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")
            self.wfile.flush()
        deadline = time.monotonic() + total_s
        chunks, got = [], 0
        while got < length:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise val.ApiError("bad_request", "The upload took too long.", "Try again on a faster connection.", close=True)
            self.connection.settimeout(min(10.0, remaining))
            try:
                chunk = self.rfile.read1(min(65536, length - got))
            except (socket.timeout, TimeoutError):
                raise val.ApiError("bad_request", "The upload took too long.", "Try again on a faster connection.", close=True) from None
            if not chunk:
                raise val.ApiError("bad_request", "The upload ended before Content-Length bytes arrived.", "Send the whole file.", close=True)
            got += len(chunk)
            if got > cap:
                raise self._too_large(kind)
            chunks.append(chunk)
        self.connection.settimeout(10.0)
        return b"".join(chunks)

    # ---- response
    def _cors(self, preflight: bool) -> dict:
        app = self.app
        h = {"Vary": "Origin"}
        origin = self.headers.get("Origin") if getattr(self, "headers", None) is not None else None
        if origin and origin in app.cfg.allowed_origins:
            h["Access-Control-Allow-Origin"] = origin
        h["Access-Control-Expose-Headers"] = EXPOSE_HEADERS
        if preflight:
            allow = list(ALLOWED_HEADERS) + (["X-Staging-Token"] if app.cfg.access_mode == "staging" else [])
            h["Access-Control-Allow-Headers"] = ", ".join(allow)
            h["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
            h["Access-Control-Max-Age"] = "600"
        return h

    def _send(self, reply: Reply, *, route: str, t0: float, bytes_in: int, code: Optional[str] = None) -> None:
        app = self.app
        rid = self._rid()
        payload = b""
        headers = {"X-Request-Id": rid, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}
        headers.update(app.version_headers())
        headers.update(self._cors(preflight=(getattr(self, "command", None) == "OPTIONS")))
        if reply.body is not None and reply.status != 204:          # not compressed here: Cloudflare compresses JSON for the browser (docs/api.md)
            payload = reply.body if isinstance(reply.body, bytes) else json.dumps(reply.body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        headers.update(reply.headers)
        close = reply.close or self.close_connection
        if close:
            headers["Connection"] = "close"
            self.close_connection = True
        if getattr(self, "request_version", "HTTP/1.1") == "HTTP/0.9":
            self.request_version = "HTTP/1.1"             # a malformed request line leaves the default 0.9, which has no status line
        try:
            self.send_response(reply.status)
            self.send_header("Content-Length", str(len(payload)) if reply.status != 204 else "0")
            for k, v in headers.items():
                self.send_header(k, str(v).replace("\r", " ").replace("\n", " "))
            self.end_headers()
            if payload and getattr(self, "command", None) != "HEAD":
                self.wfile.write(payload)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionError, socket.timeout, TimeoutError):
            self.close_connection = True
        if code is None and isinstance(reply.body, dict) and isinstance(reply.body.get("error"), dict):
            code = reply.body["error"].get("code")
        app.stats.note(reply.status, code)
        app.log(event="request", request_id=rid, route=route, method=getattr(self, "command", None), status=reply.status,
                dur_ms=int((time.monotonic() - t0) * 1000), bytes_in=bytes_in, bytes_out=len(payload), code=code,
                release_id=app.release.release_id, queue_depth=app.spool.queue_depth(), **reply.extra)


def _frames(exc: BaseException) -> list:
    """file:line of each traceback frame; never locals, never exception text (could echo content)."""
    import os
    import traceback
    return [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)][-6:]


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, app: App, address=None):
        host, port = address or (app.cfg.listen_host, app.cfg.listen_port)
        if host not in ("127.0.0.1", "::1", "localhost"):          # defence in depth: config already refuses it
            raise ValueError("the gateway binds to loopback only")
        self.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        self.app = app
        self._conns = threading.BoundedSemaphore(max(1, app.cfg.limits["connections"]))
        super().__init__((host, port), Handler)

    def process_request(self, request, client_address):
        if not self._conns.acquire(blocking=False):
            self._reject_busy(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._conns.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._conns.release()

    def handle_error(self, request, client_address):
        """Quiet: a reset or a timeout of one client is not a stack trace on stderr (and never prints request data)."""
        exc = sys.exc_info()[1]
        self.app.log(event="connection_error", level="warn", error=exc.__class__.__name__ if exc else None)

    def _reject_busy(self, request) -> None:
        """Over the connection budget: an immediate 503 ``busy`` and close, without spawning a thread."""
        self.app.count("busy")
        rid = "r_" + __import__("os").urandom(8).hex()
        status, body, headers = err.envelope("busy", rid, reason="queue", retry_after=2)
        data = json.dumps(body, separators=(",", ":")).encode()
        head = (f"HTTP/1.1 {status} Service Unavailable\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {len(data)}\r\n"
                f"Retry-After: {headers.get('Retry-After', '2')}\r\nX-Request-Id: {rid}\r\nConnection: close\r\n\r\n").encode()
        try:
            request.settimeout(1.0)
            request.sendall(head + data)
        except OSError:
            pass
        self.shutdown_request(request)
