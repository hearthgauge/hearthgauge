// The start page (/): open a build on the workbench (a file, the library, an example) and one small piece of the
// workbench on an example: two stored documents one item apart (start_demo.json), drawn with the workbench's own
// strips and gauge. A file is not sent from here: the tab hands it to /bench.
import { bootChrome } from './chrome.js';
import { extendDictionary, t } from './i18n.js';
import { h, toDOM } from './vdom.js';
import { createShelf, keyOf } from './desk/session.js';
import { EMPTY_WORK } from './desk/address.js';
import { encodeChanges } from './desk/encode.js';
import { readFile } from './desk/open.js';
import { PIVOT, angle, arc, gaugeShell, niceScale, scaleMarks } from './desk/gauge.js';
import { strip, stripList } from './desk/strips.js';
import { mark, slotLabel, stateWord } from './desk/ui.js';
import * as fmt from './desk/format.js';

// Addresses of the former result view of this page: the same build is on the workbench.
export function movedTo(search, hash) {
  const id = new URLSearchParams(search || '').get('example');
  if (id && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(id)) return '/bench?example=' + encodeURIComponent(id);
  return hash === '#result' ? '/bench' : null;
}

// Leaves a chosen file for /bench, apart from the build the tab already has: that one is replaced only once the
// server has read this file. What was already done on the same file stays. False when the browser does not keep it.
export function handOff(shelf, name, bytes) {
  const source = { kind: 'file', id: '', name, bytes };
  const held = shelf.recall(keyOf(source));
  return shelf.offer({ source, work: (held && held.work) || EMPTY_WORK, versions: (held && held.versions) || [], pin: (held && held.pin) || 'A' });
}

// ---------------------------------------------------------------- the piece of the workbench

export const demoHref = (demo, side) => {
  const v = side === 'b' ? encodeChanges({ gear: demo.b.gear.value, conditions: {}, engine: null }, demo.a.gear.value) : '';
  return '/bench?example=' + encodeURIComponent(demo.example) + (v ? '&v=' + v : '');
};

const FIGS = { ehp_phys: 'desk.fig.ehp_phys', ehp_mag: 'desk.fig.ehp_mag', hp: 'desk.fig.hp', prr: 'desk.fig.prr', melee_power: 'desk.fig.melee_power', doublestrike: 'desk.fig.doublestrike' };
// What moved from A to the version shown, figure by figure.
export function movedFigures(demo, side) {
  if (side === 'a') return [];
  return demo.b.figures.map((f) => {
    const old = demo.a.figures.find((x) => x.key === f.key);
    const c = old && fmt.change(f.value, old.value, { unit: f.unit });
    return c && c.dir !== 'same' ? { label: t(FIGS[f.key] || f.label, { skull: demo.b.defence.skull }), text: c.text, dir: c.dir } : null;
  }).filter(Boolean);
}

export function demoReadout(demo, side) {
  const total = demo[side].damage.total;
  const c = side === 'b' ? fmt.change(total.value, demo.a.damage.total.value, { kind: 'dps' }) : null;
  return h('div', { class: 'dps-box' },
    h('p', { class: 'dps' }, h('span', { class: 'dps-l' }, t('desk.dps')), h('span', { class: 'dps-v' }, fmt.dps(total.value))),
    h('p', { class: 'dps-r' }, fmt.range(total.lo, total.hi), ' ', h('span', { class: 'ev' }, fmt.evidence(total.evidence))),
    h('p', { class: 'dps-d ' + (c ? c.dir : '') }, c ? t('desk.since', { change: c.text, label: 'A' }) : t('desk.asopened')));
}

export function demoChoice(demo, side) {
  const item = (s) => demo[s].gear.slots.find((x) => x.slot === demo.slot).item;
  return h('div', { class: 'choice-item', role: 'group', 'aria-label': t('start.demo.choice', { slot: slotLabel(demo.slot) }) },
    h('span', { class: 'choice-slot', 'aria-hidden': 'true' }, slotLabel(demo.slot)),
    ['a', 'b'].map((s) => h('button', { type: 'button', class: 'key', 'data-side': s, 'aria-pressed': s === side ? 'true' : 'false' }, h('b', null, s.toUpperCase()), ' ', item(s))));
}

// What differs between the two items and why the needle moves, from the two stored documents.
export function demoWhy(demo) {
  const item = (s) => demo[s].gear.slots.find((x) => x.slot === demo.slot).item;
  const up = (key) => fmt.short(demo.why[key][1] - demo.why[key][0]);
  return h('p', { class: 'why' }, t('start.demo.why', { a: item('a'), b: item('b'), ds: up('doublestrike'), fb: up('fort_bypass') }));
}

export function demoStrips(demo, side, selected) {
  const doc = demo[side];
  const list = stripList(doc);
  return h('ul', { class: 'strips' }, demo.shown.map((name, i) => strip(list.find((s) => s.slot === name),
    { slots: { status: 'ok', data: doc.slots }, doc, selected, pinned: side === 'b' ? demo.a : null, index: i })));
}

export function demoLines(demo, side, slot) {
  const s = demo[side].gear.slots.find((x) => x.slot === slot);
  return h('div', { class: 'slot-lines' }, h('h3', null, s.item),
    h('ul', null, s.lines.map((l) => h('li', { class: 'l-' + l.state }, mark(l.state), h('span', { class: 'l-t' }, l.text),
      h('span', { class: 'l-s' }, l.state === 'beaten' && l.by ? t('start.demo.beaten', { by: l.by }) : stateWord(l.state))))));
}

function mountDemo(root, demo) {
  let side = 'b', selected = demo.slot;          // the change is on the desk from the start, the thin needle shows where it was
  const svg = toDOM(gaugeShell());
  const q = (s) => svg.querySelector(s);
  const scale = niceScale(demo.a.damage.total.hi, demo.b.damage.total.hi);
  q('.marks').replaceChildren(...scaleMarks(scale).map((n) => toDOM(n, document, true)));
  const turn = (node, v) => node.setAttribute('transform', `rotate(${angle(v, scale.max).toFixed(3)} ${PIVOT.x} ${PIVOT.y})`);
  turn(q('.ghost'), demo.a.damage.total.value);
  const part = (id) => root.querySelector('#demo-' + id);
  const put = (id, node) => part(id).replaceChildren(toDOM(node));
  part('gauge').replaceChildren(svg);
  function paint() {
    const total = demo[side].damage.total;
    turn(q('.needle'), total.value);
    q('.band').setAttribute('d', arc(angle(total.lo, scale.max), angle(total.hi, scale.max), 89));
    q('.ghost').classList.toggle('off', side === 'a');
    svg.setAttribute('aria-label', t('desk.gauge', { value: fmt.dps(total.value), lo: fmt.dps(total.lo), hi: fmt.dps(total.hi) }));
    put('readout', demoReadout(demo, side));
    const focus = document.activeElement && root.contains(document.activeElement) ? document.activeElement.closest('[data-side], [data-open]') : null;
    const again = focus && (focus.dataset.side ? `[data-side="${focus.dataset.side}"]` : `[data-open="${focus.dataset.open}"]`);
    put('choice', demoChoice(demo, side));
    const moved = movedFigures(demo, side);
    put('moved', h('div', null, demoWhy(demo), moved.length ? h('ul', { class: 'moved' }, moved.map((m) => h('li', null, h('span', null, m.label), h('b', { class: m.dir }, m.text))))
      : h('p', { class: 'hint' }, t('start.demo.try'))));
    put('strips', demoStrips(demo, side, selected));
    put('lines', demoLines(demo, side, selected));
    for (const b of root.querySelectorAll('#demo-strips [data-open]')) b.setAttribute('aria-pressed', b.dataset.open === selected ? 'true' : 'false');
    part('open').setAttribute('href', demoHref(demo, side));
    part('open').textContent = t(side === 'b' ? 'start.demo.open.b' : 'start.demo.open.a');
    if (again) root.querySelector(again)?.focus({ preventScroll: true });
  }
  root.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-side], button[data-open]');
    if (!b) return;
    if (b.dataset.side) { side = b.dataset.side; selected = demo.slot; } else selected = b.dataset.open;
    paint();
    part('say').textContent = b.dataset.side ? t('desk.say', { value: fmt.dps(demo[side].damage.total.value) }) : '';
  });
  root.hidden = false;
  paint();
}

// ---------------------------------------------------------------- the library, as you type

const SHOWN = 6;

function rowList(rows, { styles, facts, lib }) {
  return h('ul', { class: 'found' }, rows.map((row) => {
    const open = lib.canOpen(row);
    const level = facts[row.id] && facts[row.id].level !== 36 && facts[row.id].level;
    return h('li', null, h('a', { href: open ? lib.benchHref(row) : '/build/' + encodeURIComponent(row.id) },
      h('span', { class: 'found-name' }, row.name),
      h('span', { class: 'found-sub' }, [lib.styleText(row), level ? t('start.level', { n: level }) : '', row.split, open ? (row.figures ? '' : t('lib.unplaced')) : lib.whyNot(row)].filter(Boolean).join(' · ')),
      lib.miniNode(row, styles)));
  }));
}

// The newest library builds whose file we hold: each opens on the workbench. The style sheet says how many are shown.
export const newest = (builds, lib, n = 12) => builds.filter((r) => lib.canOpen(r)).sort((a, b) => String(b.created || '').localeCompare(String(a.created || '')) || a.id.localeCompare(b.id)).slice(0, n);

export function foundView(rows, total, q, d) {
  if (!total) return h('p', { class: 'hint' }, t('lib.none'));
  return [
    rowList(rows, d),
    h('p', null, h('a', { class: 'link', href: '/kb?q=' + encodeURIComponent(q) }, t(total === 1 ? 'start.find.one' : 'start.find.all', { n: total }))),
  ];
}

function wireFind(site) {
  const input = document.getElementById('find-input');
  const out = document.getElementById('found');
  let ready = null, timer = 0;
  const load = () => (ready || (ready = Promise.all([import('./api.js'), import('./library_search.js'), import('./library_row.js')]).then(async ([api, search, lib]) => {
    const base = { base: site.kbBase || undefined };
    const [doc, styles, facts] = await Promise.all([api.getKbIndex(base), api.getKbStyles(base).catch(() => null), lib.loadFacts()]);
    return { search, lib, facts, styles, builds: doc.builds, index: search.createIndex(doc.builds, { kind: 'builds' }) };
  }).catch((e) => { ready = null; throw e; })));
  const run = async () => {
    const q = input.value.slice(0, 120).trim();
    if (!q) { out.replaceChildren(); return; }
    let d;
    try { d = await load(); } catch (e) { out.replaceChildren(toDOM(h('p', { class: 'hint' }, t('kb.error')))); return; }
    if (input.value.slice(0, 120).trim() !== q) return;
    const found = d.search.search(d.index, { text: q, filters: {} });
    out.replaceChildren(...[foundView(found.rows.slice(0, SHOWN), found.total, q, d)].flat().map((n) => toDOM(n)));
  };
  input.addEventListener('focus', () => { load().catch(() => {}); }, { once: true });
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(run, 80); });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { const a = out.querySelector('a'); if (a) { e.preventDefault(); a.focus(); } }
    if (e.key === 'Escape') { input.value = ''; out.replaceChildren(); }
  });
  out.addEventListener('keydown', (e) => {
    const list = [...out.querySelectorAll('a')];
    const i = list.indexOf(e.target);
    if (i < 0 || (e.key !== 'ArrowDown' && e.key !== 'ArrowUp')) return;
    e.preventDefault();
    (list[i + (e.key === 'ArrowDown' ? 1 : -1)] || input).focus();
  });
  if (input.value) run();
  load().then((d) => {
    const rows = newest(d.builds, d.lib);
    if (!rows.length) return;
    document.getElementById('newest-list').replaceChildren(toDOM(rowList(rows, d)));
    document.getElementById('newest').hidden = false;
  }).catch(() => { /* the library did not load: the search says so when used */ });
}

// ---------------------------------------------------------------- from nothing

// The way of fighting offered first when a class is chosen; any can be picked.
export const STYLE_OF = { Alchemist: 'caster', 'Arcane Trickster': 'caster', Artificer: 'repeater', Bard: 'melee-swf', 'Blight Caster': 'caster', Cleric: 'caster',
  'Dark Apostate': 'caster', 'Dark Hunter': 'bow', Druid: 'caster', 'Favored Soul': 'caster', Monk: 'handwraps', Ranger: 'bow', Rogue: 'melee-twf', 'Sacred Fist': 'handwraps',
  Sorcerer: 'caster', Stormsinger: 'caster', Warlock: 'warlock-eb', 'Acolyte of the Skin': 'warlock-eb', 'Wild Mage': 'caster', Wizard: 'caster' };
const NOT_CLASSES = new Set(['Epic', 'Legendary']);

// The names of the game data, from the same files the Game data page reads. Without them the form keeps its one choice.
export async function raceAndClassNames(fetchImpl = globalThis.fetch) {
  const names = async (file) => {
    const res = await fetchImpl(new URL('../data/' + file, import.meta.url));
    if (!res.ok) throw new Error('data');
    return (await res.json()).rows.map((r) => r.n).filter((n) => !NOT_CLASSES.has(n));
  };
  const [races, classes] = await Promise.all([names('ref-races.json'), names('ref-classes.json')]);
  return { races, classes };
}

function wireScratch() {
  const box = document.getElementById('scratch');
  if (!box) return;
  const form = box.querySelector('form');
  const { race, class: cls, style } = form.elements;
  let filled = false;
  const fill = async () => {
    if (filled || !box.open) return;
    filled = true;
    try {
      const names = await raceAndClassNames();
      for (const [select, list] of [[race, names.races], [cls, names.classes]]) {
        const now = select.value;
        select.replaceChildren(...list.map((n) => toDOM(h('option', { selected: n === now }, n))));
      }
    } catch (e) { filled = false; }
  };
  box.addEventListener('toggle', fill);
  cls.addEventListener('change', () => { style.value = STYLE_OF[cls.value] || 'melee-thf'; });
  if (location.hash === '#new') { box.open = true; box.querySelector('summary').focus(); }
}

// ---------------------------------------------------------------- the file

function wireFile(ready) {
  const zone = document.getElementById('dropzone');
  const input = document.getElementById('file-input');
  const status = document.getElementById('open-status');
  const shelf = createShelf((() => { try { return globalThis.sessionStorage; } catch (e) { return undefined; } })());
  const take = async (file) => {
    if (!file) return;
    await ready;
    status.className = '';
    status.textContent = t('drop.reading');
    const out = await readFile(file);
    if (!out.ok) { status.className = 'open-error'; status.textContent = out.text; return; }
    if (handOff(shelf, file.name, out.bytes)) { status.textContent = t('start.opening'); location.assign('/bench'); return; }
    status.className = 'open-error';
    status.replaceChildren(toDOM(h('span', null, t('start.nokeep'), ' ', h('a', { href: '/bench' }, t('start.nokeep.link')))));
  };
  input.addEventListener('change', () => { const f = input.files[0]; take(f); input.value = ''; });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); input.click(); } });
  const page = document.documentElement;
  const files = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  page.addEventListener('dragover', (e) => { if (!files(e)) return; e.preventDefault(); zone.classList.add('over'); });
  page.addEventListener('dragleave', (e) => { if (!e.relatedTarget) zone.classList.remove('over'); });
  page.addEventListener('drop', (e) => {
    zone.classList.remove('over');
    if (!e.dataTransfer || !e.dataTransfer.files.length) return;
    e.preventDefault();
    take(e.dataTransfer.files[0]);
  });
}

async function main() {
  const to = movedTo(location.search, location.hash);
  if (to) { location.replace(to); return; }
  let done;
  const ready = new Promise((ok) => { done = ok; });
  wireFile(ready);
  wireScratch();
  const boot = await bootChrome();
  done();
  if (!boot.ok && boot.why === 'dictionary') { document.getElementById('open-status').textContent = 'The page could not load its text. Reload to try again.'; return; }
  wireFind(boot.site || {});
  try {
    const [words, demo] = await Promise.all(['./i18n/en.bench.json', './start_demo.json'].map((p) => fetch(new URL(p, import.meta.url)).then((r) => { if (!r.ok) throw new Error('missing'); return r.json(); })));
    extendDictionary(words);
    mountDemo(document.getElementById('demo'), demo);
  } catch (e) { document.getElementById('demo-none').hidden = false; }
  try {
    const mine = await import('./myshares.js');        // nothing is shown when this browser shared nothing
    mine.renderMyShares(document.getElementById('my-shares'), { apiBase: (boot.site || {}).apiBase });
  } catch (e) { /* blocked storage: nothing was kept */ }
}
if (typeof document !== 'undefined' && document.getElementById('dropzone')) main();
