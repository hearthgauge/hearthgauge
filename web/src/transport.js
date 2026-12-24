// Job transport (FRONTEND-5). POST /v1/report and POST /v1/compare answer 200 with the result, or 202 with a job
// id when the work takes longer than the gateway's wait. One code path: waitForJob() takes the first answer and
// polls GET /v1/jobs/<job> until the job is done, failed, cancelled or too old.
import { ApiError, getJob } from './api.js';

export const POLL = { stepsMs: [1000, 1500, 2250, 3000], maxMs: 3000, giveUpMs: 120000 };

// Delay before poll number n (0-based): 1 s, then a backoff up to 3 s. The server's poll_after_ms can only slow it down.
export function pollDelay(n, hintMs) {
  const step = POLL.stepsMs[Math.min(n, POLL.stepsMs.length - 1)];
  const hint = Number.isFinite(hintMs) && hintMs > 0 ? hintMs : 0;
  return Math.min(POLL.maxMs, Math.max(step, hint));
}

export const isDone = (body) => !!(body && (body.report || body.comparison));

export function abortError() {
  const e = new Error('aborted');
  e.name = 'AbortError';
  return e;
}

export function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal && signal.aborted) return reject(abortError());
    const timer = setTimeout(() => { if (signal) signal.removeEventListener('abort', onAbort); resolve(); }, ms);
    const onAbort = () => { clearTimeout(timer); reject(abortError()); };
    if (signal) signal.addEventListener('abort', onAbort, { once: true });
  });
}

// A job that failed inside the service: {state:'error', error:{code, message, fix, request_id}}.
export function jobError(e) {
  const x = e || {};
  return new ApiError(x.code || 'internal_error', x.message, x.fix, { request_id: x.request_id || '', reason: x.reason, status: 0, retryAfter: 0 });
}

// One poll. A dropped request or a 5xx does not end the job: it is retried twice with the poll backoff.
async function pollOnce(opts, sleepImpl) {
  for (let tries = 0; ; tries++) {
    try { return await getJob(opts.job, opts); } catch (e) {
      const transient = e instanceof ApiError && (e.code === 'network' || e.status >= 500);
      if (!transient || tries >= 2) throw e;
      await sleepImpl(pollDelay(tries + 1), opts.signal);
    }
  }
}

// first: the body of the POST. opts: {apiBase, fetchImpl, signal, onProgress({state, position}), sleepImpl, now}.
export async function waitForJob(first, opts = {}) {
  const { sleepImpl = sleep, now = Date.now, signal, onProgress } = opts;
  const started = now();
  let body = first;
  for (let n = 0; ; n++) {
    if (isDone(body)) return body;
    if (body && body.state === 'error') throw jobError(body.error);
    if (!body || !body.job && !opts.job) throw new ApiError('internal_error', null, null);
    opts = { ...opts, job: body.job || opts.job };
    if (onProgress) onProgress({ state: body.state, position: Number.isFinite(body.position) ? body.position : 0 });
    if (now() - started >= POLL.giveUpMs) throw new ApiError('job_timeout', null, null);
    await sleepImpl(pollDelay(n, body.poll_after_ms), signal);
    body = await pollOnce(opts, sleepImpl);
  }
}
