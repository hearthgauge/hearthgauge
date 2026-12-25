# The Character tab

Contract of the data: `docs/editor.md` (view `character`). Hand-made answer for tests: `tests/web/fixtures/bench-character.json`
(`options` is in an answer only with `ask.feat`; the fixture holds it so that the feats part can be tested).

## Files

| File | Holds | Words (`web/src/i18n/`) | Style |
|---|---|---|---|
| `index.js` | the tab: list of parts, loading, the question to the server | `en.bench.character.json` | `kit.css` |
| `kit.js` | shared controls and the client of the view | (same) | `kit.css` |
| `changes.js` | the count of changes against the character as opened | `desk.ch.change.*` in `en.bench.json` | |
| `basics.js` | Basics | `en.bench.character-basics.json` | `basics.css` |
| `lives.js` | Past lives | `en.bench.character-lives.json` | `lives.css` |
| `feats.js` | Feats | `en.bench.character-feats.json` | `feats.css` |
| `trees.js` | Enhancements, Destinies, Reaper (`api.key`) | `en.bench.character-trees.json` | `trees.css` |
| `skills.js` | Skills | `en.bench.character-skills.json` | `skills.css` |

The words and the style sheet of a part are loaded by `index.js` with its module: a part does nothing about it. Keys start
with `desk.ch.<file>.` (`desk.ch.trees.points`), are unique across all dictionaries, and are written in full as `'desk....'`
strings in the code (the page test looks them up; a key built from pieces must have all its values in the dictionary).
Each module is at most 14 KB gzip (`tests/web/desk_character.test.mjs`). Scope CSS under `.ch-part` or your own `ch-<...>`
classes; no inline style (CSP), colours from the tokens of `shell.css`.

## A part

```js
import { h, t, picker, stepper, budgetBar, problemList, waiting } from './kit.js';

export default function createPart() {          // one instance per part key and build; local state lives here
  return {
    view(api) { return h('div', null, h('h3', null, t('desk.ch.part.feats')), waiting(api), problemList(api)); },   // required
    mount(node, api) {},                        // optional, once: listeners on the part's own node
    ask(api) { return null; },                  // optional: what to add to the question of the view, e.g. {trees: ['Kensei']}
  };
}
```

`view` returns one vdom node (`web/src/vdom.js`) and is called on every change while the part is shown; it must work while
`api.data` and `api.value` are null. The whole part is redrawn: give every control a unique `data-k` starting with `ch:` (or
`<part>:`) so that the focus survives, and keep anything else (open slot, search text) in the closure of `createPart`.
Listen with `on...` attributes of `h()` or in `mount`. Do not use the attributes the page itself listens to (`data-act`,
`data-tab`, `data-open`, `data-explain`, `data-stat`, `data-show`, `data-toggle`, `data-cond`, `data-without`, `data-sec`).
Keys 1 to 9 and Ctrl+Z are the page's (not inside a field); stop the propagation of an `Escape` you use.

## `api`

| Field | What |
|---|---|
| `key` | the part shown: `basics`, `lives`, `feats`, `enhancements`, `destinies`, `reaper`, `skills` |
| `value` | the Character on screen: the changed one at once after a click, else the one as opened. Null until first known. Never edit it in place |
| `base` | the Character as opened, or null |
| | A Character read from a build that does not say may hold null `scores`, `skills` (library builds), `points` or `alignment` |
| `data` | the last answer of the view (`bench-character`), or null. It may be of the character before the last click: draw what was clicked from `value`, the rules, costs and lists from `data` |
| `stale` | true while `data` is older than `value` (the server's answer wins when it comes) |
| `error` | the text of a failed question, or ''; `retry()` asks again |
| `busy` | an `edit` is pending |
| `removed` | what the last `edit` took out (`[{what, label, why}]`); `problemList` shows it |
| `doc` | the state document of the workbench (figures, warnings) |
| `store` | the workbench store |
| `set(patch)` | **the way to change the character**: the keys given replace those of the character (`api.set({level: 30, classes})`). Undoable; back to the character as opened is no change |
| `change(fn)` | `fn` edits a deep copy of the whole character, which is then set |
| `edit(ask)` | the server does the change: `{fix: true}`, `{take: {tree, id, pick}}`, `{draft: {race, classes, level, style, account}}`. Sets the answered character; resolves with the answer, or null |
| `ask(channel, ask)` | a question of the part: `api.ask('slot', {feat: {level, slot}})` resolves with the answer, or **null when a newer question of the same channel was asked**; rejects on error. Sent for the character on screen |
| `load(name)` | a file of `web/data` (`data/load.js`): `api.load('ref-tree-kensei.json')`; rejects with `.missing` when the copy has no game data |
| `refresh()` | draw again after a change of local state |
| `say(text)` | to the screen reader |
| `show(key)` | another part |
| `go(where)` | to the slot, tree element or part a finding names |
| `t(key, params)` | the dictionary |

How a part says it waits: `waiting(api)` (a line "Reading the character.", or the error with "Try again"; null once there is an
answer). While `api.stale`, keep showing `data`; disable nothing because of it. While a question of your own is pending, say
so where its answer will appear (`t('desk.ch.wait')`).

## `kit.js`

- `stepper({k, label, value, min, max, step, onChange, format, note})`: a number between a minus and a plus key.
- `picker({k, label, options: [{name, ok, why, note}], value, onPick, state, empty})`: search field and list; arrows move,
  Escape clears. `state` is `{q: ''}` kept by the part. A choice with `ok: false` says why and can still be taken.
- `problemList(api, part = api.key)`: the rules broken there (`data.problems` by `where.part`), each a key to its place
  (`api.go(where)`), "Remove what no longer fits" (what it would remove first: `api.previewFix()`, `api.preview`) and what it
  removed. `null` as part lists all; returns null when there is nothing.
- `isPlanned(problem, value, base)`: the finding only comes from looking below the planned level; listed apart, not as broken.
- `focusKey(k, ...)`: after `api.refresh()`, puts the focus on the first of these `data-k` in the shown part; for a control
  that leaves with what it did (the choices of a tree element, the removal preview).
- `paras(text)`: the text of the game data as paragraphs, the line breaks of the source joined.
- `budgetBar({label, spent, of})`, `waiting(api)`, `copy(value)`, `matches(name, query)`, `h`, `t`.

## In a test

Build the api by hand: `{key: 'feats', part: 'feats', t, data: fixture, value: fixture.value, removed: [], busy: false, set() {}, ...}` and
read `part.view(api)` with `toHTML` or `walk`. Set the words with `setDictionary` (see `tests/web/desk_character.test.mjs`).
