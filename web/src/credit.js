// Credit and takedown block (SAFE-1). Every page mounts it, and a test fails if a page lacks it:
// credit and link to DDO Builder and its author, the data refresh stamp when known, and the
// takedown contact (site.contact in config/site.json: plain text for Discord, a mailto link for an email;
// {{TAKEDOWN_CONTACT}} stays visible while the owner has set nothing).
import { dayText } from './dates.js';
import { h } from './vdom.js';
import { t } from './i18n.js';
import { contactOf } from './contact.js';

function around(template, node) {
  const [pre, post] = template.split('\u0000');
  return [pre, node, post];
}

// site: config/site.json. refreshedOn: ISO date or '' (stamp omitted when unknown).
export function creditNodes(site, refreshedOn = '') {
  const link = h('a', { href: site.creditUrl, rel: 'noopener noreferrer' }, site.creditName);
  const c = contactOf(site);
  // Discord has no link that opens a direct message to a name, so it is plain text. Nothing set: the placeholder shows.
  const who = !c ? '{{TAKEDOWN_CONTACT}}' : c.href ? h('a', { href: c.href }, c.label) : c.label;
  return {
    credit: around(t('footer.credit', { link: '\u0000', author: site.creditAuthor }), link),
    takedown: around(t('footer.takedown', { email: '\u0000' }), who),
    stamp: refreshedOn ? t('footer.refreshed', { date: dayText(refreshedOn) }) : '',
  };
}
