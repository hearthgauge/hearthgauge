"""Turnstile verification and the stateless HMAC pass (03-api.md D13, 5.1 ``POST /v1/pass``). Stdlib only.

Cloudflare Turnstile facts taken from the Cloudflare Turnstile documentation (server-side validation and testing pages), as of 2026-11-21:
  * siteverify: ``POST https://challenges.cloudflare.com/turnstile/v0/siteverify``, form or JSON body, fields ``secret`` and ``response``
    (required), ``remoteip`` and ``idempotency_key`` (optional); JSON answer ``success``, ``error-codes``, ``challenge_ts``, ``hostname``.
  * a token is at most 2048 characters, valid 300 s, single use (a replay answers ``timeout-or-duplicate``; detection is eventually consistent).
  * no documented siteverify rate limit; Cloudflare advises rate limiting your own endpoints (the pass bucket does it).
  * test secrets: ``1x0000000000000000000000000000000AA`` always succeeds, ``2x...AA`` always fails, ``3x...AA`` answers a duplicate error.
    Their answers do not carry the hostname of the page (a dummy value or none), so the hostname check is skipped for a test secret
    (:func:`is_test_secret`), and only then.
  * ``hostname`` is the host the visitor solved the challenge on. With allowed origins configured it must be the host of one of them: a token
    solved on another site (the sitekey is public) is a FAIL, and so is an answer without the field (a real success always has it).
  * ``idempotency_key`` is not sent: it only lets the same token be validated twice, and this client never retries a token (an unreachable
    siteverify gives a degraded pass, and the visitor solves a fresh challenge when asked again).
The secret is an owner secret read from the ``turnstile_secret`` credential; tests use :class:`FakeVerifier` and never reach the network.

A pass is ``base64url(payload).base64url(HMAC-SHA256(pass_key, payload))``, payload ``{"e": expiry, "d": degraded, "t": caller tag}``.
It is not stored anywhere. The caller tag is ``HMAC(pass_key, IP/64)`` (stable across the UTC day rotation of the limiter salt).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import NamedTuple, Optional

from .limits import mask_ip

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TOKEN_MAX = 2048
PASS_TTL_S = 600
PASS_MAX = 512


_TEST_SECRET = re.compile(r"[123]x0{20,}[A-Za-z0-9]{0,4}")


def is_test_secret(secret: str) -> bool:
    """One of Cloudflare's documented dummy secrets (``1x00...AA``, ``2x00...AA``, ``3x00...AA``)."""
    return bool(_TEST_SECRET.fullmatch(secret or ""))


def origin_hosts(origins) -> tuple:
    """Lower-case host names of exact origins (``https://site.example:8443`` -> ``site.example``), for the Turnstile hostname check."""
    return tuple(sorted({(urllib.parse.urlsplit(o).hostname or "").lower() for o in origins} - {""}))


class Verdict:
    OK, FAIL, ERROR = "ok", "fail", "error"      # ERROR = siteverify unreachable or answering garbage -> degraded pass


class TurnstileVerifier:
    """Real siteverify client. ``verify`` returns a :class:`Verdict` value and never raises."""

    def __init__(self, secret: str, url: str = SITEVERIFY_URL, timeout_s: float = 5.0, allowed_hosts=()):
        self._secret, self.url, self.timeout_s = secret, url, timeout_s
        self.allowed_hosts = tuple(h.lower() for h in allowed_hosts)

    def verify(self, token: str) -> str:
        data = urllib.parse.urlencode({"secret": self._secret, "response": token}).encode()
        req = urllib.request.Request(self.url, data=data, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                body = json.loads(resp.read(65536).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return Verdict.ERROR if exc.code >= 500 else Verdict.FAIL
        except Exception:  # noqa: BLE001 - network, TLS, decoding or JSON failure: the verifier answers ERROR, never raises
            return Verdict.ERROR
        if not isinstance(body, dict) or "success" not in body:
            return Verdict.ERROR
        if body["success"] is True:
            if self.allowed_hosts and not is_test_secret(self._secret):
                host = body.get("hostname")
                if not isinstance(host, str) or host.lower() not in self.allowed_hosts:
                    return Verdict.FAIL                   # solved on another site, or no hostname in the answer
            return Verdict.OK
        codes = body.get("error-codes") or []
        return Verdict.ERROR if "internal-error" in codes else Verdict.FAIL


class FakeVerifier:
    """Test double: the verdict comes from the token (``ok``, ``fail``, anything else = ``error``) or a fixed ``verdict``."""

    def __init__(self, verdict: Optional[str] = None):
        self.verdict, self.calls = verdict, []

    def verify(self, token: str) -> str:
        self.calls.append(token)
        if self.verdict:
            return self.verdict
        return {"ok": Verdict.OK, "fail": Verdict.FAIL}.get(token, Verdict.ERROR)


class OffVerifier:
    """``HEARTHGAUGE_TURNSTILE=off`` (staging only): every token passes."""

    def verify(self, token: str) -> str:
        return Verdict.OK


class Pass(NamedTuple):
    degraded: bool
    expires: int


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class PassSigner:
    def __init__(self, key: bytes, ttl_s: int = PASS_TTL_S):
        if not key:
            raise ValueError("empty pass key")
        self._key, self.ttl_s = key, ttl_s

    def ip_tag(self, ip: Optional[str]) -> str:
        return hmac.new(self._key, b"ip\0" + mask_ip(ip).encode(), hashlib.sha256).hexdigest()[:16]

    def _sig(self, payload: bytes) -> bytes:
        return hmac.new(self._key, b"pass\0" + payload, hashlib.sha256).digest()

    def issue(self, ip: Optional[str], degraded: bool, now: Optional[float] = None) -> tuple:
        """-> ``(pass string, expires unix seconds)``."""
        now = time.time() if now is None else now
        exp = int(now) + self.ttl_s
        payload = json.dumps({"e": exp, "d": 1 if degraded else 0, "t": self.ip_tag(ip)}, separators=(",", ":"), sort_keys=True).encode()
        return _b64(payload) + "." + _b64(self._sig(payload)), exp

    def verify(self, value: Optional[str], ip: Optional[str], now: Optional[float] = None) -> Optional[Pass]:
        """-> :class:`Pass` or ``None`` (missing, malformed, tampered, expired, or another network tag). Constant-time signature compare."""
        now = time.time() if now is None else now
        if not value or len(value) > PASS_MAX or value.count(".") != 1:
            return None
        try:
            p64, s64 = value.split(".")
            payload, sig = _unb64(p64), _unb64(s64)
            data = json.loads(payload.decode("utf-8"))
        except ValueError:                 # bad base64, bad UTF-8 and bad JSON are all ValueError
            return None
        if not hmac.compare_digest(sig, self._sig(payload)) or not isinstance(data, dict):
            return None
        exp, tag = data.get("e"), data.get("t")
        if not isinstance(exp, int) or isinstance(exp, bool) or now >= exp:
            return None
        if not isinstance(tag, str) or not hmac.compare_digest(tag.encode(), self.ip_tag(ip).encode()):
            return None
        return Pass(degraded=bool(data.get("d")), expires=exp)
