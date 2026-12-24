"""Hostile input through HTTP (03-api.md 5.4, API-10): oversized, compressed and archive payloads, wrong content types, XML tricks, path and header
tricks, forged passes, option and JSON abuse. Gateway level (fake worker: nothing hostile may reach the queue) and engine level (real worker:
whatever passes the cheap checks ends in 200 or a catalogued 4xx, never a 5xx, and the worker survives)."""
import gzip
import json
import time
import unittest
import zlib

from tests.api.helpers import FakeWorker, Gateway, WorkerProc, fixture_bytes, release_tree
from tests.api.test_server import OCT, raw_exchange, status_of

JSON = {"Content-Type": "application/json"}
CATALOGUED = {"bad_request", "input_rejected", "payload_too_large", "pass_required", "rate_limited", "not_found", "method_not_allowed", "unsupported_engine",
              "incompatible_answers", "gone", "forbidden", "release_mismatch", "link_not_supported"}


def zip_bomb(megabytes=200) -> bytes:
    """A real zip archive of ``megabytes`` MB of zeros: a few hundred KB on the wire."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        with z.open("build.DDOBuild", "w", force_zip64=True) as f:
            chunk = b"\0" * (1 << 20)
            for _ in range(megabytes):
                f.write(chunk)
    return buf.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway()
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool)
        self.gw.worker.start()

    def refused(self, payload, headers=OCT, status=(422,), code="input_rejected", path="/v1/report"):
        t0 = time.monotonic()
        s, _h, b = self.gw.json("POST", path, payload, headers)
        self.assertIn(s, status, (payload[:20], b))
        self.assertEqual(b["error"]["code"], code, payload[:20])
        self.assertLess(time.monotonic() - t0, 5.0)
        return b


class Payloads(Base):
    def test_zip_bomb_is_refused_without_decompression_and_never_queued(self):
        bomb = zip_bomb()
        self.assertLess(len(bomb), 4 * 1024 * 1024)                     # it fits the size cap: the cheap checks must stop it
        self.refused(bomb)
        self.refused(bomb, dict(OCT, **{"Content-Encoding": "gzip"}))   # a lying Content-Encoding changes nothing: the gateway never decodes
        self.assertEqual(self.gw.worker.claimed, [])

    def test_a_link_instead_of_a_file_is_refused_before_any_work(self):
        for payload in (b"https://www.ddobuildhub.com/build/x", b"www.example.test/a", b"\xef\xbb\xbf http://example.test"):
            self.refused(payload, code="link_not_supported")
        self.assertEqual(self.gw.worker.claimed, [])

    def test_gzip_and_zlib_and_other_binary_payloads(self):
        xml = fixture_bytes()
        for payload in (gzip.compress(xml), zlib.compress(xml), b"PK\x03\x04\x00" + b"A" * 100, b"\x89PNG\r\n\x1a\n" + b"x" * 50, b"%PDF-1.7\n\xe2\xe3\xcf\xd3",
                        b"MZ\x90\x00" + b"\x00" * 60, bytes(range(256)) * 4):
            self.refused(payload)
        self.assertEqual(self.gw.worker.claimed, [])

    def test_gzip_bomb_of_zeros_is_small_on_the_wire_and_refused(self):
        bomb = gzip.compress(b"\0" * (100 << 20), 9)
        self.assertLess(len(bomb), 200_000)
        self.refused(bomb)

    def test_xml_entity_and_dtd_tricks_never_reach_the_worker(self):
        laughs = (b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]><lolz>&lol2;</lolz>')
        xxe = b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><d>&x;</d>'
        for payload in (laughs, xxe, b'<?xml-stylesheet href="http://127.0.0.1:9/x.xsl"?><a/>', b"<!ELEMENT a ANY>", b"<!ATTLIST a b CDATA #IMPLIED>",
                        b"<!DocType a>", b"<A/><!eNtItY x 'y'>", b"\xef\xbb\xbf<!DOCTYPE a><a/>"):
            self.refused(payload)
        self.assertEqual(self.gw.worker.claimed, [])

    def test_encoding_tricks(self):
        for payload in (b'<?xml version="1.0" encoding="UTF-16"?><a/>', b'<?xml version="1.0" encoding="ISO-8859-1"?><a/>',
                        "<a/>".encode("utf-16"), "<a/>".encode("utf-16-le"), b"<a>\x00</a>", b"\x00", b"<a>\xc0\xaf</a>", b"<a>\xed\xa0\x80</a>"):
            self.refused(payload)
        self.assertEqual(self.gw.worker.claimed, [])

    def test_empty_payload_is_refused_at_the_gateway(self):
        self.refused(b"")
        self.assertEqual(self.gw.worker.claimed, [])

    def test_oversized_bodies_get_413_and_the_connection_is_closed(self):
        s, _h, b = self.gw.json("POST", "/v1/share", b" " * 65537, JSON)
        self.assertEqual((s, b["error"]["code"]), (413, "payload_too_large"))
        raw = raw_exchange(self.gw.port, b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\nContent-Length: 4194305\r\n\r\n")
        self.assertEqual(status_of(raw), 413)
        self.assertIn(b"Connection: close", raw)
        raw = raw_exchange(self.gw.port, b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\nContent-Length: 99999999999\r\n\r\n")
        self.assertEqual(status_of(raw), 413)
        raw = raw_exchange(self.gw.port, b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\nContent-Length: 999999999999999999999\r\n\r\n")
        self.assertEqual(status_of(raw), 400)
        self.assertEqual(self.gw.worker.claimed, [])

    def test_wrong_content_types_are_415(self):
        for ct in ("text/html", "application/x-www-form-urlencoded", "multipart/form-data; boundary=----x", "application/zip", "application/gzip",
                   "image/png", "application/octet-stream-x", "TEXT/PLAIN", "application/json", "*/*", "text/xml/x"):
            self.refused(fixture_bytes(), {"Content-Type": ct}, status=(415,), code="bad_request")
        self.refused(fixture_bytes(), {}, status=(415,), code="bad_request")
        self.assertEqual(self.gw.worker.claimed, [])
        for ct in ("APPLICATION/OCTET-STREAM", "Text/Xml;charset=utf-8", "application/xml ; x=y"):
            self.assertEqual(self.gw.json("POST", "/v1/report", fixture_bytes(), {"Content-Type": ct})[0], 200, ct)


class Paths(Base):
    def test_path_tricks_are_404_or_405_never_a_file(self):
        paths = ["/v1/../etc/passwd", "/v1/results/../../etc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "/v1/results/%2e%2e%2f%2e%2e%2fetc%2fpasswd",
                 "/v1//meta", "/v1/meta/", "/v1/meta/..", "/v1/results/abcdefghijkl/extra", "/v1/jobs/j_%00", "/v1/jobs/..%2f..%2fmeta",
                 "/v1/results/" + "a" * 5000, "/V1/META", "/v1/meta%00.json", "/v1/results/ABCDEFGHIJKL", "/v1/results/abcdefghij%6bl",
                 "/.git/config", "/RELEASE.json", "/data/items.json", "/v1/data/../../RELEASE.json", "/etc/passwd", "/proc/self/environ", "/\\\\host\\share"]
        for p in paths:
            s, _h, data = self.gw.request("GET", p)
            self.assertIn(s, (400, 404, 405), p)
            self.assertNotIn(b"root:", data)
            self.assertNotIn(b'"engine_version"', data, p)
            if data:
                self.assertIn("error", json.loads(data), p)

    def test_share_and_job_ids_are_matched_exactly(self):
        for sid in ("abcdefghijk", "abcdefghijklm", "abcdefghijk1", "abcdefghijk!", "ABCDEFGHIJKL", "abcdefghijk%C3%A9", "abcdefghijkl%20", "abcdefghijkl;x=1"):
            self.assertEqual(self.gw.json("GET", "/v1/results/" + sid)[0], 404, sid)
            self.assertEqual(self.gw.request("DELETE", "/v1/results/" + sid, None, {"X-Delete-Token": "t"})[0], 404, sid)
        for jid in ("j_" + "a" * 25, "j_" + "a" * 27, "J_" + "a" * 26, "j_" + "A" * 26, "x" * 28, "j_" + "a" * 25 + "1"):
            self.assertEqual(self.gw.json("GET", "/v1/jobs/" + jid)[0], 404, jid)

    def test_a_query_string_changes_nothing_and_is_never_logged(self):
        s, _h, _b = self.gw.json("GET", "/v1/meta?callback=alert(1)&secret=Qx9-TOKEN")
        self.assertEqual(s, 200)
        self.assertNotIn("Qx9-TOKEN", "\n".join(self.gw.logs))
        self.assertEqual(self.gw.json("GET", "/v1/meta#frag")[0], 200)

    def test_very_long_path_and_headers_are_refused_by_the_parser(self):
        raw = raw_exchange(self.gw.port, b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertIn(status_of(raw), (400, 414))
        raw = raw_exchange(self.gw.port, b"GET /v1/meta HTTP/1.1\r\nHost: x\r\nX-Big: " + b"a" * 70000 + b"\r\n\r\n")
        self.assertIn(status_of(raw), (400, 431))
        many = b"".join(b"X-H%d: v\r\n" % i for i in range(300))
        raw = raw_exchange(self.gw.port, b"GET /v1/meta HTTP/1.1\r\nHost: x\r\n" + many + b"\r\n")
        self.assertIn(status_of(raw), (400, 431))

    def test_a_double_slash_is_collapsed_by_the_parser_and_is_the_same_route(self):
        self.assertEqual(self.gw.json("GET", "//v1/meta")[0], 200)
        self.assertEqual(self.gw.json("GET", "//etc/passwd")[0], 404)

    def test_a_second_request_smuggled_behind_a_body_is_not_answered(self):
        raw = raw_exchange(self.gw.port, b"POST /v1/report HTTP/1.1\r\nHost: x\r\nContent-Type: application/octet-stream\r\nX-Pass: " + self.gw.pass_for().encode() + b"\r\nContent-Length: 4\r\n"
                                         b"X-Options: {}\r\n\r\nabcd" + b"GET /v1/meta HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertEqual(raw.count(b"HTTP/1.1 "), 1)                                  # no pipelining after a body: one answer, then close


class JsonAndOptions(Base):
    def test_json_routes_refuse_non_objects_unknown_keys_and_deep_nesting(self):
        bodies = [b"", b"null", b"[]", b"1", b'"x"', b"{", b'{"id":1}', b'{"id":"abcdefgh","extra":1}', b'{"id":["abcdefgh"]}', b'{"id":null}',
                  b"\xff\xfe{}", b'{"id":"' + b"a" * 41 + b'"}', ("[" * 60000).encode(), b'{"id":' * 9000 + b"1" + b"}" * 9000, b'{"id":"\xc3\x28"}']
        for body in bodies:
            s, _h, b = self.gw.json("POST", "/v1/share", body, JSON)
            self.assertEqual((s, b["error"]["code"]), (400, "bad_request"), body[:16])
        s, _h, b = self.gw.json("POST", "/v1/pass", ("[" * 60000).encode(), JSON)
        self.assertEqual((s, b["error"]["code"]), (400, "bad_request"))

    def test_options_header_abuse(self):
        for bad in ("[" * 400, '{"scenario":"P_reaper","scenario":"P_boss"}x', '{"__proto__":{"a":1}}', '{"scenario":"P_‮reaper"}', "\x01", '{"role":["melee"]}',
                    "{" + '"a":1,' * 100 + '"b":1}'):
            try:
                s, _h, b = self.gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"X-Options": bad}))
            except UnicodeEncodeError:
                continue                                                              # the client library could not even send it
            self.assertEqual((s, b["error"]["code"]), (400, "bad_request"), bad[:20])
        self.assertEqual(self.gw.worker.claimed, [])


class Passes(Base):
    def test_forged_replayed_foreign_and_expired_passes(self):
        gw = Gateway(auto_pass=False)
        self.addCleanup(gw.close)
        gw.worker = FakeWorker(gw.app.spool)
        gw.worker.start()
        good = gw.pass_for("198.51.100.1")
        forged = Gateway(auto_pass=False, pass_key="another-key", start_jobs=False)
        self.addCleanup(forged.close)
        cases = {"none": None, "empty": "", "garbage": "a.b", "huge": "x" * 5000, "forged key": forged.pass_for("198.51.100.1"),
                 "tampered": good[:-2] + ("AA" if not good.endswith("AA") else "BB"), "other network": good,
                 "expired": gw.pass_for("198.51.100.1", now=time.time() - 1000)}
        for name, value in cases.items():
            ip = "198.51.100.2" if name == "other network" else "198.51.100.1"
            h = dict(OCT, **{"CF-Connecting-IP": ip})
            if value is not None:
                h["X-Pass"] = value
            s, _h, b = gw.json("POST", "/v1/report", fixture_bytes(), h)
            self.assertEqual((s, b["error"]["code"]), (401, "pass_required"), name)
        s, _h, b = gw.json("POST", "/v1/compare", b'{"a":"abcdefgh","b":"abcdefgh"}', JSON)
        self.assertEqual((s, b["error"]["code"]), (401, "pass_required"))
        self.assertEqual(gw.worker.claimed, [])
        ok = gw.json("POST", "/v1/report", fixture_bytes(), dict(OCT, **{"CF-Connecting-IP": "198.51.100.1", "X-Pass": good}))
        self.assertEqual(ok[0], 200)

    def test_a_pass_is_checked_before_the_body_is_parsed_or_queued(self):
        gw = Gateway(auto_pass=False, start_jobs=False)
        self.addCleanup(gw.close)
        s, _h, b = gw.json("POST", "/v1/report", b"<!DOCTYPE x>", OCT)
        self.assertEqual((s, b["error"]["code"]), (401, "pass_required"))

    def test_many_compare_requests_hit_the_hourly_limit_without_work(self):
        n429 = 0
        for _ in range(80):
            s, _h, b = self.gw.json("POST", "/v1/compare", b'{"a":"aaaaaaaaaaaaaaaaaaaaaaaaaa","b":"bbbbbbbbbbbbbbbbbbbbbbbbbb"}', JSON)
            self.assertIn(s, (404, 429), b)
            n429 += s == 429
        self.assertEqual(n429, 80 - self.gw.app.cfg.limits["compare_per_hour"])
        self.assertEqual(self.gw.worker.claimed, [])


class Engine(unittest.TestCase):
    """A REAL worker: what passes the cheap checks reaches the importer, which must answer with a catalogued code and survive."""

    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()
        cls.gw = Gateway(release_dir=cls.root, limits={"report_per_hour": 1000})
        cls.w = WorkerProc(cls.root, spool=cls.gw.app.spool)
        if not cls.w.wait_ready():
            raise RuntimeError(cls.w.log_text())

    @classmethod
    def tearDownClass(cls):
        cls.w.close()
        cls.gw.close()

    def post(self, payload):
        t0 = time.monotonic()
        s, _h, b = self.gw.json("POST", "/v1/report", payload, OCT)
        self.assertIsNone(self.w.proc.poll(), "the worker died")
        return s, b, time.monotonic() - t0

    def assertCatalogued(self, s, b, name):
        self.assertTrue(s == 200 or (s in (400, 413, 415, 422) and b["error"]["code"] in CATALOGUED), (name, s, b))

    def test_nesting_attributes_and_text_floods(self):
        payloads = {
            "nesting 50k": b"<a>" * 50000 + b"</a>" * 50000,
            "nesting 1M open": b"<a>" * 1_300_000,
            "attributes 100k": b"<a " + b" ".join(b"a%d='1'" % i for i in range(100000)) + b"/>",
            "one 3MB text node": b"<a>" + b"x" * 3_000_000 + b"</a>",
            "many siblings": b"<a>" + b"<b/>" * 600_000 + b"</a>",
            "unclosed": b"<a><b>",
            "not xml": b"just text " * 1000,
            "bom + junk": b"\xef\xbb\xbf" + b"\x01" * 20,
            "cdata flood": b"<a><![CDATA[" + b"]]]]><![CDATA[>" * 50000 + b"]]></a>",
            "char refs": b"<a>" + b"&#x41;" * 500000 + b"</a>",
            "undefined entity": b"<a>&nope;</a>",
            "comment flood": b"<a>" + b"<!---->" * 400000 + b"</a>",
            "pi flood": b"<a>" + b"<?x y?>" * 400000 + b"</a>",
            "namespace flood": b"<a " + b" ".join(b"xmlns:n%d='u%d'" % (i, i) for i in range(50000)) + b"/>",
        }
        for name, payload in payloads.items():
            s, b, dt = self.post(payload)
            self.assertCatalogued(s, b, name)
            self.assertLess(dt, 25.0, name)

    def test_empty_and_one_byte_files_are_refused_by_the_engine(self):
        for payload in (b"<", b" ", b"\n\n", b"<a/>", b"PK\x03\x04" + b"A" * 100, b"%PDF-1.7 text", b"GIF89a", b"{}", b"[1,2,3]", b"<html><body>hi</body></html>"):
            s, b, _dt = self.post(payload)
            self.assertEqual((s, b["error"]["code"]), (422, "input_rejected"), payload)

    def test_comment_markup_in_a_real_build_and_a_trailing_nul(self):
        payload = fixture_bytes().replace(b"</", b"<!-- ]]> &lt;script&gt;alert(1)&lt;/script&gt; -->\n</", 1)
        s, b, _dt = self.post(payload)
        self.assertCatalogued(s, b, "comment")
        s, b, _dt = self.post(fixture_bytes() + b"\x00")
        self.assertEqual((s, b["error"]["code"]), (422, "input_rejected"))


if __name__ == "__main__":
    unittest.main()
