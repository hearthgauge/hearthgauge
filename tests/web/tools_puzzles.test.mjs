// The puzzles of /tools: every board solved with the fewest presses or said impossible, every color code found, the
// routes, and the views played through their buttons.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { BOARDS, boardOf, flips, makeSolver, press, solve } from '../../web/src/puzzles/lights.js';
import { ALL, FIRST, answer, codeOf, feedback, pegs } from '../../web/src/puzzles/mastermind.js';
import { steps } from '../../web/src/puzzles/crypt.js';
import { PUZZLES, mount, puzzleOf } from '../../web/src/tools/puzzles.js';
import { textOf, walk } from '../../web/src/vdom.js';

const bits = (x) => { let n = 0; for (; x; x &= x - 1) n++; return n; };

// Every board of one shape (32 cells at most), checked against every possible set of presses.
function everyBoard(board) {
  const n = board.rows * board.cols;
  const full = board.present.reduce((m, v, i) => (v ? m | (1 << i) : m), 0);
  const effect = [...Array(n).keys()].map((i) => flips(board, i).reduce((m, j) => m | (1 << j), 0));
  const presses = [...Array(n).keys()].filter((i) => board.pressable[i]);
  const least = new Uint8Array(2 ** n);                              // fewest presses + 1 that give a lit set; 0: none
  least[0] = 1;
  for (let i = 1, set = 0, lit = 0; i < 2 ** presses.length; i++) {
    const p = presses[31 - Math.clz32(i & -i)];
    set ^= 1 << p; lit ^= effect[p];
    const count = bits(set) + 1;
    if (!least[lit] || count < least[lit]) least[lit] = count;
  }
  const solver = makeSolver(board);
  let solvable = 0, wrong = 0;
  for (let lit = 0; lit < 2 ** n; lit++) {
    if (lit & ~full) continue;
    const want = full ^ lit;                                         // what the presses have to flip
    const found = solver(want);
    if (!least[want]) { if (found !== -1) wrong++; continue; }
    solvable++;
    if (found < 0) { wrong++; continue; }
    let got = 0, count = 0;
    for (let x = found | 0; x; x &= x - 1) { got ^= effect[31 - Math.clz32(x & -x)]; count++; }
    if (got !== want || count !== least[want] - 1) wrong++;
  }
  return { solvable, wrong };
}

test('every 3x3, 4x4, ring, Total Chaos and Monastery board: fewest presses, or said impossible', () => {
  const expect = { '3x3': 2 ** 9, '4x4': 2 ** 12, ring: 2 ** 8, chaos: 2 ** 11 };
  for (const [key, solvable] of Object.entries(expect)) assert.deepEqual(everyBoard(boardOf(key)), { solvable, wrong: 0 }, key);
  const full = everyBoard(boardOf('scorpion'));
  assert.equal(full.wrong, 0);
  assert.ok(full.solvable > 0);
});

test('every Monastery board with one burned-out tile', () => {
  for (let i = 0; i < 20; i++) assert.equal(everyBoard(boardOf('scorpion', [i])).wrong, 0, 'burned ' + i);
});

test('every 5x5 board: a quarter can be lit, the rest are said impossible', () => {
  assert.deepEqual(everyBoard(boardOf('5x5')), { solvable: 2 ** 23, wrong: 0 });
});

test('6x6: every single unlit tile has its presses, so by addition every board has; samples checked', () => {
  const board = boardOf('6x6');
  const lit = Array(36).fill(1);
  let seed = 1;
  const random = () => ((seed = (seed * 48271) % 2147483647) >> 16) & 1;
  const samples = [...Array(36).keys()].map((i) => lit.map((v, j) => (i === j ? 0 : v)));
  for (let k = 0; k < 500; k++) samples.push(lit.map(random));
  for (const cells of samples) {
    const after = solve(board, cells).reduce((c, i) => press(board, c, i), cells);
    assert.deepEqual(after, lit);
  }
});

test('Monastery with any burned-out tiles: what is pressed on a lit board can be undone', () => {
  for (let burned = 0; burned < 2 ** 20; burned += 97) {
    const board = boardOf('scorpion', [...Array(20).keys()].filter((i) => (burned >> i) & 1));
    const lit = board.present.map(Number);
    const cells = [0, 7, 13, 19].reduce((c, i) => press(board, c, i), lit);
    const found = solve(board, cells);
    assert.ok(found && found.length <= 4, String(burned));
    assert.deepEqual(found.reduce((c, i) => press(board, c, i), cells), lit, String(burned));
  }
});

test('the shapes: only the Monastery burns out, the ring has eight tiles that flip three', () => {
  assert.deepEqual(boardOf('3x3', [0]).present, Array(9).fill(true));
  const ring = boardOf('ring');
  assert.equal(ring.present.filter(Boolean).length, 8);
  for (const i of BOARDS.ring.ring) assert.equal(flips(ring, i).length, 3);
  const burned = boardOf('scorpion', [6]);
  assert.deepEqual(flips(burned, 6).sort((x, y) => x - y), [1, 5, 7, 11]);
  assert.deepEqual(solve(boardOf('chaos'), Array(15).fill(0)), [0, 4, 7, 11, 13]);
});

test('every color code is found, in five guesses at most', () => {
  const memo = new Map();
  let longest = 0;
  for (const secret of ALL) {
    let possible = ALL, guess = FIRST, history = '', turns = 0;
    for (;;) {
      turns++;
      const { black, white } = feedback(secret, guess);
      if (black === 4) break;
      history += `${guess}:${black}${white};`;
      if (!memo.has(history)) memo.set(history, answer(possible, guess, black, white));
      ({ possible, guess } = memo.get(history));
      assert.ok(possible.includes(secret) && turns < 10);
    }
    assert.equal(guess, secret);
    longest = Math.max(longest, turns);
  }
  assert.equal(longest, 5);
});

test('pegs that cannot be are said so', () => {
  assert.deepEqual(pegs(codeOf([5, 0, 2, 3])), [5, 0, 2, 3]);
  assert.deepEqual(answer(ALL, FIRST, 3, 2), { error: 'input' });
  assert.deepEqual(answer(ALL, FIRST, -1, 0), { error: 'input' });
  assert.deepEqual(answer(ALL, FIRST, 3, 1), { error: 'contradiction' });
});

test('the routes of the Shadow Crypt', () => {
  assert.equal(steps('red', 'twelve').join(''), 'EEEESSNWNDSESSW');
  for (const color of ['red', 'green', 'blue']) {
    for (const run of ['twelve', 'a', 'b']) assert.match(steps(color, run).join(''), /^[NSEWD]{5,}$/);
  }
  assert.deepEqual(steps('pink', 'a'), []);
});

test('the other names open the same puzzles', () => {
  assert.deepEqual(['codex', 'toxic', 'mythal', 'x', null].map(puzzleOf), ['shroud', 'scorpion', 'mastermind', null, null]);
});

// The views, played through their buttons: the page's put() is replaced by one that keeps the last tree.
const words = JSON.parse(readFileSync(new URL('../../web/src/i18n/en.tools.puzzles.json', import.meta.url), 'utf8'));
function open(query) {
  let tree = [];
  const said = [], missing = new Set();
  const ctx = {
    params: new URLSearchParams(query), setParams() {}, say: (s) => said.push(s),
    t: (k, v = {}) => { if (!(k in words)) missing.add(k); return (words[k] || k).replace(/\{(\w+)\}/g, (m, n) => (n in v ? v[n] : m)); },
    put: (_, content) => { tree = [content].flat(5).filter(Boolean); },
  };
  mount({}, ctx);
  const all = () => { const out = []; tree.forEach((n) => walk(n, (x) => { out.push(x); })); return out; };
  const find = (k) => all().find((x) => x.attrs['data-k'] === k);
  return {
    said, missing, find, all,
    text: () => tree.map(textOf).join(' '),
    click(k) { const node = find(k); assert.ok(node, 'no button ' + k); node.attrs.onclick(); },
  };
}

test('a tile puzzle: copy, solve, follow the numbers, start again', () => {
  const view = open('p=chaos');
  view.click('main');
  assert.match(view.said.at(-1), /Presses to do: 5\. Next: press 1, row 1, column 1\./);
  for (let i = 0; i < 2; i++) view.click('main');
  assert.match(view.text(), /Presses left: 3/);
  view.click('reset');
  assert.match(view.text(), /Presses left: 5/);
  for (let i = 0; i < 5; i++) view.click('main');
  assert.match(view.text(), /No press left/);
  assert.match(textOf(view.find('main')), /Back to the start/);   // the focus stays on the main key
  assert.equal(view.all().filter((x) => /(^| )tile lit/.test(x.attrs.class || '')).length, 11);
  view.click('tile-0');                                    // a press too many is counted again
  assert.match(view.said.at(-1), /not on the list/);
  assert.deepEqual([...view.missing], []);
});

test('a board that cannot be lit is said so; a burned-out tile is three taps away', () => {
  const view = open('p=shroud&size=4x4');
  view.click('tile-0');
  view.click('main');
  assert.match(view.text(), /No set of presses lights this board/);
  const monastery = open('p=toxic');
  monastery.click('tile-3'); monastery.click('tile-3');
  assert.match(monastery.find('tile-3').attrs['aria-label'], /burned out/);
  monastery.click('tile-3');
  assert.match(monastery.find('tile-3').attrs['aria-label'], /unlit/);
  for (const size of ['3x3', '4x4', '5x5', '6x6', 'ring']) view.click('size-' + size);
  assert.deepEqual([...view.missing, ...monastery.missing], []);
});

test('the color code: an impossible answer keeps the guess, an answer can be taken back', () => {
  const view = open('p=mythal');
  view.click('black-3'); view.click('white-1'); view.click('send');
  assert.match(view.text(), /No code gives these pegs/);
  view.click('black-0'); view.click('white-0'); view.click('send');
  assert.match(view.text(), /Codes that still fit: 256/);
  view.click('back');
  assert.match(view.text(), /Codes that still fit: 1296/);
  view.click('black-4'); view.click('white-0'); view.click('send');
  assert.match(view.text(), /Solved/);
  assert.deepEqual([...view.missing], []);
});

test('the route: one step at a time, back and start again', () => {
  const view = open('p=crypt');
  view.click('room-blue');
  assert.match(view.text(), /Step 1 of 16: Dimension Door/);
  view.click('next');
  assert.match(view.text(), /Step 2 of 16: Go north/);
  view.click('back'); view.click('team-b');
  assert.match(view.text(), /Step 1 of 5: Go west/);
  for (let i = 0; i < 5; i++) view.click('next');
  assert.match(view.text(), /Route complete/);
  view.click('reset');
  assert.match(view.text(), /Step 1 of 5/);
  assert.deepEqual([...view.missing], []);
});

test('the first screen lists the five puzzles', () => {
  const view = open('');
  assert.equal(view.all().filter((x) => x.tag === 'a').length, PUZZLES.length);
  assert.deepEqual([...view.missing], []);
});

test('the marker of the next press on a lit tile is dark in both themes', () => {
  const css = readFileSync(new URL('../../web/src/tools/puzzles.css', import.meta.url), 'utf8');
  assert.match(css, /\.tile\.lit\.now:not\(:focus-visible\)\{outline-color:#14181b\}/);
});
