// "Share or save", opened from the header: every way out of the desk in one dialog, each with what it contains and who can
// read it. Nothing is sent anywhere until a button that says so is pressed.
import { t } from '../i18n.js';
import { h, slotLabel } from './ui.js';
import * as fmt from './format.js';
import { fullConditions, stable } from './address.js';
import { addressOf } from './encode.js';
import { changeLines, changesSaid } from './character/changes.js';
import { LINK_MAX, SHORT_MAX, carriedConditions, carry, shareLink } from './link.js';
import { DISCORD_MAX, FORMATS, cut, fullBlocks, patient, render, summaryBlocks, treeNames } from './text/index.js';
import { load as loadData } from '../data/load.js';
import { forgetLink, keepLink } from '../builds/store.js';
import { loadStyle as linkStyle, loadWords as loadWordsOf } from './place.js';
import { benchBody } from './client.js';
import { conditionsSummary } from './head.js';
import { moved } from './since.js';
import { keyOf } from './session.js';
import { libraryLines, loadStyle, loadWords, reportFor, loadCommon } from './tabs/overview.js';
import { ApiError, deleteLink, getJob, postLink, postShare } from '../api.js';
import { withPass } from '../pass.js';
import { pollDelay, sleep, jobError } from '../transport.js';
import { copyText, deleteUrl, forumText, shareUrl } from '../share.js';
import { policyLine } from '../policy.js';
import { rememberShare } from '../storage.js';

// ---------------------------------------------------------------- pure

// One change of the view "export", in words.
export function changeLine(c) {
  if (!c.new) return t('desk.share.c.off', { slot: c.slot, old: c.old });
  const detail = c.detail ? ` [${c.detail}]` : '';
  const instead = c.old && c.old !== c.new ? ' ' + t('desk.share.c.instead', { old: c.old }) : '';
  if (c.from) return t('desk.share.c.move', { slot: c.slot, new: c.new + detail, from: c.from }) + instead;
  if (c.old === c.new) return t(c.detail ? 'desk.share.c.set' : 'desk.share.c.keep', { slot: c.slot, new: c.new, detail: c.detail });
  return t('desk.share.c.put', { slot: c.slot, new: c.new + detail }) + instead;
}
export const whereLine = (c) => (c.new && !c.from && c.old !== c.new ? [c.where.replace(/\.$/, ''), c.pack && t('desk.share.pack', { pack: c.pack }), c.raid && t('desk.share.raid')].filter(Boolean).join('; ') : '');
export const listText = (changes) => changes.map((c) => { const w = whereLine(c); return changeLine(c) + (w ? ` (${w})` : ''); }).join('\n');

const plainName = (s) => String(s || '').replace(/[\s\u2028\u2029]+/g, ' ').replace(/[*_`~\[\]()<>\\!|#]/g, '').trim().slice(0, 60) || t('desk.unnamed');

// The text for a forum or Discord. report: forumText of the build as opened, or ''; answers: the same answers as lines,
// for a library build. changes: of the view "export".
export function postText({ doc, docA, work, opened, report = '', answers = [], changes = [], link = '', character = '' }) {
  const b = doc.build;
  // the desk's own words for the rules answer of the shared text
  const said = report.replace(`${t('legal.ok')}. ${t('legal.ok.note')}`, t('desk.share.rules.ok')).replace(t('legal.ok'), t('desk.share.rules.ok'));
  const lines = report ? said.split('\n') : [`**${plainName(b.name)}** - ${[b.race, b.classes.map((c) => `${c.name} ${c.levels}`).join(' / '), t('verdict.level', { level: b.level })].filter(Boolean).join(', ')}`, ...answers];
  const changed = work.gear !== null || !!work.character || !!work.engine;
  const total = doc.damage.total;
  // the change and the new figure first: they are what the message is for
  if (changed && docA && docA !== doc) {
    const d = fmt.change(total.value, docA.damage.total.value, { kind: 'dps' });
    const list = moved(docA, doc).filter((m, i, all) => m.label !== t('desk.dps.short') && all.findIndex((x) => x.label === m.label) === i).slice(0, 8);
    lines.splice(1, 0, '', t('desk.share.figures'), `- ${t('desk.dps')}: ${fmt.dps(docA.damage.total.value)} -> ${fmt.dps(total.value)} (${d.text.replace(' (', ', ').replace(/\)$/, '')}, ${fmt.evidence(total.evidence)})`,
      ...list.map((m) => `- ${m.label}: ${fmt.short(m.from, 1)} -> ${fmt.short(m.to, 1)} (${m.text})`), '');
  }
  if (changed) {
    if (report || answers.length) lines.splice(docA && docA !== doc ? lines.indexOf('', 2) + 1 : 1, 0, t('desk.share.opened'));
    const all = [...[].concat(character).filter(Boolean), ...changes.map(changeLine)];       // character: a sentence or a list of them
    lines.push('', t('desk.share.changes'), ...(all.length ? all : [t('desk.share.nochange')]).map((x) => '- ' + x));
    // the same findings as the Rules tab: a changed build is not passed on as checked
    const broken = (doc.rules && doc.rules.errors) || [];
    if (broken.length) lines.push('', t(broken.length === 1 ? 'desk.ru.problems.one' : 'desk.ru.problems.n', { n: broken.length }) + ':', ...broken.map((e) => '- ' + e.text));
  }
  if (!(changed && docA && docA !== doc)) lines.push('', `${t('desk.dps')}: ${fmt.dps(total.value)} (${[fmt.range(total.lo, total.hi), fmt.evidence(total.evidence)].filter(Boolean).join(', ')})`);
  lines.push('', t('desk.share.assumed', { conditions: conditionsSummary(doc, work, opened), update: doc.data.game_update }), t('desk.share.log'));
  if (link) lines.push(link);
  return lines.join('\n');
}

// The text of the dialog now: '' while the store is still pricing the last change (the document on screen is then the one
// before it), while the list of changes is not in, or while the report of the build as opened is.
export function postNow({ store, doc, entry, exported, report, answers, link, character = '' }) {
  if (store.status !== 'idle' || exported.status !== 'ok' || entry.status === 'pending') return '';
  return postText({ doc, docA: store.docOf('A'), work: store.work, opened: store.source.opened, report, answers, changes: exported.data.changes, link, character });
}

const fileName = (name, ext) => (String(name || 'build').replace(/[^A-Za-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'build') + ext;

// Why a short link was not made or not deleted: a sentence for each refusal.
const REFUSALS = { busy: 'busy', read_only: 'readonly', unmaintained: 'unmaintained', stopped: 'stopped', payload_too_large: 'large', bad_request: 'content',
  input_rejected: 'content', pass_blocked: 'check', pass_required: 'check', network: 'network', gone: 'gone', not_found: 'gone', forbidden: 'forbidden' };
export function linkRefusal(e) {
  const code = (e && e.code) || '';
  return t('desk.tx.refused.' + (code === 'rate_limited' ? (e.reason === 'day' ? 'day' : 'hour') : REFUSALS[code] || 'other'));
}

// ---------------------------------------------------------------- the view

// The title unfolds what the section contains and who can read it.
const part = (open, id, title, holds, reads, ...body) => {
  const shown = !!open && open.has(id);
  return h('section', { class: 'sh-part sh-' + id, 'aria-labelledby': 'sh-' + id },
    h('h3', { id: 'sh-' + id }, h('button', { type: 'button', class: 'sh-about', 'data-s': 'about', 'data-v': id, 'data-k': 'sh:about:' + id,
      'aria-expanded': String(shown), 'aria-controls': 'sh-' + id + '-about' }, title)),
    h('dl', { id: 'sh-' + id + '-about', hidden: !shown }, h('dt', null, t('desk.share.holds')), h('dd', null, holds), h('dt', null, t('desk.share.reads')), h('dd', null, reads)),
    body);
};
const key = (act, label, k = act, disabled = false) => h('button', { type: 'button', class: 'key', 'data-s': act, 'data-k': 'sh:' + k, disabled }, label);
const said = (state, id) => h('p', { class: 'sh-said', role: 'status' }, state.said[id] || '');
const area = (label, text, rows) => h('textarea', { class: 'sh-area', readonly: true, rows: String(rows), 'aria-label': label, 'data-k': 'sh:' + label }, text);

// What a downloaded file cannot hold as the desk shows it, then the other warnings of the export.
const fileNotes = (data) => {
  const differs = (data.file_differs || []).map((d) => [d.text, d.names.join(', ')].filter(Boolean).join(' '));
  const codes = data.warning_codes || [];
  return [...differs, ...data.warnings.filter((w, i) => !(differs.length && codes[i] === 'filigrees_not_written'))];
};

const choice = (name, label, values, value) => h('fieldset', null, h('legend', null, label),
  values.map((v) => h('button', { type: 'button', class: 'key', 'data-s': name, 'data-v': v, 'data-k': 'sh:' + name + ':' + v, 'aria-pressed': String(v === value) }, t(`desk.tx.${name}.${v}`))));

function postPart(state, wait) {
  const format = state.format || 'md', size = state.size || 'summary';
  const messages = state.post ? (format === 'md' ? cut(state.post, DISCORD_MAX) : [state.post]) : [];
  return part(state.open, 'post', t('desk.share.post'), t(size === 'full' ? 'desk.tx.holds.full' : 'desk.share.post.holds'), t('desk.share.post.reads'),
    h('div', { class: 'tx-pick' }, choice('format', t('desk.tx.format'), FORMATS, format), choice('size', t('desk.tx.size'), ['summary', 'full'], size)),
    !messages.length ? wait : [
      state.tooLong ? h('p', { class: 'sh-lose' }, t('desk.tx.link.toolong')) : null,
      size === 'full' && state.noCharacter ? h('p', { class: 'sh-lose' }, t('desk.tx.nochar')) : null,
      messages.length > 1 ? h('p', { class: 'sh-said' }, t('desk.tx.messages', { n: messages.length })) : null,
      messages.length === 1 ? [area(t('desk.share.post'), messages[0], 12), key('copy-post', t('desk.share.copy')), said(state, 'post')]
        : messages.map((text, i) => h('div', { class: 'tx-msg' }, area(t('desk.tx.message', { i: i + 1, n: messages.length }), text, 6),
          h('button', { type: 'button', class: 'key', 'data-s': 'copy-post', 'data-i': String(i), 'data-k': 'sh:copy-post:' + i }, t('desk.tx.copy.message', { i: i + 1 })),
          said(state, 'post' + i)))]);
}

// The short link, made only when asked. state.short: {url, busy, kept, deleted} or undefined.
function shortBlock(state) {
  const s = state.short || {};
  return h('div', { class: 'tx-short' }, h('h4', null, t('desk.tx.short.title')), h('p', { class: 'sh-said' }, t('desk.tx.short.holds')),
    s.url ? [h('input', { class: 'sh-url', type: 'url', readonly: true, value: s.url, 'aria-label': t('desk.tx.short.title'), 'data-k': 'sh:short-url' }),
      h('p', { class: 'sh-said' }, t(s.kept ? 'desk.tx.short.kept' : 'desk.tx.short.unkept')),
      h('div', { class: 'tx-keys' }, key('copy-short', t('desk.tx.short.copy')), key('delete-short', t('desk.tx.short.delete'), 'delete-short', s.busy))]
      : key('make-short', t('desk.tx.short.make'), 'make-short', s.busy || !state.shortable),
    said(state, 'short'));
}

// state: {kind, link, changed, gearChanged, exported: {status, data}, post, share, said, sample, format, size, short}
export function shareView(state) {
  const { kind, link, exported, gearChanged } = state;
  const data = exported.status === 'ok' ? exported.data : null;
  const exportWait = h('p', { class: 'sh-said' }, exported.status === 'failed' ? [t('desk.share.failed'), ' ', key('retry', t('desk.retry'))] : t('desk.share.wait'));
  const parts = [];
  const said_ = [].concat(state.character || []);
  const file_ = kind === 'file';
  const holds = file_ ? 'desk.tx.link.copy.holds' : state.packed ? 'desk.ch.share.link.holds' : 'desk.share.link.holds';
  // said in sight when there is no link: why, or that it is coming
  const none = state.linkWhy ? state.linkWhy : state.long ? t('desk.ch.share.long') : link ? '' : t('desk.tx.link.wait');
  parts.push(part(state.open, 'link', t('desk.share.link'), t(holds), t('desk.share.link.reads'),
    none ? h('p', { class: state.linkWhy || state.long ? 'sh-lose' : 'sh-said', role: 'status' }, none) : null,
    file_ && !state.linkWhy ? h('label', { class: 'tx-name' }, t('desk.tx.name'), h('input', { type: 'text', maxlength: '60', value: state.name || '', autocomplete: 'off', 'data-s': 'name', 'data-k': 'sh:name' })) : null,
    link ? h('input', { class: 'sh-url', type: 'url', readonly: true, value: link, 'aria-label': t('desk.share.link'), 'data-k': 'sh:url' }) : null,
    h('div', { class: 'tx-keys' }, link ? key('copy-link', t('share.copy_link')) : null,
      file_ && !state.linkWhy && !state.name && state.own ? key('use-name', t('desk.tx.name.use', { name: state.own })) : null),
    link ? said(state, 'link') : null,
    state.linkWhy ? null : shortBlock(state)));
  parts.push(postPart(state, exportWait));
  // left out while there is nothing to list
  if (said_.length || (data ? data.changes.length || data.warnings.length : gearChanged)) parts.push(part(state.open, 'list', t('desk.share.list'), t('desk.share.list.holds'), t('desk.share.post.reads'),
    !data ? exportWait : !data.changes.length && !said_.length ? null
      : [h('ul', { class: 'sh-changes' }, said_.map((x) => h('li', null, h('p', null, x))), data.changes.map((c) => h('li', null, h('p', null, changeLine(c)), whereLine(c) ? h('p', { class: 'sh-where' }, whereLine(c)) : null))),
        key('copy-list', t('desk.share.copy')), said(state, 'list')],
    data && data.warnings.length ? h('ul', { class: 'warns' }, data.warnings.map((w) => h('li', null, w))) : null));
  parts.push(part(state.open, 'text', t('desk.share.build'), t('desk.share.build.holds'), t('desk.share.local'),
    !data ? exportWait : [key('copy-build', t('desk.share.copy'), 'copy-build'), ' ', key('save-build', t('desk.share.save.txt')), said(state, 'text'),
      h('details', null, h('summary', { 'data-k': 'sh:preview' }, t('desk.share.preview')), area(t('desk.share.build'), data.build_text || data.gear_text, 10)),
      data.build_text ? null : h('p', { class: 'sh-said' }, t('desk.share.gearonly'))]));
  // an opened file is offered once something changed; a library, example or new build always gets a complete file
  parts.push(part(state.open, 'file', t('desk.share.file'), t(kind === 'file' ? 'desk.share.file.holds' : 'desk.ch.share.file.holds'), t('desk.share.local'),
    kind === 'file' && !gearChanged && !said_.length ? h('p', { class: 'sh-said' }, t('desk.share.file.same'))
      : state.unarmed ? h('p', { class: 'sh-lose' }, t('desk.share.file.unarmed'))          // the file cannot keep it: no key
      : state.refused ? h('p', { class: 'sh-said', role: 'status' }, state.refused)
        : !data ? exportWait                      // the key shows only once the server has read this gear
          : [fileNotes(data).length ? h('ul', { class: 'warns' }, fileNotes(data).map((w) => h('li', null, w))) : null,
            key('save-file', t('desk.share.file.get'), 'save-file', state.busy === 'file'), said(state, 'file')]));
  const s = state.share;
  // only a file of the visitor's has a report to publish
  if (file_) parts.push(part(state.open, 'report', t('desk.share.report'), t('desk.share.report.holds'), t('desk.share.report.reads'),
    s ? [h('input', { class: 'sh-url', type: 'url', readonly: true, value: s.url, 'aria-label': t('desk.share.report'), 'data-k': 'sh:share' }), key('copy-share', t('share.copy_link')),
        s.token ? [h('p', null, t('share.delete_note')), key('copy-delete', t('share.copy_delete'))] : null, said(state, 'report')]
        : [state.notice ? h('p', null, state.notice) : null, key('share', t('desk.share.report.make'), 'share', state.busy === 'share' || !state.ready),
          state.ready ? null : h('p', { class: 'sh-said' }, t(state.reportFailed ? 'desk.ov.failed' : state.leveling ? 'desk.share.wait.level' : 'desk.share.wait')), said(state, 'report')]));
  return h('div', { class: 'sh' },
    h('div', { class: 'open-h' }, h('h2', { id: 'share-title' }, t('desk.share.title')), h('button', { type: 'button', class: 'key', 'data-s': 'close', 'data-k': 'sh:close' }, t('desk.close'))),
    parts);
}

// ---------------------------------------------------------------- the dialog

let dialog = null, ctx = null, state = null, workKey = '', off = null;
// A shared report is of the file as opened: its link and delete link outlive every change and every reopening.
const shares = new Map(), sharing = new Set();
const shareKey = () => keyOf(ctx.store.source) + '|' + (ctx.store.work.engine || '');

// What the visitor chose outlives the dialog: the name of a file's link, the format and size of the text, and the short
// links made (by what they hold), so that a second press does not make a second one.
let typed = '', format = 'md', size = 'summary';
const open = new Set();          // the sections whose explanation is unfolded
const shorts = new Map();

// The character of the working version: asked for once when it is neither changed nor known.
async function characterNow(view) {
  const { store } = ctx;
  const known = store.work.character || store.characterBase;
  if (known && !view) return { value: known };
  const answer = await patient(() => store.query('character'));
  if (!store.work.character && !store.characterBase) store.setCharacterBase(answer.value);
  return answer;
}
// The copy a link carries is priced first: no link is offered when it cannot be read or gives other figures. The answer
// is kept while the working version stays the same (state is made anew with it).
async function carried() {
  const { store } = ctx;
  const source = store.source, work = store.work, doc = ctx.doc, mine = state;
  const character = (await characterNow()).value;
  const engine = work.engine || doc.build.engine.value;
  mine.proof ||= carriedConditions(doc, work.conditions, (conditions) => patient(() => store.priceAs(
    { kind: 'new', id: '', character, engine }, { gear: doc.gear.value, character: null, conditions, engine: null })));
  let conditions;
  try { conditions = await mine.proof; } catch (e) { mine.proof = null; throw Object.assign(e, { carry: true }); }
  if (!conditions) throw new ApiError('not_same', null, null);
  return carry({ character, gear: doc.gear.value, conditions, engine }, source.kind === 'file' ? typed : character.name);
}

/** Why this build cannot be put in a link, in words. */
export function carryRefusal(e) {
  if (e && e.code === 'not_same') return t('desk.tx.carry.differs');
  // the server names the element by its internal id: the tree is enough for a player
  const unknown = e && /^Unknown element of (.+?) '/.exec(e.message || '');
  if (unknown) return t('desk.tx.carry.unknown', { tree: unknown[1] });
  if (e && (e.code === 'bad_request' || e.code === 'input_rejected') && e.message) return t('desk.tx.carry.refused', { why: e.message });
  return t('desk.tx.carry.failed');
}

// A plain address is written at once; one that carries a character is packed first (link.js), then the dialog is painted again.
const link = () => {
  const { store } = ctx;
  if (store.source.kind === 'file') {
    const mine = state;
    if (store.status === 'idle' && mine.carriedName !== typed) {
      const name = mine.carriedName = typed;
      carried().then(({ path }) => {
        if (mine.carriedName !== name) return;
        const url = location.origin + path;
        mine.long = url.length > LINK_MAX;
        mine.url = mine.long ? '' : url;
        mine.linkWhy = '';
        paint();
      }, (e) => { mine.url = ''; mine.linkWhy = carryRefusal(e); paint(); });
    }
    return mine.url || '';
  }
  if (store.source.kind !== 'new' && !store.work.character) return location.origin + addressOf(store.source, store.work, store.baseGear, store.other && store.other.source);
  const mine = state;
  mine.packed = true;
  if (!mine.packing) mine.packing = shareLink(store, location.origin).then((r) => { mine.url = r.url; mine.long = r.long; paint(); });
  return mine.url || '';
};

// A change of the build or of the working version starts the answers again; the list of changes is asked once the change
// has its figures.
function sync() {
  const next = stable({ s: keyOf(ctx.store.source), w: ctx.store.work });
  if (next !== workKey || !state) { workKey = next; state = { exported: { status: 'wait' }, asked: false, said: {}, busy: '' }; }
  if (!state.asked && ctx.store.status === 'idle') ask();         // paint() is called again when the store gets there
}

function paint() {
  const { store, doc } = ctx;
  if (!dialog.open || !doc) return;
  sync();
  const entry = reportFor(ctx, paint);
  const site = (ctx.service && ctx.service.site) || {};
  // an example goes by one name everywhere
  const vm = entry.vm && store.source.kind === 'example' ? { ...entry.vm, build: { ...entry.vm.build, name: doc.build.name } } : entry.vm;
  const report = entry.status === 'ok' && vm && entry.common ? forumText(vm, '', { ...entry.common, today: new Date() }) : '';
  const docA = store.docOf('A');
  const answers = entry.status === 'ok' && entry.kb ? libraryLines(entry, docA || (store.work.gear === null ? doc : null), entry.common) : [];
  const sk = shareKey();
  state.kind = store.source.kind;
  state.link = link();
  state.gearChanged = store.work.gear !== null;
  const said = changesSaid(store, paint);        // asks for the character as opened when it is not known yet
  const lines = store.work.character ? changeLines(store.characterBase, store.work.character) : [];
  state.character = lines.length ? lines : said ? [said] : [];
  state.unarmed = !!store.work.gear && !store.work.gear.slots.Weapon1 && !!(store.baseGear.slots.Weapon1);
  state.share = shares.get(sk) || null;
  if (sharing.has(sk)) state.busy = 'share'; else if (state.busy === 'share') state.busy = '';
  // a shared report is stored as it is: it is made only once the leveling has its answer
  state.leveling = !!entry.vm && !!entry.vm.leveling && entry.vm.leveling.status === 'pending';
  state.ready = !!entry.id && !state.leveling;
  if (entry.ready && (entry.status === 'pending' || state.leveling) && state.watching !== entry) { state.watching = entry; entry.ready.then(paint); }
  state.reportFailed = entry.status === 'failed';
  state.notice = policyLine(ctx.service && ctx.service.policy, 'share_notice', site);
  Object.assign(state, { own: doc.build.name || '', format, size, name: typed, shortable: store.status === 'idle' && !state.linkWhy, open });
  state.short = { ...shorts.get(shortKey()), busy: state.shortBusy };
  // the text ends with the link shown above; one longer than a Discord message would be cut in two, and is left out
  state.textLink = state.short.url || state.link;
  state.tooLong = format === 'md' && state.textLink.length > DISCORD_MAX;
  const textLink = state.tooLong ? '' : state.textLink;
  if (size === 'full') state.post = fullNow(textLink);
  else {
    const md = postNow({ store, doc, entry, exported: state.exported, report, answers, link: textLink, character: state.character });
    state.post = md && render(summaryBlocks(md), format);
  }
  const preview = !!dialog.querySelector('details[open]');
  ctx.render(dialog.firstChild, shareView(state));
  if (preview) { const d = dialog.querySelector('details'); if (d) d.open = true; }
}

const shortKey = () => stable({ s: keyOf(ctx.store.source), w: ctx.store.work, n: typed });

// The full build, once the character and the names of its tree elements are in; '' until then.
function fullNow(link) {
  const { store, doc } = ctx;
  if (store.status !== 'idle') return '';
  const mine = state;
  if (!mine.full) {
    mine.full = { status: 'wait' };
    (async () => {
      const view = await characterNow(true);
      mine.full = { status: 'ok', view, names: await treeNames([view.value], loadData) };
    })().catch(() => { mine.full = { status: 'ok', view: null, names: {} }; }).then(paint);
  }
  if (mine.full.status !== 'ok') return '';
  mine.noCharacter = !mine.full.view;
  const assumed = t('desk.share.assumed', { conditions: conditionsSummary(doc, store.work, store.source.opened), update: doc.data.game_update });
  return render(fullBlocks({ doc, view: mine.full.view, names: mine.full.names, assumed, link }), format);
}

// The delete code is kept with My builds; false when this browser cannot.
const tried = (p) => p.then(() => true, () => false);

async function rename() {
  if (ctx.store.status !== 'idle' || ctx.store.source.kind !== 'file') return;
  const mine = state, name = mine.carriedName = typed;
  try {
    const { path } = await carried();
    if (mine.carriedName !== name || mine.long) return;
    const url = location.origin + path, was = mine.url;
    mine.url = mine.link = url;
    const field = dialog.querySelector('[data-k="sh:url"]');
    if (field) field.value = url;
    // the text written before holds the former link
    if (was && !mine.short?.url) {
      mine.post = mine.post && mine.post.split(was).join(url);
      for (const a of dialog.querySelectorAll('.sh-post textarea')) a.value = a.value.split(was).join(url);
    }
  } catch (e) { mine.url = ''; mine.linkWhy = carryRefusal(e); paint(); }
}

async function makeShort(say) {
  const mine = state, key_ = shortKey();
  if (mine.shortBusy || ctx.store.status !== 'idle') return;
  mine.shortBusy = true;
  say('short', t('desk.tx.short.making'));
  try {
    const { apiBase, passes } = ctx.service;
    const { w } = await carried();
    if (w.length > SHORT_MAX) throw new ApiError('payload_too_large', null, null);
    const r = await withPass(passes, (pass) => postLink(w, { apiBase, pass }));
    if (!r || !/^[a-z2-7]{10}$/.test(r.id) || typeof r.delete_token !== 'string') throw new ApiError('internal_error', null, null);
    const made = { id: r.id, token: r.delete_token, url: location.origin + '/bench?l=' + r.id };
    made.kept = await tried(keepLink({ id: r.id, delete_token: r.delete_token, name: ctx.doc.build.name }));
    shorts.set(key_, made);
    mine.shortBusy = false;
    say('short', '');
    focus('copy-short');
  } catch (e) {
    mine.shortBusy = false;
    say('short', e && (e.code === 'not_same' || e.carry && ['bad_request', 'input_rejected'].includes(e.code)) ? carryRefusal(e) : linkRefusal(e));
    focus('make-short');
  }
}
// the key that was pressed is replaced: the focus goes to the one that took its place, not to the page behind the dialog
const focus = (k) => dialog.querySelector(`[data-k="sh:${k}"]`)?.focus();

async function deleteShort(say) {
  const mine = state, key_ = shortKey(), made = shorts.get(key_);
  if (!made || mine.shortBusy) return;
  mine.shortBusy = true;
  say('short', t('desk.tx.short.deleting'));
  let text = t('desk.tx.short.deleted');
  try { await deleteLink(made.id, made.token, { apiBase: ctx.service.apiBase }); } catch (e) {
    text = linkRefusal(e);
    if (!e || (e.code !== 'gone' && e.code !== 'not_found')) { mine.shortBusy = false; say('short', text); focus('delete-short'); return; }
  }
  shorts.delete(key_);
  await tried(forgetLink(made.id));
  mine.shortBusy = false;
  say('short', text);
  focus('make-short');
}

async function ask() {
  const mine = state;
  mine.asked = true;
  mine.exported = { status: 'wait' };
  for (let tries = 0; state === mine; tries++) {
    try {
      const data = await ctx.store.query('export');
      const b = ctx.doc.build;
      if (b.file_name && b.file_name !== b.name && data.build_text) data.build_text = data.build_text.split(b.file_name).join(b.name);
      mine.exported = { status: 'ok', data };
      break;
    } catch (e) {                                   // the server may still hold this visitor's previous request
      if (tries >= 4 || !e || (e.reason !== 'inflight' && e.reason !== 'queue')) { mine.exported = { status: 'failed' }; break; }
      await sleep(800);
    }
  }
  if (state === mine) paint();
}

// The changed .DDOBuild: the answer is the file itself, after a job when it takes long (docs/bench.md, view "ddobuild").
export async function downloadFile({ service, store, fetchImpl = globalThis.fetch }) {
  const { apiBase, passes } = service;
  const staging = service.site && service.site.stagingToken ? { 'X-Staging-Token': service.site.stagingToken } : {};
  const source = store.source;
  const engine = store.work.engine || source.engine, character = store.work.character || source.character;
  const body = benchBody({ view: 'ddobuild', build: { kind: source.kind, id: source.id || '', ...(store.work.pick ? { pick: store.work.pick } : {}) }, gear: store.work.gear || source.gear || null, conditions: fullConditions(store.work.conditions),
    ...(engine ? { engine } : {}), ...(character ? { character } : {}) }, source.bytes);
  const refusal = async (res) => { const e = (await res.json().catch(() => ({}))).error || {}; return new ApiError(e.code || 'internal_error', e.message, e.fix, { reason: e.reason, status: res.status }); };
  const request = (url, init) => fetchImpl(url, { referrerPolicy: 'no-referrer', credentials: 'omit', ...init });
  let res = await withPass(passes, async (pass) => {
    const r = await request(apiBase + '/v1/bench', { method: 'POST', body, headers: { 'Content-Type': 'application/octet-stream', 'X-Pass': pass, ...staging } });
    if (!r.ok) throw await refusal(r);
    return r;
  });
  const isFile = (r) => /octet-stream/.test(r.headers.get('Content-Type') || '');
  let job = null;
  for (let n = 0; !isFile(res); n++) {
    const answer = await res.json();
    job = job || answer.job;
    if (answer.state === 'error') throw jobError(answer.error);
    if (!job || n > 60) throw new ApiError('job_timeout', null, null);
    await sleep(pollDelay(n, answer.poll_after_ms));
    res = await request(apiBase + '/v1/jobs/' + encodeURIComponent(job), { headers: staging });
    if (!res.ok) throw await refusal(res);
  }
  return res.blob();
}

function save(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

const why = (e) => [e && e.message, e && e.fix].filter(Boolean).join(' ') || t('desk.share.failed');

async function act(name, button) {
  const mine = state;
  const say = (id, text) => { mine.said = { ...mine.said, [id]: text }; paint(); };
  const copy = async (id, text) => say(id, t((await copyText(text, { doc: { createElement: (x) => document.createElement(x), body: dialog, execCommand: (c) => document.execCommand(c) } })) ? 'share.copied' : 'share.copy_failed'));
  const data = state.exported.status === 'ok' ? state.exported.data : null;
  const build = ctx.doc.build.name;
  if (name === 'close') dialog.close();
  else if (name === 'use-name') { typed = ctx.doc.build.name.slice(0, 60); paint(); rename(); }
  else if (name === 'about') { if (!open.delete(button.dataset.v)) open.add(button.dataset.v); paint(); }
  else if (name === 'retry') { state.asked = false; paint(); }
  else if (name === 'copy-link') await copy('link', state.link);
  else if (name === 'format' || name === 'size') { if (name === 'format') format = button.dataset.v; else size = button.dataset.v; state.said = {}; paint(); }
  else if (name === 'copy-post') {
    const i = button.dataset.i;
    if (i === undefined) await copy('post', state.post); else await copy('post' + i, cut(state.post, DISCORD_MAX)[Number(i)]);
  } else if (name === 'make-short') await makeShort(say);
  else if (name === 'delete-short') await deleteShort(say);
  else if (name === 'copy-short') await copy('short', state.short.url);
  else if (name === 'copy-list') await copy('list', [...state.character, listText(data.changes)].filter(Boolean).join('\n'));
  else if (name === 'copy-build') await copy('text', data.build_text || data.gear_text);
  else if (name === 'save-build') { save(new Blob([data.build_text || data.gear_text], { type: 'text/plain' }), fileName(build, '.txt')); say('text', t('desk.share.saved')); }
  else if (name === 'save-file') {
    state.busy = 'file'; say('file', t('desk.share.wait'));
    try { save(await downloadFile({ service: ctx.service, store: ctx.store }), fileName(build, '-workbench.DDOBuild')); state.busy = ''; say('file', t('desk.share.saved')); } catch (e) {
      state.busy = '';
      if (e && e.code === 'unsupported_engine') state.refused = why(e);            // this gear cannot be written: no key
      say('file', why(e));
    }
  } else if (name === 'share') {
    const entry = reportFor(ctx, paint);
    const sk = shareKey();
    if (!entry.id || !state.ready || sharing.has(sk) || shares.has(sk)) return;
    sharing.add(sk); say('report', t('desk.share.wait'));
    try {
      const { apiBase, passes } = ctx.service;
      const r = await withPass(passes, (pass) => postShare(entry.id, { apiBase, pass }));
      const url = shareUrl(location.origin, r.url_path);
      if (r.delete_token) rememberShare({ share_id: r.share_id, delete_token: r.delete_token, created: new Date().toISOString().slice(0, 10) });
      shares.set(sk, { url, token: r.delete_token });
      sharing.delete(sk);
      paint();
      await copy('report', url);
    } catch (e) { sharing.delete(sk); say('report', t(e && (e.code === 'gone' || e.code === 'not_found') ? 'share.gone' : 'share.failed')); }
  } else if (name === 'copy-share') await copy('report', state.share.url);
  else if (name === 'copy-delete') await copy('report', deleteUrl(state.share.url, state.share.token));
}

export async function openShare(context) {
  ctx = context;
  if (!ctx.doc) return;
  loadStyle('overview');
  linkStyle(new URL('text/text.css', import.meta.url));
  await Promise.all([loadWords(), loadWordsOf('text')]);
  if (dialog && dialog.open) return;
  if (!dialog) {
    dialog = document.createElement('dialog');
    dialog.id = 'share-dialog';
    dialog.className = 'open-dialog share-dialog';
    dialog.setAttribute('aria-labelledby', 'share-title');
    dialog.append(document.createElement('div'));
    dialog.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-s]');
      if (b) act(b.dataset.s, b);
      else if (e.target === dialog) dialog.close();              // the backdrop
    });
    // the name of a file's link: read as typed, the link made again once the field is left
    // the address field is rewritten in place: a repaint would move the caret, or take away the key being pressed
    let wait = 0;
    dialog.addEventListener('input', (e) => {
      if (e.target.dataset.s !== 'name') return;
      typed = e.target.value;
      clearTimeout(wait);
      wait = setTimeout(rename, 250);
    });
    dialog.addEventListener('close', () => { if (off) off(); off = null; });
    document.body.append(dialog);
  }
  if (state) { state.said = {}; if (state.exported.status === 'failed') state.asked = false; }
  dialog.showModal();
  if (off) off();
  off = ctx.store.subscribe(paint);            // the store may still be pricing the last change
  paint();
  loadCommon(ctx.service).then(paint);
}
