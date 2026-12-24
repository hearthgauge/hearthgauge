// POST /v1/bench: one JSON line, then the file bytes (none for a library build or an example). The visitor check's
// pass goes with it; a long answer comes back as a job to poll.
import { ApiError, getJob, postBench } from '../api.js';
import { withPass } from '../pass.js';

export function benchBody(request, bytes) {
  const line = new TextEncoder().encode(JSON.stringify({ v: 1, ...request }) + '\n');
  if (!bytes || request.build.kind !== 'file') return line;
  const out = new Uint8Array(line.length + bytes.length);
  out.set(line);
  out.set(bytes, line.length);
  return out;
}

export function createClient({ apiBase, passes, fetchImpl, sleepImpl, giveUpMs = 120000, now = Date.now } = {}) {
  return {
    async send(request, bytes, { signal } = {}) {
      let body = await withPass(passes, (pass) => postBench(benchBody(request, bytes), { apiBase, pass, fetchImpl, signal }));
      const job = body && body.job;
      if (job) {
        const { jobError, pollDelay, sleep } = await import('../transport.js');       // only a long answer needs it
        const started = now();
        for (let n = 0; body && !body.kind; n++) {
          if (body.state === 'error') throw jobError(body.error);
          if (now() - started >= giveUpMs) throw new ApiError('job_timeout', null, null);
          await (sleepImpl || sleep)(pollDelay(n, body.poll_after_ms), signal);
          body = await getJob(job, { apiBase, fetchImpl, signal });
        }
      }
      if (!body || !body.kind) throw new ApiError('internal_error', null, null);
      delete body.state;
      return body;
    },
  };
}
