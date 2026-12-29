// The two runs of the "Improve" place: filling the sockets (view "fill") and the round slot by slot (view "rank" for each
// slot, docs/builds-and-buffs.md section D). Pure of the DOM: the store, the catalogue and the words come from outside.
// The page computes no figure of the game: every figure here is one the server answered.
import { ask, rank } from '../slot/run.js';
import { canonGear, copy, stable } from '../address.js';
import { allowedItems, itemThing, owns } from '../slot/gear.js';
import { namesOf, NOTHING_HIDDEN } from '../slot/model.js';
import { by, findSets, setNames, withSet } from '../slot/setrun.js';

export const MIN_GAIN = 0.3;          // per cent on the goal: under it, two figures are "about the same"
export const MAX_REQUESTS = 30;
export const MAX_FILL_REQUESTS = 30;
const MAX_SEARCHES = 3, SEARCH_REQUESTS = 6;   // searches for sets of one round, and what each may ask
const MAX_TRIED = 3;                  // rows of one ranking priced against the figures to keep
const LINE_MAX = 56000;               // the request line holds 64 KB

// What makes the figures: a run stops when it changes under it (undo, another choice by hand).
export const workMark = (store) => {
  const w = store.work;
  return stable({ source: store.source && [store.source.kind, store.source.id, store.source.name], gear: canonGear(w.gear), character: w.character || null, conditions: w.conditions, engine: w.engine || null, pick: w.pick || null });
};

// Whether a name may be put on. filter: what was left out in the Slot tab; aims: {own, no_raid, bans}; have: ownership().
export function allowed(filter, aims, have) {
  const own = { ...NOTHING_HIDDEN, ...filter, raid: !!(aims.no_raid || (filter && filter.raid)) };
  const listed = namesOf(own.list);
  const banned = new Set((aims.bans || []).map((n) => n.toLowerCase()));
  return (row) => !banned.has(row.n.toLowerCase()) && (!aims.own || (!!have && have.has(row.n))) && owns(own, itemThing(row), listed);
}

// A typed name against the names of the game data: {name} as the data writes it, else {like}: up to five that hold its words.
export function bannable(names, typed) {
  const low = typed.toLowerCase();
  const name = names.find((n) => n.toLowerCase() === low);
  if (name) return { name, like: [] };
  const words = low.split(/\s+/);
  let like = [];
  // the last words are dropped one at a time until something holds the rest
  for (let n = words.length; n > 0 && !like.length; n--) like = names.filter((x) => words.slice(0, n).every((w) => x.toLowerCase().includes(w))).slice(0, 5);
  return { name: '', like };
}

// The names a request may use, as rank.only / rank.skip (or fill's): {} when nothing narrows. left: how many are kept.
export function narrow(rows, keep, onlyKept) {
  const got = allowedItems(rows, keep, { only: onlyKept });
  if (!got.out) return { spec: {}, left: got.left };
  return { spec: got.spec, left: got.left };
}

const fits = (spec) => JSON.stringify(spec).length <= LINE_MAX;
const tooLong = () => Object.assign(new Error('the list of names is too long'), { code: 'too_long' });

// ---------------------------------------------------------------- filling the sockets

// rows: the augments and filigrees of web/data, for the filters. spec: {what, goal, keep}. Follows the cursor, then puts
// the whole on as one change. onStep(answer) after every answer. Resolves {status, result, applied, error}: status
// 'done' | 'stopped' | 'error' | 'changed' (the build changed: nothing is put on) | 'nothing' (no name is left to try).
export async function fillRun({ store, spec, rows, filter, aims, have, signal, onStep = () => {} }) {
  const full = { ...spec };
  const n = narrow(rows, allowed(filter, aims, have), !!aims.own);
  if (!n.left) return { status: 'nothing', result: null, applied: false };
  Object.assign(full, n.spec);
  if (!fits(full)) return { status: 'error', error: tooLong(), result: null, applied: false };
  const start = workMark(store);
  let result = null, status = 'done', error = null, cursor = null;
  try {
    for (let i = 0; i < MAX_FILL_REQUESTS; i++) {
      const got = await ask(store, 'fill', cursor ? { fill: full, cursor } : { fill: full }, signal);
      if (signal.aborted) break;
      if (workMark(store) !== start) return { status: 'changed', result, applied: false };
      result = got;
      cursor = got.cursor;
      onStep(got);
      if (!cursor) break;
    }
  } catch (e) {
    if (!(e && e.name === 'AbortError')) { status = 'error'; error = e; }
  }
  if (signal.aborted) status = 'stopped';
  if (workMark(store) !== start) return { status: 'changed', result, applied: false };
  const applied = !!(result && result.placed.length);
  if (applied) store.setGear(result.gear);
  return { status, result, applied, error };
}

// The rows of a fill grouped by step (an added socket and its content count together): [{rows, dps_pct, ehp_pct}]
export function fillSteps(placed) {
  const by = new Map();
  for (const r of placed || []) {
    if (!by.has(r.step)) by.set(r.step, { rows: [], dps_pct: r.dps_pct, ehp_pct: r.ehp_pct });
    by.get(r.step).rows.push(r);
  }
  return [...by.values()];
}

// The places left empty, one entry per reason: [{why, places: [{slot, index}]}]
export function leftByReason(left) {
  const by = new Map();
  for (const x of left || []) {
    if (!by.has(x.why)) by.set(x.why, []);
    by.get(x.why).push({ slot: x.slot, index: x.index });
  }
  return [...by].map(([why, places]) => ({ why, places }));
}

// ---------------------------------------------------------------- slot by slot

// The slots a round walks: every place of the gear that is not locked; not the off hand a two-handed weapon holds.
export function roundSlots(doc, locks = []) {
  const main = doc.gear.slots.find((s) => s.slot === 'Weapon1');
  const two = !!(main && main.weapon && main.weapon.handed === 'two-handed');
  return doc.gear.slots.filter((s) => !locks.includes(s.slot) && !(s.slot === 'Weapon2' && two && !s.item)).map((s) => s.slot);
}

export const gainOf = (row, goal) => (goal === 'ehp' ? row.ehp_pct : row.dps_pct) || 0;

// The rows of a ranking that may be put on, the largest gain on the goal first.
export function winners(rows, goal, banned = []) {
  const no = new Set(banned);
  return rows.filter((r) => r.rules_ok && !no.has(r.name) && gainOf(r, goal) >= MIN_GAIN).sort((a, b) => gainOf(b, goal) - gainOf(a, goal));
}

// The first figure to keep that a change would take below its minimum (a figure already under it may not go lower).
export function broken(keep, before, after) {
  return (keep || []).find(({ stat, min }) => {
    const a = after.stats[stat], b = before.stats[stat];
    if (!a) return true;
    return a.value < min && (!b || a.value < b.value);
  }) || null;
}

// once the figures of the last change are in (or it was refused)
export const settled = (store) => new Promise((ok) => {
  if (store.status === 'idle') return ok();
  const off = store.subscribe(() => { if (store.status === 'idle') { off(); ok(); } });
});

// What a set found at the end of a pass is worth: it changes several items at once, so one that takes more from the other
// figure than it brings on the goal is left to the player.
export const costly = (row, goal) => -(goal === 'ehp' ? row.dps_pct : row.ehp_pct) > row[by(goal)];

// itemsOf(slot, type) -> catalogue rows of the slot. When a whole pass changed nothing, the sets that several items
// complete together are asked for, and the slots are walked again after one is put on. They are asked for too when the
// rankings are used up, as the last step.
// onEvent({type: 'ask', slot} ('' for the sets) | {type: 'put', step} | {type: 'refused', slot, name, stat} |
// {type: 'costly', row} | {type: 'skip', slot, error}). A step of a set has {set, count, parts: [{slot, from, to, source}]}.
// Resolves {status, steps, requests (rankings, not searches), error}: status
// 'done' (a whole pass changed nothing, sets included) | 'stopped' | 'budget' | 'changed' | 'error'. Each step is one change of the store.
export async function roundRun({ store, itemsOf, filter, have, signal, onEvent = () => {} }) {
  const aims = store.aims, goal = aims.goal === 'ehp' ? 'ehp' : 'dps';
  const steps = [], asked = new Map();
  let requests = 0, mark = workMark(store), doc = store.doc;
  const keep = aims.keep || [];
  const end = (status, error = null) => ({ status, steps, requests, error });
  const changed = () => workMark(store) !== mark;
  // the change is in the store: its figures are waited for. false when the server refused it (the store put the version back)
  const put = async (step) => {
    mark = workMark(store);
    await settled(store);
    if (store.error) return false;
    doc = store.doc;
    steps.push(step);
    onEvent({ type: 'put', step });
    return true;
  };
  // the first figure to keep that a gear would take below its minimum
  const under = async (gear) => (keep.length ? broken(keep, store.doc, await ask(store, 'state', { gear }, signal)) : null);
  let setsAt = -1, searches = 0;
  // true once a set is on, null when the server refused the change
  const trySets = async () => {
    setsAt = steps.length;
    searches += 1;
    onEvent({ type: 'ask', slot: '' });
    const min = Math.max(0, (doc.build.level || 36) - 8);
    const n = await setNames(doc, { min, locks: aims.locks, itemsOf, keep: allowed(filter, aims, have), only: !!aims.own });
    if (!n.left) return false;
    const spec = { goal, min_level: min, no_raid: !!(aims.no_raid || (filter && filter.raid)), locks: aims.locks || [], ...(n.out ? n.spec : {}) };
    if (!fits(spec)) { onEvent({ type: 'skip', slot: '', error: tooLong() }); return false; }
    let got;
    try { got = await findSets({ store, spec, signal, go: () => !changed(), most: SEARCH_REQUESTS }); } catch (e) {
      if (!e || e.code !== 'bad_request') throw e;
      onEvent({ type: 'skip', slot: '', error: e });
      return false;
    }
    if (signal.aborted || changed() || !got.result) return false;
    let tried = 0, left = 0;
    for (const row of got.result.rows.filter((r) => r[by(goal)] >= MIN_GAIN)) {
      if (costly(row, goal)) { if (left++ < MAX_TRIED) onEvent({ type: 'costly', row }); continue; }
      if (tried++ >= MAX_TRIED) break;
      const gear = withSet(store.gear, row);
      const low = await under(gear);
      if (signal.aborted || changed()) return false;
      if (low) { onEvent({ type: 'refused', slot: '', name: row.set, stat: low.stat }); continue; }
      const step = { slot: '', set: row.set, count: row.count, dps_pct: row.dps_pct, ehp_pct: row.ehp_pct, parts: row.parts.map((p) => ({ slot: p.slot, from: p.from, to: p.name, source: p.source })) };
      store.setGear(gear);
      return await put(step) || null;
    }
    return false;
  };
  try {
    for (let at = 0; ; at++) {
      // a slot asked since the last change would answer the same: none left to ask means a whole pass changed nothing
      const slots = roundSlots(doc, aims.locks);
      const passed = slots.every((x) => asked.get(x) === steps.length), spent = requests >= MAX_REQUESTS;
      if (passed || spent) {
        if (setsAt === steps.length) return end(passed ? 'done' : 'budget');
        if (searches >= MAX_SEARCHES) return end('budget');
        if (signal.aborted) return end('stopped');
        if (changed()) return end('changed');
        const on = await trySets();
        if (on === null) return end('error', store.error);
        if (signal.aborted) return end('stopped');
        if (changed()) return end('changed');
        if (on && !spent) continue;
        return end(passed && !on ? 'done' : 'budget');
      }
      while (asked.get(slots[at % slots.length]) === steps.length) at++;
      const slot = slots[at % slots.length];
      if (signal.aborted) return end('stopped');
      if (changed()) return end('changed');
      asked.set(slot, steps.length);
      onEvent({ type: 'ask', slot });

      const worn = doc.gear.slots.find((s) => s.slot === slot) || { item: '' };
      const level = doc.build.level || 36;
      const min = Math.max(0, level - 8);
      const spec = { slot, what: 'item', min_level: min, no_raid: !!(aims.no_raid || (filter && filter.raid)), limit: 20 };
      const rows = await itemsOf(slot, (worn.weapon || {}).type);
      const pool = rows.filter((r) => (r.l || 0) <= level && (r.l || 0) >= min && r.n !== worn.item);
      const n = narrow(pool, allowed(filter, aims, have), !!aims.own);
      if (pool.length && !n.left) continue;
      Object.assign(spec, n.spec);
      if (!fits(spec)) { onEvent({ type: 'skip', slot, error: tooLong() }); continue; }

      let got, found = [];
      try {
        let cursor = null;
        do {
          got = await rank(store, spec, signal, cursor);
          requests += 1;
          found = winners(got.rows, goal, aims.bans);
          // stopped at its budget with nothing to put on yet: its rest is asked
          cursor = !found.length && got.partial ? got.cursor : null;
        } while (cursor && requests < MAX_REQUESTS && !signal.aborted && !changed());
      } catch (e) {
        if (e && e.code === 'bad_request') { requests += 1; onEvent({ type: 'skip', slot, error: e }); continue; }
        throw e;
      }
      if (signal.aborted) return end('stopped');
      if (changed()) return end('changed');

      for (const row of found.slice(0, MAX_TRIED)) {
        const entry = { item: row.name, augments: row.augments || [] };
        if (keep.length) {
          const gear = copy(store.gear);
          gear.slots[slot] = entry;
          const low = await under(gear);
          if (signal.aborted) return end('stopped');
          if (changed()) return end('changed');
          if (low) { onEvent({ type: 'refused', slot, name: row.name, stat: low.stat }); continue; }
        }
        const step = { slot, from: worn.item || '', to: row.name, dps_pct: row.dps_pct, ehp_pct: row.ehp_pct, source: row.source || null };
        store.setSlot(slot, entry);
        if (!await put(step)) return end('error', store.error);
        asked.set(slot, steps.length);        // just chosen: not asked again until something else changes
        break;
      }
    }
  } catch (e) {
    if (signal.aborted || (e && e.name === 'AbortError')) return end(signal.aborted ? 'stopped' : 'changed');
    return end('error', e);
  }
}

// The changes of the steps, one per slot: a set is several, which share its gain.
export const slotChanges = (steps) => steps.flatMap((s) => (s.set ? s.parts.map((p) => ({ ...p, set: s.set, dps_pct: s.dps_pct, ehp_pct: s.ehp_pct })) : [s]));
