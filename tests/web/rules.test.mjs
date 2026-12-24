import test from 'node:test';
import assert from 'node:assert/strict';
import { setup, fixture } from './helpers.mjs';
import { adaptReport } from '../../web/src/adapter.js';
import { ruleState, ruleHeadline, legalLine, groupChecks, groupFindings, withNotes, leastCertain } from '../../web/src/rules.js';

setup();

// The rendering of the rule check is in answers.test.mjs (ruleSection). Here: the state, the words, the grouping of notes.
test('one error, one warn, one info: the adapter puts errors first and the state is "issues"', () => {
  const vm = adaptReport(fixture('v13_rules'));
  assert.deepEqual(vm.rules.checks.map((c) => c.severity), ['error', 'warn', 'info']);
  assert.equal(ruleState(vm.rules), 'issues');
  assert.equal(ruleHeadline(vm.rules), 'Not legal under the rules we check');
});

test('rules block absent: unknown, and nothing is synthesised from warnings', () => {
  const r = fixture('v10_old'); r.warnings = ['some warning'];
  const vm = adaptReport(r);
  assert.equal(vm.rules, null);
  assert.equal(ruleState(vm.rules), 'unknown');
  assert.equal(ruleHeadline(vm.rules), 'We could not check the rules for this build.');
  assert.equal(ruleState({ status: 'not_checked', checks: [] }), 'unknown');
});

test('ok, not_checked and the legality wording (D-R0-8)', () => {
  assert.equal(ruleHeadline({ status: 'ok', checks: [] }), 'Legal under the rules we check');
  assert.equal(ruleHeadline({ status: 'not_checked', checks: [] }), 'We could not check the rules for this build.');
  assert.equal(ruleHeadline({ status: 'issues', checks: [{ severity: 'error' }] }), 'Not legal under the rules we check');
  assert.equal(ruleHeadline({ status: 'ok', checks: [{ severity: 'warn' }] }), '1 point to check');                 // a remark is never a broken rule, and never "no rule broken" above it
  assert.equal(ruleHeadline({ status: 'ok', checks: [{ severity: 'warn' }, { severity: 'warn' }] }), '2 points to check');
  assert.equal(ruleHeadline({ status: 'ok', checks: [{ severity: 'info' }] }), 'Legal under the rules we check');   // a note is not a problem
  assert.equal(ruleState({ status: 'ok', checks: [{ severity: 'warn' }] }), 'warn');
  assert.equal(ruleState({ status: 'ok', checks: [{ severity: 'info' }] }), 'ok');
});

test('the legal line of the forum text carries the not-tested-in-game sentence', () => {
  assert.equal(legalLine({ status: 'ok', checks: [] }), 'Legal under the rules we check. Checked against DDO Builder rules, not tested in game.');
  assert.equal(legalLine({ status: 'issues', checks: [{ severity: 'error' }] }), 'Not legal under the rules we check');
});


test('withNotes: the statement with its count of points to check, the same words on the page and in the forum text', () => {
  assert.equal(withNotes(0), 'No rule broken');
  assert.equal(withNotes(1), '1 point to check');
  assert.equal(withNotes(2), '2 points to check');
  assert.equal(withNotes(12), '12 points to check');
  for (const n of [1, 2, 12]) assert.doesNotMatch(withNotes(n), /No rule broken/);
  const warn = (key, subject) => ({ severity: 'warn', evidence: 'E', msg: { key, params: { subject } } });
  const rules = { status: 'ok', checks: [warn('a', 'x'), warn('a', 'y'), warn('b', 'z'), { severity: 'info', evidence: 'D', msg: { key: 'c' } }] };
  const onPage = withNotes(groupFindings(rules.checks).filter((c) => c.severity === 'warn').length);       // what ruleSection prints
  assert.equal(onPage, '2 points to check');                           // three warnings of two kinds are two notes
  assert.equal(ruleHeadline(rules), onPage);
  assert.equal(legalLine(rules), onPage);
});

test('the word legal is only ever said for a build that was checked, and never alone', () => {
  for (const rules of [null, { status: 'not_checked', checks: [] }, { status: 'ok', checks: [{ severity: 'warn' }] }]) assert.doesNotMatch(ruleHeadline(rules), /legal/i);
  for (const rules of [{ status: 'ok', checks: [] }, { status: 'issues', checks: [{ severity: 'error' }] }]) assert.match(ruleHeadline(rules), /under the rules we check/);
});

test('the least certain letter of a group is the one that is printed (D over C over M over E)', () => {
  assert.equal(leastCertain(['E', 'D', 'C']), 'D');
  assert.equal(leastCertain(['E', 'C', 'M']), 'C');
  assert.equal(leastCertain(['M', 'E']), 'M');
  assert.equal(leastCertain(['E', 'E']), 'E');
  assert.equal(leastCertain(['E', '?']), '?');                              // an unknown letter is treated as the least certain
  assert.equal(leastCertain([]), 'E');
});

test('"your file does not give X" notes are one finding, with the least certain letter and the names of all the inputs', () => {
  const note = (input, evidence) => ({ severity: 'info', evidence, msg: { key: 'rule.meta.undeclared', raw: 'raw ' + input, params: { input } } });
  const other = { severity: 'error', evidence: 'E', msg: { key: 'rule.error_one', raw: '', params: {} } };
  const out = groupChecks([note('a', 'E'), other, note('b', 'D'), note('c', 'C')]);
  assert.equal(out.length, 2);
  assert.equal(out[0].evidence, 'D');
  assert.deepEqual(out[0].msg.params.names, ['a', 'b', 'c']);
  assert.equal(out[1], other);
  assert.deepEqual(groupChecks([note('a', 'E'), other]).length, 2);          // one note alone is left as it is
});

test('groupFindings: findings of one kind and severity are one line with what each is about, the least certain letter and how many they stand for', () => {
  const f = (key, subject, over = {}) => ({ severity: 'error', evidence: 'E', msg: { key, params: { subject } }, ...over });
  const out = groupFindings([f('too_many', 'Power Attack'), f('other', 'Cleave'), f('too_many', 'Cleave', { evidence: 'M' }), f('too_many', 'Power Attack', { evidence: 'D' })]);
  assert.equal(out.length, 2);
  assert.deepEqual(out[0].about, ['Power Attack', 'Cleave']);                // a subject is named once
  assert.equal(out[0].count, 3);                                            // but three findings were made
  assert.equal(out[0].evidence, 'D');
  assert.deepEqual(out[1].about, ['Cleave']);
  assert.equal(out[1].count, 1);
  assert.equal(groupFindings([f('k', 'a'), f('k', 'b', { severity: 'warn' })]).length, 2);   // an error and a warning of one kind stay apart
});

test('groupFindings: no key, no subject or a free input means nothing to merge on or to name', () => {
  const plain = [{ severity: 'warn', evidence: 'E' }, { severity: 'warn', evidence: 'E' }];
  assert.equal(groupFindings(plain).length, 2);                              // no message at all: each one stands alone
  const bare = (key) => ({ severity: 'warn', evidence: 'E', msg: { key } });
  const one = groupFindings([bare('k'), bare('k')]);
  assert.equal(one.length, 1);
  assert.deepEqual(one[0].about, []);
  assert.equal(one[0].count, 2);
  const typed = (input) => ({ severity: 'info', evidence: 'E', msg: { key: 'k', params: { subject: 'S' + input, input } } });
  assert.deepEqual(groupFindings([typed('a'), typed('b')])[0].about, []);    // a note about an input is not a subject
  assert.deepEqual(groupFindings([]), []);
});

test('groupFindings: the assumed-input notes become one finding first, and that finding is never merged with another kind', () => {
  const note = (input) => ({ severity: 'info', evidence: 'D', msg: { key: 'rule.meta.undeclared', raw: 'r', params: { input } } });
  const out = groupFindings([note('a'), note('b'), note('c')]);
  assert.equal(out.length, 1);
  assert.equal(out[0].msg.key, 'rules.assumed');
  assert.deepEqual(out[0].msg.params.names, ['a', 'b', 'c']);
  assert.equal(out[0].count, 1);
  assert.equal(groupFindings([note('a'), note('b'), { severity: 'info', evidence: 'D', msg: { key: 'rules.assumed' } }]).length, 2);
});
