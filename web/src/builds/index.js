// The page /builds (web/builds.html): the builds kept in this browser. The list is in view.js, the storage in store.js,
// the export file in record.js. Nothing here sends anything.
import { bootChrome } from '../chrome.js';
import { extendDictionary, t } from '../i18n.js';
import { h, toDOM } from '../vdom.js';
import { EXPORT_MAX, TOTAL_MAX, BUILDS_MAX, exportParts, readExport } from './record.js';
import { library } from './store.js';
import { freeName } from './keeper.js';
import * as view from './view.js';

const $ = (id) => document.getElementById(id);
const ui = { metas: [], links: 0, blocked: false, query: '', folder: view.ALL, sort: 'changed', selected: new Set(), editing: '', draft: null, undo: null, note: '', report: null, erasing: false };
let regions = null;

function render(node, content) {
  const active = document.activeElement;
  const k = active && node.contains(active) ? active.getAttribute('data-k') : null;
  node.replaceChildren(...[content].flat(5).filter(Boolean).map((n) => toDOM(n)));
  if (!k || node.contains(document.activeElement)) return;
  const again = node.querySelector(`[data-k="${CSS.escape(k)}"]`);
  if (again && !again.disabled) again.focus({ preventScroll: true });
  else (node.querySelector('a, button:not(:disabled), input') || $('main')).focus({ preventScroll: true });
}
const say = (text) => { $('live').textContent = ''; setTimeout(() => { $('live').textContent = text; }, 100); };
const why = (e) => t('builds.why.' + (['full', 'many', 'size', 'gone', 'bad'].includes(e && e.code) ? e.code : 'blocked'));
const focusKey = (k) => regions.root.querySelector(`[data-k="${CSS.escape(k)}"]`)?.focus();

// the frame is made once, so that the search keeps its text and its caret while the list is redrawn
function frame(root) {
  const make = (tag, cls) => { const n = document.createElement(tag); if (cls) n.className = cls; return n; };
  const r = { root, intro: make('p', 'hint'), bar: make('div', 'bl-bar'), note: make('div', 'bl-note-bar'), report: make('div', 'bl-report'), sel: make('div'), list: make('div'), foot: make('div', 'bl-foot'), folders: make('datalist') };
  r.folders.id = 'bl-folders';
  const file = make('input', 'vh');
  file.type = 'file';
  file.accept = '.json,application/json';
  file.tabIndex = -1;
  file.setAttribute('aria-hidden', 'true');
  r.file = file;
  const field = (cls, label, control) => { const n = make('label', cls); n.append(label, control); return n; };
  r.search = make('input');
  r.search.type = 'search';
  r.search.autocomplete = 'off';
  r.search.setAttribute('data-k', 'search');
  r.folder = make('select');
  r.folder.setAttribute('data-k', 'folder');
  r.sort = make('select');
  r.sort.setAttribute('data-k', 'sort');
  r.sort.append(...view.SORTS.map((s) => toDOM(h('option', { value: s }, t('builds.sort.' + s)))));
  const io = make('div', 'bl-io');
  io.append(toDOM(h('button', { type: 'button', class: 'key', 'data-b': 'export', 'data-k': 'export' }, t('builds.export'))),
    toDOM(h('button', { type: 'button', class: 'key', 'data-b': 'import', 'data-k': 'import' }, t('builds.import'))));
  r.bar.append(field('bl-f bl-search', t('builds.search'), r.search), field('bl-f', t('builds.folder'), r.folder), field('bl-f', t('builds.sort'), r.sort), io);
  r.intro.textContent = t('builds.intro');
  r.report.setAttribute('role', 'status');
  root.replaceChildren(r.intro, r.bar, r.note, r.report, r.sel, r.list, r.foot, r.folders, file);
  return r;
}

function paint() {
  const r = regions;
  const none = !ui.metas.length;
  r.bar.hidden = none;
  r.sel.hidden = none;
  const names = view.folders(ui.metas);
  if (ui.folder !== view.ALL && !ui.metas.some((m) => view.folderValue(m.folder) === ui.folder)) ui.folder = view.ALL;
  render(r.folders, names.map((n) => h('option', { value: n })));
  r.folder.replaceChildren(...[h('option', { value: view.ALL }, t('builds.folder.all')), h('option', { value: view.folderValue('') }, t('builds.folder.none')), ...names.map((n) => h('option', { value: n }, n))].map((n) => toDOM(n)));
  r.folder.value = ui.folder;
  render(r.note, ui.note ? h('div', { class: 'bl-said' }, h('p', null, ui.note), ui.undo ? h('button', { type: 'button', class: 'key', 'data-b': 'undo', 'data-k': 'undo' }, t('builds.undo')) : null) : null);
  render(r.report, ui.report ? [view.report(ui.report), h('button', { type: 'button', class: 'key', 'data-b': 'report-off', 'data-k': 'report-off' }, t('builds.close'))] : null);
  render(r.sel, none ? null : view.selection(ui.selected.size));
  const list = view.shown(ui.metas, ui);
  render(r.list, ui.blocked ? h('p', { class: 'bl-problem' }, t('builds.why.blocked'))
    : none ? view.empty()
      : !list.length ? h('p', null, t('builds.nomatch'))
        : view.table(list, ui));
  const used = ui.metas.reduce((n, m) => n + m.bytes, 0);
  render(r.foot, none && !ui.links ? null : [
    none ? null : h('p', null, t(list.length === ui.metas.length ? 'builds.count' : 'builds.count.shown', { n: ui.metas.length, shown: list.length, max: BUILDS_MAX, size: view.sizeText(used), total: view.sizeText(TOTAL_MAX) })),
    none ? null : h('p', { class: 'hint' }, t('builds.figures')),
    ui.erasing ? h('div', { class: 'bl-said' }, h('p', null, t('builds.erase.ask')),
      h('button', { type: 'button', class: 'key', 'data-b': 'erase-yes', 'data-k': 'erase-yes' }, t('builds.erase.yes')),
      h('button', { type: 'button', class: 'key', 'data-b': 'erase-no', 'data-k': 'erase-no' }, t('builds.cancel')))
      : h('button', { type: 'button', class: 'key', 'data-b': 'erase', 'data-k': 'erase' }, t('builds.erase'))]);
}

async function reload() {
  try {
    ui.metas = await library.list();
    ui.links = (await library.listLinks()).length;          // Erase all covers their delete codes too
    ui.blocked = false;
  } catch (e) { ui.metas = []; ui.blocked = true; }
  ui.selected = new Set([...ui.selected].filter((id) => ui.metas.some((m) => m.id === id)));
  if (ui.editing && !ui.metas.some((m) => m.id === ui.editing)) ui.editing = '';
  paint();
}

// one message at a time: what an action says replaces what the one before said
const note = (text, undo = null) => { ui.note = text; ui.undo = undo; ui.report = null; ui.erasing = false; say(text); };

async function remove(ids) {
  const records = [];
  try {
    for (const id of ids) { const rec = await library.remove(id); if (rec) records.push(rec); }
  } catch (e) { note(why(e), records.length ? records : null); return; }
  if (!records.length) return;
  note(records.length === 1 ? t('builds.deleted.one', { name: records[0].name }) : t('builds.deleted.n', { n: records.length }), records);
}

async function undo() {
  const records = ui.undo;
  if (!records) return;
  const left = [...records];
  try {
    while (left.length) { await library.restore(left[0]); left.shift(); }
    note(t('builds.restored'));
  } catch (e) { note(why(e), left); }
}

function download(parts) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(parts, { type: 'application/json' }));
  a.download = `hearthgauge-my-builds-${new Date().toISOString().slice(0, 10)}.json`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

async function exportAll() {
  try {
    const records = [];
    for (const m of ui.metas) { const rec = await library.get(m.id); if (rec) records.push(rec); }
    download(exportParts(records));
    const left = ui.metas.length - records.length;
    note(t(left ? 'builds.export.left' : 'builds.export.done', { n: records.length, left }));
  } catch (e) { note(why(e)); }
}

async function importFile(file) {
  note('');
  if (file.size > EXPORT_MAX) { ui.report = { file: 'large' }; return; }
  const read = readExport(await file.text().catch(() => ''));
  if (read.refused) { ui.report = { file: read.refused }; return; }
  try { ui.report = await library.importAll(read.entries); } catch (e) { note(why(e)); }
}

function edit(id) {
  const m = ui.metas.find((x) => x.id === id);
  if (!m) return;
  ui.editing = id;
  ui.draft = { name: m.name, folder: m.folder, note: m.note };
  paint();
  const input = regions.list.querySelector('[data-draft="name"]');
  input?.focus();
  input?.select();
}
function closeEdit() {
  const id = ui.editing;
  ui.editing = '';
  paint();
  focusKey('edit:' + id);
}
async function saveEdit() {
  const id = ui.editing;
  if (!id) return;
  try { await library.update(id, ui.draft); } catch (e) { note(why(e)); }
  ui.editing = '';
  await reload();
  focusKey('edit:' + id);
}

async function act(name, id) {
  if (name === 'edit') return edit(id);
  if (name === 'cancel') return closeEdit();
  if (name === 'save') return saveEdit();
  if (name === 'import') return regions.file.click();
  let restored = '';
  if (name === 'export') await exportAll();
  else if (name === 'compare') {
    const [a, b] = view.shown(ui.metas, { sort: ui.sort }).filter((m) => ui.selected.has(m.id)).map((m) => m.id);
    if (a && b) location.assign(`/bench?kept=${a}&with=${b}`);
    return undefined;
  } else if (name === 'duplicate') {
    const m = ui.metas.find((x) => x.id === id);
    try {
      const made = await library.duplicate(id, freeName(m.name + ' (copy)', ui.metas));
      note(t('builds.duplicated', { name: made.name }));
    } catch (e) { note(why(e)); }
  } else if (name === 'delete') await remove([id]);
  else if (name === 'delete-picked') { await remove([...ui.selected]); ui.selected.clear(); } else if (name === 'unpick') ui.selected.clear();
  else if (name === 'move') {
    const folder = $('bl-move-to').value;
    const ids = [...ui.selected];
    try {
      for (const x of ids) await library.update(x, { folder });
      note(t('builds.moved', { n: ids.length }));
    } catch (e) { note(why(e)); }
  } else if (name === 'undo') { restored = ui.undo?.[0]?.id || ''; await undo(); }
  else if (name === 'report-off') ui.report = null;
  else if (name === 'erase') { note(''); ui.erasing = true; }
  else if (name === 'erase-no') ui.erasing = false;
  else if (name === 'erase-yes') {
    try { await library.clear(); ui.erasing = false; ui.selected.clear(); note(t('builds.erased')); } catch (e) { note(why(e)); }
  }
  await reload();
  // a confirmation that appeared takes the focus; a key that left hands it on
  if (name === 'erase') focusKey('erase-no');
  else if (restored && !ui.undo) focusKey('open:' + restored);
  else if (ui.undo && (name === 'delete' || name === 'delete-picked')) focusKey('undo');
  return undefined;
}

function wire(r) {
  r.root.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-b]');
    if (b) act(b.dataset.b, b.dataset.id);
  });
  r.root.addEventListener('input', (e) => {
    if (e.target === r.search) { ui.query = r.search.value; paint(); }
    else if (e.target.dataset.draft) ui.draft[e.target.dataset.draft] = e.target.value;
  });
  r.root.addEventListener('change', (e) => {
    const { pick } = e.target.dataset;
    if (pick) { if (e.target.checked) ui.selected.add(pick); else ui.selected.delete(pick); paint(); }
    else if (e.target === r.folder) { ui.folder = r.folder.value; paint(); }
    else if (e.target === r.sort) { ui.sort = r.sort.value; paint(); }
    else if (e.target === r.file && r.file.files[0]) {
      const file = r.file.files[0];
      importFile(file).then(() => { r.file.value = ''; return reload(); });
    }
  });
  r.root.addEventListener('keydown', (e) => {
    if (!ui.editing || !e.target.dataset.draft) return;
    if (e.key === 'Enter') { e.preventDefault(); saveEdit(); } else if (e.key === 'Escape') { e.preventDefault(); closeEdit(); }
  });
}

async function boot() {
  await bootChrome();
  const root = $('builds');
  try {
    const res = await fetch(new URL('../i18n/en.builds.json', import.meta.url));
    if (!res.ok) throw new Error('words');
    extendDictionary(await res.json());
  } catch (e) { root.textContent = 'The page could not load its texts. Reload to try again.'; return; }
  regions = frame(root);
  wire(regions);
  library.onChange(reload);          // another tab kept, saved or deleted something
  addEventListener('pageshow', (e) => { if (e.persisted) reload(); });
  await reload();
}

if (typeof document !== 'undefined') boot();
