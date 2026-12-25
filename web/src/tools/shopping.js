// Shopping list: from a list of gear, where to go. The rules are in ../shopping/plan.js, what is kept in
// ../shopping/store.js (interface: ../shopping/README.md).
import { h } from '../vdom.js';
import { load } from '../data/load.js';
import { fold, words, rank } from '../data/find.js';
import { buildPlan, catalogue, closest, move, nameKey, parseList, toDiscord, toText } from '../shopping/plan.js';
import { MAX_LISTS, addThings, currentOf, newList, read, removeThing, write } from '../shopping/store.js';

const SHOWN = 12;
// Shown on an empty list, through the same rules as the player's own gear: one quest that drops both.
export const EXAMPLE = Object.freeze(['Legendary Duergarcraft Cloak', 'Legendary Jellysight']);

async function gameData() {
  const meta = await load('meta.json');
  const rowsOf = async (file) => (await load(file)).rows;
  const [item, augment, filigree, filigrees, favor] = await Promise.all([
    Promise.all(Object.values(meta.groups).flatMap((g) => g.files.map((f) => rowsOf(f.file)))).then((l) => l.flat()),
    rowsOf('augments.json'), rowsOf('filigrees.json'), load('shopping-filigrees.json').catch(() => null),
    load('favor.json').catch(() => null),
  ]);
  return catalogue({ item, augment, filigree }, filigrees, favor?.quests);
}

// The page's has(name), else the owned list's when that module exists.
async function ownership(ctx, changed) {
  if (typeof ctx.has === 'function') return ctx.has;
  try {
    const m = await import('../owned/store.js');
    await m.ready?.();
    m.onChange?.(changed);
    return typeof m.has === 'function' ? m.has : null;
  } catch (e) { return null; }
}

export async function mount(node, ctx) {
  const t = (key, values) => ctx.t('tools.shopping.' + key, values);
  const store = { getItem: () => JSON.stringify(ctx.store.load(null)), setItem: (k, v) => { if (!ctx.store.save(JSON.parse(v))) throw new Error('not_saved'); } };
  let state = read(store);
  let saved = true;
  let cat = null, problem = null, has = null, plan = null;
  let owned = new Set();
  let query = '';
  let copy = null;          // {parts, at}
  let doomed = '';          // the list whose delete button was pressed once
  let dragged = null;       // {level, key}
  let reordering = false;
  let review = null;        // what the last pasted list gave: {known, added, missing: [{name, n, close}]}

  ctx.put(node, ['add', 'found', 'paste', 'review', 'lists', 'sum', 'options', 'copy', 'plan', 'credit'].map((x) => h('div', { class: 'sh-' + x })));
  const part = (name) => node.querySelector('.sh-' + name);
  const list = () => currentOf(state);
  const listName = (l, i) => l.name || t('list.default', { n: i + 1 });
  const titleOf = () => listName(list(), state.lists.indexOf(list()));

  // What another tab (the workbench) added is read before each change, so that it is not written over.
  async function change(fn) {
    if (saved) state = read(store);
    fn(list(), state);
    saved = write(state, store);
    if (!saved) ctx.say(t('notsaved'));
    await refresh();
  }

  async function refresh() {
    if (cat && has) {
      const names = list().things.map((x) => x.name);
      const answers = await Promise.all(names.map(async (n) => { try { return await has(n); } catch (e) { return false; } }));
      owned = new Set(names.filter((n, i) => answers[i]).map(nameKey));
    }
    plan = cat && buildPlan(cat, {
      things: list().things, found: new Set(list().found), owned, hideRaids: state.hideRaids, notOwned: new Set(state.notOwned), order: list().order,
    });
    draw();
  }

  const draw = () => { drawLists(); drawFound(); drawReview(); drawSum(); drawOptions(); drawCopy(); drawPlan(); drawCredit(); };
  const rowsShown = () => (plan ? [...plan.sections.flatMap((s) => s.stops.flatMap((x) => x.rows)), ...plan.hidden, ...plan.owned] : []);

  const button = (label, k, onclick, attrs = {}) => h('button', { type: 'button', class: 'key', 'data-k': k, onclick, ...attrs }, label);

  function drawLists() {
    const current = list();
    // nothing to manage while the only list is empty
    if (!current.things.length && state.lists.length < 2) { ctx.put(part('lists'), null); return; }
    ctx.put(part('lists'), h('div', { class: 'sh-bar' },
      h('label', { class: 'sh-f' }, t('list.label'),
        h('select', { 'data-k': 'list', onchange: (e) => { const id = e.target.value; copy = null; review = null; change((l, s) => { if (s.lists.some((x) => x.id === id)) s.current = id; }); } },
          state.lists.map((l, i) => h('option', { value: l.id, selected: l.id === state.current }, listName(l, i))))),
      h('label', { class: 'sh-f' }, t('list.name'),
        h('input', { type: 'text', maxlength: '60', 'data-k': 'name', value: current.name, placeholder: titleOf(), onchange: (e) => { const v = e.target.value.trim(); change((l) => { l.name = v; }); } })),
      state.lists.length < MAX_LISTS ? button(t('list.new'), 'new', () => { copy = null; review = null; change((l, s) => { const made = newList(''); s.lists.push(made); s.current = made.id; }); }) : null,
      button(t(doomed === current.id ? 'list.sure' : 'list.delete'), 'delete', () => {
        if (doomed !== current.id) { doomed = current.id; drawLists(); ctx.say(t('list.sure')); return; }
        doomed = ''; copy = null; review = null;
        change((l, s) => { s.lists = s.lists.filter((x) => x.id !== l.id); if (!s.lists.length) s.lists.push(newList('')); s.current = s.lists[0].id; });
      })));
  }

  // The search field is made once: redrawing it would lose the caret.
  const clearSearch = () => {
    query = '';
    const input = part('add').querySelector('input');
    input.value = '';
    input.focus();
    drawFound();
  };
  ctx.put(part('add'), h('label', { class: 'sh-f sh-search' }, t('search.label'),
    h('input', { type: 'search', autocomplete: 'off', 'data-k': 'q', oninput: (e) => { query = e.target.value; drawFound(true); },
      onkeydown: (e) => {
        if (e.key === 'ArrowDown') { e.preventDefault(); part('found').querySelector('button')?.focus(); }
        else if (e.key === 'Enter') { e.preventDefault(); const first = hits()[0]; if (first) addHit(first[2]); }
        else if (e.key === 'Escape') { e.preventDefault(); clearSearch(); }
      } })));
  // the arrows move through the results, Escape goes back to an empty field
  part('found').addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); clearSearch(); return; }
    const step = { ArrowUp: -1, ArrowDown: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const all = [...part('found').querySelectorAll('button')];
    const at = all.indexOf(e.target) + step;
    if (at < 0) part('add').querySelector('input').focus();
    else all[Math.min(at, all.length - 1)]?.focus();
  });

  // Also made once, so that what was typed stays.
  const paste = h('textarea', { rows: '6', 'data-k': 'paste' });
  ctx.put(part('paste'), h('details', null,
    h('summary', { 'data-k': 'paste-box' }, t('paste.summary')),
    h('label', { class: 'sh-f' }, t('paste.label'), paste),
    h('button', { type: 'button', class: 'key', 'data-k': 'paste-add', onclick: addPasted }, t('paste.add'))));

  function addPasted() {
    const things = parseList(part('paste').querySelector('textarea').value);
    if (!things.length) { ctx.say(t('paste.none')); return; }
    const known = cat ? things.filter((x) => cat.byKey.has(nameKey(x.name))) : things;
    const missing = things.filter((x) => !known.includes(x)).map((x) => ({ ...x, close: closest(cat, x.name) }));
    let added = 0;
    change((l) => { added = addThings(l, known); }).then(() => {
      part('paste').querySelector('textarea').value = '';
      review = { known: known.length, added, missing };
      drawReview();
      ctx.say(t('paste.result', { known: known.length, added, missing: missing.length }));
    });
  }

  // A name not found is added only once the player has picked what it was, or asked for it as written.
  function pick(wanted, name) {
    change((l) => { addThings(l, [{ name, n: wanted.n }]); }).then(() => {
      if (review) review.missing = review.missing.filter((x) => x !== wanted);
      drawReview();
      ctx.say(t('added', { name }));
    });
  }

  function drawReview() {
    ctx.put(part('review'), !review ? null : h('div', { class: 'sh-review' },
      h('p', { class: 'sh-result' }, t('paste.result', { known: review.known, added: review.added, missing: review.missing.length })),
      review.missing.length ? h('ul', { 'aria-label': t('paste.missing') }, review.missing.map((m, i) => h('li', null,
        h('b', null, m.name),
        h('span', { class: 'hint' }, t(m.close.length ? 'paste.close' : 'paste.noclose')),
        m.close.map((name, j) => button(name, `pick:${i}-${j}`, () => pick(m, name), { 'aria-label': t('paste.pick', { name, wanted: m.name }) })),
        button(t('paste.asis'), `pick:${i}`, () => pick(m, m.name), { 'aria-label': t('paste.asis.one', { name: m.name }) })))) : null,
      button(t('paste.done'), 'done', () => { review = null; drawReview(); part('add').querySelector('input').focus(); })));
  }

  function hits() {
    const terms = words(query);
    if (!cat || !terms.length) return [];
    const whole = terms.join(' ');
    const out = [];
    for (const [key, entry] of cat.byKey) {
      const r = rank(key, terms, whole);
      if (r >= 0) out.push([r, key, entry]);
    }
    // the closest names first, then the highest level
    return out.sort((a, b) => a[0] - b[0] || (b[2].row.l || 0) - (a[2].row.l || 0) || a[1].localeCompare(b[1]));
  }

  const listed = () => new Set(list().things.map((x) => nameKey(x.name)));

  function addHit(entry) {
    const name = entry.row.n;
    if (listed().has(nameKey(name))) { ctx.say(t('search.listed.one', { name })); return; }
    change((l) => { addThings(l, [name]); }).then(() => ctx.say(t('added', { name })));
  }

  // What tells two results apart: the slot or weapon type (else the kind), the level, the place.
  function about({ kind, row }) {
    const o = row.o || {};
    const slot = kind === 'item' ? (row.w || {}).t || String((row.s || [])[0] || '').replace(/\d$/, '') : '';
    return [slot || t('kind.' + kind), row.l ? t('level', { n: row.l }) : '', o.q || o.p || String(o.d || '').split(/[,;]/)[0]].filter(Boolean).join(' · ');
  }

  function drawFound(announce) {
    const all = hits();
    const have = listed();
    const count = t('search.count', { n: all.length, shown: Math.min(all.length, SHOWN) });
    ctx.put(part('found'), !cat || !query.trim() ? null : all.length
      ? [h('ul', { class: 'sh-hits', 'aria-label': t('search.results') }, all.slice(0, SHOWN).map(([, key, entry]) => h('li', null,
        h('span', null, entry.row.n, h('small', null, about(entry))),
        button(t(have.has(key) ? 'search.listed' : 'search.add'), 'add:' + key, () => addHit(entry),
          { 'aria-label': t(have.has(key) ? 'search.listed.one' : 'search.add.one', { name: entry.row.n }), 'aria-disabled': have.has(key) ? 'true' : null })))),
        h('p', { class: 'hint' }, count)]
      : h('p', { class: 'hint' }, t('search.none')));
    if (announce && cat && query.trim()) ctx.say(count);
  }

  function drawOptions() {
    const box = part('options');
    if (!list().things.length) { ctx.put(box, null); return; }
    const open = !!box.querySelector('details')?.open;
    const packs = [...new Set([...(plan ? plan.packs : []), ...state.notOwned])].sort((a, b) => a.localeCompare(b));
    const raids = state.hideRaids || rowsShown().some((r) => r.sources.some((s) => s.raid));
    const tick = (label, k, checked, onchange) => h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-k': k, checked, onchange }), h('span', null, label));
    ctx.put(box, h('div', { class: 'sh-bar' },
      raids ? tick(t('hide.raids'), 'raids', state.hideRaids, (e) => { const on = e.target.checked; change((l, s) => { s.hideRaids = on; }); }) : null,
      packs.length ? h('details', { open },
        h('summary', { 'data-k': 'packs' }, t('packs.summary', { n: state.notOwned.length })),
        h('div', { class: 'sh-packs' }, packs.map((p) => tick(p, 'pack:' + p, state.notOwned.includes(p), (e) => {
          const on = e.target.checked;
          change((l, s) => { s.notOwned = s.notOwned.filter((x) => x !== p).concat(on ? [p] : []); });
        })))) : null));
  }

  const sectionName = (s) => (s.type === 'pack' ? s.pack : t('section.' + s.type));
  const stopName = (s) => {
    const name = s.type === 'pack' ? t('stop.anyquest', { pack: s.pack }) : ['unknown', 'quest', 'raid'].includes(s.type) ? s.place : s.place || t('section.' + s.type);
    return s.raid && name ? t('stop.raid', { name }) : name;
  };
  const textWords = () => ({ level: (n) => t('level', { n }), section: sectionName, stop: stopName, hidden: t('section.hidden') });

  function drawSum() {
    if (problem) {
      ctx.put(part('sum'), h('div', { class: 'problem', role: 'alert' }, h('p', null, t(problem.missing ? 'data.missing' : 'data.failed'))));
      return;
    }
    if (!plan) { ctx.put(part('sum'), h('p', { class: 'hint' }, t('data.loading'))); return; }
    const movable = plan.sections.length > 1 || plan.sections.some((s) => s.stops.length > 1);
    ctx.put(part('sum'), !plan.total ? example() : h('div', { class: 'sh-bar' },
      h('h2', { tabindex: '-1', 'data-k': 'title' }, t('sum', { list: titleOf(), left: plan.left, total: plan.total })),
      button(t('copy.text'), 'text', () => copyOut([toText(plan, t('copy.title', { list: titleOf(), left: plan.left }), textWords())])),
      button(t('copy.discord'), 'discord', () => copyOut(toDiscord(plan, t('copy.title', { list: titleOf(), left: plan.left }), textWords()))),
      button(t('print'), 'print', () => window.print()),
      movable ? button(t('reorder'), 'reorder', () => { reordering = !reordering; drawSum(); drawPlan(); }, { 'aria-pressed': String(reordering) }) : null));
  }

  // The result of a list, greyed, while this one is empty.
  function example() {
    if (!EXAMPLE.every((n) => cat.byKey.has(nameKey(n)))) return null;
    const made = buildPlan(cat, { things: EXAMPLE.map((name) => ({ name, n: 1 })) });
    return h('div', { class: 'sh-example' },
      h('h2', null, t('example.title')),
      made.sections.map((s) => s.stops.map((stop) => [
        h('h3', null, headName(s, stop)),
        h('ul', null, stop.rows.map((r) => h('li', null, r.name, h('small', null, [r.level ? t('level', { n: r.level }) : '', r.how].filter(Boolean).join(' · ')))))])),
      button(t('example.try'), 'try', () => {
        change((l) => { addThings(l, [...EXAMPLE]); if (!l.name) l.name = t('example.name'); })
          .then(() => part('sum').querySelector('[data-k="title"]')?.focus());
      }));
  }

  // the pack and the quest as one title, when the pack has one stop
  const headName = (s, stop) => (s.type === 'pack' && stop.type === 'pack' ? stopName(stop) : [sectionName(s), stopName(stop)].filter(Boolean).join(' · '));

  async function copyOut(parts, at = 0) {
    copy = { parts, at };
    let done = true;
    try { await navigator.clipboard.writeText(parts[at]); } catch (e) { done = false; }
    drawCopy();
    if (!done) { const area = part('copy').querySelector('textarea'); area.focus(); area.select(); }
    ctx.say(t(done ? 'copy.done' : 'copy.byhand', { n: at + 1, total: parts.length }));
  }

  function drawCopy() {
    ctx.put(part('copy'), !copy ? null : h('div', { class: 'sh-out' },
      copy.parts.length > 1 ? h('div', { class: 'sh-bar' }, h('p', null, t('copy.parts', { total: copy.parts.length })),
        copy.parts.map((p, i) => button(t('copy.part', { n: i + 1 }), 'part:' + i, () => copyOut(copy.parts, i), { 'aria-pressed': String(i === copy.at) }))) : null,
      h('textarea', { readonly: true, rows: '8', 'data-k': 'out', 'aria-label': t('copy.area') }, copy.parts[copy.at]),
      button(t('copy.close'), 'close', () => { copy = null; drawCopy(); part('sum').querySelector('[data-k="text"]')?.focus(); })));
  }

  // level: 'sections' or 'stops'; step: -1, 1, or the key to go before.
  function reorder(level, key, step) {
    const keys = level === 'sections' ? plan.sections.map((s) => s.key)
      : plan.sections.find((s) => s.stops.some((x) => x.key === key))?.stops.map((x) => x.key);
    if (!keys) return;
    const next = move(keys, key, step);
    if (next.join('\n') === keys.join('\n')) return;
    const all = level === 'sections' ? next
      : plan.sections.flatMap((s) => (s.stops.some((x) => x.key === key) ? next : s.stops.map((x) => x.key)));
    change((l) => { l.order[level] = all; }).then(() => ctx.say(t('moved', { n: next.indexOf(key) + 1, total: next.length })));
  }

  function head(tag, level, key, name, i, n) {
    const arrow = (step, glyph, word, off) => button(glyph, `${word}:${key}`, () => reorder(level, key, step), {
      'aria-label': t('move.' + word, { name }), 'aria-disabled': off ? 'true' : null,
      onkeydown: (e) => { const to = { ArrowUp: -1, ArrowDown: 1 }[e.key]; if (to) { e.preventDefault(); reorder(level, key, to); } },
    });
    const movable = reordering && n > 1;
    return h('div', { class: 'sh-head', draggable: movable ? 'true' : null,
      ondragstart: (e) => { dragged = { level, key }; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', name); },
      ondragover: (e) => { if (dragged && dragged.level === level && dragged.key !== key) e.preventDefault(); },
      ondrop: (e) => { if (!dragged || dragged.level !== level) return; e.preventDefault(); const from = dragged.key; dragged = null; reorder(level, from, key); },
    }, h(tag, null, name),
    movable ? h('span', { class: 'sh-move' }, arrow(-1, '▲', 'up', i === 0), arrow(1, '▼', 'down', i === n - 1)) : null);
  }

  function row(r, note) {
    const listedAs = list().things.find((x) => nameKey(x.name) === r.key);
    const facts = [r.kind ? t('kind.' + r.kind) : '', r.level ? t('level', { n: r.level }) : '', listedAs && listedAs.from ? t('from', { from: listedAs.from }) : ''].filter(Boolean);
    const how = r.how.replace(/\s*\(confirmed\)/gi, '');
    // places the drop text already names are not said again
    const also = (r.also || []).some((p) => !fold(how).includes(fold(p))) ? r.also : [];
    return h('li', { class: r.found ? 'sh-row found' : 'sh-row' },
      h('label', { class: 'tog' },
        h('input', { type: 'checkbox', 'data-k': 'found:' + r.key, checked: r.found, onchange: (e) => {
          const on = e.target.checked;
          change((l) => { l.found = l.found.filter((x) => x !== r.key).concat(on ? [r.key] : []); });
        } }),
        h('span', { class: 'sh-name' }, r.name, r.n > 1 ? ' x' + r.n : '')),
      h('button', { type: 'button', class: 'key sh-x', 'data-k': 'remove:' + r.key, 'aria-label': t('remove.one', { name: r.name }), title: t('remove'), onclick: () => {
        change((l) => removeThing(l, r.key)).then(() => {
          ctx.say(t('removed', { name: r.name }));
          (part('sum').querySelector('[data-k="title"]') || part('add').querySelector('input')).focus();
        });
      } }, h('span', { 'aria-hidden': 'true' }, '\u00d7')),
      h('div', { class: 'sh-facts' },
        facts.length ? h('span', null, facts.join(' · ')) : null,
        note ? h('span', null, note) : null,
        how ? h('span', null, how) : null,
        also.length ? h('span', null, t('also', { places: also.slice(0, 3).join(', ') + (also.length > 3 ? ', …' : '') })) : null));
  }

  const apart = (key, rows, note) => (rows.length ? h('section', { class: 'sh-sec' }, h('h3', null, t('section.' + key)), h('ul', null, rows.map((r) => row(r, note && note(r))))) : null);

  function drawPlan() {
    if (!plan) { ctx.put(part('plan'), null); return; }
    ctx.put(part('plan'), [
      plan.sections.map((s, i) => {
        const one = s.stops.length === 1;
        return h('section', { class: 'sh-sec' },
          head('h3', 'sections', s.key, one ? headName(s, s.stops[0]) : sectionName(s), i, plan.sections.length),
          s.stops.map((stop, j) => h('div', { class: 'sh-stop' },
            !one && stopName(stop) ? head('h4', 'stops', stop.key, stopName(stop), j, s.stops.length) : null,
            h('ul', null, stop.rows.map((r) => row(r))))));
      }),
      apart('hidden', plan.hidden, (r) => t('hidden.from', { places: r.sources.map((x) => x.place).slice(0, 3).join(', ') })),
      apart('owned', plan.owned),
    ]);
  }

  // the source is named only where its data is used
  function drawCredit() {
    ctx.put(part('credit'), !rowsShown().some((r) => r.kind === 'filigree') ? null : h('p', { class: 'hint' }, t('credit'), ' ',
      h('a', { class: 'link', href: 'https://ddowiki.com', rel: 'noopener noreferrer' }, 'DDO Wiki'), ' (',
      h('a', { class: 'link', href: 'https://creativecommons.org/licenses/by-sa/2.5/', rel: 'noopener noreferrer' }, 'CC BY-SA 2.5'), ').'));
  }

  // an empty list opens on the two ways to fill it
  part('paste').querySelector('details').open = !list().things.length;
  draw();
  // another tab changed the list (the workbench handed gear over)
  window.addEventListener('storage', (e) => { if (e.key === null || e.key === 'tools.shopping') { state = read(store); refresh(); } });
  try { [cat, has] = await Promise.all([gameData(), ownership(ctx, () => refresh())]); } catch (e) { problem = e; }
  await refresh();
}
