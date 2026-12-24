// Message catalogue for engine keys (label_key, reason_key, note_key).
// Isolated on purpose: the only place that knows where the catalogue comes from.
// Today: a hand-made static file. After API-14: the catalogue published by the
// engine (change CATALOGUE_URL, or pass another loader to loadCatalogue).
import { t } from './i18n.js';

const CATALOGUE_URL = new URL('./i18n/catalogue.en.json', import.meta.url);
let messages = {};

export async function loadCatalogue(loader = defaultLoader) {
  const data = await loader();
  messages = (data && data.messages) || {};
  return messages;
}

async function defaultLoader() {
  const res = await fetch(CATALOGUE_URL);
  if (!res.ok) throw new Error('catalogue_unavailable');
  return res.json();
}

export function setCatalogue(m) { messages = m; }
export function hasKey(key) { return Object.prototype.hasOwnProperty.call(messages, key); }

// Text of a catalogue key with {param} substitution, or null when the key is unknown.
// A parameter that is an internal name is shown by its plain label when the catalogue has one: an input name
// (destiny_points, racial_ap...) by the web-only key input.<name>, an engine id (melee-thf) by engine.<id>.
const shown = (v) => (hasKey('input.' + v) ? messages['input.' + v] : hasKey('engine.' + v) ? messages['engine.' + v] : String(v));
export function lookup(key, params = {}) {
  if (!key || !hasKey(key)) return null;
  return messages[key].replace(/\{(\w+)\}/g, (m, k) => (k in params ? shown(params[k]) : m));
}

// Resolve a message object {key, raw, params} (see adapter.js toMsg). Unknown or absent key:
// generic "Model note" with the raw engine text kept for a collapsed <details>, never inline.
export function resolveMsg(msg) {
  const text = msg ? lookup(msg.key, msg.params || {}) : null;
  if (text !== null) return { text, known: true };
  return { text: t('error.fallback'), known: false, raw: msg && msg.raw != null ? String(msg.raw) : '', key: (msg && msg.key) || null };
}

// Resolve an engine field. `obj` carries `<field>_key` (schema 1.3). Until the
// engine emits keys, the key is absent and the text falls back to a generic
// "Model note" with the raw engine text kept collapsed (never shown inline).
export function resolve(obj, field) {
  const key = obj && obj[field + '_key'];
  if (key && hasKey(key)) return { text: messages[key], known: true };
  return { text: t('error.fallback'), known: false, raw: obj && obj[field] != null ? String(obj[field]) : '', key: key || null };
}
