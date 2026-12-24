// The store of the desk: the build, the working version (gear, conditions, fighting style), the pinned and kept
// versions, undo and redo, and the answers of POST /v1/bench. Pure of the DOM: the client, the clock and the
// persistence are given.
//
// Rules it holds:
//   - one state request at a time; a newer change waits for it, its answer is dropped and only the latest work is asked
//     (the server prices one state per visitor at a time);
//   - the last good document stays on screen; "computing" is said after `slowMs`;
//   - an error puts the working version, undo and redo back where the last good answer left them;
//   - a comparison is made under the same conditions: the pinned and kept versions are priced again when those change.
import { EMPTY_WORK, canonGear, copy, fullConditions, leanConditions, sameGear, stable } from './address.js';

export const KEPT_LABELS = ['B', 'C', 'D', 'E'];
const CACHE_MAX = 24;
const RETRY_MS = 700;

const joinSlots = (a, b) => ({ ...b, rows: [...a.rows, ...b.rows], not_emptied: a.not_emptied,
  filigrees: { weapon: b.filigrees.weapon || a.filigrees.weapon, artifact: b.filigrees.artifact || a.filigrees.artifact },
  notes: [...new Set([...a.notes, ...b.notes])] });

export function createStore({ client, persist = () => {}, clock = globalThis, slowMs = 400, slotsDelayMs = 500 } = {}) {
  const listeners = new Set();
  let session = 0;                 // one per build opened: an answer of an earlier build is nothing
  let controller = null;           // aborts what is in flight when another build is opened
  let s;
  const fresh = () => ({
    source: null, baseGear: null, work: EMPTY_WORK, doc: null, docWork: null, past: [], future: [], good: null,
    versions: [], pin: 'A', status: 'idle', error: null,
  });
  let cache = new Map();           // key -> state document
  let slotsCache = new Map();      // key -> slots document, or null when it could not be had
  let failed = new Set();          // keys of comparison states that failed: not asked again
  let slotsSupported = true;
  let running = false;
  let opening = false;             // a build is being opened: the one on screen waits
  let slowTimer = null;
  let slotsTimer = null;
  let slowLane = Promise.resolve();
  s = fresh();

  const key = (work) => stable({ gear: canonGear(work.gear), conditions: leanConditions(work.conditions), engine: work.engine || null });
  const emit = () => { for (const fn of listeners) fn(api); };
  const save = () => persist({ source: s.source, work: s.work, versions: s.versions, pin: s.pin });
  const put = (k, doc) => {
    cache.delete(k); cache.set(k, doc);
    for (const old of cache.keys()) { if (cache.size <= CACHE_MAX) break; cache.delete(old); }
  };

  // A version is only gear: it is compared under the conditions of the working version.
  const workOf = (gear) => ({ gear, conditions: s.work.conditions, engine: s.work.engine });
  const versionWork = (label) => {
    if (label === 'A') return workOf(null);
    const v = s.versions.find((x) => x.label === label);
    return v ? workOf(v.gear) : null;
  };
  // The gear normalised against the build as opened: back to the same gear is back to "no change".
  const normal = (gear) => (!gear || (s.baseGear && sameGear(gear, s.baseGear)) ? null : canonGear(gear));

  // The server takes one request of a visitor at a time: each waits for the one before, instead of being refused.
  // `still`: a state that nobody wants any more is not sent.
  let wire = null;
  const send = (view, work, extra, signal, source = s.source, still = null) => {
    const go = () => {
      if ((signal && signal.aborted) || (still && !still())) { const e = new Error('aborted'); e.name = 'AbortError'; throw e; }
      return client.send({
        view, build: { kind: source.kind, id: source.id || '' }, gear: work.gear, conditions: fullConditions(work.conditions),
        ...(work.engine ? { engine: work.engine } : {}), ...extra,
      }, source.bytes || null, { signal });
    };
    const out = wire ? wire.then(go) : new Promise((ok) => ok(go()));
    const done = out.then(() => {}, () => {}).then(() => { if (wire === done) wire = null; });
    wire = done;
    return out;
  };

  // A state, asked again a few times while the server still holds the previous one of this visitor.
  async function askState(work, source, signal, wantedStill) {
    for (let tries = 0; ; tries++) {
      try { return { doc: await send('state', work, {}, signal, source, wantedStill) }; } catch (e) {
        const again = e && ((e.code === 'rate_limited' && e.reason === 'inflight') || (e.code === 'busy' && e.reason === 'queue'));
        if (!again || tries >= 4 || !wantedStill()) return { error: e };
        await new Promise((ok) => clock.setTimeout(ok, RETRY_MS));
        if (!wantedStill()) return { error: e };
      }
    }
  }

  function setSlow(on) {
    if (on) {
      if (slowTimer === null) slowTimer = clock.setTimeout(() => { slowTimer = null; if (s.status === 'computing') { s.status = 'slow'; emit(); } }, slowMs);
    } else if (slowTimer !== null) { clock.clearTimeout(slowTimer); slowTimer = null; }
  }

  // What is missing next: the working version first, then the pinned one, then the other kept versions.
  function wanted() {
    if (!s.source) return null;
    const k = key(s.work);
    if (!cache.has(k)) return { k, work: s.work, main: true };
    if (!s.doc || key(s.docWork) !== k) { show(k, s.work); return wanted(); }
    for (const label of [s.pin, 'A', ...s.versions.map((v) => v.label)]) {
      const work = versionWork(label);
      if (!work) continue;
      const vk = key(work);
      if (!cache.has(vk) && !failed.has(vk)) return { k: vk, work, main: false };
    }
    return null;
  }

  function show(k, work) {
    s.doc = cache.get(k);
    s.docWork = work;
    s.status = 'idle';
    s.error = null;
    s.good = { work: s.work, past: s.past, future: s.future };
    setSlow(false);
    askSlots(k, work);
    emit();
  }

  function askSlots(k, work) {
    if (slotsTimer !== null) { clock.clearTimeout(slotsTimer); slotsTimer = null; }
    if (!slotsSupported || slotsCache.has(k)) return;
    const mine = session;
    slotsTimer = clock.setTimeout(() => {
      slotsTimer = null;
      lane(async () => {
        if (mine !== session || key(s.work) !== k || slotsCache.has(k) || !slotsSupported) return;
        try {
          let d = await send('slots', work, {}, controller.signal);
          if (mine !== session) return;
          slotsCache.set(k, d);
          // a large build is stopped at the server's budget: what is left is asked twice at most
          for (let n = 0; n < 2 && d.cursor && key(s.work) === k; n++) {
            emit();
            const more = await send('slots', work, { cursor: d.cursor }, controller.signal).catch(() => null);
            if (!more || mine !== session) break;
            d = joinSlots(d, more);
            slotsCache.set(k, d);
          }
        } catch (e) {
          if (mine !== session || (e && e.name === 'AbortError')) return;
          if (e && e.code === 'bad_request') slotsSupported = false;     // a server without this view: the strips stay quiet
          slotsCache.set(k, e && e.code === 'rate_limited' && e.reason !== 'inflight' ? 'limit' : null);
        }
        emit();
      });
    }, slotsDelayMs);
  }

  // Ranks, slots and the other slow views: one at a time.
  function lane(job) {
    const out = slowLane.then(job);
    slowLane = out.then(() => {}, () => {});
    return out;
  }

  async function pump() {
    if (running || opening) return;
    const next = wanted();
    if (!next) { s.status = 'idle'; setSlow(false); return; }
    running = true;
    const mine = session, signal = controller.signal;
    if (next.main) { s.status = s.status === 'slow' ? 'slow' : 'computing'; s.error = null; setSlow(true); emit(); }
    const { doc, error } = await askState(next.work, s.source, signal, () => mine === session && (!next.main || key(s.work) === next.k));
    if (mine !== session) return;           // another build was opened: its own pump runs
    running = false;
    if (doc) {
      put(next.k, doc);
      if (!next.main) emit();
    } else if (!next.main) {
      failed.add(next.k);
    } else if (key(s.work) === next.k) {
      s.status = 'idle';
      s.error = error;
      setSlow(false);
      if (s.good) { s.work = s.good.work; s.past = s.good.past; s.future = s.good.future; save(); }
      emit();
      if (!s.doc || !cache.has(key(s.work))) return;
    }
    pump();
  }

  // A new working version, undoable. Same content: nothing happens.
  function commit(next) {
    if (!s.source || key(next) === key(s.work)) return;
    s.past = [...s.past, s.work].slice(-50);
    s.future = [];
    s.work = next;
    move();
  }
  function move() {
    s.error = null;
    save();
    const k = key(s.work);
    if (cache.has(k)) show(k, s.work);                       // an undo or a redo: already priced
    else {
      if (s.status === 'idle') s.status = 'computing';
      setSlow(true);
      emit();
    }
    pump();
  }

  // An edit starts from the gear the server answered for the working version (it may have put an item in another
  // slot of the same kind, a ring into ring 1); while an answer is awaited, from what was asked.
  const gearNow = () => canonGear(s.doc && s.docWork && key(s.docWork) === key(s.work) ? s.doc.gear.value : s.work.gear || s.baseGear);

  const api = {
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    get source() { return s.source; },
    get doc() { return s.doc; },
    get work() { return s.work; },
    get baseGear() { return s.baseGear; },
    get status() { return s.status; },
    get error() { return s.error; },
    get versions() { return s.versions; },
    get pin() { return s.pin; },
    get canUndo() { return s.past.length > 0; },
    get canRedo() { return s.future.length > 0; },
    get changed() { return !!s.source && (s.work.gear !== null || Object.keys(leanConditions(s.work.conditions)).length > 0 || !!s.work.engine); },
    // The label of the version the working one is equal to, or ''.
    get label() {
      const g = stable(canonGear(s.work.gear));
      if (s.work.gear === null) return 'A';
      const v = s.versions.find((x) => stable(canonGear(x.gear)) === g);
      return v ? v.label : '';
    },
    // The document of a version under the present conditions; null while it is being computed.
    docOf(label) { const w = versionWork(label); return (w && cache.get(key(w))) || null; },
    get pinned() { return this.docOf(s.pin); },
    // {status: 'wait' | 'ok' | 'unavailable', data}
    get slots() {
      const k = s.docWork ? key(s.docWork) : '';
      const d = slotsCache.get(k);
      if (d && d !== 'limit') return { status: 'ok', data: d };
      return { status: !slotsSupported || slotsCache.has(k) ? 'unavailable' : 'wait', data: null, ...(d === 'limit' ? { why: 'limit' } : {}) };
    },

    // source: {kind: 'file'|'library'|'example', id, name, bytes}. restore(baseGear) -> {work, versions, pin} or null,
    // called once the build is accepted. A build that is refused leaves the one on screen untouched, with the error.
    async open(source, restore) {
      const mine = ++session;
      if (controller) controller.abort();
      controller = new AbortController();
      wire = null;
      running = false;
      opening = true;
      if (slotsTimer !== null) { clock.clearTimeout(slotsTimer); slotsTimer = null; }
      setSlow(false);
      if (!s.doc) { s = fresh(); s.source = source; }
      s.status = 'computing'; s.error = null;
      setSlow(true);
      emit();
      const { doc, error } = await askState(EMPTY_WORK, source, controller.signal, () => mine === session);
      if (mine !== session) return false;
      opening = false;
      setSlow(false);
      if (!doc) {
        s.status = 'idle';
        s.error = error;
        emit();
        if (s.doc) pump();                              // a change that was waiting goes on
        return false;
      }
      s = fresh();
      cache = new Map(); slotsCache = new Map(); failed = new Set();
      s.source = source;
      // the build as opened is version A, and what a link or a saved tab changes is applied on it
      s.baseGear = copy(doc.gear.value);
      put(key(s.work), doc);
      show(key(s.work), s.work);
      const saved = restore ? restore(s.baseGear) : null;
      if (saved) {
        s.versions = (saved.versions || []).filter((v) => KEPT_LABELS.includes(v.label) && v.gear).slice(0, KEPT_LABELS.length);
        s.pin = saved.pin === 'A' || s.versions.some((v) => v.label === saved.pin) ? saved.pin : 'A';
        if (saved.work) commit({ gear: normal(saved.work.gear), conditions: leanConditions(saved.work.conditions), engine: saved.work.engine || null });
      }
      save();
      emit();
      pump();
      return true;
    },

    // The whole gear of the working version (null: as opened).
    setGear(gear) { commit({ ...s.work, gear: normal(gear) }); },
    // entry: {item, augments} or null to take the slot off.
    setSlot(slot, entry) {
      const gear = gearNow();
      if (!gear) return;
      if (entry && entry.item) gear.slots[slot] = copy(entry); else delete gear.slots[slot];
      this.setGear(gear);
    },
    without(slot) {
      const gear = gearNow();
      if (!gear) return;
      if (slot === 'Filigrees') { gear.weapon_filigrees = []; gear.artifact_filigrees = []; } else delete gear.slots[slot];
      this.setGear(gear);
    },
    get gear() { return gearNow(); },
    setConditions(patch) {
      const merged = { ...fullConditions(s.work.conditions), ...patch };
      commit({ ...s.work, conditions: leanConditions(merged) });
    },
    setToggle(name, on) {
      const toggles = { ...(s.work.conditions.toggles || {}), [name]: !!on };
      // back to what the document says is on by itself: no change to keep, unless another choice of its group relies on it
      const rows = (this.doc && this.doc.conditions.toggles) || [];
      const row = rows.find((x) => x.name === name);
      if (row && row.default === !!on && !rows.some((x) => x.name !== name && x.group === row.group && toggles[x.name])) delete toggles[name];
      this.setConditions({ toggles });
    },
    setEngine(engine) { commit({ ...s.work, engine: engine || null }); },
    undo() {
      if (!s.past.length) return;
      s.future = [s.work, ...s.future];
      s.work = s.past[s.past.length - 1];
      s.past = s.past.slice(0, -1);
      move();
    },
    redo() {
      if (!s.future.length) return;
      s.past = [...s.past, s.work];
      s.work = s.future[0];
      s.future = s.future.slice(1);
      move();
    },
    reset() { commit({ ...EMPTY_WORK }); },
    // Keeps the working gear as the next version. Returns its label, or '' (nothing to keep, or four already kept).
    keep() {
      if (!s.work.gear || this.label) return '';
      const label = KEPT_LABELS.find((l) => !s.versions.some((v) => v.label === l));
      if (!label) return '';
      s.versions = [...s.versions, { label, gear: copy(s.work.gear) }].sort((a, b) => a.label.localeCompare(b.label));
      save(); emit(); pump();
      return label;
    },
    drop(label) {
      s.versions = s.versions.filter((v) => v.label !== label);
      if (s.pin === label) s.pin = 'A';
      save(); emit(); pump();
    },
    show(label) { const w = versionWork(label); if (w) commit(w); },
    setPin(label) {
      if (label !== 'A' && !s.versions.some((v) => v.label === label)) return;
      s.pin = label;
      save(); emit(); pump();
    },
    // Another view of the working version ('rank', 'fight', 'survival', 'export'), in the slow lane. extra: e.g. {rank: {...}}.
    query(view, extra = {}, { signal } = {}) {
      if (!s.source) return Promise.reject(new Error('no build'));
      const work = s.work, mine = session;
      return lane(() => {
        if (mine !== session || (signal && signal.aborted)) { const e = new Error('aborted'); e.name = 'AbortError'; return Promise.reject(e); }
        return send(view, work, extra, signal || controller.signal);
      });
    },
    // the scan of what each item brings, asked again after it was refused
    retrySlots() { if (!s.docWork) return; const k = key(s.docWork); slotsCache.delete(k); askSlots(k, s.docWork); emit(); },
    retry() { if (s.source) { s.error = null; pump(); } },
  };
  return api;
}
