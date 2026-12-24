import { contactLabel } from './contact.js';
// Policy strings (LEGAL): the upload notice, the share notice, the footer non-affiliation line and the privacy
// sentences are read from config/policy.json, a copy of policy/strings.json written by
// web/scripts/sync_config.py. Nothing here types a privacy claim; this module only loads and fills placeholders.
export async function loadPolicy(url = new URL('../config/policy.json', import.meta.url), fetchImpl = globalThis.fetch) {
  try {
    const res = await fetchImpl(url);
    return res.ok ? res.json() : {};
  } catch (e) { return {}; }
}

// {{UPPER_CASE}} placeholders of the strings file, filled from config/site.json. An unknown placeholder stays
// as written (the owner has not set it yet), so a missing value is visible instead of silently empty.
export function fillPolicy(text, site = {}) {
  const values = { NAME: site.name, TAKEDOWN_CONTACT: contactLabel(site) };
  return String(text == null ? '' : text).replace(/\{\{([A-Z_]+)\}\}/g, (m, k) => (values[k] ? String(values[k]) : m));
}

export const policyLine = (policy, key, site) => (policy && typeof policy[key] === 'string' ? fillPolicy(policy[key], site) : '');
