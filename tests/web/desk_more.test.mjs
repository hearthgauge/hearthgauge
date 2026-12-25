// A ranking the server stopped at its budget, and what a downloaded file cannot hold.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { extendDictionary } from '../../web/src/i18n.js';

for (const f of ['en.bench.json', 'en.bench.slot.json']) extendDictionary(JSON.parse(readFileSync(new URL('../../web/src/i18n/' + f, import.meta.url))));
const { joined } = await import('../../web/src/desk/slot/runner.js');
const { rankView } = await import('../../web/src/desk/slot/rank.js');
const { shareView } = await import('../../web/src/desk/share.js');

const text = (v) => (Array.isArray(v) ? v.map(text).join(' ') : v === null || v === undefined || v === false ? '' : typeof v === 'object' ? text(v.children) : String(v));
const has = (v, act) => (Array.isArray(v) ? v.some((x) => has(x, act)) : !!v && typeof v === 'object' && (JSON.stringify(v.props || v.attrs || {}).includes(`"${act}"`) || has(v.children, act)));

const row = (name, dps) => ({ name, dps, dps_pct: 1, ehp_pct: 0, min_level: 1, note: '', rules_ok: true, sets_gained: [], sets_lost: [], source: {} });
const doc = { damage: { total: { evidence: 'D' } }, defence: { skull: 6, rows: [{ evidence: 'D' }] } };
const result = { rows: [row('a', 10)], notes: [], screened: 9, priced: 1, partial: true, computed: 1, of: 5, cursor: 'x' };

test('a partial ranking says how far it is and offers the rest', () => {
  const view = rankView(result, { stale: false, hidden: 0, left: null, out: 0, caption: 'c', doc });
  assert.match(text(view), /1 of 5 computed: those a quick check put highest\./);
  assert.ok(has(view, 'try-more'));
  assert.ok(!has(rankView({ ...result, cursor: null }, { stale: false, hidden: 0, left: null, out: 0, caption: 'c', doc }), 'try-more'), 'no cursor, no key');
  const all = joined(result, { rows: [row('b', 20)], notes: [], partial: false, computed: 2, of: 2, cursor: null });
  assert.deepEqual(all.rows.map((r) => r.name), ['b', 'a']);
  assert.equal(all.priced, 2);
});

test('the download key waits for the server, and goes when the file cannot be written', () => {
  const state = { kind: 'file', link: '', gearChanged: true, exported: { status: 'wait' }, post: '', said: {}, share: null, busy: '' };
  assert.ok(!has(shareView(state), 'save-file'));
  const exported = { status: 'ok', data: { changes: [], warnings: [], build_text: 'b', gear_text: 'g', file_differs: [{ code: 'main_hand_empty', text: 'The main hand.', names: [] }] } };
  assert.ok(has(shareView({ ...state, exported }), 'save-file'));
  assert.match(text(shareView({ ...state, exported })), /The main hand\./);
  const refused = shareView({ ...state, exported, refused: 'This gear cannot be written.' });
  assert.ok(!has(refused, 'save-file'));
  assert.match(text(refused), /cannot be written/);
});

test('rows that change nothing go behind one line, ties on damage are ordered by survival', async () => {
  const { byWhatChanges } = await import('../../web/src/desk/slot/rank.js');
  const flat = (name) => ({ ...row(name, 0), dps_pct: 0 });
  const got = byWhatChanges([flat('a'), flat('b'), { ...flat('tough'), ehp_pct: 5 }, flat('c'), row('more', 10)]);
  assert.deepEqual(got.rows.map((r) => r.name), ['more', 'tough']);
  assert.deepEqual(got.ties.map((r) => r.name), ['a', 'b', 'c']);
  assert.deepEqual(byWhatChanges([flat('a'), flat('b')]).ties, []);
});
