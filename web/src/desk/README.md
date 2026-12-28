# The desk: the workbench page (`/bench`)

`web/bench.html`, `web/src/desk.css`, the modules here and `web/src/i18n/en.bench.json`. Design: `web/DESIGN-2.md`.
Data: `docs/bench.md` (`POST /v1/bench`). Static files, ES modules, strict CSP: no inline style or script, no
`style` attribute, no `innerHTML`; text from data is set as text.

## Modules

| Module | Holds |
|---|---|
| `app.js` | boot, painting the regions, events, the tab's storage and the address. The only module that needs a browser to load. |
| `session.js` | what the tab keeps of each build, filed under the build's identity (a file: name and bytes); a file handed by the start page waits apart until the server has read it |
| `state.js` | `createStore`: build, working version, pinned and kept versions, undo and redo, the requests |
| `client.js` | `createClient`, `benchBody`: `POST /v1/bench` with the pass, a job polled when the answer is long |
| `address.js` | defaults and canonical form of a version (conditions, gear), the address of a build |
| `encode.js` | what an address, a link, the tab or a saved build says of a version, read back as untrusted (`cleanWork`); loaded at the first change |
| `format.js` | every figure and difference the page writes |
| `ui.js` | `h`, `table`, `segments`, `lamp`/`lamps`, `ev`, `link`, `mark`, slot names |
| `inspect.js`, `explain.js` | "How it is made": `explain(doc, target)` and its history; the DPS in the first, every other explanation and the ledger in the second (`loadMore()`, loaded after the first paint) |
| `gauge.js`, `head.js`, `strips.js`, `open.js` | gauge; DPS, versions at rest, key figures, conditions; gear strips; open dialog (loaded when first needed) |
| `since.js` | once something changed: what moved, the versions and their keys; loaded then |
| `history.js` | Back and Forward, a file handed by the start page; loaded then |
| `place.js`, `buffs/`, `improve/`, `compare/`, `keep/`, `pick/` | the places, see "Places" |
| `keys.js` | the keyboard: undo and redo, arrows on the tabs and strips, digits, Escape; loaded with the first build |
| `fold.js` | the folded head (one line of 56 px, the gear as one row of 64 px), loaded with the first build: laid over the page once the full head is scrolled away, or in its place with "Fold the desk" (kept by the tab). On a phone, one line of 48 px. CSS variable `--stick` is the height it covers. It also holds what moves the focus and the scroll: the section of a bottom-bar key starts at the top, a control that leaves hands the focus on, a slot opened from a strip and an explanation asked from the keyboard take the focus, and Escape or Back gives it back |
| `slot/words.js` | the name of a stored gear set and what is said about it (Slot and Leveling tabs) |
| `registry.js`, `tabs/` | the tabs; `tabs/overview.js` (the first one) also holds the report of the build (`reportFor`) |
| `character/` | the Character tab (second): its parts and shared controls, see `character/README.md`; `character/changes.js` counts the character changes for the head |
| `link.js`, `conditions.js` | loaded when needed: links that carry a changed or new character (deflated, after `#w=`), the new build (`/bench?new`, `#new`); the body of the conditions bar |
| `share.js`, `overview.css` | the "Share or save" dialog of the header, loaded when first opened |
| `text/` | loaded with `share.js`: the text for others (Markdown, BBCode, plain; summary or full build), its escaping and the 2,000-character cut; `text.css`, `en.bench.text.json` (`desk.tx.`). `link.js` `carry` packs an opened file (and every short link) as a new build, after `carriedConditions` has priced the copy (`store.priceAs`): the stances of the source are switched on in it, and no link is given when the figures differ. Whoever opens one gets its gear and conditions as the build as opened (`source.gear`, `source.opened`) |
| `compare/diff.js` | what differs between two builds, pure; the tab is `compare/index.js`. `ctx.open(source, {resume, pick})` swaps the two or opens the second with its changes |

## A tab is one module

```js
import { registerTab } from '../registry.js';
import { h } from '../ui.js';

registerTab({
  key: 'survival', label: 'desk.tab.survival',        // a dictionary key
  mount(node, ctx) { this.node = node; this.update(ctx); },
  update(ctx) { if (ctx.doc) ctx.render(this.node, h('div', null, '...')); },
});
```

`tabs/index.js` names every tab. All but Damage are registered with `lazyTab(key, () => import('./key.js'))`, so a
tab weighs nothing until it is shown: replace the stub in its file and keep the line. The page's script budget is
45 KB gzip for what loads first (`tests/web/desk_page.test.mjs`), about 2.5 KB of it free: new code goes in a lazy module. `ORDER` in `registry.js`
sets the order; keys 1 to 9 show the tabs. `update` is called on every change while the tab is shown.

### `ctx`

| Field | What |
|---|---|
| `doc` | the state document of the working version (the last good one), or null |
| `pinned`, `pinLabel` | the pinned version under the same conditions (null while computing), and `A` to `E` |
| `store` | see below |
| `selected` | the slot of the last strip opened (`Goggles`, `Filigrees`), or `''` |
| `stat` | the stat key asked for by "Show it in Stats" or a `data-stat` element, or `''` |
| `target` | what the inspector explains now |
| `service` | `{apiBase, passes, site, policy}`, for the routes other than `/v1/bench` |
| `explain(target)` | drives the inspector: `dps`, `figure:<key>`, `row:<id>`, `group:<key>`, `chain:<i>`, `stat:<key>`, `defence:<key>` |
| `openSlot(slot)` | selects a slot and shows the Slot tab |
| `closeSlot()`, `takeFocus()`, `point(target)` | from the slot view back to its strip (Escape, "Back to gear"); true once after a slot was asked for from outside its tab; the inspector follows without moving the reader |
| `render(node, content)` | replaces what a node holds with vdom nodes, the focus kept by `data-k` |
| `refresh()` | paints the open tab again (for a tab's own local state) |
| `t(key, params)` | dictionary; add a tab's words to `i18n/en.bench.json` under `desk.` |
| `helpers` | `num`, `dps`, `short`, `value`, `signed`, `change(now, before, {kind:'dps'} or {unit})`, `share`, `evidence`, `tidy`, `table({columns, rows, caption, cls, foot})`, `segments(lines, {flat})`, `lamp(socket)`, `lamps(sockets)`, `ev(letter)`, `link(target, children)`, `mark(state)`, `slotLabel`, `stateWord` |

Elements the page already listens to, anywhere (a tab needs no listener for them): `data-explain="<target>"`,
`data-open="<slot>"`, `data-without="<slot>"`, `data-stat="<key>"`, `data-tab="<key>"`, `data-show="<label>"`.
Give each control a unique `data-k` so that focus survives a repaint. For other events use a listener on `node`.

### `store`

`doc`, `work` (`{gear, character, conditions, engine}` plus `pick`, `aims` and `other` when they say something: gear and character null mean as opened, conditions hold only what differs),
`gear` (whole gear of the working version), `source`, `status` (`idle`, `computing`, `slow`), `error`, `slots`,
`versions`, `pin`, `label`, `docOf(label)`, `canUndo`, `canRedo`, `changed`.
Changes (each one undoable, `setAims` and `setOther` apart: they change no figure of the build and every step of the history carries the present ones): `setGear(gear)`, `setSlot(slot, {item, augments} | null)`, `without(slot)`,
`setConditions(patch)` (also `buffs`, `debuffs`, `guild_level`, `foe`, `bonus`), `setToggle(name, on)`, `setEngine(value)`, `setCharacter(patch)`, `setPick(pick)`, `setAims(patch)`, `setOther(source, over)`, `undo`, `redo`, `reset`, `keep`, `drop(label)`,
`show(label)`, `setPin(label)`, `retry`. `slots.status` is `wait` (with `ahead`, the place of the scan in the server's line), `ok` or
`unavailable`; a change, and a slow view the reader asks for while the scan is still in line, take the scan out. Quick views never wait for the slow ones (`SLOW` in `client.js`; a job is followed in `line.js`).
`open(source, restore)` keeps the build on screen, with its changes, until the new one has answered; a refused one
leaves it there with `error` set.
`query(view, extra, {signal})` asks another view (`rank`, `fight`, `survival`, `export`) for the working version and
resolves with its document. These slow views run one at a time, after one another; the caller drops an answer it no
longer wants (compare `store.work` before and after).

## Places

A place is a part of its own: a folder here with `index.js`, `<name>.css` and `i18n/en.bench.<name>.json`, nothing of it in
the first load. Words start with a prefix of their own (`desk.bf.`, `desk.im.`, `desk.cp.`, `desk.kp.`, `desk.pk.`; no key
twice in any `en.bench*.json`); the words shown before a place is loaded (its key, its title) are in `en.bench.json`.
`render(node, content)` keeps the focus by `data-k`. Each place listens to its own node; the page's global listeners
(`data-explain`, `data-open`, `data-tab`, ...) work there too, except inside a dialog for what is behind it.

`ctx` of a place is the tab `ctx` above plus `say(text)` (screen reader), `open(source, opts)` (opens another build, as the open
dialog does) and `service` (`{apiBase, passes, site, policy, client}`).

| Place | Opened by | Receives | Changes the work with | Waits by |
|---|---|---|---|---|
| `buffs/` | "Buffs and target" on the Conditions bar (`data-place="buffs"`); a modal dialog, with the folded list of clickies (`doc.clickies`) at its end; choices in a row are one change (`model.js` `batcher`) | `mount(body, ctx)` once, `update(body, ctx)` at every change while open. Listings: `ctx.doc.conditions.buffs`, `.debuffs`, `.guild`, `.bonus_stats`, `.bonus_types`, `.notes` | `store.setConditions({buffs, debuffs, guild_level, foe, bonus})`: each key replaces; empty or null removes it. `store.work.conditions` holds what was chosen | a line `role="status"` with `t('desk.computing')` while `store.status === 'slow'`; `store.error` when a choice was refused (the version is then put back) |
| `improve/` | "Improve slot by slot" by the gear title and in the Slot tab; a panel above the strips, Escape or Close hides it | `mount(body, ctx)`, `update(body, ctx)` | `store.setSlot(slot, entry)` (one undo per step), `store.setAims({locks, bans, keep: [{stat, min}], goal, own, no_raid})`, read `store.aims`; `store.query('rank', {rank}, {signal})` | says the slot, what changed and the figure; keeps a Stop key. Hidden is not stopped: the run goes on until stopped or finished |
| `compare/` | the Compare tab (`#tab-compare`) | a tab: `registerTab` with `mount(node, ctx)`, `update(ctx)` | `store.setOther(source, {name, gear, character, engine, pick})`, `setOther(null)`; `source` as for `open`: `{kind: 'file', name, bytes}`, `{kind: 'library' or 'example', id}`, `{kind: 'new', nid, character, engine}`. Read `store.other` (with `.source`) | `await store.priceOther({signal})`: the second build's state document under the same conditions (its switches apart), cached; says `t('desk.computing')` meanwhile, shows the error's words when it rejects. Call it again from `update`: a change of conditions prices it anew |
| `keep/` | `#keep-build` in the header, loaded after the first build | `mount(button, ctx)` once: `ctx.named(name)` puts the kept name in the header and tab title, a bar under the header says when this tab does not save; it writes the two spans of the key (keep `aria-label` whole) and owns its dialog (name, folder, the switch of the automatic save, what to do after another tab saved). `openKept(id)` for `/bench?kept=<id>[&with=<id>]`: `{source, work, versions, pin, other, tab}` or null | reads `store.source`, `store.work`, `store.versions`, `store.pin`, `store.other`, `ctx.doc` for the figures | the key's own word ("Saving", "Saved") |
| `pick/` | by itself, above the figures, only when `doc.build.contents` | `mount(node, ctx)` once, then `update(node, ctx)` at every change | `store.setPick({life, build, gear_set})`, read `store.work.pick` and `doc.build.contents.pick`. The changes of gear and character of the build left are dropped (undo returns) | the desk's own "computing". `/v1/report` (Overview, Leveling) takes no pick: it describes the file's active build |

`src/builds/`: `store.js` (IndexedDB `hearthgauge-builds`: builds, their files, the delete codes of short links with `keepLink`, `listLinks`, `forgetLink`), `record.js` (a record and the export file, read as untrusted), `keeper.js` (the automatic save; a record saved by another tab is never written over), `view.js`, `index.js`.

The page `/builds` is `web/builds.html` (written by `scripts/build_pages.py`: header and footer), `src/builds/index.js`,
`builds.css` and `i18n/en.builds.json` (static texts; load the rest as `tools/` does). A row opens with `/bench?kept=<id>`.

`improve/`: `run.js` (the two runs, pure), `view.js` (pure), `index.js` (state and events). Filling is applied as one
`setGear` when its last answer is in (also after a stop or a limit; not when the build changed meanwhile). Both runs call
`holdSlots(true, 'run')` while they run (each holder releases only its own hold); the round prices a candidate with view "state" only when there is a figure to keep. In the Slot tab,
`slot/own.js` (owned filter, shopping list keys) and `slot/mark.js` (the "owned" mark) are loaded with a pane, not with the tab.

For any part: `owned/has.js` (`await ownership()`, `await owns(name)`) and `shopping/want.js` (`await want(names, from)`).

## Links

`?v=` and `#w=` carry gear, character, conditions, fighting style, `pick`, the aims and a second build that is not a file.
`/bench?l=<id>` reads a short link: a new build packed like `#w=` (`{d, ch?, b, s?}`, `link.js` `readShort`).

## Tests

`node --test tests/web/desk_*.test.mjs` (a few seconds). The page is also in `tests/web/test_web_pages.py`.
Run it with the engine: `python tools/site_dev.py --port 4511`, then `/bench?example=sample-1`.
