// "Try each" and the scan of every slot: the requests, one after another, their progress and their stopping.
// k: the tab's state and what it knows of the page (tabs/slot.js, tools()).
import { t } from '../../i18n.js';
import { byName, itemsFor } from './data.js';
import { allowedItems, isFiltering, onlyMine, owns } from './gear.js';
import { namesOf } from './model.js';
import { search } from './search.js';
import { leading } from './rank.js';
import { waited } from './rank.js';
import { rank } from './run.js';
export { leading, progress, rankView, scanView } from './rank.js';

export const errorText = (e) => (e && e.code === 'rate_limited' && e.reason !== 'inflight' ? t('desk.sl.err.budget') : (e && e.message && e.code === 'bad_request') ? e.message : t('desk.sl.err'));

// how many are before it in the server's line, shown by the clock of the wait
const inLine = (at) => (ahead) => { at.ahead = ahead; };

let timer = 0;
function tick(k, at) {
  clearInterval(timer);
  timer = setInterval(() => {
    if (at.status !== 'run') return clearInterval(timer);
    at.seconds = Math.round((Date.now() - at.from) / 1000);
    const n = k.root.querySelector('.elapsed');
    if (n) n.textContent = waited(at);
  }, 1000);
}

// Items are filtered before the server prices them (rank.only / rank.skip), so none of them is left unpriced. Augments
// and filigrees carry their pack only in the answer: their rows are set aside afterwards.
function mine(own, result) {
  if (!isFiltering(own)) return { result, hidden: 0 };
  const names = namesOf(own.list);
  const kept = result.rows.filter((r) => owns(own, { name: r.name, pack: r.source.pack, raid: r.source.raid, item: false }, names));
  return { result: { ...result, rows: kept }, hidden: result.rows.length - kept.length };
}

// The filters of "Find another" and of what is owned, as the names the ranking may price; null when nothing narrows.
export function narrowed(rows, { f, own, level, worn, labels, words = true }) {
  const g = words ? { ...f, max: f.max === null ? level : f.max, min: Number(f.min) || 0 } : { q: '', min: Number(f.min) || 0, max: level, type: '', stat: '', set: '', raid: '', pack: '' };
  const active = isFiltering(own) || !!(g.q || g.stat || g.set || g.pack || g.raid === 'raid' || g.max < level);
  if (!active) return null;
  // what the ranking would look at anyway: the levels the build can wear, less the item worn
  const pool = rows.filter((r) => (r.l || 0) <= level && (r.l || 0) >= g.min && r.n !== worn);
  const kept = new Set(search(pool, { ...g, type: '' }, labels, own).map((r) => r.n));
  return allowedItems(pool, (r) => kept.has(r.n), { only: !!own.list.trim() || onlyMine(own) });
}
const nothing = () => ({ rows: [], notes: [], screened: 0, priced: 0, partial: false });
const tooLong = (spec) => JSON.stringify(spec).length > 56000;          // the request line holds 64 KB

// One ranking of items: the catalogue rows of the slot give the names to keep.
async function itemRank(k, spec, type, filters, signal, onWait) {
  const { S } = k;
  const worn = k.worn(spec.slot).item;
  let n = null;
  if (S.cat.meta) {
    const rows = await itemsFor(S.cat.meta, spec.slot, type);
    const types = spec.types && spec.types.length ? new Set(spec.types) : null;
    const pool = types ? rows.filter((r) => types.has((r.w && r.w.t) || (r.a && r.a.t))) : rows;
    n = narrowed(pool, { ...filters, own: S.own, level: S.level, worn, labels: S.cat.meta.stats });
  }
  if (n && !n.left) return { result: nothing(), left: 0, out: n.out };
  const full = { ...spec, ...(n ? n.spec : {}) };
  if (tooLong(full)) throw Object.assign(new Error(t('desk.sl.err.long')), { code: 'bad_request' });
  return { result: await rank(k.store, full, signal, null, { onWait }), sent: full, left: n ? n.left : null, out: n ? n.out : 0 };
}

export async function runTry(k) {
  const { S } = k;
  k.stopRun(); k.stopScan();
  const tf = S.tryFor;
  const spec = k.isFil() ? { slot: tf.kind, what: 'filigree', index: tf.index } : tf && tf.what === 'augment' ? { slot: S.slot, what: 'augment', index: tf.index }
    : { slot: S.slot, what: 'item', min_level: Number(S.f.min ?? Math.max(0, S.level - 8)) || 0, types: S.f.type ? [S.f.type] : k.worn(S.slot).item ? k.typesOf(S.slot) : [] };
  spec.no_raid = S.own.raid || S.f.raid === 'noraid';
  spec.limit = isFiltering(S.own) ? 50 : 20;
  // augments and filigrees carry their pack only in the answer, but what is owned can be named before it is priced
  if (spec.what !== 'item' && onlyMine(S.own)) spec.only = ((spec.what === 'augment' ? S.cat.augRows : S.cat.filRows) || []).filter((r) => S.own.has(r.n)).map((r) => r.n);
  const run = S.run = { status: 'run', ctl: new AbortController(), label: k.tryWhat(), seconds: 0, from: Date.now(), key: k.workKey() };
  tick(k, run); k.paint();
  const asked = spec.what === 'item' ? itemRank(k, spec, S.f.type, { f: S.f }, run.ctl.signal, inLine(run))
    : rank(k.store, spec, run.ctl.signal, null, { onWait: inLine(run) }).then((got) => ({ ...mine(S.own, got), sent: spec }));
  asked.then((got) => {
    if (S.run !== run) return;
    Object.assign(run, got, { status: 'done', spec });
  }, (e) => {
    if (S.run === run) Object.assign(run, { status: 'error', error: errorText(e) });
  }).then(() => {
    if (S.run !== run) return;
    // the key that stopped the wait is gone with it: the focus goes to the first result, unless it was moved elsewhere
    const here = document.activeElement === document.body || k.root.contains(document.activeElement);
    k.paint();
    if (run.status === 'done' && here) k.parts.r.res?.querySelector('[data-nav]')?.focus({ preventScroll: true });
  });
}

// The rest of a ranking the server stopped at its budget, added to the rows already there.
export async function runMore(k) {
  const run = k.S.run;
  if (!run || run.status !== 'done' || run.busy || !run.result.cursor) return;
  run.busy = true; run.ctl = new AbortController(); run.moreError = '';
  k.paint();
  try {
    const next = await rank(k.store, run.sent, run.ctl.signal, run.result.cursor);
    const added = run.spec.what === 'item' ? { result: next, hidden: 0 } : mine(k.S.own, next);
    run.result = joined(run.result, added.result);
    run.hidden = (run.hidden || 0) + added.hidden;
  } catch (e) {
    if (e && e.code === 'bad_request') run.result = { ...run.result, cursor: null };
    run.moreError = errorText(e);
  }
  run.busy = false;
  if (k.S.run === run) k.paint();
}
export const joined = (before, next) => {
  const rows = [...before.rows, ...next.rows].sort((a, b) => b.dps - a.dps);
  return { ...next, rows, priced: rows.length, notes: before.notes };
};

export async function runScan(k) {
  const { S } = k;
  k.stopRun(); k.stopScan();
  const slots = k.scanSlots();
  const scan = S.scan = { status: 'run', ctl: new AbortController(), results: [], total: slots.length, done: 0, current: slots[0], seconds: 0, from: Date.now(), error: '' };
  tick(k, scan); k.paint();
  steps(k, scan, slots);
}

// One slot priced again, its entry replaced: the others stay as they were.
export function repriceSlot(k, slot) {
  const scan = k.S.scan;
  if (scan.status === 'run') return;
  k.stopRun();
  Object.assign(scan, { status: 'run', ctl: new AbortController(), total: 1, done: 0, current: slot, seconds: 0, from: Date.now(), error: '' });
  tick(k, scan); k.paint();
  steps(k, scan, [slot]);
}

async function steps(k, scan, slots) {
  const { S } = k;
  const put = (entry) => { const i = scan.results.findIndex((r) => r.slot === entry.slot); if (i < 0) scan.results.push(entry); else scan.results[i] = entry; };
  for (const slot of slots) {
    scan.current = slot; scan.ahead = 0;
    k.paint();
    const spec = { slot, what: 'item', min_level: Number(S.f.min) || 0, no_raid: S.own.raid, limit: 8 };
    const key = k.workKey();
    try {
      const type = (k.worn(slot).weapon || {}).type;
      const got = await itemRank(k, spec, type, { f: S.f, words: false }, scan.ctl.signal, inLine(scan));
      if (scan.status !== 'run') return;
      put({ slot, key, rows: got.result.rows, out: got.left === 0 ? got.out : 0, part: got.result.cursor ? [got.result.computed, got.result.of] : null });
    } catch (e) {
      if (scan.status !== 'run') return;
      if (e && e.code === 'bad_request') put({ slot, key, rows: [] });
      else { scan.error = errorText(e); break; }
    }
    scan.done += 1;
  }
  scan.status = 'done';
  k.paint();
  k.announce(t('desk.sl.scan.done', { n: leading(scan.results).length }));
}
