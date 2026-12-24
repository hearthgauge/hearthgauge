// Monsters by level and skull, what each skull of Reaper changes, the updates of the game.
import { h, t, num, dash, sectionAt, facts, to } from './ui.js';
import { load } from './load.js';
import { fold } from './find.js';
import { thing } from './url.js';
import { dayText } from '../dates.js';

let monsters = null;
export function monsterRows() {
  if (!monsters) {
    monsters = load('ref-monsters.json').then((d) => {
      const rows = d.rows.map((a) => {
        const r = {};
        d.cols.forEach((c, i) => { r[c] = a[i]; });
        r.n = `${r.level} ${r.difficulty}`;
        r._s = fold(`level ${r.level} ${r.difficulty}`);
        return r;
      });
      return Object.assign(rows, { info: d });
    });
    monsters.catch(() => { monsters = null; });
  }
  return monsters;
}
export const difficulty = (d) => (/^R\d+$/.test(d) ? d : d[0].toUpperCase() + d.slice(1));
const ORDER = ['casual', 'normal', 'hard', 'elite', 'R1', 'R2', 'R3', 'R4', 'R5', 'R6', 'R7', 'R8', 'R9', 'R10'];
const COLS = ['hp', 'boss_hp', 'ac', 'attack_bonus', 'dmg_per_hit', 'dc', 'save_fort', 'save_ref', 'save_will'];
const round = (v) => (v === null || v === undefined ? null : Math.abs(v) >= 100 ? Math.round(v) : v);
// The table has whole numbers only: a decimal would read as more exact than these estimates are.
export const whole = (v) => (v === null || v === undefined ? null : Math.round(v));

const monstersKind = {
  rows: monsterRows,
  sort: 'l',
  note: () => t('data.m.note'),
  defaults: { skull: 'elite' },
  filters: () => [
    { key: 'skull', label: t('data.f.skull'), noAny: true, options: [...ORDER.map((d) => [d, difficulty(d)]), ['all', t('data.all')]], test: (r, v) => v === 'all' || r.difficulty === v },
    { key: 'min', label: t('data.f.minlv'), type: 'number', test: (r, v) => r.level >= Number(v) },
    { key: 'max', label: t('data.f.maxlv'), type: 'number', test: (r, v) => r.level <= Number(v) },
  ],
  columns: (ctx, state) => [
    { key: 'l', label: t('data.c.level'), w: 'm', val: (r) => r.level * 100 + ORDER.indexOf(r.difficulty), cell: (r) => t('data.lvdiff', { n: r.level, d: difficulty(r.difficulty) }), href: (r) => thing('monsters', r.n, { filters: state.filters }) },
    ...COLS.map((c, i) => ({ key: c, label: t('data.m.' + c), num: true, w: 's', cls: i > 2 ? 'opt2' : i ? 'opt' : null, val: (r) => whole(r[c]), cell: (r) => (r[c] === null ? '–' : num(whole(r[c]))) })),
  ],
  async detail(r) {
    const { info } = await monsterRows();
    const word = (e) => t('data.ev.' + e);
    return {
      title: t('data.lvdiff', { n: r.level, d: difficulty(r.difficulty) }), sub: info.note, actions: [],
      body: [h('table', { class: 'small' }, h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('data.c.figure')), h('th', { scope: 'col', class: 'n' }, t('data.value')), h('th', { scope: 'col', class: 'n' }, t('data.range')), h('th', { scope: 'col' }, t('data.rests')))),
        h('tbody', null, COLS.map((c) => h('tr', null, h('th', { scope: 'row' }, info.labels[c] || c), h('td', { class: 'n' }, r[c] === null ? '–' : num(round(r[c]))),
          h('td', { class: 'n' }, r[c + '_lo'] === null || r[c + '_lo'] === undefined ? '–' : num(round(r[c + '_lo'])) + ' – ' + num(round(r[c + '_hi']))), h('td', null, info.ev[c] ? word(info.ev[c]) : '')))))],
    };
  },
};

// Not a table of rows to filter: one grid, what changes down the side and the skulls across.
const reaper = {
  async view() {
    const d = await load('ref-reaper.json');
    const keys = Object.keys(d.cols);
    return h('div', { class: 'sheet' },
      h('div', { class: 'wide', tabindex: '0', role: 'region', 'aria-label': t('data.kind.reaper') }, h('table', { class: 'matrix' }, h('caption', { class: 'vh' }, t('data.kind.reaper')),
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('data.changes')), d.rows.map((r) => h('th', { scope: 'col', class: 'n' }, 'R' + r.skull)))),
        h('tbody', null, keys.map((k) => h('tr', null, h('th', { scope: 'row' }, d.cols[k]), d.rows.map((r) => h('td', { class: 'n' }, dash(r[k])))))))),
      h('ul', { class: 'plain' }, d.notes.map((n) => h('li', null, n))),
      sectionAt('2', t('data.old'), h('div', { class: 'wide', tabindex: '0', role: 'region', 'aria-label': t('data.old') }, h('table', { class: 'matrix' },
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('data.dealt')), d.old.map((r) => h('th', { scope: 'col', class: 'n' }, 'R' + r.skull)))),
        h('tbody', null, ['physical', 'spell'].map((k) => h('tr', null, h('th', { scope: 'row' }, t('data.dmg.' + k)), d.old.map((r) => h('td', { class: 'n' }, r[k] + ' %')))))))));
  },
};

const updates = {
  async view() {
    const d = await load('ref-updates.json');
    return h('div', { class: 'sheet' },
      h('p', null, t('data.current', { update: d.current.game_update, on: dayText(d.current.data_refreshed_on) })),
      h('table', { class: 'small updates' }, h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('data.c.update')), h('th', { scope: 'col' }, t('data.c.date')), h('th', { scope: 'col' }, t('data.c.note')))),
        h('tbody', null, d.rows.map((r) => h('tr', null, h('th', { scope: 'row' }, h('a', { href: r.url, class: 'link', rel: 'noreferrer' }, t('data.update', { n: r.number }))), h('td', null, dayText(r.date)), h('td', null, r.note || ''))))),
      sectionAt('2', t('data.corrections', { n: d.corrections.count }), facts(Object.entries(d.corrections.by_evidence).map(([k, v]) => [k, v])), h('p', null, to('/method', t('data.howchecked')))));
  },
};

export const kinds = { monsters: monstersKind, reaper, updates };
