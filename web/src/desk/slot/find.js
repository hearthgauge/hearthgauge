// The search for another item in web/data, and what the player owns. Pure views.
import { t } from '../../i18n.js';
import { h, lamps } from '../ui.js';
import { socketsOf, itemThing, owns } from './gear.js';
import { namesOf } from './model.js';
import { forward, gains, search } from './search.js';
import { btn, minLevel } from './item.js';

const field = (label, control, cls = '') => h('label', { class: 'fl ' + cls }, h('span', null, label), control);
const select = (key, value, options, label) => field(label, h('select', { 'data-s': 'f', 'data-f': key, 'data-k': 'f:' + key },
  options.map(([v, text]) => h('option', { value: v, selected: String(value) === String(v) }, text))));
const input = (key, value, label, attrs = {}) => field(label, h('input', { 'data-s': 'f', 'data-f': key, 'data-k': 'f:' + key, value, autocomplete: 'off', ...attrs }), attrs.type === 'number' ? 'num' : 'wide');

export function choices(rows, pick) {
  return [...new Set(rows.flatMap(pick).filter(Boolean))].sort((a, b) => a.localeCompare(b));
}

// The filters. q: false for "try each", which has no words to type.
export function filtersView(f, meta, rows, slot, types, { words = true } = {}) {
  const packs = choices(rows, (r) => [(r.o || {}).p]);
  const stats = choices(rows, (r) => Object.keys(r.f || {}));
  return h('form', { class: 'filters', role: 'search', 'aria-label': t('desk.sl.filters') },
    words ? input('q', f.q, t('desk.sl.search.label'), { type: 'search', placeholder: t('desk.sl.search.hint'), 'aria-keyshortcuts': '/' }) : null,
    types.length > 1 ? select('type', f.type, [['', t('desk.sl.type.all')], ...types.map((x) => [x, x])], t('desk.sl.type')) : null,
    input('min', f.min, t('desk.sl.min'), { type: 'number', min: 0, max: 40, inputmode: 'numeric' }),
    words ? input('max', f.max, t('desk.sl.max'), { type: 'number', min: 0, max: 40, inputmode: 'numeric' }) : null,
    words ? select('stat', f.stat, [['', t('desk.sl.any')], ...stats.map((k) => [k, meta.stats[k] || k]).sort((a, b) => a[1].localeCompare(b[1]))], t('desk.sl.stat')) : null,
    words ? input('set', f.set, t('desk.sl.set'), { type: 'text', list: 'sl-sets' }) : null,
    words ? h('datalist', { id: 'sl-sets' }, choices(rows, (r) => r.t || []).map((x) => h('option', { value: x }))) : null,
    select('raid', f.raid, words ? [['', t('desk.sl.any')], ['noraid', t('desk.sl.raid.no')], ['raid', t('desk.sl.raid.only')]] : [['', t('desk.sl.any')], ['noraid', t('desk.sl.raid.no')]], t('desk.sl.raid.label')),
    words ? select('pack', f.pack, [['', t('desk.sl.any')], ...packs.map((p) => [p, p])], t('desk.sl.pack')) : null);
}

export function ownedView(own, packs, open) {
  const box = (key, text) => h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-s': 'own', 'data-o': key, 'data-k': 'own:' + key, checked: own[key] }), h('span', null, text));
  const list = [...new Set([...packs, ...own.packs])].sort((a, b) => a.localeCompare(b));
  const n = (own.raid ? 1 : 0) + (own.rare ? 1 : 0) + own.packs.length + (own.list.trim() ? 1 : 0);
  return h('details', { class: 'owned', open },
    h('summary', { 'data-k': 'owned' }, t('desk.sl.own'), n ? h('em', null, ' ' + t('desk.sl.own.on', { n })) : null),
    h('div', { class: 'owned-b' },
      h('p', { class: 'hint' }, t('desk.sl.own.note')),
      box('raid', t('desk.sl.own.raid')), box('rare', t('desk.sl.own.rare')),
      list.length ? h('fieldset', null, h('legend', null, t('desk.sl.own.packs')),
        h('div', { class: 'owned-packs' }, list.map((p) => h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-s': 'own-pack', 'data-pack': p, 'data-k': 'pk:' + p, checked: own.packs.includes(p) }), h('span', null, p))))) : null,
      field(t('desk.sl.own.list'), h('textarea', { rows: 4, 'data-s': 'own-list', 'data-k': 'own:list' }, own.list), 'wide')));
}

const whereText = (o) => [o.d, o.p, o.r ? t('desk.sl.raid') : '', o.c ? t('desk.sl.rare') : ''].filter(Boolean).join(' · ') || t('desk.sl.drop.unknown');

function resultRow(row, doc, slot, meta, level, worn) {
  const chips = gains(row, doc, slot, meta.stats);
  const unread = new Set(row.u || []);
  const lines = forward((row.e || []).map((text, i) => ({ text, i })), chips).map((x) => x.text);
  const sockets = socketsOf(row, slot, meta).filter((s) => !/^(Reaper |Mythic|Deck Curse)/.test(s.type));
  const wearing = worn === row.n;
  return h('li', { class: 'res' + (wearing ? ' worn' : '') },
    h('div', { class: 'res-h' },
      h('span', { class: 'res-l' }, minLevel(row.l, row.n)),
      h('h4', null, row.n),
      wearing ? h('em', null, t('desk.sl.worn')) : btn('try-item', 'try:' + row.n, t('desk.sl.tryit'), { 'data-name': row.n, 'data-nav': '1', 'aria-label': t('desk.sl.tryit.name', { name: row.n }) })),
    (row.l || 0) > level ? h('p', { class: 'res-over' }, t('desk.sl.over', { n: level })) : null,
    chips.some((c) => c.kind) ? h('p', { class: 'chips' }, chips.filter((c) => c.kind).map((c) => h('span', { class: 'gchip g-' + c.kind, title: t('desk.sl.gain.' + c.kind, { n: c.have }) },
      h('b', null, c.label + (c.amount > 1 ? ' ' + c.amount : '')), h('small', null, t('desk.sl.gain.' + c.kind + '.short', { n: c.kind === 'less' ? c.here : c.have }))))) : null,
    h('p', { class: 'res-e' }, lines.map((x) => h('span', { class: unread.has(x.i) ? 'unread' : '' }, x.text, unread.has(x.i) ? h('small', null, ' ' + t('desk.state.not_counted')) : null))),
    h('p', { class: 'res-m' },
      sockets.length ? h('span', { class: 'res-s' }, lamps(sockets.map((s) => ({ type: s.type, augment: '' }))), h('span', null, sockets.map((s) => s.type).join(', '))) : null,
      (row.t || []).map((s) => h('span', { class: 'res-set' }, t('desk.sl.set.of', { name: s })))),
    h('p', { class: 'res-w' }, whereText(row.o || {})));
}

export function resultsView(list, shown, doc, slot, meta, level) {
  const worn = (doc.gear.slots.find((s) => s.slot === slot) || {}).item;
  return [
    h('h3', { class: 'vh' }, t('desk.sl.results')),
    h('p', { class: 'hint count', role: 'status' }, t('desk.sl.found.items', { n: list.length })),
    list.length ? h('ul', { class: 'results' }, list.slice(0, shown).map((r) => resultRow(r, doc, slot, meta, level, worn))) : h('p', { class: 'hint' }, t('desk.sl.none')),
    list.length > shown ? btn('more', 'more', t('desk.sl.more', { n: list.length - shown })) : null,
  ];
}
export const notOwned = (own, rows) => { const names = namesOf(own.list); return rows.filter((r) => !owns(own, itemThing(r), names)).length; };
export { search };

// "Try each" takes the filters of "Find another": those it has no field for are shown, each to take off.
export function chipsView(f, labels, level) {
  const on = [f.q && ['q', t('desk.sl.chip.q', { v: f.q })], f.stat && ['stat', t('desk.sl.chip.stat', { v: labels[f.stat] || f.stat })],
    f.set && ['set', t('desk.sl.set.of', { name: f.set })], f.pack && ['pack', t('desk.sl.chip.pack', { v: f.pack })],
    f.raid === 'raid' && ['raid', t('desk.sl.raid.only')], f.max !== null && f.max < level && ['max', t('desk.sl.chip.max', { n: f.max })]].filter(Boolean);
  return on.length ? h('div', { class: 'sl-chips', role: 'group', 'aria-label': t('desk.sl.chips') }, h('span', null, t('desk.sl.chips') + ':'),
    on.map(([key, text]) => btn('unfilter', 'un:' + key, [text, h('span', { 'aria-hidden': 'true' }, ' ×')], { 'data-f': key, 'aria-label': t('desk.sl.chip.off', { what: text }) }))) : null;
}
