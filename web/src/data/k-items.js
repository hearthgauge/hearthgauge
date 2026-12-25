// Items: the table, its filters, an item read line by line, and the comparison of up to four of them.
import { h, t, num, dash, to, toThing, section, lines, lamps, lamp, socketName, facts, joined, legend, toFilter } from './ui.js';
import { distinct } from './find.js';
import { load, rows } from './load.js';
import { thing } from './url.js';
import { countFacets, multi, paintCounts, split } from './facets.js';
import * as mine from './mine.js';

const own = (o, key) => (Object.hasOwn(o, key) ? o[key] : undefined);

export const itemText = (r) => [...(r.e || []), ...(r.t || []), (r.o || {}).q, (r.o || {}).p, (r.w || {}).t, (r.a || {}).t].filter(Boolean);
const SLOTS = ['Weapon1', 'Weapon2', 'Armor', 'Helmet', 'Goggles', 'Necklace', 'Cloak', 'Bracers', 'Gloves', 'Belt', 'Boots', 'Ring', 'Trinket', 'Quiver'];
export const slotName = (s) => (s === 'Weapon1' || s === 'Weapon2' ? t('data.slot.' + s) : s.replace(/\d$/, ''));

// The files a filter needs: one weapon type is one group, a slot its groups, nothing all of them.
export function filesFor(meta, { slot, type }) {
  const every = Object.keys(meta.groups);
  const slots = split(slot);
  let groups = slots.length ? [...new Set(slots.flatMap((s) => own(meta.slots, s === 'Ring' ? 'Ring1' : s) || every))] : every;
  const wanted = split(type).map((x) => own(meta.types, x)).filter((g) => g && groups.includes(g));
  if (wanted.length) groups = [...new Set(wanted)];
  return groups.flatMap((g) => meta.groups[g].files.map((f) => f.file));
}
// The data spells one weapon type two ways: the page reads them as one.
const RUNE_ARM = 'RuneArm';
const oneSpelling = (r) => { for (const part of [r.w, r.a]) if (part && part.t === RUNE_ARM) part.t = 'Rune Arm'; return r; };
export async function allItems(meta, values = {}) {
  return (await Promise.all(filesFor(meta, values).map((f) => rows(f, (r) => itemText(oneSpelling(r)))))).flat();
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

// ---------------------------------------------------------------- bonuses with their type

// A bonus asked for is "stat~type~least"; type and least may be empty. The address may hold anything: four at most.
export const MAX_BONUSES = 4;
export function bonusesOf(meta, value) {
  return split(value).map((x) => { const [stat, type = '', least = ''] = x.split('~'); return { spec: x, stat, type, least: Number(least) || 0 }; })
    .filter((b) => Object.hasOwn(meta.stats, b.stat)).slice(0, MAX_BONUSES);
}
let typed = null;              // {types: [name], of: Map(item -> Map("stat~type" -> amount))}, read when a type is asked for
export async function loadTyped() {
  if (!typed) {
    const d = await load('bonuses.json');
    const of = new Map();
    for (const [name, ...v] of d.items) {
      const m = new Map();
      for (let i = 0; i < v.length; i += 3) m.set(d.stats[v[i]] + '~' + d.types[v[i + 1]], v[i + 2]);
      of.set(name, m);
    }
    typed = { types: d.types.filter(Boolean), of };
  }
  return typed;
}
export const amount = (r, b) => (b.type ? typed && typed.of.get(r.n)?.get(b.stat + '~' + b.type) : (r.f || {})[b.stat]);
const meets = (r, b) => { const v = amount(r, b); return v !== undefined && v >= b.least; };
export const bonusName = (meta, b) => (b.type ? b.type + ' ' : '') + meta.stats[b.stat];
const colKey = (b) => (b.type ? 'b:' + b.stat + '~' + b.type : 's:' + b.stat);
const chosenBonuses = (meta, v) => [...bonusesOf(meta, v.bonus), ...(v.stat && Object.hasOwn(meta.stats, v.stat) ? [{ stat: v.stat, type: '', least: 0 }] : [])];

// ---------------------------------------------------------------- the filters

const socketChoices = (all) => distinct(all, socketsOf).map((x) => [x, x]);
const anyOf = (get) => ({ type: 'multi', get, prep: (v) => new Set(split(v)), test: (r, set) => [].concat(get(r) ?? []).some((x) => set.has(x)),
  chips: (v, f) => split(v).map((x) => [split(v).filter((y) => y !== x).join('|'), f.label + ': ' + ((f.options.find((o) => o[0] === x) || [x, x])[1])]) });
const source = (r) => r.o || {};

export function filters(meta, all) {
  const stats = Object.entries(meta.stats).sort((a, b) => a[1].localeCompare(b[1]));
  const bonus = {
    key: 'bonus', type: 'bonus', label: t('data.f.bonus'), stats, get: (r) => Object.keys(r.f || {}), facet: 'stat',
    // in "all of them", a further bonus narrows what is found; in "any of them", it adds to it
    narrows: (values) => values.mode !== 'any',
    prep: (v, values) => ({ list: bonusesOf(meta, v), some: values.mode === 'any' }),
    test: (r, { list, some }) => !list.length || (some ? list.some((b) => meets(r, b)) : list.every((b) => meets(r, b))),
    chips: (v) => { const list = bonusesOf(meta, v); return list.map((b) => [list.filter((x) => x !== b).map((x) => x.spec).join('|'), bonusName(meta, b) + (b.least ? ' ' + t('data.atleast', { n: b.least }) : '')]); },
  };
  bonus.render = () => bonusPicker(meta, stats);
  const rare = (r) => (source(r).c ? 'only' : 'no');
  const raid = (r) => (source(r).r ? 'only' : 'no');
  const out = [
    { key: 'slot', label: t('data.f.slot'), options: SLOTS.map((s) => [s, slotName(s)]), ...anyOf((r) => r.s) },
    { key: 'type', label: t('data.f.type'), options: Object.keys(meta.types).filter((x) => x !== RUNE_ARM).sort().map((x) => [x, x]), ...anyOf((r) => (r.w || r.a || {}).t) },
    { key: 'min', label: t('data.f.min'), type: 'number', test: (r, v) => (r.l || 0) >= Number(v) },
    { key: 'max', label: t('data.f.max'), type: 'number', test: (r, v) => (r.l || 0) <= Number(v) },
    bonus,
    { key: 'mode', label: t('data.f.mode'), type: 'hidden', options: [['any', t('data.mode.any')]], test: () => true, chips: () => [] },
    { key: 'stat', label: t('data.f.stat'), type: 'hidden', options: stats, test: (r, v) => !!(r.f && r.f[v]) },
    { key: 'set', label: t('data.f.set'), type: 'list', options: distinct(all, (r) => r.t).map((x) => [x, x]), get: (r) => r.t || [], test: (r, v) => (r.t || []).some((x) => x === v) },
    { key: 'pack', label: t('data.f.pack'), options: distinct(all, (r) => source(r).p).map((x) => [x, x]), ...anyOf((r) => source(r).p) },
    { key: 'raid', label: t('data.f.raid'), options: [['only', t('data.raid.only')], ['no', t('data.raid.no')]], get: raid, test: (r, v) => raid(r) === v },
    { key: 'rare', label: t('data.rare'), options: [['only', t('data.rare.only')], ['no', t('data.rare.no')]], get: rare, test: (r, v) => rare(r) === v },
    { key: 'socket', label: t('data.f.socket'), options: socketChoices(all), get: socketsOf, test: (r, v) => socketsOf(r).includes(v) },
    mine.ownFilter(),
  ];
  for (const f of out) if (f.type === 'multi') f.render = (value) => multi(f, value);
  return out;
}

function bonusPicker(meta, stats) {
  return h('fieldset', { class: 'f-bonus' }, h('legend', null, t('data.f.bonus')),
    h('label', { class: 'f' }, h('span', { class: 'vh' }, t('data.f.stat')), h('select', { 'data-pick': 'stat', 'data-k': 'p-stat' }, h('option', { value: '' }, t('data.pick')), stats.map(([v, label]) => h('option', { value: v }, label)))),
    h('label', { class: 'f' }, h('span', { class: 'vh' }, t('data.f.btype')), h('select', { 'data-pick': 'type', 'data-facet': 'btype', 'data-k': 'p-type' }, h('option', { value: '' }, t('data.anytype')))),
    h('label', { class: 'f f-number' }, h('span', { class: 'vh' }, t('data.f.least')), h('input', { type: 'number', min: '0', inputmode: 'numeric', placeholder: t('data.f.least'), 'data-pick': 'min', 'data-k': 'p-min' })),
    h('button', { type: 'button', class: 'key', 'data-act': 'addbonus', 'data-k': 'p-add' }, t('data.addbonus')),
    h('label', { class: 'f', 'data-mode-pick': '', hidden: true }, h('span', { class: 'vh' }, t('data.f.mode')), h('select', { 'data-filter': 'mode', 'data-k': 'p-mode' },
      h('option', { value: '' }, t('data.mode.all')), h('option', { value: 'any' }, t('data.mode.any')))),
    h('label', { class: 'f', 'data-sort-pick': '', hidden: true }, h('span', null, t('data.sortlist')), h('select', { 'data-sortpick': '', 'data-k': 'p-sort' })));
}

// The address with one more bonus, from what the picker holds; null when it holds no stat or four are asked for.
export function addBonus(ctx, box, values) {
  const pick = (name) => box.querySelector(`[data-pick="${name}"]`)?.value || '';
  const stat = pick('stat'), list = bonusesOf(ctx.meta, values.bonus);
  if (!stat) return null;
  const least = Number(pick('min'));
  const spec = [stat, pick('type'), least > 0 ? least : ''].join('~');
  const rest = list.filter((b) => !(b.stat === stat && b.type === pick('type'))).map((b) => b.spec);
  return rest.length >= MAX_BONUSES ? null : { ...values, bonus: [...rest, spec].join('|') };
}

// Slots chosen: the types no chosen slot takes are dropped from the search.
const typeFits = (meta, slots, type) => !slots.length || slots.some((s) => (own(meta.slots, s === 'Ring' ? 'Ring1' : s) || []).includes(meta.types[type]));
export function prune(ctx, values) {
  if (!values.type) return values;
  const slots = split(values.slot);
  const type = split(values.type).filter((x) => !Object.hasOwn(ctx.meta.types, x) || typeFits(ctx.meta, slots, x)).join('|');
  const out = { ...values, type };
  if (!type) delete out.type;
  return out;
}

async function after(ctx, box, { rows: all, filters: list, values, q, sort }) {
  const meta = ctx.meta;
  const picked = box.querySelector('[data-pick="stat"]');
  if (picked && picked.value) await loadTyped();
  const counts = countFacets(all, list, values, q);
  const stat = picked ? picked.value : '';
  const types = box.querySelector('[data-pick="type"]');
  if (types) {
    if (types.dataset.of !== stat) {
      const of = new Set();
      if (stat) for (const r of all) for (const key of typed.of.get(r.n)?.keys() || []) if (key.startsWith(stat + '~') && !key.endsWith('~')) of.add(key.slice(stat.length + 1));
      types.replaceChildren(types.options[0], ...[...of].sort().map((x) => new Option(x, x)));
      types.dataset.of = stat;
    }
    counts.btype = new Map();
    if (stat) {
      // the same rows as the count of the stat: those the other filters keep
      const facet = { key: 'btype', get: (r) => [...(typed.of.get(r.n)?.keys() || [])].filter((k) => k.startsWith(stat + '~')).map((k) => k.slice(stat.length + 1)) };
      const bonus = list.find((f) => f.key === 'bonus');
      const rest = bonus.narrows(values) ? values : { ...values, bonus: '' };
      counts.btype = countFacets(all, [...list, facet], rest, q).btype;
    }
  }
  const slots = split(values.slot);
  paintCounts(box, counts, values, (key, value) => key === 'type' && !typeFits(meta, slots, value));
  const bonuses = chosenBonuses(meta, values);
  const mode = box.querySelector('[data-mode-pick]');
  if (mode) mode.hidden = bonuses.length < 2;
  const order = box.querySelector('[data-sort-pick]');
  if (order) {
    order.hidden = !bonuses.length;
    const select = order.querySelector('select');
    const options = [...bonuses.map((b) => ['-' + colKey(b), bonusName(meta, b)]), ['-l', t('data.c.level')], ['n', t('data.c.name')]];
    select.replaceChildren(...options.map(([v, label]) => new Option(label, v)));
    select.value = sort;
  }
  mine.paintOwn(box, counts.own, values);
}

export function columns(meta, state) {
  const v = state.filters;
  const slots = split(v.slot), types = split(v.type);
  const only = (...allowed) => slots.length > 0 && slots.every((s) => allowed.includes(s));
  const weapons = only('Weapon1') || (types.length > 0 && types.every((x) => Object.hasOwn(meta.types, x) && !/Armor/.test(meta.types[x])));
  const out = [
    { key: 'n', label: t('data.c.name'), w: 'name', val: (r) => r.n, cell: (r) => mine.named(r.n), href: (r) => thing('items', r.n, { filters: state.filters, q: state.q, sort: state.sort, cols: state.cols, cmp: state.cmp }),
      sub: (r) => [(r.w || r.a || {}).t || slotName((r.s || [''])[0]), where(r)].filter(Boolean).join(' · ') },
    { key: 'l', label: t('data.c.level'), num: true, w: 'xs', val: (r) => r.l || 0 },
  ];
  const shown = new Map();
  for (const b of [...chosenBonuses(meta, v), ...state.cols.map((stat) => ({ stat, type: '' })).filter((b) => Object.hasOwn(meta.stats, b.stat))]) shown.set(colKey(b), b);
  for (const [key, b] of shown) {
    const val = (r) => amount(r, b) || null;
    out.push({ key, label: bonusName(meta, b), num: true, w: 'stat', cls: 'stat', val, cell: (r) => dash(val(r)) });
  }
  if (weapons) {
    out.push({ key: 'dice', label: t('data.c.dice'), w: 's', cls: 'opt', val: (r) => average(r.w), cell: (r) => dice(r.w) },
      { key: 'crit', label: t('data.c.crit'), w: 's', cls: 'opt', val: (r) => threat(r.w), cell: (r) => (r.w || {}).c || '' });
  } else if (only('Armor', 'Weapon2')) {
    out.push({ key: 'ac', label: t('data.c.ac'), num: true, w: 's', cls: 'opt', val: (r) => (r.a ? r.a.ac ?? r.a.sh ?? null : null) },
      { key: 'dex', label: t('data.c.dex'), num: true, w: 's', cls: 'opt', val: (r) => (r.a ? r.a.dex ?? null : null) });
  }
  if (slots.length !== 1) out.push({ key: 'slot', label: t('data.c.slot'), w: 's', cls: 'opt', val: (r) => slotName((r.s || [''])[0]) });
  if (types.length !== 1 && (!slots.length || only('Weapon1', 'Weapon2', 'Armor'))) out.push({ key: 'type', label: t('data.c.type'), w: 'm', cls: 'opt2', val: (r) => (r.w || r.a || {}).t || '' });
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
  await mine.loadMine();
  return {
    title: r.n,
    sub: [r.l ? t('data.itemsub', { level: r.l }) : '', (w || a || {}).t || (r.s || []).map(slotName).join(', '), r.m ? t('data.minor') : '', r.v ? t('data.sentient') : ''].filter(Boolean).join(' · '),
    actions: [{ act: 'try', label: t('data.try') }, { act: 'compare', label: ctx.compared(r.n) ? t('data.uncompare') : t('data.compare'), pressed: ctx.compared(r.n) }, mine.wantAction()],
    body: [
      mine.ownedSection(r.n),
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
    // every file: the number next to a slot counts the items of the others
    rows: async (ctx) => (await Promise.all([allItems(ctx.meta), mine.loadMine()]))[0],
    dataKey: () => 'items',
    filters: (ctx, all) => filters(ctx.meta, all),
    prepare: (ctx, values) => (bonusesOf(ctx.meta, values.bonus).some((b) => b.type) ? loadTyped() : null),
    defaultSort: (ctx, values) => { const first = chosenBonuses(ctx.meta, values)[0]; return first ? '-' + colKey(first) : ''; },
    empty: (values) => mine.emptyText(values),
    addBonus, prune, after,
    columns: (ctx, state) => columns(ctx.meta, state),
    sort: '-l', detail, addColumn: (ctx) => Object.entries(ctx.meta.stats).sort((a, b) => a[1].localeCompare(b[1])),
  },
};
