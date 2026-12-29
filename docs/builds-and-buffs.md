# Builds kept, links, buffs and filling: the third part of the workbench

Decided 2026-12-25. `docs/bench.md` holds the figures, `docs/editor.md` the character. This file holds what is around them. Same principles:
the engine is the only source of figures and rules, nothing in `ddoengine/` changes, an absent key gives the same answer as before to the last digit.

## A. Conditions: buffs, debuffs, foe, manual bonus

New optional keys of `Conditions`, all absent or empty by default (default answer unchanged, tested):

| Key | Value | Reaches the engine as |
|---|---|---|
| `buffs` | list of names of `SelfAndPartyBuffs.xml`, at most 60 | `scenario["buffs"]` (effects are the game data's own) |
| `debuffs` | list of flags of `scenario.debuff_names()` | `scenario.get(debuffs=...)` |
| `guild_level` | null (as now) or 0 to 200 | `guild_level` / `boat` |
| `foe` | `{"ac", "prr", "mrr", "vulnerability"}`, each null or a number in a sane range | the target's keys |
| `bonus` | `[{"stat": "<stat key>", "type": "<bonus type>", "amount": 10}]`, at most 20 | one more source, stacked by the engine like any other: it must show in the stat's rows as "Your own bonus", and be `beaten` when a stronger one of the same type is worn |

The answer's `conditions` gains `buffs` (`{name, label, group, gives, on, already}`: `group` is party, bard, spell, potion, food or other; `gives` the effect lines; `already` when the build has it by itself),
`debuffs` (`{key, label, note, evidence, on}`), `guild` (`{level, from: "file" | "default" | "you", gives: []}`) and `bonus_stats` (`{key, label}`, the stats a manual bonus may name).
What is a player statement and not game data says so (`evidence`). Buff presets of the page: Solo (none), Group (Haste, Greater Heroism, Good Hope), Raid (Group plus the bard songs, and the debuffs
`vulnerability` and `improved_sunder`). They are named lists on the page, not a server idea.

## B. Which build of the file

A `.DDOBuild` holds several lives, builds and gear sets. `build.pick = {"life": 0, "build": 0, "gear_set": 0 | "name"}`, each optional; absent: the active ones, as now. The answer's `build.contents` lists them:
`{"lives": [{"name", "builds": [{"name", "race", "classes", "level"}]}], "gear_sets": ["..."], "pick": {...}}`, only when there is more than one of something. The download writes back into the picked build and gear set
and leaves the others alone.

## C. Filling, view `fill`

Slow lane, with the budget and `cursor` rules of view `rank`. Request: `"fill": {"what": ["augment", "filigree"], "goal": "dps" | "ehp" | "<stat key>", "keep": true, "only": null, "skip": null, "min_level": null}`.
Fills the **empty** sockets (and empty filigree places) of the working gear one at a time, each with the one that raises the goal most given what is already there; with `keep: false` it may also change filled ones.
Unique-equipped and once-per-set rules are respected through `legal.check_gear`. Answer: `{"kind": "bench-fill", "schema": 1, "base": {}, "after": {}, "gear": Gear, "placed": [{"slot", "index", "name", "dps_pct", "ehp_pct"}],
"left_empty": [{"slot", "index", "why"}], "partial", "cursor"}`. It says "the largest step at each place, one after another", never that the whole is the highest possible.

## D. Gear round, on the page only

"Improve slot by slot": the page walks the slots the visitor left unlocked, asks view `rank` for each (with `only` = owned items when "only what I own" is on, `skip` = banned items, no-raid and pack filters),
puts on the first row when it gains at least 0.3 % on the goal, and goes on until a whole pass changes nothing, the visitor stops it, or 30 requests are used. Each step is one undo. Progress says the slot, what changed and the
figure. When a whole pass changes nothing, or when the 30 rankings are used, view `sets` is asked (2026-12-29, at most 3 times, counted apart): the first set that gains at least 0.3 % is put on as one change and one undo, and the walk starts again. A set that takes more
from the other figure (survival for a DPS goal, and the reverse) than it brings is named and left to the player. Targets ("keep at least": HP, a save, a stat, a dodge) refuse a step that would go below. Locks, bans and targets are kept per build in the tab, and with a saved build.

## E. My builds

`web/src/builds/store.js`: IndexedDB `hearthgauge-builds`, the only new storage; falls back to nothing kept, said in words. A record: `{id, name, folder, note, kind, source (library or example id, or the file's bytes and name),
work (gear, character, conditions, engine, pick, locks, targets), figures (dps, ehp, race, classes, level, engine version), created, changed}`. 200 builds, 100 MB. Nothing leaves the browser.

- Workbench: "Keep in My builds" and, once kept, "Saved" with an automatic save of later changes that can be switched off; "Keep a copy".
- Page `/builds`: rows with name, race, classes, level, style, figures, date; search, folders, rename, duplicate, delete with undo; open; compare two; export all to one `.json` file and import it back (validated, never trusted).
- Privacy page: one row for this storage, how to clear it.

## F. Links that carry a whole build

`#w=` already carries a changed character for a library build. An opened file gets one too: the build is sent as kind `new` (character and gear, with the file's name left out unless the visitor types one). It says before copying what the link holds and that the file itself is not in it.
Short link: `POST /v1/links` `{"v": 1, "w": "<the same packed string, at most 24 KB>"}` answers `201 {"id": "<10 characters>", "delete_token": "..."}`; `GET /v1/links/<id>` answers `{"w": "..."}`; `DELETE` with the token.
The page address is `/bench?l=<id>`. Pass required to create; own rate limit (30 a day per visitor); same lifetime, purge, takedown and backup rules as shared reports; the gateway checks the size, the alphabet and that it unpacks to the
known shape under 256 KB (a bomb is refused), and never reads it otherwise. The privacy page gains a row. The long link stays the first choice; the short one is made only when asked.

## G. Text for others

"Share or save" gains the format of the text: Markdown (Discord, as now), BBCode (the official forums), plain. And how much: summary, or the full build (character level by level with feats, trees with their ranks, gear with augments, sets, filigrees). Discord text is
cut in messages of 2,000 characters at line ends. The full build text comes from the state and character documents, never retyped.

## H. Comparing two builds

`/bench` can load a second build beside the first one ("Compare with another build": My builds, library, example or file). Tab **Compare**: both priced under the same conditions; the figures side by side with the difference; what differs in character, feats, trees, gear, sets; the damage
rows side by side. No verdict word: figures and differences only.

## I. Small things players asked for

- Clickies: the items, feats and tree abilities worn that have a use per rest or a cooldown, in one list (Conditions tab or Overview fold), with what they give.
- An empty quiver, arrow or off-hand place can be filled from the Slot tab like any other.
- Game data, items: several slots, weapon types, packs at once; a bonus with its type ("Insightful Strength"), any or all of several bonuses; rare only; applied filters as removable keys; the number of items next to each choice.
- Owned marks (from `web/src/owned/store.js`) in rankings, slot lists, stored gear sets and the item table; "Only what I own"; "Add to the shopping list" on an item, a slot, or all that the worn gear lacks.
