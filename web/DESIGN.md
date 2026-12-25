# Design: Hearthgauge

Chosen on 2026-11-25 by the owner from three competing directions, judged by three lenses (player, art director, accessibility and honesty): **the assay sheet**, with the layout and action hierarchy of the "instrument" direction. Mockups and jury notes live outside the repo (throwaway).

## Concept

A result reads like an assay sheet: a ruled document with a header block (build, race and classes, how it was assessed), four questions with their answers, a measured scale, and a mark struck next to every figure. The marks are the evidence words exact, modelled, estimate and rough (the letters E, M, C and D in the API and the local tool), set as small punches with an icon shape: every figure carries its mark, the honest equivalent of a hallmark. The signature is the Reaper scale: ten ruled cells R1 to R10, the estimated range hatched under an inked bracket. A rough guess is hatched, never filled; a position without a known margin is dotted; a result under R1 points off the scale. The scale is drawn from the report, never from a constant, and its text twin is the statement ("R3 to R7", or "Below R1").

The metaphor stays in the drawing. Headings, buttons and captions use the players' words (Reaper solo reach, rule check, compare), never "assay", "specimen" or "hallmark".

## Direction

- **Matter:** warm paper on a desk in the light theme, ink on slate in the dark theme. Hairline rules, one double-ruled frame per sheet, hatching made with CSS gradients (no SVG pattern, no noise filter).
- **Colour** (tokens in `src/styles.css`): ink `--fg`, paper `--card`, desk `--bg`, second paper `--drop`, soft ink `--muted`, one oxide red `--err` for the placement mark and errors, focus blue `--accent`. Badge inks `--badge-verified`, `--badge-estimate`, `--badge-guess`. Every text pair is AA in both themes (a test reads the tokens).
- **Type:** Source Serif 4 400 for headings, the build name and the Reaper reading (one weight: hierarchy comes from size); IBM Plex Sans 400 and 600 for text; IBM Plex Mono 500 for figures, captions and buttons; Cinzel 700 for the wordmark only. All self-hosted, latin subset, OFL licences in `src/fonts/`, 97 KB in total. The three faces of the first screen (serif 400, sans 400, mono 500) are preloaded and use `font-display: optional`: no swap after the first paint, so no layout shift (measured CLS 0 with fonts delayed 2.5 s). Sans 600 and Cinzel use `swap` (small, rare, no height change).
- **Scale:** 12 (captions, mono caps) / 14 (notes) / 16 (body) / 18 (lead) / 22 (section results) / 28 (build name) / 32 to 46 (H1) / 40 to 64 (Reaper reading).
- **Start page:** the drop box, the samples and a search box that goes to the library. Batch 2 dropped the example result that stood beside the box (see the batch 2 section).
- **Grid:** content max 74 rem; home in two columns (5:7) from 64 rem, verdict sheet in two columns (7:5); 16 px gutters on phones.
- **Shape:** square corners (2 px), rules instead of shadows inside the sheet, one soft shadow under the sheet.

## Motion (work app: no motion without a function)

- **Result:** the marks strike in (scale 1.5 to 1, 260 ms, 40 ms stagger), the scale cells fill left to right, the bracket draws over the range; total under 700 ms. 
- **State changes:** the intake gives way to the result through a same-document View Transition when the browser has it (out 200 ms, in 350 ms), else instantly.
- **Feedback:** buttons fill with ink on hover (180 ms), links thicken their underline, rows shift 2 px; every hover has a `:focus-visible` twin; focus changes are instant.
- **Long task:** a thin ink line runs under the status text while an analysis runs; nothing else idles.
- **Reduced motion:** no transform; marks and cells appear at once.
- **Not used, decided:** no loader (the tool must be immediate), no idle animation, no Lenis, GSAP or scroll sequences, no marquee, no kinetic type, no WebGL (a work tool on a strict CSP; nothing to show in 3D).

## Decisions

| Topic | Decision |
|---|---|
| Language | English only. |
| Themes | Light and dark, both designed and AA, light by default whatever the system says (owner, 2026-12-24). The key in the header turns dark on and the browser keeps the choice (`src/theme.js`). |
| Analytics | None in the front end (the server-side daily count is described on the privacy page). |
| Print | `@media print` hides the header, actions, drop zones and footer navigation; keeps the sheet and the data stamps. |
| Offline | No service worker. |
| Shared element | Not applicable (no list leading to detail pages). |
| Loader | No. |
| WebGL | No. |
| Stack | Static HTML, vanilla ES modules, no build step (unchanged). |
| Indexing | The start page and the method and legal pages are indexable; shared results are `noindex`. |

## Requirements adapted for a work app

Not applicable: Lenis, ScrollTrigger, marquee, kinetic type, loader, idle motion, explaining sequence. Adapted: "hero entry" is the result's arrival; the signature moment is the scale filling in.

## Impeccable exceptions

- `repeating-stripes-gradient` (advisory): the hatching on the Reaper scale is data, not decoration. Hatched cells are the estimated range; the pattern is the shape cue that keeps the meaning readable without colour. Kept on purpose.

## Decisions taken after the distill and copy reviews (2026-11-25)

- (Superseded on 2026-12-23: the caveat strip and the seal are gone, see "Release batch 2".)
- The footer is one line (what the site is, whose data, who to write to) and two links, About and Privacy, the same on every page (`footer_html`, tested). A legal or caution sentence is said once: on About or Privacy, or in one sentence next to the button it concerns (upload, share).
- Generated samples say so on the result ("Generated sample, not a player's build"); a what-if pair is one quiet line under the samples, not a sample of its own.
- Phones: the drop zone stays before the samples (primary action first); trying samples first did not help the phone persona and the critic read it as a regression (pass 5).
- Identical rows in the details table collapse into one "All fights" row; the three "your file does not give ..." notes collapse into one.

## Sources, Calibration (Release 0, lot D)

- Sources and Calibration are legal-style text pages (`policy/legal/*.md`), rendered by `scripts/build_pages.py`; tables use the shared `.scroll` wrapper. The library page they once called "Browse" is described below.

## Release batch 2 (2026-12-23): four questions, drawings, the library

Owner decisions, not reopened: the paper-sheet look stays; no prominent warning, one footer line instead; a result places a build among library builds of its style, with the uncertainty hatched; the evidence marks stay behind each figure, as the words exact, modelled, estimate and rough (the letters E, M, C, D are what the API and the local tool print, and the page says how they relate).

**Four questions.** The sheet has no numbered sections. Each answer (`.ans`) is a question (`h3.q`), one answer in words (`.answer`, serif, with its badge and evidence word), one drawing and one line that says what it means (`.say`). The question order is fixed: How hard does it hit? Does it follow the rules? How does it level solo? How far does it solo in Reaper? On a wide screen the sheet has two columns (hit and level; rules and Reaper), on a phone one column in the order hit, level, rules, Reaper; a build page uses the same columns. A build the model does not rate gets "How strong is it? Not rated" and the rules answer only. Everything else (the relative index, survivability, confidence, the evidence legend, the data stamps and the out-of-date note) is folded under "All the figures". The panel has no scenario table and no raw engine warnings: the Reaper answer already says what the scenarios would add. A result is a step of the browser history (`/#result`, or `/?example=<id>` for an example, so that it can be bookmarked): Back returns to the start page, and so does the page's own button.

**Drawings.** All are SVG drawn from the report or the export, never from a constant, and each has its words next to it.
- *Placement strip* (`answers.js stripNode`): one tick per library build of the style on a logarithmic axis, this build as the tall mark, its range hatched (the same hatching as the Reaper scale), the words above ("Middle third").
- *Level bars*: 36 bars, one per level; a hidden level is a gap, a level under 50 is marked, levels past the file are pale; the table by level is folded below.
- *Reaper scale*: unchanged (ten cells, hatched range, dotted cell when no margin is known, a mark off the scale below R1).
- *Library row mini-range* (`kb.js miniNode`): the same mark and range, 100 by 20, on the axis of the style.

**Library (`/kb`).** One list with rules between rows, no cards. Three tabs (builds, forum threads, documents), one search box, filters that fit the tab, and the whole state in the address so that a search can be shared. A build row reads: name (link to its page), style, damage in its style (mini-range), leveling, Reaper solo, the update it was written for (or the month), author. Damage is sorted only inside one style; across styles it would compare unlike numbers. A thread or a document is our own short summary and a link.

**Build page (`/build/<id>`).** The name, who wrote it, the way to the original (the primary button), our summary and who it suits, then the same answers as a result, similar builds. No copy of a third-party page.

**Removed in this batch, with the reason.**
- The caveat strip and the "What this tool cannot judge" card: the general note is the footer line (owner decision).
- The seal and the "Experimental" tag: a warning stamped on a result; the word rough and the Rough guess badge say it.
- Numbered sections and the headline reading of the Reaper band: replaced by the four questions.
- The "Where it comes from" block, the freshness sentences and the copy date: the author line and the update it was written for sit under the name; what is out of date is in "All the figures".
- Groups, group headings, categories, the evidence kinds (Simulated, Claimed by the author) and the "current balance" default: replaced by the placement in thirds and the "Since Update 81.4" switch (off by default).
- The "paste a link" field: the importer takes a file only (the 422 `link_not_supported` text stays for a file whose content is a link).
- The example result on the start page and its CSS (`.scale-example`, `.scale-legend`, `.sw-*`): dead.

## Improve (batch 3)

- One question at a time on a sheet, the open ones in a list beside it: a wall of 30 forms is never answered. The next question comes by itself after a send.
- "Not sure" is not an option on screen: Skip says it, and one control less is shown.
- The page never shows the value the engine uses nor what others answered. Not even a count: people copy what they see.
- The Corrections page is gone: what players changed is listed here, and `/corrections` redirects.
