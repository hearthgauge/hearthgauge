// Where a build comes from: author, link, date, written-for update (Release 0, contracts/match-key.md).
// /v1/report carries the build's name, race and class levels but no author, so the browser finds the author itself in
// the static KB index (web/kb/index.json). Nothing is sent anywhere for this; the pasted build is never stored.
// Attribution of an author is a claim: any doubt gives no match, and the page then shows no author line.
import { h } from './vdom.js';
import { t } from './i18n.js';
import { getKbIndex, getKbMeta } from './api.js';

// 1. Normalisation (same as contracts/match_key.mjs: NFKC, curly quotes, lower case, folded whitespace).
export function norm(text) {
  const s = (text == null ? '' : String(text)).normalize('NFKC').replace(/[‘’]/g, "'");
  return s.toLowerCase().replace(/[\s ]+/g, ' ').trim();
}

// 2. The key: `race|name:levels+name:levels`, class names sorted by code point, equal names summed.
export function classesPart(classes) {
  const totals = new Map();
  for (const c of Array.isArray(classes) ? classes : []) {
    const name = norm(c && c.name);
    const lv = Number.parseInt(c && c.levels, 10);
    if (name && Number.isFinite(lv) && lv > 0) totals.set(name, (totals.get(name) || 0) + lv);
  }
  return [...totals.keys()].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)).map((n) => `${n}:${totals.get(n)}`).join('+');
}
export function matchKey(race, classes) { return `${norm(race)}|${classesPart(classes)}`; }
const splitKey = (key) => { const i = String(key).indexOf('|'); return i < 0 ? [String(key), ''] : [key.slice(0, i), key.slice(i + 1)]; };
export const racePart = (key) => splitKey(key)[0];

// 3. The single KB row for a report's build, or null (no match, ambiguous, or no name).
export function matchBuild(reportBuild, rows) {
  const list = Array.isArray(rows) ? rows : [];
  const key = matchKey(reportBuild && reportBuild.race, reportBuild && reportBuild.classes);
  const [raceN, clsN] = splitKey(key);
  const nameN = norm(reportBuild && reportBuild.name);
  if (!nameN || !clsN) return null;
  const exact = list.filter((r) => r.match_key === key && norm(r.name) === nameN);
  if (exact.length === 1) return exact[0];
  if (exact.length) return null;                       // two builds with the same name, race and levels: never pick one
  const relaxed = list.filter((r) => {                 // the source may add an iconic suffix to the race ("dhampir dark bargainer")
    const [rr, rc] = splitKey(r.match_key || '|');
    return rc === clsN && raceN && rr.startsWith(raceN + ' ') && norm(r.name) === nameN;
  });
  return relaxed.length === 1 ? relaxed[0] : null;
}

// The KB files, read once per page. Never throws: a page without the index shows the 'not found' line.
let cache = null;
export function resetKbCache() { cache = null; }
export function loadKb(opts) {
  if (!cache) {
    cache = Promise.all([getKbIndex(opts), getKbMeta(opts)])
      .then(([index, meta]) => ({ index, meta }))
      .catch(() => { cache = null; return null; });
  }
  return cache;
}

// What the verdict needs about a pasted build: {status: 'found', row, meta} | {status: 'notfound', meta | null}.
export function provenanceOf(reportBuild, kb) {
  const meta = (kb && kb.meta) || null;
  const row = kb && kb.index && Array.isArray(kb.index.builds) ? matchBuild(reportBuild, kb.index.builds) : null;
  return row ? { status: 'found', row, meta } : { status: 'notfound', meta };
}

export const safeHttps = (u) => (typeof u === 'string' && /^https:\/\/[^\s]+$/.test(u) ? u : null);
// Author and link of a KB row. The author is third-party text: it goes in as a text node only.
export function authorNodes(row) {
  const kids = [h('span', { class: 'who', 'data-plain': true }, t('provenance.by', { author: row.author }))];
  const url = safeHttps(row.source_url);
  if (url) kids.push(' ', h('a', { class: 'source-link', href: url, rel: 'noopener noreferrer nofollow', target: '_blank' }, t('provenance.source')));
  return kids;
}
