// Crafting: plan items of the game's crafting systems and add up what to gather. Rules: ../craft/plan.js. Data:
// web/data/craft-<system>.json (tools/crafting_data.py).
import { h } from '../vdom.js';
import { load } from '../data/load.js';
import * as rules from '../craft/plan.js';

const SEARCHABLE = 8;    // a list longer than this gets a search field
const NAMED = 6;         // other blanks named when a search finds nothing here

export async function mount(node, ctx) {
  const t = (k, v) => ctx.t('tools.crafting.' + k, v);
  const box = document.createElement('div');
  box.className = 'cr';
  node.replaceChildren(box);
  const data = {};
  const state = rules.readPlan(ctx.store.load(null));
  // `example`: the item shown is ours, not the player's: it is not kept until they change it.
  const ui = { at: 0, base: '', open: null, q: '', parts: [null, null, null], text: null, example: false };
  const wanted = ctx.params.get('s');

  const ensure = (keys) => Promise.all(keys.filter((k) => !data[k]).map(async (k) => { data[k] = await load(`craft-${k}.json`); }));
  try {
    await ensure([...new Set(state.items.map((i) => i.sys))]);
    state.items = state.items.filter((i) => rules.baseOf(data[i.sys], i)).map((i) => rules.clean(data[i.sys], i));
    let at = state.items.findIndex((i) => i.sys === wanted);
    if (at < 0 && (rules.SYSTEMS.includes(wanted) || !state.items.length)) {
      const key = rules.SYSTEMS.includes(wanted) ? wanted : rules.EXAMPLE_SYSTEM;
      await ensure([key]);
      ui.example = !state.items.length && key === rules.EXAMPLE_SYSTEM;
      at = state.items.push(ui.example ? rules.example(data[key]) : rules.newItem(data[key], key)) - 1;
    }
    ui.at = Math.max(0, at);
  } catch (e) {
    if (!e.missing) throw e;
    ctx.put(box, h('p', { class: 'hint' }, t('nodata')));
    return;
  }

  const item = () => state.items[ui.at];
  const full = () => state.items.length >= rules.MAX_ITEMS;
  const owned = () => new Set(state.owned);
  const draw = () => ctx.put(box, view());
  const focus = (key) => box.querySelector?.(`[data-k="${key}"]`)?.focus();
  function keep(message) {
    ui.text = null;
    const stored = ctx.store.save({ items: ui.example ? [] : state.items, owned: state.owned });
    draw();
    ctx.say(stored ? message || '' : t('notkept'));
  }
  function change(patch, message) {
    const next = { ...item(), ...patch };
    state.items[ui.at] = rules.clean(data[next.sys], next);
    ui.example = false;
    keep(message);
  }
  function show(at) {
    Object.assign(ui, { at, base: '', open: null, q: '' });
    ctx.setParams({ s: item().sys });
  }

  // A system chosen for an item with choices in it starts another item: nothing chosen is thrown away.
  async function system(key) {
    try { await ensure([key]); } catch { ctx.say(t('failed')); draw(); return; }
    const fresh = rules.newItem(data[key], key);
    const kept = !ui.example && Object.keys(item().picks).length > 0;
    if (kept && full()) { ctx.say(t('full', { n: rules.MAX_ITEMS })); draw(); return; }
    if (kept) state.items.splice(ui.at + 1, 0, fresh); else state.items[ui.at] = fresh;
    ui.example = false;
    show(kept ? ui.at + 1 : ui.at);
    keep(kept ? t('added.other') : '');
  }

  const field = (label, control) => h('label', null, h('span', null, label), control);
  const option = (value, text, current) => h('option', { value, selected: value === current }, text);
  const tick = (key, label, checked, onchange) => h('label', { class: 'tog' },
    h('input', { type: 'checkbox', checked, 'data-k': key, onchange }), h('span', null, label));
  const key = (k, label, onclick, more = {}) => h('button', { type: 'button', class: 'key', 'data-k': k, onclick, ...more }, label);
  // a search box redraws only the list under it, so that the text cursor stays where it is
  const filter = (k, label, value, set, part) => field(label, h('input', { type: 'search', value, 'data-k': k, autocomplete: 'off',
    oninput: (e) => { set(e.target.value); ctx.put(box.querySelector(`[data-part="${k}"]`), part()); } }));
  const titleOf = (i) => rules.baseOf(data[i.sys], i).n;

  function tabs() {
    if (state.items.length < 2) return null;
    return h('nav', { class: 'cr-plan', 'aria-label': t('plan') }, h('h2', null, t('plan')),
      h('ul', null, state.items.map((i, n) => h('li', null,
        h('button', { type: 'button', 'aria-pressed': String(n === ui.at), 'data-k': 'item:' + n, onclick: () => { ui.example = false; show(n); draw(); } },
          h('b', null, titleOf(i)), h('span', null, t('sys.' + i.sys)))))));
  }

  function bases() {
    const sys = data[item().sys];
    const q = ui.base.trim().toLowerCase();
    const current = rules.optionId(rules.baseOf(sys, item()));
    const found = sys.bases.filter((b) => rules.optionId(b) === current || !q || `${b.n} ${b.k || ''}`.toLowerCase().includes(q))
      .sort((a, b) => (a.l || 0) - (b.l || 0) || a.n.localeCompare(b.n, 'en'));
    return field(t(sys.levels ? 'kind' : 'base', { n: found.length }), h('select', { 'data-k': 'base', onchange: (e) => { ui.open = null; change({ base: e.target.value }); } },
      found.map((b) => option(rules.optionId(b), b.l ? t('atlevel', { name: b.n, level: b.l }) : b.n, current))));
  }

  function add() {
    state.items.push(rules.newItem(data[item().sys], item().sys));
    ui.example = false;
    show(state.items.length - 1);
    keep(t('added'));
  }
  function remove() {
    const name = titleOf(item());
    state.items.splice(ui.at, 1);
    show(Math.min(ui.at, state.items.length - 1));
    keep(t('removed', { name }));
    focus('add');
  }

  const group = (label, keys) => h('optgroup', { label }, keys.map((k) => option(k, t('sys.' + k), item().sys)));

  function pick() {
    const i = item();
    const sys = data[i.sys];
    const base = rules.baseOf(sys, i);
    return h('section', { class: 'pick' }, h('h2', null, t('item')),
      ui.example ? h('p', { class: 'example' }, h('span', null, t('example')),
        key('clear', t('example.clear'), () => { change({ picks: {} }, t('example.cleared')); focus('system'); })) : null,
      h('div', { class: 'form' },
        field(t('system'), h('select', { 'data-k': 'system', onchange: (e) => system(e.target.value) },
          group(t('systems.known'), rules.SYSTEMS.filter((k) => !rules.NO_INGREDIENTS.includes(k))),
          group(t('systems.unknown'), rules.NO_INGREDIENTS))),
        sys.bases.length > 12 ? filter('basefind', t('base.find'), ui.base, (v) => { ui.base = v; }, bases) : null,
        h('div', { 'data-part': 'basefind' }, bases()),
        sys.levels ? field(t('level'), h('input', { type: 'number', min: '1', max: String(rules.MAX_LEVEL), inputmode: 'numeric',
          value: String(rules.levelOf(i)), 'data-k': 'level', onchange: (e) => change({ level: rules.levelOf({ level: e.target.value }) }) })) : null,
        base.c?.length || base.u ? tick('have', t('have'), i.haveBase, (e) => change({ haveBase: e.target.checked })) : null),
      h('div', { class: 'row' },
        key('add', t('add'), add, { disabled: full() }),
        state.items.length > 1 ? key('remove', t('remove'), remove, { 'aria-label': t('remove.label', { name: titleOf(i) }) }) : null),
      full() ? h('p', { class: 'hint' }, t('full', { n: rules.MAX_ITEMS })) : null,
      sys.quests?.length ? h('details', { 'data-k': 'quests-box', open: ui.quests, ontoggle: (e) => { ui.quests = e.target.open; } },
        h('summary', { 'data-k': 'quests' }, t('quests')), h('ul', null, sys.quests.map((q) => h('li', null, q)))) : null);
  }

  function close(n) {
    ui.open = null;
    draw();
    focus('slot:' + n);
  }

  function choose(n, id) {
    const picks = { ...item().picks };
    if (id) picks[n] = id; else delete picks[n];
    const o = id && rules.choices(data[item().sys], item(), n).find((x) => rules.optionId(x) === id);
    ui.open = null;
    change({ picks }, o ? t('chosen', { slot: data[item().sys].slots[n], name: o.n }) : t('emptied', { slot: data[item().sys].slots[n] }));
    focus('slot:' + n);
  }

  // What the open slot offers: narrowed by the search and, for named recipes, by the parts pressed.
  function offered(n) {
    const sys = data[item().sys];
    const all = rules.choices(sys, item(), n);
    return rules.search(sys, all, ui.q, rules.levelOf(item()))
      .filter((o) => { const parts = rules.recipeParts(o); return !parts || ui.parts.every((p, at) => !p || parts[at] === p); });
  }

  function options(n) {
    const sys = data[item().sys];
    const level = rules.levelOf(item());
    const found = offered(n);
    const current = String(item().picks[n] ?? '');
    if (!found.length) {
      const others = rules.elsewhere(sys, item(), n, ui.q);
      const names = others.slice(0, NAMED).map((x) => t('where', x));
      if (others.length > NAMED) names.push(t('where.more', { n: others.length - NAMED }));
      return [h('p', { class: 'hint' }, t(ui.q.trim() || ui.parts.some(Boolean) ? 'find.none' : 'nothing')),
        names.length ? h('p', { class: 'hint' }, t('find.elsewhere', { names: names.join(', ') })) : null];
    }
    return h('ul', { class: 'opts', 'aria-label': t('choices', { slot: sys.slots[n], n: found.length }) }, found.map((o) => {
      const { main, more } = rules.optionText(sys, o, level);
      const rest = [o.l ? t('word.level.n', { level: o.l }) : '', more].filter(Boolean).join(' · ');
      const id = rules.optionId(o);
      return h('li', null, h('button', { type: 'button', 'data-k': 'opt:' + id, 'aria-pressed': String(id === current), onclick: () => choose(n, id) },
        h('b', null, main), rest ? [' ', h('span', null, rest)] : null));
    }));
  }

  // Element, gem and essence as three short rows of keys; the third press leaves one recipe, which is taken.
  function partKeys(n, all) {
    const recipes = all.map(rules.recipeParts);
    if (!recipes.every(Boolean)) return null;
    return ['element', 'gem', 'essence'].map((name, at) => h('div', { class: 'parts', role: 'group', 'aria-label': t('part.' + name) },
      h('span', null, t('part.' + name)),
      [...new Set(recipes.map((r) => r[at]))].map((value) => key(`part:${at}:${value}`, value, () => {
        ui.parts[at] = ui.parts[at] === value ? null : value;
        const left = offered(n);
        if (ui.parts.every(Boolean) && left.length === 1) return choose(n, rules.optionId(left[0]));
        draw();
        ctx.say(t('count', { n: left.length }));
      }, { 'aria-pressed': String(ui.parts[at] === value) }))));
  }

  function panel(n) {
    const all = rules.choices(data[item().sys], item(), n);
    return h('div', { class: 'picker', id: 'cr-picker', onkeydown: (e) => { if (e.key === 'Escape') { e.preventDefault(); close(n); } } },
      partKeys(n, all),
      all.length > SEARCHABLE ? filter('find', t('find'), ui.q, (v) => { ui.q = v; ctx.say(t('count', { n: offered(n).length })); }, () => options(n)) : null,
      h('div', { 'data-part': 'find' }, options(n)),
      item().picks[n] !== undefined ? key('empty', t('empty.this'), () => choose(n, '')) : null);
  }

  function openSlot(n) {
    if (ui.open === n) return close(n);
    ui.open = n;
    ui.q = '';
    ui.parts = [null, null, null];
    draw();
    box.querySelector?.('#cr-picker input, #cr-picker button')?.focus();
  }

  function slot(n) {
    const sys = data[item().sys];
    const o = rules.picked(sys, item(), n);
    const open = ui.open === n;
    const text = o ? rules.optionText(sys, o, rules.levelOf(item())).main : t('empty');
    return h('li', { class: open ? 'open' : null },
      h('div', { class: 'slot' },
        h('span', { class: 'sn' }, sys.slots[n]),
        h('span', { class: o ? 'sv' : 'sv none' }, text),
        key('slot:' + n, t(open ? 'close' : o ? 'change' : 'choose'), () => openSlot(n), {
          'aria-expanded': String(open), 'aria-controls': open ? 'cr-picker' : null,
          'aria-label': t(open ? 'close.label' : o ? 'change.label' : 'choose.label', { slot: sys.slots[n] }),
        })),
      open ? panel(n) : null);
  }

  function slots() {
    const base = rules.baseOf(data[item().sys], item());
    return h('section', { class: 'slots' }, h('h2', null, t('choicesof')),
      base.s.length ? h('ul', null, base.s.map(slot)) : h('p', { class: 'hint' }, t('noslots')));
  }

  function result() {
    const sys = data[item().sys];
    const done = rules.finished(sys, item());
    return h('section', { class: 'done' }, h('h2', null, t('finished')),
      h('p', null, h('strong', null, done.name), done.level ? ' ' + t('itemlevel', { level: done.level }) : null),
      done.effects.length ? h('ul', { class: 'fx' }, done.effects.map((x) => h('li', null, x))) : h('p', { class: 'hint' }, t('noeffect')));
  }

  function copy() {
    const words = { level: t('word.level'), gather: t('gather'), make: t('make'), atleast: t('word.atleast'), unknown: t('ingredients.some') };
    const text = rules.asText(data, state.items, owned(), words);
    const byHand = () => { ui.text = text; draw(); box.querySelector('textarea')?.select(); ctx.say(t('copy.hand')); };
    if (!navigator.clipboard) return byHand();
    return navigator.clipboard.writeText(text).then(() => ctx.say(t('copied')), byHand);
  }

  function ingredients() {
    const rows = rules.listing(data, state.items, owned());
    const own = (name, checked) => tick('own:' + name, name, checked, (e) => {
      state.owned = e.target.checked ? [...state.owned, name] : state.owned.filter((x) => x !== name);
      keep(t(e.target.checked ? 'ticked' : 'unticked', { name }));
    });
    const table = (kind) => {
      const left = rows[kind].filter((r) => !r.owned);
      return left.length ? h('table', null,
        h('caption', null, t(kind)),
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('owned')), h('th', { scope: 'col', class: 'n' }, t('need')))),
        h('tbody', null, left.map((r) => h('tr', null,
          h('th', { scope: 'row' }, own(r.name, false)),
          h('td', { class: 'n' }, r.least ? t('atleast', { n: r.need }) : String(r.need)))))) : null;
    };
    const had = [...rows.gather, ...rows.make].filter((r) => r.owned);
    // the items whose cost our sources do not state in full are named
    const missed = (none) => state.items.filter((i) => !!data[i.sys].noing === none && rules.unknownCost(data[i.sys], i))
      .map((i) => `${titleOf(i)}, ${t('sys.' + i.sys)}`).join('; ');
    const [none, part] = [missed(true), missed(false)];
    const any = rows.gather.length || rows.make.length;
    return h('section', { class: 'need' }, h('h2', null, t('ingredients')),
      none ? h('p', { class: 'unknown' }, t('notcounted', { names: none })) : null,
      part ? h('p', { class: 'unknown' }, t('partcounted', { names: part })) : null,
      any || !(none || part) ? h('p', { class: 'hint' }, t(any ? 'ingredients.how' : 'ingredients.none')) : null,
      [...rows.gather, ...rows.make].some((r) => r.least && !r.owned) ? h('p', { class: 'hint' }, t('ingredients.least')) : null,
      table('gather'), table('make'),
      had.length ? h('details', { 'data-k': 'had-box', open: ui.had, ontoggle: (e) => { ui.had = e.target.open; } },
        h('summary', { 'data-k': 'had' }, t('had', { n: had.length })),
        h('ul', { class: 'had' }, had.map((r) => h('li', null, own(r.name, true))))) : null,
      any ? key('copy', t('copy'), copy) : null,
      ui.text ? field(t('copy.hand'), h('textarea', { rows: '10', readonly: true, 'data-k': 'text' }, ui.text)) : null);
  }

  const link = (href, label) => h('a', { class: 'link', href, rel: 'noopener noreferrer' }, label);
  function view() {
    const from = (flag) => Object.values(data).some((sys) => sys[flag]);
    return [tabs(),
      h('div', { class: 'col' }, pick(), slots()),
      h('div', { class: 'col' }, result(), ingredients()),
      h('p', { class: 'src hint' },
        from('wiki') ? [t('source.wiki'), ' ', link('https://ddowiki.com', 'DDO Wiki'), ' ', t('source.licence'), ' ',
          link('https://creativecommons.org/licenses/by-sa/2.5/', 'CC BY-SA 2.5'), '. '] : null,
        from('builder') ? [t('source.effects'), ' ', link('https://github.com/Maetrim/DDOBuilderV2', 'DDO Builder'), '.'] : null)];
  }

  draw();
}
