"""Load-test limits (tools/loadtest.py, 2026-12-23): leveling buckets, per-day buckets, the split CPU budget, the lane rule of the spool.
Fake workers only, no sleeping on the clock (time is passed in or the spool files are driven by hand)."""
import os
import unittest

from gateway import errors, spool as sp
from gateway.config import LIMIT_DEFAULTS, Config, ConfigError
from gateway.limits import DAY_S, HOUR_S, CpuBreaker, Limiter
from tests.api.helpers import FakeWorker, Gateway, fixture_bytes, tmpdir
from tests.api.test_report_flow import Flow, OCT, build, until

T0 = 1_800_000_000 - (1_800_000_000 % 86400) + 3600
LEV = {"X-Options": '{"leveling":"on"}'}


class Defaults(unittest.TestCase):
    def test_accepted_values(self):
        for k, v in dict(queue_depth=32, inflight_reports_per_ip=2, leveling_per_hour=6, leveling_per_day=24, report_per_day=100,
                         daily_cpu_s=60000, daily_cpu_leveling_s=30000).items():
            self.assertEqual(LIMIT_DEFAULTS[k], v, k)

    def test_env_overrides_and_the_leveling_share_must_fit(self):
        cfg = Config.from_env({"HEARTHGAUGE_LIMIT_LEVELING_PER_DAY": "5", "HEARTHGAUGE_ACCESS_MODE": "public", "HEARTHGAUGE_ALLOWED_ORIGIN": "https://pages.example"})
        self.assertEqual(cfg.limits["leveling_per_day"], 5)
        with self.assertRaises(ConfigError) as cm:
            Config.from_env({"HEARTHGAUGE_LIMIT_DAILY_CPU_LEVELING_S": "70000", "HEARTHGAUGE_ACCESS_MODE": "public", "HEARTHGAUGE_ALLOWED_ORIGIN": "https://pages.example"})
        self.assertIn("Fix:", str(cm.exception))

    def test_lowering_only_the_total_budget_does_not_stop_the_start(self):
        cfg = Config.from_env({"HEARTHGAUGE_LIMIT_DAILY_CPU_S": "20000", "HEARTHGAUGE_ACCESS_MODE": "public", "HEARTHGAUGE_ALLOWED_ORIGIN": "https://pages.example"})
        self.assertEqual((cfg.limits["daily_cpu_s"], cfg.limits["daily_cpu_leveling_s"]), (20000, 10000))


class Windows(unittest.TestCase):
    def test_a_day_window_survives_the_hourly_prune(self):
        lim = Limiter()
        self.assertIsNone(lim.hit("d", "t", 2, window_s=DAY_S, now=T0))
        lim.hit("other", "x", 5, now=T0 + 7300)                      # a prune pass 2 h later, called with an hour window
        self.assertIsNone(lim.hit("d", "t", 2, window_s=DAY_S, now=T0 + 7400))
        self.assertEqual(lim.hit("d", "t", 2, window_s=DAY_S, now=T0 + 7500), DAY_S - 7500)    # both events are still counted
        self.assertIsNone(lim.hit("d", "t", 2, window_s=DAY_S, now=T0 + DAY_S))               # the oldest left after a day

    def test_hit_all_records_nothing_when_one_bucket_refuses(self):
        lim = Limiter()
        self.assertIsNone(lim.hit_all("t", [("a", 1, HOUR_S), ("b", 5, HOUR_S)], now=T0))
        self.assertEqual(lim.hit_all("t", [("a", 1, HOUR_S), ("b", 5, HOUR_S)], now=T0 + 10), ("a", HOUR_S - 10))
        for _ in range(4):                                           # b was charged once, the refused call left it alone: 4 more fit, not 5
            self.assertIsNone(lim.hit_all("t", [("b", 5, HOUR_S)], now=T0 + 20))
        self.assertIsNotNone(lim.hit_all("t", [("b", 5, HOUR_S)], now=T0 + 21))

    def test_refund_takes_back_the_latest_event_only(self):
        lim = Limiter()
        lim.refund("t", ["a"])                                       # nothing recorded: no effect
        for dt in (0, 10):
            self.assertIsNone(lim.hit("a", "t", 2, now=T0 + dt))
        lim.refund("t", ["a", "never"])
        self.assertIsNone(lim.hit("a", "t", 2, now=T0 + 20))
        self.assertEqual(lim.hit("a", "t", 2, now=T0 + 30), HOUR_S - 30)    # the oldest event is still the first one

    def test_hit_all_answers_the_longest_wait(self):
        lim = Limiter()
        lim.hit("h", "t", 1, now=T0)
        lim.hit("d", "t", 1, window_s=DAY_S, now=T0)
        self.assertEqual(lim.hit_all("t", [("h", 1, HOUR_S), ("d", 1, DAY_S)], now=T0 + 5), ("d", DAY_S - 5))

    def test_a_limit_of_zero_refuses(self):
        self.assertEqual(Limiter().hit_all("t", [("a", 0, DAY_S)], now=T0), ("a", DAY_S))


class SplitBudget(unittest.TestCase):
    def test_leveling_cannot_use_the_plain_share(self):
        b = CpuBreaker(100, leveling_budget_s=40, now=T0)
        b.add(10 ** 9, now=T0, lane="leveling")
        self.assertTrue(b.tripped(now=T0, lane="leveling"))
        self.assertFalse(b.tripped(now=T0, lane="plain"))
        b.add(59_999, now=T0)                                        # plain share is 60 s
        self.assertFalse(b.tripped(now=T0))
        b.add(1, now=T0)
        self.assertTrue(b.tripped(now=T0))
        self.assertEqual(b.used_ms(now=T0, lane="plain"), 60_000)

    def test_plain_cannot_use_the_leveling_share(self):
        b = CpuBreaker(100, leveling_budget_s=40, now=T0)
        b.add(10 ** 9, now=T0)
        self.assertTrue(b.tripped(now=T0))
        self.assertFalse(b.tripped(now=T0, lane="leveling"))

    def test_new_day_resets_both_and_no_split_keeps_one_budget(self):
        b = CpuBreaker(100, leveling_budget_s=40, now=T0)
        b.add(10 ** 9, now=T0)
        b.add(10 ** 9, now=T0, lane="leveling")
        self.assertFalse(b.tripped(now=T0 + DAY_S))
        self.assertFalse(b.tripped(now=T0 + DAY_S, lane="leveling"))
        one = CpuBreaker(100, now=T0)
        one.add(100_000, now=T0, lane="leveling")                    # without a split the lane does not matter
        self.assertTrue(one.tripped(now=T0))


class ReasonTexts(unittest.TestCase):
    def test_every_reason_has_plain_words_and_a_wait(self):
        for reason, (msg, fix) in errors.RATE_REASONS.items():
            self.assertIn("{n}", fix, reason)
            self.assertNotIn("Fix:", msg)
        status, body, headers = errors.envelope("rate_limited", "r1", reason="leveling_day", retry_after=7200)
        self.assertEqual((status, body["error"]["reason"], headers["Retry-After"]), (429, "leveling_day", "7200"))
        self.assertIn("7200", body["error"]["fix"])
        self.assertNotIn("reason", errors.envelope("rate_limited", "r1", retry_after=5)[1]["error"])     # no reason: the table text
        self.assertNotIn("reason", errors.envelope("rate_limited", "r1", reason="nonsense", retry_after=5)[1]["error"])  # unknown reason: dropped


class Gate(Flow):
    """The per-visitor windows through the real gateway."""

    def test_leveling_per_hour_counts_the_free_follow_up_and_spares_plain_analyses(self):
        lim = self.gw.app.cfg.limits
        lim.update(report_per_hour=1000, report_per_day=1000, leveling_per_day=1000)
        for i in range(6):
            self.assertEqual(self.report(build(i), LEV)[0], 200, i)
        s, h, b = self.report(build(7), LEV)
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (429, "rate_limited", "leveling_hour"))
        self.assertTrue(1 <= int(h["Retry-After"]) <= 3600)
        self.assertEqual(self.report(build(8))[0], 200)                              # the plain analysis of the same visitor is not touched
        self.assertEqual(self.gw.app.store.counter("rate_limited:leveling"), 1)
        self.assertEqual(self.report(build(9), LEV, )[0], 429)
        self.assertEqual(self.report(build(9), dict(LEV, **{"CF-Connecting-IP": "10.1.1.1"}))[0], 200)   # per visitor

    def test_leveling_per_day_and_the_hour_still_apply(self):
        lim = self.gw.app.cfg.limits
        lim.update(report_per_hour=1000, report_per_day=1000, leveling_per_hour=1000, leveling_per_day=3)
        for i in range(3):
            self.assertEqual(self.report(build(i), LEV)[0], 200)
        s, h, b = self.report(build(4), LEV)
        self.assertEqual((s, b["error"]["reason"]), (429, "leveling_day"))
        self.assertGreater(int(h["Retry-After"]), 3600)
        self.assertEqual(self.report(build(5))[0], 200)

    def test_report_per_day_with_cache_hits_charged(self):
        lim = self.gw.app.cfg.limits
        lim.update(report_per_hour=1000, report_per_day=3)
        self.assertEqual([self.report()[0] for _ in range(3)], [200, 200, 200])
        s, h, b = self.report()
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (429, "rate_limited", "day"))
        self.assertGreater(int(h["Retry-After"]), 3600 - 5)
        self.assertEqual(self.gw.app.store.counter("rate_limited:report_day"), 1)

    def test_the_hour_limit_still_names_its_reason(self):
        self.gw.app.cfg.limits["report_per_hour"] = 1
        self.report()
        s, _h, b = self.report()
        self.assertEqual((s, b["error"]["reason"]), (429, "hour"))

    def test_a_leveling_refusal_keeps_the_free_follow_up_and_charges_nothing_else(self):
        lim = self.gw.app.cfg.limits
        lim.update(report_per_hour=2, report_per_day=1000, leveling_per_hour=1)
        self.assertEqual(self.report()[0], 200)                                      # charge 1 of 2
        self.assertEqual(self.report(headers=LEV)[0], 200)                           # follow-up: leveling 1 of 1, no report charge
        s, _h, b = self.report(build(2), headers=LEV)                               # a build not yet computed: refused by the leveling hour
        self.assertEqual((s, b["error"]["reason"]), (429, "leveling_hour"))
        self.assertEqual(self.report(build(1))[0], 200)                              # charge 2 of 2: the refused request charged no report bucket

    def test_a_burst_of_simultaneous_uploads_cannot_pass_the_inflight_limit_together(self):
        import threading
        self.gw.worker.gate = threading.Event()
        app = self.gw.app
        app.cfg.limits.update(wait_s=0, report_per_hour=1000, report_per_day=1000, leveling_per_hour=1000, leveling_per_day=1000)
        app.report_bodies.total = app.report_bodies.per_key = 0      # this test is about the inflight limit: the body slots (4 at once) would stop the barrier
        n, first = 6, []
        gate, real = threading.Barrier(n), app.jobs.inflight_for

        def together(tag, kind=None):                    # every request passes the early check before any of them is queued
            seen = real(tag, kind)
            if threading.get_ident() not in first:
                first.append(threading.get_ident())
                gate.wait(20)
            return seen
        app.jobs.inflight_for = together
        out = []
        threads = [threading.Thread(target=lambda i=i: out.append(self.report(build(i)))) for i in range(n)]
        try:
            for th in threads:
                th.start()
            for th in threads:
                th.join(30)
        finally:
            app.jobs.inflight_for = real
        self.assertEqual(sorted(r[0] for r in out), [202, 202] + [429] * (n - 2))
        self.assertEqual({r[2]["error"]["reason"] for r in out if r[0] == 429}, {"inflight"})
        charged = [len(q) for (bucket, _tag), q in app.limiter._events.items() if bucket == "report"]
        self.assertEqual(charged, [2])                                               # the refused ones are not charged
        self.gw.worker.gate.set()
        self.assertTrue(until(lambda: app.jobs.pending() == 0))

    def test_a_leveling_view_the_service_failed_gives_its_leveling_charge_back_once(self):
        lim, w = self.gw.app.cfg.limits, self.gw.worker
        lim.update(report_per_hour=1000, report_per_day=1000, leveling_per_hour=2)
        self.assertEqual(self.report()[0], 200)
        w.behavior, w.error_code = "error", "job_timeout"
        self.assertNotEqual(self.report(headers=LEV)[0], 200)                        # taken back: 0 of 2
        self.assertNotEqual(self.report(headers=LEV)[0], 200)                        # once per analysis: 1 of 2, a build that always times out does not run forever
        w.behavior = "ok"
        self.assertEqual(self.report(headers=LEV)[0], 200)                           # 2 of 2
        self.assertEqual(self.report(build(3), headers=LEV)[2]["error"]["reason"], "leveling_hour")

    def test_default_inflight_is_two_and_names_its_reason(self):
        self.gw.worker.gate = __import__("threading").Event()
        self.gw.app.cfg.limits.update(wait_s=0, report_per_hour=1000, report_per_day=1000)
        self.assertEqual(self.gw.app.cfg.limits["inflight_reports_per_ip"], 2)
        codes = [self.report(build(i))[0] for i in range(3)]
        self.assertEqual(codes, [202, 202, 429])
        s, h, b = self.report(build(5))
        self.assertEqual(b["error"]["reason"], "inflight")
        self.gw.worker.gate.set()
        self.assertTrue(until(lambda: self.gw.app.jobs.pending() == 0))

    def test_queue_depth_default_is_32(self):
        self.assertEqual(self.gw.app.jobs.queue_limit, 32)


class Lane(Flow):
    worker = False
    gw_kwargs = {"limits": {"wait_s": 0, "inflight_reports_per_ip": 1000, "report_per_hour": 10000, "report_per_day": 10000,
                            "leveling_per_hour": 10000, "leveling_per_day": 10000}}

    def test_queue_depth_32_refuses_the_33rd(self):
        codes = [self.report(build(i))[0] for i in range(33)]
        self.assertEqual(codes[:32], [202] * 32)
        self.assertEqual(codes[32], 503)

    def test_a_leveling_request_goes_to_the_leveling_lane(self):
        self.assertEqual(self.report(build(1))[0], 202)
        self.assertEqual(self.report(build(2), LEV)[0], 202)
        names = sorted(os.listdir(self.gw.app.spool.queue))
        self.assertEqual([n.endswith(".lvl.job") for n in names], [False, True])
        self.assertEqual(self.gw.app.spool.queue_depth(), 2)                         # both count in the depth

    def test_the_cpu_of_a_leveling_job_goes_to_the_leveling_share(self):
        self.gw.worker = FakeWorker(self.gw.app.spool)
        self.gw.worker.start()
        self.gw.app.cfg.limits["wait_s"] = 8
        self.assertEqual(self.report(build(1), LEV)[0], 200)
        self.assertEqual(self.report(build(2))[0], 200)
        br = self.gw.app.breaker
        self.assertEqual((br.used_ms(lane="leveling"), br.used_ms(lane="plain")), (4, 4))
        self.assertEqual(self.gw.app.store.counter("cpu_ms_leveling"), 4)
        self.assertEqual(self.gw.app.store.counter("cpu_ms"), 8)

    def test_split_budget_through_the_gateway(self):
        self.gw.worker = FakeWorker(self.gw.app.spool)
        self.gw.worker.start()
        self.gw.app.cfg.limits["wait_s"] = 8
        self.gw.app.breaker.add(10 ** 9, lane="leveling")                            # the leveling share is gone
        s, h, b = self.report(build(1), LEV)
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (503, "busy", "daily_cap_leveling"))
        self.assertIn("level-by-level", b["error"]["message"])
        self.assertEqual(self.report(build(2))[0], 200)                              # a plain miss is still served
        self.gw.app.breaker.add(10 ** 9)                                             # now the plain share is gone too
        s, _h, b = self.report(build(3))
        self.assertEqual((s, b["error"]["reason"]), (503, "daily_cap"))
        self.assertEqual(self.report(build(2))[0], 200)                              # cache hit


class SpoolLane(unittest.TestCase):
    def setUp(self):
        self.s = sp.Spool(str(tmpdir("apitest-lane-") / "spool"))
        self.s.ensure()
        for w in ("1", "2"):
            self.s.heartbeat(w)

    def put(self, lane="fast"):
        j = sp.new_job_id()
        self.s.enqueue(j, "report", b"x", release_id="r", lane=lane)
        return j

    def test_the_lane_is_in_the_header_and_the_name(self):
        j = self.put("leveling")
        self.assertEqual(self.s.queued_jobs(), [j])
        c = self.s.claim("1")
        self.assertEqual((c.job, c.header["lane"], c.name.endswith(".lvl.job")), (j, "leveling", True))
        with self.assertRaises(sp.SpoolError):
            self.s.enqueue(sp.new_job_id(), "report", b"x", release_id="r", lane="slow")

    def test_one_worker_takes_a_leveling_job_while_a_plain_job_waits(self):
        l1, l2, p1 = self.put("leveling"), self.put("leveling"), self.put()
        a = self.s.claim("1")
        self.assertEqual(a.job, l1)                                                 # nothing leveling runs: plain FIFO
        b = self.s.claim("2")
        self.assertEqual(b.job, p1)                                                 # l2 is older than p1 but waits: l1 runs and a plain job waits
        self.assertEqual(self.s.queued_jobs(), [l2])

    def test_with_no_plain_job_waiting_both_workers_may_run_leveling(self):
        l1, l2 = self.put("leveling"), self.put("leveling")
        self.assertEqual(self.s.claim("1").job, l1)
        self.assertEqual(self.s.claim("2").job, l2)                                 # idle workers are not left idle

    def test_a_leveling_job_is_served_when_plain_jobs_keep_coming(self):
        l1, l2 = self.put("leveling"), self.put("leveling")
        a = self.s.claim("1")
        self.assertEqual(a.job, l1)
        served = []
        for _ in range(30):                                                         # a plain job arrives each round, worker 2 serves it at once
            p = self.put()
            c = self.s.claim("2")
            self.assertEqual(c.job, p)
            served.append(c.job)
            self.s.finish(c)
        self.assertEqual(self.s.queued_jobs(), [l2])                                # l2 waited the whole time behind a running leveling job
        self.s.finish(a)                                                            # worker 1 finishes l1
        p = self.put()                                                              # and another plain job is already there
        c = self.s.claim("1")
        self.assertEqual(c.job, l2)                                                 # the oldest job goes first: leveling is not starved
        self.assertEqual(self.s.queued_jobs(), [p])

    def test_a_dead_workers_marker_does_not_hold_the_lane(self):
        self.put("leveling")
        l2, p = self.put("leveling"), self.put()
        self.s.claim("1")
        old = os.path.join(self.s.work, "1", sp.ALIVE_FILE)
        os.utime(old, (1, 1))                                                       # worker 1 stopped beating
        self.assertEqual(self.s.claim("2").job, l2)

    def test_a_claim_that_loses_the_race_puts_the_job_back_untouched(self):
        l1, l2, p = self.put("leveling"), self.put("leveling"), self.put()
        calls = []
        orig = self.s._leveling_running_elsewhere
        self.s._leveling_running_elsewhere = lambda w: (calls.append(1) or len(calls) > 1)    # first look: nobody; after the rename: another worker holds one
        c = self.s.claim("1")
        self.assertEqual(c.job, p)                                                  # the leveling claim was given back, the plain job taken
        self.assertEqual(self.s.queued_jobs(), [l1, l2])
        with open(os.path.join(self.s.queue, sorted(os.listdir(self.s.queue))[0]), "rb") as fh:
            header, body = sp.parse_job(fh.read())
        self.assertEqual((header["job"], body), (l1, b"x"))                          # bytes intact: nothing was emptied
        self.s._leveling_running_elsewhere = orig


if __name__ == "__main__":
    unittest.main()
