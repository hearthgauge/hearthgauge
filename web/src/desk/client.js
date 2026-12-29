// POST /v1/bench: one JSON line, then the file bytes (none for a library build or an example). The visitor check's
// pass goes with it; a long answer comes back as a job to poll. A slow view waits in the server's line: `onWait(ahead)`
// says how many are before it, and an abort takes it out of the line.
import { ApiError, postBench } from '../api.js';
import { withPass } from '../pass.js';

// the views the server does one at a time, for everybody (SLOW_VIEWS of gateway/server.py)
export const SLOW = new Set(['rank', 'slots', 'fill', 'sets', 'ddobuild']);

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
    async send(request, bytes, { signal, onWait } = {}) {
      const post = (stop) => withPass(passes, (pass) => postBench(benchBody(request, bytes), { apiBase, pass, fetchImpl, signal: stop }));
      const how = { apiBase, fetchImpl, sleepImpl, giveUpMs, now, signal, onWait };
      let body;
      if (SLOW.has(request.view) && signal) body = await (await import('./line.js')).inLine(post, how);
      else {
        body = await post(signal);
        if (body && body.job) body = await (await import('./line.js')).followJob(body, how);       // only a long answer needs it
      }
      if (!body || !body.kind) throw new ApiError('internal_error', null, null);
      delete body.state;
      return body;
    },
  };
}
