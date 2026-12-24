"""Share filter (03-api.md review round 2): pure unit tests, plus the REAL engine: a shared report served by GET /v1/results has none of the
Labs blocks, and a compare of two shares equals ``service.compare`` on the stored copies (normal tier, one real worker process)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from gateway import share_filter as sf
from tests.api.helpers import Gateway, WorkerProc, canonical, fixture_bytes, release_tree

OCT = {"Content-Type": "application/octet-stream"}
JSON = {"Content-Type": "application/json"}
SAMPLE = {"kind": "report", "skull_held": {"solo_current": {"v": 1}, "group": {"v": 2}}, "rating_matrix": {}, "not_rated": [], "warnings": [],
          "detail": {"scenario": "s", "sources": [{"name": "x"}], "unmodelled": [], "ehp": {}}, "unknown_new_key": 1,
          "leveling": {"status": "not_requested"}, "scenarios": {"P0": {"a": [1, 2]}}}


class Unit(unittest.TestCase):
    def test_strip_for_store_is_pure_and_exact(self):
        before = json.dumps(SAMPLE, sort_keys=True)
        out = sf.strip_for_store(SAMPLE)
        self.assertEqual(json.dumps(SAMPLE, sort_keys=True), before)
        self.assertEqual(sorted(out), ["detail", "kind", "leveling", "scenarios", "skull_held", "unknown_new_key"])
        self.assertEqual(out["skull_held"], {"solo_current": {"v": 1}})
        self.assertEqual(sorted(out["detail"]), ["ehp", "scenario", "sources"])

    def test_strip_tolerates_missing_blocks(self):
        self.assertEqual(sf.strip_for_store({"kind": "report"}), {"kind": "report"})
        self.assertEqual(sf.strip_for_store({"skull_held": None, "detail": []}), {"skull_held": None, "detail": []})

    def test_public_view_is_an_allow_list(self):
        out = sf.public_view(SAMPLE)
        self.assertNotIn("unknown_new_key", out)
        self.assertNotIn("sources", out["detail"])
        self.assertEqual(out["skull_held"], {"solo_current": {"v": 1}})
        self.assertEqual(out["scenarios"], SAMPLE["scenarios"])
        self.assertIsNot(out["scenarios"], SAMPLE["scenarios"])

    def test_allowlist_applies_to_each_item_of_a_list(self):
        self.assertEqual(sf.apply_allowlist({"l": [{"a": 1, "b": 2}, {"a": 3}]}, {"l": {"a": True}}), {"l": [{"a": 1}, {"a": 3}]})

    def test_broken_allowlist_file_falls_back_to_default(self):
        import tempfile, os
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "service"))
        f = os.path.join(d, "service", "report.share-allowlist.json")
        Path(f).write_text("{nope")
        self.assertIs(sf.load_allowlist(d), sf.DEFAULT_ALLOWLIST)
        Path(f).write_text("{}")
        self.assertIs(sf.load_allowlist(d), sf.DEFAULT_ALLOWLIST)          # an empty list would serve nothing: never accepted

    def test_missing_allowlist_falls_back_loudly(self):
        import tempfile
        logs = []
        self.assertIs(sf.load_allowlist(tempfile.mkdtemp(), log=lambda **kw: logs.append(kw)), sf.DEFAULT_ALLOWLIST)
        self.assertEqual([(l["event"], l["reason"], l["level"]) for l in logs], [("share_allowlist_fallback", "missing", "error")])
        self.assertIn("Fix:", logs[0]["message"])

    def test_present_allowlist_is_loaded_without_a_log_line(self):
        import tempfile, os
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "service"))
        Path(d, "service", "report.share-allowlist.json").write_text('{"kind": true, "rules": true}')
        logs = []
        self.assertEqual(sf.load_allowlist(d, log=lambda **kw: logs.append(kw)), {"kind": True, "rules": True})
        self.assertEqual(logs, [])

    def test_repo_allowlist_is_what_a_release_serves_for_schema_13(self):
        data = json.loads((Path(__file__).resolve().parents[2] / "service" / "report.share-allowlist.json").read_text())
        out = sf.public_view({"kind": "report", "rules": {"a": 1}, "freshness": {"state": "fresh"}, "rating_matrix": {}, "warnings": []}, data)
        self.assertEqual(sorted(out), ["freshness", "kind", "rules"])

    def test_builtin_fallback_matches_generated_file(self):
        data = json.loads((Path(__file__).resolve().parents[2] / "service" / "report.share-allowlist.json").read_text())
        self.assertEqual(sf.DEFAULT_ALLOWLIST, data)

    def test_default_allowlist_names_no_labs_block(self):
        flat = json.dumps(sf.DEFAULT_ALLOWLIST)
        for k in ("rating_matrix", "not_rated", "warnings", "unmodelled", "sources", "group"):
            self.assertNotIn(f'"{k}"', flat)


class RealEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = release_tree()
        cls.gw = Gateway(release_dir=cls.root)
        cls.w = WorkerProc(cls.root, spool=cls.gw.app.spool)
        if not cls.w.wait_ready():
            raise RuntimeError(cls.w.log_text())

    @classmethod
    def tearDownClass(cls):
        cls.w.close()
        cls.gw.close()

    def make_share(self, name):
        s, _h, b = self.gw.json("POST", "/v1/report", fixture_bytes(name), OCT)
        self.assertEqual(s, 200, b)
        s, _h, sh = self.gw.json("POST", "/v1/share", json.dumps({"id": b["id"]}).encode(), JSON)
        self.assertEqual(s, 200, sh)
        return b, sh["share_id"]

    def test_served_share_has_no_labs_block_and_compare_of_two_shares_equals_service_compare(self):
        rep_a, sa = self.make_share("synthetic-melee.DDOBuild")
        rep_b, sb = self.make_share("synthetic-melee.DDOBuild")
        # an unlike pair would be "not comparable"; use two different builds with the same engine when the fixtures allow it
        rep_c, sc = self.make_share("synthetic-caster.DDOBuild")
        served = self.gw.json("GET", "/v1/results/" + sa)[2]["report"]
        raw = json.dumps(served)
        self.assertNotIn("rating_matrix", served)
        self.assertNotIn("not_rated", served)
        self.assertNotIn("warnings", served)
        self.assertNotIn("sources", served["detail"])
        self.assertNotIn("unmodelled", served["detail"])
        self.assertNotIn("group", served["skull_held"])
        self.assertEqual(served["build"], rep_a["report"]["build"])
        stored = {}
        for sid in (sa, sb, sc):
            row = self.gw.app.store.conn().execute("SELECT report_json FROM results WHERE share_id=?", (sid,)).fetchone()
            stored[sid] = json.loads(row[0])
            self.assertIn("sources", stored[sid]["detail"])
        for x, y in ((sa, sb), (sa, sc)):
            s, _h, out = self.gw.json("POST", "/v1/compare", json.dumps({"a": x, "b": y}).encode(), JSON)
            self.assertEqual(s, 200, out)
            expected = self.engine_compare(stored[x], stored[y])
            self.assertEqual(canonical(out["comparison"]), canonical(expected), (x, y))
            self.assertEqual(out["versions"]["engine_version"], expected["engine_version"])

    def engine_compare(self, a, b):
        code = "import sys, json; sys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True\nfrom service import compare\nd = json.load(sys.stdin)\nprint(json.dumps(compare(d['a'], d['b'])))"
        out = subprocess.run([sys.executable, "-I", "-c", code, str(self.root)], input=json.dumps({"a": a, "b": b}), capture_output=True, text=True,
                             cwd=str(self.root), check=True)
        return json.loads(out.stdout)

    def test_compare_of_two_handles_equals_service_compare_on_the_handles_reports(self):
        a, _sa = self.make_share("synthetic-melee.DDOBuild")
        b, _sb = self.make_share("synthetic-caster.DDOBuild")
        s, _h, out = self.gw.json("POST", "/v1/compare", json.dumps({"a": a["id"], "b": b["id"]}).encode(), JSON)
        self.assertEqual(s, 200, out)
        self.assertEqual(canonical(out["comparison"]), canonical(self.engine_compare(a["report"], b["report"])))


if __name__ == "__main__":
    unittest.main()
