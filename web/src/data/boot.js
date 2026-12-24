// Loaded in the head, before the first paint (the CSP allows no inline script): says that scripts run and which kind the
// address asks for, so that data.css lays the page out at once as it will be, and nothing moves when the data arrives.
document.documentElement.dataset.js = '';
if (new URLSearchParams(location.search).get('k')) document.documentElement.dataset.k = '';
