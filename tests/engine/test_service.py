"""Contract tests of the service facade (app milestone M1, option A).

Run: python3 tools/run_tests.py --modules test_service
They check behaviour on real fixtures: schema conformity, evidence on every number, hostile input rejection, determinism,
engine labelling, tank/heal not scored, comparison direction/rank, static HTML, CLI, latency (M1 done criterion).
"""
from __future__ import annotations

import copy
import datetime
import hashlib
import inspect
import io
import json
import re
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from pathlib import Path

from ddoengine import damage, score
from service import ServiceError, compare, load_build, load_schema, report, validate
from service import __main__ as cli
from service import html as html_mod
from service import importer
from service.report import skull_evidence

ROOT = Path(__file__).resolve().parent.parent.parent
FIX = ROOT / "tests" / "engine" / "fixtures" / "synthetic"      # REPO-20: the public suite runs on synthetic fixtures only
CASTER = FIX / "synthetic-caster.DDOBuild"          # caster (Sorcerer)
MELEE = FIX / "synthetic-handwraps.DDOBuild"        # handwraps monk
BARE_INT_KEYS = {"rank", "delta_rank", "rank_a", "rank_b", "level", "levels", "masked_levels", "limiting_level",
                 "unsourced_count"}       # unsourced_count: a count of ledger entries, not a model figure


def bare_numbers(x, path="$", in_number=False, out=None):
    """Paths of numbers that are not inside a Number object, a rank field or the ``build`` block."""
    out = [] if out is None else out
    if isinstance(x, dict):
        is_num = "value" in x and "evidence" in x and x["value"] is not None
        for k, v in x.items():
            if path == "$" and k in ("build", "rules"):          # rules: counts and requirement values of the legality checker, not model figures
                continue
            if k.endswith("_params"):                           # message parameters (schema 1.3), not figures
                continue
            bare_numbers(v, f"{path}.{k}", is_num and k in ("value", "lo", "hi"), out)
            if k in BARE_INT_KEYS:
                pass
    elif isinstance(x, list):
        for i, v in enumerate(x):
            bare_numbers(v, f"{path}[{i}]", False, out)
    elif isinstance(x, (int, float)) and not isinstance(x, bool):
        if not in_number and re.sub(r"\[\d+\]$", "", path).rsplit(".", 1)[-1] not in BARE_INT_KEYS:
            out.append(path)
    return out


def numbers(x, out=None):
    out = [] if out is None else out
    if isinstance(x, dict):
        if "value" in x and "evidence" in x and x["value"] is not None:     # a not-rated entry (value null) is not a figure
            out.append(x)
        for v in x.values():
            numbers(v, out)
    elif isinstance(x, list):
        for v in x:
            numbers(v, out)
    return out


_REPORTS: dict = {}
_REPORT_SIG = inspect.signature(report)
REPORT_STATS = {"hits": 0, "misses": 0}


def cached_report(build_bytes: bytes, *args, **kw) -> dict:
    """``report(build_bytes, ...)`` computed once per distinct request in this process, a deep copy per caller (engine loop 26, 2026-12-12).

    The key is every input of ``report``: the build bytes, every argument with its default applied (so the CLI's explicit defaults and a bare call are one
    request) and today's date. Bytes only: a loaded build object is not hashed. Errors are never cached."""
    bound = _REPORT_SIG.bind(build_bytes, *args, **kw)
    bound.apply_defaults()
    key = (hashlib.sha256(build_bytes).hexdigest(), tuple(sorted((k, repr(v)) for k, v in list(bound.arguments.items())[1:])), datetime.date.today())
    if key in _REPORTS:
        REPORT_STATS["hits"] += 1
    else:
        REPORT_STATS["misses"] += 1
        _REPORTS[key] = report(build_bytes, *args, **kw)
    return copy.deepcopy(_REPORTS[key])


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.caster_bytes = CASTER.read_bytes()
        cls.caster = load_build(cls.caster_bytes)
        cls.rep = cached_report(cls.caster_bytes)            # also warms the engine caches (computed once for the nine classes, a copy per class)
        cls.rep_schema = load_schema("report")
        cls.cmp_schema = load_schema("compare")


class TestSchemaValidator(unittest.TestCase):
    def test_detects_violations(self):
        s = {"type": "object", "required": ["a"], "additionalProperties": False,
             "properties": {"a": {"type": "integer", "minimum": 1}, "b": {"enum": ["x"]}}}
        self.assertEqual(validate({"a": 2, "b": "x"}, s), [])
        self.assertTrue(validate({}, s))                       # missing required
        self.assertTrue(validate({"a": True}, s))              # bool is not an integer
        self.assertTrue(validate({"a": 0}, s))                 # below minimum
        self.assertTrue(validate({"a": 1, "c": 1}, s))         # extra key
        self.assertTrue(validate({"a": 1, "b": "y"}, s))       # enum

    def test_ref_and_const(self):
        s = {"$defs": {"n": {"type": "number"}}, "type": "object", "properties": {"x": {"$ref": "#/$defs/n"}, "k": {"const": False}}}
        self.assertEqual(validate({"x": 1.5, "k": False}, s), [])
        self.assertTrue(validate({"x": "1"}, s))
        self.assertTrue(validate({"k": True}, s))


class TestReportContract(Base):
    def test_headline_confidence_does_not_depend_on_requested_scenario(self):
        """Engine loop 97: the P_played ledger behind the headline flag carries the P_played sheet stances (the scenario's declared list is empty there)."""
        shares = {}
        for sc in ("P_reaper", "P_played"):
            b = load_build(MELEE.read_bytes())
            b.stances = ["Rage"]
            rep = report(b, scenario=sc)
            shares[sc] = (rep["detail"]["headline_confidence"]["ledger_share"]["value"], rep["confidence"]["upper_unsourced_share"]["value"],
                          rep["confidence"]["headline_level"])
        self.assertEqual(shares["P_reaper"], shares["P_played"])

    def test_compare_keeps_duplicate_named_sources(self):
        """Engine loop 97: two source rows of one name are two rows in the comparison (keyed by name and occurrence), the plain name is printed."""
        a = copy.deepcopy(self.rep)
        rows = a["detail"]["sources"]
        twin = copy.deepcopy(rows[0])
        twin["rank"] = len(rows) + 1
        twin["value"]["value"] = rows[0]["value"]["value"] + 7.0
        rows.append(twin)
        b = copy.deepcopy(a)
        b["detail"]["sources"][0]["value"]["value"] += 5.0          # the first of the two same-named rows changes
        c = compare(a, b)
        mine = [s for s in c["sources"] if s["name"] == rows[0]["name"]]
        self.assertEqual(len(c["sources"]), len(rows))
        self.assertEqual(len(mine), 2)
        self.assertEqual(sum(s["direction"] != "equal" for s in mine), 1)
        self.assertEqual(c["only_in_a"], [])
        self.assertEqual(validate(c, self.cmp_schema), [])

    def test_schema_and_version(self):
        self.assertEqual(validate(self.rep, self.rep_schema), [])
        self.assertIn(self.rep["schema_version"], self.rep_schema["properties"]["schema_version"]["enum"])

    def test_every_number_has_evidence_and_is_not_absolute(self):
        nums = numbers(self.rep)
        self.assertGreater(len(nums), 10)
        for n in nums:
            self.assertIn(n["evidence"], "EMCD")
            self.assertIs(n["absolute_reliable"], False)
        self.assertEqual(bare_numbers(self.rep), [])

    def test_no_percentile_no_percentage_no_spearman(self):
        def keys(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    yield k
                    yield from keys(v)
            elif isinstance(x, list):
                for v in x:
                    yield from keys(v)
        for k in keys(self.rep):
            for banned in ("percentile", "spearman", "p10", "p90", "pct", "percent"):
                self.assertNotIn(banned, k.lower())
        self.assertNotIn("%", json.dumps(self.rep["notices"]) + json.dumps(self.rep["not_scored"]))
        for n in numbers(self.rep):
            self.assertNotIn("%", n["unit"])

    def test_same_request_same_output(self):
        again = report(self.caster_bytes)
        self.assertEqual(json.dumps(again, sort_keys=True), json.dumps(self.rep, sort_keys=True))

    def test_data_version_is_the_file(self):
        v = json.loads((ROOT / "data" / "DATA-VERSION.json").read_text(encoding="utf-8"))
        self.assertEqual(self.rep["data_version"]["ddobuilder_sha"], v["ddobuilder_sha"])
        self.assertEqual(self.rep["data_version"]["game_update"], v["game_update"])
        self.assertEqual(self.rep["engine_version"], score.engine_version())

    def test_sources_ranked_and_group_skull_hidden_d(self):
        vals = [s["value"]["value"] for s in self.rep["detail"]["sources"]]
        self.assertEqual(vals, sorted(vals, reverse=True))
        self.assertEqual([s["rank"] for s in self.rep["detail"]["sources"]], list(range(1, len(vals) + 1)))
        g = self.rep["skull_held"]["group"]
        self.assertTrue(g["hidden_by_default"])
        self.assertEqual(g["evidence"], "D")
        self.assertEqual(set(self.rep["scenarios"]), {"P_played", "P0", "P_reaper", "P_boss"})        # P_played: the as-played headline (schema 1.4)

    def test_melee_report_is_valid_too(self):
        r = cached_report(MELEE.read_bytes())
        self.assertEqual(validate(r, self.rep_schema), [])
        self.assertEqual(bare_numbers(r), [])

    def test_no_absolute_per_cast_damage_and_unmodelled_rows_are_d(self):
        import re
        for s in self.rep["detail"]["sources"]:
            self.assertIsNone(re.search(r"\d/cast", s["note"]), s["note"])
        rows = [s for s in self.rep["detail"]["sources"] if s["name"] == "Actives"]
        self.assertTrue(rows)
        self.assertTrue(all(r["value"]["evidence"] == "D" for r in rows))

    def test_skull_tolerance_only_at_level_c(self):
        for label, rep in (("caster", self.rep), ("melee", cached_report(MELEE.read_bytes()))):
            for sk in [s["skull_solo_current"] for s in rep["scenarios"].values()] + [rep["skull_held"]["solo_current"]]:
                self.assertEqual("± 3" in sk.get("note", ""), sk["evidence"] == "C", (label, sk))
        c = compare(self.rep, self.rep)
        self.assertEqual(c["skull_solo_current"]["evidence"], "D")
        self.assertFalse(c["skull_solo_current"]["within_tolerance"])
        m = cached_report(MELEE.read_bytes())
        self.assertTrue(compare(m, m)["skull_solo_current"]["within_tolerance"])

    def test_detail_scenario_outside_the_three(self):
        from ddoengine import scenario
        other = next(n for n in scenario.names() if n not in ("P0", "P_reaper", "P_boss"))
        r = report(self.caster, scenario=other)
        self.assertEqual(validate(r, self.rep_schema), [])
        self.assertEqual(r["detail"]["scenario"], other)
        self.assertIn(other, r["scenarios"])


def walk(x, path="$"):
    """Yield (path, node) for every dict in a JSON tree."""
    if isinstance(x, dict):
        yield path, x
        for k, v in x.items():
            yield from walk(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from walk(v, f"{path}[{i}]")


class TestM2RoleTruth(Base):
    """Milestone M2: skull evidence by role AND context, explicit not-rated entries, rating matrix, leveling masks."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.melee_rep = cached_report(MELEE.read_bytes())

    @classmethod
    def caster_leveling_report(cls):
        """``report(caster, leveling=True)`` computed once for the class (57 s cold, 8 s warm: two tests read it); a copy per caller, so no test sees another's edits."""
        if not hasattr(cls, "_caster_lv"):
            cls._caster_lv = report(cls.caster, leveling=True)
        return copy.deepcopy(cls._caster_lv)

    # ---- skull_held
    def test_skull_evidence_by_role_and_context(self):
        for role in ("melee", "ranged", "caster", "tank", "heal"):
            for ctx in ("solo_current", "solo_old", "group"):
                self.assertEqual(skull_evidence(role, ctx), "C" if (role, ctx) == ("melee", "solo_current") else "D", (role, ctx))

    def test_melee_solo_is_c_with_tolerance_and_group_is_d_not_validated(self):
        sk = self.melee_rep["skull_held"]
        self.assertEqual(self.melee_rep["role"]["value"], "melee")
        self.assertEqual(sk["solo_current"]["evidence"], "C")
        self.assertIn("± 3", sk["solo_current"]["note"])
        self.assertEqual(sk["group"]["evidence"], "D")           # score.py would say C for a melee build: the service must not
        self.assertIs(sk["group"]["validated"], False)
        self.assertNotIn("± 3", sk["group"]["note"])

    def test_no_group_skull_carries_c_anywhere(self):
        for rep in (self.rep, self.melee_rep, cached_report(MELEE.read_bytes(), show_group=True)):
            for path, node in walk(rep):
                if "group" in path.lower() and node.get("evidence") is not None:
                    self.assertEqual(node["evidence"], "D", path)
        self.assertEqual(score.score_scenario(load_build(MELEE.read_bytes()), "P_reaper")["skull_held"]["level"], "C",
                         "premise of the rule: the engine labels the melee group skull C by role alone")

    def test_non_melee_solo_skull_is_d_without_tolerance(self):
        sk = self.rep["skull_held"]["solo_current"]
        self.assertEqual(self.rep["role"]["value"], "caster")
        self.assertEqual(sk["evidence"], "D")
        self.assertNotIn("± 3", sk["note"])

    def test_group_hidden_by_default_and_flag_shows_it(self):
        self.assertTrue(self.rep["skull_held"]["group"]["hidden_by_default"])
        shown = report(self.caster, show_group=True)
        self.assertFalse(shown["skull_held"]["group"]["hidden_by_default"])
        self.assertEqual(shown["skull_held"]["group"]["evidence"], "D")
        self.assertEqual(validate(shown, self.rep_schema), [])
        hidden_page = html_mod.render_report(self.rep)
        shown_page = html_mod.render_report(shown)
        self.assertIn("hidden by default", hidden_page)
        self.assertNotIn("hidden by default", shown_page.split("<h2>How to read this</h2>")[0].split("<h2>Rating matrix")[0])
        self.assertIn("Group context, held skull", shown_page)

    # ---- not rated
    def test_not_rated_entries_are_null_with_reason_and_no_verdict(self):
        for rep in (self.rep, self.melee_rep, report(self.caster, role="tank"), report(self.caster, role="heal")):
            keys = {"heal_rating", "tank_rating", "reaper_leveling", "solo_group_leveling"}
            if rep["role"]["value"] in ("melee", "caster", "ranged"):
                keys.discard("reaper_leveling")             # partial D cell instead (solo Reaper leveling reach)
            self.assertEqual({e["key"] for e in rep["not_rated"]}, keys)
            for e in rep["not_rated"]:
                self.assertIsNone(e["value"])
                self.assertIsNone(e["evidence"])
                self.assertEqual(e["status"], "not_rated")
                self.assertGreater(len(e["reason"]), 20)
                self.assertFalse({"verdict", "viable", "score", "lo", "hi"} & set(e), e)

    def test_uncalibrated_field_never_carries_a_verdict(self):
        """Anything with value null must have no evidence letter, no verdict, a reason; anything not_rated likewise."""
        for rep in (self.rep, self.melee_rep, report(self.caster, role="tank"), report(self.caster, role="heal")):
            for path, node in walk(rep):
                if node.get("status") == "not_rated" or ("value" in node and node["value"] is None):
                    self.assertIsNone(node.get("value"), path)
                    self.assertIsNone(node.get("evidence"), path)
                    self.assertNotIn("verdict", node, path)
                    self.assertTrue(node.get("reason"), path)

    def test_tank_and_heal_skulls_are_not_rated(self):
        for role in ("tank", "heal"):
            r = report(self.caster, role=role)
            for ctx in ("solo_current", "group"):
                n = r["skull_held"][ctx]
                self.assertIsNone(n["value"])
                self.assertIsNone(n["evidence"])
                self.assertTrue(n["reason"].startswith("Not rated"))
            self.assertEqual(r["leveling"]["status"], "not_rated")
            self.assertIsNone(r["leveling"]["G"])
            self.assertEqual(validate(r, self.rep_schema), [])

    # ---- leveling
    def test_leveling_not_requested_by_default(self):
        lv = self.rep["leveling"]
        self.assertEqual(lv["status"], "not_requested")
        self.assertIsNone(lv["G"])
        self.assertTrue(lv["reason"])

    def test_leveling_g_not_shown_for_ranged(self):
        r = report(self.caster, engine="bow", role="ranged", leveling=True)
        self.assertEqual(r["role"]["value"], "ranged")
        self.assertEqual(r["leveling"]["status"], "not_rated")
        self.assertIsNone(r["leveling"]["G"])
        self.assertEqual(r["leveling"]["levels"], [])
        self.assertEqual(validate(r, self.rep_schema), [])

    def test_caster_leveling_report_is_shared_by_copy_only(self):
        a, b = self.caster_leveling_report(), self.caster_leveling_report()
        self.assertIsNot(a, b)
        self.assertIsNot(a["leveling"], b["leveling"])
        self.assertEqual(a, b)
        a["leveling"]["status"] = "mutated"
        self.assertEqual(self.caster_leveling_report()["leveling"]["status"], "computed")

    def test_leveling_for_caster_masks_k3_levels_10_and_11(self):
        r = self.caster_leveling_report()
        lv = r["leveling"]
        self.assertEqual(lv["status"], "computed")
        self.assertEqual(lv["G"]["evidence"], "D")
        self.assertNotIn("%", lv["G"]["unit"])
        self.assertEqual(validate(r, self.rep_schema), [])
        by = {x["level"]: x for x in lv["levels"]}
        for L in (10, 11):
            if L in by:
                self.assertTrue(by[L]["masked"])
                self.assertIsNone(by[L]["S_final"])
                self.assertIsNone(by[L]["driver"])
                self.assertIn("unexplained dip at levels 10-11", by[L]["reason"])   # public wording of the K3 mask (catalogue leveling.k3_mask)
        shown = [x for x in lv["levels"] if not x["masked"]]
        self.assertTrue(shown)
        for x in shown:
            self.assertEqual(x["S_final"]["evidence"], "D")
        for z in lv["dead_zones"]:
            if any(z["levels"][0] <= m <= z["levels"][1] for m in (10, 11)):
                self.assertTrue(z["masked"])
                self.assertIsNone(z["driver"])
        self.assertEqual(bare_numbers(r), [])

    def test_leveling_g_of_a_melee_build_is_d(self):
        r = cached_report(MELEE.read_bytes(), leveling=True)
        self.assertEqual(r["role"]["value"], "melee")
        self.assertEqual(r["leveling"]["G"]["evidence"], "D")      # leveling is never C, even for melee

    # ---- matrix
    def test_matrix_shape_and_rules(self):
        m = self.rep["rating_matrix"]
        self.assertEqual(set(m["rows"]), {"melee", "ranged", "caster", "tank", "heal"})
        self.assertEqual(m["role"], "caster")
        for role, cells in m["rows"].items():
            self.assertEqual(list(cells), m["columns"])
            for col, c in cells.items():
                self.assertIn(c["status"], ("exists", "partial", "not_rated"))
                if c["status"] == "not_rated":
                    self.assertIsNone(c["evidence"], (role, col))
                else:
                    self.assertIn(c["evidence"], list("EMCD"))
                self.assertTrue(c["reason"])
                if c["evidence"] == "C":
                    self.assertEqual((role, col), ("melee", "endgame_reaper_solo"))
                if "group" in col and c["status"] != "not_rated":
                    self.assertEqual(c["evidence"], "D", (role, col))
                if col == "leveling_group":
                    self.assertEqual(c["status"], "not_rated", (role, col))
                if col == "leveling_reaper":
                    if role in ("melee", "caster", "ranged"):
                        self.assertEqual((c["status"], c["evidence"]), ("partial", "D"), (role, col))
                        self.assertIn("not fitted to any player report", c["reason"])
                    else:
                        self.assertEqual(c["status"], "not_rated", (role, col))
        for role in ("tank", "heal"):
            self.assertTrue(all(c["status"] == "not_rated" for c in m["rows"][role].values()), role)
        self.assertEqual(self.rep["schema_version"], "1.4")

    def test_matrix_agrees_with_what_the_report_shows(self):
        """The matrix is not decoration: its melee/caster cells match the evidence actually carried by the report."""
        cells = self.melee_rep["rating_matrix"]["rows"]["melee"]
        self.assertEqual(cells["endgame_reaper_solo"]["evidence"], self.melee_rep["skull_held"]["solo_current"]["evidence"])
        self.assertEqual(cells["endgame_reaper_group"]["evidence"], self.melee_rep["skull_held"]["group"]["evidence"])
        cc = self.rep["rating_matrix"]["rows"]["caster"]
        self.assertEqual(cc["endgame_reaper_solo"]["evidence"], self.rep["skull_held"]["solo_current"]["evidence"])

    def test_html_renders_matrix_not_rated_and_leveling(self):
        page = html_mod.render_report(self.rep)
        for needle in ("Rating matrix", "Not rated", "Healer rating", "Tank rating", "Solo versus group leveling",
                       'class="cur"', "Not computed.", "Reaper leveling, solo", "partial", "leveling-reaper"):
            self.assertIn(needle, page)
        self.assertNotIn("Leveling in Reaper", page)         # caster: the not-rated entry is replaced by the partial D cell
        lv_page = html_mod.render_report(self.caster_leveling_report())
        self.assertIn("By level", lv_page)
        self.assertIn("unexplained dip at levels 10-11", lv_page)
        tank_page = html_mod.render_report(report(self.caster, role="tank"))
        self.assertIn("Leveling in Reaper", tank_page)         # tank and heal keep the not-rated entry
        self.assertIn("Rating matrix", tank_page)
        self.assertIn("Healer rating", tank_page)

    def test_cli_leveling_flag_and_group_flag(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "r.html"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["report", str(CASTER), "--show-group", "--html", str(out)])
            self.assertEqual(rc, 0)
            self.assertIn("Group context, held skull", out.read_text(encoding="utf-8"))


class TestReaperLevelingService(Base):
    """Solo Reaper leveling in the service: reach_reaper per level band, evidence D, non calibre, validated false (src#maint-app-reaper-leveling-spec)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mrep = cached_report(MELEE.read_bytes(), leveling_reaper=True, reaper_points="some", reaper_skull_scores=True)
        cls.mrep_day = datetime.date.today()                 # the cache key carries the date: a run that crosses midnight recomputes

    def test_block_is_valid_d_and_uncalibrated(self):
        self.assertEqual(validate(self.mrep, self.rep_schema), [])
        lr = self.mrep["leveling_reaper"]
        self.assertEqual((lr["status"], lr["evidence"], lr["points_profile"]), ("computed", "D", "some"))
        self.assertIs(lr["uncalibrated"], True)
        self.assertIs(lr["validated"], False)
        self.assertEqual((lr["context"], lr["group"], lr["hirelings"]), ("solo", "not_rated", "none"))
        self.assertNotIn("verdict", lr)
        self.assertIn("reaper_uncalibrated", lr["flags"])
        self.assertTrue(any("not fitted" in n for n in lr["notes"]))
        self.assertEqual(self.mrep["request"]["leveling_reaper"], True)

    def test_bands_cover_the_level_bands_with_a_d_skull_number(self):
        from ddoengine.leveling_par import BANDS
        lr = self.mrep["leveling_reaper"]
        self.assertEqual([tuple(b["levels"]) for b in lr["bands"]], list(BANDS))
        for b in lr["bands"]:
            self.assertIs(b["validated"], False)
            self.assertEqual(b["reach"]["evidence"], "D")
            self.assertIn(b["reach"]["value"], range(-1, 11))                 # -1 = not even Elite, 0 = not even R1
            lo, mid, hi = b["reach_lo"]["value"], b["reach"]["value"], b["reach_hi"]["value"]
            self.assertLessEqual(lo, mid)
            self.assertLessEqual(mid, hi)
            for k in ("reach_lo", "reach_hi"):
                self.assertEqual(b[k]["evidence"], "D")
            from ddoengine import reaper_leveling as _rl
            self.assertEqual(b["label"], _rl.reach_interval_label(lo, hi))
            self.assertEqual(b["reach"]["value"], min(x["reach"]["value"] for x in b["by_level"]))
            self.assertEqual(lo, min(x["reach_lo"]["value"] for x in b["by_level"]))
            self.assertEqual(hi, min(x["reach_hi"]["value"] for x in b["by_level"]))
            self.assertTrue(b["levels"][0] <= b["limiting_level"] <= b["levels"][1])
        self.assertEqual(bare_numbers(self.mrep), [])

    def test_no_letter_above_d_no_percentage_no_absolute_dps(self):
        for path, node in walk(self.mrep["leveling_reaper"]):
            if "evidence" in node and node["evidence"] is not None:
                self.assertEqual(node["evidence"], "D", path)
        text = json.dumps(self.mrep["leveling_reaper"], ensure_ascii=False)
        self.assertNotIn("%", text)
        self.assertNotIn("percentile", text.lower())
        for n in numbers(self.mrep["leveling_reaper"]):
            self.assertIs(n["absolute_reliable"], False)

    def test_skull_scores_on_request_only(self):
        sc = self.mrep["leveling_reaper"]["skull_scores"]
        self.assertEqual([x["skull"] for x in sc], [f"R{n}" for n in range(1, 11)])
        for x in sc:
            self.assertTrue(x["levels"])
            self.assertEqual({y["S_final"]["evidence"] for y in x["levels"]}, {"D"})
        self.assertIsNone(report(self.caster)["leveling_reaper"]["skull_scores"])

    def test_not_requested_default_and_matrix_cell(self):
        lr = self.rep["leveling_reaper"]
        self.assertEqual((lr["status"], lr["bands"], lr["evidence"]), ("not_requested", [], None))
        cell = self.rep["rating_matrix"]["rows"]["caster"]["leveling_reaper"]
        self.assertEqual((cell["status"], cell["evidence"]), ("partial", "D"))
        self.assertIn("not fitted to any player report", cell["reason"])
        self.assertNotIn("reaper_leveling", {e["key"] for e in self.rep["not_rated"]})

    def test_tank_and_heal_stay_non_note_and_keep_the_not_rated_entry(self):
        for role in ("tank", "heal"):
            r = report(self.caster, role=role, leveling_reaper=True)
            self.assertEqual((r["leveling_reaper"]["status"], r["leveling_reaper"]["bands"], r["leveling_reaper"]["evidence"]),
                             ("not_rated", [], None))
            self.assertIn("reaper_leveling", {e["key"] for e in r["not_rated"]})
            self.assertEqual(r["rating_matrix"]["rows"][role]["leveling_reaper"]["status"], "not_rated")
            self.assertEqual(validate(r, self.rep_schema), [])

    def test_ranged_is_partial_d(self):
        r = report(self.caster, engine="bow", role="ranged", leveling_reaper=True)
        self.assertEqual(r["leveling_reaper"]["status"], "computed")
        self.assertEqual(r["leveling"]["status"], "not_rated")           # the leveling G of a ranged build stays not rated
        self.assertEqual(r["rating_matrix"]["rows"]["ranged"]["leveling_reaper"]["status"], "partial")
        self.assertEqual(validate(r, self.rep_schema), [])

    def test_bad_arguments_are_refused_with_a_fix(self):
        for kw in ({"leveling_reaper": True, "reaper_points": "lots"}, {"reaper_points": "some"}, {"reaper_skull_scores": True}):
            with self.assertRaises(ServiceError) as cm:
                report(self.caster, **kw)
            self.assertEqual(cm.exception.code, "bad_request")
            self.assertIn("Fix:", str(cm.exception))

    def test_html_shows_the_band_table_badge_and_notice(self):
        page = html_mod.render_report(self.mrep)
        block = page.split("<h2>Reaper leveling, solo")[1].split("<h2>")[0]
        for needle in ("Not fitted.", "Level band", "Highest skull", 'ev ev-D', "Group: not rated", "Scores by skull"):
            self.assertIn(needle, block)
        self.assertIn("Reaper leveling, solo", html_mod.render_report(self.rep))

    def test_compare_reaper_direction_only(self):
        c = compare(self.mrep, self.mrep)
        self.assertEqual(validate(c, self.cmp_schema), [])
        lc = c["leveling_reaper"]
        self.assertEqual((lc["status"], lc["evidence"]), ("compared", "D"))
        self.assertTrue(all(b["direction"] == "equal" and b["evidence"] == "D" for b in lc["bands"]))
        lower = copy.deepcopy(self.mrep)
        lower["leveling_reaper"]["bands"][2]["reach"]["value"] -= 1
        lower["leveling_reaper"]["bands"][2]["label"] = "R0"
        d = compare(self.mrep, lower)["leveling_reaper"]["bands"][2]
        self.assertEqual(d["direction"], "a_higher")
        self.assertTrue(all(b["intervals_differ"] is False for b in lc["bands"]))
        wide = copy.deepcopy(self.mrep)                                  # engine loop 142: same point, other interval
        wide["leveling_reaper"]["bands"][1]["reach_hi"]["value"] += 1
        w = compare(self.mrep, wide)["leveling_reaper"]["bands"][1]
        self.assertEqual((w["direction"], w["intervals_differ"]), ("equal", True))
        self.assertEqual(validate(compare(self.mrep, wide), self.cmp_schema), [])
        self.assertIn("Not fitted.", html_mod.render_comparison(compare(self.mrep, lower)))
        other = copy.deepcopy(self.mrep)
        other["leveling_reaper"]["points_profile"] = "max"
        self.assertEqual(compare(self.mrep, other)["leveling_reaper"]["status"], "not_compared")
        self.assertEqual(compare(self.rep, self.rep)["leveling_reaper"]["status"], "not_compared")

    def test_none_profile_allocates_nothing_for_melee_and_some_goes_to_dread(self):
        """Cheap stand-in for the real ``--reaper-points none`` run on the monk (``test_cli_flag`` records the flag with a stub): the profile resolution
        the melee engine reads, ``reaper_leveling.allocate``, gives no points for ``none`` and puts the melee role's points in Dread Adversary."""
        from ddoengine import reaper_leveling
        self.assertEqual(reaper_leveling.allocate("none", 36, "melee"), {})
        some = reaper_leveling.allocate("some", 36, "melee")
        self.assertTrue(some)
        self.assertIn("Dread Adversary", some)
        self.assertNotIn("Dire Thaumaturge", some)

    def test_cli_flag(self):
        # MELEE with every Reaper flag (``--leveling-reaper --reaper-points some --reaper-skull-scores``): the same request as ``cls.mrep``, so ``cli.main`` is
        # served the report computed in setUpClass (a copy) instead of a second 40 s Reaper run. The flag wiring is engine-agnostic and the engine path of
        # ``reaper_points="none"`` stays run for real by ``test_ranged_is_partial_d`` (engine loop 26, 2026-12-12; before: a 40 s real "none" run on MELEE).
        before = dict(REPORT_STATS)
        buf = io.StringIO()
        with mock.patch.object(cli, "report", lambda data, **kw: cached_report(data, **kw)), redirect_stdout(buf):
            rc = cli.main(["report", str(MELEE), "--leveling-reaper", "--reaper-points", "some", "--reaper-skull-scores"])
        self.assertEqual(rc, 0)
        self.assertIn("Reaper solo reach by level band", buf.getvalue())
        if datetime.date.today() == self.mrep_day:            # a shard that crosses midnight misses on purpose (the report is dated); 2026-12-13
            self.assertEqual(REPORT_STATS["misses"], before["misses"], "the CLI request must be the one of setUpClass (a cache hit)")
        # the default points profile reaches the report as "none" (recorded, no engine run)
        seen = {}
        def record(data, **kw):
            seen.update(kw)
            return copy.deepcopy(self.mrep)
        with mock.patch.object(cli, "report", record), redirect_stdout(io.StringIO()):
            rc = cli.main(["report", str(MELEE), "--leveling-reaper"])
        self.assertEqual(rc, 0)
        self.assertEqual((seen["leveling_reaper"], seen["reaper_points"], seen["reaper_skull_scores"]), (True, "none", False))
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = cli.main(["report", str(CASTER), "--reaper-points", "some"])
        self.assertEqual(rc, 2)
        self.assertIn("Fix:", err.getvalue())


class TestEngineAndRole(Base):
    def test_auto_gear_source_reaches_the_report(self):
        """The report reads the run-level gear_source first, so an engine-picked set says 'auto' (kit tests still read == 'kit')."""
        from ddoengine import simparse
        real = simparse.simulate

        def fake(*a, **k):
            r = real(*a, **k)
            r["gear_source"] = "auto"
            return r
        with mock.patch.object(simparse, "simulate", fake):
            r = report(self.caster_bytes)
        self.assertEqual(r["gear_source"], "auto")
        self.assertEqual(r["comparison"]["gear_band"], "own")
        self.assertIsNone(r["comparison"]["kit_engine"])
        self.assertEqual(validate(r, self.rep_schema), [])

    def test_proposed_engine_is_labelled_to_confirm(self):
        self.assertEqual(self.rep["engine"]["status"], "proposed")
        self.assertEqual(self.rep["engine"]["label"], "engine suggested, to be confirmed")
        self.assertNotIn("detected", json.dumps(self.rep, ensure_ascii=False))

    def test_user_engine_is_used_and_detection_is_restored(self):
        before = damage.detect_engine
        proposed = self.rep["engine"]["proposed"]
        other = "caster" if proposed != "caster" else "dc-caster"
        r = report(self.caster, engine=other, role="caster")
        self.assertIs(damage.detect_engine, before)            # patch is undone
        self.assertEqual(r["engine"]["value"], other)
        self.assertEqual(r["engine"]["status"], "chosen")
        self.assertEqual(r["engine"]["proposed"], proposed)
        self.assertEqual(r["role"]["status"], "chosen")
        self.assertEqual(validate(r, self.rep_schema), [])
        # the chosen engine really drives the model: another engine gives another relative index
        self.assertNotEqual(r["scenarios"]["P_reaper"]["dps_rel"]["value"], self.rep["scenarios"]["P_reaper"]["dps_rel"]["value"])

    def test_bad_choices_are_refused_with_a_fix(self):
        for kw in ({"engine": "nope"}, {"role": "wizard"}, {"engine": "dc-caster", "role": "melee"}, {"scenario": "nope"}):
            with self.assertRaises(ServiceError) as cm:
                report(self.caster, **kw)
            self.assertEqual(cm.exception.code, "bad_request")
            self.assertIn("Fix:", str(cm.exception))

    def test_tank_and_heal_are_not_scored_with_reason(self):
        for role in ("tank", "heal"):
            r = report(self.caster, role=role)
            self.assertFalse(r["scored"])
            self.assertTrue(r["not_scored"]["reason"].startswith("Not rated"))
            self.assertEqual(r["scenarios"], {})
            self.assertIsNone(r["detail"])
            self.assertEqual(validate(r, self.rep_schema), [])
            self.assertEqual(numbers(r), [])                   # no figure that could read as a verdict


class TestHostileInput(Base):
    def reject(self, raw):
        with self.assertRaises(ServiceError) as cm:
            report(raw)
        self.assertEqual(cm.exception.code, "input_rejected")
        self.assertIn("Fix:", str(cm.exception))

    def test_dtd_and_entities_even_far_into_the_file(self):
        self.reject(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><DDOBuilderCharacterData/>')
        late = self.caster_bytes.replace(b"<DDOBuilderCharacterData>", b"<DDOBuilderCharacterData><!--" + b"x" * 70000 + b"--><!ENTITY e 'v'>", 1)
        self.assertNotEqual(late, self.caster_bytes)
        self.reject(late)
        lol = b'<?xml version="1.0"?><!DOCTYPE lol [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]><DDOBuilderCharacterData>&b;</DDOBuilderCharacterData>'
        self.reject(lol)

    def test_a_build_without_a_name_is_named_by_race_and_classes_never_by_the_temporary_file(self):
        """Release batch 5: the engine importer names a nameless life "<race> (<file stem>)"; the stem is our private temporary file."""
        raw = MELEE.read_bytes()
        self.assertEqual(load_build(raw).name, "Synthetic Handwraps")                      # a name the player wrote is never touched
        nameless = raw.replace(b"<Name>Synthetic Handwraps</Name>", b"<Name></Name>", 1)
        self.assertNotEqual(nameless, raw)
        named = load_build(nameless)
        self.assertNotIn("svc-", named.name)
        self.assertNotIn("(", named.name)
        self.assertTrue(named.name.startswith(named.race + " "), named.name)
        for cls, n in named.class_levels.items():
            if n:
                self.assertIn(f"{cls} {n}", named.name)
        self.assertEqual(report(nameless)["build"]["name"], named.name)

    def test_size_cap_is_below_the_engine_cap(self):
        from ddoengine import ddobuild_import
        self.assertLess(importer.MAX_BYTES, ddobuild_import.MAX_BYTES)
        self.assertGreater(importer.MAX_BYTES, 2_400_000)      # the largest real file is 2.3 MB
        self.reject(b"<a>" + b" " * importer.MAX_BYTES + b"</a>")

    def test_a_file_that_holds_more_than_any_real_file_is_refused_before_any_calculation(self):
        """A 2 MB file of 20,000 feats cost about 36 s of worker time: what a parsed file may hold is capped (service/importer.py MAX_COUNTS)."""
        lim = importer.MAX_COUNTS
        wrap = lambda inner: ("<DDOBuilderCharacterData><Character>" + inner + "</Character></DDOBuilderCharacterData>").encode()  # noqa: E731
        feat = "<TrainedFeat><FeatName>X</FeatName></TrainedFeat>"
        tooMany = {
            "lives": "<Life/>" * (lim["lives"] + 1),
            "builds": "<Life>" + "<Build/>" * (lim["builds"] + 1) + "</Life>",
            "feats": "<SpecialFeats>" + feat * (lim["feats"] + 1) + "</SpecialFeats>",
            "enhancements": "<Build>" + "<TrainedEnhancement/>" * (lim["enhancements"] + 1) + "</Build>",
            "gear sets": "<EquippedGear/>" * (lim["gear_sets"] + 1),
            "items": "<EquippedGear>" + "<Helmet><Name>x</Name></Helmet>" * (lim["items"] + 1) + "</EquippedGear>",
            "elements": "<a/>" * (lim["elements"] + 1),
        }
        for what, inner in tooMany.items():
            t0 = time.monotonic()
            with self.assertRaises(ServiceError, msg=what) as cm:
                importer.load_build(wrap(inner))
            self.assertEqual(cm.exception.code, "input_rejected", what)
            self.assertIn("Fix:", str(cm.exception))
            self.assertIn("limit", str(cm.exception), what)
            self.assertLess(time.monotonic() - t0, 10, what)           # refused on the parsed tree, nothing was calculated

    def test_the_limits_are_far_above_every_real_file(self):
        sizes = {}
        root = Path(__file__).resolve().parent.parent.parent
        files = list(FIX.glob("*.DDOBuild")) + list((root / "web" / "src" / "samples").glob("*.DDOBuild")) + [root / "infra" / "health" / "fixture.DDOBuild"]
        files += [p for p in (root / "tests" / "engine" / "fixtures").rglob("*.DDOBuild")]
        self.assertGreater(len(files), 5)
        for p in files:
            for k, v in importer.count_parts(ET.fromstring(p.read_bytes())).items():
                sizes[k] = max(sizes.get(k, 0), v)
            importer.check_counts(p.read_bytes())                      # none is refused
        for k, limit in importer.MAX_COUNTS.items():
            self.assertLessEqual(sizes[k] * 3, limit, (k, sizes[k], limit))   # measured on the 21 files of the repository: at least 4 times the largest

    def test_encoding_and_garbage(self):
        self.reject("<?xml version='1.0'?><!DOCTYPE a><a/>".encode("utf-16"))
        self.reject(b"")
        self.reject(b"\x00\x01\x02")
        self.reject(b"not xml at all")
        self.reject(b"<?xml version='1.0'?><other/>")
        self.reject(b"\xff\xfe\xfa\xfb")
        with self.assertRaises(ServiceError):
            report("a string is not bytes")
        with self.assertRaises(ServiceError):
            report(None)

    def test_a_build_txt_written_by_the_generator_is_read_like_a_ddobuild(self):
        txt = (Path(__file__).resolve().parent.parent.parent / "builds" / "r2-06-audit-barbarian.txt")
        if not txt.exists():
            self.skipTest("tracked test build absent")
        b = load_build(txt.read_bytes())
        self.assertEqual(b.level, 36)
        rep = report(txt.read_bytes())
        self.assertTrue(rep["scored"])

    def test_a_one_line_upload_is_never_read_as_a_server_path(self):
        txt = Path(__file__).resolve().parent.parent.parent / "builds" / "r2-06-audit-barbarian.txt"
        if not txt.exists():
            self.skipTest("tracked test build absent")
        self.reject(str(txt).encode())                                     # an existing file of the server, sent as the whole upload

    def test_a_text_file_that_is_not_a_build_is_rejected_with_a_fix_line(self):
        self.reject(b"Name: nothing else\n")

    def test_error_does_not_leak_the_temporary_path(self):
        with self.assertRaises(ServiceError) as cm:
            report(b"<?xml version='1.0'?><other/>")
        self.assertNotIn(tempfile.gettempdir(), str(cm.exception))

    def test_real_files_pass(self):
        for p in FIX.glob("*.DDOBuild"):
            self.assertEqual(importer.check_bytes(p.read_bytes()), p.read_bytes())


class TestEngineLoop122(unittest.TestCase):
    def test_gearcheck_absent_active_build_index_takes_the_last_build(self):
        from service import gearcheck
        def build(name, v):
            return (f"<Build><EquippedGear><Name>{name}</Name><SnapshotStrength>{v}</SnapshotStrength></EquippedGear></Build>")
        def doc(tag):
            return (f"<DDOBuilderCharacterData><Character>{tag}<Life>{build('SetFirst', 10)}{build('SetLast', 20)}</Life>"
                    "</Character></DDOBuilderCharacterData>").encode()
        self.assertEqual(gearcheck.snapshots(doc("<ActiveBuildIndex>0</ActiveBuildIndex>")), {"SetFirst": {"str": 10.0}})
        self.assertEqual(gearcheck.snapshots(doc("")), {"SetLast": {"str": 20.0}})    # the importer's rule: last build

    def test_gearcheck_snapshots_use_importer_names_and_reject_bad_numbers(self):
        """Engine loop 139: sets are keyed like the importer (sanitised), a non-numeric Snapshot is an input_rejected ServiceError."""
        from service import gearcheck
        def doc(name, v):
            return (f"<DDOBuilderCharacterData><Character><Life><Build><EquippedGear><Name>{name}</Name>"
                    f"<SnapshotStrength>{v}</SnapshotStrength></EquippedGear></Build></Life></Character></DDOBuilderCharacterData>").encode()
        self.assertEqual(gearcheck.snapshots(doc("DPS [raid]", 30)), {"DPS (raid)": {"str": 30.0}})      # was keyed 'DPS [raid]'
        with self.assertRaises(ServiceError) as cm:
            gearcheck.snapshots(doc("A", "n/a"))                                                          # was a bare ValueError
        self.assertEqual(cm.exception.code, "input_rejected")
        self.assertIn("Fix:", str(cm.exception))

    def test_report_masks_only_k3_dead_zones_over_levels_10_11(self):
        from ddoengine import leveling_score as ls
        eng = cached_report(MELEE.read_bytes())["engine"]["value"]
        zones = [{"levels": (9, 12), "driver": "K1"}, {"levels": (9, 12), "driver": "K3"}, {"levels": (14, 16), "driver": "K3"}]
        base = ls.score_levels
        def fake(*a, **k):
            r = base(*a, **k)
            r.dead_zones = zones
            return r
        with mock.patch.object(ls, "score_levels", fake):
            lv = __import__("importlib").import_module("service.report")._leveling_block(load_build(MELEE.read_bytes()), "melee", eng, True)
        z = lv["dead_zones"]
        self.assertEqual([(x["levels"], x["driver"], x["masked"]) for x in z],
                         [([9, 12], "K1", False), ([9, 9], "K3", False), ([10, 11], None, True), ([12, 12], "K3", False),
                          ([14, 16], "K3", False)])

    def test_a_one_level_dead_zone_prints_as_one_level(self):
        from service import charsheet
        zones = [{"levels": [9, 9], "driver": "K3", "masked": False, "reason": None}, {"levels": [12, 14], "driver": "K3", "masked": False, "reason": None}]
        fig = {"value": 50.0, "lo": 40.0, "hi": 60.0, "unit": "", "evidence": "M"}
        lv = {"status": "computed", "difficulty": "R1", "G": fig, "levels": [], "dead_zones": zones, "notes": []}
        page = html_mod._leveling({"leveling": lv})
        self.assertIn("<li>level 9: ", page)
        self.assertIn("<li>levels 12 to 14: ", page)
        text = charsheet.format_levels({"build": {"name": "X", "race": "Elf", "level": 20}, "role": {"value": "melee", "label": "x"},
                                        "engine": {"value": "melee"}, "leveling": lv})
        self.assertIn("Weakest levels: 9, mostly", text)
        self.assertIn("; 12-14, mostly", text)

    def test_a_long_k3_dead_zone_over_levels_10_11_hides_only_them(self):
        from ddoengine import leveling_score as ls
        eng = cached_report(MELEE.read_bytes())["engine"]["value"]
        base = ls.score_levels
        def fake(*a, **k):
            r = base(*a, **k)
            r.dead_zones = [{"levels": (11, 36), "driver": "K3"}, {"levels": (1, 10), "driver": "K3"}]
            return r
        with mock.patch.object(ls, "score_levels", fake):
            lv = __import__("importlib").import_module("service.report")._leveling_block(load_build(MELEE.read_bytes()), "melee", eng, True)
        self.assertEqual([(x["levels"], x["driver"], x["masked"]) for x in lv["dead_zones"]],
                         [([11, 11], None, True), ([12, 36], "K3", False), ([1, 9], "K3", False), ([10, 10], None, True)])
        self.assertEqual([x["reason"] is not None for x in lv["dead_zones"]], [True, False, False, True])


class TestEngineLoop138(unittest.TestCase):
    @staticmethod
    def _rm():
        return __import__("importlib").import_module("service.report")

    def test_upper_source_names_the_larger_share(self):
        RM = self._rm()
        up = RM._upper_source
        self.assertEqual(up(0.034, 0.23), "ledger")                # the ledger share counts (score.headline_confidence takes the larger)
        self.assertEqual(up(0.3, 0.05), "damage_interval")
        self.assertEqual(up(0.2, 0.2), "damage_interval")
        self.assertEqual(up(0.0, 0.0), "damage_interval")
        self.assertEqual(up(None, 0.05), "ledger")
        self.assertEqual(up(0.1, None), "damage_interval")

    def test_report_upper_source_agrees_with_the_shown_share(self):
        hc = cached_report(MELEE.read_bytes())["detail"]["headline_confidence"]
        shown = hc["upper_unsourced_share"]["value"] if hc["upper_unsourced_share"] else None
        led = hc["ledger_share"]["value"] if hc["ledger_share"] else None
        if hc["upper_source"] == "damage_interval":
            self.assertTrue(led is None or shown is None or shown >= led)
        elif shown is not None:
            self.assertEqual(shown, led)

    def test_sheet_only_fallback_is_not_called_as_played(self):
        real = damage._relative
        def boom(*a, **k):
            if len(a) > 5 and a[5] is not None:         # the build-aware call
                raise KeyError("synthetic")
            return real(*a, **k)
        with mock.patch.object(damage, "_relative", boom):
            rep = report(MELEE.read_bytes())
        sc = rep["scenarios"]["P_played"]
        self.assertTrue(sc["basis"].startswith("sheet (fallback"), sc["basis"])
        self.assertNotIn("dps_rel_sheet_only", sc)
        self.assertNotIn("as played", sc["dps_rel"].get("note", ""))
        self.assertIn("sheet-only fallback", sc["dps_rel"]["note"])

    def test_the_leveling_block_is_read_at_reaper_1(self):
        """Owner decision of 2026-12-23: the solo leveling figure is the Reaper 1 reading, not hard and not elite."""
        RM = self._rm()
        self.assertEqual(RM.LEVELING_DIFFICULTY, "R1")
        from ddoengine import leveling_score as ls
        build = load_build(MELEE.read_bytes())
        eng = cached_report(MELEE.read_bytes())["engine"]["value"]
        lv = RM._leveling_block(build, "melee", eng, True)
        self.assertEqual((lv["status"], lv["difficulty"]), ("computed", "R1"))
        same = ls.score_levels(build, role="melee", engine=eng, difficulty="R1")
        hard = ls.score_levels(build, role="melee", engine=eng, difficulty="hard")
        self.assertAlmostEqual(lv["G"]["value"], same.G, places=3)
        self.assertLess(lv["G"]["value"], hard.G)                                                     # on this build the Reaper 1 reading is the stricter one
        self.assertEqual(html_mod._COLS["leveling_difficulty"], "Leveling, solo on Reaper 1")

    def test_interpolated_levels_are_flagged(self):
        RM = self._rm()
        from ddoengine import leveling_score as ls
        build = load_build(MELEE.read_bytes())
        eng = cached_report(MELEE.read_bytes())["engine"]["value"]
        r = ls.score_levels(build, role="melee", engine=eng, difficulty=RM.LEVELING_DIFFICULTY)
        inter = {x.level for x in r.per_level if x.interpolated and x.level not in RM.K3_MASKED_LEVELS}
        lv = RM._leveling_block(build, "melee", eng, True)["levels"]
        for x in lv:
            if x["masked"]:
                continue
            self.assertEqual(x.get("interpolated", False), x["level"] in inter, x["level"])
        self.assertEqual(validate({"levels": lv}, {"type": "object"}), [])
        schema = load_schema("report")
        item = schema["properties"]["leveling"]["properties"]["levels"]["items"]
        self.assertEqual(item["properties"]["interpolated"], {"type": "boolean"})
        self.assertNotIn("interpolated", item["required"])      # optional: schema 1.3 / 1.4 readers keep validating


class TestCompare(Base):
    def reps(self):
        a = copy.deepcopy(self.rep)
        b = copy.deepcopy(self.rep)
        return a, b

    def test_identical_builds_are_equal(self):
        c = compare(self.rep, self.rep)
        self.assertEqual(validate(c, self.cmp_schema), [])
        self.assertTrue(c["comparable"])
        self.assertEqual(c["overall"]["direction"], "equal")
        self.assertTrue(all(s["direction"] == "equal" for s in c["sources"]))
        self.assertEqual(c["only_in_a"] + c["only_in_b"], [])

    def test_direction_and_rank_of_the_delta_without_ratio(self):
        a, b = self.reps()
        srcs = b["detail"]["sources"]
        srcs[0]["value"]["value"] *= 1.50       # biggest change
        srcs[1]["value"]["value"] *= 0.90       # smaller change, other way
        d = b["scenarios"]["P_reaper"]["dps_rel"]
        for k in ("value", "lo", "hi"):
            d[k] *= 1.2
        c = compare(a, b)
        self.assertEqual(validate(c, self.cmp_schema), [])
        by = {s["name"]: s for s in c["sources"]}
        self.assertEqual(by[srcs[0]["name"]]["direction"], "b_higher")
        self.assertEqual(by[srcs[1]["name"]]["direction"], "a_higher")
        self.assertEqual(by[srcs[0]["name"]]["delta_rank"], 1)
        self.assertEqual(by[srcs[1]["name"]]["delta_rank"], 2)
        self.assertEqual(c["overall"]["direction"], "b_higher")
        self.assertEqual(c["overall"]["evidence"], "D")
        # never a ratio or any figure: the only numbers are ranks
        for path in bare_numbers(c):
            self.assertTrue(path.rsplit(".", 1)[-1] in BARE_INT_KEYS, path)
        self.assertEqual(numbers(c), [])

    def test_separated_intervals_are_flagged(self):
        a, b = self.reps()
        d = b["scenarios"]["P_reaper"]["dps_rel"]
        for k in ("value", "lo", "hi"):
            d[k] = a["scenarios"]["P_reaper"]["dps_rel"]["hi"] * 2 + 1
        self.assertFalse(compare(a, b)["overall"]["intervals_overlap"])
        self.assertTrue(compare(a, a)["overall"]["intervals_overlap"])

    def test_headline_basis_must_be_build_on_both_sides(self):
        a, b = self.reps()
        sc = a["detail"]["scenario"]
        a["scenarios"][sc]["basis"] = b["scenarios"][sc]["basis"] = "build"
        self.assertTrue(compare(a, b)["comparable"])
        b["scenarios"][sc]["basis"] = "sheet"
        c = compare(a, b)
        self.assertEqual(validate(c, self.cmp_schema), [])
        self.assertFalse(c["comparable"])
        self.assertIsNotNone(c["reason"])
        a["scenarios"][sc]["basis"] = "sheet"
        self.assertFalse(compare(a, b)["comparable"])      # both on the sheet fallback: still no as-played comparison

    def test_unchanged_sources_share_the_last_rank(self):
        a, b = self.reps()
        srcs = b["detail"]["sources"]
        srcs[0]["value"]["value"] *= 1.50
        c = compare(a, b)
        ranks = sorted(s["delta_rank"] for s in c["sources"])
        self.assertEqual(ranks, [1] + [2] * (len(ranks) - 1))
        self.assertEqual({s["delta_rank"] for s in compare(a, a)["sources"]}, {1})

    def test_duplicate_names_pair_by_closest_value(self):
        a, b = self.reps()
        row = copy.deepcopy(a["detail"]["sources"][0])
        hi, lo = copy.deepcopy(row), copy.deepcopy(row)
        hi["value"]["value"], lo["value"]["value"] = 100.0, 50.0
        a["detail"]["sources"] = [hi, lo]
        b["detail"]["sources"] = [copy.deepcopy(lo)]       # the 100 row is gone, the 50 row is unchanged
        c = compare(a, b)
        self.assertEqual(c["only_in_a"], [row["name"]])
        self.assertEqual([s["direction"] for s in c["sources"]], ["equal"])

    def test_sources_in_one_build_only(self):
        a, b = self.reps()
        gone = b["detail"]["sources"].pop(0)
        c = compare(a, b)
        self.assertEqual(c["only_in_a"], [gone["name"]])

    def test_different_engines_are_not_comparable(self):
        a, b = self.reps()
        b["engine"]["value"] = "bow" if a["engine"]["value"] != "bow" else "caster"
        c = compare(a, b)
        self.assertFalse(c["comparable"])
        self.assertIn("different engines", c["reason"])
        self.assertIsNone(c["overall"])
        self.assertEqual(validate(c, self.cmp_schema), [])

    def test_not_scored_is_not_comparable(self):
        c = compare(report(self.caster, role="tank"), self.rep)
        self.assertFalse(c["comparable"])

    def test_compare_accepts_bytes_and_builds(self):
        c = compare(self.caster_bytes, self.caster)
        self.assertTrue(c["comparable"])
        self.assertEqual(c["overall"]["direction"], "equal")


class TestHtml(Base):
    def test_single_file_with_evidence_everywhere(self):
        page = html_mod.render_report(self.rep)
        self.assertTrue(page.startswith("<!doctype html>"))
        self.assertIn("prefers-color-scheme:dark", page)
        self.assertNotIn("<script", page.lower())
        for ext in ("http://", "https://", "src=", "<link", "@import"):
            self.assertNotIn(ext, page)
        self.assertGreaterEqual(page.count('class="ev ev-'), len(numbers(self.rep)) - 1)   # the hidden group figure is inside <details>
        self.assertIn(self.rep["data_version"]["ddobuilder_sha"][:10], page)
        self.assertIn(self.rep["data_version"]["game_update"], page)
        self.assertIn("engine suggested, to be confirmed", page)

    def test_everything_is_escaped(self):
        r = copy.deepcopy(self.rep)
        r["build"]["name"] = "<script>alert(1)</script>"
        r["detail"]["unmodelled"].append("<img src=x onerror=1>")
        page = html_mod.render_report(r)
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<img src=x", page)

    def test_stale_data_notice(self):
        import datetime
        late = datetime.date.fromisoformat(self.rep["data_version"]["refreshed_on"]) + datetime.timedelta(days=120)
        self.assertIn("Data last refreshed 120 days ago", html_mod.render_report(self.rep, today=late))
        self.assertNotIn("Data last refreshed", html_mod.render_report(self.rep, today=late - datetime.timedelta(days=60)))

    def test_not_scored_page_and_comparison_page(self):
        page = html_mod.render_report(report(self.caster, role="tank"))
        self.assertIn("Not rated", page)
        self.assertNotIn('class="ev ev-', page.split("<h2>Rule check</h2>")[0])   # no figure; the rule and matrix badges are labels
        cp = html_mod.render_comparison(compare(self.rep, self.rep))
        self.assertIn("Comparison A / B", cp)
        self.assertNotIn("%", cp.split("</style>")[1])


class TestCli(Base):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_json_html_and_text(self):
        rc, out, _ = self.run_cli("report", str(CASTER), "--json")
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(validate(data, self.rep_schema), [])
        self.assertEqual(data, self.rep)
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "r.html"
            rc, out, _ = self.run_cli("report", str(CASTER), "--html", str(target))
            self.assertEqual(rc, 0)
            self.assertIn("<!doctype html>", target.read_text(encoding="utf-8"))
        rc, out, _ = self.run_cli("report", str(CASTER))
        self.assertIn("engine suggested, to be confirmed", out)

    def test_hostile_file_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.DDOBuild"
            p.write_bytes(b"<!DOCTYPE a [<!ENTITY x 'y'>]><a/>")
            rc, out, err = self.run_cli("report", str(p), "--json")
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("input_rejected", err)
        rc, _, err = self.run_cli("report", "/nonexistent/x.DDOBuild")
        self.assertEqual(rc, 2)

    def test_compare_cli(self):
        rc, out, _ = self.run_cli("compare", str(CASTER), str(CASTER), "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(validate(json.loads(out), self.cmp_schema), [])


class TestLatency(Base):
    """M1 done criterion: score on 3 scenarios under 1 s warm; full report under 3 s warm for a caster (record in src#maint-app-mesures)."""

    def test_score_three_scenarios_warm_under_one_second(self):
        score.score(self.caster)
        t = time.perf_counter()
        score.score(self.caster)
        self.assertLess(time.perf_counter() - t, 1.0)

    def test_full_report_warm_under_three_seconds(self):
        report(self.caster)
        t = time.perf_counter()
        report(self.caster)
        self.assertLess(time.perf_counter() - t, 3.0)


if __name__ == "__main__":
    unittest.main()
