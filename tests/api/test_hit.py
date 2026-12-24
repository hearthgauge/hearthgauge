"""Visitor beacon POST /v1/hit (03-api.md 5.14, API-17): distinct visitors per UTC day, salted HMAC in memory, no address stored anywhere."""
import os
import sqlite3
import unittest
from pathlib import Path

from gateway.hit import VisitorCounter
from tests.api.helpers import Gateway

JSON = {"Content-Type": "application/json"}
DAY = 86400 * 20000


class Counter(unittest.TestCase):
    def test_same_network_and_agent_counts_once_a_day(self):
        c = VisitorCounter()
        self.assertEqual(c.note("203.0.113.7", "UA-1", DAY), "new")
        self.assertEqual(c.note("203.0.113.7", "UA-1", DAY + 5), "known")
        self.assertEqual(c.note("203.0.113.8", "UA-1", DAY), "new")             # another IPv4 is another visitor
        self.assertEqual(c.note("203.0.113.7", "UA-2", DAY), "new")             # another agent too
        self.assertEqual(c.size(), 3)

    def test_ipv6_is_cut_to_its_64_prefix(self):
        c = VisitorCounter()
        self.assertEqual(c.note("2001:db8:1:2::1", "UA", DAY), "new")
        self.assertEqual(c.note("2001:db8:1:2:ffff::9", "UA", DAY), "known")
        self.assertEqual(c.note("2001:db8:1:3::1", "UA", DAY), "new")

    def test_midnight_utc_drops_the_set_and_the_salt(self):
        c = VisitorCounter()
        c.note("203.0.113.7", "UA", DAY)
        salt = c._salt
        self.assertEqual(c.note("203.0.113.7", "UA", DAY + 86400), "new")     # the next day counts again
        self.assertNotEqual(c._salt, salt)
        self.assertEqual(c.size(), 1)

    def test_cap_then_capped_but_known_visitors_stay_known(self):
        c = VisitorCounter(cap=2)
        self.assertEqual([c.note("203.0.113.%d" % i, "UA", DAY) for i in (1, 2, 3)], ["new", "new", "capped"])
        self.assertEqual(c.note("203.0.113.1", "UA", DAY), "known")

    def test_the_set_holds_no_address_no_agent_and_a_missing_header_is_one_visitor(self):
        c = VisitorCounter()
        c.note("203.0.113.7", "Mozilla/5.0 SecretAgent", DAY)
        for key in c._seen:
            self.assertEqual(len(key), 16)
            self.assertNotIn(b"203.0.113.7", key)
            self.assertNotIn(b"SecretAgent", key)
        self.assertEqual([c.note(None, None, DAY), c.note(None, None, DAY)], ["new", "known"])

    def test_a_huge_user_agent_is_truncated_not_stored(self):
        c = VisitorCounter()
        self.assertEqual(c.note("203.0.113.7", "A" * 10000, DAY), "new")
        self.assertEqual(c.note("203.0.113.7", "A" * 256 + "B" * 5000, DAY), "known")


class Beacon(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway(start_jobs=False)
        self.addCleanup(self.gw.close)

    def hit(self, ip="198.51.100.9", ua="TestBrowser/1.0 (marker-ua)", extra=None):
        h = {"CF-Connecting-IP": ip, "User-Agent": ua, "Content-Length": "0"}
        h.update(extra or {})
        return self.gw.request("POST", "/v1/hit", b"", dict(JSON, **h))

    def count(self, key="visitors"):
        return self.gw.app.store.counter(key)

    def test_204_no_body_no_store_and_counts_the_first_visit_only(self):
        s, h, data = self.hit()
        self.assertEqual((s, data), (204, b""))
        self.assertEqual(h["Cache-Control"], "no-store")
        self.hit()
        self.assertEqual(self.count(), 1)
        self.hit(ip="198.51.100.10")
        self.assertEqual(self.count(), 2)

    def test_staging_visits_go_to_their_own_counter(self):
        gw = Gateway(access_mode="staging", staging_token="tok", start_jobs=False)
        self.addCleanup(gw.close)
        s, _h, _d = gw.request("POST", "/v1/hit", b"", dict(JSON, **{"X-Staging-Token": "tok", "CF-Connecting-IP": "198.51.100.9"}))
        self.assertEqual(s, 204)
        self.assertEqual((gw.app.store.counter("visitors"), gw.app.store.counter("visitors_staging")), (0, 1))

    def test_dnt_and_gpc_are_not_counted_but_still_answer_204(self):
        for hdr in ({"DNT": "1"}, {"Sec-GPC": "1"}):
            self.assertEqual(self.hit(extra=hdr)[0], 204)
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.hit(extra={"DNT": "0"})[0], 204)                       # DNT: 0 is a consent, counted
        self.assertEqual(self.count(), 1)

    def test_over_the_cap_is_counted_as_visitors_capped(self):
        self.gw.app.visitors = VisitorCounter(cap=1)
        self.hit(ip="198.51.100.1")
        self.hit(ip="198.51.100.2")
        self.assertEqual((self.count(), self.count("visitors_capped")), (1, 1))

    def test_has_its_own_bucket_and_never_spends_the_pass_budget(self):
        gw = Gateway(start_jobs=False, limits={"pass_per_hour": 2})
        self.addCleanup(gw.close)
        got = [gw.request("POST", "/v1/hit", b"", dict(JSON, **{"CF-Connecting-IP": "198.51.100.5"}))[0] for _ in range(3)]
        self.assertEqual(got, [204, 204, 429])
        s, _h, b = gw.json("POST", "/v1/pass", b'{"token":"x"}', dict(JSON, **{"CF-Connecting-IP": "198.51.100.5"}))
        self.assertNotEqual(s, 429)                                                   # a separate bucket: the pass call is not refused by the beacon

    def test_no_address_or_agent_in_the_database_the_logs_or_the_response(self):
        s, h, data = self.hit(ip="198.51.100.77", ua="marker-ua-4711")
        self.assertEqual(s, 204)
        blob = "\n".join(self.gw.logs) + str(sorted(h.items())) + data.decode()
        for needle in ("198.51.100.77", "marker-ua-4711"):
            self.assertNotIn(needle, blob)
        self.gw.app.store.purge("rel-test")                                          # truncates the WAL: the live file holds everything
        raw = b"".join(Path(p).read_bytes() for p in (self.gw.app.cfg.db, self.gw.app.cfg.db + "-wal") if os.path.exists(p))
        for needle in (b"198.51.100.77", b"marker-ua-4711"):
            self.assertNotIn(needle, raw)
        con = sqlite3.connect(self.gw.app.cfg.db)
        self.assertEqual({r[0] for r in con.execute("SELECT key FROM counters")}, {"visitors"})
        con.close()

    def test_no_state_leaves_the_process_memory_but_the_16_byte_keys(self):
        self.hit(ip="198.51.100.77", ua="marker-ua-4711")
        self.assertEqual(self.gw.app.visitors.size(), 1)
        self.assertTrue(all(isinstance(k, bytes) and len(k) == 16 for k in self.gw.app.visitors._seen))


if __name__ == "__main__":
    unittest.main()
