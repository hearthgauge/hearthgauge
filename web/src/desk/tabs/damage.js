// The Damage tab: every source in groups that add up to the Estimated DPS, the hand calculation as a chain that
// ends on that figure, what drives the range and what is not counted. Every DPS has three significant digits.
import { termsOf } from '../terms.js';
import { toDOM } from '../../vdom.js';
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h, link, table } from '../ui.js';
import { groupOfRow, rowName } from '../explain.js';
import * as fmt from '../format.js';
import { fortification } from '../head.js';

export function damageRows(doc, pinned, target = '') {
  const total = doc.damage.total.value;
  const compare = pinned && pinned !== doc && pinned.damage.total.value !== total;
  const big = Math.max(1, ...doc.damage.rows.map((r) => Math.abs(r.value)));
  const bar = (v) => h('svg', { class: 'ch-b' + (v < 0 ? ' neg' : ''), viewBox: '0 0 100 8', preserveAspectRatio: 'none', 'aria-hidden': 'true' }, h('rect', { x: 0, y: 0, width: Math.max(1, (Math.abs(v) / big) * 100).toFixed(1), height: 8 }));
  const delta = (now, old) => {
    if (!compare) return null;
    if (old === undefined) return h('em', { class: 'up' }, t('desk.new'));
    const c = fmt.change(now, old, {});
    return c.dir === 'same' || Math.abs(now - old) < 0.5 ? null : h('em', { class: c.dir }, fmt.signed(Math.round(now - old)));
  };
  return doc.damage.groups.map((g) => {
    const rows = doc.damage.rows.filter((r) => groupOfRow(r) === g.key);
    const before = compare ? pinned.damage.groups.find((x) => x.key === g.key) : null;
    const gone = compare ? pinned.damage.rows.filter((r) => groupOfRow(r) === g.key && !doc.damage.rows.some((x) => x.name === r.name)) : [];
    const cells = (r) => [h('td', { class: 'n v' }, fmt.dps(r.value)), h('td', { class: 'n' }, fmt.share(r.value, total)), h('td', { class: 'bar' }, bar(r.value)),
      h('td', { class: 'n min' }, r.per_min ? fmt.short(r.per_min, 1) : ''), h('td', { class: 'n use' }, r.per_use ? fmt.num(r.per_use) : '')];
    const cls = (base, r) => [base, r.value < 0 ? 'neg' : '', target === 'row:' + r.id ? 'cur' : ''].filter(Boolean).join(' ');
    // a group of one source is one line, not the same line twice
    if (rows.length === 1 && !gone.length) {
      const r = rows[0], name = rowName(r);
      return h('tbody', null, h('tr', { class: cls('gr one dmg-r', r), 'data-row': r.id },
        h('th', { scope: 'row' }, link('row:' + r.id, name.startsWith(g.label) ? name : g.label + ': ' + name), delta(g.value, before ? before.value : undefined)), cells(r)));
    }
    return h('tbody', null,
      h('tr', { class: 'gr' + (target === 'group:' + g.key ? ' cur' : '') },
        h('th', { scope: 'row' }, link('group:' + g.key, g.label), delta(g.value, before ? before.value : undefined)),
        h('td', { class: 'n' }, fmt.dps(g.value)), h('td', { class: 'n' }, fmt.share(g.value, total)), h('td', { class: 'bar' }), h('td', { class: 'n min' }), h('td', { class: 'n use' })),
      rows.map((r) => {
        const old = compare ? pinned.damage.rows.find((x) => x.name === r.name) : null;
        return h('tr', { class: cls('dmg-r', r), 'data-row': r.id },
          h('th', { scope: 'row' }, link('row:' + r.id, rowName(r)), delta(r.value, old ? old.value : undefined)), cells(r));
      }),
      gone.map((r) => h('tr', { class: 'gone' }, h('th', { scope: 'row' }, h('s', null, rowName(r))), h('td', { class: 'n' }, h('s', null, fmt.dps(r.value))), h('td', { class: 'n' }, t('desk.gone')), h('td', { class: 'bar' }), h('td', { class: 'n min' }), h('td', { class: 'n use' }))));
  });
}

// What a step did to the one before it, read in its own working: "687.5 x ..." is a factor, "2,951 + ..." an addition.
export function chip(step, prev) {
  if (!prev || !prev.value) return '';
  const m = /^\s*([\d,.]+) ([x+]) /.exec(step.text);
  if (!m || Math.abs(Number(m[1].replace(/,/g, '')) - prev.value) > prev.value * 0.001) return '';
  return m[2] === 'x' ? '×' + fmt.num(step.value / prev.value, 2) : fmt.signed(Math.round(step.value - prev.value));
}

// The foot of the chain: what the other sources add, then the total, equal to the figure at the top of the page.
function chainEnd(d) {
  const last = d.chain[d.chain.length - 1];
  const rest = last && /per second/i.test(last.label) ? d.total.value - last.value : 0;
  return [
    Math.abs(rest) >= 1 ? h('li', { class: 'stage' }, h('button', { type: 'button', 'data-explain': 'dps', 'data-k': 'x:rest' },
      h('b', { class: 'chip' }, rest > 0 ? '+' : fmt.MINUS), h('span', { class: 'sg-l' }, t('desk.damage.rest')), h('span', { class: 'sg-v' }, fmt.signed(Math.round(rest))), h('span', { class: 'sg-t' }, t('desk.damage.rest.note')))) : null,
    h('li', { class: 'total' }, h('span', null, t('desk.dps')), h('b', null, fmt.dps(d.total.value))),
  ];
}

// One line per doubt, with the side or the two sides it moves the figure to.
function drivers(d) {
  const total = d.total.value;
  const list = d.drivers.map((x) => ({ ...x, ends: [x.lo, x.hi].filter((v) => Math.abs(v - total) > total * 0.001) })).filter((x) => x.ends.length);
  if (!list.length) return h('p', { class: 'hint' }, t('desk.damage.norange'));
  const out = (v) => fmt.sig3(v) < fmt.sig3(d.total.lo) || fmt.sig3(v) > fmt.sig3(d.total.hi);
  return [
    table({ caption: t('desk.damage.range'), columns: [{ label: t('desk.col.doubt') }, { label: t('desk.col.change'), num: true }, { label: t('desk.col.gives'), num: true }],
      rows: list.map((x) => ({ cells: [[x.label, x.note ? h('small', null, x.note) : null],
        x.ends.map((v) => h('span', { class: 'end ' + (v < total ? 'down' : 'up') }, fmt.signed(fmt.sig3(v - total)))),
        x.ends.map((v) => h('span', { class: 'end' }, fmt.dps(v)))] })) }),
    list.some((x) => x.ends.some(out)) ? h('p', { class: 'hint' }, t('desk.damage.outside')) : null,
  ];
}

// Each number of a step by name, under its working.
const numbers = (list) => (list.length ? h('dl', { class: 'sg-n' }, list.map((x) => h('div', null, h('dt', null, x.n), h('dd', null, x.name, x.cond ? [' ', h('button', { type: 'button', class: 'link', 'data-act': 'to-cond', 'data-k': 'x:cond' }, t('desk.tm.target'))] : null)))) : null);

// A build that casts and swings: what each side makes here, and in a three-minute fight, where spell points run short.
function mixLine(d) {
  if (!d.mix) return null;
  const pct = (v) => Math.round(v * 100);
  const long = d.mix.long_weapon_share;
  return h('p', { class: 'hint dmg-mix' }, h('b', null, t('desk.damage.mix')), ' ',
    pct(d.mix.weapon_share) === 0 ? t('desk.damage.mix.spells') : t('desk.damage.mix.here', { spells: 100 - pct(d.mix.weapon_share), weapon: pct(d.mix.weapon_share), only: fmt.dps(d.mix.spells_only) }),
    long === null ? null : ' ' + t('desk.damage.mix.long', { weapon: pct(long) }));
}

const SECOND = ['abilities', 'spells', 'area'];

export function damageView(doc, pinned, target) {
  const d = doc.damage;
  const head = ['desk.col.source', 'desk.col.dps', 'desk.col.share'];
  const cols = h('thead', null, h('tr', null,
    head.map((k, i) => h('th', { scope: 'col', class: ['', 'n v', 'n shr'][i] || false }, t(k))),
    h('th', { scope: 'col', class: 'bar' }, h('span', { class: 'vh' }, t('desk.col.bar'))),
    h('th', { scope: 'col', class: 'n min' }, t('desk.col.permin')), h('th', { scope: 'col', class: 'n use' }, t('desk.col.peruse'))));
  const bodies = damageRows(doc, pinned, target);
  const parts = [false, true].map((second) => bodies.filter((_, i) => SECOND.includes(d.groups[i].key) === second)).filter((x) => x.length);
  const chain = d.chain.map((c, i) => h('li', { class: 'stage' + (target === 'chain:' + i ? ' cur' : '') },
    h('button', { type: 'button', 'data-explain': 'chain:' + i, 'data-k': 'x:chain:' + i },
      h('b', { class: 'chip' }, chip(c, d.chain[i - 1])),
      h('span', { class: 'sg-l' }, c.label), h('span', { class: 'sg-v' }, fmt.short(c.value, c.value < 1000 ? 1 : 0)), h('span', { class: 'sg-t' }, fmt.tidy(c.text.split(';')[0]))),
    numbers(termsOf(doc, i).filter((x) => !x.step))));
  return h('div', { class: 'dmg' + (parts.length > 1 ? ' two' : '') },
    h('h2', { class: 'vh' }, t('desk.tab.damage')),
    parts.map((x) => h('div', { class: 'dmg-rows' }, h('table', { class: 'rows' }, h('caption', { class: 'vh' }, t('desk.damage.caption')), cols, x))),
    h('p', { class: 'dmg-total' }, link('dps', t('desk.dps')), h('b', null, fmt.dps(d.total.value))),
    mixLine(d),
    fortification(doc) === null ? null : h('p', { class: 'hint dmg-fort' }, t('desk.damage.fort', { target: (doc.conditions.targets.find((x) => x.key === doc.conditions.value.target) || {}).label, n: fortification(doc) })),
    h('div', { class: 'dmg-side' },
      h('h3', null, t('desk.damage.chain')),
      d.chain.length ? [h('ol', { class: 'path' }, chain, chainEnd(d)), h('p', { class: 'hint' }, t('desk.tm.units'))] : h('p', { class: 'hint' }, t('desk.damage.nochain')),
      h('h3', null, t('desk.damage.range')),
      drivers(d),
      h('details', { class: 'nc' }, h('summary', { 'data-k': 'nc' }, h('h3', null, t('desk.damage.not', { n: d.not_counted.length }))),
        h('ul', null, d.not_counted.map((n) => h('li', null, h('b', null, n.name), h('span', null, [n.where, n.reason].filter(Boolean).join('. '))))))));
}

registerTab({
  key: 'damage', label: 'desk.tab.damage',
  mount(node, ctx) { this.node = node; this.update(ctx); },
  update(ctx) {
    const nc = this.node.querySelector('details');
    const wasOpen = nc && nc.open;
    ctx.render(this.node, ctx.doc ? damageView(ctx.doc, ctx.pinned, ctx.target) : null);
    if (wasOpen) this.node.querySelector('details').open = true;
  },
});
