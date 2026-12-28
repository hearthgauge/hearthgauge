// The Slot tab: the tab's own state and events; its views and changes of gear are in ../slot/.
import { extendDictionary, t } from '../../i18n.js';
import { toHTML } from '../../vdom.js';
import { registerTab } from '../registry.js';
import { h, ev, link, slotLabel, SLOT_ORDER } from '../ui.js';
import * as fmt from '../format.js';
import { stripFigure, stripList } from '../strips.js';
import { canonGear } from '../address.js';
import { carrier as carrierText } from '../slot/rank.js';
import { load as readStore, save as writeStore } from '../../storage.js';
import { byName, itemsFor, load, rowsOf } from '../slot/data.js';
import { FIL_KEY, NOTHING_HIDDEN, groupSets, mergeLost, namesOf, ownChoices } from '../slot/model.js';
import { btn, minLevel, chooserList, chooserResults, itemView, offered, setName, some } from '../slot/item.js';

const PAGE = 30, PICKS = 40;
const LAZY = { find: () => import('../slot/find.js'), runner: () => import('../slot/runner.js'), sets: () => import('../slot/sets.js'), fil: () => import('../slot/fil.js'), change: () => import('../slot/change.js'), own: () => import('../slot/own.js') };
const mods = {}, asked = {};
function mod(name) {
  if (!mods[name] && !asked[name]) asked[name] = LAZY[name]().then((m) => { mods[name] = m; paint(); }, () => { asked[name] = null; });
  return mods[name] || null;
}
const use = (name) => (mods[name] ? Promise.resolve(mods[name]) : LAZY[name]().then((m) => (mods[name] = m)));
const tab = (() => { try { return globalThis.sessionStorage; } catch (e) { return undefined; } })();

const css = document.createElement('link');
css.rel = 'stylesheet';
css.href = new URL('../slot.css', import.meta.url).href;
document.head.append(css);
const words = fetch(new URL('../../i18n/en.bench.slot.json', import.meta.url)).then((r) => r.json()).then(extendDictionary);

const fresh = () => ({ q: '', min: null, max: null, type: null, stat: '', set: '', raid: '', pack: '' });
const S = {
  slot: '', pane: 'item', f: fresh(), shown: PAGE, picks: PICKS, socket: null, place: null, augQ: '', tryFor: null, msg: null,
  run: null, scan: { status: 'idle', results: [], total: 0, done: 0, current: '', seconds: 0, error: '' },
  stored: null, open: '', own: { ...NOTHING_HIDDEN, ...readStore('bench.own', {}, tab) }, ownOpen: false,
  cat: { meta: null, augs: null, augRows: null, choices: null, own: null, fils: null, filRows: null, sets: null, rows: null, rowsKey: '', failed: false },
  level: 36, gear: null, have: null, held: () => true,
};

let ctx, root, parts, timer = 0;

// ---------------------------------------------------------------- the state of the page as the tab reads it

const doc = () => ctx.doc;
const workKey = () => JSON.stringify(ctx.store.work);
const strip = (slot) => stripList(doc()).find((s) => s.slot === slot) || worn(slot);
// no row when empty
const worn = (slot) => doc().gear.slots.find((s) => s.slot === slot) || (slot === 'Quiver' ? { slot, item: '', sockets: [], lines: [] } : undefined);
const slotNames = () => { const have = doc().gear.slots.map((s) => s.slot); return [...SLOT_ORDER.filter((n) => n === 'Filigrees' || n === 'Quiver' || have.includes(n)), ...have.filter((n) => !SLOT_ORDER.includes(n))]; };
const isFil = () => S.slot === 'Filigrees';
const typesOf = (slot) => {
  const m = S.cat.meta;
  if (!m || (slot !== 'Weapon1' && slot !== 'Weapon2')) return [];
  return Object.keys(m.types).filter((x) => m.slots[slot].includes(m.types[x])).sort();
};
function syncFilters() {
  if (S.f.min === null) S.f.min = Math.max(0, S.level - 8);
  if (S.f.max === null) S.f.max = S.level;
  if (S.f.type === null) {
    const d = worn(S.slot);
    if (d && d.weapon) S.f.type = d.weapon.type;
    else if (S.slot === 'Weapon1') S.f.type = typesOf(S.slot)[0] || null;    // an empty off hand takes any of its types
    else S.f.type = '';
  }
}

function choose(slot) {
  if (slot === S.slot) return;
  stopRun();
  S.slot = slot; S.socket = null; S.place = null; S.augQ = ''; S.tryFor = null; S.run = null; S.msg = null; S.shown = PAGE;
  S.f = { ...fresh(), min: S.f.min, raid: S.f.raid };
  if (!S.keepPane || (slot === 'Filigrees' && S.pane !== 'sets')) S.pane = 'item';
  S.keepPane = false;
}

// ---------------------------------------------------------------- game data

function need() {
  const c = S.cat;
  if (c.failed) return;
  const fail = () => { c.failed = true; paint(); };
  const once = (key, start) => { if (!c[key] && !c['ask_' + key]) { c['ask_' + key] = 1; start().then(() => { paint(); }, fail); } };
  once('meta', () => load('meta.json').then((m) => { c.meta = m; }));
  once('augs', () => rowsOf('augments.json').then((r) => { c.augRows = r; c.augs = byName(r); }));
  if (isFil()) {
    once('fils', () => rowsOf('filigrees.json').then((r) => { c.filRows = r; c.fils = byName(r); }));
    once('sets', () => rowsOf('sets.json').then((r) => { c.sets = byName(r); }));
  } else if (c.meta && (S.pane === 'find' || S.pane === 'try')) {
    once('choices', () => rowsOf('choices.json').then((r) => { c.choices = r; }));
    syncFilters();
    const key = S.slot + '|' + (S.f.type || '');
    if (c.rowsKey !== key && c.asking !== key) {
      c.asking = key;
      itemsFor(c.meta, S.slot, S.f.type).then((rows) => { if (c.asking === key) { c.rows = rows; c.rowsKey = key; c.asking = ''; paint(); } }, fail);
    }
  }
  if (!isFil() && S.pane === 'item') needOwn(fail);
}
// What the sockets of the item worn offer by themselves: needed to choose among them, or to say what one of them gives.
function needOwn(fail) {
  const c = S.cat, d = worn(S.slot);
  if (!d || !d.item || !c.meta || !c.augs || (S.socket === null && !d.sockets.some((s) => s.augment && !c.augs.has(s.augment)))) return;
  if ((c.own && c.own.item === d.item) || c.askOwn === d.item) return;
  c.askOwn = d.item;
  Promise.all([itemsFor(c.meta, S.slot, (d.weapon || {}).type), rowsOf('choices.json')]).then(([rows, table]) => {
    c.choices = table;
    c.own = { item: d.item, sockets: ownChoices(rows.find((r) => r.n === d.item), table) };
    c.askOwn = '';
    paint();
  }, fail);
}
const rowsReady = () => S.cat.rows && S.cat.rowsKey === S.slot + '|' + (S.f.type || '');

// ---------------------------------------------------------------- painting

// written only when it changed: a field being typed in is left alone
function put(node, content) {
  const list = [content].flat(4).filter(Boolean);
  const text = list.map(toHTML).join('');
  if (node._text === text) return;
  node._text = text;
  ctx.render(node, list);
}
const seen = (node, content) => { node._text = [content].flat(4).filter(Boolean).map(toHTML).join(''); };

const carried = () => (isFil() ? '' : carrierText(doc(), S.slot));

function headView() {
  const fil = isFil();
  const s = strip(S.slot);
  const names = slotNames();
  const at = names.indexOf(S.slot);
  const data = !fil && worn(S.slot);
  const x = stripFigure(s, ctx.store.slots, doc());
  const slots = ctx.store.slots.data;
  const row = slots && !fil && slots.rows.find((r) => r.slot === S.slot);
  const base = ctx.store.baseGear;
  const opened = !fil && base.slots[S.slot];
  const only = (g) => JSON.stringify(fil ? [g.weapon_filigrees, g.artifact_filigrees] : g.slots[S.slot] || null);
  const differs = only(canonGear(base)) !== only(canonGear(S.gear));
  const amount = (l) => (l.lo === l.hi ? fmt.short(l.lo, 1) : t('desk.sl.span', { lo: fmt.short(l.lo, 1), hi: fmt.short(l.hi, 1) }));
  const lost = row ? [...mergeLost(row.lost).map((l) => (l.label || t('desk.sl.spell.several')) + ' ' + amount(l)), ...groupSets(row.sets_lost).map(setName)] : [];
  return [
    h('div', { class: 'sl-pick' },
      h('button', { type: 'button', class: 'key sl-back', 'data-act': 'to-gear', 'data-k': 's-back' }, t('desk.sl.back')),
      btn('step', 'prev', '‹', { 'data-step': -1, 'aria-label': t('desk.sl.prev') }),
      h('label', null, h('span', { class: 'vh' }, t('desk.sl.which')), h('select', { 'data-s': 'slot', 'data-k': 'slotsel' }, names.map((n) => h('option', { value: n, selected: n === S.slot }, slotLabel(n))))),
      btn('step', 'next', '›', { 'data-step': 1, 'aria-label': t('desk.sl.next') }),
      h('button', { type: 'button', class: 'key', 'data-place': 'improve', 'data-k': 's-improve' }, t('desk.im.open')),
      h('span', { class: 'sr-hint vh' }, (at + 1) + '/' + names.length)),
    h('div', { class: 'sl-name' },
      h('h2', { class: 'sl-tape' + (s.item ? '' : ' none'), tabindex: '-1', 'data-k': 's-h' }, h('span', { class: 'vh' }, slotLabel(S.slot) + ': '), s.item || t('desk.empty')),
      data && data.item ? h('span', { class: 'sl-facts' }, [minLevel(data.min_level, data.item), data.weapon ? [data.weapon.type, data.weapon.dice, data.weapon.crit].filter(Boolean).join(', ') : '', data.minor_artifact ? t('desk.sl.artifact') : ''].filter(Boolean).join(' · ')) : null),
    s.item ? h('p', { class: 'sl-loses' }, x.cls === 'wait' || x.cls === 'load' ? h('span', { class: 'hint' }, x.title) : [
      h('span', null, t(x.cls === 'deals' ? 'desk.sl.deals' : 'desk.sl.without') + ' '),
      h('b', { class: 'f-' + x.cls }, x.cls === 'deals' ? x.hits + ' ' + t('desk.dps.short') : x.value + (x.value ? ' ' + x.unit : '')), ' ', link('dps', ev(doc().damage.total.evidence), 'link ev-l'),
      x.sub && x.cls !== 'deals' ? h('span', null, ' · ' + x.sub + ' ', link('defence:phys', ev((doc().defence.rows[0] || {}).evidence), 'link ev-l')) : null]) : null,
    lost.length ? h('div', { class: 'hint sl-lost' }, t('desk.sl.also') + ' ', some(lost, 4, 'head')) : null,
    row && row.note ? h('p', { class: 'hint' }, row.note) : null,
    carried() ? h('p', { class: 'hint sl-carrier' }, carried()) : null,
    h('p', { class: 'row-b' },
      s.item ? h('button', { type: 'button', class: 'key', 'data-without': S.slot, 'data-k': 's-without' }, t('desk.without')) : null,
      differs ? btn('putback', 'putback', fil ? t('desk.sl.putback.fil') : opened ? t(opened.item === (data && data.item) ? 'desk.sl.putback.sockets' : 'desk.sl.putback', { name: opened.item }) : t('desk.sl.putback.empty'), {}) : null,
      mods.own?.keys(fil, s.item)),
  ];
}

const PANES = () => [['item', isFil() ? 'desk.sl.pane.places' : 'desk.sl.pane.item'], ['try', 'desk.sl.pane.try'], isFil() ? null : ['find', 'desk.sl.pane.find'], ['scan', 'desk.sl.pane.scan'], ['sets', 'desk.sl.pane.sets']].filter(Boolean);
const paneBar = () => h('div', { class: 'sl-panes', role: 'group', 'aria-label': t('desk.sl.panes') }, PANES().map(([k, label]) => btn('pane', 'p:' + k, t(label), { 'data-p': k, 'aria-pressed': S.pane === k ? 'true' : 'false' })));

const msgView = () => S.msg && (S.msg.view || [h('p', null, S.msg.text), S.msg.more ? h('p', { class: 'hint' }, S.msg.more) : null,
  h('p', { class: 'row-b' }, h('button', { type: 'button', class: 'key', 'data-act': 'undo', 'data-k': 's-undo' }, t('desk.undo')), S.pane !== 'item' ? btn('pane', 'see', t('desk.sl.see'), { 'data-p': 'item' }) : null, btn('msg-close', 'mc', t('desk.close'), {}))]);

const packsNow = () => (rowsReady() ? [...new Set(S.cat.rows.map((r) => (r.o || {}).p).filter(Boolean))] : []);
const owned = () => { const m = mod('find'); return m ? m.ownedView(S.own, packsNow(), S.ownOpen, S.count) : loading(); };
const loading = () => h('p', { class: 'hint', role: 'status' }, t(S.cat.failed ? 'desk.sl.nodata' : 'desk.sl.loading'));

const tryWhat = () => {
  if (isFil()) return S.tryFor ? t('desk.sl.try.fil', { place: t(S.tryFor.kind === 'weapon' ? 'desk.sl.fil.weapon.n' : 'desk.sl.fil.artifact.n', { n: S.tryFor.index + 1 }) }) : t('desk.sl.try.pickfil');
  const d = worn(S.slot);
  if (S.tryFor && S.tryFor.what === 'augment' && d && d.sockets[S.tryFor.index]) return t('desk.sl.try.aug', { type: d.sockets[S.tryFor.index].type, item: d.item });
  return t('desk.sl.try.item', { slot: slotLabel(S.slot) });
};

function body() {
  const d = doc(), c = S.cat;
  const box = parts.body;
  if (box._pane !== S.pane + (isFil() ? 'f' : '')) {
    box._pane = S.pane + (isFil() ? 'f' : '');
    box.replaceChildren();
    const regions = { item: ['main'], find: ['cmp', 'top', 'own', 'res'], try: ['intro', 'top', 'own', 'go', 'res'], scan: ['own', 'res'], sets: ['own', 'res'] }[S.pane];
    parts.r = {};
    for (const name of regions) { const n = document.createElement('div'); n.className = 'sl-' + name; box.append(n); parts.r[name] = n; }
  }
  const r = parts.r;
  if (r.own) put(r.own, owned());
  if (S.pane === 'item') {
    const fil = isFil() && mod('fil');
    put(r.main, isFil() ? (fil && c.fils && c.sets ? fil.filigreeView(d, S, c) : loading()) : itemView(d, S.slot, S, c));
    chooser();
  } else if (S.pane === 'find') {
    const find = mod('find');
    if (!find || !c.meta || !rowsReady()) { put(r.res, loading()); if (!c.meta) put(r.top, null); return; }
    put(r.cmp, h('p', { class: 'row-b' }, btn('pane', 'cmp', t('desk.sl.compare.these'), { 'data-p': 'try', 'data-again': '1' })));
    put(r.top, find.filtersView(S.f, c.meta, c.rows, S.slot, typesOf(S.slot)));
    results();
  } else if (S.pane === 'try') {
    const item = itemTry();
    const ready = !isFil() || S.tryFor;
    put(r.intro, h('h3', null, tryWhat()));
    put(r.go, h('p', { class: 'row-b' }, ready ? btn('try-run', 'run', t(S.run ? 'desk.sl.run.again' : 'desk.sl.run'), { 'data-nav': '1' }) : null, S.tryFor && !isFil() ? btn('try-items', 'items', t('desk.sl.try.items'), {}) : null));
    const find = mod('find');
    put(r.top, item && find && c.meta && rowsReady() ? tryTop() : null);
    ranked();
  } else if (S.pane === 'scan') {
    const m = mod('runner');
    const results = scanResults();
    put(r.res, m ? m.scanView({ ...S.scan, results, total: S.scan.status === 'run' ? S.scan.total : scanSlots().length, has: S.have }, m.leading(results), d) : loading());
  } else stored();
}
const itemTry = () => !isFil() && !(S.tryFor && S.tryFor.what === 'augment');
const scanResults = () => S.scan.results.map((r) => ({ ...r, stale: r.key !== workKey() }));
const tryTop = () => [mods.find.filtersView(S.f, S.cat.meta, S.cat.rows, S.slot, typesOf(S.slot), { words: false }), mods.find.chipsView(S.f, S.cat.meta.stats, S.level)];

function results() {
  const find = mods.find;
  if (S.pane !== 'find' || !find || !rowsReady()) return;
  const list = find.search(S.cat.rows, S.f, S.cat.meta.stats, S.own);
  put(parts.r.res, find.resultsView(list, S.shown, doc(), S.slot, S.cat.meta, S.level, S.have, [S.cat.rows, S.f, S.own]));
}

function ranked() {
  const m = S.pane === 'try' && mod('runner');
  if (!m) return;
  const run = S.run, node = parts.r.res;
  if (!run) return put(node, isFil() && !S.tryFor ? null : h('p', { class: 'hint' }, t('desk.sl.try.note')));
  if (run.status === 'run') return put(node, m.progress({ label: run.label, seconds: run.seconds, ahead: run.ahead }));
  if (run.status === 'error') return put(node, h('p', { class: 'down', role: 'alert' }, run.error));
  put(node, m.rankView(run.result, { stale: run.key !== workKey(), hidden: run.hidden, left: run.left, out: run.out, caption: run.label, doc: doc(), busy: run.busy, moreError: run.moreError, has: S.have }));
}

function chooser() {
  const node = parts.r.main && parts.r.main.querySelector('.chooser-r');
  if (!node) return;
  const c = S.cat;
  if (S.place) {
    const fil = mods.fil;
    if (!c.filRows || !fil) return;
    const taken = new Set(S.gear[FIL_KEY[S.place.kind]].map((f) => f.name));
    put(node, fil.filResults(fil.filList(c.filRows, S.augQ, taken).filter((f) => S.held(f.n)), S.picks, S.have));
  } else {
    const d = worn(S.slot), s = d && d.sockets[S.socket];
    if (!s) return;
    if (!c.augRows || !c.own || c.own.item !== d.item) return put(node, loading());
    const own = offered(c, d.item, S.socket), mine = new Set(own.map((a) => a.n));          // what the item offers itself is held with it
    const list = chooserList(c.augRows, { type: s.type }, S.augQ, S.level, s.augment, own).filter((a) => mine.has(a.n) || S.held(a.n));
    put(node, chooserResults(list, S.picks, S.augQ, S.mark));
  }
}

function stored() {
  const node = parts.r.res, views = mod('sets');
  if (!views) return put(node, loading());
  const fighting = doc().build.engine.value;
  if (!S.stored || S.stored.fighting !== fighting) {
    const at = S.stored = { fighting, rows: null, failed: false };
    load('gearsets-index.json').then((i) => {
      const found = i.styles.find((x) => x.key === fighting);
      return found ? rowsOf(found.file) : [];
    }).then((rows) => { at.rows = rows; paint(); }, () => { at.failed = true; paint(); });
  }
  const at = S.stored;
  if (at.failed) return put(node, h('p', { class: 'hint' }, t('desk.sl.nodata')));
  if (!at.rows) return put(node, loading());
  if (!at.rows.length) return put(node, h('p', { class: 'hint' }, t('desk.sl.sets.none')));
  const names = namesOf(S.own.list);
  put(node, views.setsView(at.rows, S.level, S.own, S.open, (r) => mods.own?.lacking(r, names, S.have), S.looks && S.looks.key === workKey() ? S.looks.of : {}, S.have));
}

function paint() {
  if (!root || !doc() || root.hidden) return;
  S.gear = ctx.store.gear;
  S.level = doc().build.level || 36;
  if (!slotNames().includes(S.slot)) choose(slotNames().find((n) => n !== 'Filigrees' && worn(n).item) || slotNames()[0]);
  need();
  put(parts.head, headView());
  if (ctx.takeFocus?.()) {
    const title = parts.head.querySelector('h2');
    title.focus({ preventScroll: true });
    if (title.getBoundingClientRect().bottom > innerHeight || title.getBoundingClientRect().top < 0) title.scrollIntoView({ block: 'center' });
  }
  put(parts.nav, paneBar());
  if (S.msg) { if (S.msg.at === undefined) S.msg.at = workKey(); else if (S.msg.at !== workKey()) S.msg = null; }
  put(parts.msg, msgView());
  body();
}

function said(text, more = '') {
  S.msg = { text, more };          // its region is a live one: it is read out as it appears
}

// ---------------------------------------------------------------- try each and scan

const announce = (text) => { const live = document.getElementById('live'); if (live) live.textContent = text; };
function stopRun() {
  if (S.run && S.run.busy) S.run.ctl.abort();
  if (S.run && S.run.status === 'run') { S.run.ctl.abort(); S.run = null; }
}
function stopScan() {
  if (S.scan.status !== 'run') return;
  S.scan.ctl.abort();
  S.scan.status = 'stopped';
}
const scanSlots = () => doc().gear.slots.filter((s) => s.item || (s.slot !== 'Quiver' && !(s.slot === 'Weapon2' && (worn('Weapon1').weapon || {}).handed === 'two-handed'))).map((s) => s.slot);
const tools = () => ({ S, store: ctx.store, root, parts, paint, announce, said, doc, isFil, worn, tryWhat, workKey, typesOf, scanSlots, stopRun, stopScan });
const change = (act) => use('change').then((m) => act(m, tools()));
const runTry = () => use('runner').then((m) => m.runTry(tools()));
const runScan = () => use('runner').then((m) => m.runScan(tools()));


// ---------------------------------------------------------------- events

const focusKey = (k) => root.querySelector(`[data-k="${CSS.escape(k)}"]`)?.focus();

const own = (w, d) => mods.own?.act(tools(), w, d);
const ACT = {
  want(d) { own('want', d); }, 'want-slot'() { own('want-slot'); }, 'want-gear'() { own('want-gear'); }, 'set-want'(d) { own('set-want', d); },
  pane(d) {
    if (d.again) S.run = null;
    S.pane = d.p; S.socket = null; S.place = null; if (d.p !== 'try') stopRun(); if (d.p === 'item' || S.msg?.view) S.msg = null; paint(); if (d.p === 'item') focusKey('s-p:item');
    // the comparison runs at once, with the filters as they are
    if (d.p === 'try' && !S.run && (!isFil() || S.tryFor)) runTry();
    // and so does the first scan
    if (d.p === 'scan' && S.scan.status === 'idle') runScan();
  },
  step(d) { const n = slotNames(); S.keepPane = true; ctx.openSlot(n[(n.indexOf(S.slot) + Number(d.step) + n.length) % n.length]); },
  'msg-close'() { S.msg = null; paint(); focusKey('s-p:' + S.pane); },
  putback() { change((c, k) => c.putBack(k)).then(() => focusKey('s-p:' + S.pane)); },
  more() { S.shown += PAGE; S.picks += PICKS; paint(); },
  'try-item'(d) { change((c, k) => c.tryCatalogue(k, d.name)).then(() => parts.msg.focus()); },
  'aug-open'(d) {
    const i = Number(d.i);
    S.socket = S.socket === i ? null : i; S.place = null; S.augQ = ''; S.picks = PICKS;
    paint();
    if (S.socket !== null) focusKey('augq');
  },
  'aug-put'(d) { const i = S.socket; S.socket = null; change((c, k) => c.putAugment(k, i, d.name)).then(() => focusKey('s-ao:' + i)); },
  'aug-remove'(d) { change((c, k) => c.putAugment(k, Number(d.i), '')); },
  'aug-try'(d) { S.tryFor = { what: 'augment', index: Number(d.i) }; S.pane = 'try'; S.socket = null; runTry().then(() => focusKey('s-stop')); },
  'fil-open'(d) {
    const same = S.place && S.place.kind === d.kind && S.place.index === Number(d.i);
    S.place = same ? null : { kind: d.kind, index: Number(d.i) }; S.socket = null; S.augQ = ''; S.picks = PICKS;
    paint();
    if (S.place) focusKey('filq');
  },
  'fil-put'(d) {
    const { kind, index } = S.place;
    S.place = null;
    change((c, k) => c.putFiligree(k, kind, index, d.name)).then(() => focusKey('s-fo:' + kind + index));
  },
  'fil-remove'(d) { S.place = null; change((c, k) => c.removeFiligree(k, d.kind, Number(d.i))).then(() => focusKey('s-fo:' + d.kind + d.i)); },
  'drop-filter'(d) { ({ own: S.own, f: S.f } = mods.find.without(S.own, S.f, d.f)); keep(); S.shown = PAGE; paint(); focusKey('f:q'); },
  unfilter(d) { S.f[d.f] = d.f === 'max' ? S.level : ''; S.shown = PAGE; paint(); focusKey('s-run'); },
  'price-slot'(d) { use('runner').then((m) => m.repriceSlot(tools(), d.slot)).then(() => focusKey('s-stop')); },
  'fil-try'(d) { S.tryFor = { what: 'filigree', kind: d.kind, index: Number(d.i) }; S.pane = 'try'; S.place = null; runTry().then(() => focusKey('s-stop')); },
  'try-more'() { use('runner').then((m) => m.runMore(tools())).then(() => focusKey('s-more')); },
  'try-run'() { runTry().then(() => focusKey('s-stop')); },
  'try-items'() { stopRun(); S.tryFor = null; S.run = null; paint(); },
  stop() { stopRun(); stopScan(); paint(); focusKey(S.pane === 'scan' ? 's-scan' : 's-run'); },
  scan() { runScan().then(() => focusKey('s-stop')); },
  put(d) { change((c, k) => c.putRanked(k, d.name, d.slot)).then(() => { parts.msg.focus(); paint(); }); },
  'scan-open'(d) { S.pane = 'try'; S.keepPane = d.slot !== S.slot; ctx.openSlot(d.slot); },
  'set-open'(d) { S.open = S.open === d.id ? '' : d.id; paint(); },
  'set-look'(d) { change((c, k) => c.lookSet(k, d.id)).then(() => focusKey('s-look:' + d.id)); },
  'set-put'(d) { change((c, k) => c.putSet(k, d.id)).then(() => parts.msg.focus()); },
};

function keep() { writeStore('bench.own', S.own, tab); }

function onClick(e) {
  const b = e.target.closest('button[data-s]');
  if (b && ACT[b.dataset.s]) ACT[b.dataset.s](b.dataset);
}
function onInput(e) {
  const d = e.target.dataset, v = e.target.value;
  if (d.s === 'f' && e.target.type !== 'select-one') {
    const k = d.f;
    S.f[k] = k === 'min' || k === 'max' ? (v === '' ? (k === 'min' ? 0 : S.level) : Number(v)) : v;
    S.shown = PAGE;
    results();
    if (S.cat.meta && rowsReady()) seen(parts.r.top, S.pane === 'find' ? mods.find.filtersView(S.f, S.cat.meta, S.cat.rows, S.slot, typesOf(S.slot)) : tryTop());
  } else if (d.s === 'aug-q' || d.s === 'fil-q') {
    S.augQ = v; S.picks = PICKS;
    seen(parts.r.main, isFil() ? mods.fil.filigreeView(doc(), S, S.cat) : itemView(doc(), S.slot, S, S.cat));
    chooser();
  } else if (d.s === 'own-list') {
    S.own = { ...S.own, list: v };
    keep(); results();
    seen(parts.r.own, mods.find.ownedView(S.own, packsNow(), S.ownOpen, S.count));
  }
}
function onChange(e) {
  const d = e.target.dataset, v = e.target.value;
  if (d.s === 'slot') { S.keepPane = true; ctx.openSlot(v); }
  else if (d.s === 'f' && e.target.type === 'select-one') { S.f[d.f] = v; S.shown = PAGE; paint(); }
  else if (d.s === 'own') { S.own = { ...S.own, [d.o]: e.target.checked }; keep(); paint(); }
  else if (d.s === 'own-pack') { S.own = { ...S.own, packs: e.target.checked ? [...S.own.packs, d.pack] : S.own.packs.filter((p) => p !== d.pack) }; keep(); paint(); }
  else if (d.s === 'aug-level') change((c, k) => c.putLevel(k, Number(d.i), v === '' ? null : Number(v)));
  else if (d.s === 'fil-rare') change((c, k) => c.rareFiligree(k, d.kind, Number(d.i), e.target.checked));
}

// Arrows, Escape (a step back), Enter in a search field (first result).
function onKey(e) {
  const nav = [...root.querySelectorAll('[data-nav], input[type=search]')];
  const at = nav.indexOf(e.target);
  const field = e.target.matches('input, textarea, select');
  if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && at >= 0) {
    const next = nav[at + (e.key === 'ArrowDown' ? 1 : -1)];
    e.preventDefault();
    if (next) { next.focus(); next.scrollIntoView({ block: 'nearest' }); }
  } else if (e.key === 'Enter' && e.target.matches('input[type=search], input[type=text], input[type=number]')) {
    e.preventDefault();
    const first = root.querySelector('.chooser-r [data-nav], .sl-res [data-nav]');
    if (first) first.focus();
  } else if (e.key === 'Escape') {
    if (S.socket !== null || S.place) {
      const back = S.place ? 's-fo:' + S.place.kind + S.place.index : 's-ao:' + S.socket;
      S.socket = null; S.place = null; paint(); focusKey(back);
    } else if (field && e.target.type === 'search' && e.target.value) return;            // the field clears itself
    else if (S.pane !== 'item') ACT.pane({ p: 'item' });
    else ctx.closeSlot();
    e.preventDefault(); e.stopPropagation();
  }
}

function onSlash(e) {
  if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || !root.isConnected || !root.offsetParent || e.target.matches('input, textarea, select') || !doc()) return;
  e.preventDefault();
  if (isFil()) {
    S.pane = 'item';
    if (!S.place) S.place = { kind: 'weapon', index: S.gear.weapon_filigrees.length < doc().gear.filigree_limits.weapon ? S.gear.weapon_filigrees.length : 0 };
    paint(); focusKey('filq');
  } else if (S.pane === 'item' && S.socket !== null) focusKey('augq');
  else {
    S.pane = 'find'; paint();
    const go = (tries) => { const i = root.querySelector('[data-k="f:q"]'); if (i) i.focus(); else if (tries) setTimeout(() => go(tries - 1), 150); };
    go(20);
  }
}

registerTab({
  key: 'slot', label: 'desk.tab.slot',
  mount(node, context) {
    ctx = context; root = node;
    parts = { r: {} };
    for (const name of ['head', 'nav', 'msg', 'body']) { const n = document.createElement('div'); n.className = 'sl-' + name; node.append(n); parts[name] = n; }
    parts.msg.tabIndex = -1;
    parts.msg.setAttribute('role', 'status');
    node.addEventListener('click', onClick);
    node.addEventListener('input', onInput);
    node.addEventListener('change', onChange);
    node.addEventListener('keydown', onKey);
    node.addEventListener('submit', (e) => e.preventDefault());
    node.addEventListener('toggle', (e) => { if (e.target.classList.contains('owned')) S.ownOpen = e.target.open; }, true);
    document.addEventListener('keydown', onSlash);
    use('own').then((m) => m.watch(S, paint));
    this.ready = false;
    words.then(() => { this.ready = true; this.update(ctx); }, () => { node.textContent = t('desk.err.network'); });
  },
  update(context) {
    ctx = context;
    if (!this.ready || !ctx.doc) return;
    if (ctx.selected && ctx.selected !== this.seen) { this.seen = ctx.selected; choose(ctx.selected); }
    queueMicrotask(paint);
  },
});
