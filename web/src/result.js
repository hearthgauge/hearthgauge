// Mounts a report on the page: verdict, share panel, wrong-number menu, tooltips. Used by the app (a fresh result)
// and by the permalink page (a shared result), so both render the same way.
import { renderVerdict } from './verdict.js';
import { renderSharePanel, wireShare, shareUrl } from './share.js';
import { renderReportLink } from './report_link.js';
import { wireTooltips, unlabelled, resetIds } from './evidence.js';
import { policyLine } from './policy.js';
import { toDOM } from './vdom.js';
import { postShare } from './api.js';

// o: {claims, tolerance, calibratedOnUpdate, methodHref, site, policy, origin, apiBase, pass(), resultId, shareId,
//     onCompare, today, debug}. `state.shareId` is filled when the user shares (read by the wrong-number menu).
// Returns {unwire, state}.
// The share panel shares the answer on screen: the second request (leveling) gives the result a new id.
let current = null;
export function setResultId(id) { if (current) current.resultId = id; }

export function mountResult(root, vm, o) {
  const state = { shareId: o.shareId || null };
  const base = { styles: o.styles || null, engineNode: o.engineNode || null, tolerance: o.tolerance, calibratedOnUpdate: o.calibratedOnUpdate, claims: o.claims, today: o.today || new Date(),
    methodHref: o.methodHref, onCompare: o.onCompare || null, onAgain: o.onAgain || null, againHref: o.againHref || null, sample: !!o.sample };
  resetIds();
  const link = o.shareId ? shareUrl(o.origin, '/r/' + o.shareId) : '';
  const shareCtx = { ...base, vm, resultId: o.resultId, shareLink: link, canShare: !!(o.resultId && o.apiBase), origin: o.origin,
    notice: policyLine(o.policy, 'share_notice', o.site), state,
    client: { share: async (id) => { const r = await postShare(id, { apiBase: o.apiBase, pass: o.pass ? await o.pass() : '' }); state.shareId = r.share_id; return r; } } };
  current = shareCtx;
  const tree = renderVerdict(vm, { ...base, shareNode: renderSharePanel(shareCtx), reportNode: renderReportLink({ vm }) });
  if (o.debug) console.log('unlabelled', unlabelled(tree));
  root.replaceChildren(toDOM(tree));
  const unwire = wireTooltips(root);
  const panel = root.querySelector('#share-panel');
  if (panel) wireShare(panel, shareCtx);
  return { unwire, state };
}
