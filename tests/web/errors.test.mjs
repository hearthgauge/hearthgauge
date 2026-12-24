import test from 'node:test';
import assert from 'node:assert/strict';
import { setup, en } from './helpers.mjs';
import { errorView, modeBanner, ERROR_CODES } from '../../web/src/errors.js';

setup();

test('every row of the 4.4 table maps to its exact text', () => {
  const rows = {
    input_rejected: 'This file could not be read as a DDO Builder file. Please export it again from DDO Builder (File > Save) and retry.',
    bad_request: 'The request was not valid. Reload the page and try again.',
    incompatible_answers: 'The request was not valid. Reload the page and try again.',
    unsupported_engine: 'This build type is not supported yet.',
    payload_too_large: 'This file is larger than 4 MB. Character files are usually well below that; please check you chose the right file.',
    busy: 'The service is busy right now. Please retry in a minute.',
    job_timeout: 'This build took too long to analyse and was stopped. Try again; if it keeps failing, report it with the reference below.',
    release_mismatch: 'Upload the older build again.',
    gone: 'This result has expired. Upload the build again.',
    not_found: 'Not found. Check the link.',
    pass_required: 'Verification is needed. Complete the check and retry.',
    forbidden: 'Wrong delete code. Use the delete link you received when you shared.',
    link_not_supported: 'Hearthgauge reads the .DDOBuild file, not a link. In DDO Builder choose File, then Save, and drop the saved file here.',
  };
  for (const [code, text] of Object.entries(rows)) assert.equal(errorView({ code }).text, text, code);
});

test('rate limit reads Retry-After in minutes; daily cap is a busy variant', () => {
  assert.equal(errorView({ code: 'rate_limited', retryAfter: 600 }).text, 'You have reached the hourly limit. Try again in 10 minutes.');
  assert.match(errorView({ code: 'rate_limited', retryAfter: 61 }).text, /in 2 minutes/);
  assert.match(errorView({ code: 'rate_limited' }).text, /in 1 minute\./);
  assert.equal(errorView({ code: 'busy', reason: 'daily_cap' }).text, "We have reached today's analysis capacity. Please come back tomorrow.");
  assert.equal(errorView({ code: 'busy', reason: 'queue' }).text, en['err.busy']);
});

test('internal errors and network failures carry the reference when there is one', () => {
  for (const code of ['internal_error', 'data_error', 'network', 'whatever']) {
    const v = errorView({ code, requestId: 'abc123' });
    assert.equal(v.text, 'Something broke on our side (reference abc123).');
    assert.equal(v.reference, 'Reference: abc123');
  }
  assert.equal(errorView({ code: 'network' }).text, 'Something broke on our side.');
});

test('API message and fix go to the collapsed technical details, not the user text', () => {
  const v = errorView({ code: 'input_rejected', message: 'bad xml at line 3', fix: 'export again' });
  assert.equal(v.technical, 'bad xml at line 3 export again');
  assert.doesNotMatch(v.text, /bad xml/);
});

test('maintenance banners', () => {
  assert.equal(modeBanner('read_only'), 'Calculations are paused for maintenance.');
  assert.equal(modeBanner('stopped'), 'This service is stopped.');
  assert.match(modeBanner('unmaintained'), /no longer being updated/);
  assert.equal(modeBanner('normal'), null);
  assert.equal(errorView({ code: 'stopped' }).kind, 'banner');
});

test('every error code has a text key in en.json', () => {
  for (const code of ERROR_CODES) assert.ok(errorView({ code, requestId: 'x' }).text.length > 5, code);
});

test('gateway mode values readonly, archived and paused show a banner; paused leaves uploads on', async () => {
  const { isClosed } = await import('../../web/src/errors.js');
  for (const m of ['readonly', 'archived']) { assert.ok(modeBanner(m), m); assert.equal(isClosed(m), true, m); }
  assert.ok(modeBanner('paused'));
  assert.equal(isClosed('paused'), false);
  assert.match(modeBanner('archived'), /no longer being updated/);
  assert.equal(modeBanner('cache_only'), null);
});

test('each refusal reason of the gateway has its own text, and an unknown reason keeps the text of its code', () => {
  const text = (code, reason, retryAfter) => errorView({ code, reason, retryAfter }).text;
  assert.match(text('rate_limited', 'hour', 600), /hourly limit. Try again in 10 minutes/);
  assert.match(text('rate_limited', 'day', 40000), /for today. Try again tomorrow/);
  assert.match(text('rate_limited', 'leveling_hour', 600), /^The level-by-level view is limited to a few builds an hour\. It is back in 10 minutes\./);
  assert.match(text('rate_limited', 'leveling_hour', 20), /in 1 minute\./);
  assert.match(text('rate_limited', 'leveling_day', 40000), /^The level-by-level view is limited to a few builds a day\. It is back tomorrow\./);
  assert.match(text('rate_limited', 'inflight', 2), /still running/);
  assert.match(text('busy', 'daily_cap_leveling', 40000), /level-by-level view is used up/);
  for (const r of ['constructor', '__proto__', 'new_reason']) assert.equal(text('busy', r), en['err.busy'], r);
});

test('the page covers every reason listed in gateway/api-errors.json', async () => {
  const { readFileSync } = await import('node:fs');
  const api = JSON.parse(readFileSync(new URL('../../gateway/api-errors.json', import.meta.url), 'utf8'));
  const own = { rate_limited: Object.keys(api.rate_limited_reasons), busy: Object.keys(api.busy_reasons) };
  for (const [code, reasons] of Object.entries(own)) {
    const texts = new Set(reasons.map((reason) => errorView({ code, reason, retryAfter: 600 }).text));
    assert.ok(reasons.length > 1 && texts.size >= reasons.length - (code === 'busy' ? 1 : 0), `${code}: ${reasons} share a text`);
  }
});

test('the table of refusals in docs/api.md quotes the page texts word for word', async () => {
  const { readFileSync } = await import('node:fs');
  const rows = readFileSync(new URL('../../docs/api.md', import.meta.url), 'utf8').split('\n').map((l) => l.split('|').map((c) => c.trim()))
    .filter((c) => c.length === 8 && /^`err\.[a-z_.]+`$/.test(c[6]));
  assert.ok(rows.length >= 8, `${rows.length} rows`);
  for (const c of rows) assert.equal(c[5], en[c[6].slice(1, -1)], c[6]);
});
