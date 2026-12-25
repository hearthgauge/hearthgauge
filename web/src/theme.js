// Light unless the visitor asked for dark (the key in the header). A plain script in <head>, before the stylesheets, so
// that a page never flashes the other theme; the choice stays in this browser (storage key `theme`, privacy page).
(function () {
  var root = document.documentElement;
  var BAR = { light: '#c9cfd1', dark: '#14171a' };       // --desk of each theme in shell.css

  function read() {
    try { return JSON.parse(localStorage.getItem('theme')) === 'dark' ? 'dark' : 'light'; } catch (e) { return 'light'; }
  }
  function show(theme) {
    root.dataset.theme = theme;
    var bar = document.querySelector('meta[name="theme-color"]');
    if (bar) bar.content = BAR[theme];
    var key = document.getElementById('theme-key');
    if (key) key.setAttribute('aria-pressed', String(theme === 'dark'));
  }

  show(read());
  document.addEventListener('DOMContentLoaded', function () { show(root.dataset.theme); });
  document.addEventListener('click', function (e) {
    if (!e.target.closest || !e.target.closest('#theme-key')) return;
    var next = root.dataset.theme === 'dark' ? 'light' : 'dark';
    show(next);
    try { localStorage.setItem('theme', JSON.stringify(next)); } catch (err) { /* storage blocked: the choice lasts for this page */ }
  });
  // another tab changed it, or the browser brought this page back from its memory
  window.addEventListener('storage', function (e) { if (e.key === 'theme' || e.key === null) show(read()); });
  window.addEventListener('pageshow', function (e) { if (e.persisted) show(read()); });
}());
