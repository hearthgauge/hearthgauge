# Product: Hearthgauge

## What it is

A free, no-account companion for people who build Dungeons & Dragons Online characters (owner decision of 2026-12-24, `docs/companion.md`). A player opens a build (a `.DDOBuild` file, a library build or an example) on the workbench, changes it slot by slot, sees the Estimated DPS and every other figure move, and reads where each number comes from. The library helps to choose a build, the game data pages to look something up, and How it works says what the model assumes and leaves out.

The design is the desk (`web/DESIGN-2.md`), one hand on every page: the tokens, header, keys and footer of `web/src/shell.css`, no slogan, tables rather than cards.

## For whom

DDO players who already plan in DDO Builder and want to work on a build they have, often before they post it on the official forum, r/DDO or a Discord. They know the game's words (Reaper, skulls, melee, caster, enhancements). They distrust tools that claim exact DPS, so every figure shows its working.

## The one job of each surface

| Surface | Job | Primary action |
|---|---|---|
| `/` | Open a build in one gesture, and show on a small real piece of the workbench what one can do there (two stored documents of an example, one item apart) | Drop or choose a `.DDOBuild` file (also: search the library as you type, open an example) |
| `/bench` | Work on one build: gear, conditions, versions, undo; the Overview tab answers the four questions (how hard it hits, how it levels alone, whether it follows the rules, how far it solos in Reaper) | Change something and read what moved |
| `/kb` | Choose a build: a table with author, style, classes, level (written only below 36), damage placement inside its style (drawn and written, as on the build page), leveling, Reaper, update; search and filters are in the address | Open on the workbench (a build whose file we hold; else the row says why not) |
| `/build/<id>` | Who wrote it, our summary, its figures, its gear when we hold its file | Open on the workbench; the original next |
| `/data` | Look up items, augments, filigrees, sets, feats, trees, spells, monsters | Try it on my build |
| `/model` (How it works) | How a figure is made, every parameter with its evidence and source, what is not counted, how far it was checked, the sources (the former method, calibration and sources pages: their addresses redirect there) | Back to the workbench |
| `/r/<id>` | Read a shared result (links already shared keep working) | Open your own build |
| `/improve` | Ask players what no source settles, take a report on a number, list what their answers changed | Answer a question |
| Legal pages | Privacy, terms, takedown (including removal by author), credits | none |

The former result views of `/` moved: `/?example=<id>` and `/#result` go to `/bench` with the same build (`web/src/start.js`, `movedTo`).

## Invariants (changed by the owner on 2026-12-23 and 2026-12-24)

- The damage figure of the workbench is the **Estimated DPS**: the as-played figure of the model, three significant digits, with its range and its evidence word. It compares versions of a build under the same assumptions; it is said once that it is not a combat log. What the model does not count may be listed.
- A change is the difference between two states computed under the same conditions.
- A file is sent to the server again at each change and never stored; the tab keeps it; the changed build can be downloaded. Privacy sentences come from `config/policy.json` and the legal pages; the front end never retypes them.
- In the library and on a shared result the damage is a relative index, placed among library builds of the same style: a third (or two, or three), drawn with its uncertainty. Never "best", "#1", a position number or a tier list; builds of different styles are never put on one scale.
- Each figure leads to its explanation in one click; each explanation to its source or the parameter it rests on.
- Game data shown on the site carries the credit to DDO Builder and its author; the non-affiliation line and the takedown contact are on every page.
- One general note, in the footer: no caveat strip, no seal, no prominent warning.
- No third-party resource except the Cloudflare verification widget, loaded only when a request needs it.
- Third-party text (build names, authors, forum titles, summaries, quotes) is set as text, never as markup; only https links are followed.

## Tone

Plain, exact, a little warm. A player talking to a player, not a lab and not a game trailer.

## Glossary of tone (Release 0)

Words to use, and words to avoid. `tests/web/forbidden_words.test.mjs` scans the dictionaries, the pages, the library export and the legal texts for the forbidden words; the left-hand column is what to write instead.

| Say | Do not say | Why |
|---|---|---|
| Lower third, Middle third, Upper third, Too close to call | Rank, #1, top, tier list, best, a position number | A third says where a build stands among builds of its style, not that it is better |
| Among the 9 two-handed melee builds of the library | Among all builds | Only builds of the same style are put side by side |
| Builds like this one | Best alternatives | No order is implied |
| No rule broken, 2 rules broken, Not checked | Legal, valid, approved (alone) | Checked against DDO Builder rules, not tested in game; the word "legal" appears only as "under the rules we check" |
| Written for update 81.4 | Up to date, current meta | The author's own statement, dated |
| Estimated DPS (workbench); relative index (library, shared results) | A DPS without "Estimated", model units | A figure of the model is not a parse |
| This is not what I see in game | Report a bug | The reader's words |

Never write: best, accurate (as a claim), validated (as a claim), calibrated, optimal, perfect, meilleur, parfait, #1, n°1, top build, tier list, gate, model units, Measured. A build is never "better" than another; it is in a higher third of its style, or in the same third. (Comparing two versions of one build still says "same group" when their ranges overlap: that sentence is the compare view's, not the library's.) The evidence kinds "Simulated" and "Claimed by the author" of the first release are not shown any more: the evidence words (exact, modelled, estimate, rough) say what a figure rests on.
