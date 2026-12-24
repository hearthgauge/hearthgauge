// What a stored gear set is called and what is said about it, the same in the Slot and Leveling tabs.
import { t } from '../../i18n.js';
import { h } from '../ui.js';

// said once above the cards instead of on each one
const CRAFTED = 'The level score used here was set up with crafted gear, so its absolute level is rough.';
const PLAIN = {
  'This set gives up some survival to gain damage.': 'desk.sets.trade',
  'Where at least one of these items drops is not known with certainty.': 'desk.sets.drop',
};
// a figure of the sheet was read on the character the set was made on, not on the build on screen
const ON_REF = /^(Hit Points|MRR|PRR|Fortification) is [\d,.]+, (below|above)/;
export const flagWords = (flags) => (flags || []).filter((f) => f !== CRAFTED).map((f) => (PLAIN[f] ? t(PLAIN[f]) : ON_REF.test(f) ? t('desk.sets.on_ref', { flag: f }) : f));
export const craftedNote = (rows) => (rows.some((r) => (r.flags || []).includes(CRAFTED)) ? h('p', { class: 'hint' }, t('desk.sets.crafted')) : null);

export function setTitle(r) {
  const [a, b] = r.levels;
  const span = r.kind === 'endgame' ? t('desk.sets.endgame', { a }) : a === b ? t('desk.sets.level', { a }) : t('desk.sets.levels', { a, b });
  return [span, r.role, /^(Leveling|End game)$/.test(r.aim || '') ? '' : r.aim].filter(Boolean).join(' · ');
}
