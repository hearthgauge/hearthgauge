# The workbench: contract between engine, server and page

Owner decision, 2026-12-24: a ranking and a few figures are not enough. The site becomes a companion for people who build characters: change the gear
slot by slot and see the estimated DPS and every other figure move, read where each number comes from, search all the game data, see what the model
assumes and what it leaves out. This replaces, for the workbench, two rules of `web/PRODUCT.md`: the damage figure may be shown as an **estimated
DPS**, and what the model does not count may be listed.

## Words

- The figure is called **Estimated DPS**. It is the as-played figure of the model (`damage.evaluate(..., build=)` under `P_played`), shown to three
  significant digits, with its range and its evidence word. It is for comparing versions of a build under the same assumptions. The page says once,
  in plain words, that it is not a combat log.
- A change is shown as the difference between two states computed under the same conditions, in points and in percent.
- Never "best", "optimal", "perfect", a rank number, or a claim of accuracy.
- Evidence words stay: exact, modelled, estimate, rough (letters E, M, C, D in the data).

## Request

`POST /v1/bench`, body `<one JSON line>\n<file bytes>`. The file part is empty when the build is a library build or an example.
The build file is never stored: the browser sends it with each request.

`cursor` is for views "rank" and "slots": the `cursor` of an answer that stopped at its budget, sent with the same request, goes on from there.

```json
{"v": 1, "view": "state" | "rank",
 "build": {"kind": "file" | "library" | "example", "id": "1a4666eb"},
 "gear": null | Gear,
 "conditions": Conditions,
 "rank": {"slot": "Goggles", "what": "item" | "augment" | "filigree", "index": 0, "types": ["Great Axe"], "min_level": 29, "no_raid": false, "limit": 25, "only": null, "skip": null, "bare": false},
 "cursor": null}
```

`gear` null means the gear of the build. Otherwise it is the whole gear, in the shape the answer uses, so undo, named versions and links are plain data on
the page. Names are matched exactly against the game data (and the items embedded in the file); an unknown name is an error that names it.

```json
Gear = {"slots": {"Goggles": {"item": "Legendary ...", "augments": [{"name": "...", "level": null, "socket": "Blue"} | null]}, "...": {}},
        "weapon_filigrees": [{"name": "...", "rare": false}], "artifact_filigrees": []}
Conditions = {"target": "dummy" | "trash" | "boss" | ..., "skull": 0, "fortification": null, "targets": 1, "fight_s": 60, "helpless": null, "toggles": {"Rage": true}}
```

## Answer, view "state"

```json
{"kind": "bench", "schema": 1, "engine_version": "...", "data": {"game_update": "82.2", "refreshed_on": "..."},
 "build": {"name": "", "race": "", "level": 30, "classes": [{"name": "", "levels": 20}], "engine": {"value": "melee-thf", "name": "", "choices": []}},
 "conditions": {"value": Conditions, "targets": [{"key": "", "label": "", "note": ""}], "toggles": [{"name": "", "group": "", "on": true, "auto": true, "default": true, "gain": 0.12}]},
 "gear": {"value": Gear,
   "slots": [{"slot": "Goggles", "item": "", "min_level": 29, "known": true, "sockets": [{"type": "Blue", "augment": "", "fits": true}],
              "lines": [{"text": "Insightful Wisdom +7", "state": "counted" | "beaten" | "inactive" | "not_counted", "by": "", "stat": ""}],
              "sets": ["..."], "source": {"where": "", "pack": "", "raid": false}, "minor_artifact": false, "weapon": null}],
   "sets": [{"name": "", "pieces": 3, "tiers": [{"count": 3, "active": true, "text": ""}]}],
   "filigree_limits": {"weapon": 10, "artifact": 5}},
 "figures": [{"key": "dps", "group": "damage", "label": "Estimated DPS", "value": 0, "lo": 0, "hi": 0, "unit": "", "digits": 0, "evidence": "D", "good": "up"}],
 "damage": {"total": {"value": 0, "lo": 0, "hi": 0, "evidence": "D"},
   "groups": [{"key": "auto", "label": "Weapon hits", "value": 0}],
   "rows": [{"id": "", "name": "", "kind": "weapon|doublestrike|sneak|imbue|proc|ability|spell|buff|displaced", "value": 0, "share": 0, "per_min": null, "per_use": null,
             "crit_chance": null, "crit_mult": null, "cooldown_s": null, "element": "", "evidence": "D", "note": "", "factors": [{"label": "", "value": 0, "text": "", "evidence": ""}]}],
   "chain": [{"label": "Weapon damage before power", "value": 0, "text": "(1d12+4) x 5.25 + 140", "evidence": "E", "stats": ["weapon_dice", "damage_bonus"]}],
   "drivers": [{"label": "Attack rate", "lo": 0, "hi": 0, "note": ""}],
   "not_counted": [{"name": "", "where": "", "reason": ""}]},
 "stats": {"melee_power": {"label": "Melee Power", "group": "offence", "value": 142, "unit": "", "evidence": "E", "steps": [{"label": "", "value": 0}],
           "rows": [{"source": "", "kind": "feat|enhancement|item|augment|filigree|set|buff|other", "slot": "", "type": "Insightful", "amount": 5, "stacks": 1, "points": 5,
                     "state": "counted" | "beaten" | "inactive", "by": "", "why": ""}]}},
 "defence": {"skull": 6, "rows": [{"key": "phys", "label": "Physical", "ehp": 0, "lo": 0, "hi": 0, "evidence": "C", "parts": []}]},
 "rules": {"ok": true, "errors": [{"text": "", "slot": ""}], "notes": [{"text": "", "slot": ""}], "budgets": [{"label": "Destiny points", "used": 82, "limit": 72}]},
 "assumptions": [{"key": "", "label": "", "value": "", "evidence": "D", "range": "", "note": "", "group": ""}],
 "warnings": []}
```

`toggles.default` is what is on when the request switches nothing; `gain` is the share of the figure the stance adds when on (also given
for one the request switched off). `rules.notes` are findings the checker does not hold to be errors, in a player's words; `rules.budgets`
is present only for a point total the checker found exceeded. More filigrees than there is room for is a note (the checker holds it to be a warning, and the pages of the library show errors only).

Rules the document must hold (tested):
1. `sum(damage.rows.value)` equals `damage.total.value` (rows of kind `displaced` are negative) to 0.1 %.
2. Doublestrike has its own row, computed from the priced terms (`auto * ds / (1 + ds)`), not from an untoggled baseline.
3. For every stat with rows, the counted points plus the named steps give the value.
4. The state of the unchanged gear gives the same Estimated DPS as `service.report` (`dps_played`: value, lo and hi) under the default conditions.
   The range is the report's: the damage model's readings, Archer's Focus at no stack and a target left helpless part of the time (both also listed
   in `damage.drivers`; the helpless reading is left out when the request sets `conditions.helpless`).
5. Sending back the received `gear.value` gives the same document.
6. No engine figure changes: the engine may only gain an optional trace argument that fills a dict.
7. A changed gear counts only the filigrees something worn can hold (a sentient weapon in the main hand, a minor artifact, the limits of each and of
   both). The others stay in `gear.value`, their lines in `gear.filigrees` are `inactive`, and `warnings` says so. The unchanged gear is the file as it is.
   A downloaded `.DDOBuild` of a changed gear does not hold the others (except as rule 8 says), so reading it again gives the same figures.
8. An emptied main hand: a downloaded file keeps the weapon filigrees (the format holds them on the gear set, not on the weapon), and the
   export lists what the file cannot hold in `file_differs` (see "Download").
9. A ring worn alone stays in the slot the request names (`Ring1` or `Ring2`). With the main hand emptied, the engine reads an off-hand weapon
   in the main hand: `gear.value` shows it there and `warnings` says so.

Of two equal highest-only bonuses, the one said to be counted is the one of the first slot (`gearview.SLOTS` order), never the one the gear
happened to be put together last with, so a downloaded file opened again credits the same lines. Only the credit moves; no figure does.

## Reasons, switches and stored sets

- An effect or ability that has its own damage row is not listed as left out. Why an on-hit effect is left out is read in one place
  (`damageview.proc_reason`) for every view. An imbue stance whose switch changes no figure (the model counts the best imbue owned) is not offered;
  with a control imbue the stances choose between the two readings and stay.
- A weapon put on that no weapon feat of the build covers (Weapon Focus, Improved Critical ... for one damage type) is said in `warnings`
  (`weapon_feats_do_not_apply`).
- A stored gear set was searched on another character. Its `flags` say nothing about the visitor's build: the figures of a set for this build are
  those of view "state" with `gear` = the set's `gear`.
- A library entry that is a document with no build file (`data/bench-builds/documents.txt`) answers `bad_request` with the address of its page.
- On this route the error `message` and `fix` are whole sentences.

## Sentences and codes

Every sentence the server writes has a `code` beside it, and a page decides on the code, never on the words: `warnings` with `warning_codes` and `notes`
with `note_codes` (lists of the same length); `note` with `note_code` (one sentence) or `note_codes` (several joined); `control_note_code`,
`healing_note_code`, `guards_note_code`; `code` on the entries of `rules.errors`, `rules.notes`, `damage.not_counted`, the fight's `unpriced` and
`file_differs`. A code never changes its meaning; a new sentence gets a new code. The words are "counted", "not counted" and "the model has no figure
for"; the site never says that anything is priced.

## Augments when an item is swapped

One rule, for every candidate of a ranking: **the augments of the item worn now move into the sockets of the new one that take their colour** (the
same socket colour first, else any socket that takes the augment; an augment that adds a socket is placed before those that need it). What finds no
socket is left out and listed in the row's `dropped`; the row's `augments` is what the new item holds, so putting the row on gives the row's figure.
`rank.bare: true` tries every item with no augment at all (`augments` and `dropped` empty, code `tried_bare`); the present figure keeps its augments.
A page that puts on a stored gear set applies the same rule only to the slots for which the set names no augment itself; a set that names augments is
worn as written.

## Answer, view "rank"

```json
{"kind": "bench-rank", "schema": 1, "slot": "Goggles", "what": "item", "base": {"dps": 0, "ehp": 0},
 "candidates": 182, "screened": 182, "priced": 25, "computed": 25, "of": 25, "partial": false, "cursor": null,
 "rows": [{"name": "", "min_level": 29, "dps": 0, "dps_pct": 0.0, "ehp_pct": 0.0, "sets_gained": [], "sets_lost": [], "rules_ok": true,
           "note": "", "note_codes": [], "augments": [], "dropped": [], "source": {}}],
 "notes": [], "note_codes": []}
```

Every candidate of the slot is screened with the fast sheet-only figure, the first ones are computed like the Estimated DPS. An item is tried with the
augments that still fit (see above). Differences under 0.3 % are said to be "about the same". Past the first 8 rows, a candidate the screening does not
put above the present gear is not computed (`partial` stays false).

**Stopping and going on.** One answer costs at most about 17 s of CPU. When that stops the work, `partial` is true, `cursor` is set, and `computed` of
`of` says how many rows are done (`of` is the most there can be until the screening is complete; `screened` of `candidates` says how far that is). The
same request with that `cursor` returns **only the new rows**, sorted: the page adds them to those it has and sorts. Every answer goes at least one step
further. A complete answer (`partial` false) may still hold a `cursor`: the quick check or `limit` left rows out, and `computed` of `of` says how many of
the screened candidates are done. The same request with that `cursor` computes the rest (the page offers it, it never asks by itself). The server keeps the
last 2,000 figures it worked out per build, gear and conditions, so asking again for the same ones (a ranking or the slot figures of an unchanged gear)
costs next to nothing. The walk ends with every row an unbounded computation gives, with the same figures; it can hold a few more, taken before every candidate was
screened. The cursor holds all the state (screen figures and rows done), so the server keeps nothing and nothing is worked out twice; one sent with
another build, gear, condition or filter, or after the site's data changed, is `400 bad_request`: run the ranking again. A continuation counts as a rank
in the limits.

Gear that takes more than 6 s of CPU to compute once is refused (`422 unsupported_engine`) by a rank and by a scan of the slots. `only` and `skip` are
lists of names kept or left out before screening (what the player owns, the filters of the page).

## Static data

`web/data/` holds what the page searches without the server, written by `tools/bench_catalogue.py` from the same loader as the engine:
`items-<group>.json` per slot group, `augments.json`, `choices.json` (what a socket of an item offers by itself), `filigrees.json`, `sets.json`, `meta.json` (`ddobuilder_sha`, counts). Every row has readable effect lines.

## Limits

A state costs 0.1 to 1.5 s of CPU, one answer of a rank or of a scan of the slots 2 to 20 s; a whole ranking of a large caster takes two to five
answers. States (and fight, survival, export): 600 an hour and 2000 a day per visitor, one
at a time (the page drops superseded requests). Ranks, scans of the slots and downloads of a build file: one budget of 90 an hour, one at a time per visitor
and one on the server. The CPU of the workbench counts in a daily share of its own, so that a session cannot starve first analyses.

## Answer, view "slots"

What each worn slot and each filigree list brings: the state is priced again without it (an item with its augments and set piece), under the same
conditions and with the fighting style of the present gear.

```json
{"kind": "bench-slots", "schema": 1, "engine_version": "...", "base": {"dps": 0, "ehp": 0}, "partial": false, "computed": 14, "of": 14, "cursor": null,
 "rows": [{"slot": "Goggles", "dps": -120.0, "dps_pct": -5.8, "ehp_pct": -0.3, "lost": [{"label": "Wisdom", "value": -11}], "sets_lost": ["..."], "note": ""}],
 "filigrees": {"weapon": {"dps": 0, "dps_pct": 0, "ehp_pct": 0, "lost": [], "sets_lost": []}, "artifact": null},
 "not_emptied": [{"slot": "Weapon1", "deals": 1400, "note": "...", "note_code": "two_handed_kept"}], "notes": [], "note_codes": []}
```

`dps`, `dps_pct` and `ehp_pct` are the change when the thing is taken off. `lost` names at most 6 sheet figures that go down. It costs one state per slot, so
it runs in the slow lane with the ranks. Filigree lists, weapons, armor and quiver are computed first. An empty slot has no row. A two-handed weapon of a build whose figure comes from it is not emptied: no row, and
`not_emptied` says what its hits deal now. `note` of a row says which filigrees lose their carrier. When the CPU budget (17 s) stops the work, `partial` is
true, `cursor` is set, `computed` of `of` says how far it got, and a filigree list not reached is `null` (as is an empty one). The same request with that
`cursor` gives the rows that follow (and repeats `base`, `not_emptied` and no filigree list already given): the page adds them.

## Schemas

One per view in `service/`: `bench.schema.json` (state), `bench-rank`, `bench-slots`, `bench-fight`, `bench-survival`, `bench-export` (`.schema.json`).

## Skull held, view "survival"

`held` is `{solo, lo, hi, evidence, note, mode, sentence}`, and `lo`, `hi` and `sentence` are what the Overview states from the report's skull, for every
style. Where the report quotes its margin of 3 skulls (evidence C, `mode` "band"), `lo` and `hi` are `solo` minus and plus 3 within 1 to 10. Else (`mode`
"around") they are the low, middle or high part of the scale (1 to 3, 4 to 6, 7 to 10): such a build was never compared with player reports, so a page
states `sentence` and names no single most likely skull. A `solo` under 1 gives `lo` 0 ("no skull"). A row is `held` up to `lo`, `not held` above `hi`,
else `depends`.

## Download of the changed build file, view "ddobuild"

The request of a state, for an uploaded file only. The answer is the `.DDOBuild` itself (`Content-Disposition: attachment`), written by
`exportview.ddobuild` and read back before it is sent; a gear it cannot write faithfully is `422 unsupported_engine`. A release holds no item files of
DDO Builder: an item the upload does not already hold is copied from `data/cache/item-elements.json.gz`. `infra/build_artifact.py` makes that file in
the artifact itself (`item_elements` of `infra/artifact-manifest.json`), from the item files of `--ddobuilder-dir` or `data/ddobuilder`, else it copies
the one next to the cache (`python -m service.bench.itemfiles` writes it) and warns when there is neither. The file is derived from the game data and is
never committed nor in the public copy.

View "export" of a file build says what the download cannot hold as the page shows it, `file_differs`: `[{code, text, names}]` with
`filigrees_not_written` (nothing worn can hold them), `main_hand_empty` (the format cannot say the hand is empty on purpose: opened again, a stand-in
weapon may be assumed), `filigrees_kept_counted` (the weapon filigrees stay in the file and are counted when it is opened again) and `off_hand_empty`.

## Level by level

No view of its own: the page asks `POST /v1/report` with the uploaded file and `X-Options: {"leveling": "on"}` (and `engine` when the visitor picked
one) and reads `report.leveling`: `status`, `difficulty`, `G` (value, lo, hi), `levels` (`level`, `S_final` with lo and hi, `driver` K1 to K9, `masked`,
`interpolated`), `dead_zones` (`levels`, `driver`, `masked`) and `notes`. The words of the drivers are `level.what.<K>` and `level.why.<K>` of the
dictionary; weak bands are read from the levels (`web/src/placement.js`). The leveling figure assumes crafted gear at every level, not the worn gear, so a
change of gear does not move it; the gear sets to wear per band are the published ones. Melee and caster builds only; a library build has no file to send.
