// Shared page chrome: every page (the app, the permalink, the method and legal pages) loads the dictionary and the
// site config, then fills the footer: non-affiliation line, the credit to DDO Builder, the takedown contact and the
// data stamp (SAFE-1). One place, so no page can miss them.
import { loadDictionary, applyStatic } from './i18n.js';
import { loadPolicy, policyLine } from './policy.js';
import { creditNodes } from './credit.js';
import { toDOM } from './vdom.js';

const $ = (id) => document.getElementById(id);

export async function loadSite(url = new URL('../config/site.json', import.meta.url), fetchImpl = globalThis.fetch) {
  const res = await fetchImpl(url);
  if (!res.ok) throw new Error('site_unavailable');
  return res.json();
}

export function fillSite(site) {
  const name = $('site-name');
  if (name) name.textContent = site.name;
  const n = creditNodes(site, '');
  const credit = $('credit');
  if (credit) credit.replaceChildren(...n.credit.map((x) => toDOM(x)));
  const takedown = $('takedown');
  if (takedown) takedown.replaceChildren(...n.takedown.map((x) => toDOM(x)));
}

export function fillStamp(site, refreshedOn) {
  const el = $('refreshed');
  if (el) el.textContent = creditNodes(site, refreshedOn || '').stamp;
}

// Footer line and upload notice come from policy/strings.json (through config/policy.json); empty when absent.
export function fillPolicyLines(policy, site) {
  const set = (el, v) => { if (el && el.textContent !== v) el.textContent = v; };
  set($('privacy-line'), policyLine(policy, 'upload_notice', site));
  set($('footer-line'), policyLine(policy, 'footer_line', site));
}

// Dictionary, site config, policy lines. Returns {site, policy, ok}; ok is false when the dictionary or the site
// file could not load (the page then shows only what its static markup has).
export async function bootChrome() {
  let site = {};
  try {
    await loadDictionary();
    applyStatic();
  } catch (e) { return { site, policy: {}, ok: false, why: 'dictionary' }; }
  try {
    site = await loadSite();
    fillSite(site);
  } catch (e) { return { site: {}, policy: {}, ok: false, why: 'site' }; }
  const policy = await loadPolicy();
  fillPolicyLines(policy, site);
  return { site, policy, ok: true };
}
