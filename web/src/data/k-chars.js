// Feats, classes, races and spells.
import { h, t, toThing, section, linesCounted, facts, joined, legend, list } from './ui.js';
import { distinct } from './find.js';
import { refRows } from './load.js';
import { thing } from './url.js';

export const featRows = () => refRows('feats', (r) => [...(r.g || []), r.t || '', ...(r.e || [])]);
export const classRows = () => refRows('classes', (r) => [r.base || '', ...(r.trees || [])]);
export const raceRows = () => refRows('races', (r) => r.trees || []);
export const spellRows = () => refRows('spells', (r) => [r.sc || '', ...(r.dt || []), ...Object.keys(r.cls || {}), ...(r.dice || [])]);

const nameCol = (kind, state, sub) => ({ key: 'n', label: t('data.c.name'), w: 'name', val: (r) => r.n, sub,
  href: (r) => thing(kind, r.n, { filters: state.filters, q: state.q, sort: state.sort }) });
const text = (s) => (s ? h('div', { class: 'gametext' }, s.split('\n').filter(Boolean).map((p) => h('p', null, p))) : null);
export const effects = (r) => [
  r.p ? h('p', { class: 'ln' }, h('i', { class: 'mark m-counted', 'aria-hidden': 'true' }), t('data.priced')) : null,
  r.e ? [linesCounted(r.e, r.d), legend()] : null,
];
const req = (r) => (r.length ? h('ul', { class: 'plain' }, r.map((x) => h('li', null, x))) : null);
const treeLinks = (names) => (names && names.length ? h('ul', { class: 'plain' }, names.map((n) => h('li', null, toThing('trees', n)))) : null);

const feats = {
  rows: featRows,
  sort: 'n',
  filters: (ctx, all) => [
    { key: 'group', label: t('data.f.group'), options: distinct(all, (r) => r.g).map((x) => [x, x]), test: (r, v) => (r.g || []).includes(v) },
    { key: 'how', label: t('data.f.how'), options: distinct(all, (r) => r.a).map((x) => [x, x]), test: (r, v) => r.a === v },
    { key: 'cls', label: t('data.f.class'), options: distinct(all, (r) => (r.by || []).map((b) => b[0])).map((x) => [x, x]), test: (r, v) => (r.by || []).some((b) => b[0] === v) },
    { key: 'upto', label: t('data.f.upto'), type: 'number', test: (r, v) => (r.l || 1) <= Number(v) },
  ],
  columns: (ctx, state) => [
    nameCol('feats', state, (r) => r.a),
    { key: 'l', label: t('data.c.level'), num: true, w: 'xs', val: (r) => r.l || null },
    { key: 'how', label: t('data.f.how'), w: 'm', cls: 'opt', val: (r) => r.a },
    { key: 'group', label: t('data.f.group'), w: 'm', cls: 'opt2', val: (r) => list(r.g) },
    { key: 'e', label: t('data.c.effect'), w: 'xl', cls: 'opt', val: (r) => (r.e ? r.e.join(' · ') : (r.t || '').split('\n')[0]) },
  ],
  detail: (r) => ({
    title: r.n, sub: [r.a, r.l ? t('data.fromlv', { n: r.l }) : '', r.x ? t('data.times', { n: r.x }) : ''].filter(Boolean).join(' · '), actions: [],
    body: [section(t('data.gametext'), text(r.t)), section(t('data.brings'), effects(r)), section(t('data.req'), req(r.r || [])),
      section(t('data.givenby'), r.by ? h('ul', { class: 'plain' }, r.by.map(([c, lv]) => h('li', null, toThing(RACES.has(c) ? 'races' : 'classes', c), lv === undefined || lv === null ? null : [' ', t('data.atlevel', { n: lv })]))) : null)],
  }),
};

// The class of a `by` entry is a race when the races list it: the races are few, named once here when they load.
const RACES = new Set();
raceRows().then((rs) => rs.forEach((r) => RACES.add(r.n)), () => {});

const SAVES = ['fort', 'ref', 'will'];
const autoList = (pairs) => (pairs && pairs.length ? h('table', { class: 'small' }, h('tbody', null, groupBy(pairs).map(([lv, names]) => h('tr', null, h('th', { scope: 'row' }, t('data.lv', { n: lv })), h('td', null, joined(names.map((n) => toThing('feats', n)))))))) : null);
const groupBy = (pairs) => { const m = new Map(); for (const [lv, n] of pairs) m.set(lv, [...(m.get(lv) || []), n]); return [...m]; };

// Spell points and spells per day, a row for each class level that has either.
export function spellTable(r) {
  const slots = r.slots || {}, sp = r.sp || [];
  const levels = Array.from({ length: 20 }, (x, i) => i + 1).filter((lv) => slots[lv] || sp[lv]);
  if (!levels.length) return null;
  const wide = Math.max(0, ...Object.values(slots).map((x) => x.length));
  const points = sp.some(Boolean);
  return h('div', { class: 'wide', tabindex: '0', role: 'region', 'aria-label': t(wide ? 'data.slots' : 'data.sp') }, h('table', { class: 'small' },
    h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('data.classlevel')), points ? h('th', { scope: 'col', class: 'n' }, t('data.c.cost')) : null,
      Array.from({ length: wide }, (x, i) => h('th', { scope: 'col', class: 'n' }, i + 1)))),
    h('tbody', null, levels.map((lv) => h('tr', null, h('th', { scope: 'row' }, lv), points ? h('td', { class: 'n' }, sp[lv] || 0) : null,
      Array.from({ length: wide }, (x, i) => h('td', { class: 'n' }, (slots[lv] || [])[i] ?? '')))))));
}

const classes = {
  rows: classRows,
  sort: 'n',
  filters: (ctx, all) => [
    { key: 'cast', label: t('data.f.cast'), options: distinct(all, (r) => r.cast).map((x) => [x, x]), test: (r, v) => r.cast === v },
    { key: 'kind', label: t('data.f.kind'), options: [['base', t('data.base')], ['variant', t('data.variant')]], test: (r, v) => (v === 'variant') === !!r.base },
  ],
  columns: (ctx, state) => [
    nameCol('classes', state, (r) => (r.base ? t('data.variantof', { name: r.base }) : t('data.base'))),
    { key: 'hd', label: t('data.c.hd'), num: true, w: 'xs', val: (r) => r.hd },
    { key: 'bab', label: t('data.c.bab'), num: true, w: 's', cls: 'opt', val: (r) => (r.bab ? r.bab[r.bab.length - 1] : null) },
    ...SAVES.map((s) => ({ key: s, label: t('data.save.' + s), w: 's', cls: 'opt2', val: (r) => r[s] })),
    { key: 'sk', label: t('data.c.sk'), num: true, w: 's', cls: 'opt', val: (r) => r.sk },
    { key: 'cast', label: t('data.f.cast'), w: 'm', cls: 'opt', val: (r) => r.cast || '' },
  ],
  detail: (r) => {
    const levels = r.slots ? Object.keys(r.slots) : [];
    return {
      title: r.n, sub: r.base ? t('data.variantof', { name: r.base }) : t('data.base'), actions: [],
      body: [
        facts([[t('data.c.hd'), r.hd], [t('data.bab20'), r.bab ? '+' + Math.floor(r.bab[r.bab.length - 1]) : ''], [t('data.c.sk'), r.sk], [t('data.f.cast'), r.cast], ...SAVES.map((s) => [t('data.save.' + s), r[s]]), [t('data.align'), list(r.al)], [t('data.skills'), list(r.cs)]]),
        section(t('data.kind.trees'), treeLinks(r.trees)),
        section(t('data.auto'), autoList(r.auto)),
        section(t('data.picks'), r.pick ? h('table', { class: 'small' }, h('tbody', null, groupBy(r.pick).map(([lv, names]) => h('tr', null, h('th', { scope: 'row' }, t('data.lv', { n: lv })), h('td', null, list(names)))))) : null),
        section(t(levels.length ? 'data.slots' : 'data.sp'), spellTable(r)),
      ],
    };
  },
};

const mods = (ab) => Object.entries(ab || {}).map(([k, v]) => `${k} ${v > 0 ? '+' : ''}${v}`).join(', ');
const races = {
  rows: raceRows,
  sort: 'n',
  filters: () => [],
  columns: (ctx, state) => [
    nameCol('races', state, (r) => mods(r.ab)),
    { key: 'ab', label: t('data.c.mods'), w: 'xl', cls: 'opt', val: (r) => mods(r.ab) },
    { key: 'bp', label: t('data.c.bp'), w: 'm', cls: 'opt', val: (r) => (r.bp ? r.bp[0] : null), cell: (r) => (r.bp || []).join(' / ') },
    { key: 'trees', label: t('data.kind.trees'), w: 'xl', cls: 'opt2', val: (r) => list(r.trees) },
  ],
  detail: (r) => ({
    title: r.n, sub: mods(r.ab), actions: [],
    body: [facts([[t('data.c.mods'), mods(r.ab)], [t('data.c.bp'), (r.bp || []).join(' / ')]]), section(t('data.brings'), r.e ? effects(r) : null),
      section(t('data.kind.trees'), treeLinks(r.trees)), section(t('data.auto'), r.auto ? h('ul', { class: 'plain' }, r.auto.map((n) => h('li', null, toThing('feats', n)))) : null),
      section(t('data.picks'), r.pick ? h('ul', { class: 'plain' }, r.pick.map(([lv, k]) => h('li', null, t('data.lv', { n: lv }) + ': ' + k))) : null)],
  }),
};

const lowest = (r, cls) => (cls ? (r.cls || {})[cls] : r.cls ? Math.min(...Object.values(r.cls)) : null) ?? null;
const spells = {
  rows: spellRows,
  sort: 'n',
  defaults: { of: 'class' },
  filters: (ctx, all, state) => [
    { key: 'of', label: t('data.f.of'), noAny: true, options: [['class', t('data.of.class')], ['other', t('data.of.other')], ['all', t('data.of.all')]], test: (r, v) => v === 'all' || (v === 'class') === !!r.cls },
    { key: 'cls', label: t('data.f.class'), options: distinct(all, (r) => Object.keys(r.cls || {})).map((x) => [x, x]), test: (r, v) => !!(r.cls && r.cls[v]) },
    { key: 'school', label: t('data.f.school'), options: distinct(all, (r) => r.sc).map((x) => [x, x]), test: (r, v) => r.sc === v },
    { key: 'elem', label: t('data.f.element'), options: distinct(all, (r) => r.dt).map((x) => [x, x]), test: (r, v) => (r.dt || []).includes(v) },
    { key: 'sl', label: t('data.f.spelllevel'), options: [1, 2, 3, 4, 5, 6, 7, 8, 9].map((x) => [String(x), String(x)]), test: (r, v) => lowest(r, state.filters.cls) === Number(v) },
  ],
  columns: (ctx, state) => [
    nameCol('spells', state, (r) => [r.sc, list(r.dt)].filter(Boolean).join(' · ')),
    { key: 'sl', label: t('data.f.spelllevel'), num: true, w: 's', val: (r) => lowest(r, state.filters.cls) },
    { key: 'sc', label: t('data.f.school'), w: 'm', cls: 'opt', val: (r) => r.sc || '' },
    { key: 'dt', label: t('data.f.element'), w: 'm', cls: 'opt', val: (r) => list(r.dt) },
    { key: 'cost', label: t('data.c.cost'), num: true, w: 's', cls: 'opt2', val: (r) => (r.cost ? (state.filters.cls ? r.cost[state.filters.cls] ?? null : Math.min(...Object.values(r.cost))) : null) },
    { key: 'cd', label: t('data.c.cooldown'), num: true, w: 's', cls: 'opt2', val: (r) => r.cd ?? null },
    { key: 'mcl', label: t('data.c.mcl'), num: true, w: 's', cls: 'opt', val: (r) => r.mcl ?? null },
    { key: 'dice', label: t('data.c.dice'), w: 'xl', cls: 'opt2', val: (r) => (r.dice || []).join(' · ') },
  ],
  detail: (r) => ({
    title: r.n, sub: [r.sc, list(r.dt)].filter(Boolean).join(' · '), actions: [],
    body: [facts([[t('data.c.cooldown'), r.cd !== undefined ? t('data.seconds', { n: r.cd }) : ''], [t('data.c.mcl'), r.mcl], [t('data.save'), r.save], [t('data.dice'), r.dice ? r.dice.join('; ') : ''], [t('data.meta'), list(r.m)]]),
      section(t('data.byclass'), r.cls ? h('table', { class: 'small' }, h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('data.f.class')), h('th', { scope: 'col', class: 'n' }, t('data.f.spelllevel')), h('th', { scope: 'col', class: 'n' }, t('data.c.cost')))),
        h('tbody', null, Object.entries(r.cls).map(([c, lv]) => h('tr', null, h('th', { scope: 'row' }, toThing('classes', c)), h('td', { class: 'n' }, lv), h('td', { class: 'n' }, r.cost && r.cost[c] !== undefined ? r.cost[c] : t('data.unknown')))))) : null),
      section(t('data.use'), h('p', null, r.use))],
  }),
};

export const kinds = { feats, classes, races, spells };
