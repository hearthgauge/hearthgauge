// Claims registry reader. The Reaper band badge function and the survivability cap come from the registry file
// (validation/claims.json, VALIDATION-1), never from front-end strings. config/claims.json is a verbatim copy of validation/claims.json, written by
// web/scripts/sync_config.py (a static site cannot read ../validation at run time). Never edit the copy.
export async function loadClaims(url = new URL('../config/claims.json', import.meta.url), fetchImpl = globalThis.fetch) {
  const res = await fetchImpl(url);
  if (!res.ok) throw new Error('claims_unavailable');
  return res.json();
}

// 'estimate' only in the state(s) the registry maps to it (S1); everything else, and any
// missing or malformed registry, is the safe 'guess'.
export function bandBadgeState(claims, state) {
  const s = state || (claims && claims.state);
  const word = claims && claims.band_badge && claims.band_badge[s];
  return word === 'estimate' ? 'estimate' : 'guess';
}

export function bandMaxWidth(claims) {
  const w = claims && claims.band_display && claims.band_display.max_width;
  return Number.isFinite(w) ? w : 6;
}

// Survivability badge (claim C-SURV): capped at 'estimate' until the registry allows 'verified' for an E figure.
// The cap only lowers a badge: a D figure stays a rough guess (the claim never raises a letter).
export function survivabilityState(claims, letter) {
  const c = claims && claims.claims && claims.claims['C-SURV'];
  if (letter !== 'E' && letter !== 'M' && letter !== 'C') return 'guess';
  return c && c.allowed === true && letter === 'E' ? 'verified' : 'estimate';
}
