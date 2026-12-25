"""Shares, results and compare (03-api.md 5.1, API-7), fake worker: share -> read -> delete -> 404, wrong token 403, TTL purge -> 410,
compare of handles and shares, release mismatch 409 (also after a release change), pass required, purge-by-id (takedown)."""
import copy
import json
import re
import threading
import time
import unittest

from gateway import store as st
from tests.api.helpers import FakeWorker, Gateway, fixture_bytes, make_release_json

OCT = {"Content-Type": "application/octet-stream"}
JSON = {"Content-Type": "application/json"}


def fake_report(claimed):
    m = re.search(rb"<!--NAME:([A-Za-z0-9]+)-->", claimed.body)
    name = m.group(1).decode() if m else "Plain"
    return {"schema_version": "1.3", "kind": "report", "engine_version": "e" * 16, "data_version": {"ddobuilder_sha": "abc"},
            "build": {"name": name, "race": "Human", "level": 34}, "scored": True,
            "skull_held": {"solo_current": {"value": 1.0}, "group": {"value": 2.0, "secret": "LABS-GROUP"}},
            "rating_matrix": {"rows": "LABS-MATRIX"}, "not_rated": ["LABS-NOTRATED"], "warnings": ["LABS-WARNING"],
            "scenarios": {"P_reaper": {"dps_rel": {"value": 3.0}}},
            "detail": {"scenario": "P_reaper", "sources": [{"name": "LABS-SOURCE", "rank": 1}], "unmodelled": ["LABS-UNMODELLED"], "ehp": {"v": 1}},
            "confidence": {"level": "low"}, "notices": ["n"], "evidence_legend": {"E": "x"}, "future_block": {"leak": "NEW-KEY"}}


def named(name):
    return fixture_bytes() + f"<!--NAME:{name}-->".encode()


def until(cond, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Base(unittest.TestCase):
    gw_kwargs: dict = {}

    def setUp(self):
        self.gw = Gateway(**self.gw_kwargs)
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool, report_factory=fake_report)
        self.gw.worker.start()

    def report(self, name="Alpha"):
        s, _h, b = self.gw.json("POST", "/v1/report", named(name), OCT)
        self.assertEqual(s, 200, b)
        return b["id"]

    def share(self, handle, headers=None):
        return self.gw.json("POST", "/v1/share", json.dumps({"id": handle}).encode(), dict(JSON, **(headers or {})))

    def compare(self, a, b, headers=None):
        return self.gw.json("POST", "/v1/compare", json.dumps({"a": a, "b": b}).encode(), dict(JSON, **(headers or {})))

    def flip_release(self, **over):
        make_release_json(self.gw.dir / "release", **over)
        self.gw.app.reload_release()


class ShareFlow(Base):
    def test_share_read_delete_404(self):
        h = self.report()
        s, _h, sh = self.share(h)
        self.assertEqual(s, 200, sh)
        self.assertRegex(sh["share_id"], r"^[a-z2-7]{12}$")
        self.assertEqual((sh["url_path"], sh["expires_policy"]), ("/r/" + sh["share_id"], "90d_since_last_view"))
        self.assertGreaterEqual(len(sh["delete_token"]), 26)
        s, hdr, got = self.gw.json("GET", "/v1/results/" + sh["share_id"])
        self.assertEqual(s, 200)
        self.assertEqual(hdr["Cache-Control"], "public, max-age=300")
        self.assertEqual(hdr["X-Content-Type-Options"], "nosniff")
        self.assertEqual(got["report"]["build"]["name"], "Alpha")
        self.assertEqual(set(got), {"share_id", "report", "versions", "created"})
        self.assertEqual(got["versions"]["release_id"], "rel-test")
        self.assertEqual(self.gw.request("DELETE", "/v1/results/" + sh["share_id"], headers={"X-Delete-Token": sh["delete_token"]})[0], 204)
        s, _h, b = self.gw.json("GET", "/v1/results/" + sh["share_id"])
        self.assertEqual((s, b["error"]["code"]), (404, "not_found"))
        self.assertEqual(self.gw.app.store.counter("share_created"), 1)
        self.assertEqual(self.gw.app.store.counter("share_deleted"), 1)

    def test_wrong_or_missing_token_is_403_and_the_share_stays(self):
        sh = self.share(self.report())[2]
        for hdr in ({}, {"X-Delete-Token": "wrong"}, {"X-Delete-Token": "x" * 500}):
            s, _h, b = self.gw.json("DELETE", "/v1/results/" + sh["share_id"], headers=hdr)
            self.assertEqual((s, b["error"]["code"]), (403, "forbidden"), hdr)
        self.assertEqual(self.gw.json("GET", "/v1/results/" + sh["share_id"])[0], 200)

    def test_repeat_share_gives_the_same_id_and_no_second_token(self):
        h = self.report()
        first = self.share(h)[2]
        second = self.share(h)[2]
        self.assertEqual(second["share_id"], first["share_id"])
        self.assertIsNone(second["delete_token"])
        self.assertEqual(self.gw.app.store.counter("share_created"), 1)

    def test_two_handles_of_one_build_make_two_shares(self):
        a, b = self.report(), self.report()
        self.assertNotEqual(self.share(a)[2]["share_id"], self.share(b)[2]["share_id"])

    def test_bad_unknown_expired_and_old_release_handles(self):
        for bad in ("short", "has space!!", "../etc/passwd", "x" * 41):
            self.assertEqual(self.share(bad)[0], 400, bad)
        s, _h, b = self.share("a" * 26)
        self.assertEqual((s, b["error"]["code"]), (404, "not_found"))
        self.assertEqual(self.share("a" * 12)[0], 404)                  # a share-id-shaped value is not a handle
        h = self.report()
        self.gw.app.store.conn().execute("UPDATE handles SET created=created-90000 WHERE id=?", (h,))
        s, _h, b = self.share(h)
        self.assertEqual((s, b["error"]["code"]), (410, "gone"))
        h2 = self.report("Beta")
        self.flip_release(release_id="rel-next")
        s, _h, b = self.share(h2)
        self.assertEqual((s, b["error"]["code"]), (410, "gone"))

    def test_trailing_newline_ids_are_rejected_and_do_not_charge_the_rate_limit(self):
        h = self.report()
        self.assertEqual(self.share(h + "\n")[0], 400)                  # $ matched before a final newline
        self.assertEqual(self.compare(h + "\n", h)[0], 400)
        s, _h, _b = self.gw.json("GET", "/v1/results/" + "a" * 12 + "%0A")
        self.assertEqual(s, 404)
        self.assertEqual(self.share("a" * 26 + "\n")[0], 400)
        self.assertEqual(self.share("a" * 12)[0], 404)

    def test_expired_handle_with_a_share_is_410_not_the_old_share_id(self):
        h = self.report()
        self.assertEqual(self.share(h)[0], 200)
        self.gw.app.store.conn().execute("UPDATE handles SET created=created-90000 WHERE id=?", (h,))
        s, _h, b = self.share(h)
        self.assertEqual((s, b["error"]["code"]), (410, "gone"))

    def test_extra_fields_and_missing_id_are_400(self):
        for body in (b"{}", b'{"id":"aaaaaaaaaaaaaaaaaaaaaaaaaa","x":1}', b"[]"):
            self.assertEqual(self.gw.json("POST", "/v1/share", body, JSON)[0], 400)

    def test_share_creation_rate_limit(self):
        self.gw.app.cfg.limits["share_per_hour"] = 2
        hs = [self.report(f"N{i}") for i in range(3)]
        codes = [self.share(h)[0] for h in hs]
        self.assertEqual(codes, [200, 200, 429])

    def test_results_cap_returns_503_busy(self):
        self.gw.app.cfg.limits["results_rows"] = 1
        self.assertEqual(self.share(self.report("A1"))[0], 200)
        s, _h, b = self.share(self.report("A2"))
        self.assertEqual((s, b["error"]["code"]), (503, "busy"))

    def test_results_ids_are_validated_before_the_db(self):
        for sid in ("short", "ABCDEFGHIJKL", "abcdefghij1l", "a" * 13):
            self.assertEqual(self.gw.json("GET", "/v1/results/" + sid)[0], 404, sid)

    def test_results_stays_readable_after_a_release_change(self):
        sh = self.share(self.report())[2]
        self.flip_release(release_id="rel-next", engine_version="f" * 16)
        s, _h, b = self.gw.json("GET", "/v1/results/" + sh["share_id"])
        self.assertEqual((s, b["versions"]["release_id"], b["versions"]["engine_version"]), (200, "rel-test", "e" * 16))

    def test_ttl_purge_writes_a_tombstone_and_the_share_answers_410(self):
        sh = self.share(self.report())[2]
        store = self.gw.app.store
        store.conn().execute("UPDATE results SET last_view=last_view-?", (91 * 86400,))
        store.purge("rel-test")
        s, _h, b = self.gw.json("GET", "/v1/results/" + sh["share_id"])
        self.assertEqual((s, b["error"]["code"]), (410, "gone"))
        self.assertEqual(self.gw.json("GET", "/v1/results/" + "b" * 12)[0], 404)


class ShareFilter(Base):
    def test_served_share_has_no_labs_blocks_and_no_unlisted_key(self):
        sh = self.share(self.report())[2]
        raw = self.gw.request("GET", "/v1/results/" + sh["share_id"])[2].decode()
        for marker in ("LABS-GROUP", "LABS-MATRIX", "LABS-NOTRATED", "LABS-WARNING", "LABS-SOURCE", "LABS-UNMODELLED", "NEW-KEY"):
            self.assertNotIn(marker, raw, marker)
        rep = json.loads(raw)["report"]
        for path in (("skull_held", "group"), ("detail", "sources"), ("detail", "unmodelled"), ("rating_matrix",), ("not_rated",), ("warnings",), ("future_block",)):
            node = rep
            for k in path[:-1]:
                node = node.get(k, {})
            self.assertNotIn(path[-1], node, path)
        self.assertIn("solo_current", rep["skull_held"])
        self.assertEqual(rep["detail"]["ehp"], {"v": 1})

    def test_stored_copy_keeps_detail_sources_but_not_the_other_labs_blocks(self):
        sh = self.share(self.report())[2]
        stored = json.loads(self.gw.app.store.conn().execute("SELECT report_json FROM results WHERE share_id=?", (sh["share_id"],)).fetchone()[0])
        self.assertEqual(stored["detail"]["sources"][0]["name"], "LABS-SOURCE")      # service.compare reads it
        self.assertNotIn("group", stored["skull_held"])
        for k in ("rating_matrix", "not_rated", "warnings"):
            self.assertNotIn(k, stored)
        self.assertNotIn("unmodelled", stored["detail"])

    def test_release_allowlist_file_replaces_the_default(self):
        (self.gw.dir / "release" / "service").mkdir()
        (self.gw.dir / "release" / "service" / "report.share-allowlist.json").write_text(json.dumps({"kind": True, "build": {"name": True}}))
        self.gw.app.reload_release()
        sh = self.share(self.report())[2]
        rep = self.gw.json("GET", "/v1/results/" + sh["share_id"])[2]["report"]
        self.assertEqual(rep, {"kind": "report", "build": {"name": "Alpha"}})


class Compare(Base):
    def test_compare_two_handles_sends_both_reports_and_returns_the_comparison(self):
        a, b = self.report("Alpha"), self.report("Beta")
        s, _h, out = self.compare(a, b)
        self.assertEqual(s, 200, out)
        self.assertEqual(set(out), {"comparison", "versions"})
        self.assertEqual(out["versions"]["release_id"], "rel-test")
        job = [j for j in self.gw.worker.bodies if self.gw.worker.bodies[j].startswith(b'{"a"')][0]
        sent = json.loads(self.gw.worker.bodies[job])
        self.assertEqual((sent["a"]["build"]["name"], sent["b"]["build"]["name"]), ("Alpha", "Beta"))
        self.assertEqual(self.gw.app.store.counter("compare_total"), 1)

    def test_compare_is_cached_by_key_and_stores_nothing_extra(self):
        a, b = self.report("Alpha"), self.report("Beta")
        self.compare(a, b)
        before = len(self.gw.worker.claimed)
        a2 = self.report("Alpha")                                       # another handle, same underlying cache row
        s, _h, _o = self.compare(a2, b)
        self.assertEqual((s, len(self.gw.worker.claimed)), (200, before))
        self.assertEqual(self.gw.app.store.conn().execute("SELECT COUNT(*) FROM handles").fetchone()[0], 3)

    def test_compare_needs_a_pass(self):
        self.gw.auto_pass = False
        a = "a" * 26
        s, _h, b = self.compare(a, a)
        self.assertEqual((s, b["error"]["code"]), (401, "pass_required"))

    def test_compare_with_itself_is_allowed(self):
        a = self.report()
        self.assertEqual(self.compare(a, a)[0], 200)

    def test_compare_mixed_handle_and_share(self):
        a, b = self.report("Alpha"), self.report("Beta")
        sid = self.share(b)[2]["share_id"]
        s, _h, out = self.compare(a, sid)
        self.assertEqual(s, 200, out)
        sent = json.loads(next(v for v in self.gw.worker.bodies.values() if v.startswith(b'{"a"')))
        self.assertEqual(sent["b"]["detail"]["sources"][0]["name"], "LABS-SOURCE")      # the stored copy, not the filtered view

    def test_unknown_expired_and_malformed_ids(self):
        a = self.report()
        for other, code, status in (("b" * 26, "not_found", 404), ("c" * 12, "not_found", 404), ("short", "bad_request", 400)):
            s, _h, b = self.compare(a, other)
            self.assertEqual((s, b["error"]["code"]), (status, code), other)
        self.gw.app.store.conn().execute("UPDATE handles SET created=created-90000 WHERE id=?", (a,))
        s, _h, b = self.compare(a, a)
        self.assertEqual((s, b["error"]["code"]), (410, "gone"))

    def test_deleted_then_tombstoned_share_in_compare(self):
        a = self.report()
        sh = self.share(self.report("Beta"))[2]
        self.gw.request("DELETE", "/v1/results/" + sh["share_id"], headers={"X-Delete-Token": sh["delete_token"]})
        self.assertEqual(self.compare(a, sh["share_id"])[0], 404)

    def test_release_mismatch_after_a_release_change(self):
        a, b = self.report("Alpha"), self.report("Beta")
        sa, sb = self.share(a)[2]["share_id"], self.share(b)[2]["share_id"]
        self.flip_release(release_id="rel-next")
        n = len(self.gw.worker.claimed)
        for x, y in ((a, b), (sa, sb), (a, sb)):
            s, _h, out = self.compare(x, y)
            self.assertEqual((s, out["error"]["code"]), (409, "release_mismatch"), (x, y))
            self.assertIn("older version", out["error"]["message"])
        self.assertEqual(len(self.gw.worker.claimed), n, "nothing may be computed on old-schema dicts")
        s, _h, got = self.gw.json("GET", "/v1/results/" + sa)
        self.assertEqual(s, 200)                                         # shares stay readable

    def test_one_old_one_new_is_still_a_mismatch(self):
        old = self.report("Alpha")
        self.flip_release(release_id="rel-next")
        new = self.report("Beta")
        self.assertEqual(self.compare(old, new)[2]["error"]["code"], "release_mismatch")

    def test_202_then_poll_for_compare(self):
        a, b = self.report("Alpha"), self.report("Beta")
        self.gw.worker.gate = threading.Event()
        self.gw.app.cfg.limits["wait_s"] = 0
        s, _h, out = self.compare(a, b)
        self.assertEqual(s, 202, out)
        self.gw.worker.gate.set()
        got = {}
        self.assertTrue(until(lambda: got.update(b=self.gw.json("GET", "/v1/jobs/" + out["job"])[2]) or got["b"].get("state") == "done"))
        self.assertEqual(set(got["b"]), {"state", "comparison", "versions"})

    def test_compare_rate_limit(self):
        self.gw.app.cfg.limits["compare_per_hour"] = 2
        a = self.report()
        self.assertEqual([self.compare(a, a)[0] for _ in range(3)], [200, 200, 429])

    def test_compare_single_flight(self):
        a, b = self.report("Alpha"), self.report("Beta")
        self.gw.worker.gate = threading.Event()
        out, n0 = [], len(self.gw.worker.claimed)
        ts = [threading.Thread(target=lambda: out.append(self.compare(a, b)[0])) for _ in range(10)]
        for t in ts:
            t.start()
        self.assertTrue(until(lambda: self.gw.app.jobs.pending() == 10))
        self.gw.worker.gate.set()
        for t in ts:
            t.join(30)
        self.assertEqual((out, len(self.gw.worker.claimed) - n0), ([200] * 10, 1))


class Takedown(Base):
    def test_purge_by_share_id_through_the_cli(self):
        import os
        import subprocess
        import sys
        from tests.api.helpers import REPO
        sh = self.share(self.report())[2]
        env = dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db, HEARTHGAUGE_RELEASE_DIR=str(self.gw.dir / "release"))
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "purge.py"), "--share", sh["share_id"]], env=env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["shares"], {sh["share_id"]: True})
        s, _h, b = self.gw.json("GET", "/v1/results/" + sh["share_id"])
        self.assertEqual((s, b["error"]["code"]), (404, "not_found"))
        again = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "purge.py"), "--share", sh["share_id"]], env=env, capture_output=True, text=True)
        self.assertEqual(again.returncode, 1)                           # unknown id: reported, not silent

    def test_daily_purge_script(self):
        import os
        import subprocess
        import sys
        from tests.api.helpers import REPO
        self.report()
        env = dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db, HEARTHGAUGE_RELEASE_DIR=str(self.gw.dir / "release"))
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "purge.py")], env=env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(set(json.loads(out.stdout)), {"cache", "handles", "links", "shares", "tombstones"})

    def test_bad_arguments(self):
        import subprocess
        import sys
        from tests.api.helpers import REPO
        out = subprocess.run([sys.executable, "-I", str(REPO / "gateway" / "purge.py"), "--nope"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 2)
        self.assertIn("Fix:", out.stderr)


if __name__ == "__main__":
    unittest.main()
