import test from 'node:test';
import assert from 'node:assert/strict';
import { createPasses, resolveSiteKey, withPass, TEST_SITE_KEY, TURNSTILE_SRC } from '../../web/src/pass.js';
import { ApiError } from '../../web/src/api.js';

const reply = (body, status = 200) => ({ ok: status < 400, status, headers: { get: () => null }, json: async () => body });

// A Turnstile double: render() answers through the callback on the next tick, like the real widget does.
function fakeTurnstile({ token = 'tok', fail = false, silent = false } = {}) {
  const api = { rendered: [], removed: [],
    render(el, opts) { api.rendered.push(opts); const id = 'w' + api.rendered.length; if (!silent) setTimeout(() => (fail ? opts['error-callback']() : opts.callback(token + api.rendered.length)), 0); return id; },
    remove(id) { api.removed.push(id); } };
  return api;
}
function setup({ now = () => 1000000, turnstile = fakeTurnstile(), siteKey = 'KEY', answers = [] } = {}) {
  const calls = [];
  const fetchImpl = async (url, init) => { calls.push({ url, init }); return answers.shift() || reply({ pass: 'PASS' + calls.length, expires: 1000 + 600, degraded: false }); };
  let loaded = 0;
  const passes = createPasses({ apiBase: 'https://api.invalid', siteKey, fetchImpl, now, getTurnstile: () => turnstile, getContainer: () => ({}), load: async () => { loaded++; } });
  return { passes, calls, turnstile, loaded: () => loaded };
}

test('site key: configured key wins, localhost gets the test key, anywhere else none', () => {
  assert.equal(resolveSiteKey({ turnstileSiteKey: 'REAL' }, 'localhost'), 'REAL');
  assert.equal(resolveSiteKey({}, 'localhost'), TEST_SITE_KEY);
  assert.equal(resolveSiteKey({ turnstileSiteKey: '' }, '127.0.0.1'), TEST_SITE_KEY);
  assert.equal(resolveSiteKey({}, 'example.invalid'), '');
  assert.match(TEST_SITE_KEY, /^1x0+AA$/);
  assert.match(TURNSTILE_SRC, /^https:\/\/challenges\.cloudflare\.com\//);
});

test('token exchange: renders the widget, posts the token to /v1/pass, removes the widget', async () => {
  const { passes, calls, turnstile } = setup();
  assert.equal(await passes.get(), 'PASS1');
  assert.equal(calls[0].url, 'https://api.invalid/v1/pass');
  assert.equal(calls[0].init.method, 'POST');
  assert.deepEqual(JSON.parse(calls[0].init.body), { token: 'tok1' });
  assert.equal(turnstile.rendered[0].sitekey, 'KEY');
  assert.equal(turnstile.rendered[0].appearance, 'interaction-only');
  assert.deepEqual(turnstile.removed, ['w1']);
});

test('the pass is reused from memory until 30 s before it expires, then renewed', async () => {
  let t = 1000000;
  const { passes, calls } = setup({ now: () => t });
  assert.equal(await passes.get(), 'PASS1');
  assert.equal(passes.valid, true);
  assert.equal(await passes.get(), 'PASS1');
  assert.equal(calls.length, 1);
  t = 1000 * 1000 + 600 * 1000 - 29000;          // 29 s before expiry: too close, ask again
  assert.equal(passes.valid, false);
  assert.equal(await passes.get(), 'PASS2');
  assert.equal(calls.length, 2);
});

test('two callers at once share one check', async () => {
  const { passes, calls, turnstile } = setup();
  const [a, b] = await Promise.all([passes.get(), passes.get()]);
  assert.equal(a, b);
  assert.equal(calls.length, 1);
  assert.equal(turnstile.rendered.length, 1);
});

test('the script loads lazily, only when Turnstile is not there yet', async () => {
  let api = null;
  let loads = 0;
  const calls = [];
  const passes = createPasses({ apiBase: 'https://api.invalid', siteKey: 'KEY', getContainer: () => ({}),
    fetchImpl: async (u, i) => { calls.push(i); return reply({ pass: 'P', expires: 4e9, degraded: true }); },
    getTurnstile: () => api, load: async () => { loads++; api = fakeTurnstile(); } });
  assert.equal(loads, 0);
  await passes.get();
  assert.equal(loads, 1);
  assert.equal(passes.degraded, true);
});

test('a blocked script, a widget error, a timeout and a missing key all read as pass_blocked', async () => {
  const blocked = (e) => e instanceof ApiError && e.code === 'pass_blocked';
  const a = createPasses({ siteKey: 'KEY', apiBase: 'https://api.invalid', getTurnstile: () => null, load: async () => { throw new ApiError('pass_blocked'); } });
  await assert.rejects(a.get(), blocked);
  await assert.rejects(setup({ turnstile: fakeTurnstile({ fail: true }) }).passes.get(), blocked);
  const slow = createPasses({ siteKey: 'KEY', apiBase: 'https://api.invalid', timeoutMs: 5, getTurnstile: () => fakeTurnstile({ silent: true }), getContainer: () => ({}) });
  await assert.rejects(slow.get(), blocked);
  await assert.rejects(setup({ siteKey: '' }).passes.get(), blocked);
});

test('siteKey "off" (a staging API without Turnstile) skips the widget', async () => {
  const { passes, calls, turnstile } = setup({ siteKey: 'off' });
  await passes.get();
  assert.deepEqual(JSON.parse(calls[0].init.body), { token: 'off' });
  assert.equal(turnstile.rendered.length, 0);
});

test('a refused token surfaces pass_required from /v1/pass', async () => {
  const { passes } = setup({ answers: [reply({ error: { code: 'pass_required', request_id: 'r' } }, 401)] });
  await assert.rejects(passes.get(), (e) => e.code === 'pass_required');
});

test('withPass retries once with a fresh pass on pass_required, and only then', async () => {
  const { passes, calls } = setup();
  const used = [];
  const out = await withPass(passes, async (pass) => { used.push(pass); if (used.length === 1) throw new ApiError('pass_required'); return 'ok'; });
  assert.equal(out, 'ok');
  assert.deepEqual(used, ['PASS1', 'PASS2']);
  assert.equal(calls.length, 2);
  await assert.rejects(withPass(passes, async () => { throw new ApiError('pass_required'); }), (e) => e.code === 'pass_required');
  await assert.rejects(withPass(passes, async () => { throw new ApiError('rate_limited'); }), (e) => e.code === 'rate_limited');
});

test('withPass does not run the check twice when the pass exchange itself is refused', async () => {
  let gets = 0;
  const passes = { get: async () => { gets++; throw new ApiError('pass_required'); }, invalidate() {} };
  await assert.rejects(withPass(passes, async () => 'never'), (e) => e.code === 'pass_required');
  assert.equal(gets, 1);
});
