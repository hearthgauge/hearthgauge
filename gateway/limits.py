"""Rate limits, caller tags and the daily CPU breaker (03-api.md 5.7). Memory only: IPs are never written anywhere.

* Caller tag: ``HMAC(daily salt, IP/64)[:16]``; the salt is random at start and rotated at 00:00 UTC.
* Sliding windows per ``(bucket, tag)`` (an hour or a day; the salt rotation at 00:00 UTC also ends a visitor's day windows); ``Retry-After`` = seconds until the oldest event leaves the window (minimum 1).
* The CPU breaker counts cache-miss CPU seconds per UTC day and trips at the configured budget; with a leveling budget it keeps two
  counters, so leveling can never use up the plain share.
Every method takes ``now`` (seconds) so tests never sleep. Stdlib only.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
import os
import threading
import time
from collections import deque
from typing import Optional

HOUR_S = 3600
DAY_S = 86400
PRUNE_EVERY_S = 60
FOLLOWUP_TTL_S = 900          # the page asks for leveling right after the first result
FOLLOWUP_MAX = 20000


def mask_ip(raw: Optional[str]) -> str:
    """IPv4 as is, IPv6 truncated to its /64; anything unparseable or missing is ``unknown`` (one shared bucket)."""
    if not raw:
        return "unknown"
    try:
        ip = ipaddress.ip_address(raw.strip())
    except ValueError:
        return "unknown"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address) + "/64"
    return str(ip)


def day_index(now: float) -> int:
    return int(now // 86400)


class Limiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._events: dict = {}
        self._windows: dict = {}                 # (bucket, tag) -> its window in seconds (the prune keeps a day window a day)
        self._salt = os.urandom(16)
        self._salt_day: Optional[int] = None
        self._last_prune = 0.0
        self._analyses: dict = {}                # (tag, analysis id) -> {exp, taken, given_back}: charged analyses whose leveling follow-up is still free

    # ------------------------------------------------------------------ tags
    def tag(self, ip: Optional[str], now: Optional[float] = None) -> str:
        now = time.time() if now is None else now
        with self._lock:
            d = day_index(now)
            if self._salt_day is None:
                self._salt_day = d
            elif d != self._salt_day:            # 00:00 UTC: new salt, old windows keyed by old tags die at the next prune
                self._salt, self._salt_day = os.urandom(16), d
            salt = self._salt
        return hmac.new(salt, mask_ip(ip).encode(), hashlib.sha256).hexdigest()[:16]

    # ------------------------------------------------------------------ windows
    def hit(self, bucket: str, tag: str, limit: int, window_s: float = HOUR_S, now: Optional[float] = None) -> Optional[int]:
        """Record one event; returns ``None`` when allowed or the ``Retry-After`` seconds when over ``limit`` (the event is NOT recorded then)."""
        now = time.time() if now is None else now
        with self._lock:
            self._prune(now)
            q = self._events.setdefault((bucket, tag), deque())
            self._windows[(bucket, tag)] = window_s
            while q and now - q[0] >= window_s:
                q.popleft()
            if len(q) >= limit:
                return max(1, math.ceil(q[0] + window_s - now))
            q.append(now)
            return None

    def hit_all(self, tag: str, charges, now: Optional[float] = None):
        """All-or-nothing charge of several buckets (``[(bucket, limit, window_s)]``): when one is over its limit nothing is recorded.
        Returns ``None`` when allowed, else ``(bucket, retry_after_s)`` of the refusing bucket whose wait is the longest."""
        now = time.time() if now is None else now
        with self._lock:
            self._prune(now)
            refused = None
            qs = []
            for bucket, limit, window_s in charges:
                q = self._events.setdefault((bucket, tag), deque())
                self._windows[(bucket, tag)] = window_s
                while q and now - q[0] >= window_s:
                    q.popleft()
                if limit <= 0:
                    retry = int(window_s)
                elif len(q) >= limit:
                    retry = max(1, math.ceil(q[0] + window_s - now))
                else:
                    qs.append(q)
                    continue
                if refused is None or retry > refused[1]:
                    refused = (bucket, retry)
            if refused is None:
                for q in qs:
                    q.append(now)
            return refused

    def used(self, bucket: str, tag: str, window_s: float = HOUR_S, now: Optional[float] = None) -> int:
        """Events of ``(bucket, tag)`` inside the window, without recording one."""
        now = time.time() if now is None else now
        with self._lock:
            q = self._events.get((bucket, tag))
            return sum(1 for t in q if now - t < window_s) if q else 0

    def refund(self, tag: str, buckets) -> None:
        """Take back the latest event of each bucket: the service refused or failed a request it had already charged."""
        with self._lock:
            for bucket in buckets:
                q = self._events.get((bucket, tag))
                if q:
                    q.pop()

    # ------------------------------------------------------------------ follow-ups
    def note_analysis(self, tag: str, analysis: str, now: Optional[float] = None) -> None:
        """Remember that ``tag`` paid for ``analysis``: one leveling follow-up of it is free for ``FOLLOWUP_TTL_S``.
        The table is bounded; when it is full nothing is remembered, so the follow-up is charged like any request (closed by default)."""
        now = time.time() if now is None else now
        with self._lock:
            if len(self._analyses) >= FOLLOWUP_MAX:
                for k in [k for k, e in self._analyses.items() if e["exp"] <= now]:
                    del self._analyses[k]
            if len(self._analyses) < FOLLOWUP_MAX:
                self._analyses[(tag, analysis)] = {"exp": now + FOLLOWUP_TTL_S, "taken": False, "given_back": False}

    def take_analysis(self, tag: str, analysis: str, now: Optional[float] = None) -> bool:
        """True once per noted analysis (the mark is consumed): the caller already paid, do not charge again."""
        now = time.time() if now is None else now
        with self._lock:
            e = self._analyses.get((tag, analysis))
            if e is None or e["taken"] or e["exp"] <= now:
                return False
            e["taken"] = True
            return True

    def give_back_analysis(self, tag: str, analysis: str, now: Optional[float] = None) -> bool:
        """The service itself failed the follow-up (busy, job_timeout, internal error): give the mark back so an honest retry is not charged.
        Once per charge: a mark that was already given back is not given back again, so one charge never buys more than two attempts."""
        now = time.time() if now is None else now
        with self._lock:
            e = self._analyses.get((tag, analysis))
            if e is None or not e["taken"] or e["given_back"] or e["exp"] <= now:
                return False
            e["taken"], e["given_back"] = False, True
            return True

    def _prune(self, now: float) -> None:
        if now - self._last_prune < PRUNE_EVERY_S:
            return
        self._last_prune = now
        for k in [k for k, q in self._events.items() if not q or now - q[-1] >= max(self._windows.get(k, HOUR_S), HOUR_S)]:
            del self._events[k]
            self._windows.pop(k, None)

    def size(self) -> int:
        with self._lock:
            return len(self._events)


class CpuMeter:
    """CPU milliseconds used per visitor tag over a sliding window: a limit on requests alone lets one visitor send only dear ones.
    Memory only; entries older than a day are dropped."""

    def __init__(self):
        self._events: dict = {}
        self._lock = threading.Lock()
        self._last_prune = 0.0

    def add(self, tag: str, ms: float, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            if now - self._last_prune >= HOUR_S:
                self._last_prune = now
                for k in [k for k, q in self._events.items() if now - q[-1][0] >= DAY_S]:
                    del self._events[k]
            q = self._events.setdefault(tag, deque())
            while q and now - q[0][0] >= DAY_S:
                q.popleft()
            q.append((now, max(0.0, float(ms))))

    def retry_after(self, tag: str, limit_s: float, window_s: float, now: Optional[float] = None) -> Optional[int]:
        """None while the tag used less than ``limit_s`` seconds in the window (or there is no limit); else the seconds to wait."""
        if limit_s <= 0:
            return None
        now = time.time() if now is None else now
        with self._lock:
            inside = [(t, ms) for t, ms in self._events.get(tag, ()) if now - t < window_s]
        over = sum(ms for _t, ms in inside) - limit_s * 1000.0
        if over < 0:
            return None
        for t, ms in inside:                      # oldest first: wait until enough of them has left the window
            over -= ms
            if over < 0:
                break
        return max(1, math.ceil(t + window_s - now))


class Slots:
    """Concurrent holders: at most ``total`` in all and ``per_key`` for one key (0 = no cap). Memory only; a key's entry goes when its count is 0.

    ``take`` returns a :class:`Held` or the reason of the refusal (``"total"`` or ``"key"``); ``Held.release`` is safe to call twice.
    """

    def __init__(self, total: int = 0, per_key: int = 0):
        self.total, self.per_key = total, per_key
        self._lock = threading.Lock()
        self._n = 0
        self._by_key: dict = {}

    def take(self, key: Optional[str]):
        with self._lock:
            if self.total > 0 and self._n >= self.total:
                return "total"
            if key is not None and self.per_key > 0 and self._by_key.get(key, 0) >= self.per_key:
                return "key"
            self._n += 1
            if key is not None:
                self._by_key[key] = self._by_key.get(key, 0) + 1
        return Held(self, key)

    def _give(self, key: Optional[str]) -> None:
        with self._lock:
            self._n -= 1
            if key is not None:
                left = self._by_key.get(key, 1) - 1
                if left > 0:
                    self._by_key[key] = left
                else:
                    self._by_key.pop(key, None)

    def held(self) -> int:
        with self._lock:
            return self._n


class Held:
    def __init__(self, slots: Slots, key: Optional[str]):
        self._slots, self._key, self._done = slots, key, False
        self._lock = threading.Lock()

    def release(self) -> None:
        with self._lock:
            if self._done:
                return
            self._done = True
        self._slots._give(self._key)


class CpuBreaker:
    """Daily cache-miss CPU budget (ms). ``add`` after each computed job; ``tripped`` before enqueueing a miss.

    With ``bench_budget_s`` the workbench (lane ``bench``) has a counter and a budget of its own, on top of ``budget_s``; without it
    a bench job counts as plain.

    Without ``leveling_budget_s`` there is one budget for everything. With it the budget is split: leveling jobs (lane ``leveling``) count
    against their own ``leveling_budget_s``, everything else (lane ``plain``) against ``budget_s - leveling_budget_s``; neither can use
    the other's share, so a day of leveling cannot starve plain analyses (and the other way round).
    """

    def __init__(self, budget_s: float, seed_ms: int = 0, now: Optional[float] = None, leveling_budget_s: Optional[float] = None,
                 leveling_seed_ms: int = 0, bench_budget_s: Optional[float] = None, bench_seed_ms: int = 0):
        self.budget_ms = budget_s * 1000.0
        self.split = leveling_budget_s is not None
        self.leveling_budget_ms = leveling_budget_s * 1000.0 if self.split else 0.0
        self.plain_budget_ms = self.budget_ms - self.leveling_budget_ms
        self._lock = threading.Lock()
        self._day = day_index(time.time() if now is None else now)
        self._ms = float(seed_ms)                  # plain lane (everything when not split)
        self._lms = float(leveling_seed_ms) if self.split else 0.0
        self.bench_budget_ms = None if bench_budget_s is None else bench_budget_s * 1000.0
        self._bms = float(bench_seed_ms) if bench_budget_s is not None else 0.0

    def _roll(self, now: float) -> None:
        d = day_index(now)
        if d != self._day:
            self._day, self._ms, self._lms, self._bms = d, 0.0, 0.0, 0.0

    def _is_leveling(self, lane: str) -> bool:
        return self.split and lane == "leveling"

    def _is_bench(self, lane: str) -> bool:
        return self.bench_budget_ms is not None and lane == "bench"

    def add(self, ms: float, now: Optional[float] = None, lane: str = "plain") -> None:
        with self._lock:
            self._roll(time.time() if now is None else now)
            if self._is_bench(lane):
                self._bms += max(0.0, float(ms))
            elif self._is_leveling(lane):
                self._lms += max(0.0, float(ms))
            else:
                self._ms += max(0.0, float(ms))

    def tripped(self, now: Optional[float] = None, lane: str = "plain") -> bool:
        with self._lock:
            self._roll(time.time() if now is None else now)
            if self._is_bench(lane):
                return self._bms >= self.bench_budget_ms
            if self._is_leveling(lane):
                return self._lms >= self.leveling_budget_ms
            return self._ms >= self.plain_budget_ms

    def used_ms(self, now: Optional[float] = None, lane: Optional[str] = None) -> float:
        """CPU used today: all lanes together, or one lane (``plain`` / ``leveling`` / ``bench``)."""
        with self._lock:
            self._roll(time.time() if now is None else now)
            if lane is None:
                return self._ms + self._lms + self._bms
            if self._is_bench(lane):
                return self._bms
            return self._lms if self._is_leveling(lane) else self._ms
