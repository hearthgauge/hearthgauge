// "Keep in My builds", the key beside Share or save, its dialog, and the opening of a kept build ("/bench?kept=<id>",
// with "&with=<id>" to compare two). Loaded after the first build. See ../README.md "Places".
import { loadStyle, loadWords } from '../place.js';
import { keyOf } from '../session.js';
import { h } from '../ui.js';
import { t } from '../../i18n.js';
import { load, remove, save } from '../../storage.js';
import { library } from '../../builds/store.js';
import { createKeeper } from '../../builds/keeper.js';

const TAB = 'bench.kept';          // sessionStorage: which record this tab saves into
const storage = () => { try { return globalThis.sessionStorage; } catch (e) { return undefined; } };
export const tabMemory = {
  get: () => load(TAB, null, storage()),
  set: (value) => (value ? save(TAB, value, storage()) : remove(TAB, storage())),
};

const WORD = { none: 'desk.kp.keep', saved: 'desk.kp.saved', saving: 'desk.kp.saving', dirty: 'desk.kp.save', conflict: 'desk.kp.not', mismatch: 'desk.kp.not', failed: 'desk.kp.not' };
export const errorWords = (code) => t('desk.kp.err.' + (['full', 'many', 'size', 'gone'].includes(code) ? code : 'blocked'));
export const statusWords = ({ status, meta, error }) => {
  if (status === 'failed') return errorWords(error);
  if (status === 'none') return error ? errorWords(error) : t('desk.kp.say.none');
  if (status === 'saved') return t('desk.kp.say.saved', { name: meta.name });
  return t('desk.kp.say.' + status, { name: meta ? meta.name : '' });
};

const key = (act, label) => h('button', { type: 'button', class: 'key', 'data-kp': act, 'data-k': 'kp:' + act }, label);

/** The dialog's content: the state in words, what can be done about it, the name, the folder and the switch. */
export function panel(state, id) {
  const { status, meta } = state;
  const field = (name, label, value, max) => h('label', { class: 'kp-f' }, label,
    h('input', { type: 'text', value, maxlength: String(max), autocomplete: 'off', 'data-kpf': name, 'data-k': 'kp:f:' + name }));
  const acts = status === 'conflict' ? [key('copy', t('desk.kp.copy.mine')), key('over', t('desk.kp.over')), h('a', { class: 'key', href: '/bench?kept=' + id, 'data-k': 'kp:theirs' }, t('desk.kp.theirs'))]
    : status === 'mismatch' ? [key('copy', t('desk.kp.copy.this')), key('over', t('desk.kp.over'))]
      : status === 'dirty' || status === 'failed' && meta ? [key('now', t('desk.kp.now')), key('copy', t('desk.kp.copy'))]
        : meta ? [key('copy', t('desk.kp.copy'))] : [key('keep', t('desk.kp.open'))];
  return [
    h('p', { class: 'kp-say', role: 'status' }, statusWords(state)),
    h('div', { class: 'kp-acts' }, acts),
    meta ? [h('div', { class: 'kp-fields' }, field('name', t('desk.kp.name'), meta.name, 80), field('folder', t('desk.kp.folder'), meta.folder, 40)),
      h('label', { class: 'tog' }, h('input', { type: 'checkbox', checked: meta.auto, 'data-kpf': 'auto', 'data-k': 'kp:f:auto' }), t('desk.kp.auto'))] : null,
    h('p', null, h('a', { class: 'link', href: '/builds', 'data-k': 'kp:list' }, t('desk.kp.list'))),
  ];
}

const NOTE_MS = 8000;
// What "Keep" did, on screen for a while, with the way to the list; ctx.say already reads the sentence aloud. It stays
// as long as the pointer or the focus is on it, and Escape takes it away.
function note(button, text) {
  const box = document.createElement('p');
  box.className = 'kp-note';
  const link = document.createElement('a');
  link.className = 'link';
  link.href = '/builds';
  link.textContent = t('desk.kp.list');
  box.append(text + ' ', link);
  let timer = 0;
  const later = () => { clearTimeout(timer); timer = setTimeout(() => { if (box.matches(':hover, :focus-within')) later(); else box.remove(); }, NOTE_MS); };
  box.addEventListener('keydown', (e) => { if (e.key === 'Escape') { box.remove(); button.focus(); } });
  button.after(box);
  later();
}

/** The key of the header, hidden until there is something to do with it. */
export async function mount(button, ctx) {
  loadStyle(new URL('../place.css', import.meta.url));
  loadStyle(new URL('keep.css', import.meta.url));
  await loadWords('keep');
  let dialog = null, body = null, said = '';
  // Trouble is shown under the header, with the way to the choices: the key alone is easy to miss.
  const notice = document.createElement('div');
  notice.className = 'kp-bar';
  notice.hidden = true;
  const noticeText = document.createElement('p');
  const choices = document.createElement('button');
  choices.type = 'button';
  choices.className = 'key';
  choices.textContent = t('desk.kp.choices');
  choices.addEventListener('click', () => open());
  notice.append(noticeText, choices);
  document.getElementById('desk-status').before(notice);
  const [short, more] = button.querySelectorAll('span');

  const paint = (state) => {
    short.textContent = t(WORD[state.status]);
    more.textContent = state.status === 'none' ? t('desk.kp.more') : '';
    button.setAttribute('aria-label', state.status === 'none' ? t('desk.kp.open') : t('desk.kp.label', { word: t(WORD[state.status]) }));
    // only what needs the player is said aloud: every saved change is not
    const trouble = ['conflict', 'mismatch', 'failed'].includes(state.status) || state.error === 'gone' ? statusWords(state) : '';
    button.classList.toggle('kp-trouble', !!trouble);
    noticeText.textContent = ['conflict', 'mismatch'].includes(state.status) ? t('desk.kp.bar.' + state.status, { name: state.meta.name }) : trouble;
    notice.hidden = !trouble;
    choices.hidden = !state.meta;
    ctx.named(state.meta ? state.meta.name : '');
    if (trouble && trouble !== said) ctx.say(trouble);
    said = trouble;
    if (dialog?.open) ctx.render(body, panel(state, keeper.id));
  };
  const keeper = createKeeper({ desk: ctx.store, lib: library, tab: tabMemory, onChange: paint });

  function open() {
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.className = 'place kp';
      dialog.setAttribute('aria-labelledby', 'kp-title');
      const head = document.createElement('div');
      head.className = 'place-h';
      const title = document.createElement('h2');
      title.id = 'kp-title';
      title.textContent = t('desk.kp.title');
      const close = document.createElement('button');
      close.type = 'button';
      close.className = 'key';
      close.textContent = t('desk.close');
      close.addEventListener('click', () => dialog.close());
      head.append(title, close);
      body = document.createElement('div');
      body.className = 'place-b';
      dialog.append(head, body);
      dialog.addEventListener('click', (e) => {
        const b = e.target.closest('button[data-kp]');
        if (!b) return;
        const act = b.dataset.kp;
        if (act === 'copy') keeper.copy(); else if (act === 'over') keeper.overwrite(); else if (act === 'now') keeper.saveNow(); else keeper.keep();
      });
      dialog.addEventListener('change', (e) => {
        const f = e.target.dataset.kpf;
        if (f) keeper.update({ [f]: f === 'auto' ? e.target.checked : e.target.value });
      });
      dialog.addEventListener('close', () => (dialog.opener.isConnected && dialog.opener.getClientRects().length ? dialog.opener : button).focus());
      document.body.append(dialog);
    }
    dialog.opener = document.activeElement;
    dialog.showModal();
    ctx.render(body, panel(keeper.state, keeper.id));
  }

  button.addEventListener('click', async () => {
    const { status } = keeper.state;
    if (status === 'dirty') { await keeper.saveNow(); if (keeper.state.status === 'saved') ctx.say(statusWords(keeper.state)); return; }
    if (status !== 'none') { open(); return; }
    await keeper.keep();
    if (keeper.state.status !== 'saved') { open(); return; }
    const sentence = t('desk.kp.kept', { name: keeper.state.meta.name });
    ctx.say(sentence);
    note(button, sentence);
  });
  button.classList.remove('off');
}

/** {source, work, versions, pin, other, tab} of a kept build, or null. */
export async function openKept(id, { lib = library, search = globalThis.location?.search || '' } = {}) {
  const record = await lib.get(id);
  if (!record) return null;
  const source = { ...record.source, keptId: record.id };
  const { versions, pin } = record;
  let { work } = record, other = record.other, tab = '';
  const second = new URLSearchParams(search).get('with');
  const against = second ? await lib.get(second) : null;
  if (against) {
    other = against.source;
    const { gear, character, engine, pick = null } = against.work;
    work = { ...work, other: { id: keyOf(other), name: against.name, gear, character, engine, pick } };
    tab = 'compare';
  }
  return { source, work, versions, pin, ...(other ? { other } : {}), tab };
}
