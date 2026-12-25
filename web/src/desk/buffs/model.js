// What the buffs dialog decides without a browser: the presets, the search, and what is chosen but not yet sent.

// The group buffs the damage model itself lists (PARTY_BUFFS of ddoengine/scenario.py). They come first and are what the
// Group and Raid presets switch on.
const GROUP = ['Haste', 'Greater Heroism', 'Good Hope'];
const SONGS = ['Bard: Inspire Courage', 'Bard: Chant of Power', 'Bard: Reckless Chant', 'Bard: Inspire Excellence'];
export const USUAL = [...GROUP, ...SONGS];
export const PRESETS = [
  { key: 'solo', buffs: [], debuffs: [] },
  { key: 'group', buffs: GROUP, debuffs: [] },
  { key: 'raid', buffs: USUAL, debuffs: ['vulnerability', 'improved_sunder'] },
];
export const GROUPS = ['party', 'bard', 'spell', 'potion', 'food', 'other'];
export const MAX_BUFFS = 60;
export const MAX_BONUS = 20;
// what the page takes for one bonus of your own, either way: above anything a single source of the game gives
export const BONUS_LIMIT = 1000;

const same = (a, b) => a.length === b.length && [...a].sort().join('\n') === [...b].sort().join('\n');
export const presetOf = (buffs, debuffs) => (PRESETS.find((p) => same(p.buffs, buffs) && same(p.debuffs, debuffs)) || {}).key || '';
export const toggled = (list, name, on) => (on ? [...list.filter((x) => x !== name), name] : list.filter((x) => x !== name));

export function matches(buff, query) {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = [buff.name, buff.label, ...(buff.gives || [])].join(' ').toLowerCase();
  return words.every((w) => text.includes(w));
}

// A typed number: null when the field is empty or not a number, else inside its range.
export function typed(text, lo, hi, whole = false) {
  if (String(text).trim() === '' || !Number.isFinite(Number(text))) return null;
  const n = Math.min(hi, Math.max(lo, Number(text)));
  return whole ? Math.round(n) : n;
}

// The limit a typed number went past: {max} or {min}; null when it is inside.
export function past(text, lo, hi) {
  if (String(text).trim() === '') return null;
  const n = Number(text);
  return n > hi ? { max: hi } : n < lo ? { min: lo } : null;
}

// The rows of "Your own bonus" that say something, as the request carries them.
export const sentBonus = (rows) => rows.map((r) => ({ stat: r.stat, type: r.type, amount: typed(r.amount, -BONUS_LIMIT, BONUS_LIMIT) }))
  .filter((r) => r.stat && r.type && r.amount);

// Several choices in a row are one request: they are merged and sent after `ms` of quiet, or at once by flush().
export function batcher(send, ms = 600, clock = globalThis) {
  let pending = null, timer = null;
  const stop = () => { if (timer !== null) { clock.clearTimeout(timer); timer = null; } };
  const flush = () => { stop(); if (!pending) return; const p = pending; pending = null; send(p); };
  return {
    get pending() { return pending; },
    add(patch) { pending = { ...pending, ...patch }; stop(); timer = clock.setTimeout(() => { timer = null; flush(); }, ms); },
    flush,
  };
}
