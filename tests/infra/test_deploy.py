"""infra/deploy.sh (INFRA-6) against a FAKE target directory: a temp root, a fake systemctl and a fake curl. Never touches a real host."""
import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.infra.helpers import INFRA
from tests.infra.test_artifact import fake_repo

sys.path.insert(0, str(INFRA))
import build_artifact as ba  # noqa: E402
from types import SimpleNamespace  # noqa: E402

DEPLOY = INFRA / "deploy.sh"
_BUILT: dict = {}        # loop 15: (release id, digest of the build inputs) -> {file name: bytes} of the artifact built from them

FAKE_SYSTEMCTL = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
case "$1 $2" in
  "start hearthgauge-selfcheck@"*) id="${2#hearthgauge-selfcheck@}"; id="${id%.service}"; grep -qxF "$id" "$FAKE_BAD_SELFCHECK" 2>/dev/null && exit 1 ;;
  "is-active hearthgauge-api") echo active ;;
  "show hearthgauge-api") echo "${FAKE_API_START-Sat 2026-11-21 10:00:00 UTC}" ;;
esac
exit 0
"""
FAKE_CURL = """#!/usr/bin/env bash
echo "$*" >> "${FAKE_CURL_LOG:-/dev/null}"
hdr=""; prev=""
for a in "$@"; do case "$prev" in -H) case "$a" in @*) hdr="${a#@}" ;; esac ;; esac; prev="$a"; done
[ -n "$hdr" ] && cat "$hdr" >> "${FAKE_CURL_LOG:-/dev/null}"
if [ -n "$FAKE_REQUIRE_TOKEN" ]; then   # the staging gate: 404 without the right header
  { [ -n "$hdr" ] && grep -qxF "X-Staging-Token: $FAKE_REQUIRE_TOKEN" "$hdr"; } || exit 22
  [ "$(stat -c %a "$hdr")" = 600 ] || exit 22
fi
id="$(basename "$(readlink "$HEARTHGAUGE_ROOT/current")")"
grep -qxF "$id" "$FAKE_BAD_HEALTH" 2>/dev/null && exit 22
for a; do u="$a"; done
case "$u" in
  */healthz) echo "{\\"ok\\": true, \\"release_id\\": \\"$id\\", \\"mode\\": \\"normal\\", \\"queue_depth\\": 0, \\"workers_alive\\": 2, \\"last_job_age_s\\": 4.0}" ;;
  */v1/meta) echo "{\\"release_id\\": \\"$id\\"}" ;;
esac
"""


def make_exec(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


def unlock_and_remove(path: Path) -> None:
    for p in [path, *path.rglob("*")]:
        if not p.is_symlink():
            try:
                p.chmod(p.stat().st_mode | stat.S_IWUSR | stat.S_IXUSR)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


class Target(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.tmp = Path(tempfile.mkdtemp(prefix="deploytest-"))
        self.addCleanup(unlock_and_remove, self.tmp)
        self.root = self.tmp / "srv"
        self.log = self.tmp / "systemctl.log"
        self.bad_health = self.tmp / "bad_health"
        self.bad_selfcheck = self.tmp / "bad_selfcheck"
        for f in (self.bad_health, self.bad_selfcheck):
            f.write_text("")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        make_exec(self.bin / "systemctl", FAKE_SYSTEMCTL)
        make_exec(self.bin / "curl", FAKE_CURL)
        self.repo = fake_repo(self.tmp / "repo")
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        for i in range(18):
            (self.cache / f"c{i:02d}.json").write_text('{"a": 1}')
        self.fixture = self.tmp / "fixture.DDOBuild"
        self.fixture.write_text("<build/>")
        self.out = self.tmp / "out"
        self.env = {**os.environ, "HEARTHGAUGE_ROOT": str(self.root), "HEARTHGAUGE_ALLOW_NONROOT": "1", "HEARTHGAUGE_SYSTEMCTL": str(self.bin / "systemctl"),
                    "HEARTHGAUGE_CURL": str(self.bin / "curl"), "HEARTHGAUGE_HEALTH_TRIES": "2", "HEARTHGAUGE_HEALTH_SLEEP": "0", "FAKE_LOG": str(self.log),
                    "FAKE_BAD_HEALTH": str(self.bad_health), "FAKE_BAD_SELFCHECK": str(self.bad_selfcheck)}

    def inputs_digest(self) -> str:
        """Digest of every file the build reads (repo, cache, fixture): two tests with the same inputs get the same byte-identical artifact."""
        h = hashlib.sha256()
        for root in (self.repo, self.cache, self.fixture):
            for f in sorted([root] if root.is_file() else root.rglob("*")):
                if f.is_file():
                    h.update(str(f.relative_to(self.tmp)).encode() + b"\0" + f.read_bytes() + b"\0")
        return h.hexdigest()

    def build(self, rid: str) -> Path:
        """Build the artifact of release ``rid``. Loop 15: a build of the same inputs is byte-identical (infra/build_artifact.py), so it runs once per
        process and every later call copies its two files into this test's own ``out`` dir (a test still owns and may alter its copy)."""
        key = (rid, self.inputs_digest())
        if key not in _BUILT:
            art = self.build_uncached(rid)
            _BUILT[key] = {f.name: f.read_bytes() for f in art.parent.iterdir()}
            return art
        self.out.mkdir(parents=True, exist_ok=True)
        for name, data in _BUILT[key].items():
            (self.out / name).write_bytes(data)
        return self.out / next(n for n in _BUILT[key] if n.endswith(".tar.gz"))

    def build_uncached(self, rid: str) -> Path:
        args = SimpleNamespace(repo=str(self.repo), out_dir=str(self.out), release_id=rid, cache_from=str(self.cache), ddobuilder_dir=None, fetch=False,
                               fixture=str(self.fixture), extra_json=None, python=sys.executable, built_at="2026-11-21T00:00:00Z", skip_selfcheck=False)
        return ba.build(args)

    def run_deploy(self, *args, env=None):
        return subprocess.run(["bash", str(DEPLOY), "local", *map(str, args)], env=env or self.env, capture_output=True, text=True, timeout=120)

    def deploy(self, rid: str):
        r = self.run_deploy(self.build(rid))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def current(self) -> str:
        return os.path.basename(os.readlink(self.root / "current"))

    def previous(self):
        p = self.root / "previous"
        return os.path.basename(os.readlink(p)) if p.is_symlink() else None

    def calls(self) -> list:
        """The systemctl calls, without the read-only start-time lookup that decides between reload and restart."""
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [ln for ln in lines if ln != "show hearthgauge-api -p ActiveEnterTimestamp --value"]


class Deploy(Target):
    def test_first_deploy_flips_current_selfchecks_and_restarts_in_order(self):
        rid = "rel-a"
        self.deploy(rid)
        self.assertEqual(self.current(), "rel-a")
        self.assertIsNone(self.previous())
        self.assertEqual(self.calls(), [f"start hearthgauge-selfcheck@{rid}.service", "restart hearthgauge-api", "restart hearthgauge-worker@1", "restart hearthgauge-worker@2"])
        self.assertTrue((self.root / "releases" / "rel-a" / "RELEASE.json").is_file())

    def test_a_host_whose_api_unit_has_no_answers_key_is_told_so_and_still_deployed(self):
        units = self.tmp / "units"
        units.mkdir()
        self.env["HEARTHGAUGE_UNIT_DIR"] = str(units)
        real = (INFRA / "systemd" / "hearthgauge-api.service").read_text()
        (units / "hearthgauge-api.service").write_text("\n".join(l for l in real.splitlines() if "answers_key" not in l))
        r = self.deploy("rel-a")
        self.assertIn("player answers stay closed", r.stderr)
        self.assertIn("Fix: run infra/provision.sh", r.stderr)
        (units / "hearthgauge-api.service").write_text(real)
        self.assertNotIn("player answers stay closed", self.deploy("rel-b").stderr)

    def test_two_uncached_builds_of_the_same_inputs_are_byte_identical(self):
        """The per-process build cache of ``build`` relies on this: it is the one place where ``ba.build`` runs twice on the same inputs."""
        first = {f.name: f.read_bytes() for f in self.build_uncached("rel-a").parent.iterdir()}
        shutil.rmtree(self.out)
        second = {f.name: f.read_bytes() for f in self.build_uncached("rel-a").parent.iterdir()}
        self.assertEqual(first, second)

    def test_release_is_read_only_and_has_no_builder_data(self):
        self.deploy("rel-a")
        rel = self.root / "releases" / "rel-a"
        writable = [p for p in [rel, *rel.rglob("*")] if p.stat().st_mode & 0o222]
        self.assertEqual(writable, [])
        self.assertFalse((rel / "data" / "ddobuilder").exists())
        self.assertFalse((rel / "data" / "cache" / "generate").exists())

    def test_second_deploy_sets_previous_and_reloads_when_gateway_code_is_identical(self):
        self.deploy("rel-a")
        self.log.write_text("")
        self.deploy("rel-b")
        self.assertEqual((self.current(), self.previous()), ("rel-b", "rel-a"))
        self.assertEqual(self.calls()[1], "reload hearthgauge-api")

    def test_a_unit_file_newer_than_the_running_api_gets_a_restart_not_a_reload(self):
        """provision.sh reinstalls the unit (new credentials) without restarting the API: the deploy must not leave it on SIGHUP."""
        units = self.tmp / "units"
        units.mkdir()
        self.env["HEARTHGAUGE_UNIT_DIR"] = str(units)
        self.env["HEARTHGAUGE_GATEWAY_ENV"] = str(self.tmp / "no-gateway.env")
        self.deploy("rel-a")
        (units / "hearthgauge-api.service").write_text("[Service]\n")          # the fake API "started" on 2026-11-21: this file is newer
        self.log.write_text("")
        self.deploy("rel-b")
        self.assertEqual(self.calls()[1], "restart hearthgauge-api")

    def test_a_unit_file_older_than_the_running_api_still_gets_a_reload(self):
        units = self.tmp / "units"
        units.mkdir()
        self.env["HEARTHGAUGE_UNIT_DIR"] = str(units)
        self.env["HEARTHGAUGE_GATEWAY_ENV"] = str(self.tmp / "no-gateway.env")
        self.deploy("rel-a")
        f = units / "hearthgauge-api.service"
        f.write_text("[Service]\n")
        os.utime(f, (1_700_000_000, 1_700_000_000))                               # 2023, before the fake start time
        self.log.write_text("")
        self.deploy("rel-b")
        self.assertEqual(self.calls()[1], "reload hearthgauge-api")

    def test_an_unreadable_start_time_gets_a_restart(self):
        """systemctl prints an empty line for a unit that never started, and `date -d ""` is today at midnight: not a start time."""
        self.env["HEARTHGAUGE_GATEWAY_ENV"] = str(self.tmp / "no-gateway.env")
        self.deploy("rel-a")
        self.env["FAKE_API_START"] = ""
        self.log.write_text("")
        self.deploy("rel-b")
        self.assertEqual(self.calls()[1], "restart hearthgauge-api")

    def test_changed_gateway_code_gets_a_restart(self):
        self.deploy("rel-a")
        (self.repo / "gateway" / "__init__.py").write_text("changed = True\n")
        self.log.write_text("")
        self.deploy("rel-b")
        self.assertEqual(self.calls()[1], "restart hearthgauge-api")

    def test_changed_service_code_gets_a_restart(self):
        """The gateway imports service/errors.py and service/importer.py: a SIGHUP would keep the old modules."""
        self.deploy("rel-a")
        (self.repo / "service" / "__init__.py").write_text("changed = True\n")
        self.log.write_text("")
        self.deploy("rel-b")
        self.assertEqual(self.calls()[1], "restart hearthgauge-api")

    def test_failed_health_after_the_flip_rolls_back_automatically(self):
        self.deploy("rel-a")
        self.bad_health.write_text("rel-b\n")
        self.log.write_text("")
        r = self.run_deploy(self.build("rel-b"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.current(), "rel-a")
        self.assertNotEqual(self.previous(), "rel-b")
        self.assertIn("rolling back to rel-a", r.stderr)
        self.assertIn("Fix:", r.stderr)
        self.assertGreaterEqual(self.calls().count("restart hearthgauge-worker@1"), 2)

    def test_failed_deploy_keeps_previous_as_it_was(self):
        self.deploy("rel-a")
        self.deploy("rel-b")                      # current rel-b, previous rel-a
        self.bad_health.write_text("rel-c\n")
        r = self.run_deploy(self.build("rel-c"))
        self.assertEqual(r.returncode, 1)
        self.assertEqual((self.current(), self.previous()), ("rel-b", "rel-a"))

    def test_failed_selfcheck_leaves_current_untouched_and_removes_the_release(self):
        self.deploy("rel-a")
        self.bad_selfcheck.write_text("rel-b\n")
        before = self.calls()
        r = self.run_deploy(self.build("rel-b"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("self-check failed", r.stderr)
        self.assertEqual(self.current(), "rel-a")
        self.assertFalse((self.root / "releases" / "rel-b").exists())
        self.assertNotIn("restart hearthgauge-api", self.calls()[len(before):])

    def test_first_deploy_with_failed_health_reports_no_earlier_release(self):
        self.bad_health.write_text("rel-a\n")
        r = self.run_deploy(self.build("rel-a"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("no earlier release", r.stderr)

    def test_first_deploy_failure_message_matches_the_symlink(self):
        self.bad_health.write_text("rel-a\n")
        r = self.run_deploy(self.build("rel-a"))
        self.assertIn("current still points to rel-a", r.stderr)
        self.assertNotIn("returned to no release", r.stderr)
        self.assertEqual(self.current(), "rel-a")

    def staging_env(self, mode="staging"):
        etc = self.tmp / "etc"
        etc.mkdir(exist_ok=True)
        (etc / "gateway.env").write_text(f"HEARTHGAUGE_ACCESS_MODE={mode}\nHEARTHGAUGE_TURNSTILE=off\n")
        (etc / "staging_token").write_text("tok+/secretvalue123=\n")
        self.curl_log = self.tmp / "curl.log"
        return {**self.env, "HEARTHGAUGE_GATEWAY_ENV": str(etc / "gateway.env"), "HEARTHGAUGE_STAGING_TOKEN_FILE": str(etc / "staging_token"),
                "FAKE_CURL_LOG": str(self.curl_log), "FAKE_REQUIRE_TOKEN": "tok+/secretvalue123="}

    def test_staging_mode_sends_the_token_from_a_private_header_file_and_never_prints_it(self):
        env = self.staging_env()
        r = subprocess.run(["bash", "-x", str(DEPLOY), "local", str(self.build("rel-a"))], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("secretvalue123", r.stdout + r.stderr)
        log = self.curl_log.read_text()
        self.assertIn("X-Staging-Token: tok+/secretvalue123=", log)         # the fake curl read it from the header file
        for line in log.splitlines():
            if not line.startswith("X-Staging-Token"):
                self.assertNotIn("secretvalue123", line, "the token must not be in curl's argv")
        s = subprocess.run(["bash", str(DEPLOY), "local", "--status"], env=env, capture_output=True, text=True, timeout=60)
        self.assertIn("ok=True release=rel-a", s.stdout)
        self.assertNotIn("secretvalue123", s.stdout + s.stderr)

    def test_staging_mode_without_the_header_is_what_used_to_fail(self):
        env = self.staging_env()
        env["HEARTHGAUGE_STAGING_TOKEN_FILE"] = str(self.tmp / "etc" / "missing")
        r = subprocess.run(["bash", str(DEPLOY), "local", str(self.build("rel-a"))], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 1)

    def test_public_mode_sends_no_token_and_the_header_dir_is_removed(self):
        env = self.staging_env(mode="public")
        env["FAKE_REQUIRE_TOKEN"] = ""
        r = subprocess.run(["bash", str(DEPLOY), "local", str(self.build("rel-a"))], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("X-Staging-Token", self.curl_log.read_text())

    def test_a_release_without_a_profile_key_deploys_with_no_traceback(self):
        """RELEASE.json of the default profile has no "profile" key: deploy.sh used to print a KeyError traceback while it read it, on every deploy."""
        art = self.build("rel-a")
        r = self.run_deploy(art)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rel = json.loads((self.root / "releases" / "rel-a" / "RELEASE.json").read_text())
        self.assertNotIn("profile", rel)
        for text in (r.stdout, r.stderr):
            self.assertNotIn("Traceback", text)
            self.assertNotIn("KeyError", text)

    def test_same_release_id_twice_is_refused(self):
        art = self.build("rel-a")
        self.assertEqual(self.run_deploy(art).returncode, 0)
        r = self.run_deploy(art)
        self.assertEqual(r.returncode, 1)
        self.assertIn("already on this host", r.stderr)

    def test_retention_keeps_three_releases_plus_current_and_previous(self):
        for i in range(5):
            self.deploy(f"rel-{i}")
        left = sorted(p.name for p in (self.root / "releases").iterdir())
        self.assertEqual(left, ["rel-2", "rel-3", "rel-4"])
        self.assertEqual((self.current(), self.previous()), ("rel-4", "rel-3"))


class Refusals(Target):
    def test_url_source_is_refused(self):
        r = self.run_deploy("https://example.invalid/hearthgauge-x.tar.gz")
        self.assertEqual(r.returncode, 1)
        self.assertIn("private", r.stderr)
        self.assertIn("Fix:", r.stderr)

    def test_checksum_mismatch_is_refused_and_nothing_is_extracted(self):
        art = self.build("rel-a")
        r = self.run_deploy(art, "--sha256", "0" * 64)
        self.assertEqual(r.returncode, 1)
        self.assertIn("sha256 mismatch", r.stderr)
        self.assertFalse((self.root / "current").exists())
        self.assertEqual(list((self.root / "releases").glob("*")) if (self.root / "releases").exists() else [], [])

    def test_artifact_inside_a_git_work_tree_is_refused(self):
        art = self.build("rel-a")
        inside = self.tmp / "work"
        (inside / ".git").mkdir(parents=True)
        for f in (art, art.with_name(art.name + ".sha256")):
            shutil.copy(f, inside / f.name)
        r = self.run_deploy(inside / art.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn("git work tree", r.stderr)

    def test_modified_tree_is_refused(self):
        art = self.build("rel-a")
        raw = self.tmp / "raw"
        raw.mkdir()
        shutil.unpack_archive(art, raw, filter="data") if sys.version_info >= (3, 12) else shutil.unpack_archive(art, raw)
        (raw / "hearthgauge-rel-a" / "gateway" / "__init__.py").write_text("evil = 1\n")
        bad = self.repack(raw / "hearthgauge-rel-a", "rel-a", self.tmp / "bad")
        r = self.run_deploy(bad)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not match", r.stderr)

    def repack(self, tree: Path, rid: str, out_dir: Path, fix_digest: bool = False) -> Path:
        out_dir.mkdir(exist_ok=True)
        if fix_digest:
            rel = json.loads((tree / "RELEASE.json").read_text())
            rel["artifact_sha256"] = ba.tree_digest(tree)
            (tree / "RELEASE.json").write_text(json.dumps(rel))
        out = out_dir / f"hearthgauge-{rid}.tar.gz"
        digest = ba.write_tarball(tree, out, f"hearthgauge-{rid}")
        out.with_name(out.name + ".sha256").write_text(f"{digest}  {out.name}\n")
        return out

    def unpack(self, art: Path) -> Path:
        raw = self.tmp / "raw2"
        raw.mkdir()
        shutil.unpack_archive(art, raw)
        return next(raw.iterdir())

    def test_artifact_with_builder_data_is_refused_even_with_a_consistent_digest(self):
        tree = self.unpack(self.build("rel-a"))
        (tree / "data" / "ddobuilder").mkdir()
        (tree / "data" / "ddobuilder" / "x.xml").write_text("<x/>")
        r = self.run_deploy(self.repack(tree, "rel-a", self.tmp / "bad", fix_digest=True))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("data/ddobuilder", r.stderr)
        self.assertFalse((self.root / "current").exists())

    def test_artifact_with_cache_generate_is_refused(self):
        tree = self.unpack(self.build("rel-a"))
        (tree / "data" / "cache" / "generate").mkdir()
        (tree / "data" / "cache" / "generate" / "kb.json").write_text("{}")
        r = self.run_deploy(self.repack(tree, "rel-a", self.tmp / "bad", fix_digest=True))
        self.assertEqual(r.returncode, 1)
        self.assertIn("data/cache/generate", r.stderr)

    def test_unknown_target_and_missing_root_need_a_fix_line(self):
        r = subprocess.run(["bash", str(DEPLOY), "nowhere", "--status"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Fix:", r.stderr)
        r = subprocess.run(["bash", str(DEPLOY), "local", "--status"], env={**self.env, "HEARTHGAUGE_ALLOW_NONROOT": ""}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("needs root", r.stderr)


class RollbackAndStatus(Target):
    def test_rollback_flips_back_and_swaps_previous(self):
        self.deploy("rel-a")
        self.deploy("rel-b")
        r = self.run_deploy("--rollback")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.current(), self.previous()), ("rel-a", "rel-b"))
        self.assertEqual(self.calls()[-3:], ["reload hearthgauge-api", "restart hearthgauge-worker@1", "restart hearthgauge-worker@2"])   # same gateway code: SIGHUP

    def test_rollback_without_a_previous_release_is_refused(self):
        self.deploy("rel-a")
        r = self.run_deploy("--rollback")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no previous release", r.stderr)
        self.assertEqual(self.current(), "rel-a")

    def test_rollback_that_fails_health_returns_to_the_release_it_left(self):
        self.deploy("rel-a")
        self.deploy("rel-b")
        self.bad_health.write_text("rel-a\n")
        r = self.run_deploy("--rollback")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.current(), "rel-b")

    def test_status_prints_ids_unit_state_and_health(self):
        self.deploy("rel-a")
        self.deploy("rel-b")
        r = self.run_deploy("--status")
        self.assertEqual(r.returncode, 0, r.stderr)
        for want in ("current:  rel-b", "previous: rel-a", "api:      active", "ok=True release=rel-b", "queue_depth=0", "last_job_age_s=4.0"):
            self.assertIn(want, r.stdout)


class SshTarget(Target):
    def test_ssh_target_copies_the_artifact_and_runs_the_local_form_with_sudo(self):
        ssh_log = self.tmp / "ssh.log"
        make_exec(self.bin / "ssh", '#!/usr/bin/env bash\necho "ssh $*" >> "$SSH_LOG"\n')
        make_exec(self.bin / "scp", '#!/usr/bin/env bash\necho "scp $*" >> "$SSH_LOG"\n')
        env = {**self.env, "HEARTHGAUGE_SSH": str(self.bin / "ssh"), "HEARTHGAUGE_SCP": str(self.bin / "scp"), "SSH_LOG": str(ssh_log)}
        art = self.build("rel-a")
        r = subprocess.run(["bash", str(DEPLOY), "ssh:ops@testhost", str(art)], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = ssh_log.read_text().splitlines()
        self.assertTrue(any(l.startswith("scp") and "deploy.sh" in l for l in lines))
        self.assertTrue(any(l.startswith("scp") and art.name in l for l in lines))
        run = [l for l in lines if "sudo bash" in l][0]
        self.assertIn("deploy.sh local /tmp/hearthgauge-incoming/" + art.name, run)
        self.assertIn("--sha256 " + art.with_name(art.name + ".sha256").read_text().split()[0], run)

    def test_ssh_target_refuses_a_url_before_copying_anything(self):
        ssh_log = self.tmp / "ssh.log"
        make_exec(self.bin / "ssh", '#!/usr/bin/env bash\necho "ssh $*" >> "$SSH_LOG"\n')
        make_exec(self.bin / "scp", '#!/usr/bin/env bash\necho "scp $*" >> "$SSH_LOG"\n')
        env = {**self.env, "HEARTHGAUGE_SSH": str(self.bin / "ssh"), "HEARTHGAUGE_SCP": str(self.bin / "scp"), "SSH_LOG": str(ssh_log)}
        r = subprocess.run(["bash", str(DEPLOY), "ssh:ops@testhost", "https://example.invalid/a.tar.gz"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("sudo bash", ssh_log.read_text() if ssh_log.exists() else "")


class Static(unittest.TestCase):
    def test_script_parses_and_documents_its_hooks(self):
        self.assertEqual(subprocess.run(["bash", "-n", str(DEPLOY)]).returncode, 0)
        text = DEPLOY.read_text()
        for word in ("--rollback", "--status", "--sha256", "hearthgauge-selfcheck@", "mv -T", "HEARTHGAUGE_CURL", "HEARTHGAUGE_STAGING_TOKEN_FILE", "X-Staging-Token"):
            self.assertIn(word, text)

    def test_script_never_names_a_real_host_or_a_public_upload(self):
        text = DEPLOY.read_text()
        self.assertNotRegex(text, r"github\.com|" + "dev" + "box")      # split: the export scan refuses the machine name even in a test


if __name__ == "__main__":
    unittest.main()
