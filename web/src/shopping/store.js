// What the shopping list keeps in this browser (browser storage, key tools.shopping, through src/storage.js), and the way in
// for another page: add(list, from). Interface: README.md of this folder. No DOM.
import { load, save } from '../storage.js';
import { storageKey } from '../tools/index.js';
import { nameKey } from './plan.js';

const KEY = storageKey('shopping');
export const MAX_LISTS = 30;
export const MAX_THINGS = 500;
const MAX_TEXT = 120;

const text = (x) => (typeof x === 'string' ? x.trim().slice(0, MAX_TEXT) : '');
const strings = (x) => (Array.isArray(x) ? x.filter((s) => typeof s === 'string') : []);
const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 6);

export const newList = (name) => ({ id: newId(), name: text(name), things: [], found: [], order: { sections: [], stops: [] } });

// Whatever was stored, read as a state: {current, lists, hideRaids, notOwned}. Always at least one list.
export function clean(raw) {
  const s = raw && typeof raw === 'object' ? raw : {};
  const lists = (Array.isArray(s.lists) ? s.lists : []).filter((l) => l && typeof l === 'object' && text(l.id)).slice(0, MAX_LISTS).map((l) => ({
    id: text(l.id), name: text(l.name),
    things: (Array.isArray(l.things) ? l.things : []).filter((x) => x && text(x.name)).slice(0, MAX_THINGS)
      .map((x) => ({ name: text(x.name), n: Number.isInteger(x.n) && x.n > 0 ? x.n : 1, from: text(x.from) })),
    found: strings(l.found),
    order: { sections: strings(l.order?.sections), stops: strings(l.order?.stops) },
  }));
  if (!lists.length) lists.push(newList(''));
  return {
    current: lists.some((l) => l.id === s.current) ? s.current : lists[0].id,
    lists, hideRaids: s.hideRaids === true, notOwned: strings(s.notOwned),
  };
}

export const read = (store) => clean(load(KEY, null, store));
export const write = (state, store) => save(KEY, state, store);
export const currentOf = (state) => state.lists.find((l) => l.id === state.current);

// Puts things into a list (pure but for the list given). A name already there keeps the larger count, so that handing
// the same gear twice changes nothing. Returns how many names are new.
export function addThings(list, things, from = '') {
  const incoming = new Map();
  for (const x of Array.isArray(things) ? things : [things]) {
    const name = text(typeof x === 'string' ? x : x?.name);
    if (!name) continue;
    const key = nameKey(name);
    const n = Number.isInteger(x?.n) && x.n > 0 ? x.n : 1;
    const had = incoming.get(key);
    if (had) had.n += n;
    else incoming.set(key, { name, n, from: text(from) });
  }
  let added = 0;
  for (const [key, x] of incoming) {
    const had = list.things.find((y) => nameKey(y.name) === key);
    if (had) had.n = Math.max(had.n, x.n);
    else if (list.things.length < MAX_THINGS) { list.things.push(x); added++; }
  }
  return added;
}

export function removeThing(list, key) {
  list.things = list.things.filter((x) => nameKey(x.name) !== key);
  list.found = list.found.filter((k) => k !== key);
}

// The way in for another page (the workbench). things: names, or {name, n}; from: a short label of where they come
// from. options.list: the name of the list to fill (made when missing); else the list the player last had open.
// Returns {added, list: {id, name}, saved}; saved is false when the browser would not keep it.
export function add(things, from = '', options = {}) {
  const state = read(options.store);
  const wanted = text(options.list);
  let list = wanted ? state.lists.find((l) => l.name === wanted) : currentOf(state);
  if (!list) {
    if (state.lists.length >= MAX_LISTS) list = currentOf(state);
    else state.lists.push(list = newList(wanted));
  }
  state.current = list.id;
  const added = addThings(list, things, from);
  return { added, list: { id: list.id, name: list.name }, saved: write(state, options.store) };
}
