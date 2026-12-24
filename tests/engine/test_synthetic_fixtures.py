"""REPO-20: the four synthetic public fixtures (``tests/engine/fixtures/synthetic/``).

Run: ``python3 -m unittest tests.engine.test_synthetic_fixtures``

* every fixture imports without an unmapped name, is legal, and its report validates against the report schema;
* the report equals the committed golden (``synthetic-<name>.report.json``; regenerate with
  ``python3 tests/engine/fixtures/synthetic/generate.py --goldens`` and list the change in the commit);
* the report computed in a MINIMAL release tree (``ddoengine/``, ``service/``, the cache files and the small data files the report
  path reads, read-only, no ``data/ddobuilder``) is byte-identical to the report computed in the full tree;
* none of the fixtures has the content of a community build (no shared name, note or file hash).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ddoengine import ddobuild_import, legal
from service import load_build, load_schema, report, validate

ROOT = Path(__file__).resolve().parent.parent.parent
SYN = ROOT / "tests" / "engine" / "fixtures" / "synthetic"
COMMUNITY = ROOT / "tests" / "engine" / "fixtures" / "ddo-builds"
NAMES = ("melee", "caster", "handwraps", "fullgear")


_EV = re.compile(r'"engine_version": "[0-9a-f]{16}"')


def golden_text(text: str) -> str:
    """Report text with engine_version masked: it hashes data/cache/meta.json, whose build time differs on each machine that built the cache."""
    return _EV.sub('"engine_version": "<masked>"', text)
#: small ``data/`` files and folders the report path reads (found with an ``open`` audit hook on 2026-11-21, plus the game-update ledger of schema 1.3).
DATA_FILES = ["DATA-VERSION.json", "anchors.json", "sources.json", "data-corrections.json", "gear-aliases.json", "items-extra.json", "gear-reference-kits.json",
              "game-updates.json"]       # game-updates.json: the freshness stamp of the report (API-16) reads the ledger
DATA_DIRS = ["actives", "spells", "sustain", "i18n", "targets", "calibration"]       # i18n: the English message catalogue (API-14); targets: the P_played headline scenario loads a target profile; calibration + gear-reference-kits.json: hashed by score.data_fingerprint (ENGINE_DATA_FILES), so the minimal tree must carry them to stamp like the full tree (loop 88)
CHILD = ("import sys, json; sys.path.insert(0, sys.argv[1]); from service import load_build, report\n"
         "rep = report(load_build(open(sys.argv[2], 'rb').read()))\n"
         "sys.stdout.write(json.dumps(rep, indent=1, sort_keys=True, ensure_ascii=False) + '\\n')\n")


def fixture(name: str) -> Path:
    return SYN / f"synthetic-{name}.DDOBuild"


class TestFixtures(unittest.TestCase):
    def test_four_fixtures_and_goldens_exist(self):
        for n in NAMES:
            self.assertTrue(fixture(n).is_file(), n)
            self.assertTrue((SYN / f"synthetic-{n}.report.json").is_file(), n)

    def test_import_is_clean_and_legal(self):
        for n in NAMES:
            with self.subTest(n):
                b = ddobuild_import.load(fixture(n))
                self.assertEqual(b.warnings, [])
                for cat, v in b.raw["import_report"].items():
                    self.assertEqual(v["unmapped"], {}, cat)
                    self.assertEqual(v["approx"], {}, cat)
                self.assertEqual([p for p in b.raw["gear_provenance"] if p["source"] != "cache"], [])
                self.assertEqual(legal.check(b, at_level=b.level)["errors"], [])
                self.assertEqual(legal.check_gear(b)["errors"], [])
                self.assertEqual(legal.check_gear(b)["warnings"], [])

    def test_report_validates_and_equals_the_golden(self):
        schema = load_schema("report")
        for n in NAMES:
            with self.subTest(n):
                rep = report(load_build(fixture(n).read_bytes()))
                self.assertEqual(validate(rep, schema), [])
                self.assertTrue(rep["scored"])
                text = json.dumps(rep, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
                self.assertEqual(golden_text(text), golden_text((SYN / f"synthetic-{n}.report.json").read_text(encoding="utf-8")))

    def test_engines_cover_melee_caster_and_bow(self):
        engines = {n: report(load_build(fixture(n).read_bytes()))["engine"]["value"] for n in NAMES}
        self.assertEqual(engines["caster"], "caster")
        self.assertEqual(engines["fullgear"], "bow")
        self.assertEqual(engines["melee"], "melee-thf")
        self.assertEqual(engines["handwraps"], "handwraps")
        self.assertEqual(len(set(engines.values())), 4)

    def test_no_community_content(self):
        community = {hashlib.sha256(p.read_bytes()).hexdigest() for p in COMMUNITY.glob("*.DDOBuild")} if COMMUNITY.is_dir() else set()
        names = set()
        for p in COMMUNITY.glob("*.DDOBuild") if COMMUNITY.is_dir() else ():
            names |= set(re.findall(r"<Name>([^<]+)</Name>", p.read_text(encoding="utf-8")))
        for n in NAMES:
            raw = fixture(n).read_bytes()
            self.assertNotIn(hashlib.sha256(raw).hexdigest(), community)
            text = raw.decode("utf-8")
            self.assertIn("Synthetic", text)
            self.assertNotIn("<Notes>", text)           # no free-text note of a player
            life = re.search(r"<Life>\s*<Name>([^<]+)</Name>", text).group(1)
            self.assertTrue(life.startswith("Synthetic "), life)
            self.assertNotIn(life, names)


class TestMinimalTree(unittest.TestCase):
    """The service answers byte-identically from a minimal, read-only release tree."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="synthetic-tree-"))
        t = cls.tmp
        for pkg in ("ddoengine", "service"):
            shutil.copytree(ROOT / pkg, t / pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "NOTES-*.md", "*.md"))
        shutil.copy2(ROOT / "ddodata.py", t / "ddodata.py")
        (t / "data" / "cache").mkdir(parents=True)
        for p in sorted((ROOT / "data" / "cache").glob("*.json")):
            shutil.copy2(p, t / "data" / "cache" / p.name)
        for name in DATA_FILES:
            shutil.copy2(ROOT / "data" / name, t / "data" / name)
        for d in DATA_DIRS:
            shutil.copytree(ROOT / "data" / d, t / "data" / d)
        for dirpath, dirs, files in os.walk(t):          # read-only: any write attempt (a silent cache rebuild) fails loudly
            for f in files:
                os.chmod(os.path.join(dirpath, f), stat.S_IRUSR)
            for d in dirs:
                os.chmod(os.path.join(dirpath, d), stat.S_IRUSR | stat.S_IXUSR)

    @classmethod
    def tearDownClass(cls):
        for dirpath, dirs, files in os.walk(cls.tmp):
            os.chmod(dirpath, stat.S_IRWXU)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_child(self, tree: Path, name: str) -> bytes:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        res = subprocess.run([sys.executable, "-I", "-B", "-c", CHILD, str(tree), str(fixture(name))], capture_output=True, env=env, timeout=300)
        self.assertEqual(res.returncode, 0, res.stderr.decode()[-600:])
        return res.stdout

    def test_minimal_tree_has_no_builder_data(self):
        self.assertFalse((self.tmp / "data" / "ddobuilder").exists())
        self.assertFalse((self.tmp / "data" / "builds").exists())

    def test_byte_identical_to_the_full_tree(self):
        for n in NAMES:
            with self.subTest(n):
                full = self.run_child(ROOT, n)
                mini = self.run_child(self.tmp, n)
                self.assertEqual(hashlib.sha256(full).hexdigest(), hashlib.sha256(mini).hexdigest())
                self.assertEqual(full, mini)
                self.assertEqual(golden_text(full.decode("utf-8")), golden_text((SYN / f"synthetic-{n}.report.json").read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
