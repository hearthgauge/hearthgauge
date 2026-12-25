// What the Slot tab decides without the server, as much as its first screen needs (the rest is in gear.js).
// Pure: rows are those of web/data (tools/bench_catalogue.py).

const low = (s) => String(s || '').toLowerCase();
const COLOURED = ['colorless', 'blue', 'green', 'orange', 'purple', 'red', 'yellow'];
export const logicalSlot = (slot) => (slot === 'Ring1' || slot === 'Ring2' ? 'Ring' : slot);

export function fits(aug, socket) {
  if ((socket.choices || []).includes(aug.n)) return true;
  const kinds = (aug.k || []).map(low);
  if (low(socket.type).startsWith('add augment')) return kinds.some((k) => COLOURED.includes(k));
  return kinds.includes(low(socket.type));
}

// What each socket of an item offers by itself: the records of choices.json, in the order of the item's sockets.
export const ownChoices = (item, table) => (item && item.x && table ? item.x.map((ids) => ids.map((i) => table[i]).filter(Boolean)) : []);

// The augment entries of a slot, one per socket the server lists, found by the kind of socket they are written in;
// those of no listed socket come after. {list, rest}
export function entriesFor(sockets, have) {
  const left = [...(have || [])].filter(Boolean);
  const take = (test) => { const i = left.findIndex(test); return i < 0 ? null : left.splice(i, 1)[0]; };
  const list = sockets.map((s, i) => {
    const at = (have || [])[i];
    const same = (a) => (a.socket || '') === (s.type || '');
    return at && left.includes(at) && same(at) ? take((a) => a === at) : null;
  });
  sockets.forEach((s, i) => { if (!list[i] && s.augment) list[i] = take((a) => (a.socket || '') === (s.type || '') && a.name === s.augment) || take((a) => a.name === s.augment); });
  sockets.forEach((s, i) => { if (!list[i] && s.type) list[i] = take((a) => a.socket === s.type); });
  return { list, rest: left };
}

// Set tiers "Name (N pieces)" said once per set: "Name 3 to 5 pieces".
export function groupSets(texts) {
  const by = new Map(), other = [];
  for (const text of texts || []) {
    const m = /^(.*) \((\d+) pieces\)$/.exec(text);
    if (!m) { other.push(text); continue; }
    by.set(m[1], [...(by.get(m[1]) || []), Number(m[2])]);
  }
  const sets = [...by].map(([name, n]) => {
    n.sort((a, b) => a - b);
    const run = n.length > 1 && n[n.length - 1] - n[0] === n.length - 1;
    return { name, pieces: run ? [n[0], n[n.length - 1]] : n, run };
  });
  return [...sets, ...other.map((name) => ({ name, pieces: [], run: false }))];
}

// The stats lost, the spell powers of several elements as one entry with its range. rows: [{label, value}]
export function mergeLost(rows) {
  const out = [], spell = [];
  for (const r of rows || []) (/ Spell Power( of several elements)?$|^Spell Power of /.test(r.label) && r.label !== 'Universal Spell Power' ? spell : out).push({ label: r.label, lo: Math.abs(r.value), hi: Math.abs(r.value) });
  if (spell.length > 1) {
    const values = spell.map((s) => s.lo);
    out.push({ label: '', lo: Math.min(...values), hi: Math.max(...values) });
  } else out.push(...spell);
  return out;
}

export const NOTHING_HIDDEN = { raid: false, rare: false, packs: [], list: '', mine: false };
export const namesOf = (text) => new Set(String(text || '').split(/[\n;]+/).map((x) => low(x.replace(/^[\s\-*]+|\s+$/g, ''))).filter(Boolean));
export const FIL_KEY = { weapon: 'weapon_filigrees', artifact: 'artifact_filigrees' };
