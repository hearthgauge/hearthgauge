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

test('a slow view says its place in line, and its patience starts again when the line moves', async () => {
  let clock = 0;
  const places = [5, 5, 3, 1], seen = [];
  const client = createClient({ apiBase: 'http://x', passes, now: () => clock, sleepImpl: async () => { clock += 70000; },
    fetchImpl: async (url) => {
      if (url.endsWith('bench')) return reply(202, { job: 'j1', state: 'queued', position: 5 });
      const n = places.shift();
      return n === undefined ? reply(200, { state: 'done', kind: 'bench-rank' }) : reply(200, { state: 'queued', position: n });
    } });
  places.shift();
  const got = await client.send({ ...request, view: 'rank' }, null, { signal: new AbortController().signal, onWait: (n) => seen.push(n) });
  assert.equal(got.kind, 'bench-rank');
  assert.deepEqual(seen, [5, 5, 3, 1]);
  // a scan steps back for what others ask: the line moves all the same
  const back = [1, 4, 6, 6];
  const pushed = createClient({ apiBase: 'http://x', passes, now: () => clock, sleepImpl: async () => { clock += 70000; },
    fetchImpl: async (url) => (url.endsWith('bench') ? reply(202, { job: 'j1', state: 'queued', position: 2 }) : back.length ? reply(200, { state: 'queued', position: back.shift() }) : reply(200, { state: 'done', kind: 'bench-slots' })) });
  assert.equal((await pushed.send({ ...request, view: 'slots' }, null, { signal: new AbortController().signal })).kind, 'bench-slots');
  const stuck = createClient({ apiBase: 'http://x', passes, now: () => clock, sleepImpl: async () => { clock += 70000; },
    fetchImpl: async (url) => reply(url.endsWith('bench') ? 202 : 200, { job: 'j1', state: 'queued', position: 2 }) });
  await assert.rejects(stuck.send({ ...request, view: 'rank' }, null, { signal: new AbortController().signal }), (e) => e.code === 'job_timeout');
});

test('stopping a slow view takes its job out of the line, also when the job is known only later', async () => {
  for (const early of [true, false]) {
    const ctl = new AbortController(), calls = [];
    let answer;
    const client = createClient({ apiBase: 'http://x', passes, sleepImpl: async () => { ctl.abort(); const e = new Error('aborted'); e.name = 'AbortError'; throw e; },
      fetchImpl: (url, o) => { calls.push((o.method || 'POST') + ' ' + url.slice(8)); return url.endsWith('bench') ? new Promise((ok) => { answer = () => ok(reply(202, { job: 'j1', state: 'queued', position: 2 })); }) : Promise.resolve(reply(204, {})); } });
    const sent = client.send({ ...request, view: 'rank' }, null, { signal: ctl.signal });
    const refused = assert.rejects(sent, (e) => e.name === 'AbortError');
    await new Promise((ok) => setTimeout(ok, 5));
    if (early) { ctl.abort(); await refused; }
    answer();
    await refused;
    await new Promise((ok) => setTimeout(ok, 5));
    assert.deepEqual(calls, ['POST /v1/bench', 'DELETE /v1/jobs/j1'], early ? 'before the answer' : 'in line');
  }
});
