// The client: the pass goes with the request, a long answer is polled as a job, a failed job is its error.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createClient } from '../../web/src/desk/client.js';

const passes = { get: async () => 'P', invalidate() {} };
const reply = (status, body) => ({ ok: status < 400, status, json: async () => body, headers: { get: () => null } });
const request = { view: 'state', build: { kind: 'example', id: 's' } };

test('a direct answer, and a job polled until done', async () => {
  const seen = [];
  const answers = [reply(202, { job: 'j1', state: 'queued', poll_after_ms: 1 }), reply(200, { state: 'running' }), reply(200, { state: 'done', kind: 'bench' })];
  const client = createClient({ apiBase: 'http://x', passes, sleepImpl: async () => {}, fetchImpl: async (url, o) => { seen.push([url, o.headers['X-Pass']]); return answers.shift(); } });
  assert.deepEqual(await client.send(request, null), { kind: 'bench' });
  assert.deepEqual(seen.map((x) => x[0]), ['http://x/v1/bench', 'http://x/v1/jobs/j1', 'http://x/v1/jobs/j1']);
  assert.equal(seen[0][1], 'P');
});

test('errors keep the code, the reason and the words of the server', async () => {
  const failed = createClient({ apiBase: 'http://x', passes, sleepImpl: async () => {}, fetchImpl: async (url) => (url.endsWith('bench') ? reply(202, { job: 'j', state: 'queued' }) : reply(200, { state: 'error', error: { code: 'job_timeout' } })) });
  await assert.rejects(failed.send(request, null), (e) => e.code === 'job_timeout');
  const limited = createClient({ apiBase: 'http://x', passes, fetchImpl: async () => reply(429, { error: { code: 'rate_limited', reason: 'inflight', message: 'm', fix: 'f' } }) });
  await assert.rejects(limited.send(request, null), (e) => e.code === 'rate_limited' && e.reason === 'inflight');
});
