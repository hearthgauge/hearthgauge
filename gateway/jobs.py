"""In-memory job table and the dispatcher thread (03-api.md 5.3, decision D10). API-5 extends this with single-flight and the CPU breaker.

The gateway never keeps build bytes: ``submit`` hands them to the spool and drops them. Stdlib only.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from . import spool as spool_mod

KEEP_DONE_S = 600          # a finished job can be polled for 10 minutes (5.1)
# workbench results are 100 to 500 KB and the page asks again when it needs one: they leave memory soon
KEEP_BENCH_S = 60          # a finished workbench job that nobody fetched
DELIVERED_GRACE_S = 10     # after a poll fetched it, in case that answer was lost
KEEP_BENCH_MAX = 32        # finished workbench results held at once; the oldest goes first
KEEP_FILES_MAX = 4         # of which downloads of a build file (up to 4 MB each)
EWMA_ALPHA = 0.2
SERVICE_FAILURES = frozenset({"busy", "job_timeout", "internal_error"})     # the service failed, not the visitor: the free follow-up is given back (once)


class Busy(Exception):
    """The spool queue is full (503 ``busy``, reason ``queue``)."""

    def __init__(self, retry_after: int):
        super().__init__("queue full")
        self.retry_after = retry_after


class Job:
    __slots__ = ("id", "kind", "state", "event", "result", "created", "started", "finished", "key", "tag", "primary", "followers", "handle", "joined", "release_id", "refund", "lane", "low", "charged", "ttl")

    def __init__(self, job_id: str, kind: str, key: Optional[str] = None, tag: Optional[str] = None):
        self.id, self.kind, self.key, self.tag = job_id, kind, key, tag
        self.primary: Optional["Job"] = None       # set on a single-flight follower: the job that really runs
        self.followers: list = []
        self.handle: Optional[str] = None          # report jobs: this caller's own handle id, minted at completion
        self.joined = False
        self.release_id: Optional[str] = None
        self.lane = "fast"                         # spool lane: "leveling" for a report with that option, "bench" or "rank" for the workbench
        self.charged = ()                          # workbench: the hourly counts it took from, given back when it leaves the line
        self.low = False                           # rank lane: a job the page asked for by itself, served after what visitors asked for
        self.ttl = KEEP_BENCH_S if kind == "bench" else KEEP_DONE_S     # seconds a finished job stays in memory
        self.refund = None                         # callable(): gives back the free follow-up of this caller when the service itself failed the job
        self.state = "queued"
        self.event = threading.Event()
        self.result: Optional[dict] = None
        self.created = time.monotonic()
        self.started: Optional[float] = None
        self.finished: Optional[float] = None


class JobTable:
    def __init__(self, spool: spool_mod.Spool, *, queue_limit: int = 64, job_wall_s: float = 40.0, log=None, workers: int = 1, on_done=None):
        self.spool = spool
        self.queue_limit = queue_limit
        self.job_wall_s = job_wall_s
        self.log = log or (lambda **kw: None)
        self.workers = max(1, workers)
        self._jobs: dict = {}
        self._inflight: dict = {}                      # single-flight: key -> the primary Job (5.7)
        self._lock = threading.Lock()
        self._submit_lock = threading.Lock()
        self.on_done = on_done                         # callable(job, result, primary: bool), runs before waiters wake
        self.ewma_job_s = 1.0
        self.last_job_done: Optional[float] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_reconcile = 0.0

    # ------------------------------------------------------------------ submit / lookup
    def retry_after(self) -> int:
        depth = self.spool.queue_depth(ranks=False)
        alive = max(1, self.spool.workers_alive() or self.workers)
        return max(2, min(60, -(-int(depth * self.ewma_job_s * 1000) // (alive * 1000))))

    def submit(self, kind: str, body: bytes, *, release_id: str, options: Optional[dict] = None, key: Optional[str] = None,
               tag: Optional[str] = None, gate=None, refund=None, lane: Optional[str] = None, low: bool = False) -> Job:
        """Enqueue a job, or with a ``key`` join the job already running for that key (single-flight: one worker run, one job id per caller).

        ``gate`` is called (under the submit lock, only when a NEW job would be enqueued) before the queue check; it may raise ``ApiError``
        (the CPU breaker). A joiner skips both the gate and the queue limit: it adds no work.
        """
        lane = lane or ("leveling" if kind == "report" and (options or {}).get("leveling") else "fast")
        with self._submit_lock:
            if key is not None:
                with self._lock:
                    primary = self._inflight.get(key)
                    if primary is not None:
                        job = Job(spool_mod.new_job_id(), kind, key, tag)
                        job.release_id = release_id
                        job.refund = refund
                        job.lane = lane
                        job.primary, job.joined, job.state, job.started = primary, True, primary.state, primary.started
                        primary.followers.append(job)
                        self._jobs[job.id] = job
                        return job
            if gate is not None:
                gate()
            if lane != "rank" and self.spool.queue_depth(ranks=False) >= self.queue_limit:      # ranks: bounded by their caller's gate (rank_waiting)
                raise Busy(self.retry_after())
            job = Job(spool_mod.new_job_id(), kind, key, tag)
            job.release_id = release_id
            job.refund = refund
            job.lane, job.low = lane, low
            with self._lock:
                self._jobs[job.id] = job
                if key is not None:
                    self._inflight[key] = job
            try:
                self.spool.enqueue(job.id, kind, body, release_id=release_id, options=options, lane=lane, low=low)
            except BaseException:
                with self._lock:
                    self._jobs.pop(job.id, None)
                    if key is not None and self._inflight.get(key) is job:
                        del self._inflight[key]
                raise
            return job

    def inflight_for(self, tag: str, kind: Optional[str] = None) -> int:
        """Jobs of this caller still queued or running (followers included): the per-caller concurrency counter."""
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.tag == tag and j.state in ("queued", "running") and (kind is None or j.kind == kind))

    def active(self, kind: str, lane: str, tag: Optional[str] = None) -> list:
        """The queued and running jobs of one kind and lane, of one caller or of everybody."""
        with self._lock:
            return [j for j in self._jobs.values() if j.kind == kind and j.lane == lane and (tag is None or j.tag == tag) and j.state in ("queued", "running")]

    def cancel(self, job: Job) -> bool:
        """Forget a workbench job that has not started. False when it runs or has ended: it goes its way."""
        if job.kind != "bench" or job.state != "queued" or not self.spool.cancel(job.id):
            return False
        job.result = {"ok": False, "job": job.id, "kind": job.kind, "error": {"code": "not_found"}}
        job.state, job.finished = "error", time.monotonic()
        self.discard(job)
        job.event.set()                                    # the visitor's next request may be waiting for this one
        return True

    def discard(self, job: Job) -> None:
        """Forget a finished job whose answer was sent."""
        with self._lock:
            self._jobs.pop(job.id, None)

    def delivered(self, job: Job) -> None:
        """A poll fetched a finished workbench job: keep it a few seconds more, no longer."""
        if job.kind == "bench" and job.finished is not None:
            job.ttl = min(job.ttl, time.monotonic() - job.finished + DELIVERED_GRACE_S)

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def position(self, job: Job) -> int:
        """Jobs ahead of it: queued ones before it plus running ones (5.7); 0 for a job that is itself running. For a rank: the ranks ahead,
        since they have a line of their own and short jobs do not hold it up."""
        job = job.primary or job
        if job.lane == "rank":
            return self.spool.ranks_ahead(job.id)
        queued = self.spool.queued_jobs()
        if job.id not in queued:
            return 0                                       # running (or finished): nothing is ahead of it
        return queued.index(job.id) + len(self.spool.running_jobs())

    def pending(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.state in ("queued", "running"))

    # ------------------------------------------------------------------ dispatcher
    def _complete(self, job: Job, result: dict) -> None:
        with self._lock:                                   # no new follower can attach once the primary is out of ``_inflight``
            if job.key is not None and self._inflight.get(job.key) is job:
                del self._inflight[job.key]
            group = [job] + list(job.followers)
        now = time.monotonic()
        self.last_job_done = time.time()
        if result.get("ok") and job.kind != "bench":          # Retry-After of reports is not pulled down by short workbench jobs
            wall = result.get("wall_ms")
            if isinstance(wall, (int, float)):
                self.ewma_job_s = (1 - EWMA_ALPHA) * self.ewma_job_s + EWMA_ALPHA * (wall / 1000.0)
        for member in group:
            member_result = result
            if self.on_done is not None:
                try:
                    self.on_done(member, result, member is job)
                except Exception as exc:  # noqa: BLE001 - a store failure must not leave a waiter hanging
                    self.log(event="on_done_failed", level="error", error=exc.__class__.__name__, job=member.id)
                    member_result = {"ok": False, "job": member.id, "kind": member.kind,
                                     "error": {"code": "internal_error", "message": "Unexpected failure.",
                                               "fix": "Try again; report the request id if it repeats."}}
            member.result = member_result
            member.state = "done" if member_result.get("ok") else "error"
            member.finished = now
            if member.state == "error" and member.refund is not None and ((member_result.get("error") or {}).get("code") or "internal_error") in SERVICE_FAILURES:
                try:
                    member.refund()
                except Exception as exc:  # noqa: BLE001 - a refund failure must not leave a waiter hanging
                    self.log(event="refund_failed", level="error", error=exc.__class__.__name__, job=member.id)
            member.event.set()
        if job.kind == "bench":
            with self._lock:
                done = [j for j in self._jobs.values() if j.kind == "bench" and j.state in ("done", "error")]
                done.sort(key=lambda j: j.finished or now)
                files = [j for j in done if (j.result or {}).get("file_name")]
                for old in done[:max(0, len(done) - KEEP_BENCH_MAX)] + files[:max(0, len(files) - KEEP_FILES_MAX)]:
                    self._jobs.pop(old.id, None)

    def tick(self, now: Optional[float] = None) -> None:
        """One dispatcher cycle: collect results, mark running jobs, time out stuck ones, prune old ones."""
        mono = time.monotonic() if now is None else now
        for job_id, result in self.spool.collect(lambda j: self.get(j) is not None):
            job = self.get(job_id)
            if job is not None and job.state in ("queued", "running"):
                self._complete(job, result)
        running = self.spool.running_jobs()
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            if job.primary is not None:
                if job.state in ("done", "error") and job.finished is not None and mono - job.finished > job.ttl:
                    with self._lock:
                        self._jobs.pop(job.id, None)
                continue                                   # followers are settled with their primary
            if job.state == "queued" and job.id in running:
                job.state, job.started = "running", mono
                for f in list(job.followers):
                    f.state, f.started = "running", mono
            elif (job.state == "running" and job.started is not None and self.job_wall_s                        # 0 = no wall limit
                  and mono - job.started > self.job_wall_s * (spool_mod.RANK_WALL_FACTOR if job.lane == "rank" else 1.0)):
                self.log(event="worker_stuck", job=job.id, kind=job.kind, level="error")
                self.spool.drop_marker(job.id)             # a dead worker never runs finish(): the marker would inflate position() for good
                self._complete(job, {"ok": False, "job": job.id, "kind": job.kind,
                                     "error": {"code": "job_timeout", "message": "The calculation took too long and was stopped.",
                                               "fix": "Try again; if it repeats, report the request id."}})
            elif job.state in ("done", "error") and job.finished is not None and mono - job.finished > job.ttl:
                with self._lock:
                    self._jobs.pop(job.id, None)

    def start(self, poll_ms: int = 20) -> None:
        def loop():
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception as exc:  # noqa: BLE001 - the dispatcher must never die
                    self.log(event="dispatcher_error", level="error", error=exc.__class__.__name__)
                self._stop.wait(poll_ms / 1000.0)
        self._thread = threading.Thread(target=loop, name="dispatcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
