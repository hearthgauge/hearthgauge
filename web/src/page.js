// Entry point of the static pages (method and legal pages, rendered at build time by scripts/build_pages.py).
// All they need at run time is the shared chrome.
import { bootChrome } from './chrome.js';

bootChrome();
