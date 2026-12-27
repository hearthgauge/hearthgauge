# ddoengine architecture (state of 2026-12-05)

What is where, and how a build flows through the engine. Written for an agent that must edit the code without reading it all.
The tools and notes it names (`CONTRACT.md`, `tools/import_graph.py`, `tools/engine_digest.py`, `tools/engine_pin.py`) are kept in the private repository: see `CONTRIBUTING.md`.
Interfaces are fixed in `CONTRACT.md`; decisions and measurements of each module are in `NOTES-<module>.md`.
Facts here come from the code and from the `__init__.py` docstring of each package; the layering in the last section is a **target**, not the current state.

## Shape

51 module nodes (`python tools/import_graph.py report`): 40 flat `.py` modules and 11 packages. Eleven modules that exceeded 2000 lines were split into packages
(no behaviour change, same outputs: `tools/engine_digest.py` identical). Each package `__init__.py` opens with a map of its submodules
("a submodule imports only the ones above it") and re-exports every old name, private ones included, so `moves.<name>`, `legal.check`, `damage.evaluate`... still work.
Two agent packages were split the same way: `ddoagent/gate/` and `ddoagent/tools/`.

Rules for the packages:
- Mutable module state lives in exactly one submodule and is mutated, not rebound. Reading it through the package gives the live value; assigning on the package has no effect.
- A test patches a name on the submodule that looks it up (for example `moves.commit._empty_count`, `generate.params.CACHE_DIR`, `objectives.sheets.compute_sheet`, `validate.cases._engine`, `gearsets.propose._run_impl`), not on the package.
- Submodule names avoid shadowing a function (`legal.check` and `legal.index` are functions, so the submodules are `checker` and `legal_index`).
- Packages with a CLI keep it as `python -m ddoengine.<name>` through their `__main__.py` (all but `damage`).

## Module map by family

### Data
- `cache.py`: DDO Builder XML to `data/cache/*.json` (`build`), loads them (`load`, memoised per process, rebuilt when the fingerprint changes).
- `corrections.py`: local correction layer over upstream data (`data/data-corrections.json`). `itemsources.py`: item sources, extra items, curated leveling lists, per-alternative provenance. `accountprofile.py`: opt-in account profile (owned packs, source kinds, rare chests, augment / filigree policy) used by `gearopt` (`--profile`) and `tools/gear_audit.py`.
- `monsters.py`: parametric monster table by level and difficulty. `criteria.py`: role criteria and floors for the gear optimiser (`data/role-criteria.json`).
- `_sources.py`: source bytes of modules for cache keys; hashes a whole subpackage once a module is split.

### Model (build structure, import, export)
- `buildmodel.py`: `Build` dataclass and loaders (`load`: ddobuildhub JSON, build.txt). `declared_kit.py`: the kit a declared-stats case lists.
- `ddobuild_import.py`: `.DDOBuild` importer. `export.py`: build to build.txt and the structured `GearPlan`.
- `validate/` (validation harness, compares `stats.compute` to declared stats and DPS to real parses): `cases` (cases, tolerances, `evaluate_case`), `metrics`, `parse_model` (simulated parse vs real parses), `calibration` (scoreboard, leave-one-out, sensitivity), `runner` (`run`, `report`), `round7` (ground truth, layers L1..L7), `cli`.

### Rules
- `effects.py`: effect pool and DDO Builder stacking rules (`Pool`, `Context`).
- `gear.py`: ddobuildhub `gear` text to effects (cascade of matching, buff resolution). `wear.py`: class and race wear rules.
- `legal/` (legality; `check`, `check_gear`): `rules` (constants, RULES table, `RULES_VERSION`), `legal_index`, `access` (`Access`, past-life DP), `model` (resolved build, feat slots), `check_build`, `check_trees`, `engine_rules`, `gear_check`, `checker` (`check`, `budgets`), `feat_ops` (`allocate_stats`, `schedule_feats`, `feat_options`), `tree_ops` (`purchasable`, `fill_tree`, `migrate`), `cli`.

### Sheet
- `stats/` (`compute(build, scenario, gear) -> StatSheet`; mixins composed into one `_Engine`): `consts`, `helpers`, `base`, `sources` (trees, gear resolution, buffs), `stances`, `sheet_values` (driver, HP; `EPIC_HP_MODE`), `defense`, `spellvalues`, `weapons`, `exports`, `engine`, `api` (`compute`, `truncate_build`), `cli`.
- `survival.py`: EHP, Reaper margin, skull held, viability guards (`evaluate`, `ehp_report`). `sustain.py`: healing and sustain. `ki.py`: ki DPS. `reaper.py`: Reaper tables U81.4 and old era. `scenario.py`: normed scenarios P0, P_reaper, P_boss, P_dummy, P_burst.

### Damage
- `damage/` (`evaluate`, `relative`, `detect_engine`; pure: reads a sheet and a scenario): `params` (`MODEL_VERSION`, `PARAMS`), `core` (helpers, target model, `weapon_hit`), `engines` (`ENGINES`, `declared_sheet`), `spell_models`, `weapons`, `physical`, `evaluation` (pieces of `evaluate`), `detect` (`classify_engine`). The stance memo, `evaluate` and `relative` live in `__init__` on purpose (names rebound from outside).
- `spells/` (caster model, `spell_rotation`): `params`, `tables`, `spellbook`, `formula`, `eldritch`, `options`, `solver` (greedy and fluid LP), `rotation`, `sheet` (sheet-only price used by generator tier 1), `study`.
- `procs.py` (on-hit sources), `itemdamage.py` (item effects whose damage the game text does not give: one sourced table for `procs` and `spells`), `actives.py` (cooldown rotation), `simparse.py` (simulated parse report), `timeline.py` (event-driven time axis).

### Scoring
- `score.py`: normed build score (`score`, `score_scenario`, `ehp_summary`, `timeline_summary`, `engine_version`; `ENGINE_FILES`, `ENGINE_REVISION`, `LEGACY_STAMPS`). `scoring.py`: final score = leveling average plus endgame. `parity.py`: parity with the ddo-builds TypeScript engine.
- `objectives/` (generator objective vector, anti-Goodhart guards): `base`, `sheets` (`compute_sheet`, `role_metrics`, legality gate), `intent_model` (`Intent`), `identity` (`fingerprint`, `versions_key`, `Memo`), `envelope` (`kb_envelope`), `core` (`_evaluate_core`), `results` (`scalarize`, `dominates`, `decompose`), `evaluation` (`evaluate`, `evaluate_many`, process pool), `auditing`, `cli`.

### Leveling
`leveling.py` (spec, per-level evaluation), `leveling_snapshot.py` (build at level L, purchase order), `leveling_criteria.py` (criteria v2), `leveling_dims.py`, `leveling_par.py` (par curves), `leveling_early.py`, `leveling_gear.py` (gear policies), `leveling_plan.py` (caster plans), `leveling_ref.py` (references, calibration report), `leveling_score.py` (v2 score, entry point), `leveling_validate.py` (V1..V13 harness), `reaper_leveling.py`, `consumables.py`.

### Search
- `gearopt/` (exact gear optimiser, CP-SAT; OR-Tools optional, `SolverMissing` otherwise): `base`, `problem` (`Problem`, `run_parallel`), `linear` (linear stacking model), `model` (CP-SAT encoding), `refine`, `report`, `search` (`optimise`, `optimise_leveling`), `cli`.
- `gearsets/` (published per-band and endgame gear sets): `params`, `context`, `session`, `pools`, `search`, `result` (`GearSet`, `RANKING_REVISION`, `engine_version`), `propose` (`propose_leveling`, `propose_endgame`), `verify`, `cli` (`generate_all`).
- `topgear.py`: best gear from owned items. `buildopt.py`: local search over feats/enhancements/destinies of an existing build (uses `gearopt.Problem`), with its opt-in owner rules (`Rules`, `rule_violations`, `flat_patches`) in the same module.
- `generate/` (build generator; CLI `python -m ddoengine.generate`): `params`, `selection` (Pareto, NSGA-II), `runstate` (checkpoint, resume), `explain`, `search` (phases A to D), `packaging`, `gates`, `report`, `pipeline` (`run`), `cli`.
- `moves/` (mutation, crossover, repair; every child legal or `None`): `constants`, `core` (`Candidate`, `Prov`, `MoveContext`), `gate`, `repair_steps` (R1..R4), `repair_feats` (R5), `selections`, `fill`, `commit` (`repair`, `fill_unspent`), `seeds`, `foci`, `ops_basic`, `ops_tree`, `ops_gear`, `search` (`OPERATORS`, `mutate`, `crossover`), `analysis`.
- `catalog/` (KB candidate pools, access filters, seeds): `core`, `kb`, `access`, `candidates`, `gearfit`, `adapt`, `selection`, `report`.

## Data flow

```
cache.load()  ->  buildmodel.load(ref)  ->  stats.compute(build, scenario, gear)  ->  damage.evaluate / relative  ->  survival.evaluate / ehp_report
                  (Build)                   (StatSheet: values + levels)             (DPS index per engine)           (EHP, skull held, guards)
                                                                         \_______________ score.score_scenario / score.score ______________/
                                                                                       normed score, interval, verdict per scenario
```
- Entry for a number: `score.score(build)` (three scenarios), `score.ehp_summary`, `score.timeline_summary`. `objectives.evaluate(build, intent)` wraps the same sheet (`objectives.sheets.compute_sheet`) for the generator, with a memo.
- Casters: `damage` calls `spells.spell_rotation` (full build) or the sheet-only price (`spells.sheet`, tier 1); `procs`, `actives`, `simparse`, `timeline` read the same sheet.
- Leveling: `leveling_snapshot` (build at level L) to `leveling_criteria` / `leveling_score` (per-level score) to `scoring` (final score).
- Generator: `catalog` (pools, seeds) to `generate.pipeline.run` (phases seed, local, NSGA-II, polish) calling `moves` (operators, repair, legality gate through `legal`) and `objectives.evaluate`; output to `data/generated/` and a gate in `ddoagent/gate/`.
- Gear: `gearopt` (exact, one build and content) and `gearsets` (published sets per band; uses `leveling_*` and the damage model), `topgear` (owned items), `buildopt` (build changes on top of `gearopt.Problem`).
- Report path outside the engine: `service/report.py` calls the engine; the worker (`worker/worker.py`) runs it; `gateway/` only spools jobs.

## State and caches worth knowing

| What | Where | Note |
|---|---|---|
| Parsed game data | `cache._DATA` (via `cache.load()`) | one dataset per process, memoised; no way to hold two updates in one process |
| Stance memo | `damage._stance_memo`, `damage.STANCE_MEMO_ENABLED`, `damage.stance_memo()` | active only inside the context manager; the build must stay read-only inside it |
| Gear resolution | `stats.sources._GEAR_MEMO` (`stats.reset_gear_memo` for tests), `objectives.sheets._GEAR_CACHE` (96 entries) | |
| Legal index, spell tables, catalog pools | `legal.legal_index._INDEX`, `spells.tables._CACHE`, `catalog.core._POOLS` / `_BUILD_MEMO` | |
| Objective memo and pool | `objectives.identity.Memo`, `objectives.evaluation._POOL` (shared process pool) | |
| `objectives.base.LEGAL_BACKEND` | rebound by tests and pool workers; assign it in `base` | |
| Generator state and cache | `generate.params.CACHE_DIR`, `STATE_DIR`, `OUT_DIR` | tests rebind them on `generate.params`; on-disk cache can reach hundreds of MB |
| Versions | `score.ENGINE_REVISION` (+ `LEGACY_STAMPS`), `gearsets.RANKING_REVISION`, `damage.MODEL_VERSION`, `spells.MODEL_VERSION`, `legal.RULES_VERSION`, `moves.MOVES_VERSION`, `generate.GENERATE_VERSION` | explicit, not hashed from bytes; bump rules in `/CLAUDE.md` |
| Source-hash cache keys | `objectives.versions_key`, `leveling_ref.stamp`, `simparse.extras_version`, `itemsources.source_hash` | local caches, read through `_sources.py` |

## Import-cycle debt (measured with `python tools/import_graph.py report`, 2026-12-05)

- 51 module nodes. Load-time imports form **no cycle** (`load_modules` 0): importing any module works in any order.
- Counting late imports too, **38 modules sit in one strongly connected component** (`cycle_modules` 38, `largest_cycle` 38, 1 component, `cycle_edges` 211). Members: `actives, buildmodel, catalog, consumables, damage, ddobuild_import, declared_kit, export, gear, gearsets, itemsources, ki, legal, leveling*, moves, objectives, procs, reaper_leveling, score, scoring, simparse, spells, stats, survival, sustain, timeline, validate, wear`.
- **416 late imports** (statements inside functions that reach another engine module). Top: `objectives` 56, `gearsets` 44, `leveling_validate` 31, `leveling_criteria` 25, `damage` 17, `leveling_score` 15, `leveling_snapshot` 14, `leveling_ref` 13.
- The ratchet (`tools/import_graph.py check`, golden `tests/engine/golden/import_graph.json`) only lets these numbers fall. Known hard cycles from the audit: `damage <-> stats`, `gear <-> objectives/damage`, `leveling <-> leveling_score <-> leveling_validate`, `scoring <-> score`, `gearsets <-> leveling_gear`.

## Target layering (TARGET, not current)

From the maintainers' architecture notes, section 6; nothing below exists as folders yet. One direction of dependency, no in-function import except optional `ortools`:

`util`, `data` (cache, corrections, itemsources, monsters, criteria) -> `model` (buildmodel, declared_kit, ddobuild_import, export, validate) -> `rules` (effects, legal, gear, wear) -> `sheet` (stats, survival, sustain, ki) -> `damage` (damage, spells, procs, actives, simparse, timeline, scenario, reaper) -> `scoring` (score, scoring, objectives, parity) -> `leveling` -> `search` (gearopt, gearsets, topgear, buildopt, generate, moves, catalog) -> `cli`.

Cycles to cut first: `damage <-> stats` (extract shared terms into a `sheet` module), `gear <-> objectives/damage` (move the evaluating calls into `search`), `leveling_validate` (a report, make it a leaf). During the move, old paths stay importable by re-export.

## ddoagent (build agent, M5)

- `gate/` (delivery gate, a pure function of an answer JSON and the generator run folders; `check_answer`, `audit_answer_dir`, `render_markdown`; CLI `python -m ddoagent.gate <answer-dir>`): `base`, `metrics`, `labels`, `numbers` (traceable figures, placeholders), `runs` (deep re-check), `checks`, `prose` (game names), `claims`, `core`, `render`, `entry`, `cli`. Tests patch `gate._versions_key` and `gate.cache_roots` on the package; submodules read them through `_gate_pkg()`.
- `tools/` (read-only tools, no path, URL or shell string accepted): `constants`, `core` (envelopes, `untrusted()`, `ToolContext`), `intent`, `runs`, `kb_tools`, `run_tools` (`run_generator`, `get_proposal`...), `answer_tools` (`check_answer`, `submit_answer`), `schemas`, `readonly` (Release 0 profile), `registry` (`call_tool`, `tool_definitions`). Rebindable names (`CACHE_ROOTS`, `AGENT_RUNS_ROOT`, `EXTENSION_MODULES`, `_versions_key`, `_gate_module`) are read through `core.pkg()` at call time.
- Outside the packages: `runner.py` (dev runner, one `claude -p` per request, local subscription only), `mcp_server.py` (stdio MCP), `mcp_http.py` and `kb_readonly.py` (Release 0 read-only KB profile), `leveling_tool.py` and `r7_tools.py` (extension tools), `eval/` (25-request M5 evaluation), `prompts/`. Design: `ddoagent/AGENT-DESIGN.md`; notes: `ddoagent/NOTES-*.md`.
