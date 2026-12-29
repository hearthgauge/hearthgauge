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

`cursor` is for views "rank", "slots", "fill" and "sets": the `cursor` of an answer that stopped at its budget, sent with the same request, goes on from there.

```json
{"v": 1, "view": "state" | "rank" | "slots" | "fill" | "sets" | "fight" | "survival" | "export" | "ddobuild" | "character",
 "build": {"kind": "file" | "library" | "example" | "new", "id": "1a4666eb"},
 "character": null | Character,
 "ask": null,
 "engine": null,
 "gear": null | Gear,
 "conditions": Conditions,
 "rank": {"slot": "Goggles", "what": "item" | "augment" | "filigree", "index": 0, "types": ["Great Axe"], "min_level": 29, "no_raid": false, "limit": 25, "only": null, "skip": null, "bare": false},
 "cursor": null}
```

`character` null or absent means the character of the build; otherwise it is the whole character (race, alignment, classes per level, scores, raises,
tomes, past lives, skills, feats, unlocks, enhancements, destinies, Reaper trees), in the shape and with the limits of the character editor. Every view
takes it. A build of `kind` `new` has no file and no id, needs `character`, and wears nothing unless `gear` is sent; when nothing says how it fights,
send `engine`. `ask` goes with view "character" only (below). An unknown name, id or slot kind, an element listed twice and a racial action point
total other than the one of the opened build are `bad_request`. A broken game rule is never refused: it is listed.

`gear` null means the gear of the build. Otherwise it is the whole gear, in the shape the answer uses, so undo, named versions and links are plain data on
the page. Names are matched exactly against the game data (and the items embedded in the file); an unknown name is an error that names it.

```json
Gear = {"slots": {"Goggles": {"item": "Legendary ...", "augments": [{"name": "...", "level": null, "socket": "Blue"} | null]}, "...": {}},
        "weapon_filigrees": [{"name": "...", "rare": false}], "artifact_filigrees": []}
Conditions = {"target": "dummy" | "trash" | "boss" | ..., "skull": 0, "fortification": null, "targets": 1, "fight_s": 60, "helpless": null, "toggles": {"Rage": true}}
```

Optional keys of `Conditions` (absent or empty: the answer's figures are those of a request without them, and `conditions.value` does not hold them):
`buffs` (names of `conditions.buffs`, at most 60), `debuffs` (keys of `conditions.debuffs`), `guild_level` (0 to 200; 0 is no guild buffs), `foe`
(`{"ac" 0..500, "prr" and "mrr" -100..1000, "vulnerability" 0..0.2}`, each optional or null), `bonus` (at most 20 of `{"stat", "type", "amount"}`, stat a key
of `conditions.bonus_stats`, type a name of `conditions.bonus_types`, amount -10000..10000). They act in views "state", "rank", "slots", "fight" and
"survival" (debuffs and foe change the damage, never the effective hit points). A manual bonus is one more effect of the source "Your own bonus",
stacked by bonus type like an item: its row in `stats` reads `counted` or `beaten`. A negative amount that leaves no Hit Points, a PRR or MRR of
-100 or less, or damage below zero is refused (`400 bad_request`). The "Spell Power" figure names the first damage type of the rotation that has a spell
power on the sheet (never a physical one, which a target's MRR can put first).

## Answer, view "state"

```json
{"kind": "bench", "schema": 1, "engine_version": "...", "data": {"game_update": "82.2", "refreshed_on": "..."},
 "build": {"name": "", "race": "", "level": 30, "classes": [{"name": "", "levels": 20}], "engine": {"value": "melee-thf", "name": "", "choices": []}},
 "conditions": {"value": Conditions, "targets": [{"key": "", "label": "", "note": ""}], "toggles": [{"name": "", "label": "", "group": "", "on": true, "auto": true, "default": true, "gain": 0.12}]},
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

View "state" also gives, beside `conditions.value`, `targets` and `toggles`:

- `buffs`: every buff of the game data, `{"name", "label", "group": "party|bard|spell|potion|food|other", "gives": ["+4 Morale ..."], "on", "already"}`
  (`already`: the build has a feat, enhancement or listed spell of that name and switching the buff changes nothing shown; a name alone is not enough).
  One that is on also has `lines` (`{text, state, by, stat}`, as a gear line) and `changes` (whether a stat, the damage figure or a survival figure
  differs without it); when false, `note` and `note_code` `buff_changes_nothing`.
- `debuffs`: `{"key", "label", "note", "evidence", "on"}`.
- `guild`: `{"level", "from": "file|default|you", "gives": [the guild effects that count]}`.
- `bonus_stats`: `{"key", "label"}`; `bonus_types`: names.
- `notes` and `note_codes`: conditions with no effect: `foe_ac_unused`, `foe_prr_unused`, `foe_mrr_unused`, `foe_vulnerability_unused`,
  `debuff_no_effect` (each found by pricing the damage once more without it), `bonus_no_stat`.
- At the top level, `clickies`: what the worn items and augments, the feats and the tree elements of the build give to be used: something with uses per
  rest or a cooldown of at least 1 second, an action boost, or a feat one activates (Rage, Uncanny Dodge; these two kinds can have neither figure). At most 60 of `{"name", "from": "item|augment|feat|enhancement", "source", "slot", "uses", "recharge_per_day", "cooldown_s",
  "caster_level", "spell_points", "gives"}` (null: the game data does not say). Nothing is added that the data does not state. The spell descriptions
  are read from DDO Builder's files, and in a release from `item-elements.json.gz` (see the download of the changed build file).
- `assumptions` lists the buffs, debuffs, guild level, foe values and bonuses that are on (group `fight`).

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
  (`damageview.proc_reason`) for every view. 
- Shiradi Stay at rank 3 has one damage row: its dice grow by 1d77 per 7 bonus Imbue Dice of the sheet, so switching a source of Imbue Dice
  moves that row too.
- One imbue is active at a time (the exclusive stance group Imbue). With no imbue stance on in the file, the best damage imbue the build owns is
  counted and its switch is shown on. A stance that is on, in the file or switched here, prices that imbue alone with the element it stands for;
  switching the counted one off with no other on prices none (`imbue_choice` "none"). Metamagics add up; Power Attack, Precision, Combat
  Expertise, Defensive Fighting and Resilience exclude each other. A stance switched off stays off even when another one's absence would bring it on. `toggles[].label` is what the page shows when the name
  DDO Builder gives a stance is not one a player reads.
- With nothing in the main hand, Seeker keeps the melee bonuses and leaves out those of ranged or one/two-handed weapons or of a weapon type, and the stand-in weapon takes the build's all-weapons
  critical multiplier (Patience) as well as its all-weapons attack speed.
- A weapon put on that no weapon feat of the build covers (Weapon Focus, Improved Critical ... for one damage type) is said in `warnings`
  (`weapon_feats_do_not_apply`).
- With no weapon worn, a build under level 36 is priced with the plain weapon of its fighting style at its level (scenario `missing_weapon`
  "plain", in every view); at level 36 with the stand-in weapon of the style. `warnings` says which (`stand_in_weapon`). The plain weapon is
  the lowest-level plain item of its type, which can be above the build's level (Throwing Dagger). A main hand the request emptied still
  counts as zero (`no_weapon_zero`).
- A physical fighting style that does not fit the main-hand weapon (bow, crossbow or repeating, thrown, melee, handwraps) is said in `warnings`
  (`style_weapon_mismatch`). Ranking an empty main hand with no `types` lists that family only (`style_weapon_only`).
- A stored gear set was searched on another character. Its `flags` say nothing about the visitor's build: the figures of a set for this build are
  those of view "state" with `gear` = the set's `gear`.
- A library entry that is a document with no build file (`data/bench-builds/documents.txt`) answers `bad_request` with the address of its page.
- On this route the error `message` and `fix` are whole sentences.

## Sentences and codes

Every sentence the server writes has a `code` beside it, and a page decides on the code, never on the words: `warnings` with `warning_codes` and `notes`
with `note_codes` (lists of the same length); `note` with `note_code` (one sentence) or `note_codes` (several joined); `control_note_code`,
`healing_note_code`, `guards_note_code`; `code` on the entries of `rules.errors`, `rules.notes`, the `problems` and `removed` of view "character", `damage.not_counted`, the fight's `unpriced` and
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
 "rows": [{"name": "", "min_level": 29, "dps": 0, "dps_pct": 0.0, "ehp_pct": 0.0, "sets_gained": [], "sets_lost": [], "sets_next": [], "rules_ok": true,
           "note": "", "note_codes": [], "augments": [], "dropped": [], "source": {}}],
 "notes": [], "note_codes": []}
```

Every candidate of the slot is screened with the fast sheet-only figure, the first ones are computed like the Estimated DPS. An item is tried with the
augments that still fit (see above). `sets_next` names the bonuses one more piece would reach, of the sets the row adds a piece to. Differences under 0.3 % are said to be "about the same". Past the first 8 rows, a candidate the screening does not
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

## Which build of a file, `build.pick`

A `.DDOBuild` holds lives, builds and gear sets. `build: {"kind": "file" | "example", "pick": {"life": 0, "build": 0, "gear_set": 0 | "name"}}`,
each optional and counted from 0; absent: what DDO Builder has active. A number or name the file does not have is `bad_request`, as is a pick on a
library or new build or on a build.txt. When the file holds more than one of something, view "state" answers
`build.contents: {"lives": [{"name", "builds": [{"name", "race", "classes": [{"name", "levels"}], "level"}]}], "gear_sets": [names of the build
picked], "pick": {"life", "build", "gear_set": name of the set priced}}` (a DDO Builder build has no name of its own: `name` is "" then). A picked
gear set is priced even without a weapon; without `gear_set` the set with a weapon is taken, as before. The download writes into the picked build and
set, leaves every other byte for byte, and marks them active (`ActiveLifeIndex`, `ActiveBuildIndex`, `ActiveGear`).

## Filling, view "fill"

Slow lane, budget and `cursor` as view "rank". `fill: {"what": ["augment", "filigree"], "goal": "dps" | "ehp" | "<key of stats>", "keep": true,
"only": null, "skip": null, "min_level": null}` (every key but `fill` itself may be left out). Answer (`service/bench-fill.schema.json`):

```json
{"kind": "bench-fill", "schema": 1, "goal": "dps", "base": {"dps": 0, "ehp": 0, "goal": 0}, "after": {"dps": 0, "ehp": 0, "goal": 0}, "gear": Gear,
 "placed": [{"slot": "Armor" | "weapon_filigrees", "index": 0, "name": "", "dps_pct": 0.0, "ehp_pct": 0.0, "step": 0}],
 "left_empty": [{"slot": "Goggles", "index": 1, "why": "", "why_code": "nothing_fits" | "nothing_raises" | "breaks_a_rule" | "item_unknown"}],
 "computed": 0, "of": 0, "partial": false, "cursor": null, "notes": [], "note_codes": []}
```

A step is one augment or filigree, or several that only count together (an augment that adds a socket with what goes in it; the filigrees that
reach the next bonus of a set): its rows share `step`, the first holds the change of the whole step and the others 0. A step is taken only when the
goal goes up and no rule newly breaks (`legal.check_gear` with its filigree rules). Places are taken one after another (weapon, off hand, armor, the
other slots, then filigrees), never claiming that the whole is the highest possible. `gear`, `placed` and `after` of a continuation hold everything
so far. Mythic, Reaper and Deck Curse places are drop bonuses and are not filled (note `drop_bonus_sockets`); set bonuses of augments spread over
several sockets are not planned ahead. With `keep: false` a filled place may get something that raises the goal more. A choice screened at an
earlier place is screened again only while its earlier gain could be the largest (seen 2026-12-25 on two samples stripped bare: within 0.3 % of
screening everything again, at a quarter of the CPU; 27 to 90 s of CPU for a whole gear, two to six answers).

## Sets of several items, view "sets"

A ranking changes one slot, so it never shows a set whose first piece brings little by itself. This view looks for the set bonuses that 1 to 5 items
changed together reach. Slow lane, budget, line and `cursor` as view "rank". `sets: {"goal": "dps" | "ehp", "only": null, "skip": null, "no_raid": false,
"min_level": 0, "locks": []}` (every key may be left out; `locks`: slots not to touch). Answer (`service/bench-sets.schema.json`):

```json
{"kind": "bench-sets", "schema": 1, "goal": "dps", "base": {"dps": 0, "ehp": 0}, "items": 331, "sets": 58, "computed": 503, "of": 503, "partial": false,
 "cursor": null, "rows": [{"set": "", "count": 3, "have": 1, "bonus": [""], "parts": [{"slot": "Belt", "from": "", "name": "", "min_level": 29,
 "augments": [], "dropped": [], "source": {}}], "dps": 0, "dps_pct": 0.0, "ehp_pct": 0.0, "sets_gained": [], "sets_lost": [], "note": "", "note_codes": []}],
 "notes": [], "note_codes": []}
```

How it searches (`service/bench/setplan.py`): every item of a set in reach is screened alone in its slot; each bonus gets the highest pieces that can be
worn together (one per slot, no item twice, one minor artifact) and is screened as a whole; the first 10 are tried again with one piece changed for
another; at most 12, two per set, are computed exactly, the first 6 whatever the screening says. A row that would newly break a rule is not returned. Rows are
those of this answer only, as for a ranking: the page adds them. Weapons keep the type held. Augments that form a set and two sets at once are not
planned. The walk over small budgets ends with the same rows as one computation. Seen on 2026-12-29 on the four examples (level 30, items from
level 22): 260 to 330 items, 52 to 58 sets, 19 to 47 s of CPU, two or three answers.

A set is not always worth its pieces: on gear with weak slots, as many single changes bring more (the four examples: +33 to +51 % for a set of
three against +45 to +80 % for three single changes, the caster apart). It pays once no single change helps, which is where "Improve slot by slot" asks for it.

## Static data

`web/data/` holds what the page searches without the server, written by `tools/bench_catalogue.py` from the same loader as the engine:
`items-<group>.json` per slot group, `augments.json`, `choices.json` (what a socket of an item offers by itself), `filigrees.json`, `sets.json`, `bonuses.json` (each item's bonuses with their bonus type, for page `/data`), `meta.json` (`ddobuilder_sha`, counts). Every row has readable effect lines.

## Limits

A state costs 0.1 to 1.5 s of CPU, one answer of a rank or of a scan of the slots 2 to 20 s; a whole ranking of a large caster takes two to five
answers. A view "character" costs a few hundredths of a second (a draft a little more).
States (and fight, survival, export): 600 an hour and 2000 a day per visitor, one at a time (the page drops superseded requests); view "character" 3000 an
hour. Ranks, fills, searches for sets and scans of the slots: one budget of 90 an hour; downloads of a build file: 60 an hour. These three: one at a time per visitor and one on the server, in a line where the automatic scans of the slots go last (`docs/api.md`). The page never makes a gear change wait for them. The CPU of the workbench counts in a daily share of its own, so that a session cannot starve first analyses.

## Answer, view "slots"

What each worn slot and each filigree list brings: the state is priced again without it (an item with its augments and set piece), under the same
conditions and with the fighting style of the present gear. An emptied hand is priced with the style view "state" finds for what is left: one weapon is
not fought with as two.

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

One per view in `service/`: `bench.schema.json` (state), `bench-rank`, `bench-slots`, `bench-fill`, `bench-fight`, `bench-survival`, `bench-export`, `bench-character` (`.schema.json`). View "ddobuild" has none: it answers
with a file.

## Answer, view "character"

What the build editor shows of a character: the lists to choose from, feat slots, granted feats, scores, skills, trees, budgets and the broken rules.
No damage is computed. The document, the four questions of `ask` (`feat`, `fix`, `take`, `draft`, plus `trees`) and the Character are those of the
schema `service/bench-character.schema.json`.

Besides the rules of the checker, two caps are listed, here and in `rules.errors` of view "state": a level above 36 (`level.cap`) and more ranks in a
skill than a level allows, level + 3, or half of it before a class has had the skill (`skill.cap`). Ranks an opened build already has above the cap
are not listed until a change adds to them. When a change takes a feat slot kind away (a change of race), the feat that sat in it is the one listed
as without a slot.

## Skull held, view "survival"

`held` is `{solo, lo, hi, evidence, note, mode, sentence}`, and `lo`, `hi` and `sentence` are what the Overview states from the report's skull, for every
style. Where the report quotes its margin of 3 skulls (evidence C, `mode` "band"), `lo` and `hi` are `solo` minus and plus 3 within 1 to 10. Else (`mode`
"around") they are the low, middle or high part of the scale (1 to 3, 4 to 6, 7 to 10): such a build was never compared with player reports, so a page
states `sentence` and names no single most likely skull. A `solo` under 1 gives `lo` 0 ("no skull"). A row is `held` up to `lo`, `not held` above `hi`,
else `depends`.

## Download of the changed build file, view "ddobuild"

The request of a state, for every kind of build. The answer is the `.DDOBuild` itself (`Content-Disposition: attachment`), written by
`exportview.ddobuild` (`service/bench/writer.py`) and read back before it is sent; what it cannot write faithfully is `422 unsupported_engine`. A
socket that an augment adds is written whether that augment is one of the game's or a choice of the item itself. An
uploaded or example `.DDOBuild` keeps everything the request does not change; a library or new build gets a complete file. A release holds no item files of
DDO Builder: an item the upload does not already hold is copied from `data/cache/item-elements.json.gz`, which also holds the spell and clickie
descriptions of the list `clickies`. `infra/build_artifact.py` makes that file in
the artifact itself (`item_elements` of `infra/artifact-manifest.json`), from the item files of `--ddobuilder-dir` or `data/ddobuilder`, else it copies
the one next to the cache (`python -m service.bench.itemfiles` writes it) and warns when there is neither. The file is derived from the game data and is
never committed nor in the public copy.

Checked in DDO Builder itself (2.0.0.88, 2026-12-25): two players' files, each with an item changed, an augment changed, a filigree changed and a slot
emptied, open there and are saved again with the same items, augments and filigrees; DDO Builder only adds its empty Mythic, Reaper and Deck Curse
places. It refuses a whole file for one missing element, so `test_bench_export.missing` holds the list of what it requires. Files of a changed
character and complete files (five library builds, three characters made from nothing, the same day) are saved again with the same character and the same gear.
DDO Builder drops what is not legal when it opens a file (a feat whose requirement is not met), without saying so on screen.
Also opened and saved there with the same character and gear: a file read with another life, one with another gear set, and two complete files of carried builds.
It compares names as its data writes them, and some end with a space ("Deep Gnome ", "Legendary Dust "): without it the element is dropped, so the file is
written with `itemfiles.spellings` (in a release, from `item-elements.json.gz`).

View "export" of a file build says what the download cannot hold as the page shows it, `file_differs`: `[{code, text, names}]` with
`filigrees_not_written` (nothing worn can hold them), `main_hand_empty` (the format cannot say the hand is empty on purpose: opened again, a stand-in
weapon may be assumed), `filigrees_kept_counted` (the weapon filigrees stay in the file and are counted when it is opened again), `off_hand_empty` and,
for every kind of build, `build_points_recounted` (DDO Builder gives build points by the past lives of the file, not by the number written in it).

## Level by level

No view of its own: the page asks `POST /v1/report` with the uploaded file and `X-Options: {"leveling": "on"}` (and `engine` when the visitor picked
one) and reads `report.leveling`: `status`, `difficulty`, `G` (value, lo, hi), `levels` (`level`, `S_final` with lo and hi, `driver` K1 to K9, `masked`,
`interpolated`), `dead_zones` (`levels`, `driver`, `masked`) and `notes`. The words of the drivers are `level.what.<K>` and `level.why.<K>` of the
dictionary; weak bands are read from the levels (`web/src/placement.js`). The leveling figure assumes crafted gear at every level, not the worn gear, so a
change of gear does not move it; the gear sets to wear per band are the published ones. The levels are read as a first life (28 build points, no
tomes, no past lives) and take class levels from the file only; the Levels tab and the report page each say so once. Melee and caster builds only; a library build has no file to send.
