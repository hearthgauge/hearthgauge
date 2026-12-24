import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { loadPolicy, fillPolicy, policyLine } from '../../web/src/policy.js';
import { site } from './helpers.mjs';

const file = fileURLToPath(new URL('../../web/config/policy.json', import.meta.url));
const policy = JSON.parse(readFileSync(file, 'utf8'));

test('policy lines come from the strings file; placeholders are filled from site.json, unknown ones stay visible', () => {
  assert.equal(policyLine(policy, 'upload_notice', site), policy.upload_notice);
  assert.equal(fillPolicy('{{NAME}} by {{PUBLISHER}}', { name: 'Tool' }), 'Tool by {{PUBLISHER}}');
  assert.equal(fillPolicy('{{NAME}}', {}), '{{NAME}}');
  assert.equal(policyLine({}, 'footer_line', site), '');
  assert.equal(policyLine(null, 'footer_line', site), '');
});

test('the footer line names the non-affiliation; the loader never throws', async () => {
  assert.match(policyLine(policy, 'footer_line', { name: 'Tool' }), /^Tool is an unofficial fan project, not affiliated/);
  assert.deepEqual(await loadPolicy('x', async () => { throw new Error('offline'); }), {});
  assert.deepEqual(await loadPolicy('x', async () => ({ ok: false })), {});
});
