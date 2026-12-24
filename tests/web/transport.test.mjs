import test from 'node:test';
import assert from 'node:assert/strict';
import { pollDelay, waitForJob, POLL, sleep } from '../../web/src/transport.js';
import { ApiError, postReport } from '../../web/src/api.js';

const reply = (body, status = 200, headers = {}) => ({ ok: status < 400, status, headers: { get: (k) => headers[k] || null }, json: async () => body });
const fetchSeq = (...answers) => { const calls = []; const f = async (url, init) => { calls.push({ url, init }); const a = answers.shift(); if (a instanceof Error) throw a; return a; }; f.calls = calls; return f; };
const noSleep = (log = []) => async (ms) => { log.push(ms); };

test('poll delays start at 1 s, back off, and stop at 3 s', () => {
  assert.deepEqual([0, 1, 2, 3, 4, 9].map((n) => pollDelay(n)), [1000, 1500, 2250, 3000, 3000, 3000]);
  assert.equal(pollDelay(0, 2000), 2000);          // the server can slow the client down
  assert.equal(pollDelay(0, 500), 1000);           // but not speed it up
  assert.equal(pollDelay(0, 60000), POLL.maxMs);   // and never past 3 s
});

test('a 200 body is returned without any poll', async () => {
  const f = fetchSeq();
  const body = { id: 'x', report: { kind: 'report' } };
  assert.equal(await waitForJob(body, { apiBase: 'https://api.invalid', fetchImpl: f, sleepImpl: noSleep() }), body);
  assert.equal(f.calls.length, 0);
});

test('a 202 job is polled until done, with the backoff delays', async () => {
  const f = fetchSeq(
    reply({ state: 'queued', position: 2, poll_after_ms: 1000 }),
    reply({ state: 'running', position: 0, poll_after_ms: 1000 }),
    reply({ state: 'done', id: 'h1', report: { kind: 'report' }, versions: {} }));
  const waits = []; const seen = [];
  const out = await waitForJob({ job: 'j_abc', state: 'queued', position: 3, poll_after_ms: 1000 },
    { apiBase: 'https://api.invalid', fetchImpl: f, sleepImpl: noSleep(waits), onProgress: (p) => seen.push(p) });
  assert.equal(out.id, 'h1');
  assert.deepEqual(waits, [1000, 1500, 2250]);
  assert.deepEqual(f.calls.map((c) => c.url), ['https://api.invalid/v1/jobs/j_abc', 'https://api.invalid/v1/jobs/j_abc', 'https://api.invalid/v1/jobs/j_abc']);
  assert.ok(f.calls.every((c) => c.init.method === 'GET' && c.init.credentials === 'omit'));
  assert.deepEqual(seen.map((p) => [p.state, p.position]), [['queued', 3], ['queued', 2], ['running', 0]]);
});

test('a job that failed in the service surfaces its error code and request id', async () => {
  const f = fetchSeq(reply({ state: 'error', error: { code: 'job_timeout', message: 'too long', fix: 'retry', request_id: 'r1' } }));
  await assert.rejects(waitForJob({ job: 'j_abc', state: 'queued' }, { apiBase: 'https://api.invalid', fetchImpl: f, sleepImpl: noSleep() }),
    (e) => e instanceof ApiError && e.code === 'job_timeout' && e.request_id === 'r1');
});

test('gives up after 120 s with job_timeout', async () => {
  let clock = 0;
  const f = fetchSeq(...Array.from({ length: 200 }, () => reply({ state: 'running', position: 0 })));
  await assert.rejects(waitForJob({ job: 'j_abc', state: 'running' },
    { apiBase: 'https://api.invalid', fetchImpl: f, now: () => clock, sleepImpl: async (ms) => { clock += ms; } }),
    (e) => e.code === 'job_timeout');
  assert.ok(clock >= 120000 && clock < 130000, String(clock));
});

test('cancel aborts the wait without an error state', async () => {
  const ctl = new AbortController();
  const p = waitForJob({ job: 'j_abc', state: 'queued' }, { apiBase: 'https://api.invalid', fetchImpl: fetchSeq(), signal: ctl.signal });
  ctl.abort();
  await assert.rejects(p, (e) => e.name === 'AbortError');
  await assert.rejects(sleep(5, ctl.signal), (e) => e.name === 'AbortError');
});

test('a body with neither result nor job id is an internal error', async () => {
  await assert.rejects(waitForJob({ state: 'queued' }, { apiBase: 'https://api.invalid', fetchImpl: fetchSeq(), sleepImpl: noSleep() }), (e) => e.code === 'internal_error');
});

test('report upload sends the raw bytes with X-Pass and maps outage envelopes', async () => {
  const bytes = new Uint8Array([60, 63]);
  const f = fetchSeq(reply({ job: 'j_x', state: 'queued', position: 0, poll_after_ms: 1000 }, 202));
  const out = await postReport(bytes, { apiBase: 'https://api.invalid', pass: 'P.S', fetchImpl: f });
  assert.equal(out.job, 'j_x');
  const init = f.calls[0].init;
  assert.equal(f.calls[0].url, 'https://api.invalid/v1/report');
  assert.equal(init.headers['X-Pass'], 'P.S');
  assert.equal(init.headers['Content-Type'], 'application/octet-stream');
  assert.equal(init.body, bytes);
  const cases = [
    [reply({ error: { code: 'busy', message: 'm', fix: 'f', request_id: 'q', reason: 'daily_cap' } }, 503, { 'Retry-After': '60' }), 'busy', 'daily_cap'],
    [reply({ error: { code: 'rate_limited', request_id: 'q' } }, 429, { 'Retry-After': '600' }), 'rate_limited', undefined],
    [reply({ error: { code: 'read_only', request_id: 'q' } }, 503), 'read_only', undefined],
    [reply({ error: { code: 'stopped', request_id: 'q' } }, 503), 'stopped', undefined],
    [reply({ error: { code: 'unmaintained', request_id: 'q' } }, 503), 'unmaintained', undefined],
  ];
  for (const [r, code, reason] of cases) {
    await assert.rejects(postReport(bytes, { apiBase: 'https://api.invalid', pass: 'P', fetchImpl: fetchSeq(r) }), (e) => e.code === code && e.reason === reason && e.request_id === 'q');
  }
});

test('a network failure is one state, a cancel stays a cancel', async () => {
  await assert.rejects(postReport(new Uint8Array(1), { apiBase: 'https://api.invalid', fetchImpl: fetchSeq(new TypeError('failed')) }), (e) => e.code === 'network');
  const abort = Object.assign(new Error('x'), { name: 'AbortError' });
  await assert.rejects(postReport(new Uint8Array(1), { apiBase: 'https://api.invalid', fetchImpl: fetchSeq(abort) }), (e) => e.name === 'AbortError');
});

test('a dropped poll is retried; a third failure in a row ends the job', async () => {
  const net = () => new TypeError('fail');
  const ok = await waitForJob({ job: 'j', state: 'queued' }, { apiBase: 'https://a.invalid', sleepImpl: noSleep(),
    fetchImpl: fetchSeq(net(), reply({ state: 'done', report: { x: 1 } })) });
  assert.deepEqual(ok.report, { x: 1 });
  await assert.rejects(waitForJob({ job: 'j', state: 'queued' }, { apiBase: 'https://a.invalid', sleepImpl: noSleep(),
    fetchImpl: fetchSeq(net(), net(), net()) }), (e) => e.code === 'network');
});
