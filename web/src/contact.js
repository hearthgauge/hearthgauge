// The takedown and report contact, in one place. site.contact = {kind, handle, label}; kind is 'discord' (a direct
// message to a Discord user: shown as plain text, never a link) or 'email' (a mailto link). The older flat
// site.contactEmail still works as an email contact. Returns null while nothing real is set (empty or a {{PLACEHOLDER}}).
const real = (v) => { const s = String(v == null ? '' : v).trim(); return s && !s.includes('{{') ? s : ''; };

export function contactOf(site) {
  const c = (site && site.contact) || {};
  const kind = real(c.kind).toLowerCase();
  if (kind === 'discord') {
    const handle = real(c.handle);
    return handle ? { kind: 'discord', handle, label: real(c.label) || `${handle} on Discord` } : null;
  }
  const email = real(kind === 'email' ? c.handle : '') || real(site && site.contactEmail);
  return email ? { kind: 'email', handle: email, label: real(c.label) || email, href: 'mailto:' + email } : null;
}

// The words a person needs to reach us, for plain text: "Kmilo06 on Discord" or the address.
export const contactLabel = (site) => { const c = contactOf(site); return c ? c.label : ''; };
