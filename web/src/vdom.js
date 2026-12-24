// Tiny virtual DOM. Views build plain node objects with h(); the page mounts them with
// toDOM(), tests serialise them with toHTML() and scan them with textOf() and walk().
// No innerHTML anywhere: text is always escaped or set as a text node.
export function h(tag, attrs, ...children) {
  const kids = [];
  const push = (c) => {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) return c.forEach(push);
    kids.push(typeof c === 'object' ? c : String(c));
  };
  children.forEach(push);
  return { tag, attrs: attrs || {}, children: kids };
}

const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ESC[c]);
const VOID = new Set(['br', 'hr', 'img', 'input']);

export function toHTML(n) {
  if (typeof n === 'string') return esc(n);
  let a = '';
  for (const [k, v] of Object.entries(n.attrs)) {
    if (v === false || v === null || v === undefined || k.startsWith('on')) continue;
    a += v === true ? ` ${k}` : ` ${k}="${esc(v)}"`;
  }
  if (VOID.has(n.tag)) return `<${n.tag}${a}>`;
  return `<${n.tag}${a}>${n.children.map(toHTML).join('')}</${n.tag}>`;
}

const SVG_NS = 'http://www.w3.org/2000/svg';
export function toDOM(n, doc = document, svg = false) {
  if (typeof n === 'string') return doc.createTextNode(n);
  const inSvg = svg || n.tag === 'svg';                      // drawings: every node under <svg> belongs to the SVG namespace
  const el = inSvg ? doc.createElementNS(SVG_NS, n.tag) : doc.createElement(n.tag);
  for (const [k, v] of Object.entries(n.attrs)) {
    if (v === false || v === null || v === undefined) continue;
    if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, String(v));
  }
  for (const c of n.children) el.append(toDOM(c, doc, inSvg));
  return el;
}

export function textOf(n) {
  return typeof n === 'string' ? n : n.children.map(textOf).join('');
}

// Depth-first walk over element nodes; fn(node, parentChain) may return false to skip the subtree.
export function walk(n, fn, chain = []) {
  if (typeof n === 'string') return;
  if (fn(n, chain) === false) return;
  for (const c of n.children) walk(c, fn, [...chain, n]);
}

export function hasClass(n, cls) {
  return typeof n !== 'string' && typeof n.attrs.class === 'string' && n.attrs.class.split(/\s+/).includes(cls);
}

const BLOCK = new Set(['p', 'h1', 'h2', 'h3', 'h4', 'li', 'tr', 'section', 'article', 'div', 'summary', 'details', 'ul', 'table', 'pre']);
// Text a reader sees: hidden nodes (closed tooltips) are skipped, blocks end with a newline.
export function visibleText(n) {
  if (typeof n === 'string') return n;
  if (n.attrs.hidden === true) return '';
  const inner = n.children.map(visibleText).join('');
  return BLOCK.has(n.tag) ? inner.replace(/\n*$/, '') + '\n' : inner;
}
