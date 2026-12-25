// What the player owns (as imported on /tools?t=items) and "Add to the shopping list", for the kinds that show items.
// Fetched with a kind, never with the page.
import { ownership } from '../owned/has.js';
import { owned } from '../owned/store.js';
import { h, section, t, to } from './ui.js';

let mine = null;                 // the answer of ownership(), once read
export async function loadMine() {
  if (!mine) mine = await ownership();
  return mine;
}
export const any = () => !!mine && mine.any;
export const has = (name) => !!mine && mine.has(name);
// The places that hold it, in words, each once: "Character, place".
export function places(name) {
  if (!has(name)) return [];
  return [...new Set(mine.where(name).map((e) => [e.character, e.inside || e.place].filter((x) => typeof x === 'string' && x).join(', ')).filter(Boolean))].slice(0, 4);
}
export function onChange(fn) {
  return owned.onChange(async () => { mine = await ownership(); fn(); });
}
export async function add(name, from) {
  const { want } = await import('../shopping/want.js');
  return want(name, from, { keepOwned: true });
}

// The filter "Only what I own" and what goes with it.
export const ownFilter = () => ({ key: 'own', label: t('data.own.only'), type: 'check', facet: 'own', get: (r) => (has(r.n) ? '1' : ''), test: (r) => has(r.n),
  chips: () => [['', t('data.own.only')]], render: (value) => h('div', { class: 'f f-check' + (value ? ' on' : '') },
    h('label', { class: 'opt-row' }, h('input', { type: 'checkbox', 'data-check': 'own', value: '1', checked: value ? true : null, 'data-k': 'f-own' }), h('span', null, t('data.own.only')), h('small', { 'data-own-n': '' })),
    any() ? null : h('a', { class: 'link', href: '/tools?t=items', 'data-k': 'own-import' }, t('data.own.import'))) });
export function paintOwn(box, counts, values) {
  const input = box.querySelector('[data-check="own"]');
  if (!input) return;
  input.checked = !!values.own;
  input.disabled = !any() && !values.own;
  input.closest('.f').classList.toggle('on', !!values.own);
  box.querySelector('[data-own-n]').textContent = any() ? ((counts && counts.get('1')) || 0).toLocaleString('en-US') : '';
}
export const emptyText = (values) => (values.own && !any() ? t('data.own.nothing') : '');
export const named = (name) => (has(name) ? [h('em', { class: 'tag own first' }, t('data.owned')), name] : name);
export const ownedSection = (name) => (has(name) ? section(t('data.owned'), h('p', null, places(name).join(' · ') || t('data.owned.yes'))) : null);
export const wantAction = () => ({ act: 'want', label: t('data.want') });
// What stands where the button was once the name is on the list.
export function wanted(out) {
  return out.saved ? [h('span', { role: 'status' }, t(out.added ? 'data.want.added' : 'data.want.there')), to('/tools?t=shopping', t('data.want.open'), { 'data-nav': null, 'data-k': 'want-open' })]
    : [h('span', { role: 'alert' }, t('data.want.failed'))];
}
