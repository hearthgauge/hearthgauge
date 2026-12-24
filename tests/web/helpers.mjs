// Shared setup for the web unit tests: the merged dictionary (en.json, en.build.json, en.kb.json) and dev catalogue, plus test-only rule keys.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { setDictionary, mergeDictionaries, DICTIONARY_FILES } from '../../web/src/i18n.js';
import { setCatalogue } from '../../web/src/catalogue.js';

const here = dirname(fileURLToPath(import.meta.url));
const web = join(here, '..', '..', 'web');
const json = (p) => JSON.parse(readFileSync(p, 'utf8'));
const jsonOrEmpty = (p) => { try { const t = readFileSync(p, 'utf8'); return t.trim() ? JSON.parse(t) : {}; } catch (e) { if (e.code === 'ENOENT') return {}; throw e; } };

// The page dictionary is en.json + en.build.json + en.kb.json (a duplicate key between files throws).
export const en = mergeDictionaries(DICTIONARY_FILES.map((f) => jsonOrEmpty(join(web, 'src/i18n', f))));
export const devCatalogue = json(join(web, 'src/i18n/catalogue.en.json')).messages;
export const claims = json(join(web, 'config/claims.json'));
export const site = json(join(web, 'config/site.json'));
export const fixture = (name) => json(join(here, 'fixtures', name + '.json'));
// Release 0 KB export fixtures (tests/web/fixtures/kb): fixtureKb('index'), fixtureKb('meta'), fixtureKb('builds/11111111'), fixtureKb('pairs').
export const fixtureKb = (name) => json(join(here, 'fixtures', 'kb', name + '.json'));
export const TEST_KEYS = {
  'rule.info_one': 'Test note one.', 'rule.warn_one': 'Test warning with {n} items.', 'rule.error_one': 'Test error about {feat}.',
  'conf.uncalibrated': 'Test confidence reason.',
};

export function setup(extra = {}) {
  setDictionary(en);
  setCatalogue({ ...devCatalogue, ...TEST_KEYS, ...extra });
}

export const ctx = (over = {}) => ({ tolerance: 3, calibratedOnUpdate: '81.3', claims, today: new Date(Date.UTC(2026, 10, 21)), methodHref: '/method', ...over });
export const FIXTURES = ['melee_c', 'caster_d', 'synth_handwraps', 'synth_fullgear', 'tank_unscored', 'v13_rules', 'v10_old'];
