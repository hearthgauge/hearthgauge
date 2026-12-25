// My items: the rows of the table, its filters, order and the summary by character. Pure (no DOM).
export const PLACES = ['equipped', 'inventory', 'bank', 'reincarnation', 'shared', 'crafting', 'other'];
export const SHARED = '*shared';

const fold = (s) => String(s).toLowerCase().replace(/[‘’]/g, "'");

// One row per thing, character and place: several stacks of it are added up.
export function rowsOf(entries) {
  const out = new Map();
  for (const e of entries) {
    const name = e.valued ? e.name : e.as || e.name;
    const key = JSON.stringify([name, e.character, e.place, e.bound, e.level, e.inside]);
    const row = out.get(key);
    if (row) {
      row.quantity += e.quantity;
      if (e.detail && !row.details.includes(e.detail)) row.details.push(e.detail);
    } else out.set(key, { ...e, name, key, details: e.detail ? [e.detail] : [] });
  }
  return [...out.values()];
}

// filters: {q, character, place, kind ('' everything found, 'all', 'none' not matched, or a kind), slot, bound, min, max}
export function filterRows(rows, f = {}) {
  const words = fold(f.q || '').split(/\s+/).filter(Boolean);
  const number = (v) => (v === '' || v === undefined || v === null ? null : Number(v));
  const min = number(f.min), max = number(f.max);
  return rows.filter((r) => {
    if (f.kind === 'none' ? r.kind : f.kind === 'all' ? false : f.kind ? r.kind !== f.kind : !r.kind) return false;
    if (f.character && (f.character === SHARED ? r.character : r.character !== f.character)) return false;
    if (f.place && r.place !== f.place) return false;
    if (f.slot && !r.slots.includes(f.slot)) return false;
    if (f.bound && (r.bound || 'unknown') !== f.bound) return false;
    if ((min !== null || max !== null) && !r.level) return false;
    if (min !== null && r.level < min) return false;
    if (max !== null && r.level > max) return false;
    if (!words.length) return true;
    const text = fold([r.name, r.type, r.inside, r.character].join(' '));
    return words.every((w) => text.includes(w));
  });
}

export function sortRows(rows, sort = 'name') {
  const down = sort.startsWith('-');
  const key = sort.replace(/^-/, '');
  const value = { name: (r) => r.name, character: (r) => r.character, place: (r) => PLACES.indexOf(r.place), level: (r) => r.level, quantity: (r) => r.quantity }[key] || ((r) => r.name);
  const compare = (a, b) => (typeof a === 'number' ? a - b : a.localeCompare(b));
  return [...rows].sort((a, b) => (down ? -1 : 1) * compare(value(a), value(b)) || a.name.localeCompare(b.name));
}

// Per character ('' is the shared banks, last): how many of each kind.
export function summary(entries) {
  const by = new Map();
  for (const e of entries) {
    if (!by.has(e.character)) by.set(e.character, { character: e.character, item: 0, augment: 0, filigree: 0, none: 0 });
    by.get(e.character)[e.kind || 'none'] += e.quantity;
  }
  return [...by.values()].sort((a, b) => (!a.character) - (!b.character) || a.character.localeCompare(b.character));
}

export function unmatched(entries) {
  const by = new Map();
  for (const e of entries) if (!e.kind) by.set(e.name, (by.get(e.name) || 0) + e.quantity);
  return [...by].sort((a, b) => a[0].localeCompare(b[0]));
}
