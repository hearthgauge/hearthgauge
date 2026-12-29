// "Complete a set": the sets that a few items changed together would complete, over every slot. Its views, then its events.
// k: the tab's state and what it knows of the page (tabs/slot.js, tools()).
import { t } from '../../i18n.js';
import { h, slotLabel } from '../ui.js';
import * as fmt from '../format.js';
import { itemsFor, load } from './data.js';
import { isFiltering, itemThing, onlyMine, owns } from './gear.js';
import { btn, minLevel, plain, sourceText } from './item.js';
import { haveMark } from './mark.js';
import { namesOf } from './model.js';
import { errorText } from './runner.js';
import { legend, pct, setsOf, waited } from './rank.js';
import { act as listAct } from './own.js';
import { by, findSets, setNames, withSet } from './setrun.js';

const key = (act, k, text, attrs = {}) => h('button', { type: 'button', class: 'key', 'data-gs': act, 'data-k': 's-gs:' + k, ...attrs }, text);

// ---------------------------------------------------------------- views

export const pieces = (r) => t(r.have ? 'desk.sl.gs.pieces' : 'desk.sl.gs.pieces.none', { count: r.count, have: r.have });

// the rows are sorted again after each answer: a button stays that of its set
const idOf = (r) => [r.set, r.count, ...r.parts.map((p) => p.slot + ' ' + p.name)].join('|');
const rowOf = (id) => P.result.rows.find((r) => idOf(r) === id);

function rowView(r, { doc, stale, has }) {
  const base = doc.damage.total.value;
  return h('li', { class: 'st-set gs-set' },
    h('h4', null, r.set, ' ', h('span', null, pieces(r))),
    h('p', { class: 'gs-fig' }, h('span', null, t('desk.sl.col.dps') + ' ', pct(r.dps_pct, stale, base)), h('span', null, t('desk.sl.col.ehp') + ' ', pct(r.ehp_pct, stale))),
    r.bonus.length ? h('p', { class: 'hint' }, t('desk.sl.gs.bonus', { n: r.count }) + ' ' + r.bonus.map(plain).join('; ')) : null,
    h('ul', { class: 'st-items' }, r.parts.map((p) => h('li', null, h('b', null, slotLabel(p.slot)), h('div', null,
      h('span', null, p.name, ' ', haveMark(has, p.name)),
      h('small', null, [minLevel(p.min_level, p.name), p.from ? t('desk.sl.gs.from', { name: p.from }) : '', sourceText(p.source)].filter(Boolean).join(' · ')),
      p.dropped.length ? h('small', null, t('desk.sl.gs.dropped', { names: p.dropped.join(', ') })) : null)))),
    setsOf(r, 'gs' + r.set + r.count),
    r.note ? h('p', { class: 'lead-note' }, r.note) : null,
    h('p', { class: 'row-b' }, stale ? null : key('put', 'put:' + idOf(r), t(r.parts.length === 1 ? 'desk.sl.gs.put.one' : 'desk.sl.gs.put', { n: r.parts.length }), { 'data-id': idOf(r), 'data-nav': '1', 'aria-label': t(r.parts.length === 1 ? 'desk.sl.gs.put.name.one' : 'desk.sl.gs.put.name', { n: r.parts.length, name: r.set }) }),
      r.parts.every((p) => has && has(p.name)) ? null : key('want', 'want:' + idOf(r), t('desk.sl.gs.want'), { 'data-id': idOf(r), 'aria-label': t('desk.sl.gs.want.name', { name: r.set }) })));
}

// P: the state of the pane; min: the level the items start from
export function plansView(P, { doc, min, stale, has = null }) {
  const run = P.status === 'run', res = P.result;
  // the search was for the goal it was started with
  const up = res ? res.rows.filter((r) => r[by(res.goal)] >= fmt.SAME_PCT) : [];
  const goal = (v, label) => h('label', { class: 'tog' }, h('input', { type: 'radio', name: 'gs-goal', value: v, 'data-gs-in': 'goal', 'data-k': 's-gs:goal' + v, checked: P.goal === v, disabled: run }), h('span', null, label));
  return [
    h('p', { class: 'hint' }, t('desk.sl.gs.note')),
    h('div', { class: 'gs-ask' },
      h('fieldset', { class: 'row-b' }, h('legend', null, t('desk.sl.gs.goal')), goal('dps', t('desk.sl.col.dps')), goal('ehp', t('desk.sl.col.ehp'))),
      h('label', { class: 'fl num' }, h('span', null, t('desk.sl.min')), h('input', { type: 'number', min: 0, max: 40, inputmode: 'numeric', 'data-gs-in': 'min', 'data-k': 's-gs:min', value: min, disabled: run })),
      run ? null : key('run', 'run', t(res ? 'desk.sl.gs.again' : 'desk.sl.gs.go'), { 'data-nav': '1' })),
    run ? h('div', { class: 'sl-wait' },
      h('progress', { 'aria-label': t('desk.sl.gs.wait'), ...(res ? { max: res.of, value: res.computed } : {}) }),
      h('p', { role: 'status' }, t('desk.sl.gs.wait')), h('p', { class: 'hint elapsed' }, waited(P)), key('stop', 'stop', t('desk.sl.stop'))) : null,
    P.error ? h('p', { class: 'down', role: 'alert' }, P.error) : null,
    P.nothing ? h('p', { class: 'hint', role: 'status' }, t('desk.sl.gs.filtered')) : null,
    res ? legend(doc) : null,
    res && stale ? h('p', { class: 'stale' }, t('desk.sl.stale')) : null,
    res ? res.notes.map((n) => h('p', { class: 'hint' }, n)) : null,
    up.length ? h('ol', { class: 'stored' }, up.map((r) => rowView(r, { doc, stale, has }))) : null,
    res && !run && !up.length ? h('p', { role: 'status' }, t(res.partial ? 'desk.sl.gs.none.yet' : 'desk.sl.gs.none')) : null,
    res && !run ? h('p', { class: 'hint' }, t(res.partial ? 'desk.sl.gs.part' : 'desk.sl.gs.all', { sets: res.sets, items: res.items })) : null,
  ];
}

// ---------------------------------------------------------------- events

const P = { status: 'idle', goal: 'dps', result: null, error: '', nothing: false, key: '', seconds: 0, ahead: 0, ctl: null, source: null };
let k = null, wired = false;
const minOf = (S) => (S.f.min === null ? Math.max(0, S.level - 8) : S.f.min);

export function view(tools) {
  k = tools;
  if (P.source !== k.store.source) stop({ source: k.store.source, result: null, error: '', nothing: false });
  else if (P.status === 'run' && P.key !== k.workKey()) stop({ error: t('desk.sl.gs.changed') });       // for a gear that is no longer worn
  if (!wired) {
    wired = true;
    k.root.addEventListener('click', (e) => { const b = e.target.closest('button[data-gs]'); if (b) ACT[b.dataset.gs](b.dataset); });
    k.root.addEventListener('change', (e) => {
      const what = e.target.dataset.gsIn;
      if (what === 'goal') P.goal = e.target.value;
      else if (what === 'min') k.S.f.min = Math.min(40, Math.max(0, Math.round(Number(e.target.value)) || 0));
    });
  }
  return plansView(P, { doc: k.doc(), min: minOf(k.S), stale: P.key !== k.workKey(), has: k.S.have });
}
function stop(more = {}) {
  if (P.ctl) P.ctl.abort();
  clearInterval(P.timer);
  Object.assign(P, { status: 'idle', ctl: null }, more);
}
const focus = (id) => k.root.querySelector(`[data-k="s-gs:${id}"]`)?.focus({ preventScroll: true });

async function run() {
  const { S, store } = k, ctl = new AbortController(), from = Date.now(), min = minOf(S), at = k.workKey();
  k.stopRun(); k.stopScan();
  stop({ status: 'run', ctl, result: null, error: '', nothing: false, key: at, seconds: 0, ahead: 0 });
  P.timer = setInterval(() => {
    P.seconds = Math.round((Date.now() - from) / 1000);
    const n = k.root.querySelector('.gs-ask ~ .sl-wait .elapsed');
    if (n) n.textContent = waited(P);
  }, 1000);
  k.paint(); focus('stop');
  let error = '', nothing = false;
  try {
    const spec = { goal: P.goal, min_level: min, no_raid: S.own.raid };
    if (isFiltering(S.own)) {
      const meta = await load('meta.json'), names = namesOf(S.own.list);
      const n = await setNames(k.doc(), { min, itemsOf: (slot, type) => itemsFor(meta, slot, type), keep: (r) => owns(S.own, itemThing(r), names), only: !!S.own.list.trim() || onlyMine(S.own) });
      if (n.left) Object.assign(spec, n.out ? n.spec : {}); else nothing = true;
    }
    if (!nothing && !ctl.signal.aborted) {
      await findSets({ store, spec, signal: ctl.signal, go: () => k.workKey() === at,
        onWait: (ahead) => { P.ahead = ahead; },
        onStep: (got) => { if (P.ctl === ctl) { P.result = got; k.paint(); } } });
    }
  } catch (e) { if (!ctl.signal.aborted) error = errorText(e); }
  if (P.ctl !== ctl) return;            // stopped, or started again
  const here = k.root.contains(document.activeElement);
  stop({ error, nothing });
  k.paint();
  if (!here) return;
  const first = k.root.querySelector('.gs-set [data-nav]');
  if (first) first.focus({ preventScroll: true }); else focus('run');
}

const ACT = {
  run,
  stop() { stop(); k.paint(); focus('run'); },
  want(d) { listAct(k, 'want-names', { names: rowOf(d.id).parts.map((p) => p.name).filter((n) => !(k.S.have && k.S.have(n))) }); },
  put(d) {
    const r = rowOf(d.id);
    if (P.key !== k.workKey()) return;            // computed for another version of the gear
    stop();
    k.stopScan();
    k.said(t('desk.sl.gs.done', { name: r.set, items: r.parts.map((p) => p.name).join(', ') }), r.note);
    k.store.setGear(withSet(k.S.gear, r));
    k.parts.msg.focus();
  },
};
