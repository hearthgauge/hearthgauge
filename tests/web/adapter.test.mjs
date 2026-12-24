import test from 'node:test';
import assert from 'node:assert/strict';
import { setup, fixture, ctx, FIXTURES } from './helpers.mjs';
import { toHTML } from '../../web/src/vdom.js';
import { adaptReport, adaptMeta, SchemaError } from '../../web/src/adapter.js';
import { renderVerdict } from '../../web/src/verdict.js';

setup();

test('schema 1.0, 1.2 and 1.3 all render through the same adapter', () => {
  for (const name of FIXTURES) {
    const vm = adaptReport(fixture(name));
    assert.match(vm.build.name, (/^(Test Build|Synthetic)/));
    assert.doesNotThrow(() => toHTML(renderVerdict(vm, ctx())), name);
  }
  assert.deepEqual(adaptReport(fixture('v10_old')).schema, { major: 1, minor: 0 });
  assert.deepEqual(adaptReport(fixture('v13_rules')).schema, { major: 1, minor: 3 });
});

test('1.0 and 1.2 carry no rules block: view model says null, nothing is invented', () => {
  assert.equal(adaptReport(fixture('v10_old')).rules, null);
  assert.equal(adaptReport(fixture('melee_c')).rules.checks.length, 3);   // real 1.3 output: three info assumptions
  assert.equal(adaptReport(fixture('v13_rules')).rules.checks.length, 3);
});

test('1.3 *_key fields select catalogue text; without them the text is a collapsed Technical note', () => {
  const r13 = adaptReport(fixture('v13_rules'));
  assert.equal(r13.confidence.reasons[0].key, 'conf.uncalibrated');
  const r12 = adaptReport(fixture('v10_old'));
  assert.equal(r12.confidence.reasons[0].key, null);
  const keyed = fixture('tank_unscored'); keyed.not_scored.reason_key = 'conf.uncalibrated';
  assert.equal(adaptReport(keyed).notScored.key, 'conf.uncalibrated');
});

test('unknown additive fields are ignored (forward compatibility)', () => {
  const r = fixture('melee_c'); r.schema_version = '1.9'; r.future_block = { x: 1 }; r.build.future = 'y';
  assert.doesNotThrow(() => renderVerdict(adaptReport(r), ctx()));
});

test('a different major version and a wrong kind are refused', () => {
  assert.throws(() => adaptReport({ ...fixture('melee_c'), schema_version: '2.0' }), SchemaError);
  assert.throws(() => adaptReport({ ...fixture('melee_c'), kind: 'comparison' }), SchemaError);
  assert.throws(() => adaptReport(null), SchemaError);
});

test('missing optional parts do not throw', () => {
  const r = fixture('melee_c'); delete r.detail; delete r.confidence; delete r.scenarios; delete r.skull_held;
  const vm = adaptReport(r);
  assert.equal(vm.skull, null);
  assert.doesNotThrow(() => renderVerdict(vm, ctx()));
});

test('meta: server values win, site.json constants fill the gaps', () => {
  const fb = { skullTolerance: 3, calibratedOnUpdate: '81.3' };
  assert.deepEqual(adaptMeta(null, fb), { skullTolerance: 3, calibratedOnUpdate: '81.3', claimsState: null, releaseId: null, mode: 'normal', fromServer: false });
  const m = adaptMeta({ skull_tolerance: 2, calibrated_on_update: '82.1', claims_state: 'S1', mode: 'read_only' }, fb);
  assert.deepEqual([m.skullTolerance, m.calibratedOnUpdate, m.claimsState, m.mode], [2, '82.1', 'S1', 'read_only']);
});

test('1.3.1 name_key and message_key: engine and role names and the freshness sentence are read as messages', () => {
  const raw = fixture('synth_handwraps');
  const vm = adaptReport({ ...raw, freshness: { ...raw.freshness, state: 'behind', days: 9, message: 'x', message_key: 'freshness.behind', message_params: { update: '82.0.1', latest: '82.1', n: 9 } } });
  assert.deepEqual([vm.engine.name.key, vm.role.name.key], ['engine.handwraps', 'role.melee']);
  assert.equal(vm.freshness.message.key, 'freshness.behind');
  assert.deepEqual(vm.freshness.message.params, { update: '82.0.1', latest: '82.1', n: 9 });
  const bare = adaptReport({ ...raw, engine: { ...raw.engine, name: undefined, name_key: undefined } });
  assert.equal(bare.engine.name.key, null);        // an older report: the display name falls back to the engine value
});
