"""tools/dataops/cycle_data.py, figures_move.py and the way cycle.py wraps a heavy job: the job must read the private data of its run, and what it writes
must come back whole. A fake `crun` stands for the scheduler; nothing leaves this machine and no network is used."""
import contextlib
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
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "dataops"))
import cycle as C  # noqa: E402
import cycle_data as D  # noqa: E402
import figures_move as FM  # noqa: E402


def populate(root: Path, shared: Path | None = None):
    """A worktree with a private copy of the data (and, optionally, the shared data it was copied from)."""
    for base in [root] + ([shared] if shared else []):
        pre = base / "data" if base == root else base
        (pre / "cache").mkdir(parents=True, exist_ok=True)
        (pre / "cache" / "feats.json").write_text('{"n": 1}')
        (pre / "ddobuilder" / "Output").mkdir(parents=True, exist_ok=True)
        (pre / "ddobuilder" / "Output" / "x.xml").write_text("<a/>")
    (root / "data" / "builds").mkdir(exist_ok=True)
    (root / "data" / "builds" / "b1.json").write_text("{}")
    (root / "data" / "DATA-VERSION.json").write_text("{}")
    (root / "data" / "data-corrections.json").write_text("{}")
    (root / "tools").mkdir(exist_ok=True)
    (root / "tools" / "ddobuilder.sha").write_text("a" * 40 + "\n")
    (root / "tools" / "dataops").mkdir(exist_ok=True)
    shutil.copy2(REPO / "tools" / "dataops" / "cycle_data.py", root / "tools" / "dataops" / "cycle_data.py")


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.tmp = Path(tempfile.mkdtemp(prefix="cycledata-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.wt = self.tmp / "wt"
        self.shared = self.tmp / "shared"
        self.wt.mkdir()
        populate(self.wt, self.shared)

    def tool(self, *args, cwd=None):
        r = subprocess.run([sys.executable, str(REPO / "tools" / "dataops" / "cycle_data.py"), *map(str, args)], cwd=cwd or self.wt, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr


class CycleDataTests(Base):
    def stamp(self, run="run1"):
        return self.tool("stamp", "--run", run, "--out", "build/cycle/in.json", "--shared", self.shared)

    def test_a_stamped_copy_verifies_and_the_line_names_host_root_run_and_digests(self):
        rc, out = self.stamp()
        self.assertEqual(rc, 0, out)
        rc, out = self.tool("verify", "--manifest", "build/cycle/in.json")
        self.assertEqual(rc, 0, out)
        self.assertIn("inputs verified:", out)
        self.assertIn(f"root={self.wt.resolve()}", out)
        self.assertIn("run=run1", out)
        self.assertIn("links=none marker=ok", out)

    def test_the_stamp_says_the_private_copy_is_another_folder_than_the_shared_one(self):
        self.stamp()
        doc = json.loads((self.wt / "build/cycle/in.json").read_text())
        self.assertEqual(doc["private_differs_from_shared"]["data/cache"], False)       # same content today ...
        self.assertTrue(doc["root"].startswith(str(self.wt.resolve())))                  # ... in a folder of its own
        (self.wt / "data" / "cache" / "feats.json").write_text('{"n": 2}')
        self.stamp()
        self.assertTrue(json.loads((self.wt / "build/cycle/in.json").read_text())["private_differs_from_shared"]["data/cache"])

    def test_a_job_that_reads_a_changed_copy_is_refused(self):
        self.stamp()
        (self.wt / "data" / "cache" / "feats.json").write_text('{"n": 99}')              # e.g. the shared or an older copy landed in the folder
        rc, out = self.tool("verify", "--manifest", "build/cycle/in.json")
        self.assertEqual(rc, 1)
        self.assertIn("data/cache", out)
        self.assertIn("Fix:", out)

    def test_a_copy_of_another_run_is_refused_even_when_the_content_is_identical(self):
        self.stamp("run1")
        marker = self.wt / D.MARKER
        marker.write_text(json.dumps({"run": "an-older-run"}))
        rc, out = self.tool("verify", "--manifest", "build/cycle/in.json")
        self.assertEqual(rc, 1)
        self.assertIn("an-older-run", out)

    def test_a_link_to_the_shared_data_is_refused_at_the_stamp_and_in_the_job(self):
        shutil.rmtree(self.wt / "data" / "cache")
        os.symlink(self.shared / "cache", self.wt / "data" / "cache")
        rc, out = self.stamp()
        self.assertEqual(rc, 1)
        self.assertIn("link", out)
        shutil.rmtree(self.wt / "data" / "ddobuilder" / "Output")
        os.symlink(self.shared / "ddobuilder" / "Output", self.wt / "data" / "ddobuilder" / "Output")      # a link inside a folder too
        os.unlink(self.wt / "data" / "cache")
        shutil.copytree(self.shared / "cache", self.wt / "data" / "cache")
        rc, out = self.stamp()
        self.assertEqual(rc, 1)

    def test_outputs_check_catches_a_cut_or_a_stale_file_and_prunes_what_the_job_deleted(self):
        rc, _ = self.tool("outputs", "--out", "build/cycle/out.json", "data/cache")
        self.assertEqual(rc, 0)
        self.assertEqual(self.tool("check", "--manifest", "build/cycle/out.json")[0], 0)
        (self.wt / "data" / "cache" / "feats.json").write_text('{"n": 1')                # cut short
        rc, out = self.tool("check", "--manifest", "build/cycle/out.json")
        self.assertEqual(rc, 1)
        self.assertIn("differs from what the job wrote", out)
        (self.wt / "data" / "cache" / "feats.json").write_text('{"n": 1}')
        (self.wt / "data" / "cache" / "old-kind.json").write_text("{}")                  # a file the job removed on its side
        self.assertEqual(self.tool("check", "--manifest", "build/cycle/out.json")[0], 1)
        rc, out = self.tool("check", "--manifest", "build/cycle/out.json", "--prune")
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.wt / "data" / "cache" / "old-kind.json").exists())

    def test_a_missing_output_file_is_an_error_not_an_empty_success(self):
        rc, out = self.tool("outputs", "--out", "build/cycle/out.json", "data/nothing.json")
        self.assertEqual(rc, 1)
        self.assertIn("Fix:", out)


class FakeCrun(Base):
    """A `crun` that runs the job's command in the folder it was submitted from, like a job that lands on this machine."""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.hook = self.tmp / "hook.sh"
        self.hook.write_text("true\n")
        script = f'''#!/usr/bin/env python3
import json, os, subprocess, sys
a = sys.argv[1:]
d = os.environ["FAKE_CRUN_DIR"]
if a[0] == "submit":
    cmd = a[-1]
    open(d + "/cmd", "w").write(cmd)
    open(d + "/args", "w").write(json.dumps(a))
    pre = open(d + "/pre.sh").read()
    r = subprocess.run(pre + "\\n" + cmd, shell=True, executable="/bin/bash", capture_output=True, text=True, cwd=os.getcwd(), env=dict(os.environ, CRUN_CORES="2"))
    open(d + "/log", "w").write(r.stdout + r.stderr)
    open(d + "/rc", "w").write(str(r.returncode))
    open(d + "/post", "a").close()
    subprocess.run(open(d + "/post.sh").read(), shell=True, executable="/bin/bash", cwd=os.getcwd())
    print("job=j1 state=queued")
elif a[0] == "wait":
    sys.exit(int(open(d + "/rc").read()))
elif a[0] == "log":
    print(open(d + "/log").read())
else:
    sys.exit(0)
'''
        crun = self.bin / "crun"
        crun.write_text(script)
        crun.chmod(crun.stat().st_mode | stat.S_IEXEC)
        self.dir = self.tmp / "fake"
        self.dir.mkdir()
        (self.dir / "pre.sh").write_text("true")
        (self.dir / "post.sh").write_text("true")
        self.enterContext(mock.patch.dict(os.environ, {"PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_CRUN_DIR": str(self.dir)}))
        self.cfg = C.Config(C.deep_merge(C.DEFAULTS, {"work_dir": str(self.tmp / "work"), "repo": str(REPO), "shared_data": str(self.shared), "crun": {"host": "auto"}}))
        self.run_ = C.Run(self.cfg, self.cfg.runs / "run1", key="k")
        self.run_.st["worktree"] = str(self.wt)
        self.run_.st["steps"]["figures"]["status"] = "running"

    def heavy(self, argv, outs=None):
        self.run_.heavy("figures", argv, "2-4", self.wt, outs=outs)

    def test_the_job_verifies_its_inputs_then_runs_then_records_and_the_outputs_are_checked(self):
        script = "import pathlib; pathlib.Path('data/library-figures.json').write_text('{\"builds\": []}')"
        self.heavy([sys.executable, "-c", script], outs=["data/library-figures.json"])
        step = self.run_.st["steps"]["figures"]["job"]
        self.assertIn("inputs verified:", step["inputs_proof"])
        self.assertIn("run=run1", step["inputs_proof"])
        self.assertIn("outputs checked", step["outputs_checked"])
        args = json.loads((self.dir / "args").read_text())
        self.assertIn("--host", args)
        self.assertEqual(args[args.index("--host") + 1], "auto")           # crun chooses; the cycle does not pin the machine
        self.assertIn("--out", args)
        self.assertNotIn("--no-pull", args)
        cmd = (self.dir / "cmd").read_text()
        self.assertTrue(cmd.index("verify") < cmd.index("-c") < cmd.index("outputs"))      # verify first, the command, then the record

    def test_the_command_that_stays_behind_the_check_does_not_run_on_a_wrong_copy(self):
        (self.dir / "pre.sh").write_text(f"echo '{{\"n\": 42}}' > {self.wt}/data/cache/feats.json")      # the job lands on a folder whose cache is not the run's
        marker = self.tmp / "ran"
        with self.assertRaises(C.CycleError) as cm:
            self.heavy([sys.executable, "-c", f"open('{marker}', 'w')"])
        self.assertFalse(marker.exists())
        self.assertIn("exit", str(cm.exception))

    def test_a_pull_that_brings_back_a_damaged_file_is_not_used(self):
        (self.dir / "post.sh").write_text(f"echo cut > {self.wt}/data/library-figures.json")            # what arrives locally is not what the job wrote
        script = "import pathlib; pathlib.Path('data/library-figures.json').write_text('{\"builds\": [1, 2, 3]}')"
        with self.assertRaises(C.CycleError) as cm:
            self.heavy([sys.executable, "-c", script], outs=["data/library-figures.json"])
        self.assertIn("not what the job wrote", str(cm.exception))

    def test_a_job_without_the_proof_line_is_refused(self):
        with mock.patch.object(C, "one_line", C.one_line), mock.patch.object(C.Run, "hpy", "python3"):
            (self.dir / "pre.sh").write_text("true")
            with mock.patch.object(C.shlex, "join", lambda parts: " ".join(parts) if "verify" not in parts else "true"), self.assertRaises(C.CycleError) as cm:
                self.heavy([sys.executable, "-c", "pass"])
        self.assertIn("nothing proves which data it read", str(cm.exception))


class FiguresMoveTests(unittest.TestCase):
    def fig(self, rows):
        return {"builds": [{"id": k, "scored": True, **v} for k, v in rows.items()]}

    def test_the_stated_amount_decides_which_builds_are_listed(self):
        old = self.fig({"a": {"damage": {"value": 1.0}}, "b": {"damage": {"value": 1.0}}, "c": {"damage": {"value": 1.0}, "reaper": {"value": 3.0}}})
        new = self.fig({"a": {"damage": {"value": 1.04}}, "b": {"damage": {"value": 1.06}}, "c": {"damage": {"value": 1.0}, "reaper": {"value": 2.0}}})
        m = FM.figure_moves(old, new, {"b": "Bee"})
        self.assertEqual([x["id"] for x in m["moved"]], ["b", "c"])         # 4% is under the line, 6% is over, one skull is a move
        self.assertEqual(m["moved"][0]["name"], "Bee")
        self.assertFalse(m["hold"])

    def test_a_big_move_holds_the_promotion_and_a_build_that_stops_scoring_is_listed(self):
        old = self.fig({"a": {"damage": {"value": 1.0}}, "b": {"damage": {"value": 1.0}}})
        new = {"builds": [{"id": "a", "scored": True, "damage": {"value": 0.5}}, {"id": "b", "scored": False, "reason": "KeyError: x"}, {"id": "n", "scored": True}]}
        m = FM.figure_moves(old, new)
        self.assertTrue(m["hold"])
        self.assertEqual(m["flipped"][0]["id"], "b")
        self.assertEqual(m["new"], ["n"])
        self.assertIn("-50%", FM.alert_line({"kind": "data", "changed": ["e"], "entries": 87}, m))

    def test_a_move_that_comes_from_the_authors_edit_is_not_blamed_on_the_data_and_does_not_hold_the_promotion(self):
        old = self.fig({"aaaaaaaa": {"damage": {"value": 1.0}}, "bbbbbbbb": {"damage": {"value": 1.0}}})
        new = self.fig({"aaaaaaaa": {"damage": {"value": 0.3}}, "bbbbbbbb": {"damage": {"value": 1.1}}})
        m = FM.figure_moves(old, new, edited=["aaaaaaaa-1111-2222-3333-444444444444"])
        causes = {x["id"]: x["cause"] for x in m["moved"]}
        self.assertEqual(causes, {"aaaaaaaa": "edited", "bbbbbbbb": "data"})
        self.assertFalse(m["hold"])                                  # the -70% is the author's edit; the data moved the other build by 10%
        self.assertEqual((m["by_data"], m["by_edit"]), (1, 1))
        line = FM.alert_line({"kind": "data", "changed": ["e"], "entries": 87}, m)
        self.assertIn("1 more moved because the author edited the build", line)

    def entries(self, **kv):
        return {"entries": {k: {"strict": v, "tolerant": v} for k, v in kv.items()}, "info": {"inputs": {"cache": "c1"}}}

    def test_the_digest_tells_an_engine_defect_from_a_data_release(self):
        golden = self.entries(a="1", b="2")
        same = FM.digest_verdict(golden, self.entries(a="1", b="2"))
        self.assertEqual(same["kind"], "same")
        defect = FM.digest_verdict(golden, self.entries(a="1", b="X"))                  # same data, other figures: the engine moved
        self.assertEqual((defect["kind"], defect["changed"]), ("engine", ["b"]))
        data = self.entries(a="1", b="X")
        data["info"]["inputs"] = {"cache": "c2"}                                         # the data moved: a release
        v = FM.digest_verdict(golden, data)
        self.assertEqual((v["kind"], v["changed"], v["inputs_moved"]), ("data", ["b"], ["cache"]))

    def test_dump_moves_names_the_biggest_number(self):
        a, b = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, a, True)
        self.addCleanup(shutil.rmtree, b, True)
        (a / "build__x__score.json").write_text(json.dumps({"p": {"dps": 1.0, "ac": 50}}))
        (b / "build__x__score.json").write_text(json.dumps({"p": {"dps": 1.5, "ac": 50}}))
        r = FM.dump_moves(a, b, ["build:x:score"])["build:x:score"]
        self.assertEqual(r["moved"], 1)
        self.assertEqual(r["biggest"]["path"], ".p.dps")
        self.assertEqual(r["biggest"]["shift"], 0.5)


if __name__ == "__main__":
    unittest.main()


class FailedModulesTests(unittest.TestCase):
    def test_failed_modules_are_read_from_the_module_lines_of_the_suite_output(self):
        import cycle as C
        text = ("MODULE api.test_a 1.0s ok tests=3 failures=0 errors=0 skipped=0\n"
                "MODULE test_b 2.0s FAIL tests=3 failures=1 errors=0 skipped=0\n"
                "MODULE infra.test_c 0.1s FAIL tests=3 failures=0 errors=2 skipped=0\n"
                "SUITE 3 modules, 2 failed\n")
        self.assertEqual(C.Run._failed_modules(text), ["test_b", "infra.test_c"])


class ProbeLibraryTests(unittest.TestCase):
    def fake_http(self, meta):
        def http(method, url, headers=None, body=None, timeout=10.0):
            if url.endswith("/kb.html"):
                return 200, b"<html>"
            if url.endswith("/kb/meta.json"):
                return 200, json.dumps(meta).encode()
            if url.endswith("/kb/index.json"):
                return 200, json.dumps({"builds": [{"id": "abc"}]}).encode()
            return 200, json.dumps({"id": "abc", "figures": {}}).encode()
        return http

    def test_an_old_update_in_the_meta_is_accepted_only_while_the_rankings_are_flagged_stale(self):
        with mock.patch.object(C, "_http", self.fake_http({"data_update": "82.0.1", "data_stale": True})):
            try:
                out = C.probe_library("http://x", "82.1", "82.0.1")
            except C.CycleError as e:                       # a later check of the page may stop it; the update check must not
                self.assertNotIn("data update", str(e))
            else:
                self.assertTrue(out["data_stale"])
        with mock.patch.object(C, "_http", self.fake_http({"data_update": "82.0.1", "data_stale": False})):
            with self.assertRaises(C.CycleError) as cm:
                C.probe_library("http://x", "82.1")
            self.assertIn("data update 82.0.1", str(cm.exception))

    def test_a_stale_library_may_only_show_the_update_of_the_rankings(self):
        for shown, rankings, ok in (("82.0.1", "82.0.1", True), ("81.4", "82.0.1", False), ("82.0.1", None, False)):
            with self.subTest(shown=shown, rankings=rankings), mock.patch.object(C, "_http", self.fake_http({"data_update": shown, "data_stale": True})):
                try:
                    C.probe_library("http://x", "82.1", rankings)
                    message = ""
                except C.CycleError as e:
                    message = str(e)
                self.assertEqual("data update" in message, not ok, message)
