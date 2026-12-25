// Links that carry a character, and the new build ("/bench?new"). The whole working version (with the character a new build started from)
// is deflated and put in the address after "#": a fragment is not sent to any server, so a character's name stays out of request logs and
// no server limit applies. Older links (?v=) still open (address.js). Loaded when first needed.
// A short link ("/bench?l=<id>") holds the same packed string, kept by the gateway.
import { t } from '../i18n.js';
import { getLink } from '../api.js';
import { bareAddress, fullConditions, sourceFromSearch, stable } from './address.js';
import { addressOf, changesOf, cleanConditions, cleanPick, isCharacter, workFrom } from './encode.js';
export { isCharacter };

export const LINK_MAX = 8000;                    // characters of the address: longer ones get cut by chats and forums
const INFLATED_MAX = 300_000;                    // a crafted link must not fill the memory
const EMPTY_GEAR = { slots: {}, weapon_filigrees: [], artifact_filigrees: [] };

async function through(bytes, stream, max) {
  const reader = new Blob([bytes]).stream().pipeThrough(stream).getReader();
  const parts = [];
  let size = 0;
  for (let x = await reader.read(); !x.done; x = await reader.read()) {
    size += x.value.length;
    if (size > max) { reader.cancel(); throw new Error('too large'); }
    parts.push(x.value);
  }
  return new Uint8Array(await new Blob(parts).arrayBuffer());
}
export async function pack(value) {
  const out = await through(new TextEncoder().encode(JSON.stringify(value)), new CompressionStream('deflate-raw'), Infinity);
  let s = '';
  for (let i = 0; i < out.length; i += 0x8000) s += String.fromCharCode(...out.subarray(i, i + 0x8000));
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
export async function unpack(text) {
  try {
    const bytes = Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
    const value = JSON.parse(new TextDecoder().decode(await through(bytes, new DecompressionStream('deflate-raw'), INFLATED_MAX)));
    return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
  } catch (e) { return null; }
}

const obj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);
export const SHORT_MAX = 24576;                  // characters a short link holds (docs/api.md)

/** The shape of what a short link holds, or null: never more than the gateway accepts. */
export async function readShort(w) {
  if (typeof w !== 'string' || w.length > SHORT_MAX || !/^[A-Za-z0-9_-]+$/.test(w)) return null;
  const data = await unpack(w);
  const known = data && Object.keys(data).every((k) => ['d', 'ch', 'b', 's'].includes(k));
  return known && obj(data.d) && isCharacter(data.b) && (data.ch === undefined || isCharacter(data.ch)) && (data.s === undefined || data.s === null || typeof data.s === 'string') ? data : null;
}

/** {url, long}: the address of the working version. long: it did not fit, the address names the build only. other: the source of the second build. */
export async function linkOf(source, work, base, other) {
  if (!source || source.kind === 'file' || (source.kind !== 'new' && !work.character)) {
    const url = addressOf(source, work, base, other);
    return url.length > LINK_MAX ? { url: bareAddress(source), long: true } : { url, long: false };
  }
  // a new build has no file: its link holds the whole gear, written over an empty one
  const own = source.kind === 'new';
  const gear = own ? work.gear || source.gear || null : work.gear;
  const data = { d: changesOf({ ...work, gear }, own ? EMPTY_GEAR : base || EMPTY_GEAR, other) };
  if (own && source.gear && !data.d.g && !data.d.w && !data.d.a) data.d.w = [];          // everything taken off, not "as opened"
  if (work.character) data.ch = work.character;
  if (own) Object.assign(data, { b: source.character, s: source.engine });
  const bare = bareAddress(source);
  const url = bare + '#w=' + await pack(data);
  return url.length > LINK_MAX ? { url: bare, long: true } : { url, long: false };
}

// what a reader of the desk sees as figures: the DPS and every key figure, as whole numbers
const priced = (doc) => new Map([['', doc.damage.total.value], ...(doc.figures || []).map((f) => [f.key, f.value])].map(([k, v]) => [k, typeof v === 'number' ? Math.round(v) : v]));
export function samePrice(a, b) {
  const other = priced(b);
  return [...priced(a)].every(([k, v]) => other.get(k) === v);
}

/**
 * The conditions under which the carried copy prices as the build on screen does, or null when none does: a character
 * does not say which stances are on, so those of the source are switched on in the copy, among the ones it offers.
 * doc: the state document of the source; ask(conditions) -> the state document of the copy.
 */
export async function carriedConditions(doc, conditions, ask) {
  const own = conditions.toggles || {};
  const bare = { ...conditions, toggles: {} };
  const first = await ask(bare);
  const source = new Map(((doc.conditions && doc.conditions.toggles) || []).map((x) => [x.name, !!x.on]));
  const offered = ((first.conditions && first.conditions.toggles) || []).filter((x) => source.has(x.name));
  const pick = (keep) => Object.fromEntries(offered.filter(keep).map((x) => [x.name, source.get(x.name)]));
  // the fewest switches first: what the player set and what comes out different, then every stance of the source
  const tries = [pick((x) => x.name in own || source.get(x.name) !== !!x.on), pick(() => true)];
  if (!Object.keys(own).length && samePrice(doc, first)) return bare;
  let last = stable({});
  for (const toggles of tries) {
    const next = stable(toggles);
    if (next === last) continue;
    last = next;
    const c = { ...conditions, toggles };
    if (samePrice(doc, await ask(c))) return c;
  }
  return !Object.keys(own).length ? null : samePrice(doc, first) ? bare : null;
}

/**
 * The working build as a new one, for a link of an opened file and for a short link: the character under the name given,
 * the whole gear, the conditions and the fighting style. Never the file, nor its name. {w: the packed string, path}.
 */
export async function carry({ character, gear, conditions, engine }, name, nid = newId()) {
  const d = changesOf({ gear, character: null, conditions, engine: null }, EMPTY_GEAR);
  const w = await pack({ d, b: { ...character, name: String(name || '').trim().slice(0, 60) || t('desk.ch.newname') }, s: engine || null });
  return { w, path: '/bench?new=' + nid + '#w=' + w };
}

let turn = 0;
/** Writes the address once it is packed, unless the working version has moved meanwhile. */
export async function writeAddress(x, base, k, current) {
  const mine = ++turn;
  const { url } = await linkOf(x.source, x.work, base, x.other);
  if (mine === turn && current()) history.replaceState({ k }, '', url);
}

// base gear of the build as opened -> the working version a link describes, or null
const linked = (data) => (base) => {
  const work = workFrom(data.d || {}, base);
  if (!work || (data.ch !== undefined && !isCharacter(data.ch))) return null;
  return { ...work, character: data.ch || null };
};
// what openAddress and a short link hand to start(): the pick is read before the build is opened
const from = (data, held) => ({ link: data && linked(data), pick: data && obj(data.d) ? cleanPick(data.d.p) : null,
  resume: held && { versions: held.versions, pin: held.pin } });

// ---------------------------------------------------------------- the new build

const START = { race: 'Human', class: 'Fighter', 'style': 'melee-thf', level: 36, account: 'veteran' };

/** What the address asks a new character to be: ?race=&class=&style=&level=&account=, each with a default. */
export function draftSpec(search) {
  const q = new URLSearchParams(search || '');
  const text = (key) => (q.get(key) || '').slice(0, 64) || START[key];
  const level = Math.floor(Number(q.get('level')));
  const n = level >= 1 && level <= 40 ? level : START.level;
  return { race: text('race'), classes: Array(Math.min(n, 20)).fill(text('class')), level: n, style: /^[a-z-]{2,30}$/.test(text('style')) ? text('style') : START['style'],
    account: q.get('account') === 'new' ? 'new' : 'veteran' };
}

const ABILITIES = ['Strength', 'Dexterity', 'Constitution', 'Intelligence', 'Wisdom', 'Charisma'];
// a character with nothing chosen: the request that asks the server for the legal starting one needs a whole character
export const blankCharacter = (s) => ({ name: t('desk.ch.newname'), race: s.race, alignment: 'True Neutral', level: s.level, classes: s.classes, points: 28,
  scores: Object.fromEntries(ABILITIES.map((a) => [a, 8])), raises: {}, tomes: {}, past_lives: { class: {}, race: {}, epic: {}, iconic: {} },
  skills: {}, feats: [], unlocks: [], enhancements: [], destinies: [], reaper: [] });

/** The source of a new build: its starting character, as the server drafts it. */
export async function draftSource(client, spec, nid = newId()) {
  const answer = await client.send({ view: 'character', build: { kind: 'new', id: '' }, gear: null, conditions: fullConditions({}), engine: spec['style'],
    character: blankCharacter(spec), ask: { draft: spec } }, null, {});
  const value = answer.value;
  if (!value.name) value.name = t('desk.ch.newname');
  return { kind: 'new', id: '', nid, character: value, engine: spec['style'] };
}
export const newId = () => 'n' + Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('');

/**
 * Opens what an address with "new", "l=" or "#w=" names. page: {shelf, client, service, start(source, opts), wait(text), fail(error), warn(text)}.
 */
export async function openAddress(page) {
  const { shelf, start } = page;
  const q = new URLSearchParams(location.search);
  if (q.has('l')) return openShort(page, q.get('l'));
  const named = sourceFromSearch(location.search);
  const packed = location.hash.startsWith('#w=') ? location.hash.slice(3) : '';
  const data = packed ? await unpack(packed) : null;
  const bad = () => page.warn(t('desk.err.link'));
  if (named) {
    if (packed && !data) bad();
    return start(named, from(data, shelf.recall(named.kind + ':' + named.id)));
  }
  const asked = q.get('new') || '';
  const nid = /^n[0-9a-f]{16}$/.test(asked) ? asked : '';
  const held = nid ? shelf.recall('new:' + nid) : null;
  if (data && isCharacter(data.b)) return openPacked(page, data, nid, held);
  if (packed) bad();
  if (held) return start(held.source, { resume: held });
  page.wait(t('desk.ch.drafting'));
  try {
    const source = await draftSource(page.client, draftSpec(location.search));
    history.replaceState(null, '', '/bench?new=' + source.nid);
    page.wait('');
    return await start(source, { tab: 'character' });         // a new character is made there
  } catch (e) { page.fail(e); }
  return undefined;
}

// a new build carried whole by an address
// The gear and conditions it holds are the build as opened: the reader of a shared link has changed nothing yet.
function openPacked(page, data, nid, held) {
  const source = { kind: 'new', id: '', nid: nid || newId(), character: data.b, engine: typeof data.s === 'string' ? data.s : undefined };
  const kept = held && held.source && stable(held.source.character) === stable(data.b) ? held.source : null;
  const work = kept ? null : workFrom(data.d || {}, EMPTY_GEAR);
  const gear = kept ? kept.gear : work && work.gear;
  const opened = kept ? kept.opened : cleanConditions(data.d && data.d.c);
  if (gear) source.gear = gear;
  if (opened && Object.keys(opened).length) source.opened = opened;
  const to = from(data, held);
  // the gear of the link stands alone: it is not laid over the gear as opened
  return page.start(source, { ...to, link: to.link && (() => to.link(EMPTY_GEAR)) });
}

async function openShort(page, id) {
  const refused = () => page.fail({ code: 'bad_request', message: t('desk.err.short') });
  if (!/^[a-z2-7]{10}$/.test(id)) return refused();
  page.wait(t('desk.opening'));
  let answer;
  try {
    answer = await getLink(id, { apiBase: page.apiBase });
  } catch (e) {
    page.wait('');
    // the service says why: unknown, expired
    return page.fail(e.message ? { code: 'bad_request', message: e.message, fix: e.fix } : e);
  }
  const data = await readShort(answer && answer.w);
  page.wait('');
  if (!data) return refused();
  const nid = newId();
  history.replaceState(null, '', '/bench?new=' + nid);
  return openPacked(page, data, nid, null);
}

/** The address of a link, for the share dialog: '' for a file, else the whole address; long when it does not fit. */
export async function shareLink(store, origin) {
  if (store.source.kind === 'file') return { url: '', long: false };
  const { url, long } = await linkOf(store.source, store.work, store.baseGear, store.other && store.other.source);
  return { url: long ? '' : origin + url, long };
}
