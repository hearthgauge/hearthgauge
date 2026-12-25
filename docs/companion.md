# The companion: every engine feature usable on the site

Owner decision, 2026-12-24: "I want to make all the features and information of the engine usable", in a top-notch site. This is the map; `docs/bench.md` is
the contract of the workbench request. The inventory behind it lists every engine capability with its cost.

## Pages

| Page | Job | Holds |
|---|---|---|
| `/` | Open a build in one gesture | drop a file, search the library, try an example; everything opens the workbench |
| `/bench` | Work on one build | the tabs below, one state (build, gear, conditions) shared by all of them, a pinned version to compare with, undo, named versions |
| `/kb`, `/build/<id>` | Find a build | the library; every build that has data opens in the workbench |
| `/data` | Look something up | items, augments, filigrees, sets, gear sets by style and level, feats, enhancement trees and destinies, classes, spells, monsters by level and skull, Reaper rules; from an item, "try it in my build" |
| `/model` | Understand and check the model | how a figure is made, every parameter with its value, range, evidence and source, what is not counted, corrections to the game data, how far it was checked (calibration), sources, use it with your own Claude |
| `/tools` | What players open other tools for | my items, shopping list, crafting, favor, puzzles, servers (sagas is written but not listed yet); `web/src/tools/README.md` |
| `/improve` | Help | unchanged |

## Tabs of the workbench

| Tab | Question | From |
|---|---|---|
| Overview | How does this build stand, and what did I change? | the four answers of the result page, the changes and their effect |
| Gear | What do I wear, what does it bring, what could I wear? | view `state`, `rank`, static catalogue, stored gear sets, scan of every slot (one `rank` per slot, shown as they arrive), filters for content the player owns |
| Damage | Where does my damage come from, by hand calculation if I want | view `state` (rows, chain, drivers), view `fight` |
| Survival | Which skull, against what, how do I heal | view `survival` |
| Stats | Why is this number what it is | view `state` (stats) |
| Leveling | What holds me back, level by level, and what to wear then | the leveling job, stored sets per band |
| Rules | What breaks, how many points are left | view `state` (rules) and budgets |
| Assumptions | What did the model assume, what if I change it | conditions, assumptions, not counted |

## Further views of `POST /v1/bench`

Same request as `state` (build, gear, conditions), other `view`:

- `fight`: `{burst: [{seconds, dps, p10, p90}], over_time: [{t, dps}], time_to_kill: [{hp, label, seconds, lo, hi}], abilities: [{name, uses_per_min, cooldown_s, per_use, share, evidence, note}],
  procs: [{name, source, per_min, per_hit, share, evidence}], unpriced: [{name, reason}], spells: {windows, control: [{spell, dc, save, lands, per_min}], sensitivity: [{label, lo, hi, evidence}], mana}}`.
- `survival`: `{skulls: [{skull, held, margin, ehp_phys, ehp_mag, time_to_live_s, monster: {hp, hit, damage, dc}}], held: {solo, lo, hi}, guards: [{label, have, need, ok}], healing: [{source, per_s, evidence}],
  elements: [{element, resist, absorb, ehp}], points: {reaper_points, note}}`.
- `export`: `{text}`: the build as text with the present gear, and the list of changes with where each item drops.

Too heavy for a server shared by everybody, so not offered live: the exact search of a whole gear set and the build generator. The stored results of the exact
search are published instead, and the local copy runs both.

## Rules

- Everything heavier than a second shows progress and can be cancelled.
- Each figure leads to its explanation in one click; each explanation leads to its source or to the parameter it rests on.
- First what changes and a few key figures; the rest is one click away. Never a wall of numbers.
- `web/data/` is absent from the public repository (the game data is not ours): pages that need it say how to build it.
