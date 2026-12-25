// My items (/tools?t=items): a Trove export read in the browser, matched to our names and listed. The parsers are
// ../owned/trove.js and match.js, the list is kept by ../owned/store.js, the table's rules are items-view.js.
import { h } from '../vdom.js';
import { load } from '../data/load.js';
import { thing } from '../data/url.js';
import { TroveError, parseTrove } from '../owned/trove.js';
import { buildIndex, matchAll } from '../owned/match.js';
import { characters, clear, info, list, onChange, ready, replace } from '../owned/store.js';
import { PLACES, SHARED, filterRows, rowsOf, sortRows, summary, unmatched } from './items-view.js';

const PAGE = 100;
const FILTERS = ['q', 'character', 'place', 'kind', 'slot', 'bound', 'min', 'max'];
const FOLDERS = { v5: '%LOCALAPPDATA%\\DungeonHelperData\\plugins\\Trove', csv: '%APPDATA%\\Dungeon Helper\\plugins\\Trove' };

export const erase = () => clear();
export const stored = async () => { await ready(); return !!info(); };

// The names to match against: every item file, the augments and the filigrees of web/data.
async function catalogue() {
  const meta = await load('meta.json');
  const files = Object.values(meta.groups).flatMap((g) => g.files.map((f) => f.file));
  const [items, augments, filigrees] = await Promise.all([Promise.all(files.map(load)), load('augments.json'), load('filigrees.json')]);
  return buildIndex({ items: items.flatMap((d) => d.rows), augments: augments.rows, filigrees: filigrees.rows });
}

// The files under a dropped folder, as {name, path, size, text()}.
async function walk(entry, out) {
  if (entry.isFile) {
    const file = await new Promise((done, fail) => entry.file(done, fail));
    out.push({ name: file.name, path: entry.fullPath.replace(/^\//, ''), size: file.size, text: () => file.text() });
    return;
  }
  const reader = entry.createReader();
  // a folder is read in batches until an empty one
  for (;;) {
    const batch = await new Promise((done, fail) => reader.readEntries(done, fail));
    if (!batch.length) return;
    for (const child of batch) await walk(child, out);
  }
}

async function dropped(transfer) {
  // the entries must be taken before the first await: the drop's data is gone after it
  const entries = Array.from(transfer.items || [], (i) => i.webkitGetAsEntry?.()).filter(Boolean);
  if (!entries.length) return Array.from(transfer.files);
  const out = [];
  for (const entry of entries) await walk(entry, out);
  return out;
}

export async function mount(node, ctx) {
  const { put, say } = ctx;
  const t = (key, values) => ctx.t('tools.items.' + key, values);
  const state = { sort: ctx.params.get('sort') || 'name', shown: PAGE };
  for (const k of FILTERS) state[k] = ctx.params.get(k) || '';
  // the gear is what a player looks for: augments and filigrees are asked for
  if (!state.kind) state.kind = 'item';
  let rows = [], busy = false;

  const region = (name, tag = 'div', attrs = {}) => h(tag, { 'data-r': name, ...attrs });
  put(node, [
    region('drop', 'div', { class: 'imp' }),
    region('status', 'p', { class: 'status' }),
    region('how', 'details', { class: 'how' }),
    region('problem', 'p', { class: 'problem', role: 'alert', hidden: true }),
    region('summary', 'section'),
    region('list', 'section'),
  ]);
  const at = (name) => node.querySelector(`[data-r="${name}"]`);

  function paintHow() {
    put(at('how'), [
      h('summary', null, t('how.title')),
      h('ol', null,
        h('li', null, t('how.1')),
        h('li', null, t('how.2'), ' ', h('code', null, FOLDERS.v5), ' ', t('how.2csv'), ' ', h('code', null, FOLDERS.csv)),
        h('li', null, t('how.3'))),
    ]);
  }

  // One clear action, the folder; files are the second way. With a list, the same two in one line.
  function paintImport() {
    const i = info();
    const pick = (id, text, cls, attrs) => h('label', { class: cls, for: id }, text,
      h('input', { id, class: 'vh', type: 'file', multiple: true, 'data-k': id, onchange: (e) => { const files = Array.from(e.target.files); e.target.value = ''; take(async () => files); }, ...attrs }));
    const folder = (text, cls) => pick('items-folder', t(text), cls, { webkitdirectory: true });
    const files = (text) => pick('items-files', t(text), 'link', { accept: '.json,.csv,application/json,text/csv' });
    const last = () => t(i.server ? 'last.server' : 'last', { date: new Date(i.importedAt).toLocaleDateString('en-US', { dateStyle: 'medium' }), server: i.server.replace(/^./, (c) => c.toUpperCase()) });
    put(at('drop'), [
      h('p', null, i ? last() : t('drop')),
      h('div', { class: 'acts' }, folder(i ? 'replace' : 'pick.folder', i ? 'key' : 'key main'), files(i ? 'replace.files' : 'pick.files')),
    ]);
  }

  function problem(text) {
    const el = at('problem');
    el.textContent = text;
    el.hidden = !text;
  }

  async function take(read) {
    if (busy) return;
    busy = true;
    problem('');
    at('status').textContent = t('reading');
    say(t('reading'));
    try {
      const got = await parseTrove(await read());
      let index = null;
      try { index = await catalogue(); } catch (e) { if (!e.missing) console.error(e); }
      const kept = await replace({ importedAt: new Date().toISOString(), format: got.format, server: got.server, entries: matchAll(got.entries, index || buildIndex({})) });
      const done = t('done', { files: got.read.length, ignored: got.ignored });
      problem([index ? '' : t('nodata'), kept ? '' : t('notkept')].filter(Boolean).join(' '));
      at('how').open = false;
      say(done);
    } catch (e) {
      if (!(e instanceof TroveError)) console.error(e);
      problem(t('err.' + (e instanceof TroveError ? e.code : 'unreadable'), e.params) + ' ' + t(list().length ? 'err.kept' : 'err.nothing_kept'));
    }
    busy = false;
    at('status').textContent = '';
  }

  function change(key, value) {
    state[key] = value;
    state.shown = PAGE;
    const params = {};
    const usual = { sort: 'name', kind: 'item' };
    for (const k of [...FILTERS, 'sort']) if (state[k] && state[k] !== usual[k]) params[k] = state[k];
    ctx.setParams(params);
    paintRows();
  }

  const placeName = (p) => t('place.' + p);
  const slotName = (s) => (s === 'Weapon1' || s === 'Weapon2' ? t('slot.' + s) : s);
  const whose = (c) => c || t('shared');

  function paintSummary() {
    const all = list();
    if (!all.length) return put(at('summary'), null);
    const th = (key) => h('th', { scope: 'col', class: 'n' }, t(key));
    put(at('summary'), [
      h('h2', null, t('summary')),
      h('div', { class: 'scroll' }, h('table', { class: 'sum' },
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('col.character')), th('kind.item'), th('kind.augment'), th('kind.filigree'), th('kind.none'))),
        h('tbody', null, summary(all).map((s) => h('tr', null,
          h('th', { scope: 'row' }, h('button', { type: 'button', class: 'link', 'data-k': 'sum:' + s.character, onclick: () => { state.character = s.character || SHARED; paintFilters(); change('character', state.character); } }, whose(s.character))),
          ['item', 'augment', 'filigree', 'none'].map((k) => h('td', { class: 'n' }, String(s[k])))))))),
    ]);
  }

  function clearFilters() {
    for (const k of FILTERS) state[k] = '';
    paintFilters();
    change('kind', 'item');
    node.querySelector('#items-q')?.focus();
  }

  function control(key, label, options, cls = 'f') {
    const id = 'items-' + key;
    const input = options
      ? h('select', { id, 'data-k': id, onchange: (e) => change(key, e.target.value) }, options.map(([v, text]) => h('option', { value: v, selected: v === state[key] }, text)))
      : h('input', { id, 'data-k': id, type: key === 'q' ? 'search' : 'number', min: key === 'q' ? null : '0', max: key === 'q' ? null : '40', value: state[key], autocomplete: 'off', oninput: (e) => change(key, e.target.value) });
    return h('label', { class: cls, for: id }, h('span', null, label), input);
  }

  function paintFilters() {
    const box = at('filters');
    if (!box) return;
    const any = ['', t('any')];
    const slots = [...new Set(rows.flatMap((r) => r.slots))].sort();
    put(box, [
      control('q', t('search')),
      control('character', t('col.character'), [any, ...characters().map((c) => [c, c]), [SHARED, t('shared')]]),
      control('place', t('col.place'), [any, ...PLACES.filter((p) => rows.some((r) => r.place === p)).map((p) => [p, placeName(p)])]),
      control('kind', t('col.kind'), [['found', t('kind.found')], ['item', t('kind.item')], ['augment', t('kind.augment')], ['filigree', t('kind.filigree')], ['none', t('kind.none')], ['all', t('kind.all')]]),
      control('slot', t('slot'), [any, ...slots.map((s) => [s, slotName(s)])]),
      control('min', t('min')),
      control('max', t('max')),
      control('bound', t('col.bound'), [any, ['character', t('bound.character')], ['account', t('bound.account')], ['none', t('bound.none')], ['unknown', t('bound.unknown')]]),
      // on a phone there are no column heads to press
      control('sort', t('sort'), ['name', 'level', '-level', 'character', 'place', '-quantity'].map((v) => [v, t('sort.' + v.replace('-', 'most_'))]), 'f sort'),
    ]);
  }

  function paintList() {
    const all = list();
    rows = rowsOf(all);
    if (!rows.length) return put(at('list'), null);
    const missing = unmatched(all);
    put(at('list'), [
      h('h2', null, t('list')),
      h('div', { class: 'filters', 'data-r': 'filters' }),
      h('div', { 'data-r': 'rows' }),
      missing.length ? h('details', { class: 'missing' }, h('summary', null, t('unmatched', { n: missing.length })), h('p', { class: 'hint' }, t('unmatched.about')),
        h('ul', null, missing.map(([name, n]) => h('li', null, n > 1 ? `${name} × ${n}` : name)))) : null,
    ]);
    paintFilters();
    paintRows();
  }

  function paintRows() {
    const box = at('rows');
    if (!box) return;
    const found = sortRows(filterRows(rows, { ...state, kind: state.kind === 'found' ? '' : state.kind }), state.sort);
    const count = t('count', { n: found.length, of: rows.length });
    const filtering = FILTERS.some((k) => state[k] && !(k === 'kind' && state[k] === 'item'));
    const head = (key, label, num) => {
      const dir = state.sort === key ? 'ascending' : state.sort === '-' + key ? 'descending' : null;
      return h('th', { scope: 'col', class: num ? 'n' : null, 'aria-sort': dir },
        h('button', { type: 'button', 'data-k': 'sort:' + key, onclick: () => change('sort', state.sort === key ? '-' + key : key) }, label, h('span', { 'aria-hidden': 'true' }, dir === 'ascending' ? ' ▲' : dir === 'descending' ? ' ▼' : '')));
    };
    const cell = (cls, label, content) => h('td', { class: cls, 'data-l': label }, content);
    const name = (r) => (r.kind ? h('a', { class: 'link', href: thing(r.kind + 's', r.as) }, r.name) : r.name);
    put(box, [
      h('p', { class: 'count' }, h('span', { class: 'hint' }, count), found.length ? null : h('span', null, t('nomatch')),
        filtering ? h('button', { type: 'button', class: 'key', 'data-k': 'clear', onclick: clearFilters }, t('clear')) : null),
      found.length ? h('table', { class: 'owned' },
        h('caption', { class: 'vh' }, t('list')),
        h('thead', null, h('tr', null, head('name', t('col.name')), head('level', t('col.level'), true), head('character', t('col.character')), head('place', t('col.place')), head('quantity', t('col.quantity'), true), h('th', { scope: 'col' }, t('col.bound')))),
        h('tbody', null, found.slice(0, state.shown).map((r) => h('tr', null,
          h('th', { scope: 'row' }, name(r), h('small', null, [t('kind.one.' + (r.kind || 'none')), r.slots.map(slotName).join(', '), r.type, r.inside ? t('inside', { item: r.inside }) : ''].filter(Boolean).join(' · '))),
          cell(r.level ? 'n c-lv' : 'n c-lv none', t('col.level'), r.level ? [h('span', { class: 'm' }, t('ml')), String(r.level)] : '–'),
          cell('c-who', t('col.character'), whose(r.character)),
          // the detail of a slotted augment's place is its host's slot: the name line already says the host
          cell('c-place', t('col.place'), [placeName(r.place), r.details.length && !r.inside ? h('small', null, r.details.join('; ')) : null]),
          cell(r.quantity > 1 ? 'n c-n' : 'n c-n one', t('col.quantity'), [h('span', { class: 'm' }, '×'), String(r.quantity)]),
          cell(r.bound ? 'c-bound' : 'c-bound unknown', t('col.bound'), t('bound.' + (r.bound || 'unknown'))))))) : null,
      found.length > state.shown ? h('button', { type: 'button', class: 'key', 'data-k': 'more', onclick: () => { state.shown += PAGE; paintRows(); } }, t('more', { n: Math.min(PAGE, found.length - state.shown) })) : null,
    ]);
    const sort = node.querySelector('#items-sort');
    if (sort) sort.value = state.sort;
    say(count);
  }

  function paint() {
    paintImport();
    paintSummary();
    paintList();
  }

  const zone = node;
  zone.addEventListener('dragover', (e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); at('drop').classList.add('over'); } });
  zone.addEventListener('dragleave', (e) => { if (!zone.contains(e.relatedTarget)) at('drop').classList.remove('over'); });
  zone.addEventListener('drop', (e) => {
    if (!e.dataTransfer.types.includes('Files')) return;
    e.preventDefault();
    at('drop').classList.remove('over');
    const transfer = dropped(e.dataTransfer);
    take(() => transfer);
  });

  await ready();
  paintHow();
  at('how').open = !list().length;
  paint();
  onChange(() => { paint(); ctx.changed?.(); });
}
