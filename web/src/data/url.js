// The state of the page as an address: the kind, the text, the filters, the order, what is open, what is compared.
// Pure, so that a search can be shared and tested. A filter with several values is written once per value in the address
// and held here as one string, the values separated by "|".
const RESERVED = new Set(['k', 'q', 'sort', 'id', 'e', 'cmp', 'cols']);

export const EMPTY = Object.freeze({ k: '', q: '', filters: {}, sort: '', id: '', e: '', cmp: [], cols: [] });

export function parseAddress(search) {
  const p = new URLSearchParams(search || '');
  const filters = {};
  for (const [key, v] of p) if (!RESERVED.has(key) && v !== '') filters[key] = Object.hasOwn(filters, key) ? filters[key] + '|' + v : v;
  return { k: p.get('k') || '', q: p.get('q') || '', filters, sort: p.get('sort') || '', id: p.get('id') || '', e: p.get('e') || '',
    cmp: p.getAll('cmp').filter(Boolean).slice(0, 4), cols: (p.get('cols') || '').split(',').filter(Boolean).slice(0, 4) };
}

export function formatAddress(s) {
  const p = new URLSearchParams();
  if (s.k) p.set('k', s.k);
  if (s.q) p.set('q', s.q);
  for (const [key, v] of Object.entries(s.filters || {})) if (v !== null && v !== undefined) for (const one of String(v).split('|')) if (one !== '') p.append(key, one);
  if (s.sort) p.set('sort', s.sort);
  if (s.cols && s.cols.length) p.set('cols', s.cols.join(','));
  if (s.id) p.set('id', s.id);
  if (s.e) p.set('e', s.e);
  for (const n of s.cmp || []) p.append('cmp', n);
  const q = p.toString();
  return '/data' + (q ? '?' + q : '');
}

// The address of a link to one thing: the kind with that thing open, what is compared kept.
export const thing = (kind, name, extra = {}) => formatAddress({ k: kind, id: name, ...extra });
