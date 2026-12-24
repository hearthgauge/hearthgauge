// The changes of the working version in the address, compact, so that a link to an example or a library build
// reopens the same version. Only what differs from the build as opened is written. Pure.
export const DEFAULT_CONDITIONS = { target: 'dummy', skull: 0, fortification: null, targets: 1, fight_s: 60, helpless: null, toggles: {} };
export const EMPTY_WORK = Object.freeze({ gear: null, conditions: Object.freeze({}), engine: null });

// Same text for the same content, whatever the order of the keys.
export function stable(v) {
  if (Array.isArray(v)) return '[' + v.map(stable).join(',') + ']';
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().filter((k) => v[k] !== undefined).map((k) => JSON.stringify(k) + ':' + stable(v[k])).join(',') + '}';
  return JSON.stringify(v === undefined ? null : v);
}

export const copy = (v) => (v === null || v === undefined ? v : JSON.parse(JSON.stringify(v)));

// Conditions with only what differs from the defaults.
export function leanConditions(c = {}) {
  const out = {};
  for (const [k, def] of Object.entries(DEFAULT_CONDITIONS)) {
    if (k === 'toggles') { if (c.toggles && Object.keys(c.toggles).length) out.toggles = { ...c.toggles }; } else if (c[k] !== undefined && c[k] !== def) out[k] = c[k];
  }
  return out;
}
export const fullConditions = (c = {}) => ({ ...DEFAULT_CONDITIONS, ...c, toggles: { ...(c.toggles || {}) } });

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

const packAug = (a) => (a ? [a.name, a.level ?? null, a.socket ?? null] : 0);
const unpackAug = (a) => (Array.isArray(a) ? { name: String(a[0]), level: Number.isInteger(a[1]) ? a[1] : null, socket: typeof a[2] === 'string' ? a[2] : null } : null);
const packSlot = (s) => (s ? [s.item, ...s.augments.map(packAug)] : 0);
const packFil = (f) => (f ? [f.name, f.rare ? 1 : 0] : 0);
const unpackFil = (f) => (Array.isArray(f) ? { name: String(f[0]), rare: !!f[1] } : null);

const b64 = (text) => btoa(String.fromCharCode(...new TextEncoder().encode(text))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const unb64 = (s) => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0)));

// work: {gear, conditions, engine}; base: the gear of the build as opened. Returns '' when nothing differs.
export function encodeChanges(work, base) {
  const out = {};
  const gear = canonGear(work.gear);
  const was = canonGear(base);
  if (gear && was) {
    const g = {};
    for (const name of new Set([...Object.keys(gear.slots), ...Object.keys(was.slots)])) {
      if (stable(gear.slots[name] || null) !== stable(was.slots[name] || null)) g[name] = packSlot(gear.slots[name]);
    }
    if (Object.keys(g).length) out.g = g;
    for (const [k, short] of [['weapon_filigrees', 'w'], ['artifact_filigrees', 'a']]) {
      if (stable(gear[k]) !== stable(was[k])) out[short] = gear[k].map(packFil);
    }
  }
  const c = leanConditions(work.conditions);
  if (Object.keys(c).length) out.c = c;
  if (work.engine) out.e = work.engine;
  return Object.keys(out).length ? b64(JSON.stringify(out)) : '';
}

// The work a link describes, on top of the gear of the build. A damaged or foreign value gives null.
export function decodeChanges(text, base) {
  if (!text) return null;
  let d;
  try { d = JSON.parse(unb64(text)); } catch (e) { return null; }
  if (!d || typeof d !== 'object' || Array.isArray(d)) return null;
  const work = { gear: null, conditions: d.c && typeof d.c === 'object' ? leanConditions(d.c) : {}, engine: typeof d.e === 'string' ? d.e : null };
  if ((d.g || d.w || d.a) && base) {
    const gear = canonGear(copy(base));
    for (const [name, s] of Object.entries(d.g && typeof d.g === 'object' ? d.g : {})) {
      if (Array.isArray(s) && typeof s[0] === 'string') gear.slots[name] = { item: s[0], augments: s.slice(1).map(unpackAug) };
      else delete gear.slots[name];
    }
    if (Array.isArray(d.w)) gear.weapon_filigrees = d.w.map(unpackFil).filter(Boolean);
    if (Array.isArray(d.a)) gear.artifact_filigrees = d.a.map(unpackFil).filter(Boolean);
    work.gear = gear;
  }
  return work;
}

// {kind, id} of the build an address names, or null.
export function sourceFromSearch(search) {
  const q = new URLSearchParams(search || '');
  const ex = q.get('example'), lib = q.get('build');
  if (ex && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(ex)) return { kind: 'example', id: ex };
  if (lib && /^[0-9a-f]{8}$/.test(lib)) return { kind: 'library', id: lib };
  return null;
}

export function addressOf(source, work, base) {
  if (!source || source.kind === 'file') return '/bench';
  const q = new URLSearchParams();
  q.set(source.kind === 'example' ? 'example' : 'build', source.id);
  const v = encodeChanges(work, base);
  if (v) q.set('v', v);
  return '/bench?' + q.toString();
}
