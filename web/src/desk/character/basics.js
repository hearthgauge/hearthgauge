// The "basics" part of the Character tab: name, race, alignment, level, the heroic levels painted with classes, build points and scores,
// raises, tomes and the two presets. The interface is in README.md.
import { h, picker, stepper, budgetBar, problemList, t, waiting } from './kit.js';

// used until ref-rules.json has been read, and by a copy without game data; the server judges whatever is sent
const RULES = {
  abilities: ['Strength', 'Dexterity', 'Constitution', 'Intelligence', 'Wisdom', 'Charisma'], level_max: 36, heroic_levels: 20,
  raise_levels: [4, 8, 12, 16, 20, 24, 28, 32, 36], tomes: { ability: 8, racial_ap: 3, universal_ap: 4, destiny_points: 15 }, points: {},
};
const POOL = [28, 32, 34, 36];
const EXTRA_TOMES = ['racial_ap', 'universal_ap', 'destiny_points'];
const extraLabel = (k) => ({ racial_ap: t('desk.ch.basics.tome.racial'), universal_ap: t('desk.ch.basics.tome.universal'), destiny_points: t('desk.ch.basics.tome.destiny') })[k];
const signed = (n) => (n > 0 ? '+' + n : String(n || 0));

/** The classes of the heroic levels after painting `name` from level index `a` to `b` (either order), `count` levels in all. */
export function paint(classes, a, b, name, count) {
  const out = Array.from({ length: Math.max(classes.length, Math.max(a, b) + 1) }, (_, i) => classes[i] || '');
  for (let i = Math.max(0, Math.min(a, b)); i <= Math.min(count - 1, Math.max(a, b)); i++) out[i] = name;
  while (out.length && !out[out.length - 1]) out.pop();
  return out;
}

/** [[class, levels]] in the order first taken. */
export function totals(classes) {
  const n = new Map();
  for (const c of classes) if (c) n.set(c, (n.get(c) || 0) + 1);
  return [...n];
}

/**
 * A new level: the heroic levels are cut, or filled when they were complete: with what was planned for them when `plan` (the classes
 * before a cut) still agrees with what is left, else with the last class. Edits `v`.
 */
export function setLevel(v, level, heroic = 20, plan = []) {
  const before = Math.min(v.level, heroic), after = Math.min(level, heroic);
  const classes = (v.classes || []).slice(0, after);
  const last = [...classes].reverse().find(Boolean);
  const kept = classes.every((c, i) => c === plan[i]);
  if (last && (v.classes || []).length >= before) while (classes.length < after) classes.push((kept && plan[classes.length]) || last);
  v.level = level;
  v.classes = classes;
}

/** Sets one tome; a zero the build as opened did not list is left out, so that back to as opened is no change. Edits `v`. */
export function setTome(v, base, key, n) {
  v.tomes = { ...(v.tomes || {}) };
  if (!n && !(base && base.tomes && key in base.tomes)) delete v.tomes[key];
  else v.tomes[key] = n;
}

export default function createPart() {
  const state = { name: null, raceOpen: false, race: { q: '' }, brush: '', at: 0, plan: [] };
  let rules = RULES, races = null, asked = false, drag = null;

  function loadRef(api) {
    if (asked || !api.load) return;
    asked = true;
    // a copy without game data has neither file: the part then says less about a race and keeps the fallback numbers
    Promise.resolve(api.load('ref-rules.json')).then((d) => { if (d && d.level_max) { rules = { ...RULES, ...d }; api.refresh(); } }, () => {});
    Promise.resolve(api.load('ref-races.json')).then((d) => { if (d && d.rows) { races = new Map(d.rows.map((r) => [r.n, r])); api.refresh(); } }, () => {});
  }

  const poolOf = (data, race) => {
    const row = (data.races || []).find((r) => r.name === race);
    const pool = (row && row.points) || rules.points[race] || POOL;
    return { all: pool, unique: [...new Set(pool)] };
  };

  // what a race gives, in one line
  function gives(row) {
    const ref = races && races.get(row.name);
    const parts = Object.entries(row.scores || (ref && ref.ab) || {}).filter(([, n]) => n).map(([a, n]) => a + ' ' + signed(n));
    if (row.iconic) parts.push(t('desk.ch.basics.iconic'));
    if (ref) {
      for (const [level, what] of ref.pick || []) parts.push(t('desk.ch.basics.race.pick', { level, what }));
      if (ref.trees && ref.trees.length) parts.push(t('desk.ch.basics.race.tree', { tree: ref.trees.join(', ') }));
    }
    return parts.join('. ') || t('desk.ch.basics.race.none');
  }

  function setRace(api, name) {
    state.raceOpen = false;
    state.race.q = '';
    const old = poolOf(api.data, api.value.race);
    api.change((v) => {
      if (v.stances) v.stances = v.stances.map((s) => (s === v.race ? name : s));      // a file lists the race among its stances
      v.race = name;
      const now = poolOf(api.data, name);
      const i = old.all.indexOf(v.points);       // a veteran stays a veteran when the new race offers other numbers
      if (v.points !== null && !now.all.includes(v.points) && i >= 0) v.points = now.all[Math.min(i, now.all.length - 1)];
    });
    api.say(t('desk.ch.basics.race.now', { name }));
  }

  function identity(api) {
    const v = api.value, data = api.data;
    const row = (data.races || []).find((r) => r.name === v.race) || { name: v.race, scores: {} };
    const auto = races && races.get(v.race) && races.get(v.race).auto;
    return h('section', { class: 'ch-b-id', 'aria-label': t('desk.ch.basics.identity') },
      h('label', { class: 'ch-b-field' }, h('span', null, t('desk.ch.basics.name')),
        h('input', { type: 'text', class: 'ch-search', 'data-k': 'ch:name', maxlength: 200, autocomplete: 'off', value: state.name === null ? v.name || '' : state.name,
          onfocus: (e) => { const end = e.target.value.length; if (e.target.setSelectionRange) e.target.setSelectionRange(end, end); },
          oninput: (e) => { state.name = e.target.value; },
          onchange: (e) => { state.name = null; api.set({ name: e.target.value }); } })),
      h('div', { class: 'ch-b-race' },
        h('div', { class: 'ch-b-line' }, h('span', null, t('desk.ch.basics.race')), h('b', null, v.race || t('desk.ch.basics.none')),
          h('button', { type: 'button', class: 'key', 'data-k': 'ch:race', 'aria-expanded': state.raceOpen ? 'true' : 'false',
            onclick: () => { state.raceOpen = !state.raceOpen; api.refresh(); } }, t(state.raceOpen ? 'desk.ch.basics.race.close' : 'desk.ch.basics.race.change'))),
        h('p', { class: 'hint' }, gives(row), auto ? '. ' + t('desk.ch.basics.race.auto', { list: auto.join(', ') }) : ''),
        state.raceOpen ? picker({ k: 'ch:races', label: t('desk.ch.basics.race'), value: v.race, state: state.race, onPick: (name) => setRace(api, name),
          options: (data.races || []).map((r) => ({ name: r.name, ok: true, note: gives(r) })) }) : null));
  }

  function alignment(api) {
    const v = api.value;
    return h('section', null, h('h4', null, t('desk.ch.basics.alignment')),
      h('div', { class: 'ch-b-choices', role: 'group', 'aria-label': t('desk.ch.basics.alignment') }, (api.data.alignments || []).map((a) =>
        h('button', { type: 'button', class: 'key ch-b-choice' + (a.ok ? '' : ' no'), 'data-k': 'ch:al:' + a.name, 'aria-pressed': a.name === v.alignment ? 'true' : 'false',
          onclick: () => api.set({ alignment: a.name }) }, h('span', null, a.name), a.ok || !a.why ? null : h('small', null, a.why)))));
  }

  function level(api) {
    const v = api.value, max = rules.level_max;
    const go = (n) => {
      if (n === v.level) return;
      const now = v.classes || [];
      // the classes above the level looked at stay in mind, to come back with it
      if (!(state.plan.length > now.length && now.every((c, i) => c === state.plan[i]))) state.plan = [...now];
      api.change((x) => setLevel(x, n, rules.heroic_levels, state.plan));
    };
    return h('div', { class: 'ch-b-level' },
      stepper({ k: 'ch:level', label: t('desk.ch.basics.level'), value: v.level, min: 1, max: Math.max(max, v.level), onChange: go }),
      h('div', { class: 'ch-b-choices', role: 'group', 'aria-label': t('desk.ch.basics.level.jump') }, [1, 20, 30, max].map((n) =>
        h('button', { type: 'button', class: 'key', 'data-k': 'ch:level:' + n, 'aria-pressed': n === v.level ? 'true' : 'false', onclick: () => go(n) },
          t('desk.ch.basics.level.to', { n })))));
  }

  const brushOf = (api) => {
    const v = api.value;
    return state.brush || [...(v.classes || [])].reverse().find(Boolean) || ((api.data.classes || []).find((c) => c.ok) || {}).name || '';
  };
  const heroicCount = (v) => Math.min(v.level, rules.heroic_levels);
  const shownClasses = (api) => (drag ? paint(api.value.classes || [], drag.from, drag.to, drag.brush, heroicCount(api.value)) : api.value.classes || []);

  function commit(api, from, to, name) {
    const count = heroicCount(api.value);
    const next = paint(api.value.classes || [], from, to, name, count);
    state.at = to;
    if (next.join('|') === (api.value.classes || []).join('|')) { api.refresh(); return; }
    api.set({ classes: next });
    api.say(t('desk.ch.basics.painted', { from: Math.min(from, to) + 1, to: Math.max(from, to) + 1, name }));
  }

  function cellKeys(api, e, i) {
    const count = heroicCount(api.value);
    const next = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: count - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    if (next < 0 || next >= count) return;
    state.at = next;
    const list = e.target.parentNode && e.target.parentNode.children;
    if (list && list[next]) { e.target.tabIndex = -1; list[next].tabIndex = 0; list[next].focus(); }
    if (e.shiftKey) commit(api, i, next, brushOf(api));
  }

  function strip(api) {
    const v = api.value, count = heroicCount(v), classes = shownClasses(api), used = totals(classes).map(([c]) => c);
    const at = Math.min(state.at, count - 1);
    return h('div', { class: 'ch-strip', role: 'group', 'aria-label': t('desk.ch.basics.strip') }, Array.from({ length: count }, (_, i) => {
      const name = classes[i] || '';
      const said = t('desk.ch.basics.cell', { level: i + 1, name: name || t('desk.ch.basics.none') });
      return h('button', { type: 'button', class: 'ch-lv ' + (name ? 'ch-c' + used.indexOf(name) % 3 : 'ch-empty'), 'data-lv': i, 'data-k': 'ch:lv:' + i,
        tabindex: i === at ? 0 : -1, title: said,
        // a pointer paints through the listeners of mount(); a click without a pointer comes from Enter, Space or a screen reader
        onclick: (e) => { if (!e.detail) commit(api, i, i, brushOf(api)); },
        onkeydown: (e) => cellKeys(api, e, i) },
        h('small', null, h('span', { class: 'vh' }, t('desk.ch.basics.level') + ' '), i + 1), h('span', null, name || t('desk.ch.basics.empty')));
    }));
  }

  function classes(api) {
    const v = api.value, data = api.data, count = heroicCount(v), brush = brushOf(api);
    const list = data.classes || [];
    const picked = list.find((c) => c.name === brush);
    const used = totals(v.classes || []);
    const quick = [...new Set([...used.map(([c]) => c), brush])].filter(Boolean);
    const free = count - used.reduce((n, [, k]) => n + k, 0);
    return h('section', { class: 'ch-b-classes' }, h('h4', null, t('desk.ch.basics.classes')),
      h('div', { class: 'ch-b-line' },
        h('label', { class: 'ch-b-field' }, h('span', null, t('desk.ch.basics.brush')),
          h('select', { class: 'ch-b-select', 'data-k': 'ch:brush', onchange: (e) => { state.brush = e.target.value; api.refresh(); } }, list.map((c) =>
            h('option', { value: c.name, selected: c.name === brush }, c.ok || !c.why ? c.name : t('desk.ch.basics.class.no', { name: c.name, why: c.why }))))),
        h('div', { class: 'ch-b-choices', role: 'group', 'aria-label': t('desk.ch.basics.brush.used') }, quick.map((name) =>
          h('button', { type: 'button', class: 'key', 'data-k': 'ch:brush:' + name, 'aria-pressed': name === brush ? 'true' : 'false',
            onclick: () => { state.brush = name; api.refresh(); } }, name))),
        h('button', { type: 'button', class: 'key', 'data-k': 'ch:fill', disabled: !brush, onclick: () => commit(api, 0, count - 1, brush) },
          t(count === 1 ? 'desk.ch.basics.fill.one' : 'desk.ch.basics.fill', { n: count }))),
      picked && !picked.ok && picked.why ? h('p', { class: 'ch-b-why' }, t('desk.ch.basics.class.no', { name: picked.name, why: picked.why })) : null,
      h('p', { class: 'hint' }, t('desk.ch.basics.strip.how')),
      strip(api),
      h('p', { class: 'ch-b-totals' }, used.length ? used.map(([c, n]) => c + ' ' + n).join(', ') : t('desk.ch.basics.noclass'),
        free > 0 ? '. ' + t('desk.ch.basics.free', { n: free }) : ''),
      v.level > 30 ? h('p', { class: 'hint' }, t('desk.ch.basics.epic.both', { level: v.level }))
        : v.level > 20 ? h('p', { class: 'hint' }, t('desk.ch.basics.epic', { level: v.level })) : null);
  }

  function scores(api) {
    const v = api.value, data = api.data, pool = poolOf(data, v.race);
    const budget = data.budgets && data.budgets.points;
    const set = (ability, n) => api.change((x) => { x.scores = { ...x.scores, [ability]: n }; });
    return h('section', { class: 'ch-b-scores' }, h('h4', null, t('desk.ch.basics.points')),
      h('div', { class: 'ch-b-choices', role: 'group', 'aria-label': t('desk.ch.basics.points') }, pool.unique.map((n) =>
        h('button', { type: 'button', class: 'key', 'data-k': 'ch:pts:' + n, 'aria-pressed': n === v.points ? 'true' : 'false', onclick: () => api.set({ points: n }) },
          t('desk.ch.basics.points.n', { n })))),
      budget ? budgetBar({ label: t('desk.ch.basics.spent'), spent: budget.spent, of: budget.of }) : null,
      !v.scores ? h('p', null, t('desk.ch.basics.noscores'), ' ', h('button', { type: 'button', class: 'key', 'data-k': 'ch:sc:start',
        onclick: () => api.set({ scores: Object.fromEntries(rules.abilities.map((a) => [a, 8])) }) }, t('desk.ch.basics.noscores.set')))
        : h('ul', { class: 'ch-b-rows' }, rules.abilities.map((ability) => {
          const base = v.scores[ability];
          const row = (data.scores || []).find((s) => s.ability === ability) || {};
          const delta = row.base === undefined ? 0 : base - row.base;
          return h('li', null,
            stepper({ k: 'ch:sc:' + ability, label: ability, value: base, min: Math.min(8, base), max: Math.max(18, base), onChange: (n) => set(ability, n) }),
            h('p', { class: 'ch-b-parts' },
              h('span', null, row.next_cost && !delta ? t('desk.ch.basics.next', { n: row.next_cost }) : delta ? t('desk.ch.wait') : t('desk.ch.basics.next.none')),
              h('span', null, t('desk.ch.basics.race.bonus', { n: signed(row.race) })),
              h('span', null, t('desk.ch.basics.raises.bonus', { n: signed(row.raises) })),
              h('span', null, t('desk.ch.basics.tome.bonus', { n: signed(row.tome) })),
              h('b', null, row.total === undefined ? '' : t('desk.ch.basics.total', { n: row.total + delta }))));
        })));
  }

  function raises(api) {
    const v = api.value, levels = rules.raise_levels.filter((n) => n <= v.level);
    const all = (ability) => api.change((x) => { x.raises = { ...x.raises }; for (const n of levels) x.raises[n] = ability; });
    return h('section', { class: 'ch-b-raises' }, h('h4', null, t('desk.ch.basics.raises')),
      !levels.length ? h('p', { class: 'hint' }, t('desk.ch.basics.raises.none', { level: rules.raise_levels[0] })) : [
        h('div', { class: 'ch-b-choices', role: 'group', 'aria-label': t('desk.ch.basics.raises.all') }, h('span', null, t('desk.ch.basics.raises.all')),
          rules.abilities.map((a) => h('button', { type: 'button', class: 'key', 'data-k': 'ch:rall:' + a, 'aria-pressed': levels.every((n) => v.raises[n] === a) ? 'true' : 'false',
            onclick: () => all(a) }, a))),
        h('div', { class: 'ch-b-grid' }, levels.map((n) => h('label', { class: 'ch-b-field' }, h('span', null, t('desk.ch.basics.raises.at', { n })),
          h('select', { class: 'ch-b-select', 'data-k': 'ch:raise:' + n,
            onchange: (e) => api.change((x) => { x.raises = { ...x.raises }; if (e.target.value) x.raises[n] = e.target.value; else delete x.raises[n]; }) },
            h('option', { value: '', selected: !v.raises[n] }, t('desk.ch.basics.none')),
            rules.abilities.map((a) => h('option', { value: a, selected: v.raises[n] === a }, a))))))]);
  }

  function tomes(api) {
    const v = api.value, have = v.tomes || {};
    const set = (key, n) => api.change((x) => setTome(x, api.base, key, n));
    const all = () => api.change((x) => { for (const a of rules.abilities) setTome(x, api.base, a, rules.tomes.ability); });
    const none = () => api.change((x) => { for (const k of [...rules.abilities, ...EXTRA_TOMES]) setTome(x, api.base, k, 0); });
    const one = (key, label, most) => stepper({ k: 'ch:tome:' + key, label, value: have[key] || 0, min: 0, max: Math.max(most, have[key] || 0), onChange: (n) => set(key, n) });
    return h('section', { class: 'ch-b-tomes' }, h('h4', null, t('desk.ch.basics.tomes')),
      h('div', { class: 'ch-b-choices' },
        h('button', { type: 'button', class: 'key', 'data-k': 'ch:tomes:all', onclick: all }, t('desk.ch.basics.tomes.all', { n: rules.tomes.ability })),
        h('button', { type: 'button', class: 'key', 'data-k': 'ch:tomes:none', onclick: none }, t('desk.ch.basics.tomes.none'))),
      h('div', { class: 'ch-b-grid' }, rules.abilities.map((a) => one(a, t('desk.ch.basics.tome.of', { ability: a }), rules.tomes.ability)),
        EXTRA_TOMES.map((k) => one(k, extraLabel(k), rules.tomes[k]))));
  }

  // the preset the character matches, so that the current start shows
  function startOf(api) {
    const v = api.value, pool = poolOf(api.data, v.race).all, have = v.tomes || {};
    const tomes = (of) => [...rules.abilities, ...EXTRA_TOMES].every((k) => (have[k] || 0) === of(k));
    const lived = Object.values(v.past_lives || {}).some((g) => Object.values(g).some(Boolean));
    if (v.points === pool[0] && !lived && tomes(() => 0)) return 'first';
    return v.points === pool[pool.length - 1] && tomes((k) => (rules.abilities.includes(k) ? rules.tomes.ability : rules.tomes[k])) ? 'veteran' : '';
  }

  function presets(api) {
    const now = startOf(api);
    const set = (veteran) => {
      api.change((x) => {
        const pool = poolOf(api.data, x.race).all;
        x.points = veteran ? pool[pool.length - 1] : pool[0];
        for (const k of [...rules.abilities, ...EXTRA_TOMES]) setTome(x, api.base, k, veteran ? (rules.abilities.includes(k) ? rules.tomes.ability : rules.tomes[k]) : 0);
        if (!veteran) x.past_lives = { class: {}, race: {}, epic: {}, iconic: {} };
      });
      api.say(t(veteran ? 'desk.ch.basics.preset.veteran.done' : 'desk.ch.basics.preset.first.done'));
    };
    return h('section', { class: 'ch-b-presets' }, h('h4', null, t('desk.ch.basics.presets')),
      h('div', { class: 'ch-b-choices' },
        h('button', { type: 'button', class: 'key', 'data-k': 'ch:preset:first', 'aria-pressed': now === 'first' ? 'true' : 'false', onclick: () => set(false) }, t('desk.ch.basics.preset.first')),
        h('button', { type: 'button', class: 'key', 'data-k': 'ch:preset:veteran', 'aria-pressed': now === 'veteran' ? 'true' : 'false', onclick: () => set(true) }, t('desk.ch.basics.preset.veteran'))),
      h('p', { class: 'hint' }, t('desk.ch.basics.preset.how')));
  }

  return {
    view(api) {
      loadRef(api);
      const wait = waiting(api);
      return h('div', null, h('h3', null, t('desk.ch.part.basics')), wait, problemList(api),
        wait ? null : [presets(api), identity(api), alignment(api), level(api), classes(api), scores(api), raises(api), tomes(api)]);
    },
    // painting with a pointer: listeners on the part's own node, so that they outlive the redraws of a stroke
    mount(node, api) {
      const cellAt = (el) => (el && el.closest ? el.closest('[data-lv]') : null);
      const index = (cell) => Number(cell.getAttribute('data-lv'));
      node.addEventListener('pointerdown', (e) => {
        const cell = cellAt(e.target);
        if (!cell || e.button > 0 || !api.value || !api.data) return;
        const brush = brushOf(api);
        if (!brush) return;
        e.preventDefault();
        if (node.setPointerCapture) node.setPointerCapture(e.pointerId);
        drag = { from: index(cell), to: index(cell), brush };
        state.at = drag.to;
        if (cell.focus) cell.focus({ preventScroll: true });
        api.refresh();
      });
      node.addEventListener('pointermove', (e) => {
        if (!drag) return;
        const cell = cellAt(node.ownerDocument.elementFromPoint(e.clientX, e.clientY));
        if (!cell || index(cell) === drag.to) return;
        drag.to = index(cell);
        api.refresh();
      });
      node.addEventListener('pointerup', () => {
        if (!drag) return;
        const d = drag;
        drag = null;
        commit(api, d.from, d.to, d.brush);
      });
      node.addEventListener('pointercancel', () => { if (drag) { drag = null; api.refresh(); } });
    },
  };
}
