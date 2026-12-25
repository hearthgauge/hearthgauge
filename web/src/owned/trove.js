// Adapted from yourddo (MIT), see THIRD-PARTY-NOTICES.md. The CSV column handling also follows ddo-gear-planner (MIT).
// Pure parsers of what Dungeon Helper's Trove plugin writes (no DOM, no storage): the JSON files of Trove v5
// (account.json, *-inventory.json, *-bank.json) and the older CSV export. A file object is {name, text(), path?} or a
// browser File. A batch is read whole or refused whole.
//
// parseTrove(files) -> {format: 'v5'|'csv', server, read, ignored, entries}
// entry: {name, character ('' for the shared banks), place, detail, quantity, bound, ml (0 unknown), inside}
// place: equipped | inventory | bank | reincarnation | shared | crafting | other
// bound: character | account | none | '' (not said)
// inside: for an augment slotted in an item, the name of that item.

export class TroveError extends Error {
  constructor(code, params = {}) {
    super(code);
    this.name = 'TroveError';
    this.code = code;
    this.params = params;
  }
}

export const MAX_BYTES = 40 * 1024 * 1024;
const SERVERS = new Set(['argonnessen', 'cannith', 'ghallanda', 'khyber', 'orien', 'sarlona', 'thelanis', 'wayfinder', 'shadowdale', 'thrane', 'cormyr', 'moonsea']);
const SNAPSHOT = /^(?:account|.*-(?:bank|inventory))\.json$/i;

const text = (v) => (typeof v === 'string' ? v.trim() : '');
const who = (v) => { const s = text(v); return /^[-—–]$/.test(s) ? '' : s; };
const isObject = (v) => typeof v === 'object' && v !== null && !Array.isArray(v);
const level = (v) => { const n = Number(v); return Number.isSafeInteger(n) && n > 0 ? n : 0; };

export function boundOf(v) {
  const s = text(v).toLowerCase().replace(/[^a-z]/g, '');
  if (s === 'btc' || s === 'boundtocharacter') return 'character';
  if (s === 'bta' || s === 'boundtoaccount') return 'account';
  if (s === 'none' || s === 'unbound') return 'none';
  return '';
}

export function placeOf(v) {
  const s = text(v).toLowerCase().replace(/[^a-z]/g, '');
  if (s.includes('equip')) return 'equipped';
  if (s.includes('craft')) return 'crafting';
  if (s.includes('shared')) return 'shared';
  if (s.includes('reincarnat')) return 'reincarnation';
  if (s.includes('bank')) return 'bank';
  if (s.includes('inventory') || s.includes('backpack')) return 'inventory';
  return 'other';
}
const isShared = (place) => place === 'shared' || place === 'crafting';

// The server a file was picked from, when its path says so: the folder after "Trove", or a folder named as a server.
export function serverOf(file) {
  const folders = String(file.path || file.webkitRelativePath || '').split('/').slice(0, -1).filter(Boolean);
  const root = folders.findIndex((f) => f.toLowerCase() === 'trove');
  if (root >= 0 && folders[root + 1]) return folders[root + 1].toLowerCase();
  return (folders.find((f) => SERVERS.has(f.toLowerCase())) || '').toLowerCase();
}

// ---------------------------------------------------------------- CSV

// RFC 4180 rows; null when a quoted field never closes.
export function csvRows(source) {
  const rows = [];
  let row = [], field = '', quoted = false;
  for (let i = 0; i < source.length; i++) {
    const c = source[i];
    if (quoted) {
      if (c !== '"') field += c;
      else if (source[i + 1] === '"') { field += '"'; i++; }
      else quoted = false;
    } else if (c === '"' && field === '') quoted = true;
    else if (c === ',') { row.push(field); field = ''; }
    else if (c === '\n' || c === '\r') {
      if (c === '\r' && source[i + 1] === '\n') i++;
      row.push(field); rows.push(row); row = []; field = '';
    } else field += c;
  }
  if (quoted) return null;
  if (field !== '' || row.length) { row.push(field); rows.push(row); }
  return rows.filter((r) => r.some((f) => f.trim() !== ''));
}

export function parseCsv(source, file = 'CSV') {
  const rows = csvRows(source.replace(/^\uFEFF/, ''));
  if (!rows) throw new TroveError('csv_broken', { file });
  const head = (rows[0] || []).map((f) => f.trim().toLowerCase());
  const col = (name) => head.indexOf(name);
  const at = { name: col('name'), character: col('character'), place: col('location'), tab: col('tab'), quantity: col('quantity'), bound: col('binding'), ml: col('minimumlevel') >= 0 ? col('minimumlevel') : col('minlevel') };
  if (at.name < 0 || at.character < 0 || at.place < 0) throw new TroveError('csv_columns', { file });
  const needed = Math.max(at.name, at.character, at.place) + 1;
  const entries = [];
  for (let i = 1; i < rows.length; i++) {
    const r = rows[i];
    const get = (k) => (at[k] >= 0 ? (r[at[k]] || '').trim() : '');
    const name = get('name');
    const quantity = get('quantity') === '' ? 1 : Number(get('quantity'));
    if (r.length < needed || !name || !Number.isSafeInteger(quantity) || quantity < 0) throw new TroveError('csv_row', { file, row: i + 1 });
    if (!quantity) continue;
    const place = placeOf(get('place'));
    const detail = [place === 'other' ? get('place') : '', get('tab') ? 'Tab ' + get('tab') : ''].filter(Boolean).join(' · ');
    entries.push({ name, character: isShared(place) ? '' : who(get('character')), place, detail, quantity, bound: boundOf(get('bound')), ml: level(get('ml')), inside: '' });
  }
  return entries;
}

// ---------------------------------------------------------------- Trove v5

function need(ok) { if (!ok) throw new Error('shape'); }

function collect(rows, out, character, place, detailOf) {
  need(Array.isArray(rows));
  for (const item of rows) {
    need(isObject(item));
    const name = text(item.Name);
    const q = item.Quantity;
    need(name && (q === undefined || (Number.isSafeInteger(q) && q >= 0)));
    // equipped and other single items can omit the quantity
    if (q === 0) continue;
    const where = place === 'inventory' && item.Container === 'Equipped' ? 'equipped' : place;
    const owner = isShared(where) ? '' : who(character || item.CharacterName);
    const detail = [...detailOf(item)];
    if (where === 'inventory' && typeof item.Tab === 'number') detail.push('Tab ' + item.Tab);
    if (where === 'equipped') detail.push([item.EquipsTo].flat().length === 1 ? text([item.EquipsTo].flat()[0]) : '');
    const entry = { name, character: owner, place: where, detail: detail.filter(Boolean).join(' · '), quantity: q ?? 1, bound: boundOf(item.Binding), ml: level(item.MinimumLevel ?? item.MinLevel), inside: '' };
    out.push(entry);
    for (const slot of Array.isArray(item.AugmentSlots) ? item.AugmentSlots : []) {
      const augment = text(slot?.Effect?.Name);
      if (augment) out.push({ ...entry, name: augment, ml: 0, bound: '', inside: name });
    }
  }
}

// A bank: newer files list the items once at bank level, older ones page by page under each tab.
function collectBank(bank, out, character, place) {
  need(isObject(bank) && isObject(bank.Tabs));
  if (Object.hasOwn(bank, 'Items')) {
    need(typeof bank.Items === 'object' && bank.Items !== null);
    collect(Object.values(bank.Items), out, character, place, (item) => {
      const tab = text(item.TabName) || text(bank.Tabs[item.TabIId]?.Name);
      return tab ? [tab] : [];
    });
    return;
  }
  for (const tab of Object.values(bank.Tabs)) {
    need(isObject(tab) && isObject(tab.Pages));
    for (const [n, page] of Object.entries(tab.Pages)) collect(page?.Items, out, character, place, () => [text(tab.Name), 'Page ' + n].filter(Boolean));
  }
}

export function parseSnapshot(fileName, source) {
  const out = [];
  try {
    const data = JSON.parse(source.replace(/^\uFEFF/, ''));
    need(isObject(data));
    const character = who(data.Name);
    if (/-inventory\.json$/i.test(fileName)) collect(data.Inventory, out, character, 'inventory', () => []);
    else {
      const banks = fileName.toLowerCase() === 'account.json' ? { SharedBank: 'shared', CraftingBank: 'crafting' } : { PersonalBank: 'bank', ReincarnationBank: 'reincarnation' };
      const present = Object.keys(banks).filter((k) => data[k] !== undefined && data[k] !== null);
      need(present.length);
      for (const k of present) collectBank(data[k], out, character, banks[k]);
    }
  } catch (e) {
    throw new TroveError('json_bad', { file: fileName });
  }
  return out;
}

// ---------------------------------------------------------------- a batch

async function textOf(file) {
  if (file.size > MAX_BYTES) throw new TroveError('too_large', { file: file.name });
  try { return await file.text(); } catch (e) { throw new TroveError('unreadable', { file: file.name }); }
}

// Which files of a batch to read: the v5 snapshots, else one CSV. Anything else in a folder is left alone.
export function choose(files) {
  const snapshots = files.filter((f) => SNAPSHOT.test(f.name));
  if (snapshots.length) return { format: 'v5', picked: snapshots };
  let csv = files.filter((f) => /\.csv$/i.test(f.name));
  const inventory = csv.filter((f) => /inventory\.csv$/i.test(f.name));
  if (inventory.length) csv = inventory;
  if (!csv.length) throw new TroveError('nothing');
  return { format: 'csv', picked: csv };
}

export async function parseTrove(files) {
  const all = Array.from(files || []);
  const { format, picked } = choose(all);
  const servers = [...new Set(picked.map(serverOf).filter(Boolean))];
  if (servers.length > 1) throw new TroveError('servers', { servers: servers.join(', ') });
  if (new Set(picked.map((f) => f.name.toLowerCase())).size !== picked.length) throw new TroveError('twice', { file: picked.map((f) => f.name.toLowerCase()).find((n, i, a) => a.indexOf(n) !== i) });
  if (format === 'csv' && picked.length > 1) throw new TroveError('several_csv');
  let entries = [];
  // one file at a time: an account bank alone can be several megabytes
  for (const file of picked) {
    const source = await textOf(file);
    entries = entries.concat(format === 'csv' ? parseCsv(source, file.name) : parseSnapshot(file.name, source));
  }
  if (!entries.length) throw new TroveError('empty');
  return { format, server: servers[0] || '', read: picked.map((f) => f.name), ignored: all.length - picked.length, entries };
}
