// The build of the workbench and its record in My builds: keep, save the later changes, and never write over what
// another tab saved. Pure of the DOM: the desk's store, the library, the tab's memory and the clock are given.
//
// status: 'none' (not kept) | 'saved' (the record holds what is on screen) | 'saving' | 'dirty' (automatic save off) |
//         'conflict' (saved by another tab meanwhile) | 'mismatch' (the kept changes did not open as they were: nothing is
//         written) | 'failed' (error: the code of the LibraryError)
import { keyOf } from '../desk/session.js';
import { figuresOf, signature, workPart } from './record.js';

/** "Name", "Name (2)", ...: a new record never looks like one already there. */
export function freeName(name, metas) {
  const taken = new Set(metas.map((m) => m.name));
  const base = (name || 'Unnamed build').slice(0, 70);
  let out = base;
  for (let n = 2; taken.has(out); n++) out = `${base} (${n})`;
  return out;
}

export function createKeeper({ desk, lib, tab, soon = (f) => setTimeout(f, 0), onChange = () => {} }) {
  const state = { status: 'none', meta: null, error: '' };
  const memo = new Map();                  // source object -> its link, as long as the page lives
  let link = null;                         // {source, id, rev, sig: what was saved, broken}
  let seen = null;                         // the source the state speaks of
  let chain = Promise.resolve(), pending = false;

  const current = () => ({ work: desk.work, versions: desk.versions, pin: desk.pin });
  const snapshot = () => ({ source: desk.source, ...current(), other: desk.other ? desk.other.source : null, figures: figuresOf(desk.doc) });
  const ready = () => !!desk.source && !!desk.doc && desk.status === 'idle';
  const set = (status, meta = state.meta, error = '') => {
    state.status = status; state.meta = meta; state.error = error;
    onChange(state);
  };
  const remember = () => tab.set(link && { key: keyOf(link.source), id: link.id, rev: link.rev, sig: link.sig, w: workPart(desk.work) });
  const linkTo = (meta, sig) => {
    seen = desk.source;
    link = { source: desk.source, id: meta.id, rev: meta.rev, sig, broken: false };
    memo.set(link.source, link);
  };
  const unlink = () => { if (link) memo.delete(link.source); link = null; tab.set(null); };

  // which record the build on screen is, if any: known to this page, opened from My builds, or saved by the tab before a reload
  async function associate() {
    const source = desk.source;
    if (memo.has(source)) return memo.get(source);
    if (source.keptId) {
      const meta = await lib.meta(source.keptId);
      if (!meta) return null;
      // opened from the list: the desk must show what the record holds, else it is never written over
      return { source, id: meta.id, rev: meta.rev, sig: signature(current()), broken: workPart(desk.work) !== workPart(meta.work) };
    }
    const t = tab.get();
    if (!t || t.key !== keyOf(source) || t.w !== workPart(desk.work)) return null;
    return { source, id: t.id, rev: t.rev, sig: t.sig, broken: false };
  }

  async function write() {
    const sig = signature(current()), at = link, snap = snapshot();
    set('saving');
    try {
      const meta = await lib.save(at.id, snap, at.rev);
      at.rev = meta.rev; at.sig = sig;
      if (link !== at) return;
      remember();
      set('saved', meta);
    } catch (e) {
      if (link !== at) return;
      if (e.code === 'gone') { unlink(); set('none', null, 'gone'); } else if (e.code === 'stale') set('conflict'); else set('failed', state.meta, e.code);
    }
  }

  async function check() {
    if (!desk.source || !desk.doc) return;
    if (desk.source !== seen) { seen = desk.source; link = null; set('none', null); }
    if (desk.status !== 'idle') {          // being computed: not yet saved
      if (link && state.status === 'saved' && signature(current()) !== link.sig) set(state.meta.auto ? 'saving' : 'dirty');
      return;
    }
    if (!link) {
      const found = await associate();
      if (!found || found.source !== desk.source) return;
      link = found; memo.set(link.source, link);
      const meta = await lib.meta(link.id);
      // figures of an earlier engine are computed again
      if (meta && !link.broken && signature(meta) === signature(current()) && JSON.stringify(meta.figures) !== JSON.stringify(figuresOf(desk.doc))) {
        await lib.update(link.id, { figures: figuresOf(desk.doc) }).catch(() => {});
      }
    }
    const meta = await lib.meta(link.id);
    if (!meta) { const had = state.status !== 'none'; unlink(); set('none', null, had ? 'gone' : ''); return; }
    state.meta = meta;
    if (link.broken) { set('mismatch', meta); return; }
    const sig = signature(current());
    if (meta.rev !== link.rev) {
      if (signature(meta) !== sig) { remember(); set('conflict', meta); return; }
      link.rev = meta.rev; link.sig = sig;                  // the other tab saved the very same thing
    }
    if (sig === link.sig) { remember(); set('saved', meta); } else if (!meta.auto) { remember(); set('dirty', meta); } else await write();
  }

  const run = (job) => { chain = chain.then(job).catch((e) => set('failed', state.meta, e.code || 'blocked')); return chain; };
  function schedule() {
    if (pending) return;
    pending = true;
    soon(() => { pending = false; run(check); });
  }
  desk.subscribe(schedule);
  lib.onChange(schedule);
  schedule();

  // a new record of what is on screen, which the tab then saves into
  const add = (suffix) => run(async () => {
    if (!ready()) return;
    const sig = signature(current()), snap = snapshot();
    const name = freeName((state.meta ? state.meta.name : desk.doc.build.name) + suffix, await lib.list());
    const meta = await lib.add({ ...snap, name, folder: state.meta?.folder || '', auto: true });
    linkTo(meta, sig);
    remember();
    set('saved', meta);
    schedule();
  });

  return {
    state,
    settled: () => chain,
    keep: () => add(''),
    copy: (suffix = ' (copy)') => add(suffix),
    saveNow: () => run(async () => { if (link && !link.broken && ready()) await write(); }),
    // over what the other tab saved, or over a record that did not open as it was: asked for by name
    overwrite: () => run(async () => {
      if (!link || !ready()) return;
      const meta = await lib.meta(link.id);
      if (!meta) { unlink(); set('none', null, 'gone'); return; }
      link.rev = meta.rev; link.broken = false;
      await write();
    }),
    update: (patch) => run(async () => { if (link) { state.meta = await lib.update(link.id, patch); onChange(state); schedule(); } }),
    get id() { return link ? link.id : ''; },
  };
}
