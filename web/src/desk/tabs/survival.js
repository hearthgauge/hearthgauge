// The Survival tab: where the build stops holding, what the monster does at each skull, what the guards ask, healing,
// elements and Reaper points (view "survival", docs/companion.md).
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h, ev, link } from '../ui.js';
import * as fmt from '../format.js';
import { ask, bar, drawing, fold, heavyTab, line, loader, log, mark, markIcon, part, progress, scroll, seconds, text, whisker, widthOf, wireSlow } from '../charts.js';

const KIND = { held: 'ok', depends: 'mid', 'not held': 'no' };
const state = (s) => t('sv.state.' + s);
const verdict = (s) => h('span', { class: 'vd vd-' + (KIND[s] || 'none') }, KIND[s] ? markIcon(KIND[s]) : null, state(s));
const margin = (v) => (v === null ? t('hv.nofigure') : v < 0.001 ? '<0.001' : fmt.num(v, v < 0.01 ? 3 : v < 1 ? 2 : 1));

export function verdictLine(held) {
  if (!held) return t('sv.unrated');
  if (held.mode === 'around' && held.sentence) return t('sv.around', { range: held.sentence });      // the words of the Overview: no single skull is claimed
  return held.solo >= 10 ? t('sv.holds_all') : held.solo <= 0 ? (held.hi <= 0 ? t('sv.holds_none_all') : t('sv.holds_none', { hi: held.hi })) : t('sv.holds', { n: held.solo });
}

// One row per skull: the margin on a log scale, its range, and the line a margin of 1 stands on.
export function marginDrawing(skulls, width, summary) {
  const rated = skulls.filter((s) => s.margin !== null);
  if (!rated.length) return null;
  const narrow = width < 420;
  const left = 34, right = narrow ? 96 : 110, rowH = 24, top = 22;
  const max = Math.max(10, ...rated.map((s) => s.margin_hi));
  const min = Math.min(0.1, Math.max(0.001, Math.min(...rated.map((s) => s.margin_lo))));
  const hi = 10 ** Math.ceil(Math.log10(max)), lo = 10 ** Math.floor(Math.log10(min));
  const x = log(lo, hi, left + 6, width - right);
  const height = top + skulls.length * rowH + 34;
  const grid = [];
  for (let v = lo; v <= hi * 1.0001; v *= 10) {
    const d = Number(v.toPrecision(1));
    grid.push(line(x(d), top - 4, x(d), height - 30, 'ch-grid'), text(x(d), height - 17, fmt.short(d, 3), 'ch-tl', 'middle'));
  }
  const oneRight = x(1) > width / 2;
  return drawing(width, height, t('sv.drawing_label', { summary }),
    grid,
    line(x(1), top - 8, x(1), height - 30, 'ch-limit'),
    text(x(1) + (oneRight ? -4 : 4), 12, t('sv.one'), 'ch-tl strong', oneRight ? 'end' : 'start'),
    skulls.map((s, i) => {
      const y = top + i * rowH + rowH / 2;
      return h('g', null,
        text(2, y + 4, 'R' + s.skull, 'ch-lab'),
        s.margin === null ? null : [whisker(x(s.margin_lo), x(s.margin_hi), y), mark(KIND[s.state], x(s.margin), y)],
        text(width - right + 10, y + 4, state(s.state), 'ch-tl vd-' + (KIND[s.state] || 'none')));
    }),
    text(left, height - 3, t('sv.axis'), 'ch-tl'));
}

function skullTables(d) {
  const th = (k, num = true) => h('th', { scope: 'col', class: num ? 'n' : false }, t(k));
  const table = (title, cols) => scroll(title, h('table', { class: 'hv-t' }, h('caption', { class: 'vh' }, title),
    h('thead', null, h('tr', null, th('sv.col.skull', false), cols.map((c) => th(c[0], c[2] !== false)))),
    h('tbody', null, d.skulls.map((s) => h('tr', { class: s.skull === d.skull ? 'cur' : false }, h('th', { scope: 'row' }, 'R' + s.skull),
      cols.map((c) => h('td', { class: c[2] === false ? false : 'n' }, c[1](s))))))));
  const rated = d.skulls.some((s) => s.margin !== null);
  // a column that says the same on all ten rows is said once, above the table
  const all = [
    ['sv.col.hit', (s) => fmt.num(s.monster.hit)], ['sv.col.ehp_p_hit', (s) => fmt.num(s.ehp_phys_at_skull)],
    ['sv.col.ehp_m_hit', (s) => fmt.num(s.ehp_mag_at_skull)], ['sv.col.damage', (s) => fmt.num(s.monster.damage)],
    ['sv.col.incoming', (s) => fmt.num(s.incoming_per_s)], ['sv.col.heal', (s) => fmt.short(s.heal_per_s, 1)],
    ['sv.col.chance', (s) => fmt.num(s.monster.chance_to_hit) + ' %'], ['sv.col.attack', (s) => fmt.num(s.monster.attack)],
    ['sv.col.dc', (s) => fmt.num(s.monster.dc)]];
  const flat = all.filter(([, f]) => d.skulls.length > 1 && d.skulls.every((s) => f(s) === f(d.skulls[0])));
  return [
    part(t('sv.table'), table(t('sv.table'), [
      ['sv.col.verdict', (s) => verdict(s.state), false],
      ...(rated ? [['sv.col.margin', (s) => margin(s.margin)], ['sv.col.range', (s) => (s.margin === null ? '' : margin(s.margin_lo) + ' – ' + margin(s.margin_hi))]] : []),
      ['sv.col.ttl', (s) => (s.time_to_live_s === null ? t('sv.ttl_long') : seconds(s.time_to_live_s))],
      ['sv.col.ehp_p', (s) => fmt.num(s.ehp_phys)], ['sv.col.ehp_m', (s) => fmt.num(s.ehp_mag)]])),
    part(t('sv.monster'),
      flat.length ? h('p', null, t('sv.same', { list: flat.map(([k, f]) => t(k) + ' ' + f(d.skulls[0])).join('; ') })) : null,
      flat.length < all.length ? table(t('sv.monster'), all.filter((c) => !flat.includes(c))) : null),
  ];
}

// "Hit Points: the floor for Reaper" opens the ledger of Hit Points when the state has that figure.
function statKey(name, stats) {
  return Object.keys(stats || {}).find((k) => stats[k].label === name) || '';
}

// the three guards that are percentages
const pctOf = (label) => (/^(Dodge|Fortification)/.test(label) ? ' %' : '');
// The guards are computed with Reaper on at the skull: a figure is a link only to a view that holds the same number.
function haveCell(g, doc) {
  const have = fmt.short(g.have, 1) + pctOf(g.label);
  const name = g.label.split(':')[0];
  const same = (v) => Math.round(v) === Math.round(g.have);
  const key = statKey(name, doc && doc.stats);
  const button = (attr, value) => h('button', { type: 'button', class: 'link', [attr]: value, 'data-k': 'gs:' + g.label }, have);
  if (key && same(doc.stats[key].value)) return button('data-stat', key);
  const phys = doc && doc.defence && doc.defence.rows.find((r) => r.key === 'phys');
  if (phys && (phys.parts || []).some((p) => p.label.replace(' %', '') === name && same(p.value))) return button('data-explain', 'defence:phys');
  return have;
}

function guards(d, doc) {
  const rows = d.guards.map((g) => {
    const gap = Math.abs(g.need - g.have);
    const result = g.ok ? t('sv.meets') : t(g.kind === 'cap' ? 'sv.over' : 'sv.short', { n: fmt.short(gap, 1) + pctOf(g.label) });
    return h('tr', null, h('th', { scope: 'row' }, g.label),
      h('td', { class: 'n v' }, haveCell(g, doc)),
      h('td', { class: 'n' }, fmt.short(g.need, 1) + pctOf(g.label)),
      h('td', null, h('span', { class: 'vd vd-' + (g.ok ? 'ok' : 'no') }, markIcon(g.ok ? 'ok' : 'no'), result)));
  });
  return part(t('sv.guards'), h('p', { class: 'hint' }, d.guards_note),
    doc && doc.defence && doc.defence.note ? h('p', { class: 'hint' }, /^Survival is priced/.test(doc.defence.note) ? t('sv.note', { n: d.skull }) : doc.defence.note) : null,
    scroll(t('sv.guards'), h('table', { class: 'hv-t wrap' }, h('caption', { class: 'vh' }, t('sv.guards')),
      h('thead', null, h('tr', null, ['sv.col.ask', 'sv.col.have', 'sv.col.need', 'sv.col.ok'].map((k, i) => h('th', { scope: 'col', class: i === 1 || i === 2 ? 'n' : false }, t(k))))),
      h('tbody', null, rows))));
}

function healing(d) {
  const big = Math.max(1, ...d.healing.map((x) => x.per_s));
  return part(t('sv.healing'),
    d.healing.length ? h('table', { class: 'hv-t wrap' }, h('caption', { class: 'vh' }, t('sv.healing')),
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('sv.col.source')), h('th', { scope: 'col', class: 'n' }, t('sv.col.persec')), h('th', { scope: 'col', class: 'barc' }, h('span', { class: 'vh' }, t('desk.col.bar'))), h('th', { scope: 'col' }, t('sv.col.how')))),
      h('tbody', null, d.healing.map((x) => h('tr', null, h('th', { scope: 'row' }, x.source), h('td', { class: 'n v' }, fmt.short(x.per_s, 1)), h('td', { class: 'barc' }, bar(x.per_s / big)), h('td', null, ev(x.evidence))))))
      : h('p', null, t('sv.nohealing')),
    h('p', { class: 'hint' }, d.healing_note));
}

function elements(d, evidence) {
  const big = Math.max(1, ...d.elements.map((x) => x.ehp || 0));
  return part(t('sv.elements'), scroll(t('sv.elements'), h('table', { class: 'hv-t' }, h('caption', { class: 'vh' }, t('sv.elements')),
    h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('sv.col.element')), h('th', { scope: 'col', class: 'n' }, t('sv.col.resist')), h('th', { scope: 'col', class: 'n' }, t('sv.col.absorb')),
      h('th', { scope: 'col', class: 'n' }, t('sv.col.ehp', { n: d.skull })), h('th', { scope: 'col', class: 'barc' }, h('span', { class: 'vh' }, t('desk.col.bar'))))),
    h('tbody', null, d.elements.map((x) => h('tr', null, h('th', { scope: 'row' }, x.element), h('td', { class: 'n' }, fmt.num(x.resist)), h('td', { class: 'n' }, fmt.short(x.absorb, 1) + ' %'),
      h('td', { class: 'n v' }, x.immune ? t('sv.immune') : fmt.num(x.ehp)), h('td', { class: 'barc' }, x.immune ? null : bar(x.ehp / big))))))),
    h('p', { class: 'hint' }, t('sv.ev_ehp'), ' ', ev(evidence)));
}

function points(d) {
  const p = d.points;
  return part(t('sv.points'), h('p', null, p.note),
    p.changes && p.changes.length ? h('table', { class: 'hv-t wrap' }, h('caption', { class: 'vh' }, t('sv.points')),
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('sv.col.figure')), h('th', { scope: 'col', class: 'n' }, t('sv.col.without')), h('th', { scope: 'col', class: 'n' }, t('sv.col.with')))),
      h('tbody', null, p.changes.map((c) => h('tr', null, h('th', { scope: 'row' }, c.label), h('td', { class: 'n' }, fmt.short(c.without, 1)), h('td', { class: 'n v' }, fmt.short(c.with, 1)))))) : null);
}

export function survivalView(d, { width = 640, state: doc = null } = {}) {
  const held = d.held;
  const summary = verdictLine(held);
  const phys = doc && doc.defence && doc.defence.rows.find((r) => r.key === 'phys');
  return h('div', { class: 'sv' },
    h('p', { class: 'hv-answer' }, summary),
    held ? h('p', { class: 'hv-sub' }, held.solo <= 0 || held.mode === 'around' ? null : t(held.lo <= 0 ? 'sv.range_none' : 'sv.range', { lo: held.lo, hi: held.hi }) + '.', ' ', ev(held.evidence), ' ', held.note) : null,
    d.notes.length && !held ? h('p', { class: 'hv-sub' }, d.notes[0]) : null,
    held ? part(t('sv.drawing'), marginDrawing(d.skulls, width, summary)) : null,
    skullTables(d),
    h('p', { class: 'hint' }, held ? [t('sv.ev_margin'), ' ', ev(held.evidence), '  '] : null,
      t('sv.ev_ehp'), ' ', ev(phys ? phys.evidence : 'C'), '  ', t('sv.ev_monster'), ' ', ev('D'), '  ', phys ? link('defence:phys', t('sv.ehp_how')) : null),
    h('div', { class: 'hv-two' }, guards(d, doc), healing(d), elements(d, phys ? phys.evidence : 'C'), points(d)),
    fold('sv-notes', t('hv.notes'), h('ul', { class: 'hv-notes' }, d.notes.map((n) => h('li', null, n)))));
}

const slow = loader();

function view(ctx, node) {
  if (!ctx.doc) return null;
  const s = ask(slow, ctx, 'survival');
  return [progress(s, t('sv.what')), s.doc ? h('div', { class: s.status === 'idle' ? '' : 'hv-old' }, survivalView(s.doc, { width: widthOf(node), state: ctx.doc })) : null];
}

registerTab({ key: 'survival', label: 'desk.tab.survival', ...heavyTab('survival', view, wireSlow(slow)) });
