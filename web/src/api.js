// Gateway client, contract of 03-api.md section 5.1. Stubbed: with no apiBase
// configured nothing leaves the browser.
//   POST /v1/report   body = raw bytes, Content-Type application/octet-stream,
//                     headers X-Pass (from POST /v1/pass), optional X-Options.
//   200 {id, report, versions} | 202 {job, state, poll_after_ms} -> GET /v1/jobs/<job>
//   POST /v1/compare  {a, b} result ids -> comparison JSON
//   POST /v1/share    {id} -> {share_id, url_path, delete_token}
//   POST /v1/pass     {token} -> {pass, expires, degraded}   (Turnstile token exchange, see pass.js)
//   GET  /v1/jobs/<job>        -> {state: queued|running, position, poll_after_ms} | {state: done, ...payload} | {state: error, error}
//   GET  /v1/results/<share_id>   -> {share_id, report, versions, created}   (permalink read)
//   DELETE /v1/results/<share_id> header X-Delete-Token -> 204
//   GET  /v1/meta     -> {skull_tolerance, calibrated_on_update, claims_state, mode, ...}
//   Static KB export (same origin, no token, no Turnstile, no gateway route): GET /kb/index.json, /kb/meta.json, /kb/builds/<id>.json
//   errors: {"error":{"code","message","fix","request_id","reason?"}}
export class ApiError extends Error {
  constructor(code, message, fix, extra = {}) {
    super(message);
    this.code = code; this.fix = fix; Object.assign(this, extra);
  }
}

// Preview builds only: config/site.json `stagingToken` is sent as X-Staging-Token (a staging gateway answers 404 without it).
let stagingToken = '';
export function setStagingToken(v) { stagingToken = String(v || ''); }

export async function call(path, { apiBase = '', method = 'POST', headers = {}, body, signal, fetchImpl = globalThis.fetch } = {}) {
  if (!apiBase) throw new ApiError('stub', null, null);
  let res;
  try {
    res = await fetchImpl(apiBase + path, { method, headers: stagingToken ? { ...headers, 'X-Staging-Token': stagingToken } : headers, body, signal, referrerPolicy: 'no-referrer', credentials: 'omit' });
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;               // a cancel is not a failure
    throw new ApiError('network', null, null);                // offline, blocked by CORS, DNS: one state
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = data.error || {};
    throw new ApiError(e.code || 'internal_error', e.message, e.fix, {
      request_id: e.request_id || res.headers.get('X-Request-Id') || '', reason: e.reason,
      status: res.status, retryAfter: Number(res.headers.get('Retry-After')) || 0,
    });
  }
  return data;
}

const JSON_HEADERS = (pass) => ({ 'Content-Type': 'application/json', 'X-Pass': pass });

// options: {engine, leveling: 'on'} of docs/api.md; sent as X-Options only when there is something to say.
export function postReport(bytes, { apiBase = '', pass = '', fetchImpl, signal, options } = {}) {
  const extra = options && Object.keys(options).length ? { 'X-Options': JSON.stringify(options) } : {};
  return call('/v1/report', { apiBase, fetchImpl, signal, headers: { 'Content-Type': 'application/octet-stream', 'X-Pass': pass, ...extra }, body: bytes });
}
// The workbench (docs/bench.md): one request line, a line break, the file bytes.
export function postBench(body, { apiBase = '', pass = '', fetchImpl, signal } = {}) {
  return call('/v1/bench', { apiBase, fetchImpl, signal, headers: { 'Content-Type': 'application/octet-stream', 'X-Pass': pass }, body });
}
export function postCompare(a, b, { apiBase = '', pass = '', fetchImpl, signal } = {}) {
  return call('/v1/compare', { apiBase, fetchImpl, signal, headers: JSON_HEADERS(pass), body: JSON.stringify({ a, b }) });
}
export function postShare(id, { apiBase = '', pass = '', fetchImpl } = {}) {
  return call('/v1/share', { apiBase, fetchImpl, headers: JSON_HEADERS(pass), body: JSON.stringify({ id }) });
}
export function getMeta({ apiBase = '', fetchImpl } = {}) {
  return call('/v1/meta', { apiBase, fetchImpl, method: 'GET' });
}
export function postPass(token, { apiBase = '', fetchImpl, signal } = {}) {
  return call('/v1/pass', { apiBase, fetchImpl, signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token }) });
}
// A short link of the workbench: {w}. id: 10 characters of the gateway's alphabet.
export function getLink(id, { apiBase = '', fetchImpl, signal } = {}) {
  return call('/v1/links/' + encodeURIComponent(id), { apiBase, fetchImpl, signal, method: 'GET' });
}
export function postLink(w, { apiBase = '', pass = '', fetchImpl } = {}) {
  return call('/v1/links', { apiBase, fetchImpl, headers: JSON_HEADERS(pass), body: JSON.stringify({ v: 1, w }) });
}
export function deleteLink(id, token, { apiBase = '', fetchImpl } = {}) {
  return call('/v1/links/' + encodeURIComponent(id), { apiBase, fetchImpl, method: 'DELETE', headers: { 'X-Delete-Token': token } });
}
export function getJob(job, { apiBase = '', fetchImpl, signal } = {}) {
  return call('/v1/jobs/' + encodeURIComponent(job), { apiBase, fetchImpl, signal, method: 'GET' });
}
export function getResult(shareId, { apiBase = '', fetchImpl, signal } = {}) {
  return call('/v1/results/' + encodeURIComponent(shareId), { apiBase, fetchImpl, signal, method: 'GET' });
}
// The delete code travels in a header, never in the URL or the page.
export function deleteResult(shareId, token, { apiBase = '', fetchImpl, signal } = {}) {
  return call('/v1/results/' + encodeURIComponent(shareId), { apiBase, fetchImpl, signal, method: 'DELETE', headers: { 'X-Delete-Token': token } });
}

// Player answers and reports (docs/api.md). No route ever returns an answer: only the id and its delete code come back.
export function postAnswer(body, { apiBase = '', pass = '', fetchImpl } = {}) {
  return call('/v1/answers', { apiBase, fetchImpl, headers: JSON_HEADERS(pass), body: JSON.stringify(body) });
}
export function deleteAnswer(id, code, { apiBase = '', fetchImpl } = {}) {
  return call('/v1/answers/' + encodeURIComponent(id), { apiBase, fetchImpl, method: 'DELETE', headers: { 'X-Delete-Token': code } });
}

// Public KB export (kb-public.schema.json of the maintainers' contracts). Static files of the same origin, written by
// tools/kb_public.py: no API base, no pass, no staging token. `base` is config/site.json `kbBase` (default /kb).
// A missing file is an ApiError('not_found'); a network failure is ApiError('network').
async function getStatic(path, { base = '/kb', fetchImpl = globalThis.fetch, signal } = {}) {
  let res;
  try {
    res = await fetchImpl(base + path, { method: 'GET', signal, referrerPolicy: 'no-referrer', credentials: 'omit' });
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    throw new ApiError('network', null, null);
  }
  if (!res.ok) throw new ApiError(res.status === 404 ? 'not_found' : 'internal_error', null, null, { status: res.status });
  try { return await res.json(); } catch (e) { throw new ApiError('internal_error', null, null, { status: res.status }); }
}
export function getKbIndex(opts) { return getStatic('/index.json', opts); }
// Figures of the library builds, per style (placement.js).
export function getKbStyles(opts) { return getStatic('/styles.json', opts); }
// Forum threads (about 1 MB before compression: loaded when their tab opens) and community documents: our summaries and links.
export function getKbThreads(opts) { return getStatic('/threads.json', opts); }
export function getKbDocuments(opts) { return getStatic('/documents.json', opts); }
export function getKbMeta(opts) { return getStatic('/meta.json', opts); }
// id: the 8 hex characters of a build; anything else is refused before any request.
export function getKbBuild(id, opts) {
  if (!/^[0-9a-f]{8}$/.test(String(id))) return Promise.reject(new ApiError('not_found', null, null));
  return getStatic('/builds/' + id + '.json', opts);
}
