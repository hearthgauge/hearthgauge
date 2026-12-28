// The slow views of the working version ("rank", "fill"). The server does one at a time per visitor: a request still running
// is waited for.
export async function ask(store, view, extra, signal, tries = 80, onWait = undefined) {
  for (let n = 0; ; n++) {
    try { return await store.query(view, extra, { signal, onWait }); } catch (e) {
      const held = e && ((e.code === 'rate_limited' && e.reason === 'inflight') || (e.code === 'busy' && e.reason === 'queue'));
      if (!held || n >= tries || signal.aborted) throw e;
      await new Promise((ok) => setTimeout(ok, 1200));
    }
  }
}
// cursor: of an answer that stopped at its budget; the server goes on from there.
export const rank = (store, spec, signal, cursor = null, { onWait, tries = 80 } = {}) => ask(store, 'rank', cursor ? { rank: spec, cursor } : { rank: spec }, signal, tries, onWait);
