// The Compare tab: a second build beside the first one, both priced under the same conditions. Figures and differences
// only. See ../README.md "Places".
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h } from '../ui.js';
import { loadStyle, loadWords } from '../place.js';
import { fullConditions, stable } from '../address.js';
import { cleanWork } from '../encode.js';
import { keyOf } from '../session.js';
import { conditionsSummary } from '../head.js';
import { readFile } from '../open.js';
import { patient, treeNames } from '../text/index.js';
import { load as loadData } from '../../data/load.js';
import { loadSamples } from '../../samples.js';
import { getKbIndex } from '../../api.js';
import { library } from '../../builds/store.js';
import { compareBuilds } from './diff.js';

loadStyle(new URL('compare.css', import.meta.url));
const words = Promise.all([loadWords('compare'), loadWords('text')]);
const SHOWN = 10;

// ---------------------------------------------------------------- pure views

const key = (act, label, extra = {}) => h('button', { type: 'button', class: 'key', 'data-cp': act, 'data-k': 'cp:' + act + (extra['data-id'] ? ':' + extra['data-id'] : ''), ...extra }, label);
const line = (text, cls = 'cp-said') => h('p', { class: cls }, text);

// columns: the heads after the first; each cell carries its head, for the narrow layout
function table(caption, rows, heads, cells) {
  return h('table', { class: 'cp-t' }, h('caption', { class: 'vh' }, caption),
    h('thead', null, h('tr', null, h('th', { scope: 'col' }, caption), heads.map((x) => h('th', { scope: 'col' }, x)))),
    h('tbody', null, rows.map((r) => h('tr', null, h('th', { scope: 'row' }, r.what), cells(r).map(([value, cls], i) => h('td', { class: cls || false, 'data-label': heads[i] }, value))))));
}
const part = (id, title, ...body) => h('section', { class: 'cp-part', 'aria-labelledby': 'cp-' + id }, h('h3', { id: 'cp-' + id }, title), body);

function lists(a, b, heads) {
  return h('div', { class: 'cp-two' }, [a, b].map((list, i) => h('div', null, h('h4', null, t('desk.cp.only', { name: heads[i] })),
    list.length ? h('ul', null, list.map((x) => h('li', null, x))) : line(t('desk.cp.none')))));
}

/** The comparison as nodes. names: [first build's name, second's]; d: compareBuilds(); open: the unfolded parts. */
export function comparisonView(d, names, open = new Set()) {
  const heads = [t('desk.cp.first'), t('desk.cp.second')];
  const two = (r) => [[r.a], [r.b]];
  const three = (r) => [[r.a, 'n'], [r.b, 'n'], [r.diff, 'n cp-' + r.dir]];
  const diffHeads = [...heads, t('desk.cp.difference')];
  const fold = (id, summary, ...body) => h('details', { open: open.has(id), 'data-fold': id }, h('summary', { 'data-k': 'cp:fold:' + id }, summary), body);
  const counted = (id, title, n, same, body) => part(id, title, n ? fold(id, t(n === 1 ? 'desk.cp.n.one' : 'desk.cp.n', { n }), body) : line(same));
  return [
    part('figures', t('desk.cp.figures'), line(t('desk.cp.difference.note')), table(t('desk.cp.figure'), d.figures, diffHeads, three)),
    part('damage', t('desk.cp.damage'), table(t('desk.cp.source'), d.damage, diffHeads, three)),
    part('gear', t('desk.cp.gear'), d.gear.length ? table(t('desk.cp.slot'), d.gear, heads, two) : line(t('desk.cp.same.gear'))),
    part('sets', t('desk.cp.sets'), d.sets.length ? table(t('desk.cp.set'), d.sets, heads, two) : line(t('desk.cp.same.sets'))),
    part('filigrees', t('desk.cp.filigrees'), d.filigrees.a.length || d.filigrees.b.length ? lists(d.filigrees.a, d.filigrees.b, names) : line(t('desk.cp.same.filigrees'))),
    d.character === null ? line(t('desk.cp.nochar'), 'cp-said cp-warn') : [
      counted('character', t('desk.cp.character'), d.character.length, t('desk.cp.same.character'), table(t('desk.cp.what'), d.character, heads, two)),
      counted('feats', t('desk.cp.feats'), d.feats.a.length + d.feats.b.length, t('desk.cp.same.feats'), lists(d.feats.a, d.feats.b, names)),
      part('trees', t('desk.cp.trees'), d.trees.length ? d.trees.map((x) => fold('tree:' + x.tree, t('desk.cp.tree', { tree: x.tree, a: x.a, b: x.b }),
        table(t('desk.cp.element'), x.rows, heads, two))) : line(t('desk.cp.same.trees'))),
    ],
  ];
}

const KINDS = ['mine', 'library', 'example', 'file'];
const fold = (s) => String(s || '').toLowerCase();
export function matching(rows, query) {
  const q = fold(query).split(/\s+/).filter(Boolean);
  return rows.filter((r) => { const text = fold([r.name, r.race, r.split, r.author].join(' ')); return q.every((w) => text.includes(w)); });
}

/** Where the second build comes from. s: {kind, lists: {mine, library, example}, query, error}; a list is null while read, false when it cannot be. */
export function chooserView(s) {
  const list = s.lists[s.kind];
  const pick = (id, label, sub) => h('li', null, key('pick', [h('span', null, label), sub ? h('small', null, sub) : null], { 'data-id': id }));
  let body;
  if (s.kind === 'file') {
    body = h('label', { class: 'cp-file' }, t('desk.cp.file'), h('input', { type: 'file', accept: '.DDOBuild,.ddobuild', 'data-cp': 'file', 'data-k': 'cp:file' }));
  } else if (!list) body = line(t(list === false ? 'desk.cp.nolist' : 'desk.computing'));
  else if (s.kind === 'mine') {
    body = list.length ? h('ul', { class: 'cp-list' }, list.map((m) => pick(m.id, m.name, [m.figures.race, m.figures.classes].filter(Boolean).join(', ')))) : line(t('desk.cp.nomine'));
  } else if (s.kind === 'example') body = h('ul', { class: 'cp-list' }, list.map((x) => pick(x.id, x.label)));
  else {
    const found = matching(list, s.query);
    body = [h('label', { class: 'cp-file' }, t('desk.cp.search'), h('input', { type: 'search', value: s.query, autocomplete: 'off', 'data-cp': 'query', 'data-k': 'cp:query' })),
      line(t('desk.cp.found', { n: found.length, shown: Math.min(SHOWN, found.length) })),
      h('ul', { class: 'cp-list' }, found.slice(0, SHOWN).map((r) => pick(r.id, r.name, [r.race, r.split, r.author].filter(Boolean).join(', '))))];
  }
  return h('section', { class: 'cp-choose', 'aria-labelledby': 'cp-choose' }, h('h3', { id: 'cp-choose' }, t('desk.cp.choose')),
    h('div', { class: 'cp-keys', role: 'group', 'aria-label': t('desk.cp.from') }, KINDS.map((k) => key('kind', t('desk.cp.kind.' + k), { 'data-id': k, 'aria-pressed': String(k === s.kind) }))),
    s.error ? h('p', { class: 'open-error', role: 'alert' }, s.error) : null, body);
}

const said = (b) => [b.race, b.classes.map((c) => c.name + ' ' + c.levels).join(' / '), t('verdict.level', { level: b.level })].join(', ');

// ---------------------------------------------------------------- the tab

const s = { kind: 'mine', query: '', error: '', choosing: false, open: new Set(), lists: { mine: null, library: null, example: null }, price: null, chars: null };
let tab = null, ctx = null;

const nameOfBuild = (b) => (b && b.name) || t('desk.unnamed');
const secondName = () => ctx.store.other.name || (s.price && s.price.doc && nameOfBuild(s.price.doc.build)) || t('desk.cp.second');
const refusal = (e) => (e && ['bad_request', 'input_rejected', 'unsupported_engine', 'not_found', 'gone'].includes(e.code) && e.message ? [e.message, e.fix].filter(Boolean).join(' ')
  : t(e && e.code === 'network' ? 'desk.err.network' : 'desk.err.other'));

// the search field is drawn anew with the list: its caret goes back where it was
const paint = () => {
  if (!tab || tab.node.hidden) return;
  const at = tab.node.querySelector('[data-cp="query"]');
  const caret = at && at === document.activeElement ? at.selectionStart : null;
  tab.update(ctx);
  if (caret !== null) tab.node.querySelector('[data-cp="query"]')?.setSelectionRange(caret, caret);
};

function readList(kind) {
  if (kind === 'file' || s.lists[kind] !== null || s.reading === kind) return;
  s.reading = kind;
  const site = (ctx.service && ctx.service.site) || {};
  const read = kind === 'mine' ? library.list()
    : kind === 'library' ? getKbIndex(site.kbBase ? { base: site.kbBase } : {}).then((d) => d.builds.filter((r) => /^[0-9a-f]{8}$/.test(r.id)))
      : loadSamples().then((l) => l.filter((x) => x.source && /^sample-\d$/.test(x.id)).map((x) => ({ id: x.id, label: t('start.ex.' + x.id.slice(7)) })));
  read.then((l) => { s.lists[kind] = l; }, () => { s.lists[kind] = false; }).then(() => {
    s.reading = '';
    // nothing kept yet: the library is where a second build is found
    if (kind === 'mine' && !s.picked && s.lists.mine && !s.lists.mine.length) s.kind = 'library';
    paint();
  });
}

function set(source, over) {
  s.error = ''; s.choosing = false; s.price = null; s.chars = null;
  ctx.store.setOther(source, over);
  ctx.say(t('desk.cp.said.chosen'));
  paint();
  // the key that was pressed is gone: the reader goes on from the result
  if (source) tab.node.querySelector('[data-k="cp:second"]')?.focus();
}

async function chooseKept(id) {
  const record = await library.get(id);
  const work = record && cleanWork(record.work);
  if (!work) { s.error = t('desk.cp.gone'); paint(); return; }
  set(record.source, { name: record.name, gear: work.gear, character: work.character, engine: work.engine, pick: work.pick });
}

function choose(id) {
  if (s.kind === 'mine') chooseKept(id).catch(() => { s.error = t('desk.cp.gone'); paint(); });
  else if (s.kind === 'library') { const r = s.lists.library.find((x) => x.id === id); set({ kind: 'library', id }, { name: r && r.name }); } else set({ kind: 'example', id }, {});
}

async function takeFile(file) {
  if (!file) return;
  if (ctx.service && ctx.service.passes) ctx.service.passes.get().catch(() => {});
  const out = await readFile(file);
  if (!out.ok) { s.error = out.text; paint(); return; }
  set({ kind: 'file', id: '', name: file.name, bytes: out.bytes }, { name: '' });
}

// one build of the two becomes the one on screen, with its own changes
const workOf = (w, gearOnly) => ({ gear: w.gear, character: w.character, engine: w.engine, pick: w.pick || null, ...gearOnly });
function openSecond(swap) {
  const { store, doc } = ctx;
  const o = store.other, cur = store.source;
  const conditions = { ...store.work.conditions, toggles: {} };
  const work = workOf(o, { conditions });
  const resume = { work, versions: [], pin: 'A' };
  if (swap) {
    work.other = { id: keyOf(cur), name: nameOfBuild(doc.build), ...workOf(store.work) };
    resume.other = cur;
  }
  s.price = null; s.chars = null;
  ctx.open(o.source, { resume, pick: work.pick });
}

// The state document of the second build, asked again when what it depends on changes.
function price() {
  const { store } = ctx;
  const next = stable({ o: store.work.other, c: { ...store.work.conditions, toggles: null } });
  if (s.price && s.price.key === next) return s.price;
  const mine = s.price = { key: next, status: 'wait', doc: null };
  s.chars = null;
  store.priceOther().then((doc) => { if (doc) Object.assign(mine, { status: 'ok', doc }); else s.price = null; },
    (e) => { if (e && e.name === 'AbortError') s.price = null; else Object.assign(mine, { status: 'failed', error: e }); }).then(() => { if (s.price === mine || !s.price) paint(); });
  return mine;
}

async function otherCharacter(o) {
  const source = o.source;
  const known = o.character || source.character;
  if (known) return known;
  const engine = o.engine || source.engine;
  const request = { view: 'character', build: { kind: source.kind, id: source.id || '', ...(o.pick && (source.kind === 'file' || source.kind === 'example') ? { pick: o.pick } : {}) },
    gear: null, conditions: fullConditions({}), ...(engine ? { engine } : {}) };
  return (await patient(() => ctx.service.client.send(request, source.bytes || null, {}))).value;
}
async function firstCharacter() {
  const { store } = ctx;
  const known = store.work.character || store.characterBase;
  if (known) return known;
  const value = (await patient(() => store.query('character'))).value;
  if (!store.work.character) store.setCharacterBase(value);
  return value;
}
// Both characters and the names of their tree elements; a character that cannot be read is null.
function characters() {
  const { store } = ctx;
  const o = store.other;
  const next = stable({ s: keyOf(store.source), c: store.work.character, p: store.work.pick || null, o: store.work.other });
  if (s.chars && s.chars.key === next) return s.chars;
  const mine = s.chars = { key: next, status: 'wait' };
  (async () => {
    // one after the other: the server takes one request of a visitor at a time
    const a = await firstCharacter().catch(() => null), b = await otherCharacter(o).catch(() => null);
    Object.assign(mine, { a, b, names: await treeNames([a, b], loadData).catch(() => ({})), status: 'ok' });
  })().then(() => { if (s.chars === mine) paint(); });
  return mine;
}

function view() {
  const { store, doc } = ctx;
  const o = store.other;
  if (!o) { readList(s.kind); return [line(t('desk.cp.intro')), chooserView(s)]; }
  const p = price();
  const names = [nameOfBuild(doc.build), secondName()];
  const head = h('div', { class: 'cp-head' },
    [[t('desk.cp.first'), names[0], doc.build], [t('desk.cp.second'), names[1], p.doc && p.doc.build]].map(([which, name, b], i) => h('div', null,
      i ? h('h3', { class: 'cp-which', tabindex: '-1', 'data-k': 'cp:second' }, which) : h('p', { class: 'cp-which' }, which), h('p', { class: 'cp-name' }, name), b ? h('p', { class: 'cp-said' }, said(b)) : null)),
    h('div', { class: 'cp-keys' }, key('swap', t('desk.cp.swap'), { disabled: p.status !== 'ok' }), key('open', t('desk.cp.open'), { disabled: p.status !== 'ok' }),
      key('again', t('desk.cp.again'), { 'aria-expanded': String(s.choosing) }), key('stop', t('desk.cp.stop'))));
  const out = [head];
  if (s.choosing) { readList(s.kind); return [...out, chooserView(s)]; }         // the former result is not left standing
  if (p.status === 'failed') return [...out, h('p', { class: 'open-error', role: 'alert' }, refusal(p.error)), key('retry', t('desk.retry'))];
  if (p.status !== 'ok' || store.status !== 'idle') return [...out, h('p', { class: 'cp-said', role: 'status' }, t('desk.computing'))];
  const c = characters();
  if (c.status !== 'ok') return [...out, h('p', { class: 'cp-said', role: 'status' }, t('desk.computing'))];
  const toggles = Object.keys(store.work.conditions.toggles || {}).length;
  out.push(line(t('desk.cp.same', { conditions: conditionsSummary(doc, store.work, store.source.opened) }) + (toggles ? ' ' + t('desk.cp.toggles') : '')),
    comparisonView(compareBuilds({ doc, character: c.a }, { doc: p.doc, character: c.b }, c.names), names, s.open));
  return out;
}

function wire(node) {
  node.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-cp]');
    if (!b) return;
    const act = b.dataset.cp, id = b.dataset.id;
    if (act === 'kind') { s.kind = id; s.picked = true; s.error = ''; if (s.lists[id] === false) s.lists[id] = null; paint(); } else if (act === 'pick') choose(id);
    else if (act === 'again') { s.choosing = !s.choosing; if (s.choosing) s.lists.mine = null; paint(); }
    else if (act === 'stop') set(null);
    else if (act === 'swap') openSecond(true);
    else if (act === 'open') openSecond(false);
    else if (act === 'retry') { s.price = null; paint(); }
  });
  // toggle does not bubble
  node.addEventListener('toggle', (e) => { const id = e.target.dataset.fold; if (id) { if (e.target.open) s.open.add(id); else s.open.delete(id); } }, true);
  node.addEventListener('change', (e) => { if (e.target.dataset.cp === 'file') { takeFile(e.target.files[0]); e.target.value = ''; } });
  node.addEventListener('input', (e) => { if (e.target.dataset.cp === 'query') { s.query = e.target.value; paint(); } });
}

registerTab({
  key: 'compare', label: 'desk.tab.compare',
  mount(node, context) {
    this.node = node;
    tab = this;
    wire(node);
    this.update(context);
    words.then(() => { this.ready = true; this.update(context); }, () => { node.textContent = context.t('desk.err.network'); });
  },
  update(context) {
    ctx = context;
    if (!this.ready || !ctx.doc) { ctx.render(this.node, h('p', { class: 'cp-said', role: 'status' }, t('desk.opening'))); return; }
    ctx.render(this.node, h('div', { class: 'cp' }, view()));
  },
});
