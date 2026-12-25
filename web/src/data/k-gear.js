// Augments, filigrees, sets and the stored gear sets.
import { h, t, dash, to, toThing, section, lines, lamp, facts, joined, legend, list } from './ui.js';
import { distinct, fold } from './find.js';
import { countFacets } from './facets.js';
import { load, rows } from './load.js';
import { thing } from './url.js';
import { allItems, slotName } from './k-items.js';
import * as mine from './mine.js';

const gearText = (r) => [...(r.e || []), ...(r.r || []), ...(r.t || []), (r.o || {}).d].filter(Boolean);
const setText = (r) => (r.tiers || []).flatMap((x) => x.e);
export const augmentRows = () => rows('augments.json', gearText);
export const filigreeRows = () => rows('filigrees.json', gearText);
export const setRows = () => rows('sets.json', setText);

const nameCol = (kind, state, sub) => ({ key: 'n', label: t('data.c.name'), w: 'name', val: (r) => r.n, cell: (r) => mine.named(r.n), sub,
  href: (r) => thing(kind, r.id || r.n, { filters: state.filters, q: state.q, sort: state.sort, cmp: state.cmp }) });
const statFilter = (meta) => ({ key: 'stat', label: t('data.f.stat'), options: Object.entries(meta.stats).sort((a, b) => a[1].localeCompare(b[1])), test: (r, v) => !!(r.f && r.f[v]) });
const statCol = (meta, key) => (key && Object.hasOwn(meta.stats, key) ? [{ key: 's:' + key, label: meta.stats[key], num: true, w: 'stat', cls: 'stat', val: (r) => (r.f && r.f[key]) || null, cell: (r) => dash(r.f && r.f[key]) }] : []);
const effectCol = (get) => ({ key: 'e', label: t('data.c.effect'), w: 'xl', cls: 'opt', val: get });
const setOptions = (all) => distinct(all, (r) => r.t).map((x) => [x, x]);
const setLinks = (names) => (names || []).map((n) => h('p', null, toThing('sets', n, t('data.seesetn', { name: n }))));
const statFacts = (meta, f) => facts(Object.entries(f || {}).map(([k, v]) => [meta.stats[k] || k, v]));

// An augment whose value grows by level states no minimum of its own: it starts at the first level of its table.
export const augmentLevel = (r) => r.l || (r.ch && r.ch.lv && r.ch.lv[0]) || 0;

export function levelValues(ch) {
  return ch ? h('table', { class: 'small' }, h('caption', { class: 'vh' }, t('data.bylevel')), h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('data.fromlevel')), h('th', { scope: 'col', class: 'n' }, t('data.value')))),
    h('tbody', null, ch.lv.map((lv, i) => h('tr', null, h('td', null, lv), h('td', { class: 'n' }, ch.v[i]))))) : null;
}

const owning = async (rows) => (await Promise.all([rows, mine.loadMine()]))[0];
const augments = {
  rows: () => owning(augmentRows()),
  empty: (values) => mine.emptyText(values),
  after: (ctx, box, { rows: all, filters, values, q }) => mine.paintOwn(box, countFacets(all, filters, values, q).own, values),
  sort: '-l',
  filters: (ctx, all) => [
    { key: 'socket', label: t('data.f.socket'), options: distinct(all, (r) => r.k).map((x) => [x, x]), test: (r, v) => (r.k || []).includes(v) },
    { key: 'min', label: t('data.f.min'), type: 'number', test: (r, v) => augmentLevel(r) >= Number(v) },
    { key: 'max', label: t('data.f.max'), type: 'number', test: (r, v) => augmentLevel(r) <= Number(v) },
    statFilter(ctx.meta),
    { key: 'set', label: t('data.f.set'), type: 'list', options: setOptions(all), test: (r, v) => (r.t || []).includes(v) },
    mine.ownFilter(),
  ],
  columns: (ctx, state) => [
    nameCol('augments', state, (r) => list(r.k)),
    { key: 'l', label: t('data.c.level'), num: true, w: 'xs', val: (r) => augmentLevel(r) || null },
    ...statCol(ctx.meta, state.filters.stat),
    { key: 'k', label: t('data.c.socket'), w: 'm', cls: 'opt', val: (r) => list(r.k), cell: (r) => h('span', { class: 'sockname' }, (r.k || []).slice(0, 2).map(lamp), ' ', list(r.k)) },
    effectCol((r) => (r.e || []).join(' · ')),
    { key: 'where', label: t('data.c.where'), w: 'l', cls: 'opt2', val: (r) => (r.o || {}).d || '' },
  ],
  detail: async (r, ctx) => (await mine.loadMine(), {
    title: r.n, sub: [augmentLevel(r) ? t('data.itemsub', { level: augmentLevel(r) }) : '', list(r.k)].filter(Boolean).join(' · '), actions: [{ act: 'try', label: t('data.try') }, mine.wantAction()],
    body: [mine.ownedSection(r.n), section(t('data.lines'), lines(r.e, r.u), legend()), levelValues(r.ch), r.g ? facts([[t('data.addsocket'), list(r.g)]]) : null,
      section(t('data.c.set'), setLinks(r.t)), section(t('data.where'), r.o && r.o.d ? h('p', null, r.o.d) : h('p', null, t('data.unknownsource'))),
      section(t('data.filtered'), statFacts(ctx.meta, r.f))],
  }),
};

const filigrees = {
  rows: () => owning(filigreeRows()),
  empty: augments.empty,
  after: augments.after,
  sort: 'n',
  filters: (ctx, all) => [
    { key: 'set', label: t('data.f.set'), options: setOptions(all), test: (r, v) => (r.t || []).includes(v) },
    statFilter(ctx.meta),
    mine.ownFilter(),
  ],
  columns: (ctx, state) => [
    nameCol('filigrees', state, (r) => list(r.t)),
    ...statCol(ctx.meta, state.filters.stat),
    { key: 'set', label: t('data.c.set'), w: 'l', cls: 'opt', val: (r) => list(r.t) },
    effectCol((r) => (r.e || []).join(' · ')),
    { key: 'r', label: t('data.c.rare'), w: 'l', cls: 'opt2', val: (r) => (r.r || []).join(' · ') },
  ],
  detail: (r, ctx) => ({
    title: r.n, sub: t('data.kind.filigree'), actions: [{ act: 'try', label: t('data.try') }],
    body: [section(t('data.lines'), lines(r.e, r.u), legend()), section(t('data.c.rare'), r.r ? lines(r.r, []) : null),
      section(t('data.c.set'), setLinks(r.t)), section(t('data.filtered'), statFacts(ctx.meta, r.f))],
  }),
};

const sets = {
  rows: setRows,
  sort: 'n',
  filters: () => [{ key: 'skind', label: t('data.f.kind'), options: [['gear', t('data.sk.gear')], ['filigree', t('data.sk.filigree')]], test: (r, v) => (v === 'filigree') === !!r.fil }],
  columns: (ctx, state) => [
    nameCol('sets', state, (r) => (r.fil ? t('data.sk.filigree') : t('data.sk.gear'))),
    { key: 'kind', label: t('data.f.kind'), w: 's', cls: 'opt2', val: (r) => (r.fil ? t('data.sk.filigree') : t('data.sk.gear')) },
    { key: 'pieces', label: t('data.c.pieces'), w: 's', cls: 'opt', val: (r) => r.tiers[0] && r.tiers[0].c, cell: (r) => r.tiers.map((x) => x.c).join(' / ') },
    effectCol((r) => (r.tiers.length ? r.tiers[r.tiers.length - 1].e.join(' · ') : '')),
  ],
  detail: async (r, ctx) => {
    const pieces = r.fil ? (await filigreeRows()).filter((x) => (x.t || []).includes(r.n)) : (await allItems(ctx.meta)).filter((x) => (x.t || []).includes(r.n));
    const augs = r.fil ? [] : (await augmentRows()).filter((x) => (x.t || []).includes(r.n));
    const kind = r.fil ? 'filigrees' : 'items';
    const group = (title, of, k) => section(title, of.length ? h('ul', { class: 'plain' }, of.map((x) => h('li', null, toThing(k, x.n), k === 'items' ? h('small', null, t('data.itemsub', { level: x.l || 0 }) + ' · ' + slotName((x.s || [''])[0])) : null))) : null);
    return {
      title: r.n, sub: r.fil ? t('data.sk.filigree') : t('data.sk.gear'), actions: [],
      body: [section(t('data.tiers'), h('ul', { class: 'tiers' }, r.tiers.map((tier) => h('li', null, h('b', null, t('data.pieces', { n: tier.c })), lines(tier.e, tier.u)))), legend()),
        group(t('data.setpieces', { n: pieces.length }), pieces, kind), group(t('data.setaugs'), augs, 'augments')],
    };
  },
};

// ---------------------------------------------------------------- stored gear sets

let storedRows = null;
export function gearRows(ctx) {
  if (!storedRows) {
    storedRows = Promise.all(ctx.gearsets.styles.map(async (s) => {
      const d = await load(s.file);
      return d.rows.map((r) => Object.assign(r, { n: r.id, styleName: s.label, styleKey: s.key,
        _s: fold([s.label, r.aim, r.role, r.id, ...Object.values((r.gear || {}).slots || {}).map((x) => x.item)].join(' ')) }));
    })).then((all) => nameSets(all.flat()));
    storedRows.catch(() => { storedRows = null; });
  }
  return storedRows;
}
const baseTitle = (r) => `${r.styleName}, ${r.levels[0] === r.levels[1] ? t('data.lv1', { n: r.levels[0] }) : t('data.lvs', { a: r.levels[0], b: r.levels[1] })}`;
const roleName = (role) => t('data.role.' + role);
export const setTitle = (r) => r.title || baseTitle(r);

// Sets of one style and level range are told apart by what differs between them: aim, role, then a number.
export function nameSets(all) {
  const groups = new Map();
  for (const r of all) groups.set(baseTitle(r), [...(groups.get(baseTitle(r)) || []), r]);
  for (const [base, group] of groups) {
    const differs = [(r) => r.aim, (r) => roleName(r.role)].filter((get) => new Set(group.map(get)).size > 1);
    const titles = group.map((r) => (group.length > 1 && differs.length ? `${base} (${differs.map((get) => get(r)).join(', ')})` : base));
    group.forEach((r, i) => {
      const same = titles.filter((x) => x === titles[i]).length;
      r.title = same > 1 ? `${titles[i]} ${titles.slice(0, i + 1).filter((x) => x === titles[i]).length}` : titles[i];
    });
  }
  return all;
}

// The main hand of a stored set: a named item, or the plain weapon the set assumes (not part of what is put on a build).
export function mainHand(r) {
  const named = ((r.gear.slots || {}).Weapon1 || {}).item;
  if (named) return { name: named, plain: false };
  const stored = (r.slots || []).find((x) => x.slot === 'Weapon1');
  return stored ? { name: stored.item, plain: true } : null;
}

const gearsets = {
  rows: (ctx) => gearRows(ctx),
  sort: 'style',
  filters: (ctx, all) => [
    { key: 'style', label: t('data.f.combat'), options: ctx.gearsets.styles.map((s) => [s.key, s.label]), test: (r, v) => r.styleKey === v },
    { key: 'at', label: t('data.f.atlevel'), type: 'number', test: (r, v) => r.levels[0] <= Number(v) && r.levels[1] >= Number(v) },
    { key: 'kind', label: t('data.f.kind'), options: distinct(all, (r) => r.kind).map((x) => [x, t('data.gk.' + x)]), test: (r, v) => r.kind === v },
    { key: 'role', label: t('data.f.role'), options: distinct(all, (r) => r.role).map((x) => [x, roleName(x)]), test: (r, v) => r.role === v },
  ],
  columns: (ctx, state) => [
    { key: 'style', label: t('data.f.combat'), w: 'wname', val: (r) => r.styleName + String(r.levels[0]).padStart(2, '0'), cell: setTitle, href: (r) => thing('gearsets', r.id, { filters: state.filters, q: state.q }), sub: (r) => `${r.aim} · ${roleName(r.role)}` },
    { key: 'l', label: t('data.c.level'), num: true, w: 's', val: (r) => r.levels[0], cell: (r) => (r.levels[0] === r.levels[1] ? r.levels[0] : `${r.levels[0]}–${r.levels[1]}`) },
    { key: 'aim', label: t('data.c.aim'), w: 'l', cls: 'opt', val: (r) => r.aim, cell: (r) => h('span', { class: 'two', title: r.aim }, r.aim) },
    { key: 'role', label: t('data.f.role'), w: 'm', cls: 'opt2', val: (r) => roleName(r.role) },
    { key: 'w', label: t('data.slot.Weapon1'), w: 'xl', cls: 'opt', val: (r) => { const m = mainHand(r); return !m ? t('data.nonestored') : m.plain ? t('data.plain', { name: m.name }) : m.name; } },
    { key: 'flags', label: t('data.c.remarks'), num: true, w: 's', cls: 'opt2', val: (r) => (r.flags || []).length },
  ],
  detail: async (r, ctx) => {
    // a set may name crafted choices that are not rows of their own: those are written, not linked
    const [items, augs] = await Promise.all([allItems(ctx.meta), augmentRows()]);
    const itemNames = new Set(items.map((x) => x.n)), augNames = new Set(augs.map((x) => x.n));
    const named = (kind, names, name) => (names.has(name) ? toThing(kind, name) : h('span', null, name));
    const fil = (arr, title) => section(title, arr && arr.length ? h('ul', { class: 'plain' }, arr.map((x) => h('li', null, toThing('filigrees', x.name), x.rare ? h('small', null, t('data.c.rare')) : null))) : null);
    const hand = mainHand(r);
    const known = r.sets && r.sets.length ? new Set((await setRows()).map((x) => x.n)) : new Set();
    return {
      title: setTitle(r), sub: [r.aim, r.current ? '' : t('data.outdated')].filter(Boolean).join(' · '), actions: [{ act: 'try', label: t('data.tryset') }],
      body: [section(t('data.kind.items'), h('table', { class: 'small gear' }, h('tbody', null,
        hand && hand.plain ? h('tr', null, h('th', { scope: 'row' }, slotName('Weapon1')), h('td', null, t('data.plain', { name: hand.name }))) : null,
        Object.entries(r.gear.slots).map(([slot, s]) => h('tr', null, h('th', { scope: 'row' }, slotName(slot)),
        h('td', null, named('items', itemNames, s.item), (s.augments || []).filter(Boolean).length ? h('small', null, joined(s.augments.filter(Boolean).map((a) => named('augments', augNames, a.name)))) : null)))))),
        section(t('data.setbonuses'), r.sets && r.sets.length ? h('ul', { class: 'tiers' }, r.sets.map((x) => h('li', null, h('b', null, named('sets', known, x.name), ', ', t('data.pieces', { n: x.pieces })),
          h('ul', { class: 'plain' }, x.bonuses.map((b) => h('li', null, b)))))) : null),
        fil(r.gear.weapon_filigrees, t('data.fil.weapon')), fil(r.gear.artifact_filigrees, t('data.fil.artifact')),
        section(t('data.c.remarks'), r.flags && r.flags.length ? h('ul', { class: 'plain' }, r.flags.map((x) => h('li', null, x))) : null)],
    };
  },
};

export const kinds = { augments, filigrees, sets, gearsets };
