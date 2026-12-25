// What the player owns, as imported on /tools?t=items. It stays in this browser (IndexedDB database
// "hearthgauge-owned") and is never sent. Any page of the site may read it:
//
//   import { ready, has, where, onChange } from '../owned/store.js';
//   await ready();                  // reads the database once; before that, has() is false and list() empty
//   has('Legendary Ring of X');     // true when some character or shared bank holds it
//   where('Legendary Ring of X');   // [{name, as, kind, slots, type, level, character, place, detail, quantity, bound, ml, inside}]
//   const off = onChange(() => …);  // after an import or an erase, in this tab or another
//
// Names are those of web/data (items, augments, filigrees), compared without case or doubled spaces; the name as the
// export wrote it works too. An item made at several levels has one name per level ("X (level 36)"). An augment
// slotted in an item counts as owned: its entry has `inside`, the name of that item. The other fields: trove.js.
import { nameKey } from './match.js';

const DB = 'hearthgauge-owned';
const TABLE = 'owned';
const KEY = 'current';

export function createStore(backend) {
  let data = null, byName = new Map(), reading = null;
  const listeners = new Set();

  function set(value) {
    data = value && Array.isArray(value.entries) ? value : null;
    byName = new Map();
    for (const e of data ? data.entries : []) {
      for (const k of new Set([nameKey(e.name), nameKey(e.as || e.name)])) {
        if (!byName.has(k)) byName.set(k, []);
        byName.get(k).push(e);
      }
    }
  }
  const tell = () => { for (const fn of listeners) fn(); };

  async function reload() {
    let value = null;
    try { value = await backend.read(); } catch (e) { /* storage blocked: nothing owned */ }
    set(value);
    tell();
  }
  backend.watch?.(reload);

  return {
    ready() {
      if (!reading) reading = Promise.resolve().then(() => backend.read()).then(set, () => set(null));
      return reading;
    },
    has: (name) => byName.has(nameKey(name)),
    where: (name) => [...(byName.get(nameKey(name)) || [])],
    list: () => (data ? [...data.entries] : []),
    // {importedAt, format, server} of the last import, or null
    info: () => (data ? { importedAt: data.importedAt, format: data.format, server: data.server } : null),
    characters: () => [...new Set((data ? data.entries : []).map((e) => e.character).filter(Boolean))].sort((a, b) => a.localeCompare(b)),
    // Replaces everything by one import. False when it could not be kept: it is then held until the tab closes.
    async replace(value) {
      reading = Promise.resolve();
      set(value);
      tell();
      try { await backend.write(value); return true; } catch (e) { return false; }
    },
    // Rejects when the database could not be emptied, so that no page says "erased" when it is not.
    async clear() {
      await backend.remove();
      reading = Promise.resolve();
      set(null);
      tell();
    },
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
}

function indexedBackend() {
  const channel = typeof window !== 'undefined' && window.BroadcastChannel ? new BroadcastChannel(DB) : null;
  const open = () => new Promise((done, fail) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(TABLE);
    req.onsuccess = () => done(req.result);
    req.onerror = req.onblocked = () => fail(req.error);
  });
  async function run(mode, act) {
    const db = await open();
    try {
      return await new Promise((done, fail) => {
        const tx = db.transaction(TABLE, mode);
        const req = act(tx.objectStore(TABLE));
        tx.oncomplete = () => done(req.result);
        tx.onerror = tx.onabort = () => fail(tx.error);
      });
    } finally { db.close(); }
  }
  return {
    read: () => run('readonly', (s) => s.get(KEY)),
    async write(value) { await run('readwrite', (s) => s.put(value, KEY)); channel?.postMessage(0); },
    async remove() {
      // no database at all: nothing was ever kept
      if (typeof indexedDB === 'undefined') return;
      await run('readwrite', (s) => s.delete(KEY));
      channel?.postMessage(0);
    },
    watch(fn) { if (channel) channel.onmessage = fn; },
  };
}

export const owned = createStore(indexedBackend());
export const { ready, has, where, list, info, characters, replace, clear, onChange } = owned;
