"""Short links (docs/api.md "Short links"): make, open, delete, the checks on the packed string (a bomb included), limits, cap, flags, purge, takedown,
backup, the upgrade of an older store and what is logged."""
import base64
import contextlib
import io
import json
import sqlite3
import time
import unittest
import zlib

from gateway import purge as purge_mod
from gateway import store as st
from gateway.backup import make_backup
from gateway.config import LIMIT_DEFAULTS
from tests.api.helpers import Gateway, tmpdir

SECRET = "SECRETNAME7"
BUILD = {"d": {"e": "melee-thf", "c": {}}, "ch": {"name": SECRET, "race": "Human", "level": 34}}


def deflate(raw: bytes) -> str:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    return base64.urlsafe_b64encode(c.compress(raw) + c.flush()).decode().rstrip("=")


def pack(value=None) -> str:
    return deflate(json.dumps(BUILD if value is None else value).encode())


class Base(unittest.TestCase):
    limits: dict = {}

    def setUp(self):
        self.gw = Gateway(limits=self.limits)
        self.addCleanup(self.gw.close)

    def post(self, body, with_pass=True, **headers):
        h = {"Content-Type": "application/json", **({"X-Pass": self.gw.pass_for()} if with_pass else {}), **headers}
        return self.gw.json("POST", "/v1/links", body if isinstance(body, bytes) else json.dumps(body).encode(), h)

    def make(self, w=None):
        s, _h, b = self.post({"v": 1, "w": w or pack()})
        self.assertEqual(s, 201, b)
        return b


class Flow(Base):
    def test_make_open_delete(self):
        w = pack()
        s, h, made = self.post({"v": 1, "w": w}, Origin="https://pages.example")
        self.assertEqual((s, set(made)), (201, {"id", "delete_token"}))
        self.assertRegex(made["id"], r"^[a-z2-7]{10}$")
        self.assertEqual((h["Cache-Control"], h["Access-Control-Allow-Origin"]), ("no-store", "https://pages.example"))
        s, h, got = self.gw.json("GET", "/v1/links/" + made["id"])
        self.assertEqual((s, got), (200, {"w": w}))
        self.assertEqual(h["Cache-Control"], "public, max-age=300")
        row = self.gw.app.store.conn().execute("SELECT delete_token_hash FROM links").fetchone()[0]
        self.assertEqual(row, st.token_hash(made["delete_token"]))
        for hdr in ({}, {"X-Delete-Token": "wrong"}, {"X-Delete-Token": "x" * 500}):
            s, _h, b = self.gw.json("DELETE", "/v1/links/" + made["id"], headers=hdr)
            self.assertEqual((s, b["error"]["code"]), (403, "forbidden"), hdr)
        self.assertEqual(self.gw.request("DELETE", "/v1/links/" + made["id"], headers={"X-Delete-Token": made["delete_token"]})[0], 204)
        s, _h, b = self.gw.json("GET", "/v1/links/" + made["id"])
        self.assertEqual((s, b["error"]["code"]), (404, "not_found"))
        self.assertEqual((self.gw.app.store.counter("link_created"), self.gw.app.store.counter("link_deleted")), (1, 1))
        text = "\n".join(self.gw.logs)
        for private in (SECRET, w, made["id"], made["delete_token"]):
            self.assertNotIn(private, text)

    def test_the_keys_of_a_new_build_are_accepted(self):
        self.make(pack({"d": {}, "b": {"race": "Human"}, "s": "melee-thf"}))
        self.make(pack({"d": {}}))

    def test_unknown_ids(self):
        for path in ("/v1/links/abcdefgh23", "/v1/links/abc", "/v1/links/ABCDEFGH23", "/v1/links/abcdefgh234567"):
            for method in ("GET", "DELETE"):
                s, _h, b = self.gw.json(method, path, headers={"X-Delete-Token": "t"})
                self.assertEqual((s, b["error"]["code"]), (404, "not_found"), path)

    def test_needs_the_pass(self):
        s, _h, b = self.post({"v": 1, "w": pack()}, with_pass=False)
        self.assertEqual((s, b["error"]["code"]), (401, "pass_required"))
        self.assertEqual(self.gw.app.store.link_count(), 0)


class Hostile(Base):
    limits = {"links_per_hour": 1000, "links_per_day": 1000}

    def test_everything_else_is_refused_and_nothing_stored(self):
        ok = pack()
        bodies = [b"", b"[]", b"null", b"[" * 60000, {"v": 1}, {"w": ok}, {"v": 2, "w": ok}, {"v": True, "w": ok}, {"v": 1.0, "w": ok},
                  {"v": "1", "w": ok}, {"v": 1, "w": ok, "x": 1}, {"v": 1, "w": None}, {"v": 1, "w": ["a"]}, {"v": 1, "w": ""},
                  {"v": 1, "w": ok + "="}, {"v": 1, "w": "ab cd"}, {"v": 1, "w": "é"}, {"v": 1, "w": ok + "\n"}, {"v": 1, "w": "A"},
                  {"v": 1, "w": "A" * 24577}, {"v": 1, "w": "AAAAAAAA"}, {"v": 1, "w": ok[:-4]}, {"v": 1, "w": ok + "AAAA"},
                  {"v": 1, "w": deflate(b"\xff\xfe")}, {"v": 1, "w": deflate(b"not json")}, {"v": 1, "w": deflate(b"[1]")},
                  {"v": 1, "w": deflate(b"[" * 200000)}, {"v": 1, "w": deflate(b'{"d":{"x":NaN}}')}, {"v": 1, "w": deflate(b'{"d":{"x":' + b"9" * 9000 + b"}}")},
                  {"v": 1, "w": pack({})}, {"v": 1, "w": pack({"ch": {}})}, {"v": 1, "w": pack({"d": {}, "extra": 1})}, {"v": 1, "w": pack({"d": []})},
                  {"v": 1, "w": pack({"d": {}, "s": 3})}]
        for body in bodies:
            s, _h, b = self.post(body)
            self.assertEqual((s, b["error"]["code"]), (400, "bad_request"), str(body)[:80])
            self.assertTrue(b["error"]["fix"])
        self.assertEqual(self.gw.app.store.link_count(), 0)

    def test_a_bomb_is_refused_and_the_largest_honest_one_accepted(self):
        def sized(n):
            raw = b'{"d":{"x":"' + b"a" * (n - 14) + b'"}}'
            self.assertEqual(len(raw), n)
            return deflate(raw)

        self.make(sized(262144))
        for w in (sized(262145), deflate(b'{"d":{}}' + b" " * 20_000_000)):
            self.assertLessEqual(len(w), 40000)
            s, _h, b = self.post({"v": 1, "w": w[:24576] if len(w) > 24576 else w})
            self.assertEqual((s, b["error"]["code"]), (400, "bad_request"))
        self.assertEqual(self.gw.app.store.link_count(), 1)

    def test_a_body_over_64_kb(self):
        s, _h, b = self.post(b"x" * 70000)
        self.assertEqual((s, b["error"]["code"]), (413, "payload_too_large"))


class Limits(Base):
    limits = {"links_per_hour": 2}

    def test_defaults(self):
        self.assertEqual((LIMIT_DEFAULTS["links_per_hour"], LIMIT_DEFAULTS["links_per_day"], LIMIT_DEFAULTS["links_rows"]), (10, 30, 20000))

    def test_per_hour(self):
        self.make(), self.make()
        s, h, b = self.post({"v": 1, "w": pack()})
        self.assertEqual((s, b["error"]["code"], b["error"]["reason"]), (429, "rate_limited", "hour"))
        self.assertIn("short links", b["error"]["message"])
        self.assertIn("Retry-After", h)

    def test_per_day(self):
        self.gw.app.cfg.limits.update(links_per_hour=100, links_per_day=1)
        self.make()
        s, _h, b = self.post({"v": 1, "w": pack()})
        self.assertEqual((s, b["error"]["reason"]), (429, "day"))

    def test_full_is_busy_and_not_charged(self):
        self.gw.app.cfg.limits["links_rows"] = 1
        first = self.make()
        for _ in range(3):
            s, h, b = self.post({"v": 1, "w": pack()})
            self.assertEqual((s, b["error"]["code"], h["Retry-After"]), (503, "busy", "3600"))
            self.assertIn("long link", b["error"]["fix"])
        self.gw.app.cfg.limits["links_rows"] = 2
        self.make()
        self.assertEqual(self.gw.json("GET", "/v1/links/" + first["id"])[0], 200)

    def test_flags(self):
        made = self.make()
        self.gw.flags_dir.mkdir(parents=True, exist_ok=True)
        for flag, code in (("links_closed", "busy"), ("read_only", "read_only")):
            (self.gw.flags_dir / flag).touch()
            self.gw.app.flags.refresh()
            s, _h, b = self.post({"v": 1, "w": pack()})
            self.assertEqual((s, b["error"]["code"]), (503, code))
            self.assertEqual(self.gw.json("GET", "/v1/links/" + made["id"])[0], 200)
            (self.gw.flags_dir / flag).unlink()
        self.assertEqual(self.gw.request("DELETE", "/v1/links/" + made["id"], headers={"X-Delete-Token": made["delete_token"]})[0], 204)


class Lifetime(Base):
    def test_opening_renews_and_the_purge_leaves_a_tombstone(self):
        a, b = self.make(), self.make()
        store = self.gw.app.store
        now = time.time()
        store.conn().execute("UPDATE links SET last_view=?", (int(now - st.SHARE_TTL_S + 3600),))
        self.assertEqual(self.gw.json("GET", "/v1/links/" + a["id"])[0], 200)          # renewed
        self.assertEqual(store.purge("rel-test", now=now + 7200)["links"], 1)
        self.assertEqual(self.gw.json("GET", "/v1/links/" + a["id"])[0], 200)
        s, _h, got = self.gw.json("GET", "/v1/links/" + b["id"])
        self.assertEqual((s, got["error"]["code"]), (410, "gone"))
        self.assertIn("link", got["error"]["message"])

    def test_takedown_by_id(self):
        made = self.make()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = purge_mod.main(["--db", self.gw.app.cfg.db, "--link", made["id"]])
            again = purge_mod.main(["--db", self.gw.app.cfg.db, "--link", made["id"]])
        self.assertEqual((code, again), (0, 1))
        self.assertEqual(json.loads(out.getvalue().splitlines()[0])["links"], {made["id"]: True})
        self.assertNotIn(made["id"], err.getvalue())
        self.assertEqual(self.gw.json("GET", "/v1/links/" + made["id"])[0], 404)

    def test_backup_holds_the_links(self):
        self.make()
        path = make_backup(self.gw.app.cfg.db, str(tmpdir("apitest-bk-")))
        with contextlib.closing(sqlite3.connect(path)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM links").fetchone()[0], 1)


class Upgrade(unittest.TestCase):
    def test_a_store_of_version_1_gains_the_table_and_keeps_its_rows(self):
        path = str(tmpdir("apitest-up-") / "s.db")
        old = st.Store(path)
        old.cache_put("k", "report", "rel", {"a": 1})
        old.conn().execute("DROP TABLE links")
        old.conn().execute("PRAGMA user_version=1")
        old.close()
        new = st.Store(path)
        self.assertEqual(new.link_count(), 0)
        self.assertIsNotNone(new.cache_get("k"))
        self.assertEqual(new.conn().execute("PRAGMA user_version").fetchone()[0], 2)     # the older release only asks "below 1?"


if __name__ == "__main__":
    unittest.main()
