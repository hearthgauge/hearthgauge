// Permalink page (FRONTEND-10): /r/<share_id> (also /s/<share_id>) shows a shared result read-only. It reads
// GET /v1/results/<share_id>, renders the same verdict as the app, and offers the delete flow when the link
// carries a delete code in its fragment (#delete=<code>). The code is read once, removed from the address bar
// at once, kept in a closure, sent as a header, and never put in the page.
import { t } from './i18n.js';
import { h, toDOM } from './vdom.js';
import { loadCatalogue } from './catalogue.js';
import { adaptReport, adaptMeta, SchemaError } from './adapter.js';
import { loadClaims } from './claims.js';
import { getResult, getMeta, getKbStyles, deleteResult, setStagingToken, ApiError } from './api.js';
import { errorView, modeBanner } from './errors.js';
import { bootChrome, fillStamp } from './chrome.js';
import { mountResult } from './result.js';
import { loadKb, provenanceOf } from './provenance.js';
import { forgetShare } from './storage.js';

const $ = (id) => document.getElementById(id);
const PATH = /^\/(?:r|s)\/([a-z2-7]{12})\/?$/i;
const FRAGMENT = /^#delete=([A-Za-z0-9_-]{1,128})$/;

export function parsePath(pathname) {
  const m = PATH.exec(pathname || '');
  return m ? m[1].toLowerCase() : null;
}
export function parseDeleteFragment(hash) {
  const m = FRAGMENT.exec(hash || '');
  return m ? m[1] : null;
}

function showError(view) {
  $('result-body').replaceChildren();
  $('status').textContent = '';
  $('error-message').textContent = view.text || '';
  $('error-ref').textContent = view.reference || '';
  $('error-raw-text').textContent = view.technical || '';
  $('error-raw').hidden = !view.technical;
  $('error').hidden = false;
  $('analyse').hidden = false;
}

const failView = (e) => errorView(e instanceof ApiError ? e : (e instanceof SchemaError ? { code: 'bad_request' } : { code: 'network' }));

// The delete zone. `token` stays in this closure: not in the DOM, not in a URL, not in storage.
function mountDelete(zone, shareId, token, apiBase) {
  const status = $('status');
  const draw = (confirming) => {
    zone.replaceChildren(toDOM(h('div', { class: 'card', id: 'delete-card', tabindex: '-1' },
      h('p', null, t('delete.prompt')),
      confirming
        ? h('div', { class: 'actions' },
          h('button', { type: 'button', class: 'btn', id: 'btn-delete-yes' }, t('delete.confirm')),
          h('button', { type: 'button', class: 'btn', id: 'btn-delete-no' }, t('delete.cancel')))
        : h('button', { type: 'button', class: 'btn', id: 'btn-delete' }, t('delete.button')))));
    const on = (id, fn) => { const el = zone.querySelector(id); if (el) el.addEventListener('click', fn); };
    on('#btn-delete', () => { draw(true); zone.querySelector('#btn-delete-no').focus(); });
    on('#btn-delete-no', () => { draw(false); zone.querySelector('#btn-delete').focus(); });
    on('#btn-delete-yes', go);
  };
  const go = async () => {
    zone.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    status.textContent = t('delete.working');
    try {
      await deleteResult(shareId, token, { apiBase });
      forgetShare(shareId);
      $('computed').replaceChildren();
      zone.replaceChildren();
      $('result-body').replaceChildren();
      status.textContent = t('delete.done');
    } catch (e) {
      status.textContent = '';
      draw(false);
      const v = failView(e);
      $('error-message').textContent = e instanceof ApiError && e.code === 'forbidden' ? v.text : t('delete.failed') + ' ' + v.text;
      $('error-ref').textContent = v.reference;
      $('error-raw').hidden = true;
      $('error').hidden = false;
    }
  };
  draw(false);
}

async function main() {
  // Read the delete code and remove it from the address bar before anything else runs.
  const token = parseDeleteFragment(location.hash);
  if (location.hash) history.replaceState(null, '', location.pathname + location.search);
  const boot = await bootChrome();
  const site = boot.site;
  if (!boot.ok) { $('status').textContent = 'The page could not load its text. Reload to try again.'; return; }
  const shareId = parsePath(location.pathname);
  if (!shareId) return showError(errorView({ code: 'not_found' }));
  const apiBase = site.apiBase;
  setStagingToken(site.stagingToken);
  if (!apiBase) return showError({ text: t('drop.stub') });
  $('status').textContent = t('permalink.loading');
  let res;
  let vm;
  try {
    res = await getResult(shareId, { apiBase });
    vm = adaptReport(res.report);
  } catch (e) { return showError(failView(e)); }
  let meta = adaptMeta(null, site.fallbacks || {});
  try { meta = adaptMeta(await getMeta({ apiBase }), site.fallbacks || {}); } catch (e) { /* constants stay */ }
  let claims = null;
  try { claims = await loadClaims(); } catch (e) { /* the caveat is left out */ }
  await loadCatalogue().catch(() => {});
  // Author, link and dates come from the static KB index, matched in the browser; a failure leaves the "not found" line.
  try { vm.provenance = provenanceOf(vm.build, await loadKb({ base: site.kbBase || undefined })); } catch (e) { /* the safe default stays */ }
  const banner = modeBanner(meta.mode);
  if (banner) { $('banner').textContent = banner; $('banner').hidden = false; }
  const styles = await getKbStyles({ base: site.kbBase || undefined }).catch(() => null);
  mountResult($('result-body'), vm, { styles, tolerance: meta.skullTolerance, calibratedOnUpdate: meta.calibratedOnUpdate, claims, methodHref: site.methodPath,
    site, policy: boot.policy, origin: location.origin, apiBase, resultId: null, shareId, againHref: '/' });
  const v = res.versions || {};
  const lines = [t('permalink.computed', { engine: String(v.engine_version || vm.stamps.engineVersion).slice(0, 8), data: vm.stamps.gameUpdate })];
  if (meta.releaseId && v.release_id && meta.releaseId !== v.release_id) lines.push(t('permalink.older', { update: vm.stamps.gameUpdate }));
  $('computed').replaceChildren(...lines.map((l) => toDOM(h('p', { class: 'note' }, l))));
  document.title = `${t('permalink.title')} | ${site.name}`;
  fillStamp(site, vm.stamps.refreshedOn);
  $('status').textContent = '';
  // A delete link opens on its question, above the report, and focus goes there; a plain link opens on the result.
  if (token) { mountDelete($('delete-zone'), shareId, token, apiBase); const card = $('delete-card'); if (card) { card.focus(); return; } }
  const title = $('verdict-title');
  if (title) title.focus();
}
if (typeof document !== 'undefined' && document.getElementById('result-body')) main();
