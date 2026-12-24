// The static pages written by lot D: Sources, Calibration, and the removal-by-author procedure.
// The pages are rendered from policy/legal/*.md by web/scripts/build_pages.py; these tests read the rendered files.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import './helpers.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const page = (name) => readFileSync(join(root, 'web', name + '.html'), 'utf8');
const body = (name) => page(name).replace(/<script[\s\S]*?<\/script>/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ');

test('Sources names every source of the plan and DDO Compendium, and says no page is copied', () => {
  const text = body('sources');
  for (const s of ['ddobuildhub', 'DDO Builder', 'DDO forums', 'DDO wiki', 'DDO Compendium', 'DDO Audit', 'Standing Stone Games']) assert.ok(text.includes(s), s);
  assert.match(text, /We do not copy pages/);
  assert.match(text, /who wrote it and the link to the original/);
  assert.match(text, /game update it was written for/);
  assert.doesNotMatch(text, /Browse list|date we copied its facts and/);   // the copy date is not shown on any page: the page says it keeps it in the data only
  assert.match(text, /do not show it on the pages/);
  assert.match(text, /CC BY-SA 2\.5/);
  assert.ok(!/This page is being written/.test(text));
});

test('Sources lists the four evidence letters with the wording of the legend on a result', () => {
  const text = body('sources');
  const legend = JSON.parse(readFileSync(join(root, 'web/src/i18n/catalogue.en.json'), 'utf8')).messages;
  for (const l of ['E', 'M', 'C', 'D']) assert.ok(text.includes(legend['evidence.legend.' + l]), l);
  assert.ok(!/Simulated|Claimed by the author/.test(text), 'the old evidence words are not shown any more');
});

test('Sources, Calibration and Takedown carry the removal contact', () => {
  for (const p of ['sources', 'calibration', 'takedown', 'credits']) {
    assert.ok(page(p).includes('Kmilo06'), p);
    assert.ok(!page(p).includes('{{'), p + ' has an unfilled placeholder');
  }
});

test('Calibration says what was compared, the gap and the limit, and dates the replayed figures', () => {
  const text = body('calibration');
  assert.match(text, /Of 45 candidate cases[^.]*only 4 \(three distinct builds\)/);
  assert.match(text, /about 5 times for spells, 7 to 9 times for melee, about 20 times for ranged, against short kills only/);
  assert.match(text, /self-reported/);
  assert.match(text, /not calibrated against in-game parses/);
  assert.match(text, /lower, middle or upper third of the library builds of its own style/);
  assert.match(text, /never with a position number/);
  assert.doesNotMatch(text, /lists show groups, not ranks|Sharing a group/);
  assert.match(text, /replayed on 2 December 2026/);
  assert.match(text, /82\.2/);
  assert.ok(!/to be replayed/.test(text));
});

test('Calibration writes no absolute damage figure and no claim of rank agreement', () => {
  const text = body('calibration');
  assert.ok(!/\d[\d,. ]*\s*DPS\b/i.test(text));
  assert.match(text, /no claim about how well the model orders builds/);
});

test('Takedown has a removal-by-author procedure: all builds at once, warn the first group, right of reply', () => {
  const text = body('takedown');
  assert.match(text, /Removal by author/);
  assert.match(text, /all of them to go at once/);
  assert.match(text, /author name as it shows on your posts/);
  assert.match(text, /author-removals\.json/);
  assert.match(text, /upper third of their style/);
  assert.doesNotMatch(text, /Browse list|first group of a category/);
  assert.match(text, /right of reply/);
  assert.match(text, /within 24 hours/);
});

test('Credits name authors as their posts do and no longer promise to name only those who agreed (D-R0-1)', () => {
  const text = body('credits');
  assert.ok(!/only where they agreed/.test(text));
  assert.match(text, /named as their own post names them, with a link to the original/);
  assert.match(text, /No author has endorsed this site/);
  assert.match(text, /Removal by author/);
});

test('the footer navigation reaches every new page from every new page', () => {
  for (const p of ['sources', 'calibration', 'improve', 'kb']) {
    const html = page(p);
    for (const href of ['/kb', '/sources', '/calibration', '/improve', '/takedown']) assert.ok(html.includes('href="' + href + '"'), p + ' ' + href);
  }
});

// The method page describes what the site shows. Batch 2 shows the placement among library builds and the leveling estimate,
// and has no Experimental tag: the page must not say the opposite.
test('Method describes the four answers, the placement in thirds and the leveling estimate, and none of what was removed', () => {
  const text = body('method');
  assert.match(text, /how hard the build hits, whether it follows the rules, how it levels and how far it solos in Reaper/);
  assert.match(text, /lower, middle or upper third/);
  assert.match(text, /never a position number/);
  assert.doesNotMatch(text, /Experimental/);
  assert.doesNotMatch(text, /not part of this version|is not shown on this site\. None of them/);
  assert.doesNotMatch(text, /Not shown on this site: Top Gear, leveling/);
  assert.match(text, /Leveling tests/);
  assert.match(text, /it stays a Rough guess/);
  assert.match(text, /one player alone on Reaper 1, never on Elite or below/);              // the owner's reading of the solo leveling figure
  assert.match(text, /a step of the scale \(R1 to R3, R4 to R6, R7 or more\), not one skull/);
  assert.match(text, /two to four library builds is drawn without a verdict/);
});
