// What the parts of the Character tab share: words and styles loaded with a part, the client of the view "character", and the controls (stepper,
// picker with search, problem list, budget bar). Views are plain vdom nodes; see README.md for the interface of a part.
import { extendDictionary, t } from '../../i18n.js';
import { h } from '../ui.js';

export { h, t };
export const copy = (v) => (v === null || v === undefined ? v : JSON.parse(JSON.stringify(v)));

// ---------------------------------------------------------------- files loaded with a part

const words = new Map();
/** Adds en.bench.<name>.json to the dictionary, once. */
export function loadWords(name) {
  let p = words.get(name);
  if (!p) {
    p = fetch(new URL('../../i18n/en.bench.' + name + '.json', import.meta.url))
      .then((r) => { if (!r.ok) throw new Error('words ' + name); return r.json(); }).then(extendDictionary);
    words.set(name, p);
    p.catch(() => words.delete(name));
  }
  return p;
}

/** Links <name>.css of this folder, once. */
export function loadStyle(name) {
  if (typeof document === 'undefined' || document.getElementById('css-ch-' + name)) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.id = 'css-ch-' + name;
  link.href = new URL('./' + name + '.css', import.meta.url).href;
  document.head.append(link);
}

// ---------------------------------------------------------------- the view "character"

const HELD = (e) => !!e && ((e.code === 'rate_limited' && e.reason === 'inflight') || (e.code === 'busy' && e.reason === 'queue'));

/**
 * The client of the view "character". send(extra, signal) asks the server; each channel drops an answer older than its last question:
 * ask(channel, extra) resolves with the answer, or with null when a newer question of that channel was asked, and rejects with the error of
 * the last question only.
 */
export function createViewClient(send, { wait = (ms) => new Promise((ok) => setTimeout(ok, ms)), tries = 4, delayMs = 500 } = {}) {
  const channels = new Map();                    // name -> {seq, controller}
  return {
    async ask(name, extra = {}) {
      const c = channels.get(name) || { seq: 0, controller: null };
      channels.set(name, c);
      if (c.controller) c.controller.abort();
      const controller = c.controller = new AbortController();
      const mine = ++c.seq;
      for (let n = 0; ; n++) {
        try {
          const doc = await send(extra, controller.signal);
          return mine === c.seq ? doc : null;
        } catch (e) {                            // the server may still hold this visitor's earlier request
          if (mine !== c.seq) return null;
          if (!HELD(e) || n >= tries) throw e;
          await wait(delayMs);
          if (mine !== c.seq) return null;
        }
      }
    },
  };
}

// ---------------------------------------------------------------- controls

/** A number between two keys. onChange(next). format(value) writes it; note: a short text under the label. */
export function stepper({ k, label, value, min = 0, max = Infinity, step = 1, onChange, format = String, note = '' }) {
  const key = (dir, sign, words, off) => h('button', {
    type: 'button', class: 'key ch-step-k', 'data-k': k + sign, disabled: off, 'aria-label': t(words, { label }),
    onclick: () => onChange(Math.min(max, Math.max(min, value + dir * step))),
  }, sign === '-' ? '−' : '+');
  return h('div', { class: 'ch-step', role: 'group', 'aria-label': label },
    h('span', { class: 'ch-step-l' }, label, note ? h('small', null, note) : null),
    key(-1, '-', 'desk.ch.less', value <= min),
    h('output', { class: 'ch-step-v' }, format(value)),
    key(1, '+', 'desk.ch.more', value >= max));
}

const norm = (s) => String(s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
export const matches = (name, q) => norm(q).split(/\s+/).every((w) => norm(name).includes(w));

// filtered in place, so that the field keeps its caret
function filter(root, q) {
  let shown = 0;
  for (const li of root.querySelectorAll('li[data-name]')) { li.hidden = !matches(li.getAttribute('data-name'), q); if (!li.hidden) shown++; }
  const none = root.querySelector('.ch-none');
  if (none) none.hidden = shown > 0;
}

function walkKeys(e) {
  if (e.key === 'Escape' && e.target.value) {
    e.stopPropagation(); e.preventDefault();
    e.target.value = '';
    e.target.dispatchEvent(new Event('input'));
    return;
  }
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  const root = e.currentTarget;
  const field = root.querySelector('input');
  const list = [...root.querySelectorAll('li[data-name]:not([hidden]) button')];
  const i = list.indexOf(e.target);
  const next = e.key === 'ArrowDown' ? list[i + 1] : i > 0 ? list[i - 1] : field;
  e.preventDefault();
  if (next) next.focus();
}

/**
 * A search field over a list of choices. options: [{name, ok, why, note}]; a choice that is not ok is marked, says why and can still be
 * taken (the page shows what it breaks). state: an object the part keeps ({q: ''}), so that the search survives a repaint.
 */
export function picker({ k, label, options, value = '', onPick, state = { q: '' }, empty = null }) {
  const q = state.q || '';
  return h('div', { class: 'ch-picker', onkeydown: walkKeys },
    h('input', { type: 'search', class: 'ch-search', 'data-k': k + ':q', value: q, placeholder: t('desk.ch.search'), 'aria-label': label, autocomplete: 'off',
      oninput: (e) => { state.q = e.target.value; filter(e.target.closest('.ch-picker'), state.q); } }),
    h('ul', { class: 'ch-options', 'aria-label': label }, options.map((o) => h('li', { 'data-name': o.name, hidden: !matches(o.name, q) },
      h('button', { type: 'button', class: 'ch-option' + (o.ok === false ? ' no' : ''), 'data-k': k + ':' + o.name, 'aria-pressed': o.name === value ? 'true' : 'false', onclick: () => onPick(o.name) },
        h('span', { class: 'ch-option-n' }, o.name),
        o.ok === false && o.why ? h('span', { class: 'ch-option-why' }, o.why) : null,
        o.note ? h('span', { class: 'ch-option-note' }, o.note) : null)))),
    h('p', { class: 'ch-none', hidden: options.some((o) => matches(o.name, q)) }, empty || t('desk.ch.nomatch')));
}

/** A budget: "32 of 36" and a bar. Over the budget it says so. */
export function budgetBar({ label, spent, of }) {
  const over = spent > of;
  const part = of > 0 ? Math.min(100, Math.max(0, (spent / of) * 100)) : spent > 0 ? 100 : 0;
  return h('div', { class: 'ch-budget' + (over ? ' over' : '') },
    h('span', { class: 'ch-budget-l' }, label),
    h('b', null, t('desk.ch.of', { spent, of }), over ? ' ' + t('desk.ch.over', { n: spent - of }) : ''),
    h('svg', { viewBox: '0 0 100 4', preserveAspectRatio: 'none', 'aria-hidden': 'true' },
      h('rect', { class: 'ch-track', x: 0, y: 0, width: 100, height: 4 }), h('rect', { class: 'ch-fill', x: 0, y: 0, width: part.toFixed(2), height: 4 })));
}

/** The text of the game data as paragraphs: a single line break of the source is a space, a blank line or a list mark starts a new one. */
export function paras(text) {
  const out = [];
  let open = false;
  for (const raw of String(text || '').split('\n')) {
    const line = raw.trim();
    if (!line) { open = false; continue; }
    if (open && !/^([•·*-]|\d+[.)])\s/.test(line)) out[out.length - 1] += ' ' + line;
    else out.push(line);
    open = true;
  }
  return out;
}

const POOLS = new Set(['ap.budget', 'dp.budget', 'reaper.budget', 'item.min_spent']);
/**
 * Whether a finding only says that the character is looked at below the level it was planned for: the choice stays in the plan and
 * is not called a broken rule. Below that level the point pools are smaller, so what overflows them is planned too.
 */
export function isPlanned(problem, value, base) {
  if (!value) return false;
  const where = problem.where || {};
  if (problem.code === 'feat.above_level' || where.level > value.level) return true;
  const raises = Object.keys(value.raises || {}).map(Number);
  if (problem.code === 'stats.levelups') return raises.some((n) => n > value.level) && raises.every((n) => n % 4 === 0 && n >= 4);
  return !!base && value.level < base.level && POOLS.has(problem.code);
}

// "level 20, Fighter bonus feat": where a finding about a feat sits, when its sentence does not say
function place(data, p) {
  const level = p.where && p.where.level;
  if (!level) return '';
  const row = p.where.part === 'feats' && (data.slots || []).find((s) => s.level === level && s.ok === false);
  if (!row && new RegExp('level ' + level + '\\b').test(p.text)) return '';
  return ' (' + t('desk.ch.at', { level }) + (row ? ', ' + (row.label || row.slot) : '') + ')';
}

// a reason often starts with the name its row already shows: 'Tactical Master: no free feat slot ...'
function reasonOf(r) {
  const name = String(r.label).replace(/ \([^()]*\)$/, '') + ': ';
  const why = String(r.why || '');
  return why.startsWith(name) ? why.charAt(name.length).toUpperCase() + why.slice(name.length + 1) : why;
}

/** What goes, as list items: a reason shared by several rows is said once, over them. */
function removedLines(rows) {
  const by = new Map();
  for (const r of rows) {
    const why = reasonOf(r);
    by.set(why, [...(by.get(why) || []), r]);
  }
  return [...by].map(([why, list]) => (list.length === 1 ? h('li', null, h('s', null, list[0].label), ' ', why)
    : h('li', { class: 'ch-shared' }, h('p', null, why), h('ul', null, list.map((r) => h('li', null, h('s', null, r.label)))))));
}

/**
 * Puts the focus on the first of these keys that the shown part holds, for a control whose own key left with what it did.
 * Does nothing outside a page.
 */
export function focusKey(...keys) {
  if (typeof document === 'undefined') return;
  const all = [...document.querySelectorAll('.ch-part:not([hidden]) [data-k]')];
  for (const k of keys) {
    const el = all.find((x) => !x.disabled && x.getAttribute('data-k') === k);
    if (!el) continue;
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    return;
  }
}

// after a wait, the focus is moved only if the reader has not taken it elsewhere
function follow(...keys) {
  const at = typeof document === 'undefined' ? null : document.activeElement;
  if (at && at !== document.body && at.id !== 'main' && !(at.closest && at.closest('.ch-problems'))) return;
  focusKey(...keys);
}

/**
 * The rules broken by this part (every part when part is null), each a way to where it is, with the way out, what that way would
 * remove before it is taken, and what it did remove. What is only planned above the level shown is listed apart.
 */
export function problemList(api, part = api.part) {
  const data = api.data;
  const all = ((data && data.problems) || []).filter((p) => part === null || (p.where && p.where.part) === part);
  const later = all.filter((p) => isPlanned(p, api.value, api.base));
  const list = all.filter((p) => !later.includes(p));
  const removed = api.removed || [];
  const preview = api.preview || null;
  if (!all.length && !removed.length) return null;
  const line = (p, i) => h('li', { 'data-code': p.code }, api.go
    ? h('button', { type: 'button', class: 'ch-go', 'data-k': 'ch:go:' + i, onclick: () => api.go(p.where) }, p.text + place(data, p))
    : p.text + place(data, p));
  // the key pressed is gone once the preview shows, and the preview once it is answered: the focus goes on
  const remove = async () => { await api.edit({ fix: true }); follow('ch:rules'); };
  const fix = async () => {
    if (!api.previewFix) return remove();
    await api.previewFix();
    follow('ch:fix:head', 'ch:fix');
  };
  const keep = () => { api.dropPreview(); focusKey('ch:rules'); };
  return h('section', { class: 'ch-problems' + (list.length || removed.length ? '' : ' later'), tabindex: '-1', 'data-k': 'ch:rules', 'aria-label': t(list.length || removed.length ? 'desk.ch.problems' : 'desk.ch.planned.label') },
    list.length ? [h('h4', null, t(list.length === 1 ? 'desk.ru.problems.one' : 'desk.ru.problems.n', { n: list.length })),
      h('ul', null, list.map(line)),
      !list.some((p) => p.fixable) ? null : preview ? [h('h4', { tabindex: '-1', 'data-k': 'ch:fix:head' }, t('desk.ch.preview')), h('ul', { class: 'ch-removed' }, removedLines(preview)),
        h('div', { class: 'ch-confirm' },
          h('button', { type: 'button', class: 'key', 'data-k': 'ch:fix:yes', disabled: api.busy || !preview.length, onclick: remove }, t('desk.ch.preview.go')),
          h('button', { type: 'button', class: 'key', 'data-k': 'ch:fix:no', onclick: keep }, t('desk.ch.preview.keep')))]
        : h('button', { type: 'button', class: 'key', 'data-k': 'ch:fix', disabled: api.busy, onclick: fix }, t('desk.ch.fix'))] : null,
    later.length ? h('div', { class: 'ch-planned' }, h('p', null, t('desk.ch.planned', { level: api.value.level })),
      h('details', null, h('summary', { 'data-k': 'ch:planned' }, t(later.length === 1 ? 'desk.ch.planned.one' : 'desk.ch.planned.n', { n: later.length })), h('ul', null, later.map((p) => h('li', null, p.text))))) : null,
    removed.length ? [h('h4', null, t('desk.ch.removed')), h('ul', { class: 'ch-removed' }, removedLines(removed)),
      h('p', { class: 'hint' }, t('desk.ch.removed.undo'))] : null);
}

/** What a part shows while it has no answer, or null once it has one. */
export function waiting(api) {
  if (api.data && api.value) return null;
  if (api.error) return h('div', { class: 'ch-wait' }, h('p', { role: 'alert' }, api.error), h('button', { type: 'button', class: 'key', 'data-k': 'ch:retry', onclick: () => api.retry() }, t('desk.retry')));
  return h('p', { class: 'ch-wait', role: 'status' }, t('desk.ch.wait'));
}
