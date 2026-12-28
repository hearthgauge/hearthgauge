// The store of the desk: the build, the working version (gear, character, conditions, fighting style), the pinned and kept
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
import { SLOW } from './client.js';
import { keyOf } from './session.js';

// groups whose switches can be on together; the combat modes exclude each other without a group of their own (service/bench/state.py)
const FREE_GROUPS = new Set(['', 'User', 'Stances', 'Boosts', 'Metamagics']);
const COMBAT_MODES = new Set(['Power Attack', 'Precision', 'Combat Expertise', 'Defensive Fighting', 'Resilience']);
const EXCLUDES = (a, b) => (a.group === b.group && !FREE_GROUPS.has(a.group || '')) || (COMBAT_MODES.has(a.name) && COMBAT_MODES.has(b.name));

export const KEPT_LABELS = ['B', 'C', 'D', 'E'];
const CACHE_MAX = 24;
const RETRY_MS = 700;
const SCAN_TRIES = 40, SCAN_RETRY_MS = 1200;      // a scan that runs is stopped by the server well before
// the server still holds the visitor's previous request, or its line is full
const isHeld = (e) => !!e && ((e.code === 'rate_limited' && e.reason === 'inflight') || (e.code === 'busy' && e.reason === 'queue'));
const PICKABLE = new Set(['file', 'example']);          // the builds whose file holds lives, builds and gear sets
// the keys of an object that say something, or null
const said = (o) => {
  const list = Object.entries(o || {}).filter(([, v]) => v !== null && v !== undefined && v !== false && v !== '' && !(Array.isArray(v) && !v.length));
  return list.length ? Object.fromEntries(list) : null;
};
// a part that says nothing is absent from the work, so that two equal versions are written alike
const withPart = (work, name, value) => { const out = { ...work }; if (value) out[name] = value; else delete out[name]; return out; };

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
    bases: new Map(), charBases: new Map(),            // per pick: the gear and the character as opened
    others: new Map(),                                 // id -> source of a second build (work.other.id names one)
  });
  let cache = new Map();           // key -> state document
  let slotsCache = new Map();      // key -> slots document, or null when it could not be had
  let failed = new Set();          // keys of comparison states that failed: not asked again
  let slotsSupported = true;
  let running = false;
  let opening = false;             // a build is being opened: the one on screen waits
  let slowTimer = null;
  let slotsTimer = null;
  let scan = null;                 // the slot scan not answered yet: {k, ctl, ahead, sent}
  const holds = new Set();         // who holds the slot scans: the character tab being edited, a run of Improve
  let held = false;
  let slowWire = null;
  let asked = 0;                   // slow views the reader asked for, not answered yet: no scan starts or stays in line meanwhile
  const partial = new Set();       // the scans in slotsCache that were taken out before their last answer
  let stateOut = null, charOut = null;
  let slowLane = Promise.resolve();
  s = fresh();

  // what the figures depend on; the aims and the second build of a version are not part of it
  const key = (work) => stable({ gear: canonGear(work.gear), character: work.character || null, conditions: leanConditions(work.conditions), engine: work.engine || null, pick: work.pick || null });
  const whole = (work) => key(work) + stable([work.aims || null, work.other || null]);
  const pickOf = (work) => stable((work && work.pick) || null);
  const emit = () => { for (const fn of listeners) fn(api); };
  const save = () => persist({ source: s.source, work: s.work, versions: s.versions, pin: s.pin, other: (s.work.other && s.others.get(s.work.other.id)) || null });
  const put = (k, doc) => {
    cache.delete(k); cache.set(k, doc);
    for (const old of cache.keys()) { if (cache.size <= CACHE_MAX) break; cache.delete(old); }
  };

  // A version is gear and character (of one pick): it is compared under the conditions of the working version.
  const workOf = (gear, character, pick) => withPart({ ...s.work, gear, character }, 'pick', pick);
  const versionWork = (label) => {
    if (label === 'A') return workOf(null, null, s.work.pick);
    const v = s.versions.find((x) => x.label === label);
    return v ? workOf(v.gear, v.character, v.pick) : null;
  };
  // The gear normalised against the build as opened: back to the same gear is back to "no change".
  const normal = (gear) => (!gear || (s.baseGear && sameGear(gear, s.baseGear)) ? null : canonGear(gear));

  // The server takes one quick and one slow request (SLOW) of a visitor at a time: each waits for the one before of its
  // kind, instead of being refused. A change never waits for a ranking or a scan.
  // `still`: a state that nobody wants any more is not sent.
  let wire = null;
  // A new character ("new" build) has no file: its own character and fighting style go with every request.
  const send = (view, work, extra, signal, source = s.source, still = null, onWait = undefined) => {
    const go = () => {
      if ((signal && signal.aborted) || (still && !still())) { const e = new Error('aborted'); e.name = 'AbortError'; throw e; }
      const engine = work.engine || source.engine, character = work.character || source.character;
      return client.send({
        view, build: { kind: source.kind, id: source.id || '', ...(work.pick && PICKABLE.has(source.kind) ? { pick: work.pick } : {}) }, gear: work.gear || source.gear || null, conditions: fullConditions(work.conditions),
        ...(engine ? { engine } : {}), ...(character ? { character } : {}), ...extra,
      }, source.bytes || null, { signal, onWait });
    };
    const slow = SLOW.has(view);
    // The character waits for a state only, a state for whatever quick view is out.
    const before = slow ? slowWire : view === 'character' ? stateOut : view === 'state' && charOut ? Promise.all([wire, charOut]) : wire;
    const out = before ? before.then(go) : new Promise((ok) => ok(go()));
    const done = out.then(() => {}, () => {}).then(() => {
      if (wire === done) wire = null;
      if (slowWire === done) slowWire = null;
      if (stateOut === done) stateOut = null;
      if (charOut === done) charOut = null;
    });
    if (slow) slowWire = done; else if (view === 'character') charOut = done; else wire = done;
    if (view === 'state') stateOut = done;
    return out;
  };

  // A state, asked again a few times while the server still holds the previous one of this visitor.
  async function askState(work, source, signal, wantedStill) {
    for (let tries = 0; ; tries++) {
      try { return { doc: await send('state', work, {}, signal, source, wantedStill) }; } catch (e) {
        if (!isHeld(e) || tries >= 4 || !wantedStill()) return { error: e };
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
    if (scan && scan.k !== k) dropScan();
    s.doc = cache.get(k);
    s.docWork = work;
    const pick = pickOf(work);
    if (!work.gear && !s.bases.has(pick)) s.bases.set(pick, copy(s.doc.gear.value));
    s.baseGear = s.bases.get(pick) || s.baseGear;
    s.status = 'idle';
    s.error = null;
    s.good = { work: s.work, past: s.past, future: s.future };
    setSlow(false);
    askSlots(k, work);
    emit();
  }

  // What each item brings, for the version on screen: asked by itself after each state. It waits in the server's line; a
  // change of the gear takes it out.
  const scanned = (k) => slotsCache.has(k) && !partial.has(k);
  function askSlots(k, work, delay = slotsDelayMs) {
    if (slotsTimer !== null) { clock.clearTimeout(slotsTimer); slotsTimer = null; }
    if (held || !slotsSupported || scanned(k) || (scan && scan.k === k)) return;
    dropScan();
    const session0 = session;
    slotsTimer = clock.setTimeout(() => {
      slotsTimer = null;
      if (held || asked || session0 !== session || key(s.work) !== k || scanned(k) || !slotsSupported) return;
      const mine = scan = { k, ctl: new AbortController(), ahead: 0, sent: false };
      lane(() => (scan === mine ? runScan(mine, work) : null));
    }, delay);
  }
  async function runScan(mine, work) {
    const { k } = mine, live = () => scan === mine;
    const once = async (extra) => {
      for (let tries = 0; ; tries++) {
        mine.sent = true;
        try {
          return await send('slots', work, extra, mine.ctl.signal, s.source, live, (n) => {
            if (!live() || n === mine.ahead) return;
            mine.ahead = n;
            if (n && asked) dropScan();                       // the reader's own request is waiting behind it
            emit();
          });
        } catch (e) {
          // the scan of the gear before is still ending on the server; a full line is not insisted on
          if (!e || e.code !== 'rate_limited' || e.reason !== 'inflight' || tries >= SCAN_TRIES || !live()) throw e;
          if (!asked) await new Promise((ok) => clock.setTimeout(ok, SCAN_RETRY_MS));
          if (asked) dropScan();                              // asked before or during the pause: the reader's request goes first
          if (!live()) throw e;
        }
      }
    };
    try {
      let d = partial.has(k) && slotsCache.get(k);              // a scan taken out half way goes on from there
      if (!d) {
        d = await once({});
        if (!live()) return;
        slotsCache.set(k, d);
      }
      // a large build is stopped at the server's budget: what is left is asked twice at most
      for (let n = 0; n < 2 && d.cursor && !held; n++) {
        partial.add(k);
        if (asked) { dropScan(); return; }                    // the reader's own request first
        emit();
        const more = await once({ cursor: d.cursor }).catch(() => null);
        if (!live()) return;
        if (!more) break;
        d = joinSlots(d, more);
        slotsCache.set(k, d);
      }
    } catch (e) {
      if (!live()) return;
      if (e && e.code === 'bad_request') slotsSupported = false;     // a server without this view: the strips stay quiet
      slotsCache.set(k, e && e.code === 'rate_limited' && e.reason !== 'inflight' ? { limit: e.retryAfter || 0 } : null);
    }
    if (!live()) return;
    partial.delete(k);
    scan = null;
    emit();
  }
  function dropScan() {
    if (!scan) return;
    const old = scan;
    scan = null;
    old.ctl.abort();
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
      if (s.docWork) askSlots(key(s.docWork), s.docWork);          // the change took its scan out
      emit();
      if (!s.doc || !cache.has(key(s.work))) return;
    }
    pump();
  }

  // A new working version, undoable. Same content: nothing happens.
  function commit(next) {
    if (!s.source || whole(next) === whole(s.work)) return;
    s.past = [...s.past, s.work].slice(-50);
    s.future = [];
    s.work = next;
    move();
  }
  function move() {
    s.error = null;
    save();
    const k = key(s.work);
    if (scan && scan.k !== k) dropScan();
    if (cache.has(k)) show(k, s.work);                       // an undo or a redo: already priced
    else {
      if (s.status === 'idle') s.status = 'computing';
      setSlow(true);
      emit();
    }
    pump();
  }

  // A part that changes no figure of the build is no step of undo: every step of the history carries the present one.
  function carry(part, value) {
    const at = (w) => (value ? { ...w, [part]: value } : withPart(w, part, null));
    const same = s.good && s.good.work === s.work;
    s.work = at(s.work); s.past = s.past.map(at); s.future = s.future.map(at);
    if (s.good) s.good = same ? { work: s.work, past: s.past, future: s.future } : { work: at(s.good.work), past: s.good.past.map(at), future: s.good.future.map(at) };
    save(); emit();
  }

  // An edit starts from the gear the server answered for the working version (it may have put an item in another
  // slot of the same kind, a ring into ring 1); while an answer is awaited, from what was asked.
  const gearNow = () => canonGear(s.doc && s.docWork && key(s.docWork) === key(s.work) ? s.doc.gear.value : s.work.gear || s.baseGear);

  const api = {
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    get source() { return s.source; },
    get doc() { return s.doc; },
    get work() { return s.work; },
    // The character as opened, once known: a new build brings it, else the first answer of view "character" tells it.
    get characterBase() { return (s.source && s.source.character) || s.charBases.get(pickOf(s.work)) || null; },
    setCharacterBase(value) { s.charBases.set(pickOf(s.work), value); },
    get baseGear() { return s.baseGear; },
    get status() { return s.status; },
    get error() { return s.error; },
    get versions() { return s.versions; },
    get pin() { return s.pin; },
    get canUndo() { return s.past.length > 0; },
    get canRedo() { return s.future.length > 0; },
    get changed() { return !!s.source && (s.work.gear !== null || !!s.work.character || stable(leanConditions(s.work.conditions)) !== stable(leanConditions(s.source.opened)) || !!s.work.engine); },
    // The label of the version the working one is equal to, or ''.
    get label() {
      const mine = (x) => stable([canonGear(x.gear), x.character || null, x.pick || null]);
      const g = mine(s.work);
      if (s.work.gear === null && !s.work.character) return 'A';
      const v = s.versions.find((x) => mine(x) === g);
      return v ? v.label : '';
    },
    // The document of a version under the present conditions; null while it is being computed.
    docOf(label) { const w = versionWork(label); return (w && cache.get(key(w))) || null; },
    get pinned() { return this.docOf(s.pin); },
    // {status: 'wait' | 'ok' | 'unavailable', data, ahead, why}; ahead: how many are before the scan in the server's line
    get slots() {
      const k = s.docWork ? key(s.docWork) : '';
      const d = slotsCache.get(k);
      if (d && !('limit' in d)) return { status: 'ok', data: d };
      if (held && slotsSupported && !slotsCache.has(k)) return { status: 'unavailable', data: null, why: holds.has('run') ? 'run' : 'held' };
      const wait = slotsSupported && !slotsCache.has(k);
      return { status: wait ? 'wait' : 'unavailable', data: null, ...(wait && scan && scan.k === k && scan.ahead ? { ahead: scan.ahead } : {}), ...(d ? { why: 'limit', ...(d.limit > 0 ? { retryAfter: d.limit } : {}) } : {}) };
    },
    // A scan is charged like a ranking: editing would use up the hour.
    // Each holder lets go of its own hold only (the page's paint would otherwise end the hold of a run).
    holdSlots(on, who = 'tab') {
      if (on) holds.add(who); else holds.delete(who);
      if (held === holds.size > 0) return;
      held = holds.size > 0;
      if (slotsTimer !== null) { clock.clearTimeout(slotsTimer); slotsTimer = null; }
      if (held) dropScan();
      else if (s.docWork) askSlots(key(s.docWork), s.docWork);
    },

    // source: {kind: 'file'|'library'|'example'|'new', id, name, bytes}. restore(baseGear) -> {work, versions, pin, other} or
    // null (other: the source of the second build work.other names), called once the build is accepted. pick: which life,
    // build and gear set of the file to open. A build that is refused leaves the one on screen untouched, with the error.
    async open(source, restore, pick = null) {
      const mine = ++session;
      if (controller) controller.abort();
      controller = new AbortController();
      if (slotsTimer !== null) { clock.clearTimeout(slotsTimer); slotsTimer = null; }
      dropScan();
      wire = slowWire = null;
      asked = 0;
      stateOut = charOut = null;
      running = false;
      opening = true;
      setSlow(false);
      if (!s.doc) { s = fresh(); s.source = source; }
      s.status = 'computing'; s.error = null;
      setSlow(true);
      emit();
      const first = withPart({ ...EMPTY_WORK, conditions: source.opened || EMPTY_WORK.conditions }, 'pick', PICKABLE.has(source.kind) && said(pick));
      const { doc, error } = await askState(first, source, controller.signal, () => mine === session);
      if (mine !== session) return false;
      opening = false;
      setSlow(false);
      if (!doc) {
        s.status = 'idle';
        s.error = error;
        emit();
        if (s.docWork) askSlots(key(s.docWork), s.docWork);
        if (s.doc) pump();                              // a change that was waiting goes on
        return false;
      }
      s = fresh();
      cache = new Map(); slotsCache = new Map(); partial.clear(); failed = new Set();
      s.source = source;
      // the build as opened is version A, and what a link or a saved tab changes is applied on it
      s.work = first;
      put(key(s.work), doc);
      show(key(s.work), s.work);
      const saved = restore ? restore(s.baseGear) : null;
      if (saved) {
        s.versions = (saved.versions || []).filter((v) => KEPT_LABELS.includes(v.label) && (v.gear || v.character)).slice(0, KEPT_LABELS.length);
        if (saved.other) s.others.set(keyOf(saved.other), saved.other);
        s.pin = saved.pin === 'A' || s.versions.some((v) => v.label === saved.pin) ? saved.pin : 'A';
        const w = saved.work;
        if (w) {
          let next = { ...first, gear: normal(w.gear), character: w.character || null, conditions: leanConditions(w.conditions), engine: w.engine || null };
          next = withPart(next, 'aims', said(w.aims));
          // the aims are no step of the history: they are there before the first one
          if (next.aims) s.work = withPart(s.work, 'aims', next.aims);
          commit(withPart(next, 'other', w.other && s.others.has(w.other.id) ? w.other : null));
        }
      }
      save();
      emit();
      pump();
      return true;
    },

    // The whole gear of the working version (null: as opened).
    setGear(gear) { commit({ ...s.work, gear: normal(gear) }); },
    // One part of the character or several (the keys given replace); null: the character as opened. Back to it is no change.
    setCharacter(patch) {
      const base = this.characterBase, now = s.work.character || base;
      if (patch && !now) return;
      const next = patch && { ...now, ...patch };
      commit({ ...s.work, character: next && stable(next) !== stable(base) ? next : null });
    },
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
      const others = row ? rows.filter((x) => x.name !== name) : [];
      // of stances that exclude each other, the last one switched on wins
      if (on) for (const x of others) if (EXCLUDES(x, row) && toggles[x.name]) delete toggles[x.name];
      if (row && row.default === !!on && !others.some((x) => (x.group === row.group || EXCLUDES(x, row)) && x.name in toggles)) delete toggles[name];
      this.setConditions({ toggles });
    },
    setEngine(engine) { commit({ ...s.work, engine: engine || null }); },
    // Another life, build or gear set of the file: {life, build, gear_set}, each optional; null: the active ones. The
    // changes of gear and character belong to the one left, so they are dropped (undo brings them back).
    setPick(pick) {
      if (!s.source || !PICKABLE.has(s.source.kind)) return;
      commit(withPart({ ...s.work, gear: null, character: null }, 'pick', said(pick)));
    },
    // {locks, bans, keep, goal, own, no_raid}; the keys given replace. They change no figure, so they are no step of undo:
    // every version of the history carries the present ones.
    get aims() { return s.work.aims || {}; },
    setAims(patch) {
      const aims = said({ ...s.work.aims, ...patch });
      if (!s.source || stable(aims) === stable(s.work.aims || null)) return;
      carry('aims', aims);
    },
    // The second build of a comparison: {id, name, gear, character, engine, pick, source}, or null.
    get other() { const o = s.work.other; return o && s.others.has(o.id) ? { ...o, source: s.others.get(o.id) } : null; },
    // source as for open(); over: {name, gear, character, engine, pick} on top of it. null: no second build.
    setOther(source, over = {}) {
      if (!source) return carry('other', null);
      const id = keyOf(source);
      s.others.set(id, source);
      const { name = source.name || '', gear = null, character = null, engine = null, pick = null } = over;
      carry('other', { id, name, gear: canonGear(gear), character, engine, pick: said(pick) });
    },
    // The state document of the second build under the conditions of the working version (its switches apart: they are of
    // one build). Resolves with null when there is none.
    async priceOther({ signal } = {}) {
      const o = this.other, mine = session;
      if (!o) return null;
      const work = withPart({ gear: o.gear, character: o.character, engine: o.engine, conditions: { ...s.work.conditions, toggles: {} } }, 'pick', o.pick);
      const k = o.id + key(work);
      if (cache.has(k)) return cache.get(k);
      const { doc, error } = await askState(work, o.source, signal || controller.signal, () => mine === session && !(signal && signal.aborted));
      if (error) throw error;
      put(k, doc);
      return doc;
    },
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
    // back to the build as opened; which one of the file, the aims and the second build stay
    reset() { commit({ ...s.work, ...EMPTY_WORK, conditions: s.source?.opened || {} }); },
    // Keeps the working gear and character as the next version. Returns its label, or '' (nothing to keep, or four already kept).
    keep() {
      const { gear, character } = s.work;
      if ((!gear && !character) || this.label) return '';
      const label = KEPT_LABELS.find((l) => !s.versions.some((v) => v.label === l));
      if (!label) return '';
      s.versions = [...s.versions, withPart({ label, gear: copy(gear), character: copy(character) }, 'pick', copy(s.work.pick))].sort((a, b) => a.label.localeCompare(b.label));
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
    // The state of another build with its own work: a link checks its copy against the build on screen.
    priceAs(source, work) { return send('state', work, {}, controller.signal, source); },
    // Another view of the working version ('rank', 'fight', 'survival', 'export', 'character'). extra: e.g. {rank: {...}}.
    query(view, extra = {}, { signal, onWait } = {}) {
      if (!s.source) return Promise.reject(new Error('no build'));
      const work = s.work, mine = session;
      const go = () => {
        if (mine !== session || (signal && signal.aborted)) { const e = new Error('aborted'); e.name = 'AbortError'; return Promise.reject(e); }
        return send(view, work, extra, signal || controller.signal, s.source, null, onWait);
      };
      if (!SLOW.has(view)) return go();                               // a quick view is not behind the slow ones
      // what the reader asks for does not wait behind the scan's place in line: the scan is asked again afterwards
      if (scan && (!scan.sent || scan.ahead)) dropScan();
      asked++;
      const out = lane(go);
      // a refused request is sent again by its caller (slot/run.js): the scan leaves it the time
      const after = (delay) => { if (mine !== session) return; asked--; if (!asked && s.docWork) askSlots(key(s.docWork), s.docWork, delay); };
      out.then(() => after(), (e) => after(isHeld(e) ? 2 * SCAN_RETRY_MS : undefined));
      return out;
    },
    // the scan of what each item brings, asked again after it was refused
    retrySlots() { if (!s.docWork) return; const k = key(s.docWork); slotsCache.delete(k); partial.delete(k); askSlots(k, s.docWork); emit(); },
    retry() { if (s.source) { s.error = null; pump(); } },
  };
  return api;
}
