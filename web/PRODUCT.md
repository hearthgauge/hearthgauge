# Product: Hearthgauge

## What it is

A free, no-account web tool for players of Dungeons & Dragons Online. A player drops the build file exported by DDO Builder (a `.DDOBuild` file) or opens a sample, or searches a library of community builds, forum threads and documents. A result answers four questions on one screen:

- **How hard does it hit?** A relative index (never DPS), placed among the library builds of the same style: the lower, middle or upper third, or two or three thirds when the build's own range crosses their edges. The uncertainty is hatched. A style with 2 to 4 library builds is drawn without a verdict ("Only 3 to compare with", the library marks and this build, no third); one build or none, or library figures of another version of the model, gives no placement: the answer says "Not placed yet" and why (how few builds there are, or that no comparison exists for this version of the figures). A multiple of a reference build is never shown.
- **Does it follow the rules?** One statement: "N rules broken" (counting every finding, however the lines are grouped), or "N points to check" when there are remarks and no error ("3 points to check": never "No rule broken" above a remark), or "No rule broken" when there is nothing to say, or "Not checked". Findings of one kind are one line; internal ids inside them are made readable; what the check assumed, or only noted, is folded under it.
- **How does it level solo?** An estimate over levels 1 to 36, every level played by one player alone on Reaper 1 (owner decision of 2026-12-23: never read on Elite or below) (a second request, a few seconds; a frame of the chart holds the place while it runs), with the weakest and strongest stretch and what holds it back, and a key under the chart for the marks that are drawn.
- **How far does it solo in Reaper?** One statement: the range on the game's 1 to 10 skull scale (R1 to R10) or "Below R1", and one line under it with the most likely skull and the margin ("At the very most R3, if our margin of 3 skulls all goes its way" under Below R1). A role the model never compared with player reports (evidence D) gets a step of the scale, "R1 to R3", "R4 to R6" or "R7 or more", with the line "A rough step on the scale". Never a bare skull.

Every figure carries a badge (Verified rule, Estimate, Rough guess) and an evidence word: exact, modelled, estimate or rough. The letters E, M, C and D are the same marks as the service and the local tool print them; the page says how word and letter relate where the letters are still shown (the legend under "All the figures", the tooltip, the method page). The player can also compare two builds ("What if?") and get a link and a forum text to share the result.

## For whom

DDO players who already plan in DDO Builder and want a second opinion on a build they have, often before they post it on the official forum, r/DDO or a Discord. They know the game's words (Reaper, skulls, melee, caster, enhancements). They distrust tools that claim exact DPS.

## The one job of each surface

| Surface | Job | Primary action |
|---|---|---|
| `/` empty | Say what the tool does and take a file | Drop or choose a `.DDOBuild` file (secondary: open a sample, search the library) |
| `/` result | Answer the four questions, each in words with one drawing | Compare with another build (secondary: share) |
| `/` compare | Say whether a change moved the build, without naming a winner when the ranges overlap | Analyse another build |
| `/r/<id>` | Read a shared result | Analyse your own build |
| `/method` | Explain what the numbers are based on and how far they were checked | Back to the tool |
| `/kb` | Search builds, forum threads and documents; a build row says where it stands in its style, how it levels and how far it solos; no rank | Open a build page (secondary: the original post) |
| `/build/<id>` | The same four answers for one library build, who wrote it, who it suits, the way to the original | Open the original (secondary: similar builds) |
| `/sources` | Say where each fact comes from and what we do and do not do with it | Back to the library |
| `/calibration` | Say how far the estimates were compared with posted parses, and the limit | Back to the library |
| `/improve` | Ask players what no source settles, take a report on a number, list what their answers changed | Answer a question |
| Legal pages | Privacy, terms, takedown (including removal by author), credits | none |

## Invariants (from the claims registry and the v1 plan; changed by the owner on 2026-12-23)

- No number without its badge and evidence word (the letter behind it stays in the API and the local tool).
- Never more certain than the data: a Reaper band is a range with its margin, or says that the margin is not known; a placement among library builds is a third (or two or three), drawn with its uncertainty hatched.
- Placement among library builds of the same style is allowed (decision of 2026-12-23, replacing "groups, not ranks"). Never "best", "#1", a position number or a tier list; builds of different styles are never put on one scale.
- The damage index and the leveling estimate are shown. Leveling is a Rough guess (word rough, letter D) until its checks pass.
- One general note, in the footer: no caveat strip, no list of what the tool cannot judge, no seal, no prominent warning. What a figure rests on is behind its word; what is out of date is in "All the figures" with the data stamp.
- The band badge comes from `config/claims.json`; privacy sentences from `config/policy.json`. The front end never retypes them.
- Credit to DDO Builder and its author, the non-affiliation line and the takedown contact on every page.
- No third-party resource except the Cloudflare verification widget, loaded only when an upload needs it.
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
| Relative index, "0.15 times our reference" | DPS, model units | No unit that invites comparison with a parse |
| This is not what I see in game | Report a bug | The reader's words |

Never write: best, optimal, perfect, meilleur, parfait, #1, n°1, top build, tier list, gate, model units, Measured. A build is never "better" than another; it is in a higher third of its style, or in the same third. (Comparing two versions of one build still says "same group" when their ranges overlap: that sentence is the compare view's, not the library's.) The evidence kinds "Simulated" and "Claimed by the author" of the first release are not shown any more: the evidence words (exact, modelled, estimate, rough) say what a figure rests on.
