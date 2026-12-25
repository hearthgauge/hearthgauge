// Adapted from yourddo (MIT), see THIRD-PARTY-NOTICES.md.
// The Shadow Crypt: the routes by the color of the first room east of the start. Pure (no DOM).
// N, S, E, W: go that way. D: Dimension Door back to the start. `twelve` is the 12-gear route; `a` and `b` are the two
// routes of the 8-gear run by two groups.

export const ROUTES = Object.freeze({
  red: { twelve: 'EEEESSNWNDSESSW', a: 'NNSEW', b: 'WWEWW' },
  green: { twelve: 'EEENNNNNNNDWSWSEW', a: 'WWNEW', b: 'WENEW' },
  blue: { twelve: 'DNWWWWNNNSSNWWEE', a: 'SNSEE', b: 'WSEEE' },
});

export const steps = (color, route) => [...(ROUTES[color]?.[route] || '')];
