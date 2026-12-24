// The site is written in American English. Words that come from the generated data or from the engine's message
// catalogue keep their source's spelling there; they are respelled where they are shown. Identifiers are left alone:
// a word glued to an underscore is not matched.
const WORDS = [[/\b([Dd])efence/g, '$1efense'], [/\b([Aa])rmour/g, '$1rmor'], [/\b([Cc])olour/g, '$1olor'], [/\b([Nn])eighbour/g, '$1eighbor'],
  [/\b([Jj])udgement/g, '$1udgment'], [/\b([Mm])odell(ed|ing)/g, '$1odel$2']];
export const american = (s) => WORDS.reduce((x, [re, to]) => x.replace(re, to), s);

// Every text of a stored document, except the fields that are expressions or names of things.
const NAMES = new Set(['expr', 'k', 'key', 'sym', 'param', 'out', 'stat', 'url', 'src']);
export function respell(doc) {
  if (typeof doc === 'string') return american(doc);
  if (Array.isArray(doc)) return doc.map(respell);
  if (!doc || typeof doc !== 'object') return doc;
  return Object.fromEntries(Object.entries(doc).map(([k, v]) => [k, NAMES.has(k) && typeof v === 'string' ? v : respell(v)]));
}
