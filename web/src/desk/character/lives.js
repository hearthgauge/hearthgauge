// The "lives" part of the Character tab: a compact table of the past lives (name, what one gives in a line, count), a search, "all" and
// "none" for everything and per group; the line opens into the full text. See README.md.
import { h, matches, stepper, problemList, t, waiting } from './kit.js';

export const GROUPS = ['class', 'race', 'epic', 'iconic'];
const title = (group) => ({ class: t('desk.ch.lives.class'), race: t('desk.ch.lives.race'), epic: t('desk.ch.lives.epic'), iconic: t('desk.ch.lives.iconic') })[group];

/** Sets the count of some past lives of a group; a zero the build as opened did not list is left out. Edits `v`. */
export function setLives(v, base, group, counts) {
  const lives = { ...(v.past_lives || {}) };
  const held = { ...(lives[group] || {}) };
  const opened = (base && base.past_lives && base.past_lives[group]) || {};
  for (const [name, n] of counts) {
    if (!n && !(name in opened)) delete held[name];
    else held[name] = n;
  }
  lives[group] = held;
  v.past_lives = lives;
}

/** What one past life gives, in one line: "Haggle +1 / Wisdom +1 / Racial AP +1" for the three tiers of a race. */
export function short(gives) {
  const text = String(gives || '').replace(/\s+/g, ' ').trim();
  if (/^Tier ?1:/.test(text)) {
    return text.split(/Tier ?\d:\s*/).filter(Boolean).map((part) => {
      const x = part.trim().replace(/\.$/, '');
      const m = x.match(/^([+-]\d+%?)\s+(.*)$/);
      return m ? m[2].replace(/Racial Tree Action [Pp]oint/, 'Racial AP') + ' ' + m[1] : x;
    }).join(' / ');
  }
  const cut = text.replace(/^(Each time you acquire this feat,? you gain|You gain|Grants)\s+/i, '');
  return cut.charAt(0).toUpperCase() + cut.slice(1);
}

export default function createPart() {
  const state = { q: '', full: new Set() };
  const hit = (r) => matches(r.name + ' ' + r.gives, state.q);

  // in place, so that the field keeps its caret
  function filter(root) {
    for (const section of root.querySelectorAll('.ch-l-group')) {
      let shown = 0;
      for (const li of section.querySelectorAll('li[data-name]')) { li.hidden = !matches(li.getAttribute('data-name'), state.q); if (!li.hidden) shown++; }
      section.hidden = !shown;
    }
  }

  function line(api, key, r, count, set) {
    const id = key + ':' + r.name, full = state.full.has(id);
    const gives = h('button', { type: 'button', class: 'ch-l-gives', 'data-k': 'ch:pl:more:' + id, 'aria-expanded': full ? 'true' : 'false',
      onclick: () => { if (!state.full.delete(id)) state.full.add(id); api.refresh(); } }, full ? r.gives : short(r.gives));
    return h('li', { class: [count ? 'on' : '', full ? 'full' : ''].filter(Boolean).join(' '), 'data-name': r.name + ' ' + r.gives, hidden: !hit(r) },
      stepper({ k: 'ch:pl:' + id, label: r.name, value: count, min: 0, max: r.max, note: gives, onChange: (n) => set([[r.name, n]]) }));
  }

  // every group at once: one change
  function everything(api, lives) {
    const set = (to) => api.change((v) => { for (const key of GROUPS) setLives(v, api.base, key, lives.filter((r) => r.group === key).map((r) => [r.name, to(r)])); });
    const count = (r) => ((api.value.past_lives || {})[r.group] || {})[r.name] || 0;
    const bulk = (words, k, to, off) => h('button', { type: 'button', class: 'key', 'data-k': 'ch:pl:' + k, disabled: off, onclick: () => set(to) }, t(words));
    return h('div', { class: 'ch-l-top' },
      h('input', { type: 'search', class: 'ch-search', 'data-k': 'ch:pl:q', value: state.q, placeholder: t('desk.ch.search'), 'aria-label': t('desk.ch.lives.search'), autocomplete: 'off',
        oninput: (e) => { state.q = e.target.value; filter(e.target.closest('.ch-l-all')); } }),
      bulk('desk.ch.lives.every', 'every', (r) => r.max, lives.every((r) => count(r) === r.max)),
      bulk('desk.ch.lives.nothing', 'nothing', () => 0, !lives.some(count)));
  }

  function group(api, key, rows) {
    const held = (api.value.past_lives && api.value.past_lives[key]) || {};
    const count = (r) => held[r.name] || 0;
    const set = (counts) => api.change((v) => setLives(v, api.base, key, counts));
    const taken = rows.reduce((n, r) => n + count(r), 0), most = rows.reduce((n, r) => n + r.max, 0);
    const bulk = (words, k, to, off) => h('button', { type: 'button', class: 'key', 'data-k': 'ch:pl:' + key + ':' + k, disabled: off,
      'aria-label': t(words + '.of', { group: title(key) }), onclick: () => set(rows.map((r) => [r.name, to(r)])) }, t(words));
    return h('section', { class: 'ch-l-group', 'aria-label': title(key), hidden: !rows.some(hit) },
      h('header', null, h('h4', null, title(key)), h('span', null, t('desk.ch.of', { spent: taken, of: most })),
        bulk('desk.ch.lives.all', '*all', (r) => r.max, rows.every((r) => count(r) === r.max)),
        bulk('desk.ch.lives.none', '*none', () => 0, taken === 0)),
      h('ul', null, rows.map((r) => line(api, key, r, count(r), set))));
  }

  return {
    view(api) {
      const wait = waiting(api);
      const lives = (api.data && api.data.past_lives) || [];
      return h('div', null, h('h3', null, t('desk.ch.part.lives')), wait, problemList(api),
        wait ? null : h('div', { class: 'ch-l-all' }, everything(api, lives), GROUPS.map((key) => {
          const rows = lives.filter((r) => r.group === key);
          return rows.length ? group(api, key, rows) : null;
        })));
    },
  };
}
