# Report and comparison, schema 1.4

The service returns two documents, both validated by a JSON schema in `service/`: `report.schema.json` (kind `report`) and
`compare.schema.json` (kind `comparison`). `schema_version` is `"1.4"`; both schemas still accept `"1.3"`, so stored shares and 1.3 fixtures keep validating. Every figure is a Number object
`{value, [lo, hi], evidence, absolute_reliable: false, unit}`; `evidence` is one of E, M, C, D. There is no absolute DPS, no
percentage and no percentile. The workbench (`POST /v1/bench`, below) answers with its own documents and shows an estimated DPS (`docs/bench.md`).

## What changed from 1.3 (schema 1.4, as-played headline)

Schema 1.4 adds fields only; a 1.3 client keeps working and ignores them. The 1.4-only required fields are asserted by
`tests/engine/test_headline_as_played.py`, not by the schema (its validator subset has no `if/then`).

| New or changed field | Meaning |
|---|---|
| `scenarios.P_played` | The as-played scenario is scored and carries `headline: true`; its `dps_rel` is the build-aware ratio (`basis` says so), `dps_rel_sheet_only` is the sheet-only ratio. |
| `dps_played` | Number: point = the conservative as-played reading, `lo` / `hi` = the as-played interval. |
| `confidence.headline_level`, `upper_unsourced_share`, `interval_flag`, `rank_point_unsafe` | Headline confidence; `confidence.level` is the minimum of the engine, ledger and headline levels (ceiling medium). |
| `unpriced_share_low`, `unpriced_share_high`, `excluded_share` | Top-level `Number` objects (evidence D, unit "fraction of the figure"). |
| `comparison` | Model-unit comparison block of the as-played run. |
| `stale`, `stale_reasons` | The build names a selection the data no longer has (removed or renamed by an update); confidence is capped at low. `stale_reasons` is private. |
| `detection` | The engine detection verdict: `inferred_engine`, `used_engine`, `status`, `excluded`, `flags` (public) and `exclusion_reason`, `reasons` (private). |
| `detail.ledger`, `detail.build_warnings`, `detail.headline_confidence` | The mechanics-coverage ledger, the importer warnings and the headline confidence reasons. All private. |

## What changed from 1.2

| Change | Where |
|---|---|
| Every sentence is English and has a catalogue key (`*_key`). | all `label`, `reason`, `note`, `unit`, `notices`, `notes` fields |
| `non_note` is now `not_rated`; `non_calibre` is now `uncalibrated`; the group context of the Reaper block is `"not_rated"`. | `status` fields, `leveling_reaper` |
| New `rules` block (what the legality checker found). | report |
| New `freshness` stamp (which data the report was computed with). | report |
| `engine.label` and `role.label` are free English text with a key, not a two-value enum. | report |

## Messages and keys

A field that holds a sentence carries the English text and the key of that sentence in `data/i18n/catalogue.en.json`:

```json
{"reason": "Not rated: ...", "reason_key": "not_scored.tank"}
{"unit": "effective HP at skull 6 (model)", "unit_key": "unit.ehp", "unit_params": {"skull": 6}}
```

* `<field>_key` is the catalogue key, `<field>_params` the parameters of its template (JSON scalars). A client renders the key in
  its own language, or shows the text.
* A list of sentences has a parallel list of keys: `notices` and `notices_key`, `notes` and `notes_key`. An entry of a key list is
  `null` for a sentence without a key. `confidence.reasons` now has `reasons_key` and `reasons_params` (parallel lists, `null` and
  `{}` for a reason the service does not recognise, which stays free text with its paths scrubbed). The service maps each engine
  confidence sentence to a `confidence.*` catalogue message and drops the build name from the contradiction sentences, so a reason
  never quotes the build. `warnings` is still English engine text that can quote the build; the schema accepts a `warnings_key`
  list but the service does not emit it.
* Names that come from the game data or from the user (build name, item names, source names) are data: they have no key and are not
  translated.
* Numbers inside `*_params` and inside `rules` are message parameters and counts, not model figures: they carry no evidence letter.
* `tools/i18n_inventory.py --strict` and `tests/engine/test_report_schema13.py` fail when a French string reaches a report or a
  comparison.

## Revision 1.3.1

`REPORT_REVISION` (`ddoengine/score.py`, hashed into `engine_version`) is `"1.3.1"`. `schema_version` stays `"1.3"`: the changes only
add fields, so a 1.3 client keeps working and ignores them.

| New field | Meaning |
|---|---|
| `engine.name`, `engine.name_key`, `engine.name_params` | Display name of the engine (`engine.melee-thf` is "melee, two-handed fighting"). `engine.value` stays the machine id. |
| `role.name`, `role.name_key`, `role.name_params` | Display name of the role (`role.melee`, `role.ranged`, `role.caster`, `role.tank`, `role.heal`). |
| `confidence.reasons_key`, `confidence.reasons_params` | Catalogue key and parameters of each confidence reason (see Messages and keys). |
| `freshness.message`, `freshness.message_key`, `freshness.message_params` | The sentence for the freshness state (`freshness.fresh`, `freshness.behind` or `freshness.old`). `null` when the state is `null`, that is, when no `today` was given. |
| `rules.checks[].params` for `rule.meta.*` | The undeclared input name is a parameter instead of being folded into the text. |

A client that does not know a name key falls back to `engine.value` or `role.value`. The web page reads `name_key` and
`message_key` first and falls back to the catalogue key built from the value.

## Result page: what to ask for, in which order

`POST /v1/report` takes the upload as the body and, optionally, `X-Options` (a JSON object, at most 512 bytes). Keys: `scenario`, `engine`, `role`
(values listed by `GET /v1/meta`) and `leveling` (the only value is `"on"`; `null` or no key means "not asked").

**Two requests, one analysis.** Measured on the Oracle VM (2026-12-22, `tools/measure_leveling.py`, 8 builds: the 4 web samples and the 4 service fixtures,
warm worker): a report takes 0.3 to 1.4 s, the leveling block adds 1.5 to 3.9 s for a melee or caster build and nothing for a ranged build (it has no
leveling). The first leveling of a caster in a cold worker took 21.9 s (7.5 s for the other caster), against a worker alarm of 30 s. So leveling is not
part of the first request:

1. `POST /v1/report` without `leveling`. The answer carries the as-played index (`dps_played`: `value`, `lo`, `hi`, evidence `D`), the `rules` block
   and `leveling` with `status: "not_requested"`.
2. When `role.value` is `melee` or `caster` and `leveling.status` is `not_requested`, the page sends the same upload again with
   `X-Options: {"leveling":"on"}` and swaps in the answer (a new `id`; share that one to share the leveling block). The answer is the same report with
   `leveling.status: "computed"` (`G`, one entry per level in `levels`, `dead_zones`, `notes`; `difficulty` is `"R1"`: the figure is read for one player alone on Reaper 1, since report revision 1.4.1, 2026-12-23; before it was `"hard"`). Levels 10 and 11 come back `masked: true` with a
   `reason` and no value. The second request may answer `202` (poll `GET /v1/jobs/<job>` like any report) or an error such as `job_timeout`: the first
   result stays valid, the page says that the leveling could not be computed and may offer a retry.
3. A tank, healer or ranged build never gets the second request: its first answer already says why, in `leveling.status: "not_rated"` and
   `leveling.reason` (and `not_scored` for tank and healer). If the page asks anyway the worker answers the same `not_rated` block at no cost.

The `leveling` block is public in shares (`service/report.share-allowlist.json`, `leveling: true`). A share made from the first answer holds
`not_requested`; the share button belongs to the id of the answer on screen.

**Limits.** One analysis is one charge. The first request is charged to the hourly `report` bucket (cache hits too). The gateway remembers, in memory only,
for 15 minutes, that this visitor paid for this upload with these options (`gateway/limits.py`, `note_analysis`); the first leveling request for the same
upload and the same options takes that mark and is not charged again (counter `report_leveling_followup`). A second leveling request, another upload,
other options, another visitor, or a leveling request with no first request in the last 15 minutes is charged like a report. The in-flight limit
(`inflight_reports_per_ip`) and the daily CPU breaker apply to both requests. The two answers are two cache entries (the option is part of the key).
Since 2026-12-23 every leveling request that needs computing, the free follow-up included, is also charged to its own hourly and daily buckets (see "Limits,
reasons and the leveling lane" below): the follow-up is free of the report buckets only. A leveling answer already in the cache costs no leveling charge
(2026-12-24). `GET /v1/meta` gives `limits.leveling_per_hour` and `limits.leveling_per_day`, so that the page can say the limit before it is reached.

## Uploads

The site takes DDO Builder files only. `POST /v1/report` answers `422 input_rejected` ("This file is not a DDO Builder file.") when the first
character of the body, after an optional BOM and white space, is not `<`. The importer behind the worker can also read a `build.txt` (what the
generator writes); the gateway no longer lets one through (before 2026-12-23 it scored it and answered 200). The check is in
`gateway/validation.py` (`check_is_xml`), before any cache lookup, job or charge.

## The `rules` block

```json
{"status": "ok" | "issues" | "not_checked", "rules_version": "2026-11-06", "mode": "lenient",
 "counts": {"error": 0, "warn": 0, "info": 3},
 "checks": [{"key": "rule.feat.prereq", "code": "feat.prereq", "severity": "error", "evidence": "E", "scope": "feat",
             "params": {"subject": "Cleave"}, "text": "Cleave at level 3: Feat Power Attack"}]}
```

* `key` is `rule.<code>`: the general statement of the rule in the catalogue. `text` is the checker's sentence for this build.
* `evidence` is the level of the rule: E read from the game data, M modelled from a cited game rule, D assumed.
* `severity` `info` is a declared-input assumption (the file does not say how many tomes it holds), not a finding about the build.
  `status` is `ok` when there is no error and no warning.
* The wording rule of the product: "no problem found in the rules we check", never "your build is legal".
* The block does not change the rating: a build with findings is still rated. If the checker cannot run, `status` is
  `not_checked` with a `reason`.

## The `freshness` stamp

```json
{"data_update": "82.0.1", "refreshed_on": "2026-11-18", "latest_known_update": {"number": "82.1", "date": "2026-11-04"},
 "known_updates": [{"number": "82.0.1", "date": "2026-10-21"}, {"number": "82.1", "date": "2026-11-04"}],
 "state": null, "days": null, "ledger_ok": true, "message": null, "message_key": null}
```

The stamp says which game update the data comes from and when it was refreshed. `latest_known_update` is the newest entry of the
game-update ledger (`data/game-updates.json`); `known_updates` lists every ledger entry (number, date) so a client can pick, as
`service/freshness.py` does, the newest one dated on or before its own today. The report never reads a clock, so `state` and `days` are `null` unless the caller
passes `today` to `service.report(..., today=date)`: then `state` is `fresh`, `behind` (a game update at least 7 days old is not in
the data) or `old` (data refreshed more than 30 days ago), as computed by `service/freshness.py`. The gateway computes the state per
request for `GET /v1/meta`. A missing or malformed ledger gives `ledger_ok: false` and no state. When the state is known the stamp also
carries `message`, `message_key` and `message_params`: the catalogue sentence of that state (all three states have one). Without a state both are `null`.

## Files a release must carry

The report path reads, besides `ddoengine/` and `service/`: the cache files, `data/DATA-VERSION.json`, `data/game-updates.json`
(freshness), `data/i18n/catalogue.en.json` (messages) and the small data files listed in `tests/engine/test_synthetic_fixtures.py`.
That test builds a minimal read-only tree from exactly these files and checks that the report of each synthetic fixture is
byte-identical to the one computed in the full tree.

## Shares

`service/report.share-allowlist.json` lists the fields a shared report may serve; it is generated from the schema by
`tools/make_share_allowlist.py`. Everything in the schema is public except these private fields, which `gateway/share_filter.py` strips:

* top level: `rating_matrix`, `not_rated`, `warnings` (and `warnings_key`), `stale_reasons`;
* `skull_held.group`;
* `detail.sources`, `detail.unmodelled`, `detail.ledger`, `detail.build_warnings`, `detail.headline_confidence`
  (`detail` serves only `scenario` and `ehp`);
* `detection.exclusion_reason` and `detection.reasons` (free text that can quote the build title).

## Gateway request rules (status and message changes, engine loop 108)

* `POST /v1/report` checks `X-Pass` (401 `pass_required`, connection closed) before it reads the body and before it answers `100 Continue`: a caller without a
  valid pass can no longer make the gateway read up to 4 MB. The content type is still checked first (400).
* `OPTIONS` with a `Content-Length` or `Transfer-Encoding` body answers 400 `bad_request` and closes the connection (the body would otherwise be parsed as a
  second request on a keep-alive connection). A normal preflight has no body and still answers 204.
* `HEAD` is answered as `GET` (same status, headers and `Content-Length`) with no body, including for 404 and 405 envelopes.
* 413 `payload_too_large` names the cap of the route: "The upload is larger than 4 MB." on `POST /v1/report`, "The request body is larger than 64 KB." (fix: "Send a
  smaller JSON body.") on the JSON routes (`/v1/pass`, `/v1/share`, `/v1/compare`, `/v1/hit`).
* Ids, handles, share ids and route paths are matched in full: a trailing newline (`<id>\n`) is invalid (400 for a body id, 404 for a path) instead of being
  accepted as `<id>`. `POST /v1/share` validates the handle shape before it charges the `share` rate limit.
* `POST /v1/share` for a handle older than 24 h answers 410 `gone` even when the handle already has a share (it used to return 200 with the existing `share_id`).
  The share itself stays readable at `GET /v1/results/<share_id>`.

## Limits, reasons and the leveling lane (load test, 2026-12-23)

Measured with `tools/loadtest.py` on the Oracle VM (2026-12-23). All per-visitor windows are in memory only, keyed by the same visitor tag as before (`HMAC(daily salt, network prefix)`, no
address kept); the salt changes at 00:00 UTC, so a "day" window also ends then. A limit is read from `HEARTHGAUGE_LIMIT_<NAME>` (upper case).

| Limit | Default | Meaning |
|---|---|---|
| `queue_depth` | 32 (was 64) | queued jobs; the 33rd cache miss answers `503 busy`, reason `queue` |
| `inflight_reports_per_ip` | 2 (was 4) | report jobs of one visitor queued or running; the next answers `429 rate_limited`, reason `inflight`, `Retry-After: 2` |
| `report_per_hour` / `report_per_hour_degraded` | 20 / 5 | unchanged; charged to every request that is not a free leveling follow-up, cache hits included |
| `report_per_day` | 100 (new) | same charges, 24 h window |
| `leveling_per_hour` | 6 (new) | every request with `X-Options` `leveling` that needs computing, free follow-up included; a cache hit is not charged here (it still is to `report`) |
| `leveling_per_day` | 24 (new) | same, 24 h window |
| `daily_cpu_s` | 60000 | CPU of cache misses per UTC day, both lanes |
| `daily_cpu_leveling_s` | 30000 (new) | the leveling share of `daily_cpu_s`; the rest (30000) is the plain share (if only `daily_cpu_s` is set, half of it) |

A request is charged to all its buckets or to none: a refusal records nothing (a refused leveling request does not spend a report charge, and does not spend the
free follow-up mark of its analysis). When the service itself fails a free leveling follow-up, its leveling charges are taken back with the mark, once per analysis. The refusal names the bucket with the longest wait. `compare` jobs count in the plain share.

**Split CPU budget.** The gateway keeps two counters per UTC day (`cpu_ms` stays the total, `cpu_ms_leveling` is new). A cache miss of a report with the leveling option is
refused as `503 busy`, reason `daily_cap_leveling`, once the leveling counter reaches `daily_cpu_leveling_s`; every other miss is refused, reason `daily_cap`, once the plain
counter reaches `daily_cpu_s - daily_cpu_leveling_s`. Neither lane can use the other's share, so leveling can never use up the plain analyses. Cache hits are served in both cases.

**Leveling lane.** A report with the leveling option is queued in the spool lane `leveling` (file name `<ts>-<job>.lvl.job`, header field `lane`). A worker that is free takes the
oldest job of the queue, whatever its lane, except that it skips a leveling job when another live worker is running a leveling job and a plain job is waiting. So at most one worker
runs leveling while a plain job waits; when no plain job waits, both workers may run leveling; the oldest leveling job is taken as soon as the running one ends, so it is never starved
by a stream of plain jobs. Limit of the rule: it cannot interrupt a leveling job that is already running, so a plain job that arrives while both workers run leveling jobs waits for
the first of them to end (at most `worker_alarm_s`, 30 s). Two workers that claim a leveling job in the same instant re-check after the rename and the later one puts its job back
untouched. A release deploy restarts the gateway and the workers together; an old worker does not recognise `.lvl.job` files (they stay queued until a new worker runs).

**What the page must know.** Statuses, codes, reasons and the wait (`Retry-After` seconds; the same number is in `fix`). The page keeps the first result on screen when only the leveling
request is refused. The texts are in `web/src/i18n/en.json`, chosen by `web/src/errors.js`:

| Status | `code` | `reason` | When | Text on the page | Key |
|---|---|---|---|---|---|
| 429 | `rate_limited` | `hour` | `report_per_hour` | You have reached the hourly limit. Try again in {minutes} minutes. | `err.rate_limited` |
| 429 | `rate_limited` | `day` | `report_per_day` | You have used all your analyses for today. Try again tomorrow. | `err.rate_limited.day` |
| 429 | `rate_limited` | `leveling_hour` | `leveling_per_hour` | The level-by-level view is limited to a few builds an hour. It is back in {minutes} minutes. The other answers stand. | `err.rate_limited.leveling_hour` |
| 429 | `rate_limited` | `leveling_day` | `leveling_per_day` | The level-by-level view is limited to a few builds a day. It is back tomorrow. The other answers stand. | `err.rate_limited.leveling_day` |
| 429 | `rate_limited` | `inflight` | two analyses of yours still run | Your earlier analyses are still running. Wait a few seconds, then try again. | `err.rate_limited.inflight` |
| 429 | `rate_limited` | none | none today (kept for older replies) | `err.rate_limited` | none |
| 503 | `busy` | `queue` | queue full (32), flag `cache_only` | The service is busy right now. Please retry in a minute. | `err.busy` |
| 503 | `busy` | `daily_cap` | plain share of the day used up | We have reached today's analysis capacity. Please come back tomorrow. | `err.daily_cap` |
| 503 | `busy` | `daily_cap_leveling` | leveling share of the day used up | Today's capacity for the level-by-level view is used up. The rest of the analysis still works; try the view again tomorrow. | `err.daily_cap_leveling` |
| 504 / in a job | `job_timeout` | none | the calculation took more than 30 s (hard casters with leveling) (a level-by-level view that the service failed is given back once, so the retry is not charged) | This build took too long to analyse and was stopped. Try again; if it keeps failing, report it with the reference below. | `err.job_timeout` |

`reason` is a plain string on `error`; `fix` already holds a ready sentence with the wait in seconds. For `leveling_day`, `day` and `daily_cap*` the wait is hours: show it as
"tomorrow" when `Retry-After` is above 3600. `inflight` never needs a countdown. The `GET /v1/jobs/<job>` poll carries the same error object (status 200, `state: "error"`).
`gateway/api-errors.json` lists every code, `busy_reasons` and, new, `rate_limited_reasons`, each with its message and fix.

## The workbench: `POST /v1/bench`

The contract of the request and of the answers is `docs/bench.md`. This section says what the gateway adds.

**Request.** `Content-Type: application/octet-stream`, `Content-Length` required, header `X-Pass` (checked before the body is read, as for a report).
The body is one line of JSON (at most 64 KB), a line break, then the file (at most 4 MB). A `file` build needs the file; a `library`, `example` or `new`
build takes none. The file part passes the same checks as a report upload (`check_upload`). The worker then refuses (`422 input_rejected`), for a report
and for the workbench alike, a file with an item of more than 100 effects or 30 sockets, or a gear set of more than 600 effects (`service/bench/weight.py`).

| Field of the request line | Accepted |
|---|---|
| top level | `v` (the number 1), `view` (`state`, `rank`, `slots`, `fill`, `sets`, `fight`, `survival`, `export`, `ddobuild`, `character`), `build`, `gear`, `conditions`, `rank`, `fill`, `sets`, `engine`, `cursor`, `character`, `ask`; no other key, no key twice |
| `cursor` | views `rank`, `slots`, `fill` and `sets`: the `cursor` of an answer that stopped at its budget, or of a complete ranking that left candidates out, at most 40000 characters |
| `build` | `kind` (`file`, `library`, `example`, `new`), `id` (letters, digits, `_`, `-`, at most 64); a `new` build has no `id` and needs `character` |
| `character` | `null`, or the keys of `docs/editor.md`: at most 40 levels and classes, 60 feats, 100 unlocks, 400 entries over `enhancements`, `destinies` and `reaper` together, 40 skills of 20 numbers, 80 `stances`, 40 `skill_tomes`; `race`, `level` and `classes` are required |
| `build.pick` | `file` and `example` only: `life`, `build` (0 to 1000), `gear_set` (0 to 1000, or a name), each optional (`docs/bench.md`) |
| `fill` | required with view `fill`: `what` (at most `augment` and `filigree`), `goal` (at most 64 characters), `keep`, `only`, `skip` (at most 6000 names), `min_level` |
| `sets` | required with view `sets`: `goal` (`dps` or `ehp`), `only`, `skip` (at most 6000 names), `no_raid`, `min_level`, `locks` (at most 24 slots), each optional |
| `ask` | view `character` only: `feat` (`level`, `slot`), `fix` (true or false), `take` (`tree`, `id`, `pick`), `draft` (`race`, `classes`, `level`, `style`, `account`), `trees` (at most 64 names) |
| `engine` | optional text: a value of `build.engine.choices` of a state |
| `gear` | `null`, or `slots` (at most 24; each `null` or `item` with at most 24 `augments` of `name`, `level` 0 to 60, `socket`), `weapon_filigrees` and `artifact_filigrees` (at most 24 each, `name`, `rare`) |
| `conditions` | `null`, or any of `target`, `skull`, `fortification`, `targets`, `fight_s`, `helpless`, `toggles` (at most 60 names to true or false), `buffs` (at most 60 names), `debuffs` (at most 8 keys), `guild_level` (0 to 200), `foe` (`ac` 0 to 500, `prr` and `mrr` -100 to 1000, `vulnerability` 0 to 0.2, each a number or null), `bonus` (at most 20 of `{stat, type, amount}`, amount -10000 to 10000); the engine side checks the ranges and names again |
| `rank` | required with view `rank`: `slot`, `what` (`item`, `augment`, `filigree`), optionally `index`, `types` (at most 64), `min_level`, `no_raid`, `bare`, `limit` (1 to 50), `only`, `skip` |

Texts are at most 200 characters (64 for slot names, sockets, targets and types) and hold no control or formatting character. A refusal is
`400 bad_request` and names the field, never the text that was sent. Names are matched against the game data by the worker: an unknown name is
`400 bad_request` with a message that names it.

**Views.** `state`, `fight`, `survival`, `export` and `character` are short jobs of the fast lane, charged like a state (`character` has a count of its own). `rank`, `slots`, `fill`, `sets` and `ddobuild` are
long jobs of the slow lane; the first four share one hourly budget, downloads have their own. `rank`, `slots`, `fill` and `sets` need the ranking part of the engine side (`service/bench/rank.py` in the
release). A release without it answers `400 bad_request` ("Rankings of a slot are not available yet."): no job is queued and nothing is counted
against the visitor.

**Download.** View `ddobuild` (every build kind) answers `200` with the build file itself, `Content-Type: application/octet-stream` and
`Content-Disposition: attachment; filename="<build name>-workbench.DDOBuild"` (ASCII letters, digits and dashes). After a `202`, `GET /v1/jobs/<job>`
gives the same bytes and headers once the job is done, without a JSON envelope; an error is the usual JSON. The file is written in memory, sent once and
not stored (at most 4 finished files are held).

**Answer.** `200` with the document itself (`kind` `bench` or `bench-<view>`, schema `service/bench.schema.json` or `service/bench-<view>.schema.json`), not wrapped and without an id, when it is ready within `wait_s`;
otherwise `202 {job, state, position, poll_after_ms}` as for a report, and `GET /v1/jobs/<job>` gives the document with `state: "done"` added.
The slow views wait in a line of their own: first `rank`, `fill`, `sets` and `ddobuild`, in order of arrival, then `slots`, which the page asks for by itself; a `slots` that has waited 90 seconds takes its place by age.
Their `position` counts the slow views ahead (that of `slots` can grow), and with somebody ahead the `202` comes at once.
`DELETE /v1/jobs/<job>` (workbench jobs only) answers `204` and takes the job out of the line when it has not started; a running one goes its way. A job that never started is given back to its hourly count, `bench_per_hour` times an hour at most.
Nothing is cached, stored or shareable. A result leaves the gateway's memory when it is sent in the first answer, 10 seconds after a poll fetched
it, or after 60 seconds if nobody does (at most 32 are held); a later poll answers `404 not_found`, and the page sends the request again.

**Limits** (`HEARTHGAUGE_LIMIT_<NAME>`, per visitor unless said otherwise):

| Limit | Default | Over it |
|---|---|---|
| `bench_per_hour`, `bench_per_day` | 600, 2000 | states: `429 rate_limited`, reason `hour` or `day`, with `Retry-After` |
| `rank_per_hour` | 90 | ranks and slot scans together: `429 rate_limited`, reason `hour` |
| `character_per_hour` | 3000 | view `character` (rules only) |
| `download_per_hour` | 60 | downloads of a build file |
| `bench_inflight_per_ip` | 1 | state jobs, and apart from them rank jobs, queued or running. There is no queue: the request waits up to 1 second for the earlier one, then `429 rate_limited`, reason `inflight`, `Retry-After: 1`. A visitor has at most one request waiting per kind of job |
| `bench_bodies_total` | 4 | workbench bodies being read and checked at once, everybody together: `503 busy`, reason `queue`. `report_bodies_per_caller` (2) caps one visitor: `429 rate_limited`, reason `inflight` |
| `bench_waiting` | 8 | requests waiting for the visitor's earlier one, everybody together: the next answers `429 rate_limited`, reason `inflight`, without waiting |
| `rank_waiting`, `scan_waiting` | 24, 16 | `rank`, `fill`, `sets` and `ddobuild`, and apart from them `slots`, in line or running on the server, everybody together: `503 busy`, reason `queue`. They do not count in `queue_depth` |
| `bench_cpu_s_per_hour`, `bench_cpu_s_per_day` | 600, 3000 | CPU seconds the visitor's workbench jobs used, counted when they finish (0 = no cap): `429 rate_limited`, reason `hour` or `day`, with `Retry-After`. Memory only |
| `daily_cpu_bench_s` | 30000 | CPU seconds of the workbench per UTC day, on top of `daily_cpu_s`: `503 busy`, reason `daily_cap`. Neither share can use the other. If only `daily_cpu_s` is set, this one is half of it |

A refused request is not charged. The bodies of this route have slots of their own, so they never make a report upload wait; a slot is given back
once the request is read and checked. The limit on refused uploads applies to this route too. The flag `cache_only` refuses it (`503 busy`, reason `queue`), since nothing of it is cached.

**Order of the jobs.** A state goes ahead of every job that has waited less than 5 seconds. While one worker runs a workbench job, the other takes no second one as long as a report, a comparison or a health check waits. A rank, a slot scan or a download is a long job, like a level-by-level report:
one rank runs at a time on the server, and a worker does not start one while the other worker runs a long job, so one worker stays free for
short ones. A rank or a slot scan stops itself on a CPU budget and may answer `partial: true` with a `cursor` to go on from (each continuation is a request of its own, charged as one); its wall limits are twice those of a report (60 seconds in
the worker, 80 at the gateway), after which the job ends with `job_timeout`. A rank that has waited 5 seconds goes before younger level-by-level reports: the free worker does not start them meanwhile.

**Compression.** The gateway does not compress. Cloudflare already sends these JSON answers to the browser with `br` or `gzip` (seen on
2026-12-24 on `api.hearthgauge.app`, including `Cache-Control: no-store` answers); compressing in the gateway would only shorten the tunnel, which
is not the constraint, and would cost CPU in a unit limited to half a core.

## Short links

A short address for a long `#w=` link of the workbench (`/bench?l=<id>`, `docs/builds-and-buffs.md` F). The long link stays the first choice; a short one is stored only when asked.

| Route | Request | Answer |
|---|---|---|
| `POST /v1/links` | header `X-Pass`; body `{"v": 1, "w": "<the packed string of web/src/desk/link.js>"}` | `201 {"id": "<10 characters a-z, 2-7>", "delete_token": "<26>"}` |
| `GET /v1/links/<id>` | | `200 {"w": "..."}`, `Cache-Control: public, max-age=300` |
| `DELETE /v1/links/<id>` | header `X-Delete-Token` | `204` |

**What is accepted.** `w` is at most 24576 characters of base64url, unpacks (raw deflate) to at most 262144 bytes of UTF-8, and holds one JSON object with the key `d` (an object) and, optionally, `ch` and `b` (objects) and `s` (text or null); no other key. Anything else is `400 bad_request`. The unpacked content is not kept, read further or logged; the string is stored as received.

**Refusals.** `401 pass_required`; `429 rate_limited` with reason `hour` (`links_per_hour`, 10) or `day` (`links_per_day`, 30): every well-formed request counts, also one whose string is then refused; `503 busy` when `links_rows` (20000) links are stored (`Retry-After: 3600`) or while the flag file `links_closed` is there (`Retry-After: 600`); `503 read_only`, `unmaintained` and `stopped` as for the other POST routes. Reading has no limit of its own (nor has a shared report): `404 not_found` for an unknown or deleted id, `410 gone` after removal for age, `403 forbidden` for a wrong delete code.

**Lifetime and storage.** As a shared report: removed by the daily purge 90 days after it was last opened (the date is written at most once a day), then `410` for 30 days; a delete or a takedown (`purge.py --link ID`) answers `404`. A table `links` of the store (in the backups). Store schema version 2 adds it at start, with no manual step; an older release opens the same file, ignores the table and neither serves nor purges it until the newer one is back.

## Player answers

Experienced players answer short questions on the site; the answers set engine constants after the owner approves them. Two routes, both in the style of the share routes
(`X-Pass`, the error catalogue, `X-Request-Id`, CORS, the 503 modes). No route ever returns an answer, a count or a nickname.

### `POST /v1/answers`

JSON, `Content-Length` required, at most **4096 bytes** (one byte more answers 413 `payload_too_large`, nothing read). Header `X-Pass` as for `/v1/compare`.
Success: `201 {"id": "a_...", "delete_code": "..."}`. Every failure stores nothing.

An answer:

    {"kind":"answer","question":"bow-shots-30s","version":1,"value":42,"how":"timed","context":{"bab":25},"note":"at most 280 characters","nick":"Bob_1"}

A report:

    {"kind":"report","figure":"damage","expected":"at most 60 characters","how":"tooltip","stat":"only for the figure sheet, at most 40",
     "build":{"engine":"melee-thf","role":"melee","level":34,"engine_version":"0123456789abcdef"},"note":"...","nick":"..."}

Rules, every one refused with 400 `bad_request` (fixed message, the input is never echoed):

| Field | Rule |
|---|---|
| body | UTF-8 JSON object; unknown field, duplicate key, `NaN`, `Infinity`, a number that overflows to infinity: refused. Prototype-like keys (`__proto__`, `constructor`) are unknown fields |
| `kind` | `answer` or `report` |
| `question`, `version` | the question exists in the release's `web/config/questions.json` and `version` equals its current version; an old (or newer) version is refused with "This question has changed since the page was loaded." and the fix "Reload the page and answer again." |
| `value` | number question: a JSON number (not a string, not a boolean), finite, between the question's `min` and `max` inclusive and on its `step` counted from `min` (when the file has one); `-0` and `42.0` are stored as `0` and `42`. Choice question: one of the option ids. A blank `note` is not stored; a blank `expected` is refused |
| `context` | optional object; only the ids the question lists, each a number within its own range |
| `how` | `timed`, `log`, `tooltip`, `sheet` or `memory` |
| `figure` | `damage`, `rules`, `leveling`, `reaper` or `sheet`; `stat` only with `sheet`; `expected` 1 to 60 characters |
| `build` | optional; `engine`, `role` (lower case words), `level` (whole number 1 to 40), `engine_version` (16 hex); nothing else |
| `note` | optional, at most 280 characters, plain text: control, format (direction and zero-width), surrogate, private-use and line-separator characters are refused; SQL and HTML are stored as text and never rendered |
| `nick` | optional, 2 to 24 of `A-Z a-z 0-9` space `_ . -`, at least one letter or digit |

Other answers: 401 `pass_required`; 429 `rate_limited` (per visitor and hour, every attempt counts; also when one visitor tag has sent `answers_per_network_day` submissions today: a deletion does not give one back); 503 `busy` when today's total for the whole service, today's share of reports, the live row cap or the size cap is reached;
503 `answers_closed` (new code, `Retry-After: 600`) when the route is closed; 503 `read_only`, `unmaintained`, `stopped` as for the other POST routes; 500 `internal_error` on a fault of `answers.db`.

One live answer per question and per visitor: a new answer from the same connection replaces the previous one (that row is kept, marked replaced, its note and nickname dropped, erased after 14 days) and gets a new delete code; the 201 body says `"replaced": true`, so the page can tell the player that an older answer was replaced. Reports are never replaced.
The visitor tag is the whole IPv4 address or the first 64 bits of an IPv6 address, hashed with a key. People who share an address (NAT, a campus, a VPN exit) are one visitor. Only live rows count against the row cap.
The visitor is a keyed hash of the network prefix (a secret of its own, `answers_key`); the address is never stored or logged, and the tag is erased from the row after 90 days.
Only the day of receipt is kept, plus the game data version of the release.

### `DELETE /v1/answers/<id>`

Header `X-Delete-Token` with the delete code. 204 done (the answer is erased; the older answers it replaced stay as anonymous replaced rows, with no tag, note, nickname or working code, until the daily purge erases them after 14 days. They are not erased with it, because someone behind the same address may have replaced another person's answer); 403 `forbidden` for a wrong or missing code (the code is compared as
SHA-256 digests with `hmac.compare_digest`, so the time does not depend on the length or on how much of it is right); 404 for an unknown id. Deletion still works while the route is closed.

### Closing and meta

`GET /v1/meta` has `"answers": "open"` or `"closed"`. It also says `closed` while today's total (`answers_per_day`) is used up, until 00:00 UTC (a post then gets 503 `busy`). Reports may use at most `answers_reports_per_day` of that total, so reports alone cannot close the answers. The route is closed (503 `answers_closed`, nothing read, nothing broken) when the flag file `answers_closed` exists, when the `answers_key` credential is
missing, when `web/config/questions.json` is missing or is not a schema 1 question file (the file is re-checked every two seconds), or for 30 seconds after
`answers.db` failed (a fault is logged as `answers_db_error`, the connection is dropped, and the meta value tells the page the route is closed). A question entry that is malformed is skipped, the others stay open.

### Operations

* Configuration: `HEARTHGAUGE_ANSWERS_DB` (default `/var/lib/hearthgauge/answers.db`), credential `answers_key`, limits `answers_per_hour` (30), `answers_per_hour_degraded` (6), `answers_per_day` (5000, of which reports may use `answers_reports_per_day`, 1000), `answers_per_network_day` (200 submissions of one visitor tag a day),
  `answers_delete_per_hour` (30), `max_body_answers` (4096), `answers_rows` (100000), `answers_db_bytes` (268435456), each as `HEARTHGAUGE_LIMIT_<NAME>`.
* Store: its own SQLite file (`gateway/answers_schema.sql`), WAL, `secure_delete`, `max_page_count` set from the size cap. A fault in it never reaches the shares store.
* Logs: the request line has the route template, the status and sizes, never an address, an id of an answer or any answer text. A database fault logs `answers_db_error` with the exception class.
* Admin metrics: `answers` has `state`, `db_ok`, `rows` and the daily counters (`stored`, `answer_stored`, `report_stored`, `replaced`, `erased`), numbers only.
* Network: the visitor tag, the pass binding and every rate limit trust `CF-Connecting-IP`. Nothing checks that the request came from `cloudflared`; the only protection is the loopback bind. Port 8080 must stay loopback only, with no other reverse proxy in front. A missing or unusable header puts every caller in one shared `unknown` bucket. `X-Forwarded-For`, `True-Client-IP`, `X-Real-IP` and `Forwarded` are ignored.
* Slow clients: the request line and the headers must arrive within 10 seconds of the first byte (`Handler.HEADER_DEADLINE`), so a client that sends one byte every few seconds cannot hold a connection slot. An upload keeps its own 20 second deadline; a small body has `small_body_s` (3) seconds in all.
* Backup: `gateway/backup.py` also writes `answers-YYYYMMDD.db` with the tags and delete code hashes blanked. Purge: the daily `purge.py` erases tags older than 90 days;
  `purge.py --answer ID` and `purge.py --nick NAME` erase by id and by nickname. The daily purge also erases replaced rows older than 14 days and the per-visitor day counters of earlier days.
* Export for the review tool, an owner command over SSH (there is no HTTP route):

      python3 -I gateway/answers_export.py --since 2026-12-01

  One JSON line per live or replaced answer or report from that day on: `id`, `day`, `kind`, `question`, `version`, `value`, `how`, `context`, `figure`, `stat`, `expected`, `build`, `note`, `nick`,
  `tag` (the hash, `null` after 90 days), `data_version` and `state`. The file is opened read only. Exit codes: 0 done, 2 bad arguments, 78 file missing, 1 read fault.

## Public mode hardening (release batch 5)

Every number is a limit read from `HEARTHGAUGE_LIMIT_<NAME>`; `0` turns a cap off (for `small_body_s`, `0` means the 20 second deadline). No refusal below needs a new error code or text: the existing `429 rate_limited` and `503 busy` answers are used, and the connection is closed because no body was read.

| Limit | Default | Meaning |
|---|---|---|
| `small_body_s` | 3 | total seconds for a small body (`/v1/pass`, `/v1/share`, `/v1/compare`, `/v1/hit`, `/v1/answers`); a slower client gets `400 bad_request` and the connection is closed. An upload keeps its 20 seconds |
| `concurrent_per_caller` | 12 | requests of one visitor tag in flight at once, counted from the parsed headers to the sent answer; the 13th answers `429 rate_limited` without a reason, `Retry-After: 1`. A page load (a few parallel `GET`s and one `POST`) stays far below it. A request without `CF-Connecting-IP` (local tests, the health probe) is not counted |
| `report_bodies_total` | 4 | report uploads being read and checked at once, in all; the next answers `503 busy`, reason `queue`. Taken after the pass check and before the body is read; given back when the upload is handed to the spool, answered from the cache or refused |
| `report_bodies_per_caller` | 2 | the same for one visitor tag (only with `CF-Connecting-IP`); the next answers `429 rate_limited`, reason `inflight`, `Retry-After: 2` |
| `refused_uploads_per_hour` | 60 | uploads of one visitor tag that `check_upload` refused (empty, too big, not UTF-8, DTD or entity, not XML, a link) in an hour. A refused upload used to cost nothing; now the 61st upload of that hour answers `429 rate_limited` without a reason, `Retry-After: 60`, before its body is read. A player who picks a few wrong files is not near it |

**Memory.** `service/importer.py` `check_bytes` searches the bytes with one case-insensitive pattern and validates UTF-8 64 KB at a time, so a 4 MB upload no longer makes a decoded and a lower-cased copy. Nothing is accepted that was refused before: `<!DOCTYPE`, `<!ENTITY`, `<!ELEMENT`, `<!ATTLIST` and `<?xml-stylesheet` in any case, a NUL byte, a UTF-16 byte order mark and invalid UTF-8.

**Turnstile.** With allowed origins set, a successful siteverify answer must carry a `hostname` equal to the host of one allowed origin (port ignored, case ignored); another host, or no `hostname`, is a failed check (`401 pass_required`). Cloudflare's documented test secrets (`1x00...AA`, `2x00...AA`, `3x00...AA`) answer with a dummy or no hostname, so the check is skipped for them and only for them. No `idempotency_key` is sent: the gateway never retries a token. An unreachable or broken siteverify still gives a degraded pass (deliberate fail-open, smaller quota). It is now visible: `GET /metrics.json` has `requests_15m.pass_degraded` and `requests_1h.pass_degraded` (and `pass_issued`), next to the daily counter `pass_degraded`. Alert: `infra/monitor/check_uptime.py --metrics-url http://127.0.0.1:8081/metrics.json --max-degraded 5`, run on the server by a timer with its own `--state`, alerts when 5 or more degraded passes were given in 15 minutes.

**Configuration.** In public mode `HEARTHGAUGE_ALLOWED_ORIGIN` must hold at least one `https://` origin and `HEARTHGAUGE_TURNSTILE` must be `on`; the gateway refuses to start otherwise, with a `Fix:` line.

## Gateway operations

These are operator facts, not public API. None of them is a public route.

**Wall limit.** `HEARTHGAUGE_LIMIT_JOB_WALL_S` bounds how long a running job may take before the gateway answers `504 job_timeout`; `0` disables the gateway limit (the worker alarm still applies).

**Modes and flags.** Highest first:

| Switch | Effect | Error code |
|---|---|---|
| flag file `kill` | every route except `GET /healthz` answers 503 | `stopped` |
| flag file `answers_closed` | `POST /v1/answers` alone answers 503 (`DELETE /v1/answers/<id>` still works) | `answers_closed` |
| `HEARTHGAUGE_MODE=archived` or `readonly` | `POST /v1/report`, `/v1/compare`, `/v1/share`, `/v1/pass`, `/v1/answers`, `/v1/bench`, `/v1/links` answer 503 | `unmaintained` |
| flag file `links_closed` | `POST /v1/links` alone answers 503 (links already made still open and can be deleted) | `busy` |
| flag file `read_only` | the same seven POST routes answer 503 with `Retry-After: 600`; shared links, `/v1/meta` and `/healthz` still work | `read_only` |
| flag file `cache_only` | cache hits are served, misses answer 503 | `busy`, reason `queue` |
| `HEARTHGAUGE_MODE=paused` | only the banner value `paused` in `mode` | none |

Flag files are empty files in `HEARTHGAUGE_FLAGS_DIR` (default `/etc/hearthgauge/flags`); presence means on (`read_only`, `cache_only`, `kill`, `answers_closed`, `links_closed`). The gateway looks at the directory at most once
per second. `GET /v1/meta` and `GET /healthz` report the effective `mode`: `normal`, `cache_only`, `read_only`, `stopped`, `paused`, `readonly` or
`archived`. `POST /v1/hit` is not one of the four guarded routes; `kill` stops it.

**Flag tool.** `python3 -I gateway/flags.py status | set NAME | clear NAME | clear-all` creates and removes the files and prints one JSON line
(`{"flags": [...], "mode": "..."}`). Exit 2 for a bad command, 73 when the directory is not writable.

**Admin metrics.** `GET http://127.0.0.1:8081/metrics.json` (`HEARTHGAUGE_ADMIN_PORT`, `off` disables it). Loopback only, read only, its own route table, never
reachable through the public listener. It holds gauges (queue depth, live workers, CPU breaker), request tallies for 15 minutes and 1 hour (requests, 5xx,
`busy`, `job_timeout`, ...) and the daily counters of the last 7 days. It holds no address, no path, no build hash and no name.

**Visitor beacon.** `POST /v1/hit` answers 204 and never anything else on success. A visitor is counted once per UTC day under
`HMAC(daily random salt, network prefix | User-Agent)`. The key lives in memory only (16 bytes of it, at most 200,000 per day, then `visitors_capped`),
and the set and the salt are dropped at 00:00 UTC. The database receives only the daily number: `visitors` in public mode, `visitors_staging` otherwise.
`DNT: 1` and `Sec-GPC: 1` are not counted. The call has its own hourly bucket (same limit as `POST /v1/pass`), so it never spends the pass budget; over the limit it answers 429.
The pages send it when a visitor arrives (`web/src/visit.js`, from `bootChrome`): an empty body, no identifier, nothing stored in the browser, not again while the visitor moves
between pages of the same tab, never from an automated browser.

**Takedown tool (quick removal).**

    python3 -I gateway/purge.py --share ID [--share ID ...] [--with-source] [--handle ID ...] [--link ID ...] [--pause read_only|kill]

`--share` deletes the share at once (404 afterwards, no tombstone). `--with-source` also deletes the report cache row of the build behind the share, every
handle on that row, and the comparison cache. `--pause` sets a flag first, so nothing new is computed while the purge runs; alone it only pauses.
Output on stdout is one JSON line of counts. One audit line goes to stderr: time, action, a short hash of each id and counts; no address, no name, no free
text. The report cache row is found through the share's live handles, which last 24 hours: for an older share the tool prints a `source_unknown` count and a warning, and the row expires by itself within 7 days. A share can stay in the edge cache for up to 300 seconds, and backup copies expire with the backup retention. Without arguments the tool runs the
daily purge. Exit codes: 0 done, 1 an id was not found, 2 bad arguments, 73 flag directory not writable, 78 store or release missing.

## Bug fixes, engine loop 85

No engine, digest, ranking or report-golden output moves: gateway and docs only.

* `GET /v1/jobs/<job>` of an error job with code `busy` or `release_changed` now fills `{n}` with the queue retry delay, as the inline
  reply does. Before: `fix` was the raw `"Try again in {n} seconds."`; after: `"Try again in 7 seconds."` (stub job, `retry_after()` = 7).
  Test: `tests/api/test_server.py` `PollErrorRetryAfter`.
* `CpuBreaker.used_ms()` rolls the UTC day like `add` and `tripped` (optional `now`). Before: 1500.0 ms read on the next day until
  `add` or `tripped` ran; after: 0.0. Only the `/metrics.json` gauge was affected. Test: `tests/api/test_limits.py`.
* This file: schema 1.4 and the full list of private share fields (see Shares).

## Bug fixes, engine loop 118 (worker)

`Worker.handle`: the SIGALRM `JobTimeout` (a `BaseException`) escaped `handle()` when the alarm fired inside an `except` body
(`exc.public()`, `log(...)`), killing the worker with no result written. Now the timer is disarmed in an inner `finally` before any
handler runs, and the whole block sits under the outer `except JobTimeout`. Probe (`job_timeout=0.3`, `public()` sleeping 0.6 s):
before, `JobTimeout` escaped `handle()`; after, `handle()` returns the engine's own `bad_request` result.
