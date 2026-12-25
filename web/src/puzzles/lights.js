// Adapted from yourddo (MIT), see THIRD-PARTY-NOTICES.md.
// The tile puzzles: pressing a tile flips it and its neighbors, the goal is every tile lit. Pure (no DOM).
// A board is rows x cols (36 cells at most), cells are numbered in reading order. The solver is Gaussian elimination
// over two states, then the solution with the fewest presses among all of them.

const RING = [1, 2, 7, 11, 14, 13, 8, 4];                       // the ring of the round board, in its 4x4 drawing
export const BOARDS = Object.freeze({
  '3x3': { rows: 3, cols: 3 },
  '4x4': { rows: 4, cols: 4 },
  '5x5': { rows: 5, cols: 5 },
  '6x6': { rows: 6, cols: 6 },
  ring: { rows: 4, cols: 4, layout: '0110100110010110', ring: RING },
  chaos: { rows: 3, cols: 5, layout: '101011010111111' },
  // a burned-out tile no longer lights, but can still be pressed and then flips its neighbors
  scorpion: { rows: 4, cols: 5, burnable: true },
});

export function boardOf(key, burned = []) {
  const { rows, cols, layout, ring = null, burnable = false } = BOARDS[key];
  const out = new Set(burnable ? burned : []);
  const drawn = Array.from({ length: rows * cols }, (_, i) => !layout || layout[i] === '1');
  const present = drawn.map((v, i) => v && !out.has(i));
  return { key, rows, cols, ring, burnable, present, pressable: burnable ? drawn : present };
}

// The cells that pressing cell i flips.
export function flips(board, i) {
  const { rows, cols, ring, present, pressable } = board;
  if (!pressable[i]) return [];
  let near;
  if (ring) {
    const k = ring.indexOf(i), n = ring.length;
    near = [i, ring[(k + n - 1) % n], ring[(k + 1) % n]];
  } else {
    const r = Math.floor(i / cols), c = i % cols;
    near = [[r, c], [r - 1, c], [r + 1, c], [r, c - 1], [r, c + 1]]
      .filter(([y, x]) => y >= 0 && y < rows && x >= 0 && x < cols).map(([y, x]) => y * cols + x);
  }
  return near.filter((j) => present[j]);
}

export function press(board, cells, i) {
  const next = cells.slice();
  for (const j of flips(board, i)) next[j] ^= 1;
  return next;
}

// A set of cells is one number: cells 0 to 31 in the low part, the rest times 2^32.
const HIGH = 2 ** 32;
const bit = (i) => (i < 32 ? [(1 << i) >>> 0, 0] : [0, 1 << (i - 32)]);
function ones(x) {
  x -= (x >>> 1) & 0x55555555;
  x = (x & 0x33333333) + ((x >>> 2) & 0x33333333);
  return (((x + (x >>> 4)) & 0x0f0f0f0f) * 0x01010101) >>> 24;
}

// solve(lo, hi): the unlit present cells as two bit words; the cells to press as one number, or -1 when no presses
// light the board.
export function makeSolver(board) {
  const n = board.rows * board.cols;
  const cells = [...Array(n).keys()];
  const effects = cells.map((p) => new Set(flips(board, p)));
  const rows = cells.filter((e) => board.present[e]).map((e) => ({ coef: cells.map((p) => effects[p].has(e)), tag: bit(e) }));
  const pivots = [];
  for (let col = 0; col < n && pivots.length < rows.length; col++) {
    const at = pivots.length;
    const found = rows.findIndex((row, r) => r >= at && row.coef[col]);
    if (found < 0) continue;
    [rows[at], rows[found]] = [rows[found], rows[at]];
    rows.forEach((row, r) => {
      if (r === at || !row.coef[col]) return;
      row.coef = row.coef.map((v, p) => v !== rows[at].coef[p]);
      row.tag = [(row.tag[0] ^ rows[at].tag[0]) >>> 0, row.tag[1] ^ rows[at].tag[1]];
    });
    pivots.push(col);
  }
  const free = cells.filter((p) => board.pressable[p] && !pivots.includes(p)).map((f) => {
    let [lo, hi] = bit(f);
    pivots.forEach((p, r) => { if (rows[r].coef[f]) { lo |= bit(p)[0]; hi |= bit(p)[1]; } });
    return [lo >>> 0, hi];
  });
  const where = pivots.map(bit);

  return (lo, hi = 0) => {
    let pl = 0, ph = 0;
    for (let r = 0; r < rows.length; r++) {
      const { tag } = rows[r];
      if ((ones(tag[0] & lo) + ones(tag[1] & hi)) & 1) {
        if (r >= pivots.length) return -1;                          // an equation no press can satisfy
        pl |= where[r][0]; ph |= where[r][1];
      }
    }
    let bl = pl, bh = ph, least = ones(pl) + ones(ph);
    for (let i = 1; i < 2 ** free.length; i++) {                    // every other solution, one free press at a time
      const toggle = free[31 - Math.clz32(i & -i)];
      pl ^= toggle[0]; ph ^= toggle[1];
      const count = ones(pl) + ones(ph);
      if (count < least) { least = count; bl = pl; bh = ph; }
    }
    return (bl >>> 0) + bh * HIGH;
  };
}

// cells: 1 lit, 0 unlit. The indexes to press, in reading order; null when the board cannot be lit.
export function solve(board, cells) {
  let lo = 0, hi = 0;
  cells.forEach((v, i) => { if (!v && board.present[i]) { lo |= bit(i)[0]; hi |= bit(i)[1]; } });
  const found = makeSolver(board)(lo >>> 0, hi);
  if (found < 0) return null;
  const low = found % HIGH, high = Math.floor(found / HIGH);
  return cells.map((_, i) => i).filter((i) => (i < 32 ? (low >>> i) & 1 : (high >>> (i - 32)) & 1));
}
