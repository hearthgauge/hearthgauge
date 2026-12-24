// web/data: fetched when first needed, once.
const BASE = new URL('../../../data/', import.meta.url);
const files = new Map();

export function load(name) {
  let p = files.get(name);
  if (!p) {
    p = fetch(new URL(name, BASE)).then((r) => { if (!r.ok) throw new Error('data ' + r.status); return r.json(); });
    p.catch(() => files.delete(name));
    files.set(name, p);
  }
  return p;
}
export const rowsOf = (name) => load(name).then((d) => d.rows);

// The groups a slot takes; for a weapon type only its group, so that the other weapons are not fetched.
export async function itemsFor(meta, slot, type) {
  let groups = meta.slots[slot] || [];
  if (type && meta.types[type] && groups.includes(meta.types[type])) groups = [meta.types[type]];
  const names = groups.flatMap((g) => meta.groups[g].files.map((f) => f.file));
  const parts = await Promise.all(names.map(rowsOf));
  const logical = slot === 'Ring1' || slot === 'Ring2' ? 'Ring' : slot;
  return parts.flat().filter((r) => (r.s || []).includes(logical));
}
export const byName = (rows) => new Map(rows.map((r) => [r.n, r]));
