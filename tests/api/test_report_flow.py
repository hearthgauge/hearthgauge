"""Store-backed report flow (03-api.md 5.7): cache hit, single-flight, queue cap, limits, CPU breaker, cache key vs version changes.
Fake worker only (no engine). Time-based waits poll with deadlines; there are no fixed sleeps."""
import json
import threading
import time
import unittest

from tests.api.helpers import FakeWorker, Gateway, fixture_bytes, make_release_json

OCT = {"Content-Type": "application/octet-stream"}


def until(cond, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def build(i):
    return fixture_bytes() + b"<!-- %d -->" % i


class Flow(unittest.TestCase):
    gw_kwargs: dict = {}
    worker = True

    def setUp(self):
        self.gw = Gateway(**self.gw_kwargs)
        self.addCleanup(self.gw.close)
        if self.worker:
            self.gw.worker = FakeWorker(self.gw.app.spool)
            self.gw.worker.start()

    def report(self, body=None, headers=None):
        return self.gw.json("POST", "/v1/report", body if body is not None else fixture_bytes(), dict(OCT, **(headers or {})))


class Cache(Flow):
    def test_second_identical_upload_is_a_cache_hit_with_its_own_handle(self):
        s1, _h, b1 = self.report()
        s2, _h, b2 = self.report()
        self.assertEqual((s1, s2), (200, 200))
        self.assertEqual(len(self.gw.worker.claimed), 1)
        self.assertNotEqual(b1["id"], b2["id"])
        self.assertEqual(b1["report"], b2["report"])
        self.assertNotIn("cached", json.dumps(b2))                      # R14: no public cached flag
        self.assertEqual(self.gw.app.store.counter("report_cache_hit"), 1)
        self.assertEqual(self.gw.app.store.counter("report_total"), 2)
        self.assertTrue(until(lambda: any('"cache":"hit"' in line for line in list(self.gw.logs))))

    def test_options_are_part_of_the_key_and_defaults_are_not(self):
        self.report()
        self.report(headers={"X-Options": '{"scenario":"P_reaper"}'})   # the default: same key
        self.assertEqual(len(self.gw.worker.claimed), 1)
        self.report(headers={"X-Options": '{"scenario":"P_boss"}'})
        self.assertEqual(len(self.gw.worker.claimed), 2)

    def test_key_changes_with_engine_data_schema_and_release_version(self):
        self.report()
        rel_dir = self.gw.dir / "release"
        for field, value in (("engine_version", "f" * 16), ("data_version", {"ddobuilder_sha": "other"}), ("schema", {"report": "1.4", "compare": "1.4"}),
                             ("release_id", "rel-other")):
            before = len(self.gw.worker.claimed)
            make_release_json(rel_dir, **{field: value})
            self.gw.app.reload_release()
            self.assertEqual(self.report()[0], 200, field)
            self.assertEqual(len(self.gw.worker.claimed), before + 1, field)
            make_release_json(rel_dir)
            self.gw.app.reload_release()

    def test_error_results_are_not_cached(self):
        self.gw.worker.behavior = "error"
        s, _h, b = self.report()
        self.assertEqual((s, b["error"]["code"]), (422, "input_rejected"))
        self.gw.worker.behavior = "ok"
        self.assertEqual(self.report()[0], 200)
        self.assertEqual(len(self.gw.worker.claimed), 2)
        self.assertEqual(self.gw.app.store.counter("report_error:input_rejected"), 1)

    def test_202_then_poll_returns_the_same_payload_and_one_handle(self):
        self.gw.worker.gate = threading.Event()
        self.gw.app.cfg.limits["wait_s"] = 0
        s, _h, b = self.report()
        self.assertEqual((s, b["state"]), (202, "queued") if b["state"] == "queued" else (202, b["state"]))
        job = b["job"]
        self.gw.worker.gate.set()
        got = {}
        self.assertTrue(until(lambda: got.update(zip(("s", "b"), self.gw.json("GET", "/v1/jobs/" + job)[::2])) or got["b"].get("state") == "done"))
        p1 = got["b"]
        p2 = self.gw.json("GET", "/v1/jobs/" + job)[2]
        self.assertEqual(p1["id"], p2["id"])                              # polling never mints a second handle
        self.assertEqual(set(p1) - {"state"}, {"id", "report", "versions"})
        self.assertEqual(self.gw.app.store.conn().execute("SELECT COUNT(*) FROM handles").fetchone()[0], 1)


class SingleFlight(Flow):
    gw_kwargs = {"limits": {"inflight_reports_per_ip": 500, "report_per_hour": 5000, "connections": 200,
                                "report_bodies_total": 0, "report_bodies_per_caller": 0}}      # single flight, not the body slots: 100 bodies at once

    def test_100_identical_concurrent_uploads_run_one_worker_job(self):
        self.gw.worker.gate = threading.Event()
        results, lock = [], threading.Lock()

        def go():
            out = self.report()
            with lock:
                results.append(out)

        threads = [threading.Thread(target=go) for _ in range(100)]
        for t in threads:
            t.start()
        self.assertTrue(until(lambda: self.gw.app.jobs.pending() == 100), "all 100 requests must attach to the in-flight job")
        self.gw.worker.gate.set()
        for t in threads:
            t.join(30)
        self.assertEqual(len(results), 100)
        self.assertTrue(all(r[0] == 200 for r in results), [r[0] for r in results if r[0] != 200][:5])
        self.assertEqual(len(self.gw.worker.claimed), 1)
        self.assertEqual(len({r[2]["id"] for r in results}), 100)         # each caller its own handle
        self.assertTrue(until(lambda: sum('"cache":"joined"' in line for line in list(self.gw.logs)) == 99))   # the log line follows the reply
        self.assertEqual(self.gw.app.store.conn().execute("SELECT COUNT(*) FROM cache").fetchone()[0], 1)

    def test_joiners_get_the_error_too(self):
        self.gw.worker.gate = threading.Event()
        self.gw.worker.behavior = "error"
        out = []
        ts = [threading.Thread(target=lambda: out.append(self.report()[0])) for _ in range(5)]
        for t in ts:
            t.start()
        self.assertTrue(until(lambda: self.gw.app.jobs.pending() == 5))
        self.gw.worker.gate.set()
        for t in ts:
            t.join(30)
        self.assertEqual(out, [422] * 5)
        self.assertEqual(len(self.gw.worker.claimed), 1)

    def test_after_completion_the_key_is_free_again(self):
        self.assertEqual(self.report()[0], 200)
        self.assertEqual(self.gw.app.jobs._inflight, {})


class QueueCap(Flow):
    worker = False
    gw_kwargs = {"limits": {"wait_s": 0, "inflight_reports_per_ip": 1000, "report_per_hour": 10000, "report_per_day": 10000, "queue_depth": 64}}

    def test_65th_distinct_upload_gets_503_busy_with_retry_after(self):
        codes = []
        for i in range(65):
            s, h, b = self.report(build(i))
            codes.append(s)
        self.assertEqual(codes[:64], [202] * 64)
        self.assertEqual(codes[64], 503)
        self.assertEqual(b["error"]["code"], "busy")
        self.assertEqual(b["error"]["reason"], "queue")
        self.assertTrue(2 <= int(h["Retry-After"]) <= 60)
        self.assertEqual(self.gw.app.spool.queue_depth(), 64)
        self.assertEqual(self.gw.app.store.counter("busy"), 1)

    def test_a_joiner_is_not_refused_when_the_queue_is_full(self):
        for i in range(64):
            self.report(build(i))
        s, _h, b = self.report(build(0))                                 # same key as the first: joins, adds no work
        self.assertEqual(s, 202)
        self.assertEqual(self.gw.app.spool.queue_depth(), 64)


class Limits(Flow):
    def test_hourly_upload_limit_with_retry_after_and_cache_hits_charged(self):
        self.gw.app.cfg.limits["report_per_hour"] = 3
        codes = [self.report()[0] for _ in range(3)]                     # one miss, two cache hits: all charged
        self.assertEqual(codes, [200, 200, 200])
        s, h, b = self.report()
        self.assertEqual((s, b["error"]["code"]), (429, "rate_limited"))
        self.assertTrue(1 <= int(h["Retry-After"]) <= 3600)
        self.assertIn(h["Retry-After"], b["error"]["fix"])
        self.assertEqual(self.gw.app.store.counter("rate_limited:report"), 1)

    LEV = {"X-Options": '{"leveling":"on"}'}

    def test_leveling_follow_up_is_not_charged_twice(self):
        """One analysis, one charge: the first request pays, its leveling follow-up (same upload) rides on it, once."""
        self.gw.app.cfg.limits["report_per_hour"] = 2
        self.assertEqual(self.report()[0], 200)                          # charge 1
        self.assertEqual(self.report(headers=self.LEV)[0], 200)          # follow-up: free
        self.assertEqual(self.report(headers=self.LEV)[0], 200)          # a second one is a new request: charge 2 (cache hit, still charged)
        s, _h, b = self.report(headers=self.LEV)
        self.assertEqual((s, b["error"]["code"]), (429, "rate_limited"))
        self.assertEqual(self.gw.app.store.counter("report_leveling_followup"), 1)
        self.assertEqual(len(self.gw.worker.claimed), 2)                 # base and leveling are two cache keys, each computed once

    def test_a_stored_level_by_level_answer_costs_no_leveling_charge(self):
        self.gw.app.cfg.limits["leveling_per_hour"] = 1
        codes = [self.report(headers=self.LEV)[0] for _ in range(3)]
        self.assertEqual(codes, [200, 200, 200])                         # one computed, two from the cache
        other = self.report(body=fixture_bytes() + b"\n", headers=self.LEV)
        self.assertEqual((other[0], other[2]["error"]["reason"]), (429, "leveling_hour"))
        meta = self.gw.json("GET", "/v1/meta")[2]["limits"]
        self.assertEqual((meta["leveling_per_hour"], meta["leveling_per_day"]), (1, self.gw.app.cfg.limits["leveling_per_day"]))

    def test_leveling_without_a_first_request_is_charged_like_a_report(self):
        self.gw.app.cfg.limits["report_per_hour"] = 1
        self.assertEqual(self.report(headers=self.LEV)[0], 200)
        self.assertEqual(self.report()[0], 429)                          # the leveling request spent the one charge
        self.assertEqual(self.gw.app.store.counter("report_leveling_followup"), 0)

    def test_a_follow_up_the_service_failed_is_given_back_once(self):
        """busy, job_timeout and internal_error are the service's fault: the free follow-up is given back, once per charge, so an honest retry is not charged."""
        self.gw.app.cfg.limits["report_per_hour"] = 1
        self.assertEqual(self.report()[0], 200)                          # the one charge
        w = self.gw.worker
        w.behavior, w.error_code = "error", "job_timeout"
        s, _h, b = self.report(headers=self.LEV)
        self.assertNotEqual(s, 200)                                      # the follow-up failed: the mark comes back
        self.assertEqual(self.gw.app.store.counter("report_leveling_followup_given_back"), 1)
        w.error_code = "internal_error"
        self.assertNotEqual(self.report(headers=self.LEV)[0], 200)       # the retry rides on the returned mark and fails too: not given back a second time
        self.assertEqual(self.gw.app.store.counter("report_leveling_followup_given_back"), 1)
        w.behavior = "ok"
        s, _h, b = self.report(headers=self.LEV)                         # the third attempt is a new request: charged, and the hourly limit of 1 is spent
        self.assertEqual((s, b["error"]["code"]), (429, "rate_limited"))

    def test_a_follow_up_the_service_failed_then_succeeds_on_the_returned_mark(self):
        self.gw.app.cfg.limits["report_per_hour"] = 1
        self.assertEqual(self.report()[0], 200)
        w = self.gw.worker
        w.behavior, w.error_code = "error", "internal_error"
        self.assertNotEqual(self.report(headers=self.LEV)[0], 200)
        w.behavior = "ok"
        self.assertEqual(self.report(headers=self.LEV)[0], 200)          # free: the failure was not the visitor's
        self.assertEqual(self.gw.app.store.counter("report_leveling_followup"), 2)

    def test_a_follow_up_the_file_made_fail_is_not_given_back(self):
        self.gw.app.cfg.limits["report_per_hour"] = 1
        self.assertEqual(self.report()[0], 200)
        self.gw.worker.behavior = "error"                                # input_rejected: the visitor's file
        s, _h, b = self.report(headers=self.LEV)
        self.assertEqual((s, b["error"]["code"]), (422, "input_rejected"))
        self.gw.worker.behavior = "ok"
        self.assertEqual(self.report(headers=self.LEV)[0], 429)
        self.assertEqual(self.gw.app.store.counter("report_leveling_followup_given_back"), 0)

    def test_a_follow_up_refused_as_busy_before_the_queue_is_given_back(self):
        from gateway.validation import ApiError
        self.gw.app.cfg.limits["report_per_hour"] = 1
        self.assertEqual(self.report()[0], 200)

        def full(lane="plain"):
            raise ApiError("busy", reason="daily_cap", retry_after=60)
        real, self.gw.app.cpu_gate = self.gw.app.cpu_gate, full
        s, _h, b = self.report(headers=self.LEV)
        self.assertEqual((s, b["error"]["code"]), (503, "busy"))
        self.gw.app.cpu_gate = real
        self.assertEqual(self.report(headers=self.LEV)[0], 200)

    def test_follow_up_of_another_upload_or_another_visitor_is_charged(self):
        self.gw.app.cfg.limits["report_per_hour"] = 2
        self.assertEqual(self.report(build(1), {"CF-Connecting-IP": "10.0.0.1"})[0], 200)
        self.assertEqual(self.report(build(2), dict(self.LEV, **{"CF-Connecting-IP": "10.0.0.1"}))[0], 200)   # other bytes: charge 2
        self.assertEqual(self.report(build(1), dict(self.LEV, **{"CF-Connecting-IP": "10.0.0.1"}))[0], 200)   # its own mark is still there: free
        s2, _h, b2 = self.report(build(1), dict(self.LEV, **{"CF-Connecting-IP": "10.0.0.1"}))
        self.assertEqual((s2, b2["error"]["code"]), (429, "rate_limited"))                                     # the mark was used once
        self.assertEqual(self.report(build(1), dict(self.LEV, **{"CF-Connecting-IP": "10.0.0.2"}))[0], 200)   # another visitor: own charge

    def test_a_follow_up_with_other_options_is_another_analysis(self):
        self.gw.app.cfg.limits["report_per_hour"] = 1
        self.assertEqual(self.report()[0], 200)
        s, _h, b = self.report(headers={"X-Options": '{"leveling":"on","scenario":"P_boss"}'})
        self.assertEqual((s, b["error"]["code"]), (429, "rate_limited"))

    def test_leveling_option_values_are_checked_and_part_of_the_key(self):
        for bad in ('{"leveling":"yes"}', '{"leveling":true}', '{"leveling":1}'):
            s, _h, b = self.report(headers={"X-Options": bad})
            self.assertEqual((s, b["error"]["code"]), (400, "bad_request"), bad)
        self.assertEqual(self.report(headers={"X-Options": '{"leveling":null}'})[0], 200)   # null = no choice: the base key
        self.assertEqual(self.report()[0], 200)
        self.assertEqual(len(self.gw.worker.claimed), 1)
        self.assertEqual(self.report(headers=self.LEV)[0], 200)
        self.assertEqual(len(self.gw.worker.claimed), 2)
        self.assertEqual(self.gw.app.store.counter("report_cache_hit"), 1)

    def test_limit_is_per_network(self):
        self.gw.app.cfg.limits["report_per_hour"] = 1
        self.assertEqual(self.report(headers={"CF-Connecting-IP": "10.0.0.1"})[0], 200)
        self.assertEqual(self.report(headers={"CF-Connecting-IP": "10.0.0.1"})[0], 429)
        self.assertEqual(self.report(headers={"CF-Connecting-IP": "10.0.0.2"})[0], 200)

    def test_concurrent_in_flight_limit_per_network(self):
        self.gw.worker.gate = threading.Event()
        self.gw.app.cfg.limits.update(wait_s=0, inflight_reports_per_ip=2)
        codes = [self.report(build(i))[0] for i in range(3)]
        self.assertEqual(codes, [202, 202, 429])
        self.assertEqual(self.report(build(9), {"CF-Connecting-IP": "10.9.9.9"})[0], 202)
        self.gw.worker.gate.set()
        self.assertTrue(until(lambda: self.gw.app.jobs.pending() == 0))
        self.gw.app.cfg.limits["wait_s"] = 8
        self.assertEqual(self.report(build(10))[0], 200)                 # slots come back

    def test_cpu_breaker_refuses_misses_but_serves_hits(self):
        self.assertEqual(self.report()[0], 200)
        for _ in range(2):
            self.gw.app.breaker.add(10 ** 9)
        s, h, b = self.report(build(1))
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (503, "busy", "daily_cap"))
        self.assertIn("Try again tomorrow", b["error"]["fix"])
        self.assertGreaterEqual(int(h["Retry-After"]), 60)
        self.assertEqual(self.report()[0], 200)                          # cache hit still works
        self.assertEqual(len(self.gw.worker.claimed), 1)

    def test_cpu_ms_from_results_feeds_counter_and_breaker(self):
        self.report()
        self.assertEqual(self.gw.app.store.counter("cpu_ms"), 4)
        self.assertEqual(self.gw.app.breaker.used_ms(), 4)


class FailedCpu(Flow):
    worker = False

    def test_cpu_of_failed_jobs_feeds_counter_and_breaker(self):
        """Engine loop 129: the failed job's CPU is charged too (errors are never cached, so a retry loop would burn it unmetered)."""
        self.gw.worker = FakeWorker(self.gw.app.spool, behavior="error")
        self.gw.worker.start()
        self.assertEqual(self.report(build(1))[0], 422)
        self.assertEqual(self.gw.app.store.counter("cpu_ms"), 7)
        self.assertEqual(self.gw.app.breaker.used_ms(), 7)


class Health(Flow):
    def test_healthz_reports_the_db(self):
        self.assertTrue(until(lambda: self.gw.app.spool.workers_alive() >= 1))
        s, _h, b = self.gw.json("GET", "/healthz")
        self.assertEqual((s, b["db_ok"]), (200, True))


if __name__ == "__main__":
    unittest.main()
