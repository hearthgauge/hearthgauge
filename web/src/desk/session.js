// What the tab keeps of each build opened: the build (a file with its bytes), the working version, the kept
// versions. Each entry is filed under the identity of its build, so that the work done on one file is never put on
// another one. Pure of the DOM: the storage is given.
import { load, save } from '../storage.js';

const LAST = 'bench', FILE = 'bench.file';      // the file has its own place: an example opened after it must not erase it
const PENDING = 'bench.pending';                // a file handed by the start page, not read by the server yet

// The identity of a build: a file is its name and its bytes, not the fact that it is a file.
export function keyOf(source) {
  if (source.kind !== 'file') return source.kind + ':' + (source.nid || source.id);
  if (!source.key) {
    let x = 0x811c9dc5;
    for (const b of source.bytes) x = Math.imul(x ^ b, 16777619);
    source.key = `file:${source.bytes.length}:${x >>> 0}:${source.name}`;
  }
  return source.key;
}

const toB64 = (bytes) => {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
};

export function createShelf(storage) {
  const held = new Map();                       // for Back and Forward, as long as the page lives
  let packed = { bytes: null, text: '' };

  // a stored source back, or null when it is damaged
  function sourceOf(stored) {
    const { kind, id, name, b64 } = stored || {};
    if (kind === 'new') return stored.nid && stored.character ? { kind, id: '', nid: stored.nid, character: stored.character, engine: stored.engine,
      ...(stored.gear ? { gear: stored.gear } : {}), ...(stored.opened ? { opened: stored.opened } : {}) } : null;
    if (kind !== 'file') return kind ? { kind, id } : null;
    try { return { kind, id: '', name, bytes: Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)) }; } catch (x) { return null; }
  }
  function storedOf(source) {
    const src = { kind: source.kind, id: source.id || '', name: source.name || '' };
    if (source.kind === 'new') Object.assign(src, { nid: source.nid, character: source.character, engine: source.engine, gear: source.gear, opened: source.opened });
    if (source.kind === 'file') {
      if (packed.bytes !== source.bytes) packed = { bytes: source.bytes, text: toB64(source.bytes) };
      src.b64 = packed.text;
    }
    return src;
  }

  // A stored entry back into a build, or null when it is damaged. other: the source of a second build.
  function read(name) {
    const e = storage ? load(name, null, storage) : null;
    if (!e || e.v !== 1 || !e.source) return null;
    const source = sourceOf(e.source);
    if (!source) return null;
    const other = e.other ? sourceOf(e.other) : null;
    return { source, work: e.work, versions: e.versions || [], pin: e.pin || 'A', ...(other ? { other } : {}) };
  }

  function write(name, { source, work, versions, pin, other }) {
    const entry = { v: 1, source: storedOf(source), work, versions, pin };
    // a second file may be one too many for the tab: the build and its work are kept without it
    if (other && save(name, { ...entry, other: storedOf(other) }, storage)) return true;
    if (save(name, entry, storage)) return true;
    try { storage.removeItem(name); } catch (e) { /* blocked */ }
    return false;
  }
  const dropPending = () => { try { storage.removeItem(PENDING); } catch (e) { /* blocked */ } };

  return {
    // A file not yet accepted: what the tab already holds stays as it is until the workbench has read it.
    offer: (entry) => !!storage && write(PENDING, entry),
    pending: () => read(PENDING),
    dropPending,
    keep({ source, work, versions, pin, other }) {
      const key = keyOf(source);
      const entry = { source, work, versions, pin, ...(other ? { other } : {}) };
      held.set(key, entry);
      // a file too large for the tab's storage is kept in memory only: a reload then asks for it again
      for (const name of source.kind === 'file' ? [LAST, FILE] : [LAST]) write(name, entry);
      return key;
    },
    // The entry of this very build, or null.
    recall(key) {
      if (held.has(key)) return held.get(key);
      for (const name of [LAST, FILE]) {
        const e = read(name);
        if (e && keyOf(e.source) === key) return e;
      }
      return null;
    },
    last: () => read(LAST),
  };
}
