// "Improve slot by slot": filling the empty sockets and the round slot by slot, a panel above the gear strips (place.js).
// This module holds the panel's state and its events; the runs are in run.js, the views in view.js. A panel that is
// closed is not stopped: a run goes on until it is stopped or finished.
import { t } from '../../i18n.js';
import { loadWords } from '../place.js';
import { itemsFor, load, rowsOf } from '../slot/data.js';
import { ownership } from '../../owned/has.js';
import { onChange as onOwned } from '../../owned/store.js';
import { want } from '../../shopping/want.js';
import { load as readStore } from '../../storage.js';
import { NOTHING_HIDDEN } from '../slot/model.js';
import { bannable, fillRun, roundRun, slotChanges, workMark } from './run.js';
import { panelView, errorText } from './view.js';

const tab = (() => { try { return globalThis.sessionStorage; } catch (e) { return undefined; } })();

const S = {
  what: { augment: true, filigree: true }, fillGoal: 'dps', keepFilled: true, ban: '', target: { stat: 'hp', min: '' },
  open: {}, have: null, unknown: null, running: '', ctl: null, fill: null, round: null, said: '', source: null,
};
let ctx, node, wired = false;

const filter = () => ({ ...NOTHING_HIDDEN, ...readStore('bench.own', {}, tab) });
const catalogue = () => Promise.all([rowsOf('augments.json'), rowsOf('filigrees.json')]).then((x) => x.flat());

function paint() {
  if (!node || !ctx.doc) return;
  // another build: what was found for the last one says nothing about this one
  const id = ctx.store.source;
  if (S.source !== id) {
    if (S.source && S.ctl) S.ctl.abort();
    S.source = id; S.fill = null; S.round = null; S.said = ''; S.unknown = null;
  }
  // the figures after a run, once they are in
  const r = S.round;
  if (r && r.status !== 'run' && !r.after && ctx.store.status === 'idle' && workMark(ctx.store) === r.mark) r.after = ctx.doc;
  ctx.render(node, panelView({ ...S, doc: ctx.doc, gear: ctx.store.gear, aims: ctx.store.aims, filter: filter(), mark: workMark(ctx.store) }));
}

function start(kind) {
  if (S.running) return null;
  S.running = kind; S.said = '';
  S.ctl = new AbortController();
  // a scan of the slots is charged like a ranking: none is asked while a run changes the gear
  ctx.store.holdSlots(true, 'run');
  // what the last run reported gives way to this one
  S.fill = null; S.round = null;
  return S.ctl;
}
function finish(line, key) {
  S.running = ''; S.ctl = null;
  ctx.store.holdSlots(false, 'run');
  paint();
  if (!line) return;
  ctx.say(line);
  node.querySelector(`[data-k="im:${key}"]`)?.focus({ preventScroll: true });
}

async function runFill() {
  const what = ['augment', 'filigree'].filter((w) => S.what[w]);
  if (!what.length) { S.said = t('desk.im.fill.nothing_chosen'); return paint(); }
  const ctl = start('fill');
  if (!ctl) return;
  const source = ctx.store.source;
  const f = S.fill = { status: 'run', result: null, goal: S.fillGoal, base: ctx.doc };
  paint();
  node.querySelector('[data-k="im:stop"]')?.focus({ preventScroll: true });
  let out;
  try {
    const rows = await catalogue();
    out = ctl.signal.aborted ? { status: 'stopped', result: null, applied: false }
      : await fillRun({
        store: ctx.store, rows, filter: filter(), aims: ctx.store.aims, have: S.have, signal: ctl.signal,
        spec: { what, goal: S.fillGoal, keep: S.keepFilled },
        onStep: (got) => { f.result = got; paint(); },
      });
  } catch (e) { out = { status: 'error', error: e, result: null, applied: false }; }
  if (source !== ctx.store.source) return finish();
  Object.assign(f, out, { result: out.result || f.result, mark: workMark(ctx.store) });
  finish(out.status === 'error' ? errorText(out.error) : t('desk.im.fill.said.' + out.status), 'fill');
}

async function runRound() {
  const ctl = start('round');
  if (!ctl) return;
  const source = ctx.store.source;
  const r = S.round = { status: 'run', log: [], steps: [], before: ctx.doc, after: null, slot: '', asked: 0 };
  paint();
  node.querySelector('[data-k="im:stop"]')?.focus({ preventScroll: true });
  let out;
  try {
    const meta = await load('meta.json');
    out = await roundRun({
      store: ctx.store, itemsOf: (slot, type) => itemsFor(meta, slot, type), filter: filter(), have: S.have, signal: ctl.signal,
      onEvent: (e) => {
        if (e.type === 'ask') { r.slot = e.slot; r.asked += 1; } else if (e.type === 'put') r.steps.push(e.step);
        if (e.type !== 'ask') r.log.push(e);
        paint();
        if (e.type === 'put') ctx.say(e.step.set ? t('desk.im.round.said.set', { name: e.step.set, n: e.step.parts.length }) : t('desk.im.round.said.step', { slot: ctx.helpers.slotLabel(e.step.slot), name: e.step.to }));
      },
    });
  } catch (e) { out = { status: 'error', error: e, steps: r.steps, requests: 0 }; }
  if (source !== ctx.store.source) return finish();
  Object.assign(r, out, { mark: workMark(ctx.store) });
  finish(t('desk.im.round.end.' + out.status, { n: out.steps.length }), 'round');
}

async function toList(names) {
  try {
    const out = await want(names, t('desk.im.list.from'));
    S.said = !out.saved ? t('desk.im.list.notkept') : [t('desk.im.list.done', { n: out.added, list: out.list.name || t('desk.im.list.unnamed') }),
      out.owned ? t('desk.im.list.owned', { n: out.owned }) : ''].filter(Boolean).join(' ');
  } catch (e) { S.said = t('desk.im.list.notkept'); }
  paint();
  ctx.say(S.said);
}

const aims = () => ctx.store.aims;
// every name a ban may carry: the items of each slot, the augments and the filigrees
async function allNames() {
  const meta = await load('meta.json');
  const rows = await Promise.all([catalogue(), ...Object.keys(meta.slots).map((slot) => itemsFor(meta, slot))]);
  return [...new Set(rows.flat().map((r) => r.n))];
}
const addBan = (name) => { S.ban = ''; S.unknown = null; ctx.store.setAims({ bans: [...new Set([...(aims().bans || []), name])] }); paint(); };
const ACT = {
  fill: runFill,
  round: runRound,
  stop() { if (S.ctl) S.ctl.abort(); },
  // a name the game data does not hold would ban nothing: it is not added, and the closest names are offered
  async ban() {
    const typed = S.ban.trim();
    if (!typed) return;
    let names;
    try { names = await allNames(); } catch (e) { return addBan(typed); }
    const found = bannable(names, typed);
    if (found.name) return addBan(found.name);
    S.unknown = { name: typed, like: found.like };
    S.open.bans = true;
    paint();
    return undefined;
  },
  'ban-like'(d) { addBan(d.name); node.querySelector('[data-k="im:banq"]')?.focus(); },
  'ban-step'(d) { ctx.store.setAims({ bans: [...new Set([...(aims().bans || []), d.name])] }); ctx.say(t('desk.im.banned.said', { name: d.name })); },
  unban(d) { ctx.store.setAims({ bans: (aims().bans || []).filter((n) => n !== d.name) }); },
  target() {
    const min = Number(S.target.min);
    if (S.target.min === '' || !Number.isFinite(min) || !ctx.doc.stats[S.target.stat]) return;
    ctx.store.setAims({ keep: [...(aims().keep || []).filter((k) => k.stat !== S.target.stat), { stat: S.target.stat, min }] });
    S.target.min = '';
    paint();
  },
  untarget(d) { ctx.store.setAims({ keep: (aims().keep || []).filter((k) => k.stat !== d.stat) }); },
  // of what the round put on, what is still worn
  want() {
    const worn = new Set(Object.values(ctx.store.gear.slots).map((x) => x.item));
    toList([...new Set(slotChanges(S.round.steps).map((x) => x.to))].filter((n) => worn.has(n)));
  },
};

function onClick(e) {
  const b = e.target.closest('button[data-im]');
  if (b && ACT[b.dataset.im]) ACT[b.dataset.im](b.dataset);
}
function onChange(e) {
  const d = e.target.dataset, v = e.target.value, on = e.target.checked;
  if (d.ch === 'what') S.what[d.w] = on;
  else if (d.ch === 'fillgoal') S.fillGoal = v;
  else if (d.ch === 'keepfilled') S.keepFilled = v === 'keep';
  else if (d.ch === 'goal') return ctx.store.setAims({ goal: v === 'dps' ? undefined : v });
  else if (d.ch === 'own') return ctx.store.setAims({ own: on });
  else if (d.ch === 'noraid') return ctx.store.setAims({ no_raid: on });
  else if (d.ch === 'lock') return ctx.store.setAims({ locks: on ? [...(aims().locks || []), d.slot] : (aims().locks || []).filter((s) => s !== d.slot) });
  else if (d.ch === 'target') S.target.stat = v;
  else return undefined;
  return paint();
}
function onInput(e) {
  if (e.target.dataset.in === 'ban') S.ban = e.target.value;
  else if (e.target.dataset.in === 'min') S.target.min = e.target.value;
}
function onKey(e) {
  if (e.key !== 'Enter') return;
  const to = { ban: 'ban', min: 'target' }[e.target.dataset.in];
  if (to) { e.preventDefault(); ACT[to](); }
}

export function mount(body, context) {
  ctx = context; node = body;
  if (!wired) {
    wired = true;
    node.addEventListener('click', onClick);
    node.addEventListener('change', onChange);
    node.addEventListener('input', onInput);
    node.addEventListener('keydown', onKey);
    node.addEventListener('toggle', (e) => { const k = e.target.dataset?.fold; if (k) S.open[k] = e.target.open; }, true);
    // where an item drops is said in the words of the Slot tab
    loadWords('slot').then(paint, () => {});
    const owned = () => ownership().then((have) => { S.have = have; paint(); });
    owned();
    onOwned(owned);
  }
  paint();
}
export function update(body, context) {
  ctx = context; node = body;
  paint();
}
