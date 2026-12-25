// Loaded in the head, before the first paint (the CSP allows no inline script): an address that asks for a tool never
// shows the list of tools first.
if (new URLSearchParams(location.search).get('t')) document.documentElement.dataset.t = '';
