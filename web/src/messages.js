// Message objects {key, raw, params} -> view nodes. A known catalogue key renders its English
// text; anything else renders "Model note" with the raw engine text inside a collapsed <details>.
import { h } from './vdom.js';
import { resolveMsg, lookup } from './catalogue.js';
import { t } from './i18n.js';
import { american } from './spelling.js';

const listOf = (xs) => (xs.length < 2 ? xs.join('') : xs.slice(0, -1).join(', ') + ' and ' + xs[xs.length - 1]);

export function msgNode(msg) {
  if (msg && msg.key === 'rules.assumed') return t('rules.assumed', { names: listOf(msg.params.names.map((n) => lookup('input.' + n) || n)) });
  const r = resolveMsg(msg);
  if (r.known) return american(r.text);
  return h('details', { class: 'model-note' }, h('summary', null, r.text), h('pre', { 'data-plain': true }, r.raw));
}
