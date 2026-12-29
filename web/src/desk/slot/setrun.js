// The search for sets that a few items changed together complete (view "sets"): its requests, and what a row puts on.
// Pure of the DOM; the "Complete a set" pane and "Improve slot by slot" both use it.
import { ask } from './run.js';
import { allowedItems } from './gear.js';

const MAX_REQUESTS = 12;
export const by = (goal) => (goal === 'ehp' ? 'ehp_pct' : 'dps_pct');

// The names the server may use, as sets.only / sets.skip. itemsOf(slot, type) -> catalogue rows; keep(row): kept by the filters.
export async function setNames(doc, { min, locks = [], itemsOf, keep, only = false }) {
  const level = doc.build.level || 36;
  const lists = await Promise.all(doc.gear.slots.filter((s) => !locks.includes(s.slot)).map((s) => itemsOf(s.slot, (s.weapon || {}).type)));
  const rows = new Map(lists.flat().filter((r) => (r.t || []).length && (r.l || 0) <= level && (r.l || 0) >= min).map((r) => [r.n, r]));
  return allowedItems([...rows.values()], keep, { only });
}

// Follows the cursor to the end. onStep(answer) after every answer, its rows being all of those so far, the largest gain
// first. go(): false once the build changed. most: requests it may make. {result, requests}
export async function findSets({ store, spec, signal, onStep = () => {}, onWait, go = () => true, most = MAX_REQUESTS }) {
  let result = null, cursor = null, requests = 0, rows = [];
  do {
    const got = await ask(store, 'sets', cursor ? { sets: spec, cursor } : { sets: spec }, signal, 80, onWait);
    requests += 1;
    if (signal.aborted || !go()) break;
    rows = [...rows, ...got.rows].sort((a, b) => b[by(spec.goal)] - a[by(spec.goal)]);
    result = { ...got, rows };
    cursor = got.cursor;
    onStep(result);
  } while (cursor && requests < Math.min(most, MAX_REQUESTS));
  return { result, requests };
}

export const withSet = (gear, row) => ({ ...gear, slots: { ...gear.slots, ...Object.fromEntries(row.parts.map((p) => [p.slot, { item: p.name, augments: p.augments }])) } });
