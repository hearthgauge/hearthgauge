// What a change of gear and a filter need: the sockets of a catalogue item, the augments kept on it, what the player
// owns, what a ranking may price. Pure.
import { fits, namesOf, ownChoices, FIL_KEY } from './model.js';

const low = (s) => String(s || '').toLowerCase();

// The sockets of a catalogue item worn in a slot, in the order the server answers them.
export function socketsOf(item, slot, meta) {
  const own = (item.k || []).map((k) => (typeof k === 'string' ? { type: k, choices: [] } : { type: k.t, choices: k.c || [] }));
  const have = new Set(own.map((s) => low(s.type)));
  const shield = !!(item.a && item.a.sh);
  const added = ((meta && meta.added_sockets && meta.added_sockets[slot]) || [])
    .filter((t) => !(slot === 'Weapon2' && t === (shield ? 'Reaper Weapon' : 'Reaper Shield')));
  return [...own, ...added.filter((t) => !have.has(low(t))).map((type) => ({ type, choices: [] }))];
}

// The augments of the old item on the sockets of the new one: the same kind of socket first. An augment that adds a
// socket (its g) is placed before those that may need it. {augments: one entry or null per socket, dropped: [name]}
export function refit(old, sockets, augByName, own = new Map()) {
  const all = [...sockets];
  const out = all.map(() => null);
  const dropped = [];
  const rowOf = (name) => own.get(name) || augByName.get(name) || { n: name, k: [] };
  const list = (old || []).filter(Boolean);
  for (const a of [...list].sort((x, y) => !!rowOf(y.name).g - !!rowOf(x.name).g)) {
    const row = rowOf(a.name);
    const free = all.map((s, i) => i).filter((i) => !out[i] && fits(row, all[i]));
    const at = free.find((i) => all[i].type === a.socket) ?? free[0];
    if (at === undefined) { dropped.push(a.name); continue; }
    out[at] = { name: a.name, level: a.level ?? null, socket: all[at].type };
    for (const type of new Set(row.g || [])) { all.push({ type, choices: [] }); out.push(null); }
  }
  return { augments: out, dropped };
}

// The whole gear with a catalogue item in a slot. {gear, dropped, offhand: name taken off with it or ''}
export function tryItem(gear, slot, item, meta, augByName, offItem, table) {
  const next = { ...gear, slots: { ...gear.slots } };
  const own = new Map(ownChoices(item, table).flat().map((r) => [r.n, r]));
  const fit = refit((gear.slots[slot] || {}).augments, socketsOf(item, slot, meta), augByName, own);
  next.slots[slot] = { item: item.n, augments: fit.augments };
  let offhand = '';
  const off = next.slots.Weapon2;
  if (slot === 'Weapon1' && off && item.w && /two/i.test(item.w.h || '')
    && !(/crossbow/i.test(item.w.t) && offItem && offItem.w && /rune arm/i.test(offItem.w.t))) {
    offhand = off.item;
    delete next.slots.Weapon2;
  }
  return { gear: next, dropped: fit.dropped, offhand };
}

// ---------------------------------------------------------------- what the player owns

// own.mine: only what the imported list holds; own.has is that list (owned/has.js), absent when nothing was imported.
export const onlyMine = (own) => !!(own.mine && own.has);
export const isFiltering = (own) => !!(own.raid || own.rare || own.packs.length || own.list.trim() || onlyMine(own));

// Whether the filter leaves a thing in. thing: {name, pack, raid, rare}; a pasted list speaks of items only.
export function owns(own, thing, names = namesOf(own.list)) {
  if (own.raid && thing.raid) return false;
  if (own.rare && thing.rare) return false;
  if (thing.pack && own.packs.includes(thing.pack)) return false;
  if (onlyMine(own) && !own.has(thing.name)) return false;
  return !names.size || !thing.item || names.has(low(thing.name));
}
export const itemThing = (row) => ({ item: true, name: row.n, pack: (row.o || {}).p || '', raid: !!(row.o || {}).r, rare: !!(row.o || {}).c });

// Which items a ranking may price, said in the shorter of the two ways the server reads: rank.only or rank.skip.
// {only} or {skip}, with left = how many are kept and out = how many are not.
export function allowedItems(rows, keep, { only = false } = {}) {
  const yes = [], no = [];
  for (const r of rows) (keep(r) ? yes : no).push(r.n);
  const spec = only || yes.length <= no.length ? { only: yes } : { skip: no };
  return { spec, left: yes.length, out: no.length };
}

// ---------------------------------------------------------------- filigrees

export function setFiligree(gear, kind, index, value) {
  const list = [...gear[FIL_KEY[kind]]];
  if (!value) list.splice(index, 1);
  else if (index >= list.length) list.push(value);
  else list[index] = value;
  return { ...gear, [FIL_KEY[kind]]: list };
}
