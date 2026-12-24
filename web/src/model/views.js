// The parts of How it works that are drawn from stored data, as plain nodes (vdom.js): a test reads them without a browser.
// Text from data is always a text node.
import { h } from '../vdom.js';
import { t } from '../i18n.js';
import { num, sig3, valueText, rangeText, EVIDENCE, safeLink, paramBlocks } from './data.js';

export const ev = (letter) => (letter ? h('span', { class: 'ev', title: t('model.ev.' + letter) }, EVIDENCE[letter] || letter) : null);

const scroll = (label, table) => h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': label }, table);
const head = (cols) => h('thead', null, h('tr', null, cols.map(([text, cls]) => h('th', { scope: 'col', class: cls || false }, text))));

// ---------------------------------------------------------------- the walk

const term = (value, label, cls = '') => h('li', { class: 'eq-t ' + cls }, h('b', null, value), h('span', null, label));
const op = (sign) => h('li', { class: 'eq-op', 'aria-hidden': 'false' }, sign);

// The whole figure on one line, with the example's numbers.
export function equation(ex) {
  const kids = [];
  const terms = ex.terms;
  const cast = ex.formulas.find((f) => f.key === 'spell_cast');
  if (cast) {
    const top = ex.rows.filter((r) => r.kind === 'spell').sort((a, b) => b.value - a.value)[0];
    const others = terms.spell - top.value;
    kids.push(term(num(top.per_use, 0), t('model.eq.cast', { spell: top.name })), op('×'), term(num(top.per_min, 1), t('model.eq.casts')), op('÷'), term('60', t('model.eq.seconds')),
      op('+'), term(num(others, 0), t('model.eq.otherspells', { n: ex.rows.filter((r) => r.kind === 'spell').length - 1 })));
  } else {
    const val = (key) => ex.formulas.find((f) => f.key === key);
    const swing = val('weapon_hit').out.hit, dps = val('weapon_dps');
    const hits = dps.values.hits + dps.values.off_hits;
    kids.push(term(num(swing, 0), t('model.eq.swing')), op('×'), term(num(hits, 1), t('model.eq.hits')), op('×'), term(num(dps.values.chain, 3), t('model.eq.chain')), op('÷'), term('60', t('model.eq.seconds')));
    for (const k of ['sneak', 'imbue', 'procs', 'actives']) if (terms[k]) kids.push(op('+'), term(num(terms[k], 0), t('model.eq.' + k)));
  }
  kids.push(op('='), term(num(sig3(ex.dps.value), 0), t('model.eq.dps'), 'eq-sum'));
  return h('div', { class: 'eq' },
    h('p', { class: 'eq-who' }, t('model.eq.who', { title: ex.title, classes: ex.classes, race: ex.race, level: ex.level, weapon: ex.weapon }), ' ',
      h('a', { class: 'link', href: `/bench?example=${encodeURIComponent(ex.sample)}` }, t('model.eq.open'))),
    h('ol', { class: 'eq-line' }, kids),
    h('p', { class: 'eq-range' }, t('model.eq.range', { lo: num(sig3(ex.dps.lo), 0), hi: num(sig3(ex.dps.hi), 0) }), ' ', ev(ex.dps.evidence), t('model.eq.rounded', { value: num(ex.dps.value, 0) })));
}

// Every damage row of the example, added up: what the formulas above do not spell out one by one.
export function rowsTable(ex) {
  const total = ex.rows.reduce((s, r) => s + r.value, 0);
  return h('article', { class: 'fx', id: 'f-rows' },
    h('h3', null, t('model.rows.title')),
    h('p', { class: 'fx-about' }, t(ex.terms.spell ? 'model.rows.about.spell' : 'model.rows.about')),
    scroll(t('model.rows.title'), h('table', { class: 'm-table rows-t' },
      head([[t('model.rows.name')], [t('model.rows.rate'), 'n'], [t('model.rows.each'), 'n'], [t('model.rows.value'), 'n']]),
      h('tbody', null, ex.rows.map((r) => h('tr', { class: r.kind === 'displaced' ? 'minus' : false },
        h('th', { scope: 'row' }, r.name), h('td', { class: 'n' }, r.per_min ? num(r.per_min, 1) : ''), h('td', { class: 'n' }, r.per_use ? num(r.per_use, 0) : ''), h('td', { class: 'n' }, num(r.value, 0))))),
      h('tfoot', null, h('tr', null, h('th', { scope: 'row', colspan: '3' }, t('model.rows.total')), h('td', { class: 'n' }, num(total, 0)))))));
}

// ---------------------------------------------------------------- what a letter stands for

export function ledger(stat) {
  const state = (r) => (r.state === 'beaten' ? t('model.st.beaten', { by: r.by || '?' }) : t('model.st.' + r.state));
  return h('div', { class: 'ledger-box' },
    h('h4', null, t('model.ins.stat', { name: stat.label })),
    h('p', { class: 'ins-v' }, h('b', null, num(stat.value) + (stat.unit === '%' ? ' %' : '')), ' ', ev(stat.evidence)),
    h('ul', { class: 'led' },
      stat.rows.map((r) => h('li', { class: 'led-' + r.state },
        h('span', { class: 'led-s' }, r.source, h('small', null, [r.type, state(r)].filter(Boolean).join(', '))),
        h('b', null, num(r.points || (r.state === 'counted' ? 0 : r.amount || 0))))),
      stat.steps.filter((s) => s.value).map((s) => h('li', { class: 'led-step' }, h('span', { class: 'led-s' }, s.label), h('b', null, num(s.value))))),
    stat.more ? h('p', { class: 'note' }, t('model.ins.more', { n: stat.more, points: num(stat.more_points) })) : null);
}

export function paramBox(row) {
  return h('div', { class: 'par-box' },
    h('h4', null, t('model.ins.param')),
    h('p', null, h('b', null, row.label), ': ', valueText(row.v), unitText(row), ' ', ev(row.ev)),
    h('p', null, row.means),
    h('p', null, h('button', { type: 'button', class: 'link', 'data-param': row.k }, t('model.ins.seeparam'))));
}

// o: {formula: {key, title}, name (as shown), label, from, value (number or null), example, bridge (why the value differs from the
// statistic's, or ''), stat (ledger or null), params: [rows]}
export function explain(o) {
  return h('div', { class: 'ins-body' },
    h('div', { class: 'ins-h' }, h('h3', null, o.label), h('button', { type: 'button', class: 'key', 'data-close': '1' }, t('model.ins.close'))),
    h('p', { class: 'note' }, t('model.ins.letter', { name: o.name, formula: o.formula.title })),
    o.value === null || o.value === undefined ? null : h('p', { class: 'ins-v' }, h('b', null, num(o.value, 4)), ' ', t('model.ins.in', { example: o.example })),
    o.bridge ? h('p', { class: 'bridged' }, o.bridge) : null,
    o.from ? h('p', null, t('model.ins.from', { from: o.from })) : null,
    o.stat ? ledger(o.stat) : null,
    o.params.map(paramBox));
}

// ---------------------------------------------------------------- parameters

// A unit is written only beside a number; "x" is a multiplier and a share needs no word.
const unitText = (r) => (!r.unit || r.unit === 'share' || typeof r.v === 'string' ? '' : r.unit === 'x' ? ' ×' : ' ' + r.unit);
const effectText = (e) => (e ? t('model.par.upto', { pct: num(e.pct, 1) }) : '');

function paramDetail(r, effect, examples) {
  return h('div', { class: 'par-more' },
    h('p', null, r.means),
    h('p', null, r.basis, (r.src || []).map((s) => [' ', safeLink(s.url) ? h('a', { class: 'link', href: safeLink(s.url), rel: 'noopener noreferrer' }, s.title) : s.title])),
    effect ? h('p', null, t('model.par.effect', { list: Object.entries(effect.by).map(([k, v]) => `${examples[k] || k} ${v > 0 ? '+' : '−'}${num(Math.abs(v), 1)} %`).join(', ') })) : null,
    h('p', { class: 'note' }, t('model.par.key', { key: r.k })));
}

export function paramTable(doc, effects, state, examples = {}) {
  const { blocks, count, total } = paramBlocks(doc, effects, state);
  const groups = Object.fromEntries(doc.groups.map((g) => [g.key, g.label]));
  const filtered = Boolean(state.q?.trim() || state.group);
  const isOpen = (b) => b.key === 'moves' || filtered || Boolean(state.areas?.has(b.key));
  const areas = blocks.filter((b) => b.key !== 'moves');
  const allOpen = areas.every(isOpen);
  const heading = (b) => {
    if (b.key === 'moves') return t('model.par.top', { n: b.rows.length });
    const text = `${b.label} (${b.rows.length})`;
    return filtered ? text : h('button', { type: 'button', class: 'grp-b', 'data-area': b.key, 'aria-expanded': isOpen(b) ? 'true' : 'false' }, text);
  };
  const row = (r, inMoves) => {
    const open = state.open.has(r.k), e = effects[r.k];
    const main = h('tr', { class: 'par' + (open ? ' open' : ''), id: 'p-' + r.k },
      h('th', { scope: 'row' }, h('button', { type: 'button', class: 'par-name', 'aria-expanded': open ? 'true' : 'false', 'data-row': r.k }, r.name || r.label),
        inMoves ? h('small', null, groups[r.g]) : null),
      h('td', { class: 'v' }, valueText(r.v), unitText(r)),
      h('td', { class: 'r', 'data-l': t('model.par.range') }, rangeText(r.range)),
      h('td', { class: 'e' }, ev(r.ev)),
      h('td', { class: 'n m', 'data-l': t('model.par.moves') }, effectText(e)));
    return open ? [main, h('tr', { class: 'par-d' }, h('td', { colspan: '5' }, paramDetail(r, e, examples)))] : [main];
  };
  return h('div', null,
    h('p', { class: 'count', role: 'status' }, t('model.par.count', { n: count, total })),
    !filtered && areas.length ? h('p', null, h('button', { type: 'button', class: 'key', 'data-all': allOpen ? 'close' : 'open' }, t(allOpen ? 'model.par.closeall' : 'model.par.openall'))) : null,
    count ? scroll(t('model.par.table'), h('table', { class: 'm-table par-t' },
      head([[t('model.par.name')], [t('model.par.value')], [t('model.par.range')], [t('model.par.evidence')], [t('model.par.moves'), 'n']]),
      blocks.map((b) => h('tbody', null,
        h('tr', { class: 'grp' }, h('th', { colspan: '5', scope: 'rowgroup' }, heading(b))),
        isOpen(b) ? b.rows.map((r) => row(r, b.key === 'moves')) : null)))) : h('p', null, t('model.par.none')));
}

// ---------------------------------------------------------------- not counted, corrections

export function notCountedList(doc, rows, shown) {
  return h('div', null,
    h('p', { class: 'count', role: 'status' }, t('model.nc.count', { n: rows.length, total: doc.rows.length })),
    rows.length ? h('ul', { class: 'nc-l' }, rows.slice(0, shown).map((r) => h('li', null,
      h('p', null, h('b', null, r.name), ' ', h('span', { class: 'note' }, t('model.nc.on', { kind: t('model.kind.' + r.kind.replace(' ', '_')), n: r.n }))),
      h('p', null, doc.reasons[r.why] || r.why),
      r.ex && r.ex.length ? h('p', { class: 'note' }, t('model.nc.ex', { list: r.ex.join('; ') })) : null))) : h('p', null, t('model.nc.none')),
    rows.length > shown ? h('p', null, h('button', { type: 'button', class: 'key', 'data-more': '1' }, t('model.nc.more', { n: Math.min(100, rows.length - shown) }))) : null);
}

export function fixesList(rows, total) {
  return h('div', null,
    h('p', { class: 'count', role: 'status' }, t('model.fix.count', { n: rows.length, total })),
    scroll(t('model.fix.table'), h('table', { class: 'm-table fix-t' },
      head([[t('model.fix.subject')], [t('model.fix.change')], [t('model.fix.basis')]]),
      h('tbody', null, rows.map((r) => h('tr', null, h('th', { scope: 'row' }, r.subject), h('td', null, r.change, r.on === false ? ' ' + t('model.fix.off') : ''), h('td', null, r.basis)))))));
}
