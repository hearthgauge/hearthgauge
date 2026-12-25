// The build as text for others: Markdown (Discord), BBCode (forums) or plain, the summary of "Share or save" or the full
// build. Text is made of blocks, so that one list is written three ways; what a player typed is escaped where it is
// written. Loaded with "Share or save". Every figure and name comes from the state and character documents.
import { t } from '../../i18n.js';
import { SLOT_ORDER, slotLabel } from '../ui.js';
import * as fmt from '../format.js';

export const FORMATS = ['md', 'bb', 'plain'];
export const DISCORD_MAX = 2000;

// One line: no break, no control or direction character can leave it.
export const oneLine = (s) => String(s ?? '').replace(/[\s\u2028\u2029]+/g, ' ').replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g, '').trim();

export function esc(format, s) {
  const x = oneLine(s);
  // BBCode has no escape character: a bracket could open a tag, so it becomes a round one
  if (format === 'bb') return x.replace(/\[/g, '(').replace(/\]/g, ')');
  if (format !== 'md') return x;
  // "@" followed by a zero-width space mentions nobody
  return x.replace(/[\\*_~`|]/g, '\\$&').replace(/\]\(/g, ']\\(').replace(/^([#>])/, '\\$1').replace(/@/g, '@\u200b');
}

// blocks: {k: 'title', name, rest} | {k: 'head' | 'line' | 'item', text} | {k: 'url', text} | {k: 'gap'}
export function render(blocks, format = 'md') {
  const out = [];
  let list = false;
  const close = () => { if (list) out.push('[/list]'); list = false; };
  for (const b of blocks) {
    if (b.k !== 'item') close();
    if (b.k === 'gap') out.push('');
    else if (b.k === 'url') out.push(oneLine(b.text));
    else if (b.k === 'title') {
      const name = esc(format, b.name), rest = b.rest ? ' - ' + esc(format, b.rest) : '';
      out.push((format === 'md' ? `**${name}**` : format === 'bb' ? `[b]${name}[/b]` : name) + rest);
    } else if (b.k === 'head') out.push(format === 'bb' ? `[b]${esc(format, b.text)}[/b]` : format === 'md' && !b.text.endsWith(':') ? `**${esc(format, b.text)}**` : esc(format, b.text));
    else if (b.k === 'item') {
      if (format !== 'bb') out.push('- ' + esc(format, b.text));
      else { if (!list) out.push('[list]'); list = true; out.push('[*]' + esc(format, b.text)); }
    } else out.push(esc(format, b.text));
  }
  close();
  return out.join('\n');
}

// The text of the summary (share.js writes it as Markdown, with the build's name already stripped) back as blocks.
export function summaryBlocks(text) {
  return String(text).split('\n').map((line) => {
    if (!line) return { k: 'gap' };
    if (/^https?:\/\/\S+$/.test(line)) return { k: 'url', text: line };
    const title = /^\*\*(.*?)\*\*(?: - (.*))?$/.exec(line);
    if (title) return { k: 'title', name: title[1], rest: title[2] || '' };
    if (line.startsWith('- ')) return { k: 'item', text: line.slice(2) };
    return { k: line.endsWith(':') ? 'head' : 'line', text: line };
  });
}

/** Messages of at most `max` characters, cut at line ends; a longer line is cut where it must. */
export function cut(text, max = DISCORD_MAX) {
  const out = [];
  let part = null;
  for (let line of String(text).split('\n')) {
    while (line.length > max) {
      if (part !== null) { out.push(part); part = null; }
      let at = line.lastIndexOf(' ', max);
      if (at < max / 2) at = max;
      if (/[\ud800-\udbff]/.test(line[at - 1])) at--;
      out.push(line.slice(0, at));
      line = line.slice(at).trimStart();
    }
    if (part === null) part = line;
    else if (part.length + 1 + line.length <= max) part += '\n' + line;
    else { out.push(part); part = line; }
  }
  if (part !== null) out.push(part);
  return out.map((p) => p.replace(/^\n+|\n+$/g, '')).filter(Boolean);
}

/** ask() again a few times while the server still holds this visitor's previous request. */
export async function patient(ask, wait = (ms) => new Promise((ok) => setTimeout(ok, ms))) {
  for (let tries = 0; ; tries++) {
    try { return await ask(); } catch (e) {
      if (tries >= 4 || !e || (e.reason !== 'inflight' && e.reason !== 'queue')) throw e;
      await wait(700);
    }
  }
}

// ---------------------------------------------------------------- the full build

const ORDER = (slot) => { const i = SLOT_ORDER.indexOf(slot); return i < 0 ? SLOT_ORDER.length : i; };
const TREES = [['enhancements', 'desk.tx.enhancements'], ['destinies', 'desk.tx.destinies'], ['reaper', 'desk.tx.reaper']];

/** {tree name: {element id: its name}} for the trees a character has ranks in, read from the site's own tree files. */
export async function treeNames(characters, load) {
  const wanted = new Set(characters.filter(Boolean).flatMap((c) => TREES.flatMap(([list]) => (c[list] || []).map((e) => e.tree))));
  if (!wanted.size) return {};
  const index = new Map((await load('ref-trees-index.json')).rows.map((r) => [r.n, r.file]));
  const out = {};
  await Promise.all([...wanted].filter((tree) => index.has(tree)).map(async (tree) => {
    const file = await load(index.get(tree));
    out[tree] = Object.fromEntries(file.rows.map((r) => [r.id, r.n.startsWith(tree + ': ') ? r.n.slice(tree.length + 2) : r.n]));
  }));
  return out;
}
export const elementName = (names, e) => ((names[e.tree] || {})[e.id] || e.id) + (e.pick ? ` (${e.pick})` : '');

export const augmentNames = (slot) => (slot.augments || []).filter(Boolean).map((a) => a.name);
export const filigreeName = (f) => (f.rare ? t('desk.tx.rare', { name: f.name }) : f.name);
export const activeSets = (doc) => (doc.gear.sets || []).map((s) => ({ name: s.name, pieces: s.pieces, tiers: s.tiers.filter((x) => x.active).map((x) => x.text).filter(Boolean) })).filter((s) => s.tiers.length);
export const classSplit = (character) => {
  const n = new Map();
  for (const c of character.classes || []) if (c) n.set(c, (n.get(c) || 0) + 1);
  return [...n].map(([name, levels]) => name + ' ' + levels).join(' / ');
};
const counts = (o) => Object.entries(o || {}).filter(([, n]) => n).map(([name, n]) => `${name} ${n}`).join(', ');

function characterBlocks(c, view) {
  const out = [{ k: 'line', text: [c.alignment, t('desk.tx.points', { n: c.points })].filter(Boolean).join(', ') }];
  const head = (key) => out.push({ k: 'gap' }, { k: 'head', text: t(key) });
  const scores = (view && view.scores) || [];
  if (scores.length) {
    head('desk.tx.scores');
    for (const s of scores) if (s.total !== null) out.push({ k: 'item', text: t('desk.tx.score', { ability: s.ability, total: s.total, base: s.base, race: s.race, raises: s.raises, tome: s.tome }) });
  }
  const lives = Object.entries(c.past_lives || {}).map(([group, names]) => [t('desk.tx.lives.' + group), counts(names)]).filter(([, x]) => x);
  if (lives.length) { head('desk.tx.lives'); for (const [group, names] of lives) out.push({ k: 'item', text: `${group}: ${names}` }); }
  const skills = Object.entries(c.skills || {}).map(([name, ranks]) => [name, (ranks || []).reduce((a, b) => a + (b || 0), 0)]).filter(([, n]) => n);
  if (skills.length) { head('desk.tx.skills'); out.push({ k: 'line', text: skills.map(([name, n]) => `${name} ${fmt.short(n, 1)}`).join(', ') }); }

  head('desk.tx.levels');
  const top = Math.max(c.level, ...(c.feats || []).map((f) => f.level));
  for (let level = 1; level <= top; level++) {
    const kind = (c.classes || [])[level - 1] || t(level > 30 ? 'desk.tx.legendary' : level > 20 ? 'desk.tx.epic' : 'desk.tx.noclass');
    const parts = [`${level}. ${kind}`];
    const feats = (c.feats || []).filter((f) => f.level === level).map((f) => f.name);
    if (feats.length) parts.push(feats.join(', '));
    const raise = (c.raises || {})[level];
    if (raise) parts.push('+1 ' + raise);
    out.push({ k: 'line', text: parts.join(' · ') });
  }
  if ((c.unlocks || []).length) { head('desk.tx.unlocks'); out.push({ k: 'line', text: c.unlocks.join(', ') }); }
  return out;
}

function treeBlocks(c, view, names) {
  const out = [];
  for (const [list, title] of TREES) {
    const entries = (c[list] || []).filter((e) => e.ranks > 0);
    if (!entries.length) continue;
    out.push({ k: 'gap' }, { k: 'head', text: t(title) });
    for (const tree of new Set(entries.map((e) => e.tree))) {
      const info = (((view && view.trees) || {})[list] || []).find((x) => x.tree === tree);
      out.push({ k: 'line', text: info && info.spent ? t('desk.tx.spent', { tree, n: info.spent }) : tree });
      for (const e of entries.filter((x) => x.tree === tree)) out.push({ k: 'item', text: t('desk.tx.ranks', { name: elementName(names, e), n: e.ranks }) });
    }
  }
  return out;
}

export function gearBlocks(doc) {
  const out = [];
  const gear = doc.gear.value;
  const head = (key) => out.push({ k: 'gap' }, { k: 'head', text: t(key) });
  head('desk.tx.gear');
  for (const slot of Object.keys(gear.slots).sort((a, b) => ORDER(a) - ORDER(b))) {
    const s = gear.slots[slot], augments = augmentNames(s);
    out.push({ k: 'item', text: `${slotLabel(slot)}: ${s.item}${augments.length ? ` (${augments.join(', ')})` : ''}` });
  }
  const sets = activeSets(doc);
  if (sets.length) {
    head('desk.tx.sets');
    for (const s of sets) out.push({ k: 'item', text: `${t('desk.tx.pieces', { name: s.name, n: s.pieces })}: ${s.tiers.join('; ')}` });
  }
  const fil = [['desk.tx.fil.weapon', gear.weapon_filigrees], ['desk.tx.fil.artifact', gear.artifact_filigrees]].filter(([, l]) => (l || []).length);
  if (fil.length) {
    head('desk.tx.filigrees');
    for (const [key, list] of fil) out.push({ k: 'item', text: `${t(key)}: ${list.map(filigreeName).join(', ')}` });
  }
  return out;
}

/**
 * The full build. doc: the state document; view: the answer of view "character" for the same character (null: the
 * character could not be read, the gear is still given); names: treeNames(); assumed: the sentence of the conditions.
 */
export function fullBlocks({ doc, view, names = {}, assumed = '', link = '' }) {
  const b = doc.build, c = view && view.value;
  const out = [{ k: 'title', name: b.name || t('desk.unnamed'), rest: [b.race, c ? classSplit(c) : b.classes.map((x) => `${x.name} ${x.levels}`).join(' / '), t('verdict.level', { level: b.level })].filter(Boolean).join(', ') }];
  if (c) out.push(...characterBlocks(c, view), ...treeBlocks(c, view, names));
  out.push(...gearBlocks(doc));
  out.push({ k: 'gap' }, { k: 'head', text: t('desk.tx.figures') });
  for (const f of doc.figures || []) {
    const value = f.key === 'dps' ? `${fmt.dps(doc.damage.total.value)} (${[fmt.range(doc.damage.total.lo, doc.damage.total.hi), fmt.evidence(doc.damage.total.evidence)].filter(Boolean).join(', ')})`
      : fmt.value(f.value, f.unit === '%' ? '%' : '', f.digits || 0) + (f.evidence ? ` (${fmt.evidence(f.evidence)})` : '');
    out.push({ k: 'item', text: `${f.label}: ${value}` });
  }
  out.push({ k: 'gap' });
  if (assumed) out.push({ k: 'line', text: assumed });
  out.push({ k: 'line', text: t('desk.share.log') });
  if (link) out.push({ k: 'url', text: link });
  return out;
}
