// The Servers tool: only a fresh true or false counts, anything else is unknown.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { MAX_AGE, fetchWorlds, forget, readWorlds } from '../../web/src/tools/servers-data.js';
import { mount } from '../../web/src/tools/servers.js';
import { textOf } from '../../web/src/vdom.js';

const now = Date.parse('2026-12-25T10:00:00Z');
const at = (ms) => new Date(now - ms).toISOString();

test('a state needs a boolean and a recent reading', () => {
  const worlds = readWorlds({ worlds: [
    { name: 'Moonsea', region: 'EU', online: true, checked_at: at(0) },
    { name: 'Thrane', online: false, checked_at: at(60000) },
    { name: 'Old', online: true, checked_at: at(MAX_AGE + 1) },
    { name: 'Text', online: 'yes', checked_at: at(0) },
    { name: 'Never', online: true, checked_at: null },
    { name: '' }, null,
  ] }, now);
  assert.deepEqual(worlds.map((w) => [w.name, w.online]), [['Moonsea', true], ['Thrane', false], ['Old', null], ['Text', null], ['Never', null]]);
  assert.deepEqual(forget(worlds).map((w) => w.online), [null, null, null, null, null]);
  assert.equal(readWorlds({}, now), null);
});

test('no API, a refusal, a broken body or no network: no answer', async () => {
  let asked = 0;
  assert.equal(await fetchWorlds({ apiBase: '' }, () => { asked++; }), null);
  assert.equal(asked, 0);
  const site = { apiBase: '/api' };
  assert.equal(await fetchWorlds(site, async () => ({ ok: false })), null);
  assert.equal(await fetchWorlds(site, async () => ({ ok: true, json: async () => { throw new Error('html'); } })), null);
  assert.equal(await fetchWorlds(site, async () => { throw new TypeError('offline'); }), null);
  let call;
  const found = await fetchWorlds({ ...site, stagingToken: 's' }, async (...a) => { call = a; return { ok: true, json: async () => ({ worlds: [] }) }; });
  assert.deepEqual(found, []);
  assert.equal(call[0], '/api/v1/servers');
  assert.equal(call[1].credentials, 'omit');
  assert.deepEqual(call[1].headers, { 'X-Staging-Token': 's' });
});

test('the page says unknown while nothing answers', async () => {
  const words = JSON.parse(readFileSync(new URL('../../web/src/i18n/en.tools.servers.json', import.meta.url), 'utf8'));
  let shown = '';
  await mount({}, { site: { apiBase: '' }, say() {}, t: (k) => { assert.ok(k in words, k); return words[k]; },
    put: (_, c) => { shown = [c].flat(5).filter(Boolean).map(textOf).join(' '); } });
  assert.match(shown, /Status unknown/);
});
