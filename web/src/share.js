// Share UI (copy link, copy forum text) and the forum text card. Pure builders plus a small
// clipboard helper. No PNG canvas and no offline fragment link in v1 (12-v1-plan FRONTEND-11).
// The notice shown before the first share is read from config/policy.json (LEGAL), not typed here.
import { h } from './vdom.js';
import { t } from './i18n.js';
import { bandView, bandText, reachTwin, assessedAs } from './verdict.js';
import { placeBuild } from './placement.js';
import { thirdsText, lower1 } from './answers.js';
import { legalLine } from './rules.js';
import { rememberShare } from './storage.js';

export function shareUrl(origin, urlPath) {
  const base = String(origin || '').replace(/\/+$/, '');
  return base + (urlPath.startsWith('/') ? urlPath : '/' + urlPath);
}

// Delete link: the token travels in the URL fragment, never in a query string.
export function deleteUrl(url, token) { return `${url}#delete=${token}`; }

// Forum/Discord Markdown (04-frontend 4.5). Every figure carries its badge word; no bare number.
export function forumText(vm, url, ctx) {
  const name = String(vm.build.name || '').replace(/[\s\u2028\u2029]+/g, ' ').replace(/[*_`~\[\]()<>\\!|#]/g, '').trim().slice(0, 60) || t('verdict.unnamed');
  const lines = [`**${name}** - ${[vm.build.race, vm.build.classes.map((c) => `${c.name} ${c.levels}`).join(' / '), vm.build.level ? t('verdict.level', { level: vm.build.level }) : ''].filter(Boolean).join(', ')}`];
  if (!vm.scored) {
    lines.push(t('forum.not_rated'));
  } else {
    if (vm.engine) lines.push(t('forum.read_as', { what: assessedAs(vm) }));
    const b = bandView(vm, ctx);
    if (b.mode !== 'none' && b.mode !== 'wide') {      // a wide band is not a headline range: the verdict page withholds it too
      lines.push(t(b.mode === 'around' ? 'forum.reaper.around' : 'forum.reaper', { band: b.below && b.mode !== 'around' ? reachTwin(b) : bandText(b), tol: b.tolerance }));
    }
    const p = placeBuild(ctx.styles, vm.engine && vm.engine.value, vm.index, vm.stamps.engineVersion);
    if (p.status === 'placed') lines.push(t('forum.hit', { where: thirdsText(p.thirds).toLowerCase(), n: p.n, style: lower1(p.label) }));
    if (vm.leveling && vm.leveling.status === 'computed' && vm.leveling.score) lines.push(t('forum.level', { score: Math.round(vm.leveling.score.value) }));
    lines.push(legalLine(vm.rules));
  }
  lines.push(t('forum.data', { update: vm.stamps.gameUpdate }));
  if (url) lines.push(url);
  return lines.join('\n');
}

// Clipboard write with a textarea-selection fallback. Resolves true when something was copied.
export async function copyText(text, { nav = globalThis.navigator, doc = globalThis.document } = {}) {
  try {
    if (nav && nav.clipboard && nav.clipboard.writeText) { await nav.clipboard.writeText(text); return true; }
  } catch (e) { /* fall through to the textarea */ }
  try {
    const ta = doc.createElement('textarea');
    ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
    doc.body.append(ta); ta.select();
    const ok = doc.execCommand('copy');
    ta.remove();
    return !!ok;
  } catch (e) { return false; }
}

// Share panel. ctx: {vm, tolerance, claims, origin, notice, client, store}. `client.share(id)`
// is EngineClient.share (api.js postShare); without a result id only the forum text is offered.
export function renderSharePanel(ctx) {
  const id = 'share-panel';
  const text = forumText(ctx.vm, ctx.shareLink || '', ctx);
  return h('details', { class: 'share', id },
    h('summary', { class: 'btn' }, t('share.title')),
    // An example is not a result the server keeps: there is no link and no delete code to promise.
    ctx.sample ? h('p', { class: 'note' }, t('share.example')) : ctx.notice ? h('p', { class: 'note' }, ctx.notice) : null,
    h('div', { class: 'share-actions' },
      ctx.canShare ? h('button', { type: 'button', class: 'btn', 'data-act': 'copy-link' }, t('share.copy_link')) : null,
      !ctx.canShare && ctx.shareLink ? h('button', { type: 'button', class: 'btn', 'data-act': 'copy-existing' }, t('share.copy_link')) : null,
      h('button', { type: 'button', class: 'btn', 'data-act': 'copy-forum' }, t('share.copy_forum'))),
    // The answer to a click (copied, the delete link) sits right under the buttons: on a phone the text box below is out of sight.
    h('p', { id: 'share-status', role: 'status', class: 'note' }),
    h('div', { id: 'share-delete', hidden: true }),
    h('label', { for: 'forum-text', class: 'note' }, t('share.forum_label')),
    h('textarea', { id: 'forum-text', readonly: true, rows: '6', class: 'forum-text' }, text));
}

// Behaviour of the share panel once mounted.
export function wireShare(root, ctx, doc = document) {
  const status = root.querySelector('#share-status');
  const say = (key) => { status.textContent = t(key); };
  const ta = root.querySelector('#forum-text');
  root.querySelector('[data-act="copy-forum"]').addEventListener('click', async () => {
    say((await copyText(ta.value, { doc })) ? 'share.copied' : 'share.copy_failed');
  });
  const existing = root.querySelector('[data-act="copy-existing"]');
  if (existing) existing.addEventListener('click', async () => say((await copyText(ctx.shareLink, { doc })) ? 'share.copied' : 'share.copy_failed'));
  const link = root.querySelector('[data-act="copy-link"]');
  if (link) link.addEventListener('click', async () => {
    try {
      link.disabled = true;
      const r = await ctx.client.share(ctx.resultId);
      const url = shareUrl(ctx.origin, r.url_path);
      ta.value = forumText(ctx.vm, url, ctx);
      if (r.delete_token) {
        rememberShare({ share_id: r.share_id, delete_token: r.delete_token, created: new Date().toISOString().slice(0, 10) }, ctx.store);
        const del = root.querySelector('#share-delete');
        del.hidden = false;
        del.replaceChildren(doc.createTextNode(t('share.delete_note')), doc.createTextNode(' '));
        const b = doc.createElement('button'); b.type = 'button'; b.className = 'btn'; b.textContent = t('share.copy_delete');
        b.addEventListener('click', async () => say((await copyText(deleteUrl(url, r.delete_token), { doc })) ? 'share.copied' : 'share.copy_failed'));
        del.append(b);
      }
      say((await copyText(url, { doc })) ? 'share.copied' : 'share.copy_failed');
    } catch (e) { say(e && (e.code === 'gone' || e.code === 'not_found') ? 'share.gone' : 'share.failed'); } finally { link.disabled = false; }
  });
}
