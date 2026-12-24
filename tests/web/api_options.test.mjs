// The client of the report route (web/src/api.js): the options of docs/api.md travel in X-Options, only when there is something to say;
// the static library files (styles, threads, documents, builds) are read with no pass, no token, no credentials and no referrer.
import test from 'node:test';
import assert from 'node:assert/strict';
import { postReport, getKbStyles, getKbThreads, getKbDocuments, getKbMeta, getKbBuild, ApiError } from '../../web/src/api.js';

const ok = (body = {}) => ({ ok: true, status: 200, headers: { get: () => null }, json: async () => body });
const spy = (res = ok()) => { const calls = []; const f = async (url, init) => { calls.push({ url: String(url), init }); return typeof res === 'function' ? res(url) : res; }; f.calls = calls; return f; };
const bytes = new Uint8Array([60, 63]);

test('no options, empty options or none given: no X-Options header at all', async () => {
  for (const options of [undefined, null, {}]) {
    const f = spy();
    await postReport(bytes, { apiBase: 'https://a.invalid', pass: 'p', fetchImpl: f, options });
    assert.equal(f.calls[0].init.headers['X-Options'], undefined, JSON.stringify(options));
    assert.equal(f.calls[0].init.headers['X-Pass'], 'p');
    assert.equal(f.calls[0].init.headers['Content-Type'], 'application/octet-stream');
  }
});

test('the options go as one JSON header: the engine the visitor picked, and leveling on for the second request', async () => {
  const f = spy();
  await postReport(bytes, { apiBase: 'https://a.invalid', pass: 'p', fetchImpl: f, options: { engine: 'melee-thf' } });
  await postReport(bytes, { apiBase: 'https://a.invalid', pass: 'p', fetchImpl: f, options: { engine: 'melee-thf', leveling: 'on' } });
  assert.deepEqual(JSON.parse(f.calls[0].init.headers['X-Options']), { engine: 'melee-thf' });
  assert.deepEqual(JSON.parse(f.calls[1].init.headers['X-Options']), { engine: 'melee-thf', leveling: 'on' });
  assert.equal(f.calls[1].url, 'https://a.invalid/v1/report');
  assert.equal(f.calls[1].init.method, 'POST');
  assert.equal(f.calls[1].init.body, bytes);
  assert.equal(f.calls[1].init.credentials, 'omit');
  assert.equal(f.calls[1].init.referrerPolicy, 'no-referrer');
});

test('an option value is data: it travels inside the JSON, never splits the header', async () => {
  const f = spy();
  await postReport(bytes, { apiBase: 'https://a.invalid', fetchImpl: f, options: { engine: 'x"\r\nX-Evil: 1' } });
  const header = f.calls[0].init.headers['X-Options'];
  assert.ok(!/[\r\n]/.test(header));
  assert.equal(JSON.parse(header).engine, 'x"\r\nX-Evil: 1');
});

test('without an API base nothing leaves the browser, options or not', async () => {
  const f = spy();
  await assert.rejects(postReport(bytes, { fetchImpl: f, options: { leveling: 'on' } }), (e) => e instanceof ApiError && e.code === 'stub');
  assert.equal(f.calls.length, 0);
});

test('the library files are static: the right path, no header, no credentials, no referrer', async () => {
  const f = spy();
  await getKbStyles({ fetchImpl: f });
  await getKbThreads({ fetchImpl: f });
  await getKbDocuments({ fetchImpl: f });
  await getKbMeta({ fetchImpl: f });
  await getKbBuild('0a1b2c3d', { fetchImpl: f });
  assert.deepEqual(f.calls.map((c) => c.url), ['/kb/styles.json', '/kb/threads.json', '/kb/documents.json', '/kb/meta.json', '/kb/builds/0a1b2c3d.json']);
  for (const c of f.calls) {
    assert.equal(c.init.method, 'GET');
    assert.equal(c.init.credentials, 'omit');
    assert.equal(c.init.referrerPolicy, 'no-referrer');
    assert.equal(c.init.headers, undefined);
  }
  await getKbStyles({ base: '/other', fetchImpl: f });
  assert.equal(f.calls.at(-1).url, '/other/styles.json');
});

test('a missing library file is not_found, a broken one internal_error, a network failure network; a cancel stays a cancel', async () => {
  await assert.rejects(getKbStyles({ fetchImpl: spy({ ok: false, status: 404, json: async () => ({}) }) }), (e) => e.code === 'not_found');
  await assert.rejects(getKbThreads({ fetchImpl: spy({ ok: false, status: 500, json: async () => ({}) }) }), (e) => e.code === 'internal_error' && e.status === 500);
  await assert.rejects(getKbDocuments({ fetchImpl: spy({ ok: true, status: 200, json: async () => { throw new SyntaxError('bad json'); } }) }), (e) => e.code === 'internal_error');
  await assert.rejects(getKbStyles({ fetchImpl: async () => { throw new TypeError('offline'); } }), (e) => e.code === 'network');
  const abort = Object.assign(new Error('x'), { name: 'AbortError' });
  await assert.rejects(getKbStyles({ fetchImpl: async () => { throw abort; } }), (e) => e.name === 'AbortError');
});

test('a build id that is not 8 lower-case hex characters is refused before any request', async () => {
  const f = spy();
  for (const bad of ['../styles', '0A1B2C3D', '0a1b2c3', '0a1b2c3d9', '0a1b2c3d/../x', '0a1b2c3d.json', '', null, undefined]) {
    await assert.rejects(getKbBuild(bad, { fetchImpl: f }), (e) => e instanceof ApiError && e.code === 'not_found', String(bad));
  }
  assert.equal(f.calls.length, 0);
});
