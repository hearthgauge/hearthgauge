"""POST /v1/bench (docs/bench.md, docs/api.md "The workbench"): the request line, the pass, the limits, the lanes, the CPU share, nothing kept.

The gateway tests use the fake worker of ``helpers``. The worker tests run a real worker process on a copy of the release tree whose
``service/bench.py`` is a stub, so they do not depend on the engine side of the workbench."""
import contextlib
import io
import json
import os
import shutil
import sqlite3
import threading
import time
import unittest
import unittest.mock

from gateway import jobs as jobs_mod
from gateway import spool as sp
from gateway import validation as val
from gateway.config import LIMIT_DEFAULTS, Config
from tests.api.helpers import REPO, FakeWorker, Gateway, WorkerProc, copy_tree, fixture_bytes, release_tree, tmpdir

OCT = {"Content-Type": "application/octet-stream"}
RANK = {"slot": "Goggles", "what": "item", "index": 0, "types": ["Great Axe"], "min_level": 29, "no_raid": False, "limit": 25}


def request(view="state", kind="library", ident="1a4666eb", **over):
    data = {"v": 1, "view": view, "build": {"kind": kind, "id": ident}, "gear": None, "conditions": {"target": "boss", "skull": 6, "toggles": {"Rage": True}}}
    if view == "rank":
        data["rank"] = dict(RANK)
    data.update(over)
    return data


def character(**over):
    data = {"name": "A", "race": "Human", "alignment": "True Neutral", "level": 36, "classes": ["Fighter"] * 20, "points": 32,
            "scores": {a: 8 for a in val.BENCH_ABILITIES}, "raises": {"4": "Strength"}, "tomes": {"Strength": 8, "racial_ap": 1},
            "past_lives": {"class": {"Fighter": 3}, "race": {}, "epic": {}, "iconic": {}}, "skills": {"Balance": [1, 1]},
            "feats": [{"level": 1, "slot": "Standard", "name": "Power Attack"}], "unlocks": ["Legendary Dreadnought"],
            "enhancements": [{"tree": "Kensei", "id": "KenseiCore1", "pick": None, "ranks": 1}], "destinies": [], "reaper": []}
    data.update(over)
    return data


def body(data, raw=b""):
    return json.dumps(data).encode("utf-8") + b"\n" + raw


class Parse(unittest.TestCase):
    def parse(self, data, raw=b"", line_max=65536, file_max=4194304):
        return val.parse_bench(body(data, raw), line_max, file_max)

    def test_the_contract_example_with_full_gear(self):
        gear = {"slots": {"Goggles": {"item": "Legendary Thing +1", "augments": [{"name": "Sapphire", "level": None, "socket": "Blue"}, None,
                                                                                  {"name": "Ruby", "level": 30, "socket": "Red"}]}},
                "weapon_filigrees": [{"name": "Filigree A", "rare": False}, None], "artifact_filigrees": []}
        req, raw = self.parse(request("rank", gear=gear))
        self.assertEqual((req["gear"], req["rank"], raw), (gear, RANK, b""))
        req, raw = self.parse(request(kind="file", ident=""), b"<x/>\n<y/>")
        self.assertEqual(raw, b"<x/>\n<y/>")                                     # only the first line break splits
        self.parse({"v": 1, "view": "state", "build": {"kind": "example", "id": "sample-1"}})
        self.parse(request(engine="melee-thf", gear={"slots": {"Goggles": None, "Ring1": {"item": ""}}}))

    def test_a_cursor_and_a_bare_ranking_are_accepted(self):
        data = request("rank", rank={"slot": "Goggles", "what": "item", "bare": True}, cursor="abc")
        self.assertEqual(self.parse(data)[0]["cursor"], "abc")
        self.assertEqual(self.parse(request("slots", cursor=None))[0]["cursor"], None)
        for bad in (request("slots", cursor=7), request("slots", cursor="a" * (val.BENCH_CURSOR_MAX + 1)),
                    request("rank", rank={"slot": "Goggles", "what": "item", "bare": 1})):
            with self.subTest(str(bad)[:80]), self.assertRaises(val.ApiError) as caught:
                self.parse(bad)
            self.assertEqual(caught.exception.code, "bad_request")

    def test_refusals(self):
        def gear(**slot):
            return {"slots": {"Goggles": dict({"item": "x"}, **slot)}}
        bad = {
            "unknown top key": request(extra=1), "v true": request(v=True), "v 2": request(v=2), "view": request(view="all"),
            "kind": request(kind="url"), "id with dots": request(ident="../etc"), "id too long": request(ident="a" * 65),
            "library without id": request(ident=""), "build key": request(build={"kind": "library", "id": "a", "path": "/x"}),
            "gear not object": request(gear=[]), "gear key": request(gear={"slots": {}, "note": ""}),
            "too many slots": request(gear={"slots": {f"s{i}": {"item": ""} for i in range(25)}}),
            "item too long": request(gear=gear(item="a" * 201)), "control char": request(gear=gear(item="a\nb")),
            "bidi mark": request(gear=gear(item="a‮b")), "surrogate": request(gear=gear(item="\ud800")),
            "25 augments": request(gear=gear(augments=[None] * 25)), "augment level bool": request(gear=gear(augments=[{"name": "a", "level": True}])),
            "augment key": request(gear=gear(augments=[{"name": "a", "x": 1}])),
            "filigrees": request(gear={"slots": {}, "weapon_filigrees": [None] * 25}),
            "rare": request(gear={"slots": {}, "weapon_filigrees": [{"name": "a", "rare": 1}]}),
            "skull": request(conditions={"skull": 41}), "skull float": request(conditions={"skull": 1.5}),
            "targets": request(conditions={"targets": 0}), "fight": request(conditions={"fight_s": 10 ** 30}),
            "toggle value": request(conditions={"toggles": {"Rage": 1}}), "conditions key": request(conditions={"mood": 1}),
            "rank missing": dict(request(), view="rank"), "rank what": request("rank", rank=dict(RANK, what="ring")),
            "rank limit": request("rank", rank=dict(RANK, limit=51)), "rank types": request("rank", rank=dict(RANK, types=["a"] * 65)),
            "rank key": request("rank", rank=dict(RANK, sort="x")), "engine": request(engine=3),
        }
        for name, data in bad.items():
            with self.assertRaises(val.ApiError, msg=name) as cm:
                self.parse(data)
            self.assertEqual(cm.exception.code, "bad_request", name)
        for name, raw_body in {"no line": b'{"v":1}', "not json": b"nope\n", "NaN": b'{"v":1,"view":"state","build":{"kind":"library","id":"a"},"conditions":{"fight_s":NaN}}\n',
                               "key twice": b'{"v":1,"v":1,"view":"state","build":{"kind":"library","id":"a"}}\n', "deep": b"[" * 60000 + b"\n",
                               "not object": b"[1]\n"}.items():
            with self.assertRaises(val.ApiError, msg=name) as cm:
                val.parse_bench(raw_body, 65536, 4194304)
            self.assertEqual(cm.exception.code, "bad_request", name)

    def test_character_new_and_ask(self):
        new = request(build={"kind": "new"}, character=character())
        self.assertEqual(self.parse(new)[0]["character"], character())
        self.parse(request(character=None))
        self.parse(request(kind="file", ident="", character=character(alignment=None, points=None, scores=None, skills=None)), b"<x/>")
        ask = {"feat": {"level": 6, "slot": "Fighter Bonus Feat"}, "fix": True, "take": {"tree": "Kensei", "id": "x", "pick": None},
               "draft": {"race": "Human", "classes": ["Fighter"], "level": 36, "style": "melee-thf", "account": "new"}, "trees": ["Kensei"]}
        self.assertEqual(self.parse(request("character", ask=ask))[0]["ask"], ask)

    def test_character_limits(self):
        entry = {"tree": "Kensei", "id": "x", "pick": None, "ranks": 1}
        feat = {"level": 1, "slot": "Standard", "name": "Dodge"}
        bad = {
            "no character": request(build={"kind": "new"}), "new with id": request(build={"kind": "new", "id": "abc"}, character=character()),
            "not object": request(character=[]), "unknown key": request(character=character(mood=1)),
            "no race": request(character={"level": 1, "classes": []}), "level": request(character=character(level=41)),
            "level text": request(character=character(level="36")), "41 classes": request(character=character(classes=["Fighter"] * 41)),
            "61 feats": request(character=character(feats=[feat] * 61)), "101 unlocks": request(character=character(unlocks=["a"] * 101)),
            "401 entries": request(character=character(enhancements=[entry] * 201, destinies=[entry] * 200)),
            "10000 entries": request(character=character(reaper=[entry] * 500)),
            "negative ranks": request(character=character(enhancements=[dict(entry, ranks=-1)])),
            "41 skills": request(character=character(skills={str(i): [] for i in range(41)})),
            "21 numbers": request(character=character(skills={"Balance": [1] * 21})),
            "skill text": request(character=character(skills={"Balance": ["1"]})),
            "long name": request(character=character(name="a" * 201)), "score": request(character=character(scores={"Luck": 8})),
            "tome": request(character=character(tomes={"Strength": -1})),
            "count": request(character=character(past_lives={"class": {"Fighter": 4}})),
            "ask elsewhere": request(ask={"fix": True}), "ask key": request("character", ask={"mood": 1}),
            "ask fix": request("character", ask={"fix": 1}), "ask feat": request("character", ask={"feat": {"level": 1}}),
            "ask trees": request("character", ask={"trees": ["a"] * 65}),
        }
        for name, data in bad.items():
            with self.assertRaises(val.ApiError, msg=name) as cm:
                self.parse(data)
            self.assertEqual(cm.exception.code, "bad_request", name)

    def test_file_part_rules_and_caps(self):
        for data, raw in ((request(kind="file"), b""), (request(), b"<x/>"), (request(kind="example"), b"<x/>")):
            with self.assertRaises(val.ApiError):
                self.parse(data, raw)
        for kw in ({"line_max": 10}, {"file_max": 3}):
            with self.assertRaises(val.ApiError) as cm:
                self.parse(request(kind="file"), b"<xx/>", **kw)
            self.assertEqual(cm.exception.code, "payload_too_large", kw)

    def test_limit_defaults_and_the_share_follows_a_lowered_total(self):
        want = dict(bench_per_hour=600, bench_per_day=2000, bench_inflight_per_ip=1, rank_per_hour=90, character_per_hour=3000, download_per_hour=60, rank_waiting=24, scan_waiting=16, daily_cpu_bench_s=30000,
                    bench_bodies_total=4, bench_waiting=8)
        self.assertEqual({k: LIMIT_DEFAULTS[k] for k in want}, want)
        env = {"HEARTHGAUGE_ACCESS_MODE": "public", "HEARTHGAUGE_ALLOWED_ORIGIN": "https://pages.example", "HEARTHGAUGE_LIMIT_DAILY_CPU_S": "1000"}
        self.assertEqual(Config.from_env(env).limits["daily_cpu_bench_s"], 500)


class Base(unittest.TestCase):
    LIMITS: dict = {}
    WORKER = True

    def setUp(self):
        self.gw = Gateway(limits=dict({"wait_s": 8}, **self.LIMITS))
        self.addCleanup(self.gw.close)
        self.gw.app.bench_wait_s = 0.2
        self.gw.app.rank_offered = True          # as in a release with the ranking part
        if self.WORKER:
            self.start_worker()

    def start_worker(self, worker_id="1", gate=None):
        w = FakeWorker(self.gw.app.spool, worker_id)
        w.gate = gate
        w.start()
        self.addCleanup(w.stop)
        if gate is not None:
            self.addCleanup(gate.set)
        return w

    def post(self, data=None, raw=b"", headers=None, ip="203.0.113.5"):
        h = dict(OCT, **{"CF-Connecting-IP": ip, "X-Pass": self.gw.pass_for(ip)})
        h.update(headers or {})
        return self.gw.json("POST", "/v1/bench", body(data or request(), raw), h)

    def until(self, cond, what):
        end = time.monotonic() + 10
        while not cond():
            self.assertLess(time.monotonic(), end, what)
            time.sleep(0.01)


class Answers(Base):
    def test_the_document_comes_in_the_first_answer_and_nothing_stays(self):
        raw = fixture_bytes()
        s, h, doc = self.post(request(kind="file", ident=""), raw)
        self.assertEqual((s, doc["kind"], doc["file_bytes"], h["Cache-Control"]), (200, "bench", len(raw), "no-store"))
        self.assertEqual(doc["request"], request(kind="file", ident=""))          # the worker got the line as checked
        self.assertEqual(set(doc), {"kind", "schema", "request", "file_bytes"})   # the document itself, not wrapped, no id
        app = self.gw.app
        self.assertEqual(app.jobs._jobs, {})
        db = sqlite3.connect(app.cfg.db)
        self.addCleanup(db.close)
        self.assertEqual([db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("cache", "handles")], [0, 0])
        self.until(lambda: self.gw.spool_files() == [], "spool not empty")

    def test_cpu_goes_to_the_workbench_share_only(self):
        self.assertEqual(self.post()[0], 200)
        self.assertEqual(self.post(request("rank"))[0], 200)
        app = self.gw.app
        self.assertEqual([app.breaker.used_ms(lane=x) for x in ("bench", "plain", "leveling")], [8, 0, 0])
        self.assertEqual((app.store.counter("cpu_ms"), app.store.counter("cpu_ms_bench")), (8, 8))
        from gateway.server import App
        again = App(app.cfg, app.release, log_sink=lambda _l: None)               # a restart seeds each share from the counters
        self.assertEqual([again.breaker.used_ms(lane=x) for x in ("bench", "plain", "leveling")], [8, 0, 0])

    def test_one_visitor_cannot_spend_the_cpu_of_all(self):
        app = self.gw.app
        app.bench_cpu.add(app.limiter.tag("203.0.113.5"), app.cfg.limits["bench_cpu_s_per_hour"] * 1000)
        for view in ("state", "rank"):
            s, h, b = self.post(request(view))
            self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (429, "rate_limited", "hour"), view)
            self.assertTrue(0 < int(h["Retry-After"]) <= 3600)
        self.assertEqual(self.post(ip="203.0.113.9")[0], 200)                      # another visitor is not held
        self.assertEqual(app.limiter.used("bench", app.limiter.tag("203.0.113.5")), 0)    # a refusal is not charged
        app.bench_cpu.add(app.limiter.tag("203.0.113.7"), app.cfg.limits["bench_cpu_s_per_day"] * 1000, now=time.time() - 7200)
        self.assertEqual(self.post(ip="203.0.113.7")[2]["error"]["reason"], "day")

    def test_shares_do_not_starve_each_other(self):
        app = self.gw.app
        app.breaker.add(app.cfg.limits["daily_cpu_bench_s"] * 1000, lane="bench")
        s, h, b = self.post()
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (503, "busy", "daily_cap"))
        self.assertIn("Retry-After", h)
        s, _h, _b = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Pass": self.gw.pass_for(None)}))
        self.assertEqual(s, 200)
        app.breaker = type(app.breaker)(app.cfg.limits["daily_cpu_s"], leveling_budget_s=30000, bench_budget_s=30000)
        app.breaker.add(10 ** 9)                                                    # the plain share is gone
        self.assertEqual(self.post()[0], 200)

    def test_pass_before_the_body_and_the_usual_checks(self):
        s, _h, b = self.gw.json("POST", "/v1/bench", body(request()), OCT)
        self.assertEqual((s, b["error"]["code"]), (401, "pass_required"))
        s, _h, b = self.post(headers={"Content-Type": "application/json"})
        self.assertEqual((s, b["error"]["code"]), (415, "bad_request"))
        s, _h, b = self.post(request(kind="file", ident=""), b"not a build")
        self.assertEqual((s, b["error"]["code"]), (422, "input_rejected"))
        s, _h, b = self.post(request(kind="file", ident=""), b"http://example.com/b")
        self.assertEqual((s, b["error"]["code"]), (422, "link_not_supported"))
        s, _h, b = self.post(request(extra=1))
        self.assertEqual((s, b["error"]["code"]), (400, "bad_request"))
        tag = self.gw.app.limiter.tag("203.0.113.5")
        self.assertEqual(self.gw.app.limiter.used("refused_upload", tag), 3)
        self.assertEqual(self.gw.app.limiter.used("bench", tag), 0)
        self.assertEqual(self.gw.app.report_bodies.held(), 0)

    def test_413_on_an_oversized_body(self):
        self.gw.app.cfg.limits.update(max_body_report=100, max_body_json=100)
        s, _h, b = self.post(request(kind="file", ident=""), b"<" + b"a" * 250)
        self.assertEqual((s, b["error"]["code"]), (413, "payload_too_large"))

    def test_flags_stop_the_route(self):
        for flag, code, reason in (("read_only", "read_only", None), ("cache_only", "busy", "queue")):
            self.gw.app.flags.set(flag)
            s, _h, b = self.post()
            self.assertEqual((s, b["error"]["code"], b["error"].get("reason")), (503, code, reason), flag)
            self.gw.app.flags.clear(flag)
        self.assertEqual(self.post()[0], 200)


class Limits(Base):
    LIMITS = {"bench_per_hour": 2, "bench_per_day": 3, "rank_per_hour": 1}

    def test_hour_day_and_rank_windows(self):
        self.assertEqual([self.post()[0], self.post()[0]], [200, 200])
        s, h, b = self.post()
        self.assertEqual((s, b["error"]["reason"]), (429, "hour"))
        self.assertIn("changes this hour", b["error"]["message"])
        self.assertTrue(3500 <= int(h["Retry-After"]) <= 3600, h)
        self.assertEqual(self.post(request("rank"))[0], 200)                       # ranks have their own window
        s, _h, b = self.post(request("rank"))
        self.assertEqual((s, b["error"]["reason"]), (429, "hour"))
        self.assertIn("rankings", b["error"]["message"])
        self.assertEqual(self.post(ip="203.0.113.99")[0], 200)                     # another visitor
        self.gw.app.cfg.limits["bench_per_hour"] = 10
        self.assertEqual(self.post()[0], 200)                                      # third of the day
        s, _h, b = self.post()
        self.assertEqual((s, b["error"]["reason"]), (429, "day"))


class Waiting(Base):
    WORKER = False
    LIMITS = {"wait_s": 0, "rank_waiting": 2}

    def test_job_address_then_the_document_and_it_leaves_soon(self):
        gate = threading.Event()
        self.start_worker(gate=gate)
        s, _h, b = self.post()
        self.assertEqual((s, set(b)), (202, {"job", "state", "position", "poll_after_ms"}))
        gate.set()
        job = self.gw.app.jobs.get(b["job"])
        self.assertTrue(job.event.wait(10))
        self.assertEqual(job.ttl, jobs_mod.KEEP_BENCH_S)
        self.assertIsInstance(job.result["bench"], bytes)                          # kept as text, not as a document
        s, _h, doc = self.gw.json("GET", "/v1/jobs/" + b["job"])
        self.assertEqual((s, doc["state"], doc["kind"], doc["request"]), (200, "done", "bench", request()))
        self.assertLessEqual(job.ttl, time.monotonic() - job.finished + jobs_mod.DELIVERED_GRACE_S)
        self.gw.app.jobs.tick(job.finished + job.ttl + 1)
        self.assertIsNone(self.gw.app.jobs.get(b["job"]))
        self.assertEqual(self.gw.json("GET", "/v1/jobs/" + b["job"])[0], 404)

    def test_finished_results_held_are_bounded(self):
        self.start_worker()
        ids = []
        for i in range(jobs_mod.KEEP_BENCH_MAX + 3):
            s, _h, b = self.post(ip=f"198.51.100.{i}")
            self.assertEqual(s, 202)
            ids.append(b["job"])
            self.assertTrue(self.gw.app.jobs.get(b["job"]).event.wait(10))
        self.until(lambda: len(self.gw.app.jobs._jobs) == jobs_mod.KEEP_BENCH_MAX, "not bounded")
        self.assertIsNone(self.gw.app.jobs.get(ids[0]))
        self.assertIsNotNone(self.gw.app.jobs.get(ids[-1]))

    def test_one_at_a_time_per_visitor_states_and_ranks_apart(self):
        s, _h, _b = self.post()                                                    # nobody serves: it stays queued
        self.assertEqual(s, 202)
        t0 = time.monotonic()
        s, h, b = self.post()
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"], h["Retry-After"]), (429, "rate_limited", "inflight", "1"))
        self.assertGreaterEqual(time.monotonic() - t0, 0.2)                        # it waited a moment first
        self.assertEqual(self.post(request("rank"))[0], 202)                       # a rank does not wait for a state
        self.assertEqual(self.post(request("rank"))[0], 429)
        self.assertEqual(self.post(ip="203.0.113.9")[0], 202)
        tag = self.gw.app.limiter.tag("203.0.113.5")
        self.assertEqual((self.gw.app.limiter.used("bench", tag), self.gw.app.limiter.used("rank", tag)), (1, 1))   # a refusal is not charged

    def test_a_second_request_goes_through_when_the_first_ends_in_time(self):
        gate = threading.Event()
        self.start_worker(gate=gate)
        self.gw.app.bench_wait_s = 5.0
        self.assertEqual(self.post()[0], 202)
        threading.Timer(0.3, gate.set).start()
        self.assertEqual(self.post()[0], 202)

    def test_ranks_queued_on_the_server_are_bounded(self):
        for i in (1, 2):
            self.assertEqual(self.post(request("rank"), ip=f"198.51.100.{i}")[0], 202)
        s, h, b = self.post(request("rank"), ip="198.51.100.3")
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (503, "busy", "queue"))
        self.assertGreaterEqual(int(h["Retry-After"]), 10)
        self.assertEqual(self.gw.app.limiter.used("rank", self.gw.app.limiter.tag("198.51.100.3")), 0)
        names = sorted(os.listdir(self.gw.app.spool.queue))
        self.assertEqual([n.endswith(".rnk.job") for n in names], [True, True])
        self.assertEqual(self.post(ip="198.51.100.3")[0], 202)
        self.assertTrue(sorted(os.listdir(self.gw.app.spool.queue))[-1].endswith(".bch.job"))


class Line(Base):
    """The line of the slow views: a place told at once, first come first served, left by DELETE, apart from the reports' queue."""
    WORKER = False
    LIMITS = {"wait_s": 3, "rank_waiting": 4, "scan_waiting": 2, "queue_depth": 2}

    def rank(self, n):
        return self.post(request("rank"), ip=f"198.51.100.{n}")

    def test_the_place_is_told_at_once_and_moves(self):
        ids = []
        threading.Thread(target=lambda: ids.append(self.rank(1)[2]["job"]), daemon=True).start()     # nobody ahead: held for wait_s
        self.until(lambda: self.gw.app.spool.queue_depth() == 1, "not queued")
        t0 = time.monotonic()
        places = [self.rank(n)[2] for n in (2, 3)]
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual([p["position"] for p in places], [1, 2])
        self.assertEqual(self.gw.app.jobs.position(self.gw.app.jobs.get(places[1]["job"])), 2)
        self.assertEqual(self.gw.request("DELETE", "/v1/jobs/" + places[0]["job"])[0], 204)
        self.assertEqual(self.gw.json("GET", "/v1/jobs/" + places[1]["job"])[2]["position"], 1)
        self.assertEqual(self.gw.json("GET", "/v1/jobs/" + places[0]["job"])[0], 404)
        self.assertEqual(self.gw.app.spool.queue_depth(), 2)                       # its file left the disk too
        app, tag = self.gw.app, self.gw.app.limiter.tag("198.51.100.2")
        self.assertEqual(app.limiter.used("rank", tag), 0)                         # it never ran: not counted
        self.assertEqual(self.rank(2)[0], 202)                                     # the visitor can ask again at once
        app.cfg.limits["bench_per_hour"] = 1                                       # leaving is not free for ever
        job = next(j for j in app.jobs.active("bench", "rank") if j.tag == tag)
        self.assertEqual((self.gw.request("DELETE", "/v1/jobs/" + job.id)[0], app.limiter.used("rank", tag)), (204, 1))
        self.until(lambda: ids, "no answer")

    def test_what_a_visitor_asked_for_goes_before_the_scans_and_never_lacks_a_place(self):
        def ask(view, n):
            s, _h, b = self.post(request(view), ip=f"198.51.100.{n}")
            return s, b
        threading.Thread(target=ask, args=("slots", 1), daemon=True).start()       # nobody ahead: held for wait_s
        self.until(lambda: self.gw.app.spool.queue_depth() == 1, "not queued")
        s, scan = ask("slots", 2)
        self.assertEqual((s, scan["position"]), (202, 1))
        s, b = ask("slots", 3)
        self.assertEqual((s, b["error"]["reason"]), (503, "queue"))                 # the places of the scans are taken
        threading.Thread(target=ask, args=("rank", 4), daemon=True).start()
        self.until(lambda: self.gw.app.spool.queue_depth() == 3, "not queued")
        s, rank = ask("rank", 5)
        self.assertEqual((s, rank["position"]), (202, 1))                           # behind the other ranking only
        self.assertEqual(self.gw.json("GET", "/v1/jobs/" + scan["job"])[2]["position"], 3)
        self.assertEqual(self.gw.app.spool.queue_depth(ranks=False), 0)

    def test_a_running_job_goes_its_way(self):
        gate = threading.Event()
        self.start_worker(gate=gate)
        job = self.gw.app.jobs.submit("bench", body(request("rank")), release_id=self.gw.app.current_release().release_id, tag="t", lane="rank")
        self.until(lambda: job.state == "running", "not started")
        self.assertEqual(self.gw.request("DELETE", "/v1/jobs/" + job.id)[0], 204)
        self.assertIs(self.gw.app.jobs.get(job.id), job)
        gate.set()
        self.assertTrue(job.event.wait(10))
        self.assertEqual(job.state, "done")

    def test_only_workbench_jobs_can_be_dropped(self):
        job = self.gw.app.jobs.submit("report", b"x", release_id="r", tag="t")
        self.assertEqual(self.gw.json("DELETE", "/v1/jobs/" + job.id)[0], 404)
        self.assertEqual(self.gw.json("DELETE", "/v1/jobs/j_aaaaaaaaaaaaaaaaaaaaaaaaaa")[0], 404)
        self.assertEqual(self.gw.app.spool.queue_depth(), 1)

    def test_a_long_line_of_ranks_leaves_the_queue_of_reports_free(self):
        for i in range(4):
            self.gw.app.jobs.submit("bench", b"x", release_id="r", tag=str(i), lane="rank")
        for _ in range(2):
            self.gw.app.jobs.submit("report", b"x", release_id="r", tag="t")
        with self.assertRaises(jobs_mod.Busy):
            self.gw.app.jobs.submit("report", b"x", release_id="r", tag="t")
        self.assertEqual((self.gw.app.spool.queue_depth(), self.gw.app.spool.queue_depth(ranks=False)), (6, 2))


class Views(Base):
    LIMITS = {"bench_per_hour": 10, "rank_per_hour": 2, "download_per_hour": 1, "character_per_hour": 2}

    def test_each_view_has_its_lane_and_its_budget(self):
        app = self.gw.app
        lanes = []
        submit = app.jobs.submit

        def spy(*a, **k):
            lanes.append(k["lane"])
            return submit(*a, **k)
        app.jobs.submit = spy
        for view in ("state", "fight", "survival", "export", "rank", "slots"):
            s, _h, doc = self.post(request(view))
            self.assertEqual((s, doc["request"]["view"]), (200, view), str(doc))
        s, _h, _b = self.post(request("ddobuild", kind="file", ident=""), fixture_bytes())
        self.assertEqual(s, 200)
        self.assertEqual(lanes, ["bench"] * 4 + ["rank"] * 3)
        tag = app.limiter.tag("203.0.113.5")
        self.assertEqual([app.limiter.used(b, tag) for b in ("bench", "rank", "download", "character")], [4, 2, 1, 0])
        s, _h, b = self.post(request("ddobuild"))
        self.assertEqual((s, b["error"]["reason"]), (429, "hour"))
        self.assertIn("downloaded too many", b["error"]["message"])
        for want in (200, 200, 429):                              # the rules of a character are counted apart from the figures
            self.assertEqual(self.post(request("character"))[0], want)
        self.assertEqual(app.limiter.used("bench", tag), 4)
        s, _h, b = self.post(request("slots"))
        self.assertEqual((s, b["error"]["reason"]), (429, "hour"))
        self.assertIn("slot scans", b["error"]["message"])
        self.assertEqual(self.post(request("fight"))[0], 200)

    def test_a_download_is_offered_for_every_kind_of_build(self):
        s, _h, doc = self.post(request("ddobuild"))
        self.assertEqual((s, doc["request"]["view"]), (200, "ddobuild"), str(doc))

    def test_a_new_build_and_the_character_view_reach_the_worker(self):
        data = request("character", build={"kind": "new"}, character=character(), ask={"feat": {"level": 1, "slot": "Standard"}, "fix": False})
        s, _h, doc = self.post(data)
        self.assertEqual((s, doc["request"]), (200, data), str(doc))

    def test_slots_are_closed_with_the_rankings(self):
        self.gw.app.rank_offered = False
        self.assertEqual(self.post(request("slots"))[0], 400)

    def test_the_name_of_a_download_is_checked_again(self):
        import base64
        for given, want in (("My-Build-workbench.DDOBuild", "My-Build-workbench.DDOBuild"), ('a"\r\nX: y.DDOBuild', "build-workbench.DDOBuild"),
                            ("../x.DDOBuild", "build-workbench.DDOBuild")):
            job = jobs_mod.Job("j_x", "bench")
            job.result = {"ok": True, "bench_file": base64.b64encode(b"<x/>").decode(), "file_name": given, "cpu_ms": 1}
            self.gw.app.on_job_done(job, job.result, True)
            self.assertEqual((job.result["bench"], self.gw.app._file_headers(job)["Content-Disposition"]),
                             (b"<x/>", f'attachment; filename="{want}"'))


class RankClosed(Base):
    def test_a_release_without_the_ranking_part_refuses_rank_and_charges_nothing(self):
        app = self.gw.app
        app.rank_offered = os.path.isfile(os.path.join(app.cfg.release_dir, "service", "bench", "rank.py"))
        if app.rank_offered:
            self.skipTest("this release has the ranking part")
        s, _h, b = self.post(request("rank"))
        self.assertEqual((s, b["error"]["code"], b["error"]["message"]), (400, "bad_request", "Rankings of a slot are not available yet."))
        tag = app.limiter.tag("203.0.113.5")
        self.assertEqual((app.limiter.used("rank", tag), app.jobs._jobs, app.store.counter("rank_total")), (0, {}, 0))
        self.assertEqual((app.bench_bodies.held(), app.report_bodies.held(), app.bench_waiting.held()), (0, 0, 0))
        self.assertEqual(self.post()[0], 200)                                     # states are served

    def test_a_reload_reads_the_release_again(self):
        app = self.gw.app
        app.reload_release()
        self.assertEqual(app.rank_offered, os.path.isfile(os.path.join(app.cfg.release_dir, "service", "bench", "rank.py")))


class Uploads(Base):
    WORKER = False
    LIMITS = {"wait_s": 1}

    def test_waiting_requests_leave_the_upload_slots_free(self):
        app, gate = self.gw.app, threading.Event()
        self.start_worker("1", gate)
        self.start_worker("2", gate)
        app.bench_wait_s = 6
        ips = ("203.0.113.5", "203.0.113.6")
        for ip in ips:
            self.assertEqual(self.post(ip=ip)[0], 202)
        got = []
        threads = [threading.Thread(target=lambda ip=ip: got.append(self.post(ip=ip))) for ip in ips]
        for t in threads:
            t.start()
        self.until(lambda: app.bench_waiting.held() == 2, "no waiting requests")
        self.assertEqual((app.bench_bodies.held(), app.report_bodies.held()), (0, 0))
        s, _h, b = self.post(ip=ips[0])                                          # a third request of one visitor does not wait
        self.assertEqual((s, b["error"]["reason"], b["error"]["fix"]), (429, "inflight", "Try again in a second."))
        third = "203.0.113.7"
        s, _h, b = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"CF-Connecting-IP": third, "X-Pass": self.gw.pass_for(third)}))
        self.assertEqual(s, 202, b)
        self.assertEqual(self.post(ip=third)[0], 202)
        gate.set()
        for t in threads:
            t.join(20)
        self.assertEqual(sorted(r[0] for r in got), [200, 200])
        self.assertEqual(app.bench_waiting.held(), 0)

    def test_workbench_bodies_never_use_the_report_slots(self):
        app = self.gw.app
        self.start_worker()
        held = [app.report_bodies.take(None) for _ in range(app.cfg.limits["report_bodies_total"])]
        self.assertEqual(self.post()[0], 200)
        for h in held:
            h.release()
        held = [app.bench_bodies.take(None) for _ in range(app.cfg.limits["bench_bodies_total"])]
        s, _h, b = self.post()
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (503, "busy", "queue"))
        s, _h, _b = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Pass": self.gw.pass_for(None)}))
        self.assertEqual(s, 200)


class Lanes(unittest.TestCase):
    def setUp(self):
        self.s = sp.Spool(str(tmpdir("apitest-bench-lane-") / "spool"))
        self.s.ensure()
        for w in ("1", "2"):
            self.s.heartbeat(w)

    def put(self, lane="fast", low=False):
        j = sp.new_job_id()
        self.s.enqueue(j, "bench" if lane in ("bench", "rank") else "report", b"x", release_id="r", lane=lane, low=low)
        return j

    def age(self, job, seconds):
        name = next(n for n in os.listdir(self.s.queue) if job in n)
        os.rename(os.path.join(self.s.queue, name), os.path.join(self.s.queue, "%019d" % (time.time_ns() - seconds * 10 ** 9) + name[19:]))

    def test_scans_go_last_until_they_have_waited_long_enough(self):
        s1, s2, k, b, r, lv = self.put("rank", True), self.put("rank", True), self.put("rank"), self.put("bench"), self.put(), self.put("leveling")
        self.assertEqual(self.s.queued_jobs(), [b, k, r, lv, s1, s2])
        self.assertEqual([self.s.ranks_ahead(j) for j in (k, s1, s2, b)], [0, 1, 2, 0])
        self.age(s2, 91)
        self.assertEqual(self.s.queued_jobs(), [s2, b, k, r, lv, s1])
        self.assertEqual(self.s.ranks_ahead(k), 1)
        first = self.s.claim("1")
        self.assertEqual((first.job, first.header["lane"]), (s2, "rank"))           # the wall limit of the lane is read from the header
        self.assertEqual([self.s.ranks_ahead(j) for j in (s2, k, s1)], [0, 1, 2])   # the running one is ahead
        self.assertEqual({self.s.claim("2").job for _ in range(2)}, {b, r})         # short jobs still go through
        with self.assertRaises(sp.SpoolError):
            self.put("leveling", True)

    def test_a_long_line_of_ranks_does_not_hold_up_a_leveling_job(self):
        ranks = [self.put("rank") for _ in range(6)]
        for j in ranks:
            self.age(j, 10)
        first = self.s.claim("1")
        lv, later = self.put("leveling"), self.put("leveling")
        got = self.s.claim("2")
        self.assertEqual(got.job, lv)                                              # the other worker takes it at once
        self.s.finish(first)
        self.assertIsNone(self.s.claim("1"))                                       # and the ranks are not passed by the next one
        self.s.finish(got)
        self.assertEqual(self.s.claim("2").job, ranks[1])
        self.assertEqual(self.s.claim("1").job, later)

    def test_a_long_line_of_ranks_does_not_hold_up_the_states(self):
        ranks = [self.put("rank") for _ in range(4)]
        for j in ranks:
            self.age(j, 60)
        b1 = self.put("bench")
        first = self.s.claim("1")
        self.assertEqual(first.job, ranks[0])                                      # none has run for a while: its turn
        self.s.finish(first)
        b2 = self.put("bench")
        self.assertEqual([self.s.claim("1").job, self.s.claim("1").job], [b1, b2])       # one just ran: the states first
        second = self.s.claim("1")
        self.assertEqual(second.job, ranks[1])                                     # no state waits: no pause between ranks
        self.s.finish(second)
        self.put("bench")
        old = time.time() - sp.RANK_TURN_S - 1
        os.utime(os.path.join(self.s.root, sp.RANK_FILE), (old, old))
        self.assertEqual(self.s.claim("1").job, ranks[2])                          # states never stop: ranks still have their turn

    def test_a_rank_that_starts_while_its_place_is_read_is_not_ahead_of_itself(self):
        j = self.put("rank")
        order = self.s._claim_order

        def then_it_starts(names):
            out = order(names)
            self.s._claim_order = order
            self.assertEqual(self.s.claim("1").job, j)
            return out

        self.s._claim_order = then_it_starts
        self.assertEqual(self.s.ranks_ahead(j), 0)

    def test_a_scan_is_never_started_beside_a_rank(self):
        k, s = self.put("rank"), self.put("rank", True)
        first = self.s.claim("1")
        self.assertEqual(first.job, k)
        self.assertIsNone(self.s.claim("2"))
        self.s.finish(first)
        self.assertEqual(self.s.claim("2").job, s)
        self.put("rank")
        self.assertIsNone(self.s.claim("1"))                                       # nor a rank beside a scan

    def test_states_go_before_reports_until_a_report_has_waited_too_long(self):
        r1, b1, r2, b2 = self.put(), self.put("bench"), self.put(), self.put("bench")
        self.assertEqual(self.s.queued_jobs(), [b1, b2, r1, r2])
        self.assertEqual([self.s.claim("1").job, self.s.claim("1").job], [b1, b2])
        old = sorted(os.listdir(self.s.queue))[0]                                   # r1
        os.rename(os.path.join(self.s.queue, old), os.path.join(self.s.queue, "%019d" % (time.time_ns() - 6 * 10 ** 9) + old[19:]))
        b3 = self.put("bench")
        self.assertEqual(self.s.queued_jobs(), [r1, b3, r2])

    def test_one_rank_at_a_time_and_the_other_worker_stays_free(self):
        k1, k2 = self.put("rank"), self.put("rank")
        first = self.s.claim("1")
        self.assertEqual(first.job, k1)
        self.assertIsNone(self.s.claim("2"))                                        # nothing else waits, still no second rank
        lv = self.put("leveling")
        b = self.put("bench")
        self.assertEqual(self.s.claim("2").job, b)
        self.s.finish(first)
        self.assertEqual(self.s.claim("1").job, k2)
        self.assertEqual(self.s.queued_jobs(), [lv])

    def test_a_rank_waits_behind_a_leveling_job(self):
        self.put("leveling")
        k = self.put("rank")
        a = self.s.claim("1")
        self.assertIsNone(self.s.claim("2"))
        self.s.finish(a)
        self.assertEqual(self.s.claim("2").job, k)

    def test_a_rank_that_waited_is_not_passed_by_younger_leveling_jobs(self):
        self.s.heartbeat("1")
        self.s.heartbeat("2")
        self.put("leveling")
        running = self.s.claim("1")
        rank = self.put("rank")
        later = self.put("leveling")
        self.assertEqual(self.s.claim("2").job, later)                           # a fresh rank does not hold the worker idle
        for n in os.listdir(os.path.join(self.s.work, "2")):
            if n.endswith(".job"):
                os.unlink(os.path.join(self.s.work, "2", n))
        with unittest.mock.patch.object(sp, "RANK_PATIENCE_S", 0.0):
            state, report, later = self.put("bench"), self.put("fast"), self.put("leveling")
            self.assertEqual({self.s.claim("2").job for _ in range(2)}, {state, report})       # short jobs still go through
            self.assertIsNone(self.s.claim("2"))
            self.s.finish(running)
            self.assertEqual(self.s.claim("1").job, rank)
        self.assertEqual(later in self.s.queued_jobs(), True)

    def test_the_toggle_cap_is_the_one_of_the_engine_side(self):
        toggles = {f"t{i}": True for i in range(val.BENCH_TOGGLES_MAX)}
        val.parse_bench(body(request(conditions={"toggles": toggles})), 65536, 100)
        with self.assertRaises(val.ApiError):
            val.parse_bench(body(request(conditions={"toggles": dict(toggles, more=True)})), 65536, 100)
        try:
            from service.bench import conditions
            from service.errors import ServiceError
        except ImportError:
            self.skipTest("no service.bench.conditions in this checkout")
        conditions.normalise({"toggles": toggles})
        with self.assertRaises(ServiceError):
            conditions.normalise({"toggles": dict(toggles, more=True)})

    def test_workers_claiming_at_once_never_start_two_ranks(self):
        for w in "3456":
            self.s.heartbeat(w)
        for _ in range(20):
            for _i in range(6):
                self.put("rank")
            got, go = [], threading.Barrier(6)

            def take(w):
                go.wait()
                c = self.s.claim(w)
                if c:
                    got.append(c)
            threads = [threading.Thread(target=take, args=(w,)) for w in "123456"]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(len(got), 1)
            self.s.finish(got[0])
            for n in os.listdir(self.s.queue):
                os.unlink(os.path.join(self.s.queue, n))


STUB = '''import os, time
from service.errors import ServiceError


def bench(raw, request):
    ident = request["build"].get("id")
    if ident == "unknown-item":
        raise ServiceError("bad_request", "Unknown item: Goggles of Nothing.", "Pick an item from the list.")
    if ident == "crash":
        raise KeyError("Goggles of Secrets")
    if ident == "nan":
        return {"value": float("nan")}
    end = time.process_time() + 0.2
    while time.process_time() < end:
        pass
    return {"kind": "bench", "schema": 1, "engine_version": "stub", "file_bytes": len(raw), "view": request["view"],
            "figures": [{"key": "dps", "value": 1234.5, "label": "Estimated DPS"}], "pad": "x" * 300000}
'''


class RealWorker(unittest.TestCase):
    """A real worker process (``python3 -I``) with a stub ``service/bench.py``."""

    @classmethod
    def setUpClass(cls):
        cls.root = copy_tree(release_tree())
        shutil.rmtree(cls.root / "service" / "bench", ignore_errors=True)      # the real package would shadow the stub
        (cls.root / "service" / "bench.py").write_text(STUB, encoding="utf-8")
        shutil.rmtree(cls.root / "service" / "__pycache__", ignore_errors=True)
        cls.gw = Gateway(release_dir=cls.root, limits={"wait_s": 30, "bench_per_hour": 100})
        cls.gw.app.rank_offered = True
        cls.w = WorkerProc(cls.root, spool=cls.gw.app.spool)
        assert cls.w.wait_ready(), cls.w.log_text()

    @classmethod
    def tearDownClass(cls):
        cls.w.close()
        cls.gw.close()

    def post(self, data, raw=b""):
        return self.gw.json("POST", "/v1/bench", body(data, raw), dict(OCT, **{"X-Pass": self.gw.pass_for(None)}))

    def test_state_end_to_end_with_the_file_and_without(self):
        before = self.gw.app.breaker.used_ms(lane="bench")
        raw = fixture_bytes()
        s, h, doc = self.post(request(kind="file", ident=""), raw)
        self.assertEqual((s, doc["file_bytes"], doc["figures"][0]["value"], len(doc["pad"])), (200, len(raw), 1234.5, 300000), str(doc)[:500])
        self.assertGreater(int(h["Content-Length"]), 300000)
        s, _h, doc = self.post(request("rank", kind="example", ident="sample-1"))
        self.assertEqual((s, doc["file_bytes"], doc["view"]), (200, 0, "rank"))
        self.assertGreaterEqual(self.gw.app.breaker.used_ms(lane="bench") - before, 350)   # two jobs of 200 ms of real CPU

    def test_errors_of_the_function(self):
        s, _h, b = self.post(request(ident="unknown-item"))
        self.assertEqual((s, b["error"]["code"], b["error"]["message"]), (400, "bad_request", "Unknown item: Goggles of Nothing."))
        for ident in ("crash", "nan"):
            s, _h, b = self.post(request(ident=ident))
            self.assertEqual((s, b["error"]["code"]), (500, "internal_error"), ident)
        self.assertNotIn("Goggles of Secrets", self.w.log_text())
        self.assertNotIn("Goggles of Secrets", "".join(self.gw.logs))


@unittest.skipUnless((REPO / "service" / "bench").is_dir() or (REPO / "service" / "bench.py").is_file(), "no service.bench in this checkout")
class RealFunction(unittest.TestCase):
    """The real ``service.bench`` behind the route, on an uploaded synthetic build."""

    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()
        cls.gw = Gateway(release_dir=cls.root, limits={"wait_s": 60})
        cls.w = WorkerProc(cls.root, spool=cls.gw.app.spool)
        assert cls.w.wait_ready(), cls.w.log_text()

    @classmethod
    def tearDownClass(cls):
        cls.w.close()
        cls.gw.close()

    def post(self, data, raw):
        return self.gw.json("POST", "/v1/bench", body(data, raw), dict(OCT, **{"X-Pass": self.gw.pass_for(None)}))

    def test_the_answer_sent_back_gives_the_same_document(self):
        raw = fixture_bytes()
        first = request(kind="file", ident="", conditions=None)
        s, _h, doc = self.post(first, raw)
        self.assertEqual((s, doc["kind"], doc["schema"]), (200, "bench", 1), str(doc)[:800])
        self.assertEqual(doc["figures"][0]["key"], "dps")
        self.assertGreater(doc["figures"][0]["value"], 0)
        again = dict(first, gear=doc["gear"]["value"], conditions=doc["conditions"]["value"], engine=doc["build"]["engine"]["value"])
        s, _h, same = self.post(again, raw)                                          # the gateway's checks accept what the page holds
        self.assertEqual((s, same == doc), (200, True), str(same)[:800])
        s, _h, b = self.post(dict(first, gear={"slots": {"Goggles": {"item": "No Such Item"}}}), raw)
        self.assertEqual((s, b["error"]["code"]), (400, "bad_request"))
        self.assertIn("No Such Item", b["error"]["message"])

    @unittest.skipUnless((REPO / "service" / "bench" / "rank.py").is_file(), "no ranking part in this checkout")
    def test_a_rank_of_one_socket_starts_from_the_figure_of_the_state(self):
        raw = (REPO / "web" / "src" / "samples" / "sample-1.DDOBuild").read_bytes()
        s, _h, state = self.post(request(kind="file", ident="", conditions=None), raw)
        self.assertEqual(s, 200, str(state)[:800])
        ask = request("rank", kind="file", ident="", conditions=None, rank={"slot": "Goggles", "what": "augment", "index": 0})
        s, _h, doc = self.post(ask, raw)
        self.assertEqual((s, doc.get("kind"), doc.get("slot"), doc.get("what")), (200, "bench-rank", "Goggles", "augment"), str(doc)[:800])
        self.assertAlmostEqual(doc["base"]["dps"], state["figures"][0]["value"], delta=1e-3 * state["figures"][0]["value"])
        self.assertEqual(doc["priced"], len(doc["rows"]))
        dps = [r["dps"] for r in doc["rows"]]
        self.assertEqual(dps, sorted(dps, reverse=True))


@unittest.skipUnless((REPO / "service" / "bench" / "exportview.py").is_file(), "no export part in this checkout")
class Download(unittest.TestCase):
    """View "ddobuild" through the gateway and a real worker: an attachment, in the first answer or from the job address."""

    def run_it(self, wait_s):
        root = release_tree()
        gw = Gateway(release_dir=root, limits={"wait_s": wait_s})
        self.addCleanup(gw.close)
        w = WorkerProc(root, spool=gw.app.spool)
        self.addCleanup(w.close)
        assert w.wait_ready(), w.log_text()
        raw = (REPO / "web" / "src" / "samples" / "sample-1.DDOBuild").read_bytes()
        head = dict(OCT, **{"X-Pass": gw.pass_for(None)})
        first = request(kind="file", ident="", conditions=None)
        s, _h, doc = gw.json("POST", "/v1/bench", body(first, raw), head)
        if s == 202:
            doc = self.poll(gw, doc["job"])[2]
            doc = json.loads(doc)
        gear = doc["gear"]["value"]
        del gear["slots"]["Goggles"]
        s, h, got = gw.request("POST", "/v1/bench", body(dict(first, view="ddobuild", gear=gear), raw), head, timeout=60)
        if s == 202:
            s, h, got = self.poll(gw, json.loads(got)["job"])
        return gw, raw, s, h, got

    def poll(self, gw, job):
        end = time.monotonic() + 90
        while True:
            s, h, data = gw.request("GET", f"/v1/jobs/{job}")
            if h["Content-Type"].startswith("application/octet-stream") or json.loads(data).get("state") not in ("queued", "running"):
                return s, h, data
            self.assertLess(time.monotonic(), end)
            time.sleep(0.2)

    def test_attachment(self):
        for wait_s in (60, 0):
            with self.subTest(wait_s=wait_s):
                gw, raw, s, h, got = self.run_it(wait_s)
                self.assertEqual((s, h["Content-Type"]), (200, "application/octet-stream"), got[:400])
                self.assertRegex(h["Content-Disposition"], r'^attachment; filename="[A-Za-z0-9-]+-workbench\.DDOBuild"$')
                self.assertEqual(h["Cache-Control"], "no-store")
                self.assertTrue(got.lstrip(b"\xef\xbb\xbf \r\n").startswith(b"<") and got != raw)
                self.assertLess(len(got), len(raw))


class RankWall(unittest.TestCase):
    def test_the_worker_alarm_of_a_rank_is_twice_the_usual_one(self):
        from worker import worker as wk
        d = str(tmpdir("apitest-wall-") / "spool")
        w = wk.Worker(d, "1", rel={"release_id": "r"}, job_timeout=0.3, watchdog=30)
        w.spool.ensure()

        def slow(*_a):
            end = time.monotonic() + 0.45
            while time.monotonic() < end:
                pass
            return {"ok": True, "kind": "bench"}

        with unittest.mock.patch.object(wk, "run_job", slow):
            for lane, ok in (("bench", False), ("rank", True)):
                w.spool.enqueue(sp.new_job_id(), "bench", b"x", release_id="r", lane=lane)
                result = w.handle(w.spool.claim("1"))
                self.assertEqual((result["ok"], (result.get("error") or {}).get("code")), (ok, None if ok else "job_timeout"), lane)

    def test_the_gateway_wall_of_a_rank_is_twice_the_usual_one(self):
        d = str(tmpdir("apitest-wall-") / "spool")
        spool = sp.Spool(d)
        spool.ensure()
        table = jobs_mod.JobTable(spool, job_wall_s=10, log=lambda **_k: None)
        state = table.submit("bench", b"x", release_id="r", tag="a", lane="bench")
        rank = table.submit("bench", b"x", release_id="r", tag="a", lane="rank")
        for job in (state, rank):
            job.state, job.started = "running", time.monotonic() - 15
        table.tick()
        self.assertEqual((state.state, rank.state), ("error", "running"))
        rank.started = time.monotonic() - 21
        table.tick()
        self.assertEqual((rank.state, rank.result["error"]["code"]), ("error", "job_timeout"))


class WorkerHabits(unittest.TestCase):
    def test_states_wear_a_worker_ten_times_less(self):
        from worker.worker import Worker
        w = Worker(str(tmpdir("apitest-wear-") / "spool"), "1", rel={"release_id": "r"}, max_jobs=1, max_rss_mb=1e9)      # the size of the test process is not the subject
        w.spool.ensure()
        w.handle = lambda c: {"ok": True, "kind": "bench", "wall_ms": 1, "cpu_ms": 1, "job": c.job}
        for i in range(10):
            self.assertIsNone(w.should_recycle(), i)
            w.spool.enqueue(sp.new_job_id(), "bench", b"x", release_id="r", lane="bench")
            with contextlib.redirect_stdout(io.StringIO()):
                w._serve(w.spool.claim("1"))
        self.assertEqual(w.should_recycle(), "max_jobs")

    def test_a_job_that_arrives_during_the_warm_up_is_served_before_it_ends(self):
        w = WorkerProc(release_tree(), "--warmup-s", "60")
        self.addCleanup(w.close)
        job = w.submit("report", fixture_bytes())                                   # queued before the worker is up
        self.assertTrue(w.result(job, timeout=120)["ok"], w.log_text())
        end = time.monotonic() + 90
        while '"worker_warm"' not in w.log_text() and time.monotonic() < end:
            time.sleep(0.1)
        log = w.log_text()
        self.assertIn('"worker_warm"', log)
        self.assertLess(log.index('"event":"job"'), log.index('"event":"worker_warm"'), log)


if __name__ == "__main__":
    unittest.main()
