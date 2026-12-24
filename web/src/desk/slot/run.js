// One "rank" of the working version. The server does one at a time per visitor: a request still running is waited for.
// cursor: of an answer that stopped at its budget; the server goes on from there.
export async function rank(store, spec, signal, cursor = null, tries = 80) {
  for (let n = 0; ; n++) {
    try { return await store.query('rank', cursor ? { rank: spec, cursor } : { rank: spec }, { signal }); } catch (e) {
      const held = e && ((e.code === 'rate_limited' && e.reason === 'inflight') || (e.code === 'busy' && e.reason === 'queue'));
      if (!held || n >= tries || signal.aborted) throw e;
      await new Promise((ok) => setTimeout(ok, 1200));
    }
  }
}
