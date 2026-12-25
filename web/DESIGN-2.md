# Design 2: the desk (2026-12-24)

Chosen from three working mock-ups judged by three lenses (mixing desk 7.8, spreadsheet 7.5, itemised account 6.7, the former site 3.2). This file replaces `DESIGN.md` for every page
as it is rebuilt. The rule of the page in one sentence: **every slot is a strip that says what it brings, one needle carries the result, and any figure you touch shows its working.**

## What each part is for

- **Gauge.** The name of the site is an instrument: the needle shows the Estimated DPS, a green wedge its range, a thin second needle the pinned version. The number stands beside it, large.
  Both needles leave the centre of the hub; the scale has round numbers and fits both versions.
- **Versions.** A is the build as opened, pinned at first. Each change makes the working version move; "Keep as B" stores it (up to four). A line of figures shows only what moved, with the
  difference; percentage points are written "+16 points", not "+16%". Undo, redo, reset.
- **Strips.** One per slot, in the order of the game's inventory, plus filigrees. On top: the DPS the build loses without this item (one unit for every strip, from view `slots`; survival next to
  it when it matters more). Then sockets as lamps with their letter, one segment per line of the item (counted, beaten, inactive, not counted), the item's name on a white label. Opening a strip
  shows the slot in the working area: every line with its state and what beats it, sockets and augments, the search for another item, "try each" (view `rank`).
- **Working area.** Tabs: Damage, Slot, Stats, Survival, Leveling, Rules, Assumptions. Real tables, no cards.
- **Inspector ("How it is made").** The right column always explains the figure last touched: the DPS by default, then any damage row, any stat, any result. Each term is itself a link, with a way
  back. A stat is a small ledger: counted entries, then beaten entries struck through with what beats them, then inactive ones with the missing condition.
- **Conditions.** Target, skull, number of targets, length of the fight, stances and boosts: one bar that opens; when it differs from the default, it says so beside the DPS.

## Phone

Recomposed: build name, DPS with its small gauge, versions; then one section at a time from a bar at the bottom (Gear, Damage, How, Stats, More). A strip becomes a row with its segments lying down.

## Matter

- Archivo (variable, open licence) for everything, its condensed width in the strips, tabular figures; no second family.
- Aluminium greys, white labels, one green for what counts, one hatched amber for what is beaten, red only for losses and the needle. Dark theme: same desk with the lights off, only when the visitor turns it on.
  Socket lamps carry the game's socket colours and always a letter.
- Square, thin rules, 2 px corners; the pressed state of a key is drawn by its lower edge. No card in card, no gradient sky, no shadow but the keys' edge.
- Motion with a job: the needle swings to its new value (400 ms), a changed figure keeps its old value struck for a moment, strips' segments switch state. Nothing else moves. Reduced motion: no swing.

## Defects of the mock-up to fix when building (from the jury)

1. The hub hides the needles' pivot: they look detached.
2. The figure on top of a strip changed unit from slot to slot.
3. Names at 11 px in three or four lines: widen the label, 12.5 px at least, two lines, the rest on hover and in the slot view.
4. "+16%" for percentage points.
5. "Boots -15% alacrity" touched its borders.
6. Phone: damage came after fifteen rows of gear; the same figures were shown twice.
7. The lower third is empty at 1920: the inspector and the table use it.
8. M and S keys unexplained: "Without it" on hover, and in the slot view as a full button.
9. Effective hit points without their skull: always "at R6".
10. The start page's plug drawing says nothing: gone.
11. Text in the page's grey on grey was tiring: body text 13.5 px at least, contrast 7:1 for names and figures.

## Pages

Same system everywhere: header with the four places (Workbench, Library, Game data, How it works) and Improve; footer line unchanged. One width and one left edge for every page but the workbench: the header's
contents, the page's column and the footer are 1440 px at most, centred, with 24 px gutters (12 px on a phone); `--wide` and `--gut` in `shell.css`. The workbench alone takes the whole screen. The library is a table that opens a build on the desk. Game data
is a searchable table per kind with the item's lines read as on a strip and "Try it on my build". "How it works" is the inspector written large: formulas with their symbols, parameters, what is
not counted, how far it was checked.
