// The result is a step of the browser history (web/src/steps.js, called by app.js): Back returns to the start page, an example has an address,
// an upload does not. The decisions are pure; this file replays a browser's history stack with them, so no browser is needed.
import test from 'node:test';
import assert from 'node:assert/strict';
import { resultAddress, stepOnShow, againAction, popAction, bootAction, exampleFrom } from '../../web/src/steps.js';

test('addresses: an example can be bookmarked, an upload cannot, and an id is encoded', () => {
  assert.equal(resultAddress('two-hander'), '/?example=two-hander');
  assert.equal(resultAddress(null), '/#result');
  assert.equal(resultAddress(false), '/#result');
  assert.equal(resultAddress('a b&c'), '/?example=a%20b%26c');
});

test('the first result pushes an entry, the next ones replace it', () => {
  assert.equal(stepOnShow(null), 'push');
  assert.equal(stepOnShow(undefined), 'push');
  assert.equal(stepOnShow({}), 'push');
  assert.equal(stepOnShow({ result: true }), 'replace');
});

test('the page\'s own button goes through the history when the result is an entry of it; a click event is not "from Back"', () => {
  assert.equal(againAction({ result: true }, undefined), 'back');
  assert.equal(againAction({ result: true }, { type: 'click' }), 'back');         // onAgain is called with the event
  assert.equal(againAction({ result: true }, true), 'reset');                       // called from popstate: the browser already went back
  assert.equal(againAction(null, undefined), 'reset');
  assert.equal(againAction({}, false), 'reset');
});

test('popstate: back from a result brings the start page, forward onto a gone result drops its address, anything else does nothing', () => {
  assert.equal(popAction(null, true), 'home');
  assert.equal(popAction({ result: true }, false), 'forget');
  assert.equal(popAction({ result: true }, true), null);
  assert.equal(popAction(null, false), null);
  assert.equal(popAction(undefined, true), 'home');
});

test('a reload on a result entry shows the start page and forgets the entry', () => {
  assert.equal(bootAction({ result: true }), 'forget');
  assert.equal(bootAction(null), null);
  assert.equal(bootAction({}), null);
});

test('?example=<id> opens that example only when it is one of the buttons shown; the address is input', () => {
  const shown = [{ id: 'two-hander' }, { id: 'monk' }];
  assert.equal(exampleFrom('?example=monk', shown), shown[1]);
  assert.equal(exampleFrom('?example=nope', shown), null);
  assert.equal(exampleFrom('?example=', shown), null);
  assert.equal(exampleFrom('', shown), null);
  assert.equal(exampleFrom(undefined, shown), null);
  assert.equal(exampleFrom('?example=constructor', shown), null);
  assert.equal(exampleFrom('?example=monk', null), null);
  assert.equal(exampleFrom('?example=monk', [null, { id: 'monk' }]).id, 'monk');
});

// A tiny history stack driven by the same decisions as app.js: it must behave like a browser's.
function browser() {
  const stack = [{ state: null, url: '/' }];
  let at = 0, resultShown = false;
  const b = {
    saved: false,                                                                  // the tab still holds the result (storage.js, sessionStorage)
    get url() { return stack[at].url; }, get state() { return stack[at].state; }, get shown() { return resultShown; }, get length() { return stack.length; },
    show(sample) { const url = resultAddress(sample); if (stepOnShow(b.state) === 'replace') stack[at] = { state: { result: true }, url }; else { stack.splice(at + 1); stack.push({ state: { result: true }, url }); at++; } resultShown = true; },
    pop(hash = '') { const todo = popAction(b.state, resultShown, b.saved, hash); if (todo === 'home') resultShown = false; else if (todo === 'restore') { stack[at] = { state: { result: true }, url: '/#result' }; resultShown = true; } else if (todo === 'forget') stack[at] = { state: null, url: '/' }; },
    back() { if (at > 0) { at--; b.pop(); } },
    forward() { if (at < stack.length - 1) { at++; b.pop(); } },
    again() { if (againAction(b.state, undefined) === 'back') b.back(); else resultShown = false; },
    reload() { const todo = bootAction(b.state, b.url.includes('#result') ? '#result' : '', b.saved); resultShown = false; if (todo === 'forget') stack[at] = { state: null, url: '/' }; else if (todo === 'restore') { stack[at] = { state: { result: true }, url: '/#result' }; resultShown = true; } },
    type(url) { stack[at] = { state: null, url }; b.pop(url.includes('#result') ? '#result' : ''); },
  };
  return b;
}

test('history replay: a result, Back, Forward, a second result, the button, a reload', () => {
  const b = browser();
  b.show('two-hander');
  assert.deepEqual([b.shown, b.url, b.length], [true, '/?example=two-hander', 2]);
  b.show('two-hander');                                                           // a second reading of the same result: still one step
  assert.equal(b.length, 2);
  b.back();
  assert.deepEqual([b.shown, b.url], [false, '/']);                                // Back returns to the start page
  b.forward();
  assert.deepEqual([b.shown, b.url], [false, '/']);                                // Forward does not bring a result that is no longer in memory
  b.show(null);
  assert.deepEqual([b.shown, b.url], [true, '/#result']);
  b.again();                                                                      // the button is Back
  assert.deepEqual([b.shown, b.url, b.length], [false, '/', 3]);                  // the forgotten entry stays in the stack, as a browser keeps it
});

test('history replay: a reload on a result, then a new result, then Back, stays on the site', () => {
  const b = browser();
  b.show(null);
  b.reload();
  assert.deepEqual([b.shown, b.url, b.state], [false, '/', null]);                 // the stale entry is gone: it would make the next result replace instead of push
  b.show(null);
  assert.equal(b.length, 3);                                                      // pushed, not replaced
  b.again();
  assert.deepEqual([b.shown, b.url], [false, '/']);
  b.again();                                                                      // the button on the start page (nothing shown) never goes back out of the site
  assert.equal(b.url, '/');
});

test('the tab holds the result: a reload, Back then Forward, and the address typed again show it again, in the same history entry', () => {
  const b = browser();
  b.saved = true;
  b.show(null);
  b.reload();
  assert.deepEqual([b.shown, b.url, b.length], [true, '/#result', 2]);              // restored on the entry it was on
  b.back();
  assert.deepEqual([b.shown, b.url], [false, '/']);
  b.forward();
  assert.deepEqual([b.shown, b.url, b.length], [true, '/#result', 2]);              // Forward brings it back
  b.again();                                                                      // "Analyse another build" drops it (app.js calls dropTabResult first)
  b.saved = false;
  b.forward();
  assert.equal(b.shown, false);
  const c = browser();
  c.saved = true;
  c.type('/#result');
  assert.deepEqual([c.shown, c.url], [true, '/#result']);                           // reopening /#result in the tab
  const d = browser();
  d.type('/#result');                                                             // nothing held: the start page, and the address is cleaned
  assert.deepEqual([d.shown, d.url], [false, '/#result']);
  d.reload();
  assert.deepEqual([d.shown, d.url], [false, '/']);
});

test('decisions with a held result: forward and a typed #result restore, a shown result is not wiped by its own address', () => {
  assert.equal(popAction({ result: true }, false, true), 'restore');
  assert.equal(popAction({ result: true }, false, false), 'forget');
  assert.equal(popAction(null, false, true, '#result'), 'restore');
  assert.equal(popAction(null, false, false, '#result'), null);
  assert.equal(popAction(null, false, true, ''), null);
  assert.equal(popAction(null, true, true, '#result'), null);
  assert.equal(popAction(null, true, true, ''), 'home');
  assert.equal(bootAction({ result: true }, '', true), 'restore');
  assert.equal(bootAction(null, '#result', true), 'restore');
  assert.equal(bootAction(null, '#result', false), 'forget');
  assert.equal(bootAction(null, '', true), null);
});
