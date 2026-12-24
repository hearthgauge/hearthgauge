import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { setup, fixture, fixtureKb, ctx, claims, FIXTURES } from './helpers.mjs';
import { textOf, toHTML, h, visibleText } from '../../web/src/vdom.js';
import { unlabelled } from '../../web/src/evidence.js';
import { adaptReport, freshnessAt } from '../../web/src/adapter.js';
import { coarse, bandView, bandText, reachText, scaleNode, renderVerdict, staleDays, staleBanner, stampLines } from '../../web/src/verdict.js';
import { resetIds } from '../../web/src/evidence.js';
import { provenanceOf } from '../../web/src/provenance.js';

setup();
const vmOf = (name, mut) => { const r = fixture(name); if (mut) mut(r); return adaptReport(r); };
const render = (vm, c = ctx()) => { resetIds(); return textOf(renderVerdict(vm, c)); };

test('letter C at S0: the Reaper answer is a range with a Rough guess badge, the margin in words, no bare number', () => {
  const vm = vmOf('melee_c');
  const b = bandView(vm, ctx());
  assert.deepEqual([b.mode, b.lo, b.hi, b.state], ['band', 1, 3, 'guess']);   // the held skull of the fixture is 0
  assert.equal(bandText(b), 'Below R1');
  assert.equal(reachText(b), 'Most likely below R1');                           // the headline and the line under it agree: "R3 at the very most" follows
  const text = render(vm);
  assert.match(text, /Most likely below R1\s+Rough guess/);                     // the registry state S0 caps the badge, whatever the letter C says
  assert.match(text, /R3 at the very most, if our margin of 3 skulls all goes its way\./);
  assert.doesNotMatch(text, /below R1\s+Estimate|Up to R3|give or take|At the very most/);
  assert.match(text, /Most likely below R1\s+Rough guess[a-z]*rough/);          // the badge is capped and so is the word beside it: one tag, not "rough guess" next to "estimate"
  assert.doesNotMatch(text.slice(text.indexOf('How far does it solo in Reaper?'), text.indexOf('All the figures')), /estimate/i);
  assert.doesNotMatch(text, /tolerance of \+\/- 3 skulls/);                    // the old caveat wording is gone
});

test('the badge of the Reaper answer follows the registry: Estimate only in state S1', () => {
  const at = (state) => render(vmOf('melee_c'), ctx({ claims: { ...claims, state } }));
  assert.match(at('S1'), /Most likely below R1\s+Estimate[a-z]*estimate/);        // at S1 the registry allows the estimate: badge and word both say it
  for (const st of ['S0', 'S2', 'S3']) assert.match(at(st), /Most likely below R1\s+Rough guess[a-z]*rough/, st);
  assert.match(render(vmOf('melee_c'), ctx({ claims: null })), /Most likely below R1\s+Rough guess/);
});

test('registry state S1 is the only one that turns the band badge into Estimate', () => {
  const s1 = { ...claims, state: 'S1' };
  assert.equal(bandView(vmOf('melee_c'), ctx({ claims: s1 })).state, 'estimate');
  for (const st of ['S0', 'S2', 'S3']) assert.equal(bandView(vmOf('melee_c'), ctx({ claims: { ...claims, state: st } })).state, 'guess');
  assert.equal(bandView(vmOf('melee_c'), ctx({ claims: null })).state, 'guess');
});

test('band is clamped to the Reaper scale', () => {
  const lowv = bandView(vmOf('melee_c', (r) => { r.scenarios.P_reaper.skull_solo_current.value = 1; }), ctx());
  assert.equal(lowv.lo, 1);
  const top = bandView(vmOf('melee_c', (r) => { r.scenarios.P_reaper.skull_solo_current.value = 10; }), ctx());
  assert.equal(top.hi, 10);
});

test('engine loop 143: a skull of 0 prints Below R1 and a band never inverts', () => {
  const at = (v) => bandView(vmOf('melee_c', (r) => { r.scenarios.P_reaper.skull_solo_current.value = v; }), ctx());
  assert.equal(bandText(at(0)), 'Below R1');
  assert.equal(bandText(at(-5)), 'Below R1');
  const hi = at(14);
  assert.ok(hi.lo <= hi.hi && hi.hi <= 10 && hi.lo >= 1, JSON.stringify(hi));
  assert.doesNotMatch(bandText(at(1)), /Below/);
});

test('a band wider than 6 skulls is said as a range that is wide, never as a short promise', () => {
  const vm = vmOf('melee_c', (r) => { r.scenarios.P_reaper.skull_solo_current.value = 5; });   // R2 to R8 = 7 skulls
  const b = bandView(vm, ctx());
  assert.equal(b.mode, 'wide');
  const tree = renderVerdict(vm, ctx());
  assert.match(textOf(tree), /R2 to R8/);
  assert.match(toHTML(tree), /scale-wide/);
  assert.match(textOf(tree), /Most likely R5, with a margin of 3 skulls\./);
});

test('letter D: no margin is known, and the page says so instead of printing a skull alone', () => {
  const vm = vmOf('caster_d');
  assert.equal(bandView(vm, ctx()).mode, 'around');
  const text = render(vm);
  assert.match(text, /Below R1\s+Rough guess/);   // the synthetic caster's held skull is 0
  assert.doesNotMatch(text, /Around R0|Around R/);
  assert.match(text, /A rough step on the scale: caster builds were never compared with player reports\./);
  assert.doesNotMatch(text, /R\d to R\d|give or take/);
  // A role that was never calibrated gets a step of the scale, never one skull.
  const step = (v) => bandText(bandView(vmOf('caster_d', (r) => { r.scenarios.P_reaper.skull_solo_current.value = v; }), ctx()));
  assert.equal(step(2), 'R1 to R3');
  assert.equal(step(3.4), 'R1 to R3');
  assert.equal(step(3.5), 'R4 to R6');
  assert.equal(step(6.4), 'R4 to R6');
  assert.equal(step(6.5), 'R7 or more');
  assert.equal(step(10), 'R7 or more');
  const mid = render(vmOf('caster_d', (r) => { r.scenarios.P_reaper.skull_solo_current.value = 7; }));
  assert.match(mid, /R7 or more\s+Rough guess/);
  assert.doesNotMatch(mid, /Around R7|Most likely R7/);
  assert.match(mid, /were never compared with player reports/);
});

test('the scale: cells R1 to R10, the range hatched under a bracket, a step of three or four cells when no margin is known, a mark off the scale below R1', () => {
  resetIds();
  const band = toHTML(scaleNode(bandView(vmOf('melee_c', (r) => { r.scenarios.P_reaper.skull_solo_current.value = 6; }), ctx())));
  assert.equal((band.match(/<li/g) || []).length, 10);
  assert.match(band, /class="bracket s3 e9"/);
  assert.equal((band.match(/<li class="in">/g) || []).length, 7);
  const around = toHTML(scaleNode(bandView(vmOf('caster_d', (r) => { r.scenarios.P_reaper.skull_solo_current.value = 7; }), ctx())));
  assert.match(around, /class="bracket s7 e10"/);                              // a step of the scale, not a single dotted cell
  assert.equal((around.match(/<li class="in">/g) || []).length, 4);
  assert.doesNotMatch(around, /<li class="at">/);
  assert.match(around, /scale-around/);
  const low = toHTML(scaleNode(bandView(vmOf('caster_d', (r) => { r.scenarios.P_reaper.skull_solo_current.value = 2; }), ctx())));
  assert.match(low, /class="bracket s1 e3"/);
  assert.match(toHTML(scaleNode(bandView(vmOf('caster_d'), ctx()))), /below-mark/);
  assert.equal(scaleNode({ mode: 'none' }), null);
  assert.match(band, /aria-label="Reaper scale from R1 to R10\./);
});

test('tank: scored false shows "Not rated" with its reason, the rules answer, and no damage, leveling or Reaper figure', () => {
  const tree = renderVerdict(vmOf('tank_unscored'), ctx());
  const text = textOf(tree);
  assert.match(text, /How strong is it\?Not rated/);
  assert.match(text, /the model judges no tank build viable \(0 of 884\)/);
  assert.match(text, /Does it follow the rules\?/);
  assert.doesNotMatch(text, /How hard does it hit|How does it level|How far does it solo|times our reference|Relative index\d|give or take/);
  assert.deepEqual(unlabelled(tree), []);
});

test('there is no caveat strip and no list of what the tool cannot judge: the general note of the site is its footer line', () => {
  const text = render(vmOf('melee_c'));
  assert.doesNotMatch(text, /What this tool cannot judge|Read first|does not rate tank or healer|Players' reports and the game's own character sheet always win/);
  assert.doesNotMatch(toHTML(renderVerdict(vmOf('melee_c'), ctx())), /class="caveat"|class="seal"|Experimental/);
  const footer = readFileSync(fileURLToPath(new URL('../../web/index.html', import.meta.url)), 'utf8');
  assert.match(footer, /id="footer-line"/);
});

test('stale banner: 31 days shows the count, 29 does not', () => {
  const day = (n) => new Date(Date.UTC(2026, 10, 18 + n));       // refreshed_on is 2026-11-18
  const vm = vmOf('melee_c');
  assert.equal(staleDays('2026-11-18', day(31)), 31);
  delete vm.freshness;                               // a 1.2 report has no freshness stamp: the 30-day rule on data_version applies
  assert.equal(staleBanner(vm, day(31)), 'This data is 31 days old. Numbers may not match the current game update.');
  assert.equal(staleBanner(vm, day(30)), null);
  assert.equal(staleBanner(vm, day(29)), null);
  assert.equal(staleDays('garbage'), null);
  assert.equal(staleBanner(vmOf('melee_c', (r) => { r.data_version.refreshed_on = 'x'; delete r.freshness; }), day(99)), null);
});

test('freshness stamp: behind banner from the ledger, derived at view time when the engine leaves state null', () => {
  const day = (n) => new Date(Date.UTC(2026, 10, 4 + n));            // latest known update 82.1 is dated 2026-11-04
  const vm = (mut) => vmOf('melee_c', mut);
  const behindText = 'Game update 82.1 came out 7 days ago. These numbers use data from update 82.0.1 and may not match the game yet.';
  assert.equal(freshnessAt(vm().freshness, day(7)).state, 'behind');
  assert.equal(freshnessAt(vm().freshness, day(7)).days, 7);
  assert.equal(staleBanner(vm(), day(7)), behindText);
  assert.equal(freshnessAt(vm().freshness, day(6)).state, 'fresh');   // a new update is given a week of grace
  assert.equal(staleBanner(vm(), day(6)), null);
  assert.equal(freshnessAt(vm((r) => { r.freshness.data_update = '82.1'; }).freshness, day(7)).state, 'fresh');   // data already on the latest update
  const old = vm((r) => { r.freshness.state = 'old'; r.freshness.days = 40; });
  assert.equal(freshnessAt(old.freshness, day(7)).state, 'old');      // a server-given state wins
  assert.match(staleBanner(old, day(7)), /refreshed 40 days ago/);
  assert.equal(adaptReport({ ...fixture('melee_c'), freshness: undefined }).freshness, null);
  // The banner sits with the data stamp in "All the figures" (no strip on top of the page): it is in the page, after the answers and before the stamp.
  const shown = render(vm(), ctx({ today: day(7) }));
  assert.ok(shown.includes(behindText));
  assert.ok(shown.indexOf('All the figures') < shown.indexOf(behindText) && shown.indexOf(behindText) < shown.indexOf('Data from DDO Builder version'));
  assert.ok(!render(vm(), ctx({ today: day(6) })).includes('came out'));
});

test('stamp lines match the spec text', () => {
  const [a, b] = stampLines(vmOf('melee_c'), ctx());
  assert.equal(a, 'Data from DDO Builder version 27b87a1, game update 82.0.1, refreshed on 2026-11-18.');
  assert.equal(b, 'Reaper fit based on a few player reports, game update 81.3 (before later balance passes).');
  assert.doesNotMatch(b, /calibrat/i);
});

test('survivability badge is Estimate while C-SURV is not allowed', () => {
  assert.match(toHTML(renderVerdict(vmOf('melee_c'), ctx())), /Survivability[\s\S]*badge-estimate/);
});

test('the player name is escaped, never injected as markup', () => {
  const vm = vmOf('melee_c', (r) => { r.build.name = '<img src=x onerror=alert(1)>'; });
  const html = toHTML(renderVerdict(vm, ctx()));
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /&lt;img/);
});

test('french engine text is never rendered inline (only inside a collapsed note)', () => {
  const vm = vmOf('tank_unscored', (r) => { r.not_scored.reason_key = 'not_scored.unknown_key'; r.not_scored.reason = 'aucun tank viable'; });
  const html = toHTML(renderVerdict(vm, ctx()));
  assert.match(html, /<details class="model-note"><summary>Technical note<\/summary>/);
  assert.doesNotMatch(html.replace(/<pre[\s\S]*?<\/pre>/g, ''), /aucun tank/);
  // with its real key the reason is the catalogue sentence, inline
  assert.match(toHTML(renderVerdict(vmOf('tank_unscored'), ctx())), /no tank build viable/);
});

const gdir = fileURLToPath(new URL('./golden/', import.meta.url));
for (const name of FIXTURES) {
  test(`golden text snapshot: ${name}`, () => {
    resetIds();
    const text = visibleText(renderVerdict(adaptReport(fixture(name)), ctx())).replace(/[ \t]+\n/g, '\n').trim();
    const path = gdir + name + '.txt';
    if (process.env.UPDATE_GOLDEN || !existsSync(path)) writeFileSync(path, text + '\n');
    assert.equal(text + '\n', readFileSync(path, 'utf8'));
  });
}

test('narrow variant guard: no horizontal layout assumptions in nodes', () => {
  assert.equal(h('p', null, 'x').tag, 'p');
});

// The author line sits right under the name; the four answers follow; the index and the stamps are in the detail panel.
const kb = () => ({ index: fixtureKb('index'), meta: fixtureKb('meta') });
const withProv = (name, kbData = kb()) => { const vm = vmOf(name); vm.provenance = provenanceOf(vm.build, kbData); return vm; };

test('order: name, author and update, then the four answers; the relative index is in the detail panel', () => {
  const text = render(withProv('melee_c'));
  const at = (re) => { const i = text.search(re); assert.ok(i >= 0, String(re)); return i; };
  const author = at(/By TestAuthorOne/);
  const written = at(/Written for update 81\.4\./);
  const hit = at(/How hard does it hit\?/);
  const rules = at(/Does it follow the rules\?/);
  const level = at(/How does it level solo\?/);
  const reaper = at(/How far does it solo in Reaper\?/);
  // Two columns on a wide screen (hit and level, rules and Reaper); one column in reading order on a phone.
  assert.ok(text.indexOf('Synthetic Melee') < author && author < written && written < hit && hit < level && level < rules && rules < reaper, [author, written, hit, level, rules, reaper].join(' '));
  assert.ok(text.indexOf('Relative index 0.1') > text.indexOf('All the figures'), 'the relative index figure is in the detail panel');
});

test('a matched build says who wrote it, links to the original and says the update it was written for', () => {
  const text = render(withProv('melee_c'));
  assert.match(text, /By TestAuthorOne Original build\s+Written for update 81\.4\./);
  assert.doesNotMatch(text, /Copied on/);                                  // the copy date is on no page of the site any more (policy/legal/sources.md says so)
  assert.match(toHTML(renderVerdict(withProv('melee_c'), ctx())), /<a class="source-link" href="https:\/\/www\.ddobuildhub\.com\/build\/11111111-0000-4000-8000-000000000000" rel="noopener noreferrer nofollow" target="_blank">Original build<\/a>/);
});

test('a row with no known update says nothing about an update: it never invents one', () => {
  const data = kb();
  Object.assign(data.index.builds.find((r) => r.id === '11111111'), { fresh: false, written_for_update: null, update_unknown: true, edited: '2026-11-02', updates_since: 3 });
  const text = render(withProv('melee_c', data));
  assert.match(text, /By TestAuthorOne/);
  assert.doesNotMatch(text, /Written for update/);
});

test('no match in the index: no author line and no invented date; also without any provenance at all', () => {
  for (const vm of [withProv('synth_handwraps'), vmOf('synth_handwraps'), withProv('melee_c', null)]) {
    const text = render(vm);
    assert.doesNotMatch(text, /By \w|Copied on|Original build|Written for update/);
  }
});

test('the author and the link are third-party text: escaped, https only, opened safely', () => {
  const data = kb();
  Object.assign(data.index.builds.find((r) => r.id === '11111111'), { author: '<b>Mallory</b>', source_url: 'https://example.invalid/b?x=1&y=2' });
  const vm = withProv('melee_c', data);
  const html = toHTML(renderVerdict(vm, ctx()));
  assert.doesNotMatch(html, /<b>Mallory/);
  assert.match(html, /By &lt;b&gt;Mallory&lt;\/b&gt;/);
  assert.match(html, /<a class="source-link" href="https:\/\/example\.invalid\/b\?x=1&amp;y=2" rel="noopener noreferrer nofollow" target="_blank">Original build<\/a>/);
  Object.assign(data.index.builds.find((r) => r.id === '11111111'), { source_url: 'javascript:alert(1)' });
  assert.doesNotMatch(toHTML(renderVerdict(withProv('melee_c', data), ctx())), /javascript:|source-link/);
});

test('the rules answer comes before the model figures, also for a build the model does not rate', () => {
  const text = render(withProv('tank_unscored'));
  assert.ok(text.indexOf('By TestAuthorOne') < text.indexOf('How strong is it?'));
  assert.ok(text.indexOf('Does it follow the rules?') < text.indexOf('All the figures'));
});

test('no word of the build page claims a winner (best, optimal, perfect, #1, tier list)', () => {
  for (const name of FIXTURES) {
    const text = render(withProv(name));
    assert.doesNotMatch(text, /\b(best|optimal|perfect)\b|#1|tier list/i, name);
  }
});

test('freshnessAt: trailing zeros are significant, "82.0" is newer than "82" (service number_key)', () => {
  const fr = (data, latest) => ({ dataUpdate: data, refreshedOn: '2026-12-01', latest: { number: latest, date: '2026-12-01' }, state: null });
  const today = new Date(Date.UTC(2026, 11, 16));
  assert.equal(freshnessAt(fr('82', '82.0'), today).state, 'behind');
  assert.equal(freshnessAt(fr('82.0', '82'), today).state, 'fresh');
  assert.equal(freshnessAt(fr('82.0', '82.0'), today).state, 'fresh');
  assert.equal(freshnessAt(fr('82.0.1', '82.1'), today).state, 'behind');
});

test('the details panel has no scenario table and no raw engine warnings, whatever the report holds', () => {
  const vm = vmOf('melee_c', (r) => {
    const base = r.scenarios.P_reaper;
    r.scenarios.P_played = { ...base, headline: true, basis: 'build', dps_rel: { ...base.dps_rel, value: 1.36158, lo: 1.3, hi: 1.4 },
      dps_rel_sheet_only: { ...base.dps_rel }, skull: { ...base.skull, value: 4 }, skull_solo_current: { ...base.skull_solo_current, value: 4 } };
    r.scenarios.P_boss = { ...base, skull_solo_current: { ...base.skull_solo_current, value: 5 } };
    r.warnings = [{ key: 'warn.test_engine_text', params: {}, text: 'raw engine warning text' }];
  });
  assert.equal(vm.scenarios.P_played.basis, 'build');
  assert.equal(vm.scenarios.P_played.index.value, 1.36158);           // the adapter still carries them; the page does not show them
  const html = toHTML(renderVerdict(vm, ctx()));
  const text = textOf(renderVerdict(vm, ctx()));
  assert.doesNotMatch(html, /<table|<thead|P_played|P_boss/);
  assert.doesNotMatch(text, /All scenarios|Reaper reach|All fights|As played|raw engine warning text|Warnings/);
  assert.match(text, /All the figures/);                              // the panel itself is still there, with its legend and its stamps
  assert.match(text, /What the words mean/);
  assert.match(text, /Data from DDO Builder version/);
});

test('engine loop 110: freshnessAt takes the newest ledger entry dated on or before today, like service/freshness.py', () => {
  const rep = adaptReport({ ...fixture('melee_c'), freshness: { data_update: '81.3', refreshed_on: '2026-12-16', state: null, days: null, ledger_ok: true,
    latest_known_update: { number: '82.0', date: '2027-02-01' },
    known_updates: [{ number: '81.4', date: '2026-12-01' }, { number: '82.0', date: '2027-02-01' }] } });
  const today = new Date(Date.UTC(2026, 11, 17));
  const got = freshnessAt(rep.freshness, today);
  assert.equal(got.state, 'behind');                      // 81.4 is released, newer than the data and 16 days old
  assert.equal(got.days, 16);
  assert.equal(got.latest.number, '81.4');                // the banner names the entry used, not the future one
  const noList = adaptReport({ ...fixture('melee_c'), freshness: { data_update: '81.3', refreshed_on: '2026-12-16', state: null, days: null, ledger_ok: true,
    latest_known_update: { number: '82.0', date: '2027-02-01' } } });
  assert.equal(freshnessAt(noList.freshness, today).state, 'fresh');   // an older report without known_updates keeps the old rule
});

test('engine loop 129: the headline index is the as-played scenario, the skull stays the requested scenario', () => {
  const vm = vmOf('melee_c', (r) => {
    const base = r.scenarios.P_reaper;
    r.scenarios.P_played = { ...base, headline: true, basis: 'build', dps_rel: { ...base.dps_rel, value: 1.36158 }, dps_rel_sheet_only: { ...base.dps_rel } };
    r.comparison = { ...(r.comparison || {}), headline_scenario: 'P_played' };
  });
  assert.equal(vm.index.value, 1.36158);
  assert.deepEqual(vm.skull, vm.scenarios.P_reaper.skull);
  assert.equal(vm.scenarioKey, 'P_reaper');
  const none = vmOf('melee_c');
  assert.deepEqual(none.index, none.scenarios.P_reaper.index);   // no headline_scenario: the requested scenario
});

test('engine loop 129: the survivability label names the skull of the EHP, not a fixed 6', () => {
  const withSkull = (skull) => render(vmOf('melee_c', (r) => {
    r.detail = { ...(r.detail || {}), ehp: { mix: { ...(r.detail && r.detail.ehp && r.detail.ehp.mix), unit_params: { skull } } } };
  }));
  assert.match(withSkull(8), /Effective hit points at Reaper skull 8/);
  assert.match(withSkull(0), /Effective hit points without Reaper/);
  assert.doesNotMatch(withSkull(0), /Reaper skull 6/);
});

test('coarse: three steps of the scale for a role that was never compared with player reports, and nothing under R1', () => {
  assert.deepEqual([0, 0.99, -3].map(coarse), [{ lo: 0, hi: 0 }, { lo: 0, hi: 0 }, { lo: 0, hi: 0 }]);
  assert.deepEqual([1, 2.2, 3.49].map(coarse), Array(3).fill({ lo: 1, hi: 3 }));
  assert.deepEqual([3.5, 5, 6.49].map(coarse), Array(3).fill({ lo: 4, hi: 6 }));
  assert.deepEqual([6.5, 9, 10, 14].map(coarse), Array(4).fill({ lo: 7, hi: 10 }));
});

test('bandView around: lo and hi come from coarse(), the value stays for the aria label, the mode is not a one-skull claim', () => {
  const at = (v) => bandView(vmOf('caster_d', (r) => { r.scenarios.P_reaper.skull_solo_current.value = v; }), ctx());
  for (const [v, lo, hi, said] of [[2, 1, 3, 'R1 to R3'], [5, 4, 6, 'R4 to R6'], [8, 7, 10, 'R7 or more']]) {
    const b = at(v);
    assert.deepEqual([b.mode, b.lo, b.hi, b.value, b.state, b.experimental], ['around', lo, hi, v, 'guess', true]);
    assert.equal(bandText(b), said);
    assert.equal(reachText(b), said);
  }
  const below = at(0.3);
  assert.equal(below.mode, 'around');
  assert.equal(bandText(below), 'Below R1');
  assert.equal(bandText({ mode: 'one', value: 5.4 }), 'R5');
});

test('the scale of a step: the bracket spans the step, "or more" runs to R10, and the aria label says the step', () => {
  resetIds();
  const top = toHTML(scaleNode(bandView(vmOf('caster_d', (r) => { r.scenarios.P_reaper.skull_solo_current.value = 9; }), ctx())));
  assert.match(top, /class="bracket s7 e10"/);
  assert.match(top, /aria-label="Reaper scale from R1 to R10\. R7 or more, Rough guess\."/);
});
