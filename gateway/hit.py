"""Visitor beacon ``POST /v1/hit`` (03-api.md 5.14, API-17): a count of distinct visitors per UTC day, with no address kept anywhere.

The visitor key is ``HMAC(daily random salt, network prefix | User-Agent)`` (IPv4 as is, IPv6 cut to its /64: ``limits.mask_ip``). Only the
first 16 bytes of the key go into an in-memory set (cap 200,000, then the visit is counted as ``visitors_capped``). At 00:00 UTC the set and
the salt are dropped, so yesterday's keys cannot be recomputed even from memory. Nothing is written to the database but the daily counter;
nothing is logged. ``DNT: 1`` and ``Sec-GPC: 1`` are not counted (the handler checks them before calling :meth:`VisitorCounter.note`).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
from typing import Optional

from .limits import day_index, mask_ip

CAP = 200_000
UA_MAX = 256


class VisitorCounter:
    def __init__(self, cap: int = CAP):
        self.cap = cap
        self._lock = threading.Lock()
        self._day: Optional[int] = None
        self._salt = os.urandom(32)
        self._seen: set = set()

    def note(self, ip: Optional[str], user_agent: Optional[str], now: Optional[float] = None) -> str:
        """-> ``"new"`` (first visit of this visitor today), ``"known"`` or ``"capped"`` (the set is full, the visit is counted apart)."""
        now = time.time() if now is None else now
        ua = (user_agent or "")[:UA_MAX]
        with self._lock:
            d = day_index(now)
            if d != self._day:                                  # 00:00 UTC: drop the set and the salt
                self._day, self._salt, self._seen = d, os.urandom(32), set()
            key = hmac.new(self._salt, (mask_ip(ip) + "|" + ua).encode("utf-8", "replace"), hashlib.sha256).digest()[:16]
            if key in self._seen:
                return "known"
            if len(self._seen) >= self.cap:
                return "capped"
            self._seen.add(key)
            return "new"

    def size(self) -> int:
        with self._lock:
            return len(self._seen)
