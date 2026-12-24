// The result is a step of the browser history: Back returns to the start page. Pure decisions, tested without a browser (tests/web/steps.test.mjs).
// An entry this page pushed has the state {result: true}.
export const resultAddress = (sample) => (sample ? '/?example=' + encodeURIComponent(sample) : '/#result');   // an example can be bookmarked, an upload cannot
export const stepOnShow = (state) => (state && state.result ? 'replace' : 'push');
export const againAction = (state, fromBack) => (fromBack !== true && state && state.result ? 'back' : 'reset');   // the button is Back; popstate calls it with true
// `saved`: the tab still holds the result (storage.js loadTabResult). Forward onto the result entry, or the address /#result typed again, shows it again.
export const popAction = (state, shown, saved = false, hash = '') => {
  const entry = !!(state && state.result);
  if (!entry && shown) return hash === '#result' ? null : 'home';
  if (!shown && (entry || hash === '#result')) return saved ? 'restore' : entry ? 'forget' : null;
  return null;
};
// A reload keeps the entry's state (and the address keeps #result): the result comes back when the tab still holds it, else the entry is forgotten.
export const bootAction = (state, hash = '', saved = false) => ((state && state.result) || hash === '#result' ? (saved ? 'restore' : 'forget') : null);
export const exampleFrom = (search, shown) => { const id = new URLSearchParams(search || '').get('example'); return (id && Array.isArray(shown) && shown.find((s) => s && s.id === id)) || null; };
