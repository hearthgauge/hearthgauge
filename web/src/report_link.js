// "This is not what I see in game": the link from a result to the report form of the Improve page. The address carries the kind of build and
// the engine version, so the report can be reproduced. Never the build's name, its file or a figure.
import { h } from './vdom.js';
import { t } from './i18n.js';

export function reportHref(vm) {
  const p = new URLSearchParams();
  if (vm.engine && vm.engine.value) p.set('engine', vm.engine.value);
  if (vm.role && vm.role.value) p.set('role', vm.role.value);
  if (Number.isInteger(vm.build && vm.build.level)) p.set('level', String(vm.build.level));
  if (vm.stamps && vm.stamps.engineVersion) p.set('v', vm.stamps.engineVersion);
  return '/improve' + (p.toString() ? '?' + p : '') + '#report';
}
export const renderReportLink = ({ vm }) => h('a', { class: 'btn btn-quiet', href: reportHref(vm) }, t('report.title'));
