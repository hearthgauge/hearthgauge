// A workbench answer that takes long: its job is polled until it is done, and its place in the server's line is told.
import { ApiError, call, getJob } from '../api.js';
import { jobError, pollDelay, sleep } from '../transport.js';

export async function followJob(body, { apiBase, fetchImpl, sleepImpl = sleep, giveUpMs, now, signal, onWait }) {
  const job = body.job;
  let since = now(), ahead = null;
  for (let n = 0; body && !body.kind; n++) {
    if (body.state === 'error') throw jobError(body.error);
    // in line, the patience starts again each time the line moves (a scan also steps back for what others ask)
    const place = body.state === 'queued' ? Number(body.position) || 0 : -1;
    if (place !== ahead) { ahead = place; since = now(); }
    if (onWait) onWait(Math.max(0, place));
    if (now() - since >= giveUpMs) throw new ApiError('job_timeout', null, null);
    await sleepImpl(pollDelay(n, body.poll_after_ms), signal);
    body = await getJob(job, { apiBase, fetchImpl, signal });
  }
  return body;
}

// The answer, or the abort if it comes first: the request itself is left to end, so that its job is known and can be dropped.
function orAbort(answer, signal, drop) {
  return new Promise((ok, no) => {
    const stop = () => { answer.then((body) => drop(body && body.job), () => {}); const e = new Error('aborted'); e.name = 'AbortError'; no(e); };
    if (signal.aborted) { stop(); return; }
    signal.addEventListener('abort', stop, { once: true });
    const off = () => signal.removeEventListener('abort', stop);        // at once: a later abort is the poll's to handle
    answer.then((body) => { off(); ok(body); }, (e) => { off(); no(e); });
  });
}

// A slow view: an abort, or patience that runs out, takes its job out of the server's line.
export async function inLine(post, how) {
  const { apiBase, fetchImpl, signal } = how;
  if (signal.aborted) { const e = new Error('aborted'); e.name = 'AbortError'; throw e; }      // while this file was loading
  const drop = (job) => { if (job) call('/v1/jobs/' + encodeURIComponent(job), { apiBase, fetchImpl, method: 'DELETE' }).catch(() => {}); };
  const body = await orAbort(post(), signal, drop);
  if (!body || !body.job) return body;
  try { return await followJob(body, how); } catch (e) {
    if (signal.aborted || (e && e.code === 'job_timeout')) drop(body.job);
    throw e;
  }
}
