"""File spool between the gateway and the workers (03-api.md 5.3, decision D3). Shared by gateway, worker and tests. Stdlib only.

Layout under the spool root: ``tmp/ queue/ work/<worker id>/ out/``.

* Job file ``queue/<19-digit ns timestamp>-<job id>.job`` (``...-<job id>.lvl.job`` for the leveling lane: the lane is readable from the name, so a
  worker decides without opening the file): one JSON header line, ``\\n``, then the raw body bytes.
  Written in ``tmp/`` with ``O_CREAT|O_EXCL`` mode 0660, then ``rename`` into ``queue/`` (atomic on one filesystem).
* A worker claims a job with ``os.rename(queue/X, work/<id>/X)``, reads it, and EMPTIES the file at once (the build bytes leave the disk;
  the empty file stays as the "running" marker the gateway looks for until the result exists).
* Result ``out/<job>.json`` is written in ``tmp/`` then renamed. The gateway reads and unlinks it.
Nothing here logs or keeps job bodies.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from typing import Callable, NamedTuple, Optional
import contextlib

SUBDIRS = ("tmp", "queue", "work", "out")
HEADER_MAX = 4096
KINDS = ("report", "compare", "health")
JOB_RE = re.compile(r"^j_[a-z2-7]{26}$")
NAME_RE = re.compile(r"^(\d{19})-(j_[a-z2-7]{26})(\.lvl)?\.job$")      # group 3 = the leveling lane (a long job), see ``Spool.claim``
LANES = ("fast", "leveling")
ALIVE_MAX_S = 10.0         # a work directory whose heartbeat is older than this is a dead worker: its marker does not count as a running job
STALE_S = 120
ORPHAN_OUT_S = 300
ALIVE_FILE = ".alive"


class SpoolError(Exception):
    pass


def new_job_id() -> str:
    """``j_`` + 26 base32 characters (128 random bits), lower case."""
    return "j_" + base64.b32encode(os.urandom(16)).decode("ascii").rstrip("=").lower()


def new_handle_id() -> str:
    """128-bit random base32 (26 chars) handle id, bearer capability (decision D6). Same alphabet as job ids, no prefix."""
    return base64.b32encode(os.urandom(16)).decode("ascii").rstrip("=").lower()


class Claimed(NamedTuple):
    job: str
    name: str
    header: dict
    body: bytes
    path: str          # path of the (now empty) marker file, removed by finish()


class Spool:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.tmp, self.queue, self.work, self.out = (os.path.join(self.root, d) for d in SUBDIRS)
        self._reported: set = set()                  # results delivered whose file could not be unlinked

    # ------------------------------------------------------------------ setup
    def ensure(self, mode: int = 0o2770) -> None:
        """Create the directories group-writable with the setgid bit, so that entries inherit the group of the spool root (ddospool)."""
        for d in (self.root, self.tmp, self.queue, self.work, self.out):
            os.makedirs(d, exist_ok=True)
            with contextlib.suppress(PermissionError):
                os.chmod(d, mode)

    def wait_for_dirs(self, seconds: float = 30.0) -> bool:
        """A worker that starts before the gateway polls for the directories (5.8)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if all(os.path.isdir(d) for d in (self.queue, self.work, self.out, self.tmp)):
                return True
            time.sleep(0.2)
        return False

    def cleanup_stale(self, max_age_s: float = STALE_S, now: Optional[float] = None) -> int:
        """Gateway start: remove only files older than ``max_age_s`` (a restart during a deploy must not drop running jobs)."""
        now = time.time() if now is None else now
        n = 0
        for d in (self.queue, self.work, self.out, self.tmp):
            for dirpath, _dirs, files in os.walk(d):
                for f in files:
                    if f == ALIVE_FILE:
                        continue
                    p = os.path.join(dirpath, f)
                    try:
                        if now - os.stat(p).st_mtime > max_age_s:
                            os.unlink(p)
                            n += 1
                    except OSError:
                        pass
        return n

    # ------------------------------------------------------------------ gateway side
    def enqueue(self, job: str, kind: str, body: bytes, *, release_id: str, options: Optional[dict] = None,
                lane: str = "fast", enq_ts: Optional[float] = None) -> str:
        if kind not in KINDS:
            raise SpoolError(f"unknown job kind {kind!r}")
        if not JOB_RE.match(job):
            raise SpoolError("bad job id")
        header = {"v": 1, "job": job, "kind": kind, "lane": lane, "release_id": release_id, "options": options or {},
                  "bytes": len(body), "enq_ts": time.time() if enq_ts is None else enq_ts}
        line = json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
        if len(line) > HEADER_MAX:
            raise SpoolError("job header larger than 4 KB")
        if lane not in LANES:
            raise SpoolError(f"unknown lane {lane!r}")
        name = f"{time.time_ns():019d}-{job}{'.lvl' if lane == 'leveling' else ''}.job"
        tmp_path = os.path.join(self.tmp, name)
        fd = os.open(tmp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
        try:
            with contextlib.suppress(PermissionError):
                os.fchmod(fd, 0o660)
            with os.fdopen(fd, "wb") as fh:
                fh.write(line + b"\n" + body)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
            raise
        final = os.path.join(self.queue, name)
        os.rename(tmp_path, final)
        return final

    def queue_depth(self) -> int:
        try:
            return sum(1 for e in os.scandir(self.queue) if e.name.endswith(".job"))
        except FileNotFoundError:
            return 0

    def queued_jobs(self) -> list:
        """Job ids in the queue, oldest first (position = index)."""
        try:
            names = sorted(e.name for e in os.scandir(self.queue))
        except FileNotFoundError:
            return []
        return [m.group(2) for m in map(NAME_RE.match, names) if m]

    def running_jobs(self) -> set:
        """Jobs whose file left ``queue/`` and sits in a worker's ``work/<id>/`` and has no result yet."""
        out = set()
        try:
            for w in os.scandir(self.work):
                if not w.is_dir():
                    continue
                for e in os.scandir(w.path):
                    m = NAME_RE.match(e.name)
                    if m:
                        out.add(m.group(2))
        except FileNotFoundError:
            pass
        return out

    def drop_marker(self, job: str) -> int:
        """Unlink the work marker(s) of a job the dispatcher gave up on (its worker died), so ``running_jobs`` stops counting it."""
        n = 0
        try:
            for w in os.scandir(self.work):
                if not w.is_dir():
                    continue
                for e in os.scandir(w.path):
                    m = NAME_RE.match(e.name)
                    if m and m.group(2) == job:
                        with contextlib.suppress(OSError):
                            os.unlink(e.path)
                            n += 1
        except FileNotFoundError:
            pass
        return n

    def workers_alive(self, max_age_s: float = 5.0, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        n = 0
        try:
            for w in os.scandir(self.work):
                try:
                    if w.is_dir() and now - os.stat(os.path.join(w.path, ALIVE_FILE)).st_mtime <= max_age_s:
                        n += 1
                except OSError:
                    pass
        except FileNotFoundError:
            pass
        return n

    def collect(self, known: Callable[[str], bool], now: Optional[float] = None) -> list:
        """Read and unlink every result in ``out/``; returns ``[(job, dict)]``. Results nobody waits for are deleted after 5 minutes."""
        now = time.time() if now is None else now
        done = []
        try:
            entries = list(os.scandir(self.out))
        except FileNotFoundError:
            return done
        for e in entries:
            if not e.name.endswith(".json"):
                continue
            job = e.name[:-5]
            p = e.path
            if known(job):
                if job in self._reported:
                    # delivered earlier but the unlink failed: never report it twice, retry the unlink
                    try:
                        os.unlink(p)
                        self._reported.discard(job)
                    except FileNotFoundError:
                        self._reported.discard(job)          # removed by someone else: nothing left to track
                    except OSError:
                        pass
                    continue
                try:
                    with open(p, "rb") as fh:
                        data = json.loads(fh.read().decode("utf-8"))
                except FileNotFoundError:
                    continue
                except (OSError, ValueError):
                    data = {"ok": False, "job": job, "error": {"code": "internal_error", "message": "Unreadable worker result.",
                                                                 "fix": "Try again; if it repeats, report the request id."}}
                try:
                    os.unlink(p)
                except FileNotFoundError:
                    pass
                except OSError:
                    self._reported.add(job)              # the result is valid: deliver it once, keep trying to remove the file
                if isinstance(data, dict):
                    done.append((job, data))
            else:
                try:
                    if now - os.stat(p).st_mtime > ORPHAN_OUT_S:
                        os.unlink(p)
                        self._reported.discard(job)
                except OSError:
                    pass
        return done

    # ------------------------------------------------------------------ worker side
    def worker_dir(self, worker_id: str) -> str:
        d = os.path.join(self.work, str(worker_id))
        os.makedirs(d, exist_ok=True)
        return d

    def heartbeat(self, worker_id: str) -> None:
        p = os.path.join(self.worker_dir(worker_id), ALIVE_FILE)
        try:
            with open(p, "a"):
                pass
            os.utime(p, None)
        except OSError:
            pass

    def _leveling_running_elsewhere(self, worker_id: str) -> bool:
        """True when another LIVE worker holds a leveling job (its work marker keeps the ``.lvl`` name until the result is written)."""
        now = time.time()
        try:
            for w in list(os.scandir(self.work)):
                if not w.is_dir() or w.name == str(worker_id):
                    continue
                try:
                    if now - os.stat(os.path.join(w.path, ALIVE_FILE)).st_mtime > ALIVE_MAX_S:
                        continue
                    if any((m := NAME_RE.match(n)) and m.group(3) for n in os.listdir(w.path)):
                        return True
                except OSError:
                    continue
        except FileNotFoundError:
            pass
        return False

    def _plain_waiting(self) -> bool:
        try:
            return any((m := NAME_RE.match(n)) and not m.group(3) for n in os.listdir(self.queue))
        except FileNotFoundError:
            return False

    def claim(self, worker_id: str) -> Optional[Claimed]:
        """Claim the oldest job. ``FileNotFoundError`` on the rename means another worker won: try the next one.

        Lane rule: a leveling job is long (4 to 30 s against about 1 s), so at most one worker takes one while a plain job waits. A worker
        skips a queued leveling job only when (a) another live worker is running a leveling job and (b) a plain job is waiting; otherwise the
        order is plain FIFO, so a leveling job is never starved (the oldest job is always taken by the first free worker, and a running leveling
        job ends within the worker alarm). Two workers that claim a leveling job at the same instant both re-check after the rename: the one
        that sees the other's marker puts its job back untouched (before reading it)."""
        wdir = self.worker_dir(worker_id)
        try:
            names = sorted(e.name for e in os.scandir(self.queue))
        except FileNotFoundError:
            return None
        skip_leveling = None                                 # computed once, only when a leveling job is met
        for name in names:
            m = NAME_RE.match(name)
            if not m:
                continue
            leveling = bool(m.group(3))
            if leveling:
                if skip_leveling is None:
                    skip_leveling = self._leveling_running_elsewhere(worker_id) and self._plain_waiting()
                if skip_leveling:
                    continue
            dst = os.path.join(wdir, name)
            try:
                os.rename(os.path.join(self.queue, name), dst)
            except FileNotFoundError:
                continue
            if leveling and self._leveling_running_elsewhere(worker_id) and self._plain_waiting():
                try:
                    os.rename(dst, os.path.join(self.queue, name))     # lost the race: give the job back, nothing was read or emptied
                    skip_leveling = True
                    continue
                except OSError:
                    pass                                              # cannot give it back: run it
            raw = b""
            try:
                with open(dst, "rb") as fh:
                    raw = fh.read()
            finally:
                try:
                    with open(dst, "wb"):          # empty the file: the bytes leave the disk now, the marker stays
                        pass
                except OSError:
                    pass
            try:
                header, body = parse_job(raw)
            except SpoolError:
                header, body = {"job": m.group(2), "kind": None, "bad_header": True}, b""
            header.setdefault("job", m.group(2))
            if header["job"] != m.group(2):
                header = {"job": m.group(2), "kind": None, "bad_header": True}
                body = b""
            return Claimed(m.group(2), name, header, body, dst)
        return None

    def write_result(self, job: str, result: dict) -> str:
        if not JOB_RE.match(job):
            raise SpoolError("bad job id")
        data = json.dumps(result, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        tmp_path = os.path.join(self.tmp, f"{job}.result.{os.getpid()}")
        final = os.path.join(self.out, f"{job}.json")
        try:
            fd = os.open(tmp_path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o660)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.rename(tmp_path, final)
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)                  # never leak the temp file of a failed write
            raise
        return final

    def finish(self, claimed: Claimed) -> None:
        with contextlib.suppress(OSError):
            os.unlink(claimed.path)


def parse_job(raw: bytes):
    """-> ``(header, body)``; ``SpoolError`` when the header line is missing, too long, not JSON, or inconsistent."""
    nl = raw.find(b"\n", 0, HEADER_MAX + 1)
    if nl < 0:
        raise SpoolError("job header missing or longer than 4 KB")
    try:
        header = json.loads(raw[:nl].decode("utf-8"))
    except ValueError:
        raise SpoolError("job header is not JSON") from None
    if not isinstance(header, dict) or header.get("v") != 1:
        raise SpoolError("job header version unsupported")
    if header.get("kind") not in KINDS or not isinstance(header.get("job"), str) or not JOB_RE.match(header["job"]):
        raise SpoolError("job header fields invalid")
    body = raw[nl + 1:]
    if header.get("bytes") != len(body):
        raise SpoolError("job body length does not match the header")
    return header, body
