// UI dictionary. All UI text lives in i18n/en.json; code calls t() with a dotted key.
let dict = {};

// The dictionary is three files merged into one: en.json (the app), en.build.json (the build page and importer) and
// en.kb.json (Browse). A key lives in exactly one of them; the same key in two files is an error. The last two may be
// missing or empty, so a page works while a lot has not written its file yet.
export const DICTIONARY_FILES = ['en.json', 'en.build.json', 'en.kb.json'];

// parts: array of plain objects, in file order. Returns one object. Throws Error('dictionary_duplicate_key: <key>').
export function mergeDictionaries(parts) {
  const out = {};
  for (const part of parts) {
    for (const [k, v] of Object.entries(part || {})) {
      if (Object.prototype.hasOwnProperty.call(out, k)) throw new Error('dictionary_duplicate_key: ' + k);
      out[k] = v;
    }
  }
  return out;
}

async function readOptional(url, fetchImpl) {
  let res;
  try { res = await fetchImpl(url); } catch (e) { return {}; }
  if (!res.ok) return {};
  const text = await res.text();
  return text.trim() === '' ? {} : JSON.parse(text);
}

export async function loadDictionary(url = new URL('./i18n/en.json', import.meta.url), fetchImpl = globalThis.fetch) {
  const res = await fetchImpl(url);
  if (!res.ok) throw new Error('dictionary_unavailable');
  const main = await res.json();
  const rest = await Promise.all(DICTIONARY_FILES.slice(1).map((name) => readOptional(new URL(name, url), fetchImpl)));
  dict = mergeDictionaries([main, ...rest]);
  return dict;
}

// Text of one page only (Improve): added after the shared files, same rule on duplicate keys.
export function extendDictionary(part) { dict = mergeDictionaries([dict, part]); return dict; }

export function setDictionary(d) { dict = d; }

export function t(key, params = {}) {
  const s = Object.prototype.hasOwnProperty.call(dict, key) ? dict[key] : key;
  return s.replace(/\{(\w+)\}/g, (m, k) => (k in params ? String(params[k]) : m));
}

// Fills static markup: data-i18n -> textContent, data-i18n-aria -> aria-label.
export function applyStatic(root = document) {
  // The shells already carry the dictionary text (scripts/build_pages.py): only a different text is written, so
  // loading the page triggers no relayout. A key of a page's own file (Improve) is not in the shared ones: its text stays.
  for (const el of root.querySelectorAll('[data-i18n]')) { const v = t(el.dataset.i18n); if (v !== el.dataset.i18n && el.textContent !== v) el.textContent = v; }
  for (const el of root.querySelectorAll('[data-i18n-aria]')) el.setAttribute('aria-label', t(el.dataset.i18nAria));
}
