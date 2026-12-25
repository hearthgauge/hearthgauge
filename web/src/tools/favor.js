// Favor: quests ticked per character, favor per patron and what it opens, and the quests to run next. Rules:
// ../favor/favor.js. Data: web/data/favor.json.
import { h } from '../vdom.js';
import { load } from '../data/load.js';
import * as chars from '../sagas/chars.js';
import { picker } from '../sagas/picker.js';
import { fold, matches, words } from '../data/find.js';
import * as rules from '../favor/favor.js';

const PAGE = 50;
const WANT = ['c', 'n', 'h', 'e'];
const PLAN = 10;          // quests of the list to run shown at first

export async function mount(node, ctx) {
  const t = (k, v) => ctx.t('tools.favor.' + k, v);
  const box = document.createElement('div');
  box.className = 'fv';
  node.replaceChildren(box);
  let data;
  try { data = await load('favor.json'); } catch (e) {
    if (!e.missing) throw e;
    ctx.put(box, h('p', { class: 'hint' }, t('nodata')));
    return;
  }
  const FIRST = t('char.first');
  let state = chars.normalise(ctx.store.load(), rules.cleanDone, FIRST);
  // doomed: the character whose remove key was pressed once; undo: the ticks before the last "mark all"
  const ui = { patron: ctx.params.get('patron') || '', at: '', run: 'e', level: 0, raids: true, packs: new Set(), q: '', upto: 0,
    shown: PAGE, planned: PLAN, doomed: 0, undo: null };
  if (!data.patrons.some((p) => p.n === ui.patron)) ui.patron = '';
  const quests = data.quests.map((q) => ({ ...q, s: fold([q.n, q.epic || '', q.a].join(' ')) }));
  const packs = [...new Set(quests.map((q) => q.a))].sort((a, b) => a.localeCompare(b, 'en'));
  const tiersOf = (name) => (name ? data.patrons.find((p) => p.n === name).tiers : data.total);

  const draw = () => ctx.put(box, view());
  function keep(next, message) {
    ui.doomed = 0;
    state = next;
    const stored = ctx.store.save(state);
    draw();
    ctx.say(stored ? message || '' : t('notkept'));
  }
  const done = () => chars.current(state).done;
  const setDone = (next, message) => keep(chars.change(state, (c) => ({ ...c, done: next })), message);
  const tick = (id, letter, message) => { ui.undo = null; setDone(rules.mark(done(), id, letter), message); };
  const focus = (key) => box.querySelector?.(`[data-k="${key}"]`)?.focus();
  const choose = (patron) => {
    Object.assign(ui, { patron, at: '', shown: PAGE, planned: PLAN, rewards: !!patron, doomed: 0 });
    ctx.setParams({ patron });
  };
  const set = (key) => (e) => { ui[key] = e.target.type === 'checkbox' ? e.target.checked : e.target.value; ui.planned = PLAN; draw(); };

  // Removing a character takes a second press, on a key that says whom and how much is lost.
  function fromPicker(next, message) {
    if (message === t('char.removed') && ui.doomed !== state.cur) {
      ui.doomed = state.cur;
      draw();
      ctx.say(sure());
      return;
    }
    ui.undo = null;
    keep(next, message);
  }
  const sure = () => {
    const n = Object.keys(done()).length;
    return t(n === 1 ? 'char.sure.one' : 'char.sure', { name: chars.current(state).name, n });
  };

  // a patron pressed in the table: its panel comes into view
  function show(patron, label) {
    choose(patron);
    draw();
    const panel = box.querySelector?.('.fv-next');
    const top = panel?.getBoundingClientRect?.().top;
    if (top !== undefined && (top < 0 || top > window.innerHeight / 2)) panel.scrollIntoView({ block: 'start' });
    ctx.say(t('shown', { patron: label }));
  }

  const region = (label, table) => h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': label }, table);
  const field = (label, control) => h('label', null, h('span', null, label), control);
  const choice = (key, value, options, onchange) => h('select', { 'data-k': key, onchange },
    options.map(([v, text]) => h('option', { value: v, selected: String(v) === String(value) }, text)));

  function patronTable(sum) {
    const rows = [...data.patrons.map((p) => ({ name: p.n, label: p.n, tiers: p.tiers, ...(sum.by.get(p.n) || { have: 0, max: 0 }) })),
      { name: '', label: t('total'), tiers: data.total, ...sum.total }];
    return region(t('patrons'), h('table', { class: 'patrons' },
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('patron')), h('th', { scope: 'col', class: 'n' }, t('have')),
        h('th', { scope: 'col', class: 'n' }, t('next')), h('th', { scope: 'col' }, t('gives')))),
      h('tbody', null, rows.map((r) => {
        const tier = rules.nextTier(r.tiers, r.have);
        return h('tr', { class: r.name === ui.patron ? 'cur' : null },
          h('th', { scope: 'row' }, h('button', { type: 'button', class: 'link', 'aria-pressed': String(r.name === ui.patron), 'data-k': 'p:' + r.name,
            onclick: () => show(r.name, r.label) }, r.label)),
          h('td', { class: 'n have' }, `${r.have} / ${r.max}`),
          h('td', { class: 'n next', 'data-label': t('next') }, tier ? [String(tier.at), h('small', null, t('missing', { n: tier.at - r.have }))] : t('allreached')),
          h('td', { class: 'gives' }, tier ? tier.gives || t('unrecorded') : ''));
      }))));
  }

  function rewards(have) {
    const tiers = tiersOf(ui.patron);
    return h('details', { 'data-k': 'rewards-box', open: ui.rewards, ontoggle: (e) => { ui.rewards = e.target.open; } },
      h('summary', { 'data-k': 'rewards' }, t('rewards', { patron: ui.patron || t('total'), got: tiers.filter((x) => have >= x.at).length, n: tiers.length })),
      h('ul', { class: 'tiers' }, tiers.map((x) => h('li', { class: have >= x.at ? 'got' : null },
        h('b', null, String(x.at)), ' ', h('span', null, x.gives || t('unrecorded')), ' ', h('em', null, have >= x.at ? t('reached') : t('notyet'))))));
  }

  function next(sum) {
    const have = ui.patron ? sum.by.get(ui.patron)?.have || 0 : sum.total.have;
    const tiers = tiersOf(ui.patron);
    const open = tiers.filter((x) => x.at > have);
    const target = open.find((x) => String(x.at) === ui.at) || open[0];
    const out = [h('div', { class: 'head' }, h('h2', null, t('nexttitle')),
      ui.patron ? h('button', { type: 'button', class: 'key', 'data-k': 'all-patrons', onclick: () => { choose(''); draw(); focus('patron'); ctx.say(t('shown', { patron: t('total') })); } }, t('allpatrons')) : null),
      h('div', { class: 'form' },
        field(t('patron'), choice('patron', ui.patron, [['', t('total')], ...data.patrons.map((p) => [p.n, p.n])],
          (e) => { choose(e.target.value); draw(); })),
        target ? field(t('reward'), choice('at', target.at, open.map((x) => [x.at, `${x.at}: ${x.gives || t('unrecorded')}`]), set('at'))) : null,
        field(t('runon'), choice('run', ui.run, WANT.map((d) => [d, t('diff.' + d)]), set('run'))),
        field(t('level'), h('input', { type: 'number', min: '1', max: '40', inputmode: 'numeric', value: ui.level || '', 'data-k': 'level',
          onchange: (e) => { ui.level = Math.max(0, Math.floor(Number(e.target.value)) || 0); ui.planned = PLAN; draw(); } })),
        h('label', { class: 'tog' }, h('input', { type: 'checkbox', checked: ui.raids, 'data-k': 'raids', onchange: set('raids') }), h('span', null, t('raids')))),
      h('details', { 'data-k': 'packs-box', open: ui.packsOpen, ontoggle: (e) => { ui.packsOpen = e.target.open; } },
        h('summary', { 'data-k': 'packs' }, t('packs', { n: ui.packs.size })),
        h('div', { class: 'packs' }, packs.map((a) => h('label', { class: 'tog' }, h('input', { type: 'checkbox', checked: ui.packs.has(a), 'data-k': 'pack:' + a,
          onchange: (e) => { if (e.target.checked) ui.packs.add(a); else ui.packs.delete(a); draw(); } }), h('span', null, a)))))];
    if (!target) return [...out, h('p', null, t('nothingleft')), rewards(have)];
    const got = rules.plan(quests, done(), { patron: ui.patron || null, target: target.at, difficulty: ui.run, level: ui.level, raids: ui.raids, skip: ui.packs });
    const values = { n: got.picks.length, need: got.need, gain: got.after - got.have, at: target.at };
    out.push(h('p', { class: 'answer' }, got.reached ? t(got.picks.length === 1 ? 'plan.one' : 'plan', values) : t(got.picks.length ? 'short' : 'none', values)), rewards(have));
    if (got.picks.length) {
      out.push(region(t('nexttitle'), h('table', { class: 'plan' },
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('quest')), h('th', { scope: 'col', class: 'n' }, t('col.level')),
          h('th', { scope: 'col' }, t('runon')), h('th', { scope: 'col', class: 'n' }, t('gain')), h('th', { scope: 'col' }, t('col.done')))),
        h('tbody', null, got.picks.slice(0, ui.planned).map(({ quest, run, gain }) => h('tr', null,
          h('th', { scope: 'row' }, quest.n, h('small', null, ui.patron ? quest.a : `${quest.a} · ${quest.p}`)),
          h('td', { class: 'n', 'data-label': t('col.level') }, quest.l.join(' / ')), h('td', { 'data-label': t('runon') }, t('diff.' + run)),
          h('td', { class: 'n', 'data-label': t('gain') }, '+' + gain),
          h('td', { class: 'act' }, h('button', { type: 'button', class: 'key', 'data-k': 'ran:' + quest.id, 'aria-label': t('ran.label', { quest: quest.n }),
            onclick: () => tick(quest.id, run, t('ticked', { quest: quest.n })) }, t('ran'))))))))); 
      out.push(more(got.picks.length, 'planned', 'more-plan'));
    }
    return out;
  }

  const more = (count, shown, key) => (count > ui[shown]
    ? h('button', { type: 'button', class: 'key more', 'data-k': key, onclick: () => { ui[shown] += PAGE; draw(); } }, t('more', { n: count - ui[shown] })) : null);

  const matching = (patron = ui.patron) => {
    const terms = words(ui.q);
    return quests.filter((q) => (!patron || q.p === patron) && (!ui.upto || q.l[0] <= ui.upto) && matches(q.s, terms));
  };
  const narrowed = () => !!(ui.patron || ui.upto || ui.q.trim());
  // only the results are redrawn while typing: the field stays the same element
  function filtered() {
    ui.shown = PAGE;
    ctx.put(box.querySelector('[data-part="found"]'), results());
    ctx.say(t('count', { n: matching().length }));
  }

  function list() {
    return [h('h2', { id: 'fv-quests' }, ui.patron ? t('quests.of', { patron: ui.patron }) : t('quests.all')),
      h('p', { class: 'hint' }, t('how')),
      h('div', { class: 'form' },
        field(t('search'), h('input', { type: 'search', value: ui.q, 'data-k': 'q', autocomplete: 'off', oninput: (e) => { ui.q = e.target.value; filtered(); } })),
        field(t('upto'), h('input', { type: 'number', min: '1', max: '40', inputmode: 'numeric', value: ui.upto || '', 'data-k': 'upto',
          oninput: (e) => { ui.upto = Math.max(0, Math.floor(Number(e.target.value)) || 0); filtered(); } }))),
      h('div', { 'data-part': 'found' }, results())];
  }

  // One key per difficulty the quest has; the one done is pressed, and pressing it again unticks the quest.
  function levels(q, at) {
    return h('div', { class: 'diffs', role: 'group', 'aria-label': t('doneon.label', { quest: q.n }) },
      [...q.d].map((d) => h('button', { type: 'button', class: 'key d-' + d, 'data-k': `q:${q.id}:${d}`, 'aria-pressed': String(at === d),
        'aria-label': t('doneon.key', { difficulty: t('diff.' + d), quest: q.n }), title: t('diff.' + d),
        onclick: () => tick(q.id, at === d ? '' : d, at === d ? t('unticked', { quest: q.n }) : t('ticked.at', { quest: q.n, difficulty: t('diff.' + d) })) },
      t('short.' + d))));
  }

  function markAll(found) {
    const { done: next, n } = rules.markAll(done(), found);
    ui.undo = { char: state.cur, done: done(), n };
    setDone(next, t('marked', { n }));
    focus('undo');
  }
  function undo() {
    const before = ui.undo.done;
    ui.undo = null;
    setDone(before, t('undone'));
    focus('mark-all');
  }

  function results() {
    const found = matching();
    const mine = done();
    if (!found.length) {
      const anywhere = ui.patron ? matching('').length : 0;
      return [h('p', { class: 'hint' }, ui.patron ? t('nomatch.patron', { patron: ui.patron }) : t('nomatch')),
        anywhere ? h('button', { type: 'button', class: 'key more', 'data-k': 'search-all', onclick: () => { choose(''); draw(); focus('q'); ctx.say(t('count', { n: anywhere })); } },
          t('searchall', { n: anywhere })) : null];
    }
    const open = narrowed() ? rules.markAll(mine, found).n : 0;
    return [h('div', { class: 'bulk' }, h('p', { class: 'hint' }, t('count', { n: found.length })),
      open ? h('button', { type: 'button', class: 'key', 'data-k': 'mark-all', onclick: () => markAll(found) }, t('markall', { n: open })) : null,
      ui.undo && ui.undo.char === state.cur ? [h('p', null, t('marked', { n: ui.undo.n })),
        h('button', { type: 'button', class: 'key', 'data-k': 'undo', onclick: undo }, t('undo'))] : null),
    region(t('quests.all'), h('table', { class: 'quests' },
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('quest')), h('th', { scope: 'col', class: 'n' }, t('col.level')),
        h('th', { scope: 'col' }, t('pack')), h('th', { scope: 'col', class: 'n' }, t('have')), h('th', { scope: 'col' }, t('col.doneon')))),
      h('tbody', null, found.slice(0, ui.shown).map((q) => h('tr', null,
        h('th', { scope: 'row' }, q.n, q.epic ? h('small', null, t('epicname', { name: q.epic })) : null, ui.patron ? null : h('small', null, q.p)),
        h('td', { class: 'n', 'data-label': t('col.level') }, q.l.join(' / ')), h('td', null, q.a),
        h('td', { class: 'n', 'data-label': t('have') }, `${rules.value(q, mine[q.id])} / ${rules.max(q)}`),
        h('td', { class: 'act' }, levels(q, mine[q.id]))))))),
    more(found.length, 'shown', 'more-list')];
  }

  function view() {
    const sum = rules.totals(quests, done());
    const label = (k) => (k === 'remove' && ui.doomed === state.cur ? sure() : t('char.' + k));
    return [picker(state, { t: label, apply: fromPicker, clean: rules.cleanDone, first: FIRST }),
      h('button', { type: 'button', class: 'key jump', 'data-k': 'jump', onclick: () => {
        box.querySelector?.('.fv-list')?.scrollIntoView({ block: 'start' });
        box.querySelector?.('[data-k="q"]')?.focus({ preventScroll: true });
      } }, t('jump')),
      // the answer first: on a wide screen it stands left of the patrons, on a narrow one above them
      h('div', { class: 'fv-top' },
        h('section', { class: 'fv-next' }, next(sum)),
        h('section', { class: 'fv-patrons' }, h('h2', null, t('patrons')), patronTable(sum))),
      h('section', { class: 'fv-list' }, list()),
      h('p', { class: 'src hint' }, t('source.builder'), ' ',
        h('a', { class: 'link', href: 'https://github.com/Maetrim/DDOBuilderV2', rel: 'noopener noreferrer' }, 'DDO Builder'), '. ',
        t('source.wiki'), ' ', h('a', { class: 'link', href: 'https://ddowiki.com', rel: 'noopener noreferrer' }, 'DDO Wiki'), ', ',
        h('a', { class: 'link', href: 'https://creativecommons.org/licenses/by-sa/2.5/', rel: 'noopener noreferrer' }, 'CC BY-SA 2.5'), '.')];
  }

  draw();
}
