"""``GET /v1/servers``: which game worlds are open (docs/tools-api.md). Stdlib only.

The game's own addresses are read, the ones its launcher uses: the list of worlds, then one status per world. Nothing runs by itself: a
round starts when a visitor asks and the last one is :data:`EVERY_S` old, one round at a time, so the game sees a round every two minutes
at most and none when nobody looks. A world that did not answer is ``online: None``, never ``False``.

The reading of the two documents follows yourddo (MIT, ``src/shared/serverStatus``), see THIRD-PARTY-NOTICES.md."""
from __future__ import annotations

import datetime
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Callable, Optional
from xml.etree import ElementTree as ET

BASE = "https://gls.ddo.com/GLS.DataCenterServer/"
AGENT = "Hearthgauge/1.0 (+https://hearthgauge.app)"
EVERY_S = 120                  # between two rounds
LIST_EVERY_S = 86400           # the list of worlds changes a few times a year
FRESH_S = 900                  # an older reading is not shown: the visitor waits for the new one
WAIT_S = 6.0                   # how long a visitor waits when there is nothing recent to show
TIMEOUT_S = 5.0
MAX_BYTES = 262144
MAX_WORLDS = 20
TAG_RE = re.compile(r"\[(old|us|eu)\]", re.IGNORECASE)
KEY_RE = re.compile(r"[0-9A-Za-z.:_-]{1,64}")
#: who may log in to a world, as its status lists them; three of these or more: the world is open to players
ROLES = frozenset({"TurbineEmployee", "TurbineVIP", "StormreachLimited", "StormreachStandard", "StormreachGuest", "StormreachEUPre",
                   "2021PlayersCouncil", "StreamerPreview"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ARG002 - the address is fixed: an answer that sends elsewhere is a failure
        return None


def fetch(path: str) -> bytes:
    """One document of the game's status service. Raises on any failure."""
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(urllib.request.Request(BASE + path, headers={"User-Agent": AGENT}), timeout=TIMEOUT_S) as resp:
        body = resp.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("too long")
    return body


def _root(body: bytes) -> ET.Element:
    if b"<!" in body:                    # no document type, so no entity to expand
        raise ValueError("unexpected markup")
    return ET.fromstring(body)


def read_list(body: bytes) -> list:
    """``[{name, region, key}]`` of the worlds one can play on, in the launcher's order; the retired ones (``[Old]``) are left out."""
    centre = next((d for d in _root(body).iter("DatacenterStruct") if (d.findtext("KeyName") or "").strip().upper() == "DDO"), None)
    rows = []
    for world in centre.iter("World") if centre is not None else ():
        title = (world.findtext("Name") or "").strip()
        tags = {t.lower() for t in TAG_RE.findall(title)}
        name = " ".join(TAG_RE.sub(" ", title).split())[:60]
        key = (urllib.parse.parse_qs(urllib.parse.urlsplit((world.findtext("StatusServerUrl") or "").strip()).query).get("s") or [""])[0]
        order = (world.findtext("Order") or "").strip()
        if name and "old" not in tags and KEY_RE.fullmatch(key):
            rows.append((int(order) if order.isdecimal() else 999, name, "US" if "us" in tags else "EU" if "eu" in tags else "", key))
    if not rows:
        raise ValueError("no world")
    return [{"name": n, "region": r, "key": k} for _o, n, r, k in sorted(rows)[:MAX_WORLDS]]


def read_status(body: bytes) -> Optional[bool]:
    """Open to players or not; None when the document does not say who may log in."""
    root = _root(body)
    roles = root.findtext("allow_billing_role") if root.tag == "Status" else None
    if roles is None:
        return None
    return len(ROLES & {r.strip() for r in roles.split(",")}) >= 3


class Worlds:
    """The last reading, and the rounds that renew it."""

    def __init__(self, fetch: Callable[[str], bytes] = fetch, clock: Callable[[], float] = time.time, log: Callable = lambda **kw: None):
        self._fetch, self._clock, self._log = fetch, clock, log
        self._lock = threading.Lock()
        self._list: list = []
        self._listed = self._tried = float("-inf")
        self._rows: Optional[list] = None
        self._read = float("-inf")
        self._round: Optional[threading.Thread] = None

    def current(self, wait_s: float = WAIT_S) -> Optional[list]:
        """The worlds as the route answers them; None when the list could not be read yet or lately."""
        with self._lock:
            now = self._clock()
            if self._round is None and now - self._tried >= EVERY_S:
                self._tried = now
                self._round = threading.Thread(target=self._run, name="worlds", daemon=True)
                self._round.start()
            running, recent = self._round, now - self._read < FRESH_S
        if running is not None and not recent:
            running.join(wait_s)
        with self._lock:
            return self._rows if self._clock() - self._read < FRESH_S else None

    def _run(self) -> None:
        try:
            now = self._clock()
            if not self._list or now - self._listed >= LIST_EVERY_S:
                try:
                    self._list, self._listed = read_list(self._fetch("Datacenters.xml")), now
                except Exception as exc:  # noqa: BLE001 - network, XML or content: the list of before is kept
                    self._log(event="worlds_list_failed", level="warning", error=exc.__class__.__name__)
            rows = [self._world(w) for w in self._list]
            with self._lock:
                if rows:
                    self._rows, self._read = rows, self._clock()
        finally:
            with self._lock:
                self._round = None

    def _world(self, world: dict) -> dict:
        try:
            online = read_status(self._fetch("StatusServer.aspx?" + urllib.parse.urlencode({"s": world["key"]})))
        except Exception:  # noqa: BLE001 - no answer says nothing about the world
            online = None
        at = datetime.datetime.fromtimestamp(self._clock(), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"name": world["name"], "region": world["region"], "online": online, "checked_at": at}
