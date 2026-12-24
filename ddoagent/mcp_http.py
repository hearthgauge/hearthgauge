"""Read-only MCP server over HTTP (Release 0, lot E). Contract: the maintainers' read-only MCP profile (not in this tree).

``python3 -E -s -m ddoagent.mcp_http --listen 127.0.0.1:18085 --kb-dir web/kb`` serves ``POST /mcp`` (one JSON-RPC 2.0 message per request,
Streamable HTTP without the SSE stream) and ``GET /healthz``. Only the tools of the ``readonly`` profile exist (``tools.READONLY_TOOLS``):
no generator, no submission, no write. The server listens on loopback only; the public side is the tunnel in front of it.

Rules (the numbers are the contract's): body at most 256 KiB, ``application/json`` only, ``Origin`` refused unless listed (DNS rebinding),
``Host`` checked, a ``ToolContext`` per session (at most 200, 30 minutes idle), 60 requests per sliding minute per session id (one shared
bucket for requests without one). The rate limit is a copy of the sliding window of ``gateway/limits.py``; this module never imports the gateway.
Nothing identifies a visitor: no IP address and no request body is read into a log, only counts and error codes go to stderr.

The server creates files only under a disposable temporary directory (removed at exit). ``python -I`` cannot find the package from a source tree
(it drops the working directory from ``sys.path``): the unit runs ``python3 -E -s -m`` from its working directory.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import secrets
import shutil
import signal
import sys
import tempfile
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import kb_readonly, mcp_server, tools
from .tools import ToolContext

DEFAULT_LISTEN = "127.0.0.1:18085"
MAX_BODY_BYTES = 256 * 1024
RATE_LIMIT = 60                       # requests per window and per session id
RATE_WINDOW_S = 60.0
GLOBAL_RATE_LIMIT = 1200              # all callers together per window (extra guard, not in the contract: bounds the cost of random session ids)
MAX_SESSIONS = 200
SESSION_IDLE_S = 1800.0
MAX_INFLIGHT = 8                      # requests being handled at once; the next one gets 503
SOCKET_TIMEOUT_S = 15.0
SESSION_HEADER = "Mcp-Session-Id"
SESSION_RE = re.compile(r"^[0-9a-f]{32}$")
LOOPBACK_HOSTS = ("127.0.0.1", "localhost")
ERR_SESSION, ERR_RATE = -32001, -32029


class SlidingLimiter:
    """Sliding-window counter per key (logic of ``gateway/limits.Limiter.hit``, without IP tags)."""

    PRUNE_EVERY_S = 30.0

    def __init__(self):
        self._lock = threading.Lock()
        self._events: dict = {}
        self._last_prune = 0.0

    def hit(self, key: str, limit: int, window_s: float, now: float):
        """Record one event; ``None`` when allowed, else the ``Retry-After`` seconds (the event is not recorded then)."""
        with self._lock:
            if now - self._last_prune >= self.PRUNE_EVERY_S:
                self._last_prune = now
                for k in [k for k, q in self._events.items() if not q or now - q[-1] >= window_s]:
                    del self._events[k]
            q = self._events.setdefault(key, deque())
            while q and now - q[0] >= window_s:
                q.popleft()
            if len(q) >= limit:
                return max(1, math.ceil(q[0] + window_s - now))
            q.append(now)
            return None

    def forget(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)


class SessionStore:
    """One ``ToolContext`` per MCP session; sessions expire after ``SESSION_IDLE_S`` without a request."""

    def __init__(self, make_ctx, clock, max_sessions=MAX_SESSIONS, idle_s=SESSION_IDLE_S):
        self._make_ctx, self._clock, self.max_sessions, self.idle_s = make_ctx, clock, max_sessions, idle_s
        self._lock = threading.Lock()
        self._items: dict = {}

    def _purge(self, now: float) -> None:
        for sid in [s for s, (_c, last) in self._items.items() if now - last >= self.idle_s]:
            del self._items[sid]

    def create(self):
        """``(session_id, ctx)``, or ``None`` when ``max_sessions`` live sessions exist."""
        now = self._clock()
        with self._lock:
            self._purge(now)
            if len(self._items) >= self.max_sessions:
                return None
            sid = secrets.token_hex(16)
            ctx = self._make_ctx()
            self._items[sid] = (ctx, now)
            return sid, ctx

    def get(self, sid: str):
        now = self._clock()
        with self._lock:
            item = self._items.get(sid)
            if item is None or now - item[1] >= self.idle_s:
                self._items.pop(sid, None)
                return None
            self._items[sid] = (item[0], now)
            return item[0]

    def drop(self, sid: str) -> bool:
        with self._lock:
            return self._items.pop(sid, None) is not None

    def __len__(self) -> int:
        with self._lock:
            self._purge(self._clock())
            return len(self._items)


def _origin_key(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


class McpHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(self, address, kb_dir, allow_origins=(), scratch_dir=None, clock=time.monotonic):
        self.clock = clock
        self.kb_dir = Path(kb_dir)
        self.allow_origins = tuple(sorted({_origin_key(o) for o in allow_origins if o and o.strip()}))
        self.scratch = Path(scratch_dir) if scratch_dir else Path(tempfile.gettempdir())
        self.limiter = SlidingLimiter()
        self.sessions = SessionStore(self._new_ctx, clock)
        self.inflight = threading.BoundedSemaphore(MAX_INFLIGHT)
        self.counts: dict = {}
        self._counts_lock = threading.Lock()
        super().__init__(address, McpRequestHandler)
        port = self.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        for o in self.allow_origins:
            netloc = urlsplit(o).netloc
            if netloc:
                hosts.add(netloc)
                hosts.add(urlsplit(o).hostname or netloc)
        self.allowed_hosts = frozenset(h.lower() for h in hosts)

    def _new_ctx(self) -> ToolContext:
        """A fresh context: nothing is logged, and ``answer_dir`` (only ``check_answer`` could write there) is inside the disposable directory."""
        return ToolContext(answer_dir=self.scratch / f"session-{secrets.token_hex(4)}", log_calls=False, kb_dir=self.kb_dir)

    def count(self, key: str) -> None:
        with self._counts_lock:
            self.counts[key] = self.counts.get(key, 0) + 1

    def handle_error(self, request, client_address):        # never print the client address
        print("mcp_http: connection error", file=sys.stderr)


class McpRequestHandler(BaseHTTPRequestHandler):
    server_version = "hearthgauge-mcp"
    sys_version = ""
    timeout = SOCKET_TIMEOUT_S

    # ------------------------------------------------------------------ plumbing
    def log_message(self, *args):                           # the default log line holds the client IP
        pass

    def _send(self, status: int, obj, headers: dict | None = None, *, close: bool = False) -> None:
        body = b"" if obj is None else json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        self.send_response(status)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _fail(self, status: int, code: str, message: str, headers: dict | None = None) -> None:
        """HTTP-level refusal: ``{"error": {"code", "message"}}``. The body of the request, if any, is never read."""
        self.server.count(f"http_{status}")
        print(f"mcp_http: {status} {code}", file=sys.stderr)
        self._send(status, {"error": {"code": code, "message": message}}, headers, close=True)

    def _rpc_fail(self, status: int, rpc_code: int, message: str, data=None, headers: dict | None = None, req_id=None) -> None:
        self.server.count(f"http_{status}")
        print(f"mcp_http: {status} rpc{rpc_code}", file=sys.stderr)
        err = {"code": rpc_code, "message": message}
        if data is not None:
            err["data"] = data
        self._send(status, {"jsonrpc": "2.0", "id": req_id, "error": err}, headers, close=True)

    # ------------------------------------------------------------------ guards
    def _guard_origin(self) -> bool:
        srv = self.server
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in srv.allowed_hosts:
            self._fail(403, "host_not_allowed", "The Host header is not one this server answers to. Fix: call it as 127.0.0.1 or localhost, or list the public name with --allow-origin.")
            return False
        origin = self.headers.get("Origin")
        if origin is not None and _origin_key(origin) not in srv.allow_origins:
            self._fail(403, "origin_not_allowed", "Browser requests from this origin are refused. Fix: call the server from a non-browser client, or list the origin with --allow-origin.")
            return False
        return True

    def _rate(self, key: str) -> bool:
        srv = self.server
        now = srv.clock()
        wait = srv.limiter.hit(key, RATE_LIMIT, RATE_WINDOW_S, now)
        message = f"Rate limit: {RATE_LIMIT} requests per minute"
        if wait is None:
            wait = srv.limiter.hit("*", GLOBAL_RATE_LIMIT, RATE_WINDOW_S, now)
            message = "Rate limit: the server is receiving too many requests"
        if wait is None:
            return True
        self._rpc_fail(429, ERR_RATE, message, {"retry_after": wait}, {"Retry-After": str(wait)})
        return False

    # ------------------------------------------------------------------ verbs
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/healthz":
            if not self._guard_origin():
                return
            self.server.count("healthz")
            return self._send(200, {"ok": True, "profile": tools.PROFILE_READONLY})
        if path == "/mcp":
            return self._fail(405, "method_not_allowed", "This server has no event stream. Fix: use POST /mcp.", {"Allow": "POST, DELETE"})
        self._fail(404, "not_found", "Unknown path. Fix: use POST /mcp or GET /healthz.")

    def do_DELETE(self):
        if urlsplit(self.path).path != "/mcp":
            return self._fail(404, "not_found", "Unknown path. Fix: use POST /mcp.")
        if not self._guard_origin():
            return
        sid = self.headers.get(SESSION_HEADER) or ""
        if SESSION_RE.fullmatch(sid) and self.server.sessions.drop(sid):
            self.server.limiter.forget(sid)
            return self._send(204, None)
        self._rpc_fail(404, ERR_SESSION, "Unknown or expired session. Fix: send initialize again.")

    def do_PUT(self):
        self._fail(405, "method_not_allowed", "Fix: use POST /mcp.", {"Allow": "POST, DELETE"})

    do_PATCH = do_PUT

    def do_POST(self):
        srv = self.server
        if urlsplit(self.path).path != "/mcp":
            return self._fail(404, "not_found", "Unknown path. Fix: use POST /mcp.")
        if not self._guard_origin():
            return
        if not srv.inflight.acquire(blocking=False):
            return self._fail(503, "busy", "The server is busy. Fix: retry in a few seconds.", {"Retry-After": "2"})
        try:
            self._post()
        finally:
            srv.inflight.release()

    def _read_message(self) -> dict | None:
        """The JSON-RPC object of the request body; ``None`` once the refusal (HTTP error) has been sent."""
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return self._fail(415, "unsupported_media_type", "Only application/json is accepted. Fix: send Content-Type: application/json.")
        if self.headers.get("Transfer-Encoding"):
            return self._fail(411, "length_required", "Chunked bodies are not accepted. Fix: send a Content-Length header.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._fail(411, "length_required", "A Content-Length header is required. Fix: send the body with its length.")
        if length < 0:
            return self._fail(400, "bad_request", "Negative Content-Length. Fix: send the body with its real length.")
        if length > MAX_BODY_BYTES:
            return self._fail(413, "payload_too_large", f"The request body is larger than {MAX_BODY_BYTES} bytes. Fix: send a smaller message.")
        raw = self.rfile.read(length) if length else b""
        if len(raw) != length:
            return self._fail(400, "bad_request", "The request body is shorter than its Content-Length. Fix: resend it.")
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._rpc_fail(400, mcp_server.PARSE_ERROR, "parse error: not valid JSON")
        if not isinstance(msg, dict):
            return self._rpc_fail(400, mcp_server.INVALID_REQUEST, "invalid request: send one JSON-RPC object per request (no batch)")
        return msg

    def _post(self) -> None:
        srv = self.server
        sid = self.headers.get(SESSION_HEADER)
        ctx = None
        if sid is not None:
            ctx = srv.sessions.get(sid) if SESSION_RE.fullmatch(sid) else None
            if ctx is None:
                return self._rpc_fail(404, ERR_SESSION, "Unknown or expired session. Fix: send initialize again.")
        if not self._rate(sid or "anonymous"):
            return
        msg = self._read_message()
        if msg is None:
            return
        header_out: dict = {}
        if ctx is None:
            if msg.get("method") == "initialize":
                made = srv.sessions.create()
                if made is None:
                    return self._rpc_fail(503, ERR_SESSION, "Too many live sessions. Fix: retry in a few minutes.", headers={"Retry-After": "60"}, req_id=msg.get("id"))
                sid, ctx = made
                header_out[SESSION_HEADER] = sid
            else:
                ctx = srv._new_ctx()                              # a stateless call: a context that lives for this request only
        try:
            resp = mcp_server.handle_message(ctx, msg, tools.PROFILE_READONLY)
        except Exception as exc:       # noqa: BLE001 - never die on one message, never print its content
            print(f"mcp_http: internal {type(exc).__name__}", file=sys.stderr)
            return self._rpc_fail(500, mcp_server.INTERNAL_ERROR, f"internal error ({type(exc).__name__})", req_id=msg.get("id"))
        srv.count("rpc_" + str(msg.get("method") if isinstance(msg.get("method"), str) and len(msg.get("method")) < 40 else "other"))
        if resp is None:
            return self._send(202, None, header_out)
        self._send(200, resp, header_out)


# --------------------------------------------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------------------------------------------

def make_server(host: str = "127.0.0.1", port: int = 0, kb_dir=None, allow_origins=(), scratch_dir=None, clock=time.monotonic) -> McpHttpServer:
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"{host!r} is not a loopback address. Fix: listen on 127.0.0.1 and put the tunnel in front.")
    return McpHttpServer((host, port), kb_dir if kb_dir is not None else kb_readonly.default_kb_dir(tools.ROOT), allow_origins, scratch_dir, clock)


def _refuse(msg: str) -> int:
    print(f"ddo mcp http server: {msg}", file=sys.stderr)
    return 2


def _parse_listen(value: str):
    host, sep, port = value.rpartition(":")
    if not sep or not host or not port.isdigit() or not 0 <= int(port) <= 65535:
        raise ValueError(f"--listen must look like 127.0.0.1:18085, got {value!r}. Fix: pass HOST:PORT.")
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"--listen {host!r} is not a loopback address. Fix: use 127.0.0.1; the public side is the tunnel.")
    return host, int(port)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="python3 -m ddoagent.mcp_http", description="Read-only MCP server over HTTP (loopback only).")
    ap.add_argument("--listen", default=DEFAULT_LISTEN, help=f"HOST:PORT, loopback only (default {DEFAULT_LISTEN})")
    ap.add_argument("--kb-dir", default=None, help=f"directory of the public KB export (default ${kb_readonly.ENV_KB_DIR}, else web/kb)")
    ap.add_argument("--allow-origin", action="append", default=[], help="browser Origin (and Host name) accepted; repeatable. Default: none")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    problems = tools.preflight_env(profile=tools.PROFILE_READONLY)
    if problems:
        return _refuse("; ".join(problems))
    try:
        host, port = _parse_listen(args.listen)
    except ValueError as exc:
        return _refuse(str(exc))
    origins = list(args.allow_origin) + [o for o in os.environ.get("HEARTHGAUGE_MCP_ORIGINS", "").split(",") if o.strip()]
    kb_dir = Path(args.kb_dir) if args.kb_dir else kb_readonly.default_kb_dir(tools.ROOT)
    if not kb_dir.is_absolute():
        kb_dir = Path.cwd() / kb_dir
    for k in [k for k in os.environ if k.startswith("ANTHROPIC_")]:
        del os.environ[k]
    sys.dont_write_bytecode = True
    if str(tools.ROOT) not in sys.path:
        sys.path.insert(0, str(tools.ROOT))                        # service/ and ddoengine/ live next to ddoagent/
    scratch = Path(tempfile.mkdtemp(prefix="hearthgauge-mcp-"))
    tempfile.tempdir = str(scratch)                                # the importer's temporary files go there too
    try:
        server = make_server(host, port, kb_dir, origins, scratch)
    except OSError as exc:
        shutil.rmtree(scratch, ignore_errors=True)
        return _refuse(f"cannot listen on {args.listen}: {exc.strerror or exc}. Fix: pick a free port.")
    if not (kb_dir / "index.json").is_file():
        print(f"ddo mcp http server: warning: {kb_dir / 'index.json'} is missing; the KB tools answer kb_unavailable until the export exists.", file=sys.stderr)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    print(f"ddo mcp http server: profile readonly, listening on {host}:{server.server_address[1]}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
