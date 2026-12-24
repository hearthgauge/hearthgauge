"""Spool protocol (03-api.md 5.3): atomic enqueue, claim race, orphan cleanup, header limits, stale-only start-up cleaning."""
import json
import os
import threading
import time
import unittest
from unittest import mock

from gateway import spool as sp
from tests.api.helpers import tmpdir


def make():
    s = sp.Spool(str(tmpdir("apitest-spool-") / "spool"))
    s.ensure()
    return s


class Enqueue(unittest.TestCase):
    def test_enqueue_writes_header_line_and_body_atomically(self):
        s = make()
        job = sp.new_job_id()
        path = s.enqueue(job, "report", b"<xml/>\x00\xffbody", release_id="r1", options={"scenario": "P0"})
        self.assertEqual(os.path.dirname(path), s.queue)
        self.assertEqual(os.listdir(s.tmp), [])                       # nothing left in tmp/
        with open(path, "rb") as fh:
            raw = fh.read()
        header, body = sp.parse_job(raw)
        self.assertEqual(body, b"<xml/>\x00\xffbody")
        self.assertEqual((header["v"], header["job"], header["kind"], header["lane"], header["release_id"], header["bytes"]),
                         (1, job, "report", "fast", "r1", len(body)))
        self.assertEqual(header["options"], {"scenario": "P0"})
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o660)

    def test_names_sort_by_enqueue_time(self):
        s = make()
        jobs = [sp.new_job_id() for _ in range(5)]
        for j in jobs:
            s.enqueue(j, "report", b"x", release_id="r")
        self.assertEqual(s.queued_jobs(), jobs)
        self.assertEqual(s.queue_depth(), 5)
        for name in os.listdir(s.queue):
            self.assertRegex(name, r"^\d{19}-j_[a-z2-7]{26}\.job$")

    def test_job_ids_are_26_base32_chars_and_random(self):
        ids = {sp.new_job_id() for _ in range(200)}
        self.assertEqual(len(ids), 200)
        for i in ids:
            self.assertRegex(i, r"^j_[a-z2-7]{26}$")
        self.assertRegex(sp.new_handle_id(), r"^[a-z2-7]{26}$")

    def test_unknown_kind_and_bad_job_id_rejected(self):
        s = make()
        with self.assertRaises(sp.SpoolError):
            s.enqueue(sp.new_job_id(), "leveling", b"", release_id="r")
        with self.assertRaises(sp.SpoolError):
            s.enqueue("../../etc/passwd", "report", b"", release_id="r")


class HeaderLimits(unittest.TestCase):
    def test_parse_rejects_bad_headers(self):
        good = {"v": 1, "job": sp.new_job_id(), "kind": "report", "bytes": 1}
        line = json.dumps(good).encode()
        self.assertEqual(sp.parse_job(line + b"\nx")[1], b"x")
        cases = [b"no newline at all", b"not json\nx", line.replace(b'"v": 1', b'"v": 2') + b"\nx", line + b"\nxx",       # length mismatch
                 json.dumps(dict(good, kind="topgear")).encode() + b"\nx", json.dumps(dict(good, job="j_short")).encode() + b"\nx",
                 b"[1,2]\nx"]
        for raw in cases:
            with self.assertRaises(sp.SpoolError, msg=raw[:30]):
                sp.parse_job(raw)

    def test_header_over_4kb_is_refused(self):
        job = sp.new_job_id()
        big = json.dumps({"v": 1, "job": job, "kind": "report", "bytes": 1, "pad": "a" * 5000}).encode()
        with self.assertRaises(sp.SpoolError):
            sp.parse_job(big + b"\nx")
        s = make()
        with self.assertRaises(sp.SpoolError):
            s.enqueue(job, "report", b"x", release_id="r", options={"k": "v" * 5000})


class Claim(unittest.TestCase):
    def test_claim_returns_body_and_empties_the_file(self):
        s = make()
        job = sp.new_job_id()
        s.enqueue(job, "report", b"SECRET-BUILD-BYTES", release_id="r")
        c = s.claim("1")
        self.assertEqual((c.job, c.body, c.header["kind"]), (job, b"SECRET-BUILD-BYTES", "report"))
        self.assertEqual(os.stat(c.path).st_size, 0)                  # bytes left the disk at once, the marker stays
        self.assertEqual(s.queue_depth(), 0)
        self.assertEqual(s.running_jobs(), {job})
        s.write_result(job, {"ok": True})
        s.finish(c)
        self.assertEqual(s.running_jobs(), set())
        self.assertEqual(s.collect(lambda j: True), [(job, {"ok": True})])
        self.assertEqual(os.listdir(s.out), [])

    def test_claim_oldest_first(self):
        s = make()
        a, b = sp.new_job_id(), sp.new_job_id()
        s.enqueue(a, "report", b"1", release_id="r")
        s.enqueue(b, "report", b"2", release_id="r")
        self.assertEqual(s.claim("1").job, a)
        self.assertEqual(s.claim("1").job, b)
        self.assertIsNone(s.claim("1"))

    def test_one_worker_stays_free_of_workbench_jobs_while_an_upload_waits(self):
        s = make()
        s.heartbeat("1")
        add = lambda lane: (lambda j: (s.enqueue(j, "bench" if lane in ("bench", "rank") else "report", b"x", release_id="r", lane=lane), j)[1])(sp.new_job_id())
        first = add("rank")
        self.assertEqual(s.claim("1").job, first)
        state, report = add("bench"), add("fast")
        self.assertEqual(s.claim("2").job, report)                 # not the state, although it is older
        self.assertEqual(s.claim("2").job, state)                  # no upload waits any more

    def test_race_two_claimers_one_wins_each_job(self):
        s = make()
        jobs = [sp.new_job_id() for _ in range(40)]
        for j in jobs:
            s.enqueue(j, "report", b"x", release_id="r")
        won = {"a": [], "b": []}

        def claimer(name):
            while True:
                c = s.claim(name)
                if c is None:
                    return
                won[name].append(c.job)

        ts = [threading.Thread(target=claimer, args=(n,)) for n in won]
        [t.start() for t in ts]
        [t.join() for t in ts]
        allw = won["a"] + won["b"]
        self.assertEqual(sorted(allw), sorted(jobs))                  # every job claimed exactly once
        self.assertEqual(len(set(allw)), 40)

    def test_bad_header_is_claimed_and_flagged_not_crashed(self):
        s = make()
        job = sp.new_job_id()
        with open(os.path.join(s.queue, f"{time.time_ns():019d}-{job}.job"), "wb") as fh:
            fh.write(b"garbage without header")
        c = s.claim("1")
        self.assertTrue(c.header.get("bad_header"))
        self.assertEqual(c.job, job)

    def test_header_job_must_match_file_name(self):
        s = make()
        a, b = sp.new_job_id(), sp.new_job_id()
        header = {"v": 1, "job": b, "kind": "report", "bytes": 1}
        with open(os.path.join(s.queue, f"{time.time_ns():019d}-{a}.job"), "wb") as fh:
            fh.write(json.dumps(header).encode() + b"\nx")
        c = s.claim("1")
        self.assertTrue(c.header.get("bad_header"))
        self.assertEqual(c.job, a)


class Results(unittest.TestCase):
    def test_write_result_is_atomic_and_collected_once(self):
        s = make()
        job = sp.new_job_id()
        s.write_result(job, {"ok": True, "x": "é"})
        self.assertEqual(os.listdir(s.tmp), [])
        self.assertEqual(s.collect(lambda j: False), [])             # nobody waits: kept until the orphan age
        self.assertEqual(s.collect(lambda j: True), [(job, {"ok": True, "x": "é"})])
        self.assertEqual(s.collect(lambda j: True), [])

    def test_orphan_results_deleted_after_five_minutes(self):
        s = make()
        job = sp.new_job_id()
        s.write_result(job, {"ok": True})
        self.assertEqual(s.collect(lambda j: False, now=time.time() + 100), [])
        self.assertEqual(len(os.listdir(s.out)), 1)
        s.collect(lambda j: False, now=time.time() + 400)
        self.assertEqual(os.listdir(s.out), [])

    def test_unreadable_result_becomes_internal_error(self):
        s = make()
        job = sp.new_job_id()
        with open(os.path.join(s.out, job + ".json"), "wb") as fh:
            fh.write(b"{broken")
        (j, res), = s.collect(lambda j: True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "internal_error")


class DeadWorker(unittest.TestCase):
    def test_timed_out_job_marker_does_not_inflate_position(self):
        from gateway import jobs as jb
        s = make()
        t = jb.JobTable(s, job_wall_s=10.0)
        j1 = t.submit("report", b"x", release_id="r")
        self.assertIsNotNone(s.claim("1"))                           # the worker takes the job and dies
        t.tick(now=time.monotonic())
        t.tick(now=time.monotonic() + 100)
        self.assertEqual(j1.state, "error")                          # job_timeout
        self.assertEqual(s.running_jobs(), set())                    # before the fix: {j1.id} forever
        j2 = t.submit("report", b"y", release_id="r")
        self.assertEqual(t.position(j2), 0)                          # before the fix: 1

    def test_zero_job_wall_means_no_limit(self):
        from gateway import jobs as jb
        s = make()
        t = jb.JobTable(s, job_wall_s=0)
        j1 = t.submit("report", b"x", release_id="r")
        self.assertIsNotNone(s.claim("1"))
        t.tick(now=time.monotonic())
        t.tick(now=time.monotonic() + 1000)
        self.assertEqual(j1.state, "running")                        # before the fix: error (job_timeout) at once

    def test_running_job_is_not_ahead_of_itself(self):
        from gateway import jobs as jb
        s = make()
        t = jb.JobTable(s, job_wall_s=10.0)
        j1 = t.submit("report", b"x", release_id="r")
        j2 = t.submit("report", b"y", release_id="r")
        self.assertEqual((t.position(j1), t.position(j2)), (0, 1))
        self.assertIsNotNone(s.claim("1"))                           # j1 runs
        self.assertEqual(t.position(j1), 0)                          # before the fix: 1
        self.assertEqual(t.position(j2), 1)                          # one running job ahead


class StartUp(unittest.TestCase):
    def test_cleanup_removes_only_stale_files(self):
        s = make()
        old, new = sp.new_job_id(), sp.new_job_id()
        s.enqueue(old, "report", b"x", release_id="r")
        s.write_result(sp.new_job_id(), {"ok": True})
        past = time.time() - 500
        for d in (s.queue, s.out):
            for f in os.listdir(d):
                os.utime(os.path.join(d, f), (past, past))
        s.enqueue(new, "report", b"y", release_id="r")
        s.heartbeat("1")
        removed = s.cleanup_stale()
        self.assertEqual(removed, 2)
        self.assertEqual(s.queued_jobs(), [new])                      # a restart during a deploy keeps the fresh job
        self.assertEqual(s.workers_alive(), 1)

    def test_workers_alive_uses_heartbeat_age(self):
        s = make()
        s.heartbeat("1")
        s.heartbeat("2")
        self.assertEqual(s.workers_alive(), 2)
        self.assertEqual(s.workers_alive(now=time.time() + 60), 0)

    def test_wait_for_dirs_times_out_cleanly(self):
        s = sp.Spool(str(tmpdir() / "nope"))
        self.assertFalse(s.wait_for_dirs(0.3))
        s.ensure()
        self.assertTrue(s.wait_for_dirs(0.3))


class Modes(unittest.TestCase):
    def test_every_directory_is_setgid_and_group_writable_so_entries_inherit_ddospool(self):
        s = make()
        for d in (s.root, s.tmp, s.queue, s.work, s.out):
            self.assertEqual(os.stat(d).st_mode & 0o7777, 0o2770, d)


class ResultFailures(unittest.TestCase):
    """Engine loop 109: a failed unlink or write must not corrupt or lose a valid result."""

    def test_valid_result_survives_a_failed_unlink_and_is_not_reported_twice(self):
        s = make()
        job = sp.new_job_id()
        s.write_result(job, {"ok": True, "x": 1})
        with mock.patch.object(sp.os, "unlink", side_effect=PermissionError("denied")):
            self.assertEqual(s.collect(lambda j: True), [(job, {"ok": True, "x": 1})])
            self.assertEqual(s.collect(lambda j: True), [])          # still in out/, never re-reported
        self.assertEqual(len(os.listdir(s.out)), 1)
        self.assertEqual(s.collect(lambda j: True), [])              # unlink works again: file removed, still not reported
        self.assertEqual(os.listdir(s.out), [])

    def test_write_failure_leaves_no_tmp_file(self):
        s = make()
        job = sp.new_job_id()
        with mock.patch.object(sp.os, "rename", side_effect=OSError("no space")):
            with self.assertRaises(OSError):
                s.write_result(job, {"ok": True})
        self.assertEqual(os.listdir(s.tmp), [])
        self.assertEqual(os.listdir(s.out), [])


if __name__ == "__main__":
    unittest.main()
