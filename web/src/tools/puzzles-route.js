// The Shadow Crypt: pick the color of the first room and the run, then one direction at a time.
import { h } from '../vdom.js';
import { ROUTES, steps } from '../puzzles/crypt.js';

export const ARROW = { N: '\u2191', S: '\u2193', E: '\u2192', W: '\u2190', D: '\u21ba' };
const RUNS = ['twelve', 'a', 'b'];

export function route(node, ctx) {
  const t = (k, v) => ctx.t('tools.puzzles.route.' + k, v);
  let color = null, run = 'twelve', at = 0;
  const list = () => steps(color, run);
  const word = (s) => t('go.' + s);
  const now = () => (at < list().length ? t('now', { n: at + 1, total: list().length, step: word(list()[at]) }) : t('done'));

  function move(to) { at = Math.max(0, Math.min(to, list().length)); draw(); ctx.say(now()); }

  const choice = (label, values, current, set, name) => h('div', { class: 'row', role: 'group', 'aria-label': label },
    values.map((v) => h('button', {
      type: 'button', class: 'key', 'data-k': `${name}-${v}`, 'aria-pressed': String(v === current),
      onclick: () => { set(v); at = 0; draw(); if (color) ctx.say(now()); },
    }, t(`${name}.${v}`))));

  function draw() {
    const all = color ? list() : [];
    ctx.put(node, [
      h('p', { class: 'hint' }, t('help')),
      h('h3', {}, t('color')),
      choice(t('color'), Object.keys(ROUTES), color, (v) => { color = v; }, 'room'),
      h('h3', {}, t('run')),
      choice(t('run'), RUNS, run, (v) => { run = v; }, 'team'),
      run === 'b' ? h('p', { class: 'hint' }, t('wait')) : null,
      color ? [
        h('p', { class: 'instruction' }, h('span', { class: 'arrow', 'aria-hidden': 'true' }, ARROW[all[at]] || '\u2713'), h('span', {}, now())),
        h('div', { class: 'row' },
          h('button', { type: 'button', class: 'key main', 'data-k': 'next', 'aria-disabled': at < all.length ? null : 'true', onclick: () => move(at + 1) }, t('next')),
          h('button', { type: 'button', class: 'key', 'data-k': 'back', 'aria-disabled': at ? null : 'true', onclick: () => move(at - 1) }, t('back')),
          h('button', { type: 'button', class: 'key', 'data-k': 'reset', onclick: () => move(0) }, t('reset'))),
        h('ol', { class: 'path', 'aria-label': t('all') }, all.map((s, i) => h('li', {
          class: i < at ? 'gone' : i === at ? 'here' : '', 'aria-current': i === at ? 'step' : null,
        }, h('span', { 'aria-hidden': 'true' }, `${i + 1}. ${ARROW[s]} ${s === 'D' ? 'DD' : s}`), h('span', { class: 'vh' }, word(s) + (i < at ? ', ' + t('walked') : ''))))),
      ] : h('p', { class: 'hint' }, t('first')),
    ]);
  }
  draw();
}
