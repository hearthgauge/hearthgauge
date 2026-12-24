#!/usr/bin/env python3
"""One scripted data refresh: DDO Builder commit to a reviewed set of derived data, with a report (DATAOPS-1, DATAOPS-2).

    python3 tools/dataops/refresh.py --dry-run                  print the 13 steps; no network, no subprocess, no write
    python3 tools/dataops/refresh.py --sha <40 hex> [--ci]      run the pipeline at that Builder commit
    python3 tools/dataops/refresh.py --latest [--ci]            same, at the upstream HEAD (git ls-remote)
    python3 tools/dataops/refresh.py --report-only <dir>        rebuild refresh-report.md from the saved state
    python3 tools/dataops/refresh.py --check-tables             derived-table guard alone: rebuild in memory, compare, write nothing
    python3 tools/dataops/refresh.py --sha <40 hex> --fetch-only    R1 and R2 only: move data/ddobuilder to the commit and pin it (needs .git and the network)
    python3 tools/dataops/refresh.py --sha <40 hex> --no-fetch      R3 to R13 on a tree whose checkout is already at the commit (no .git needed: the
                                                                    unattended cycle runs this part on the VM, which gets no .git folder)

The wrapper calls tools/update_data.py (steps 2 to 6 of the axis) and adds what that script leaves stale: the derived tables
(data/actives/parsed_actives.json, data/spells/spells.json and slas.json, data/sustain/sources.json), the tests, a behaviour diff on the
public synthetic builds and a report. Artifacts go to build/refresh/<sha7>/. It stops at the first failing step with a message that ends
in `Fix:`. It never merges, deploys or recalibrates; a refresh changes data only.

This script WRITES data/cache, data/ddobuilder and the derived tables when run for real (that is its job). Nothing in it runs at import,
and --dry-run, --report-only and --check-tables never write.

Steps:  R1 preconditions   R2 fetch and pin   R3 rebuild cache   R4 derived tables   R5 item sources and checks   R6 version stamp
        R7 public suite    R8 fixture smoke   R9 behaviour diff  R10 reference builds R11 samples   R12 release-notes draft   R13 report
"""
from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import update_data as U  # noqa: E402

STEPS = [
    ("R1", "Preconditions"), ("R2", "Fetch and pin"), ("R3", "Rebuild cache"), ("R4", "Derived tables"),
    ("R5", "Item sources and checks"), ("R6", "Version stamp"), ("R7", "Public suite"), ("R8", "Fixture smoke"),
    ("R9", "Behaviour diff"), ("R10", "Reference builds"), ("R11", "Samples"), ("R12", "Release notes draft"), ("R13", "Report"),
]
DERIVED_TABLES = ("data/actives/parsed_actives.json", "data/spells/spells.json", "data/spells/slas.json", "data/sustain/sources.json")
DROP_FAIL_RATIO = 0.05          # a cache kind that loses more than this share of its rows is an XML format change, not a refresh
SUITE_TIMEOUT_S = 3600


class StepFailure(Exception):
    """A step failed; the message ends with a 'Fix:' sentence."""


# --------------------------------------------------------------------------- pure helpers (unit-tested)
def count_drift_problems(before: dict, after: dict) -> list:
    """Cache kinds that went to zero or dropped by more than 5 percent. New kinds and growth are fine."""
    problems = []
    for kind, b in sorted(before.items()):
        a = after.get(kind, 0)
        if not isinstance(b, int) or b <= 0:
            continue
        if a == 0:
            problems.append(f"{kind}: {b} -> 0")
        elif (b - a) / b > DROP_FAIL_RATIO:
            problems.append(f"{kind}: {b} -> {a} (more than {int(DROP_FAIL_RATIO * 100)}% lost)")
    return problems


def table_rows(path: Path) -> int | None:
    """Row count of a derived table: a list, or a dict with rows/spells."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(d, list):
        return len(d)
    for key in ("rows", "spells"):
        if isinstance(d.get(key), (list, dict)):
            return len(d[key])
    return len(d)


def sustain_stale(root: Path) -> list:
    """The sustain table against what tools/dataops/make_sustain.py builds from the cache in ``root``: [] when the file is up to date,
    else one line saying how. Reads the cache as plain JSON and writes nothing."""
    sys.path.insert(0, str(HERE))
    import make_sustain as MS
    path = root / "data" / "sustain" / "sources.json"
    try:
        text = MS.render(MS.build(root / "data" / "cache"))
    except MS.SustainError as exc:
        return [f"sustain table cannot be rebuilt from the cache: {exc}"]
    try:
        on_disk = path.read_text(encoding="utf-8")
    except OSError:
        return ["data/sustain/sources.json is missing"]
    return [] if on_disk == text else ["data/sustain/sources.json differs from what the cache gives (python3 tools/dataops/make_sustain.py)"]


def tables_equal(on_disk, rebuilt) -> bool:
    """Same content, whatever the key order or formatting (a JSON round trip normalises tuples)."""
    return json.loads(json.dumps(on_disk, sort_keys=True)) == json.loads(json.dumps(rebuilt, sort_keys=True))


def derived_table_diffs(root: Path, rebuilt: dict) -> list:
    """Derived-table guard: for each rebuilt table {relative path: content}, name the ones that differ from the file on disk."""
    stale = []
    for rel, content in sorted(rebuilt.items()):
        p = root / rel
        try:
            disk = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stale.append(f"{rel}: missing or unreadable")
            continue
        if not tables_equal(disk, content):
            stale.append(f"{rel}: differs from a rebuild of the current cache")
    return stale


def status_of(failed: str | None, needs_human: list) -> str:
    if failed:
        return f"RED (failed at {failed})"
    return "AMBER (needs a human)" if needs_human else "GREEN"


def render_report(state: dict) -> str:
    s = state
    sha7 = s["sha"][:7]
    claims = "CLAIMS EVENT (fingerprint changed, claim state reverts to S0)" if s.get("claims_event") else "unchanged"
    lines = [f"# Data refresh: DDO Builder {sha7} (game update {s.get('game_update', '?')}, {s.get('game_update_date', '?')})",
             f"Status: {status_of(s.get('failed'), s.get('needs_human', []))}", f"Claims: {claims}", ""]
    lines += ["## Counts", "", "| kind | before | after | delta |", "|---|---|---|---|"]
    for k in sorted(set(s.get("counts_before", {})) | set(s.get("counts_after", {}))):
        b, a = s["counts_before"].get(k), s["counts_after"].get(k)
        lines.append(f"| {k} | {b} | {a} | {'' if b is None or a is None else a - b} |")
    lines += ["", "## Derived tables", "", "| table | rows before | rows after |", "|---|---|---|"]
    for t, (b, a) in sorted(s.get("tables", {}).items()):
        lines.append(f"| {t} | {b} | {a} |")
    lines += ["", "## Behaviour on fixtures", ""]
    beh = s.get("behaviour") or {}
    if beh.get("rows"):
        lines += ["| fixture | band before | band after | index before | index after |", "|---|---|---|---|---|"]
        lines += [f"| {r['fixture']} | {r['band_before']} | {r['band_after']} | {r['index_before']} | {r['index_after']} |" for r in beh["rows"]]
    else:
        lines.append(beh.get("note", "not computed"))
    lines += ["", "## Reference builds moved", "", s.get("references", "none"), "", "## Needs a human", ""]
    lines += [f"- {n}" for n in s.get("needs_human", [])] or ["- nothing"]
    lines += ["", "## Checklist", "",
              "- [ ] Step 7, release notes: edit and approve the draft (changelog-draft.md)",
              "- [ ] Step 8, rules outside the XML: read the release notes of the game update and propose edits to the corrections and spell rules, each with its quoted sentence and URL",
              f"- [ ] Step 9, no recalibration: the stamp stays calibrated_on_update = {s.get('calibrated_on', 'see data/ENGINE-CALIBRATION.json')}",
              "- [ ] Step 10, reference builds: review the list above; a pin changes only in its own pull request", "", "## Time", "",
              "| step | seconds | result |", "|---|---|---|"]
    for sid, secs, res in s.get("timings", []):
        lines.append(f"| {sid} | {secs:.1f} | {res} |")
    return "\n".join(lines) + "\n"


def changelog_draft(state: dict) -> str:
    moved = [r for r in (state.get("behaviour") or {}).get("rows", []) if (r["band_before"], r["index_before"]) != (r["band_after"], r["index_after"])][:5]
    out = [f"## v<N> - {datetime.date.today().isoformat()}", "", "### Numbers that moved", ""]
    out += [f"- {r['fixture']}: band {r['band_before']} -> {r['band_after']}, index {r['index_before']} -> {r['index_after']}" for r in moved] or ["- none on the fixtures"]
    out += ["", "### Data", ""]
    out += [f"- {k}: {state['counts_before'].get(k)} -> {state['counts_after'].get(k)}" for k in sorted(state.get("counts_after", {}))
            if state["counts_before"].get(k) != state["counts_after"].get(k)] or ["- no count changed"]
    out += ["", "### App", "", "- Data refreshed to DDO Builder " + state["sha"][:7] + f", game update {state.get('game_update', '?')}.",
            "", "### Fixed wrong numbers", "", "- none", "", "### Known issues", "", "- none recorded by the refresh", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------- the pipeline
class Pipeline:
    """Runs the steps. `run` executes an argv list in the repository (replaced in tests); `hooks` replace the engine-dependent steps."""

    def __init__(self, root: Path, sha: str, ci: bool = False, run=None, hooks: dict | None = None, today: str | None = None,
                 game_update: str | None = None, with_corpus: bool = False, skip_suite: bool = False, allow_dirty: bool = False,
                 no_fetch: bool = False):
        self.root, self.sha, self.ci, self.today = Path(root), sha, ci, today
        self.game_update, self.with_corpus, self.skip_suite, self.allow_dirty = game_update, with_corpus, skip_suite, allow_dirty
        self.no_fetch = no_fetch
        self.run = run or self._run
        self.hooks = hooks or {}
        self.out = self.root / "build" / "refresh" / sha[:7]
        self.state = {"sha": sha, "needs_human": [], "timings": [], "tables": {}, "counts_before": {}, "counts_after": {}}
        self.py = sys.executable or "python3"

    def _run(self, argv: list, timeout: int | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(argv, cwd=self.root, capture_output=True, text=True, timeout=timeout)

    def need(self, msg: str) -> None:
        self.state["needs_human"].append(msg)

    def check_ok(self, r, what: str, fix: str) -> None:
        if r.returncode != 0:
            tail = (r.stdout + r.stderr).strip().splitlines()[-3:]
            raise StepFailure(f"{what} failed (exit {r.returncode}): {' | '.join(tail)}. Fix: {fix}")

    # -- steps
    def r1(self):
        if not self.allow_dirty:
            r = self.run(["git", "status", "--porcelain", "--untracked-files=no"])
            if r.stdout.strip():
                raise StepFailure("the git tree has uncommitted changes. Fix: commit or stash them, then rerun.")
        if sys.version_info < (3, 11):
            self.need(f"Python {sys.version_info.major}.{sys.version_info.minor}: the public suite targets 3.11")
        st = self.state
        st["counts_before"] = U.cache_counts(self.root)
        st["version_before"] = self._read_json("data/DATA-VERSION.json")
        for t in DERIVED_TABLES:
            st["tables"][t] = [table_rows(self.root / t), None]

    def commit_date_file(self) -> Path:
        return self.out / "builder-commit-date.txt"

    def commit_date(self) -> str | None:
        """The date of the Builder commit: from the checkout when it has a .git folder, else from the file the fetch step left (a copy on another
        machine carries no .git folder)."""
        d = U.commit_date(self.sha, self.root)
        if d:
            return d
        try:
            t = self.commit_date_file().read_text(encoding="utf-8").strip()
            return t if t else None
        except OSError:
            return None

    def r2(self):
        if self.no_fetch:
            cur = (self.root / "tools" / "ddobuilder.sha").read_text(encoding="utf-8").strip() if (self.root / "tools" / "ddobuilder.sha").exists() else ""
            if cur != self.sha:
                raise StepFailure(f"--no-fetch but tools/ddobuilder.sha holds {cur[:7] or 'nothing'}, not {self.sha[:7]}. Fix: run the fetch part first (--fetch-only).")
            return
        for s in U.plan(self.sha, False, self.root):
            if s["step"] in (2, 3):
                if s["cmd"] is not None:
                    self.check_ok(self.run(s["cmd"]), s["title"], "check the network and that the commit exists upstream")
                else:
                    (self.root / "tools" / "ddobuilder.sha").write_text(self.sha + "\n", encoding="utf-8")
        d = U.commit_date(self.sha, self.root)
        if d:
            self.out.mkdir(parents=True, exist_ok=True)
            self.commit_date_file().write_text(d + "\n", encoding="utf-8")

    def r3(self):
        self.check_ok(self.run([self.py, "-m", "ddoengine.cache", "--force"]), "cache rebuild", "read the output; the XML format may have changed")
        self.state["counts_after"] = U.cache_counts(self.root)
        bad = count_drift_problems(self.state["counts_before"], self.state["counts_after"])
        if bad:
            raise StepFailure("cache counts moved too far: " + "; ".join(bad) + ". Fix: inspect the Builder commit for a format change before going on.")

    def r4(self):
        for mod in ("ddoengine.actives", "ddoengine.spells"):
            self.check_ok(self.run([self.py, "-m", mod, "--build-tables"]), f"{mod} --build-tables", "read the output above; the table was not trusted")
        self.check_ok(self.run([self.py, str(HERE / "make_sustain.py"), "--cache-dir", str(self.root / "data" / "cache"),
                                "--out", str(self.root / "data" / "sustain" / "sources.json")]), "make_sustain", "read the output above; the sustain table was not trusted")
        for t in DERIVED_TABLES:
            n = table_rows(self.root / t)
            self.state["tables"][t][1] = n
            if not n:
                raise StepFailure(f"{t} has no rows after its builder ran. Fix: read the builder output; do not publish with an empty table.")

    def r5(self):
        checks = [("CC sources", [self.py, "tools/build_cc_sources.py", "--check"])]
        if self.with_corpus:
            checks = [("item sources", [self.py, "tools/classify_item_sources.py"])] + checks + \
                     [("monster table", [self.py, "tools/build_monsters.py", "--check-table"])]
        else:
            self.need("item sources and the monster table were not checked (they read the private corpus: rerun with --with-corpus in the private checkout)")
        for name, cmd in checks:
            r = self.run(cmd)
            if r.returncode != 0:
                self.need(f"{name} check reports drift: {' '.join((r.stdout + r.stderr).strip().splitlines()[-1:])}")

    def r6(self):
        try:
            v = U.write_version(self.root, self.today, self.game_update, self.commit_date())
        except U.UpdateError as e:
            raise StepFailure(str(e)) from None
        self.state.update(game_update=v["game_update"], game_update_date=v["game_update_date"])
        try:
            latest = U.freshness.load_updates(self.root)[-1]["number"]
            if latest != v["game_update"]:
                self.need(f"game update unconfirmed: the stamp is {v['game_update']} but the ledger lists {latest} as the latest")
        except Exception:  # noqa: BLE001 - the ledger cross-check is advisory: any failure to read it is ignored
            pass
        cal = self._read_json("data/ENGINE-CALIBRATION.json")
        if cal:
            self.state["calibrated_on"] = cal.get("calibrated_on_update")

    def r7(self):
        if self.skip_suite:
            self.need("the public suite was skipped (--skip-suite): run it before merging")
            return
        cmd = self.hooks.get("suite_cmd") or [self.py, "tools/run_tests.py", "--public"]
        self.check_ok(self.run(cmd, SUITE_TIMEOUT_S), "public suite", "fix the failing module; the pull request stays a draft until the suite is green")

    def r8(self):
        smoke = self.hooks.get("smoke") or self._default_smoke
        problems = smoke(self.root)
        if problems:
            raise StepFailure("fixture smoke failed: " + "; ".join(problems[:3]) + ". Fix: open the report of that fixture and find the cause.")

    def r9(self):
        beh = self.hooks.get("behaviour") or self._default_behaviour
        res = beh(self.root, self.out)
        self.state["behaviour"] = res
        if res.get("claims_event"):
            self.state["claims_event"] = True
            self.need("behaviour fingerprint changed: label the pull request claims-event; the claim state falls back to S0 until a new freeze passes")

    def r10(self):
        r = self.run([self.py, "-m", "unittest", "tests.engine.test_score.TestReferences"], 1800)
        if r.returncode == 0:
            self.state["references"] = "none moved beyond the tolerance (TestReferences passes)"
        else:
            self.state["references"] = "TestReferences reports a move: " + " | ".join((r.stdout + r.stderr).strip().splitlines()[-3:])
            self.need("reference builds moved: review the list; a pin changes only in its own pull request")

    def r11(self):
        gen = self.root / "web" / "make_samples.py"
        if not gen.exists():
            self.need("no sample generator in this tree: samples were not regenerated")
            return
        self.check_ok(self.run([self.py, str(gen)]), "sample generation", "a sample no longer validates against the schema")

    def r12(self):
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "changelog-draft.md").write_text(changelog_draft(self.state), encoding="utf-8")

    def r13(self):
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "state.json").write_text(json.dumps(self.state, indent=1, sort_keys=True), encoding="utf-8")
        (self.out / "refresh-report.md").write_text(render_report(self.state), encoding="utf-8")

    # -- defaults that need the engine (subprocess-free, run in this process only when the pipeline runs for real)
    def _default_smoke(self, root: Path) -> list:
        sys.path.insert(0, str(root))
        import importlib
        report = importlib.import_module("service.report")
        schema = importlib.import_module("service.schema")
        sch = schema.load_schema("report")
        fx = root / "tests" / "engine" / "fixtures" / "synthetic"
        problems = []
        for f in sorted(fx.glob("*.DDOBuild")):
            try:
                rep = report.report(f.read_bytes())
            except Exception as e:  # noqa: BLE001 - any exception is a failure of the step
                problems.append(f"{f.name}: {e.__class__.__name__}")
                continue
            problems += [f"{f.name}: {m}" for m in schema.validate(rep, sch)[:2]]
            problems += [f"{f.name}: a warning names a path" for w in rep.get("warnings", []) if "/" in str(w) and "home" in str(w)]
        return problems

    def _default_behaviour(self, root: Path, out: Path) -> dict:
        sys.path.insert(0, str(root / "tools" / "validation"))
        import fingerprint as fp
        import importlib
        report = importlib.import_module("service.report")
        base_p = root / "tests" / "engine" / "golden" / "refresh-baseline.json"
        base = json.loads(base_p.read_text(encoding="utf-8")) if base_p.exists() else {}
        rows, now = [], {}
        for name in fp.FIXTURES:
            nums = fp.report_numbers(report.report((fp.FIXTURE_DIR / name).read_bytes()))
            now[name] = nums
            b = base.get(name)
            rows.append({"fixture": name, "band_before": (b or {}).get("skull_held", ["?"])[0] if b else "n/a", "band_after": nums["skull_held"][0],
                         "index_before": "n/a" if not b else next(iter(b["scenarios"].values()))["dps_rel"][0],
                         "index_after": next(iter(nums["scenarios"].values()))["dps_rel"][0]})
        out.mkdir(parents=True, exist_ok=True)
        (out / "behaviour-after.json").write_text(json.dumps(now, indent=1, sort_keys=True), encoding="utf-8")
        res = {"rows": rows, "note": "" if base else "no stored baseline (tests/engine/golden/refresh-baseline.json): before values are n/a"}
        freeze = root / "validation" / "rank" / "FREEZE.json"
        if freeze.exists():
            frozen = json.loads(freeze.read_text(encoding="utf-8"))["freezes"]
            if frozen:
                last = frozen[max(frozen, key=lambda k: int(k[1:]))]
                res["claims_event"] = fp.behavior_fingerprint() != last["behavior_fingerprint"]
        return res

    def _read_json(self, rel: str):
        try:
            return json.loads((self.root / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def execute(self) -> dict:
        t_all = time.monotonic()
        for sid, title in STEPS:
            t0 = time.monotonic()
            print(f"step {sid[1:]}/{len(STEPS)} {title} ...", flush=True)
            try:
                getattr(self, sid.lower())()
                res = "ok"
            except StepFailure as e:
                self.state["failed"] = f"{sid} {title}"
                self.state["failure"] = str(e)
                self.state["timings"].append((sid, time.monotonic() - t0, "FAIL"))
                print(f"step {sid[1:]}/{len(STEPS)} {title} ... FAIL\n{e}", flush=True)
                try:
                    self.r13()      # the report is written even when a step failed
                except Exception:  # noqa: BLE001 - the report is best effort after a failed step: its own failure must not hide the step failure
                    pass
                return self.state
            self.state["timings"].append((sid, time.monotonic() - t0, res))
            print(f"step {sid[1:]}/{len(STEPS)} {title} ... ok", flush=True)
        self.state["seconds"] = time.monotonic() - t_all
        self.r13()      # rewrite with the full timing table
        return self.state


# --------------------------------------------------------------------------- guard alone
def check_tables(root: Path = ROOT) -> list:
    """Rebuild the derived tables in memory from the current cache and name those that differ from the files. Writes nothing."""
    sys.path.insert(0, str(root))
    from ddoengine import cache, actives, spells
    if not cache.cache_is_fresh():
        raise StepFailure("the data cache is stale or missing, and loading it would rebuild it silently. Fix: stop; rebuild the cache deliberately first.")
    rebuilt = {"data/actives/parsed_actives.json": actives.build_tables(write=False)}
    sp, sl = spells.build_tables(write=False)
    rebuilt["data/spells/spells.json"], rebuilt["data/spells/slas.json"] = sp, sl
    return derived_table_diffs(root, rebuilt) + sustain_stale(root)


def dry_run(sha: str | None, root: Path) -> str:
    lines = [f"DRY RUN: nothing is changed. Target DDO Builder commit: {sha or U.read_pinned_sha(root)}", f"Artifacts would go to build/refresh/{(sha or '<sha>')[:7]}/"]
    for sid, title in STEPS:
        lines.append(f"  {sid:<4} {title}")
    lines.append("Manual steps 7 to 10 become checklist lines in the report; the script never recalibrates, merges or deploys.")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sha")
    ap.add_argument("--latest", action="store_true")
    ap.add_argument("--ci", action="store_true", help="CI mode: no prompts (the script never prompts); recorded in the report")
    ap.add_argument("--report-only", metavar="DIR")
    ap.add_argument("--check-tables", action="store_true")
    ap.add_argument("--with-corpus", action="store_true", help="private checkout only")
    ap.add_argument("--skip-suite", action="store_true")
    ap.add_argument("--fetch-only", action="store_true", help="only R1 and R2 (move and pin the checkout)")
    ap.add_argument("--no-fetch", action="store_true", help="R3 to R13: the checkout is already at the commit; no .git folder is needed")
    ap.add_argument("--game-update", help="ledger entry to stamp, e.g. 82.1")
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = Path(a.root)
    try:
        if a.sha and not U.SHA_RE.match(a.sha):
            raise StepFailure(f"{a.sha!r} is not a 40-hex commit. Fix: pass the full SHA.")
        if a.dry_run:
            print(dry_run(a.sha, root))
            return 0
        if a.report_only:
            d = Path(a.report_only)
            state = json.loads((d / "state.json").read_text(encoding="utf-8"))
            (d / "refresh-report.md").write_text(render_report(state), encoding="utf-8")
            print(f"rewrote {d / 'refresh-report.md'}")
            return 0
        if a.check_tables:
            stale = check_tables(root)
            for s in stale:
                print(f"STALE {s}")
            print("derived tables in sync" if not stale else f"{len(stale)} stale")
            return 1 if stale else 0
        if not (a.sha or a.latest):
            raise StepFailure("no target. Fix: pass --sha <commit>, --latest, --check-tables or --dry-run.")
        sha = a.sha or U.latest_upstream_sha()
        if a.fetch_only and a.no_fetch:
            raise StepFailure("--fetch-only and --no-fetch exclude each other. Fix: pass one of them.")
        if a.fetch_only:
            p = Pipeline(root, sha, ci=a.ci)
            p.r1()
            p.r2()
            print(f"fetched and pinned {sha[:7]} (commit date {p.commit_date() or 'unknown'})")
            return 0
        st = Pipeline(root, sha, ci=a.ci, game_update=a.game_update, with_corpus=a.with_corpus, skip_suite=a.skip_suite,
                      allow_dirty=a.no_fetch, no_fetch=a.no_fetch).execute()
        print(f"report: {Pipeline(root, sha).out / 'refresh-report.md'}")
        return 1 if st.get("failed") else 0
    except (StepFailure, U.UpdateError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
