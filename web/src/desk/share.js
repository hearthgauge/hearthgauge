// "Share or save", opened from the header: every way out of the desk in one dialog, each with what it contains and who can
// read it. Nothing is sent anywhere until a button that says so is pressed.
import { t } from '../i18n.js';
import { h, slotLabel } from './ui.js';
import * as fmt from './format.js';
import { addressOf, fullConditions, stable } from './address.js';
import { benchBody } from './client.js';
import { conditionsSummary, moved } from './head.js';
import { keyOf } from './session.js';
import { libraryLines, loadStyle, loadWords, reportFor, loadCommon } from './tabs/overview.js';
import { ApiError, getJob, postShare } from '../api.js';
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
  if (c.old === c.new) return t('desk.share.c.set', { slot: c.slot, new: c.new, detail: c.detail });
  return t('desk.share.c.put', { slot: c.slot, new: c.new + detail }) + instead;
}
export const whereLine = (c) => (c.new && !c.from && c.old !== c.new ? [c.where.replace(/\.$/, ''), c.pack && t('desk.share.pack', { pack: c.pack }), c.raid && t('desk.share.raid')].filter(Boolean).join('; ') : '');
export const listText = (changes) => changes.map((c) => { const w = whereLine(c); return changeLine(c) + (w ? ` (${w})` : ''); }).join('\n');

const plainName = (s) => String(s || '').replace(/[\s\u2028\u2029]+/g, ' ').replace(/[*_`~\[\]()<>\\!|#]/g, '').trim().slice(0, 60) || t('desk.unnamed');

// The text for a forum or Discord. report: forumText of the build as opened, or ''; answers: the same answers as lines,
// for a library build. changes: of the view "export".
export function postText({ doc, docA, work, report = '', answers = [], changes = [], link = '' }) {
  const b = doc.build;
  // the desk's own words for the rules answer of the shared text
  const said = report.replace(`${t('legal.ok')}. ${t('legal.ok.note')}`, t('desk.share.rules.ok')).replace(t('legal.ok'), t('desk.share.rules.ok'));
  const lines = report ? said.split('\n') : [`**${plainName(b.name)}** - ${[b.race, b.classes.map((c) => `${c.name} ${c.levels}`).join(' / '), t('verdict.level', { level: b.level })].filter(Boolean).join(', ')}`, ...answers];
  const changed = work.gear !== null || !!work.engine;
  const total = doc.damage.total;
  if (changed) {
    if (report || answers.length) lines.splice(1, 0, t('desk.share.opened'));
    lines.push('', t('desk.share.changes'), ...(changes.length ? changes.map((c) => '- ' + changeLine(c)) : ['- ' + t('desk.share.nochange')]));
  }
  if (changed && docA && docA !== doc) {
    const d = fmt.change(total.value, docA.damage.total.value, { kind: 'dps' });
    const list = moved(docA, doc).filter((m, i, all) => m.label !== t('desk.dps.short') && all.findIndex((x) => x.label === m.label) === i).slice(0, 8);
    lines.push('', t('desk.share.figures'), `- ${t('desk.dps')}: ${fmt.dps(docA.damage.total.value)} -> ${fmt.dps(total.value)} (${d.text}, ${fmt.evidence(total.evidence)})`,
      ...list.map((m) => `- ${m.label}: ${fmt.short(m.from, 1)} -> ${fmt.short(m.to, 1)} (${m.text})`));
  } else lines.push('', `${t('desk.dps')}: ${fmt.dps(total.value)} (${[fmt.range(total.lo, total.hi), fmt.evidence(total.evidence)].filter(Boolean).join(', ')})`);
  lines.push('', t('desk.share.assumed', { conditions: conditionsSummary(doc, work), update: doc.data.game_update }), t('desk.share.log'));
  if (link) lines.push(link);
  return lines.join('\n');
}

// The text of the dialog now: '' while the store is still pricing the last change (the document on screen is then the one
// before it), while the list of changes is not in, or while the report of the build as opened is.
export function postNow({ store, doc, entry, exported, report, answers, link }) {
  if (store.status !== 'idle' || exported.status !== 'ok' || entry.status === 'pending') return '';
  return postText({ doc, docA: store.docOf('A'), work: store.work, report, answers, changes: exported.data.changes, link });
}

const fileName = (name, ext) => (String(name || 'build').replace(/[^A-Za-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'build') + ext;

// ---------------------------------------------------------------- the view

const part = (id, title, holds, reads, ...body) => h('section', { class: 'sh-part sh-' + id, 'aria-labelledby': 'sh-' + id },
  h('h3', { id: 'sh-' + id }, title),
  h('dl', null, h('dt', null, t('desk.share.holds')), h('dd', null, holds), h('dt', null, t('desk.share.reads')), h('dd', null, reads)),
  body);
const key = (act, label, k = act, disabled = false) => h('button', { type: 'button', class: 'key', 'data-s': act, 'data-k': 'sh:' + k, disabled }, label);
const said = (state, id) => h('p', { class: 'sh-said', role: 'status' }, state.said[id] || '');
const area = (label, text, rows) => h('textarea', { class: 'sh-area', readonly: true, rows: String(rows), 'aria-label': label, 'data-k': 'sh:' + label }, text);

// What a downloaded file cannot hold as the desk shows it, then the other warnings of the export.
const fileNotes = (data) => {
  const differs = (data.file_differs || []).map((d) => [d.text, d.names.join(', ')].filter(Boolean).join(' '));
  const codes = data.warning_codes || [];
  return [...differs, ...data.warnings.filter((w, i) => !(differs.length && codes[i] === 'filigrees_not_written'))];
};

// state: {kind, link, changed, gearChanged, exported: {status, data}, post, share, said, sample}
export function shareView(state) {
  const { kind, link, exported, gearChanged } = state;
  const data = exported.status === 'ok' ? exported.data : null;
  const exportWait = h('p', { class: 'sh-said' }, exported.status === 'failed' ? [t('desk.share.failed'), ' ', key('retry', t('desk.retry'))] : t('desk.share.wait'));
  const parts = [];
  parts.push(part('link', t('desk.share.link'), t(link ? 'desk.share.link.holds' : 'desk.share.link.none'), t(link ? 'desk.share.link.reads' : 'desk.share.link.nobody'),
    link ? [h('input', { class: 'sh-url', type: 'url', readonly: true, value: link, 'aria-label': t('desk.share.link'), 'data-k': 'sh:url' }), key('copy-link', t('share.copy_link')), said(state, 'link')] : null));
  parts.push(part('post', t('desk.share.post'), t('desk.share.post.holds'), t('desk.share.post.reads'),
    state.post ? [area(t('desk.share.post'), state.post, 12), key('copy-post', t('share.copy_forum')), said(state, 'post')] : exportWait));
  parts.push(part('list', t('desk.share.list'), t('desk.share.list.holds'), t('desk.share.post.reads'),
    !data ? exportWait : !data.changes.length ? h('p', { class: 'sh-said' }, t('desk.share.nochange'))
      : [h('ul', { class: 'sh-changes' }, data.changes.map((c) => h('li', null, h('p', null, changeLine(c)), whereLine(c) ? h('p', { class: 'sh-where' }, whereLine(c)) : null))),
        key('copy-list', t('desk.share.copy')), said(state, 'list')],
    data && data.warnings.length ? h('ul', { class: 'warns' }, data.warnings.map((w) => h('li', null, w))) : null));
  parts.push(part('text', t('desk.share.build'), t('desk.share.build.holds'), t('desk.share.local'),
    !data ? exportWait : [key('copy-build', t('desk.share.copy'), 'copy-build'), ' ', key('save-build', t('desk.share.save.txt')), said(state, 'text'),
      h('details', null, h('summary', { 'data-k': 'sh:preview' }, t('desk.share.preview')), area(t('desk.share.build'), data.build_text || data.gear_text, 10)),
      data.build_text ? null : h('p', { class: 'sh-said' }, t('desk.share.gearonly'))]));
  parts.push(part('file', t('desk.share.file'), t('desk.share.file.holds'), t('desk.share.local'),
    kind !== 'file' ? h('p', { class: 'sh-said' }, t('desk.share.file.only')) : !gearChanged ? h('p', { class: 'sh-said' }, t('desk.share.file.same'))
      : state.unarmed ? h('p', { class: 'sh-lose' }, t('desk.share.file.unarmed'))          // the file cannot keep it: no key
      : state.refused ? h('p', { class: 'sh-said', role: 'status' }, state.refused)
        : !data ? exportWait                      // the key shows only once the server has read this gear
          : [fileNotes(data).length ? h('ul', { class: 'warns' }, fileNotes(data).map((w) => h('li', null, w))) : null,
            key('save-file', t('desk.share.file.get'), 'save-file', state.busy === 'file'), said(state, 'file')]));
  const s = state.share;
  parts.push(part('report', t('desk.share.report'), t('desk.share.report.holds'), t('desk.share.report.reads'),
    kind !== 'file' ? h('p', { class: 'sh-said' }, t(kind === 'example' ? 'desk.share.report.example' : 'desk.share.report.library'))
      : s ? [h('input', { class: 'sh-url', type: 'url', readonly: true, value: s.url, 'aria-label': t('desk.share.report'), 'data-k': 'sh:share' }), key('copy-share', t('share.copy_link')),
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

const link = () => {
  const { store } = ctx;
  return store.source.kind === 'file' ? '' : location.origin + addressOf(store.source, store.work, store.baseGear);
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
  state.unarmed = !!store.work.gear && !store.work.gear.slots.Weapon1 && !!(store.baseGear.slots.Weapon1);
  state.share = shares.get(sk) || null;
  if (sharing.has(sk)) state.busy = 'share'; else if (state.busy === 'share') state.busy = '';
  // a shared report is stored as it is: it is made only once the leveling has its answer
  state.leveling = !!entry.vm && !!entry.vm.leveling && entry.vm.leveling.status === 'pending';
  state.ready = !!entry.id && !state.leveling;
  if (entry.ready && (entry.status === 'pending' || state.leveling) && state.watching !== entry) { state.watching = entry; entry.ready.then(paint); }
  state.reportFailed = entry.status === 'failed';
  state.notice = policyLine(ctx.service && ctx.service.policy, 'share_notice', site);
  state.post = postNow({ store, doc, entry, exported: state.exported, report, answers, link: state.link });
  const open = !!dialog.querySelector('details[open]');
  ctx.render(dialog.firstChild, shareView(state));
  if (open) { const d = dialog.querySelector('details'); if (d) d.open = true; }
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
  const body = benchBody({ view: 'ddobuild', build: { kind: 'file', id: '' }, gear: store.work.gear, conditions: fullConditions(store.work.conditions),
    ...(store.work.engine ? { engine: store.work.engine } : {}) }, store.source.bytes);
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

async function act(name) {
  const say = (id, text) => { state.said = { ...state.said, [id]: text }; paint(); };
  const copy = async (id, text) => say(id, t((await copyText(text, { doc: { createElement: (x) => document.createElement(x), body: dialog, execCommand: (c) => document.execCommand(c) } })) ? 'share.copied' : 'share.copy_failed'));
  const data = state.exported.status === 'ok' ? state.exported.data : null;
  const build = ctx.doc.build.name;
  if (name === 'close') dialog.close();
  else if (name === 'retry') { state.asked = false; paint(); }
  else if (name === 'copy-link') await copy('link', state.link);
  else if (name === 'copy-post') await copy('post', state.post);
  else if (name === 'copy-list') await copy('list', listText(data.changes));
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
  await loadWords();
  if (dialog && dialog.open) return;
  if (!dialog) {
    dialog = document.createElement('dialog');
    dialog.id = 'share-dialog';
    dialog.className = 'open-dialog share-dialog';
    dialog.setAttribute('aria-labelledby', 'share-title');
    dialog.append(document.createElement('div'));
    dialog.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-s]');
      if (b) act(b.dataset.s);
      else if (e.target === dialog) dialog.close();              // the backdrop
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
