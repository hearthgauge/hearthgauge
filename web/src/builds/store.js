// My builds: what this browser keeps (IndexedDB database "hearthgauge-builds", never sent): the builds, the bytes of
// the files they were opened from, and the delete codes of short links. Any part of the site may use it:
//
//   import { library, keepLink, listLinks, forgetLink } from '../builds/store.js';
//   await keepLink({ id, delete_token, name });   // after POST /v1/links; rejects with a LibraryError
//   await listLinks();                            // [{id, delete_token, name, created: 'YYYY-MM-DD'}], newest first
//   await forgetLink(id);                         // after the link was deleted
//
// Every call rejects with a LibraryError when nothing can be done; its code: 'blocked' (no storage), 'full' (the
// browser's quota), 'many' (200 builds), 'size' (100 MB), 'gone' (deleted meanwhile), 'stale' (saved by another tab),
// 'bad' (not a build). A record is read back through record.js: what is in the database is not trusted either.
import { BUILDS_MAX, FOLDER_MAX, NAME_MAX, NOTE_MAX, TOTAL_MAX, cleanFigures, cleanMeta, cleanSource, line, readEntry } from './record.js';

const DB = 'hearthgauge-builds';
const LINK_ID = /^[a-z2-7]{10}$/;

export class LibraryError extends Error {
  constructor(code) { super(code); this.name = 'LibraryError'; this.code = code; }
}
const newId = () => 'b' + Array.from(globalThis.crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('');
const fail = (e) => {
  if (e instanceof LibraryError) throw e;
  throw new LibraryError(e && e.name === 'QuotaExceededError' ? 'full' : 'blocked');
};
const fileKeys = (id) => [id, id + ':other'];
const sourceMeta = (s) => (s ? cleanSource(s) : null);
// what a record weighs: its text and its files
const measure = (meta) => ({ ...meta, bytes: JSON.stringify({ ...meta, bytes: 0 }).length + meta.fileBytes + meta.otherBytes });
const room = (metas, put) => {
  const others = metas.filter((m) => !put.some((p) => p.id === m.id));
  if (others.length + put.length > BUILDS_MAX && put.some((p) => !metas.some((m) => m.id === p.id))) throw new LibraryError('many');
  const before = metas.reduce((n, m) => n + (m.bytes || 0), 0);
  const after = others.reduce((n, m) => n + (m.bytes || 0), 0) + put.reduce((n, m) => n + m.bytes, 0);
  if (after > TOTAL_MAX && after > before) throw new LibraryError('size');      // a full list may still shrink
};

/**
 * backend: all() -> metas; files(keys) -> {key: bytes}; change(plan) with plan(metas) -> {put, del, files: [[key, bytes|null]]},
 * in one transaction (a plan that throws changes nothing); links(), putLink(x), delLink(id); clear(); watch(fn), tell().
 */
export function createLibrary(backend, { now = () => Date.now(), id = newId } = {}) {
  const listeners = new Set();
  const changed = () => { backend.tell?.(); };
  backend.watch?.(() => { for (const fn of listeners) fn(); });

  async function change(plan) {
    let out;
    try { await backend.change((metas) => { const p = plan(metas); out = p.result; return p; }); } catch (e) { fail(e); }
    changed();
    return out;
  }
  const clean = (m) => cleanMeta(m, now());

  // A new record from what is given: {meta, files}.
  function make(record, keptId) {
    const source = sourceMeta(record.source);
    const stamp = now();
    const meta = source && clean({ created: stamp, changed: stamp, ...record, id: keptId, source, other: sourceMeta(record.other), rev: 1 });
    if (!meta) throw new LibraryError('bad');
    const [own, second] = fileKeys(keptId);
    const files = [[own, source.kind === 'file' ? record.source.bytes : null], [second, meta.other?.kind === 'file' ? record.other.bytes : null]];
    return { meta: measure({ ...meta, fileBytes: files[0][1]?.length || 0, otherBytes: files[1][1]?.length || 0 }), files };
  }

  async function full(meta) {
    const [own, second] = fileKeys(meta.id);
    let files;
    try { files = await backend.files([own, second]); } catch (e) { fail(e); }
    const source = meta.source.kind === 'file' ? { ...meta.source, bytes: files[own] } : meta.source;
    let other = meta.other?.kind === 'file' ? { ...meta.other, bytes: files[second] } : meta.other;
    if (other?.kind === 'file' && !(other.bytes instanceof Uint8Array)) other = null;
    if (source.kind === 'file' && !(source.bytes instanceof Uint8Array)) return null;
    return { ...meta, source, other };
  }

  async function list() {
    let metas;
    try { metas = await backend.all(); } catch (e) { fail(e); }
    return metas.map(clean).filter((m) => m && m.id).sort((a, b) => b.changed - a.changed);
  }
  const meta = async (key) => (await list()).find((m) => m.id === key) || null;

  // one record changed by fn(meta) -> meta
  const edit = (key, fn) => change((metas) => {
    const old = clean(metas.find((m) => m.id === key));
    if (!old) throw new LibraryError('gone');
    const { next, files = [] } = fn(old);
    room(metas, [next]);
    return { put: [next], files, result: next };
  });

  return {
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    list,
    meta,
    /** The record with its file's bytes, or null. */
    async get(key) { const m = await meta(key); return m && full(m); },

    add(record) {
      const made = make(record, id());
      return change((metas) => { room(metas, [made.meta]); return { put: [made.meta], files: made.files, result: made.meta }; });
    },

    // The work of a build, saved over revision `rev`: refused when another tab saved meanwhile.
    save(key, { work, versions, pin, other, figures }, rev) {
      return edit(key, (old) => {
        if (old.rev !== rev) throw new LibraryError('stale');
        const next = clean({ ...old, work, versions, pin, other: sourceMeta(other), figures, rev: rev + 1, changed: now() });
        if (!next) throw new LibraryError('bad');
        // the build's own file stays as it is
        const bytes = next.other?.kind === 'file' ? other.bytes : null;
        return { next: measure({ ...next, otherBytes: bytes?.length || 0 }), files: [[fileKeys(key)[1], bytes]] };
      });
    },

    // Name, folder, note, the switch of the automatic save, figures computed again: none of them is a new revision.
    update(key, patch) {
      return edit(key, (old) => {
        const next = { ...old };
        if ('name' in patch) next.name = line(patch.name, NAME_MAX) || old.name;
        if ('folder' in patch) next.folder = line(patch.folder, FOLDER_MAX);
        if ('note' in patch) next.note = line(patch.note, NOTE_MAX);
        if ('auto' in patch) next.auto = !!patch.auto;
        if (patch.figures) next.figures = cleanFigures(patch.figures);
        if ('name' in patch || 'folder' in patch || 'note' in patch) next.changed = now();
        return { next: measure(next) };
      });
    },

    async duplicate(key, name) {
      const record = await this.get(key);
      if (!record) throw new LibraryError('gone');
      const { created, changed: at, rev, ...rest } = record;
      return this.add({ ...rest, name });
    },

    /** Deletes, and returns the record so that restore() can put it back. */
    async remove(key) {
      const record = await this.get(key);
      await change(() => ({ del: [key], files: fileKeys(key).map((k) => [k, null]) }));
      return record;
    },
    async restore(record) {
      const made = make(record, record.id);
      made.meta = { ...made.meta, rev: record.rev, created: record.created, changed: record.changed };
      return change((metas) => { room(metas, [made.meta]); return { put: [made.meta], files: made.files, result: made.meta }; });
    },

    /** The entries of an export file, one by one. {added, refused: [{index, name, why}]}. */
    async importAll(entries) {
      const refused = [];
      let added = 0;
      const have = new Map((await list()).map((m) => [m.id, m]));
      const content = (m) => JSON.stringify([m.name, m.folder, m.note, m.source.kind, m.source.id || m.source.name || m.source.nid, m.work, m.versions]);
      for (const [i, entry] of entries.slice(0, 2 * BUILDS_MAX).entries()) {
        const read = readEntry(entry, now());
        const no = (why) => refused.push({ index: i + 1, name: read.record ? read.record.name : read.name, why });
        if (!read.record) { no(read.refused); continue; }
        const { record } = read;
        const same = have.get(record.id);
        if (same && content(same) === content(cleanMeta(record))) { no('here'); continue; }
        try {
          const made = make(record, record.id && !same ? record.id : id());
          made.meta = { ...made.meta, created: record.created, changed: record.changed };
          await change((metas) => { room(metas, [made.meta]); return { put: [made.meta], files: made.files }; });
          have.set(made.meta.id, made.meta);
          added += 1;
        } catch (e) {
          no(e.code);
          if (e.code === 'blocked') break;
        }
      }
      if (entries.length > 2 * BUILDS_MAX) refused.push({ index: 2 * BUILDS_MAX + 1, name: '', why: 'rest' });
      return { added, refused };
    },

    /** Every build and every delete code. */
    async clear() {
      try { await backend.clear(); } catch (e) { fail(e); }
      changed();
    },

    async keepLink({ id: key, delete_token: token, name = '' }) {
      if (!LINK_ID.test(key) || typeof token !== 'string' || !token || token.length > 200) throw new LibraryError('bad');
      try { await backend.putLink({ id: key, delete_token: token, name: line(name, NAME_MAX), created: new Date(now()).toISOString().slice(0, 10) }); } catch (e) { fail(e); }
    },
    async listLinks() {
      let links;
      try { links = await backend.links(); } catch (e) { fail(e); }
      return links.filter((l) => l && LINK_ID.test(l.id) && typeof l.delete_token === 'string' && l.delete_token.length <= 200)
        .map((l) => ({ id: l.id, delete_token: l.delete_token, name: line(l.name, NAME_MAX), created: line(l.created, 10) }))
        .sort((a, b) => b.created.localeCompare(a.created));
    },
    async forgetLink(key) {
      try { await backend.delLink(key); } catch (e) { fail(e); }
    },
  };
}

export function indexedBackend() {
  const channel = typeof window !== 'undefined' && window.BroadcastChannel ? new BroadcastChannel(DB) : null;
  const open = () => new Promise((done, no) => {
    if (typeof indexedDB === 'undefined') { no(new LibraryError('blocked')); return; }
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => {
      req.result.createObjectStore('builds', { keyPath: 'id' });
      req.result.createObjectStore('files');
      req.result.createObjectStore('links', { keyPath: 'id' });
    };
    req.onsuccess = () => done(req.result);
    req.onerror = req.onblocked = () => no(req.error);
  });
  // act(transaction) returns a function read once the transaction is complete
  async function run(tables, mode, act) {
    const db = await open();
    try {
      return await new Promise((done, no) => {
        const tx = db.transaction(tables, mode);
        let thrown = null, result;
        tx.oncomplete = () => done(result && result());
        tx.onerror = tx.onabort = () => no(thrown || tx.error);
        result = act(tx, (e) => { thrown = e; tx.abort(); });
      });
    } finally { db.close(); }
  }
  const all = (table) => run([table], 'readonly', (tx) => { const r = tx.objectStore(table).getAll(); return () => r.result; });
  return {
    all: () => all('builds'),
    files: (keys) => run(['files'], 'readonly', (tx) => {
      const found = keys.map((k) => [k, tx.objectStore('files').get(k)]);
      return () => Object.fromEntries(found.map(([k, r]) => [k, r.result]));
    }),
    change: (plan) => run(['builds', 'files'], 'readwrite', (tx, abort) => {
      const builds = tx.objectStore('builds');
      const read = builds.getAll();
      read.onsuccess = () => {
        try {
          const { put = [], del = [], files = [] } = plan(read.result);
          for (const m of put) builds.put(m);
          for (const k of del) builds.delete(k);
          const bytes = tx.objectStore('files');
          for (const [k, b] of files) if (b) bytes.put(b, k); else bytes.delete(k);
        } catch (e) { abort(e); }
      };
    }),
    links: () => all('links'),
    putLink: (x) => run(['links'], 'readwrite', (tx) => { tx.objectStore('links').put(x); }),
    delLink: (k) => run(['links'], 'readwrite', (tx) => { tx.objectStore('links').delete(k); }),
    clear: () => run(['builds', 'files', 'links'], 'readwrite', (tx) => { for (const t of ['builds', 'files', 'links']) tx.objectStore(t).clear(); }),
    watch(fn) { if (channel) channel.onmessage = fn; },
    tell() { channel?.postMessage(0); },
  };
}

export const library = createLibrary(indexedBackend());
export const keepLink = (link) => library.keepLink(link);
export const listLinks = () => library.listLinks();
export const forgetLink = (key) => library.forgetLink(key);
