// The keyboard of the desk: undo and redo, the arrows on the tabs and the strips, the digits, Escape. Loaded with the first build.
import { listTabs } from './registry.js';

export function wireKeys({ store, ui, showTab, goBack }) {
  document.addEventListener('keydown', (e) => {
    // only a field being typed in keeps Ctrl+Z for itself: a box or a list just touched does not
    const undoKey = (e.ctrlKey || e.metaKey) && !e.altKey;
    if (document.querySelector('dialog[open]') || e.target.closest(undoKey ? 'textarea, input:not([type=checkbox], [type=radio], [type=file])' : 'input, select, textarea')) return;
    const k = e.key.toLowerCase();
    if (undoKey && (k === 'z' || k === 'y')) {
      e.preventDefault();
      if (k === 'y' || e.shiftKey) store.redo(); else store.undo();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || !store.doc) return;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      const step = e.key === 'ArrowRight' ? 1 : -1;
      if (e.target.getAttribute('role') === 'tab') {
        const keys = listTabs().map((x) => x.key);
        const next = keys[(keys.indexOf(ui.tab) + step + keys.length) % keys.length];
        e.preventDefault(); showTab(next); document.getElementById('tab-' + next).focus();
      } else if (e.target.classList.contains('st-open')) {
        const list = [...e.target.closest('ul').querySelectorAll('.st-open')];
        const next = list[(list.indexOf(e.target) + step + list.length) % list.length];
        e.preventDefault(); next.focus();
      }
    } else if (/^[1-9]$/.test(e.key)) {
      const tab = listTabs()[Number(e.key) - 1];
      if (tab) showTab(tab.key);
    } else if (e.key === 'Escape' && (ui.history.length > 1 || ui.section === 'how' || ui.origin)) goBack();
  });
}
