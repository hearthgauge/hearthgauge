// The "feats" part of the Character tab: every feat slot in level order with what fills it and what breaks a rule. A slot opens its choices
// (the server says which are allowed and why not), with a search over names and descriptions of the static game data; the feat under the
// cursor or focus is described beside the list. Granted feats are folded under their level.
import { h, matches, paras, problemList, t, waiting } from './kit.js';
import { stable } from '../address.js';
import { toDOM } from '../../vdom.js';
import * as fmt from '../format.js';

const keyOf = (level, slot) => level + '|' + slot;

// The slots of the answer with the feats of the character on screen: a click shows at once, the server's judgement comes after.
export function slotRows(data, feats) {
  const held = new Map();
  for (const f of feats) {
    const k = keyOf(f.level, f.slot);
    if (!held.has(k)) held.set(k, []);
    held.get(k).push(f);
  }
  const seen = new Map();
  const rows = data.slots.map((s) => {
    const k = keyOf(s.level, s.slot), n = seen.get(k) || 0;
    seen.set(k, n + 1);
    const f = (held.get(k) || [])[n], name = f ? f.name : '';
    const judged = name === (s.name || '');
    return { id: k + '|' + n, n, level: s.level, slot: s.slot, label: s.label || s.slot, name, ok: judged ? s.ok !== false : true, why: judged ? s.why || '' : '',
      // a slot that may stay empty: the swap of a Dark Gift and its upgrade
      optional: !!s.optional || /Dark Gift/.test(s.slot) };
  });
  const loose = [];
  for (const [k, list] of held) loose.push(...list.slice(seen.get(k) || 0));
  return { rows, loose };
}

const sorted = (feats) => stable(feats.map((f) => [f.level, f.slot, f.name]).map(stable).sort());

// The feats of the character with the feat of one slot replaced ('' empties it). The same choice as opened gives the list as opened.
export function withFeat(value, base, row, name) {
  const out = value.feats.slice();
  let n = -1, at = -1;
  for (let i = 0; i < out.length && at < 0; i++) if (keyOf(out[i].level, out[i].slot) === keyOf(row.level, row.slot) && ++n === row.n) at = i;
  const entry = { level: row.level, slot: row.slot, name };
  if (at >= 0) { if (name) out[at] = entry; else out.splice(at, 1); } else if (name) out.push(entry);
  return base && sorted(out) === sorted(base.feats) ? base.feats : out;
}

// The next slot with nothing in it after `id`, going round; null when all are filled. Optional slots are not gone to.
export function nextEmpty(rows, id) {
  const at = rows.findIndex((r) => r.id === id);
  return [...rows.slice(at + 1), ...rows.slice(0, at + 1)].find((r) => !r.name && !r.optional && r.id !== id) || null;
}

// Where a name stands for what was typed: the name itself, its start, anywhere in it, else only its text.
export const nameRank = (name, q) => { const n = name.toLowerCase(), x = q.trim().toLowerCase(); return !x ? 0 : n === x ? 0 : n.startsWith(x) ? 1 : matches(name, x) ? 2 : 3; };
const byName = (list, q) => [...list].sort((a, b) => nameRank(a.name, q) - nameRank(b.name, q));        // stable: the server's order within a rank

const hayOf = (name, row) => (row ? [name, row.t, ...(row.e || []), ...(row.r || [])].join(' ') : name);

export default function createPart() {
  const state = { open: '', q: '', all: false, look: '', granted: new Set(), texts: null, noTexts: false, loading: false,
    asked: '', answer: null, error: '', focus: '', go: '', scroll: 0, last: null };
  let api = null;

  function loadTexts() {
    if (state.texts || state.loading || state.noTexts || !api.load) return;
    state.loading = true;
    api.load('ref-feats.json')
      .then((head) => (head.files ? Promise.all(head.files.map((f) => api.load(f.file))).then((all) => all.flatMap((d) => d.rows)) : head.rows))
      .then((rows) => { state.texts = new Map(rows.map((r) => [r.n, r])); }, () => { state.noTexts = true; })
      .then(() => { state.loading = false; api.refresh(); });
  }

  // The choices of the open slot, asked again when the character or the slot changes. The answer before stays on screen.
  function askOptions(row) {
    const key = row.id + stable(api.value);
    if (key === state.asked) return;
    state.asked = key;
    state.error = '';
    if (state.answer && state.answer.id !== row.id) state.answer = null;
    api.ask('slot', { feat: { level: row.level, slot: row.slot } }).then((a) => {
      if (!a) return;
      state.answer = { id: row.id, options: a.options || [] };
      api.refresh();
    }, (e) => {
      if (e && e.name === 'AbortError') return;
      state.error = [e && e.message, e && e.fix].filter(Boolean).join(' ') || t('desk.err.network');
      api.refresh();
    });
  }

  function open(id) {
    state.open = id;
    state.q = ''; state.all = false; state.look = ''; state.scroll = 0; state.asked = ''; state.answer = null; state.error = '';
    api.refresh();
  }

  function pick(rows, row, name) {
    const feats = withFeat(api.value, api.base, row, name);
    const doc = api.doc;
    state.last = { doc, before: doc && doc.damage ? doc.damage.total.value : null, name: name || row.name, out: !name, after: stable(feats), text: '' };
    if (name) {
      const next = nextEmpty(rows.map((r) => (r.id === row.id ? { ...r, name } : r)), row.id);
      state.open = next ? next.id : '';
      if (next) state.go = next.id; else state.focus = 'ch:slot:' + row.id;
    } else state.focus = 'ch:slot:' + row.id;
    state.q = ''; state.all = false; state.look = ''; state.scroll = 0; state.asked = ''; state.answer = null;
    api.set({ feats });
    api.say(t(name ? 'desk.ch.feats.said.put' : 'desk.ch.feats.said.empty', { name: name || row.name, slot: row.label }));
    api.refresh();
  }

  // What the last choice did to the figure of the bar above, once it is priced.
  function lastLine() {
    const last = state.last;
    if (!last || last.before === null || stable(api.value.feats) !== last.after) return null;
    if (!last.text && api.doc && api.doc !== last.doc && api.doc.damage && (!api.store || api.store.status === 'idle')) {
      const c = fmt.change(api.doc.damage.total.value, last.before, { kind: 'dps' });
      last.text = t('desk.ch.feats.dps', { change: c.text });
      last.dir = c.dir;
    }
    return h('p', { class: 'ch-last' + (last.dir ? ' ' + last.dir : ''), role: 'status' },
      t(last.out ? 'desk.ch.feats.last.out' : 'desk.ch.feats.last', { name: last.name }), ' ', last.text || t('desk.ch.feats.pricing'));
  }

  // ---------------------------------------------------------------- the open slot

  function detail() {
    const name = state.look;
    if (!name) return [h('p', { class: 'hint ch-fine' }, t('desk.ch.feats.look')), h('p', { class: 'hint ch-touch' }, t('desk.ch.feats.look.touch'))];
    const row = state.texts && state.texts.get(name);
    const option = ((state.answer && state.answer.options) || []).find((o) => o.name === name);
    return [h('h5', null, name),
      option && option.ok === false && option.why ? h('p', { class: 'ch-why' }, option.why) : null,
      row && row.t ? paras(row.t).map((line) => h('p', null, line)) : h('p', { class: 'hint' }, t(state.noTexts ? 'desk.ch.feats.notexts' : state.texts ? 'desk.ch.feats.notext' : 'desk.ch.wait')),
      row && row.e ? [h('h6', null, t('desk.ch.feats.effects')), h('ul', null, row.e.map((x) => h('li', null, x)))] : null,
      row && row.r ? [h('h6', null, t('desk.ch.feats.needs')), h('ul', null, row.r.map((x) => h('li', null, x)))] : null,
      row && row.x ? h('p', { class: 'hint' }, t('desk.ch.feats.times', { n: row.x })) : null];
  }

  // In place, so that the list keeps its scroll and the focus stays.
  function look(name, from) {
    state.look = name;
    const box = from && from.closest && from.closest('.ch-open').querySelector('.ch-feat-text');
    if (box) box.replaceChildren(...detail().flat(3).filter(Boolean).map((n) => toDOM(n)));
  }

  const hit = (name) => matches(hayOf(name, state.texts && state.texts.get(name)), state.q);

  function filter(root) {
    const no = root.querySelector('.ch-feat-no');
    if (no) no.hidden = !(state.all || state.q);
    for (const ul of root.querySelectorAll('.ch-feat-options ul')) {
      const rank = (li) => nameRank(li.getAttribute('data-name'), state.q);
      ul.append(...[...ul.children].sort((a, b) => rank(a) - rank(b) || Number(a.getAttribute('data-i')) - Number(b.getAttribute('data-i'))));
    }
    let shown = 0;
    for (const li of root.querySelectorAll('li[data-name]')) {
      li.hidden = !hit(li.getAttribute('data-name'));
      if (!li.hidden && !li.closest('[hidden] li')) shown++;
    }
    root.querySelector('.ch-none').hidden = shown > 0;
  }

  function keys(e) {
    if (e.key === 'Escape') {
      e.stopPropagation(); e.preventDefault();
      const field = e.currentTarget.querySelector('.ch-search');
      if (state.q && field) { field.value = state.q = ''; filter(e.currentTarget); field.focus(); return; }
      state.focus = 'ch:slot:' + state.open;
      open('');
      return;
    }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const list = [...e.currentTarget.querySelectorAll('.ch-option')].filter((b) => b.offsetParent !== null);
    const i = list.indexOf(e.target);
    const next = e.key === 'ArrowDown' ? list[i + 1] : i > 0 ? list[i - 1] : e.currentTarget.querySelector('.ch-search');
    e.preventDefault();
    if (next) next.focus();
  }

  function option(rows, row, o, i) {
    const see = (e) => look(o.name, e.currentTarget);
    return h('li', { 'data-name': o.name, 'data-i': i, hidden: !hit(o.name) },
      h('button', { type: 'button', class: 'ch-option' + (o.ok === false ? ' no' : ''), 'data-k': 'ch:opt:' + row.id + ':' + o.name, 'aria-pressed': o.name === row.name ? 'true' : 'false',
        onclick: () => pick(rows, row, o.name), onfocus: see, onmouseenter: see },
      h('span', { class: 'ch-option-n' }, o.name), o.ok === false && o.why ? h('span', { class: 'ch-option-why' }, o.why) : null),
      h('button', { type: 'button', class: 'ch-about', 'data-k': 'ch:about:' + row.id + ':' + o.name, 'aria-label': t('desk.ch.feats.about', { name: o.name }), onclick: see }, '?'));
  }

  function choices(rows, row) {
    const answer = state.answer && state.answer.id === row.id ? state.answer : null;
    const options = answer ? answer.options : [];
    const yes = options.filter((o) => o.ok !== false), no = options.filter((o) => o.ok === false);
    const none = !!answer && !yes.some((o) => hit(o.name)) && !((state.all || state.q) && no.some((o) => hit(o.name)));
    return h('div', { class: 'ch-open', onkeydown: keys, role: 'group', 'aria-label': t('desk.ch.feats.choices', { slot: row.label, level: row.level }) },
      h('div', { class: 'ch-feat-bar' },
        h('input', { type: 'search', class: 'ch-search', 'data-k': 'ch:feat:q', value: state.q, placeholder: t('desk.ch.search'), 'aria-label': t('desk.ch.feats.search'), autocomplete: 'off',
          oninput: (e) => { state.q = e.target.value; filter(e.target.closest('.ch-open')); } }),
        row.name ? h('button', { type: 'button', class: 'key', 'data-k': 'ch:feat:clear', onclick: () => pick(rows, row, '') }, t('desk.ch.feats.clear')) : null),
      state.error ? h('p', { role: 'alert' }, state.error, ' ', h('button', { type: 'button', class: 'key', 'data-k': 'ch:feat:retry', onclick: () => { state.asked = ''; api.refresh(); } }, t('desk.retry'))) : null,
      !answer && !state.error ? h('p', { class: 'ch-wait', role: 'status' }, t('desk.ch.feats.wait')) : null,
      h('div', { class: 'ch-feat-cols' },
        h('div', { class: 'ch-feat-options' },
          h('ul', { 'aria-label': t('desk.ch.feats.allowed') }, byName(yes, state.q).map((o) => option(rows, row, o, options.indexOf(o)))),
          no.length ? [h('button', { type: 'button', class: 'ch-fold', 'data-k': 'ch:feat:all', 'aria-expanded': state.all || state.q ? 'true' : 'false', onclick: () => { state.all = !state.all; api.refresh(); } },
            t('desk.ch.feats.others', { n: no.length })),
          h('div', { class: 'ch-feat-no', hidden: !(state.all || state.q) }, h('ul', { 'aria-label': t('desk.ch.feats.notallowed') }, byName(no, state.q).map((o) => option(rows, row, o, options.indexOf(o)))))] : null,
          h('p', { class: 'ch-none', hidden: !answer || !none }, t('desk.ch.nomatch'))),
        h('div', { class: 'ch-feat-text', 'aria-live': 'polite' }, detail())));
  }

  // ---------------------------------------------------------------- the list

  function slotLine(rows, row) {
    const isOpen = state.open === row.id;
    return h('li', { class: 'ch-slot' + (row.name ? '' : row.optional ? ' empty optional' : ' empty') + (row.ok ? '' : ' bad') + (isOpen ? ' open' : '') },
      h('button', { type: 'button', class: 'ch-slot-k', 'data-k': 'ch:slot:' + row.id, 'aria-expanded': isOpen ? 'true' : 'false', onclick: () => open(isOpen ? '' : row.id) },
        h('span', { class: 'ch-slot-kind' }, row.label, row.optional ? ' ' + t('desk.ch.feats.optional') : ''),
        h('span', { class: 'ch-slot-n' }, row.name || t('desk.ch.feats.empty')),
        row.ok ? null : h('span', { class: 'ch-slot-why' }, h('b', null, t('desk.ch.feats.broken')), ' ', row.why)),
      isOpen ? choices(rows, row) : null);
  }

  function granted(level, list) {
    const shown = state.granted.has(level);
    return [h('button', { type: 'button', class: 'ch-fold', 'data-k': 'ch:granted:' + level, 'aria-expanded': shown ? 'true' : 'false',
      onclick: () => { if (!state.granted.delete(level)) state.granted.add(level); api.refresh(); } }, t(list.length === 1 ? 'desk.ch.feats.granted.one' : 'desk.ch.feats.granted.n', { n: list.length })),
    shown ? h('ul', { class: 'ch-granted' }, list.map((g) => h('li', null, g.name, ' ', h('small', null, t('desk.ch.feats.from', { from: g.from }))))) : null];
  }

  return {
    view(given) {
      api = given;
      const head = [h('h3', null, t('desk.ch.part.feats')), waiting(api), problemList(api)];
      const data = api.data, value = api.value;
      if (!data || !value) return h('div', null, head);
      loadTexts();
      const split = slotRows(data, value.feats), loose = split.loose;
      // the server also lists, as broken rows, the feats of levels above the one shown: they are planned, not slots
      const rows = split.rows.filter((r) => r.level <= value.level);
      const row = rows.find((r) => r.id === state.open);
      if (row) askOptions(row);
      const levels = [...new Set([...rows.map((r) => r.level), ...(data.granted || []).map((g) => g.level)])].sort((a, b) => a - b);
      // chosen for a level above the one shown: kept in the plan, neither broken nor to be removed
      const later = [...split.rows.filter((r) => r.level > value.level && r.name), ...loose.filter((f) => f.level > value.level)].sort((a, b) => a.level - b.level);
      const lost = loose.filter((f) => !(f.level > value.level));
      // an optional slot counts once something is in it
      const counted = rows.filter((r) => r.name || !r.optional);
      const empty = nextEmpty(rows, state.open);
      return h('div', null, head,
        h('div', { class: 'ch-feat-head' },
          h('p', null, t('desk.ch.feats.filled', { n: counted.filter((r) => r.name).length, of: counted.length })),
          empty ? h('button', { type: 'button', class: 'key', 'data-k': 'ch:feat:next', onclick: () => { state.go = empty.id; open(empty.id); } }, t('desk.ch.feats.next')) : null),
        lastLine(),
        lost.length ? h('section', { class: 'ch-loose' }, h('h4', null, t('desk.ch.feats.loose')),
          h('ul', null, lost.map((f, i) => h('li', null, t('desk.ch.feats.looseline', { name: f.name, level: f.level === null ? '?' : f.level, slot: f.slot || '?' }), ' ',
            api.stale ? null : h('button', { type: 'button', class: 'key', 'data-k': 'ch:loose:' + i, onclick: () => api.set({ feats: api.value.feats.filter((x) => x !== f) }) }, t('desk.ch.feats.remove')))))) : null,
        levels.map((level) => {
          const here = rows.filter((r) => r.level === level), given_ = (data.granted || []).filter((g) => g.level === level);
          return h('section', { class: 'ch-level', 'data-level': level }, h('h4', null, t('desk.ch.feats.level', { level })),
            here.length ? h('ul', null, here.map((r) => slotLine(rows, r))) : null,
            given_.length ? granted(level, given_) : null);
        }),
        later.length ? h('section', { class: 'ch-planned-feats' }, h('h4', null, t('desk.ch.feats.later', { level: value.level })),
          h('ul', null, later.map((f) => h('li', null, t('desk.ch.feats.laterline', { level: f.level, name: f.name }))))) : null);
    },
    // The list of choices keeps its scroll through a redraw, and the focus goes to the slot that opened next.
    mount(node) {
      node.addEventListener('scroll', (e) => { if (e.target.classList && e.target.classList.contains('ch-feat-options')) state.scroll = e.target.scrollTop; }, true);
      if (typeof MutationObserver === 'undefined') return;
      new MutationObserver(() => {
        const list = node.querySelector('.ch-feat-options');
        if (list) list.scrollTop = state.scroll;
        // the slot opened next comes to the top, under what stays on the screen; with a mouse the search takes the focus,
        // on a touch screen the slot does, so that no keyboard covers the choices
        const slot = state.go && [...node.querySelectorAll('.ch-slot-k')].find((el) => el.getAttribute('data-k') === 'ch:slot:' + state.go);
        if (slot) {
          state.go = '';
          slot.parentNode.scrollIntoView({ block: 'start' });
          const fine = typeof matchMedia !== 'function' || matchMedia('(pointer:fine)').matches;
          ((fine && slot.parentNode.querySelector('.ch-search')) || slot).focus({ preventScroll: true });
          return;
        }
        if (!state.focus) return;
        const to = [...node.querySelectorAll('[data-k]')].find((el) => el.getAttribute('data-k') === state.focus);
        if (to) { state.focus = ''; to.focus(); }
      }).observe(node, { childList: true });
    },
  };
}
