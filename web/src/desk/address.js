// The words shared by everything that handles a working version: its defaults, its canonical form and the address of a
// build. What an address carries of the changes is in encode.js, loaded when there is a change. Pure.
const BASE = { target: 'dummy', skull: 0, fortification: null, targets: 1, fight_s: 60, helpless: null, toggles: {} };
export const DEFAULT_CONDITIONS = { ...BASE, buffs: [], debuffs: [], guild_level: null, foe: {}, bonus: [] };
export const EMPTY_WORK = Object.freeze({ gear: null, character: null, conditions: Object.freeze({}), engine: null });

// Same text for the same content, whatever the order of the keys.
export function stable(v) {
  if (Array.isArray(v)) return '[' + v.map(stable).join(',') + ']';
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().filter((k) => v[k] !== undefined).map((k) => JSON.stringify(k) + ':' + stable(v[k])).join(',') + '}';
  return JSON.stringify(v === undefined ? null : v);
}

export const copy = (v) => (v === null || v === undefined ? v : JSON.parse(JSON.stringify(v)));

// Conditions with only what differs from the defaults: what is absent or empty asks for nothing. Names in any order say the same.
export function leanConditions(c = {}) {
  const out = {};
  for (const [k, def] of Object.entries(DEFAULT_CONDITIONS)) {
    let v = c[k];
    if (k === 'foe' && v) v = Object.fromEntries(Object.entries(v).filter(([, x]) => x !== null && x !== undefined));
    if (v && typeof v === 'object') {
      if (Object.keys(v).length) out[k] = Array.isArray(v) ? (k === 'bonus' ? v.map((x) => ({ ...x })) : [...v].sort()) : { ...v };
    } else if (v !== undefined && v !== def) out[k] = v;
  }
  return out;
}
// What a request carries: every condition of old, and the newer ones only when they say something.
export const fullConditions = (c = {}) => ({ ...BASE, ...leanConditions(c), toggles: { ...(c.toggles || {}) } });

// An emptied slot is an absent one, and trailing empty sockets do not count: two gears that wear the same things compare equal.
export function canonGear(gear) {
  if (!gear) return null;
  const slots = {};
  for (const [name, s] of Object.entries(gear.slots || {})) {
    if (!s || !s.item) continue;
    const augments = [...(s.augments || [])];
    while (augments.length && !augments[augments.length - 1]) augments.pop();
    slots[name] = { item: s.item, augments };
  }
  return { slots, weapon_filigrees: gear.weapon_filigrees || [], artifact_filigrees: gear.artifact_filigrees || [] };
}
export const sameGear = (a, b) => stable(canonGear(a)) === stable(canonGear(b));

// {kind, id} of the build an address names, or null.
export function sourceFromSearch(search) {
  const q = new URLSearchParams(search || '');
  const ex = q.get('example'), lib = q.get('build');
  if (ex && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(ex)) return { kind: 'example', id: ex };
  if (lib && /^[0-9a-f]{8}$/.test(lib)) return { kind: 'library', id: lib };
  return null;
}

// The address of a build as opened.
export function bareAddress(source) {
  if (!source || source.kind === 'file') return '/bench';
  if (source.kind === 'new') return '/bench?new=' + source.nid;
  return '/bench?' + new URLSearchParams([[source.kind === 'example' ? 'example' : 'build', source.id]]);
}
