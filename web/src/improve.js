// Improve (/improve, shell improve.html): players answer short questions about rules no source settles, report a number that looks wrong, and
// see what their answers changed.
//   - one question at a time, the others in a list beside it; the filter is the kind of character the player knows;
//   - never shown: the value the engine uses, what others answered, how many answered. People copy what they see;
//   - an answer goes to POST /v1/answers; the delete code it returns stays in this browser, so an answer can be taken back;
//   - the address holds the question, the filter and the figure to report, checked like any other input.
import { bootChrome } from './chrome.js';
import { extendDictionary, t } from './i18n.js';
import { h, toDOM } from './vdom.js';
import { postAnswer, deleteAnswer, getMeta, setStagingToken, ApiError } from './api.js';
import { createPasses, resolveSiteKey, withPass } from './pass.js';
import { errorView } from './errors.js';
import { load, save } from './storage.js';

export const FOR = ['melee', 'tank', 'rogue', 'monk', 'bow', 'repeater', 'thrower', 'caster', 'druid', 'warlock'];
export const HOW = ['timed', 'log', 'tooltip', 'sheet', 'memory'];
export const FIGURES = ['damage', 'leveling', 'reaper', 'rules', 'sheet'];
const NICK = /^[A-Za-z0-9 _.-]{2,24}$/;
const SLUG = /^[a-z0-9][a-z0-9_-]{0,39}$/;

export function readState(qs, ids = []) {
  const p = new URLSearchParams(qs || '');
  const pick = (k, list) => (list.includes(p.get(k)) ? p.get(k) : '');
  const level = Number(p.get('level'));
  const slug = (k) => (SLUG.test(p.get(k) || '') ? p.get(k) : '');
  const build = { engine: slug('engine'), role: slug('role'), level: Number.isInteger(level) && level >= 1 && level <= 40 ? level : 0, engine_version: /^[0-9a-f]{16}$/.test(p.get('v') || '') ? p.get('v') : '' };
  for (const k of Object.keys(build)) if (!build[k]) delete build[k];
  return { q: pick('q', ids), who: pick('for', FOR), figure: pick('figure', FIGURES), build };
}
export function writeState(s) {
  const p = new URLSearchParams();
  if (s.who) p.set('for', s.who);
  if (s.q) p.set('q', s.q);
  return p.toString() ? '?' + p : '';
}

// The questions of one kind of character, in the order of the file (what the game shows on screen, then what must be timed or counted; largest
// effect first in each). A question open to everybody comes in third place, then every fifth; the two groups never mix.
export const queue = (questions, who = '') => [...mixed(questions.filter((q) => q.check !== 'count'), who), ...mixed(questions.filter((q) => q.check === 'count'), who)];
function mixed(questions, who) {
  const mine = questions.filter((q) => !q.for.includes('any') && (!who || q.for.includes(who) || (who === 'monk' && q.for.includes('ki'))));
  const open = questions.filter((q) => q.for.includes('any'));
  const out = [];
  for (const q of mine) { if (open.length && out.length % 5 === 2) out.push(open.shift()); out.push(q); }
  return [...out, ...open];
}
export function nextOf(list, done, after = '') {
  const i = list.findIndex((q) => q.id === after);
  const order = i < 0 ? list : [...list.slice(i + 1), ...list.slice(0, i)];
  return order.find((q) => !done.has(q.id)) || null;
}

const num = (s) => { const v = String(s == null ? '' : s).trim().replace(',', '.'); return /^-?\d+(\.\d+)?$/.test(v) ? Number(v) : NaN; };
// A number sits on the question's step (whole numbers, or tenths): the server refuses anything else.
function onStep(value, a) {
  const step = a.step || 1, k = (value - (a.min || 0)) / step;
  return Math.abs(k - Math.round(k)) < 1e-6;
}
// form: {value, how, context: {id: text}, note, nick}. Returns {body} or {errors: {field: text}}.
export function answerBody(q, form) {
  const errors = {};
  let value = form.value;
  if (q.answer.type === 'number') {
    value = num(form.value);
    if (!(value >= q.answer.min && value <= q.answer.max)) errors.value = t('improve.need.range', { min: q.answer.min, max: q.answer.max });
    else if (!onStep(value, q.answer)) errors.value = Number.isInteger(q.answer.step || 1) ? t('improve.need.whole') : t('improve.need.step', { step: q.answer.step });
  } else if (!q.answer.options.some((o) => o.id === value)) errors.value = t('improve.need.value');
  if (!HOW.includes(form.how)) errors.how = t('improve.need.how');
  const context = {};
  for (const c of q.context || []) {
    const raw = (form.context || {})[c.id];
    if (raw === undefined || String(raw).trim() === '') continue;
    const v = num(raw);
    if (v >= c.min && v <= c.max) context[c.id] = v; else errors['context-' + c.id] = t('improve.need.range', { min: c.min, max: c.max });
  }
  const extra = extras(form, errors);
  if (Object.keys(errors).length) return { errors };
  return { body: { kind: 'answer', question: q.id, version: q.version, value, how: form.how, ...(Object.keys(context).length ? { context } : {}), ...extra } };
}
export function reportBody(form, build = {}) {
  const errors = {};
  const expected = String(form.expected || '').trim(), stat = String(form.stat || '').trim();
  if (!FIGURES.includes(form.figure)) errors.figure = t('improve.need.figure');
  if (form.figure === 'sheet' && !stat) errors.stat = t('improve.need.stat');
  if (!expected) errors.expected = t('improve.need.expected');
  if (!HOW.includes(form.how)) errors.how = t('improve.need.how');
  const extra = extras(form, errors);
  if (Object.keys(errors).length) return { errors };
  return { body: { kind: 'report', figure: form.figure, ...(form.figure === 'sheet' ? { stat } : {}), expected, how: form.how, ...(Object.keys(build).length ? { build } : {}), ...extra } };
}
function extras(form, errors) {
  const note = String(form.note || '').trim(), nick = String(form.nick || '').trim();
  if (nick && !NICK.test(nick)) errors.nick = t('improve.need.nick');
  return { ...(note ? { note } : {}), ...(nick ? { nick } : {}) };
}

// ---- views
const err = (id) => h('p', { class: 'field-err', id, hidden: true });
function choice(prefix, name, legend, options, picked = '') {
  return h('fieldset', { class: 'choices', 'data-field': name, 'aria-describedby': `${prefix}-${name}-err` }, h('legend', null, legend),
    h('div', { class: 'choice-row' }, options.map((o) => h('label', { class: 'choice' }, h('input', { type: 'radio', name, value: o.id, checked: o.id === picked }), h('span', null, o.label)))), err(`${prefix}-${name}-err`));
}
function field(prefix, name, label, attrs = {}, after = null, tag = 'input') {
  const id = `${prefix}-${name}`;
  return h('div', { class: 'field', 'data-field': name }, h('label', { for: id }, label), h('span', { class: 'field-row' }, h(tag, { id, name, autocomplete: 'off', 'aria-describedby': id + '-err', ...attrs }), after), err(id + '-err'));
}
const howOptions = () => HOW.map((k) => ({ id: k, label: t('improve.how.' + k) }));
const NOTE_MAX = 280;
const moreFields = (prefix, nick) => h('details', { class: 'how more' }, h('summary', null, t('improve.more')),
  field(prefix, 'nick', t('improve.nick'), { type: 'text', maxlength: 24, value: nick || null }), h('p', { class: 'note' }, t('improve.nick.help')),
  field(prefix, 'note', t('improve.note'), { rows: 3, maxlength: NOTE_MAX }, null, 'textarea'), h('p', { class: 'note' }, t('improve.note.help')),
  h('p', { class: 'note', id: `${prefix}-note-count`, 'data-count': 'note' }, t('improve.note.count', { n: 0, max: NOTE_MAX })),
  h('p', { class: 'note', role: 'status', id: `${prefix}-note-limit` }));

export function questionView(q, { closed = false, nick = '', wide = true, prior = '' } = {}) {
  const a = q.answer;
  return h('form', { class: 'ask', id: 'ask', novalidate: true, 'data-question': q.id, 'aria-labelledby': 'ask-title' },
    h('p', { class: 'cap' }, `${q.topic}, ${t('improve.minutes', { n: q.minutes })}`),
    h('h2', { id: 'ask-title', tabindex: '-1' }, q.ask),
    q.check === 'count' ? h('p', { class: 'note' }, t('improve.count.tip')) : null,
    h('details', { class: 'steps', open: wide }, h('summary', { class: 'cap' }, t('improve.steps')), h('ol', null, q.steps.map((s) => h('li', null, s)))),
    a.type === 'number'
      ? field('ask', 'value', t('improve.answer'), { type: 'text', inputmode: Number.isInteger(a.step || 1) ? 'numeric' : 'decimal', maxlength: 8, class: 'big' }, h('span', { class: 'unit' }, a.unit))
      : choice('ask', 'value', t('improve.answer'), a.options.filter((o) => o.id !== 'unsure')),               // "Skip" says "not sure"
    prior ? h('p', { class: 'note', id: 'ask-again' }, prior) : null,
    choice('ask', 'how', t('improve.how'), howOptions()),
    (q.context || []).length ? h('div', { class: 'ctx' }, h('p', { class: 'ctx-t' }, t('improve.context')),
      q.context.map((c) => field('ask', 'context-' + c.id, c.label, { type: 'text', inputmode: 'numeric', maxlength: 6 }))) : null,
    moreFields('ask', nick),
    h('p', { class: 'send' }, h('button', { type: 'submit', class: 'btn btn-primary', disabled: closed }, t('improve.send')), h('button', { type: 'button', class: 'btn', id: 'ask-skip' }, t('improve.skip'))),
    h('p', { class: 'note' }, t('improve.stored'), ' ', h('a', { href: '/privacy' }, t('improve.stored.link'))));
}
// What this browser remembers of an earlier answer to q, in words ("You answered 42. Sending again replaces it."). Never asks the server.
export function priorText(q, rec) {
  if (!rec) return '';
  const v = rec.value;
  const shown = q.answer.type === 'number' ? (typeof v === 'number' && Number.isFinite(v) ? String(v) : '')
    : (((q.answer.options || []).find((o) => o.id === v) || {}).label || '');
  return shown ? t('improve.again', { value: shown }) : t('improve.again.blind');
}
export function doneView() { return h('div', { class: 'ask' }, h('h2', { id: 'ask-title', tabindex: '-1' }, t('improve.all_done')), h('p', { class: 'say' }, t('improve.all_done.help'))); }

export function filterView(who, onChange) {
  return h('label', { class: 'pick' + (who ? ' on' : '') }, h('span', null, t('improve.for')), h('select', { name: 'for', onchange: (e) => onChange(e.target.value) },
    [''].concat(FOR).map((k) => h('option', { value: k, selected: k === who }, t('improve.for.' + (k || 'all'))))));
}
export function listView(list, current, done, onPick) {
  const group = (key, qs) => (qs.length ? [h('h3', { class: 'cap qs-h', id: 'qs-' + key }, t('improve.list.' + key)), h('ul', { 'aria-labelledby': 'qs-' + key }, qs.map(item))] : []);
  const item = (q) => h('li', null, h('a', { href: '/improve' + writeState({ q: q.id }), 'aria-current': q.id === current ? 'true' : null, 'data-q': q.id,
    onclick: (e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); onPick(q.id); } }, h('span', null, q.title), h('span', { class: 'qs-n' }, done.has(q.id) ? t('improve.list.done') : `${q.minutes} min`)));
  return h('div', { class: 'qs', tabindex: '0', role: 'group', 'aria-label': t('improve.list') }, group('look', list.filter((q) => q.check !== 'count')), group('count', list.filter((q) => q.check === 'count')));
}
export function reportView({ figure = '', build = {}, closed = false, nick = '' } = {}) {
  return h('form', { class: 'wrong', id: 'wrong', novalidate: true, 'aria-labelledby': 'report-title' },
    Object.keys(build).length ? h('p', { class: 'note' }, t('improve.report.from', { build: [build.level ? 'level ' + build.level : '', build.role, build.engine, build.engine_version ? 'version ' + build.engine_version.slice(0, 8) : ''].filter(Boolean).join(', ') })) : null,   // everything the address adds to the report is shown
    choice('wrong', 'figure', t('improve.report.figure'), FIGURES.map((k) => ({ id: k, label: t('improve.report.' + k) })), figure),
    h('div', { id: 'wrong-stat-box', hidden: figure !== 'sheet' }, field('wrong', 'stat', t('improve.report.stat'), { type: 'text', maxlength: 40 })),
    field('wrong', 'expected', t('improve.report.expected'), { type: 'text', maxlength: 60 }),
    choice('wrong', 'how', t('improve.how'), howOptions()),
    moreFields('wrong', nick),
    h('p', { class: 'send' }, h('button', { type: 'submit', class: 'btn btn-primary', disabled: closed }, t('improve.report.send'))),
    h('p', { class: 'say', role: 'status', id: 'wrong-status', tabindex: '-1' }));
}
export function changesView(doc) {
  const list = (doc && doc.changes) || [], refused = (doc && doc.refused) || 0;
  const many = (key, n) => t(key + (n === 1 ? '.one' : '.many'), { n });
  return h('div', null,
    list.length ? h('ul', { class: 'changes' }, list.map((c) => h('li', null, h('p', { class: 'cap' }, c.date), h('h3', null, c.title), h('p', { class: 'say' }, t('improve.changes.was', { before: c.before, after: c.after })),
      h('p', { class: 'note' }, [many('improve.changes.answers', c.answers), c.source === 'players only' ? t('improve.changes.players') : t('improve.changes.source', { source: c.source })].join(', '), '.',
        (c.nicknames || []).length ? ' ' + t('improve.changes.thanks', { names: c.nicknames.join(', ') }) + '.' : null)))) : h('p', { class: 'say' }, t('improve.changes.none')),
    refused ? h('p', { class: 'note' }, many('improve.changes.refused', refused)) : null);
}

// ---- answers kept in this browser: [{id, code, q}], newest first
const mine = () => { const l = load('answers', []); return Array.isArray(l) ? l.filter((x) => x && typeof x.id === 'string' && typeof x.code === 'string') : []; };
const remember = (x) => save('answers', [x, ...mine().filter((y) => !x.q || y.q !== x.q)].slice(0, 100));
export const countLeft = (list, done) => list.filter((q) => !done.has(q.id)).length;
const forget = (id) => save('answers', mine().filter((x) => x.id !== id));

// ---- page
const valuesOf = (form) => {
  const f = new FormData(form), out = { context: {} };
  for (const [k, v] of f) if (k.startsWith('context-')) out.context[k.slice(8)] = v; else out[k] = v;
  return out;
};
function showErrors(form, prefix, errors) {
  let first = null;
  for (const box of form.querySelectorAll('[data-field]')) {
    const text = errors[box.dataset.field] || '', p = form.querySelector('#' + CSS.escape(`${prefix}-${box.dataset.field}-err`));
    p.textContent = text; p.hidden = !text;
    for (const el of box.querySelectorAll('input,textarea')) if (text) el.setAttribute('aria-invalid', 'true'); else el.removeAttribute('aria-invalid');
    if (text) { const d = box.closest('details'); if (d) d.open = true; first = first || box.querySelector('input,textarea'); }
  }
  if (first) first.focus();
}
// The note counter says how much room is left; at the limit it says so, in its own status, so a paste cut at 280 is never silent.
function wireNote(form, prefix) {
  const box = form.querySelector('#' + CSS.escape(`${prefix}-note`)), count = form.querySelector('#' + CSS.escape(`${prefix}-note-count`)), limit = form.querySelector('#' + CSS.escape(`${prefix}-note-limit`));
  if (!box || !count || !limit) return;
  const update = () => { const n = box.value.length; count.textContent = t('improve.note.count', { n, max: NOTE_MAX }); limit.textContent = n >= NOTE_MAX ? t('improve.note.limit', { max: NOTE_MAX }) : ''; };
  box.addEventListener('input', update);
  form.addEventListener('reset', () => setTimeout(update, 0));
  update();
}
// A message goes as soon as its field is touched again.
function clearOnEdit(form) {
  form.addEventListener('input', (e) => {
    const box = e.target.closest('[data-field]');
    if (!box) return;
    box.querySelector('.field-err').hidden = true;
    for (const el of box.querySelectorAll('[aria-invalid]')) el.removeAttribute('aria-invalid');
  });
}

// The state of the answers service, known before the form is drawn: 'open', 'closed', or 'down' (no reply within a few seconds).
export async function metaState(boot, wait = 3000, fetchImpl) {
  if (!boot || !boot.ok || !boot.site) return 'open';
  setStagingToken(boot.site.stagingToken);
  const ask = getMeta({ apiBase: boot.site.apiBase, fetchImpl }).then((m) => (m && m.answers === 'open' ? 'open' : 'closed'), () => 'down');
  return Promise.race([ask, new Promise((r) => setTimeout(() => r('down'), wait))]);
}
const narrow = () => typeof matchMedia === 'function' && matchMedia('(max-width: 52rem)').matches;

async function main() {
  const $ = (id) => document.getElementById(id);
  const mount = (id, node) => $(id).replaceChildren(toDOM(node));
  const json = (name) => fetch(new URL(name, import.meta.url)).then((r) => { if (!r.ok) throw new Error(name); return r.json(); });
  const booting = bootChrome();
  const [boot, words, file, changes, meta] = await Promise.all([booting, json('./i18n/en.improve.json').catch(() => null), json('../config/questions.json').catch(() => null), json('../config/changes.json').catch(() => null), booting.then((b) => metaState(b))]);
  if (!words || !boot.ok) return;                                        // the static text stays
  extendDictionary(words);
  const questions = (file && file.questions) || [];
  let s = readState(location.search, questions.map((q) => q.id));
  let closed = meta === 'closed', nick = '';
  const done = new Set(mine().map((x) => x.q));
  if (s.q && done.has(s.q) && nextOf(queue(questions, s.who), done)) s = { ...s, q: '' };       // a page opened on an answered question opens on the first unanswered one
  const site = boot.site;
  const passes = createPasses({ apiBase: site.apiBase, siteKey: resolveSiteKey(site, location.hostname) });
  const send = (body) => withPass(passes, (pass) => postAnswer(body, { apiBase: site.apiBase, pass }));
  const say = (id, ...kids) => $(id).replaceChildren(...kids.map((k) => toDOM(k)));
  const OWN = { busy: 'improve.fail.busy', answers_closed: 'improve.closed', bad_request: 'improve.fail.refused', network: 'improve.fail.network', stub: 'improve.closed', internal_error: 'improve.fail.server', data_error: 'improve.fail.server' };
  const failText = (e) => { const code = e instanceof ApiError ? e.code : 'network'; return OWN[code] ? t(OWN[code]) : errorView(e).text; };

  function draw(focus) {
    const list = queue(questions, s.who);
    const q = questions.find((x) => x.id === s.q) || nextOf(list, done);
    s.q = q ? q.id : '';
    mount('ask-filter', filterView(s.who, (who) => { s = { ...s, who, q: '' }; keep(); draw(); $('ask-filter').querySelector('select').focus(); }));
    const left = countLeft(list, done);
    $('ask-count').textContent = left < list.length ? t('improve.left', { n: left }) : String(list.length);
    mount('ask-box', q ? questionView(q, { closed, nick, wide: !narrow(), prior: done.has(q.id) ? priorText(q, mine().find((x) => x.q === q.id)) : '' }) : doneView());
    mount('ask-list', listView(list, s.q, done, (id) => { say('ask-status'); s = { ...s, q: id }; keep(true); draw(true); }));
    if (q) wireAsk(q, list);
    if (focus) {
      $('ask-title').focus({ preventScroll: true });
      // The confirmation sits just above the question: when there is one, it is the top of what must stay in view.
      const top = $('ask-status').textContent ? $('ask-status') : $('ask-box');
      top.scrollIntoView({ block: 'nearest' });
      if (top.getBoundingClientRect().top < 0) top.scrollIntoView();
    }
  }
  const keep = (step) => history[step ? 'pushState' : 'replaceState'](null, '', '/improve' + writeState(s));
  function wireAsk(q, list) {
    const form = $('ask');
    clearOnEdit(form); wireNote(form, 'ask');
    const go = () => { const n = nextOf(list, done, q.id); s = { ...s, q: n && n.id !== q.id ? n.id : '' }; keep(); draw(true); };
    $('ask-skip').addEventListener('click', () => { say('ask-status'); const i = list.findIndex((x) => x.id === q.id); const n = nextOf(list, new Set([...done, q.id]), q.id) || list[(i + 1) % list.length]; s = { ...s, q: n.id }; keep(); draw(true); });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const out = answerBody(q, valuesOf(form));
      showErrors(form, 'ask', out.errors || {});
      if (out.errors) return;
      const button = form.querySelector('[type=submit]');
      button.disabled = true; say('ask-status', t('improve.sending'));
      try {
        const got = await send(out.body);
        nick = out.body.nick || nick;
        remember({ id: got.id, code: got.delete_code, q: q.id, value: out.body.value }); done.add(q.id);
        thanks(q, got.id); go();
      } catch (x) { button.disabled = closed; say('ask-status', failText(x)); $('ask-status').focus(); }
    });
  }
  // A confirmation with "Take it back", in a status line: for an answer and for a report alike (the server returns a delete code for both).
  function undoable(statusId, message, id, after) {
    say(statusId, message + ' ', h('button', { type: 'button', class: 'linkish', onclick: async (e) => {
      const kept = mine().find((x) => x.id === id);
      if (!kept) return;
      e.target.disabled = true;
      try { await deleteAnswer(id, kept.code, { apiBase: site.apiBase }); } catch (x) { if (!(x instanceof ApiError && (x.code === 'not_found' || x.code === 'gone'))) return say(statusId, failText(x)); }
      forget(id); say(statusId, t('improve.undone')); after();
    } }, t('improve.undo')));
  }
  const thanks = (q, id) => undoable('ask-status', t('improve.sent', { title: q.title }), id, () => { done.delete(q.id); s = { ...s, q: q.id }; keep(); draw(true); });
  function drawReport() {
    mount('report-box', reportView({ figure: s.figure, build: s.build, closed, nick }));
    const form = $('wrong');
    clearOnEdit(form); wireNote(form, 'wrong');
    form.addEventListener('change', () => { $('wrong-stat-box').hidden = valuesOf(form).figure !== 'sheet'; });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const out = reportBody(valuesOf(form), s.build);
      showErrors(form, 'wrong', out.errors || {});
      if (out.errors) return;
      const button = form.querySelector('[type=submit]');
      button.disabled = true; say('wrong-status', t('improve.sending'));
      try {
        const got = await send(out.body);
        remember({ id: got.id, code: got.delete_code, q: '' });
        form.reset(); $('wrong-stat-box').hidden = true; undoable('wrong-status', t('improve.report.sent'), got.id, () => {});
        $('wrong-status').scrollIntoView({ block: 'nearest' });
      } catch (x) { say('wrong-status', failText(x)); $('wrong-status').focus(); }
      button.disabled = closed;
    });
  }
  if (questions.length) draw(); else { $('ask-box').replaceChildren(); say('ask-status', t('improve.error')); }
  drawReport();
  mount('changes-box', changesView(changes));
  addEventListener('popstate', () => { s = { ...readState(location.search, questions.map((q) => q.id)), figure: s.figure, build: s.build }; draw(); });
  if (s.figure || location.hash === '#report') $('report').scrollIntoView();
  function banner(state) {
    closed = state === 'closed';
    const box = $('ask-closed');
    box.hidden = state === 'open';
    box.replaceChildren(...(state === 'closed' ? [t('improve.closed')] : state === 'down' ? [t('improve.unreachable') + ' ', toDOM(h('button', { type: 'button', class: 'linkish', onclick: async () => banner(await metaState(boot)) }, t('improve.retry')))] : []));
    for (const b of document.querySelectorAll('#ask [type=submit],#wrong [type=submit]')) b.disabled = closed;
  }
  banner(meta);
  if (location.search && !s.figure && !Object.keys(s.build).length && location.search !== writeState(s)) keep();   // a bad address is rewritten to what is shown
}

if (typeof document !== 'undefined' && document.getElementById('ask-box')) main();
