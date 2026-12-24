// How it works (/model): the text is in the page; this adds the sample numbers to the formulas, the explanation of each
// letter, and the searchable tables. Data is read when its section comes near.
import { bootChrome } from '../chrome.js';
import { respell } from '../spelling.js';
import { extendDictionary, t } from '../i18n.js';
import { h, toDOM } from '../vdom.js';
import { findParams, findNotCounted, findFixes, distinctLabels, num } from './data.js';
import { equation, rowsTable, explain, paramTable, notCountedList, fixesList, ev } from './views.js';

const $ = (id) => document.getElementById(id);
const put = (node, ...content) => node.replaceChildren(...content.filter(Boolean).map((c) => toDOM(c)));
const cache = new Map();
function json(url) {
  if (!cache.has(url)) {
    cache.set(url, fetch(url).then((r) => { if (!r.ok) throw new Error(url); return r.json(); }).then(respell).catch((e) => { cache.delete(url); throw e; }));
  }
  return cache.get(url);
}
const file = (name) => json(new URL('./' + name, import.meta.url).href);
const stored = (name) => json(new URL('../../data/' + name, import.meta.url).href);
// A file split in parts lists them under "parts" (tools/model_data.py).
async function rowsOf(name) {
  const first = await stored(name);
  const rest = await Promise.all((first.parts || []).map(stored));
  return { ...first, rows: [first, ...rest].flatMap((d) => d.rows) };
}
const paramsDoc = () => Promise.all([rowsOf('model-params.json'), file('effects.json').catch(() => ({ effects: {} }))])
  .then(([doc, e]) => ({ doc: distinctLabels(doc), effects: e.effects }));

let examples = [];
let current = null;
const wide = window.matchMedia('(min-width: 1100px)');
const still = window.matchMedia('(prefers-reduced-motion: reduce)');
const go = (node, block = 'start') => node.scrollIntoView({ block, behavior: still.matches ? 'auto' : 'smooth' });

// ---------------------------------------------------------------- the walk

function showExample(key) {
  current = examples.find((e) => e.key === key) || examples[0];
  for (const b of $('picker').children) b.setAttribute('aria-pressed', String(b.dataset.ex === current.key));
  put($('summary'), equation(current));
  const used = new Map(current.formulas.map((f) => [f.key, f]));
  const walk = document.querySelector('.formulas');
  for (const art of walk.querySelectorAll('article.fx[data-f]')) {
    const f = used.get(art.dataset.f);
    art.hidden = !f;
    for (const li of art.querySelectorAll('.fx-steps > li')) {
      li.querySelector('.fx-n')?.remove();
      li.querySelector('.fx-v').textContent = '';
      if (!f) continue;
      li.querySelector('.fx-v').textContent = num(f.out[li.dataset.out], 3);
      // the same line with the numbers in place of the letters; each number opens its letter
      const line = li.querySelector('.fx-e').cloneNode(true);
      line.className = 'fx-n';
      line.querySelector('var.res').remove();
      line.firstChild.textContent = line.firstChild.textContent.replace(/^\s*=/, '=');
      for (const a of line.querySelectorAll('a.sym')) if (a.dataset.sym in f.values) { a.setAttribute('aria-label', `${a.textContent}: ${num(f.values[a.dataset.sym], 4)}`); a.textContent = num(f.values[a.dataset.sym], 4); }
      for (const v of line.querySelectorAll('var.res')) v.textContent = num(f.out[v.dataset.res], 4);
      li.append(line);
    }
    const then = art.querySelector('.fx-then');
    then.hidden = !(f && f.then);
    then.textContent = f && f.then ? f.then : '';
    if (f && f.spell) art.querySelector('.fx-about').textContent = `${art.querySelector('.fx-about').textContent.split(' Shown for ')[0]} Shown for ${f.spell}.`;
  }
  put($('others'), rowsTable(current));
  close();
}

async function startWalk() {
  try { examples = (await file('examples.json')).examples; } catch (e) { return; }
  $('walk').hidden = false;
  $('walk-note').textContent = t('model.ins.empty');
  put($('picker'), ...examples.map((e) => h('button', { type: 'button', class: 'key', 'data-ex': e.key, 'aria-pressed': 'false' }, e.title)));
  $('picker').addEventListener('click', (ev_) => { const b = ev_.target.closest('[data-ex]'); if (b) showExample(b.dataset.ex); });
  showExample(examples[0].key);
}

// ---------------------------------------------------------------- what a letter stands for

let opener = null;
const resting = [...($('inspector')?.childNodes || [])];
function close() {
  const aside = $('inspector');
  aside.classList.add('rest');
  aside.replaceChildren(...resting.map((n) => n.cloneNode(true)));
  document.querySelector('.ins-inline')?.remove();
  for (const a of document.querySelectorAll('.sym[aria-current]')) a.removeAttribute('aria-current');
  opener = null;
}

async function openSymbol(a) {
  const { f: key, sym } = a.dataset;
  const art = a.closest('article.fx');
  const dt = document.getElementById(`s-${key}-${sym}`);
  const dd = dt.querySelector('dd');
  const f = current && current.formulas.find((x) => x.key === key);
  const stat = current && ((f && f.stats && f.stats[sym]) || (current.other[key] || {})[sym]);
  const keys = [...dd.querySelectorAll('[data-param]')].map((p) => p.dataset.param);
  let params = [];
  if (keys.length) { try { const { doc } = await paramsDoc(); params = doc.rows.filter((r) => keys.includes(r.k)); } catch (e) { params = []; } }
  const tail = dd.querySelector('span')?.textContent || '';
  const from = /from ([^;]+)/.exec(tail);
  const view = explain({
    formula: { key, title: art.querySelector('h3').textContent }, name: dt.querySelector('dt').textContent,
    label: dd.firstChild.textContent, from: from ? from[1] : '', value: f && sym in f.values ? f.values[sym] : null,
    example: current ? current.title.toLowerCase() : '', bridge: (f && f.bridge && f.bridge[sym]) || '', stat: stat ? current.stats[stat] : null, params,
  });
  close();
  opener = a;
  a.setAttribute('aria-current', 'true');
  let box;
  if (wide.matches && a.closest('#figure')) {
    box = $('inspector');
    put(box, view);
    box.classList.remove('rest');
    box.scrollTop = 0;
  } else {
    box = document.createElement('div');
    box.className = 'ins ins-inline';
    box.tabIndex = -1;
    box.setAttribute('role', 'region');
    box.setAttribute('aria-label', t('model.ins.letter', { name: sym, formula: art.querySelector('h3').textContent }));
    box.append(toDOM(view));
    (a.closest('.fx-steps > li') || art).after(box);
    go(box, 'nearest');
  }
  box.focus({ preventScroll: true });
}

// ---------------------------------------------------------------- parameters

const par = { q: '', group: '', order: 'moves', open: new Set(), areas: new Set() };
let parReady = null;

function paintParams(data) {
  const names = Object.fromEntries(examples.map((e) => [e.key, e.title.toLowerCase()]));
  put($('params-out'), paramTable(data.doc, data.effects, par, names));
}

function loadParams() {
  if (parReady) return parReady;
  const host = $('params');
  put(host, h('p', { role: 'status' }, t('model.loading')));
  parReady = paramsDoc().then((data) => {
    put(host,
      h('div', { class: 'tools' },
        h('label', null, h('span', null, t('model.par.search')), h('input', { type: 'search', id: 'par-q', autocomplete: 'off', spellcheck: 'false' })),
        h('label', null, h('span', null, t('model.par.area')), h('select', { id: 'par-g' }, h('option', { value: '' }, t('model.par.allareas')), data.doc.groups.map((g) => h('option', { value: g.key }, g.label)))),
        h('label', null, h('span', null, t('model.par.order')), h('select', { id: 'par-o' }, h('option', { value: 'moves' }, t('model.par.order.moves')), h('option', { value: 'area' }, t('model.par.order.area'))))),
      h('div', { id: 'params-out' }));
    $('par-q').addEventListener('input', (e) => { par.q = e.target.value; paintParams(data); });
    $('par-g').addEventListener('change', (e) => { par.group = e.target.value; paintParams(data); });
    $('par-o').addEventListener('change', (e) => { par.order = e.target.value; paintParams(data); });
    host.addEventListener('click', (e) => {
      const area = e.target.closest('[data-area]'), all = e.target.closest('[data-all]');
      if (area || all) {
        const k = area?.dataset.area;
        if (area) { if (!par.areas.delete(k)) par.areas.add(k); }
        else if (all.dataset.all === 'open') for (const g of data.doc.groups) par.areas.add(g.key);
        else par.areas.clear();
        paintParams(data);
        host.querySelector(area ? `[data-area="${CSS.escape(k)}"]` : '[data-all]')?.focus({ preventScroll: true });
        return;
      }
      const b = e.target.closest('[data-row]') || e.target.closest('tr.par')?.querySelector('[data-row]');
      if (!b) return;
      const k = b.dataset.row;
      if (!par.open.delete(k)) par.open.add(k);
      paintParams(data);
      host.querySelector(`[data-row="${CSS.escape(k)}"]`)?.focus({ preventScroll: true });
    });
    paintParams(data);
    return data;
  }).catch(() => { parReady = null; put(host, h('p', null, t('model.load.fail'))); return null; });
  return parReady;
}

async function reveal(key) {
  const data = await loadParams();
  if (!data) return;
  Object.assign(par, { q: '', group: '' });
  $('par-q').value = '';
  $('par-g').value = '';
  par.open.add(key);
  par.areas.add(data.doc.rows.find((r) => r.k === key)?.g);
  paintParams(data);
  const row = document.getElementById('p-' + key);
  if (!row) return;
  row.scrollIntoView({ block: 'center' });
  row.querySelector('[data-row]').focus({ preventScroll: true });
}

// ---------------------------------------------------------------- find a parameter, from anywhere on the page

function startFind() {
  const form = $('find'), input = $('find-input'), list = $('find-list');
  let found = [], at = -1;
  const hide = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); at = -1; };
  const mark = () => {
    [...list.children].forEach((li, i) => li.setAttribute('aria-selected', String(i === at)));
    if (at >= 0) { input.setAttribute('aria-activedescendant', 'found-' + at); list.children[at].scrollIntoView({ block: 'nearest' }); } else input.removeAttribute('aria-activedescendant');
  };
  const pick = (i) => { const r = found[i]; if (!r) return; hide(); input.value = ''; reveal(r.k); };
  const search = async () => {
    const q = input.value;
    if (!q.trim()) { hide(); return; }
    let data;
    try { data = await paramsDoc(); } catch (e) { return; }
    if (q !== input.value) return;
    found = findParams(data.doc.rows, q, 8, data.effects);
    put(list, ...(found.length
      ? found.map((r, i) => h('li', { role: 'option', id: 'found-' + i, 'data-i': i, 'aria-selected': 'false' }, h('span', null, r.name || r.label), h('small', null, data.doc.groups.find((g) => g.key === r.g)?.label || '')))
      : [h('li', { class: 'none' }, t('model.find.none'))]));
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    at = found.length ? 0 : -1;
    mark();
  };
  form.hidden = false;
  form.addEventListener('submit', (e) => { e.preventDefault(); pick(Math.max(at, 0)); });
  input.addEventListener('focus', () => { paramsDoc().catch(() => {}); });
  input.addEventListener('input', search);
  input.addEventListener('keydown', (e) => {
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && !list.hidden && found.length) {
      e.preventDefault();
      at = (at + (e.key === 'ArrowDown' ? 1 : found.length - 1)) % found.length;
      mark();
    } else if (e.key === 'Escape') { input.value = ''; hide(); }
  });
  list.addEventListener('pointerdown', (e) => e.preventDefault());
  list.addEventListener('click', (e) => { const li = e.target.closest('[data-i]'); if (li) pick(Number(li.dataset.i)); });
  input.addEventListener('blur', hide);
  document.addEventListener('keydown', (e) => {
    if (e.key === '/' && !e.ctrlKey && !e.metaKey && !/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || '')) { e.preventDefault(); input.focus(); }
    if (e.key === 'Escape' && opener) { const a = opener; close(); a.focus(); }
  });
}

// ---------------------------------------------------------------- not counted, corrections

const select = (id, label, all, values) => h('label', null, h('span', null, label), h('select', { id }, h('option', { value: '' }, all), values.map(([v, text]) => h('option', { value: v }, text))));

async function loadNotCounted() {
  const host = $('nc');
  put(host, h('p', { role: 'status' }, t('model.loading')));
  let doc;
  try { doc = await rowsOf('model-notcounted.json'); } catch (e) { put(host, h('p', null, t('model.load.fail'))); return; }
  const state = { q: '', kind: '', why: '', shown: 20 };
  put(host,
    h('div', { class: 'tools' },
      h('label', null, h('span', null, t('model.nc.search')), h('input', { type: 'search', id: 'nc-q', autocomplete: 'off', spellcheck: 'false' })),
      select('nc-k', t('model.nc.kind'), t('model.nc.allkinds'), Object.keys(doc.counts).map((k) => [k, t('model.kind.' + k.replace(' ', '_'))])),
      select('nc-w', t('model.nc.why'), t('model.nc.allwhy'), Object.entries(doc.reasons))),
    h('div', { id: 'nc-out' }));
  const paint = () => put($('nc-out'), notCountedList(doc, findNotCounted(doc, state), state.shown));
  $('nc-q').addEventListener('input', (e) => { Object.assign(state, { q: e.target.value, shown: 20 }); paint(); });
  $('nc-k').addEventListener('change', (e) => { Object.assign(state, { kind: e.target.value, shown: 20 }); paint(); });
  $('nc-w').addEventListener('change', (e) => { Object.assign(state, { why: e.target.value, shown: 20 }); paint(); });
  host.addEventListener('click', (e) => { if (e.target.closest('[data-more]')) { state.shown += 100; paint(); } });
  paint();
}

async function loadFixes() {
  const host = $('fixes');
  put(host, h('p', { role: 'status' }, t('model.loading')));
  let doc;
  try { doc = await rowsOf('model-corrections.json'); } catch (e) { put(host, h('p', null, t('model.load.fail'))); return; }
  put(host, h('div', { class: 'tools' }, h('label', null, h('span', null, t('model.fix.search')), h('input', { type: 'search', id: 'fix-q', autocomplete: 'off', spellcheck: 'false' }))), h('div', { id: 'fix-out' }));
  const paint = (q) => put($('fix-out'), fixesList(findFixes(doc, q), doc.rows.length));
  $('fix-q').addEventListener('input', (e) => paint(e.target.value));
  paint('');
}

// ---------------------------------------------------------------- boot

// ---------------------------------------------------------------- jumping to a part

const once = (load) => { let done = null; return () => done || (done = load()); };
const loaders = { params: loadParams, notcounted: once(loadNotCounted), corrections: once(loadFixes) };

// The parts drawn from data grow when they arrive: those at or above the target are read first, then the page goes there.
// A target inside a closed part opens it.
async function openTarget() {
  const id = decodeURIComponent(location.hash.slice(1));
  const node = id && document.getElementById(id);
  if (!node) return;
  const before = [...document.querySelectorAll('[data-load]')].filter((n) => n.contains(node) || node.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_PRECEDING);
  await Promise.all(before.map((n) => loaders[n.dataset.load]()));
  if (decodeURIComponent(location.hash.slice(1)) !== id) return;
  for (let d = node.closest('details'); d; d = d.parentElement.closest('details')) d.open = true;
  node.scrollIntoView();
}

// On a narrow screen the list of parts sits behind one key of the bar, which stays on screen.
function startSections() {
  const bar = document.querySelector('.jump'), key = $('toc-key');
  const set = (open) => { bar.classList.toggle('open', open); key.setAttribute('aria-expanded', String(open)); };
  bar.classList.add('js');
  key.hidden = false;
  key.addEventListener('click', () => set(!bar.classList.contains('open')));
  bar.querySelector('.toc').addEventListener('click', (e) => { if (e.target.closest('a')) set(false); });
  bar.addEventListener('keydown', (e) => { if (e.key === 'Escape' && bar.classList.contains('open')) { set(false); key.focus(); } });
}

async function boot() {
  startSections();
  const words = json(new URL('../i18n/en.model.json', import.meta.url).href);
  await bootChrome();                      // reads the shared dictionary: this page's words are added after it
  try { extendDictionary(await words); } catch (e) { return document.body.classList.add('ready'); }
  document.addEventListener('click', (e) => {
    const sym = e.target.closest('a.sym');
    if (sym) { e.preventDefault(); openSymbol(sym); return; }
    const p = e.target.closest('[data-param]');
    if (p) { e.preventDefault(); reveal(p.dataset.param); return; }
    if (e.target.closest('[data-close]')) { const a = opener; close(); a?.focus(); return; }
    // a link to a part of this page, also when the address already points there
    if (e.target.closest('a[href^="#"]') && !e.ctrlKey && !e.metaKey && !e.shiftKey) setTimeout(openTarget);
  });
  startFind();
  await startWalk();
  document.body.classList.add('ready');
  const seen = new IntersectionObserver((entries) => {
    for (const en of entries) if (en.isIntersecting) { seen.unobserve(en.target); loaders[en.target.dataset.load](); }
  }, { rootMargin: '400px' });
  for (const node of document.querySelectorAll('[data-load]')) seen.observe(node);
  window.addEventListener('hashchange', openTarget);
  openTarget();
}

boot();
