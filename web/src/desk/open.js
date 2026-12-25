// The open dialog: drop or choose a .DDOBuild file, open an example, or go to the library. Loaded when first needed.
import { toDOM } from '../vdom.js';
import { t } from '../i18n.js';
import { precheck, precheckSize } from '../precheck.js';
import { h } from './ui.js';

// {ok: true, bytes} or {ok: false, text}. A readable reason for each refusal; nothing is sent for those.
export async function readFile(file) {
  const bad = (key) => ({ ok: false, text: t(key) + ' ' + t(key + '.fix') });
  const first = precheckSize(file.name, file.size);
  if (first) return bad(first.key);
  let bytes;
  try { bytes = new Uint8Array(await file.arrayBuffer()); } catch (e) { return { ok: false, text: t('desk.open.unreadable') }; }
  const full = precheck(file.name, bytes);
  return full ? bad(full.key) : { ok: true, bytes };
}

export function openView(samples) {
  return [
    h('div', { class: 'open-h' }, h('h2', { id: 'open-title' }, t('desk.open.title')), h('button', { type: 'button', class: 'key', 'data-act': 'close' }, t('desk.close'))),
    h('label', { class: 'drop' }, h('span', { class: 'drop-t' }, t('desk.open.drop')), h('span', { class: 'drop-s' }, t('desk.open.private')),
      h('input', { type: 'file', accept: '.DDOBuild,.ddobuild', 'data-act': 'file' })),
    h('p', { id: 'open-error', class: 'open-error', role: 'alert' }),
    samples.length ? h('h3', null, t('desk.open.examples')) : null,
    h('ul', { class: 'examples' }, samples.map((s) => h('li', null, h('button', { type: 'button', class: 'key', 'data-example': s.id }, /^sample-\d$/.test(s.id) ? t('start.ex.' + s.id.slice(7)) : s.label)))),
    h('p', null, h('a', { href: '/kb' }, t('desk.open.library'))),
    h('p', null, h('a', { href: '/#new' }, t('desk.ch.scratch'))),
  ];
}

// The dialog with its examples and its own place for the visitor check. pick(source) opens what was chosen.
export async function createDialog(node, { onShow, pick }) {
  const list = await import('../samples.js').then((m) => m.loadSamples()).catch(() => []);
  const dialog = mountDialog(node, {
    samples: list.filter((s) => s.source && /^sample-/.test(s.id)),
    onShow,
    onFile: (name, bytes) => pick({ kind: 'file', id: '', name, bytes }),
    onExample: (id) => pick({ kind: 'example', id }),
  });
  const box = document.createElement('div');
  box.id = 'pass-box-dialog';
  node.append(box);
  return dialog;
}

export function mountDialog(dialog, { samples, onFile, onExample, onShow }) {
  dialog.replaceChildren(...openView(samples).filter(Boolean).map((n) => toDOM(n)));
  const error = () => dialog.querySelector('#open-error');
  const take = async (file) => {
    if (!file) return;
    onShow();                                   // the visitor check starts when a file is chosen
    const out = await readFile(file);
    if (!out.ok) { error().textContent = out.text; return; }
    error().textContent = '';
    dialog.close();
    onFile(file.name, out.bytes);
  };
  dialog.addEventListener('change', (e) => { if (e.target.dataset.act === 'file') { take(e.target.files[0]); e.target.value = ''; } });
  dialog.addEventListener('click', (e) => {
    const b = e.target.closest('[data-act="close"], [data-example]');
    if (!b) return;
    dialog.close();
    if (b.dataset.example) onExample(b.dataset.example);
  });
  return {
    take,                                       // a file dropped on the page
    show(message = '') {
      if (!dialog.open) dialog.showModal();
      error().textContent = message;
      onShow();
    },
    close() { if (dialog.open) dialog.close(); },
  };
}
