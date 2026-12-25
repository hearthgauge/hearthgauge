// The Character tab: the list of parts on the left (a row of keys on a phone), one part shown at a time, loaded when first opened with its
// words and its style sheet. It asks the view "character" when the character or what the shown part needs has changed. See README.md.
import { registerTab } from '../registry.js';
import { keyOf } from '../session.js';
import { stable } from '../address.js';
import { load as loadData } from '../../data/load.js';
import { createViewClient, copy, h, isPlanned, loadStyle, loadWords, t } from './kit.js';

// key of the part, its module, style sheet and words
export const PARTS = [
  ['basics', 'basics', () => import('./basics.js')], ['lives', 'lives', () => import('./lives.js')], ['feats', 'feats', () => import('./feats.js')],
  ['enhancements', 'trees', () => import('./trees.js')], ['destinies', 'trees', () => import('./trees.js')], ['reaper', 'trees', () => import('./trees.js')],
  ['skills', 'skills', () => import('./skills.js')],
];
// a problem of the server names its part; the three tree parts share one module
const problemsOf = (data, key, value, base) => ((data && data.problems) || []).filter((p) => p.where && p.where.part === key && !isPlanned(p, value, base)).length;

// The part on screen is kept with the tab of the browser, so that a reload comes back to it.
const KEPT = 'hg-desk-part';
const kept = (source) => { try { const [of, part] = globalThis.sessionStorage.getItem(KEPT).split(' '); return of === source ? part : ''; } catch (e) { return ''; } };
const keep = (source, part) => { try { globalThis.sessionStorage.setItem(KEPT, source + ' ' + part); } catch (e) { /* nothing is kept */ } };
/** True for a new character with an empty main hand: its Estimated DPS says nothing about most choices. */
export const unarmed = (source, doc) => {
  const hand = source && source.kind === 'new' && doc && doc.gear && doc.gear.slots.find((x) => x.slot === 'Weapon1');
  return !!hand && !hand.item;
};

// The state of the tab: what the server last said about the character, and the part on screen. Pure of the DOM: ctx is given.
export function createCharacter(ctx, { parts = PARTS, makeClient = createViewClient } = {}) {
  let store = ctx.store, source = '', asked = '', client = null;
  const state = { part: 'basics', data: null, error: '', removed: [], preview: null, go: null, busy: false, fresh: false };
  const made = new Map();                        // part key -> {part} once its files are in, else {loading} or {failed}

  const fail = (e) => [e && e.message, e && e.fix].filter(Boolean).join(' ') || t('desk.err.network');
  const reset = () => {
    source = keyOf(store.source);
    asked = ''; state.data = null; state.error = ''; state.removed = []; state.preview = state.go = null; state.busy = false; made.clear();
    const before = kept(source);
    state.part = parts.some((p) => p[0] === before) ? before : 'basics';
    client = makeClient((extra, signal) => store.query('character', extra, { signal }));
  };

  // The handle a part gets. Its getters read what is true now.
  const apiFor = (key) => ({
    key, part: key,
    t,
    get doc() { return ctx.doc; },
    get store() { return store; },
    get data() { return state.data; },
    get value() { return store.work.character || store.characterBase || null; },
    get base() { return store.characterBase; },
    get error() { return state.error; },
    get stale() { return !state.fresh; },
    get busy() { return state.busy; },
    get removed() { return state.removed; },
    // one helper: the keys given replace those of the character
    set(patch) { state.removed = []; state.preview = null; store.setCharacter(patch); },
    // what "Remove what no longer fits" would take out, shown before it does
    get preview() { return state.preview; },
    dropPreview() { state.preview = null; ctx.refresh(); },
    async previewFix() {
      const work = store.work;
      try {
        const answer = await client.ask('preview', { ask: { fix: true } });
        if (!answer || store.work !== work) return;
        state.preview = answer.removed || [];
      } catch (e) { state.error = fail(e); }
      ctx.refresh();
    },
    // to the slot, the tree element or the part a finding names
    go(where) { if (!where) return; state.go = where; tab.show(where.part); },
    // a deep copy to edit in place, then committed
    change(edit) { const v = copy(this.value); if (!v) return; edit(v); this.set(v); },
    // ask: {fix: true} | {take: {...}} | {draft: {...}}; the character answered becomes the working one
    async edit(ask) {
      if (state.busy) return null;
      state.busy = true; ctx.refresh();
      const work = store.work;
      try {
        const answer = await client.ask('edit', { ask });
        state.busy = false;
        state.preview = null;
        if (!answer || store.work !== work) { ctx.refresh(); return null; }
        state.removed = answer.removed || [];
        store.setCharacter(answer.value);
        ctx.refresh();
        return answer;
      } catch (e) { state.busy = false; state.error = fail(e); ctx.refresh(); return null; }
    },
    // a question of the part itself (the feats of a slot): resolves with the answer, or null when a newer one of the same channel took over
    ask(channel, ask) { return client.ask(key + ':' + channel, { ask }); },
    load: loadData,
    say(text) { const live = typeof document !== 'undefined' && document.getElementById('live'); if (live) live.textContent = text; },
    refresh() { ctx.refresh(); },
    show(part) { tab.show(part); },
    retry() { asked = ''; state.error = ''; ctx.refresh(); },
  });

  // Asked again only when the character, the fighting style or the part's own question changed.
  function ask(part) {
    const extra = part && part.ask ? part.ask(apiFor(state.part)) : null;
    const next = stable({ c: store.work.character || null, e: store.work.engine || null, p: store.work.pick || null, x: extra || null });
    if (next === asked) return;
    asked = next;
    state.fresh = false;
    state.error = '';
    const mine = source, opened = !store.work.character;
    client.ask('main', extra ? { ask: extra } : {}).then((data) => {
      if (!data || mine !== source) return;
      state.data = data;
      state.fresh = true;
      if (opened && !store.characterBase) store.setCharacterBase(data.value);
      ctx.refresh();
    }, (e) => {
      if (mine !== source || (e && e.name === 'AbortError')) return;
      state.error = fail(e);
      ctx.refresh();
    });
  }

  function load(key) {
    let at = made.get(key);
    if (at) return at;
    const [, file, module] = parts.find((p) => p[0] === key);
    at = { loading: true };
    made.set(key, at);
    const mine = source;
    loadStyle(file);
    Promise.all([module(), loadWords('character-' + file)]).then(([m]) => {
      if (mine !== source) return;
      made.set(key, { part: m.default() });
      ctx.refresh();
    }, () => { if (mine === source) { made.set(key, { failed: true }); ctx.refresh(); } });
    return at;
  }

  const tab = {
    get part() { return state.part; },
    api: apiFor,
    show(key) { if (parts.some((p) => p[0] === key)) { state.part = key; state.removed = []; state.preview = null; keep(source, key); ctx.refresh(); } },
    // the place a finding pointed to, once: null when nothing is asked or another part shows
    taken(key) { const go = state.go; return go && go.part === key ? go : null; },
    arrived() { state.go = null; },
    // What to draw now: {key, part (or null), loading, failed}
    update() {
      store = ctx.store;
      if (keyOf(store.source) !== source) reset();
      const at = load(state.part);
      if (at.part) ask(at.part);
      return { key: state.part, part: at.part || null, failed: !!at.failed };
    },
    retryPart(key) { made.delete(key); ctx.refresh(); },
    nav() {
      return h('ul', null, parts.map(([key]) => {
        const n = problemsOf(state.data, key, store.work.character || store.characterBase, store.characterBase);
        return h('li', null, h('button', { type: 'button', class: 'ch-part-k', 'data-k': 'ch:part:' + key, 'aria-current': key === state.part ? 'true' : 'false', onclick: () => tab.show(key) },
          h('span', null, t('desk.ch.part.' + key)), n ? h('em', { title: t('desk.ch.problems.here', { n }) }, n) : null));
      }));
    },
  };
  return tab;
}

/**
 * The row of parts scrolls sideways on a phone and is drawn anew each time: it is put back where it was (`left`), then moved
 * so that the part shown is whole in it. The page itself does not move.
 */
export function showCurrent(row, left) {
  const key = row && row.querySelector('[aria-current=true]');
  if (!key) return;
  row.scrollLeft = left;
  const box = row.getBoundingClientRect(), at = key.getBoundingClientRect();
  if (at.left < box.left) row.scrollLeft -= box.left - at.left;
  else if (at.right > box.right) row.scrollLeft += at.right - box.right;
}

// The element of a part that a finding names, or null while it is not drawn.
function spot(node, where) {
  if (where.id) return [...node.querySelectorAll('[data-k]')].find((el) => el.getAttribute('data-k') === 'ch:tree:' + where.tree + ':' + where.id) || null;
  if (where.tree) return [...node.querySelectorAll('.ch-tree')].find((el) => el.getAttribute('aria-label') === where.tree)?.querySelector('button') || null;
  if (where.level) {
    const level = node.querySelector('[data-level="' + Number(where.level) + '"]');
    return level ? level.querySelector('.ch-slot.bad button') || level.querySelector('button') : node.querySelector('.ch-planned-feats, button');
  }
  return node.querySelector('button, input, select');
}

registerTab({
  key: 'character', label: 'desk.tab.character',
  mount(node, ctx) {
    this.node = node;
    this.tab = createCharacter(ctx);
    this.nodes = new Map();
    loadStyle('kit');
    const nav = document.createElement('nav');
    nav.className = 'ch-nav';
    const body = document.createElement('div');
    body.className = 'ch-body';
    const box = document.createElement('div');
    box.className = 'ch';
    box.append(nav, body);
    const note = document.createElement('div');
    note.setAttribute('role', 'status');
    const title = document.createElement('h2');
    title.className = 'vh';
    title.textContent = ctx.t('desk.tab.character');
    node.replaceChildren(title, note, box);
    this.note = note;
    this.navNode = nav;
    this.body = body;
    loadWords('character').then(() => { this.ready = true; nav.setAttribute('aria-label', t('desk.ch.parts')); ctx.refresh(); },
      () => { node.textContent = ctx.t('desk.err.network'); });
  },
  update(ctx) {
    if (!ctx.doc || !this.ready) return;
    const now = this.tab.update();
    const id = keyOf(ctx.store.source);
    if (this.source !== id) { this.source = id; this.nodes.clear(); this.body.replaceChildren(); }
    const left = this.navNode.firstChild?.scrollLeft || 0;
    ctx.render(this.navNode, this.tab.nav());
    showCurrent(this.navNode.firstChild, left);
    // a panel that is only now being shown has no sizes yet
    requestAnimationFrame(() => showCurrent(this.navNode.firstChild, left));
    // the page opens the slot of a "data-open" key: the main hand of a character that holds nothing
    ctx.render(this.note, unarmed(ctx.store.source, ctx.doc) ? h('p', { class: 'ch-noweapon' }, h('span', null, t('desk.ch.noweapon')),
      h('button', { type: 'button', class: 'key', 'data-open': 'Weapon1', 'data-k': 'ch:weapon' }, t('desk.ch.noweapon.pick'))) : null);
    let box = this.nodes.get(now.key);
    if (!box) {
      const node = document.createElement('section');
      node.className = 'ch-part ch-' + now.key;
      node.setAttribute('aria-label', t('desk.ch.part.' + now.key));
      this.body.append(node);
      this.nodes.set(now.key, box = { node, part: null });
    }
    for (const [key, x] of this.nodes) x.node.hidden = key !== now.key;
    if (!now.part) {
      ctx.render(box.node, now.failed ? h('p', { role: 'alert' }, t('desk.err.network'), ' ', h('button', { type: 'button', class: 'key', 'data-k': 'ch:again', onclick: () => this.tab.retryPart(now.key) }, t('desk.retry')))
        : h('p', { class: 'ch-wait', role: 'status' }, t('desk.ch.wait')));
      return;
    }
    const api = this.tab.api(now.key);
    if (box.part !== now.part) { box.part = now.part; if (now.part.mount) now.part.mount(box.node, api); }
    ctx.render(box.node, now.part.view(api));
    const go = this.tab.taken(now.key);
    const at = go && spot(box.node, go);
    if (at) {                                    // a tree still loading is looked for again at the next draw
      this.tab.arrived();
      at.scrollIntoView({ block: 'center' });
      at.focus({ preventScroll: true });
    }
  },
});
