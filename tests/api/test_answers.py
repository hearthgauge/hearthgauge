"""Player answers (docs/api.md "Player answers"): every rule of the contract and every line of the security table of the design.

``POST /v1/answers``, ``DELETE /v1/answers/<id>``, the closed modes, limits, caps, one live answer per question and visitor, the 90-day tag,
logs and metrics without an address or an answer, a fault of answers.db that never reaches the shares, the read-only export, the takedown tool and the backup copy.
"""
import hashlib
import http.client
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from gateway import answers as am
from gateway import backup as backup_mod
from gateway import flags as flags_mod
from tests.api.helpers import REPO, FakeWorker, Gateway, make_release_json, tmpdir
from tests.api.test_shares import JSON, fake_report, named, OCT

QUESTIONS = (REPO / "tests" / "api" / "fixtures" / "questions.json").read_text(encoding="utf-8")
EXPORT = str(REPO / "gateway" / "answers_export.py")
PURGE = str(REPO / "gateway" / "purge.py")
IP = "203.0.113.7"
JSONH = {"Content-Type": "application/json"}


def install_questions(gw, text=QUESTIONS):
    d = gw.dir / "release" / "web" / "config"
    d.mkdir(parents=True, exist_ok=True)
    (d / "questions.json").write_text(text, encoding="utf-8")
    gw.app.questions.refresh()


def answer(**over):
    body = {"kind": "answer", "question": "bow-shots-30s", "version": 1, "value": 42, "how": "timed"}
    body.update(over)
    return body


def report(**over):
    body = {"kind": "report", "figure": "damage", "expected": "about 1200 per hit", "how": "tooltip"}
    body.update(over)
    return body


class Base(unittest.TestCase):
    gw_kwargs: dict = {}

    def setUp(self):
        self.gw = Gateway(**self.gw_kwargs)
        self.addCleanup(self.gw.close)
        install_questions(self.gw)
        self.db_path = str(self.gw.dir / "answers.db")
        self.gw.app.cfg.limits["answers_per_hour"] = 100000                      # a test of a limit sets its own
        self.gw.app.cfg.limits["answers_delete_per_hour"] = 100000

    def post(self, body, ip=IP, headers=None, pass_=True, degraded=False):
        data = body if isinstance(body, (bytes, bytearray)) else json.dumps(body).encode("utf-8")
        h = dict(JSONH, **{"CF-Connecting-IP": ip})
        if pass_ is True:
            h["X-Pass"] = self.gw.pass_for(ip, degraded=degraded)
        elif pass_:
            h["X-Pass"] = pass_
        h.update(headers or {})
        return self.gw.json("POST", "/v1/answers", data, h)

    def ok(self, body, ip=IP, **kw):
        s, _h, b = self.post(body, ip, **kw)
        self.assertEqual(s, 201, b)
        return b

    def refused(self, body, status=400, code="bad_request", **kw):
        s, hdr, b = self.post(body, **kw)
        self.assertEqual((s, b["error"]["code"]), (status, code), b)
        self.assertEqual(b["error"]["request_id"], hdr["X-Request-Id"])
        self.assertNotIn("Fix:", b["error"]["message"])
        self.assertTrue(b["error"]["fix"])
        return b

    def delete(self, answer_id, code=None, ip=IP):
        h = {"CF-Connecting-IP": ip}
        if code is not None:
            h["X-Delete-Token"] = code
        return self.gw.json("DELETE", "/v1/answers/" + answer_id, None, h)

    def sql(self, query, args=()):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(query, args).fetchall()
        finally:
            con.close()

    def count(self, where="1"):
        if not os.path.exists(self.db_path):
            return 0
        try:
            return self.sql(f"SELECT COUNT(*) FROM answers WHERE {where}")[0][0]
        except sqlite3.OperationalError:                                           # the file exists but has no table yet: nothing was stored
            return 0

    def raw_value(self, text, **extra):
        """A body text with ``value`` written exactly as given (for NaN, 1e999 and other things that ``json.dumps`` would not write)."""
        fields = {"kind": "answer", "question": "bow-shots-30s", "version": 1, "how": "timed"}
        fields.update(extra)
        body = json.dumps(fields)
        return (body[:-1] + ', "value": ' + text + "}").encode("utf-8")


# ------------------------------------------------------------------------------------------------ the happy path and the contract
class Contract(Base):
    def test_answer_201_shape_and_stored_row(self):
        body = answer(context={"bab": 25}, note="used the training dummy", nick="Bob_1")
        got = self.ok(body)
        self.assertEqual(set(got), {"id", "delete_code", "replaced"})
        self.assertIs(got["replaced"], False)
        self.assertRegex(got["id"], r"^a_[a-z2-7]{20}$")
        self.assertGreaterEqual(len(got["delete_code"]), 26)
        row = self.sql("SELECT kind,question,version,value_json,how,context_json,note,nick,state,data_version,day FROM answers")[0]
        self.assertEqual(row[:9], ("answer", "bow-shots-30s", 1, "42", "timed", '{"bab":25}', "used the training dummy", "Bob_1", "live"))
        self.assertEqual(row[9], "abc")                                       # the game data version of the release
        self.assertRegex(row[10], r"^\d{4}-\d\d-\d\d$")                        # only the day of receipt is kept

    def test_choice_answer_and_minimal_fields(self):
        self.ok({"kind": "answer", "question": "buff-stacking", "version": 2, "value": "stacks", "how": "memory"})
        self.assertEqual(self.sql("SELECT value_json,context_json,note,nick FROM answers")[0], ('"stacks"', None, None, None))

    def test_report_201_and_stored_row(self):
        got = self.ok(report(figure="sheet", stat="Fortification", build={"engine": "melee-thf", "role": "melee", "level": 34, "engine_version": "0123456789abcdef"},
                             note="n", nick="Zed"))
        self.assertRegex(got["id"], r"^a_")
        row = self.sql("SELECT kind,question,figure,stat,expected,how,build_json,note,nick FROM answers")[0]
        self.assertEqual(row[:6], ("report", None, "sheet", "Fortification", "about 1200 per hit", "tooltip"))
        self.assertEqual(json.loads(row[6]), {"engine": "melee-thf", "role": "melee", "level": 34, "engine_version": "0123456789abcdef"})

    def test_context_is_optional_and_checked_against_the_question(self):
        self.ok(answer(context={}))
        self.ok(answer(question="ki-per-second", value=1.5, context={"level": 20}), ip="203.0.113.8")
        self.refused(answer(context={"unknown": 1}))
        self.refused(answer(context={"bab": 41}))                              # above its own max
        self.refused(answer(context={"bab": "25"}))
        self.refused(answer(context={"bab": True}))
        self.refused(answer(context=[1]))
        self.refused(answer(context="bab"))
        self.refused(answer(question="buff-stacking", version=2, value="stacks", context={"bab": 1}))   # this question asks for none

    def test_unknown_question_and_old_version_say_to_reload(self):
        b = self.refused(answer(question="no-such-question"))
        self.assertIn("Reload the page", b["error"]["fix"])
        for v in (0, 2, 99):
            b = self.refused(answer(version=v))
            self.assertIn("changed since the page was loaded", b["error"]["message"])
            self.assertIn("Reload the page", b["error"]["fix"])
        for v in ("1", 1.0, True, None, [1]):
            self.refused(answer(version=v))
        self.refused(answer(question=7))
        self.refused(answer(question=["bow-shots-30s"]))
        self.assertEqual(self.count(), 0)

    def test_value_must_match_the_question_type_and_range(self):
        for i, v in enumerate((400, 0, 1, 399)):
            self.ok(answer(value=v), ip=f"203.0.113.{10 + i}")
        for v in (-1, -0.001, 0.5, 399.999, 400.001, 401, 10 ** 300, "42", "", None, [], {}, [42], {"a": 1}):
            self.refused(answer(value=v))
        self.refused({"kind": "answer", "question": "buff-stacking", "version": 2, "value": "STACKS", "how": "log"})
        self.refused({"kind": "answer", "question": "buff-stacking", "version": 2, "value": 1, "how": "log"})
        self.refused({"kind": "answer", "question": "buff-stacking", "version": 2, "value": ["stacks"], "how": "log"})
        self.refused({"kind": "answer", "question": "buff-stacking", "version": 2, "value": True, "how": "log"})
        self.refused(answer(question="ki-per-second", value=-5.01))
        self.ok(answer(question="ki-per-second", value=-5), ip="203.0.113.99")

    def test_required_fields_how_and_kind(self):
        for k in ("question", "version", "value", "how"):
            body = answer()
            del body[k]
            self.refused(body)
        for how in ("guess", "", None, 1, ["timed"], "TIMED"):
            self.refused(answer(how=how))
        for kind in ("note", "", None, 1, ["answer"], "Answer"):
            self.refused(answer(kind=kind))
        body = answer()
        del body["kind"]
        self.refused(body)
        for i, how in enumerate(("timed", "log", "tooltip", "sheet", "memory")):
            self.ok(answer(how=how), ip=f"203.0.113.{20 + i}")

    def test_report_rules(self):
        self.refused(report(figure="nope"))
        self.refused(report(figure=1))
        self.refused(report(figure=["damage"]))
        self.refused(report(stat="Fortification"))                              # stat only for the figure sheet
        self.ok(report(figure="sheet", stat="x" * 40))
        self.refused(report(figure="sheet", stat="x" * 41))
        for k in ("figure", "expected", "how"):
            body = report()
            del body[k]
            self.refused(body)
        self.refused(report(expected=""))
        self.refused(report(expected="x" * 61))
        self.ok(report(expected="x" * 60))
        self.refused(report(question="bow-shots-30s"))                          # an answer field on a report
        self.refused(answer(figure="damage"))                                   # a report field on an answer
        self.refused(report(build="melee"))
        self.refused(report(build={"unknown": 1}))
        for bad in ({"level": 0}, {"level": 41}, {"level": "34"}, {"level": 34.5}, {"level": True}, {"engine_version": "xyz"}, {"engine_version": "0123456789ABCDEF"},
                    {"engine": "Melee THF"}, {"role": 5}, {"engine": ""}):
            self.refused(report(build=bad))
        self.ok(report(build={}))

    def test_two_reports_of_one_visitor_both_stay_live(self):
        self.ok(report())
        self.ok(report())
        self.assertEqual(self.count("kind='report' AND state='live'"), 2)

    def test_unknown_fields_and_prototype_like_keys(self):
        for key in ("extra", "__proto__", "constructor", "prototype", "toString", "$where", "id", "tag", "state"):
            self.refused(answer(**{key: {"a": 1}}))
            self.refused(report(**{key: 1}))
        self.refused(answer(context={"__proto__": 1}))
        self.refused(answer(context={"constructor": {"prototype": {"x": 1}}}))
        self.refused(report(build={"__proto__": {"engine": "x"}}))
        self.refused(b'{"kind":"answer","question":"bow-shots-30s","version":1,"value":1,"how":"log","__proto__":{"polluted":true}}')
        self.assertEqual(self.count(), 0)

    def test_numbers_that_json_dumps_would_not_write(self):
        for text in ("NaN", "Infinity", "-Infinity", "1e999", "-1e999", "1E400", "1e308", "-1e308", "4" + "0" * 400, "0x10", "+1", "01", ".5", "5.", "1e", "--1"):
            self.refused(self.raw_value(text))
        self.assertEqual(self.count(), 0)
        for i, text in enumerate(("-0", "-0.0", "0.0", "42.0", "4.2e1", "1E1")):
            self.ok(self.raw_value(text), ip=f"198.51.100.{i + 1}")
        self.assertEqual(sorted(r[0] for r in self.sql("SELECT value_json FROM answers")), ["0", "0", "0", "10", "42", "42"])

    def test_negative_zero_is_stored_as_plain_zero_even_for_a_range_starting_below(self):
        self.ok(answer(question="ki-per-second", value=-0.0))
        self.assertEqual(self.sql("SELECT value_json FROM answers")[0][0], "0")

    def test_the_step_of_the_question_is_enforced(self):
        for v in (41.5, 0.1, 399.9999):
            self.refused(answer(value=v))                                           # bow-shots-30s has step 1
        self.refused(answer(question="ki-per-second", value=0.25))                  # step 0.5 from the minimum -5
        self.ok(answer(question="ki-per-second", value=0.5))
        self.ok(answer(value=1e-300), ip="198.51.100.10")                           # within the slack of 0: snapped to the step
        self.ok(answer(question="ki-per-second", value=-4.5), ip="198.51.100.9")
        self.assertEqual(sorted(r[0] for r in self.sql("SELECT value_json FROM answers")), ["-4.5", "0", "0.5"])

    def test_blank_text_is_not_an_expected_value_and_a_blank_note_is_not_stored(self):
        self.refused(report(expected="    "))
        self.refused(report(expected=" \u00a0 "))
        self.ok(answer(note="   ", nick="Bob"))
        self.assertIsNone(self.sql("SELECT note FROM answers")[0][0])

    def test_numbers_as_strings_and_booleans_are_refused_everywhere(self):
        for v in ("1", "1.5", " 1", "NaN", "Infinity", "-0", "1e2", "0x1"):
            self.refused(answer(value=v))
            self.refused(answer(context={"bab": v}))
            self.refused(report(build={"level": v}))
        for v in (True, False):
            self.refused(answer(value=v))
            self.refused(answer(context={"bab": v}))
            self.refused(answer(version=v))
            self.refused(report(build={"level": v}))

    def test_duplicate_keys_are_refused(self):
        self.refused(b'{"kind":"answer","question":"bow-shots-30s","version":1,"value":1,"value":2,"how":"log"}')
        self.refused(b'{"kind":"answer","kind":"report","question":"bow-shots-30s","version":1,"value":1,"how":"log"}')

    def test_bodies_that_are_not_one_json_object(self):
        for raw in (b"", b" ", b"null", b"[]", b"[1]", b"42", b'"x"', b"true", b"{", b"{}", b'{"kind":"answer"}', b"\xff\xfe", b'\xef\xbb\xbf{"kind":"answer"}',
                    b"<xml/>", b"kind=answer", b"[" * 1900 + b"]" * 1900, b'{"a":' * 600 + b"1" + b"}" * 600, b'{"kind":"answer"} {"kind":"answer"}'):
            self.refused(raw)
        self.assertEqual(self.count(), 0)

    def test_error_text_never_echoes_the_input(self):
        marker = "ECHO-MARKER-12345"
        for body in (answer(note=marker + "\x00"), answer(nick=marker + "!"), answer(value=marker), answer(question=marker), report(figure=marker),
                     answer(**{marker: 1}), answer(context={marker: 1}), answer(how=marker), report(expected=marker * 20)):
            s, _h, b = self.post(body)
            self.assertEqual(s, 400)
            self.assertNotIn(marker, json.dumps(b))
        s, _h, b = self.post(f'{{"{marker}": nope'.encode())
        self.assertNotIn(marker, json.dumps(b))

    def test_content_type_methods_and_other_paths(self):
        for kw in ({"headers": {"Content-Type": "text/plain"}}, {"headers": {"Content-Type": "application/octet-stream"}}):
            self.ok(answer(), **kw)                                              # like the other JSON routes the content type is not what is checked
        self.assertEqual(self.gw.json("GET", "/v1/answers")[0], 405)
        self.assertEqual(self.gw.json("PUT", "/v1/answers", b"{}")[0], 405)
        self.assertEqual(self.gw.json("DELETE", "/v1/answers")[0], 405)
        self.assertEqual(self.gw.json("GET", "/v1/answers/a_aaaaaaaaaaaaaaaaaaaa")[0], 405)
        self.assertEqual(self.gw.json("POST", "/v1/answers/a_aaaaaaaaaaaaaaaaaaaa", b"{}")[0], 405)
        for path in ("/v1/answers/export", "/v1/answers/", "/v1/answers/a/b", "/v1/answer", "/v1/answers.json"):
            self.assertIn(self.gw.json("GET", path)[0], (404, 405), path)


# ------------------------------------------------------------------------------------------------ text fields
class Text(Base):
    def test_sql_and_html_in_note_are_stored_as_text(self):
        notes = ["'); DROP TABLE answers;--", "\" OR 1=1 --", "Robert'); DELETE FROM answers WHERE ('1'='1", "<script>alert(1)</script>", "<img src=x onerror=alert(1)>",
                 "&lt;b&gt; &amp; %27 %3Cscript%3E", "{{7*7}} ${7*7} `id`", "../../etc/passwd", "javascript:alert(1)", "\\u0000", "a\\nb"]
        for i, note in enumerate(notes):
            self.ok(answer(note=note), ip=f"203.0.113.{100 + i}")
        got = sorted(r[0] for r in self.sql("SELECT note FROM answers"))
        self.assertEqual(got, sorted(notes))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM answers")[0][0], len(notes))      # the table is still there and holds every row

    def test_control_and_bidi_characters_are_refused_in_note_and_nick(self):
        bad = ["a\x00b", "a\nb", "a\rb", "a\tb", "a\x1bb", "a\x7fb", "a\x85b", "a\u2028b", "a\u2029b", "a\u202eb", "a\u202db", "a\u2066b", "a\u2069b", "a\u200bb", "a\u200fb",
               "a\ufeffb", "a\u00adb", "a\ue000b", "a\ud800b", "a\udfffb", "a\U000e0001b", "a\U0010ffffb", "a\u0378b"]
        for text in bad:
            body = json.dumps(answer(note=text))                                 # json.dumps writes the escapes, lone surrogates included
            self.refused(body.encode("ascii"))
            self.refused(json.dumps(answer(nick="ab" + text)).encode("ascii"))
            self.refused(json.dumps(report(expected=text)).encode("ascii"))
            self.refused(json.dumps(report(figure="sheet", stat=text)).encode("ascii"))
        self.assertEqual(self.count(), 0)

    def test_invisible_combining_characters_are_refused_but_accented_letters_pass(self):
        for note in ("x\U000e0101\U000e0102y", "x\ufe0fy", "a\u0301\u0301\u0301\u0301b"):
            self.refused(answer(note=note))
        self.ok(answer(note="caf\u00e9 and cafe\u0301, na\u00efve"))

    def test_note_length_counts_characters(self):
        self.ok(answer(note="x" * 280), ip="203.0.113.31")
        self.ok(answer(note="é" * 280), ip="203.0.113.32")
        self.ok(answer(note="\U0001f600" * 280), ip="203.0.113.33")             # 280 characters, 1120 bytes
        self.refused(answer(note="x" * 281))
        self.refused(answer(note="\U0001f600" * 281))
        self.refused(answer(note=5))
        self.refused(answer(note=["x"]))
        self.refused(answer(note=None))
        self.ok(answer(note=""), ip="203.0.113.34")
        self.assertIsNone(self.sql("SELECT note FROM answers ORDER BY seq DESC LIMIT 1")[0][0])

    def test_nick_rules(self):
        for i, nick in enumerate(("ab", "Bob", "Bob_1", "a.b-c d", "x" * 24, "1 2", "A_", "-a", "7 .")):
            self.ok(answer(nick=nick), ip=f"198.51.100.{i + 1}")                       # one address each: a repeat would replace and drop the nickname of the first
        for nick in ("a", "", "x" * 25, "  ", "__", "..", "- -", "ab\n", "\nab", "a'b", 'a"b', "a;b", "<b>", "a/b", "a\\b", "a,b", "a@b", "José", "Ünï", "\u0663\u0663", "a\u00a0b",
                     "bob'; DROP TABLE answers;--", "<script>", "%41%41", "a\u200bb", 5, None, ["ab"], {"a": 1}, True):
            self.refused(answer(nick=nick))
        self.assertEqual(self.count("nick IS NOT NULL"), self.count())

    def test_text_inside_a_nick_or_note_cannot_change_a_stored_field(self):
        self.ok(answer(note="x', 'live', 'z') --", nick="Mallory"))
        self.assertEqual(self.sql("SELECT state,tag IS NOT NULL FROM answers")[0], ("live", 1))


# ------------------------------------------------------------------------------------------------ body cap
class BodyCap(Base):
    def padded(self, size):
        raw = json.dumps(answer(), separators=(",", ":")).encode()
        return raw + b" " * (size - len(raw))

    def test_4096_bytes_pass_and_one_more_is_413(self):
        body = self.padded(4096)
        self.assertEqual(len(body), 4096)
        self.ok(body)
        s, _h, b = self.post(self.padded(4097))
        self.assertEqual((s, b["error"]["code"]), (413, "payload_too_large"))
        self.assertIn("4 KB", b["error"]["message"])
        self.assertEqual(self.count(), 1)

    def test_a_large_body_is_refused_before_it_is_read(self):
        s, _h, b = self.post(b"x" * 70000)
        self.assertEqual((s, b["error"]["code"]), (413, "payload_too_large"))
        self.assertEqual(self.count() if os.path.exists(self.db_path) else 0, 0)

    def test_content_length_must_be_valid(self):
        with socket.create_connection(("127.0.0.1", self.gw.port), timeout=10) as c:
            c.sendall(b"POST /v1/answers HTTP/1.1\r\nHost: x\r\nX-Pass: " + self.gw.pass_for(IP).encode() + b"\r\nCF-Connecting-IP: " + IP.encode()
                      + b"\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
            self.assertIn(b" 400 ", c.recv(4096).split(b"\r\n", 1)[0])
        s, _h, b = self.post(b"{}", headers={"Content-Length": "abc"})
        self.assertEqual(s, 400)


# ------------------------------------------------------------------------------------------------ pass, limits, caps
class Passes(Base):
    def test_a_pass_is_required(self):
        self.refused(answer(), 401, "pass_required", pass_=False)
        self.refused(answer(), 401, "pass_required", pass_="garbage")
        self.refused(answer(), 401, "pass_required", pass_="a.b")
        self.refused(answer(), 401, "pass_required", pass_="x" * 600)
        self.assertEqual(self.count() if os.path.exists(self.db_path) else 0, 0)

    def test_a_pass_of_another_network_is_refused(self):
        other = self.gw.pass_for("198.51.100.200")
        self.refused(answer(), 401, "pass_required", pass_=other)

    def test_an_expired_and_a_tampered_pass_are_refused(self):
        old = self.gw.app.signer.issue(IP, False, time.time() - 3600)[0]
        self.refused(answer(), 401, "pass_required", pass_=old)
        good = self.gw.pass_for(IP)
        flipped = good[:-2] + ("A" if good[-2] != "A" else "B") + good[-1]
        self.refused(answer(), 401, "pass_required", pass_=flipped)
        payload, mac = good.split(".")
        self.refused(answer(), 401, "pass_required", pass_=payload + ".")
        self.refused(answer(), 401, "pass_required", pass_="." + mac)

    def test_the_pass_is_checked_before_the_body_is_read(self):
        with socket.create_connection(("127.0.0.1", self.gw.port), timeout=10) as c:
            c.sendall(b"POST /v1/answers HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 4000\r\nExpect: 100-continue\r\n\r\n")
            first = c.recv(4096)
        self.assertIn(b" 401 ", first.split(b"\r\n", 1)[0])
        self.assertNotIn(b"100 Continue", first)

    def test_replay_of_the_same_pass_makes_one_live_answer_and_is_rate_limited(self):
        self.gw.app.cfg.limits["answers_per_hour"] = 4
        p = self.gw.pass_for(IP)
        for _ in range(4):
            self.ok(answer(), pass_=p)
        s, hdr, b = self.post(answer(), pass_=p)
        self.assertEqual((s, b["error"]["code"]), (429, "rate_limited"))
        self.assertGreaterEqual(int(hdr["Retry-After"]), 1)
        self.assertEqual((self.count("state='live'"), self.count("state='replaced'")), (1, 3))
        self.assertEqual(self.count(), 4)

    def test_hourly_limit_is_per_visitor_and_charges_refused_attempts(self):
        self.gw.app.cfg.limits["answers_per_hour"] = 3
        for _ in range(3):
            self.refused(answer(value="x"))
        s, _h, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (429, "rate_limited"))
        self.ok(answer(), ip="203.0.113.50")                                     # another visitor is not affected

    def test_limit_zero_refuses_everything(self):
        self.gw.app.cfg.limits["answers_per_hour"] = 0
        self.assertEqual(self.post(answer())[0], 429)

    def test_degraded_pass_has_its_own_smaller_limit(self):
        self.gw.app.cfg.limits["answers_per_hour_degraded"] = 2
        self.ok(answer(), degraded=True)
        self.ok(answer(), degraded=True)
        self.assertEqual(self.post(answer(), degraded=True)[0], 429)

    def test_daily_total_for_the_whole_service(self):
        self.gw.app.answers.daily_cap = 3
        for i in range(3):
            self.ok(answer(), ip=f"203.0.113.{60 + i}")
        s, hdr, b = self.post(answer(), ip="203.0.113.70")
        self.assertEqual((s, b["error"]["code"]), (503, "busy"))
        self.assertGreaterEqual(int(hdr["Retry-After"]), 60)
        self.assertIn("Today's answers limit", b["error"]["message"])
        self.assertEqual(self.count(), 3)
        self.assertEqual(self.sql("SELECT SUM(n) FROM counters WHERE key='stored'")[0][0], 3)

    def test_a_replacement_and_a_deletion_still_count_for_the_day(self):
        self.gw.app.answers.daily_cap = 2
        first = self.ok(answer())
        self.assertEqual(self.delete(first["id"], first["delete_code"])[0], 204)
        self.ok(answer())
        self.assertEqual(self.post(answer())[0], 503)                              # deleting does not give the day's room back

    # ---- a small attacker must not close the route for everybody
    def test_reports_cannot_use_the_share_of_the_day_kept_for_answers(self):
        self.gw.app.answers.daily_cap, self.gw.app.answers._report_cap = 10, 3
        for i in range(3):
            self.ok(report(), ip=f"203.0.113.{80 + i}")
        s, _h, b = self.post(report(), ip="203.0.113.90")
        self.assertEqual((s, b["error"]["code"], b["error"]["message"]), (503, "busy", "Today's reports limit is reached."))
        for i in range(7):                                                         # the other 7 of the 10 are still there for answers
            self.ok(answer(), ip=f"203.0.113.{100 + i}")
        self.assertEqual(self.post(answer(), ip="203.0.113.120")[0], 503)

    def test_one_network_has_a_daily_cap_that_a_deletion_does_not_reset(self):
        self.gw.app.answers.network_cap = 3
        first = self.ok(answer())
        self.assertEqual(self.delete(first["id"], first["delete_code"])[0], 204)
        self.ok(answer())
        self.ok(report())
        s, hdr, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (429, "rate_limited"))
        self.assertGreaterEqual(int(hdr["Retry-After"]), 60)
        self.ok(answer(), ip="203.0.113.99")                                       # another network is not affected

    def test_the_network_counters_hold_only_the_tag_and_leave_the_metrics(self):
        self.ok(answer())
        self.assertEqual(self.sql("SELECT COUNT(*) FROM net_day")[0][0], 1)
        self.assertNotIn("net_day", json.dumps(self.gw.app.answers.counters()))
        self.assertNotIn(IP, Path(self.db_path).read_bytes().decode("latin-1"))

    def test_meta_says_closed_when_the_day_is_used_up(self):
        self.gw.app.answers.daily_cap = 2
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "open")
        self.ok(answer(), ip="203.0.113.60")
        self.ok(answer(), ip="203.0.113.61")
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "closed")
        self.assertEqual(self.post(answer(), ip="203.0.113.62")[0], 503)
        self.gw.app.answers.daily_cap = 5000
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "open")

    def test_row_cap(self):
        self.gw.app.answers.max_rows = 2
        self.ok(answer())
        self.ok(answer(), ip="203.0.113.51")
        s, _h, b = self.post(answer(), ip="203.0.113.52")
        self.assertEqual((s, b["error"]["code"]), (503, "busy"))
        self.assertEqual(self.count(), 2)

    def test_only_live_rows_count_toward_the_row_cap(self):
        self.gw.app.answers.max_rows = 2
        self.ok(answer())
        for _ in range(5):                                                         # one visitor re-answering is never a reason to close the file
            self.ok(answer())
        self.assertEqual((self.count("state='live'"), self.count("state='replaced'")), (1, 5))
        self.ok(answer(), ip="203.0.113.51")
        self.assertEqual(self.post(answer(), ip="203.0.113.52")[0], 503)           # two live rows: full
        self.ok(answer(value=3))                                                   # a replacement adds no live row, so it still passes

    def test_size_cap(self):
        self.gw.app.answers.max_bytes = 1
        s, _h, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (503, "busy"))
        self.assertEqual(self.count(), 0)

    def test_size_cap_sets_the_page_limit_of_the_file(self):
        store = am.AnswersStore(str(self.gw.dir / "capped.db"), max_bytes=65536)
        con = store.conn()
        pages = con.execute("PRAGMA max_page_count").fetchone()[0]
        self.assertEqual(pages, max(16, 65536 // con.execute("PRAGMA page_size").fetchone()[0]))
        store.close()

    def test_delete_is_rate_limited_too(self):
        self.gw.app.cfg.limits["answers_delete_per_hour"] = 3
        for _ in range(3):
            self.assertEqual(self.delete("a_aaaaaaaaaaaaaaaaaaaa", "x")[0], 404)
        self.assertEqual(self.delete("a_aaaaaaaaaaaaaaaaaaaa", "x")[0], 429)


# ------------------------------------------------------------------------------------------------ one live answer per question and visitor
class OneLive(Base):
    def test_same_visitor_same_question_replaces_and_gets_a_new_code(self):
        a = self.ok(answer(value=10))
        b = self.ok(answer(value=20))
        self.assertNotEqual(a["id"], b["id"])
        self.assertNotEqual(a["delete_code"], b["delete_code"])
        rows = self.sql("SELECT id,state,value_json,replaced_by FROM answers ORDER BY seq")
        self.assertEqual(rows, [(a["id"], "replaced", "10", b["id"]), (b["id"], "live", "20", None)])     # append only: the old row stays, marked

    def test_other_question_or_other_visitor_is_not_replaced(self):
        self.ok(answer())
        self.ok(answer(question="ki-per-second", value=3))
        self.ok(answer(), ip="203.0.113.60")
        self.ok(answer(), ip="2001:db8::1")
        self.assertEqual(self.count("state='live'"), 4)
        self.assertEqual(self.count("state='replaced'"), 0)

    def test_same_ipv6_prefix_is_one_visitor(self):
        self.ok(answer(), ip="2001:db8:1:2::1")
        self.ok(answer(), ip="2001:db8:1:2:ffff::9")
        self.assertEqual((self.count("state='live'"), self.count("state='replaced'")), (1, 1))

    def test_a_refused_answer_does_not_replace_the_live_one(self):
        self.ok(answer(value=10))
        self.refused(answer(value=9999))
        self.assertEqual(self.sql("SELECT value_json,state FROM answers"), [("10", "live")])

    def test_the_unique_index_is_the_backstop(self):
        self.ok(answer())
        con = sqlite3.connect(self.db_path)
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO answers(id,kind,day,question,version,value_json,how,tag,data_version,state,delete_hash) "
                        "SELECT 'a_zzzzzzzzzzzzzzzzzzzz',kind,day,question,version,value_json,how,tag,data_version,'live','' FROM answers")
        con.close()

    def test_concurrent_writes_of_one_visitor_leave_one_live_answer(self):
        results, lock = [], threading.Lock()
        p = self.gw.pass_for(IP)

        def go(i):
            s, _h, b = self.post(answer(value=i), pass_=p)
            with lock:
                results.append((s, b))
        threads = [threading.Thread(target=go, args=(i,)) for i in range(12)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        self.assertEqual(sorted(s for s, _ in results), [201] * 12, results)
        self.assertEqual(len({b["id"] for _, b in results}), 12)
        self.assertEqual((self.count("state='live'"), self.count("state='replaced'")), (1, 11))
        ids = {r[0] for r in self.sql("SELECT id FROM answers")}
        for rb in self.sql("SELECT replaced_by FROM answers WHERE state='replaced'"):
            self.assertIn(rb[0], ids)
        self.assertEqual(self.sql("SELECT COUNT(DISTINCT replaced_by) FROM answers WHERE state='replaced'")[0][0], 11)    # a chain, no fork

    def test_concurrent_writes_of_many_visitors_are_all_kept(self):
        codes, lock = [], threading.Lock()

        def go(i):
            s, _h, b = self.post(answer(value=i), ip=f"203.0.113.{100 + i}")
            with lock:
                codes.append(s)
        threads = [threading.Thread(target=go, args=(i,)) for i in range(16)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        self.assertEqual(codes, [201] * 16)
        self.assertEqual(self.count("state='live'"), 16)

    def test_concurrent_writes_never_pass_the_daily_total(self):
        self.gw.app.answers.daily_cap = 5
        codes, lock = [], threading.Lock()

        def go(i):
            s, _h, _b = self.post(answer(value=i), ip=f"203.0.113.{150 + i}")
            with lock:
                codes.append(s)
        threads = [threading.Thread(target=go, args=(i,)) for i in range(14)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        self.assertEqual(sorted(codes), [201] * 5 + [503] * 9)
        self.assertEqual(self.count(), 5)


# ------------------------------------------------------------------------------------------------ deletion
class Deletion(Base):
    def test_delete_with_the_code_erases_the_row(self):
        got = self.ok(answer(note="private note", nick="Bob"))
        s, hdr, b = self.delete(got["id"], got["delete_code"])
        self.assertEqual((s, b), (204, None))
        self.assertEqual(self.count(), 0)
        con = sqlite3.connect(self.db_path)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        self.assertNotIn(b"private note", Path(self.db_path).read_bytes())          # erased, not only marked (secure_delete)
        self.assertEqual(self.delete(got["id"], got["delete_code"])[0], 404)

    def test_a_deleted_note_does_not_stay_in_the_wal_file(self):
        got = self.ok(answer(note="private note in the log file", nick="Bob"))
        self.assertEqual(self.delete(got["id"], got["delete_code"])[0], 204)
        for suffix in ("", "-wal"):                                                 # no checkpoint of the test's own: the gateway keeps its connection open
            f = Path(self.db_path + suffix)
            self.assertNotIn(b"private note in the log file", f.read_bytes() if f.exists() else b"", suffix)

    def test_wrong_missing_and_malformed_codes(self):
        got = self.ok(answer())
        for code in ("x", "x" * 26, got["delete_code"][:-1], got["delete_code"] + "a", got["delete_code"].upper() + "!", "0" * 128, "é" * 40):
            s, _h, b = self.delete(got["id"], code)
            self.assertEqual((s, b["error"]["code"]), (403, "forbidden"), code)
        self.assertEqual(self.delete(got["id"])[0], 403)                            # no header
        self.assertEqual(self.delete(got["id"], "")[0], 403)
        self.assertEqual(self.delete(got["id"], "x" * 129)[0], 403)
        self.assertEqual(self.count("state='live'"), 1)
        self.assertEqual(self.delete(got["id"], got["delete_code"])[0], 204)

    def test_unknown_and_malformed_ids_are_404(self):
        for aid in ("a_aaaaaaaaaaaaaaaaaaaa", "a_" + "b" * 20, "a_short", "A_AAAAAAAAAAAAAAAAAAAA", "x_aaaaaaaaaaaaaaaaaaaa", "a_aaaaaaaaaaaaaaaaaaaa%0a", "a_" + "1" * 20, "..", "a_%00"):
            s, _h, b = self.delete(aid, "x" * 26)
            self.assertEqual((s, b["error"]["code"]), (404, "not_found"), aid)

    def test_the_wrong_code_is_compared_in_constant_time_by_digest(self):
        got = self.ok(answer())
        seen = []
        real = am.hmac.compare_digest

        def spy(a, b):
            seen.append((a, b))
            return real(a, b)
        with mock.patch.object(am.hmac, "compare_digest", spy):
            for code in ("x", "x" * 26, "x" * 100, got["delete_code"][:-1] + "0"):
                self.assertEqual(self.delete(got["id"], code)[0], 403)
        self.assertEqual(len(seen), 4)                                              # every wrong code went through the comparison, whatever its length
        for a, b in seen:
            self.assertEqual((len(a), len(b)), (64, 64))                              # SHA-256 digests of equal length, never the codes themselves
            self.assertNotEqual(a, b)
        self.assertNotIn(got["delete_code"], [x for pair in seen for x in pair])

    def test_only_the_hash_of_the_code_is_stored(self):
        got = self.ok(answer())
        con = sqlite3.connect(self.db_path)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        self.assertNotIn(got["delete_code"].encode(), Path(self.db_path).read_bytes())
        self.assertEqual(self.sql("SELECT delete_hash FROM answers")[0][0], hashlib.sha256(got["delete_code"].encode()).hexdigest())

    def test_the_code_of_another_answer_does_not_work(self):
        a, b = self.ok(answer(), ip="203.0.113.71"), self.ok(answer(), ip="203.0.113.72")
        self.assertEqual(self.delete(a["id"], b["delete_code"])[0], 403)
        self.assertEqual(self.count(), 2)

    def test_deleting_the_live_answer_erases_the_older_ones_it_replaced(self):
        a = self.ok(answer(value=1))
        b = self.ok(answer(value=2))
        c = self.ok(answer(value=3))
        self.assertEqual(self.delete(c["id"], c["delete_code"])[0], 204)
        self.assertEqual(self.count("state='live'"), 0)
        self.assertEqual(self.sql("SELECT tag,note,nick FROM answers"), [(None, None, None)] * 2)       # the older ones are anonymous (see the next tests)

    def test_a_visitor_behind_the_same_address_cannot_erase_the_answer_he_replaced(self):
        a = self.ok(answer(value=42, note="victim note", nick="Victim"))
        b = self.ok(answer(value=1))                                                # same address: replaces
        self.assertTrue(b["replaced"])
        self.assertEqual(self.delete(b["id"], b["delete_code"])[0], 204)
        rows = self.sql("SELECT id,state,tag,note,nick,delete_hash FROM answers")
        self.assertEqual(rows, [(a["id"], "replaced", None, None, None, "")])        # the value is kept for the review, but nothing identifies or quotes the victim
        self.assertEqual(self.delete(a["id"], a["delete_code"])[0], 403)           # nobody can erase it with a code any more: purge does it after 14 days

    def test_the_code_of_a_replaced_answer_still_erases_it_and_keeps_the_live_one(self):
        a = self.ok(answer(value=1))
        b = self.ok(answer(value=2))
        self.assertEqual(self.delete(a["id"], a["delete_code"])[0], 204)
        self.assertEqual(self.sql("SELECT id,state FROM answers"), [(b["id"], "live")])
        self.assertEqual(self.delete(b["id"], a["delete_code"])[0], 403)

    def test_a_deleted_answer_leaves_room_for_the_visitor_to_answer_again(self):
        a = self.ok(answer(value=1))
        self.delete(a["id"], a["delete_code"])
        self.ok(answer(value=2))
        self.assertEqual((self.count("state='live'"), self.count("state='replaced'")), (1, 0))

    def test_delete_with_no_answers_file_is_404_and_creates_nothing(self):
        gw = Gateway()
        self.addCleanup(gw.close)
        self.assertEqual(gw.json("DELETE", "/v1/answers/a_aaaaaaaaaaaaaaaaaaaa", None, {"X-Delete-Token": "x" * 26})[0], 404)
        self.assertFalse(os.path.exists(gw.dir / "answers.db"))


# ------------------------------------------------------------------------------------------------ closed, modes, meta, CORS
class Closed(Base):
    def assert_closed(self):
        before = self.count()
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "closed")
        s, hdr, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (503, "answers_closed"))
        self.assertEqual(hdr["Retry-After"], "600")
        self.assertEqual(b["error"]["request_id"], hdr["X-Request-Id"])
        self.assertEqual(self.count(), before)

    def test_open_by_default_with_questions_and_key(self):
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "open")

    def test_flag_closes_this_route_alone(self):
        (self.gw.flags_dir).mkdir(parents=True, exist_ok=True)
        got = self.ok(answer())
        (self.gw.flags_dir / "answers_closed").write_text("")
        self.gw.app.flags.refresh()
        self.assert_closed()
        s, _h, b = self.gw.json("GET", "/v1/meta")
        self.assertEqual((s, b["mode"]), (200, "normal"))                              # the rest of the service is not touched
        self.assertEqual(self.delete(got["id"], got["delete_code"])[0], 204)           # a visitor can still take an answer back
        (self.gw.flags_dir / "answers_closed").unlink()
        self.gw.app.flags.refresh()
        self.ok(answer())
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "open")

    def test_the_flag_tool_knows_the_flag(self):
        env = dict(os.environ, HEARTHGAUGE_FLAGS_DIR=str(self.gw.flags_dir))
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "flags.py"), "set", "answers_closed"], env=env, capture_output=True, text=True)
        self.assertEqual((out.returncode, json.loads(out.stdout)["flags"]), (0, ["answers_closed"]))
        self.assertEqual(json.loads(out.stdout)["mode"], "normal")
        self.assertTrue((self.gw.flags_dir / "answers_closed").exists())

    def test_missing_question_file_closes_the_route_without_breaking_it(self):
        (self.gw.dir / "release" / "web" / "config" / "questions.json").unlink()
        self.gw.app.questions.refresh()
        self.assert_closed()
        self.assertEqual(self.gw.json("GET", "/v1/meta")[0], 200)

    def test_unusable_question_files_close_the_route(self):
        for text in ("", "not json", "[]", "{}", '{"schema":2,"questions":[]}', '{"schema":1}', '{"schema":1,"questions":{}}', '{"schema":1,"questions":"x"}', "\x00" * 10):
            install_questions(self.gw, text)
            self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "closed", text)
            self.assertEqual(self.post(answer())[2]["error"]["code"], "answers_closed", text)
        install_questions(self.gw)
        self.ok(answer())

    def test_a_question_file_with_zero_good_questions_refuses_every_answer(self):
        install_questions(self.gw, '{"schema":1,"questions":[]}')
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "closed")

    def test_malformed_entries_are_dropped_and_the_others_stay_open(self):
        data = json.loads(QUESTIONS)
        bad = [{"id": "Bad Id", "version": 1, "answer": {"type": "number", "min": 0, "max": 1}},
               {"id": "no-range", "version": 1, "answer": {"type": "number", "min": 5, "max": 1}},
               {"id": "nan-range", "version": 1, "answer": {"type": "number", "min": 0, "max": float("nan")}},
               {"id": "bool-range", "version": 1, "answer": {"type": "number", "min": False, "max": True}},
               {"id": "no-options", "version": 1, "answer": {"type": "choice", "options": []}},
               {"id": "dup-options", "version": 1, "answer": {"type": "choice", "options": [{"id": "a"}, {"id": "a"}]}},
               {"id": "bad-version", "version": 0, "answer": {"type": "number", "min": 0, "max": 1}},
               {"id": "bad-type", "version": 1, "answer": {"type": "text"}},
               {"id": "three-ctx", "version": 1, "answer": {"type": "number", "min": 0, "max": 1}, "context": [{"id": "a", "min": 0, "max": 1}] * 3},
               "string", None, 5]
        data["questions"] = bad + data["questions"]
        install_questions(self.gw, json.dumps(data, allow_nan=True))
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "open")
        self.ok(answer())
        for qid in ("no-range", "nan-range", "bool-range", "no-options", "dup-options", "bad-version", "bad-type", "three-ctx"):
            self.refused(answer(question=qid, value=1, version=1), ip="203.0.113.80")

    def test_a_new_version_of_a_question_refuses_the_old_page(self):
        self.ok(answer())
        data = json.loads(QUESTIONS)
        data["questions"][0]["version"] = 2
        install_questions(self.gw, json.dumps(data))
        b = self.refused(answer(version=1))
        self.assertIn("Reload the page", b["error"]["fix"])
        self.ok(answer(version=2))

    def test_the_question_file_is_picked_up_without_a_restart(self):
        (self.gw.dir / "release" / "web" / "config" / "questions.json").unlink()
        self.gw.app.questions._at = float("-inf")
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "closed")
        install_questions(self.gw)
        self.gw.app.questions._at = float("-inf")
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "open")

    def test_sighup_reload_rereads_the_question_file(self):
        data = json.loads(QUESTIONS)
        data["questions"] = data["questions"][1:]
        d = self.gw.dir / "release" / "web" / "config"
        (d / "questions.json").write_text(json.dumps(data))
        self.gw.app.reload_release()
        self.refused(answer())                                                            # bow-shots-30s is gone

    def test_no_key_credential_closes_the_route(self):
        gw = Gateway(answers_key=None)
        self.addCleanup(gw.close)
        install_questions(gw)
        self.assertEqual(gw.json("GET", "/v1/meta")[2]["answers"], "closed")
        s, _h, b = gw.json("POST", "/v1/answers", json.dumps(answer()).encode(), dict(JSONH, **{"X-Pass": gw.pass_for(IP), "CF-Connecting-IP": IP}))
        self.assertEqual((s, b["error"]["code"]), (503, "answers_closed"))
        self.assertFalse(os.path.exists(gw.dir / "answers.db"))

    def test_a_short_key_is_refused_at_start(self):
        from gateway.config import Config, ConfigError
        with self.assertRaises(ConfigError) as cm:
            Config(answers_key="short", staging_token="t").validate()
        self.assertIn("Fix:", str(cm.exception))

    def test_closed_is_decided_before_the_pass_and_the_body(self):
        (self.gw.flags_dir).mkdir(parents=True, exist_ok=True)
        (self.gw.flags_dir / "answers_closed").write_text("")
        self.gw.app.flags.refresh()
        s, _h, b = self.post(b"x" * 9000, pass_=False)
        self.assertEqual((s, b["error"]["code"]), (503, "answers_closed"))

    def test_kill_read_only_and_maintenance_modes(self):
        self.gw.flags_dir.mkdir(parents=True, exist_ok=True)
        (self.gw.flags_dir / "read_only").write_text("")
        self.gw.app.flags.refresh()
        s, hdr, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"], hdr["Retry-After"]), (503, "read_only", "600"))
        (self.gw.flags_dir / "kill").write_text("")
        self.gw.app.flags.refresh()
        s, _h, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (503, "stopped"))
        self.assertEqual(self.delete("a_aaaaaaaaaaaaaaaaaaaa", "x")[0], 503)
        (self.gw.flags_dir / "kill").unlink()
        self.gw.app.flags.refresh()
        self.assertEqual(self.delete("a_aaaaaaaaaaaaaaaaaaaa", "x")[0], 404)           # read_only does not stop a deletion
        (self.gw.flags_dir / "read_only").unlink()
        self.gw.app.flags.refresh()
        self.ok(answer())
        self.gw.app.mode = "readonly"
        s, _h, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (503, "unmaintained"))

    def test_meta_carries_answers_and_nothing_about_them(self):
        s, hdr, b = self.gw.json("GET", "/v1/meta")
        self.assertEqual(b["answers"], "open")
        self.ok(answer(note="MetaMarker", nick="MetaNick"))
        text = json.dumps(self.gw.json("GET", "/v1/meta")[2])
        for needle in ("MetaMarker", "MetaNick", "bow-shots-30s"):
            self.assertNotIn(needle, text)

    def test_cors_and_request_ids(self):
        origin = {"Origin": "https://pages.example"}
        s, hdr, _b = self.post(answer(), headers=origin)
        self.assertEqual((s, hdr["Access-Control-Allow-Origin"]), (201, "https://pages.example"))
        self.assertRegex(hdr["X-Request-Id"], r"^r_[0-9a-f]{16}$")
        self.assertEqual(hdr["Cache-Control"], "no-store")
        s, hdr, _b = self.post(answer(), headers={"Origin": "https://evil.example"})
        self.assertNotIn("Access-Control-Allow-Origin", hdr)
        s, hdr, _b = self.gw.json("OPTIONS", "/v1/answers/a_aaaaaaaaaaaaaaaaaaaa", None, dict(origin, **{"Access-Control-Request-Method": "DELETE"}))
        self.assertEqual(s, 204)
        self.assertIn("DELETE", hdr["Access-Control-Allow-Methods"])
        for h in ("X-Pass", "X-Delete-Token", "Content-Type"):
            self.assertIn(h, hdr["Access-Control-Allow-Headers"])
        s, hdr, _b = self.delete("a_aaaaaaaaaaaaaaaaaaaa", "x")
        self.assertIn("X-Request-Id", hdr)


# ------------------------------------------------------------------------------------------------ privacy: logs, metrics, tags, the file
class Privacy(Base):
    MARKERS = ("LogMarkerNote123", "LogMarkerNick", "198.51.100.77", "2001:db8:77")

    def session(self):
        got = self.ok(answer(note="LogMarkerNote123", nick="LogMarkerNick"), ip="198.51.100.77")
        self.ok(answer(note="LogMarkerNote123", nick="LogMarkerNick", value=5), ip="198.51.100.77")
        self.ok(report(note="LogMarkerNote123", nick="LogMarkerNick"), ip="2001:db8:77::1")
        self.post(answer(note="LogMarkerNote123\x00"), ip="198.51.100.77")
        self.post(answer(), ip="198.51.100.77", pass_=False)
        self.delete(got["id"], "wrong", ip="198.51.100.77")
        self.delete(got["id"], got["delete_code"], ip="198.51.100.77")
        return got

    def test_logs_hold_no_address_no_answer_no_id_no_code(self):
        got = self.session()
        text = "\n".join(self.gw.logs)
        self.assertIn('"route":"POST /v1/answers"', text)
        self.assertIn('"route":"DELETE /v1/answers/<id>"', text)
        for needle in self.MARKERS + (got["id"], got["delete_code"], "bow-shots-30s", "test-answers-key"):
            self.assertNotIn(needle, text, needle)

    def test_metrics_hold_numbers_only(self):
        self.session()
        m = flags_mod.build_metrics(self.gw.app)
        text = json.dumps(m)
        for needle in self.MARKERS + ("bow-shots-30s", "Bob"):
            self.assertNotIn(needle, text)
        a = m["answers"]
        self.assertEqual((a["state"], a["db_ok"], a["rows"]), ("open", True, 2))              # the replaced answer was erased by its own delete code
        today = next(iter(a["counters"].values()))
        self.assertEqual((today["stored"], today["answer_stored"], today["report_stored"], today["replaced"], today["erased"]), (3, 2, 1, 1, 1))
        for k, v in today.items():
            self.assertIsInstance(v, int, k)

    def test_metrics_survive_a_missing_or_corrupt_answers_file(self):
        self.assertEqual(flags_mod.build_metrics(self.gw.app)["answers"], {"state": "open", "db_ok": True, "rows": 0, "counters": {}})
        Path(self.db_path).write_bytes(b"this is not a database" * 100)
        m = flags_mod.build_metrics(self.gw.app)
        self.assertEqual((m["answers"]["db_ok"], m["answers"]["rows"]), (False, None))

    def test_the_file_holds_no_address_and_no_code(self):
        got = self.ok(answer(), ip="198.51.100.77")
        con = sqlite3.connect(self.db_path)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        data = Path(self.db_path).read_bytes()
        for needle in (b"198.51.100.77", b"198.51.100", got["delete_code"].encode(), self.gw.pass_for("198.51.100.77").encode()):
            self.assertNotIn(needle, data)
        tag = self.sql("SELECT tag FROM answers")[0][0]
        self.assertRegex(tag, r"^[0-9a-f]{32}$")
        self.assertNotEqual(tag, hashlib.sha256(b"198.51.100.77").hexdigest()[:32])      # a keyed hash, not a plain one

    def test_tag_is_keyed_and_stable(self):
        a1 = am.visitor_tag("k" * 16, "203.0.113.5")
        self.assertEqual(a1, am.visitor_tag("k" * 16, "203.0.113.5"))
        self.assertNotEqual(a1, am.visitor_tag("j" * 16, "203.0.113.5"))
        self.assertNotEqual(a1, am.visitor_tag("k" * 16, "203.0.113.6"))
        self.assertEqual(am.visitor_tag("k" * 16, "2001:db8::1"), am.visitor_tag("k" * 16, "2001:db8::2"))
        self.assertNotEqual(am.visitor_tag("k" * 16, None), am.visitor_tag("k" * 16, "203.0.113.5"))

    def test_the_tag_does_not_come_from_the_pass_key_or_the_daily_limiter_salt(self):
        self.ok(answer())
        tag = self.sql("SELECT tag FROM answers")[0][0]
        self.assertEqual(tag, am.visitor_tag("test-answers-key-0123456789", IP))
        self.assertNotEqual(tag, self.gw.app.limiter.tag(IP))
        self.assertNotEqual(tag, am.visitor_tag("test-pass-key", IP))

    def test_tags_are_erased_after_90_days_and_only_the_tags(self):
        t0 = 1_800_000_000
        store = am.AnswersStore(str(self.gw.dir / "t.db"))
        rows = [("one", t0), ("two", t0 + 86400 * 5), ("three", t0 + 86400 * 20)]
        for i, (name, at) in enumerate(rows):
            store.add({"kind": "answer", "question": "q-" + name, "version": 1, "value": 1, "how": "log"}, tag="t" * 31 + str(i), data_version="abc", delete_hash="h", now=at)
        self.assertEqual(store.purge(now=t0 + 86400 * 89)["tags_erased"], 0)
        self.assertEqual(store.purge(now=t0 + 86400 * 90)["tags_erased"], 1)
        self.assertEqual(store.purge(now=t0 + 86400 * 95)["tags_erased"], 1)
        self.assertEqual(store.purge(now=t0 + 86400 * 400)["tags_erased"], 1)
        con = store.conn()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM answers WHERE tag IS NULL AND state='live' AND value_json='1'").fetchone()[0], 3)   # the answers stay
        self.assertEqual(store.purge(now=t0 + 86400 * 400)["tags_erased"], 0)
        store.close()

    def test_the_daily_purge_erases_replaced_rows_after_14_days_and_old_network_counters(self):
        store = am.AnswersStore(self.db_path)
        t0 = time.time() - 20 * 86400
        row = {"kind": "answer", "question": "bow-shots-30s", "version": 1, "value": 1, "how": "log", "note": "n", "nick": "Ann"}
        store.add(row, tag="a" * 32, data_version="abc", delete_hash="h", now=t0)
        store.add(dict(row, value=2), tag="a" * 32, data_version="abc", delete_hash="h", now=t0 + 10 * 86400)
        store.add(dict(row, value=3), tag="a" * 32, data_version="abc", delete_hash="h")
        self.assertEqual(store.conn().execute("SELECT COUNT(*) FROM answers WHERE state='replaced'").fetchone()[0], 2)
        out = store.purge()
        self.assertEqual(out["replaced_erased"], 1)                               # the one of day -20 goes, the one of day -10 stays
        self.assertEqual(store.conn().execute("SELECT COUNT(*) FROM answers").fetchone()[0], 2)
        self.assertEqual(store.conn().execute("SELECT COUNT(*) FROM net_day WHERE day<?", (am.day_of(time.time() - 86400),)).fetchone()[0], 0)
        store.close()

    def test_replacing_drops_the_note_and_nickname_of_the_old_row(self):
        self.ok(answer(note="old note", nick="OldNick"))
        self.ok(answer(note="new note", nick="NewNick"))
        self.assertEqual(self.sql("SELECT state,note,nick FROM answers ORDER BY seq"), [("replaced", None, None), ("live", "new note", "NewNick")])

    def test_the_daily_purge_command_erases_old_tags(self):
        store = am.AnswersStore(self.db_path)
        old = time.time() - 91 * 86400
        store.add({"kind": "answer", "question": "bow-shots-30s", "version": 1, "value": 1, "how": "log"}, tag="a" * 32, data_version="abc", delete_hash="h", now=old)
        store.add({"kind": "answer", "question": "ki-per-second", "version": 1, "value": 1, "how": "log"}, tag="b" * 32, data_version="abc", delete_hash="h")
        store.close()
        out = self.run_purge()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["answers"], {"tags_erased": 1, "replaced_erased": 0})
        self.assertEqual(self.sql("SELECT question,tag IS NULL FROM answers ORDER BY seq"), [("bow-shots-30s", 1), ("ki-per-second", 0)])

    def run_purge(self, *args):
        env = dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db, HEARTHGAUGE_ANSWERS_DB=self.db_path, HEARTHGAUGE_RELEASE_DIR=str(self.gw.dir / "release"),
                   HEARTHGAUGE_FLAGS_DIR=str(self.gw.flags_dir))
        return subprocess.run([sys.executable, "-I", PURGE, *args], env=env, capture_output=True, text=True)

    def test_errors_are_generic(self):
        s, _h, b = self.post(b"\x00")
        self.assertEqual(set(b["error"]), {"code", "message", "fix", "request_id"})
        with mock.patch.object(self.gw.app.answers, "add", side_effect=sqlite3.OperationalError("unable to open /secret/path/answers.db")):
            s, _h, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (500, "internal_error"))
        self.assertNotIn("secret", json.dumps(b))
        self.assertNotIn("secret", "\n".join(self.gw.logs))
        self.assertIn('"error":"OperationalError"', "\n".join(self.gw.logs))

    def test_no_route_returns_an_answer_a_count_or_a_nickname(self):
        self.ok(answer(note="ReadMarker", nick="ReadNick"))
        for method, path in (("GET", "/v1/answers"), ("GET", "/v1/answers/a_aaaaaaaaaaaaaaaaaaaa"), ("GET", "/v1/meta"), ("GET", "/healthz"), ("GET", "/v1/answers/export"),
                             ("GET", "/v1/answers?since=2020-01-01"), ("HEAD", "/v1/answers")):
            s, hdr, data = self.gw.request(method, path)
            self.assertNotIn(b"ReadMarker", data)
            self.assertNotIn(b"ReadNick", data)
            self.assertNotIn(b"bow-shots-30s", data)
        from gateway import server
        self.assertEqual([r for r in server.ROUTES if "answers" in r and r.startswith("GET")], [])


# ------------------------------------------------------------------------------------------------ the request header has a total deadline
class HeaderDeadline(Base):
    def test_a_client_that_drips_the_header_is_cut_at_the_deadline_and_the_slot_is_freed(self):
        from gateway import server as server_mod
        with mock.patch.object(server_mod.Handler, "HEADER_DEADLINE", 1.0):
            sock = socket.create_connection(("127.0.0.1", self.gw.port), timeout=5)
            sock.sendall(b"GET /v1/meta HT")
            t0 = time.monotonic()
            closed = False
            while time.monotonic() - t0 < 4 and not closed:
                time.sleep(0.3)                                                    # one byte per 0.3 s: every recv is well inside the 10 s timeout
                try:
                    sock.sendall(b"T")
                    sock.settimeout(0.01)
                    try:
                        closed = sock.recv(1) == b""
                    except socket.timeout:
                        pass
                except OSError:
                    closed = True
            took = time.monotonic() - t0
            sock.close()
        self.assertTrue(closed, "the slow header was never cut")
        self.assertLess(took, 3.0)

    def test_normal_requests_and_an_idle_keep_alive_wait_are_not_cut(self):
        from gateway import server as server_mod
        with mock.patch.object(server_mod.Handler, "HEADER_DEADLINE", 1.0):
            self.assertEqual(self.gw.json("GET", "/v1/meta")[0], 200)
            conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=10)
            conn.request("GET", "/v1/meta")
            self.assertEqual(conn.getresponse().read() and 200, 200)
            time.sleep(1.5)                                                        # idle longer than the header deadline, then a new request on the same connection
            conn.request("GET", "/v1/meta")
            self.assertEqual(conn.getresponse().status, 200)
            conn.close()


# ------------------------------------------------------------------------------------------------ a fault of answers.db never reaches the shares
class Faults(Base):
    def setUp(self):
        super().setUp()
        self.gw.worker = FakeWorker(self.gw.app.spool, report_factory=fake_report)
        self.gw.worker.start()

    def shares_work(self):
        s, _h, b = self.gw.json("POST", "/v1/report", named("Alpha"), OCT)
        self.assertEqual(s, 200, b)
        s, _h, sh = self.gw.json("POST", "/v1/share", json.dumps({"id": b["id"]}).encode(), JSON)
        self.assertEqual(s, 200, sh)
        s, _h, got = self.gw.json("GET", "/v1/results/" + sh["share_id"])
        self.assertEqual((s, got["report"]["build"]["name"]), (200, "Alpha"))
        s, _h, body = self.gw.json("DELETE", "/v1/results/" + sh["share_id"], None, {"X-Delete-Token": sh["delete_token"]})
        self.assertEqual(s, 204)

    def test_an_unusable_path_gives_500_then_closed_and_the_shares_keep_working(self):
        blocker = self.gw.dir / "blocker"
        blocker.write_text("a file, not a directory")
        self.gw.app.answers.path = str(blocker / "answers.db")
        s, _h, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (500, "internal_error"))
        self.shares_work()
        s, hdr, b = self.post(answer())                                                    # the route rests for a moment instead of hammering a broken disk
        self.assertEqual((s, b["error"]["code"], hdr["Retry-After"]), (503, "answers_closed", "600"))
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "closed")
        self.shares_work()
        self.assertEqual(self.gw.json("GET", "/healthz")[0], 200)

    def test_the_route_recovers_when_the_file_does(self):
        blocker = self.gw.dir / "blocker"
        blocker.write_text("x")
        good = self.gw.app.answers.path
        self.gw.app.answers.path = str(blocker / "answers.db")
        self.assertEqual(self.post(answer())[0], 500)
        self.gw.app.answers.path = good
        self.gw.app.answers.fault_at = time.monotonic() - am.FAULT_PAUSE_S - 1
        self.ok(answer())
        self.assertEqual(self.gw.json("GET", "/v1/meta")[2]["answers"], "open")

    def test_a_corrupt_file(self):
        Path(self.db_path).write_bytes(b"garbage, not a sqlite file " * 200)
        s, _h, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (500, "internal_error"))
        self.shares_work()
        s, _h, b = self.delete("a_aaaaaaaaaaaaaaaaaaaa", "x" * 26)
        self.assertEqual((s, b["error"]["code"]), (500, "internal_error"))
        self.shares_work()

    def test_disk_full_is_503_busy(self):
        with mock.patch.object(self.gw.app.answers, "add", side_effect=sqlite3.OperationalError("database or disk is full")):
            s, hdr, b = self.post(answer())
        self.assertEqual((s, b["error"]["code"]), (503, "busy"))
        self.assertGreaterEqual(int(hdr["Retry-After"]), 60)
        self.shares_work()

    def test_a_locked_file_is_500_and_leaves_no_half_row(self):
        with mock.patch.object(self.gw.app.answers, "add", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertEqual(self.post(answer())[0], 500)
        self.gw.app.answers.fault_at = None
        self.assertEqual(self.count() if os.path.exists(self.db_path) else 0, 0)

    def test_an_os_error_is_also_a_fault(self):
        with mock.patch.object(self.gw.app.answers, "add", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.post(answer())[0], 500)
        self.shares_work()

    def test_a_failed_transaction_is_rolled_back(self):
        store = self.gw.app.answers
        store.conn()
        with mock.patch.object(am, "_dump", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                store.add({"kind": "answer", "question": "q", "version": 1, "value": 1, "how": "log"}, tag="t", data_version="d", delete_hash="h")
        self.assertEqual(store.count(), 0)
        store.add({"kind": "answer", "question": "q", "version": 1, "value": 1, "how": "log"}, tag="t", data_version="d", delete_hash="h")      # the lock was released
        self.assertEqual(store.count(), 1)

    def test_the_gateway_starts_when_the_answers_directory_does_not_exist(self):
        gw = Gateway()
        self.addCleanup(gw.close)
        gw.app.answers.path = "/nonexistent-dir-for-test/sub/answers.db"
        self.assertEqual(gw.json("GET", "/v1/meta")[0], 200)
        self.assertEqual(gw.json("GET", "/v1/meta")[2]["answers"], "closed")           # no question file in this release tree


# ------------------------------------------------------------------------------------------------ export for the review tool
class Export(Base):
    FIELDS = {"id", "day", "kind", "question", "version", "value", "how", "context", "figure", "stat", "expected", "build", "note", "nick", "tag", "data_version", "state"}

    def run_export(self, *args, db=None):
        return subprocess.run([sys.executable, "-I", EXPORT, *args, "--db", db or self.db_path], capture_output=True, text=True, cwd=tmpdir("export-cwd-"))

    def fill(self):
        self.ok(answer(value=1, context={"bab": 3}, note="first", nick="Ann"))
        self.ok(answer(value=2, note="second"))
        self.ok(report(figure="sheet", stat="HP", build={"level": 30}, note="r", nick="Ann"), ip="203.0.113.9")

    def test_lines_have_exactly_the_documented_fields(self):
        self.fill()
        out = self.run_export("--since", "2000-01-01")
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        lines = [json.loads(x) for x in out.stdout.splitlines()]
        self.assertEqual(len(lines), 3)
        for d in lines:
            self.assertEqual(set(d), self.FIELDS)
        first, second, rep = lines
        self.assertEqual((first["state"], first["value"], first["context"], first["note"], first["nick"], first["data_version"]), ("replaced", 1, {"bab": 3}, None, None, "abc"))     # a replaced row loses its note and nickname
        self.assertEqual((second["state"], second["value"]), ("live", 2))
        self.assertRegex(first["tag"], r"^[0-9a-f]{32}$")
        self.assertEqual(first["tag"], second["tag"])
        self.assertNotEqual(first["tag"], rep["tag"])
        self.assertEqual((rep["kind"], rep["figure"], rep["stat"], rep["expected"], rep["build"], rep["question"], rep["value"]),
                         ("report", "sheet", "HP", "about 1200 per hit", {"level": 30}, None, None))
        self.assertRegex(first["day"], r"^\d{4}-\d\d-\d\d$")
        self.assertNotIn("delete_hash", out.stdout)
        self.assertNotIn("replaced_by", out.stdout)

    def test_since_filters_by_day_and_accepts_iso_forms(self):
        self.fill()
        today = time.strftime("%Y-%m-%d", time.gmtime())
        for since in (today, today + "T00:00:00", today + "T00:00:00Z", "2000-01-01T12:00:00+02:00"):
            self.assertEqual(len(self.run_export("--since", since).stdout.splitlines()), 3, since)
        self.assertEqual(self.run_export("--since", "2999-01-01").stdout, "")
        store = am.AnswersStore(self.db_path)
        store.add({"kind": "answer", "question": "ki-per-second", "version": 1, "value": 1, "how": "log"}, tag="z" * 32, data_version="abc", delete_hash="h", now=1_700_000_000)
        store.close()
        self.assertEqual(len(self.run_export("--since", "2023-11-14").stdout.splitlines()), 4)
        self.assertEqual(len(self.run_export("--since", "2023-11-14T23:59:59Z").stdout.splitlines()), 4)           # a day, not a time
        self.assertEqual(len(self.run_export("--since", "2023-11-15").stdout.splitlines()), 3)

    def test_bad_arguments_and_missing_file(self):
        for args in ((), ("--since",), ("--since", "yesterday"), ("--since", "2026-13-40"), ("--bogus",), ("--since", "2026-01-01", "extra")):
            out = self.run_export(*args)
            self.assertEqual(out.returncode, 2, args)
            self.assertIn("Fix:", out.stderr)
            self.assertEqual(out.stdout, "")
        out = self.run_export("--since", "2026-01-01", db=str(self.gw.dir / "nope.db"))
        self.assertEqual((out.returncode, out.stdout), (78, ""))
        self.assertIn("Fix:", out.stderr)
        self.assertFalse((self.gw.dir / "nope.db").exists())                                           # reading never creates the file
        garbage = self.gw.dir / "garbage.db"
        garbage.write_bytes(b"not sqlite" * 50)
        out = self.run_export("--since", "2026-01-01", db=str(garbage))
        self.assertEqual(out.returncode, 1)
        self.assertIn("Fix:", out.stderr)

    def test_the_file_is_opened_read_only(self):
        self.fill()
        con = sqlite3.connect(self.db_path)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        before = (hashlib.sha256(Path(self.db_path).read_bytes()).hexdigest(), os.stat(self.db_path).st_mtime_ns)
        self.assertEqual(self.run_export("--since", "2000-01-01").returncode, 0)
        after = (hashlib.sha256(Path(self.db_path).read_bytes()).hexdigest(), os.stat(self.db_path).st_mtime_ns)
        self.assertEqual(before, after)
        sys.path.insert(0, str(REPO / "gateway"))
        try:
            import answers_export
        finally:
            sys.path.remove(str(REPO / "gateway"))
        conn = answers_export.open_read_only(self.db_path)
        for statement in ("DELETE FROM answers", "UPDATE answers SET note='x'", "INSERT INTO counters VALUES('d','k',1)", "DROP TABLE answers"):
            with self.assertRaises(sqlite3.OperationalError, msg=statement):
                conn.execute(statement)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM answers").fetchone()[0], 3)
        conn.close()
        self.assertEqual(self.count(), 3)

    def test_the_source_has_no_write_statement_and_no_gateway_import(self):
        code = Path(EXPORT).read_text().split('"""', 2)[2]                                  # without the module docstring
        for needle in ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "executescript", "mode=rw", "mode=rwc", "import gateway", "from gateway", "ddoengine"):
            self.assertNotIn(needle, code, needle)

    def test_control_text_never_reaches_the_terminal_raw(self):
        am.AnswersStore(self.db_path).conn().close()
        con = sqlite3.connect(self.db_path)
        con.execute("INSERT INTO answers(id,kind,day,question,version,value_json,how,note,nick,data_version,state,delete_hash) "
                    "VALUES('a_cccccccccccccccccccc','answer','2026-12-23','q',1,'1','log',?,?,'abc','live','')", ("evil \x1b[31m \u202e rtl \x07", "n\u200bk"))
        con.commit()
        con.close()
        out = self.run_export("--since", "2000-01-01")
        self.assertEqual(out.returncode, 0)
        for ch in ("\x1b", "\u202e", "\x07", "\u200b"):
            self.assertNotIn(ch, out.stdout)
        self.assertEqual(json.loads(out.stdout)["note"], "evil \x1b[31m \u202e rtl \x07")

    def test_no_http_route_exports(self):
        for path in ("/v1/answers/export", "/v1/export", "/export", "/v1/answers.jsonl"):
            for method in ("GET", "POST"):
                self.assertIn(self.gw.json(method, path)[0], (404, 405), path)


# ------------------------------------------------------------------------------------------------ takedown and backup
class TakedownAndBackup(Base):
    def run_purge(self, *args):
        env = dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db, HEARTHGAUGE_ANSWERS_DB=self.db_path, HEARTHGAUGE_RELEASE_DIR=str(self.gw.dir / "release"),
                   HEARTHGAUGE_FLAGS_DIR=str(self.gw.flags_dir))
        return subprocess.run([sys.executable, "-I", PURGE, *args], env=env, capture_output=True, text=True)

    def test_remove_by_id(self):
        a = self.ok(answer(value=1, note="REMOVE-ME"))
        b = self.ok(answer(value=2))
        other = self.ok(answer(), ip="203.0.113.91")
        out = self.run_purge("--answer", b["id"])
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, {"answers": {b["id"]: 2}, "nicks": {}}))     # the answer and the one it replaced
        self.assertEqual(self.sql("SELECT id FROM answers"), [(other["id"],)])
        self.assertIn('"action":"takedown_answers"', out.stderr)
        for needle in (a["id"], b["id"], "REMOVE-ME"):
            self.assertNotIn(needle, out.stderr + out.stdout.replace(b["id"], ""))
        self.assertNotIn(b"REMOVE-ME", Path(self.db_path).read_bytes() + (Path(self.db_path + "-wal").read_bytes() if os.path.exists(self.db_path + "-wal") else b""))

    def test_remove_by_id_unknown_id_exits_1(self):
        self.ok(answer())
        out = self.run_purge("--answer", "a_aaaaaaaaaaaaaaaaaaaa")
        self.assertEqual((out.returncode, json.loads(out.stdout)["answers"]), (1, {"a_aaaaaaaaaaaaaaaaaaaa": 0}))
        self.assertEqual(self.count(), 1)

    def test_remove_by_nickname_takes_live_replaced_and_reports(self):
        self.ok(answer(value=1, nick="Mallory"))
        self.ok(answer(value=2, nick="mallory"))
        self.ok(report(nick="MALLORY"), ip="203.0.113.92")
        keep = self.ok(answer(nick="Alice"), ip="203.0.113.93")
        keep_anon = self.ok(answer(), ip="203.0.113.94")
        out = self.run_purge("--nick", "Mallory")
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, {"answers": {}, "nicks": {"Mallory": 3}}))
        self.assertEqual(sorted(r[0] for r in self.sql("SELECT id FROM answers")), sorted([keep["id"], keep_anon["id"]]))
        self.assertNotIn("Mallory", out.stderr)

    def test_bad_arguments(self):
        for args in (("--answer", "x"), ("--answer", "a_AAAAAAAAAAAAAAAAAAAA"), ("--nick", "a"), ("--nick", "a'b"), ("--nick", "x" * 25), ("--answer",), ("--nick",)):
            self.assertEqual(self.run_purge(*args).returncode, 2, args)
        out = subprocess.run([sys.executable, "-I", PURGE, "--answer", "a_aaaaaaaaaaaaaaaaaaaa", "--answers-db", str(self.gw.dir / "none.db")], capture_output=True, text=True,
                             env=dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db))
        self.assertEqual(out.returncode, 78)
        self.assertIn("Fix:", out.stderr)

    def test_the_daily_purge_without_an_answers_file_changes_nothing(self):
        out = self.run_purge()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("answers", json.loads(out.stdout))
        self.assertFalse(os.path.exists(self.db_path))

    def test_backup_copy_has_no_tags_and_no_delete_hashes(self):
        got = self.ok(answer(note="BackedUp", nick="Bk"))
        self.ok(answer(value=7, note="BackedUp2"))
        dest = tmpdir("answers-backup-")
        path = backup_mod.make_answers_backup(self.db_path, str(dest), now=1_800_000_000)
        self.assertEqual(os.path.basename(path), "answers-20270115.db")
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        data = Path(path).read_bytes()
        self.assertIn(b"BackedUp2", data)
        con = sqlite3.connect(path)
        self.assertEqual(con.execute("SELECT COUNT(*), SUM(tag IS NOT NULL), SUM(delete_hash<>'') FROM answers").fetchone(), (2, 0, 0))
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        con.close()
        self.assertIsNotNone(self.sql("SELECT tag FROM answers")[0][0])                    # the live file keeps its tags
        self.assertNotIn(got["delete_code"].encode(), data)
        self.assertEqual(sorted(os.listdir(dest)), ["answers-20270115.db"])

    def test_backup_command_writes_both_files_and_never_holds_the_other_store(self):
        self.ok(answer(note="CmdMarker"))
        dest = tmpdir("backup-cmd-")
        env = dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db, HEARTHGAUGE_ANSWERS_DB=self.db_path)
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "backup.py"), str(dest)], env=env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        names = sorted(os.listdir(dest))
        self.assertEqual([n.split("-")[0] for n in names], ["answers", "store"])
        self.assertNotIn(b"CmdMarker", (dest / [n for n in names if n.startswith("store")][0]).read_bytes())
        env = dict(env, HEARTHGAUGE_ANSWERS_DB=str(self.gw.dir / "no-such.db"))
        dest2 = tmpdir("backup-cmd2-")
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "backup.py"), str(dest2)], env=env, capture_output=True, text=True)
        self.assertEqual((out.returncode, [n.split("-")[0] for n in os.listdir(dest2)]), (0, ["store"]))       # no answers file yet: the shares backup is unchanged

    def test_the_shares_store_and_answers_file_are_separate(self):
        self.ok(answer())
        con = sqlite3.connect(self.gw.app.cfg.db)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        self.assertNotIn("answers", tables)
        self.assertNotEqual(self.gw.app.cfg.db, self.db_path)
        self.assertEqual(self.sql("PRAGMA journal_mode")[0][0], "wal")


# ------------------------------------------------------------------------------------------------ the shipped entry script
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RealProcess(unittest.TestCase):
    def test_the_real_gateway_reads_the_credential_and_prints_no_answer(self):
        d = tmpdir("apitest-answers-main-")
        make_release_json(d / "release")
        (d / "release" / "web" / "config").mkdir(parents=True)
        (d / "release" / "web" / "config" / "questions.json").write_text(QUESTIONS)
        creds = d / "creds"
        creds.mkdir()
        (creds / "staging_token").write_text("stagingTokenMarker")
        (creds / "pass_key").write_text("passKeyMarker-0123456789")
        (creds / "answers_key").write_text("answersKeyMarker-0123456789")
        port = free_port()
        env = {"PATH": os.environ.get("PATH", ""), "CREDENTIALS_DIRECTORY": str(creds), "HEARTHGAUGE_LISTEN": f"127.0.0.1:{port}", "HEARTHGAUGE_ADMIN_PORT": "off",
               "HEARTHGAUGE_RELEASE_DIR": str(d / "release"), "HEARTHGAUGE_SPOOL": str(d / "spool"), "HEARTHGAUGE_DB": str(d / "store.db"),
               "HEARTHGAUGE_ANSWERS_DB": str(d / "answers.db"), "HEARTHGAUGE_ACCESS_MODE": "staging", "HEARTHGAUGE_TURNSTILE": "off",
               "HEARTHGAUGE_FLAGS_DIR": str(d / "flags"), "HEARTHGAUGE_ALLOWED_ORIGIN": "https://pages.example", "HEARTHGAUGE_WORKERS": "1"}
        log = open(d / "gateway.log", "wb")
        proc = subprocess.Popen([sys.executable, "-I", str(REPO / "gateway" / "main.py")], env=env, stdout=log, stderr=subprocess.STDOUT, cwd=str(d))
        self.addCleanup(log.close)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        end = time.monotonic() + 15
        while time.monotonic() < end:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            self.fail((d / "gateway.log").read_text())
        from gateway.passes import PassSigner
        signer = PassSigner(b"passKeyMarker-0123456789")

        def call(method, path, body=None, headers=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            c.request(method, path, body=body, headers=dict(headers or {}, **{"X-Staging-Token": "stagingTokenMarker"}))
            r = c.getresponse()
            data = r.read()
            c.close()
            return r.status, (json.loads(data) if data else None)

        self.assertEqual(call("GET", "/v1/meta")[1]["answers"], "open")
        ip = "198.51.100.200"
        h = {"CF-Connecting-IP": ip, "X-Pass": signer.issue(ip, False)[0], "Content-Type": "application/json"}
        s, got = call("POST", "/v1/answers", json.dumps(answer(note="ProcNoteMarker", nick="ProcNick")).encode(), h)
        self.assertEqual(s, 201, got)
        self.assertEqual(call("DELETE", "/v1/answers/" + got["id"], None, {"X-Delete-Token": got["delete_code"], "CF-Connecting-IP": ip})[0], 204)
        s, got = call("POST", "/v1/answers", json.dumps(answer(note="ProcNoteMarker2", nick="ProcNick2")).encode(), h)
        self.assertEqual(s, 201)
        time.sleep(0.3)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=20), 0)
        log.flush()
        text = (d / "gateway.log").read_text(encoding="utf-8", errors="replace")
        self.assertIn('"event":"request"', text)
        for needle in ("ProcNoteMarker", "ProcNick", ip, got["id"], got["delete_code"], "answersKeyMarker", "passKeyMarker", "stagingTokenMarker"):
            self.assertNotIn(needle, text, needle)
        con = sqlite3.connect(d / "answers.db")
        self.assertEqual(con.execute("SELECT note,nick FROM answers").fetchall(), [("ProcNoteMarker2", "ProcNick2")])
        con.close()


if __name__ == "__main__":
    unittest.main()
