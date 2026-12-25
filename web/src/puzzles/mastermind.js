// Adapted from yourddo (MIT), see THIRD-PARTY-NOTICES.md.
// The color code puzzle: four places, six colors. After each answer the next code
// is the one whose worst answer leaves the fewest codes (Knuth). Pure (no DOM). A code is a number 0 to 1295.

export const PLACES = 4;
export const COLORS = 6;
export const ALL = Object.freeze([...Array(COLORS ** PLACES).keys()]);
const PEGS = ALL.map((n) => [3, 2, 1, 0].map((p) => Math.floor(n / COLORS ** p) % COLORS));

export const pegs = (code) => PEGS[code];                              // colors 0 to 5, left to right
export const codeOf = (colors) => colors.reduce((n, c) => n * COLORS + c, 0);
export const FIRST = codeOf([0, 0, 1, 1]);

// black: right color in the right place; white: right color in another place. Packed as black * 5 + white.
const a = new Int8Array(COLORS), b = new Int8Array(COLORS);
function score(secret, guess) {
  const s = PEGS[secret], g = PEGS[guess];
  let black = 0, white = 0;
  a.fill(0); b.fill(0);
  for (let i = 0; i < PLACES; i++) {
    if (s[i] === g[i]) black++; else { a[s[i]]++; b[g[i]]++; }
  }
  for (let c = 0; c < COLORS; c++) white += Math.min(a[c], b[c]);
  return black * 5 + white;
}

export function feedback(secret, guess) {
  const k = score(secret, guess);
  return { black: Math.floor(k / 5), white: k % 5 };
}

export function nextGuess(possible) {
  if (possible.length <= 2) return possible[0];
  const left = new Set(possible);
  const bucket = new Uint16Array(25);
  let found = 0, least = Infinity, inside = false;
  for (const guess of ALL) {
    bucket.fill(0);
    let worst = 0;
    for (const secret of possible) {
      const n = ++bucket[score(secret, guess)];
      if (n > worst) { worst = n; if (worst > least) break; }
    }
    if (worst < least || (worst === least && !inside && left.has(guess))) { found = guess; least = worst; inside = left.has(guess); }
  }
  return found;
}

// The answer the game gave to `guess`: {possible, guess} for the next turn, or {error: 'input' | 'contradiction'}.
export function answer(possible, guess, black, white) {
  const whole = (v) => Number.isInteger(v) && v >= 0 && v <= PLACES;
  if (!whole(black) || !whole(white) || black + white > PLACES) return { error: 'input' };
  const left = possible.filter((code) => score(code, guess) === black * 5 + white);
  if (!left.length) return { error: 'contradiction' };
  return { possible: left, guess: black === PLACES ? guess : nextGuess(left) };
}
