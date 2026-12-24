import test from 'node:test';
import assert from 'node:assert/strict';
import { getMeta, setStagingToken } from '../../web/src/api.js';

test('the staging token is sent as X-Staging-Token only when configured', async () => {
  const seen = [];
  const f = async (url, init) => { seen.push(init.headers); return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({}) }; };
  await getMeta({ apiBase: 'https://a.invalid', fetchImpl: f });
  setStagingToken('tok');
  await getMeta({ apiBase: 'https://a.invalid', fetchImpl: f });
  setStagingToken('');
  assert.equal(seen[0]['X-Staging-Token'], undefined);
  assert.equal(seen[1]['X-Staging-Token'], 'tok');
});
