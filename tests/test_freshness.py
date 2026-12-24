"""Tests of service/freshness.py and data/game-updates.json (DATAOPS-3).

Run: python3 -m unittest tests.test_freshness
Public-safe: reads only data/game-updates.json and data/DATA-VERSION.json.
"""
from __future__ import annotations

import copy
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "service"))

import freshness as F  # noqa: E402

D = dt.date


def entry(number, date, url=None):
    return {"number": number, "date": date, "notes_url": url or "https://www.ddo.com/update-notes/n-" + number.replace(".", "-")}


LEDGER = [entry("81.4", "2026-10-07"), entry("82", "2026-10-14")]


def version(update="81.4", refreshed="2026-10-20"):
    return {"schema": 1, "ddobuilder_sha": "a" * 40, "game_update": update, "game_update_date": "07/10/2026",
            "refreshed_on": refreshed}


class Rule(unittest.TestCase):
    def test_released_6_days_ago_is_fresh(self):
        r = F.freshness(version(refreshed="2026-10-14"), LEDGER, D(2026, 10, 20))
        self.assertEqual(r["state"], "fresh")
        self.assertEqual(r["latest_update"]["number"], "82")

    def test_released_7_days_ago_with_older_data_is_behind(self):
        r = F.freshness(version(refreshed="2026-10-14"), LEDGER, D(2026, 10, 21))
        self.assertEqual((r["state"], r["days"]), ("behind", 7))
        self.assertEqual((r["data_update"], r["latest_update"]["number"]), ("81.4", "82"))

    def test_behind_wins_over_old(self):
        r = F.freshness(version(refreshed="2026-08-01"), LEDGER, D(2026, 11, 20))
        self.assertEqual((r["state"], r["days"]), ("behind", 37))

    def test_data_already_on_latest_is_not_behind(self):
        r = F.freshness(version(update="82", refreshed="2026-10-15"), LEDGER, D(2026, 11, 1))
        self.assertEqual(r["state"], "fresh")

    def test_numbers_compare_as_int_tuples(self):
        led = [entry("9", "2026-01-01"), entry("10", "2026-02-01"), entry("10.0.1", "2026-02-02")]
        self.assertEqual(F.freshness(version(update="9", refreshed="2026-03-01"), led, D(2026, 3, 1))["state"], "behind")
        self.assertEqual(F.freshness(version(update="10.0.1", refreshed="2026-03-01"), led, D(2026, 3, 1))["state"], "fresh")
        self.assertEqual(F.freshness(version(update="10", refreshed="2026-03-01"), led, D(2026, 3, 1))["state"], "behind")

    def test_refreshed_31_days_ago_is_old_and_30_is_fresh(self):
        v = version(update="82", refreshed="2026-10-15")
        r = F.freshness(v, LEDGER, D(2026, 11, 14))   # 30 days
        self.assertEqual(r["state"], "fresh")
        r = F.freshness(v, LEDGER, D(2026, 11, 15))   # 31 days
        self.assertEqual((r["state"], r["days"]), ("old", 31))

    def test_future_entries_are_ignored(self):
        led = LEDGER + [entry("83", "2026-12-01")]
        r = F.freshness(version(update="82", refreshed="2026-10-15"), led, D(2026, 10, 20))
        self.assertEqual(r["latest_update"]["number"], "82")
        self.assertEqual(r["state"], "fresh")

    def test_ledger_in_the_future_only(self):
        r = F.freshness(version(refreshed="2026-10-01"), [entry("83", "2026-12-01")], D(2026, 10, 10))
        self.assertIsNone(r["latest_update"])
        self.assertEqual(r["state"], "fresh")

    def test_two_entries_sorted_latest_is_last(self):
        self.assertEqual(F.latest_on_or_before(LEDGER, D(2026, 12, 1))["number"], "82")
        self.assertEqual(F.latest_on_or_before(LEDGER, D(2026, 10, 10))["number"], "81.4")
        self.assertIsNone(F.latest_on_or_before(LEDGER, D(2026, 1, 1)))

    def test_inputs_are_not_mutated(self):
        v, led = version(), copy.deepcopy(LEDGER)
        F.freshness(v, led, D(2026, 11, 1))
        self.assertEqual((v, led), (version(), LEDGER))


class Validation(unittest.TestCase):
    def bad(self, updates):
        with self.assertRaises(F.LedgerError) as c:
            F.validate_updates(updates)
        self.assertIn("Fix:", str(c.exception))

    def test_malformed_ledgers_are_rejected(self):
        self.bad([])
        self.bad("x")
        self.bad([entry("82", "2026-10-14"), entry("81.4", "2026-10-07")])          # unsorted
        self.bad([entry("82", "2026-10-14"), entry("82", "2026-10-15")])            # duplicate number
        self.bad([entry("82", "2026-10-14"), entry("81", "2026-10-15")])            # number goes backwards
        self.bad([entry("82", "14/10/2026")])                                       # date not ISO
        self.bad([entry("82", "2026-02-30")])                                       # not a real date
        self.bad([entry("82.x", "2026-10-14")])                                     # bad number
        self.bad([entry("82", "2026-10-14", "http://www.ddo.com/n")])               # not https
        self.bad([entry("82", "2026-10-14", "not a url")])
        self.bad([{"number": "82", "date": "2026-10-14"}])                          # no notes_url: no entry
        self.bad([42])

    def test_same_day_entries_are_allowed(self):
        F.validate_updates([entry("82", "2026-10-14"), entry("82.0.1", "2026-10-14")])

    def test_load_errors_end_with_a_fix_sentence(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "data").mkdir()
            for text in (None, "{nope", json.dumps({"schema": 2, "updates": LEDGER})):
                p = root / F.LEDGER_REL
                if text is None:
                    p.unlink(missing_ok=True)
                else:
                    p.write_text(text)
                with self.assertRaises(F.LedgerError) as c:
                    F.load_updates(root)
                self.assertIn("Fix:", str(c.exception))


class RealLedger(unittest.TestCase):
    """The committed ledger and version file of this checkout."""

    def test_ledger_is_valid_and_sorted(self):
        updates = F.load_updates(ROOT)
        self.assertGreaterEqual(len(updates), 2)
        self.assertEqual([e["date"] for e in updates], sorted(e["date"] for e in updates))
        for e in updates:
            self.assertTrue(e["notes_url"].startswith("https://www.ddo.com/update-notes/"), e)

    def test_data_version_update_is_in_the_ledger(self):
        v = json.loads((ROOT / F.VERSION_REL).read_text())
        entry_ = {e["number"]: e for e in F.load_updates(ROOT)}[v["game_update"]]
        y, m, d = entry_["date"].split("-")
        self.assertEqual(v["game_update_date"], f"{d}/{m}/{y}")

    def test_state_on_a_fixed_day_is_reproducible(self):
        """Evaluated on fixed dates so the test does not age: 82.1 shipped 2026-11-04 and 82.2 on 2026-12-09; the same data read on both days."""
        v = json.loads((ROOT / F.VERSION_REL).read_text())
        ups = F.load_updates(ROOT)
        self.assertEqual(F.freshness(v, ups, D(2026, 12, 24))["state"], "fresh")
        old = dict(v, game_update="82.0.1", game_update_date="16/10/2026")
        self.assertEqual(F.freshness(old, ups, D(2026, 11, 21))["state"], "behind")


class Cli(unittest.TestCase):
    def test_cli_prints_json_and_bad_input_exits_2(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = F.main(["--today", "2026-11-21"])
        self.assertEqual(rc, 0)
        self.assertIn(json.loads(out.getvalue())["state"], ("fresh", "behind", "old"))
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            self.assertEqual(F.main(["--today", "21/11/2026"]), 2)
        self.assertIn("Fix:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
