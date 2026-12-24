// Enhancement trees and destinies: a table of trees, then one tree as the game draws it, tier by tier.
import { h, t, dash, to, toThing, section, lines, facts, list } from './ui.js';
import { load } from './load.js';
import { distinct, fold } from './find.js';
import { thing } from './url.js';
import { effects } from './k-chars.js';

let trees = null;
export function treeRows() {
  if (!trees) {
    trees = load('ref-trees-index.json').then((d) => d.rows.map((r) => Object.assign(r, { _s: fold([r.n, r.kind, ...(r.req || [])].join(' ')) })));
    trees.catch(() => { trees = null; });
  }
  return trees;
}
export const short = (name, tree) => (name.startsWith(tree + ': ') ? name.slice(tree.length + 2) : name);

// The enhancements in reading order, a tier at a time, left to right.
export function tiers(rows) {
  const by = new Map();
  for (const r of [...rows].sort((a, b) => a.y - b.y || a.x - b.x)) by.set(r.y, [...(by.get(r.y) || []), r]);
  return [...by];
}

const spent = (n) => t(n === 1 ? 'data.spentfirst.one' : 'data.spentfirst', { n });

export function grid(tree, selected, address) {
  const wide = Math.max(...tree.rows.map((r) => r.x)) + 1;
  return h('div', { class: 'tree cols-' + wide, role: 'list', 'aria-label': tree.n }, tiers(tree.rows).map(([y, row]) => h('div', { class: 'tier', role: 'listitem' },
    h('h2', null, row[0].tier ? t('data.tier', { n: row[0].tier }) : t('data.cores'), row[0].s ? h('small', null, spent(row[0].s)) : null),
    h('ul', null, row.map((r) => h('li', { class: 'gx' + r.x },
      h('a', { href: thing('trees', tree.n, { e: r.n }), 'data-nav': '', 'data-k': 'enh:' + r.n, class: 'node', 'aria-current': r.n === selected ? 'true' : null },
        h('span', { class: 'node-n' }, short(r.n, tree.n)),
        h('span', { class: 'node-k' }, t(r.k > 1 ? 'data.ranks' : 'data.rank', { n: r.k }), ' · ', t('data.cost', { n: (r.c || []).join('/') }),
          r.sel ? ' · ' + t('data.choices', { n: r.sel.length }) : ''),
        h('i', { class: 'mark ' + (r.p || (r.d || []).length || (r.sel || []).some((s) => s.p || (s.d || []).length) ? 'm-counted' : 'm-not_counted'), 'aria-hidden': 'true' })))))))) ;
}

const reqs = (rq) => (rq && rq.length ? h('ul', { class: 'plain' }, rq.map((x) => h('li', null, x))) : null);
const body = (r) => [
  r.t ? h('div', { class: 'gametext' }, r.t.split('\n').filter(Boolean).map((p) => h('p', null, p))) : null,
  section(t('data.brings'), r.e || r.p ? effects(r) : null),
];

export function enhancement(tree, r) {
  return {
    title: short(r.n, tree.n), sub: [tree.n, r.tier ? t('data.tier', { n: r.tier }) : t('data.core'), t(r.k > 1 ? 'data.ranks' : 'data.rank', { n: r.k }), t('data.cost', { n: (r.c || []).join('/') }), r.ck ? t('data.clicky') : ''].filter(Boolean).join(' · '),
    actions: [], back: thing('trees', tree.n),
    body: [body(r), r.sel ? section(t('data.choose'), r.sel.map((s) => h('div', { class: 'choice' }, h('h4', null, short(s.n, short(r.n, tree.n))), body(s), reqs(s.rq)))) : null,
      section(t('data.req'), reqs(r.rq), r.s ? h('p', null, spent(r.s)) : null)],
  };
}

const kinds_ = {
  trees: {
    rows: treeRows,
    sort: 'n',
    filters: (ctx, all) => [{ key: 'tk', label: t('data.f.kind'), options: distinct(all, (r) => r.kind).map((x) => [x, t('data.tk.' + x)]), test: (r, v) => r.kind === v }],
    columns: (ctx, state) => [
      { key: 'n', label: t('data.c.name'), w: 'name', val: (r) => r.n, sub: (r) => t('data.tk.' + r.kind), href: (r) => thing('trees', r.n, { filters: state.filters, q: state.q }) },
      { key: 'kind', label: t('data.f.kind'), w: 's', cls: 'opt', val: (r) => t('data.tk.' + r.kind) },
      { key: 'points', label: t('data.c.points'), num: true, w: 's', val: (r) => r.points },
      { key: 'rows', label: t('data.c.enh'), num: true, w: 's', cls: 'opt', val: (r) => r.rows },
      { key: 'req', label: t('data.req'), w: 'xl', cls: 'opt', val: (r) => list(r.req) },
    ],
    // A tree is not beside the table: it takes its place (see app.js), the detail holds the enhancement chosen.
    async page(r, ctx, state) {
      const tree = await load(r.file);
      const chosen = tree.rows.find((x) => x.n === state.e);
      return {
        title: tree.n, sub: [t('data.tk.' + tree.kind), t('data.points', { n: r.points }), list(tree.req)].join(' · '),
        main: grid(tree, state.e, state), back: thing('trees', '', { filters: state.filters }),
        detail: chosen ? enhancement(tree, chosen) : null,
      };
    },
  },
};
export const kinds = kinds_;
