// Everything above the strips that is read at a glance: the DPS beside the gauge, the versions at rest, the key
// figures, and the conditions bar. Pure views.
import { t } from '../i18n.js';
import { h, ev } from './ui.js';
import { targetOfFigure } from './inspect.js';
import * as fmt from './format.js';
import { stable } from './address.js';

function aboveLevel(doc) {
  const level = Number(doc.build && doc.build.level);
  const over = ((doc.gear && doc.gear.slots) || []).filter((s) => s.item && level && s.min_level > level);
  if (!over.length) return null;
  return h('p', { class: 'dps-over', title: over.map((s) => s.item).join(', ') }, over.length === 1 ? t('desk.over.one', { need: over[0].min_level, level }) : t('desk.over.n', { n: over.length, level }));
}

export function readout(doc, pinned, pinLabel, label, { status = 'idle', previous = null, differs = false, plain = null } = {}) {
  const total = doc.damage.total;
  const c = pinned && pinned !== doc ? fmt.change(total.value, pinned.damage.total.value, { kind: 'dps' }) : null;
  return [
    h('button', { type: 'button', class: 'dps', 'data-explain': 'dps', 'data-k': 'x:dps' },
      h('span', { class: 'dps-l' }, t('desk.dps')),
      h('span', { class: 'dps-v' + (total.value >= 10000 ? ' long' : '') }, fmt.dps(total.value)),
      previous !== null && fmt.sig3(previous) !== fmt.sig3(total.value) ? h('s', { class: 'was' }, fmt.dps(previous)) : null),
    h('p', { class: 'dps-r' }, fmt.range(total.lo, total.hi), ' ', ev(total.evidence)),
    h('p', { class: 'dps-d ' + (c ? c.dir : '') }, c ? t('desk.since', { change: c.text, label: pinLabel }) : label !== 'A' ? '' : !differs ? t('desk.asopened') : plain === null || fmt.dps(plain) === fmt.dps(total.value) ? t('desk.asopened.cond') : t('desk.asopened.was', { value: fmt.dps(plain) })),
    status === 'slow' ? h('p', { class: 'computing' }, t('desk.computing')) : null,
    aboveLevel(doc),
    h('button', { type: 'button', class: 'key dps-buffs', 'data-place': 'buffs', 'data-k': 'r:buffs' }, t('desk.bf.open')),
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

// Before the first change: the row at rest, with the version as opened and the keys that will act. After it, since.js
// draws the row (versions) and the line under it (movedLine).
export function atRest(store) {
  return [
    h('ul', { class: 'scenes rest' }, h('li', null, h('span', { class: 'scene draft' }, h('kbd', null, 'A'), h('span', { class: 'scene-n' }, t('desk.opened')), h('em', null, fmt.dps(store.doc.damage.total.value))))),
    h('div', { class: 'vbar rest' }, h('button', { type: 'button', class: 'key', disabled: true }, t('desk.undo')), h('button', { type: 'button', class: 'key', disabled: true }, t('desk.keep', { label: 'B' }))),
    h('p', { class: 'start' }, t('desk.moved.none')),
  ];
}

// The Fortification of the target the figures are computed against, or null when it is not known.
export function fortification(doc) {
  const c = doc.conditions.value;
  if (c.fortification !== null && c.fortification !== undefined) return c.fortification;
  const note = (doc.conditions.targets.find((x) => x.key === c.target) || {}).note || '';
  const m = /Fortification (\d+)/.exec(note);
  return m ? Number(m[1]) : /no Fortification/.test(note) ? 0 : null;
}

// The one bar that opens: what the figures assume about the fight.
// The stances are those a carried build was shared with (source.opened): the reader switched none of them.
export function ownToggles(work, opened) {
  const own = (opened && opened.toggles) || {};
  return Object.keys(own).length > 0 && stable(own) === stable(work.conditions.toggles || {});
}

export function conditionsSummary(doc, work, opened) {
  const c = doc.conditions.value;
  const target = doc.conditions.targets.find((x) => x.key === c.target);
  const fort = fortification(doc), name = target ? target.label : c.target;
  const parts = [fort === null ? name : t('desk.cond.fort', { target: name, n: fort }), c.skull ? t('desk.skull.n', { n: c.skull }) : t('desk.skull.none'), t(c.targets === 1 ? 'desk.targets.one' : 'desk.targets.n', { n: c.targets }), t('desk.seconds', { n: c.fight_s })];
  const toggles = Object.keys(work.conditions.toggles || {}).length;
  const said = ownToggles(work, opened) ? 'desk.cond.own' : 'desk.cond.toggled';
  if (toggles) parts.push(t(toggles === 1 ? said + '.one' : said, { n: toggles }));
  const { buffs, debuffs, guild_level: guild, foe, bonus } = work.conditions;
  const counted = (key, n) => parts.push(t(n === 1 ? key + '.one' : key, { n }));
  if (buffs) if (buffs.length > 3) counted('desk.cond.buffs', buffs.length); else parts.push(buffs.map((x) => x.replace('Bard: ', '')).join(', '));
  if (debuffs) counted('desk.cond.debuffs', debuffs.length);
  if (guild !== undefined) parts.push(t('desk.cond.guild', { n: guild }));
  if (foe) parts.push(t('desk.cond.foe'));
  if (bonus) counted('desk.cond.bonus', bonus.length);
  return parts.join(' · ');
}

// body: conditions.js, once it is loaded.
export const notDefault = (work, opened) => !!work.engine || Object.keys(work.conditions).some((k) => k !== 'toggles' || !ownToggles(work, opened));

export function conditionsBar(doc, work, open, body, opened) {
  const differs = notDefault(work, opened);
  return [
    h('button', { type: 'button', class: 'cond-h', 'aria-expanded': open ? 'true' : 'false', 'aria-controls': 'cond-body', 'data-act': 'cond', 'data-k': 'cond' },
      h('b', null, t('desk.conditions')), h('span', null, conditionsSummary(doc, work, opened)), differs ? h('em', null, t('desk.cond.differs')) : null),
    h('button', { type: 'button', class: 'key cond-more', 'data-place': 'buffs', 'data-k': 'c:buffs' }, t('desk.bf.open')),
    h('div', { id: 'cond-body', hidden: !open }, open && body ? body(doc) : null,
      doc.warnings.length ? h('ul', { class: 'warns' }, doc.warnings.map((w) => h('li', null, w))) : null),
  ];
}
