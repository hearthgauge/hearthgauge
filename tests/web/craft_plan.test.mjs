// The crafting planner's rules on the published recipes. The quantities of the known recipes were added up by hand
// from the tables of DDO Wiki, one crafted part at a time.
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import {
  SYSTEMS, anyUnknown, asText, choices, clean, effectLines, finished, listing, newItem, optionId, readPlan, search, totals, unknownCost,
} from '../../web/src/craft/plan.js';

const file = (key) => new URL(`../../web/data/craft-${key}.json`, import.meta.url);
// the public copy of the repository has no web/data
const skip = existsSync(file('essence')) ? false : 'web/data is not in this copy';
const data = skip ? {} : Object.fromEntries(SYSTEMS.map((k) => [k, JSON.parse(readFileSync(file(k), 'utf8'))]));

// An item with the named choice in each named slot, taken only among what fits.
function make(key, baseName, picks = [], extra = {}) {
  const sys = data[key];
  const base = sys.bases.find((b) => b.n === baseName);
  assert.ok(base, `${key}: no base ${baseName}`);
  const item = { ...newItem(sys, key, base), ...extra };
  for (const [slotName, name] of picks) {
    const slot = base.s.find((s) => sys.slots[s] === slotName);
    assert.ok(slot !== undefined, `${key} ${baseName}: no slot ${slotName} in ${base.s.map((s) => sys.slots[s])}`);
    const o = choices(sys, item, slot).find((x) => x.n === name);
    assert.ok(o, `${key} ${baseName} ${slotName}: ${name} does not fit`);
    item.picks[slot] = optionId(o);
  }
  return item;
}

const gathered = (item) => Object.fromEntries(totals(data, [item]).gather);
function recipe(item, expected) {
  assert.deepEqual(gathered(item), expected);
  assert.equal(unknownCost(data[item.sys], item), false);
}
const slotsOf = (key, name) => data[key].slots.indexOf(name);

test('every system file has unique ids, known slots and ingredients, its source, under 60 KB gzip', { skip }, () => {
  for (const [key, sys] of Object.entries(data)) {
    const raw = readFileSync(file(key), 'utf8');
    assert.ok(gzipSync(raw, { level: 9 }).length <= 60 * 1024, key);
    assert.doesNotMatch(raw, /yourddo/i, key);
    assert.equal(!!sys.wiki, /DDO Wiki.*CC BY-SA 2\.5/.test(sys.source), key);
    assert.equal(!!sys.builder, /DDO Builder/.test(sys.source), key);
    assert.ok(sys.wiki || sys.builder, key);
    assert.equal(!!sys.noing, sys.ing.length === 0, key);
    for (const list of [sys.bases, sys.opts]) assert.equal(new Set(list.map(optionId)).size, list.length, key);
    for (const x of [...sys.bases, ...sys.opts]) {
      for (const s of x.s) assert.ok(sys.slots[s], `${key} ${x.n}`);
      for (const [i, n] of x.c || []) assert.ok(sys.ing[i] && n > 0, `${key} ${x.n}`);
      for (const i of x.e || []) assert.ok(sys.fx[i], `${key} ${x.n}`);
    }
    assert.ok(sys.bases.length && sys.opts.length, key);
  }
});

test('Essence Crafting: the level decides what fits and what the value is; no ingredients are known', { skip }, () => {
  const sys = data.essence;
  assert.ok(sys.noing);
  const ring = newItem(sys, 'essence', sys.bases.find((b) => b.n === 'Ring'));
  const extra = slotsOf('essence', 'Extra');
  assert.equal(choices(sys, { ...ring, level: 9 }, extra).length, 0, 'no extra effect below level 10');
  assert.ok(choices(sys, { ...ring, level: 10 }, extra).length > 0);
  const kept = make('essence', 'Ring', [['Extra', 'Insightful Charisma']]);
  assert.deepEqual(clean(sys, { ...kept, level: 1 }).picks, {});
  const acid = sys.opts.find((o) => o.n === 'Acid Resistance');
  assert.deepEqual(effectLines(sys, acid, 36), ['Acid Resistance +60 (Enhancement)']);
  const twice = make('essence', 'Trinket', [['Prefix', 'Acid Resistance']]);
  assert.ok(!choices(sys, twice, slotsOf('essence', 'Suffix')).some((o) => o.n === 'Acid Resistance'), 'not twice');
  assert.ok(unknownCost(sys, twice));
  assert.deepEqual(totals(data, [twice]), { gather: [], make: [] });
});

test('Thunder-Forged: the blank, then three tiers', { skip }, () => {
  recipe(make('thunder-forged', 'Thunder-Forged weapon'), { 'Thunder-Forged Dwarven Ingot': 20, 'Commendation of Valor': 15 });
  recipe(make('thunder-forged', 'Thunder-Forged weapon', [['Tier 1', 'Touch of Flames']]), {
    'Thunder-Forged Dwarven Ingot': 20 + 60, 'Commendation of Valor': 15 + 45,
  });
  const full = make('thunder-forged', 'Thunder-Forged weapon',
    [['Tier 1', '1st Degree Burns'], ['Tier 2', '2nd Degree Burns'], ['Tier 3', '3rd Degree Burns']]);
  recipe(full, {
    'Thunder-Forged Dwarven Ingot': 20 + 60 + 320 + 800, 'Commendation of Valor': 15 + 45 + 240 + 600,
    'Fire Dragon Scale': 100 + 200, 'Shadow Dragon Phlogiston': 30,
  });
  assert.equal(finished(data['thunder-forged'], full).level, 28);
  const bare = make('thunder-forged', 'Thunder-Forged weapon');
  assert.equal(choices(data['thunder-forged'], bare, slotsOf('thunder-forged', 'Tier 2')).length, 0, 'tier 2 needs tier 1');
  recipe(make('thunder-forged', 'Shadowscale Robe', [['Flawless version', 'Shadow Caster']]), {
    'Shadow Dragon Scale': 50 + 50, 'Commendation of Valor': 240 + 240,
  });
  const robe = make('thunder-forged', 'Shadowscale Robe');
  assert.ok(!choices(data['thunder-forged'], robe, slotsOf('thunder-forged', 'Flawless version')).some((o) => o.n === 'Shadow Construct'));
});

// what one item takes of the collectibles of one size, and the Commendations
const gs = (size, counts) => Object.fromEntries(Object.entries(counts).map(([name, n]) => [`Legendary ${size} ${name}`, n]));
const bits = (ah, bone, shrapnel, chain, stone, scales) => Object.fromEntries(Object.entries({
  'Glowing Arrowhead': ah, 'Gnawed Bone': bone, 'Twisted Shrapnel': shrapnel, 'Length of Infernal Chain': chain,
  'Sulfurous Stone': stone, 'Devil Scales': scales,
}).filter(([, n]) => n));

test('Legendary Green Steel: a three-tier weapon, its parts and its bonus', { skip }, () => {
  const item = make('legendary-green-steel', 'Legendary Green Steel weapon', [
    ['Tier 1 weapon augment', 'Air, Dominion, Ethereal: Magnetism 139'],
    ['Tier 2 weapon augment', 'Water, Dominion, Ethereal: Quality Glaciation 37'],
    ['Tier 3 weapon augment', 'Air, Dominion, Ethereal: Exceptional Magnetism 37'],
    ['Tier 3 second focus', 'Second focus: Water']], { haveBase: true });
  recipe(item, {
    'Commendation of Valor': 3 * 25 + 3 * 50 + 4 * 100,
    ...gs('Small', bits(2, 2, 2, 2, 2, 2)), ...gs('Medium', bits(2, 2, 1, 3, 1, 3)), ...gs('Large', bits(3, 3, 2, 3, 2, 3)),
  });
  const { gather, make: parts } = totals(data, [item]);
  assert.equal(parts.length, 10);
  assert.ok(gather.every(([name, , least]) => least === (name !== 'Commendation of Valor')), 'collectibles are "at least"');
  assert.ok(finished(data['legendary-green-steel'], item).effects.some((t) => t.startsWith('Legendary Ice:')));
  recipe(make('legendary-green-steel', 'Legendary Green Steel accessory',
    [['Tier 1 equipment augment', 'Fire, Opposition, Material: Fire Resistance +50']], { haveBase: true }),
  { 'Commendation of Valor': 75, ...gs('Small', bits(2, 2, 2, 1, 2, 3)) });
  recipe(make('legendary-green-steel', 'Legendary Green Steel accessory',
    [['Tier 3 equipment augment', 'Negative, Escalation, Ethereal: Quality Wizardry +75, Quality Intelligence Skills +6']], { haveBase: true }),
  { 'Commendation of Valor': 300, ...gs('Large', bits(2, 0, 2, 3, 3, 2)) });
  assert.ok(unknownCost(data['legendary-green-steel'], { ...item, haveBase: false }), 'the blank has no known recipe');
});

test('Alchemical: the material first, the third element among the first two', { skip }, () => {
  const axe = 'Legendary Alchemical Handaxe';
  recipe(make('alchemical', axe, [['Legendary material', 'Adamantine']]), { 'Thread of Fate': 50 });
  const t1 = [['Legendary material', 'Adamantine'], ['Legendary element tier 1', 'Fire: Combustion +148, Fire Lore +22%']];
  recipe(make('alchemical', axe, t1), { 'Thread of Fate': 100, 'Stabilizing Compound': 1 });
  const full = make('alchemical', axe, [...t1, ['Legendary element tier 2', 'Water: Legendary Freezing Gale'],
    ['Legendary element tier 3', 'Water: Spell Penetration +9, Purple slot']]);
  recipe(full, { 'Thread of Fate': 50 + 50 + 100 + 250, 'Stabilizing Compound': 3 });
  const sys = data.alchemical;
  const third = choices(sys, full, slotsOf('alchemical', 'Legendary element tier 3'));
  assert.deepEqual([...new Set(third.map((o) => o.el))].sort(), ['Fire', 'Water']);
  assert.equal(choices(sys, make('alchemical', axe), slotsOf('alchemical', 'Legendary element tier 1')).length, 0);
  const old = make('alchemical', 'Alchemical Scimitar');
  const metal = choices(sys, old, slotsOf('alchemical', 'Material'))[0];
  const heroic = { ...old, picks: { [slotsOf('alchemical', 'Material')]: optionId(metal) } };
  assert.ok(unknownCost(sys, heroic), 'the heroic steps have no known recipe');
});

test('Slave Lords: the gems of each place', { skip }, () => {
  recipe(make('slave-lords', 'Five Rings', [['Prefix', 'Attributes +5'], ['Suffix', 'Accuracy +8'], ['Set bonus', "Slave Lord's Might"]]), {
    'Broken Shackle': 50 + 20, 'Chain Links': 50 + 20, 'Broken Collar': 20, 'Shattered Symbol of Slave Lords': 20,
  });
  recipe(make('slave-lords', 'Five Rings', [['Bonus', 'Quality Attributes +1'], ['Augment slot', 'Green Augment Slot']]), {
    'Frayed Leather': 20, 'Staff Splinter': 30, 'Broken Shackle': 40, 'Chain Links': 40, 'Broken Collar': 40,
  });
  recipe(make('slave-lords', 'Legendary Chains', [['Prefix', 'Legendary Attributes +13'], ['Mythic bonus', 'Legendary Mythic Boost +3']]), {
    'Legendary Broken Shackle': 100, "Legendary Slave Master's Bust": 1,
  });
  const ring = make('slave-lords', 'Five Rings');
  assert.ok(choices(data['slave-lords'], ring, slotsOf('slave-lords', 'Prefix')).every((o) => !o.n.startsWith('Legendary')));
});

test('Nearly Complete and Cauldron of Cadence', { skip }, () => {
  const cowl = (name, gem) => recipe(make('nearly-complete', name, [['Nearly Complete: Healing Amplification', data['nearly-complete'].opts
    .find((o) => o.n.includes('Repair') && data['nearly-complete'].sets[o.b].includes(data['nearly-complete'].bases.findIndex((b) => b.n === name))).n]]), { [gem]: 25 });
  cowl('Cowl of the Drow Devotee', 'Abyssal Gem');
  cowl('Legendary Cowl of the Drow Devotee', 'Legendary Abyssal Gem');
  const aug = (name) => make('cauldron-of-cadence', 'Item with an augment slot', [['Augment slot', name]]);
  recipe(aug('Set augment: Perfect Silence'), { 'Thread of Fate': 50, 'Empty Soul Vessel': 1, 'Vestments of Ravenloft': 1 });
  recipe(aug('Set augment: Wild Fortitude'), { 'Thread of Fate': 50, 'Empty Soul Vessel': 1, 'Quori-Infused Core': 1 });
  recipe(aug('Set augment: Imbued Infusion'), { 'Thread of Fate': 50, 'Empty Soul Vessel': 1, "Kelas' Volatile Mixture": 1 });
});

test('the systems with no known ingredient still offer their choices', { skip }, () => {
  for (const key of ['green-steel', 'dinosaur-bone', 'viktranium', 'nearly-finished', 'incredible-potential', 'lost-purpose']) {
    const sys = data[key];
    assert.ok(sys.noing, key);
    const item = newItem(sys, key);
    const slot = sys.bases[0].s.find((s) => choices(sys, item, s).length);
    const o = choices(sys, item, slot)[0];
    const done = { ...item, picks: { [slot]: optionId(o) } };
    assert.ok(finished(sys, done).effects.length && unknownCost(sys, done), key);
  }
  const green = make('green-steel', 'Green Steel accessory');
  assert.equal(choices(data['green-steel'], green, slotsOf('green-steel', 'Tier 2 augment')).length, 0, 'tier 2 needs tier 1');
});

test('a choice limited to some base items has its list', { skip }, () => {
  for (const key of ['thunder-forged', 'slave-lords', 'nearly-complete', 'nearly-finished']) {
    const sys = data[key];
    const limited = sys.opts.filter((o) => key !== 'thunder-forged' || sys.slots[o.s[0]] === 'Flawless version');
    assert.ok(limited.every((o) => sys.sets[o.b]?.length), key);
  }
});

test('totals: summed across items and systems, without what is owned', { skip }, () => {
  const a = make('thunder-forged', 'Thunder-Forged weapon');
  const b = make('slave-lords', 'Five Rings', [['Prefix', 'Attributes +5']]);
  const both = Object.fromEntries(totals(data, [a, a, b]).gather);
  assert.equal(both['Thunder-Forged Dwarven Ingot'], 40);
  assert.equal(both['Broken Shackle'], 50);
  assert.ok(!('Broken Shackle' in Object.fromEntries(totals(data, [a, b], new Set(['Broken Shackle'])).gather)));
  // owning a crafted part also removes what would only make it
  const item = make('legendary-green-steel', 'Legendary Green Steel accessory',
    [['Tier 1 equipment augment', 'Fire, Opposition, Material: Fire Resistance +50']], { haveBase: true });
  const parts = totals(data, [item]).make.map(([name]) => name);
  assert.deepEqual(totals(data, [item], new Set(parts)), { gather: [], make: [] });
  const rows = listing(data, [a], new Set(['Commendation of Valor']));
  assert.deepEqual(rows.gather.find((r) => r.name === 'Commendation of Valor'),
    { name: 'Commendation of Valor', total: 15, need: 0, least: false, owned: true });
});

test('search by effect, the text of a plan, and what is read back from storage', { skip }, () => {
  const sys = data.essence;
  const ring = newItem(sys, 'essence', sys.bases.find((b) => b.n === 'Ring'));
  const all = sys.opts.filter((o) => choices(sys, ring, slotsOf('essence', 'Suffix')).includes(o));
  const found = search(sys, all, 'resistance acid', 36);
  assert.ok(found.length && found.every((o) => /acid/i.test(o.n + effectLines(sys, o, 36).join())));
  const item = make('essence', 'Trinket', [['Prefix', 'Acid Resistance']]);
  const words = { level: 'level', gather: 'To gather', make: 'To make', atleast: 'at least', unknown: 'Not all known.' };
  assert.equal(asText(data, [item], new Set(), words),
    'Trinket (Essence Crafting, level 36)\n  Prefix: Acid Resistance\n  + Acid Resistance +60 (Enhancement)\n\nNot all known.\n');
  const forged = make('thunder-forged', 'Thunder-Forged weapon');
  assert.match(asText(data, [forged], new Set(), words), /To gather\n {2}15 x Commendation of Valor\n {2}20 x Thunder-Forged Dwarven Ingot\n$/);
  assert.equal(anyUnknown(data, [forged]), false);
  assert.deepEqual(readPlan(null), { items: [], owned: [] });
  assert.deepEqual(readPlan({ items: [item, { sys: 'nope' }, 3], owned: ['a', 1] }), { items: [item], owned: ['a'] });
});
