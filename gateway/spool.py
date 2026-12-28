"""File spool between the gateway and the workers (03-api.md 5.3, decision D3). Shared by gateway, worker and tests. Stdlib only.

Layout under the spool root: ``tmp/ queue/ work/<worker id>/ out/``.

* Job file ``queue/<19-digit ns timestamp>-<job id>.job`` (``.lvl.job`` for the leveling lane, ``.bch.job`` for a workbench state, ``.rnk.job``
  for a workbench rank, ``.scn.job`` for one nobody clicked for: the lane is readable from the name, so a worker decides without opening the file): one JSON header line, ``\\n``, then the raw body bytes.
  Written in ``tmp/`` with ``O_CREAT|O_EXCL`` mode 0660, then ``rename`` into ``queue/`` (atomic on one filesystem).
* A worker claims a job with ``os.rename(queue/X, work/<id>/X)``, reads it, and EMPTIES the file at once (the build bytes leave the disk;
  the empty file stays as the "running" marker the gateway looks for until the result exists).
* Result ``out/<job>.json`` is written in ``tmp/`` then renamed. The gateway reads and unlinks it.
Nothing here logs or keeps job bodies.
"""
from __future__ import annotations

import base64
import fcntl
import json
import os
import re
import time
from typing import Callable, NamedTuple, Optional
import contextlib

SUBDIRS = ("tmp", "queue", "work", "out")
HEADER_MAX = 4096
KINDS = ("report", "compare", "health", "bench")
JOB_RE = re.compile(r"^j_[a-z2-7]{26}$")
NAME_RE = re.compile(r"^(\d{19})-(j_[a-z2-7]{26})(\.lvl|\.bch|\.rnk|\.scn)?\.job$")      # group 3 = the lane, see ``Spool.claim``
LANE_SUFFIX = {"fast": "", "leveling": ".lvl", "bench": ".bch", "rank": ".rnk"}
LANES = tuple(LANE_SUFFIX)
SCAN_SUFFIX = ".scn"                 # a job of the rank lane the page asks for by itself (``low``)
RANK_SUFFIXES = (".rnk", SCAN_SUFFIX)
SLOW_SUFFIXES = (".lvl", *RANK_SUFFIXES)    # long jobs (4 to 30 s)
BENCH_SUFFIXES = (".bch", *RANK_SUFFIXES)   # workbench jobs
PLAIN_PATIENCE_S = 5.0     # workbench states go first, except before a job that has already waited this long
RANK_PATIENCE_S = 5.0      # a rank that has waited this long keeps the free worker from starting a younger leveling job
RANK_TURN_S = 10.0         # a rank goes before waiting workbench states only when none has run for this long: a long line of ranks must not hold up every change of gear
SCAN_PATIENCE_S = 90.0     # a scan goes after everything a visitor asked for, until it has waited this long (the page gives up after 120 s in one place)
#: a rank stops itself on a CPU budget (17 s), so on a loaded machine its wall time is longer than a report's: the worker's alarm and
#: the gateway's wall limit of the rank lane are this many times the usual ones
RANK_WALL_FACTOR = 2.0
RANK_FILE = ".rank"        # at the spool root, touched when a rank starts and ends
LOCK_FILE = ".claim.lock"  # at the spool root: two workers cannot both decide to start a long job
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
                lane: str = "fast", low: bool = False, enq_ts: Optional[float] = None) -> str:
        """Write a job file. ``low``: a job of the rank lane that goes after what visitors asked for (``_claim_order``)."""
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
        if low and lane != "rank":
            raise SpoolError("only a job of the rank lane can be low")
        name = f"{time.time_ns():019d}-{job}{SCAN_SUFFIX if low else LANE_SUFFIX[lane]}.job"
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

    def queue_depth(self, ranks: bool = True) -> int:
        """Queued jobs; without ``ranks``, those of the rank lane are left out (they have a line and a bound of their own)."""
        try:
            return sum(1 for e in os.scandir(self.queue) if e.name.endswith(".job") and (ranks or not e.name.endswith(tuple(x + ".job" for x in RANK_SUFFIXES))))
        except FileNotFoundError:
            return 0

    def cancel(self, job: str) -> bool:
        """Take a job out of the queue. False when a worker already has it (its rename and this unlink cannot both succeed)."""
        try:
            for name in os.listdir(self.queue):
                m = NAME_RE.match(name)
                if m and m.group(2) == job:
                    os.unlink(os.path.join(self.queue, name))
                    return True
        except FileNotFoundError:
            pass
        return False

    def queued_jobs(self) -> list:
        """Job ids in the queue, in the order they are taken (position = index)."""
        try:
            names = self._claim_order(e.name for e in os.scandir(self.queue))
        except FileNotFoundError:
            return []
        return [m.group(2) for m in map(NAME_RE.match, names) if m]

    def _rank_ran_lately(self) -> bool:
        try:
            return time.time() - os.stat(os.path.join(self.root, RANK_FILE)).st_mtime < RANK_TURN_S
        except OSError:
            return False

    def _note_rank(self) -> None:
        p = os.path.join(self.root, RANK_FILE)
        with contextlib.suppress(OSError):
            os.close(os.open(p, os.O_CREAT | os.O_WRONLY, 0o660))
            os.utime(p, None)

    def _claim_order(self, names) -> list:
        """Oldest first, with the workbench states ahead of every job that has waited less than ``PLAIN_PATIENCE_S`` and of every rank for
        ``RANK_TURN_S`` after one ran, and the scans behind everything until they have waited ``SCAN_PATIENCE_S``."""
        lane = {n: m.group(3) for n in sorted(names) if (m := NAME_RE.match(n))}
        now = time.time_ns()
        limit, scan_limit = now - int(PLAIN_PATIENCE_S * 1e9), now - int(SCAN_PATIENCE_S * 1e9)
        states = [n for n in lane if lane[n] == ".bch"]
        scans = [n for n in lane if lane[n] == SCAN_SUFFIX and int(n[:19]) >= scan_limit]
        rest = [n for n in lane if lane[n] != ".bch" and not (lane[n] == SCAN_SUFFIX and int(n[:19]) >= scan_limit)]
        if not states:
            return rest + scans
        lately = any(lane[n] in RANK_SUFFIXES for n in rest) and self._rank_ran_lately()
        first = [n for n in rest if int(n[:19]) < limit and not (lately and lane[n] in RANK_SUFFIXES)]
        return first + states + [n for n in rest if n not in first] + scans

    def ranks_ahead(self, job: str) -> int:
        """Jobs of the rank lane served before this one: those before it in the queue and the running one. 0 when it is not queued."""
        try:
            line = [m.group(2) for m in map(NAME_RE.match, self._claim_order(e.name for e in os.scandir(self.queue))) if m.group(3) in RANK_SUFFIXES]
        except FileNotFoundError:
            return 0
        return line.index(job) + int(self._running_elsewhere("", RANK_SUFFIXES, but=job)) if job in line else 0      # it may start right now: never ahead of itself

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
        """True when another LIVE worker holds a long job, leveling or rank (its work marker keeps the lane in its name until the result is written)."""
        return self._running_elsewhere(worker_id, SLOW_SUFFIXES)

    def _running_elsewhere(self, worker_id: str, suffixes: tuple, but: str = "") -> bool:
        """True when another live worker holds a job of one of these lanes, ``but`` apart."""
        now = time.time()
        try:
            for w in list(os.scandir(self.work)):
                if not w.is_dir() or w.name == str(worker_id):
                    continue
                try:
                    if now - os.stat(os.path.join(w.path, ALIVE_FILE)).st_mtime > ALIVE_MAX_S:
                        continue
                    if any((m := NAME_RE.match(n)) and m.group(3) in suffixes and m.group(2) != but for n in os.listdir(w.path)):
                        return True
                except OSError:
                    continue
        except FileNotFoundError:
            pass
        return False

    def _plain_waiting(self) -> bool:
        try:
            return any((m := NAME_RE.match(n)) and m.group(3) not in SLOW_SUFFIXES for n in os.listdir(self.queue))
        except FileNotFoundError:
            return False

    def _report_waiting(self) -> bool:
        """An upload, comparison or health job is queued (the plain lane, which every worker may take)."""
        try:
            return any((m := NAME_RE.match(n)) and m.group(3) is None for n in os.listdir(self.queue))
        except FileNotFoundError:
            return False

    @contextlib.contextmanager
    def _long_job_lock(self):
        fd = os.open(os.path.join(self.root, LOCK_FILE), os.O_CREAT | os.O_RDWR, 0o660)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)             # closing releases the lock

    def claim(self, worker_id: str) -> Optional[Claimed]:
        """Claim the next job. ``FileNotFoundError`` on the rename means another worker won: try the next one.

        Order: ``_claim_order`` (workbench states first). While another live worker runs a workbench job, this one takes no second one as
        long as an upload is waiting: a visitor's heavy gear cannot hold every worker. Long jobs: a leveling job is skipped only when (a) another live worker is
        running a long job and (b) a short job is waiting, so it is never starved. A rank is skipped whenever another live worker is
        running a long job: one rank at a time on the server, and the other worker stays free for short jobs. Once a skipped rank has
        waited ``RANK_PATIENCE_S`` (a scan: ``SCAN_PATIENCE_S``), younger leveling jobs are skipped too while a leveling job runs, so the next long slot
        goes to the rank; while a rank runs they are not, or a leveling job would wait for the whole line of ranks. The check and the
        rename of a long job are done under one lock."""
        wdir = self.worker_dir(worker_id)
        try:
            names = self._claim_order(e.name for e in os.scandir(self.queue))
        except FileNotFoundError:
            return None
        skip_leveling = None                                 # computed once, only when a leveling job is met
        rank_due = False                                     # an older rank is waiting for the running long job to end
        for name in names:
            m = NAME_RE.match(name)
            suffix = m.group(3)
            dst = os.path.join(wdir, name)
            if suffix in BENCH_SUFFIXES and self._running_elsewhere(worker_id, BENCH_SUFFIXES) and self._report_waiting():
                continue
            with (self._long_job_lock() if suffix in SLOW_SUFFIXES else contextlib.nullcontext()):
                if suffix == ".lvl":
                    if skip_leveling is None:
                        skip_leveling = self._leveling_running_elsewhere(worker_id) and self._plain_waiting()
                    if skip_leveling or (rank_due and self._running_elsewhere(worker_id, (".lvl",))):
                        continue
                elif suffix in RANK_SUFFIXES and self._leveling_running_elsewhere(worker_id):
                    rank_due = rank_due or int(name[:19]) < time.time_ns() - int((RANK_PATIENCE_S if suffix == ".rnk" else SCAN_PATIENCE_S) * 1e9)
                    continue
                try:
                    os.rename(os.path.join(self.queue, name), dst)
                except FileNotFoundError:
                    continue
                if suffix == ".lvl" and self._leveling_running_elsewhere(worker_id) and self._plain_waiting():
                    try:
                        os.rename(dst, os.path.join(self.queue, name))     # lost the race: give the job back, nothing was read or emptied
                        skip_leveling = True
                        continue
                    except OSError:
                        pass                                              # cannot give it back: run it
                if suffix in RANK_SUFFIXES:
                    self._note_rank()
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
        if (m := NAME_RE.match(claimed.name)) and m.group(3) in RANK_SUFFIXES:
            self._note_rank()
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
