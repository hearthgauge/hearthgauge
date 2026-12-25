// The characters a tool follows: a list, the one shown, and what each has ticked. Pure; used by sagas and favor, each
// with its own list in its own storage value. `blank()` gives the empty record of a tool, `clean(c)` reads a stored one.
export const MAX_CHARACTERS = 50;
const name = (s, fallback) => String(s ?? '').trim().slice(0, 40) || fallback;
export const isRecord = (v) => typeof v === 'object' && v !== null && !Array.isArray(v);

// Whatever was stored (nothing, another version, a damaged value) comes back as a usable state.
export function normalise(raw, clean, first) {
  const seen = new Set();
  const chars = (isRecord(raw) && Array.isArray(raw.chars) ? raw.chars : [])
    .filter((c) => isRecord(c) && Number.isSafeInteger(c.id) && c.id > 0 && !seen.has(c.id) && seen.add(c.id))
    .slice(0, MAX_CHARACTERS)
    .map((c) => ({ id: c.id, name: name(c.name, first), ...clean(c) }));
  if (!chars.length) chars.push({ id: 1, name: first, ...clean({}) });
  return { v: 1, chars, cur: chars.some((c) => c.id === raw?.cur) ? raw.cur : chars[0].id };
}

export const current = (state) => state.chars.find((c) => c.id === state.cur) || state.chars[0];
export const change = (state, fn) => ({ ...state, chars: state.chars.map((c) => (c.id === state.cur ? fn(c) : c)) });
export const select = (state, id) => (state.chars.some((c) => c.id === id) ? { ...state, cur: id } : state);
export const rename = (state, to) => change(state, (c) => ({ ...c, name: name(to, c.name) }));

export function add(state, to, clean) {
  if (state.chars.length >= MAX_CHARACTERS) return state;
  const id = Math.max(...state.chars.map((c) => c.id)) + 1;
  return { ...state, cur: id, chars: [...state.chars, { id, name: name(to, 'Character ' + id), ...clean({}) }] };
}

// The last one is not removed but emptied, so that there is always a character to tick for.
export function drop(state, clean, first) {
  const chars = state.chars.filter((c) => c.id !== state.cur);
  // whatever else the tool keeps beside its characters stays
  return { ...state, ...normalise({ chars, cur: chars[0]?.id }, clean, first) };
}
