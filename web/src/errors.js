// Error states (04-frontend 4.4). errorView() maps an ApiError (or a network failure) to the
// exact user text; the API's own message and fix go in a collapsed "Technical details".
import { t } from './i18n.js';

// code -> text key. Banners are page-wide states, not per-request errors.
const TABLE = {
  input_rejected: 'err.input_rejected', bad_request: 'err.bad_request', incompatible_answers: 'err.bad_request',
  unsupported_engine: 'err.unsupported_engine', payload_too_large: 'err.payload_too_large',
  rate_limited: 'err.rate_limited', busy: 'err.busy', job_timeout: 'err.job_timeout',
  release_mismatch: 'err.release_mismatch', gone: 'err.gone', not_found: 'err.not_found',
  pass_required: 'err.pass_required', pass_blocked: 'err.pass_blocked', forbidden: 'err.forbidden',
  link_not_supported: 'err.link_not_supported',
};
const BANNERS = { read_only: 'err.read_only', stopped: 'err.stopped', unmaintained: 'err.unmaintained' };
export const ERROR_CODES = Object.keys(TABLE).concat(Object.keys(BANNERS), ['data_error', 'internal_error']);

// 429 and 503 reasons that have their own text (docs/api.md, "What the page must know"). An unknown reason keeps the text of its code.
const REASONS = {
  rate_limited: {
    day: 'err.rate_limited.day', leveling_hour: 'err.rate_limited.leveling_hour',
    leveling_day: 'err.rate_limited.leveling_day', inflight: 'err.rate_limited.inflight',
  },
  busy: { daily_cap: 'err.daily_cap', daily_cap_leveling: 'err.daily_cap_leveling' },
};
const COUNTDOWN = ['err.rate_limited', 'err.rate_limited.leveling_hour'];   // texts with {minutes}, and a ".one" twin

// err: {code, reason, retryAfter (seconds), requestId, message, fix}. Returns {kind, text, reference, technical}.
export function errorView(err) {
  const e = err || {};
  const ref = e.requestId || e.request_id || '';
  let key;
  const params = {};
  if (BANNERS[e.code]) return { kind: 'banner', text: t(BANNERS[e.code]), reference: '', technical: '' };
  const byReason = REASONS[e.code];
  if (byReason && Object.hasOwn(byReason, e.reason)) key = byReason[e.reason];
  else if (TABLE[e.code]) key = TABLE[e.code];
  else key = ref ? 'err.internal' : 'err.internal.noref';   // data_error, internal_error, network failure, anything unknown
  if (COUNTDOWN.includes(key)) {
    params.minutes = Math.max(1, Math.ceil((Number(e.retryAfter) || 60) / 60));
    if (params.minutes === 1) key += '.one';
  }
  params.id = ref;
  const tech = [e.message, e.fix].filter(Boolean).join(' ');
  return { kind: 'error', text: t(key, params), reference: ref ? t('err.reference', { id: ref }) : '', technical: tech };
}

// Why the level-by-level view alone is missing: {why, retry}. A calculation that ran out of time keeps the section's own text (why '').
// The day's allowance used up, or a wait of more than a minute: asking again is refused the same way, so no retry button.
const LEVELING_TOMORROW = ['day', 'leveling_day', 'daily_cap', 'daily_cap_leveling'];
export function levelRefusal(err) {
  const e = err || {};
  if (!e.code || e.code === 'job_timeout') return { why: '', retry: true };
  const own = /leveling/.test(e.reason || '');               // these texts already say that the analysis stands
  return { why: errorView(e).text + (own ? '' : ' ' + t('level.failed.rest')), retry: !LEVELING_TOMORROW.includes(e.reason) && !(Number(e.retryAfter) > 60) };
}

// Codes that close new analyses for everyone: the page shows the banner and turns the upload zones off.
// /v1/meta can also say readonly or archived (the owner's end-of-life modes) and paused: they show the same texts.
const MODE_ALIAS = { readonly: 'unmaintained', archived: 'unmaintained', paused: 'read_only' };
// `paused` is a banner only: the gateway still takes uploads.
export const CLOSED_MODES = ['read_only', 'stopped', 'unmaintained', 'readonly', 'archived'];
export const isClosed = (code) => CLOSED_MODES.includes(code);

// Page-wide banner for /v1/meta `mode` (API-16): null when the service is normal.
export function modeBanner(mode) {
  const code = MODE_ALIAS[mode] || mode;
  return BANNERS[code] ? errorView({ code }).text : null;
}
