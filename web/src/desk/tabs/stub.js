// What a tab that is not built yet shows: one plain sentence saying what will be there.
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h } from '../ui.js';

export function stubTab(key, extra = () => null) {
  return registerTab({
    key, label: 'desk.tab.' + key,
    mount(node, ctx) { this.node = node; this.update(ctx); },
    update(ctx) { ctx.render(this.node, h('div', { class: 'stub' }, h('p', null, t('desk.stub.' + key)), extra(ctx))); },
  });
}
