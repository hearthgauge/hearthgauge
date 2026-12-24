"""Limits (03-api.md 5.7): windows, Retry-After, IPv6 /64 masking, daily salt rotation, CPU breaker. No sleeping: time is passed in."""
import unittest

from gateway.limits import CpuBreaker, Limiter, mask_ip

T0 = 1_800_000_000 - (1_800_000_000 % 86400) + 3600     # 01:00 UTC


class FollowUps(unittest.TestCase):
    def test_a_noted_analysis_is_taken_once_and_expires(self):
        lim = Limiter()
        lim.note_analysis("t", "a1", now=T0)
        self.assertTrue(lim.take_analysis("t", "a1", now=T0 + 5))
        self.assertFalse(lim.take_analysis("t", "a1", now=T0 + 6))        # consumed
        lim.note_analysis("t", "a2", now=T0)
        self.assertFalse(lim.take_analysis("t", "a2", now=T0 + 901))      # past FOLLOWUP_TTL_S
        self.assertFalse(lim.take_analysis("t2", "a3", now=T0))           # never noted

    def test_a_mark_is_given_back_once_and_only_after_it_was_taken(self):
        lim = Limiter()
        self.assertFalse(lim.give_back_analysis("t", "a", now=T0))         # never noted
        lim.note_analysis("t", "a", now=T0)
        self.assertFalse(lim.give_back_analysis("t", "a", now=T0))         # not taken yet: nothing to give back
        self.assertTrue(lim.take_analysis("t", "a", now=T0 + 1))
        self.assertTrue(lim.give_back_analysis("t", "a", now=T0 + 2))
        self.assertTrue(lim.take_analysis("t", "a", now=T0 + 3))           # the honest retry is free
        self.assertFalse(lim.give_back_analysis("t", "a", now=T0 + 4))     # once per charge
        self.assertFalse(lim.take_analysis("t", "a", now=T0 + 5))
        lim.note_analysis("t", "a", now=T0 + 10)                           # a new charge starts again
        self.assertTrue(lim.take_analysis("t", "a", now=T0 + 11))
        self.assertTrue(lim.give_back_analysis("t", "a", now=T0 + 12))

    def test_a_mark_is_not_given_back_after_it_expired(self):
        lim = Limiter()
        lim.note_analysis("t", "a", now=T0)
        self.assertTrue(lim.take_analysis("t", "a", now=T0 + 1))
        self.assertFalse(lim.give_back_analysis("t", "a", now=T0 + 901))

    def test_marks_are_per_visitor(self):
        lim = Limiter()
        lim.note_analysis("t1", "a", now=T0)
        self.assertFalse(lim.take_analysis("t2", "a", now=T0))

    def test_a_full_table_remembers_nothing_new(self):
        import gateway.limits as L
        lim = Limiter()
        old = L.FOLLOWUP_MAX
        L.FOLLOWUP_MAX = 2
        try:
            lim.note_analysis("t", "a", now=T0)
            lim.note_analysis("t", "b", now=T0)
            lim.note_analysis("t", "c", now=T0)                            # full: not remembered, the follow-up will be charged
            self.assertFalse(lim.take_analysis("t", "c", now=T0))
            lim.note_analysis("t", "d", now=T0 + 1000)                     # expired entries make room
            self.assertTrue(lim.take_analysis("t", "d", now=T0 + 1000))
        finally:
            L.FOLLOWUP_MAX = old


class Windows(unittest.TestCase):
    def test_allows_up_to_limit_then_retry_after(self):
        lim = Limiter()
        for i in range(3):
            self.assertIsNone(lim.hit("report", "t", 3, now=T0 + i * 10))
        ra = lim.hit("report", "t", 3, now=T0 + 30)
        self.assertEqual(ra, 3600 - 30)                                  # until the OLDEST event leaves the window
        self.assertIsNone(lim.hit("report", "t", 3, now=T0 + 3600))      # oldest expired
        self.assertEqual(lim.hit("report", "t", 3, now=T0 + 3601), 9)    # next oldest leaves at T0+3610

    def test_rejected_events_are_not_recorded(self):
        lim = Limiter()
        self.assertIsNone(lim.hit("b", "t", 1, now=T0))
        for i in range(10):
            lim.hit("b", "t", 1, now=T0 + i)
        self.assertIsNone(lim.hit("b", "t", 1, now=T0 + 3600))

    def test_retry_after_minimum_one(self):
        lim = Limiter()
        lim.hit("b", "t", 1, now=T0)
        self.assertEqual(lim.hit("b", "t", 1, now=T0 + 3599.5), 1)

    def test_buckets_and_tags_are_independent(self):
        lim = Limiter()
        lim.hit("a", "t1", 1, now=T0)
        self.assertIsNone(lim.hit("b", "t1", 1, now=T0))
        self.assertIsNone(lim.hit("a", "t2", 1, now=T0))
        self.assertIsNotNone(lim.hit("a", "t1", 1, now=T0))

    def test_memory_is_pruned(self):
        lim = Limiter()
        for i in range(50):
            lim.hit("b", f"t{i}", 5, now=T0)
        self.assertEqual(lim.size(), 50)
        lim.hit("b", "later", 5, now=T0 + 7300)
        self.assertEqual(lim.size(), 1)


class Tags(unittest.TestCase):
    def test_ipv6_is_masked_to_64(self):
        self.assertEqual(mask_ip("2001:db8:1:2:aaaa:bbbb:cccc:dddd"), mask_ip("2001:db8:1:2::1"))
        self.assertNotEqual(mask_ip("2001:db8:1:2::1"), mask_ip("2001:db8:1:3::1"))
        self.assertTrue(mask_ip("2001:db8:1:2::1").endswith("/64"))

    def test_missing_or_garbage_ip_is_one_unknown_bucket(self):
        for v in (None, "", "not an ip", "999.1.1.1"):
            self.assertEqual(mask_ip(v), "unknown")

    def test_mapped_ipv4_equals_ipv4(self):
        self.assertEqual(mask_ip("::ffff:1.2.3.4"), "1.2.3.4")

    def test_tag_is_stable_within_a_day_and_hides_the_ip(self):
        lim = Limiter()
        a = lim.tag("1.2.3.4", now=T0)
        self.assertEqual(a, lim.tag("1.2.3.4", now=T0 + 3000))
        self.assertNotIn("1.2.3.4", a)
        self.assertEqual(lim.tag("2001:db8::1", now=T0), lim.tag("2001:db8::ffff", now=T0))

    def test_daily_salt_rotation_changes_every_tag(self):
        lim = Limiter()
        a = lim.tag("1.2.3.4", now=T0)
        b = lim.tag("1.2.3.4", now=T0 + 86400)
        self.assertNotEqual(a, b)
        self.assertEqual(b, lim.tag("1.2.3.4", now=T0 + 86400 + 5))


class Breaker(unittest.TestCase):
    def test_trips_and_resets_at_midnight_utc(self):
        br = CpuBreaker(10, now=T0)                                       # 10 CPU-s
        br.add(9000, now=T0)
        self.assertFalse(br.tripped(now=T0))
        br.add(1000, now=T0)
        self.assertTrue(br.tripped(now=T0 + 5))
        self.assertFalse(br.tripped(now=T0 + 86400))
        self.assertEqual(br.used_ms(), 0)

    def test_used_ms_rolls_the_utc_day_too(self):
        br = CpuBreaker(1, now=T0)
        br.add(1500, now=T0)
        self.assertEqual(br.used_ms(now=T0), 1500)
        self.assertEqual(br.used_ms(now=T0 + 86400), 0)               # was 1500 until add() or tripped() ran
        self.assertFalse(br.tripped(now=T0 + 86400))

    def test_seed_from_the_store_counter(self):
        self.assertTrue(CpuBreaker(1, seed_ms=1000, now=T0).tripped(now=T0))

    def test_negative_cpu_is_ignored(self):
        br = CpuBreaker(1, now=T0)
        br.add(-5000, now=T0)
        self.assertEqual(br.used_ms(), 0)


if __name__ == "__main__":
    unittest.main()
