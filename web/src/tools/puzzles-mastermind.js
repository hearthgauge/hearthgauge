// The color code of Reaver's Fate (and The Key to the Mythal): try the code shown, give the pegs back.
import { h } from '../vdom.js';
import { ALL, FIRST, PLACES, answer, pegs } from '../puzzles/mastermind.js';

export function mastermind(node, ctx) {
  const t = (k, v) => ctx.t('tools.puzzles.code.' + k, v);
  let turns, possible, guess, black, white, error;
  const clear = () => { turns = []; possible = ALL; guess = FIRST; black = white = 0; error = null; };
  const names = (code) => pegs(code).map((c) => t('color' + (c + 1))).join(', ');
  const solved = () => turns.at(-1)?.black === PLACES;

  const code = (value) => h('ol', { class: 'pegs' }, pegs(value).map((c) =>
    h('li', { class: 'peg c' + (c + 1) }, h('b', { 'aria-hidden': 'true' }, String(c + 1)), h('span', {}, t('color' + (c + 1))))));

  const count = (name, value, set) => h('fieldset', {}, h('legend', {}, t(name)),
    h('div', { class: 'row' }, [0, 1, 2, 3, 4].map((n) => h('button', {
      type: 'button', class: 'key', 'data-k': `${name}-${n}`, 'aria-pressed': String(n === value), onclick: () => { set(n); error = null; draw(); },
    }, String(n)))));

  function send() {
    const found = answer(possible, guess, black, white);
    error = found.error || null;
    if (error) { draw(); return ctx.say(t('error.' + error)); }
    turns.push({ guess, possible, black, white });
    ({ possible, guess } = found);
    black = white = 0;
    draw();
    ctx.say(solved() ? t('solved') : t('next', { code: names(guess) }));
  }

  function back() {
    const last = turns.pop();
    if (!last) return;
    ({ guess, possible, black, white } = last);
    error = null;
    draw();
    ctx.say(t('next', { code: names(guess) }));
  }

  function draw() {
    ctx.put(node, [
      h('p', { class: 'hint' }, t('help')),
      h('h3', {}, t(solved() ? 'solved' : possible.length === 1 ? 'last' : 'try', { n: turns.length + 1 })),
      code(guess),
      solved() ? null : [
        h('p', { class: 'hint' }, t('possible', { n: possible.length })),
        count('black', black, (n) => { black = n; }),
        count('white', white, (n) => { white = n; }),
      ],
      error ? h('p', { class: 'problem-line' }, t('error.' + error)) : null,
      h('div', { class: 'row' },
        solved() ? null : h('button', { type: 'button', class: 'key main', 'data-k': 'send', onclick: send }, t('send')),
        h('button', { type: 'button', class: 'key', 'data-k': 'back', 'aria-disabled': turns.length ? null : 'true', onclick: back }, t('back')),
        h('button', { type: 'button', class: 'key', 'data-k': solved() ? 'send' : 'reset', onclick: () => { clear(); draw(); ctx.say(t('next', { code: names(guess) })); } }, t('reset'))),
      turns.length ? h('table', { class: 'turns' },
        h('caption', {}, t('history')),
        h('thead', {}, h('tr', {}, ['turn', 'guess', 'black', 'white'].map((k) => h('th', { scope: 'col' }, t(k))))),
        h('tbody', {}, turns.map((x, i) => h('tr', {}, h('th', { scope: 'row' }, String(i + 1)),
          h('td', {}, names(x.guess)), h('td', {}, String(x.black)), h('td', {}, String(x.white)))))) : null,
    ]);
  }
  clear();
  draw();
}
