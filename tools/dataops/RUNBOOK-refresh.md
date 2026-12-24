# Runbook: refresh the data

For whoever does the next refresh, owner or co-maintainer. A refresh moves the tool to a newer DDO Builder commit and regenerates what is
derived from it. It changes data only. It never recalibrates the model, never merges, never deploys.

## What a refresh touches

| Written | By | Note |
|---|---|---|
| `data/ddobuilder/` (checkout) and `tools/ddobuilder.sha` | R2 | the upstream XML at the target commit; never committed |
| `data/cache/` | R3 | rebuilt with `--force`; never committed; the only step allowed to rebuild it |
| `data/actives/parsed_actives.json`, `data/spells/spells.json`, `slas.json`, `dice_conflicts.json`, `data/sustain/sources.json` | R4 | derived tables, regenerated from the cache (the sustain table by `tools/dataops/make_sustain.py`) |
| `data/DATA-VERSION.json` | R6 | Builder SHA, game update (from the ledger), date |
| `build/refresh/<sha7>/` | R8 to R13 | report, state, changelog draft, behaviour files; not committed |

`data/sustain/sources.json` is written by `tools/dataops/make_sustain.py` from the cache (heal spell table) and from the hypotheses kept
in that file (`STATIC`). R4 rewrites it; `--check-tables` and `make_sustain.py --check` fail when it differs from what the cache gives. A
cost marked `cost_ev: "D"` is an estimate for a class the cache has no cost for; review those lines in the diff.

Hazard: `ddoengine.cache.load()` rebuilds the cache silently when `data/ddobuilder` has changed mtimes. Never call anything that loads the
engine between R2 and R3, and never run the engine on a checkout where `python3 -m ddoengine.cache` reports a stale cache without meaning to
rebuild. The refresh passes `--force` on purpose; nothing else should.

## Before you start

1. Clean git tree on a branch (`refresh/builder-<sha7>`). The script refuses a dirty tree.
2. Pick the target: `--latest` or a 40-hex commit. Read the commit date: it decides which game update the data belongs to.
3. Game update. `data/game-updates.json` is the ledger, edited by hand from the official release notes. The stamp is the latest ledger entry
   on or before the Builder commit date. If the Builder commit predates the newest update, the stamp stays on the older update and the
   banner stays "behind": that is true, the data has not caught up. Pass `--game-update <number>` only after you have checked that the
   commit really contains that update's changes. Never invent an entry, a date or a notes link.
4. Private checkout only: add `--with-corpus` to also run the checks that read the private corpus. The public tree skips them and the
   report says so.

## Run

```
python3 tools/dataops/refresh.py --dry-run
python3 tools/dataops/refresh.py --sha <40 hex> [--game-update <number>] [--with-corpus]
python3 tools/dataops/refresh.py --check-tables          # guard alone, writes nothing
python3 tools/dataops/refresh.py --report-only build/refresh/<sha7>
```

Each step prints `step N/13 name ... ok` or stops with a message that ends in `Fix:`. The report is written even when a step fails.

| Step | What | Stops when |
|---|---|---|
| R1 | clean tree, Python version, counts before | dirty tree |
| R2 | fetch the XML at the commit, pin it | commit unreachable |
| R3 | `python3 -m ddoengine.cache --force`, counts drift | a kind goes to 0 or loses more than 5 percent |
| R4 | `ddoengine.actives --build-tables`, `ddoengine.spells --build-tables`, `make_sustain.py` | a builder fails or leaves an empty table |
| R5 | CC sources check; with `--with-corpus` also item sources and the monster table | never (drift goes to "Needs a human") |
| R6 | write `data/DATA-VERSION.json` from the ledger | no matching ledger entry |
| R7 | `python3 tools/run_tests.py --public` | any failure (the pull request stays a draft) |
| R8 | report on the synthetic fixtures, schema validation | an exception, a schema error |
| R9 | band and index before and after, behaviour fingerprint | never; a changed fingerprint labels the PR `claims-event` |
| R10 | `TestReferences` | never; a move is listed |
| R11 | samples, when a generator exists | a sample no longer validates |
| R12 | changelog draft | never |
| R13 | `refresh-report.md` | never |

## Read the report

- Status GREEN: nothing needs a person. AMBER: read "Needs a human" line by line. RED: the failing step and its `Fix:` line.
- Counts: a kind that disappears or shrinks a lot means the XML format changed, not that the game lost items.
- Derived tables: rows before and after. A table that did not change after a data refresh deserves a look.
- Claims: "CLAIMS EVENT" means the behaviour fingerprint moved. The claims registry falls back to S0 until a new check passes
  (see the validation tools). The refresh reports it and never edits claims.
- Checklist: step 7 release notes (edit the draft), step 8 rules outside the XML (read the official notes of the game update, one commit per
  proposed correction, each with its quoted sentence and URL), step 9 no recalibration, step 10 reference builds (a pin changes only in its
  own pull request).

## Roll back

`git checkout -- data/DATA-VERSION.json data/actives data/spells tools/ddobuilder.sha`, then rebuild the cache once on purpose at the old
commit. A refresh never commits for you.

## Time

Not yet measured end to end. Measured so far on the current checkout: the derived-table guard (`--check-tables`) takes about 3 seconds and
finds the three generated tables identical to a rebuild of the cache. The full rehearsal on an old commit (DATAOPS-13) replaces the guess of
8 to 30 hours per update with a measured figure.

## State when this runbook was written

Pinned Builder commit 27b87a15 (2026-10-21), game update 82.0.1, refreshed 2026-11-18. The ledger lists 82.1 (2026-11-04), so the
freshness state is "behind". Upstream HEAD at that time was Build 2.0.0.87 (2026-10-25), one commit ahead of the pin and still older than 82.1:
refreshing to it brings the newer data files but the stamp stays 82.0.1 and the banner stays "behind" until the Builder publishes a commit
with the 82.1 data. Check again with `git ls-remote` before running.

## The unattended cycle (`tools/dataops/cycle.py`)

The refresh above is one step of a cycle that can run on a timer. The cycle adds what happens before and after it; it never merges, never pushes and
never deploys to production unless `promote` is `"auto"`. The operating side (config, timer, alerts, roll back) is in `infra/RUNBOOK.md`, section "Data cycle".

```
python3 tools/dataops/cycle.py detect            exit 0 nothing changed, 10 something changed, 2 could not look
python3 tools/dataops/cycle.py run [--force]     one full cycle
python3 tools/dataops/cycle.py status            last run, steps, lock, failure memory, staging
python3 tools/dataops/cycle.py promote           the owner's command after a run passed staging
python3 tools/dataops/cycle.py stage ARTIFACT    put one private artifact on staging and probe it
python3 tools/dataops/cycle.py install-timer --print
python3 tools/dataops/staging.py up|deploy|rollback|status|down
```

`detect` compares the upstream HEAD (`git ls-remote`) with `ddobuilder_sha` of `data/DATA-VERSION.json`, and the ddobuildhub listing with `data/meta.json` through the code of
`ddobh.py` (listing parser, `fetch`, `parse_build`): new ids, removed ids, and builds whose content changed (views, likes and the fetch time are ignored; a stored build is looked at again only
after `hub.recheck_days`, at most `hub.max_rechecks` per call, 1 request per second).

| Cycle step | What | Writes | A crash here |
|---|---|---|---|
| detect | upstream HEAD and the hub listing; reads DATA-VERSION, meta.json and the builds from the commit `base_ref` points to, and records that commit | nothing | redone |
| worktree | `git worktree add -b data/<date>-<sha7> <work_dir>/worktrees/<run> <that commit>`; real copies of `data/cache` and `data/ddobuilder`, an empty `data/generated`; refuses a link; the branch and worktree names are written to the state first, so a crash leaves no orphan branch | the worktree only | the recovery deletes the branch when it holds no commit of this run |
| baseline | first run only: build the unchanged tree and put it on staging, so there is an old release to compare with and go back to | staging | redone |
| digest_base | `engine_digest.py compute` on the OLD data with the NEW code, through crun. It must equal the golden: if not, the engine moved without a data change = ENGINE DEFECT, the cycle stops and alerts | `build/cycle/` | redone |
| refresh_fetch | `refresh.py --fetch-only` (R1, R2: fetch and pin; needs `.git` and the network, so it runs here) | `data/ddobuilder`, `tools/ddobuilder.sha` | new worktree |
| refresh | `refresh.py --no-fetch --sha <head> --skip-suite` through crun (R3 to R13, no `.git` needed) | the worktree | new worktree |
| hub_sync | `ddobh.py sync --only <new and changed ids> --delay 3` (only those builds are fetched, 3 s apart, `Retry-After` honoured) | `data/builds`, `data/index.json`, `data/meta.json` | new worktree |
| figures | `tools/library_figures.py` for all builds when the engine data moved, else only for the new and changed builds, merged; then the figure moves (see below) | `data/library-figures.json`, `figures-movement.json` | new worktree |
| digest_new | `engine_digest.py compute` on the NEW data, then `compare` with the golden: kind `data` (inputs differ) = a data release, continue; the golden is never written | `build/cycle/` | redone |
| export, pages | `tools/kb_public.py --out web/kb` (`--data-stale` while gear sets and rankings are due), `web/scripts/build_pages.py` and `--check` | `web/` | new worktree |
| tests | `run_tests.py --public --exclude <host_bound>` through crun; the host-bound modules (they need a git work tree or the machine's systemd) run here; a failing module runs again on a private copy of the base tree with the old data; then `import_graph.py check` and `engine_pin.py check` | nothing | new worktree |
| commit | adds only `data/`, `web/` and `tools/ddobuilder.sha` (never the refresh output, a job output folder, private builds, the data copies, the toolbox files) | the branch | the recovery drops the run's own commit and the branch |
| artifact | `infra/build_artifact.py` into `<run>.partial/`, renamed when complete | `artifacts/` | the partial folder is deleted, step redone |
| deploy_staging | the real `deploy.sh local` on the staging root, then the probe | staging | a half extracted release is removed; a deploy still running is waited for (its flock) |
| probe_staging | records the figures as the new reference | `state/baseline.json` | redone |
| promote | `"ask"`: stops and prints the command; `"auto"`: `deploy.sh <target>`, probe, site deployment (never when a library build moved by more than 25 percent because of the data, or a test module pins the old data). Before anything is deployed, `production.site_values` is read (it must exist, parse and carry a real Turnstile key; `pages_project` without `site_values` is refused when the config loads) and production's `/healthz` must not answer 404 (a gateway still in staging mode: open it with `infra/go_public.sh`, RUNBOOK "Go public"). A crash in the middle is resumed: the phases deployed, probed and pages are saved, and a release already current is not deployed again | production | resumed from the saved phase |

**Data on the VM.** Every crun job runs `cycle_data.py verify` first. `cycle_data.py stamp` (run here before the submit) records digests of `data/cache`, `data/ddobuilder`, `data/builds`, `DATA-VERSION.json`, the pin and the corrections, a nonce, the run id and the digests of the shared data; the job refuses to start when a link leaves its folder, the marker `data/ddobuilder/.cycle-private` holds another run id, or one digest differs. It prints `inputs verified: host=... root=... run=... nonce=... digests`, which the cycle stores in the step (`job.inputs_proof`) and refuses to go on without. The job ends with `cycle_data.py outputs` (sha256 of every output file); what crun brings back is checked against it (`check --prune`, one `crun pull` retry, files the job deleted are removed here). A stale or cut pull is a failure.

**Toolbox.** When `base_ref` lacks the cycle's own tools (`refresh.py`, `cycle_data.py`, `figures_move.py`, `update_data.py`, `ddobh.py`), the cycle lays its copies over the worktree (`git update-index --skip-worktree`, recorded in `toolbox`); the commit step adds only `data`, `web` and the pin, so they are never committed.

**Data release or engine defect.** The digest is run twice with the same code: on the old data (must equal the golden) and on the new data. Old data differs = ENGINE DEFECT: stop, alert, do nothing else. Old data equal and new data differs = a data release: continue, leave the golden alone, and the alert says the golden is behind the data on purpose (n of 87 entries moved). The owner regenerates the golden in the batch that accepts the data (`engine_digest.py compute --out tests/engine/golden/engine_digest.json`, then `engine_pin.py update`). A test module that fails on the new data is run again on the old data: pass there = it pins the old data (continue, hold the promotion, name it in the alert); fail there too = a defect or the machine (stop). The cycle never edits a test or a golden.

**Figure moves.** `data/library-figures.json` at the base commit against the new one. A build counts as moved when its damage index or leveling score changed by more than 5 percent of the old value (old value floored at 0.05) or its solo skull by 1 or more (`figures.shift`, `figures.skull`). A build whose own content changed on ddobuildhub in the same cycle is listed apart (`cause: edited`): the author moved it, not the data. A data-caused move above 25 percent (`figures.hold_shift`) holds an automatic promotion. The alert line lists the biggest moves by name.

Gear sets and rankings are not regenerated (hours of CPU): the alert and the commit message say they are due, and `web/kb/meta.json` keeps `data_stale` true until they are.

The probe: `/healthz` ok for the new release id, `/v1/meta` shows that release and the new DDO Builder commit and game update, one real report on a public sample (`tests/engine/fixtures/synthetic/`)
with every number finite, the damage index within `probe.max_shift` (25 percent) and the solo skull within `probe.skull_tolerance` of the last good release, one share created, read and deleted
(then 404), one library page of the static site. When the deployment or the probe fails after the flip, the release is rolled back (`deploy.sh` does it for a failed health check, the cycle does it for a failed probe) and the
old release is probed again; the proof is `rollback_proof` in the run state. If the old release does not answer, the alert says ROLLBACK NOT PROVEN.

A killed cycle (`kill -9`) leaves its state file at the step it was in, marked running. The next `run` reaps the child it left (matched by working folder, never by pid alone) and its crun job, cleans the step and goes on.
Per-step logs are in `<work_dir>/state/runs/<id>/logs/`.

What the owner must do once: write the config, set the alert webhook, decide `promote`, enable the timer (`infra/RUNBOOK.md`). What happens by itself afterwards: everything above up to the staging probe and one alert line.

### Measured (one full cycle on a real update, DDO Builder 27b87a1 to 61ae590 and 8 ddobuildhub builds, 2026-12-23)

`base_ref` `claude/release-batch-4`, promote "ask", production off, all default steps. Seconds from the run state (`cycle.py status`); jobs ran on the Oracle VM chosen by crun (`host: auto`) while this machine was at load 50 to 70:
worktree with the two data copies 71 to 93, baseline (first run only) 121, digest on the old data 469 to 541, refresh_fetch 4 to 22, refresh 111 to 300, hub sync of 8 builds 46 to 51, figures of all 113 builds 653 to 1002 (the larger value
includes a wait in the crun queue), digest on the new data 523 to 613, export 22 to 28, pages under 1, public suite 689 (VM, plus the host-bound modules here), commit 1, artifact 17, staging deploy with the probe 27 to 41.
The cycle needed three tries to get through; the failures are what the cycle code now handles: (1) the tests step stopped on 10 modules (5 need git or systemd and cannot run on the VM, 5 pin the old data); (2) the staging probe wanted the library meta to show the new game update, but that meta carries the update of the published rankings, which stay behind until they are regenerated (it says so with `data_stale`); (3) a run was dropped and redone because each detect found one more changed build in the window of re-checks.
