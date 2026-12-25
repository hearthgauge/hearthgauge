# Shopping list (`/tools?t=shopping`)

| File | Holds |
|---|---|
| `store.js` | what is kept (localStorage `tools.shopping`) and `add`, the way in for another page |
| `plan.js` | pure: where each thing comes from, the route, the order of the run, the text to copy |
| `../tools/shopping.js` | the page: search (Enter adds the first result, arrows move, Escape clears), a pasted list (names not found are added only when picked), the example on an empty list |

## Handing gear to the list (workbench)

```js
const { add } = await import('../shopping/store.js');       // no DOM, loads storage.js, data/find.js, tools/index.js
const r = add(['Legendary Lantern of the Abyss', { name: 'Devotion +138', n: 2 }], 'My build');
// r = {added: 2, list: {id, name}, saved: true}
link.href = '/tools?t=shopping';
```

- Things are names as `web/data` writes them: items, augments, filigrees (a filigree's `" (rare)"` is ignored; accents,
  case and apostrophes do not matter). A name the data does not know is kept and listed under "Source not known".
- `n` is how many are wanted (default 1; a name given twice in one call adds up). A name already on the list keeps the
  larger count, so handing the same gear twice changes nothing.
- `from` is a short label kept with each thing and shown on its row.
- Third argument `{list: 'name'}` fills (or makes) that list and opens it; without it, the list last open.
- `saved: false` means storage is blocked or full: tell the player, the list was not kept.

## Known gaps

The workbench hands gear over (Slot tab and Improve); a library build and My items do not call `add`: there the player
searches or pastes names. A list cannot be shared by link or moved to another device other than as text, and the player cannot pick
another source than the one the route chose. Owned crafting ingredients (`/tools?t=crafting`) are a tick with no quantity
and are not read from a Trove import; a crafting plan cannot be shared by link.

## Already owned

The page asks `has(name)`: `ctx.has` when the Tools page gives one, else `has` of `../owned/store.js` when that module
exists (after its `ready()`, and again on its `onChange`). It may return a boolean or a promise of one. Owned things are listed apart and are not routed.

## Data

`web/data` items and augments (`o`: where it drops), filigrees, the quest names of `favor.json`, and `shopping-filigrees.json` (made by
`tools/shopping_data.py`; DDO Wiki, CC BY-SA 2.5). An augment or an item may name several quests in its drop text: the
route picks one and shows the others.

From a page that knows what the player owns: `want.js`, `await want(names, from)` leaves the owned ones out.
