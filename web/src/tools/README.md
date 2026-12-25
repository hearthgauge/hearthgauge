# Tools (`/tools`)

One page, one tool per address (`/tools?t=<key>`), one lazy module per tool. `index.js` lists the tools and their groups;
`app.js` is the page: it reads the address, fetches the module, its style sheet and its words, then calls `mount`.
Links between tools are plain links, so there is nothing to take down.

## A tool

| File | Holds |
|---|---|
| `src/tools/<key>.js` | `mount(node, ctx)`, and `erase()` if the tool keeps data outside `ctx.store` |
| `src/tools/<key>.css` | its styles, every selector under `.t-<key>` (the class `node` carries) |
| `src/i18n/en.tools.<key>.json` | its words, every key starting with `tools.<key>.` |

Rules of the tool (solver, sums, parser) go in pure modules without DOM, tested with `node --test`. Other files of a tool
are named `<key>-<what>.js`. Each tool stays within 14 KB gzip of code; each data file within 60 KB gzip.

## `mount(node, ctx)`

`node` is an empty section under the page's `h1` (the tool's name): start headings at `h2`. `mount` may be async; if it
throws, the page says the tool could not load.

| `ctx` | |
|---|---|
| `key` | the tool's key |
| `params` | `URLSearchParams` of the address, without `t` |
| `setParams(obj)` | writes the tool's state into the address (`replaceState`; empty values are left out) |
| `t(key, values)` | the words |
| `put(node, vnodes)` | replaces a node's content with `vdom.js` nodes; focus returns to the element with the same `data-k` |
| `say(text)` | announces to a screen reader |
| `changed()` | says that what the tool keeps changed outside `store`, so that the page offers or hides "Erase" (`store.save` does it itself) |
| `store.load(fallback)`, `store.save(value)` | the tool's one storage value (`tools.<key>`, through `src/storage.js`); `save` returns false when storage is full or blocked |
| `site` | `config/site.json` |

Published data is read with `load(name)` of `../data/load.js` (files of `web/data/`, absent from the public copy: the
error then has `missing`).

## What the player gives

It stays in the browser, is never sent, and is listed on the privacy page (`policy/legal/privacy.md`). A tool that keeps
anything has `keeps: true` in `index.js`: the page then shows "Erase what this tool keeps" once something is kept (under
`tools.<key>`, or as its module's `stored()` says), and the list of tools "Erase everything". Erasing calls the module's `erase()` if it has one, removes `tools.<key>`, and reloads the tool. A store too
large for local storage goes in IndexedDB, in one module, which `erase()` empties.

## A new tool

Add it to `GROUPS` and `TOOLS` in `index.js`, a row and a bar link in `tools.html`, its name and line
(`tools.name.<key>`, `tools.about.<key>`) in `en.tools.json`, and its three files; then run
`python3 web/scripts/build_pages.py`. `tests/web/tools_page.test.mjs` checks the rest.

## Written, not listed

`sagas.js` waits for saga lists we may publish (with their source and licence): without them the player would type every
saga. It is not in `index.js` or `tools.html`.
