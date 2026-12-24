import test from 'node:test';
import assert from 'node:assert/strict';
import { setup, fixture } from './helpers.mjs';
import { adaptReport } from '../../web/src/adapter.js';
import { reportHref, renderReportLink } from '../../web/src/report_link.js';
import { readState } from '../../web/src/improve.js';
import { toHTML } from '../../web/src/vdom.js';

setup();
const vm = adaptReport(fixture('melee_c'));

test('the link opens the report form with the kind of build and the engine version, and nothing of the build itself', () => {
  const u = new URL(reportHref(vm), 'https://example.invalid');
  assert.equal(u.pathname + u.hash, '/improve#report');
  assert.deepEqual([...u.searchParams.keys()].sort(), ['engine', 'level', 'role', 'v']);
  assert.ok(!u.search.includes(encodeURIComponent(vm.build.name)));
  assert.match(toHTML(renderReportLink({ vm })), /<a class="btn btn-quiet" href="\/improve\?[^"]+#report">This is not what I see in game<\/a>/);
});
test('the Improve page reads back what the link carries', () => {
  const u = new URL(reportHref(vm), 'https://example.invalid');
  assert.deepEqual(readState(u.search).build, { engine: vm.engine.value, role: vm.role.value, level: vm.build.level, engine_version: vm.stamps.engineVersion });
});
test('a report without engine, role or level still links', () => {
  assert.equal(reportHref({}), '/improve#report');
});
