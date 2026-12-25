// The Tools page: the address names a tool, whose module, style sheet and words are fetched then. Links between tools
// are plain links (a page load each), so a tool never has to be taken down.
import { bootChrome } from '../chrome.js';
import { applyStatic, extendDictionary, t } from '../i18n.js';
import { toDOM } from '../vdom.js';
import { load as read, save } from '../storage.js';
import { TOOLS, address, eraseTool, nextFocus, storageKey, toolOf } from './index.js';

const $ = (id) => document.getElementById(id);
const moduleOf = (key) => import(`./${key}.js`);

const keysOf = (node) => [...node.querySelectorAll('[data-k]:not(details):not(:disabled)')].map((n) => n.getAttribute('data-k'));

function put(node, content) {
  const active = document.activeElement;
  const key = active && node.contains(active) ? active.getAttribute('data-k') : null;
  const before = key ? keysOf(node) : [];
  node.replaceChildren(...[content].flat(5).filter(Boolean).map((n) => (typeof n === 'string' ? document.createTextNode(n) : toDOM(n))));
  if (!key) return;
  const find = (k) => node.querySelector(`[data-k="${CSS.escape(k)}"]`);
  const kept = find(key);
  if (kept) { kept.focus({ preventScroll: true }); return; }
  const other = nextFocus(before, keysOf(node), key);
  if (other) find(other).focus();
}

let saying = 0;
function say(text) {
  const el = $('live');
  el.textContent = '';
  clearTimeout(saying);
  saying = setTimeout(() => { el.textContent = text; }, 100);
}

async function words(name) {
  const res = await fetch(new URL(`../i18n/${name}.json`, import.meta.url));
  if (!res.ok) throw new Error('dictionary_unavailable');
  extendDictionary(await res.json());
}

// A style sheet that does not load leaves the tool usable: resolved either way.
function style(key) {
  return new Promise((done) => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = new URL(`./${key}.css`, import.meta.url).href;
    link.onload = link.onerror = done;
    document.head.append(link);
  });
}

function context(tool, site, changed) {
  const { key } = tool;
  const params = new URLSearchParams(location.search);
  params.delete('t');
  return {
    key, site, params, t, put, say, changed,
    setParams(next) { history.replaceState(null, '', address(key, next)); },
    store: {
      load: (fallback = null) => read(storageKey(key), fallback),
      save: (value) => { const kept = save(storageKey(key), value); changed(); return kept; },
    },
  };
}

function fail(e) {
  console.error(e);
  const box = $('problem');
  box.hidden = false;
  put(box, { tag: 'p', attrs: {}, children: [t('tools.failed')] });
}

async function open(tool, site) {
  const { key } = tool;
  $('tool-title').textContent = t('tools.name.' + key);
  document.title = `${t('tools.name.' + key)} · ${t('tools.title')} · Hearthgauge`;
  $('tool-about').textContent = t('tools.about.' + key);
  $('tool-about').hidden = false;
  const bar = $('toolbar');
  const link = bar.querySelector(`[data-tool="${key}"]`);
  if (link) {
    link.setAttribute('aria-current', 'page');
    // on a narrow screen the bar scrolls: the current tool is brought to its middle (the page itself does not move)
    bar.scrollLeft += link.getBoundingClientRect().left - bar.getBoundingClientRect().left - (bar.clientWidth - link.offsetWidth) / 2;
  }
  const [mod] = await Promise.all([moduleOf(key), words('en.tools.' + key), style(key)]);
  const node = $('tool');
  node.hidden = false;
  node.classList.add('t-' + key);
  // "Erase" is offered once there is something to erase
  const changed = async () => {
    let held = read(storageKey(key), null) !== null;
    try { held = held || !!(await mod.stored?.()); } catch (e) { held = true; }
    $('erase-tool').hidden = !held;
  };
  $('erase-tool').hidden = true;
  await mod.mount(node, context(tool, site, changed));
  await changed();
  $('kept').hidden = !tool.keeps;
}

async function erase(keys, status) {
  const done = await Promise.all(keys.map((k) => eraseTool(k, moduleOf)));
  say(t(done.every(Boolean) ? status : 'tools.erase.failed'));
  return done.every(Boolean);
}

async function boot() {
  const { site, ok } = await bootChrome();
  if (!ok) throw new Error('chrome_unavailable');
  await words('en.tools');
  applyStatic();
  const wanted = new URLSearchParams(location.search).get('t');
  const tool = toolOf(wanted);
  if (!tool) {
    delete document.documentElement.dataset.t;
    if (wanted) say(t('tools.unknown'));
    $('unknown').hidden = !wanted;
    $('erase-all').hidden = false;
    $('erase-all').addEventListener('click', () => erase(TOOLS.filter((x) => x.keeps).map((x) => x.key), 'tools.erase.done'));
    return;
  }
  $('home').hidden = true;
  $('toolbar').hidden = false;
  // the tool is loaded again after an erase, so that nothing it holds in memory is written back
  $('erase-tool').addEventListener('click', async () => { if (await erase([tool.key], 'tools.erase.done')) location.reload(); });
  await open(tool, site);
}

boot().catch(fail);
