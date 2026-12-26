// The four answers of a result (web/src/answers.js): how hard it hits, whether it follows the rules, how it levels, how far it solos.
// Each answer is one sentence, one drawing and one line that explains it. The honest rules live here: every figure carries its
// evidence letter, a skull never shows without its margin or the words that say it is unknown, nothing says more than was checked.
import test from 'node:test';
import assert from 'node:assert/strict';
import { setup, fixture, ctx, FIXTURES } from './helpers.mjs';
import { textOf, toHTML, walk } from '../../web/src/vdom.js';
import { adaptReport } from '../../web/src/adapter.js';
import { placeBuild } from '../../web/src/placement.js';
import { readable, hitSection, ruleSection, levelSection, levelSentence, levelBars, levelTable, stripNode, thirdsText } from '../../web/src/answers.js';
import { renderVerdict, reachSection } from '../../web/src/verdict.js';
import { resetIds, unlabelled } from '../../web/src/evidence.js';

setup({ 'rule.error_two': 'Test error two about {feat}.' });
const ENGINE = '061b683446d3e7a9';                                       // the stamp of the fixtures
const nine = (extra = 0) => Array.from({ length: 9 + extra }, (_, i) => ({ id: 'b' + i, value: (i + 1) / 10, lo: (i + 0.9) / 10, hi: (i + 1.1) / 10 }));
const styles = (over = {}, style = {}) => ({ engine_version: ENGINE, min_count: 5, styles: { 'melee-thf': { label: 'Two-handed melee', role: 'melee', n: 9, placeable: true, builds: nine(), ...style } }, ...over });
const vmOf = (name = 'melee_c', mut) => { const r = fixture(name); if (mut) mut(r); return adaptReport(r); };
const withIndex = (value, lo, hi) => (r) => { for (const s of Object.values(r.scenarios)) s.dps_rel = { ...s.dps_rel, value, lo, hi }; };
const html = (node) => { resetIds(); return toHTML(node); };
const text = (node) => { resetIds(); return textOf(node); };
const levels = (values, over = {}) => ({ status: 'computed', G: { value: values.reduce((a, b) => a + b, 0) / values.length, lo: 40, hi: 80, evidence: 'D' },
  levels: values.map((v, i) => ({ level: i + 1, S_final: { value: v, lo: v - 5, hi: v + 5, evidence: 'D' }, driver: i < 10 ? 'K1' : 'K2', masked: false, reason: null })), ...over });
const flat36 = (f) => Array.from({ length: 36 }, (_, i) => f(i + 1));

// ---- how hard does it hit?
test('placed: the sentence names a third, the figure carries its letter, the drawing has one tick per library build and a hatched range', () => {
  const vm = vmOf('melee_c', withIndex(0.55, 0.5, 0.6));
  const tree = hitSection(vm, { styles: styles() });
  const t = text(tree);
  assert.match(t, /^How hard does it hit\?Middle third/);
  assert.match(t, /Among the 9 two-handed melee builds of the library; the hatched part is how unsure we are\./);
  assert.doesNotMatch(t, /times our reference/);                          // a placed build never carries a multiple of a reference
  const h = html(tree);
  assert.match(h, /class="fig"/);
  assert.match(h, /<button[^>]*class="ev ev-D"[^>]*>rough</);              // the word of the index, behind the badge; the letter stays in the API
  assert.doesNotMatch(h, /<button[^>]*>D</);
  assert.match(h, /href="\/kb\?style=melee-thf"/);                       // and the way to the builds it was placed among
  assert.equal((h.match(/class="strip-build"/g) || []).length, 9);
  assert.match(h, /class="strip-mark"/);
  assert.match(h, /fill="url\(#hatch\)"/);
  assert.match(h, /aria-label="This build stands in the middle third of the 9 two-handed melee builds of the library\."/);
  assert.deepEqual(unlabelled(tree), []);
});

test('placed: a range that crosses a third says so in words, never a position number', () => {
  const vm = vmOf('melee_c', withIndex(0.35, 0.2, 0.45));
  const t = text(hitSection(vm, { styles: styles() }));
  assert.match(t, /Lower to middle third/);
  assert.doesNotMatch(t, /#\d|\b\d+(st|nd|rd|th)\b|rank|\bbest\b/i);
  assert.match(text(hitSection(vmOf('melee_c', withIndex(0.5, 0.05, 0.85)), { styles: styles() })), /Too close to call/);
  assert.match(text(hitSection(vmOf('melee_c', withIndex(0.5, 0.4, 0.8)), { styles: styles() })), /Middle to upper third/);
});

test('placed: a build below level 34 says so, a level 34 or more does not', () => {
  const low = text(hitSection(vmOf('melee_c', withIndex(0.55, 0.5, 0.6)), { styles: styles() }));       // the fixture is level 30
  assert.match(low, /Most of them are level 36; this one is 30\./);
  const vm = vmOf('melee_c', withIndex(0.55, 0.5, 0.6));
  vm.build.level = 36;
  assert.doesNotMatch(text(hitSection(vm, { styles: styles() })), /Most of them are level 36/);
});

test('few builds: two to four are drawn with no verdict, the marks can be read and a third of them cannot', () => {
  const tree = hitSection(vmOf('melee_c'), { styles: styles({}, { builds: nine().slice(0, 3), n: 3 }) });
  const t = text(tree);
  assert.match(t, /^How hard does it hit\?Only 3 to compare with/);
  assert.match(t, /The library holds 3 two-handed melee builds: read the marks, not a verdict\./);
  assert.doesNotMatch(t, /Not placed yet|third|Too close to call|times our reference|0\.15/);   // no verdict, no multiple of a reference
  const h = html(tree);
  assert.equal((h.match(/class="strip-build"/g) || []).length, 3);        // one tick per library build, and this build's own mark
  assert.match(h, /class="strip-mark"/);
  assert.match(h, /aria-label="This build next to the 3 two-handed melee builds of the library\."/);
  assert.match(h, /class="fig"/);                                          // the title carries the evidence of the index
  assert.match(h, /href="\/kb\?style=melee-thf"[^>]*>See the two-handed melee builds/);
  assert.deepEqual(unlabelled(tree), []);
});

test('placeBuild: 2 to 4 builds give points and no thirds, 5 or more give both, fewer than 2 give no points', () => {
  const at = (n, over = {}) => placeBuild(styles({}, { builds: nine().slice(0, n), n, ...over }), 'melee-thf', { value: 0.35, lo: 0.3, hi: 0.4 }, ENGINE);
  assert.equal(at(1).status, 'few');
  assert.equal(at(1).points, undefined);
  assert.equal(at(0).status, 'few');
  for (const n of [2, 3, 4]) {
    const p = at(n);
    assert.equal(p.status, 'few', String(n));
    assert.equal(p.thirds, undefined, String(n));
    assert.equal(p.points.length, n);
    assert.ok(p.points.every((x) => x.x >= 0 && x.x <= 100) && p.you.x >= 0 && p.you.x <= 100);
  }
  const five = at(5);
  assert.equal(five.status, 'placed');
  assert.equal(five.points.length, 5);
  assert.equal(five.thirds.length, 2);
  assert.equal(at(9, { placeable: false }).status, 'few');                 // the data says not placeable: never a verdict, whatever the size
  assert.equal(at(9, { placeable: false }).thirds, undefined);
});

test('few builds: one build is singular and not drawn, none has nothing to look at, so no link', () => {
  const one = hitSection(vmOf('melee_c'), { styles: styles({}, { builds: nine().slice(0, 1), n: 1 }) });
  assert.match(text(one), /Not placed yet/);
  assert.match(text(one), /Only 1 two-handed melee build in the library, too few to compare this one with\./);
  assert.match(html(one), /href="\/kb\?style=melee-thf"/);
  assert.doesNotMatch(html(one), /strip-mark|class="fig"/);
  const none = hitSection(vmOf('melee_c'), { styles: styles({}, { builds: [], n: 0 }) });
  assert.match(text(none), /No two-handed melee build in the library to compare this one with yet\./);
  assert.doesNotMatch(html(none), /<a |strip-mark/);
  assert.doesNotMatch(text(none), /\bOnly\b/);
  const unplaceable = hitSection(vmOf('melee_c'), { styles: styles({}, { placeable: false, builds: nine().slice(0, 1), n: 1 }) });
  assert.match(text(unplaceable), /Not placed yet/);
  assert.doesNotMatch(html(unplaceable), /strip-mark/);
});

test('another engine stamp, no styles file or an unknown style: not placed, one line, no drawing, no link, no number', () => {
  for (const ctx2 of [{ styles: styles({ engine_version: 'ffffffffffffffff' }) }, { styles: null }, { styles: styles() }]) {
    const vm = vmOf('melee_c');
    if (ctx2.styles && ctx2.styles.engine_version === ENGINE) vm.engine.value = 'warlock-eb';
    const tree = hitSection(vm, ctx2);
    assert.match(text(tree), /^How hard does it hit\?Not placed yetNo comparison is available for this version of the figures\.$/);
    assert.doesNotMatch(html(tree), /strip-mark|<a |class="fig"/);
    assert.deepEqual(unlabelled(tree), []);
  }
});

test('no index at all: one plain sentence, no number, no letter', () => {
  const vm = vmOf('melee_c');
  vm.index = null;
  const tree = hitSection(vm, { styles: styles() });
  assert.equal(text(tree), 'How hard does it hit?No damage estimate');
  assert.doesNotMatch(html(tree), /class="fig"/);
});

test('a zero index is never placed, and never turned into a multiple of anything', () => {
  const tree = hitSection(vmOf('melee_c', withIndex(0, 0, 0)), { styles: styles() });
  assert.doesNotMatch(html(tree), /strip-mark/);
  assert.match(text(tree), /Not placed yet/);
  assert.doesNotMatch(text(tree), /times/);
});

test('thirdsText: one third by name, two neighbours by pair, all three as too close to call', () => {
  assert.equal(thirdsText([0, 0]), 'Lower third');
  assert.equal(thirdsText([1, 1]), 'Middle third');
  assert.equal(thirdsText([2, 2]), 'Upper third');
  assert.equal(thirdsText([0, 1]), 'Lower to middle third');
  assert.equal(thirdsText([1, 2]), 'Middle to upper third');
  assert.equal(thirdsText([0, 2]), 'Too close to call');
});

test('the drawing is a figure that screen readers get as one image with its label; its words are above', () => {
  const p = { you: { x: 50, lo: 40, hi: 60 }, points: [{ id: 'a', x: 10 }, { id: 'b', x: 90 }] };
  const h = html(stripNode(p, 'label text'));
  assert.match(h, /<svg[^>]*role="img"[^>]*aria-label="label text"/);
  assert.match(h, /strip-you at-50/);
  assert.match(h, /hits less/);
  assert.match(h, /hits more/);
});

// ---- does it follow the rules?
test('rules: no rule broken carries the word exact, says what was checked, no more, and folds what was assumed', () => {
  const tree = ruleSection(vmOf('melee_c'));
  const t = text(tree);
  assert.match(t, /^Does it follow the rules\?No rule broken/);
  assert.doesNotMatch(t, /No rule broken, \d/);                          // no warning: no count after the statement
  assert.match(t, /Checked against DDO Builder's rules\./);
  assert.match(html(tree), /<button[^>]*class="ev ev-E"[^>]*>exact</);
  assert.doesNotMatch(t, /\blegal\b|guarantee|allowed in game|verified in game/i);
  assert.match(html(tree), /<details class="more"><summary[^>]*>What we assumed/);   // an assumption is folded away, not hidden
  assert.deepEqual(unlabelled(tree), []);
});

test('rules: the assumed inputs are one finding, not one line per input', () => {
  const t = text(ruleSection(vmOf('melee_c')));
  assert.equal((t.match(/Your file does not give/g) || []).length, 1);
  assert.match(t, /bonus epic destiny points, racial action point tomes and universal action point tomes/);
});

test('rules: errors come first as findings with their sentence, the rest is folded under "Also worth knowing"', () => {
  const tree = ruleSection(vmOf('v13_rules'));
  const t = text(tree);
  assert.match(t, /1 rule broken/);
  assert.doesNotMatch(t, /No rule broken|would refuse this|things? to know/);
  assert.ok(t.indexOf('Test error about Test Feat.') < t.indexOf('Also worth knowing'));
  assert.ok(t.indexOf('Also worth knowing') < t.indexOf('Test warning with 3 items.'));
  assert.ok(t.indexOf('Test warning with 3 items.') < t.indexOf('Test note one.'));
  assert.match(html(tree), /<details class="more"><summary[^>]*>Also worth knowing/);
  assert.deepEqual(unlabelled(tree), []);
});

test('rules: several errors are counted, and the word is the least certain of them', () => {
  const vm = vmOf('v13_rules');
  const base = vm.rules.checks[0];
  vm.rules.checks = [base, { ...base, evidence: 'D', msg: { ...base.msg } }, { ...base, evidence: 'C' }];
  const tree = ruleSection(vm);
  assert.match(text(tree), /3 rules broken/);                             // three findings of one kind are one line but still three broken rules
  assert.equal((text(tree).match(/Test error about/g) || []).length, 1);
  assert.match(html(tree), /<button[^>]*class="ev ev-D"[^>]*>rough</);
});

test('rules: errors of different kinds are different lines, each counted', () => {
  const vm = vmOf('v13_rules');
  const base = vm.rules.checks[0];
  vm.rules.checks = [base, { ...base, msg: { key: 'rule.error_two', raw: '', params: { feat: 'Other' } } }];
  const t = text(ruleSection(vm));
  assert.match(t, /2 rules broken/);
  assert.match(t, /Test error about Test Feat\./);
  assert.match(t, /Test error two about Other\./);
});

test('rules: findings of one kind with different subjects name them, six at most, then say how many more', () => {
  const vm = vmOf('v13_rules');
  const base = vm.rules.checks[0];
  vm.rules.checks = Array.from({ length: 8 }, (_, i) => ({ ...base, msg: { ...base.msg, params: { ...base.msg.params, subject: 'Feat ' + (i + 1) } } }));
  const t = text(ruleSection(vm));
  assert.match(t, /8 rules broken/);
  assert.match(t, /Feat 1, Feat 2, Feat 3, Feat 4, Feat 5, Feat 6 and 2 more/);
  assert.doesNotMatch(t, /Feat 7/);
});

test('rules: internal ids inside the findings are made readable, plain words are left alone', () => {
  assert.equal(readable('InquisitiveNoHoldsBarred'), 'Inquisitive No Holds Barred');
  assert.equal(readable('epic_destiny_2'), 'epic destiny 2');
  assert.equal(readable('Weapon Focus'), 'Weapon Focus');                   // already words: untouched
  assert.equal(readable('Fighter'), 'Fighter');
  const vm = vmOf('v13_rules');
  const base = vm.rules.checks[0];
  vm.rules.checks = ['InquisitiveNoHoldsBarred', 'two_weapon_fighting', 'Plain Words'].map((subject) => ({ ...base, msg: { ...base.msg, params: { ...base.msg.params, subject } } }));
  const t = text(ruleSection(vm));
  assert.match(t, /Inquisitive No Holds Barred, two weapon fighting, Plain Words/);
  assert.doesNotMatch(t, /InquisitiveNoHoldsBarred|two_weapon/);
});

test('rules: with no remark at all the statement is still "No rule broken"', () => {
  const vm = vmOf('v13_rules');
  vm.rules.checks = [];
  vm.rules.status = 'ok';
  const t = text(ruleSection(vm));
  assert.match(t, /No rule broken/);
  assert.doesNotMatch(t, /point to check|points to check|let these pass/);
});

test('rules: a build that was not checked says "Not checked", never "No rule broken"', () => {
  for (const rules of [null, { status: 'not_checked', checks: [] }]) {
    const vm = vmOf('melee_c');
    vm.rules = rules;
    const tree = ruleSection(vm);
    assert.match(text(tree), /Not checked/);
    assert.doesNotMatch(text(tree), /No rule broken|legal/i);
    assert.doesNotMatch(html(tree), /class="fig"/);
  }
  assert.match(text(ruleSection(vmOf('v10_old'))), /Not checked/);         // a report older than the rules block
});

test('rules: a warning alone is not a broken rule; the statement counts the points to check and they are behind "Show them"', () => {
  const vm = vmOf('v13_rules');
  vm.rules.checks = vm.rules.checks.filter((c) => c.severity === 'warn');
  const tree = ruleSection(vm);
  const t = text(tree);
  assert.match(t, /^Does it follow the rules\?1 point to check/);
  assert.doesNotMatch(t, /No rule broken|rules? broken/);                  // a remark on the table: never "no rule broken" above it
  assert.match(t, /Not errors, but worth a look before you play the build\./);
  assert.match(html(tree), /<summary[^>]*>Show them/);
  assert.match(t, /Test warning with 3 items\./);
  vm.rules.checks = [...vm.rules.checks, { ...vm.rules.checks[0], msg: { key: 'rule.error_two', raw: '', params: { feat: 'x' } }, severity: 'warn' }];
  assert.match(text(ruleSection(vm)), /2 points to check/);
});

test('rules: a message that is not in the catalogue never shows its raw text inline', () => {
  const vm = adaptReport({ ...fixture('v13_rules'), rules: { status: 'issues', checks: [{ key: 'rule.not_in_catalogue', text: 'texte brut en français', severity: 'error', evidence: 'E' }] } });
  const tree = ruleSection(vm);
  assert.doesNotMatch(html(tree).replace(/<pre[\s\S]*?<\/pre>/g, ''), /texte brut/);
  assert.match(html(tree), /<details class="model-note"><summary>Technical note/);
});

// ---- how does it level?
const levelVm = (block) => { const vm = vmOf('melee_c'); vm.leveling = block; vm.build.level = 36; return vm; };
const computed = (values, over) => adaptReport({ ...fixture('melee_c'), leveling: levels(values, over) }).leveling;

test('levels pending: the wait is said as a status, with no figure', () => {
  const tree = levelSection(levelVm({ status: 'pending' }));
  assert.match(text(tree), /^How does it level solo\?Working through the 36 levels, a few seconds more\.$/);
  assert.match(html(tree), /role="status"/);
  assert.match(html(tree), /<div class="levels levels-wait" aria-hidden="true">/);   // the frame of the chart holds the place, so nothing moves when it arrives
  assert.doesNotMatch(html(tree), /class="fig"|<svg|class="bar/);
  assert.deepEqual(unlabelled(tree), []);
});

test('levels none for a role: the page says leveling is for melee and casters, not the engine text', () => {
  const vm = vmOf('synth_fullgear');
  assert.equal(vm.leveling.reason.key, 'leveling.reason.role');
  const t = text(levelSection(vm));
  assert.equal(t, 'How does it level solo?Not estimatedLeveling is worked out for melee and caster builds only so far.');
  assert.doesNotMatch(t, /fitted to any report/);
});

test('levels computed: the line under the figure says every level is played alone on Reaper 1', () => {
  const t = text(levelSection(levelVm(computed(flat36((l) => (l < 12 ? 40 : 80))))));
  assert.match(t, /Every level played alone on Reaper 1\. Strongest at levels/);
  assert.doesNotMatch(t, /elite|hard\b/i);
});

test('levels computed: read as a first life, and below level 20 no class level or feat is added', () => {
  const vm = levelVm(computed(flat36((l) => (l < 12 ? 40 : 80))));
  const first = /Read as a first life: 28 build points, no tomes, no past lives/g;
  assert.equal(text(levelSection(vm)).match(first).length, 1);
  assert.doesNotMatch(text(levelSection(vm)), /class level/);
  vm.build.level = 10;
  assert.equal(text(levelSection(vm)).match(first).length, 1);
  assert.match(text(levelSection(vm)), /past lives, and no class level or feat after level 10\./);
});

test('levels refused by a limit: the section says which one, and offers no retry when the day is used up', async () => {
  const { levelRefusal } = await import('../../web/src/errors.js');
  const see = (err) => {
    const tree = levelSection(levelVm({ status: 'failed', ...levelRefusal(err) }), { onRetryLevels: () => {} });
    return { said: text(tree), retry: /<button/.test(html(tree)) };
  };
  const hour = see({ code: 'rate_limited', reason: 'leveling_hour', retryAfter: 600 });
  assert.match(hour.said, /^How does it level solo\?Not ready this timeThe level-by-level view is limited to a few builds an hour\. It is back in 10 minutes\./);
  assert.doesNotMatch(hour.said, /many times|opened/);                   // the visitor opened nothing: the view loads by itself
  assert.equal(hour.retry, false);                                         // a wait of ten minutes: no "Try again" that cannot help
  assert.equal(see({ code: 'rate_limited', reason: 'leveling_hour', retryAfter: 40 }).retry, true);   // under a minute it can
  for (const e of [{ code: 'rate_limited', reason: 'leveling_day' }, { code: 'busy', reason: 'daily_cap_leveling' }]) {
    const v = see({ ...e, retryAfter: 40000 });
    assert.match(v.said, /tomorrow/);
    assert.equal(v.retry, false);
  }
  for (const v of [hour, see({ code: 'rate_limited', reason: 'inflight' }), see({ code: 'busy', reason: 'queue' }), see({ code: 'network' })]) assert.doesNotMatch(v.said, /took too long/);
  assert.match(see({ code: 'busy', reason: 'queue' }).said, /busy right now.*The other answers stand\./);
  for (const e of [{ code: 'job_timeout' }, null, {}]) assert.deepEqual([/took too long/.test(see(e).said), see(e).retry], [true, true]);
});

test('levels failed: it says so, says the rest stands, and offers one retry only when the page can retry', () => {
  const none = levelSection(levelVm({ status: 'failed' }));
  assert.match(text(none), /Not ready this time/);
  assert.match(text(none), /The other answers stand\./);
  assert.doesNotMatch(html(none), /<button/);
  let asked = 0;
  const tree = levelSection(levelVm({ status: 'failed' }), { onRetryLevels: () => { asked++; } });
  const buttons = [];
  walk(tree, (n) => { if (n.tag === 'button') buttons.push(n); });
  assert.equal(buttons.length, 1);
  assert.match(textOf(buttons[0]), /Try again/);
  buttons[0].attrs.onclick();
  assert.equal(asked, 1);
});

test('levels none: not asked for, no block at all, or no score: "Not estimated" and never an endless wait', () => {
  const asked = text(levelSection(vmOf('melee_c')));                      // the fixture says leveling was not requested
  assert.match(asked, /Not estimated/);
  assert.match(asked, /not computed/);
  const missing = vmOf('v10_old');
  assert.equal(missing.leveling, null);
  const tree = levelSection(missing);
  assert.equal(text(tree), 'How does it level solo?Not estimated');
  assert.doesNotMatch(html(tree), /role="status"|Working through/);
  const noScore = levelSection(levelVm({ status: 'computed', score: null, rows: [], reason: null }));
  assert.match(text(noScore), /Not estimated/);
  assert.doesNotMatch(html(noScore), /class="fig"|<svg/);
});

test('levels computed: the score carries its letter, the bars are one per level, the table is folded', () => {
  const block = computed(flat36((l) => (l < 12 ? 40 : 80)));
  const tree = levelSection(levelVm(block));
  const t = text(tree);
  assert.match(t, /^How does it level solo\?(\d+)\s+out of 100/);
  assert.match(html(tree), /class="ev ev-D"/);
  assert.equal((html(tree).match(/class="bar[ "]/g) || []).length, 36);
  assert.match(html(tree), /<details class="more"><summary>Level by level/);
  assert.match(t, /Strongest at levels \d+ to 36\. Weakest at levels 1 to 11/);
  assert.deepEqual(unlabelled(tree), []);
});

test('levels computed for a file below level 36: the pale bars say what is assumed, past the file', () => {
  const block = computed(flat36((l) => (l < 12 ? 40 : 80)));
  const vm = levelVm(block);
  vm.build.level = 30;
  const tree = levelSection(vm);
  assert.match(html(tree), /<p class="key" aria-hidden="true">[^]*<span class="k k-past">after level 30: not in the file<\/span>/);   // the key of the pale bars
  assert.equal((html(tree).match(/bar-past/g) || []).length, 6);          // levels 31 to 36
  const full = levelSection(levelVm(block));
  assert.doesNotMatch(text(full), /not in the file/);
  assert.doesNotMatch(html(full), /bar-past|k-past/);
});

test('level bars: a hidden level or a missing value is a gap, a low one is marked, and nothing is drawn outside the box', () => {
  const rows = [{ level: 1, value: 30, masked: false }, { level: 2, value: 70, masked: false }, { level: 3, value: 90, masked: true }, { level: 4, value: null, masked: false },
    { level: 5, value: NaN, masked: false }, { level: 6, value: 250, masked: false }, { level: 7, value: -20, masked: false }, { level: 8, value: 0, masked: false }];
  const h = html(levelBars(rows, 36, 'label'));
  assert.equal((h.match(/bar-gap/g) || []).length, 3);                    // masked, null and NaN
  assert.equal((h.match(/bar-low/g) || []).length, 3);                    // 30, -20 (clamped to 1) and 0
  for (const m of h.matchAll(/y="([\d.]+)" height="([\d.]+)"/g)) assert.ok(+m[1] >= 0 && +m[1] + +m[2] <= 100.01, m[0]);
  assert.match(h, /aria-label="label"/);
});

test('level key: only the marks that are drawn are explained', () => {
  const key = (rows, upTo = 36) => html(levelBars(rows, upTo, 'x')).match(/<p class="key"[^]*?<\/p>/)[0];
  const ok = [{ level: 1, value: 80, masked: false }, { level: 2, value: 70, masked: false }];
  assert.doesNotMatch(key(ok), /<span/);
  assert.match(key([...ok, { level: 3, value: 30, masked: false }]), /k-low">under 50/);
  assert.match(key([...ok, { level: 3, value: 90, masked: true }]), /k-gap">left out, still in the score/);
  assert.match(key([{ level: 1, value: 30, masked: false }, { level: 40, value: 20, masked: false }], 20), /k-low/);    // a low bar past the file is not "low": it is past
  assert.doesNotMatch(key([{ level: 30, value: 20, masked: false }], 20), /k-low/);
});

test('level table: one row per level; a hidden level says it is left out and still counts, with no figure', () => {
  const rows = [{ level: 1, value: 61.4, lo: 55.2, hi: 70, driver: 'K1', masked: false }, { level: 2, value: null, lo: null, hi: null, driver: null, masked: true },
    { level: 3, value: 80, lo: 75, hi: 85, driver: null, masked: false }];
  resetIds();
  const tree = levelTable(rows);
  const t = textOf(tree);
  assert.match(t, /1 *61 *55 to 70 *One tough monster/);
  assert.match(t, /2 *Left out: our model cannot score this level reliably yet\. It still counts in the score\./);
  assert.doesNotMatch(t, /does not explain a dip/);
  assert.match(t, /From the levels around it/);
  assert.equal((toHTML(tree).match(/<tr>/g) || []).length, 4);
  assert.deepEqual(unlabelled(tree), []);
});

test('the level sentence: even, nothing to say, and a why in words when the model names one', () => {
  const rows = (vals, driver) => vals.map((v, i) => ({ level: i + 1, value: v, lo: v, hi: v, driver, masked: false }));
  assert.equal(levelSentence(rows([70, 71, 72, 70, 71]), 36), 'About the same at every level.');
  assert.equal(levelSentence(rows([70, 20]), 36), '');
  assert.match(levelSentence(rows([90, 90, 10, 10, 90, 90], 'K2'), 36), /Weakest at levels 3 to 4: too slow on packs\./);
  assert.doesNotMatch(levelSentence(rows([90, 90, 10, 10, 90, 90], 'K42'), 36), /level\.why|: \./);   // an unknown driver gives the plain sentence
  assert.match(levelSentence(rows([90, 90, 10, 90, 90], null), 36), /Weakest at level 3\./);
});

// ---- the whole sheet
test('every fixture shows the four questions in order, or the not-rated card and the rules; every number is labelled', () => {
  for (const name of FIXTURES) {
    resetIds();
    const vm = adaptReport(fixture(name));
    const tree = renderVerdict(vm, { ...ctx(), styles: styles() });
    const t = textOf(tree);
    // Two columns on a wide screen (hit and level, then rules and Reaper), one column in this reading order on a phone.
    const order = vm.scored ? ['How hard does it hit?', 'How does it level solo?', 'Does it follow the rules?', 'How far does it solo in Reaper?'] : ['How strong is it?', 'Does it follow the rules?'];
    let from = -1;
    for (const q of order) { const i = t.indexOf(q); assert.ok(i > from, `${name}: ${q}`); from = i; }
    assert.deepEqual(unlabelled(tree), [], name);
  }
});

test('the Reaper answer never shows a skull without its margin or the words that say the margin is unknown', () => {
  for (const name of ['melee_c', 'caster_d', 'synth_handwraps', 'synth_fullgear']) {
    const t = text(renderVerdict(adaptReport(fixture(name)), ctx()));
    const reach = t.slice(t.indexOf('How far does it solo in Reaper?'), t.indexOf('All the figures'));
    assert.match(reach, /with a margin of \d+ skulls|if our margin of \d+ skulls all goes its way|were never compared with player reports/, name);
    assert.match(reach, /R\d+ to R\d+|R\d+ or more|[Bb]elow R1/, name);
    assert.doesNotMatch(reach, /Up to R|give or take/, name);
  }
});

// ---- how far does it solo in Reaper?
const reachVm = (name, skull) => { const vm = vmOf(name); if (skull) vm.skull = { ...vm.skull, ...skull }; return vm; };
const statements = (tree) => { const out = []; walk(tree, (n) => { if (n.tag === 'p' && /\b(answer|say)\b/.test(n.attrs.class || '')) out.push(n); }); return out; };

test('reach: a range that is above R1 says the most likely skull and the margin, in one statement and one line', () => {
  const tree = reachSection(reachVm('melee_c', { value: 5.2 }), ctx({ tolerance: 2 }));
  const t = text(tree);
  assert.match(t, /^How far does it solo in Reaper\?R3 to R7/);
  assert.match(t, /Most likely R5, with a margin of 2 skulls\./);
  assert.equal(statements(tree).length, 2);                               // the answer and the line under it, nothing else
  assert.match(html(tree), /<button[^>]*class="ev ev-C"[^>]*>rough</);                  // the badge is capped, so the word beside it says rough too (the method page): never "estimate" next to a rough guess
  assert.doesNotMatch(html(tree), />estimate</);
  assert.match(html(tree), /class="scale scale-band scale-guess"/);
  assert.deepEqual(unlabelled(tree), []);
});

test('reach: a value below R1 says "Most likely below R1" and the far end of the margin, in words that agree, never a range that starts under R1', () => {
  const tree = reachSection(reachVm('melee_c', { value: 0.4 }), ctx());
  const t = text(tree);
  assert.match(t, /^How far does it solo in Reaper\?Most likely below R1/);
  assert.match(t, /R3 at the very most, if our margin of 3 skulls all goes its way\./);
  assert.doesNotMatch(t, /R-|R0|R1 to R3|At the very most/);
  assert.match(html(tree), /aria-label="Reaper scale from R1 to R10\. Most likely below R1, R3 at the very most, Rough guess\."/);   // the drawing's text twin says both ends
  assert.equal(statements(tree).length, 2);
  assert.match(html(tree), /scale-band/);
});

test('reach: a letter other than C is a step of the scale, never one skull, and the line says the role was never compared', () => {
  const tree = reachSection(reachVm('synth_fullgear'), ctx());
  const t = text(tree);
  assert.match(t, /^How far does it solo in Reaper\?R1 to R3/);
  assert.match(t, /A rough step on the scale: ranged builds were never compared with player reports\./);
  for (const [v, said] of [[1, 'R1 to R3'], [3.49, 'R1 to R3'], [3.5, 'R4 to R6'], [6.49, 'R4 to R6'], [6.5, 'R7 or more'], [10, 'R7 or more']])
    assert.match(text(reachSection(reachVm('synth_fullgear', { value: v }), ctx())), new RegExp('^How far does it solo in Reaper\\?' + said), String(v));
  assert.doesNotMatch(text(reachSection(reachVm('synth_fullgear', { value: 8 }), ctx())), /Around|Most likely R\d/);
  assert.doesNotMatch(t, /margin of \d|give or take|at the very most/);
  assert.equal(statements(tree).length, 2);
  assert.match(html(tree), /<button[^>]*class="ev ev-D"[^>]*>rough</);
  assert.match(html(tree), /scale-around/);
  const noRole = reachVm('synth_fullgear'); noRole.role = null;
  assert.match(text(reachSection(noRole, ctx())), /these builds were never compared with player reports/);
});

test('reach: a wide band is still said, as the range, with the same margin line', () => {
  const tree = reachSection(reachVm('melee_c', { value: 5 }), ctx({ tolerance: 5 }));
  assert.match(text(tree), /R1 to R10/);
  assert.match(text(tree), /Most likely R5, with a margin of 5 skulls\./);
  assert.match(html(tree), /scale-wide/);
});

test('reach: nothing to say is said in one statement, with no scale and no figure', () => {
  const tree = reachSection({ ...reachVm('melee_c'), scored: false }, ctx());
  assert.equal(text(tree), 'How far does it solo in Reaper?No estimate');
  assert.doesNotMatch(html(tree), /class="fig"|class="scale/);
});

test('reach: the heading level follows the page (3 under the result, 2 on a build page)', () => {
  assert.match(html(reachSection(reachVm('melee_c'), ctx())), /<h3 class="q" id="reach-title">/);
  assert.match(html(reachSection(reachVm('melee_c'), ctx({ level: 2 }))), /<h2 class="q" id="reach-title">/);
});

test('level table: the levels after the build\'s own level are marked as the chart marks them, and hidden levels say they still count', () => {
  const rows = [1, 2, 3, 4].map((level) => ({ level, value: level === 2 ? null : 70, lo: 60, hi: 80, driver: null, masked: level === 2 }));
  resetIds();
  const t = textOf(levelTable(rows, 3));
  assert.match(t, /2 *Left out: our model cannot score this level reliably yet\. It still counts in the score\./);
  assert.match(t, /4 *after level 3: not in the file/);
  assert.doesNotMatch(t, /3 *after level/);
  assert.doesNotMatch(textOf(levelTable(rows)), /not in the file/);                 // no build level given: every level is in the file
});
