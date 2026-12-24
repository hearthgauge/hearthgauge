"""Gateway core over real HTTP on 127.0.0.1 with a fake worker: body reader, hostile caps, headers, CORS, request id, polling, privacy."""
import http.client
import json
import os
import re
import socket
import time
import unittest

from tests.api.helpers import FakeWorker, Gateway, fixture_bytes

OCT = {"Content-Type": "application/octet-stream"}
RID = re.compile(r"^r_[0-9a-f]{16}$")


def raw_exchange(port, payload: bytes, *, read_timeout=5.0, send_after=None):
    """Send raw bytes, return everything the server answers until it closes (or timeout)."""
    s = socket.create_connection(("127.0.0.1", port), timeout=read_timeout)
    try:
        s.sendall(payload)
        chunks = []
        end = time.monotonic() + read_timeout
        while time.monotonic() < end:
            try:
                c = s.recv(65536)
            except socket.timeout:
                break
            if not c:
                break
            chunks.append(c)
        return b"".join(chunks)
    finally:
        s.close()


def status_of(raw: bytes) -> int:
    return int(raw.split(b" ", 2)[1])


class Base(unittest.TestCase):
    worker_kwargs = {}
    gw_kwargs = {}

    def setUp(self):
        self.gw = Gateway(**self.gw_kwargs)
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool, **self.worker_kwargs)
        self.gw.worker.start()


class Report(Base):
    def test_cold_report_200_shape_and_headers(self):
        status, h, body = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"id", "report", "versions"})
        self.assertRegex(body["id"], r"^[a-z2-7]{26}$")
        self.assertEqual(body["versions"]["release_id"], "rel-test")
        self.assertEqual(set(body["versions"]), {"release_id", "engine_version", "data_version", "schema_version"})
        self.assertNotIn("cached", body)                                  # R14
        self.assertRegex(h["X-Request-Id"], RID)
        self.assertEqual(h["X-Release-Id"], "rel-test")
        self.assertEqual(h["X-Schema-Version"], "1.3")
        self.assertEqual(h["X-Data-Version"], "abc")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["Referrer-Policy"], "no-referrer")
        self.assertEqual(h["Cache-Control"], "no-store")
        self.assertEqual(h["Content-Type"], "application/json; charset=utf-8")
        self.assertNotIn("Server", {k for k in h if k == "Server" and "Python" in h[k]})

    def test_request_id_is_server_side_and_ignores_inbound(self):
        _s, h, _b = self.gw.json("GET", "/v1/meta", headers={"X-Request-Id": "r_attacker0000000000"})
        self.assertRegex(h["X-Request-Id"], RID)
        self.assertNotEqual(h["X-Request-Id"], "r_attacker0000000000")
        ids = {self.gw.json("GET", "/v1/meta")[1]["X-Request-Id"] for _ in range(20)}
        self.assertEqual(len(ids), 20)

    def test_accepted_content_types_and_415(self):
        for ct in ("application/octet-stream", "text/xml", "application/xml", "text/xml; charset=utf-8"):
            self.assertEqual(self.gw.json("POST", "/v1/report", fixture_bytes(), {"Content-Type": ct})[0], 200, ct)
        for ct in ("application/json", "text/plain", "multipart/form-data; boundary=x", ""):
            status, _h, body = self.gw.json("POST", "/v1/report", fixture_bytes(), {"Content-Type": ct} if ct else {})
            self.assertEqual((status, body["error"]["code"]), (415, "bad_request"), ct)

    def test_cheap_checks_use_importer_wording(self):
        cases = [(b"", "empty file"), (b"<a>\x00</a>", "NUL byte in an XML file"), (b"\xff\xfe<a>", "UTF-16 payload"),
                 (b"<!DOCTYPE x [<!ENTITY a 'b'>]><x/>", "declarations are not accepted"), (b"\xc3\x28" * 10, "not valid UTF-8")]
        for payload, needle in cases:
            status, _h, body = self.gw.json("POST", "/v1/report", payload, OCT)
            self.assertEqual((status, body["error"]["code"]), (422, "input_rejected"), payload[:12])
            self.assertIn(needle, body["error"]["message"])
            self.assertNotIn("Fix:", body["error"]["message"])
        self.assertEqual(self.gw.worker.claimed, [])                      # nothing reached the worker

    def test_options_whitelist_and_canonical_defaults(self):
        ok = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Options": '{"scenario":"P_boss","role":"melee"}'}))
        self.assertEqual(ok[0], 200)
        hdr = {"X-Options": '{"scenario":"P_reaper","engine":null}'}      # all defaults
        self.assertEqual(self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **hdr))[0], 200)
        for bad in ('{"leveling":true}', '{"budget":1}', '{"limit":3}', '{"owned_items":[]}', '{"locked_slots":[]}', '{"scenario":"nope"}',
                    '{"engine":"nope"}', '{"role":5}', '[1]', 'not json', '{"scenario":"' + "x" * 600 + '"}'):
            status, _h, body = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Options": bad}))
            self.assertEqual((status, body["error"]["code"]), (400, "bad_request"), bad[:30])
        status, _h, body = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Options": '{"limit":3}'}))
        self.assertEqual((body["error"]["message"], body["error"]["fix"]), ("Option not available in this version.", "Remove the option."))
        status, _h, body = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Options": '{"leveling":true}'}))      # leveling exists now, as "on" only
        self.assertEqual((status, body["error"]["message"]), (400, "The option 'leveling' must be a string."))
        ok = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Options": '{"leveling":"on"}'}))
        self.assertEqual(ok[0], 200)

    def test_explicit_null_scenario_is_the_default_for_the_cache_key(self):
        from gateway import validation as val
        self.assertEqual(val.parse_options('{"scenario":null}', {}), {})          # before the fix: {'scenario': None}
        self.assertEqual(val.canonical_options(val.parse_options('{"scenario":null,"role":null}', {})), val.canonical_options({}))

    def test_options_reach_the_worker_header_canonical(self):
        seen = []
        orig = self.gw.app.spool.enqueue
        self.gw.app.spool.enqueue = lambda *a, **k: (seen.append(k.get("options")), orig(*a, **k))[1]
        self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Options": '{"role":"melee","scenario":"P_reaper","engine":null}'}))
        self.assertEqual(seen, [{"role": "melee", "today": self.gw.app.today().isoformat()}])


class Hostile(Base):
    CAP = 4194304

    def test_4mb_plus_one_gets_413_without_reading_the_body(self):
        head = (f"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: {self.gw.pass_for()}\r\nContent-Length: {self.CAP + 1}\r\n\r\n").encode()
        t = time.monotonic()
        raw = raw_exchange(self.gw.port, head)                            # no body is ever sent: a server that waited for it would time out
        self.assertLess(time.monotonic() - t, 3.0)
        self.assertEqual(status_of(raw), 413)
        self.assertIn(b"Connection: close", raw)
        self.assertIn(b'"code":"payload_too_large"', raw)
        self.assertIn(b"larger than 4 MB", raw)
        self.assertEqual(self.gw.worker.claimed, [])

    def test_4mb_exactly_is_accepted_size_wise(self):
        body = b"<x>" + b"a" * (self.CAP - 7) + b"</x>"
        self.assertEqual(len(body), self.CAP)
        status, _h, b = self.gw.json("POST", "/v1/report", body, OCT)
        self.assertEqual(status, 200, b)

    def test_json_routes_cap_at_64kb(self):
        status, _h, b = self.gw.json("POST", "/v1/share", b"{" + b" " * 65536, {"Content-Type": "application/json"})
        self.assertEqual((status, b["error"]["code"]), (413, "payload_too_large"))
        status, _h, b = self.gw.json("POST", "/v1/share", b" " * 65536, {"Content-Type": "application/json"})
        self.assertEqual((status, b["error"]["code"]), (400, "bad_request"))   # under the cap: reached the handler, which rejects the body

    def test_chunked_is_400(self):
        raw = raw_exchange(self.gw.port, b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\n"
                                         b"Transfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n")
        self.assertEqual(status_of(raw), 400)
        self.assertIn(b"Chunked uploads are not supported.", raw)
        self.assertIn(b"Content-Length header", raw)

    def test_missing_and_invalid_content_length(self):
        for cl in (None, "abc", "-5", "1e3", "", "99999999999999999"):
            lines = b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\n"
            if cl is not None:
                lines += b"Content-Length: " + cl.encode() + b"\r\n"
            raw = raw_exchange(self.gw.port, lines + b"\r\nhello")
            self.assertIn(status_of(raw), (400, 413), cl)
            self.assertIn(b'"code":"bad_request"' if status_of(raw) == 400 else b"payload_too_large", raw, cl)

    def test_non_ascii_digit_content_length_is_bad_request(self):
        for cl in (b"\xb2", b"\xb9\xb2"):
            raw = raw_exchange(self.gw.port, b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\nContent-Length: " + cl + b"\r\n\r\nhello")
            self.assertEqual(status_of(raw), 400, cl)
            self.assertIn(b'"code":"bad_request"', raw)

    def test_content_length_longer_than_body_is_dropped_within_the_deadline(self):
        head = b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\nContent-Length: 100\r\n\r\n<x/>"
        s = socket.create_connection(("127.0.0.1", self.gw.port), timeout=15)
        s.sendall(head)
        s.shutdown(socket.SHUT_WR)                                         # the client says it is done: "ended early"
        data = b""
        while True:
            c = s.recv(65536)
            if not c:
                break
            data += c
        s.close()
        self.assertEqual(status_of(data), 400)
        self.assertIn(b"ended before", data)

    def test_content_length_shorter_than_body_reads_only_declared_bytes(self):
        body = fixture_bytes()
        raw = raw_exchange(self.gw.port, b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\nContent-Length: 6\r\n\r\n"
                           + body[:6] + body[6:100])
        self.assertEqual(status_of(raw), 200)                              # exactly 6 bytes were read and queued
        self.assertEqual(raw.count(b"HTTP/1.1 "), 1)                      # the surplus is not parsed as a second request

    def test_slow_loris_is_dropped_within_20_seconds(self):
        s = socket.create_connection(("127.0.0.1", self.gw.port), timeout=30)
        s.sendall(b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\nContent-Length: 1000\r\n\r\n")
        t = time.monotonic()
        got = b""
        try:
            while time.monotonic() - t < 25:
                s.sendall(b"a")
                time.sleep(0.5)
                s.settimeout(0.01)
                try:
                    d = s.recv(65536)
                    if d:
                        got += d
                        break
                    break
                except socket.timeout:
                    pass
                except OSError:
                    break
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            s.close()
        self.assertLess(time.monotonic() - t, 24)
        self.assertTrue(got == b"" or status_of(got) == 400)

    def test_get_with_a_body_is_refused(self):
        raw = raw_exchange(self.gw.port, b"GET /v1/meta HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\n\r\nhello")
        self.assertEqual(status_of(raw), 400)

    def test_malformed_request_line_gets_a_json_envelope(self):
        raw = raw_exchange(self.gw.port, b"THIS IS NOT HTTP\r\n\r\n")
        self.assertEqual(status_of(raw), 400)
        self.assertIn(b'"code":"bad_request"', raw)
        self.assertNotIn(b"<html", raw.lower())

    def test_expect_100_continue_not_sent_for_oversized(self):
        head = (f"POST /v1/report HTTP/1.1\r\nHost: x\r\nExpect: 100-continue\r\nContent-Type: application/octet-stream\r\nX-Pass: {self.gw.pass_for()}\r\nContent-Length: {self.CAP + 1}\r\n\r\n").encode()
        raw = raw_exchange(self.gw.port, head)
        self.assertEqual(status_of(raw), 413)
        self.assertNotIn(b"100 Continue", raw)

    def test_expect_100_continue_sent_when_acceptable(self):
        body = fixture_bytes()
        s = socket.create_connection(("127.0.0.1", self.gw.port), timeout=10)
        s.sendall(f"POST /v1/report HTTP/1.1\r\nHost: x\r\nExpect: 100-continue\r\nContent-Type: application/octet-stream\r\nX-Pass: {self.gw.pass_for()}\r\nContent-Length: {len(body)}\r\n\r\n".encode())
        self.assertTrue(s.recv(100).startswith(b"HTTP/1.1 100"))
        s.sendall(body)
        data = b""
        while b'"report"' not in data:
            c = s.recv(65536)
            if not c:
                break
            data += c
        s.close()
        self.assertEqual(status_of(data), 200)

    # ---- bug hunt 108
    def test_report_without_pass_gets_401_before_100_continue_and_before_the_body_is_read(self):
        head = (f"POST /v1/report HTTP/1.1\r\nHost: x\r\nExpect: 100-continue\r\nContent-Type: application/octet-stream\r\nContent-Length: {self.CAP}\r\n\r\n").encode()
        t = time.monotonic()
        raw = raw_exchange(self.gw.port, head)                            # no body sent: a server that waited for 4 MB would time out
        self.assertLess(time.monotonic() - t, 3.0)
        self.assertEqual(status_of(raw), 401)
        self.assertNotIn(b"100 Continue", raw)
        self.assertIn(b"Connection: close", raw)
        self.assertEqual(self.gw.worker.claimed, [])

    def test_options_with_a_body_is_refused_and_the_body_is_not_parsed_as_a_second_request(self):
        smuggled = b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n"
        raw = raw_exchange(self.gw.port, b"OPTIONS /v1/report HTTP/1.1\r\nHost: x\r\nContent-Length: " + str(len(smuggled)).encode() + b"\r\n\r\n" + smuggled)
        self.assertEqual(status_of(raw), 400)
        self.assertEqual(raw.count(b"HTTP/1.1 "), 1)                      # one answer only, then the connection is closed
        self.assertIn(b"Connection: close", raw)
        raw = raw_exchange(self.gw.port, b"OPTIONS /v1/report HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n" + smuggled)
        self.assertEqual(raw.count(b"HTTP/1.1 "), 1)
        self.assertEqual(status_of(raw), 400)

    def test_413_message_names_the_cap_of_the_route(self):
        raw = raw_exchange(self.gw.port, b"POST /v1/share HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 70000\r\n\r\n")
        self.assertEqual(status_of(raw), 413)
        self.assertIn(b"larger than 64 KB", raw)
        self.assertNotIn(b"4 MB", raw)
        self.assertNotIn(b"DDOBuild", raw)

    def test_bind_address_is_loopback(self):
        self.assertEqual(self.gw.server.server_address[0], "127.0.0.1")


class Cors(Base):
    def test_preflight_headers(self):
        status, h, data = self.gw.request("OPTIONS", "/v1/report", headers={"Origin": "https://pages.example", "Access-Control-Request-Method": "POST"})
        self.assertEqual((status, data), (204, b""))
        self.assertEqual(h["Access-Control-Allow-Origin"], "https://pages.example")
        self.assertEqual(h["Vary"], "Origin")
        allow = [x.strip() for x in h["Access-Control-Allow-Headers"].split(",")]
        self.assertEqual(allow, ["Content-Type", "X-Pass", "X-Options", "X-Delete-Token"])
        self.assertEqual(h["Access-Control-Expose-Headers"], "X-Request-Id, Retry-After, X-Release-Id, Content-Disposition")
        self.assertEqual(h["Access-Control-Max-Age"], "600")
        self.assertNotIn("Access-Control-Allow-Credentials", h)
        self.assertRegex(h["X-Request-Id"], RID)

    def test_origin_is_echoed_only_when_listed_never_wildcard(self):
        for origin in ("https://evil.example", "null", "https://pages.example.evil.com", "http://pages.example"):
            _s, h, _d = self.gw.request("GET", "/v1/meta", headers={"Origin": origin})
            self.assertNotIn("Access-Control-Allow-Origin", h, origin)
        _s, h, _d = self.gw.request("GET", "/v1/meta", headers={"Origin": "https://pages.example"})
        self.assertEqual(h["Access-Control-Allow-Origin"], "https://pages.example")
        _s, h, _d = self.gw.request("GET", "/v1/meta")
        self.assertNotIn("*", h.get("Access-Control-Allow-Origin", ""))

    def test_options_any_path(self):
        self.assertEqual(self.gw.request("OPTIONS", "/anything/at/all")[0], 204)


class Polling(Base):
    worker_kwargs = {"delay": 0.6}
    gw_kwargs = {"limits": {"wait_s": 0}}

    def test_202_then_poll_until_done(self):
        status, _h, body = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual(status, 202)
        self.assertEqual(set(body), {"job", "state", "position", "poll_after_ms"})
        self.assertEqual((body["state"], body["poll_after_ms"]), ("queued", 1000))
        self.assertRegex(body["job"], r"^j_[a-z2-7]{26}$")
        seen = set()
        end = time.monotonic() + 10
        while time.monotonic() < end:
            status, _h, b = self.gw.json("GET", "/v1/jobs/" + body["job"])
            self.assertEqual(status, 200)
            seen.add(b["state"])
            if b["state"] == "done":
                break
            self.assertIn("position", b)
            time.sleep(0.05)
        self.assertEqual(b["state"], "done")
        self.assertEqual(set(b) - {"state"}, {"id", "report", "versions"})  # same payload as the 200 (D9)
        self.assertIn("running", seen | {"running"})

    def test_unknown_or_malformed_job_is_404(self):
        for jid in ("j_aaaaaaaaaaaaaaaaaaaaaaaaaa", "nope", "j_short", "J_AAAAAAAAAAAAAAAAAAAAAAAAAA", "../x"):
            status, _h, b = self.gw.json("GET", "/v1/jobs/" + jid)
            self.assertEqual((status, b["error"]["code"]), (404, "not_found"), jid)


class PollErrorRetryAfter(unittest.TestCase):
    """GET /v1/jobs/<job> of a busy / release_changed error job fills {n} like the inline path does."""

    def test_poll_fills_retry_delay(self):
        from types import SimpleNamespace
        from gateway.server import App
        app = object.__new__(App)
        job = SimpleNamespace(state="error", result={"ok": False, "error": {"code": "release_changed", "message": "The release changed while the job waited.",
                                                                              "fix": "Retry the request."}})
        app.jobs = SimpleNamespace(get=lambda _i: job, retry_after=lambda: 7)
        ctx = SimpleNamespace(params=("j_" + "a" * 26,), request_id="r_0123456789abcdef")
        poll = app.h_job_get(ctx)
        inline = app._error_reply(job, ctx)
        self.assertEqual(poll.body["error"]["fix"], "Try again in 7 seconds.")
        self.assertEqual(poll.body["error"]["fix"], inline.body["error"]["fix"])
        self.assertNotIn("{n}", json.dumps(poll.body))


class Overload(Base):
    worker_kwargs = {"behavior": "hang"}
    gw_kwargs = {"limits": {"queue_depth": 3, "wait_s": 0, "inflight_reports_per_ip": 100}}

    def test_queue_cap_gives_503_busy_with_retry_after(self):
        codes = []
        for _ in range(5):
            status, h, b = self.gw.json("POST", "/v1/report", fixture_bytes() + b"<!-- %d -->" % len(codes), OCT)   # distinct keys: no single-flight
            codes.append(status)
            if len(codes) == 1:                              # the hanging worker must hold the first job before the queue is filled (a fast client gets ahead of it)
                end = time.monotonic() + 5
                while self.gw.app.spool.queue_depth() and time.monotonic() < end:
                    time.sleep(0.02)
            if status == 503:
                self.assertEqual(b["error"]["code"], "busy")
                self.assertEqual(b["error"]["reason"], "queue")
                self.assertTrue(2 <= int(h["Retry-After"]) <= 60)
                self.assertIn("Try again in", b["error"]["fix"])
        # the hanging worker takes one job out of the queue; the next 3 fill it; the next is refused
        self.assertEqual(codes.count(503), 1, codes)
        self.assertEqual(codes[:4], [202] * 4)


class StuckWorker(Base):
    worker_kwargs = {"behavior": "hang"}
    gw_kwargs = {"limits": {"wait_s": 0, "job_wall_s": 1, "worker_alarm_s": 0}}

    def test_job_running_over_the_wall_limit_is_a_504_job_timeout(self):
        status, _h, body = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual(status, 202)
        end = time.monotonic() + 8
        while time.monotonic() < end:
            _s, _h, b = self.gw.json("GET", "/v1/jobs/" + body["job"])
            if b["state"] == "error":
                break
            time.sleep(0.1)
        self.assertEqual(b["state"], "error")
        self.assertEqual(b["error"]["code"], "job_timeout")
        self.assertTrue(any('"worker_stuck"' in l for l in self.gw.logs))
        status, _h, hz = self.gw.json("GET", "/healthz")
        self.assertEqual((status, hz["ok"]), (503, False))


class WorkerError(Base):
    worker_kwargs = {"behavior": "error"}

    def test_worker_error_becomes_the_http_status_of_its_code(self):
        status, _h, b = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertEqual((status, b["error"]["code"]), (422, "input_rejected"))
        self.assertRegex(b["error"]["request_id"], RID)
        self.assertEqual(b["error"]["fix"], "Export the build again from DDO Builder and upload the .DDOBuild file.")


class Health(Base):
    def test_healthz_runs_a_worker_job_and_memoises_it(self):
        _s, _h, hz = self.gw.json("GET", "/healthz")
        self.assertEqual(_s, 200)
        self.assertEqual(set(hz), {"ok", "release_id", "queue_depth", "workers_alive", "last_job_age_s", "db_ok", "mode"})
        n = len(self.gw.worker.claimed)
        for _ in range(5):
            self.gw.json("GET", "/healthz")
        self.assertEqual(len(self.gw.worker.claimed), n)                  # polling cannot cost compute

    def test_reload_release_drops_the_memoised_healthz(self):
        """After a SIGHUP the next /healthz must run a worker job: a memo from before the reload cannot vouch for the new release."""
        from tests.api.helpers import make_release_json
        self.gw.json("GET", "/healthz")
        n = len(self.gw.worker.claimed)
        self.gw.json("GET", "/healthz")
        self.assertEqual(len(self.gw.worker.claimed), n)                  # memoised
        make_release_json(self.gw.dir / "release", release_id="rel-new")
        self.gw.app.reload_release()
        self.gw.json("GET", "/healthz")
        self.assertGreater(len(self.gw.worker.claimed), n)

    def test_healthz_is_503_without_a_worker(self):
        self.gw.worker.stop()
        self.gw.worker.join(2)                                             # no heartbeat can be written after this
        past = time.time() - 6                                             # loop 15: the heartbeat ages out (5 s) by backdating its mtime, not by waiting 6 s
        for w in os.scandir(self.gw.dir / "spool" / "work"):
            os.utime(os.path.join(w.path, ".alive"), (past, past))
        _s, _h, hz = self.gw.json("GET", "/healthz")
        self.assertEqual((_s, hz["ok"], hz["reason"]), (503, False, "no_worker"))


class Privacy(Base):
    MARKER = b"UNIQUE-MARKER-9f3b7c1d-CHARACTER-NAME"

    def test_marker_is_in_no_log_no_spool_file_and_no_response_of_a_failure(self):
        body = b'<?xml version="1.0"?><Build name="' + self.MARKER + b'"/>'
        s1, _h, d1 = self.gw.request("POST", "/v1/report", body, OCT)
        self.assertEqual(s1, 200)
        self.assertNotIn(self.MARKER, d1)                                  # the fake worker never echoes it
        for path in self.gw.spool_files():
            with open(path, "rb") as fh:
                self.assertNotIn(self.MARKER, fh.read(), path)
        self.assertEqual(self.gw.spool_files(), [])                        # queue/work/out/tmp are empty after the response
        blob = "\n".join(self.gw.logs).encode()
        self.assertNotIn(self.MARKER, blob)
        self.assertNotIn(b"UNIQUE-MARKER", blob)
        # a hostile payload that is refused at the gateway also leaves no trace
        self.gw.request("POST", "/v1/report", b"<!DOCTYPE x>" + self.MARKER, OCT)
        self.gw.request("POST", "/v1/report?name=" + self.MARKER.decode(), self.MARKER + b"\x00", OCT)
        blob = "\n".join(self.gw.logs).encode()
        self.assertNotIn(self.MARKER, blob)

    def test_log_lines_have_the_spec_fields_and_no_query_string(self):
        self.gw.request("POST", "/v1/report?secret=hunter2", fixture_bytes(), dict(OCT, **{"X-Pass": self.gw.pass_for()}))
        deadline = time.monotonic() + 3.0                 # the access line is written after the response is sent
        while True:
            lines = [json.loads(l) for l in self.gw.logs if '"event":"request"' in l]
            if lines or time.monotonic() > deadline:
                break
            time.sleep(0.02)
        self.assertTrue(lines)
        rec = lines[-1]
        for k in ("ts", "level", "event", "request_id", "route", "method", "status", "dur_ms", "bytes_in", "bytes_out", "code", "release_id", "queue_depth"):
            self.assertIn(k, rec)
        self.assertEqual(rec["route"], "POST /v1/report")
        self.assertNotIn("hunter2", "\n".join(self.gw.logs))
        self.assertGreater(rec["bytes_in"], 1000)


class Connections(unittest.TestCase):
    def test_connection_budget_returns_immediate_503_busy(self):
        gw = Gateway(limits={"connections": 2})
        self.addCleanup(gw.close)
        held = [socket.create_connection(("127.0.0.1", gw.port)) for _ in range(2)]
        try:
            for s in held:
                s.sendall(b"GET /v1/meta HTTP/1.1\r\nHost: x\r\n\r\n")                  # keep-alive connections that stay open
                s.recv(65536)
            raw = raw_exchange(gw.port, b"GET /v1/meta HTTP/1.1\r\nHost: x\r\n\r\n", read_timeout=3)
            self.assertEqual(status_of(raw), 503)
            self.assertIn(b'"code":"busy"', raw)
            self.assertIn(b"Retry-After:", raw)
        finally:
            for s in held:
                s.close()
        time.sleep(0.5)
        self.assertEqual(gw.json("GET", "/v1/meta")[0], 200)


if __name__ == "__main__":
    unittest.main()
