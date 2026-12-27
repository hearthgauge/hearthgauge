// The Improve page: the queue of questions, what is sent, what is refused before sending, what is never shown.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { en } from './helpers.mjs';
import { setDictionary, mergeDictionaries, extendDictionary } from '../../web/src/i18n.js';
import { FOR, HOW, readState, writeState, queue, nextOf, answerBody, reportBody, questionView, listView, reportView, changesView, filterView, doneView, metaState, priorText, countLeft } from '../../web/src/improve.js';
import { toHTML, textOf } from '../../web/src/vdom.js';

const web = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'web');
const json = (p) => JSON.parse(readFileSync(join(web, p), 'utf8'));
const words = json('src/i18n/en.improve.json');
setDictionary(mergeDictionaries([en, words]));
const { questions } = json('config/questions.json');
const Q = { id: 'bow', version: 2, title: 'Bow', ask: 'How many arrows?', steps: ['Shoot.'], answer: { type: 'number', unit: 'arrows', min: 0, max: 400, step: 1 }, context: [{ id: 'bab', label: 'Base Attack Bonus', min: 0, max: 40 }], for: ['bow'], topic: 'Ranged', minutes: 2 };
const C = { ...Q, id: 'dot', answer: { type: 'choice', options: [{ id: 'yes', label: 'Yes' }, { id: 'unsure', label: 'Not sure' }] }, context: [] };

test('the published questions hold only what the page shows', () => {
  assert.ok(questions.length >= 20);
  assert.equal(new Set(questions.map((q) => q.id)).size, questions.length);
  for (const q of questions) {
    assert.deepEqual(Object.keys(q).sort(), ['answer', 'ask', 'check', 'context', 'for', 'id', 'minutes', 'steps', 'title', 'topic', 'version'], q.id);
    assert.ok(q.steps.length >= 1 && q.steps.length <= 4, q.id);
    assert.ok(q.for.every((k) => FOR.includes(k) || k === 'any' || k === 'ki'), q.id + ' ' + q.for);
  }
});
test('what the game shows comes before what must be counted', () => {
  for (const who of ['', ...FOR]) {
    const kinds = queue(questions, who).map((q) => q.check);
    assert.deepEqual(kinds, [...kinds].sort().reverse(), who);
  }
});
test('every kind of character in the filter has a question of its own', () => {
  for (const who of FOR) assert.ok(queue(questions, who).some((q) => !q.for.includes('any')), who);
});
test('the queue keeps the order of the file and slips a question open to all in third place', () => {
  const mk = (id, who) => ({ id, for: [who] });
  const qs = [mk('a', 'melee'), mk('b', 'melee'), mk('c', 'melee'), mk('d', 'melee'), mk('x', 'any')];
  const list = queue(qs);
  assert.equal(list.length, qs.length);
  assert.ok(list[2].for.includes('any'));
  assert.deepEqual(list.filter((q) => !q.for.includes('any')).map((q) => q.id), ['a', 'b', 'c', 'd']);
});
test('next question: after the current one, wraps, null when all are answered', () => {
  const list = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
  assert.equal(nextOf(list, new Set(['a']), 'a').id, 'b');
  assert.equal(nextOf(list, new Set(['b', 'c']), 'c').id, 'a');
  assert.equal(nextOf(list, new Set(['a', 'b', 'c'])), null);
});
test('the address is checked: unknown question, filter, figure, build fields are dropped', () => {
  assert.deepEqual(readState('?q=bow&for=bow', ['bow']), { q: 'bow', who: 'bow', figure: '', build: {} });
  assert.deepEqual(readState('?q=__proto__&for=<b>&figure=x&level=99&engine=A%20B&v=zz&role=../x', ['bow']), { q: '', who: '', figure: '', build: {} });
  assert.equal(writeState({ q: 'bow', who: 'bow' }), '?for=bow&q=bow');
  assert.equal(writeState({}), '');
});
test('an answer: a typed number, only the fields of the contract', () => {
  assert.deepEqual(answerBody(Q, { value: ' 42 ', how: 'timed', context: { bab: '25' }, note: '', nick: ' Bob_1 ' }).body,
    { kind: 'answer', question: 'bow', version: 2, value: 42, how: 'timed', context: { bab: 25 }, nick: 'Bob_1' });
  assert.equal(answerBody({ ...Q, answer: { ...Q.answer, step: 0.1 } }, { value: '4,5', how: 'log' }).body.value, 4.5);
  assert.deepEqual(answerBody(C, { value: 'yes', how: 'memory' }).body, { kind: 'answer', question: 'dot', version: 2, value: 'yes', how: 'memory' });
});
test('an answer that cannot be right is stopped with one message per field', () => {
  for (const value of ['', 'abc', '401', '-1', '1e3', 'Infinity', '0x10', undefined]) assert.match(answerBody(Q, { value, how: 'log' }).errors.value, /from 0 to 400/, String(value));
  assert.deepEqual(Object.keys(answerBody(C, { value: 'constructor', nick: '<b>', context: {} }).errors), ['value', 'how', 'nick']);
  assert.match(answerBody(Q, { value: '1', how: 'log', context: { bab: '99' } }).errors['context-bab'], /from 0 to 40/);
});
test('a report: figure, what is seen, how; the name of the number only for the sheet', () => {
  assert.deepEqual(reportBody({ figure: 'sheet', stat: 'Armor Class', expected: '184', how: 'sheet' }, { level: 34 }).body,
    { kind: 'report', figure: 'sheet', stat: 'Armor Class', expected: '184', how: 'sheet', build: { level: 34 } });
  assert.equal('stat' in reportBody({ figure: 'damage', stat: 'x', expected: '1', how: 'log' }).body, false);
  assert.deepEqual(Object.keys(reportBody({}).errors), ['figure', 'expected', 'how']);
  assert.ok(reportBody({ figure: 'sheet', expected: '1', how: 'log' }).errors.stat);
});
test('a question on screen: labelled fields, error text tied to its field, "not sure" left to Skip', () => {
  const html = toHTML(questionView(Q));
  for (const [, id] of html.matchAll(/<(?:input|textarea)[^>]* id="([^"]+)"/g)) assert.ok(html.includes(`<label for="${id}">`), id);
  for (const [, id] of html.matchAll(/aria-describedby="([^"]+)"/g)) assert.ok(html.includes(`id="${id}"`), id);
  assert.equal((html.match(/type="radio" name="how"/g) || []).length, HOW.length);
  assert.ok(!textOf(questionView(C)).includes('Not sure'));
  assert.match(toHTML(questionView(Q, { closed: true })), /type="submit"[^>]* disabled/);
});
test('text from the files is text, never markup', () => {
  const bad = '<img src=x onerror=alert(1)>';
  const html = toHTML(questionView({ ...Q, ask: bad, steps: [bad] })) + toHTML(listView([{ ...Q, title: bad }], '', new Set(), null))
    + toHTML(changesView({ changes: [{ id: 'x', title: bad, before: bad, after: bad, answers: 2, source: bad, nicknames: [bad], date: '2026-12-23' }], refused: 1 }));
  assert.ok(!html.includes('<img'));
});
test('changes: empty, one with players only, one with a source', () => {
  assert.match(textOf(changesView({ changes: [], refused: 0 })), /Nothing yet/);
  assert.match(textOf(changesView(null)), /Nothing yet/);
  const row = { id: 'x', title: 'Bow', before: '30', after: '36', answers: 7, nicknames: ['Bob'], date: '2026-12-23' };
  const out = textOf(changesView({ changes: [{ ...row, source: 'players only' }, { ...row, answers: 1, source: 'release notes 81.4' }], refused: 2 }));
  assert.match(out, /30 became 36/);
  assert.match(out, /7 answers, no written source, players only\. Thanks to Bob\./);
  assert.match(out, /1 answer, confirmed by release notes 81\.4\./);
  assert.match(out, /2 other sets of answers/);
});
test('every text key used by the page exists, and no key is left over', () => {
  const src = readFileSync(join(web, 'src/improve.js'), 'utf8') + readFileSync(join(web, 'improve.html'), 'utf8');
  for (const [, k] of src.matchAll(/['"](improve\.[a-z_.]+[a-z_])['"]/g)) if (!Object.keys(words).some((w) => w === k || w.startsWith(k + '.'))) assert.fail(k);
  for (const k of Object.keys(words)) assert.ok(src.includes(k) || src.includes(k.replace(/\.[a-z_]+$/, '')), k);
  assert.throws(() => extendDictionary({ 'nav.check': 'x' }), /duplicate_key/);
  toHTML(filterView('bow', null)); toHTML(doneView()); toHTML(reportView({ figure: 'sheet', build: { level: 3 } }));
});

test('a number off the step is stopped on the page with its own message, not sent', () => {
  assert.match(answerBody(Q, { value: '35.5', how: 'log' }).errors.value, /whole number/);
  const tenths = { ...Q, answer: { ...Q.answer, max: 20, step: 0.1 } };
  assert.match(answerBody(tenths, { value: '1.25', how: 'log' }).errors.value, /steps of 0\.1/);
  assert.equal(answerBody(tenths, { value: '1.2', how: 'log' }).body.value, 1.2);
  assert.equal(answerBody(tenths, { value: '3', how: 'log' }).body.value, 3);
});
test('on a narrow screen the steps are folded, so the answer box comes up the page', () => {
  assert.match(toHTML(questionView(Q, { wide: true })), /<details class="steps" open>/);
  assert.match(toHTML(questionView(Q, { wide: false })), /<details class="steps">/);
});
test('the list of questions is a labelled, focusable scroll box', () => {
  assert.match(toHTML(listView([Q], '', new Set(), null)), /<div class="qs" tabindex="0" role="group" aria-label="Open questions"><h3 class="cap qs-h" id="qs-look">Read it on your screen<\/h3><ul aria-labelledby="qs-look">/);
});
test('the state of the answers service: open, closed, or unreachable is not closed', async () => {
  const boot = { ok: true, site: { apiBase: 'https://api.test' } };
  const reply = (body, ok = true) => async () => ({ ok, status: ok ? 200 : 500, json: async () => body, headers: new Headers() });
  assert.equal(await metaState(boot, 50, reply({ answers: 'open' })), 'open');
  assert.equal(await metaState(boot, 50, reply({ answers: 'closed' })), 'closed');
  assert.equal(await metaState(boot, 50, async () => { throw new TypeError('offline'); }), 'down');
  assert.equal(await metaState(boot, 50, reply({}, false)), 'down');
  assert.equal(await metaState(boot, 20, () => new Promise(() => {})), 'down');
});
test('everything a link adds to a report is written on the form', () => {
  const build = { engine: 'melee-thf', role: 'melee', level: 34, engine_version: '0123456789abcdef' };
  assert.match(textOf(reportView({ build })), /Sent with it, from your result: level 34, melee, melee-thf, version 01234567\./);
  assert.doesNotMatch(textOf(reportView({})), /Sent with it/);
});

test('an answered question says what this browser remembers, and that sending again replaces it', () => {
  assert.equal(priorText(Q, { id: 'a', code: 'c', q: 'bow', value: 42 }), 'You answered 42. Sending again replaces it.');
  assert.equal(priorText(C, { id: 'a', code: 'c', q: 'dot', value: 'yes' }), 'You answered Yes. Sending again replaces it.');
  assert.match(priorText(Q, { id: 'a', code: 'c', q: 'bow' }), /^You answered this one before\. Sending again replaces it\.$/);
  assert.equal(priorText(Q, null), '');
  assert.match(textOf(questionView(Q, { prior: priorText(Q, { value: 7 }) })), /You answered 7\. Sending again replaces it\./);
  assert.doesNotMatch(textOf(questionView(Q)), /Sending again/);
  assert.doesNotMatch(toHTML(questionView(Q, { prior: priorText(Q, { value: '<b>x</b>' }) })), /<b>x/);
});
test('the count of open questions drops what is answered', () => {
  assert.equal(countLeft([{ id: 'a' }, { id: 'b' }, { id: 'c' }], new Set(['b', 'zz'])), 2);
  assert.equal(words['improve.left'], '{n} left');
});
test('the nickname hint and its error state the same rule', () => {
  const rule = /^(Use )?2 to 24 letters, digits, spaces, dots, dashes or underscores\./;
  assert.match(words['improve.nick.help'], rule);
  assert.match(words['improve.need.nick'], rule);
  assert.match(answerBody(Q, { value: '1', how: 'log', nick: 'x' }).errors.nick, rule);
  assert.ok(answerBody(Q, { value: '1', how: 'log', nick: 'Ab Cd' }).body);
});
test('a note has a counter and a place for the limit message, on an answer and on a report', () => {
  for (const html of [toHTML(questionView(Q)), toHTML(reportView({}))]) {
    assert.match(html, /maxlength="280"/);
    assert.match(html, /0 of 280 characters/);
    assert.match(html, /id="(ask|wrong)-note-limit"[^>]*role="status"|role="status"[^>]*id="(ask|wrong)-note-limit"/);
  }
  assert.match(words['improve.note.limit'], /limit, \{max\} characters/);
});
test('"shots in 30 seconds" and the other counts of a timed run cannot be zero', () => {
  for (const id of ['bow-shots-30s', 'thrower-throws-30s', 'thrower-throws-30s-maxspeed', 'repeater-bolts-30s']) {
    const q = questions.find((x) => x.id === id);
    if (!q) continue;
    assert.equal(q.answer.min, 1, id);
    assert.match(answerBody(q, { value: '0', how: 'timed' }).errors.value, /from 1 to/, id);
    assert.ok(answerBody(q, { value: '1', how: 'timed' }).body, id);
  }
  assert.equal(questions.find((x) => x.id === 'repeater-bolts-30s').answer.min, 1);
});
test('the page keeps the confirmation in view and gives a report the same "Take it back"', () => {
  const src = readFileSync(join(web, 'src/improve.js'), 'utf8');
  assert.match(src, /undoable\('wrong-status'/);
  assert.match(src, /\$\('ask-status'\)\.textContent \? \$\('ask-status'\)/);
});
