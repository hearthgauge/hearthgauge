import test from 'node:test';
import assert from 'node:assert/strict';
import { parsePath, parseDeleteFragment } from '../../web/src/permalink.js';
import { getResult, deleteResult, ApiError } from '../../web/src/api.js';
import { myShares } from '../../web/src/myshares.js';
import { rememberShare, forgetShare, load } from '../../web/src/storage.js';
import { errorView, isClosed, modeBanner } from '../../web/src/errors.js';
import { setup, en } from './helpers.mjs';

setup();
const reply = (body, status = 200) => ({ ok: status < 400, status, headers: { get: () => null }, json: async () => { if (body === undefined) throw new Error('empty'); return body; } });
const memory = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }; };

test('permalink paths: /r/<id> and /s/<id>, 12 base32 characters, trailing slash allowed', () => {
  assert.equal(parsePath('/r/abcdefghijkl'), 'abcdefghijkl');
  assert.equal(parsePath('/s/abcdefghijkl/'), 'abcdefghijkl');
  assert.equal(parsePath('/r/ABCDEFGHIJKL'), 'abcdefghijkl');
  assert.equal(parsePath('/r/abcdefghij'), null);
  assert.equal(parsePath('/r/abcdefghij18'), null);        // 1 and 8 are not base32
  assert.equal(parsePath('/x/abcdefghijkl'), null);
  assert.equal(parsePath('/r/abcdefghijkl/extra'), null);
  assert.equal(parsePath(''), null);
});

test('delete code is read from the fragment only', () => {
  assert.equal(parseDeleteFragment('#delete=abc_DEF-123'), 'abc_DEF-123');
  assert.equal(parseDeleteFragment('#delete='), null);
  assert.equal(parseDeleteFragment('#other=abc'), null);
  assert.equal(parseDeleteFragment('#delete=a b'), null);
  assert.equal(parseDeleteFragment('#delete=' + 'x'.repeat(129)), null);
  assert.equal(parseDeleteFragment(''), null);
});

test('GET /v1/results/<id> and DELETE with the code in a header, never in the URL', async () => {
  const calls = [];
  const f = async (url, init) => { calls.push({ url, init }); return calls.length === 1 ? reply({ share_id: 'abcdefghijkl', report: {} }) : reply(undefined, 204); };
  const r = await getResult('abcdefghijkl', { apiBase: 'https://api.invalid', fetchImpl: f });
  assert.equal(r.share_id, 'abcdefghijkl');
  await deleteResult('abcdefghijkl', 'SECRET-CODE', { apiBase: 'https://api.invalid', fetchImpl: f });
  assert.equal(calls[0].url, 'https://api.invalid/v1/results/abcdefghijkl');
  assert.equal(calls[0].init.method, 'GET');
  assert.equal(calls[1].init.method, 'DELETE');
  assert.equal(calls[1].init.headers['X-Delete-Token'], 'SECRET-CODE');
  assert.doesNotMatch(calls[1].url, /SECRET/);
  assert.equal(calls[1].init.body, undefined);
});

test('permalink errors read as the 4.4 texts: gone, not found, wrong code, kill switch', async () => {
  const f = (code, status) => async () => reply({ error: { code, request_id: 'r' } }, status);
  for (const [code, status, text] of [['gone', 410, en['err.gone']], ['not_found', 404, en['err.not_found']], ['forbidden', 403, en['err.forbidden']]]) {
    await assert.rejects(getResult('abcdefghijkl', { apiBase: 'https://api.invalid', fetchImpl: f(code, status) }), (e) => e instanceof ApiError && errorView(e).text === text);
  }
  await assert.rejects(getResult('abcdefghijkl', { apiBase: 'https://api.invalid', fetchImpl: f('stopped', 503) }), (e) => isClosed(e.code) && errorView(e).kind === 'banner');
});

test('closed modes: read_only, stopped and unmaintained are the three that turn uploads off', () => {
  for (const m of ['read_only', 'stopped', 'unmaintained']) { assert.equal(isClosed(m), true); assert.ok(modeBanner(m)); }
  for (const m of ['busy', 'rate_limited', 'normal', 'paused']) assert.equal(isClosed(m), false);
  assert.equal(errorView({ code: 'pass_blocked' }).text, 'Verification could not load. Disable content blockers for this page and retry.');
});

test('my shared results: only well-formed entries, forgetting one keeps the others', () => {
  const store = memory();
  assert.deepEqual(myShares(store), []);
  rememberShare({ share_id: 'abcdefghijkl', delete_token: 't1', created: '2026-11-21' }, store);
  rememberShare({ share_id: 'mnopqrstuvwx', delete_token: 't2', created: '2026-11-22' }, store);
  store.setItem('shares', JSON.stringify([...JSON.parse(store.getItem('shares')), { share_id: '../etc', delete_token: 'x' }, null, { share_id: 'abcdefghijkm' }]));
  assert.deepEqual(myShares(store).map((s) => s.share_id), ['mnopqrstuvwx', 'abcdefghijkl']);
  forgetShare('mnopqrstuvwx', store);
  assert.deepEqual(myShares(store).map((s) => s.share_id), ['abcdefghijkl']);
  assert.equal(load('shares', [], { getItem() { throw new Error('blocked'); } }).length, 0);   // storage that throws is an empty list
});
