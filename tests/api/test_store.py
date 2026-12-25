"""SQLite store (03-api.md 5.6): DDL, cache TTL, handle expiry and cascade, share idempotence, delete token, purge, tombstone, last_view throttle."""
import sqlite3
import unittest

from gateway import store as st
from gateway.store import Store
from tests.api.helpers import tmpdir

REL = "rel-1"
VERS = {"engine_version": "e1", "data_version": {"x": 1}, "schema_version": "1.3"}
REPORT = {"kind": "report", "build": {"name": "N"}, "engine_version": "e1", "data_version": {"x": 1}, "schema_version": "1.3",
          "rating_matrix": {"a": 1}, "not_rated": [1], "warnings": ["w"], "skull_held": {"solo_current": {"v": 1}, "group": {"v": 2}},
          "detail": {"scenario": "s", "sources": [{"name": "a"}], "unmodelled": ["u"], "ehp": {}}}
T0 = 1_800_000_000


def new_store():
    return Store(str(tmpdir("apitest-store-") / "s.db"))


class Ddl(unittest.TestCase):
    def test_schema_and_pragmas(self):
        s = new_store()
        c = s.conn()
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"cache", "handles", "results", "links", "tombstones", "counters"} <= tables)
        self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], st.SCHEMA_VERSION)
        self.assertEqual(c.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(c.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_reopen_is_a_no_op_and_keeps_rows(self):
        s = new_store()
        s.cache_put("k", "report", REL, REPORT, now=T0)
        s2 = Store(s.path)
        self.assertIsNotNone(s2.cache_get("k", now=T0))

    def test_kind_check_constraint(self):
        s = new_store()
        with self.assertRaises(sqlite3.IntegrityError):
            s.conn().execute("INSERT INTO cache VALUES('k','other','r','{}',1)")

    def test_ping(self):
        self.assertTrue(new_store().ping())


class Cache(unittest.TestCase):
    def test_ttl_seven_days(self):
        s = new_store()
        s.cache_put("k", "report", REL, REPORT, now=T0)
        self.assertIsNotNone(s.cache_get("k", REL, now=T0 + 7 * 86400 - 1))
        self.assertIsNone(s.cache_get("k", REL, now=T0 + 7 * 86400 + 1))

    def test_release_filter(self):
        s = new_store()
        s.cache_put("k", "report", REL, REPORT, now=T0)
        self.assertIsNone(s.cache_get("k", "other", now=T0))

    def test_key_changes_with_every_version_and_option(self):
        base = dict(build=b"x", canonical_options="{}", engine_version="e", data_version={"a": 1}, schema_version="1.3", release_id="r")
        k0 = st.report_key(**base)
        self.assertEqual(k0, st.report_key(**base))
        for field, other in (("build", b"y"), ("canonical_options", '{"role":"melee"}'), ("engine_version", "e2"), ("data_version", {"a": 2}),
                             ("schema_version", "1.4"), ("release_id", "r2")):
            self.assertNotEqual(k0, st.report_key(**dict(base, **{field: other})), field)

    def test_key_has_no_field_confusion(self):
        a = st.report_key(b"ab", "c", "e", "d", "s", "r")
        b = st.report_key(b"a", "bc", "e", "d", "s", "r")
        self.assertNotEqual(a, b)

    def test_data_version_dict_key_order_is_irrelevant(self):
        self.assertEqual(st.version_text({"a": 1, "b": 2}), st.version_text({"b": 2, "a": 1}))

    def test_compare_key_is_ordered_and_release_bound(self):
        self.assertNotEqual(st.compare_key("a", "b", "r"), st.compare_key("b", "a", "r"))
        self.assertNotEqual(st.compare_key("a", "b", "r"), st.compare_key("a", "b", "r2"))


class Handles(unittest.TestCase):
    def test_mint_is_random_26_base32(self):
        s = new_store()
        s.cache_put("k", "report", REL, REPORT)
        ids = {s.handle_mint("k") for _ in range(20)}
        self.assertEqual(len(ids), 20)
        for i in ids:
            self.assertRegex(i, r"^[a-z2-7]{26}$")

    def test_cache_purge_cascades_to_handles(self):
        s = new_store()
        s.cache_put("k", "report", REL, REPORT, now=T0)
        h = s.handle_mint("k", now=T0)
        s.conn().execute("DELETE FROM cache WHERE key='k'")
        self.assertIsNone(s.handle_get(h))

    def test_handle_needs_a_cache_row(self):
        with self.assertRaises(sqlite3.IntegrityError):
            new_store().handle_mint("missing")


class Shares(unittest.TestCase):
    def setUp(self):
        self.s = new_store()
        self.s.cache_put("k", "report", REL, REPORT, now=T0)
        self.h = self.s.handle_mint("k", now=T0)

    def make(self, now=T0):
        return self.s.share_create(self.h, REPORT, REL, VERS, now=now)

    def test_create_once_per_handle(self):
        first = self.make()
        self.assertEqual(len(first[0]), 12)
        self.assertRegex(first[0], r"^[a-z2-7]{12}$")
        self.assertIsNone(self.make())                                  # second call: the caller reads the existing share id
        self.assertEqual(self.s.handle_get(self.h)["share_id"], first[0])

    def test_only_the_token_hash_is_stored(self):
        sid, token = self.make()
        row = self.s.conn().execute("SELECT delete_token_hash FROM results WHERE share_id=?", (sid,)).fetchone()
        self.assertEqual(row[0], st.token_hash(token))
        self.assertNotIn(token, str(self.s.conn().execute("SELECT * FROM results").fetchall()))
        self.assertGreaterEqual(len(token), 26)

    def test_delete_wrong_token_then_right(self):
        sid, token = self.make()
        self.assertEqual(self.s.share_delete(sid, "nope"), "forbidden")
        self.assertIsNotNone(self.s.share_get(sid, now=T0))
        self.assertEqual(self.s.share_delete(sid, token), "deleted")
        self.assertIsNone(self.s.share_get(sid))
        self.assertIsNone(self.s.tombstone(sid))                        # a user delete leaves no tombstone
        self.assertEqual(self.s.share_delete(sid, token), "missing")
        self.assertIsNone(self.s.handle_get(self.h)["share_id"])

    def test_token_compare_is_constant_time_call(self):
        import inspect
        self.assertIn("compare_digest", inspect.getsource(Store.share_delete))

    def test_last_view_is_written_at_most_once_a_day(self):
        sid, _t = self.make(now=T0)
        self.s.share_get(sid, now=T0 + 3600)
        self.assertEqual(self.s.share_get(sid, now=T0 + 3601, touch=False)["last_view"], T0)
        self.s.share_get(sid, now=T0 + 86400 + 10)
        self.assertEqual(self.s.share_get(sid, now=T0 + 86400 + 11, touch=False)["last_view"], T0 + 86400 + 10)

    def test_purge_by_id_removes_share_and_compare_row_without_tombstone(self):
        sid, _t = self.make()
        self.s.cache_put(st.share_cache_key(sid, REL), "report", REL, REPORT, now=T0)
        self.assertTrue(self.s.purge_share(sid))
        self.assertIsNone(self.s.share_get(sid))
        self.assertIsNone(self.s.cache_get(st.share_cache_key(sid, REL)))
        self.assertIsNone(self.s.tombstone(sid))
        self.assertFalse(self.s.purge_share(sid))

    def test_purge_by_handle(self):
        self.assertTrue(self.s.purge_handle(self.h))
        self.assertIsNone(self.s.handle_get(self.h))
        self.assertIsNone(self.s.cache_get("k"))
        self.assertFalse(self.s.purge_handle(self.h))


class Purge(unittest.TestCase):
    def test_ttl_rules_and_tombstones(self):
        s = new_store()
        s.cache_put("fresh", "report", REL, REPORT, now=T0)
        s.cache_put("old", "report", REL, REPORT, now=T0 - 8 * 86400)
        s.cache_put("oldrel", "report", "other", REPORT, now=T0 - 2 * 86400)
        s.cache_put("newrel", "report", "other", REPORT, now=T0 - 3600)      # another release but younger than a day: kept
        h_old = s.handle_mint("fresh", now=T0 - 90000)
        h_new = s.handle_mint("fresh", now=T0)
        s.cache_put("shared", "report", REL, REPORT, now=T0)
        hs = s.handle_mint("shared", now=T0)
        sid, _t = s.share_create(hs, REPORT, REL, VERS, now=T0 - 91 * 86400)
        s.cache_put(st.share_cache_key(sid, REL), "report", REL, REPORT, now=T0)
        out = s.purge(REL, now=T0)
        self.assertEqual((out["cache"], out["handles"], out["shares"]), (2, 1, 1))
        self.assertIsNone(s.cache_get("old"))
        self.assertIsNone(s.cache_get("oldrel"))
        self.assertIsNotNone(s.cache_get("newrel"))
        self.assertIsNone(s.handle_get(h_old))
        self.assertIsNotNone(s.handle_get(h_new))
        self.assertIsNone(s.share_get(sid))
        self.assertEqual(s.tombstone(sid)["reason"], "ttl")
        self.assertIsNone(s.cache_get(st.share_cache_key(sid, REL)))
        out = s.purge(REL, now=T0 + 31 * 86400)                              # tombstones live 30 days
        self.assertIsNone(s.tombstone(sid))
        self.assertEqual(out["tombstones"], 1)

    def test_share_viewed_recently_survives(self):
        s = new_store()
        s.cache_put("k", "report", REL, REPORT, now=T0)
        sid, _t = s.share_create(s.handle_mint("k", now=T0), REPORT, REL, VERS, now=T0 - 100 * 86400)
        s.conn().execute("UPDATE results SET last_view=? WHERE share_id=?", (T0 - 10 * 86400, sid))
        self.assertEqual(s.purge(REL, now=T0)["shares"], 0)


class Counters(unittest.TestCase):
    def test_increment_and_week_view(self):
        s = new_store()
        s.incr("report_total", now=T0)
        s.incr("report_total", 2, now=T0)
        s.incr("busy", now=T0 - 10 * 86400)
        self.assertEqual(s.counter("report_total", now=T0), 3)
        week = s.counters(7, now=T0)
        self.assertEqual(sum(d.get("report_total", 0) for d in week.values()), 3)
        self.assertNotIn("busy", {k for d in week.values() for k in d})


if __name__ == "__main__":
    unittest.main()
