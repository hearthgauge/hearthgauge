// Shared by the desk tests: the dictionaries, a small state document and a client that answers when told to.
import { readFileSync } from 'node:fs';
import { setDictionary, mergeDictionaries } from '../../web/src/i18n.js';

const words = (name) => JSON.parse(readFileSync(new URL('../../web/src/i18n/' + name, import.meta.url), 'utf8'));
export const loadWords = () => setDictionary(mergeDictionaries([words('en.json'), words('en.bench.json')]));

const gearOf = (names) => ({ slots: Object.fromEntries(Object.entries(names).map(([slot, item]) => [slot, { item, augments: [] }])), weapon_filigrees: [], artifact_filigrees: [] });
export const BASE = gearOf({ Goggles: 'Old Goggles', Necklace: 'Old Necklace', Weapon1: 'Axe' });

// A state document for a request: the DPS says which gear and conditions were asked.
export function docFor(req) {
  const gear = req.gear || BASE;
  const slots = Object.entries(gear.slots);
  const total = 1000 * slots.length + (req.conditions.skull || 0);
  return {
    kind: 'bench', build: { name: 'T', race: 'Human', level: 30, classes: [], engine: { value: 'x', name: 'x', choices: [] } },
    conditions: { value: { ...req.conditions }, targets: [], toggles: [] },
    gear: { value: gear, slots: slots.map(([slot, s]) => ({ slot, item: s.item, sockets: [], lines: [{ text: 'a', state: 'counted' }], weapon: null })), filigrees: [], sets: [], filigree_limits: { weapon: 10, artifact: 5 } },
    figures: [{ key: 'melee_power', label: 'Melee Power', value: 100 + slots.length, unit: '', evidence: 'E' }],
    damage: {
      total: { value: total, lo: total - 10, hi: total + 10, evidence: 'D' },
      groups: [{ key: 'auto', label: 'Weapon hits', value: total }],
      rows: [{ id: 'main_hand', name: 'Weapon', kind: 'weapon', value: total, share: 1, per_min: 10, per_use: 5, crit_chance: null, crit_mult: 3, cooldown_s: null, evidence: 'M', note: 'From Old Goggles', factors: [{ label: 'Swing', value: 5, text: '', evidence: '' }] }],
      chain: [{ label: 'Hit', value: 10, text: '2 x 5', evidence: 'E', stats: ['melee_power'] }, { label: 'Per second', value: total, text: 'x', evidence: 'M', stats: [] }],
      drivers: [], not_counted: [],
    },
    stats: { melee_power: { label: 'Melee Power', value: 100 + slots.length, unit: '', evidence: 'E', steps: [{ label: 'Rage', value: 10 }], rows: [
      { source: 'Feat A', kind: 'feat', slot: '', type: 'Feat', amount: 90, stacks: 1, points: 90, state: 'counted', by: '', why: '' },
      { source: 'Item B', kind: 'item', slot: 'Goggles', type: 'Insight', amount: 3, stacks: 1, points: 0, state: 'beaten', by: 'Feat A', why: '' },
      { source: 'Buff C', kind: 'buff', slot: '', type: 'Rage', amount: 2, stacks: 1, points: 0, state: 'inactive', by: '', why: 'its stance is off' }] } },
    defence: { skull: 6, note: 'n', rows: [{ key: 'phys', label: 'Physical', ehp: 700, evidence: 'C', parts: [{ label: 'Hit Points', value: 1000 }, { label: 'PRR', value: 100 }] }] },
    warnings: [],
  };
}

// Timers that fire when told to.
export function fakeClock() {
  let now = 0, next = 1;
  const timers = new Map();
  return {
    setTimeout(fn, ms) { const id = next++; timers.set(id, { fn, at: now + ms }); return id; },
    clearTimeout(id) { timers.delete(id); },
    async tick(ms) {
      now += ms;
      for (const [id, x] of [...timers]) if (x.at <= now) { timers.delete(id); x.fn(); }
      await flush();
    },
  };
}
export const flush = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };

// A client whose answers are given by hand: sent[i].ok(), .fail(code).
export function manualClient() {
  const sent = [];
  return {
    sent,
    send(request, bytes, opts = {}) {
      return new Promise((resolve, reject) => {
        sent.push({
          request, opts,
          ok: async (doc) => { resolve(doc || docFor(request)); await flush(); },
          fail: async (code, extra = {}) => { reject(Object.assign(new Error(code), { code, ...extra })); await flush(); },
        });
      });
    },
    states() { return sent.filter((x) => x.request.view === 'state'); },
  };
}
