// The workbench page: boot, the regions of the page, and the events. State lives in state.js, figures in the
// pure views; this file only puts them on the page.
import { bootChrome } from '../chrome.js';
import { applyStatic, extendDictionary, t } from '../i18n.js';
import { setStagingToken } from '../api.js';
import { createPasses, resolveSiteKey } from '../pass.js';
import { toDOM } from '../vdom.js';
import { h, helpers, slotLabel } from './ui.js';
import { EMPTY_WORK, addressOf, decodeChanges, sourceFromSearch } from './address.js';
import { createShelf, keyOf } from './session.js';
import { createClient } from './client.js';
import { createStore } from './state.js';
import { createGauge } from './gauge.js';
import { conditionsBar, keyFigures, movedLine, readout, versions } from './head.js';
import { strips } from './strips.js';
import { START, back, explain, visit } from './inspect.js';
import { getTab, listTabs } from './registry.js';
import './tabs/index.js';

const $ = (id) => document.getElementById(id);
const phone = matchMedia('(max-width: 760px)');
const shelf = createShelf((() => { try { return globalThis.sessionStorage; } catch (e) { return undefined; } })());

const ui = { tab: 'overview', more: 'overview', section: 'gear', from: 'gear', history: [START], selected: '', stat: '', cond: false, previous: null, lastDoc: null, failed: null };
const mounted = new Map();      // tab key -> {node, tab}
let errorView = null;           // errors.js, loaded with the first error
let service = {};               // {apiBase, passes, site, policy}: what a tab needs for other routes of the service
let store, dialog, paintGauge, fadeTimer = 0, frame = 0, spoken = '';
let fold = null, folding = null;  // fold.js, loaded with the first build
let painting = 0;                 // a newer paint ends the one that is being drawn step by step

// Replaces what a region holds and puts the focus back where it was.
function render(node, content) {
  const active = document.activeElement;
  const key = active && node.contains(active) ? active.getAttribute('data-k') : null;
  const list = (Array.isArray(content) ? content : [content]).flat(3).filter(Boolean);
  node.replaceChildren(...list.map((n) => toDOM(n)));
  if (!key) return;
  const again = node.querySelector(`[data-k="${CSS.escape(key)}"]`);
  // a key that no longer acts hands the focus to its neighbour
  const next = again && again.disabled ? again.parentNode.querySelector('button:not(:disabled)') : again;
  if (next) next.focus({ preventScroll: true });
  else if (again) node.closest('[tabindex="-1"]')?.focus({ preventScroll: true });
  else fold?.lost(node, key);
}
const say = (text) => { $('live').textContent = text; };

const REFUSED = ['bad_request', 'input_rejected', 'unsupported_engine'];     // asking again gives the same answer

function errorText(err) {
  if (err.code === 'network' || err.code === 'stub') return t('desk.err.network');
  // the engine names what it refuses (a file it cannot read, an unknown name): its words are the readable ones
  if (REFUSED.includes(err.code) && err.message) return [err.message, err.fix].filter(Boolean).join(' ');
  if (errorView) return errorView(err).text;
  import('../errors.js').then((m) => { errorView = m.errorView; schedule(); });
  return t('desk.err.other');
}

// ---------------------------------------------------------------- context of the tabs

const ctx = {
  get doc() { return store.doc; },
  get pinned() { return store.pinned; },
  get pinLabel() { return store.pin; },
  get store() { return store; },
  get service() { return service; },
  get selected() { return ui.selected; },
  get stat() { return ui.stat; },
  get target() { return ui.history[ui.history.length - 1]; },
  explain(target) { touch(target); },
  openSlot(slot) { openSlot(slot); },
  closeSlot() { fold?.closeSlot(); },
  // true once after a slot was asked for from outside its tab: the tab then takes the focus
  takeFocus() { const f = ui.focusSlot; ui.focusSlot = false; return f; },
  // the inspector follows without moving the reader
  point(target) { ui.history = visit(ui.history, target); paintInspector(); },
  render,
  // a tab redraws itself: the rest of the page has not changed
  refresh() { if (store.doc) paintTabs(); },
  t,
  helpers,
};

// ---------------------------------------------------------------- painting

function paintHead() {
  const doc = store.doc;
  const b = doc && doc.build;
  $('share').classList.toggle('off', !doc);       // its room is kept, so that nothing moves when it shows
  $('b-name').textContent = $('b-name').title = b ? b.name || t('desk.unnamed') : t('desk.title');
  $('b-sub').textContent = $('b-sub').title = b ? t('desk.sub', { race: b.race, classes: b.classes.map((c) => c.name + ' ' + c.levels).join(' / '), level: b.level, style: b.engine.name }) : '';
  document.title = (b && b.name ? b.name + ' · ' : '') + t('desk.title') + ' · Hearthgauge';
}

function paintStatus() {
  const err = store.error;
  const doc = store.doc;
  const busy = store.status === 'slow';
  const kept = !doc ? '' : ' ' + (ui.failed ? t('desk.err.stillshown', { name: doc.build.name || t('desk.unnamed') }) : t('desk.err.kept'));
  // 15 library entries list no item: the figures are then those of an empty character
  const bare = doc && store.source.kind === 'library' && !store.work.gear && !doc.gear.slots.some((x) => x.item);
  render($('desk-status'), err ? h('div', { class: 'problem' }, h('p', null, errorText(err), kept),
    (doc && !ui.failed) || REFUSED.includes(err.code) ? null : h('button', { type: 'button', class: 'key', 'data-act': 'retry', 'data-k': 'retry' }, t('desk.retry')),
    h('button', { type: 'button', class: 'key', 'data-act': 'open', 'data-k': 'open2' }, t('desk.open')))
    : bare ? h('p', { class: 'note-bare' }, t('desk.library.bare'))
    : !doc && store.source ? h('p', { class: 'loading' }, t(!busy ? 'desk.opening' : service.passes && !service.passes.valid ? 'desk.checking' : 'desk.computing')) : null);
  document.body.classList.toggle('busy', busy);
}

function paintInspector() {
  const view = explain(store.doc, ctx.target, { pinned: store.pinned, label: store.pin, canBack: ui.history.length > 1 || (phone.matches && ui.section === 'how'), again: paintInspector });
  render($('inspector'), view.node);
}

function paintTabs() {
  const tabs = listTabs();
  render($('tabs'), tabs.map((tab) => h('button', { type: 'button', role: 'tab', id: 'tab-' + tab.key, class: 'tab', 'data-tab': tab.key, 'data-k': 'tab:' + tab.key,
    'aria-selected': tab.key === ui.tab ? 'true' : 'false', 'aria-controls': 'panel-' + tab.key, tabindex: tab.key === ui.tab ? '0' : '-1' }, t(tab.label))));
  const tab = getTab(ui.tab) || tabs[0];
  let at = mounted.get(tab.key);
  if (!at || at.tab !== tab) {                 // first shown, or its module has arrived
    const node = document.createElement('div');
    node.id = 'panel-' + tab.key;
    node.className = 'panel panel-' + tab.key;
    node.setAttribute('role', 'tabpanel');
    node.setAttribute('aria-labelledby', 'tab-' + tab.key);
    if (at) at.node.replaceWith(node); else $('panels').append(node);
    mounted.set(tab.key, at = { node, tab });
    tab.mount(node, ctx);
  } else if (tab.update) tab.update(ctx);
  for (const [key, x] of mounted) x.node.hidden = key !== tab.key;
}

// On a phone one section shows at a time: what is not on screen is drawn when its section is asked for.
const on = (...sections) => !phone.matches || sections.includes(ui.section);

// The page in steps, one per region, so that a slow phone stays responsive between two of them.
function steps() {
  const doc = store.doc;
  paintHead();
  paintStatus();
  if (!doc) { document.body.classList.add('nodoc'); return []; }
  if (doc !== ui.lastDoc) {
    ui.previous = ui.lastDoc;
    ui.lastDoc = doc;
    clearTimeout(fadeTimer);
    if (ui.previous) fadeTimer = setTimeout(() => { ui.previous = null; schedule(); }, 2500);
    const line = t('desk.say', { value: helpers.dps(doc.damage.total.value) });
    if (line !== spoken) { spoken = line; say(line); }
  }
  const pinned = store.pinned;
  const previous = ui.previous;
  const pristine = !store.canUndo && !store.canRedo && !store.versions.length && !store.changed;
  const slots = store.slots;
  return [
    () => {
      paintSections();
      render($('readout'), readout(doc, pinned, store.pin, store.label, { status: store.status, previous: previous && previous.damage.total.value }));
      paintGauge(doc.damage.total, pinned && pinned !== doc ? { value: pinned.damage.total.value, label: store.pin } : null);
      render($('versions'), versions(store, pristine));
      if (on('gear')) render($('moved'), pristine ? null : movedLine(doc, pinned, store.pin));
    },
    on('more') && (() => {
      render($('figures'), keyFigures(doc, pinned, previous));
      render($('conditions'), conditionsBar(doc, store.work, ui.cond));
    }),
    on('gear') && (() => {
      render($('strips'), strips(doc, { slots, selected: ui.tab === 'slot' ? ui.selected : '', pinned, previous }));
      render($('loses-head'), slots.status === 'unavailable'
        ? [h('span', null, t(slots.why === 'limit' ? 'desk.loses.limit' : 'desk.loses.off') + ' '), h('button', { type: 'button', class: 'key', 'data-act': 'slots-again', 'data-k': 'slots-again' }, t('desk.retry'))]
        : h('span', null, t(slots.status === 'wait' ? 'desk.loses.busy' : 'desk.loses.head')));
    }),
    () => document.body.classList.remove('nodoc'),     // the head and the gear show; the working area follows
    !(phone.matches && on('gear', 'how')) && paintTabs,
    on('how') && paintInspector,
    () => {
      if (fold) fold.paint();
      else folding ||= import('./fold.js').then((m) => { fold = m.createFold({ store, ui, render, paint }); fold.paint(); });
    },
  ].filter(Boolean);
}

// Shown at once when the reader asked for it: what follows a press reads the page as drawn.
function paint() {
  frame = 0;
  painting++;
  for (const step of steps()) step();
}

// When an answer arrives. A first document is revealed whole, so that nothing is pushed down afterwards.
async function paintSoon() {
  frame = 0;
  const mine = ++painting;
  for (const step of steps()) {
    await new Promise((ok) => setTimeout(ok));
    if (mine !== painting) return;
    step();
  }
}
const schedule = () => { if (!frame) frame = requestAnimationFrame(paintSoon); };

function paintSections() {
  document.body.dataset.section = ui.section;
  const at = ui.section === 'slot' ? 'gear' : ui.section;      // on a phone, a slot belongs to the gear
  for (const b of document.querySelectorAll('#sections button')) {
    if (b.dataset.sec === at) b.setAttribute('aria-current', 'true'); else b.removeAttribute('aria-current');
  }
}

// ---------------------------------------------------------------- moves

function section(name) {
  if (name === 'damage') ui.tab = 'damage';
  if (name === 'stats') ui.tab = 'stats';
  if (name === 'more') ui.tab = ui.more;
  ui.section = name;
  paint();
  fold?.toSection(name);
}

function touch(target, keys = false) {
  const from = document.activeElement;
  ui.history = visit(ui.history, target);
  const inside = $('inspector').contains(from);
  if (phone.matches && ui.section !== 'how') { ui.from = ui.section; ui.section = 'how'; }
  paint();
  fold?.toInspector({ inside, keys, key: from && from.getAttribute('data-k') });
}

function goBack() {
  if (fold?.toOrigin()) return;
  if (ui.history.length > 1) ui.history = back(ui.history);
  else if (phone.matches) ui.section = ui.from;
  paint();
  $('inspector').querySelector('h2')?.focus({ preventScroll: true });
}

function showTab(key, { jump = false } = {}) {
  if (!getTab(key)) return;
  ui.tab = key;
  if (!['damage', 'stats', 'slot'].includes(key)) ui.more = key;
  if (phone.matches) ui.section = key === 'damage' || key === 'stats' || key === 'slot' ? key : 'more';
  paint();
  if (jump) $('work').scrollIntoView({ block: phone.matches ? 'start' : 'nearest' });
}

// outside: asked from a strip or a link, not from the slot tab itself; the focus then goes to the slot.
function openSlot(slot, outside = false) {
  ui.selected = slot;
  ui.focusSlot = outside;
  showTab('slot', { jump: true });
}

function without(slot) {
  store.without(slot);
  say(t('desk.without.said', { slot: slotLabel(slot) }));
}

// ---------------------------------------------------------------- events

function wire() {
  document.addEventListener('click', (e) => {
    const b = e.target.closest('button, a');
    if (!b) {
      const row = e.target.closest('tr[data-row]');
      if (row) touch('row:' + row.dataset.row);
      return;
    }
    const d = b.dataset;
    if (d.explain) touch(d.explain, e.detail === 0);
    else if (d.without) without(d.without);
    else if (d.open) openSlot(d.open, true);
    else if (d.act === 'to-gear') fold?.closeSlot();
    else if (d.stat) { ui.stat = d.stat; showTab('stats', { jump: true }); }
    else if (d.tab) showTab(d.tab);
    else if (d.sec) section(d.sec);
    else if (d.show) store.show(d.show);
    else if (d.act === 'back') goBack();
    else if (d.act === 'undo') store.undo();
    else if (d.act === 'redo') store.redo();
    else if (d.act === 'reset') store.reset();
    else if (d.act === 'keep') { const l = store.keep(); if (l) say(t('desk.kept.said', { label: l })); }
    else if (d.act === 'drop') store.drop(d.label);
    else if (d.act === 'share') import('./share.js').then((m) => m.openShare(ctx), () => { $('desk-status').textContent = t('desk.err.network'); });
    else if (d.act === 'cond') { ui.cond = !ui.cond; paint(); }
    else if (d.act === 'to-cond') { ui.cond = true; if (phone.matches) ui.section = 'more'; paint(); const s = document.querySelector('[data-cond="target"]'); if (s) { s.scrollIntoView({ block: 'center' }); s.focus(); } }
    else if (d.act === 'slots-again') store.retrySlots();
    else if (d.act === 'open') { e.preventDefault(); dialog.show(); }
    else if (d.act === 'retry') { if (ui.failed) start(ui.failed.source, ui.failed.opts); else store.retry(); }
  });
  document.addEventListener('change', (e) => {
    const d = e.target.dataset;
    if (d.act === 'pin') store.setPin(e.target.value);
    else if (d.toggle) store.setToggle(d.toggle, e.target.checked);
    else if (d.cond === 'engine') store.setEngine(e.target.value);
    else if (d.cond) store.setConditions({ [d.cond]: d.cond === 'target' ? e.target.value : Number(e.target.value) });
  });
  document.addEventListener('keydown', (e) => {
    // only a field being typed in keeps Ctrl+Z for itself: a box or a list just touched does not
    const undoKey = (e.ctrlKey || e.metaKey) && !e.altKey;
    if (document.querySelector('dialog[open]') || e.target.closest(undoKey ? 'textarea, input:not([type=checkbox], [type=radio], [type=file])' : 'input, select, textarea')) return;
    const k = e.key.toLowerCase();
    if (undoKey && (k === 'z' || k === 'y')) {
      e.preventDefault();
      if (k === 'y' || e.shiftKey) store.redo(); else store.undo();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || !store.doc) return;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      const step = e.key === 'ArrowRight' ? 1 : -1;
      if (e.target.getAttribute('role') === 'tab') {
        const keys = listTabs().map((x) => x.key);
        const next = keys[(keys.indexOf(ui.tab) + step + keys.length) % keys.length];
        e.preventDefault(); showTab(next); $('tab-' + next).focus();
      } else if (e.target.classList.contains('st-open')) {
        const list = [...e.target.closest('ul').querySelectorAll('.st-open')];
        const next = list[(list.indexOf(e.target) + step + list.length) % list.length];
        e.preventDefault(); next.focus();
      }
    } else if (/^[1-9]$/.test(e.key)) {
      const tab = listTabs()[Number(e.key) - 1];
      if (tab) showTab(tab.key);
    } else if (e.key === 'Escape' && (ui.history.length > 1 || ui.section === 'how' || ui.origin)) goBack();
  });
  phone.addEventListener('change', () => { ui.section = 'gear'; schedule(); });
  addEventListener('popstate', popstate);
}

// ---------------------------------------------------------------- the build, its file and its address

function persist(x) {
  if (!x.source) return;
  ui.failed = null;
  const k = shelf.keep(x);
  if (store.baseGear) history.replaceState({ k }, '', addressOf(x.source, x.work, store.baseGear));
}

// resume: what the tab had of this very build (keyOf), never of another. A newly picked file has none. push: a new
// entry of the history, written only once the build is accepted.
async function start(source, { link = '', resume = null, push = false } = {}) {
  ui.failed = null;
  document.body.classList.toggle('resumed', !!(link || (resume && resume.work && resume.work.gear)));
  const ok = await store.open(source, (base) => {
    ui.history = [START]; ui.previous = null; ui.lastDoc = null; ui.selected = ''; spoken = '';
    if (push) history.pushState({ k: keyOf(source) }, '', addressOf(source, EMPTY_WORK, null));
    if (!link) return resume;
    const work = decodeChanges(link, base);
    if (!work) say(t('desk.err.link'));
    return { work, versions: resume ? resume.versions : [], pin: resume ? resume.pin : 'A' };
  });
  if (ok) shelf.dropPending();
  if (ok || !store.error) return;
  ui.failed = { source, opts: { link, resume, push } };
  // a file or an id the service does not take: said where another one is chosen
  if (!store.doc && (source.kind === 'file' || REFUSED.includes(store.error.code))) dialog.show(errorText(store.error));
  schedule();
}

// A file handed by the start page. Refused by the server, it is forgotten and the build the tab had comes back;
// not read for another reason (network), it waits and a reload asks again.
async function startHanded(handed) {
  const before = shelf.last();
  await start(handed.source, { resume: handed });
  if (!store.error || store.doc || !REFUSED.includes(store.error.code)) return;
  const why = errorText(store.error);
  shelf.dropPending();
  ui.failed = null;
  if (before) await start(before.source, { resume: before });
  dialog.show(why);
}

// An address that names a build is its own truth for the changes; the tab only adds the kept versions.
function startNamed(named) {
  const held = shelf.recall(keyOf(named));
  start(named, { link: new URLSearchParams(location.search).get('v') || '', resume: held && { versions: held.versions, pin: held.pin } });
}

function popstate(e) {
  if (e.state === null && location.hash) return;                 // the skip link, not a change of build
  const named = sourceFromSearch(location.search);
  if (named) return startNamed(named);
  const k = e.state && e.state.k;
  const held = k ? shelf.recall(k) : shelf.last();
  if (held) start(held.source, { resume: held });
  else if (k) dialog.show(t('desk.err.gone'));
}

// The open dialog and the examples weigh nothing until a build is to be opened. warm: the visitor check starts then.
function lazyDialog(warm) {
  let ready = null;
  const load = () => (ready || (ready = Promise.all([import('./open.js'), import('../samples.js').then((m) => m.loadSamples()).catch(() => [])]).then(([m, list]) => {
    const node = $('open-dialog');
    const pick = (source) => { start(source, { push: true }); };
    const dialog = m.mountDialog(node, {
      samples: list.filter((s) => s.source && /^sample-/.test(s.id)),
      onShow: warm,
      onFile: (name, bytes) => pick({ kind: 'file', id: '', name, bytes }),
      onExample: (id) => pick({ kind: 'example', id }),
    });
    const box = document.createElement('div');
    box.id = 'pass-box-dialog';
    node.append(box);
    return dialog;
  })));
  const fail = () => { ready = null; $('desk-status').textContent = t('desk.err.network'); };
  const show = (message) => { warm(); load().then((d) => d.show(message), fail); };
  const page = document.documentElement;
  const files = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  page.addEventListener('dragover', (e) => { if (!files(e)) return; e.preventDefault(); if (!$('open-dialog').open) show(); $('open-dialog').classList.add('over'); });
  page.addEventListener('dragleave', (e) => { if (!e.relatedTarget) $('open-dialog').classList.remove('over'); });
  page.addEventListener('drop', (e) => {
    if (!e.dataTransfer || !e.dataTransfer.files.length) return;
    e.preventDefault();
    $('open-dialog').classList.remove('over');
    const file = e.dataTransfer.files[0];
    load().then((d) => d.take(file), fail);
  });
  return { show };
}

async function boot() {
  const chrome = await bootChrome();
  try {
    const res = await fetch(new URL('../i18n/en.bench.json', import.meta.url));
    extendDictionary(await res.json());
  } catch (e) { $('desk-status').textContent = 'The page could not load its texts. Reload to try again.'; return; }
  applyStatic();
  const site = chrome.site || {};
  setStagingToken(site.stagingToken);
  const passes = createPasses({
    apiBase: site.apiBase, siteKey: resolveSiteKey(site, location.hostname),
    getContainer: () => $($('open-dialog').open ? 'pass-box-dialog' : 'pass-box'),
    onPass: () => schedule(),                    // the wait is now for the figures: the sentence changes
  });
  const client = createClient({ apiBase: site.apiBase, passes });
  // an example goes by the name of its key on the start page, not by the name written in its file
  const named_ = { send: async (body, ...rest) => {
    const d = await client.send(body, ...rest);
    const n = body.build.kind === 'example' && /^sample-(\d)$/.exec(body.build.id);
    if (n && d && d.build) { d.build.file_name = d.build.name; d.build.name = t('start.ex.' + n[1]); }
    return d;
  } };
  store = createStore({ client: named_, persist, clock: { setTimeout: (f, ms) => setTimeout(f, ms), clearTimeout: (id) => clearTimeout(id) } });
  service = { apiBase: site.apiBase, passes, site, policy: chrome.policy };
  store.subscribe(schedule);
  paintGauge = createGauge($('gauge'));
  dialog = lazyDialog(() => { passes.get().catch(() => { /* the request that needs it says why */ }); });
  wire();
  const named = sourceFromSearch(location.search);
  if (named) return startNamed(named);
  // an address that names a build but cannot be read says so, like an unknown id
  const asked = /[?&](build|example)=/.exec(location.search);
  if (asked) return dialog.show(t(asked[1] === 'build' ? 'desk.err.nolib' : 'desk.err.noex'));
  const handed = shelf.pending();
  if (handed) return startHanded(handed);
  const held = shelf.last();
  if (held) start(held.source, { resume: held });
  else dialog.show();
}

if (typeof document !== 'undefined') boot();
