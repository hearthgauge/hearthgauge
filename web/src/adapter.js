// The one place that knows the shape of the service JSON. The views read only the view models
// returned here, so a schema change touches this file and nothing else.
//   Reads: report/comparison schema 1.3 (english strings with `*_key` and `*_params` siblings, a `rules`
//   block, a `freshness` stamp) and, for older reports, schema 1.0 and 1.2 (no keys, french status words
//   `non_note` and `non_calibre`, no rules block). Unknown fields are ignored.
export const SUPPORTED_MAJOR = 1;

export class SchemaError extends Error {
  constructor(code, detail) { super(detail || code); this.code = code; }
}

function checkSchema(raw, kind) {
  if (!raw || typeof raw !== 'object' || raw.kind !== kind) throw new SchemaError('not_a_' + kind);
  const m = /^(\d+)\.(\d+)$/.exec(String(raw.schema_version));
  if (!m || Number(m[1]) !== SUPPORTED_MAJOR) throw new SchemaError('unsupported_schema', String(raw.schema_version));
  return { major: Number(m[1]), minor: Number(m[2]) };
}

// A message is {key, raw, params}. `key` selects the English catalogue text; `raw` is the
// engine's own English sentence and is only ever shown inside a collapsed <details>; `params` fills the
// {placeholders} of the catalogue text. Schema 1.3 carries them as siblings: `<field>`, `<field>_key`,
// `<field>_params`. Lists carry `<list>` and `<list>_key` (and `<list>_params` when a list needs them).
export function toMsg(x, key, params) {
  if (x && typeof x === 'object') {
    return { key: x.key || x.reason_key || x.label_key || x.note_key || key || null, raw: x.text || x.reason || x.label || x.note || '', params: x.params || params || {} };
  }
  return { key: key || null, raw: x == null ? '' : String(x), params: params && typeof params === 'object' ? params : {} };
}
// label, reason, unit, note: all four read <name>_key and <name>_params next to <name>.
const field = (obj, name) => toMsg(obj ? obj[name] : null, obj ? obj[name + '_key'] : null, obj ? obj[name + '_params'] : null);
const list = (arr, keys, params) => (Array.isArray(arr) ? arr : []).map((x, i) =>
  toMsg(x, Array.isArray(keys) ? keys[i] : null, Array.isArray(params) ? params[i] : null));

// 1.2 and earlier wrote french status words; 1.3 writes the english ones. Read both.
const STATUS_ALIAS = { non_note: 'not_rated', non_calibre: 'uncalibrated' };
export const normStatus = (s) => (typeof s === 'string' && STATUS_ALIAS[s]) || s || null;

const SEVERITY_ORDER = { error: 0, warn: 1, info: 2 };

function adaptRules(r) {
  if (!r || typeof r !== 'object') return null;      // absent in 1.0 to 1.2: the panel says so, nothing is synthesised
  const checks = (Array.isArray(r.checks) ? r.checks : []).map((c, i) => ({
    index: i,
    severity: c.severity in SEVERITY_ORDER ? c.severity : 'info',
    evidence: c.evidence || 'E',
    code: c.code || '', scope: c.scope || '',
    msg: { key: c.message_key || c.key || null, raw: c.text || '', params: c.params || {} },
  })).sort((a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity] || a.index - b.index);
  const status = r.status === 'ok' || r.status === 'issues' ? r.status : 'not_checked';
  return { status, rulesVersion: r.rules_version || '', mode: r.mode || '', counts: r.counts || null, checks };
}

// Leveling: the status words are normalised (1.2 `non_note`, `non_calibre`); `score` is the block's G, `rows` its levels in order.
// `uncalibrated` is true in 1.3 (block field); 1.2 wrote `non_calibre` on the block or at the top of the report.
function adaptLeveling(b, top) {
  if (!b || typeof b !== 'object') return null;
  const flag = b.uncalibrated != null ? b.uncalibrated : (b.non_calibre != null ? b.non_calibre : top && top.non_calibre);
  return { status: normStatus(b.status), uncalibrated: flag === true, reason: field(b, 'reason'), notes: list(b.notes, b.notes_key, b.notes_params),
    score: b.G && Number.isFinite(b.G.value) ? b.G : null,
    rows: (Array.isArray(b.levels) ? b.levels : []).filter((r) => r && Number.isInteger(r.level)).map((r) => {
      const s = r.S_final || {};
      return { level: r.level, value: Number.isFinite(s.value) ? s.value : null, lo: s.lo, hi: s.hi, driver: r.driver || null, masked: r.masked === true };
    }).sort((x, y) => x.level - y.level) };
}

// Freshness stamp (schema 1.3 report['freshness'], API-16): {data_update, refreshed_on,
// latest_known_update: {number, date} | null, state: fresh|behind|old|null, days, ledger_ok}.
// The engine leaves state and days null because it reads no clock; when they are null the front end
// derives them at view time (freshnessAt) with the rule of service/freshness.py (behind: newer ledger update at least 7 days old
// than the data; old: data refreshed more than 30 days ago). A server-given state always wins.
export const BEHIND_AFTER_DAYS = 7;
export const OLD_AFTER_DAYS = 30;
const dayNumber = (iso) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
  return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) / 86400000 : null;
};
const numberKey = (n) => String(n || '').split('.').map((x) => Number(x));
function newer(a, b) {            // a > b as dotted numbers, tuple order like service/freshness.py number_key: "82.0" > "82"
  const x = numberKey(a), y = numberKey(b);
  for (let i = 0; i < Math.min(x.length, y.length); i++) { const d = x[i] - y[i]; if (d !== 0) return d > 0; }
  return x.length > y.length;
}
export function adaptFreshness(f) {
  if (!f || typeof f !== 'object') return null;
  const latest = f.latest_known_update && f.latest_known_update.number ? f.latest_known_update : null;
  return {
    dataUpdate: String(f.data_update || ''), refreshedOn: f.refreshed_on || '',
    latest: latest ? { number: String(latest.number), date: latest.date || '' } : null,
    known: Array.isArray(f.known_updates) ? f.known_updates.filter((u) => u && u.number && dayNumber(u.date) !== null).map((u) => ({ number: String(u.number), date: u.date })) : [],
    state: ['fresh', 'behind', 'old'].includes(f.state) ? f.state : null,
    days: Number.isFinite(f.days) ? f.days : null, ledgerOk: f.ledger_ok !== false,
    message: field(f, 'message'),             // the engine's own sentence for the state, when the server computed one (1.3.1)
  };
}

// The state at `today`: a server-given state wins, else the rule above. Pure; the clock is the caller's.
export function freshnessAt(fr, today) {
  if (!fr) return null;
  if (fr.state) return fr;
  const now = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate()) / 86400000;
  // Like service/freshness.py latest_on_or_before: the newest ledger entry dated on or before today (the report's newest entry may be future-dated).
  let latest = fr.latest;
  if (fr.known && fr.known.length) {
    latest = null;
    for (const u of fr.known) {
      if (dayNumber(u.date) > now) continue;
      if (!latest || u.date > latest.date || (u.date === latest.date && newer(u.number, latest.number))) latest = u;
    }
  }
  const ld = latest ? dayNumber(latest.date) : null;
  const rd = dayNumber(fr.refreshedOn);
  if (latest && ld !== null && ld <= now && newer(latest.number, fr.dataUpdate) && now - ld >= BEHIND_AFTER_DAYS) return { ...fr, latest, state: 'behind', days: now - ld };
  if (rd !== null) return { ...fr, state: now - rd > OLD_AFTER_DAYS ? 'old' : 'fresh', days: now - rd };
  return fr;
}

export function adaptReport(raw) {
  const schema = checkSchema(raw, 'report');
  const b = raw.build || {};
  const key = (raw.request && raw.request.scenario) || 'P_reaper';
  const scenarios = {};
  for (const [name, s] of Object.entries(raw.scenarios || {})) scenarios[name] = { index: s.dps_rel || null, skull: s.skull_solo_current || null, basis: s.basis || null, sheetIndex: s.dps_rel_sheet_only || null };
  const head = scenarios[key] || {};
  // The headline index is the as-played figure (comparison.headline_scenario, basis 'build'); the Reaper skull stays the requested scenario's.
  const hk = raw.comparison && raw.comparison.headline_scenario;
  const headline = (hk && scenarios[hk]) || head;
  const dv = raw.data_version || {};
  const ehp = raw.detail && raw.detail.ehp && raw.detail.ehp.mix;
  return {
    schema,
    build: { name: String(b.name == null ? '' : b.name), race: b.race || '', level: b.level, classes: Array.isArray(b.classes) ? b.classes : [] },
    engine: raw.engine ? { value: raw.engine.value, status: raw.engine.status, ambiguous: !!raw.engine.proposal_ambiguous, name: field(raw.engine, 'name') } : null,
    role: raw.role ? { value: raw.role.value, status: raw.role.status, name: field(raw.role, 'name') } : null,
    scored: raw.scored !== false,
    notScored: raw.not_scored ? field(raw.not_scored, 'reason') : null,
    scenarioKey: key,
    index: headline.index || null,
    skull: head.skull || null,
    scenarios,
    confidence: raw.confidence ? { level: raw.confidence.level, reasons: list(raw.confidence.reasons, raw.confidence.reasons_key, raw.confidence.reasons_params) } : null,
    ehp: ehp || null,
    notices: list(raw.notices, raw.notices_key, raw.notices_params),
    leveling: adaptLeveling(raw.leveling),
    levelingReaper: adaptLeveling(raw.leveling_reaper, raw),
    notRated: (Array.isArray(raw.not_rated) ? raw.not_rated : []).map((n) => ({ key: n.key || '', status: normStatus(n.status) || 'not_rated', label: field(n, 'label'), reason: field(n, 'reason') })),
    freshness: adaptFreshness(raw.freshness),
    rules: adaptRules(raw.rules),
    provenance: null,          // filled by the page after matching the build against the KB index (provenance.js)
    stamps: { builderSha: dv.ddobuilder_sha || '', gameUpdate: dv.game_update || '', refreshedOn: dv.refreshed_on || '', engineVersion: raw.engine_version || '' },
  };
}

export function adaptCompare(raw) {
  checkSchema(raw, 'comparison');
  return {
    comparable: raw.comparable === true,
    reason: field(raw, 'reason'),
    overall: raw.overall || null,
    skull: raw.skull_solo_current || null,
    sources: Array.isArray(raw.sources) ? raw.sources : [],
    onlyA: Array.isArray(raw.only_in_a) ? raw.only_in_a : [],
    onlyB: Array.isArray(raw.only_in_b) ? raw.only_in_b : [],
  };
}

// /v1/meta (API-16) with the constants of config/site.json as fallback for every field.
export function adaptMeta(raw, fallbacks = {}) {
  const m = raw && typeof raw === 'object' ? raw : {};
  return {
    skullTolerance: Number.isFinite(m.skull_tolerance) ? m.skull_tolerance : fallbacks.skullTolerance,
    calibratedOnUpdate: m.calibrated_on_update || fallbacks.calibratedOnUpdate,
    claimsState: m.claims_state || null,
    releaseId: m.release_id || null,
    mode: m.mode || 'normal',
    fromServer: Object.keys(m).length > 0,
  };
}
