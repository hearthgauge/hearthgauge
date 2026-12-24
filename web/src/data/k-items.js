// Items: the table, its filters, an item read line by line, and the comparison of up to four of them.
import { h, t, num, dash, to, toThing, section, lines, lamps, lamp, socketName, facts, joined, legend, toFilter } from './ui.js';
import { distinct } from './find.js';
import { load, rows } from './load.js';
import { thing } from './url.js';

const own = (o, key) => (Object.hasOwn(o, key) ? o[key] : undefined);

export const itemText = (r) => [...(r.e || []), ...(r.t || []), (r.o || {}).q, (r.o || {}).p, (r.w || {}).t, (r.a || {}).t].filter(Boolean);
const SLOTS = ['Weapon1', 'Weapon2', 'Armor', 'Helmet', 'Goggles', 'Necklace', 'Cloak', 'Bracers', 'Gloves', 'Belt', 'Boots', 'Ring', 'Trinket', 'Quiver'];
export const slotName = (s) => (s === 'Weapon1' || s === 'Weapon2' ? t('data.slot.' + s) : s.replace(/\d$/, ''));

// The files a filter needs: one weapon type is one group, a slot its groups, nothing all of them.
export function filesFor(meta, { slot, type }) {
  let groups = Object.keys(meta.groups);
  if (slot) groups = slot === 'Ring' ? meta.slots.Ring1 : own(meta.slots, slot) || groups;
  if (type && own(meta.types, type) && groups.includes(meta.types[type])) groups = [meta.types[type]];
  return groups.flatMap((g) => meta.groups[g].files.map((f) => f.file));
}
export async function allItems(meta, values = {}) {
  return (await Promise.all(filesFor(meta, values).map((f) => rows(f, itemText)))).flat();
}

const socketsOf = (r) => (r.k || []).map(socketName);
// The extra augment kinds a slot takes, by their short names: "Reaper Necklace" is Reaper, "Deck Curse" is Curse.
export function extraSockets(added) {
  const kinds_ = [...new Set(added.map((x) => (x.startsWith('Reaper ') ? 'Reaper' : x === 'Deck Curse' ? 'Curse' : x)))];
  return kinds_.length < 2 ? kinds_.join('') : t('data.and', { a: kinds_.slice(0, -1).join(', '), b: kinds_[kinds_.length - 1] });
}
const where = (r) => (r.o ? r.o.p || r.o.q || (r.o.d ? r.o.d.split(';')[0] : '') : '');

const dice = (w) => (w && w.d ? (w.x ? w.x + '[' + w.d + ']' : w.d) : '');
const average = (w) => { const m = /^(\d+)d(\d+)(?:\+(\d+))?/.exec((w && w.d) || ''); return m ? (w.x || 1) * (m[1] * (Number(m[2]) + 1) / 2 + Number(m[3] || 0)) : null; };
const threat = (w) => { const m = /^(\d+)(?:-20)? x(\d+)/.exec((w && w.c) || ''); return m ? (21 - Number(m[1])) * Number(m[2]) : null; };

export function filters(meta, all, values) {
  const stats = Object.entries(meta.stats).sort((a, b) => a[1].localeCompare(b[1]));
  const types = Object.keys(meta.types).filter((x) => !values.slot || (own(meta.slots, values.slot === 'Ring' ? 'Ring1' : values.slot) || []).includes(meta.types[x])).sort();
  const weaponSlot = !values.slot || values.slot === 'Weapon1' || values.slot === 'Weapon2';
  return [
    { key: 'slot', label: t('data.f.slot'), options: SLOTS.map((s) => [s, slotName(s)]), test: (r, v) => (r.s || []).includes(v) },
    weaponSlot ? { key: 'type', label: t('data.f.type'), options: types.map((x) => [x, x]), test: (r, v) => (r.w && r.w.t === v) || (r.a && r.a.t === v) } : null,
    { key: 'min', label: t('data.f.min'), type: 'number', test: (r, v) => (r.l || 0) >= Number(v) },
    { key: 'max', label: t('data.f.max'), type: 'number', test: (r, v) => (r.l || 0) <= Number(v) },
    { key: 'stat', label: t('data.f.stat'), options: stats, test: (r, v) => !!(r.f && r.f[v]) },
    { key: 'set', label: t('data.f.set'), type: 'list', options: distinct(all, (r) => r.t).map((x) => [x, x]), test: (r, v) => (r.t || []).some((x) => x === v) },
    { key: 'pack', label: t('data.f.pack'), options: distinct(all, (r) => (r.o || {}).p).map((x) => [x, x]), test: (r, v) => (r.o || {}).p === v },
    { key: 'raid', label: t('data.f.raid'), options: [['only', t('data.raid.only')], ['no', t('data.raid.no')]], test: (r, v) => (v === 'only') === !!(r.o || {}).r },
    { key: 'socket', label: t('data.f.socket'), options: distinct(all, socketsOf).map((x) => [x, x]), test: (r, v) => socketsOf(r).includes(v) },
  ].filter(Boolean);
}

export function columns(meta, state) {
  const v = state.filters;
  const weapons = v.slot === 'Weapon1' || (v.type && /Shields|Orbs|^((?!Armor).)*$/.test(own(meta.types, v.type) || ''));
  const out = [
    { key: 'n', label: t('data.c.name'), w: 'name', val: (r) => r.n, href: (r) => thing('items', r.n, { filters: state.filters, q: state.q, sort: state.sort, cols: state.cols, cmp: state.cmp }),
      sub: (r) => [(r.w || r.a || {}).t || slotName((r.s || [''])[0]), where(r)].filter(Boolean).join(' · ') },
    { key: 'l', label: t('data.c.level'), num: true, w: 'xs', val: (r) => r.l || 0 },
  ];
  const stats = [...new Set([v.stat, ...state.cols].filter((x) => x && Object.hasOwn(meta.stats, x)))];
  for (const s of stats) out.push({ key: 's:' + s, label: meta.stats[s], num: true, w: 'stat', cls: 'stat', val: (r) => (r.f && r.f[s]) || null, cell: (r) => dash(r.f && r.f[s]) });
  if (weapons) {
    out.push({ key: 'dice', label: t('data.c.dice'), w: 's', cls: 'opt', val: (r) => average(r.w), cell: (r) => dice(r.w) },
      { key: 'crit', label: t('data.c.crit'), w: 's', cls: 'opt', val: (r) => threat(r.w), cell: (r) => (r.w || {}).c || '' });
  } else if (v.slot === 'Armor' || v.slot === 'Weapon2') {
    out.push({ key: 'ac', label: t('data.c.ac'), num: true, w: 's', cls: 'opt', val: (r) => (r.a ? r.a.ac ?? r.a.sh ?? null : null) },
      { key: 'dex', label: t('data.c.dex'), num: true, w: 's', cls: 'opt', val: (r) => (r.a ? r.a.dex ?? null : null) });
  }
  if (!v.slot) out.push({ key: 'slot', label: t('data.c.slot'), w: 's', cls: 'opt', val: (r) => slotName((r.s || [''])[0]) });
  if (!v.type && (!v.slot || ['Weapon1', 'Weapon2', 'Armor'].includes(v.slot))) out.push({ key: 'type', label: t('data.c.type'), w: 'm', cls: 'opt2', val: (r) => (r.w || r.a || {}).t || '' });
  out.push({ key: 'k', label: t('data.c.sockets'), w: 'm', cls: 'opt', val: (r) => (r.k || []).length, cell: (r) => lamps(r.k) },
    { key: 'set', label: t('data.c.set'), w: 'l', cls: 'opt2', val: (r) => (r.t || []).join(', ') },
    { key: 'where', label: t('data.c.where'), w: 'l', cls: 'opt', val: where, cell: (r) => [(r.o || {}).r ? h('em', { class: 'tag first' }, t('data.raid')) : null, where(r)] });
  return out;
}

export function statList(meta, f) {
  return Object.entries(f || {}).map(([k, v]) => [meta.stats[k] || k, v]).sort((a, b) => a[0].localeCompare(b[0]));
}

export async function detail(r, ctx) {
  const meta = ctx.meta;
  const [sets, choices] = await Promise.all([r.t ? rows('sets.json') : [], r.x ? load('choices.json').then((d) => d.rows) : []]);
  const w = r.w, a = r.a, o = r.o || {};
  const added = [].concat(r.s || []).flatMap((s) => meta.added_sockets[s === 'Ring' ? 'Ring1' : s] || []).filter((x, i, all) => all.indexOf(x) === i);
  const own = (r.k || []).map((k, i) => {
    const offered = (r.x && r.x[i] || []).map((n) => choices[n]).filter(Boolean);
    const named = typeof k === 'string' ? [] : k.c;
    return h('li', { class: 'sock' }, lamp(k), h('span', null, socketName(k), ' ', offered.length || named.length
      ? h('details', null, h('summary', null, t('data.offers', { n: offered.length || named.length })), h('ul', { class: 'choices' }, offered.length
        ? offered.map((c) => h('li', null, h('b', null, c.n), lines(c.e, c.u)))
        : named.map((n) => h('li', null, toThing('augments', n)))))
      : to(thing('augments', '', { filters: { socket: socketName(k) } }), t('data.fits'))));
  });
  return {
    title: r.n,
    sub: [r.l ? t('data.itemsub', { level: r.l }) : '', (w || a || {}).t || (r.s || []).map(slotName).join(', '), r.m ? t('data.minor') : '', r.v ? t('data.sentient') : ''].filter(Boolean).join(' · '),
    actions: [{ act: 'try', label: t('data.try') }, { act: 'compare', label: ctx.compared(r.n) ? t('data.uncompare') : t('data.compare'), pressed: ctx.compared(r.n) }],
    body: [
      section(t('data.lines'), lines(r.e, r.u), legend()),
      w ? facts([[t('data.c.dice'), dice(w)], [t('data.c.crit'), w.c], [t('data.hands'), w.h], [t('data.material'), r.mt]]) : null,
      a ? facts([[t('data.c.ac'), a.ac ?? ''], [t('data.shieldac'), a.sh ?? ''], [t('data.c.dex'), a.dex ?? ''], [t('data.material'), r.mt]]) : null,
      section(t('data.c.sockets'), own.length ? h('ul', { class: 'socks' }, own) : h('p', null, t('data.nosocket')),
        added.length ? h('p', { class: 'hint' }, t('data.added', { list: extraSockets(added) })) : null),
      (r.t || []).map((name) => {
        const s = sets.find((x) => x.n === name);
        return section(t('data.setof', { name }), s ? h('ul', { class: 'tiers' }, s.tiers.map((tier) => h('li', null, h('b', null, t('data.pieces', { n: tier.c })), lines(tier.e, tier.u)))) : null, toThing('sets', name, t('data.seeset')));
      }),
      section(t('data.where'), facts([
        [t('data.quest'), o.q], [t('data.f.pack'), o.p ? toFilter('items', { pack: o.p }, o.p) : ''],
        [t('data.f.raid'), o.r ? t('data.raid.yes') : ''], [t('data.rare'), o.c ? t('data.rare.yes') : ''], [t('data.drops'), o.d]]) || h('p', null, t('data.unknownsource'))),
      section(t('data.filtered'), facts(statList(meta, r.f))),
    ],
  };
}

// The comparison of up to four items: the same questions in the same order, a column each.
export function compareRows(meta, items) {
  const out = [
    [t('data.c.level'), items.map((r) => r.l || 0)], [t('data.c.slot'), items.map((r) => (r.s || []).map(slotName).join(', '))],
    [t('data.c.type'), items.map((r) => (r.w || r.a || {}).t || '')], [t('data.c.dice'), items.map((r) => dice(r.w))], [t('data.c.crit'), items.map((r) => (r.w || {}).c || '')],
    [t('data.c.ac'), items.map((r) => (r.a ? r.a.ac ?? r.a.sh ?? '' : ''))],
    [t('data.c.sockets'), items.map((r) => socketsOf(r).join(', '))], [t('data.c.set'), items.map((r) => (r.t || []).join(', '))], [t('data.c.where'), items.map(where)],
  ];
  const keys = [...new Set(items.flatMap((r) => Object.keys(r.f || {})))].sort((x, y) => (meta.stats[x] || x).localeCompare(meta.stats[y] || y));
  for (const k of keys) out.push([meta.stats[k] || k, items.map((r) => (r.f && r.f[k]) || ''), true]);
  return out.filter((row) => row[1].some((v) => v !== ''));
}

// The order of the list before a column is chosen: the highest levels first. An upgraded copy of an older item, named
// "... (level 36)", comes after all the others: there are forty of them at the top level and none is the item itself.
const COPY = /\(level \d+\)$/i;
export function endgameFirst(rows) {
  return rows.map((r) => [COPY.test(r.n) ? 1 : 0, r]).sort((a, b) => a[0] - b[0] || (b[1].l || 0) - (a[1].l || 0) || (a[1].n < b[1].n ? -1 : a[1].n > b[1].n ? 1 : 0)).map((x) => x[1]);
}

export const kinds = {
  items: {
    order: endgameFirst, orderNote: 'data.order.items',
    rows: (ctx, state) => allItems(ctx.meta, state.filters),
    filters: (ctx, all, state) => filters(ctx.meta, all, state.filters),
    columns: (ctx, state) => columns(ctx.meta, state),
    sort: '-l', detail, addColumn: (ctx) => Object.entries(ctx.meta.stats).sort((a, b) => a[1].localeCompare(b[1])),
  },
};
