"""infra/build_artifact.py (INFRA-6a), exercised on a tiny fake checkout: no cache build, no network, no real data touched."""
import contextlib
import gzip
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.infra.helpers import INFRA, REPO

sys.path.insert(0, str(INFRA))
import build_artifact as ba  # noqa: E402

MANIFEST = json.loads((INFRA / "artifact-manifest.json").read_text())
CACHE = [f"c{i:02d}.json" for i in range(18)]
STUB_WORKER = '''import json, sys
if "--describe" in sys.argv:
    print(json.dumps({"engine_version": "e1", "data_version": {"x": 1}, "schema": {"report": "1.3", "compare": "1.3"},
                      "scenarios": ["P0"], "engines": ["caster"], "roles": ["melee"]}))
elif "--selfcheck-only" in sys.argv:
    print("selfcheck ok")
'''


def fake_repo(root: Path) -> Path:
    for d in MANIFEST["code_dirs"]:
        (root / d).mkdir(parents=True)
        (root / d / "__init__.py").write_text("")
        (root / d / "tests").mkdir()
        (root / d / "tests" / "t.py").write_text("x")
    (root / "worker" / "worker_main.py").write_text(STUB_WORKER)
    for f in MANIFEST["code_files"]:
        (root / f).write_text("x = 1\n")
    (root / "data").mkdir()
    for f in MANIFEST["data_files"]:
        (root / "data" / f).write_text("{}")
    for d in MANIFEST["data_dirs"]:
        (root / "data" / d).mkdir()
        (root / "data" / d / "a.json").write_text("{}")
    (root / "data" / "game-updates.json").write_text(json.dumps({"updates": [
        {"number": "81.4", "date": "2026-10-07"}, {"number": "82.1", "date": "2026-11-04"}, {"number": "82", "date": "2026-10-14"}]}))
    (root / "data" / "DATA-VERSION.json").write_text(json.dumps({"refreshed_on": "2026-11-18"}))
    (root / "infra" / "health").mkdir(parents=True)
    (root / "infra" / "health" / "fixture.DDOBuild").write_text("<default/>")
    (root / "data" / "ddobuilder").mkdir()
    (root / "data" / "ddobuilder" / "x.xml").write_text("<x/>")
    (root / "tools").mkdir()
    (root / "tools" / "ddobuilder.sha").write_text("27b87a15f12ab0a5071ad908afb22536e31e049b\n")
    return root


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.tmp = Path(tempfile.mkdtemp(prefix="art-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = fake_repo(self.tmp / "repo")
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        for n in CACHE:
            (self.cache / n).write_text('{"a": 1}')
        (self.cache / "generate").mkdir()
        (self.cache / "generate" / "kb.json").write_text("{}")
        self.fixture = self.tmp / "fixture.DDOBuild"
        self.fixture.write_text("<build/>")
        self.out = self.tmp / "out"

    def args(self, **over):
        a = dict(repo=str(self.repo), out_dir=str(self.out), release_id="rel-1", cache_from=str(self.cache), ddobuilder_dir=None, fetch=False,
                 fixture=str(self.fixture), extra_json=None, python=sys.executable, built_at="2026-11-21T00:00:00Z", skip_selfcheck=False)
        a.update(over)
        return SimpleNamespace(**a)

    def members(self, tarball: Path):
        with tarfile.open(tarball) as t:
            return {m.name: m for m in t.getmembers()}


class Build(Base):
    def test_builds_a_tarball_and_checksum_with_a_valid_release_json(self):
        out = ba.build(self.args())
        self.assertEqual(out.name, "hearthgauge-rel-1.tar.gz")
        digest = hashlib.sha256(out.read_bytes()).hexdigest()
        self.assertEqual(out.with_name(out.name + ".sha256").read_text(), f"{digest}  {out.name}\n")
        with tarfile.open(out) as t:
            rel = json.load(t.extractfile("hearthgauge-rel-1/RELEASE.json"))
        self.assertEqual(ba.validate_release(rel), [])
        self.assertEqual(rel["release_id"], "rel-1")
        self.assertEqual(rel["cache_files"], CACHE)
        self.assertEqual(rel["ddobuilder_sha"], "27b87a15f12ab0a5071ad908afb22536e31e049b")
        self.assertEqual(rel["fixture_sha256"], hashlib.sha256(b"<build/>").hexdigest())
        self.assertEqual(rel["schema_versions"], rel["schema"])
        self.assertEqual(rel["engine_version"], "e1")

    def test_tree_has_no_builder_data_no_generate_no_tests_and_the_18_cache_files(self):
        names = set(self.members(ba.build(self.args())))
        top = "hearthgauge-rel-1/"
        self.assertFalse([n for n in names if "ddobuilder" in n or "/cache/generate" in n or "/tests" in n or "/data/builds" in n])
        self.assertEqual(sorted(n[len(top + "data/cache/"):] for n in names if n.startswith(top + "data/cache/") and n.endswith(".json")), CACHE)
        for want in ("worker/worker_main.py", "gateway/__init__.py", "ddodata.py", "health/fixture.DDOBuild", "data/anchors.json", "data/actives/a.json"):
            self.assertIn(top + want, names)

    def test_the_workbench_builds_ship_and_data_builds_never_does(self):
        (self.repo / "data" / "builds").mkdir()
        (self.repo / "data" / "builds" / "aaaaaaaa.json").write_text("{}")
        (self.repo / "data" / "bench-builds").mkdir()
        (self.repo / "data" / "bench-builds" / "aaaaaaaa.json").write_text("{}")
        (self.repo / "web" / "src" / "samples").mkdir(parents=True)
        (self.repo / "web" / "src" / "samples" / "index.json").write_text("[]")
        names = set(self.members(ba.build(self.args())))
        top = "hearthgauge-rel-1/"
        self.assertIn(top + "data/bench-builds/aaaaaaaa.json", names)
        self.assertIn(top + "web/src/samples/index.json", names)
        self.assertNotIn(top + "data" "/builds/aaaaaaaa.json", names)
        self.assertIn("data/builds", MANIFEST["never_in_artifact"])

    def test_a_checkout_without_the_workbench_folders_still_builds_and_says_so(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            names = set(self.members(ba.build(self.args())))
        self.assertFalse([n for n in names if "bench-builds" in n or "/web/src/samples" in n])
        self.assertIn("data/bench-builds is not in", err.getvalue())
        self.assertIn("Fix:", err.getvalue())

    def test_bytecode_is_prebuilt_and_pycache_of_the_source_is_not_copied(self):
        (self.repo / "gateway" / "__pycache__").mkdir()
        (self.repo / "gateway" / "__pycache__" / "stale.pyc").write_bytes(b"old")
        names = set(self.members(ba.build(self.args())))
        self.assertNotIn("hearthgauge-rel-1/gateway/__pycache__/stale.pyc", names)
        self.assertTrue([n for n in names if n.startswith("hearthgauge-rel-1/gateway/__pycache__/__init__")])

    def test_two_builds_are_byte_identical(self):
        a = ba.build(self.args(out_dir=str(self.tmp / "o1")))
        b = ba.build(self.args(out_dir=str(self.tmp / "o2")))
        self.assertEqual(a.read_bytes(), b.read_bytes())
        with gzip.open(a) as g:
            self.assertTrue(g.read(10))

    def test_entries_are_normalised(self):
        for m in self.members(ba.build(self.args())).values():
            self.assertEqual((m.mtime, m.uid, m.gid, m.uname), (0, 0, 0, "root"), m.name)
            self.assertIn(m.mode, (0o644, 0o755), m.name)

    def test_the_repository_is_not_modified_and_no_cache_is_written_there(self):
        before = sorted(str(p.relative_to(self.repo)) for p in self.repo.rglob("*") if "__pycache__" not in p.parts)
        ba.build(self.args())
        after = sorted(str(p.relative_to(self.repo)) for p in self.repo.rglob("*") if "__pycache__" not in p.parts)
        self.assertEqual(before, after)

    def test_default_release_id_has_date_git_and_upstream_prefix(self):
        rid = ba.default_release_id(self.repo, "27b87a15f12ab0a5071ad908afb22536e31e049b")
        self.assertRegex(rid, r"^\d{8}-(nogit|[0-9a-f]{9})-27b87a1$")

    def test_bad_release_id_is_refused_with_a_fix(self):
        with self.assertRaises(ba.BuildError) as cm:
            ba.build(self.args(release_id="../evil"))
        self.assertTrue(cm.exception.fix)

    def test_failing_selfcheck_aborts_before_any_output(self):
        (self.repo / "worker" / "worker_main.py").write_text(STUB_WORKER.replace('print("selfcheck ok")', 'print("error x Fix: y"); sys.exit(78)'))
        with self.assertRaises(ba.BuildError) as cm:
            ba.build(self.args())
        self.assertIn("self-check", cm.exception.message)
        self.assertFalse(self.out.exists() and list(self.out.iterdir()))

    def test_extra_json_fields_are_merged_and_validated(self):
        extra = self.tmp / "extra.json"
        extra.write_text(json.dumps({"freeze_id": "f1", "freshness_inputs": {"a": 1}}))
        out = ba.build(self.args(extra_json=str(extra)))
        with tarfile.open(out) as t:
            rel = json.load(t.extractfile("hearthgauge-rel-1/RELEASE.json"))
        self.assertEqual((rel["freeze_id"], rel["freshness_inputs"]), ("f1", {"a": 1}))

    def test_cli_prints_error_and_fix_and_exits_1(self):
        rc = ba.main(["--repo", str(self.repo), "--out-dir", str(self.out), "--cache-from", str(self.tmp / "nope"), "--fixture", str(self.fixture)])
        self.assertEqual(rc, 1)


class DirtyTree(Base):
    """A git checkout with uncommitted changes is refused unless --allow-dirty; the build then marks RELEASE.json."""

    def git(self, *a):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=t@example.org", "-c", "user.name=t", *a], check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def release(self, out):
        with tarfile.open(out) as t:
            return json.load(t.extractfile("hearthgauge-rel-1/RELEASE.json"))

    def test_a_clean_checkout_builds_and_has_no_dirty_mark(self):
        self.assertNotIn("dirty", self.release(ba.build(self.args())))

    def test_a_modified_file_is_refused_with_a_fix_before_any_output(self):
        (self.repo / "gateway" / "__init__.py").write_text("changed = True\n")
        with self.assertRaises(ba.BuildError) as cm:
            ba.build(self.args())
        self.assertIn("not clean", cm.exception.message)
        self.assertIn("--allow-dirty", cm.exception.fix)
        self.assertFalse(self.out.exists() and list(self.out.glob("*.tar.gz")))

    def test_an_untracked_file_is_refused_too(self):
        (self.repo / "stray.py").write_text("x = 1\n")
        with self.assertRaises(ba.BuildError):
            ba.build(self.args())

    def test_allow_dirty_builds_and_marks_the_release(self):
        (self.repo / "gateway" / "__init__.py").write_text("changed = True\n")
        rel = self.release(ba.build(self.args(allow_dirty=True)))
        self.assertIs(rel["dirty"], True)
        self.assertEqual(ba.validate_release(rel), [])


class Refusals(Base):
    def test_cache_with_the_wrong_number_of_files(self):
        (self.cache / "c17.json").unlink()
        with self.assertRaises(ba.BuildError) as cm:
            ba.build(self.args())
        self.assertIn("expected 18", cm.exception.message)

    def test_empty_cache_file(self):
        (self.cache / "c03.json").write_text("")
        with self.assertRaises(ba.BuildError):
            ba.build(self.args())

    def test_release_carries_game_updates_and_i18n_and_computed_fields(self):
        out = ba.build(self.args())
        names = set(self.members(out))
        for want in ("data/game-updates.json", "data/i18n/a.json", "data/DATA-VERSION.json"):
            self.assertIn("hearthgauge-rel-1/" + want, names)
        with tarfile.open(out) as t:
            rel = json.load(t.extractfile("hearthgauge-rel-1/RELEASE.json"))
        self.assertEqual(rel["latest_game_update"], "82.1")
        self.assertEqual(rel["refreshed_on"], "2026-11-18")
        self.assertIsNone(rel["freeze_id"])

    def test_extra_json_wins_over_computed_fields(self):
        extra = self.tmp / "extra.json"
        extra.write_text(json.dumps({"latest_game_update": "99"}))
        with tarfile.open(ba.build(self.args(extra_json=str(extra)))) as t:
            self.assertEqual(json.load(t.extractfile("hearthgauge-rel-1/RELEASE.json"))["latest_game_update"], "99")

    def test_fixture_defaults_to_the_one_in_the_checkout(self):
        out = ba.build(self.args(fixture=None))
        with tarfile.open(out) as t:
            rel = json.load(t.extractfile("hearthgauge-rel-1/RELEASE.json"))
            self.assertEqual(t.extractfile("hearthgauge-rel-1/health/fixture.DDOBuild").read(), b"<default/>")
        self.assertEqual(rel["fixture_sha256"], hashlib.sha256(b"<default/>").hexdigest())

    def test_the_real_checkout_fixture_is_a_copy_of_the_synthetic_melee_build(self):
        real = Path(__file__).resolve().parents[2]
        self.assertEqual((real / "infra/health/fixture.DDOBuild").read_bytes(),
                         (real / "tests/engine/fixtures/synthetic/synthetic-melee.DDOBuild").read_bytes())

    def test_missing_fixture(self):
        with self.assertRaises(ba.BuildError) as cm:
            ba.build(self.args(fixture=str(self.tmp / "none")))
        self.assertIn("--fixture", cm.exception.fix)

    def test_neither_cache_nor_builder_dir(self):
        with self.assertRaises(ba.BuildError):
            ba.build(self.args(cache_from=None))

    def test_output_inside_a_git_work_tree(self):
        (self.tmp / "work").mkdir()
        (self.tmp / "work" / ".git").write_text("gitdir: x")
        with self.assertRaises(ba.BuildError) as cm:
            ba.build(self.args(out_dir=str(self.tmp / "work" / "releases")))
        self.assertIn("git work tree", cm.exception.message)

    def test_output_in_a_directory_a_public_workflow_uploads(self):
        wf = self.repo / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "release.yml").write_text("jobs:\n  r:\n    steps:\n      - uses: actions/upload-artifact@v4\n        with:\n          path: dist\n")
        # the fake repo itself has no .git, so only the workflow rule can fire
        with self.assertRaises(ba.BuildError) as cm:
            ba.check_output_dir(self.repo / "dist" / "inner", self.repo)
        self.assertIn("public workflow", cm.exception.message)
        ba.check_output_dir(self.tmp / "elsewhere", self.repo)

    def test_workflow_upload_paths_keep_absolute_dotted_and_parent_paths(self):
        wf = self.repo / ".github" / "workflows"
        wf.mkdir(parents=True)
        body = "jobs:\n  r:\n    steps:\n      - uses: actions/upload-artifact@v4\n        with:\n          path: %s\n"
        cases = {"/abs/up": Path("/abs/up"), "../up": (self.repo / "../up").resolve(), ".hidden/x": (self.repo / ".hidden" / "x").resolve(),
                 "./dist": (self.repo / "dist").resolve(), ".": self.repo.resolve()}
        for raw, want in cases.items():
            (wf / "release.yml").write_text(body % raw)
            self.assertEqual(ba.workflow_upload_paths(self.repo), [want], raw)

    def test_a_symlink_in_the_tree_is_refused(self):
        tree = self.tmp / "t"
        tree.mkdir()
        (tree / "real").write_text("x")
        (tree / "link").symlink_to(tree / "real")
        with self.assertRaises(ba.BuildError):
            ba.write_tarball(tree, self.tmp / "x.tar.gz", "top")

    def test_forbidden_paths_cannot_slip_in_through_the_manifest(self):
        bad = dict(MANIFEST, data_dirs=MANIFEST["data_dirs"] + ["ddobuilder"])
        with self.assertRaises(ba.BuildError) as cm:
            ba.assemble(self.repo, self.tmp / "tree", bad, self.cache, self.fixture)
        self.assertIn("data/ddobuilder", cm.exception.message)

    def test_default_output_is_private_and_never_uploads(self):
        src = (INFRA / "build_artifact.py").read_text()
        self.assertIn('default="~/hearthgauge-releases"', src)
        for word in ("requests", "urllib", "http.client", "upload(", "gh release", "scp "):
            self.assertNotIn(word, src)


class ReleaseSchema(unittest.TestCase):
    def good(self):
        return ba.make_release({"engine_version": "e", "data_version": {}, "schema": {"report": "1", "compare": "1"}, "scenarios": ["a"],
                                "engines": ["b"], "roles": ["c"]}, release_id="r", built_at="t", cache_files=CACHE, health_fixture="health/f",
                               artifact_sha256="a" * 64, fixture_sha256="b" * 64, ddobuilder_sha="s")

    def test_good(self):
        self.assertEqual(ba.validate_release(self.good()), [])

    def test_each_defect_is_reported(self):
        for mutate, frag in ((lambda r: r.pop("release_id"), "missing key release_id"), (lambda r: r.update(engine_version=None), "engine_version is null"),
                             (lambda r: r.update(artifact_sha256="XYZ"), "artifact_sha256"), (lambda r: r.update(schema={"report": "1"}), "schema must"),
                             (lambda r: r.update(schema_versions={}), "schema_versions"), (lambda r: r.update(cache_files=CACHE[:17]), "exactly 18"),
                             (lambda r: r.update(roles=[]), "roles"), (lambda r: r.update(freshness_inputs=[1]), "freshness_inputs")):
            r = self.good()
            mutate(r)
            self.assertTrue(any(frag in p for p in ba.validate_release(r)), frag)

    def test_nullable_fields_may_be_null(self):
        r = self.good()
        for k in ba.NULLABLE:
            r[k] = None
        self.assertEqual(ba.validate_release(r), [])

    def test_gateway_loads_a_release_json_written_by_the_builder(self):
        from gateway.config import load_release
        d = Path(tempfile.mkdtemp(prefix="rel-"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "RELEASE.json").write_text(json.dumps(self.good()))
        rel = load_release(str(d))
        self.assertEqual((rel.release_id, rel.engine_version), ("r", "e"))


class RealCheckout(unittest.TestCase):
    """The manifest must describe files that exist in this checkout (nothing is copied or executed)."""

    def test_manifest_paths_exist(self):
        for d in MANIFEST["code_dirs"]:
            self.assertTrue((REPO / d).is_dir(), d)
        for f in MANIFEST["code_files"]:
            self.assertTrue((REPO / f).is_file(), f)
        for f in MANIFEST["data_files"]:
            self.assertTrue((REPO / "data" / f).is_file(), f)
        for d in MANIFEST["data_dirs"]:
            self.assertTrue((REPO / "data" / d).is_dir(), d)
        for d in MANIFEST["optional_tree_dirs"]:                  # the example builds; the public copy has them too
            self.assertTrue((REPO / d / "index.json").is_file(), d)

    def test_entry_scripts_the_builder_and_units_use_exist(self):
        self.assertTrue((REPO / "worker" / "worker_main.py").is_file())
        self.assertTrue((REPO / "tools" / "ddobuilder.sha").is_file())

    def test_real_cache_has_the_expected_18_files_when_present(self):
        cache = REPO / "data" / "cache"
        if not cache.is_dir():
            self.skipTest("no data/cache in this checkout")
        names = {p.name for p in cache.glob("*.json")} - {"spell_slots.json"}       # written by the setup of the public copy only (ddoengine/spells/tables.py)
        self.assertEqual(len(names), MANIFEST["cache_file_count"])

    def test_never_in_artifact_is_consistent_with_the_api_baseline_tree(self):
        sys.path.insert(0, str(REPO / "tools"))
        import api_baseline
        self.assertEqual(sorted(api_baseline.ABSENT), sorted(MANIFEST["never_in_artifact"]))
        self.assertEqual(sorted(api_baseline.DATA_FILES), sorted(MANIFEST["data_files"]))
        self.assertEqual(sorted(api_baseline.DATA_DIRS), sorted(MANIFEST["data_dirs"]))


if __name__ == "__main__":
    unittest.main()
