"""API-14, API-15, API-16: report schema 1.3 (English messages with ``*_key``, the ``rules`` block, the freshness stamp).

Run: ``python3 -m unittest tests.engine.test_report_schema13``

* the catalogue ``data/i18n/catalogue.en.json``: every key used in the code or present in a report resolves, templates and parameters
  agree, ``rule.<code>`` covers every rule of ``legal.RULES``;
* no French string (accent scan plus a French stopword list, ``tools/i18n_inventory.py``) in the reports and the comparison of the four
  synthetic fixtures;
* the ``rules`` block: the four fixtures are clean, two hand-made illegal builds give the expected entries;
* the freshness stamp: clock-free by default, ``fresh``/``behind``/``old`` when a date is given, a broken ledger is flagged.
"""
from __future__ import annotations

import copy
import datetime
import importlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from ddoengine import legal
from service import compare, i18n, load_build, load_schema, report, validate

ROOT = Path(__file__).resolve().parent.parent.parent
SYN = ROOT / "tests" / "engine" / "fixtures" / "synthetic"
NAMES = ("melee", "caster", "handwraps", "fullgear")
report_mod = importlib.import_module("service.report")      # ``service.report`` the attribute is the function
sys.path.insert(0, str(ROOT / "tools"))
import i18n_inventory as inventory                          # noqa: E402


def build(name: str):
    return load_build((SYN / f"synthetic-{name}.DDOBuild").read_bytes())


def walk(x, path="$"):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from walk(v, f"{path}.{k}")
    elif isinstance(x, list):
        for v in x:
            yield from walk(v, f"{path}[]")
    else:
        yield path, x


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.builds = {n: build(n) for n in NAMES}
        cls.reps = {n: report(b) for n, b in cls.builds.items()}
        cls.schema = load_schema("report")


class TestCatalogue(Base):
    def test_every_key_is_well_formed_and_templates_format(self):
        cat = i18n.catalogue()
        self.assertGreater(len(cat), 100)
        for key, tpl in cat.items():
            self.assertRegex(key, i18n.KEY_RE, key)
            self.assertIsInstance(tpl, str)
            self.assertTrue(tpl.strip(), key)
            tpl.format(**{f: "x" for f in i18n.placeholders(tpl)})

    def test_every_key_used_in_the_code_is_in_the_catalogue(self):
        cat = i18n.catalogue()
        used = set()
        for f in (ROOT / "service").glob("*.py"):
            used |= set(re.findall(r'\bM\(\s*"([a-z][a-z0-9_.]*)"', f.read_text(encoding="utf-8")))
        used |= {f"legend.{k}" for k in "emcd"} | {"matrix.legend.exists", "matrix.legend.partial", "matrix.legend.not_rated",
                                                    "engine.label.proposed", "role.label.derived", "note.group.hidden"}
        self.assertGreater(len(used), 50)
        self.assertEqual(sorted(k for k in used if k not in cat), [])

    def test_every_catalogue_key_is_used(self):
        """No dead entry: a key is used by the code, a report field, or is a rule key (``rule.<code>``)."""
        code = "".join(f.read_text(encoding="utf-8") for f in (ROOT / "service").glob("*.py"))
        dead = [k for k in i18n.catalogue() if not k.startswith("rule.") and f'"{k}"' not in code
                and not (k.startswith("legend.") or k.startswith("matrix.legend."))]
        self.assertEqual(dead, [])

    def test_a_rule_entry_for_every_legality_rule(self):
        cat = i18n.catalogue()
        self.assertEqual(sorted(k[5:] for k in cat if k.startswith("rule.")), sorted(legal.RULES))

    #: what must never reach a player: source references, file names and paths, engine jargon of the checker's modes
    INTERNAL = re.compile(r"src#|\.py\b|\.md\b|\.json\b|\.xml\b|\.txt\b|\bdata/|engine loop|/home/|/tmp/|\bstrict\b|\blenient\b|\bloader\b", re.I)

    def test_no_catalogue_sentence_carries_an_internal_reference(self):
        """Every sentence of the catalogue (the rules, the hidden level 10-11 note included) is plain English for a player."""
        bad = {k: v for k, v in i18n.catalogue().items() if self.INTERNAL.search(v)}
        self.assertEqual(bad, {})
        self.assertNotIn("{source}", i18n.catalogue()["leveling.k3_mask"])
        self.assertIn("unexplained dip at levels 10-11", i18n.catalogue()["leveling.k3_mask"])

    def test_every_rule_sentence_is_a_sentence_a_player_reads(self):
        for code in legal.RULES:
            text = i18n.catalogue()["rule." + code]
            self.assertGreaterEqual(len(text.split()), 4, code)
            self.assertNotRegex(text, r"\((?:an? )?(?:error|warning)[^)]*\)", code)       # severity is a field of the check, not part of the sentence
            self.assertNotRegex(text, r"[a-z]+_[a-z]+", code)                               # no snake_case token

    def test_the_public_leveling_block_has_no_internal_reference(self):
        from gateway import share_filter
        allow = json.loads((ROOT / "service" / "report.share-allowlist.json").read_text(encoding="utf-8"))
        rep = report(self.builds["melee"], leveling=True)
        self.assertEqual(rep["leveling"]["status"], "computed")
        hidden = [x for x in rep["leveling"]["levels"] if x["masked"]]
        self.assertEqual([x["level"] for x in hidden], [10, 11])
        pub = json.dumps(share_filter.public_view(rep, allow), ensure_ascii=False)
        self.assertNotRegex(pub, r"src#|\.py\b|\.md\b|/home/|data/")
        for x in hidden:
            self.assertNotIn("reason_params", x)                                          # nothing to fill: the sentence has no field

    def test_the_public_leveling_figure_is_read_at_reaper_1_and_says_so(self):
        """Owner decision of 2026-12-23: the solo leveling figure is read at Reaper 1 at least, never on Elite or below it (it was "hard")."""
        self.assertEqual(report_mod.LEVELING_DIFFICULTY, "R1")
        rep = report(self.builds["melee"], leveling=True)
        self.assertEqual(rep["leveling"]["status"], "computed")
        self.assertEqual(rep["leveling"]["difficulty"], "R1")
        cat = i18n.catalogue()
        for key in ("leveling.note.difficulty", "cell.leveling"):
            self.assertIn("Reaper 1", cat[key], key)
            self.assertNotRegex(cat[key], r"(?i)casual|elite|hard\b|normal", key)
        self.assertIn("leveling.note.difficulty", rep["leveling"]["notes_key"])
        self.assertTrue(any("Reaper 1" in n for n in rep["leveling"]["notes"]), rep["leveling"]["notes"])
        blob = json.dumps([rep["leveling"]["notes"], rep["leveling"]["difficulty"], rep["rating_matrix"]], ensure_ascii=False)
        self.assertNotRegex(blob, r"(?i)casual to elite|difficulty casual|\"hard\"")       # neither the block nor the rating table names the old difficulty

    def test_library_figures_generator_names_the_difficulty_it_read_leveling_at(self):
        """The library rows and the result page must read leveling the same way: the figures file names the report's difficulty, so a stale file shows."""
        gen = ROOT / "tools" / "library_figures.py"
        if not gen.is_file():
            self.skipTest("the library generator is not part of the public copy")
        src = gen.read_text(encoding="utf-8")
        self.assertIn('"leveling_difficulty": sys.modules["service.report"].LEVELING_DIFFICULTY', src)

    def test_a_very_long_build_name_is_clipped(self):
        b = build("melee")
        b.name = "<b>x</b>" + "A" * 10000
        name = report(b)["build"]["name"]
        self.assertEqual(len(name), report_mod.BUILD_NAME_MAX)
        self.assertEqual(report(build("melee"))["build"]["name"], "Synthetic Melee")

    def test_params_of_a_message_fill_its_template(self):
        self.assertEqual(i18n.text("note.skull_tolerance", tolerance=3), "± 3 skulls")
        with self.assertRaises(KeyError):
            i18n.text("no.such.key")

    def test_report_keys_resolve_and_params_match(self):
        cat = i18n.catalogue()
        for n, rep in self.reps.items():
            for path, v in walk(rep):
                if path.endswith("_key") or path.endswith("_key[]"):
                    if v is None:
                        continue
                    self.assertIn(v, cat, f"{n} {path}")

        def check(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k.endswith("_key") and isinstance(v, str):
                        field = k[:-4]
                        self.assertIn(field, node, k)
                        self.assertEqual(node[field], i18n.text(v, **node.get(field + "_params", {})), k)
                    check(v)
            elif isinstance(node, list):
                for v in node:
                    check(v)
        for rep in self.reps.values():
            check(rep)


class TestEnglishOnly(Base):
    def test_no_french_reaches_a_report_or_a_comparison(self):
        outs = list(self.reps.items())
        outs.append(("compare", compare(self.reps["melee"], self.reps["melee"])))
        outs.append(("compare-not-comparable", compare(self.reps["melee"], self.reps["caster"])))
        for n, o in outs:
            for path, v in walk(o):
                if isinstance(v, str):
                    self.assertFalse(inventory.is_french(v), f"{n} {path}: {v[:100]}")

    def test_no_banned_claim_word_in_the_catalogue_or_the_reports(self):
        """The claims registry forbids calibrat*/validated/accura* in user-facing copy (tools/launch/lint_concierge.py ``_BANNED``)."""
        banned = re.compile(r"\b(?:un)?(?:calibrat\w*|validated)\b|\baccura\w*\b", re.I)
        for key, text in i18n.catalogue().items():
            self.assertIsNone(banned.search(text), f"catalogue {key}: {text[:100]}")
        outs = list(self.reps.items())
        outs.append(("compare", compare(self.reps["melee"], self.reps["melee"])))
        for n, o in outs:
            for path, v in walk(o):
                if isinstance(v, str):
                    self.assertIsNone(banned.search(v), f"{n} {path}: {v[:100]}")

    def test_no_french_for_the_unscored_roles_and_the_leveling_option(self):
        outs = [report(self.builds["melee"], role=r) for r in ("tank", "heal")]
        outs.append(report(self.builds["caster"], leveling=True, show_group=True))
        for rep in outs:
            self.assertEqual(validate(rep, self.schema), [])
            for path, v in walk(rep):
                if isinstance(v, str):
                    self.assertFalse(inventory.is_french(v), f"{path}: {v[:100]}")
        self.assertFalse(outs[0]["scored"])
        self.assertEqual(outs[0]["not_scored"]["reason_key"], "not_scored.tank")
        self.assertEqual(outs[1]["not_scored"]["reason_key"], "not_scored.heal")
        self.assertEqual(outs[2]["leveling"]["status"], "computed")

    def test_reach_labels_are_english(self):
        from ddoengine import reaper_leveling as rl
        for lo, hi in ((2, 4), (0, 3), (0, 0), (-1, 0), (3, 3)):
            self.assertFalse(inventory.is_french(rl.reach_interval_label(lo, hi)), (lo, hi))
        self.assertFalse(inventory.is_french(rl.REACH_RULE))
        self.assertNotIn("\u00e0", rl.REACH_RULE)

    def test_no_french_in_the_html(self):
        from service import html
        pages = [html.render_report(r) for r in self.reps.values()] + [html.render_comparison(compare(self.reps["melee"], self.reps["melee"]))]
        for page in pages:
            text = re.sub(r"<style>.*?</style>|<[^>]+>", " ", page, flags=re.S)
            for sentence in re.split(r"[.;:] ", text):
                self.assertFalse(inventory.ACCENT.search(sentence), sentence[:100])

    def test_no_french_status_names(self):
        for rep in self.reps.values():
            blob = json.dumps(rep)
            self.assertNotIn("non_note", blob)
            self.assertNotIn("non_calibre", blob)


class TestSchema13(Base):
    def test_version_and_validation(self):
        for n, rep in self.reps.items():
            self.assertEqual(rep["schema_version"], "1.4")
            self.assertEqual(validate(rep, self.schema), [], n)
        c = compare(self.reps["melee"], self.reps["melee"])
        self.assertEqual(c["schema_version"], "1.4")
        self.assertEqual(validate(c, load_schema("compare")), [])

    def test_deterministic_and_clock_free(self):
        again = report(self.builds["caster"])
        self.assertEqual(json.dumps(again, sort_keys=True), json.dumps(self.reps["caster"], sort_keys=True))
        self.assertIsNone(self.reps["caster"]["freshness"]["state"])

    def test_old_schema_values_are_rejected(self):
        rep = copy.deepcopy(self.reps["melee"])
        rep["schema_version"] = "1.2"
        self.assertTrue(validate(rep, self.schema))
        rep = copy.deepcopy(self.reps["melee"])
        del rep["rules"]
        self.assertTrue(validate(rep, self.schema))


class TestRules(Base):
    def test_fixtures_have_no_error_and_no_warning(self):
        for n, rep in self.reps.items():
            r = rep["rules"]
            self.assertEqual(r["status"], "ok", (n, [c for c in r["checks"] if c["severity"] != "info"]))
            self.assertEqual((r["counts"]["error"], r["counts"]["warn"]), (0, 0), n)
            self.assertEqual(r["rules_version"], legal.RULES_VERSION)
            for c in r["checks"]:
                self.assertEqual(c["severity"], "info")
                self.assertTrue(c["code"].startswith("meta."))

    def test_illegal_alignment_is_an_error(self):
        b = copy.deepcopy(self.builds["melee"])
        b.alignment = "Lawful Good"
        r = report(b)["rules"]
        self.assertEqual(r["status"], "issues")
        errs = [c for c in r["checks"] if c["severity"] == "error"]
        self.assertEqual([(c["key"], c["evidence"], c["params"]["subject"]) for c in errs], [("rule.alignment.invalid", "E", "Lawful Good")])
        self.assertEqual(r["counts"]["error"], 1)

    def test_missing_prerequisite_is_an_error_and_an_empty_slot_a_warning(self):
        b = copy.deepcopy(self.builds["melee"])
        b.feats = [f for f in b.feats if f["name"] != "Power Attack"]
        rep = report(b)
        r = rep["rules"]
        self.assertEqual(r["status"], "issues")
        self.assertEqual([(c["key"], c["params"]["subject"]) for c in r["checks"] if c["severity"] == "error"], [("rule.feat.prereq", "Cleave")])
        self.assertEqual([c["key"] for c in r["checks"] if c["severity"] == "warn"], ["rule.feat.slot_empty"])
        self.assertEqual([c["severity"] for c in r["checks"]], sorted((c["severity"] for c in r["checks"]), key=["error", "warn", "info"].index))
        self.assertEqual(validate(rep, self.schema), [])
        self.assertTrue(rep["scored"], "a finding does not stop the rating")

    def test_gear_rule(self):
        b = copy.deepcopy(self.builds["fullgear"])
        b.gear_text = b.gear_text.replace("Epic Locus of Vol", "Perfected Twisted Talisman")
        self.assertEqual(b.gear_text.count("Perfected"), 2)
        keys = [c["key"] for c in report(b)["rules"]["checks"] if c["severity"] == "error"]
        self.assertEqual(keys, ["rule.gear.minor_artifact"])

    def test_checker_failure_is_not_checked_not_a_crash(self):
        class Broken:
            level = 30
            gear_text = ""
        from service.rules import rules_block
        r = rules_block(Broken())
        self.assertEqual((r["status"], r["checks"], r["reason_key"]), ("not_checked", [], "rules.not_checked"))


class TestShareAllowlist(Base):
    def test_file_is_generated_from_the_schema(self):
        import make_share_allowlist as gen
        self.assertEqual(gen.OUT.read_text(encoding="utf-8"), json.dumps(gen.build(), indent=1, sort_keys=True) + "\n")

    def test_every_schema_field_is_public_or_deliberately_private(self):
        import make_share_allowlist as gen
        allow = json.loads(gen.OUT.read_text(encoding="utf-8"))
        for k in self.schema["properties"]:
            self.assertTrue(k in allow or k in gen.EXCLUDED, k)
        self.assertEqual(sorted(gen.EXCLUDED & set(allow)), [])
        self.assertEqual(allow["skull_held"], {"solo_current": True})
        self.assertNotIn("sources", allow["detail"])
        for k in ("rules", "freshness", "notices_key", "evidence_legend_key"):
            self.assertIn(k, allow)


class TestFreshness(Base):
    def make_root(self, updates, version=None):
        tmp = Path(tempfile.mkdtemp(prefix="fresh-"))
        (tmp / "data").mkdir()
        (tmp / "data" / "DATA-VERSION.json").write_text(json.dumps(version or {
            "ddobuilder_sha": "0" * 40, "game_update": "82.0.1", "game_update_date": "16/10/2026", "refreshed_on": "2026-11-18"}))
        if updates is not None:
            (tmp / "data" / "game-updates.json").write_text(json.dumps({"schema": 1, "updates": updates}))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        return tmp

    LEDGER = [{"number": "82.0.1", "date": "2026-10-16", "notes_url": "https://example.com/82-0-1"},
              {"number": "82.1", "date": "2026-11-04", "notes_url": "https://example.com/82-1"}]

    def test_stamp_in_the_report_names_the_data_and_the_newest_update(self):
        f = self.reps["melee"]["freshness"]
        dv = self.reps["melee"]["data_version"]
        self.assertEqual((f["data_update"], f["refreshed_on"]), (dv["game_update"], dv["refreshed_on"]))
        self.assertTrue(f["ledger_ok"])
        self.assertEqual(sorted(f["latest_known_update"]), ["date", "number"])
        self.assertIsNone(f["days"])

    def test_states_follow_the_ledger_rule(self):
        root = self.make_root(self.LEDGER)
        d = datetime.date
        self.assertEqual(report_mod.freshness_stamp(d(2026, 11, 10), root)["state"], "fresh")          # 6 days after 82.1
        s = report_mod.freshness_stamp(d(2026, 11, 11), root)                                           # 7 days
        self.assertEqual((s["state"], s["days"]), ("behind", 7))
        self.assertEqual(report_mod.freshness_stamp(d(2026, 12, 18), root)["state"], "behind")         # behind wins over old
        ledger_caught_up = self.make_root(self.LEDGER[:1])
        old = report_mod.freshness_stamp(d(2026, 12, 19), ledger_caught_up)                             # 31 days since the refresh
        self.assertEqual((old["state"], old["days"]), ("old", 31))
        self.assertEqual(report_mod.freshness_stamp(d(2026, 12, 18), ledger_caught_up)["state"], "fresh")  # 30 days is still fresh

    def test_stamp_lists_every_ledger_entry_for_a_client_that_derives_the_state(self):
        root = self.make_root(self.LEDGER + [{"number": "83", "date": "2099-01-01", "notes_url": "https://example.com/83"}])
        f = report_mod.freshness_stamp(None, root)
        self.assertEqual(f["known_updates"], [{"number": "82.0.1", "date": "2026-10-16"}, {"number": "82.1", "date": "2026-11-04"},
                                               {"number": "83", "date": "2099-01-01"}])
        self.assertEqual(f["latest_known_update"], {"number": "83", "date": "2099-01-01"})   # the newest, future-dated: not the entry used for the state
        self.assertEqual(report_mod.freshness_stamp(datetime.date(2026, 12, 18), root)["state"], "behind")   # server rule uses 82.1

    def test_report_with_a_date_carries_the_state(self):
        rep = report(self.builds["melee"], today=datetime.date(2027, 6, 1))
        self.assertIn(rep["freshness"]["state"], ("behind", "old"))
        self.assertEqual(validate(rep, self.schema), [])

    def test_broken_or_missing_ledger_is_flagged_not_fatal(self):
        for updates in (None, []):
            f = report_mod.freshness_stamp(datetime.date(2026, 11, 20), self.make_root(updates))
            self.assertFalse(f["ledger_ok"])
            self.assertIsNone(f["state"])
            self.assertEqual(f["data_update"], "82.0.1")


class TestCatalogueGaps(Base):
    """The gaps the front end found: freshness sentences, keyed confidence reasons, parameterised meta rows, engine and role names."""

    def test_every_engine_and_role_has_a_catalogued_name(self):
        from ddoengine import damage
        cat = i18n.catalogue()
        self.assertEqual(sorted(report_mod.ENGINE_NAMES), sorted(damage.ENGINES))
        self.assertEqual(sorted(report_mod.ROLE_NAMES), sorted(report_mod.ROLES))
        for e, m in report_mod.ENGINE_NAMES.items():
            self.assertEqual(m.key, f"engine.{e}")
            self.assertIn(m.key, cat)
        for r, m in report_mod.ROLE_NAMES.items():
            self.assertEqual(m.key, f"role.{r}")
            self.assertIn(m.key, cat)

    def test_report_names_its_engine_and_role(self):
        for n, rep in self.reps.items():
            for part in ("engine", "role"):
                self.assertEqual(rep[part]["name"], i18n.text(rep[part]["name_key"]), (n, part))
                self.assertEqual(rep[part]["name_key"], f"{part}.{rep[part]['value']}", (n, part))
        self.assertEqual(self.reps["melee"]["engine"]["name"], "melee, two-handed fighting")

    def test_confidence_reasons_are_catalogued_and_parallel(self):
        for n, rep in self.reps.items():
            c = rep["confidence"]
            self.assertEqual(len(c["reasons"]), len(c["reasons_key"]), n)
            self.assertEqual(len(c["reasons"]), len(c["reasons_params"]), n)
            for text, key, params in zip(c["reasons"], c["reasons_key"], c["reasons_params"]):
                self.assertIsNotNone(key, f"{n}: free-text reason {text!r}")
                self.assertEqual(text, i18n.text(key, **params))
        unscored = report(self.builds["melee"], role="tank")["confidence"]
        self.assertEqual((unscored["reasons"], unscored["reasons_key"], unscored["reasons_params"]), ([], [], []))

    def test_every_sentence_of_score_confidence_has_a_message(self):
        cases = {
            "gear coverage low (ratio 0.5, lines 12)": ("confidence.gear_coverage", {"ratio": 0.5, "lines": 12}),
            "gear coverage low (ratio None, lines 0)": ("confidence.gear_coverage", {"ratio": "None", "lines": 0}),
            "engine detection ambiguous (family scores {'a': 1})": ("confidence.engine_ambiguous", {}),
            "engine caster contradicts the build name ('Big Tank' says tank): the damage axis may wrongly condemn a tank":
                ("confidence.contradicts_tank", {"engine": "caster"}),
            "engine melee-thf (melee) contradicts the build name ('Nuker (x)' says caster)": ("confidence.contradicts_caster", {"engine": "melee-thf"}),
            "engine caster (caster) contradicts the build name ('TWF guy' says melee)": ("confidence.contradicts_melee", {"engine": "caster"}),
            "engine melee-twf (melee) but 12/20 class levels are caster classes": ("confidence.class_mix",
                                                                                 {"engine": "melee-twf", "caster_levels": 12, "total": 20}),
            "DPS interval wide (upper/lower = 3.2)": ("confidence.interval_wide", {"ratio": 3.2}),
            "engine tank: the DPS model does not describe the build's role": ("confidence.role_not_modelled", {"engine": "tank"}),
            "skull thresholds are calibrated on a single melee anchor; role 'caster' is an extrapolation":
                ("confidence.single_anchor", {"role": "caster"}),
            "model not calibrated on post-81.4 parses: relative numbers only": ("confidence.not_calibrated", {}),
        }
        for text, (key, params) in cases.items():
            m = report_mod.reason_message(text)
            self.assertIsInstance(m, i18n.M, text)
            self.assertEqual((m.key, m.params), (key, params), text)
            self.assertFalse(inventory.is_french(m.text()), text)

    def test_a_reason_never_carries_the_build_name(self):
        m = report_mod.reason_message("engine caster (caster) contradicts the build name ('Secret Name' says melee)")
        self.assertNotIn("Secret", m.text())
        self.assertNotIn("Secret", json.dumps(m.params))

    def test_an_unknown_reason_stays_text_without_a_key_or_a_path(self):
        m = report_mod.reason_message("new engine sentence in /srv/hearthgauge/app/x.py")
        self.assertIsInstance(m, str)
        self.assertNotIn("/srv/", m)
        c = report_mod._confidence("low", ["new engine sentence"])
        self.assertEqual((c["reasons_key"], c["reasons_params"]), ([None], [{}]))

    def test_the_engine_sentences_are_all_matched_in_the_source(self):
        """Every ``reasons.append`` text of ``score.confidence`` is matched by a rule (a new sentence there fails here)."""
        import inspect
        from ddoengine import score
        body = inspect.getsource(score.input_quality) + inspect.getsource(score.confidence) + inspect.getsource(score.engine_contradictions)
        self.assertEqual(len(re.findall(r"(?:reasons|model|out)\.append\(", body)), 13)      # 4 in input_quality + 5 in confidence + 4 contradictions
        self.assertEqual(len(report_mod._REASON_RULES), 13)                             # one rule per sentence: update both when a sentence is added

    def test_freshness_message_follows_the_state(self):
        root = TestFreshness.make_root(self, TestFreshness.LEDGER)
        d = datetime.date
        cases = (
            (d(2026, 11, 10), "fresh", "freshness.fresh", {"update": "82.0.1", "date": "2026-11-18"}),
            (d(2026, 11, 11), "behind", "freshness.behind", {"update": "82.0.1", "latest": "82.1", "n": 7}),
        )
        for day, state, key, params in cases:
            f = report_mod.freshness_stamp(day, root)
            self.assertEqual((f["state"], f["message_key"], f["message_params"]), (state, key, params))
            self.assertEqual(f["message"], i18n.text(key, **params))
        caught_up = TestFreshness.make_root(self, TestFreshness.LEDGER[:1])
        f = report_mod.freshness_stamp(d(2026, 12, 19), caught_up)
        self.assertEqual((f["state"], f["message_key"], f["message_params"]), ("old", "freshness.old", {"update": "82.0.1", "n": 31}))
        self.assertIn("31 days ago", f["message"])

    def test_freshness_message_is_empty_without_a_date_or_a_ledger(self):
        f = self.reps["melee"]["freshness"]
        self.assertEqual((f["message"], f["message_key"]), (None, None))
        self.assertNotIn("message_params", f)
        f = report_mod.freshness_stamp(datetime.date(2026, 11, 20), TestFreshness.make_root(self, None))
        self.assertEqual((f["message"], f["message_key"]), (None, None))

    def test_report_with_a_date_validates_with_its_message(self):
        rep = report(self.builds["melee"], today=datetime.date(2027, 6, 1))
        self.assertIn(rep["freshness"]["message_key"], ("freshness.behind", "freshness.old"))
        self.assertEqual(rep["freshness"]["message"], i18n.text(rep["freshness"]["message_key"], **rep["freshness"]["message_params"]))
        self.assertEqual(validate(rep, self.schema), [])

    def test_the_meta_info_rows_differ_when_rendered_from_their_key(self):
        rows = [c for c in self.reps["melee"]["rules"]["checks"] if c["key"] == "rule.meta.undeclared"]
        self.assertGreaterEqual(len(rows), 2)
        texts = [i18n.text(c["key"], **c["params"]) for c in rows]
        self.assertEqual(len(set(texts)), len(texts), texts)
        for c, t in zip(rows, texts):
            self.assertIn(c["params"]["input"], t)

    def test_keys_may_contain_a_hyphen_in_a_later_segment(self):
        self.assertRegex("engine.melee-thf", i18n.KEY_RE)
        self.assertNotRegex("Engine.melee", i18n.KEY_RE)
        self.assertEqual(validate(self.reps["melee"], self.schema), [])


class TestReasonNameWithNewline(unittest.TestCase):
    def test_newline_in_build_name_never_leaks(self):
        from service.report import reason_message
        for t in ("engine melee-thf (melee) contradicts the build name ('a\nSecret' says caster)",
                  "engine x (caster) contradicts the build name ('a\nSecret' says weird)"):
            m = reason_message(t)
            self.assertNotIn("Secret", str(getattr(m, "params", "")) + (m if isinstance(m, str) else ""))


if __name__ == "__main__":
    unittest.main()
