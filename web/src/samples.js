// Sample picker data. samples/index.json is written by scripts/make_samples.py from the
// SYNTHETIC fixtures only (REPO-20). Until that run exists the list is empty and the picker is hidden.
// Entry: {id, label, report, source?, author, licence, synthetic: true, pair?: {a, b}}.
export async function loadSamples(url = new URL('./samples/index.json', import.meta.url), fetchImpl = globalThis.fetch) {
  const res = await fetchImpl(url);
  if (!res.ok) return [];
  const list = await res.json();
  return Array.isArray(list) ? list.filter((s) => s && s.synthetic === true && typeof s.report === 'string') : [];
}

export async function loadSampleReport(entry, base = new URL('./samples/', import.meta.url), fetchImpl = globalThis.fetch) {
  const res = await fetchImpl(new URL(entry.report, base));
  if (!res.ok) throw new Error('sample_unavailable');
  return res.json();
}
