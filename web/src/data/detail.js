// The panel beside the table (the whole screen on a phone): one thing, every line of it.
import { h, t, to } from './ui.js';

export function panel(d, { closeHref }) {
  return [
    h('div', { class: 'd-bar' }, d.back ? to(d.back, t('data.backtree'), { class: 'key', 'data-k': 'd-back' }) : null,
      closeHref ? to(closeHref, t('data.close'), { class: 'key d-close', 'data-k': 'd-close' }) : null),
    h('div', { class: 'd-body' },
      h('h2', { id: 'd-title', tabindex: '-1' }, d.title),
      d.sub ? h('p', { class: 'd-sub' }, d.sub) : null,
      d.actions && d.actions.length ? h('div', { class: 'd-acts' }, d.actions.map((a) => h('button', { type: 'button', class: 'key' + (a.act === 'try' ? ' main' : ''), 'data-act': a.act,
        'data-k': 'a-' + a.act, 'aria-pressed': a.pressed === undefined ? null : String(a.pressed) }, a.label))) : null,
      d.body),
  ];
}
