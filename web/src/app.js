import { t } from './i18n.js';
import { loadCatalogue } from './catalogue.js';
import { precheck, precheckSize } from './precheck.js';
import { loadKb, provenanceOf } from './provenance.js';
import { postReport, postCompare, getMeta, getKbStyles, setStagingToken, ApiError } from './api.js';
import { h, toDOM } from './vdom.js';
import { adaptReport, adaptCompare, adaptMeta, SchemaError } from './adapter.js';
import { loadClaims } from './claims.js';
import { compareView, renderCompare } from './compare.js';
import { errorView, levelRefusal, modeBanner, isClosed } from './errors.js';
import { loadSamples, loadSampleReport } from './samples.js';
import { bootChrome, fillStamp } from './chrome.js';
import { mountResult, setResultId } from './result.js';
import { wireTooltips } from './evidence.js';
import { createPasses, resolveSiteKey, withPass } from './pass.js';
import { waitForJob } from './transport.js';
import { renderMyShares } from './myshares.js';
import { saveTabResult, loadTabResult, dropTabResult } from './storage.js';
import { levelSection } from './answers.js';
import { engineForm } from './engine_form.js';
import { resultAddress, stepOnShow, againAction, popAction, bootAction, exampleFrom } from './steps.js';

const $ = (id) => document.getElementById(id);
let site = {};
let claims = null;
let meta = adaptMeta(null, {});
let policy = {};
let first = null;            // {id, vm, bytes, options}: the build on screen, kept in memory for compare, share and a second reading
let styles = null;           // /kb/styles.json, the library figures a build is placed among; null when it could not load
let engines = [];            // engine ids the service accepts (GET /v1/meta)
let unwire = () => {};
let unwireLevels = () => {};
let passes = null;           // pass.js manager, created once the site config is known
let running = null;          // AbortController of the analysis in flight
let ready; const whenReady = new Promise((ok) => { ready = ok; });      // an upload made while the page still loads waits for it
let closed = false;          // the service refuses new analyses (read-only, stopped, unmaintained)

const apiOpts = () => ({ apiBase: site.apiBase });

function showError(view) {
  $('error-message').textContent = view.text || '';
  $('error-fix').textContent = '';
  $('error-ref').textContent = view.reference || '';
  $('error-raw-text').textContent = view.technical || '';
  $('error-raw').hidden = !view.technical;
  $('error').hidden = false;
  $('error').scrollIntoView && $('error').scrollIntoView({ block: 'nearest' });
}
const showPlain = (message, fix) => showError({ text: message, reference: '', technical: fix || '' });

function showBanner(text) {
  $('banner').textContent = text;
  $('banner').hidden = false;
}

// Closed service: banner on top, upload zones off, samples and the method page keep working.
function closeUploads(text) {
  closed = true;
  showBanner(text);
  for (const id of ['file-input', 'compare-input']) { const el = $(id); if (el) el.disabled = true; }
  for (const id of ['dropzone', 'compare-drop']) { const el = $(id); if (el) { el.classList.add('disabled'); el.setAttribute('aria-disabled', 'true'); } }
  $('drop-prompt').textContent = t('drop.closed');
}

function busy(text) {
  $('status').textContent = text;
  $('status').classList.toggle('running', !!text);
  $('main').classList.toggle('is-busy', !!text);
  $('btn-cancel').hidden = !text;
}

// Swaps two states of the page through a same-document View Transition when the browser has one and motion is welcome.
const calm = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
// Resolves once the DOM has changed (a View Transition runs its callback later, on the next frame).
function swap(change) {
  if (typeof document.startViewTransition === 'function' && !calm()) return document.startViewTransition(change).updateCallbackDone;
  change();
  return Promise.resolve();
}
const HOME_TITLE = typeof document !== 'undefined' ? document.title : '';

async function again(fromBack = false) {
  if (fromBack !== true) dropTabResult();                      // the page's own button ends the result for this tab; the browser's Back keeps it for Forward
  if (againAction(history.state, fromBack) === 'back') { history.back(); return; }        // popstate brings the start page back
  await swap(() => {
    unwire(); first = null;
    $('result').hidden = true; $('main').classList.remove('showing-result');
    $('compare-body').replaceChildren(); $('compare-zone').hidden = true;
    fillStamp(site, '');
    document.title = HOME_TITLE;
  });
  window.scrollTo(0, 0);
  $('file-input').focus();
}

function fail(e) {
  busy('');
  if (e && e.name === 'AbortError') { $('status').textContent = t('drop.cancelled'); return; }
  if (e instanceof ApiError && e.code === 'stub') return showPlain(t('drop.stub'));
  if (e instanceof SchemaError) return showPlain(t('err.schema'));
  const view = errorView(e instanceof ApiError ? e : { code: 'network' });
  if (view.kind === 'banner') { closeUploads(view.text); return; }
  showError(view);
}

function context() {
  return { tolerance: meta.skullTolerance, calibratedOnUpdate: meta.calibratedOnUpdate, claims, today: new Date(), methodHref: site.methodPath };
}

// Author, link and dates come from the static KB index, matched on the build's name, race and class levels in the
// browser: the pasted build goes nowhere for this. Any failure leaves the "not found in our index" line.
async function withProvenance(vm) {
  const kb = await loadKb({ base: site.kbBase || undefined });
  vm.provenance = provenanceOf(vm.build, kb);
  return vm;
}

async function showReport(rawReport, resultId, sample = false, source = null, restored = false) {
  const vm = await withProvenance(adaptReport(rawReport));
  if (!styles) styles = await getKbStyles({ base: site.kbBase || undefined }).catch(() => null);
  const wantsLevels = !!(source && vm.leveling && vm.leveling.status === 'not_requested' && vm.role && LEVELED.has(vm.role.value));
  if (wantsLevels) vm.leveling.status = 'pending';
  // Back from a reload: the file is gone, so the second request cannot be made again. Say it instead of showing "no estimate".
  if (restored && vm.leveling && vm.leveling.status === 'not_requested' && vm.role && LEVELED.has(vm.role.value)) vm.leveling = { status: 'failed', retry: false, why: t('level.restore') };
  first = { id: resultId || null, vm, bytes: source && source.bytes, options: (source && source.options) || {}, at: restored ? restored : Date.now() };
  if (!restored) { if (sample) dropTabResult(); else saveTabResult({ at: first.at, id: first.id, report: rawReport }); }   // this tab only (sessionStorage), never in the address
  await swap(() => {
    unwire();
    const root = $('result-body');
    ({ unwire } = mountResult(root, vm, { ...context(), site, policy, origin: location.origin, apiBase: site.apiBase, resultId,
      styles, engineNode: source && vm.engine ? engineForm({ engines, current: vm.engine.value, onPick: readAs }) : null,
      onCompare: resultId ? openCompare : null, onAgain: again, sample: !!sample, debug: new URLSearchParams(location.search).has('debug-unlabelled') }));
    $('compare-body').replaceChildren();
    $('compare-zone').hidden = true;
    $('main').classList.add('showing-result');
    $('result').hidden = false;
    fillStamp(site, vm.stamps.refreshedOn);
    document.title = `${(vm.build.name || t('verdict.unnamed')).slice(0, 60)} | ${site.name || 'Hearthgauge'}`;
  });
  window.scrollTo(0, 0);
  const title = $('verdict-title');
  if (title) title.focus({ preventScroll: true });
  if (wantsLevels) loadLevels(first);
  // The result is a step of its own: Back returns to the start page instead of leaving the site. An example can be bookmarked; an upload cannot.
  if (restored || stepOnShow(history.state) === 'replace') history.replaceState({ result: true }, '', resultAddress(sample)); else history.pushState({ result: true }, '', resultAddress(sample));
}

// Leveling is a second request on the same upload (docs/api.md): the first answer is on screen while it runs. Its answer replaces the whole
// report of `mine` (a new id, so a share holds the leveling too) but only the leveling section is redrawn. A failure says so and keeps the rest.
const LEVELED = new Set(['melee', 'caster']);
async function loadLevels(mine) {
  let block = { status: 'failed' };
  try {
    const out = await viaService((pass, signal) => postReport(mine.bytes, { ...apiOpts(), pass, signal, options: { ...mine.options, leveling: 'on' } }), false);
    if (first !== mine) return;                                // another build is on screen by now
    block = adaptReport(out.report).leveling || block;
    mine.id = out.id || mine.id;
    setResultId(mine.id);
    saveTabResult({ at: mine.at, id: mine.id, report: out.report });     // the stored copy gets its level-by-level view too
  } catch (e) {
    if (first !== mine) return;
    block = { status: 'failed', ...levelRefusal(e) };
  }
  mine.vm.leveling = block;
  const old = $('level-answer');
  if (old) { const next = toDOM(levelSection(mine.vm, { onRetryLevels: () => { if (first !== mine) return; mine.vm.leveling = { status: 'pending' }; $('level-answer').replaceWith(toDOM(levelSection(mine.vm))); loadLevels(mine); } })); old.replaceWith(next); unwireLevels(); unwireLevels = wireTooltips(next); }
}

// The same file read as another kind of build: the person knows better than the guess made from the file.
async function readAs(engine) {
  const mine = first;
  if (!mine || !mine.bytes || closed) return;
  const options = engine ? { engine } : {};
  try {
    busy(t('job.running'));
    const out = await viaService((pass, signal) => postReport(mine.bytes, { ...apiOpts(), pass, signal, options }));
    busy('');
    await showReport(out.report, out.id, false, { bytes: mine.bytes, options });
  } catch (e) { fail(e); }
}

// One request that may be a job: asks for a pass (retrying once on a refused one), posts, then polls while the
// service says queued or running. Progress goes to the status line; the Cancel button aborts everything.
async function viaService(post, loud = true) {
  const ctl = new AbortController();
  if (loud) running = ctl;
  try {
    const firstAnswer = await withPass(passes, (pass) => post(pass, ctl.signal));
    return await waitForJob(firstAnswer, { ...apiOpts(), signal: ctl.signal, onProgress: (p) =>
      loud && busy(p.position > 0 ? t('job.queued', { n: p.position }) : t('job.running')) });
  } finally { if (running === ctl) running = null; }
}

async function analyse(file) {
  if (!passes) { busy(t('drop.reading')); await whenReady; }
  $('error').hidden = true;
  const early = precheckSize(file.name, file.size);
  if (early) { busy(''); showPlain(t(early.key), t(early.key + '.fix')); return null; }
  busy(t('drop.reading'));
  const bytes = new Uint8Array(await file.arrayBuffer());
  const bad = precheck(file.name, bytes);
  if (bad) { busy(''); showPlain(t(bad.key), t(bad.key + '.fix')); return null; }
  if (!passes.valid) busy(t('pass.checking'));
  const out = await viaService((pass, signal) => { busy(t('drop.sending')); return postReport(bytes, { ...apiOpts(), pass, signal }); });
  busy('');
  return { ...out, bytes };
}

async function handleFile(file) {
  if (closed) return;
  $('result').hidden = true;
  try {
    const out = await analyse(file);
    if (out) await showReport(out.report, out.id, false, { bytes: out.bytes, options: {} });
  } catch (e) { fail(e); }
}

function openCompare() {
  $('compare-zone').hidden = false;
  $('compare-input').focus();
}

async function handleCompare(file) {
  if (closed) return;
  $('error').hidden = true;
  try {
    const out = await analyse(file);
    if (!out) return;
    const second = adaptReport(out.report);
    const done = await viaService((pass, signal) => postCompare(first.id, out.id, { ...apiOpts(), pass, signal }));
    busy('');
    const cmp = adaptCompare(done.comparison || done);
    const view = compareView(cmp, { a: first.vm.build.name, b: second.build.name }, meta.skullTolerance);
    $('compare-body').replaceChildren(toDOM(renderCompare(view)));
    $('compare-zone').hidden = true;
    const title = $('compare-title');
    if (title) title.focus();
  } catch (e) { fail(e); }
}

function wireDrop(zoneId, inputId, handler) {
  const zone = $(zoneId);
  $(inputId).addEventListener('change', (e) => { const f = e.target.files[0]; if (f) handler(f); e.target.value = ''; });
  for (const ev of ['dragenter', 'dragover']) zone.addEventListener(ev, (e) => { e.preventDefault(); if (!closed) zone.classList.add('over'); });
  for (const ev of ['dragleave', 'drop']) zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove('over'); });
  zone.addEventListener('drop', (e) => { const f = e.dataTransfer && e.dataTransfer.files[0]; if (f) handler(f); });
}

// The result this tab holds, shown again (reload, Forward, the same address). The entry is dropped when it cannot be read any more.
async function restoreResult(entry) {
  try { await showReport(entry.report, entry.id, false, null, entry.at); } catch (e) {
    dropTabResult();
    history.replaceState(null, '', '/');
    showPlain(t('result.gone'));
  }
}

async function setupSamples() {
  const list = await loadSamples().catch(() => []);
  if (!list.length) { $('samples').hidden = true; return; }
  // The two halves of a what-if pair open through the pair's own button, not as samples of their own.
  const members = new Set(list.flatMap((s) => (s.pair ? [s.pair.a, s.pair.b] : [])));
  const shown = list.filter((s) => !members.has(s.id));
  const open = (s) => async () => {
    try {
      await showReport(await loadSampleReport(s), null, s.id);
      if (s.compare && s.pair) {
        const other = list.find((x) => x.id === s.pair.b);
        const cmp = adaptCompare(await loadSampleReport({ report: s.compare }));
        const second = adaptReport(await loadSampleReport(other));
        $('compare-body').replaceChildren(toDOM(renderCompare(compareView(cmp, { a: first.vm.build.name, b: second.build.name }, meta.skullTolerance))));
        const ct = $('compare-title');
        if (ct) { ct.scrollIntoView({ block: 'start', behavior: calm() ? 'auto' : 'smooth' }); ct.focus({ preventScroll: true }); }
      }
    } catch (e) { fail(e); }
  };
  // Single builds are the list; a what-if pair is one quieter line under it (it shows the compare feature).
  const single = shown.filter((s) => !s.pair);
  const pairs = shown.filter((s) => s.pair);
  $('sample-list').replaceChildren(...single.map((s) => toDOM(h('li', null,
    h('button', { type: 'button', class: 'btn', 'data-sample': s.id, onclick: open(s) }, s.label)))));
  if (pairs.length) {
    $('sample-pair').replaceChildren(...pairs.map((s) => toDOM(h('button', { type: 'button', class: 'btn btn-quiet', 'data-sample': s.id, onclick: open(s) }, t('samples.whatif')))));
    $('sample-pair').hidden = false;
  }
  $('samples').hidden = false;
  const link = $('example-link');
  if (link && (single[0] || shown[0])) link.addEventListener('click', (e) => { e.preventDefault(); open(single[0] || shown[0])(); });
  const direct = exampleFrom(location.search, shown);
  if (direct) { history.replaceState(null, '', '/'); await open(direct)(); }
}

async function main() {
  wireDrop('dropzone', 'file-input', handleFile);
  wireDrop('compare-drop', 'compare-input', handleCompare);
  const tab = loadTabResult();                                                           // a reload (or the address /#result typed again) shows the result again when this tab still holds it
  const boot0 = bootAction(history.state, location.hash, tab.status === 'ok');
  if (boot0 === 'forget') history.replaceState(null, '', '/');
  addEventListener('popstate', () => {
    const tab = loadTabResult();
    const todo = popAction(history.state, !$('result').hidden, tab.status === 'ok', location.hash);
    if (todo === 'home') again(true);
    else if (todo === 'restore') restoreResult(tab.entry);
    else if (todo === 'forget') { history.replaceState(null, '', '/'); if (tab.status === 'gone') showPlain(t('result.gone')); }
  });
  $('btn-cancel').addEventListener('click', () => { if (running) running.abort(); });
  const boot = await bootChrome();
  if (!boot.ok) {
    $('status').textContent = boot.why === 'dictionary' ? 'The page could not load its text. Reload to try again.' : t('error.generic');
    if (boot.why === 'dictionary') return;
  }
  site = boot.site;
  const find = $('find-input');
  if (find) find.placeholder = t('home.find.label');
  setStagingToken(site.stagingToken);
  policy = boot.policy;
  passes = createPasses({ apiBase: site.apiBase, siteKey: resolveSiteKey(site, location.hostname) });
  meta = adaptMeta(null, site.fallbacks || {});
  try { claims = await loadClaims(); } catch (e) { showPlain(t('error.generic'), ''); }
  await loadCatalogue().catch(() => {});
  setupSamples();
  renderMyShares($('my-shares'), { site, apiBase: site.apiBase });
  ready();
  if (site.apiBase) {
    try { const raw = await getMeta(apiOpts()); meta = adaptMeta(raw, site.fallbacks || {}); engines = Array.isArray(raw && raw.engines) ? raw.engines : []; } catch (e) {
      // A stopped service answers every route with the banner code; anything else leaves the constants in place.
      if (e instanceof ApiError && isClosed(e.code)) closeUploads(errorView(e).text);
    }
    const text = modeBanner(meta.mode);
    if (text) { if (isClosed(meta.mode)) closeUploads(text); else showBanner(text); }
  }
  if (boot0 === 'restore') await restoreResult(tab.entry);
  else if (boot0 === 'forget' && tab.status === 'gone') showPlain(t('result.gone'));
}
main();
