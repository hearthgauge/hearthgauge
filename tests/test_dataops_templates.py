"""Tests of the issue forms, labels and chooser config of tools/dataops/github (DATAOPS-8) and of their checker.

Run: python3 -m unittest tests.test_dataops_templates
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "dataops"))

import check_templates as ct  # noqa: E402

SRC = ct.DEFAULT_DIR


class TestSchemaCheck(unittest.TestCase):
    def copy(self):
        d = Path(tempfile.mkdtemp())
        shutil.copytree(SRC, d / "github")
        self.addCleanup(shutil.rmtree, d)
        return d / "github"

    def test_shipped_templates_pass(self):
        self.assertEqual(ct.check_dir(SRC), [])

    def test_five_forms_and_a_config(self):
        names = {p.name for p in (SRC / "ISSUE_TEMPLATE").glob("*.yml")}
        self.assertEqual(names, set(ct.FORMS) | {"config.yml"})

    def test_wrong_number_form_has_exactly_the_agreed_field_ids(self):
        doc = ct.parse_yaml((SRC / "ISSUE_TEMPLATE" / "wrong-number.yml").read_text(encoding="utf-8"))
        ids = [i["id"] for i in doc["body"] if i["type"] != "markdown"]
        self.assertEqual(ids, ["result_link", "tool_numbers", "ingame_value", "where_seen", "game_update", "build_file", "screenshot", "consent"])
        self.assertEqual(doc["title"], "[wrong number] ")
        self.assertEqual(doc["labels"], ["wrong-number"])
        self.assertIn("Issues are public", doc["body"][0]["attributes"]["value"])

    def test_renamed_field_id_fails(self):
        d = self.copy()
        p = d / "ISSUE_TEMPLATE" / "wrong-number.yml"
        p.write_text(p.read_text().replace("id: result_link", "id: link"))
        self.assertTrue(any("front end expects" in x for x in ct.check_dir(d)))

    def test_required_flag_removed_fails(self):
        d = self.copy()
        p = d / "ISSUE_TEMPLATE" / "wrong-number.yml"
        p.write_text(p.read_text().replace("required: true\n  - type: textarea\n    id: tool_numbers", "required: false\n  - type: textarea\n    id: tool_numbers"))
        self.assertTrue(any("required fields" in x for x in ct.check_dir(d)))

    def test_unknown_label_duplicate_id_and_bad_type_fail(self):
        d = self.copy()
        p = d / "ISSUE_TEMPLATE" / "bug.yml"
        t = p.read_text()
        p.write_text(t.replace("  - bug", "  - not-a-label").replace("id: browser", "id: request_id").replace("type: textarea", "type: widget", 1))
        probs = " | ".join(ct.check_dir(d))
        self.assertIn("not in labels.yml", probs)
        self.assertIn("duplicate id", probs)
        self.assertIn("unknown type", probs)

    def test_blank_issues_must_stay_off(self):
        d = self.copy()
        p = d / "ISSUE_TEMPLATE" / "config.yml"
        p.write_text(p.read_text().replace("blank_issues_enabled: false", "blank_issues_enabled: true"))
        self.assertTrue(any("blank_issues_enabled" in x for x in ct.check_dir(d)))

    def test_missing_label_and_bad_color_fail(self):
        d = self.copy()
        p = d / "labels.yml"
        p.write_text(p.read_text().replace('"d73a4a"', '"zz"'))
        self.assertTrue(any("color" in x for x in ct.check_dir(d)))
        p.write_text(p.read_text().split("- name: bug")[0])
        self.assertTrue(any("missing label bug" in x for x in ct.check_dir(d)))

    def test_extra_form_is_refused(self):
        d = self.copy()
        shutil.copy(d / "ISSUE_TEMPLATE" / "bug.yml", d / "ISSUE_TEMPLATE" / "sixth.yml")
        self.assertTrue(any("not one of the five forms" in x for x in ct.check_dir(d)))

    def test_no_placeholder_for_a_name_with_ddo_or_sim(self):
        for p in SRC.rglob("*.yml"):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("Sim ", text)
            self.assertNotRegex(text, r"@[A-Za-z]")


class TestYamlSubset(unittest.TestCase):
    def test_matches_pyyaml_when_installed(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        for p in list(SRC.rglob("*.yml")):
            text = p.read_text(encoding="utf-8")
            self.assertEqual(ct.parse_yaml(text), yaml.safe_load(text), p.name)

    def test_refuses_what_it_does_not_read(self):
        for bad in ("a: {b: 1}", "a: &x 1", "a: [1, 2", "a: 'open", "a:\n  b: 1\n  b: 2"):
            with self.assertRaises(ct.YamlError, msg=bad):
                ct.parse_yaml(bad)

    def test_small_documents(self):
        self.assertEqual(ct.parse_yaml("a: 1\nb:\n  - x\n  - y: 2\n    z: 3\nc: |\n  hi\n  there\n"),
                         {"a": 1, "b": ["x", {"y": 2, "z": 3}], "c": "hi\nthere\n"})


class TestPrefill(unittest.TestCase):
    def test_query_uses_the_template_and_the_field_ids(self):
        q = ct.prefill_query({"result_link": "abc 123", "game_update": "82.1"})
        parsed = parse_qs(q)
        self.assertEqual(parsed["template"], ["wrong-number.yml"])
        self.assertEqual(parsed["result_link"], ["abc 123"])
        self.assertEqual(parsed["game_update"], ["82.1"])

    def test_unknown_field_is_refused(self):
        with self.assertRaises(ValueError) as cm:
            ct.prefill_query({"result": "x"})
        self.assertIn("Fix:", str(cm.exception))


class TestSyncLabelsScript(unittest.TestCase):
    def test_dry_run_prints_every_label_and_calls_nothing(self):
        r = subprocess.run(["bash", str(SRC / "sync_labels.sh"), "--dry-run"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("label: "), 9)
        self.assertIn("label: wrong-number #d73a4a", r.stdout)


if __name__ == "__main__":
    unittest.main()
