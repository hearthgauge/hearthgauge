"""Modes, runtime flags and the loopback admin listener (03-api.md 5.9, 5.1 admin row, API-17).

Ops contract (never a public route):

* **Flag files.** ``$HEARTHGAUGE_FLAGS_DIR`` (default ``/etc/hearthgauge/flags``) holds empty files ``read_only``, ``cache_only``, ``kill``, ``answers_closed``, ``links_closed``; presence
  means on. The gateway looks at the directory at most once per second. ``python3 -I gateway/flags.py status|set NAME|clear NAME|clear-all``
  is the small CLI that creates and removes them (``hearthgaugectl`` and the takedown tool call it). It prints one JSON line, never anything else.
* **Maintenance mode.** ``HEARTHGAUGE_MODE=normal|paused|readonly|archived`` (environment, read at start).
* **Precedence**, highest first: ``kill`` (every route but ``/healthz`` answers 503 ``stopped``), ``HEARTHGAUGE_MODE`` ``archived``/``readonly``
  (503 ``unmaintained`` on the POST routes of ``GUARDED_ROUTES``), ``read_only`` (503 ``read_only`` on the same ones), ``cache_only`` (cache hits served, misses
  503 ``busy`` reason ``queue``), then ``paused`` (only a banner value in ``mode``). The effective value is reported by ``/v1/meta`` and ``/healthz``.
* **Admin listener.** ``127.0.0.1:8081`` (``HEARTHGAUGE_ADMIN_PORT``), one route ``GET /metrics.json``: counters and gauges, nothing per request.
  It has its own route table and is not part of the public table; it is never in the tunnel ingress.

Stdlib only; no relative import at module level, so the file also runs as a script.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional

FLAG_NAMES = ("read_only", "cache_only", "kill", "answers_closed", "links_closed")
MAINT_MODES = ("normal", "paused", "readonly", "archived")
#: The POST routes that read_only / HEARTHGAUGE_MODE refuse (``POST /v1/hit`` is a beacon and is not one of them).
GUARDED_ROUTES = frozenset({"POST /v1/report", "POST /v1/compare", "POST /v1/share", "POST /v1/pass", "POST /v1/answers", "POST /v1/bench", "POST /v1/links"})
KILL_EXEMPT = frozenset({"GET /healthz"})
FLAG_RECHECK_S = 1.0
ADMIN_ROUTES = {"GET /metrics.json": "metrics"}      # the admin listener's own table (tests/api/test_flags.py)


class Flags:
    """The flag directory, re-read at most once per ``interval`` seconds. A missing directory means no flag."""

    def __init__(self, directory: str, interval: float = FLAG_RECHECK_S, clock: Callable[[], float] = time.monotonic):
        self.dir, self.interval, self.clock = directory, interval, clock
        self._lock = threading.Lock()
        self._at = float("-inf")
        self._value: frozenset = frozenset()

    def active(self) -> frozenset:
        now = self.clock()
        with self._lock:
            if now - self._at >= self.interval:
                self._value = self._scan()
                self._at = now
            return self._value

    def _scan(self) -> frozenset:
        try:
            present = set(os.listdir(self.dir))
        except OSError:
            return frozenset()
        return frozenset(n for n in FLAG_NAMES if n in present)

    def refresh(self) -> frozenset:
        with self._lock:
            self._at = float("-inf")
        return self.active()

    def set(self, name: str) -> None:
        _check_flag(name)
        os.makedirs(self.dir, exist_ok=True)
        path = os.path.join(self.dir, name)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o640)
        os.close(fd)
        self.refresh()

    def clear(self, name: str) -> bool:
        _check_flag(name)
        try:
            os.unlink(os.path.join(self.dir, name))
            found = True
        except FileNotFoundError:
            found = False
        self.refresh()
        return found


def _check_flag(name: str) -> None:
    if name not in FLAG_NAMES:
        raise ValueError(f"unknown flag {name!r}")


def refusal(flags: frozenset, env_mode: str, route: str) -> Optional[str]:
    """The error code that ``route`` ("METHOD template") gets under the current flags and mode, or ``None``. Precedence of 5.9."""
    if "kill" in flags and route not in KILL_EXEMPT:
        return "stopped"
    if route in GUARDED_ROUTES:
        if env_mode in ("archived", "readonly"):
            return "unmaintained"
        if "read_only" in flags:
            return "read_only"
    return None


def effective_mode(flags: frozenset, env_mode: str) -> str:
    """``normal|cache_only|read_only|stopped|paused|readonly|archived`` (the value of ``mode`` in ``/v1/meta`` and ``/healthz``)."""
    if "kill" in flags:
        return "stopped"
    if env_mode in ("archived", "readonly"):
        return env_mode
    if "read_only" in flags:
        return "read_only"
    if "cache_only" in flags:
        return "cache_only"
    return "paused" if env_mode == "paused" else "normal"


# ------------------------------------------------------------------------------------------- request tallies for the admin metrics
class RequestStats:
    """Per-minute tallies of requests, 5xx answers and a few codes, kept 60 minutes in memory. No path, no address, nothing per request."""

    CODES = ("busy", "job_timeout", "rate_limited", "read_only", "unmaintained", "stopped")
    EVENTS = ("pass_issued", "pass_degraded")      # passes given: ``pass_degraded`` is the Turnstile fail-open (siteverify unreachable)

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._minutes: dict = {}

    def note(self, status: int, code: Optional[str]) -> None:
        minute = int(self.clock() // 60)
        with self._lock:
            row = self._minutes.setdefault(minute, {"requests": 0, "status_5xx": 0})
            row["requests"] += 1
            if status >= 500:
                row["status_5xx"] += 1
            if code in self.CODES:
                row[code] = row.get(code, 0) + 1
            for old in [m for m in self._minutes if m < minute - 60]:
                del self._minutes[old]

    def event(self, name: str) -> None:
        minute = int(self.clock() // 60)
        with self._lock:
            row = self._minutes.setdefault(minute, {"requests": 0, "status_5xx": 0})
            row[name] = row.get(name, 0) + 1

    def window(self, seconds: int) -> dict:
        first = int(self.clock() // 60) - (seconds // 60) + 1
        out = {"requests": 0, "status_5xx": 0}
        out.update({c: 0 for c in self.CODES + self.EVENTS})
        with self._lock:
            for minute, row in self._minutes.items():
                if minute >= first:
                    for k, v in row.items():
                        out[k] = out.get(k, 0) + v
        return out


def build_metrics(app) -> dict:
    """Body of ``GET /metrics.json`` (gauges and counters; the counters hold no address, no build hash, no name)."""
    flags = app.flags.active()
    return {
        "ts": int(time.time()), "release_id": app.release.release_id, "access_mode": app.cfg.access_mode,
        "mode": app.effective_mode(), "flags": sorted(flags),
        "gauges": {"queue_depth": app.spool.queue_depth(), "workers_alive": app.spool.workers_alive(),
                   "jobs_pending": app.jobs.pending(), "cpu_used_ms": int(app.breaker.used_ms()), "cpu_tripped": app.breaker.tripped(),
                   "visitors_in_memory": app.visitors.size(), "limiter_windows": app.limiter.size()},
        "requests_15m": app.stats.window(900), "requests_1h": app.stats.window(3600),
        "counters": app.store.counters(7),
        "answers": answers_metrics(app),
    }


def answers_metrics(app) -> dict:
    """Numbers of ``answers.db`` for the metrics (no id, no nickname, no answer); a fault in the file only shows as ``db_ok: false``."""
    out = {"state": app.answers_state(), "db_ok": False}
    if not app.answers.exists():
        out["db_ok"] = True
        out.update(rows=0, counters={})
        return out
    try:
        out.update(app.answers.stats(7), db_ok=True)
    except Exception:  # noqa: BLE001 - a metrics read must never fail on a faulty answers file
        out.update(rows=None, counters={})
    return out


class _AdminHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "gateway-admin"
    sys_version = ""
    timeout = 5

    def log_message(self, fmt, *args):
        pass

    def _reply(self, status: int, body: dict) -> None:
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _go(self, method: str) -> None:
        path = self.path.split("?", 1)[0]
        slot = ADMIN_ROUTES.get(f"{method} {path}")
        if slot is None:
            self._reply(404, {"error": {"code": "not_found"}})
            return
        try:
            self._reply(200, build_metrics(self.server.app))
        except Exception as exc:  # noqa: BLE001 - request boundary: answer 500 with the class name only, never exception text
            self._reply(500, {"error": {"code": "internal_error", "kind": exc.__class__.__name__}})

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")

    do_PUT = do_DELETE = do_PATCH = do_POST


class AdminServer(ThreadingHTTPServer):
    """Loopback only (refused otherwise), a few threads, read-only: it changes nothing. ``address`` is for tests (port 0)."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, app, address=None):
        host, port = address or ("127.0.0.1", app.cfg.admin_port)
        if host not in ("127.0.0.1", "::1"):
            raise ValueError("the admin listener binds to loopback only")
        if port == app.cfg.listen_port and port:
            raise ValueError("the admin listener must not use the public port")
        self.app = app
        super().__init__((host, port), _AdminHandler)


# ------------------------------------------------------------------------------------------- CLI
USAGE = "usage: flags.py status | set NAME | clear NAME | clear-all   (NAME: read_only, cache_only, kill, answers_closed, links_closed)"


def main(argv=None, env=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    env = os.environ if env is None else env
    flags = Flags(env.get("HEARTHGAUGE_FLAGS_DIR", "/etc/hearthgauge/flags") or "/etc/hearthgauge/flags")
    cmd = argv[0] if argv else ""
    try:
        if cmd == "status" and len(argv) == 1:
            pass
        elif cmd in ("set", "clear") and len(argv) == 2:
            if argv[1] not in FLAG_NAMES:
                raise ValueError(f"unknown flag {argv[1]!r}")
            flags.set(argv[1]) if cmd == "set" else flags.clear(argv[1])
        elif cmd == "clear-all" and len(argv) == 1:
            for n in FLAG_NAMES:
                flags.clear(n)
        else:
            sys.stderr.write(f"error {USAGE}\nFix: use one of the listed commands.\n")
            return 2
    except ValueError as exc:
        sys.stderr.write(f"error {exc}\nFix: use read_only, cache_only or kill.\n")
        return 2
    except OSError as exc:
        sys.stderr.write(f"error the flag directory is not writable ({exc.__class__.__name__})\nFix: run as the ops user and check HEARTHGAUGE_FLAGS_DIR.\n")
        return 73
    active = flags.refresh()
    print(json.dumps({"flags": sorted(active), "mode": effective_mode(active, env.get("HEARTHGAUGE_MODE", "normal"))}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
