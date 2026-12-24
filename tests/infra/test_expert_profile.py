"""The ``expert`` profile (Release 0, read-only MCP host): artifact packing, dry run, and deploy.sh --profile expert against a fake root, a fake systemctl and a
fake curl. Never touches a real host. Tiny fake checkout, no cache build, no network."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.infra.helpers import INFRA
from tests.infra.test_artifact import CACHE, fake_repo
from tests.infra.test_deploy import make_exec, unlock_and_remove

sys.path.insert(0, str(INFRA))
import build_artifact as ba  # noqa: E402

DEPLOY = INFRA / "deploy.sh"
MANIFEST = json.loads((INFRA / "artifact-manifest.json").read_text())
EXPERT = MANIFEST["profiles"]["expert"]
FORBIDDEN = ["data/ddobuilder", "data/cache/generate", "data/builds", "data/forum", "data/gdocs", "data/wiki", "data/annotations", "research/round7/inbox"]

FAKE_SYSTEMCTL = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
case "$1 $2" in
  "is-active hearthgauge-expert") echo active ;;
  "show hearthgauge-expert") echo "Sat 2026-11-21 10:00:00 UTC" ;;
esac
exit 0
"""
FAKE_CURL = """#!/usr/bin/env bash
echo "$*" >> "${FAKE_CURL_LOG:-/dev/null}"
id="$(basename "$(readlink "$HEARTHGAUGE_EXPERT_ROOT/current")")"
grep -qxF "$id" "$FAKE_BAD_HEALTH" 2>/dev/null && exit 22
for a; do u="$a"; done
case "$u" in
  */healthz) echo '{"ok": true, "profile": "readonly"}' ;;
esac
"""


def expert_repo(root: Path) -> Path:
    fake_repo(root)
    (root / "ddoagent" / "eval").mkdir(parents=True)
    (root / "ddoagent" / "eval" / "run_eval.py").write_text("x = 1\n")
    (root / "ddoagent" / "prompts").mkdir()
    (root / "ddoagent" / "prompts" / "system.md").write_text("prompt")
    (root / "ddoagent" / "NOTES-tools.md").write_text("notes")
    (root / "ddoagent" / "mcp_http.py").write_text("x = 2\n")
    (root / "web" / "kb" / "builds").mkdir(parents=True)
    (root / "web" / "kb" / "index.json").write_text('{"builds": []}')
    (root / "web" / "kb" / "meta.json").write_text("{}")
    (root / "web" / "kb" / "builds" / "11111111.json").write_text("{}")
    for forbidden in FORBIDDEN:                     # raw corpora next to the code: none of them may travel
        d = root / forbidden
        d.mkdir(parents=True, exist_ok=True)
        (d / "secret.json").write_text("{}")
    return root


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.tmp = Path(tempfile.mkdtemp(prefix="expert-"))
        self.addCleanup(unlock_and_remove, self.tmp)
        self.repo = expert_repo(self.tmp / "repo")
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        for n in CACHE:
            (self.cache / n).write_text('{"a": 1}')
        self.fixture = self.tmp / "fixture.DDOBuild"
        self.fixture.write_text("<build/>")
        self.out = self.tmp / "out"

    def args(self, **over):
        a = dict(repo=str(self.repo), out_dir=str(self.out), release_id="rel-1", cache_from=str(self.cache), ddobuilder_dir=None, fetch=False,
                 fixture=str(self.fixture), extra_json=None, python=sys.executable, built_at="2026-11-21T00:00:00Z", skip_selfcheck=False,
                 profile="expert")
        a.update(over)
        return SimpleNamespace(**a)

    def names(self, tarball: Path) -> set:
        with tarfile.open(tarball) as t:
            return {m.name for m in t.getmembers()}


class Manifest(unittest.TestCase):
    def test_expert_adds_ddoagent_and_web_kb_and_extends_the_never_list(self):
        m = ba.load_manifest(profile="expert")
        self.assertIn("ddoagent", m["profile_code_dirs"])
        self.assertEqual(m["tree_dirs"], ["web/kb"])
        self.assertEqual(m["archive_prefix"], "hearthgauge-expert-")
        for f in FORBIDDEN:
            self.assertIn(f, m["never_in_artifact"])

    def test_release_profile_is_unchanged(self):
        m = ba.load_manifest()
        self.assertEqual((m["profile_code_dirs"], m["tree_dirs"], m["archive_prefix"]), ([], [], "hearthgauge-"))
        self.assertEqual(m["never_in_artifact"], MANIFEST["never_in_artifact"])
        self.assertNotIn("ddoagent", m["code_dirs"])

    def test_unknown_profile_is_refused(self):
        with self.assertRaises(ba.BuildError):
            ba.load_manifest(profile="nope")

    def test_never_list_has_no_overlap_with_what_is_packed(self):
        m = ba.load_manifest(profile="expert")
        packed = m["code_dirs"] + m["profile_code_dirs"] + m["code_files"] + [f"data/{x}" for x in m["data_files"] + m["data_dirs"]] + m["tree_dirs"]
        for bad in m["never_in_artifact"]:
            for p in packed:
                self.assertFalse(bad == p or bad.startswith(p + "/") or p.startswith(bad + "/"), (bad, p))


class Build(Base):
    def test_expert_archive_has_ddoagent_and_kb_and_none_of_the_forbidden_paths(self):
        out = ba.build(self.args())
        self.assertEqual(out.name, "hearthgauge-expert-rel-1.tar.gz")
        names = self.names(out)
        top = "hearthgauge-expert-rel-1/"
        for want in ("ddoagent/mcp_http.py", "web/kb/index.json", "web/kb/meta.json", "web/kb/builds/11111111.json", "worker/worker_main.py",
                     "service/__init__.py", "RELEASE.json"):
            self.assertIn(top + want, names)
        for bad in FORBIDDEN:
            self.assertFalse([n for n in names if n.startswith(top + bad)], bad)
        self.assertFalse([n for n in names if "/eval/" in n or "/prompts/" in n or n.endswith(".md") or "/tests" in n])
        self.assertEqual(sorted(n[len(top + "data/cache/"):] for n in names if n.startswith(top + "data/cache/") and n.endswith(".json")), CACHE)

    def test_release_json_says_profile_expert_and_validates(self):
        out = ba.build(self.args())
        with tarfile.open(out) as t:
            rel = json.load(t.extractfile("hearthgauge-expert-rel-1/RELEASE.json"))
        self.assertEqual(rel["profile"], "expert")
        self.assertEqual(ba.validate_release(rel), [])

    def test_release_profile_has_no_profile_key_and_no_ddoagent(self):
        out = ba.build(self.args(profile="release"))
        self.assertEqual(out.name, "hearthgauge-rel-1.tar.gz")
        self.assertFalse([n for n in self.names(out) if "/ddoagent" in n or "/web/kb" in n])

    def test_forbidden_path_inside_the_kb_export_is_refused(self):
        os.symlink(self.repo / "data" / "forum", self.repo / "web" / "kb" / "forum")
        with self.assertRaises(ba.BuildError):
            ba.build(self.args())

    def test_missing_kb_export_is_refused_with_a_fix(self):
        shutil.rmtree(self.repo / "web" / "kb")
        with self.assertRaises(ba.BuildError) as cm:
            ba.build(self.args())
        self.assertIn("kb_public.py", cm.exception.fix)

    def test_two_builds_are_byte_identical(self):
        a = ba.build(self.args(out_dir=str(self.tmp / "o1")))
        b = ba.build(self.args(out_dir=str(self.tmp / "o2")))
        self.assertEqual(a.read_bytes(), b.read_bytes())


class DryRun(Base):
    def run_cli(self, *extra):
        return subprocess.run([sys.executable, str(INFRA / "build_artifact.py"), "--repo", str(self.repo), *extra], capture_output=True, text=True)

    def test_dry_run_lists_ddoagent_and_web_kb_and_the_refused_paths(self):
        r = self.run_cli("--profile", "expert", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("include code  ddoagent/", r.stdout)
        self.assertIn("include tree  web/kb/", r.stdout)
        for bad in FORBIDDEN:
            self.assertIn(f"refuse  {bad}", r.stdout)
            self.assertNotIn(f"include data  {bad}", r.stdout)
            self.assertNotRegex(r.stdout, rf"include .* {bad}")
        self.assertFalse(self.out.exists())

    def test_dry_run_of_the_release_profile_has_no_expert_paths(self):
        r = self.run_cli("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("ddoagent", r.stdout)
        self.assertNotIn("web/kb", r.stdout)

    def test_dry_run_reports_a_missing_kb_without_failing(self):
        shutil.rmtree(self.repo / "web" / "kb")
        r = self.run_cli("--profile", "expert", "--dry-run")
        self.assertEqual(r.returncode, 0)
        self.assertIn("web/kb/  (not in this checkout)", r.stdout)

    def test_real_checkout_dry_run_lists_both(self):
        r = subprocess.run([sys.executable, str(INFRA / "build_artifact.py"), "--profile", "expert", "--dry-run"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ddoagent/", r.stdout)
        self.assertIn("web/kb/", r.stdout)


class Deploy(Base):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "srv-expert"
        self.main_root = self.tmp / "srv-main"
        self.log = self.tmp / "systemctl.log"
        self.bad_health = self.tmp / "bad_health"
        self.bad_health.write_text("")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        make_exec(self.bin / "systemctl", FAKE_SYSTEMCTL)
        make_exec(self.bin / "curl", FAKE_CURL)
        self.env = {**os.environ, "HEARTHGAUGE_EXPERT_ROOT": str(self.root), "HEARTHGAUGE_ROOT": str(self.main_root), "HEARTHGAUGE_ALLOW_NONROOT": "1",
                    "HEARTHGAUGE_SYSTEMCTL": str(self.bin / "systemctl"), "HEARTHGAUGE_CURL": str(self.bin / "curl"), "HEARTHGAUGE_HEALTH_TRIES": "2",
                    "HEARTHGAUGE_HEALTH_SLEEP": "0", "FAKE_LOG": str(self.log), "FAKE_BAD_HEALTH": str(self.bad_health)}

    def run_deploy(self, *args):
        return subprocess.run(["bash", str(DEPLOY), "local", *map(str, args)], env=self.env, capture_output=True, text=True, timeout=120)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def current(self):
        return os.path.basename(os.readlink(self.root / "current"))

    def test_deploy_installs_under_the_expert_root_and_restarts_only_the_expert_unit(self):
        art = ba.build(self.args())
        r = self.run_deploy(art, "--profile", "expert")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), "rel-1")
        self.assertTrue((self.root / "releases" / "rel-1" / "web" / "kb" / "index.json").is_file())
        self.assertEqual(self.calls(), ["restart hearthgauge-expert"])
        self.assertFalse(self.main_root.exists() and (self.main_root / "current").exists())
        self.assertFalse(os.access(self.root / "releases" / "rel-1" / "web" / "kb" / "index.json", os.W_OK) and os.getuid() == 0)

    def test_the_release_profile_refuses_an_expert_archive(self):
        r = self.run_deploy(ba.build(self.args()))
        self.assertEqual(r.returncode, 1)
        self.assertIn("expert archive", r.stderr)
        self.assertFalse((self.main_root / "current").exists())
        self.assertEqual(self.calls(), [])

    def test_the_expert_profile_refuses_a_release_archive(self):
        r = self.run_deploy(ba.build(self.args(profile="release")), "--profile", "expert")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not an expert archive", r.stderr)
        self.assertFalse((self.root / "current").exists())

    def test_a_forbidden_path_with_a_consistent_digest_is_refused(self):
        art = ba.build(self.args())
        raw = self.tmp / "raw"
        raw.mkdir()
        shutil.unpack_archive(art, raw)
        tree = raw / "hearthgauge-expert-rel-1"
        (tree / "data" / "builds").mkdir()
        (tree / "data" / "builds" / "x.json").write_text("{}")
        rel = json.loads((tree / "RELEASE.json").read_text())
        rel["artifact_sha256"] = ba.tree_digest(tree)
        (tree / "RELEASE.json").write_text(json.dumps(rel))
        out = self.tmp / "bad" / "hearthgauge-expert-rel-1.tar.gz"
        digest = ba.write_tarball(tree, out, "hearthgauge-expert-rel-1")
        out.with_name(out.name + ".sha256").write_text(f"{digest}  {out.name}\n")
        r = self.run_deploy(out, "--profile", "expert")
        self.assertEqual(r.returncode, 1)
        self.assertIn("data/builds", r.stderr)
        self.assertFalse((self.root / "current").exists())

    def test_failed_health_check_rolls_back_to_the_previous_release(self):
        self.assertEqual(self.run_deploy(ba.build(self.args(release_id="rel-1")), "--profile", "expert").returncode, 0)
        self.bad_health.write_text("rel-2\n")
        r = self.run_deploy(ba.build(self.args(release_id="rel-2")), "--profile", "expert")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.current(), "rel-1")

    def test_rollback_and_status(self):
        for rid in ("rel-1", "rel-2"):
            self.assertEqual(self.run_deploy(ba.build(self.args(release_id=rid)), "--profile", "expert").returncode, 0)
        self.assertEqual(self.current(), "rel-2")
        r = self.run_deploy("--rollback", "--profile", "expert")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), "rel-1")
        r = self.run_deploy("--status", "--profile", "expert")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("expert:   active", r.stdout)
        self.assertIn('"profile": "readonly"', r.stdout)

    def test_a_bad_profile_name_is_refused(self):
        r = self.run_deploy("--status", "--profile", "weird")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)


if __name__ == "__main__":
    unittest.main()
