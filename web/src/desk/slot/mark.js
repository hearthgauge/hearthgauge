// The mark of what is held, and the way to the shopping list, on a row of the Slot tab. Pure views.
import { t } from '../../i18n.js';
import { h } from '../ui.js';
import { btn } from './item.js';

// has: what the player imported as owned (owned/has.js); absent when nothing was
export const haveMark = (has, name) => (has && has(name) ? h('em', { class: 'have' }, t('desk.sl.have')) : null);
// "Add to the shopping list" for one thing; none for what is held already
export const wantBtn = (has, name) => (has && has(name) ? null : btn('want', 'want:' + name, t('desk.sl.want'), { 'data-name': name, 'aria-label': t('desk.sl.want.name', { name }) }));
