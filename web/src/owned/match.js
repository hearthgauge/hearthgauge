// Names of a Trove export to the names of web/data (items, augments, filigrees). Pure: the caller gives the rows.
// A matched entry gets {kind: 'item'|'augment'|'filigree', as: our name, slots, type, level}; one that is not found
// gets kind '' and as ''. Consumables, ingredients and collectibles are not in web/data, so they end up there.

export function nameKey(name) {
  return String(name).normalize('NFKC').replace(/[‘’]/g, "'").replace(/\s+/g, ' ').trim().toLowerCase();
}
const filigreeKey = (name) => nameKey(name).replace(/^(rare )?filigree\s*(:|of|-)?\s+/, '').replace(/[:,]/g, '').replace(/\s+/g, ' ').trim();

// rows: {items, augments, filigrees}, each an array of web/data rows.
export function buildIndex({ items = [], augments = [], filigrees = [] }) {
  const map = (rows, key, info) => new Map(rows.map((r) => [key(r.n), info(r)]));
  return {
    item: map(items, nameKey, (r) => ({ kind: 'item', as: r.n, slots: r.s || [], type: (r.w || r.a || {}).t || '', level: r.l || 0 })),
    augment: map(augments, nameKey, (r) => ({ kind: 'augment', as: r.n, slots: [], type: (r.k || []).join(', '), level: r.l || 0 })),
    filigree: map(filigrees, filigreeKey, (r) => ({ kind: 'filigree', as: r.n, slots: [], type: (r.t || []).join(', '), level: 0 })),
  };
}

function item(index, key, ml) {
  // items made at several levels carry the level in our name; Trove gives it apart
  return (ml && index.item.get(`${key} (level ${ml})`)) || index.item.get(key) || index.item.get(key.replace(/^\+\d+ ?drow/, 'drow'));
}
function augment(index, key) {
  // "Topaz of Electric Resistance 10" is one augment here, whatever its value
  const exact = index.augment.get(key);
  if (exact || !/ of .* \+?\d+%?$/.test(key)) return exact;
  const any = index.augment.get(key.replace(/ \+?\d+%?$/, ''));
  // valued: our name has lost the value, so the player's list keeps the export's name
  return any && { ...any, valued: true };
}

export function matchOne(entry, index) {
  const key = nameKey(entry.name);
  const asAugment = () => augment(index, key);
  const asFiligree = () => index.filigree.get(filigreeKey(entry.name));
  const found = entry.inside ? asAugment() || asFiligree() : item(index, key, entry.ml) || asAugment() || asFiligree();
  const out = { ...entry, ...(found || { kind: '', as: '', slots: [], type: '', level: 0 }) };
  out.level = entry.ml || out.level;
  return out;
}

export const matchAll = (entries, index) => entries.map((e) => matchOne(e, index));
