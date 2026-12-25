// Sagas: progress per character, a quest ticked once for every saga that shares it, new runs, and the quests that
// advance several chosen sagas. Rules: ../sagas/sagas.js. Lists: web/data/sagas.json (tools/saga_data.py).
import { h } from '../vdom.js';
import { load } from '../data/load.js';
import { fold, matches, words } from '../data/find.js';
import * as chars from '../sagas/chars.js';
import { picker } from '../sagas/picker.js';
import * as rules from '../sagas/sagas.js';

const REWARDS = ['normal', 'hard', 'elite', 'true'];

export async function mount(node, ctx) {
  const t = (k, v) => ctx.t('tools.sagas.' + k, v);
  const box = document.createElement('div');
  box.className = 'sg';
  node.replaceChildren(box);
  let data;
  try { data = await load('sagas.json'); } catch (e) {
    if (!e.missing) throw e;
    ctx.put(box, h('p', { class: 'hint' }, t('nodata')));
    return;
  }
  const FIRST = t('char.first');
  let state = chars.normalise(ctx.store.load(), rules.cleanRecord, FIRST);
  const byId = new Map(data.quests.map((q) => [q.id, q]));
  const known = (id) => data.sagas.some((s) => s.id === id);
  const ui = { tier: rules.TIERS.includes(ctx.params.get('tier')) ? ctx.params.get('tier') : '', q: '',
    open: known(ctx.params.get('saga')) ? ctx.params.get('saga') : '', undo: null };

  const draw = () => ctx.put(box, view());
  const redraw = (part, content) => ctx.put(box.querySelector(`[data-part="${part}"]`), content);
  const rec = () => chars.current(state);
  function keep(next, message) {
    state = next;
    const stored = ctx.store.save(state);
    draw();
    ctx.say(stored ? message || '' : t('notkept'));
  }
  // every change of a record can be taken back once
  function change(fn, message) {
    ui.undo = state;
    keep(chars.change(state, fn), message);
  }
  const chooseChar = (next, message) => { ui.undo = null; keep(next, message); };
  const remember = () => ctx.setParams({ tier: ui.tier, saga: ui.open });
  const number = (n) => n.toLocaleString('en-US');
  const title = (s) => t('titled', { saga: s.name, tier: t('tier.' + s.tier) });

  const region = (label, table) => h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': label }, table);
  const check = (key, checked, label, onchange) => h('input', { type: 'checkbox', checked, 'data-k': key, 'aria-label': label, onchange });

  function open(id) {
    ui.open = ui.open === id ? '' : id;
    remember();
    draw();
    if (ui.open && globalThis.matchMedia?.('(max-width:1000px)').matches) goTo('.sg-one');
  }

  const goTo = (part) => box.querySelector(part)?.scrollIntoView({ block: 'start' });

  const matching = () => { const terms = words(ui.q); return rules.find(data, ui.tier, (text) => matches(fold(text), terms)); };

  function results() {
    const shown = matching();
    if (!shown.length) return h('p', { class: 'hint' }, t('nothing'));
    return region(t('list'), h('table', null,
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('col.plan')), h('th', { scope: 'col' }, t('saga')),
        h('th', { scope: 'col', class: 'n' }, t('col.level')), h('th', { scope: 'col', class: 'n' }, t('col.done')))),
      rules.TIERS.map((tier) => {
        const rows = shown.filter((s) => s.tier === tier);
        return rows.length ? h('tbody', null, h('tr', { class: 'grp' }, h('th', { colspan: '4', scope: 'rowgroup' }, t('tier.' + tier))), rows.map((s) => {
          const n = rules.doneIn(rec(), s);
          return h('tr', { class: s.id === ui.open ? 'cur' : null },
            h('td', null, check('plan:' + s.id, rec().plan.includes(s.id), t('plan.label', { saga: title(s) }),
              (e) => change((c) => ({ ...c, ...rules.togglePlan(c, s.id, e.target.checked) })))),
            h('th', { scope: 'row' }, h('button', { type: 'button', class: 'link', 'data-k': 's:' + s.id, 'aria-expanded': String(s.id === ui.open), onclick: () => open(s.id) }, s.name)),
            h('td', { class: 'n' }, rules.levels(data, s)),
            h('td', { class: 'n' }, `${n} / ${s.quests.length}`, h('progress', { max: s.quests.length, value: n, 'aria-hidden': 'true' })));
        })) : null;
      })));
  }

  function reward(saga) {
    if (!saga.xp) return h('p', { class: 'hint' }, t('xp.none'));
    return h('dl', { class: 'xp' }, REWARDS.map((k, i) => h('div', null, h('dt', null, t('xp.' + k)), h('dd', null, saga.xp[i] === null ? t('xp.unknown') : t('xp', { n: number(saga.xp[i]) })))));
  }

  function detail() {
    const saga = data.sagas.find((s) => s.id === ui.open);
    if (!saga) return null;
    const list = saga.quests.map((id) => byId.get(id)).sort((a, b) => a.level - b.level || a.name.localeCompare(b.name, 'en'));
    return h('section', { class: 'sg-one' }, h('h2', null, title(saga)),
      h('p', null, t('giver', { name: saga.giver })),
      reward(saga),
      h('p', { class: 'keys' },
        h('button', { type: 'button', class: 'key', 'data-k': 'all', onclick: () => change((c) => ({ ...c, ...rules.tick(c, saga.id, saga.quests, true) }), t('allticked', { saga: saga.name })) }, t('tickall')),
        h('button', { type: 'button', class: 'key', 'data-k': 'new', disabled: !rules.doneIn(rec(), saga), onclick: () => change((c) => ({ ...c, ...rules.newRun(c, saga.id) }), t('newran', { saga: saga.name })) }, t('newrun')),
        h('button', { type: 'button', class: 'key back', 'data-k': 'to-list', onclick: () => goTo('.sg-list') }, t('tolist'))),
      h('ul', { class: 'quests' }, list.map((q) => {
        const others = rules.sagasOf(data, q.id).filter((s) => s.id !== saga.id);
        return h('li', null, h('label', null, check('q:' + q.id, rules.counts(rec(), saga.id, q.id), t('tick.label', { quest: q.name }),
          (e) => change((c) => ({ ...c, ...rules.tick(c, saga.id, [q.id], e.target.checked) }), t(e.target.checked ? 'ticked' : 'unticked', { quest: q.name }))),
        h('span', null, q.name, ' ', h('small', null, t('level', { n: q.level })),
          others.length ? h('small', { class: 'also' }, t('also', { names: others.map((s) => s.name).join(', ') })) : null)));
      })));
  }

  function planner() {
    const { queue, left, shared } = rules.session(data, rec());
    if (!left.size) return h('section', { class: 'sg-plan' }, h('h2', null, t('session')), h('p', { class: 'hint' }, t('session.none')));
    return h('section', { class: 'sg-plan' }, h('h2', null, t('session')),
      h('p', null, t(shared ? 'session.sum' : 'session.few', { quests: queue.length, shared })),
      queue.length ? region(t('session'), h('table', null,
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('col.tick')), h('th', { scope: 'col' }, t('quest')),
          h('th', { scope: 'col', class: 'n' }, t('col.level')), h('th', { scope: 'col' }, t('col.advances')))),
        h('tbody', null, queue.map(({ quest, needs }) => h('tr', null,
          // ticked from the first saga that needs it: it then counts for every one of them
          h('td', null, check('run:' + quest.id, false, t('tick.label', { quest: quest.name }),
            () => change((c) => ({ ...c, ...needs.reduce((r, s) => rules.tick(r, s.id, [quest.id], true), c) }), t('ticked', { quest: quest.name })))),
          h('th', { scope: 'row' }, quest.name), h('td', { class: 'n' }, String(quest.level)),
          h('td', null, needs.map((s) => s.name).join(', '))))))) : null);
  }

  function view() {
    return [picker(state, { t: (k) => t('char.' + k), apply: chooseChar, clean: rules.cleanRecord, first: FIRST }),
      h('div', { class: 'sg-cols' },
        h('section', { class: 'sg-list' }, h('h2', null, t('list')),
          h('p', { class: 'hint' }, t('how')),
          h('div', { class: 'form' },
            h('label', null, h('span', null, t('tier')), h('select', { 'data-k': 'tier', onchange: (e) => { ui.tier = e.target.value; remember(); draw(); } },
              ['', ...rules.TIERS].map((x) => h('option', { value: x, selected: x === ui.tier }, t(x ? 'tier.' + x : 'tier.all'))))),
            h('label', null, h('span', null, t('search')), h('input', { type: 'search', value: ui.q, 'data-k': 'q', autocomplete: 'off',
              oninput: (e) => { ui.q = e.target.value; redraw('found', results()); ctx.say(t('count', { n: matching().length })); } })),
            ui.undo ? h('button', { type: 'button', class: 'key', 'data-k': 'undo',
              onclick: () => { const back = ui.undo; ui.undo = null; keep(back, t('undone')); } }, t('undo')) : null,
            rec().plan.length ? h('button', { type: 'button', class: 'key', 'data-k': 'to-plan', onclick: () => goTo('.sg-plan') }, t('toplan')) : null),
          h('div', { 'data-part': 'found' }, results())),
        h('div', { class: 'sg-side' }, detail(), planner())),
      h('p', { class: 'src hint' }, t('source'), ' ',
        h('a', { class: 'link', href: data.page, rel: 'noopener noreferrer' }, 'DDO Wiki'), ', ',
        h('a', { class: 'link', href: 'https://creativecommons.org/licenses/by-sa/2.5/', rel: 'noopener noreferrer' }, 'CC BY-SA 2.5'), '.')];
  }

  draw();
}
