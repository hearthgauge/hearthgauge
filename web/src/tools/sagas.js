// Sagas: progress per character, a quest ticked once for every saga that shares it, new runs, and the quests that
// advance several chosen sagas. Rules: ../sagas/sagas.js. The sagas are the player's own lists; the quests to choose
// from are those of web/data/favor.json.
import { h } from '../vdom.js';
import { load } from '../data/load.js';
import { fold, matches, words } from '../data/find.js';
import * as chars from '../sagas/chars.js';
import { picker } from '../sagas/picker.js';
import * as rules from '../sagas/sagas.js';

export async function mount(node, ctx) {
  const t = (k, v) => ctx.t('tools.sagas.' + k, v);
  const box = document.createElement('div');
  box.className = 'sg';
  node.replaceChildren(box);
  let table;
  try { table = await load('favor.json'); } catch (e) {
    if (!e.missing) throw e;
    ctx.put(box, h('p', { class: 'hint' }, t('nodata')));
    return;
  }
  const FIRST = t('char.first');
  const stored = ctx.store.load();
  let state = { ...chars.normalise(stored, rules.cleanRecord, FIRST), own: rules.cleanOwn(stored?.own) };
  const quests = rules.questList(table.quests);
  const byId = new Map(quests.map((q) => [q.id, q]));
  const packs = [...new Set(quests.map((q) => q.pack))].sort((a, b) => a.localeCompare(b, 'en'));
  const data = { quests, get sagas() { return state.own.map((s) => ({ ...s, quests: s.quests.filter((q) => byId.has(q)) })); } };
  const ui = { tier: rules.TIERS.includes(ctx.params.get('tier')) ? ctx.params.get('tier') : '', q: '', open: '', undo: null,
    name: '', newTier: 'heroic', pack: packs[0], find: '' };
  if (state.own.some((s) => s.id === ctx.params.get('saga'))) ui.open = ctx.params.get('saga');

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
    ui.undo = { state, message };
    keep(chars.change(state, fn), message);
  }
  const chooseChar = (next, message) => { ui.undo = null; keep(next, message); };
  const remember = () => ctx.setParams({ tier: ui.tier, saga: ui.open });

  const region = (label, table) => h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': label }, table);
  const box4 = (key, checked, label, onchange) => h('input', { type: 'checkbox', checked, 'data-k': key, 'aria-label': label, onchange });
  const own = (fn, message) => { ui.undo = { state, message }; keep({ ...state, own: fn(state.own) }, message); };
  const questBox = (saga, quest, key) => box4(key, rules.counts(rec(), saga.id, quest.id), t('tick.label', { quest: quest.name }),
    (e) => change((c) => ({ ...c, ...rules.tick(c, saga.id, [quest.id], e.target.checked) }), t(e.target.checked ? 'ticked' : 'unticked', { quest: quest.name })));

  function sagaTable(shown) {
    return region(t('list'), h('table', null,
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('col.plan')), h('th', { scope: 'col' }, t('saga')),
        h('th', { scope: 'col', class: 'n' }, t('col.level')), h('th', { scope: 'col', class: 'n' }, t('col.done')))),
      h('tbody', null, shown.map((s) => {
        const n = rules.doneIn(rec(), s);
        return h('tr', { class: s.id === ui.open ? 'cur' : null },
          h('td', null, box4('plan:' + s.id, rec().plan.includes(s.id), t('plan.label', { saga: s.name }),
            (e) => change((c) => ({ ...c, ...rules.togglePlan(c, s.id, e.target.checked) })))),
          h('th', { scope: 'row' }, h('button', { type: 'button', class: 'link', 'data-k': 's:' + s.id, 'aria-expanded': String(s.id === ui.open),
            onclick: () => { ui.open = ui.open === s.id ? '' : s.id; remember(); draw(); } }, s.name), h('small', null, t('tier.' + s.tier))),
          h('td', { class: 'n' }, s.range),
          h('td', { class: 'n' }, `${n} / ${s.quests.length}`,
            h('progress', { max: s.quests.length, value: n, 'aria-hidden': 'true' })));
      }))));
  }

  function create() {
    return h('form', { class: 'form', onsubmit: (e) => {
      e.preventDefault();
      const next = rules.addSaga(state.own, ui.name, ui.newTier);
      if (next === state.own) return ctx.say(t('noname'));
      ui.open = next[next.length - 1].id;
      Object.assign(ui, { name: '', q: '', tier: '' });
      own(() => next, t('created'));
      remember();
    } },
      h('label', null, h('span', null, t('newname')), h('input', { type: 'text', maxlength: '60', value: ui.name, 'data-k': 'new-name', autocomplete: 'off', oninput: (e) => { ui.name = e.target.value; } })),
      h('label', null, h('span', null, t('tier')), h('select', { 'data-k': 'new-tier', onchange: (e) => { ui.newTier = e.target.value; } },
        rules.TIERS.map((x) => h('option', { value: x, selected: x === ui.newTier }, t('tier.' + x))))),
      h('button', { type: 'submit', class: 'key', 'data-k': 'create' }, t('create')));
  }

  // The quests of a saga: a whole adventure pack at once, then one by one.
  function editor(saga) {
    const mine = new Set(saga.quests);
    const open = quests.filter((q) => q.tier === saga.tier && !mine.has(q.id));
    const found = () => {
      const terms = words(ui.find);
      return terms.length ? open.filter((q) => matches(fold(q.name), terms)).slice(0, 12) : [];
    };
    const add = (ids, message) => own((o) => rules.addQuests(o, saga.id, ids), message);
    const hits = () => found().map((q) => h('li', null, h('button', { type: 'button', class: 'key', 'data-k': 'add:' + q.id,
      onclick: () => { ui.editing = saga.id; add([q.id], t('addedone', { quest: q.name })); } }, t('add', { quest: q.name }))));
    return h('details', { open: ui.editing === saga.id || !saga.quests.length, ontoggle: (e) => { ui.editing = e.target.open ? saga.id : ''; } },
      h('summary', { 'data-k': 'edit' }, t('edit')),
      h('div', { class: 'form' },
        h('label', null, h('span', null, t('pack')), h('select', { 'data-k': 'pack', onchange: (e) => { ui.pack = e.target.value; } },
          packs.map((a) => h('option', { value: a, selected: a === ui.pack }, a)))),
        h('button', { type: 'button', class: 'key', 'data-k': 'add-pack', onclick: () => {
          const ids = open.filter((q) => q.pack === ui.pack).map((q) => q.id);
          ui.editing = saga.id;
          add(ids, t('added', { n: ids.length }));
        } }, t('addpack')),
        h('label', null, h('span', null, t('findquest')), h('input', { type: 'search', value: ui.find, 'data-k': 'find', autocomplete: 'off', oninput: (e) => { ui.find = e.target.value; ui.editing = saga.id; redraw('hits', hits()); ctx.say(t('found', { n: found().length })); } }))),
      h('ul', { class: 'hits', 'data-part': 'hits' }, hits()),
      h('button', { type: 'button', class: 'key', 'data-k': 'delete', onclick: () => { ui.open = ''; remember(); own((o) => rules.dropSaga(o, saga.id), t('deleted', { saga: saga.name })); } }, t('delete')));
  }

  function detail() {
    const saga = data.sagas.find((s) => s.id === ui.open);
    if (!saga) return null;
    const list = saga.quests.map((id) => byId.get(id)).sort((a, b) => a.level - b.level || a.name.localeCompare(b.name, 'en'));
    return [h('h2', null, saga.name),
      editor(saga),
      h('p', { class: 'keys' },
        h('button', { type: 'button', class: 'key', 'data-k': 'all', onclick: () => change((c) => ({ ...c, ...rules.tick(c, saga.id, saga.quests, true) }), t('allticked', { saga: saga.name })) }, t('tickall')),
        h('button', { type: 'button', class: 'key', 'data-k': 'new', onclick: () => change((c) => ({ ...c, ...rules.newRun(c, saga.id) }), t('newran', { saga: saga.name })) }, t('newrun'))),
      h('ul', { class: 'quests' }, list.map((q) => {
        const others = rules.sagasOf(data, q.id).filter((s) => s.id !== saga.id);
        return h('li', null, h('label', null, questBox(saga, q, 'q:' + q.id), h('span', null, q.name, ' ', h('small', null, t('level', { n: q.level })),
          others.length ? h('small', null, t('also', { names: others.map((s) => s.name).join(', ') })) : null)),
          h('button', { type: 'button', class: 'key', 'data-k': 'drop:' + q.id, 'aria-label': t('drop.label', { quest: q.name, saga: saga.name }),
            onclick: () => own((o) => rules.dropQuest(o, saga.id, q.id), t('dropped', { quest: q.name })) }, t('drop')));
      }))];
  }

  function planner() {
    const { queue, left, shared } = rules.session(data, rec());
    const head = [h('h2', null, t('session'))];
    if (!left.size) return [...head, h('p', { class: 'hint' }, t('session.none'))];
    return [...head,
      h('p', null, t('session.sum', { quests: queue.length, shared })),
      h('ul', { class: 'left' }, [...left].map(([id, n]) => h('li', null, `${data.sagas.find((s) => s.id === id).name}: ${t('left', { n })}`))),
      queue.length ? region(t('session'), h('table', null,
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('col.tick')), h('th', { scope: 'col' }, t('quest')),
          h('th', { scope: 'col', class: 'n' }, t('col.level')), h('th', { scope: 'col' }, t('col.advances')))),
        h('tbody', null, queue.map(({ quest, needs }) => h('tr', null,
          // ticked from the first saga that needs it: it then counts for every one of them
          h('td', null, box4('run:' + quest.id, false, t('tick.label', { quest: quest.name }),
            () => change((c) => ({ ...c, ...needs.reduce((r, s) => rules.tick(r, s.id, [quest.id], true), c) }), t('ticked', { quest: quest.name })))),
          h('th', { scope: 'row' }, quest.name), h('td', { class: 'n' }, String(quest.level)),
          h('td', null, needs.map((s) => s.name).join(', ')))))) ) : null];
  }

  const matching = () => {
    const terms = words(ui.q);
    return data.sagas.map((s) => ({ ...s, range: rules.levels(data, s) }))
      .filter((s) => (!ui.tier || s.tier === ui.tier) && matches(fold([s.name, ...s.quests.map((q) => byId.get(q).name)].join(' ')), terms));
  };
  const results = () => {
    const shown = matching();
    return [h('p', { class: 'hint' }, t('count', { n: shown.length })), sagaTable(shown)];
  };

  function view() {
    const sagas = data.sagas;
    return [picker(state, { t: (k) => t('char.' + k), apply: chooseChar, clean: rules.cleanRecord, first: FIRST }),
      h('p', { class: 'hint' }, t('how')),
      ui.undo ? h('p', { class: 'keys' }, h('button', { type: 'button', class: 'key', 'data-k': 'undo',
        onclick: () => { const back = ui.undo.state; ui.undo = null; keep(back, t('undone')); } }, t('undo'))) : null,
      h('h2', null, t('list')),
      create(),
      !sagas.length ? h('p', { class: 'hint' }, t('empty')) : null,
      sagas.length ? h('div', { class: 'form' },
        h('label', null, h('span', null, t('tier')), h('select', { 'data-k': 'tier', onchange: (e) => { ui.tier = e.target.value; remember(); draw(); } },
          ['', ...rules.TIERS].map((x) => h('option', { value: x, selected: x === ui.tier }, t(x ? 'tier.' + x : 'tier.all'))))),
        h('label', null, h('span', null, t('search')), h('input', { type: 'search', value: ui.q, 'data-k': 'q', autocomplete: 'off', oninput: (e) => { ui.q = e.target.value; redraw('found', results()); ctx.say(t('count', { n: matching().length })); } }))) : null,
      sagas.length ? h('div', { 'data-part': 'found' }, results()) : null, detail(), sagas.length ? planner() : null,
      h('p', { class: 'src hint' }, t('source'), ' ',
        h('a', { class: 'link', href: 'https://github.com/Maetrim/DDOBuilderV2', rel: 'noopener noreferrer' }, 'DDO Builder'), '.')];
  }

  draw();
}
