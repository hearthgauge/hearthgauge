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
| `address.js` | the changes in the address (`?example=` or `?build=`, plus `&v=`), gear comparison |
| `format.js` | every figure and difference the page writes |
| `ui.js` | `h`, `table`, `segments`, `lamp`/`lamps`, `ev`, `link`, `mark`, slot names |
| `inspect.js` | "How it is made": `explain(doc, target)` and its history |
| `gauge.js`, `head.js`, `strips.js`, `open.js` | gauge; DPS, versions, key figures, conditions; gear strips; open dialog (loaded when first needed) |
| `fold.js` | the folded head (one line of 56 px, the gear as one row of 64 px), loaded with the first build: laid over the page once the full head is scrolled away, or in its place with "Fold the desk" (kept by the tab). On a phone, one line of 48 px. CSS variable `--stick` is the height it covers. It also holds what moves the focus and the scroll: the section of a bottom-bar key starts at the top, a control that leaves hands the focus on, a slot opened from a strip and an explanation asked from the keyboard take the focus, and Escape or Back gives it back |
| `slot/words.js` | the name of a stored gear set and what is said about it (Slot and Leveling tabs) |
| `registry.js`, `tabs/` | the tabs; `tabs/overview.js` (the first one) also holds the report of the build (`reportFor`) |
| `share.js`, `overview.css` | the "Share or save" dialog of the header, loaded when first opened |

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
45 KB gzip for what loads first (`tests/web/desk_page.test.mjs`), about 1.5 KB of it free. `ORDER` in `registry.js`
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

`doc`, `work` (`{gear, conditions, engine}`: gear null means as opened, conditions hold only what differs),
`gear` (whole gear of the working version), `source`, `status` (`idle`, `computing`, `slow`), `error`, `slots`,
`versions`, `pin`, `label`, `docOf(label)`, `canUndo`, `canRedo`, `changed`.
Changes (each one undoable): `setGear(gear)`, `setSlot(slot, {item, augments} | null)`, `without(slot)`,
`setConditions(patch)`, `setToggle(name, on)`, `setEngine(value)`, `undo`, `redo`, `reset`, `keep`, `drop(label)`,
`show(label)`, `setPin(label)`, `retry`.
`open(source, restore)` keeps the build on screen, with its changes, until the new one has answered; a refused one
leaves it there with `error` set.
`query(view, extra, {signal})` asks another view (`rank`, `fight`, `survival`, `export`) for the working version and
resolves with its document. These slow views run one at a time, after one another; the caller drops an answer it no
longer wants (compare `store.work` before and after).

## Tests

`node --test tests/web/desk_*.test.mjs` (a few seconds). The page is also in `tests/web/test_web_pages.py`.
Run it with the engine: `python tools/site_dev.py --port 4511`, then `/bench?example=sample-1`.
