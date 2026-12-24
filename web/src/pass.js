// Verification pass (FRONTEND-5). Before the first upload the page runs a Cloudflare Turnstile check, trades its
// token for a signed pass at POST /v1/pass, and sends the pass as X-Pass. The pass lives in memory only: a
// reload asks again. Turnstile is the one third-party script and is loaded here, lazily, on the first need.
import { ApiError, postPass } from './api.js';

export const TURNSTILE_SRC = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
// Cloudflare's documented dummy site key that always passes. Used on localhost only, never in a deployed build.
export const TEST_SITE_KEY = '1x00000000000000000000AA';
export const TOKEN_TIMEOUT_MS = 90000;
const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]']);
const EXPIRY_MARGIN_MS = 30000;

// config/site.json `turnstileSiteKey`: the public key, "off" for a staging API that skips Turnstile, or empty.
// Empty works on localhost (test key) and nowhere else.
export function resolveSiteKey(site, hostname) {
  const key = site && site.turnstileSiteKey;
  if (key) return key;
  return LOCAL_HOSTS.has(hostname) ? TEST_SITE_KEY : '';
}

export const blocked = () => new ApiError('pass_blocked', null, null);

export function loadScript(src, doc = globalThis.document) {
  return new Promise((resolve, reject) => {
    const el = doc.createElement('script');
    el.src = src; el.async = true; el.defer = true;
    el.addEventListener('load', () => resolve());
    el.addEventListener('error', () => reject(blocked()));
    doc.head.append(el);
  });
}

// opts: {apiBase, siteKey, fetchImpl, now, getContainer(), getTurnstile(), load(), timeoutMs, onPass()}
export function createPasses(opts = {}) {
  const {
    apiBase = '', siteKey = '', fetchImpl, now = Date.now, timeoutMs = TOKEN_TIMEOUT_MS,
    getContainer = () => globalThis.document.getElementById('pass-box'),
    getTurnstile = () => globalThis.turnstile,
    load = () => loadScript(TURNSTILE_SRC), onPass = () => {},
  } = opts;
  let current = null;       // {pass, expiresAt (ms), degraded}
  let pending = null;

  async function token() {
    if (siteKey === 'off') return 'off';
    if (!siteKey) throw blocked();
    if (!getTurnstile()) await load();
    const api = getTurnstile();
    if (!api) throw blocked();
    return new Promise((resolve, reject) => {
      let id = null;
      let timer = null;
      const finish = (fn, v) => { clearTimeout(timer); try { if (id !== null) api.remove(id); } catch (e) { /* widget already gone */ } fn(v); };
      timer = setTimeout(() => finish(reject, blocked()), timeoutMs);
      try {
        id = api.render(getContainer(), {
          sitekey: siteKey, appearance: 'interaction-only', theme: 'auto',
          callback: (tok) => finish(resolve, tok),
          'error-callback': () => finish(reject, blocked()),
          'timeout-callback': () => finish(reject, blocked()),
        });
      } catch (e) { finish(reject, blocked()); }
    });
  }

  async function fresh() {
    const r = await postPass(await token(), { apiBase, fetchImpl });
    if (!r || typeof r.pass !== 'string') throw new ApiError('internal_error', null, null);
    current = { pass: r.pass, expiresAt: Number(r.expires) * 1000, degraded: !!r.degraded };
    onPass();
    return current.pass;
  }

  return {
    // The pass string, from memory while it is valid for another 30 s, else a new check. One check at a time.
    get() {
      if (current && now() < current.expiresAt - EXPIRY_MARGIN_MS) return Promise.resolve(current.pass);
      if (!pending) pending = fresh().finally(() => { pending = null; });
      return pending;
    },
    invalidate() { current = null; },
    get valid() { return !!(current && now() < current.expiresAt - EXPIRY_MARGIN_MS); },
    get degraded() { return !!(current && current.degraded); },
  };
}

// Runs call(pass); on pass_required (expired or refused pass) asks for a new pass and retries once.
export async function withPass(passes, call) {
  const pass = await passes.get();      // a refused check here is final: no second widget run
  try {
    return await call(pass);
  } catch (e) {
    if (!(e instanceof ApiError) || e.code !== 'pass_required') throw e;
    passes.invalidate();
    return call(await passes.get());
  }
}
