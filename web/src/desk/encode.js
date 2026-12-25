// What an address, a link, the tab or a saved build says of a working version: written compact, only what differs from
// the build as opened, and read back as untrusted (every name, number and list checked and capped). Pure; loaded when
// there is a change to write or something to read.
import { bareAddress, canonGear, copy, leanConditions, stable } from './address.js';
import { keyOf } from './session.js';

const obj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);
const str = (v) => typeof v === 'string' && v.length > 0 && v.length <= 200;
const arr = (v) => (Array.isArray(v) ? v : []);
const names = (v, max) => arr(v).filter(str).slice(0, max);
const num = (v, lo, hi) => (typeof v === 'number' && v >= lo && v <= hi ? v : undefined);
const int = (v, lo, hi) => (Number.isInteger(v) ? num(v, lo, hi) : undefined);
const some = (o) => {
  const out = Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== false && v !== '' && !(Array.isArray(v) && !v.length)));
  return Object.keys(out).length ? out : null;
};

/** The shape the parts read; names and numbers are checked by the server. */
export const isCharacter = (c) => obj(c) && typeof c.race === 'string' && typeof c.level === 'number' && ['classes', 'feats', 'unlocks', 'enhancements', 'destinies', 'reaper'].every((k) => Array.isArray(c[k]))
  && ['raises', 'tomes', 'past_lives'].every((k) => obj(c[k])) && ['scores', 'skills'].every((k) => c[k] === null || obj(c[k]));

export function cleanConditions(c) {
  if (!obj(c)) return {};
  const foe = obj(c.foe) ? c.foe : {};
  return leanConditions({
    target: str(c.target) ? c.target : undefined,
    skull: int(c.skull, 0, 10),
    fortification: num(c.fortification, 0, 1000),
    targets: int(c.targets, 1, 100),
    fight_s: num(c.fight_s, 1, 36000),
    helpless: num(c.helpless, 0, 1),
    toggles: obj(c.toggles) ? Object.fromEntries(Object.entries(c.toggles).filter(([k, v]) => str(k) && typeof v === 'boolean').slice(0, 60)) : undefined,
    buffs: names(c.buffs, 60),
    debuffs: names(c.debuffs, 8),
    guild_level: int(c.guild_level, 0, 200),
    foe: { ac: num(foe.ac, 0, 500), prr: num(foe.prr, -100, 1000), mrr: num(foe.mrr, -100, 1000), vulnerability: num(foe.vulnerability, 0, 0.2) },
    bonus: arr(c.bonus).filter((b) => obj(b) && str(b.stat) && str(b.type) && num(b.amount, -10000, 10000) !== undefined).slice(0, 20)
      .map(({ stat, type, amount }) => ({ stat, type, amount })),
  });
}

// {life, build, gear_set} of an opened file, or null.
export function cleanPick(p) {
  if (!obj(p)) return null;
  return some({ life: int(p.life, 0, 1000), build: int(p.build, 0, 1000), gear_set: str(p.gear_set) ? p.gear_set : int(p.gear_set, 0, 1000) });
}

// What the gear round aims at: locked slots, banned names, figures to keep, the goal and two filters. Or null.
export function cleanAims(a) {
  if (!obj(a)) return null;
  return some({
    locks: names(a.locks, 24), bans: names(a.bans, 500),
    keep: arr(a.keep).filter((k) => obj(k) && str(k.stat) && Number.isFinite(k.min)).slice(0, 20).map(({ stat, min }) => ({ stat, min })),
    goal: str(a.goal) ? a.goal : undefined, own: a.own === true, no_raid: a.no_raid === true,
  });
}

const unpackAug = (a) => (Array.isArray(a) && str(a[0]) ? { name: a[0], level: Number.isInteger(a[1]) ? a[1] : null, socket: str(a[2]) ? a[2] : null } : null);
const packAug = (a) => (a ? [a.name, a.level ?? null, a.socket ?? null] : 0);
const packSlot = (s) => (s ? [s.item, ...s.augments.map(packAug)] : 0);
const unpackSlot = (s) => (Array.isArray(s) && str(s[0]) ? { item: s[0], augments: s.slice(1, 25).map(unpackAug) } : null);
const packFil = (f) => (f ? [f.name, f.rare ? 1 : 0] : 0);
const unpackFil = (f) => (Array.isArray(f) && str(f[0]) ? { name: f[0], rare: !!f[1] } : null);
const fils = (v, read) => arr(v).slice(0, 24).map(read).filter(Boolean);

// A whole gear from anywhere, or null.
export function cleanGear(g) {
  if (!obj(g) || !obj(g.slots)) return null;
  const slots = {};
  for (const [name, s] of Object.entries(g.slots).slice(0, 24)) {
    if (str(name) && obj(s)) slots[name] = unpackSlot([s.item, ...arr(s.augments).map((a) => (obj(a) ? packAug(a) : 0))]);
  }
  const fil = (f) => (obj(f) ? unpackFil([f.name, f.rare]) : null);
  return canonGear({ slots, weapon_filigrees: fils(g.weapon_filigrees, fil), artifact_filigrees: fils(g.artifact_filigrees, fil) });
}

// The second build of a comparison, as the working version names it.
function cleanOther(o) {
  if (!obj(o) || typeof o.id !== 'string' || o.id.length > 400) return null;
  return { id: o.id, name: str(o.name) ? o.name : '', gear: cleanGear(o.gear), character: isCharacter(o.character) ? o.character : null,
    engine: str(o.engine) ? o.engine : null, pick: cleanPick(o.pick) };
}

// A working version from the tab, a saved build or an imported file: only its known parts, each checked.
export function cleanWork(w) {
  if (!obj(w)) return null;
  const work = { gear: cleanGear(w.gear), character: isCharacter(w.character) ? w.character : null, conditions: cleanConditions(w.conditions), engine: str(w.engine) ? w.engine : null };
  for (const [k, v] of [['pick', cleanPick(w.pick)], ['aims', cleanAims(w.aims)], ['other', cleanOther(w.other)]]) if (v) work[k] = v;
  return work;
}

const b64 = (text) => {
  const bytes = new TextEncoder().encode(text);
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
};
const unb64 = (s) => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0)));

// A second build that a link can name again: a library build, an example or a changed new one. A file is never in a link.
function packOther(other, source) {
  if (!other || !source || source.kind === 'file') return null;
  return some({ k: source.kind, i: source.id, n: other.name, b: source.kind === 'new' ? source.character : null, s: source.engine,
    g: other.gear || source.gear, ch: other.character, e: other.engine, p: other.pick });
}
function unpackOther(o) {
  if (!obj(o)) return null;
  let source = null;
  if (o.k === 'library' && /^[0-9a-f]{8}$/.test(o.i)) source = { kind: 'library', id: o.i };
  else if (o.k === 'example' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(o.i)) source = { kind: 'example', id: o.i };
  else if (o.k === 'new' && isCharacter(o.b)) source = { kind: 'new', id: '', nid: 'n-' + keyHash(o.b), character: o.b, engine: str(o.s) ? o.s : undefined };
  if (!source) return null;
  return { source, other: cleanOther({ id: keyOf(source), name: o.n, gear: o.g, character: o.ch, engine: o.e, pick: o.p }) };
}
// a short name for a character that arrived without one, the same each time it is read
const keyHash = (c) => { let x = 0x811c9dc5; for (const ch of stable(c)) x = Math.imul(x ^ ch.charCodeAt(0), 16777619); return (x >>> 0).toString(16); };

// work: {gear, character, conditions, engine, pick, aims, other}; base: the gear of the build as opened; other: the source
// of the second build. A changed character is too large for this form: link.js writes it.
export function changesOf(work, base, other = null) {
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
  if (work.pick) out.p = work.pick;
  if (work.aims) out.m = work.aims;
  const o = packOther(work.other, other);
  if (o) out.o = o;
  return out;
}
export function encodeChanges(work, base, other) {
  const out = changesOf(work, base, other);
  return Object.keys(out).length ? b64(JSON.stringify(out)) : '';
}

// What the text of "?v=" holds, not yet checked: workFrom checks it. Null when it cannot be read.
export function readChanges(text) {
  if (!text || text.length > 100000) return null;
  try { const d = JSON.parse(unb64(text)); return obj(d) ? d : null; } catch (e) { return null; }
}
// The work a link describes, on top of the gear of the build. A damaged or foreign value gives null. otherSource: the
// second build it names.
export function workFrom(d, base) {
  if (!obj(d)) return null;
  const work = { gear: null, conditions: cleanConditions(d.c), engine: str(d.e) ? d.e : null };
  if ((d.g || d.w || d.a) && base) {
    const gear = canonGear(copy(base));
    for (const [name, s] of Object.entries(obj(d.g) ? d.g : {}).slice(0, 48)) {
      const slot = unpackSlot(s);
      if (slot && str(name)) gear.slots[name] = slot; else delete gear.slots[name];
    }
    if (Array.isArray(d.w)) gear.weapon_filigrees = fils(d.w, unpackFil);
    if (Array.isArray(d.a)) gear.artifact_filigrees = fils(d.a, unpackFil);
    work.gear = gear;
  }
  const pick = cleanPick(d.p), aims = cleanAims(d.m), o = unpackOther(d.o);
  if (pick) work.pick = pick;
  if (aims) work.aims = aims;
  if (o) { work.other = o.other; work.otherSource = o.source; }
  return work;
}
export const decodeChanges = (text, base) => workFrom(readChanges(text), base);

export function addressOf(source, work, base, other) {
  if (!source || source.kind === 'file' || source.kind === 'new') return bareAddress(source);
  const v = encodeChanges(work, base, other);
  return bareAddress(source) + (v ? '&' + new URLSearchParams({ v }) : '');
}
