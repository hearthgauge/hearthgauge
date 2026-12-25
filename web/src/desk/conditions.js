// The body of the conditions bar (head.js): target, skull, number of targets, length, fighting style and the switches. Loaded when the bar
// is first opened.
import { t } from '../i18n.js';
import { h } from './ui.js';
import * as fmt from './format.js';

const TARGET_COUNTS = [1, 2, 3, 5, 8, 12];
const FIGHTS = [20, 60, 180, 600];
const SKULLS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
const select = (name, label, current, options) => h('label', { class: 'cond-f' }, h('span', null, label),
  h('select', { 'data-cond': name, 'data-k': 'c:' + name }, options.map(([v, text]) => h('option', { value: v, selected: String(v) === String(current) }, text))));

export function conditionsBody(doc) {
  const c = doc.conditions.value;
  const groups = {};
  for (const x of doc.conditions.toggles) (groups[x.group] = groups[x.group] || []).push(x);
  return [
    h('div', { class: 'cond-row' },
      select('target', t('desk.cond.target'), c.target, doc.conditions.targets.map((x) => [x.key, x.label])),
      select('skull', t('desk.cond.skull'), c.skull, SKULLS.map((n) => [n, n ? t('desk.skull.n', { n }) : t('desk.skull.none')])),
      select('targets', t('desk.cond.targets'), c.targets, [...new Set([...TARGET_COUNTS, c.targets])].sort((a, b) => a - b).map((n) => [n, n])),
      select('fight_s', t('desk.cond.fight'), c.fight_s, [...new Set([...FIGHTS, c.fight_s])].sort((a, b) => a - b).map((n) => [n, t('desk.seconds', { n })])),
      select('engine', t('desk.cond.engine'), doc.build.engine.value, doc.build.engine.choices.map((x) => [x.value, x.name]))),
    h('div', { class: 'cond-groups' }, Object.entries(groups).map(([name, list]) => h('fieldset', null, h('legend', null, t('desk.cond.group.' + name) === 'desk.cond.group.' + name ? name : t('desk.cond.group.' + name)),
      list.map((x) => h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-toggle': x.name, 'data-k': 't:' + x.name, checked: x.on }),
        h('span', null, x.label || x.name), x.gain ? h('em', null, t(x.on ? 'desk.cond.gain' : 'desk.cond.gain.off', { n: fmt.signed(x.gain * 100, 1) })) : null))))),
  ];
}
