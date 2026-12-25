// The row that says which character is shown, and adds, renames or removes one. Pure: builds vdom.js nodes.
import { h } from '../vdom.js';
import * as chars from './chars.js';

// t(word) gives the tool's words under `tools.<key>.char.`; apply(state, message) stores and redraws.
export function picker(state, { t, apply, clean, first }) {
  const cur = chars.current(state);
  const typed = (e) => e.target.closest('form').querySelector('input').value;
  return h('form', { class: 'chars', onsubmit: (e) => { e.preventDefault(); apply(chars.rename(state, typed(e)), t('renamed')); } },
    h('label', null, h('span', null, t('pick')), h('select', { 'data-k': 'char', onchange: (e) => apply(chars.select(state, Number(e.target.value))) },
      state.chars.map((c) => h('option', { value: c.id, selected: c.id === state.cur }, c.name)))),
    h('label', null, h('span', null, t('name')), h('input', { type: 'text', maxlength: '40', value: cur.name, autocomplete: 'off', 'data-k': 'char-name' })),
    h('button', { type: 'submit', class: 'key', 'data-k': 'char-rename' }, t('rename')),
    h('button', { type: 'button', class: 'key', 'data-k': 'char-add', onclick: () => apply(chars.add(state, '', clean), t('added')) }, t('add')),
    h('button', { type: 'button', class: 'key', 'data-k': 'char-drop', onclick: () => apply(chars.drop(state, clean, first), t('removed')) }, t('remove')));
}
