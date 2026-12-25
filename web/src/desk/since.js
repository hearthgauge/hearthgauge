// What the head says once something has changed: what moved, the versions and their keys. Loaded at the first change
// (and right after the first paint), so that the first load holds only the row at rest of head.js. Pure views.
import { gearSaid } from './character/changes.js';
import { t } from '../i18n.js';
import { h, slotLabel } from './ui.js';
import { lineChanges } from './strips.js';
import { figureLabel } from './head.js';
import * as fmt from './format.js';

// Only what moved between two documents: [{label, from, to, text, dir}].
export function moved(from, to) {
  if (!from || !to || from === to) return [];
  const out = [];
  const push = (label, a, b, opts) => {
    const c = fmt.change(b, a, opts);
    if (c.dir !== 'same') out.push({ label, from: a, to: b, text: c.text, dir: c.dir });
  };
  push(t('desk.dps.short'), from.damage.total.value, to.damage.total.value, { kind: 'dps' });
  const seen = new Set();
  for (const f of to.figures) {
    const old = from.figures.find((x) => x.key === f.key);
    if (f.key === 'dps' || !old) continue;
    seen.add(f.key);
    push(figureLabel(f, to.defence.skull), old.value, f.value, { unit: f.unit });
  }
  for (const [k, s] of Object.entries(to.stats)) {
    if (seen.has(k) || !from.stats[k]) continue;
    push(s.label, from.stats[k].value, s.value, { unit: s.unit });
  }
  return out;
}

// The figure of the version being made: its change against the pinned one, else its DPS.
function draftFigure(store, pinned) {
  const doc = store.doc;
  const c = pinned && pinned !== doc ? fmt.change(doc.damage.total.value, pinned.damage.total.value, { kind: 'dps' }) : null;
  return h('em', { class: c ? c.dir : '' }, c && c.dir !== 'same' ? c.text.split(' (')[0] : fmt.dps(doc.damage.total.value));
}

// said: the changes of the character in words.
export function versions(store, said = '') {
  const labels = ['A', ...store.versions.map((v) => v.label)];
  const current = store.label;
  const pinned = store.pinned;
  const list = labels.map((label) => {
    const doc = store.docOf(label);
    const c = doc && pinned && label !== store.pin ? fmt.change(doc.damage.total.value, pinned.damage.total.value, { kind: 'dps' }) : null;
    return h('li', null, h('button', { type: 'button', class: 'scene', 'aria-pressed': current === label ? 'true' : 'false', 'data-show': label, 'data-k': 'v:' + label },
      h('kbd', null, label),
      h('span', { class: 'scene-n' }, label === 'A' ? t('desk.opened') : t('desk.kept')),
      h('em', { class: c ? c.dir : '' }, c ? c.text.split(' (')[0] : doc ? fmt.dps(doc.damage.total.value) : '…')));
  });
  const draft = (store.work.gear !== null || !!store.work.character) && !current;
  const can = draft && store.versions.length < 4;
  const all = [said, gearSaid(store)].filter(Boolean).join(', ');      // pressed, it opens the list of them (Share or save)
  return [
    h('ul', { class: 'scenes' }, list,
      draft ? h('li', null, h('span', { class: 'scene draft' }, all ? h('button', { type: 'button', class: 'scene-n link', title: all, 'data-act': 'share', 'data-k': 'v:changes' }, all) : h('span', { class: 'scene-n' }, t('desk.working')), draftFigure(store, pinned))) : null),
    // a key that does not act yet keeps its place, unseen: nothing shifts under the pointer
    h('div', { class: 'vbar' },
      h('button', { type: 'button', class: 'key', 'data-act': 'undo', 'data-k': 'undo', disabled: !store.canUndo, title: t('desk.undo.title') }, t('desk.undo')),
      h('button', { type: 'button', class: 'key', 'data-act': 'reset', 'data-k': 'reset', disabled: !store.changed }, t('desk.reset')),
      h('button', { type: 'button', class: 'key', 'data-act': 'keep', 'data-k': 'keep', disabled: !can }, t('desk.keep', { label: ['B', 'C', 'D', 'E'].find((l) => !store.versions.some((v) => v.label === l)) || 'E' })),
      store.versions.length ? h('label', { class: 'pinsel' }, h('span', null, t('desk.compare')), h('select', { 'data-act': 'pin', 'data-k': 'pin', 'aria-label': t('desk.compare') }, labels.map((l) => h('option', { value: l, selected: l === store.pin }, l)))) : null,
      store.versions.some((v) => v.label === store.pin) ? h('button', { type: 'button', class: 'key', 'data-act': 'drop', 'data-label': store.pin, 'data-k': 'drop' }, t('desk.drop', { label: store.pin })) : null,
      h('button', { type: 'button', class: 'key', 'data-act': 'redo', 'data-k': 'redo', disabled: !store.canRedo, title: t('desk.redo.title') }, t('desk.redo'))),
  ];
}

// Kept to two rows of figures and a few single rows of text, so that the head keeps its height while it is used.
export function movedLine(doc, pinned, pinLabel, said = '') {
  const all = moved(pinned, doc);
  const list = all.filter((m) => m.label !== t('desk.dps.short'));      // the DPS and its change are written large
  const lines = lineChanges(doc, pinned);
  const more = list.length === 7 ? t('desk.moved.more.one') : list.length > 7 ? t('desk.moved.more', { n: list.length - 6 }) : '';
  const texts = lines.map((c) => [slotLabel(c.slot) + (c.d ? ' ' + fmt.signed(c.d) + ' ' + t('desk.state.counted') : ''), [...c.on, ...c.off.map((x) => t('desk.moved.off', { line: x }))].slice(0, 2).join(', ')]);
  // one row for each slot, cut at the width of the column, three rows at most: the whole text is each row's title
  const rows = texts.length > 3 ? texts.slice(0, 2) : texts;
  const shown = more || lines.length ? h('p', { class: 'lines-moved by-row', title: texts.map((x) => x.join(' ')).join('\n') || null }, more ? h('span', null, more) : null,
    rows.map(([head, rest]) => h('span', null, h('b', null, head), ' ' + rest)), texts.length > 3 ? h('span', null, t('desk.moved.slots', { n: texts.length - 2 })) : null) : null;
  const character = said ? h('p', { class: 'lines-moved' }, h('button', { type: 'button', class: 'link', 'data-tab': 'character', 'data-k': 'moved:character' }, said)) : null;
  if (!all.length) return [character, h('p', { class: 'hint' }, doc === pinned || !pinned ? t('desk.moved.none') : t('desk.moved.same', { label: pinLabel })), shown];
  return [character, !list.length ? null : h('ul', { class: 'movedl', 'aria-label': t('desk.moved.label', { label: pinLabel }) }, list.slice(0, 6).map((m) => h('li', null, h('span', null, m.label), h('b', { class: m.dir }, m.text)))), shown];
}

