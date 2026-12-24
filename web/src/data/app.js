// The Game data page: boot, the address, and what each region shows. A kind's code and data are fetched when first
// shown (kinds.js); the views are plain nodes (vdom.js).
import { bootChrome } from '../chrome.js';
import { applyStatic, extendDictionary, t } from '../i18n.js';
import { toDOM } from '../vdom.js';
import { dayText } from '../dates.js';
import { h, to } from './ui.js';
import { EMPTY, formatAddress, parseAddress, thing } from './url.js';
import { filterRows, fold, searchAll, sortRows, words } from './find.js';
import { KINDS, kindOf, loadKind } from './kinds.js';
import { load } from './load.js';
import { createTable } from './table.js';
import { panel } from './detail.js';

const $ = (id) => document.getElementById(id);
const phone = matchMedia('(max-width: 760px)');
const wide = matchMedia('(min-width: 1101px)');       // the detail stands beside the table (data.css)
let state = { ...EMPTY };
let ctx = null;              // {meta, ref, gearsets, site, compared(name)}
let table = null;
let turn = 0;                // one per paint: a late answer is dropped
let index = null, indexing = null;
let sorted = { key: '', rows: [] };
let held = { key: '', rows: [], filters: null };
let filtersKey = '', filtersOpen = false;
let openedFrom = null;       // the row to give the focus back to
let lastRow = null;
let typing = 0;
let openId = '';               // what the panel shows: the address's thing, else the first row

const say = (text) => { const el = $('live'); clearTimeout(say.timer); say.timer = setTimeout(() => { el.textContent = text; }, 500); };
function put(node, content) {
  const active = document.activeElement;
  const key = active && node.contains(active) ? active.getAttribute('data-k') : null;
  node.replaceChildren(...[content].flat(5).filter(Boolean).map((n) => (typeof n === 'string' ? document.createTextNode(n) : toDOM(n))));
  if (key) node.querySelector(`[data-k="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
}

// ---------------------------------------------------------------- the address

// An address may name a kind this page does not have: it then opens the page itself.
function readAddress() {
  const s = parseAddress(location.search);
  if (!s.k || kindOf(s.k)) return s;
  const clean = { ...EMPTY, q: s.q, cmp: s.cmp };
  history.replaceState(null, '', formatAddress(clean));
  return clean;
}
// after the next frame, so that what was typed is drawn first
const afterFrame = (fn) => requestAnimationFrame(() => setTimeout(fn, 0));
const whenIdle = (fn) => (window.requestIdleCallback ? requestIdleCallback(() => fn(), { timeout: 2000 }) : setTimeout(fn, 200));

function go(next, { push = true } = {}) {
  const before = state;
  state = { ...EMPTY, ...next };
  const url = formatAddress(state);
  if (url !== location.pathname + location.search) history[push ? 'pushState' : 'replaceState'](null, '', url);
  paint(before);
}
const patch = (p, opts) => go({ ...state, ...p }, opts);

// ---------------------------------------------------------------- the search box over every kind

async function buildIndex() {
  if (indexing) return indexing;
  index = {};
  const add = (kind, list) => { index[kind] = list; if (words(state.q).length) paintFound(); };
  const names = (rows, sub) => rows.map((r) => ({ n: r.n, s: fold(r.n), sub: sub(r) }));
  const from = async (kind, mod, fn) => add(kind, await fn(await mod()));
  indexing = Promise.all([
    from('items', () => import('./k-items.js'), async (m) => names(await m.allItems(ctx.meta), (r) => `${t('data.lv', { n: r.l || 0 })} · ${(r.w || r.a || {}).t || m.slotName((r.s || [''])[0])}`)),
    from('augments', () => import('./k-gear.js'), async (m) => names(await m.augmentRows(), (r) => (r.k || []).join(', '))),
    from('filigrees', () => import('./k-gear.js'), async (m) => names(await m.filigreeRows(), (r) => (r.t || []).join(', '))),
    from('sets', () => import('./k-gear.js'), async (m) => names(await m.setRows(), (r) => (r.fil ? t('data.sk.filigree') : ''))),
    from('gearsets', () => import('./k-gear.js'), async (m) => (await m.gearRows(ctx)).map((r) => ({ n: m.setTitle(r), s: fold(m.setTitle(r) + ' ' + r.aim), sub: r.aim, id: r.id }))),
    from('feats', () => import('./k-chars.js'), async (m) => names(await m.featRows(), (r) => r.a)),
    from('trees', () => import('./k-trees.js'), async (m) => names(await m.treeRows(), (r) => t('data.tk.' + r.kind))),
    from('classes', () => import('./k-chars.js'), async (m) => names(await m.classRows(), () => '')),
    from('races', () => import('./k-chars.js'), async (m) => names(await m.raceRows(), () => '')),
    from('spells', () => import('./k-chars.js'), async (m) => names(await m.spellRows(), (r) => r.sc || '')),
  ]).catch(() => { indexing = null; });
  return indexing;
}

const hit = (kind, x) => h('li', null, to(thing(kind, x.id || x.n, { q: state.q }), x.n, { 'data-k': 'hit:' + kind + x.n }), x.sub ? h('small', null, x.sub) : null);
function paintFound() {
  if (!state.k) {
    if (!words(state.q).length) return put($('found'), null);
    const found = searchAll(index || {}, state.q);
    const loading = !index || Object.keys(index).length < 10;
    put($('found'), [found.length ? h('div', { class: 'found' }, found.map((g) => h('section', null, h('h2', null, t('data.kind.' + g.kind), h('span', null, ' ' + g.total)),
      h('ul', null, g.rows.map((x) => hit(g.kind, x))), g.total > g.rows.length ? to(formatAddress({ k: g.kind, q: state.q }), t('data.showall', { n: g.total, kind: t('data.kind.' + g.kind) })) : null)))
      : h('p', { class: 'note' }, loading ? t('data.loading') : t('data.nothing', { q: state.q })), loading && found.length ? h('p', { class: 'note' }, t('data.loading')) : null]);
    say(t('data.found', { n: found.reduce((s, g) => s + g.total, 0) }));
    return;
  }
  // on a kind: where else the words are found
  const found = words(state.q).length && index ? searchAll(index, state.q, 1).filter((g) => g.kind !== state.k) : [];
  put($('also'), found.length ? [h('span', null, t('data.also')), ...found.map((g) => to(formatAddress({ k: g.kind, q: state.q }), `${t('data.kind.' + g.kind)} ${g.total}`, { 'data-k': 'also:' + g.kind }))] : null);
}

// ---------------------------------------------------------------- the home of the page

function paintHome() {
  put($('kinds-home'), words(state.q).length ? null : h('ul', { class: 'index' }, KINDS.map((k) => h('li', null,
    to(formatAddress({ k: k.key }), t('data.kind.' + k.key), { 'data-k': 'home:' + k.key }), h('b', null, k.count(ctx) ? k.count(ctx).toLocaleString('en-US') : ''), h('span', null, t('data.about.' + k.key))))));
  paintFound();
}

// ---------------------------------------------------------------- one kind

function filterControl(f, value) {
  const id = 'f-' + f.key;
  let input;
  if (f.type === 'number') input = h('input', { id, type: 'number', min: '0', max: '40', 'data-filter': f.key, 'data-k': id, value: value || null, inputmode: 'numeric' });
  else if (f.type === 'list') {
    input = [h('input', { id, type: 'text', list: id + '-l', 'data-filter': f.key, 'data-k': id, value: value || null, autocomplete: 'off', placeholder: t('data.any') }),
      h('datalist', { id: id + '-l' }, f.options.map(([v]) => h('option', { value: v })))];
  } else {
    input = h('select', { id, 'data-filter': f.key, 'data-k': id }, f.noAny ? null : h('option', { value: '' }, t('data.any')), f.options.map(([v, label]) => h('option', { value: v, selected: v === value ? true : null }, label)));
  }
  return h('label', { class: 'f f-' + (f.type || 'select') + (value ? ' on' : ''), for: id }, h('span', null, f.label), input);
}

function paintFilters(kind, filters, values) {
  const key = state.k + filters.map((f) => f.key + ':' + (f.options ? f.options.length : '')).join('|') + '|' + (kind.addColumn ? state.cols.join(',') : '');
  const set = Object.entries(state.filters).filter(([k, v]) => v && filters.some((f) => f.key === k));
  const toggle = $('filters-toggle');
  toggle.textContent = set.length ? t('data.filters.n', { n: set.length }) : t('data.filters');
  toggle.setAttribute('aria-expanded', String(filtersOpen));
  toggle.hidden = !filters.length;
  $('filters').classList.toggle('open', filtersOpen);
  if (key !== filtersKey) {
    filtersKey = key;
    const extra = kind.addColumn ? h('label', { class: 'f', for: 'f-col' }, h('span', null, t('data.addcol')), h('select', { id: 'f-col', 'data-addcol': '', 'data-k': 'f-col' }, h('option', { value: '' }, t('data.pick')),
      kind.addColumn(ctx).filter(([v]) => !state.cols.includes(v)).map(([v, label]) => h('option', { value: v }, label)))) : null;
    put($('filters'), [filters.map((f) => filterControl(f, values[f.key])), extra,
      state.cols.length ? h('p', { class: 'colchips' }, state.cols.map((c) => h('button', { type: 'button', class: 'key', 'data-dropcol': c, 'data-k': 'dc:' + c, 'aria-label': t('data.dropcol', { name: ctx.meta.stats[c] || c }) }, (ctx.meta.stats[c] || c) + ' ×'))) : null,
      h('button', { type: 'button', class: 'key clear', 'data-act': 'clear', 'data-k': 'clear' }, t('data.clear'))]);
  }
  for (const el of $('filters').querySelectorAll('[data-filter]')) {
    const v = values[el.dataset.filter] || '';
    if (el !== document.activeElement && el.value !== v) el.value = v;
    el.closest('label').classList.toggle('on', !!state.filters[el.dataset.filter]);
  }
  const clear = $('filters').querySelector('.clear');
  if (clear) clear.hidden = !set.length && !state.cols.length;
}

async function paintKind(mine) {
  const kind = await loadKind(state.k);
  if (mine !== turn) return;
  // a link may name anything as a column: only the figures the data has are kept
  const cols = state.cols.filter((c) => Object.hasOwn(ctx.meta.stats, c));
  if (cols.length !== state.cols.length) { state = { ...state, cols }; history.replaceState(null, '', formatAddress(state)); }
  const sheet = $('sheet'), grid = $('table-wrap'), treePane = $('tree-pane');
  const title = t('data.kind.' + state.k);
  const note = (text) => { $('kind-note').textContent = text; $('kind-note').hidden = !text; };
  note(kind.note ? kind.note() : '');
  openId = state.id;
  if (kind.view) {
    const node = await kind.view(ctx);
    if (mine !== turn) return;
    mode('sheet');
    put(sheet, [h('h2', { 'aria-level': '1' }, title), node]);
    return paintDetail(null);
  }
  let values = { ...(kind.defaults || {}), ...state.filters };
  let viewState = { ...state, filters: values };
  // the rows of a kind and the lists of its filters are read once per set of files: typing only filters them
  const dataKey = [state.k, state.filters.slot, state.filters.type, state.filters.cls].join('|');
  if (held.key !== dataKey) {
    const read = await kind.rows(ctx, viewState);
    if (mine !== turn) return;
    held = { key: dataKey, rows: read, filters: null };
  }
  const rows = held.rows;
  if (kind.page && state.id) {
    const r = rows.find((x) => x.n === state.id);
    if (r) {
      const page = await kind.page(r, ctx, state);
      if (mine !== turn) return;
      mode('tree');
      put(treePane, [h('div', { class: 'tree-h' }, to(page.back, t('data.alltrees'), { class: 'key', 'data-k': 'alltrees' }), h('h2', { 'aria-level': '1' }, page.title), h('p', null, page.sub), h('p', { class: 'hint' }, t('data.tree.hint'))), page.main]);
      return paintDetail(page.detail || (state.e ? gone('enhancement', state.e) : null));
    }
  }
  mode('table');
  const filters = held.filters || (held.filters = kind.filters(ctx, rows, viewState));
  // a value that a list does not offer (an old link) is dropped, from the address too
  const kept = offered(state.filters, filters);
  if (kept !== state.filters) {
    state = { ...state, filters: kept };
    history.replaceState(null, '', formatAddress(state));
    values = { ...(kind.defaults || {}), ...kept };
    viewState = { ...state, filters: values };
  }
  const columns = kind.columns(ctx, viewState);
  const asked = state.sort && columns.some((c) => c.key === state.sort.replace(/^-/, '')) ? state.sort : (values.stat ? '-s:' + values.stat : '');
  const own = !asked && !!kind.order;              // a kind's own order: no column carries the arrow, a line says it
  const sort = own ? '' : asked || kind.sort;
  if (own) note(t(kind.orderNote));
  const cacheKey = dataKey + sort;
  if (sorted.key !== cacheKey) sorted = { key: cacheKey, rows: own ? kind.order(rows) : sortRows(rows, columns, sort) };
  const shown = filterRows(sorted.rows, filters, values, state.q);
  $('kind-title').textContent = title;
  $('count').textContent = shown.length === rows.length ? t('data.count', { n: rows.length.toLocaleString('en-US') }) : t('data.count.of', { n: shown.length.toLocaleString('en-US'), of: rows.length.toLocaleString('en-US') });
  paintFilters(kind, filters, values);
  $('none').hidden = !!shown.length;
  const first = !state.id && !state.e && wide.matches && !kind.page ? shown[0] : null;
  openId = first ? first.id || first.n : state.id;
  table.set({ columns: phone.matches ? narrow(columns, sort) : columns, rows: shown, sort, current: openId, caption: title });
  if (state.id) table.reveal(state.id);
  say($('count').textContent);
  // the other kinds are counted once the table is on screen
  afterFrame(() => {
    if (mine !== turn) return;
    if (words(state.q).length) buildIndex().then(paintFound);
    paintFound();
  });
  if (first) {
    const d = await kind.detail(first, ctx);
    if (mine === turn) paintDetail(d, true);
    return;
  }
  if (!state.id) return paintDetail(null);
  // a row may be in a file the filters leave out (a link to an item of another slot)
  const chosen = rows.find((r) => r.n === state.id) || (await kind.rows(ctx, { ...state, filters: {} })).find((r) => r.n === state.id);
  if (mine !== turn) return;
  if (!chosen) return paintDetail(gone(state.k, state.id));
  const d = await kind.detail(chosen, ctx);
  if (mine === turn) paintDetail(d);
}

// The filters of the address without the values their lists do not have.
function offered(values, filters) {
  const bad = filters.filter((f) => f.options && f.type !== 'list' && values[f.key] && !f.options.some(([v]) => v === values[f.key]));
  if (!bad.length) return values;
  const out = { ...values };
  for (const f of bad) delete out[f.key];
  return out;
}

// What a link names and the data does not have: said, not left blank.
function gone(what, name) {
  const inTree = what === 'enhancement';
  return { title: t('data.gone.title'), actions: [], body: [h('p', null, t('data.gone', { what: t('data.one.' + what), name })),
    inTree ? null : h('p', null, to(formatAddress({ k: what, q: name }), t('data.gone.search', { name })))] };
}

// A phone shows the name with what it is, and the one figure the table is read by.
export function narrow(columns, sort) {
  const key = sort.replace(/^-/, '');
  const rest = columns.slice(1);
  const by = rest.find((c) => c.key === key) || rest.find((c) => c.cls === 'stat') || rest.find((c) => c.key === 'l') || rest[0];
  return by ? [columns[0], { ...by, w: 'stat', cls: by.cls === 'stat' ? 'stat' : '' }] : [columns[0]];
}

const closeAddress = () => formatAddress({ ...state, id: '', e: '' });
let shownDetail = '';
function paintDetail(d, preview = false) {
  const node = $('detail');
  const key = d ? state.k + '|' + openId + '|' + state.e : '';
  document.body.classList.toggle('has-detail', !!d);
  node.hidden = !d && (phone.matches || $('view').dataset.mode === 'sheet');
  if (!d) { put(node, $('view').dataset.mode === 'sheet' ? null : h('p', { class: 'd-empty' }, t($('view').dataset.mode === 'tree' ? 'data.pickenh' : 'data.pickrow'))); shownDetail = ''; return; }
  put(node, panel(d, { closeHref: preview ? null : state.e ? formatAddress({ ...state, e: '' }) : closeAddress() }));
  if (key !== shownDetail) {
    node.scrollTop = 0;
    if (phone.matches || state.e) $('d-title')?.focus({ preventScroll: true });
    shownDetail = key;
  }
}

function mode(m) {
  $('view').dataset.mode = m;
  $('table-wrap').hidden = m !== 'table';
  $('toolbar').hidden = m !== 'table';
  $('tree-pane').hidden = m !== 'tree';
  $('sheet').hidden = m !== 'sheet';
}

async function paintTray() {
  const node = $('tray');
  node.hidden = !state.cmp.length;
  document.body.classList.toggle('has-tray', !!state.cmp.length);
  if (!state.cmp.length) return node.replaceChildren();
  const m = await import('./tray.js');
  put(node, m.trayView(state.cmp));
}

function paint(before) {
  const mine = ++turn;
  const home = !state.k;
  document.body.dataset.kind = state.k || 'home';
  $('home').hidden = !home;
  $('view').hidden = home;
  for (const a of $('kindbar').querySelectorAll('a')) a.toggleAttribute('aria-current', a.dataset.kind === state.k), a.hasAttribute('aria-current') && a.setAttribute('aria-current', 'page');
  if (before && before.k !== state.k) { filtersOpen = false; const cur = $('kindbar').querySelector('[aria-current]'); if (cur && $('kindbar').scrollWidth > $('kindbar').clientWidth) cur.scrollIntoView({ block: 'nearest', inline: 'center' }); }
  $('kind-pick').value = state.k;
  const q = $('q');
  if (q !== document.activeElement && q.value !== state.q) q.value = state.q;
  document.title = (state.id ? state.id + ' · ' : state.k ? t('data.kind.' + state.k) + ' · ' : '') + t('data.title') + ' · Hearthgauge';
  paintTray();
  if (before && before.id && !state.id && openedFrom !== null) setTimeout(() => table && table.focus(before.id), 60);
  if (home) {
    $('detail').hidden = true;
    put($('also'), null);
    if (words(state.q).length) buildIndex();
    return paintHome();
  }
  $('kind-title').textContent = t('data.kind.' + state.k);
  $('busy').hidden = false;
  paintKind(mine).then(() => { if (mine === turn) $('busy').hidden = true; }, (e) => { console.error(e); fail(e); });
}

function fail(e) {
  $('busy').hidden = true;
  const box = $('problem');
  box.hidden = false;
  put(box, e && e.missing ? h('p', null, t('data.missing'), ' ', h('code', null, 'python tools/bench_catalogue.py && python tools/reference_data.py'))
    : [h('p', null, t('data.failed')), h('button', { type: 'button', class: 'key', 'data-act': 'reload' }, t('data.retry'))]);
}

// ---------------------------------------------------------------- events

function wire() {
  table = createTable($('rows'), {
    onOpen: (r) => { openedFrom = r.n; patch({ id: r.n, e: '' }, { push: !state.id || phone.matches }); },
    onSort: (key) => patch({ sort: state.sort === key ? '-' + key : key }, { push: false }),
  });
  const q = $('q');
  q.addEventListener('input', () => {
    state = { ...state, q: q.value, id: phone.matches ? '' : state.id };
    clearTimeout(typing);
    typing = setTimeout(() => history.replaceState(null, '', formatAddress(state)), 250);
    paint();
  });
  $('search').addEventListener('submit', (e) => {
    e.preventDefault();
    const first = state.k ? $('rows').querySelector('a.name') : $('found').querySelector('a');
    first?.focus();
  });
  q.addEventListener('focus', () => whenIdle(buildIndex), { once: true });
  q.addEventListener('keydown', (e) => { if (e.key === 'ArrowDown') { e.preventDefault(); (state.k ? $('rows').querySelector('a.name[tabindex="0"]') : $('found').querySelector('a'))?.focus(); } });
  const filterChange = (e) => {
    const el = e.target.closest('[data-filter]');
    if (el) {
      const filters = { ...state.filters, [el.dataset.filter]: el.value };
      if (!el.value) delete filters[el.dataset.filter];
      // a list of names filters once a whole name is typed
      if (el.list && el.value && ![...el.list.options].some((o) => o.value === el.value)) return;
      if (el.dataset.filter === 'slot') delete filters.type;
      return patch({ filters, id: '', sort: el.dataset.filter === 'stat' ? '' : state.sort }, { push: false });
    }
    if (e.target.matches('[data-addcol]') && e.target.value) return patch({ cols: [...state.cols, e.target.value].slice(-4), sort: '-s:' + e.target.value }, { push: false });
  };
  $('filters').addEventListener('change', filterChange);
  $('filters').addEventListener('input', (e) => { if (e.target.matches('input[data-filter]')) filterChange(e); });
  $('kind-pick').addEventListener('change', (e) => go({ k: e.target.value, q: state.q, cmp: state.cmp }));
  document.addEventListener('click', (e) => {
    const link = e.target.closest('a[data-nav], #kindbar a');
    if (link && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.defaultPrevented) {
      e.preventDefault();
      document.querySelectorAll('dialog[open]').forEach((d) => d.close());
      const next = parseAddress(new URL(link.href).search);
      if (link.closest('#kindbar')) { next.q = state.q; }
      next.cmp = next.cmp.length ? next.cmp : state.cmp;
      return go(next);
    }
    const act = e.target.closest('[data-act]')?.dataset.act;
    const un = e.target.closest('[data-uncompare]')?.dataset.uncompare;
    const drop = e.target.closest('[data-dropcol]')?.dataset.dropcol;
    if (un) return patch({ cmp: state.cmp.filter((n) => n !== un) }, { push: false });
    if (drop) return patch({ cols: state.cols.filter((c) => c !== drop), sort: '' }, { push: false });
    if (act === 'clear') return patch({ filters: {}, cols: [], sort: '' }, { push: false });
    if (act === 'filters') { filtersOpen = !filtersOpen; $('filters').classList.toggle('open', filtersOpen); e.target.closest('button').setAttribute('aria-expanded', String(filtersOpen)); return; }
    if (act === 'reload') return location.reload();
    if (act === 'compare') {
      const has = state.cmp.includes(openId);
      if (!has && state.cmp.length >= 4) return say(t('data.compare.full'));
      say(t(has ? 'data.compare.removed' : 'data.compare.added', { name: openId }));
      return patch({ cmp: has ? state.cmp.filter((n) => n !== openId) : [...state.cmp, openId] }, { push: false });
    }
    if (act === 'compare-clear') return patch({ cmp: [] }, { push: false });
    if (act === 'compare-open') return import('./tray.js').then((m) => m.openCompare(ctx, state.cmp, $('cmp-dialog'))).catch(fail);
    if (act === 'compare-close') return $('cmp-dialog').close();
    if (act === 'try') return tryIt();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === '/' && !e.target.closest('input,select,textarea,dialog')) { e.preventDefault(); q.focus(); q.select(); return; }
    if (e.key === 'Escape' && !document.querySelector('dialog[open]')) {
      if (e.target === q && q.value) { q.value = ''; q.dispatchEvent(new Event('input')); return; }
      if (state.e) return patch({ e: '' }, { push: false });
      if (state.id && $('view').dataset.mode === 'table') { const was = state.id; patch({ id: '' }, { push: false }); setTimeout(() => table.focus(was), 60); }
    }
  });
  addEventListener('popstate', () => { const before = state; state = readAddress(); paint(before); });
  phone.addEventListener('change', () => paint());
  wide.addEventListener('change', () => paint());
}

async function tryIt() {
  const kind = await loadKind(state.k);
  const rows = await kind.rows(ctx, { ...state, filters: state.k === 'items' ? {} : state.filters });
  const row = rows.find((r) => r.n === openId);
  if (row) (await import('./try.js')).openTry(ctx, state.k, row, $('try-dialog'));
}

async function boot() {
  const [chrome, words_] = await Promise.all([bootChrome(), fetch(new URL('../i18n/en.data.json', import.meta.url)).then((r) => r.json()).catch(() => null)]);
  if (!words_) return;
  extendDictionary(words_);
  applyStatic();
  state = readAddress();
  document.body.classList.add('js');
  try {
    const [meta, ref, gearsets] = await Promise.all([load('meta.json'), load('ref-index.json'), load('gearsets-index.json')]);
    ctx = { meta, ref, gearsets, site: chrome.site || {}, compared: (n) => state.cmp.includes(n) };
  } catch (e) { document.body.classList.add('ready'); $('home').hidden = false; return fail(e); }
  $('stamp-data').textContent = t('data.stamp', { update: ctx.meta.game_update, on: dayText(ctx.ref.data_refreshed_on) });
  $('search').hidden = false;
  $('q').placeholder = t(phone.matches ? 'data.search.label' : 'data.search');
  wire();
  paint();
  document.body.classList.add('ready');
}

boot();
