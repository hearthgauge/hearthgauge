import test, { mock } from 'node:test';
import assert from 'node:assert/strict';
import { setup, FIXTURES, fixture, ctx } from './helpers.mjs';
import { h, textOf, toHTML } from '../../web/src/vdom.js';
import { badgeState, badgeWord, fig, unlabelled, tooltipReduce, fmtIndex, fmtSkull, legendText, resetIds } from '../../web/src/evidence.js';
import { adaptReport } from '../../web/src/adapter.js';
import { renderVerdict } from '../../web/src/verdict.js';

setup();

test('letters map to the three badge words', () => {
  assert.deepEqual(['E', 'M', 'C', 'D'].map(badgeState), ['verified', 'estimate', 'estimate', 'guess']);
  assert.equal(badgeWord('verified'), 'Verified rule');
  assert.equal(badgeWord('estimate'), 'Estimate');
  assert.equal(badgeWord('guess'), 'Rough guess');
  assert.equal(badgeState('?'), 'guess');
});

test('tooltip text comes from the dictionary; the button is a word, the letter lives in the tooltip', () => {
  resetIds();
  const html = toHTML(fig('R5 to R10', 'C'));
  assert.match(html, /role="tooltip"/);
  assert.match(html, /set from a few player reports/);
  assert.match(html, /<button type="button" class="ev ev-C"[^>]*aria-label="estimate: what this means">estimate<\/button>/);
  assert.doesNotMatch(legendText('C'), /calibrated/i);
  assert.match(legendText('C'), /^C: /);                                    // where the letter is shown, the legend says how word and letter relate
});

test('evidence words: one per letter, an unknown letter is the roughest, and a word is never a bare letter', () => {
  const word = (letter) => toHTML(fig('1', letter)).match(/<button[^>]*>([^<]*)<\/button>/)[1];
  assert.deepEqual(['E', 'M', 'C', 'D'].map(word), ['exact', 'modeled', 'estimate', 'rough']);
  assert.equal(word('?'), 'rough');
  assert.equal(word(undefined), 'rough');
  assert.match(toHTML(fig('1', '?')), /class="ev ev-D"/);
  for (const letter of ['E', 'M', 'C', 'D']) assert.match(legendText(letter), new RegExp('^' + letter + ': '));   // letters stay in the legend, as the tool and the API name them
});

test('tooltip reducer: click, open, Escape and outside click', () => {
  assert.equal(tooltipReduce(null, { type: 'toggle', id: 'a' }), 'a');
  assert.equal(tooltipReduce('a', { type: 'toggle', id: 'a' }), null);
  assert.equal(tooltipReduce('a', { type: 'open', id: 'b' }), 'b');
  assert.equal(tooltipReduce('b', { type: 'escape' }), null);
  assert.equal(tooltipReduce('b', { type: 'outside' }), null);
});

test('number formatting: en-US, one decimal for the index, skulls rounded half away from zero', () => {
  assert.equal(fmtIndex(1234.56), '1,234.6');
  assert.equal(fmtIndex(3), '3.0');
  assert.equal(fmtSkull(7.5), 'R8');
  assert.equal(fmtSkull(7.49), 'R7');
});

test('unlabelled() flags a bare number and accepts labelled and plain ones', () => {
  assert.deepEqual(unlabelled(h('p', null, 'Index 31.0')), ['Index 31.0']);
  assert.deepEqual(unlabelled(h('p', null, fig('31.0', 'D'))), []);
  assert.deepEqual(unlabelled(h('p', { 'data-plain': true }, 'Level 34')), []);
  assert.deepEqual(unlabelled(h('p', null, 'no digits here')), []);
});

for (const name of FIXTURES) {
  test(`unlabelled() is empty on the rendered verdict: ${name}`, () => {
    const tree = renderVerdict(adaptReport(fixture(name)), ctx());
    assert.deepEqual(unlabelled(tree), []);
    assert.match(textOf(tree), /\S/);
  });
}

test('tooltip reducer: click is open-only (a tap fires hover, focus, click)', () => {
  assert.equal(tooltipReduce(null, { type: 'click', id: 'a' }), 'a');
  assert.equal(tooltipReduce('a', { type: 'click', id: 'a' }), 'a');
});

// Event-sequence test against a minimal DOM stub (no browser in node): the real wiring code runs.
const multi = (l) => (t, f) => { const all = (l['_' + t] = l['_' + t] || []); all.push(f); l[t] = (...a) => all.forEach((g) => g(...a)); };
function stubDom() {
  const listeners = new Map();
  const mk = (id) => { const l = {}; return { dataset: { ev: id }, attrs: {}, l, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener: multi(l) }; };
  const btn = mk('ev-1');
  const tipL = {};
  const tip = { hidden: true, l: tipL, addEventListener: multi(tipL) };
  const doc = { addEventListener(t, f) { listeners.set(t, f); }, removeEventListener() {}, getElementById: () => tip };
  const root = { querySelectorAll: () => [btn] };
  return { btn, tip, doc, root, listeners };
}
test('wireTooltips: hover then click, and focus then Enter, leave the tooltip open', async () => {
  const { wireTooltips } = await import('../../web/src/evidence.js');
  const d = stubDom();
  wireTooltips(d.root, d.doc);
  const e = { stopPropagation() {} };
  d.btn.l.mouseenter(); assert.equal(d.tip.hidden, false);
  d.btn.l.focus(); d.btn.l.click(e); assert.equal(d.tip.hidden, false);
  d.listeners.get('keydown')({ key: 'Escape' }); assert.equal(d.tip.hidden, true);
  d.btn.l.focus(); d.btn.l.click(e); assert.equal(d.tip.hidden, false);   // Enter on a button is a click
  d.listeners.get('click')(); assert.equal(d.tip.hidden, true);
});

test('wireTooltips: the bubble stays while the pointer goes from the word to the bubble, and closes a moment after it leaves both', async () => {
  const { wireTooltips } = await import('../../web/src/evidence.js');
  mock.timers.enable({ apis: ['setTimeout'] });
  try {
    const d = stubDom();
    wireTooltips(d.root, d.doc);
    d.btn.l.mouseenter(); assert.equal(d.tip.hidden, false);
    d.btn.l.mouseleave(); assert.equal(d.tip.hidden, false);                // not at once: the pointer needs time to reach the bubble
    mock.timers.tick(100); d.tip.l.mouseenter(); mock.timers.tick(500);     // it arrived: the bubble stays however long it is read
    assert.equal(d.tip.hidden, false);
    d.tip.l.mouseleave(); mock.timers.tick(179); assert.equal(d.tip.hidden, false);
    mock.timers.tick(2); assert.equal(d.tip.hidden, true);                  // left both: closed
    d.btn.l.mouseenter(); d.btn.l.mouseleave(); mock.timers.tick(181); assert.equal(d.tip.hidden, true);
    d.btn.l.mouseenter(); d.btn.l.mouseleave(); d.btn.l.mouseenter(); mock.timers.tick(500);   // back on the word before the delay: still open
    assert.equal(d.tip.hidden, false);
  } finally { mock.timers.reset(); }
});

test('wireTooltips: leaving the word does not close a bubble that another word opened meanwhile', async () => {
  const { wireTooltips } = await import('../../web/src/evidence.js');
  mock.timers.enable({ apis: ['setTimeout'] });
  try {
    const a = stubDom(), tips = { 'ev-1': { hidden: true, addEventListener() {} }, 'ev-2': { hidden: true, addEventListener() {} } };
    const twoL = {};
    const two = { dataset: { ev: 'ev-2' }, attrs: {}, l: twoL, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener: multi(twoL) };
    wireTooltips({ querySelectorAll: () => [a.btn, two] }, { ...a.doc, getElementById: (id) => tips[id] });
    a.btn.l.mouseenter(); a.btn.l.mouseleave(); two.l.mouseenter();
    mock.timers.tick(500);
    assert.equal(tips['ev-1'].hidden, true);
    assert.equal(tips['ev-2'].hidden, false);
  } finally { mock.timers.reset(); }
});

test('where a letter is still shown, the page says how it relates to the word: in the tooltip and in the legend of "All the figures"', () => {
  resetIds();
  assert.match(toHTML(fig('R5', 'C')), /role="tooltip" hidden>estimate = C: set from a few player reports\./);
  assert.match(toHTML(fig('R5', 'E')), /role="tooltip" hidden>exact = E: read from the game data or your file\./);
  assert.match(toHTML(fig('R5', '?')), /role="tooltip" hidden>rough = D: our own assumption, not checked in game\./);   // an unknown letter is the roughest, in the button and in the tooltip
  const text = textOf(renderVerdict(adaptReport(fixture('melee_c')), ctx()));
  const legend = text.slice(text.indexOf('What the words mean'), text.indexOf('All scenarios'));
  assert.match(legend, /exact is E, modeled is M, estimate is C, rough is D\./);
  for (const [word, letter] of [['exact', 'E'], ['modeled', 'M'], ['estimate', 'C'], ['rough', 'D']]) assert.match(legend, new RegExp(`${word} = ${letter}: `));
  assert.doesNotMatch(text, /Evidence letters/);
});
