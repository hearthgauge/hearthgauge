"""Takedown tool (SAFE-2 code side, 03-api.md 5.6): purge a share, optionally its source handle and report cache row, pause switch, audit line."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import unittest

from tests.api.helpers import REPO, FakeWorker, Gateway, fixture_bytes
from tests.api.test_shares import JSON, OCT, fake_report, named

PURGE = str(REPO / "gateway" / "purge.py")


class Takedown(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway()
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool, report_factory=fake_report)
        self.gw.worker.start()
        self.env = dict(os.environ, HEARTHGAUGE_DB=self.gw.app.cfg.db, HEARTHGAUGE_RELEASE_DIR=str(self.gw.dir / "release"), HEARTHGAUGE_FLAGS_DIR=str(self.gw.flags_dir))

    def report(self, name):
        s, _h, b = self.gw.json("POST", "/v1/report", named(name), OCT)
        self.assertEqual(s, 200, b)
        return b["id"]

    def share(self, handle):
        s, _h, b = self.gw.json("POST", "/v1/share", json.dumps({"id": handle}).encode(), JSON)
        self.assertEqual(s, 200, b)
        return b["share_id"]

    def run_tool(self, *args):
        return subprocess.run([sys.executable, "-I", PURGE, *args], env=self.env, capture_output=True, text=True)

    def rows(self, table, where="1"):
        con = sqlite3.connect(self.gw.app.cfg.db)
        try:
            return con.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]
        finally:
            con.close()

    def test_share_only_leaves_the_source_row(self):
        h = self.report("Alpha")
        sid = self.share(h)
        out = self.run_tool("--share", sid)
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, {"handles": {}, "shares": {sid: True}}))
        self.assertEqual(self.gw.json("GET", "/v1/results/" + sid)[0], 404)
        self.assertEqual(self.rows("cache", "kind='report'"), 1)               # the report cache row stays without --with-source
        self.assertEqual(self.rows("handles"), 1)

    def test_with_source_removes_the_handle_and_the_report_cache_row_of_that_build_only(self):
        mine, other = self.report("Alpha"), self.report("Beta")
        sid = self.share(mine)
        again = self.report("Alpha")                                           # a second visitor uploads the same build: a second handle, same row
        out = self.run_tool("--share", sid, "--with-source")
        body = json.loads(out.stdout)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(body["shares"], {sid: True})
        self.assertEqual((body["source"]["cache_rows"], body["source"]["handles"]), (1, 2))
        self.assertEqual(self.rows("results"), 0)
        self.assertEqual(self.rows("cache", "kind='report'"), 1)               # Beta's row is untouched
        self.assertEqual(self.rows("handles"), 1)
        s, _h, b = self.gw.json("POST", "/v1/share", json.dumps({"id": again}).encode(), JSON)
        self.assertEqual((s, b["error"]["code"]), (404, "not_found"))
        self.assertEqual(self.gw.json("POST", "/v1/share", json.dumps({"id": other}).encode(), JSON)[0], 200)

    def test_with_source_warns_when_the_handles_have_expired(self):
        sid = self.share(self.report("Alpha"))
        con = sqlite3.connect(self.gw.app.cfg.db)
        try:
            con.execute("DELETE FROM handles")                                 # what the 24 h handle expiry does
            con.commit()
        finally:
            con.close()
        out = self.run_tool("--share", sid, "--with-source")
        body = json.loads(out.stdout)
        self.assertEqual((out.returncode, body["source"]["source_unknown"], body["source"]["cache_rows"]), (0, 1, 0))
        self.assertIn("source_unknown", out.stderr)
        self.assertEqual(self.rows("cache", "kind='report'"), 1)               # the row is still there and the operator is told so

    def test_with_source_also_empties_the_comparison_cache(self):
        a, b = self.report("Alpha"), self.report("Beta")
        sid = self.share(a)
        s, _h, c = self.gw.json("POST", "/v1/compare", json.dumps({"a": a, "b": b}).encode(), JSON)
        self.assertEqual(s, 200, c)
        self.assertEqual(self.rows("cache", "kind='comparison'"), 1)
        self.assertEqual(json.loads(self.run_tool("--share", sid, "--with-source").stdout)["source"]["comparison_rows"], 1)
        self.assertEqual(self.rows("cache", "kind='comparison'"), 0)

    def test_handle_takedown_and_not_found_exit_codes(self):
        h = self.report("Alpha")
        out = self.run_tool("--handle", h)
        self.assertEqual((out.returncode, json.loads(out.stdout)["handles"]), (0, {h: True}))
        self.assertEqual(self.rows("handles") + self.rows("cache"), 0)
        self.assertEqual(self.run_tool("--handle", h).returncode, 1)
        self.assertEqual(self.run_tool("--share", "aaaaaaaaaaaa").returncode, 1)

    def test_with_source_needs_a_share_and_ids_are_validated(self):
        for args in (("--with-source",), ("--share", "x"), ("--share", "https://example.invalid/r/abcdefghijkl"), ("--handle", "short"),
                     ("--pause", "normal"), ("--pause",), ("--share", "../../etc/passwd")):
            out = self.run_tool(*args)
            self.assertEqual(out.returncode, 2, args)
            self.assertIn("Fix:", out.stderr)

    def test_pause_alone_sets_the_flag_and_the_gateway_refuses_new_work(self):
        out = self.run_tool("--pause", "read_only")
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, {"pause": "read_only"}))
        self.assertTrue((self.gw.flags_dir / "read_only").exists())
        self.gw.app.flags.refresh()
        self.assertEqual(self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)[2]["error"]["code"], "read_only")

    def test_pause_then_purge_in_one_call_and_kill_is_accepted(self):
        sid = self.share(self.report("Alpha"))
        out = self.run_tool("--pause", "kill", "--share", sid)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["pause"], "kill")
        self.assertTrue((self.gw.flags_dir / "kill").exists())
        self.assertEqual(self.rows("results"), 0)

    def test_unwritable_flag_directory_is_exit_73(self):
        self.env["HEARTHGAUGE_FLAGS_DIR"] = "/proc/hearthgauge-no-such/flags"
        out = self.run_tool("--pause", "kill")
        self.assertEqual(out.returncode, 73)
        self.assertIn("Fix:", out.stderr)

    def test_audit_line_is_one_json_line_without_personal_data(self):
        name = "AuditMarkerCharacter"
        h = self.report(name)
        sid = self.share(h)
        out = self.run_tool("--share", sid, "--handle", h, "--pause", "read_only", "--with-source")
        audit = [json.loads(l) for l in out.stderr.splitlines() if l.startswith("{")]
        self.assertEqual([a["action"] for a in audit], ["pause", "takedown"])
        t = audit[1]
        self.assertEqual((t["event"], t["with_source"]), ("takedown_audit", True))
        self.assertEqual(t["shares"], [__import__("hashlib").sha256(sid.encode()).hexdigest()[:12]])
        self.assertTrue(set(t) <= {"ts", "event", "action", "shares", "handles", "with_source", "removed", "not_found", "source"})
        everything = out.stderr + out.stdout
        for needle in (name, "Human", "127.0.0.1", "CF-Connecting"):
            self.assertNotIn(needle, everything)
        for raw in (sid, h):                                  # hashed ids are hex and may look like anything: check the raw ids
            self.assertNotIn(raw, out.stderr, "no raw id in the audit line")

    def test_daily_purge_still_works_without_arguments(self):
        out = self.run_tool()
        self.assertEqual((out.returncode, set(json.loads(out.stdout))), (0, {"cache", "handles", "links", "shares", "tombstones"}))
        self.assertEqual(out.stderr, "")


if __name__ == "__main__":
    unittest.main()
