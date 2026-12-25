// A kept build: its shape, read back as untrusted (from IndexedDB or an imported file), and the text of the export
// file. Pure (no DOM, no storage).
import { MAX_BYTES } from '../precheck.js';
import { canonGear, leanConditions, stable } from '../desk/address.js';
import { cleanConditions, cleanGear, cleanPick, cleanWork, isCharacter } from '../desk/encode.js';

export const BUILDS_MAX = 200;
export const TOTAL_MAX = 100 * 1024 * 1024;
export const EXPORT_MAX = 160 * 1024 * 1024;        // a full list with its files in base64
export const NAME_MAX = 80, FOLDER_MAX = 40, NOTE_MAX = 500;
const LABELS = ['B', 'C', 'D', 'E'];

const obj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);
export const line = (v, max) => (typeof v === 'string' ? v.replace(/[\u0000-\u001f\u007f\u2028\u2029]+/g, ' ').trim().slice(0, max) : '');
const num = (v) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null);
// a character level: a whole number from 1 to 40, else none
const level = (v) => (Number.isInteger(v) && v >= 1 && v <= 40 ? v : null);
const time = (v, or) => (Number.isFinite(v) && v > 0 && v < 1e14 ? v : or);
export const isId = (v) => typeof v === 'string' && /^b[0-9a-f]{16}$/.test(v);

/** Where a build comes from, without its file's bytes; null when it cannot be opened again. */
export function cleanSource(s) {
  if (!obj(s)) return null;
  if (s.kind === 'library') return /^[0-9a-f]{8}$/.test(s.id) ? { kind: 'library', id: s.id } : null;
  if (s.kind === 'example') return /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(s.id) ? { kind: 'example', id: s.id } : null;
  if (s.kind === 'file') return { kind: 'file', id: '', name: line(s.name, 200) || 'build.DDOBuild' };
  if (s.kind !== 'new' || !isCharacter(s.character) || !/^n[0-9a-f-]{1,40}$/.test(s.nid)) return null;
  const gear = cleanGear(s.gear), opened = cleanConditions(s.opened);
  return { kind: 'new', id: '', nid: s.nid, character: s.character, ...(typeof s.engine === 'string' && s.engine.length <= 60 ? { engine: s.engine } : {}),
    ...(gear ? { gear } : {}), ...(Object.keys(opened).length ? { opened } : {}) };
}

export const cleanVersions = (list) => (Array.isArray(list) ? list.slice(0, 8) : []).filter((v) => obj(v) && LABELS.includes(v.label)).map((v) => {
  const out = { label: v.label, gear: cleanGear(v.gear), character: isCharacter(v.character) ? v.character : null };
  const pick = cleanPick(v.pick);
  if (pick) out.pick = pick;
  return out;
}).filter((v, i, all) => (v.gear || v.character) && all.findIndex((x) => x.label === v.label) === i);

export function cleanFigures(f) {
  const x = obj(f) ? f : {};
  return { dps: num(x.dps), ehp: num(x.ehp), level: level(x.level), race: line(x.race, 60), classes: line(x.classes, 160), style: line(x.style, 80), engine: line(x.engine, 80) };
}

/** The figures of a state document, as the list shows them. */
export function figuresOf(doc) {
  const b = doc.build;
  const ehp = (doc.figures || []).find((f) => f.key === 'ehp_phys');
  return cleanFigures({ dps: doc.damage.total.value, ehp: ehp && ehp.value, level: b.level, race: b.race,
    classes: b.classes.map((c) => c.name + ' ' + c.levels).join(' / '), style: b.engine && b.engine.name, engine: doc.engine_version });
}

/** A record without its bytes, checked part by part; null when it cannot be opened. Unknown keys are left out. */
export function cleanMeta(m, now = Date.now()) {
  if (!obj(m)) return null;
  const source = cleanSource(m.source);
  const work = cleanWork(m.work);
  if (!source || !work) return null;
  const created = time(m.created, now);
  return {
    id: isId(m.id) ? m.id : '', name: line(m.name, NAME_MAX) || 'Unnamed build', folder: line(m.folder, FOLDER_MAX), note: line(m.note, NOTE_MAX),
    source, work, versions: cleanVersions(m.versions), pin: LABELS.includes(m.pin) ? m.pin : 'A', other: cleanSource(m.other),
    figures: cleanFigures(m.figures), auto: m.auto !== false, rev: Number.isInteger(m.rev) && m.rev > 0 ? m.rev : 1,
    bytes: num(m.bytes) || 0, fileBytes: num(m.fileBytes) || 0, otherBytes: num(m.otherBytes) || 0, created, changed: time(m.changed, created),
  };
}

// ---------------------------------------------------------------- what "saved" compares

export const workPart = (w) => stable({ g: canonGear(w.gear), c: w.character || null, k: leanConditions(w.conditions), e: w.engine || null, p: w.pick || null, a: w.aims || null });
/** The same text for the same saved content: work, second build, kept versions, pinned one. */
export const signature = ({ work, versions, pin }) => stable([workPart(work), work.other || null,
  (versions || []).map((v) => ({ l: v.label, g: canonGear(v.gear), c: v.character || null, p: v.pick || null })), pin || 'A']);

// ---------------------------------------------------------------- the export file

const b64 = (bytes) => {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
};
function unb64(text) {
  if (typeof text !== 'string' || !text.length || text.length > Math.ceil(MAX_BYTES / 3) * 4) return null;
  try { return Uint8Array.from(atob(text), (c) => c.charCodeAt(0)); } catch (e) { return null; }
}

const packSource = (s) => (s && s.kind === 'file' ? { kind: 'file', name: s.name, b64: b64(s.bytes) } : s);

/** The parts of the export file (for a Blob): one string per build. records: with their bytes. */
export function exportParts(records, now = Date.now()) {
  const parts = [`{"hearthgauge":"my-builds","v":1,"exported":${JSON.stringify(new Date(now).toISOString())},"builds":[`];
  records.forEach((r, i) => {
    const { bytes, fileBytes, otherBytes, rev, ...rest } = r;
    parts.push((i ? ',\n' : '\n') + JSON.stringify({ ...rest, source: packSource(r.source), other: packSource(r.other) }));
  });
  parts.push('\n]}\n');
  return parts;
}

// a source of the file back into a source with its bytes, or null
function readSource(s) {
  const source = cleanSource(s);
  if (!source || source.kind !== 'file') return source;
  const bytes = unb64(s.b64);
  return bytes && bytes.length <= MAX_BYTES ? { ...source, bytes } : null;
}

/** One entry of an export file: {record} with its bytes, or {refused: reason code, name}. */
export function readEntry(entry, now = Date.now()) {
  const name = line(obj(entry) ? entry.name : '', NAME_MAX);
  const no = (refused) => ({ refused, name });
  if (!obj(entry) || !obj(entry.source)) return no('shape');
  const source = readSource(entry.source);
  if (!source) return no(entry.source.kind === 'file' ? 'file' : 'source');
  const meta = cleanMeta({ ...entry, rev: 1 }, now);
  if (!meta) return no('work');
  const other = entry.other ? readSource(entry.other) : null;
  // a second build whose file cannot be read is left out, with what named it
  if (!other) delete meta.work.other;
  return { record: { ...meta, source, other } };
}

/** {entries} of an export file, or {refused: 'large' | 'json' | 'format'}. */
export function readExport(text) {
  if (typeof text !== 'string' || text.length > EXPORT_MAX) return { refused: 'large' };
  let data;
  try { data = JSON.parse(text); } catch (e) { return { refused: 'json' }; }
  if (!obj(data) || data.hearthgauge !== 'my-builds' || data.v !== 1 || !Array.isArray(data.builds)) return { refused: 'format' };
  return { entries: data.builds };
}
