// Everything above the strips that is read at a glance: the DPS beside the gauge, the versions with the line of
// what moved, the key figures, and the conditions bar. Pure views.
import { t } from '../i18n.js';
import { h, ev } from './ui.js';
import { targetOfFigure } from './inspect.js';
import { lineChanges } from './strips.js';
import { slotLabel } from './ui.js';
import * as fmt from './format.js';

function aboveLevel(doc) {
  const level = Number(doc.build && doc.build.level);
  const over = ((doc.gear && doc.gear.slots) || []).filter((s) => s.item && level && s.min_level > level);
  if (!over.length) return null;
  return h('p', { class: 'dps-over', title: over.map((s) => s.item).join(', ') }, over.length === 1 ? t('desk.over.one', { need: over[0].min_level, level }) : t('desk.over.n', { n: over.length, level }));
}

export function readout(doc, pinned, pinLabel, label, { status = 'idle', previous = null } = {}) {
  const total = doc.damage.total;
  const c = pinned && pinned !== doc ? fmt.change(total.value, pinned.damage.total.value, { kind: 'dps' }) : null;
  return [
    h('button', { type: 'button', class: 'dps', 'data-explain': 'dps', 'data-k': 'x:dps' },
      h('span', { class: 'dps-l' }, t('desk.dps')),
      h('span', { class: 'dps-v' + (total.value >= 10000 ? ' long' : '') }, fmt.dps(total.value)),
      previous !== null && fmt.sig3(previous) !== fmt.sig3(total.value) ? h('s', { class: 'was' }, fmt.dps(previous)) : null),
    h('p', { class: 'dps-r' }, fmt.range(total.lo, total.hi), ' ', ev(total.evidence)),
    h('p', { class: 'dps-d ' + (c ? c.dir : '') }, c ? t('desk.since', { change: c.text, label: pinLabel }) : label === 'A' ? t('desk.asopened') : ''),
    status === 'slow' ? h('p', { class: 'computing' }, t('desk.computing')) : null,
    aboveLevel(doc),
  ];
}

const FIGURES = [['desk.survival', ['ehp_phys', 'ehp_mag', 'hp', 'prr', 'mrr', 'dodge']], ['desk.offence', ['melee_power', 'ranged_power', 'spell_power', 'doublestrike', 'doubleshot']]];
export const figureLabel = (f, skull) => {
  const k = 'desk.fig.' + f.key;
  const s = t(k, { skull });
  return s === k ? f.label : s;
};

export function keyFigures(doc, pinned, previous = null) {
  return FIGURES.map(([name, keys]) => h('div', { class: 'fgs fgs-' + name.split('.')[1] }, h('h2', null, t(name)),
    keys.map((k) => doc.figures.find((f) => f.key === k)).filter(Boolean).map((f) => {
      const old = pinned && pinned !== doc ? pinned.figures.find((x) => x.key === f.key) : null;
      const c = old ? fmt.change(f.value, old.value, { unit: f.unit }) : null;
      const was = previous && previous.figures.find((x) => x.key === f.key);
      const target = targetOfFigure(doc, f.key);
      return h('button', { type: 'button', class: 'fg' + (c && c.dir !== 'same' ? ' ' + c.dir : ''), 'data-explain': target, 'data-k': 'fg:' + f.key },
        h('span', { class: 'fg-l' }, figureLabel(f, doc.defence.skull)),
        h('span', { class: 'fg-v' }, fmt.value(f.value, f.unit, 0), was && was.value !== f.value ? h('s', { class: 'was' }, fmt.short(was.value, 0)) : null),
        h('span', { class: 'fg-n' + (c && c.dir !== 'same' ? '' : ' evn') }, c && c.dir !== 'same' ? c.text : f.evidence === 'C' || f.evidence === 'D' ? fmt.evidence(f.evidence) : ''));
    })));
}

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

// pristine: nothing to compare or undo yet, so one line says what to do and no key is shown.
export function versions(store, pristine = false) {
  // before the first change: the row at rest, with the version as opened and the keys that will act
  if (pristine) return [
    h('ul', { class: 'scenes rest' }, h('li', null, h('span', { class: 'scene draft' }, h('kbd', null, 'A'), h('span', { class: 'scene-n' }, t('desk.opened')), h('em', null, fmt.dps(store.doc.damage.total.value))))),
    h('div', { class: 'vbar rest' }, h('button', { type: 'button', class: 'key', disabled: true }, t('desk.undo')), h('button', { type: 'button', class: 'key', disabled: true }, t('desk.keep', { label: 'B' }))),
    h('p', { class: 'start' }, t('desk.moved.none')),
  ];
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
  const can = store.work.gear !== null && !current && store.versions.length < 4;
  return [
    h('ul', { class: 'scenes' }, list,
      store.work.gear !== null && !current ? h('li', null, h('span', { class: 'scene draft' }, h('span', { class: 'scene-n' }, t('desk.working')), draftFigure(store, pinned))) : null),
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

// Kept to two rows of figures and one line of text, so that the head keeps its height while it is used.
export function movedLine(doc, pinned, pinLabel) {
  const all = moved(pinned, doc);
  const list = all.filter((m) => m.label !== t('desk.dps.short'));      // the DPS and its change are written large
  const lines = lineChanges(doc, pinned);
  const more = list.length > 6 ? t('desk.moved.more', { n: list.length - 6 }) : '';
  const texts = lines.map((c) => [slotLabel(c.slot) + (c.d ? ' ' + fmt.signed(c.d) + ' ' + t('desk.state.counted') : ''), [...c.on, ...c.off.map((x) => t('desk.moved.off', { line: x }))].slice(0, 2).join(', ')]);
  const shown = more || lines.length ? h('p', { class: 'lines-moved', title: texts.map((x) => x.join(' ')).join('\n') || null }, more ? h('span', null, more) : null,
    texts.slice(0, 4).map(([head, rest]) => h('span', null, h('b', null, head), ' ' + rest)), lines.length > 4 ? h('span', null, t('desk.moved.slots', { n: lines.length - 4 })) : null) : null;
  if (!all.length) return [h('p', { class: 'hint' }, doc === pinned || !pinned ? t('desk.moved.none') : t('desk.moved.same', { label: pinLabel })), shown];
  return [!list.length ? null : h('ul', { class: 'movedl', 'aria-label': t('desk.moved.label', { label: pinLabel }) }, list.slice(0, 6).map((m) => h('li', null, h('span', null, m.label), h('b', { class: m.dir }, m.text)))), shown];
}

const TARGET_COUNTS = [1, 2, 3, 5, 8, 12];
const FIGHTS = [20, 60, 180, 600];
const SKULLS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
const select = (name, label, current, options) => h('label', { class: 'cond-f' }, h('span', null, label),
  h('select', { 'data-cond': name, 'data-k': 'c:' + name }, options.map(([v, text]) => h('option', { value: v, selected: String(v) === String(current) }, text))));

// The Fortification of the target the figures are computed against, or null when it is not known.
export function fortification(doc) {
  const c = doc.conditions.value;
  if (c.fortification !== null && c.fortification !== undefined) return c.fortification;
  const note = (doc.conditions.targets.find((x) => x.key === c.target) || {}).note || '';
  const m = /Fortification (\d+)/.exec(note);
  return m ? Number(m[1]) : /no Fortification/.test(note) ? 0 : null;
}

// The one bar that opens: what the figures assume about the fight.
export function conditionsSummary(doc, work) {
  const c = doc.conditions.value;
  const target = doc.conditions.targets.find((x) => x.key === c.target);
  const fort = fortification(doc), name = target ? target.label : c.target;
  const parts = [fort === null ? name : t('desk.cond.fort', { target: name, n: fort }), c.skull ? t('desk.skull.n', { n: c.skull }) : t('desk.skull.none'), t(c.targets === 1 ? 'desk.targets.one' : 'desk.targets.n', { n: c.targets }), t('desk.seconds', { n: c.fight_s })];
  const toggles = Object.keys(work.conditions.toggles || {}).length;
  if (toggles) parts.push(t(toggles === 1 ? 'desk.cond.toggled.one' : 'desk.cond.toggled', { n: toggles }));
  return parts.join(' · ');
}

export function conditionsBar(doc, work, open) {
  const c = doc.conditions.value;
  const differs = Object.keys(work.conditions).length > 0 || !!work.engine;
  const groups = {};
  for (const x of doc.conditions.toggles) (groups[x.group] = groups[x.group] || []).push(x);
  return [
    h('button', { type: 'button', class: 'cond-h', 'aria-expanded': open ? 'true' : 'false', 'aria-controls': 'cond-body', 'data-act': 'cond', 'data-k': 'cond' },
      h('b', null, t('desk.conditions')), h('span', null, conditionsSummary(doc, work)), differs ? h('em', null, t('desk.cond.differs')) : null),
    h('div', { id: 'cond-body', hidden: !open },
      h('div', { class: 'cond-row' },
        select('target', t('desk.cond.target'), c.target, doc.conditions.targets.map((x) => [x.key, x.label])),
        select('skull', t('desk.cond.skull'), c.skull, SKULLS.map((n) => [n, n ? t('desk.skull.n', { n }) : t('desk.skull.none')])),
        select('targets', t('desk.cond.targets'), c.targets, [...new Set([...TARGET_COUNTS, c.targets])].sort((a, b) => a - b).map((n) => [n, n])),
        select('fight_s', t('desk.cond.fight'), c.fight_s, [...new Set([...FIGHTS, c.fight_s])].sort((a, b) => a - b).map((n) => [n, t('desk.seconds', { n })])),
        select('engine', t('desk.cond.engine'), doc.build.engine.value, doc.build.engine.choices.map((x) => [x.value, x.name]))),
      h('div', { class: 'cond-groups' }, Object.entries(groups).map(([name, list]) => h('fieldset', null, h('legend', null, t('desk.cond.group.' + name) === 'desk.cond.group.' + name ? name : t('desk.cond.group.' + name)),
        list.map((x) => h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-toggle': x.name, 'data-k': 't:' + x.name, checked: x.on }),
          h('span', null, x.name), x.gain ? h('em', null, t(x.on ? 'desk.cond.gain' : 'desk.cond.gain.off', { n: fmt.signed(x.gain * 100, 1) })) : null))))),
      ),
    doc.warnings.length ? h('ul', { class: 'warns' }, doc.warnings.map((w) => h('li', null, w))) : null,
  ];
}
