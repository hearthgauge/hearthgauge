# The build editor: create or change a whole character in the workbench

Decided 2026-12-25: a player can do everything here, from an empty character to the finished file. The workbench changed gear and conditions only; the editor changes the character itself
(race, alignment, classes per level, scores, raises, tomes, past lives, skills, feats, enhancements, destinies, Reaper trees), from an opened build or from nothing, with the
rules checked and the figures priced by the engine, and writes a `.DDOBuild` that DDO Builder opens.

Principles

1. **One source of rules.** Legality, slots, costs and budgets come from `ddoengine.legal`, never from JavaScript. The page may draw a click at once, but the server's answer wins.
2. **An illegal state is shown, not refused.** The figure is still given, the broken rules are listed next to it, with a way to remove what no longer fits.
3. **No engine change.** All of it lives in `service/`, `gateway/`, `worker/`, `tools/` and `web/`. Nothing in `ddoengine/` moves, so no published figure moves.
4. **What is opened stays what it was.** A character sent back unchanged gives the same figures, to the last digit, as no character at all.

## `character`, a new key of every `POST /v1/bench` request

Optional next to `gear`. Absent or null: the character of the build. Present: the whole character (not a difference). Names are the exact names of the game data.

```json
{"name": "My build", "race": "Human", "alignment": "Chaotic Good", "level": 36,
 "classes": ["Fighter", "Fighter", "..."],
 "points": 36, "scores": {"Strength": 18, "Dexterity": 8, "Constitution": 18, "Intelligence": 8, "Wisdom": 8, "Charisma": 8},
 "raises": {"4": "Strength", "8": "Strength"},
 "tomes": {"Strength": 8, "racial_ap": 1, "universal_ap": 1, "destiny_points": 0},
 "past_lives": {"class": {"Fighter": 3}, "race": {}, "epic": {}, "iconic": {}},
 "skills": {"Balance": [1, 1, 1]},
 "feats": [{"level": 1, "slot": "Standard", "name": "Power Attack"}],
 "unlocks": ["Legendary Dreadnought"],
 "enhancements": [{"tree": "Kensei", "id": "KenseiCore1", "pick": null, "ranks": 1}],
 "destinies": [], "reaper": [],
 "stances": ["Power Attack"], "skill_tomes": {"Spellcraft": 5}}
```

- `classes`: one class per heroic level, `min(level, 20)` entries. `raises`: character level to ability. `skills`: ranks bought at each heroic level (absent: none).
- `feats`: chosen feats only, each in its slot (`slot` is the slot kind the engine names). Granted feats are not sent. `unlocks`: the level 0 special feats that are
  neither chosen in a slot nor past lives (destiny and universal tree unlocks, favor feats).
- An enhancement is `{tree, id, pick, ranks}`: `id` is the InternalName, `pick` the selection or null. `declared`, only when a file holds more ranks than the game
  now allows, is the number of the file: its points count as spent in the tree. `tier`, `ap`, `costs`, `item` are worked out by the server.
- `stances`: the stances saved in the build, `skill_tomes`: skill to inherent bonus. They travel with the character so that a file opened from a link prices as the
  file does. Left out (a page from before they existed), the build keeps its own.
- An element id the game data does not have is refused for an opened build, unless the build holds it. A new build keeps it, counts nothing for it and says so in
  its warnings: it comes from a file that held it.
- Limits, checked by the gateway: 40 levels, 60 feats, 100 unlocks, 400 entries over the three tree lists, 40 skills of 20 numbers, 80 stances, 40 skill tomes of at
  most 20, names of 200 characters.
- What the character cannot say (buffs of the file, guild level, notes, items embedded in the file) stays as in the opened build.

`build.kind` gets a fourth value, `"new"`: no file, no id, `character` required, no gear unless `gear` is sent. A new build whose way of fighting cannot be read from its
trees, weapon or feats needs `engine` (the start screen asks for it).

Every view (`state`, `rank`, `slots`, `fight`, `survival`, `export`, `ddobuild`) takes `character`. `service/bench/character.py`:

| Function | Does |
|---|---|
| `read(build) -> dict` | the Character of a loaded build |
| `check(value, data) -> dict` | the same value, normalised; `ServiceError("bad_request")` for an unknown name, id, slot kind or impossible number (never for a broken game rule) |
| `apply(build, value, data) -> Build` | the build with that character; **the same object** when `value == read(build)`; never changes `build` in place |
| `blank(value) -> Build` | the build of kind `new` |

## View `character`

Fast (well under 0.2 s of CPU: no sheet, no damage). Request: the usual one, plus an optional `ask`:

- `{"feat": {"level": 6, "slot": "Fighter Bonus"}}`: the feats of that slot;
- `{"fix": true}`: the character with everything that breaks a rule because something else changed taken out;
- `{"take": {"tree": "...", "id": "...", "pick": null}}`: that rank removed with what depends on it;
- `{"draft": {"race": "...", "classes": [...], "level": 36, "style": "melee-thf", "account": "new|veteran"}}`: a legal starting character (scores, raises, skills, the
  feats that style needs), with no enhancement bought.

```json
{"kind": "bench-character", "schema": 1, "engine_version": "...", "value": {"...": "Character"}, "removed": [{"what": "feat", "label": "Cleave (level 3)", "why": "..."}],
 "changed": ["race", "feats"],
 "races": [{"name": "Human", "iconic": false, "points": [28, 32, 34, 36], "scores": {"Strength": 0}}],
 "alignments": [{"name": "Lawful Good", "ok": true, "why": ""}],
 "classes": [{"name": "Fighter", "ok": true, "why": "", "base": null}],
 "scores": [{"ability": "Strength", "base": 18, "race": 2, "raises": 9, "tome": 8, "total": 37, "cost": 16, "next_cost": 3}],
 "budgets": {"points": {"spent": 32, "of": 36}, "enhancements": {"spent": 80, "of": 92, "racial": 4, "universal": 1}, "destinies": {}, "reaper": {}, "skills": {"spent": 0, "of": 92, "by_level": []}},
 "slots": [{"level": 1, "slot": "Standard", "label": "Any feat", "name": "Power Attack", "ok": true, "why": ""}],
 "granted": [{"level": 1, "name": "Heavy Armor Proficiency", "from": "Fighter"}],
 "skills": [{"name": "Balance", "ability": "Strength", "class_at": [true], "ranks": 0, "max": 23}],
 "trees": {"enhancements": [{"tree": "Kensei", "group": "class", "open": true, "why": "", "spent": 41, "tier5": true}], "destinies": [], "reaper": []},
 "buy": {"Kensei": {"KenseiCore2": [{"pick": null, "rank": 1, "cost": 1}]}},
 "past_lives": [{"group": "class", "name": "Fighter", "count": 3, "max": 3, "gives": "..."}],
 "problems": [{"code": "feat.requirement", "text": "...", "where": {"part": "feats", "level": 6}, "fixable": true}]}
```

With `ask.feat`: `"options": [{"name": "Cleave", "ok": false, "why": "needs Power Attack"}]`, legal ones first, then the others with their reason.
`buy` covers the trees the character has points in and those named in `ask.trees` (the ones the page shows). Texts are player sentences, with their code next to them like
every text of docs/bench.md.
The `why` of an alignment names it when only one is left ("Paladin needs Lawful Good"). The editor offers the destiny point tome up to 3, the times
"Tome of Destiny" can be taken; a file that says more still opens.

## `.DDOBuild` of a whole character (`service/bench/writer.py`)

View `ddobuild` for any kind of build: an opened file keeps everything the character does not say and gets the changed parts rewritten; a library or new build gets a
complete file. The file is read back and compared (character and figures) before it is sent. Accepted by DDO Builder 2.0.0.88: checked by opening the files in the real program.

## The page

One workbench tab, **Character**, second after Overview, with its own list of parts on the left (on a phone: a row of keys that scrolls):

| Part | Holds |
|---|---|
| Basics | name, race, alignment, level, classes level by level (paint a class over levels), build points and scores, raises, tomes, "first life" and "veteran" presets |
| Past lives | every past life with its count and what it gives, "all" per group |
| Feats | every slot in level order, filled or empty; a slot opens its choices with search, reasons for the ones not allowed, and what each does; granted feats folded |
| Enhancements | up to 7 trees drawn as in the game: cores at the bottom, tiers above, links, ranks as pips; click buys, right click or the minus key gives back; points left |
| Destinies, Reaper | same drawing |
| Skills | ranks by skill, points left by level |

- Shared state: `work.character` in the store (null: as opened), so undo, redo, version A, the comparison, the address and the session keep working as for gear.
- Every change shows the new Estimated DPS and survival in the bar at the top like a gear change; the slow part never blocks the next click.
- `web/src/desk/character/` holds the modules, each part loaded when opened, at most 14 KB gzip each. No game artwork: symbols are ours.
- Home page: a third way in, "Start from nothing": race, class, how it fights, level, first life or veteran, then the workbench.

## Code taken from other projects

Only from projects whose licence allows it, with its notice: `THIRD-PARTY-NOTICES.md`. A ported file says so in its first line. Nothing is
copied from a project that publishes no licence.
