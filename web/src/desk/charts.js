// What the Fight, Survival and Leveling tabs share: their words and stylesheet (loaded with the first of them), the
// asking of a slow view (once per version, only while the tab is shown, cancellable), and the drawings, which are SVG
// built from numbers. Every drawing has its figures in a table next to it.
import { extendDictionary, t } from '../i18n.js';
import { errorView } from '../errors.js';
import { stable } from './address.js';
import { h } from './ui.js';
import { num } from './format.js';

// ---------------------------------------------------------------- words and styles

const loaded = new Map();
const words = (name) => fetch(new URL(`../i18n/en.bench.${name}.json`, import.meta.url))
  .then((r) => { if (!r.ok) throw new Error('words'); return r.json(); }).then(extendDictionary);
const once = (name, load) => {
  if (!loaded.has(name)) loaded.set(name, load().catch((e) => { loaded.delete(name); throw e; }));
  return loaded.get(name);
};
const styles = () => new Promise((ok) => {
  const el = document.createElement('link');
  el.rel = 'stylesheet';
  el.href = new URL('./fight.css', import.meta.url).href;
  el.addEventListener('load', ok);
  el.addEventListener('error', ok);
  document.head.append(el);
});
export const ready = (name) => Promise.all([once('heavy', () => words('heavy')), once(name, () => words(name)), once('css', styles)]);

// A tab module: its words first, then its view. `view(ctx, node)` returns the content.
export function heavyTab(name, view, wire) {
  return {
    mount(node, ctx) {
      this.node = node;
      if (wire) wire(node, () => this.ctx);
      this.ctx = ctx;
      ready(name).then(() => {
        this.ok = true;
        // the panel takes its width a frame after it is shown, and drawings are made for that width
        if (typeof ResizeObserver === 'function') new ResizeObserver(() => { const w = node.clientWidth; if (w && w !== this.width) { this.width = w; ctx.refresh(); } }).observe(node);
        ctx.refresh();
      }, () => { node.textContent = ctx.t('desk.err.network'); });
    },
    update(ctx) {
      this.ctx = ctx;
      if (!this.ok) return;
      const open = [...this.node.querySelectorAll('details[open]')].map((d) => d.dataset.d);
      ctx.render(this.node, view(ctx, this.node));
      for (const id of open) { const d = this.node.querySelector(`details[data-d="${id}"]`); if (d) d.open = true; }
    },
  };
}

// ---------------------------------------------------------------- slow views

const BUSY = (e) => e && ((e.code === 'rate_limited' && e.reason === 'inflight') || (e.code === 'busy' && e.reason === 'queue'));

// One answer per version of the build. `sync(key, ask, again)` is called on every paint of the tab: it asks only when
// the key is new, drops the older question, and keeps the older answer on screen meanwhile.
// ask(signal) -> Promise of the document. State: {key, doc, docKey, status: 'idle'|'wait'|'loading'|'error'|'stopped', error}.
export function loader({ sleep = (ms) => new Promise((ok) => setTimeout(ok, ms)) } = {}) {
  const s = { key: null, doc: null, docKey: null, status: 'idle', error: null, ctl: null };
  async function run(ask, key, again) {
    const ctl = (s.ctl = new AbortController());
    for (let tries = 0; ; tries++) {
      try {
        const doc = await ask(ctl.signal);
        if (ctl.signal.aborted) return;
        Object.assign(s, { doc, docKey: key, status: 'idle', error: null, ctl: null });
      } catch (e) {
        if (ctl.signal.aborted || (e && e.name === 'AbortError')) return;
        // the server prices one thing per visitor at a time: the state of a change may still be running
        if (BUSY(e) && tries < 8) { await sleep(900); if (ctl.signal.aborted) return; continue; }
        Object.assign(s, { status: 'error', error: e, ctl: null });
      }
      again();
      return;
    }
  }
  return {
    state: s,
    // key: null while the version is not settled yet (the page is still computing it).
    sync(key, ask, again) {
      if (key === null) { if (s.status === 'idle' && !s.doc) s.status = 'wait'; return s; }
      if (key === s.key) return s;
      if (s.ctl) s.ctl.abort();
      s.key = key; s.error = null;
      if (key === s.docKey) { s.status = 'idle'; s.ctl = null; return s; }
      s.status = 'loading';
      run(ask, key, again);
      return s;
    },
    cancel() { if (s.ctl) s.ctl.abort(); s.ctl = null; s.status = 'stopped'; },
    retry() { s.key = null; },
  };
}

// The version a slow view is for: the build and its changes. null while the page has not priced it.
export function versionKey(store) {
  const src = store.source;
  if (!src || !store.doc || store.status !== 'idle') return null;
  return stable({ kind: src.kind, id: src.id || '', name: src.name || '', size: src.bytes ? src.bytes.length : 0, work: store.work });
}

// The state of a heavy view of the working version, asked through the store.
export function ask(slow, ctx, view) {
  return slow.sync(versionKey(ctx.store), (signal) => ctx.store.query(view, {}, { signal }), () => ctx.refresh());
}

// Cancel and "Try again" of a tab: its own buttons, the page's listeners do not know them.
export const wireSlow = (slow) => (node, ctx) => node.addEventListener('click', (e) => {
  const b = e.target.closest('button[data-slow]');
  if (!b) return;
  const stop = b.dataset.slow === 'cancel';
  if (stop) slow.cancel(); else slow.retry();
  ctx().refresh();
  // the button pressed is gone: the focus goes to the one that took its place, else to the panel
  const next = node.querySelector(`[data-k="${stop ? 'slow:retry' : 'slow:cancel'}"]`);
  if (next) next.focus({ preventScroll: true });
  else { node.setAttribute('tabindex', '-1'); node.focus({ preventScroll: true }); }
});

export function errorWords(err) {
  if (!err) return '';
  if (err.code === 'network' || err.code === 'stub') return t('desk.err.network');
  if (['bad_request', 'input_rejected', 'unsupported_engine', 'data_error'].includes(err.code) && err.message) return [err.message, err.fix].filter(Boolean).join(' ');
  const v = errorView(err);
  return [v.text || t('desk.err.other'), v.reference].filter(Boolean).join(' ');
}

// The line above a slow view: progress with a way to stop, an error with a way to ask again, or nothing.
export function progress(s, what) {
  if (s.status === 'loading' || s.status === 'wait') {
    return h('div', { class: 'hv-wait', role: 'status' }, h('p', null, t(s.doc ? 'hv.updating' : 'hv.computing', { what })),
      h('progress', { 'aria-label': t('hv.computing', { what }) }),
      s.status === 'loading' ? h('button', { type: 'button', class: 'key', 'data-slow': 'cancel', 'data-k': 'slow:cancel' }, t('hv.cancel')) : null);
  }
  if (s.status === 'error') {
    // an allowance used up: asking again within the minute is refused the same way
    return h('div', { class: 'hv-wait hv-err', role: 'alert' }, h('p', null, errorWords(s.error), s.doc ? ' ' + t('hv.older') : null),
      Number(s.error && s.error.retryAfter) > 60 ? null : h('button', { type: 'button', class: 'key', 'data-slow': 'retry', 'data-k': 'slow:retry' }, t('desk.retry')));
  }
  if (s.status === 'stopped') {
    return h('div', { class: 'hv-wait', role: 'status' }, h('p', null, t(s.doc ? 'hv.stopped_older' : 'hv.stopped')),
      h('button', { type: 'button', class: 'key', 'data-slow': 'retry', 'data-k': 'slow:retry' }, t('hv.again')));
  }
  return null;
}

// ---------------------------------------------------------------- pieces of a view

// A table that scrolls sideways on its own when it is wider than the panel, reachable by keyboard.
export const scroll = (label, content) => h('div', { class: 'hv-scroll', role: 'region', 'aria-label': label, tabindex: '0', 'data-k': 'sc:' + label }, content);
export const fold = (id, title, ...content) => h('details', { class: 'hv-fold', 'data-d': id }, h('summary', { 'data-k': 'd:' + id }, title), ...content);
export const part = (title, ...content) => h('section', { class: 'hv-part' }, h('h3', null, title), ...content);

export function seconds(s) {
  if (s === null || s === undefined) return t('hv.nofigure');
  if (s < 60) return num(s, s < 10 ? 1 : 0) + ' s';
  const m = Math.floor(s / 60), r = Math.round(s - m * 60);
  return r === 60 ? `${num(m + 1)} min` : r ? `${num(m)} min ${r} s` : `${num(m)} min`;
}

// ---------------------------------------------------------------- drawings

// The width a drawing is made for: the panel's own, so that its letters keep their size.
export function widthOf(node, max = 720) {
  const w = node && node.clientWidth ? node.clientWidth - 36 : 640;
  return Math.max(280, Math.min(max, Math.round(w)));
}
export const linear = (lo, hi, a, b) => (v) => a + ((Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo || 1)) * (b - a);
export const log = (lo, hi, a, b) => (v) => a + (Math.log(Math.max(lo, Math.min(hi, v)) / lo) / Math.log(hi / lo)) * (b - a);
// Round steps of an axis from zero: 0, step, 2 step... up to at least `max`.
export function ticks(max, count = 4) {
  if (!(max > 0)) return [0, 1];
  const raw = max / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((x) => x >= raw) || 10 * mag;
  const out = [];
  for (let v = 0; v < max + step * 0.999; v += step) out.push(v);
  return out;
}
const f1 = (v) => Number(v).toFixed(1);
export const text = (x, y, words, cls = '', anchor = 'start') => h('text', { x: f1(x), y: f1(y), class: cls || false, 'text-anchor': anchor }, words);
export const line = (x1, y1, x2, y2, cls) => h('line', { x1: f1(x1), y1: f1(y1), x2: f1(x2), y2: f1(y2), class: cls });
export const rect = (x, y, w, hh, cls, extra = {}) => h('rect', { x: f1(x), y: f1(y), width: f1(Math.max(0, w)), height: f1(Math.max(0, hh)), class: cls, ...extra });
export const hatched = (x, y, w, hh, cls = '') => rect(x, y, w, hh, 'ch-hatch ' + cls, { fill: 'url(#desk-hatch)' });
export const drawing = (width, height, label, ...children) => h('svg', { class: 'ch', width, height, viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': label }, ...children);
// A range with its two ends.
export const whisker = (x1, x2, y, cls = 'ch-wh') => h('g', { class: cls }, line(x1, y, x2, y, ''), line(x1, y - 4, x1, y + 4, ''), line(x2, y - 4, x2, y + 4, ''));
// The three shapes of a verdict, told apart without their colour.
export function mark(kind, x, y) {
  if (kind === 'ok') return h('circle', { cx: f1(x), cy: f1(y), r: 5.5, class: 'mk mk-ok' });
  if (kind === 'mid') return h('path', { d: `M${f1(x)} ${f1(y - 7)}L${f1(x + 7)} ${f1(y)}L${f1(x)} ${f1(y + 7)}L${f1(x - 7)} ${f1(y)}Z`, class: 'mk mk-mid' });
  return h('path', { d: `M${f1(x - 5)} ${f1(y - 5)}L${f1(x + 5)} ${f1(y + 5)}M${f1(x + 5)} ${f1(y - 5)}L${f1(x - 5)} ${f1(y + 5)}`, class: 'mk mk-no' });
}
export const markIcon = (kind) => h('svg', { class: 'mki', width: 16, height: 16, viewBox: '0 0 16 16', 'aria-hidden': 'true' }, mark(kind, 8, 8));
// A thin bar for a share, next to its figure in a table.
export const bar = (part01) => h('svg', { class: 'hv-bar', viewBox: '0 0 100 8', preserveAspectRatio: 'none', 'aria-hidden': 'true' }, h('rect', { x: 0, y: 0, width: f1(Math.max(part01 > 0 ? 1 : 0, Math.min(1, part01) * 100)), height: 8 }));
