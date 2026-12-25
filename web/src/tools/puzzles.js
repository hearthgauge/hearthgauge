// The puzzles of some quests: pick one (p in the address), copy what the game shows, follow the numbered presses.
// The rules are in ../puzzles/; the color code and the route have their own views.
import { h } from '../vdom.js';
import { address } from './index.js';
import { BOARDS, boardOf, press, solve } from '../puzzles/lights.js';
import { FIRST, pegs } from '../puzzles/mastermind.js';
import { steps } from '../puzzles/crypt.js';
import { mastermind } from './puzzles-mastermind.js';
import { ARROW, route } from './puzzles-route.js';

export const PUZZLES = Object.freeze(['shroud', 'chaos', 'scorpion', 'mastermind', 'crypt']);
// The other names players know them by, also accepted in the address.
const ALIASES = { codex: 'shroud', toxic: 'scorpion', mythal: 'mastermind' };
export const puzzleOf = (p) => (PUZZLES.includes(p) ? p : ALIASES[p] || null);

const SIZES = ['3x3', '4x4', '5x5', '6x6', 'ring'];

const key = (k, label, onclick, more = {}) => h('button', { type: 'button', class: 'key', 'data-k': k, onclick, ...more }, label);

// The arrows move between the tiles of a board.
function arrows(cols) {
  return (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -cols, ArrowDown: cols }[e.key];
    if (!step) return;
    e.preventDefault();
    const all = [...e.currentTarget.children];
    for (let i = all.indexOf(e.target) + step; i >= 0 && i < all.length; i += step) {
      if (all[i].tagName === 'BUTTON') return all[i].focus();
    }
  };
}

// A tile puzzle. Two states: copying the board from the game (plan null), then playing the presses.
export function lights(node, ctx, puzzle) {
  const t = (k, v) => ctx.t('tools.puzzles.' + k, v);
  let size = puzzle === 'shroud' ? (SIZES.includes(ctx.params.get('size')) ? ctx.params.get('size') : '3x3') : puzzle;
  let cells, burned, plan, start, done, failed;

  function clear() {
    const n = boardOf(size).present.length;
    cells = Array(n).fill(0); burned = new Set(); plan = null; failed = false;
  }
  const board = () => boardOf(size, [...burned]);
  const where = (i) => ({ r: Math.floor(i / board().cols) + 1, c: (i % board().cols) + 1 });
  const next = () => plan?.find((i) => !done.has(i));

  function tell(text) { draw(); ctx.say(text); }
  const whatNext = () => {
    const i = next();
    return i === undefined ? t('lights.solved') : t('lights.next', { n: plan.indexOf(i) + 1, ...where(i) });
  };

  function work() {
    const found = solve(board(), cells);
    if (!found) { plan = null; failed = true; return tell(t('lights.impossible')); }
    plan = found; done = new Set(); failed = false; start = cells.slice();
    tell(found.length ? t('lights.count', { n: found.length }) + ' ' + whatNext() : t('lights.solved'));
  }

  // A tap on a tile: while copying, it changes the tile; while playing, it is a press in the game.
  function tap(i) {
    if (!plan) {
      failed = false;
      if (burned.has(i)) burned.delete(i);
      else if (cells[i] && board().burnable) { burned.add(i); cells[i] = 0; }
      else cells[i] ^= 1;
      return tell(t(burned.has(i) ? 'lights.burned' : cells[i] ? 'lights.lit' : 'lights.unlit'));
    }
    if (!board().pressable[i]) return;
    cells = press(board(), cells, i);
    if (plan.includes(i) && !done.has(i)) { done.add(i); return tell(whatNext()); }
    // a press outside the list: count again from the board as it is now
    const found = solve(board(), cells);
    if (!found) { plan = null; failed = true; return tell(t('lights.impossible')); }
    plan = found; done = new Set();
    tell(t('lights.again') + ' ' + whatNext());
  }

  function tile(i) {
    const b = board();
    if (!b.pressable[i]) return h('span', { class: 'gap', 'aria-hidden': 'true' });
    const gone = burned.has(i);
    const at = plan ? plan.indexOf(i) : -1;
    const state = t(gone ? 'lights.burned' : cells[i] ? 'lights.lit' : 'lights.unlit');
    const mark = at < 0 ? '' : done.has(i) ? t('lights.pressed', { n: at + 1 }) : t('lights.topress', { n: at + 1 });
    return h('button', {
      type: 'button', 'data-k': 'tile-' + i, onclick: () => tap(i),
      class: ['tile', gone ? 'out' : cells[i] ? 'lit' : '', at >= 0 && !done.has(i) ? 'todo' : '', at >= 0 && i === next() ? 'now' : ''].filter(Boolean).join(' '),
      'aria-pressed': plan || b.burnable ? null : String(!!cells[i]),
      'aria-label': [t('lights.tile', where(i)), state, mark].filter(Boolean).join(', '),
    },
    h('span', { class: 'num', 'aria-hidden': 'true' }, at < 0 ? '' : done.has(i) ? '\u2713' : String(at + 1)),
    h('span', { class: 'state', 'aria-hidden': 'true' }, t(gone ? 'lights.short.burned' : cells[i] ? 'lights.short.lit' : 'lights.short.unlit')));
  }

  function draw() {
    const b = board();
    const left = plan ? plan.length - done.size : 0;
    ctx.put(node, [
      puzzle === 'shroud' ? h('div', { class: 'row', role: 'group', 'aria-label': t('lights.size') }, SIZES.map((s) =>
        key('size-' + s, s === 'ring' ? t('lights.ring') : s.replace('x', ' \u00d7 '), () => {
          size = s; clear(); ctx.setParams({ p: puzzle, size: s }); draw();
        }, { 'aria-pressed': String(s === size) }))) : null,
      h('p', { class: 'hint' }, t(plan ? 'lights.help.play' : b.burnable ? 'lights.help.burn' : 'lights.help.copy')),
      h('div', { class: 'board cols' + b.cols, role: 'group', 'aria-label': t('lights.board'), onkeydown: arrows(b.cols) },
        b.present.map((_, i) => tile(i))),
      h('p', { class: 'now-line' }, plan ? whatNext() : failed ? t('lights.impossible') : ''),
      plan && left ? h('p', { class: 'hint' }, t('lights.left', { n: left })) : null,
      h('div', { class: 'row' },
        plan ? [
          left ? key('main', t('lights.step'), () => tap(next()), { class: 'key main' }) : null,
          key(left ? 'reset' : 'main', t('lights.reset'), () => { cells = start.slice(); done = new Set(); plan = solve(board(), cells); tell(whatNext()); }),
          key('edit', t('lights.edit'), () => { plan = null; tell(t('lights.help.copy')); }),
        ] : key('main', t('lights.solve'), work, { class: 'key main' }),
        plan ? null : key('clear', t('lights.clear'), () => { clear(); draw(); })),
    ]);
  }
  clear();
  draw();
}

// A small drawing of what a puzzle looks like, from its own data.
function preview(p) {
  if (p === 'mastermind') return h('span', { class: 'mini row4', 'aria-hidden': 'true' }, pegs(FIRST).map((c) => h('i', { class: 'c' + (c + 1) }, String(c + 1))));
  if (p === 'crypt') return h('span', { class: 'mini way', 'aria-hidden': 'true' }, steps('red', 'twelve').slice(2, 7).map((d) => ARROW[d]).join(' '));
  const size = p === 'shroud' ? '3x3' : p;
  return h('span', { class: 'mini cols' + BOARDS[size].cols, 'aria-hidden': 'true' }, boardOf(size).present.map((on) => h('i', { class: on ? null : 'no' })));
}

// Before a choice, the five puzzles with their drawings; after it, one row of names that scrolls on a narrow screen.
export function mount(node, ctx) {
  const puzzle = puzzleOf(ctx.params.get('p'));
  const list = h('nav', { class: puzzle ? 'picks small' : 'picks', 'aria-label': ctx.t('tools.puzzles.pick') }, h('ul', {}, PUZZLES.map((p) => h('li', {},
    h('a', { href: address('puzzles', { p }), 'aria-current': p === puzzle ? 'page' : null },
      puzzle ? null : preview(p),
      h('span', { class: 'words' }, h('b', {}, ctx.t(`tools.puzzles.name.${p}`)), puzzle ? null : h('span', {}, ctx.t(`tools.puzzles.where.${p}`))))))));
  // the puzzle redraws only its own part, so the list and the heading are written once
  let part = null;
  const frame = () => [list, puzzle ? [h('h2', {}, ctx.t(`tools.puzzles.name.${puzzle}`)), h('p', { class: 'hint' }, ctx.t(`tools.puzzles.where.${puzzle}`))] : null,
    puzzle ? h('div', { class: 'play' }, part) : null];
  if (!puzzle) return ctx.put(node, frame());
  let written = false;
  const own = {
    ...ctx,
    put(_, content) {
      part = content;
      const box = written && node.querySelector?.('.play');
      if (box) ctx.put(box, content);
      else ctx.put(node, frame());
      written = true;
    },
  };
  if (puzzle === 'mastermind') mastermind(node, own);
  else if (puzzle === 'crypt') route(node, own);
  else lights(node, own, puzzle);
  node.querySelector?.('.picks [aria-current=page]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}
