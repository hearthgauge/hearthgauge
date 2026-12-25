// The tools of /tools: which exist, in which group, and what each keeps in the browser. Pure (no DOM), so that the
// page, the tests and another tool can read it. The interface of a tool module is in README.md of this folder.
import { remove } from '../storage.js';

export const GROUPS = Object.freeze([
  { key: 'gear', tools: ['items', 'shopping', 'crafting'] },
  { key: 'characters', tools: ['favor'] },
  { key: 'quest', tools: ['puzzles'] },
  { key: 'game', tools: ['servers'] },
]);

// Not listed, its module waiting: sagas (no saga lists yet, README.md).
// keeps: the tool stores something of the player's, so the page offers to erase it.
export const TOOLS = Object.freeze([
  { key: 'items', keeps: true },
  { key: 'shopping', keeps: true },
  { key: 'crafting', keeps: true },
  { key: 'favor', keeps: true },
  { key: 'puzzles', keeps: false },
  { key: 'servers', keeps: false },
]);

export const toolOf = (key) => TOOLS.find((x) => x.key === key) || null;
export const storageKey = (key) => 'tools.' + key;

// The address of a tool with its own parameters; `t` is the page's.
export function address(key, params = {}) {
  const p = new URLSearchParams({ t: key });
  for (const [k, v] of Object.entries(params)) if (k !== 't' && v !== '' && v !== null && v !== undefined) p.set(k, v);
  return '/tools?' + p.toString();
}

// The control to focus when a redraw removed the one that had it: the next of the same kind (the part of its key before
// ':'), else the previous one, else the nearest of any kind. `before` and `now` are data-k values in page order.
export function nextFocus(before, now, key) {
  const at = before.indexOf(key);
  if (at < 0) return null;
  const left = new Set(now);
  const near = [...before.slice(at + 1), ...before.slice(0, at).reverse()].filter((k) => left.has(k));
  const kind = (k) => k.split(':')[0];
  return near.find((k) => kind(k) === kind(key)) ?? near[0] ?? null;
}

// Erases what one tool keeps: its own erase() (IndexedDB, for instance), then its storage key. False when the tool's
// own erase failed, so that the page never says "erased" when it is not.
export async function eraseTool(key, load, store) {
  let done = true;
  try { await (await load(key)).erase?.(); } catch (e) { done = false; }
  return remove(storageKey(key), store) && done;
}
