// What the tab keeps of each build opened: the build (a file with its bytes), the working version, the kept
// versions. Each entry is filed under the identity of its build, so that the work done on one file is never put on
// another one. Pure of the DOM: the storage is given.
import { load, save } from '../storage.js';

const LAST = 'bench', FILE = 'bench.file';      // the file has its own place: an example opened after it must not erase it
const PENDING = 'bench.pending';                // a file handed by the start page, not read by the server yet

// The identity of a build: a file is its name and its bytes, not the fact that it is a file.
export function keyOf(source) {
  if (source.kind !== 'file') return source.kind + ':' + source.id;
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

  // A stored entry back into a build, or null when it is damaged.
  function read(name) {
    const e = storage ? load(name, null, storage) : null;
    if (!e || e.v !== 1 || !e.source) return null;
    const { kind, id, name: file, b64 } = e.source;
    let source = { kind, id };
    if (kind === 'file') {
      try { source = { kind, id: '', name: file, bytes: Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)) }; } catch (x) { return null; }
    }
    return { source, work: e.work, versions: e.versions || [], pin: e.pin || 'A' };
  }

  function write(name, { source, work, versions, pin }) {
    const src = { kind: source.kind, id: source.id || '', name: source.name || '' };
    if (source.kind === 'file') {
      if (packed.bytes !== source.bytes) packed = { bytes: source.bytes, text: toB64(source.bytes) };
      src.b64 = packed.text;
    }
    if (save(name, { v: 1, source: src, work, versions, pin }, storage)) return true;
    try { storage.removeItem(name); } catch (e) { /* blocked */ }
    return false;
  }
  const dropPending = () => { try { storage.removeItem(PENDING); } catch (e) { /* blocked */ } };

  return {
    // A file not yet accepted: what the tab already holds stays as it is until the workbench has read it.
    offer: (entry) => !!storage && write(PENDING, entry),
    pending: () => read(PENDING),
    dropPending,
    keep({ source, work, versions, pin }) {
      const key = keyOf(source);
      held.set(key, { source, work, versions, pin });
      // a file too large for the tab's storage is kept in memory only: a reload then asks for it again
      for (const name of source.kind === 'file' ? [LAST, FILE] : [LAST]) write(name, { source, work, versions, pin });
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
