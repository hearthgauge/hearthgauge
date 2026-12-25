# web

The static front end. No build step for the browser: the folder is deployed as it is. Pages are generated from `config/site.json` and the policy text by `scripts/build_pages.py` and committed: the method, legal and 404 pages are written whole; the hand-written shells get their static text synced with the dictionaries, their header and footer written in, and their policy lines filled. Styles: `src/shell.css` (tokens, header, footer, shared by every page), `src/desk.css` (workbench and start page), `src/styles.css` (the other pages). Design decisions: `DESIGN-2.md`; product invariants: `PRODUCT.md`. The one font is self-hosted in `src/fonts/` (OFL licence next to it).

## Pages and modules

| Page | Shell | Script |
|---|---|---|
| Start page | `index.html` | `src/start.js` (hands a file to `/bench`, library search as you type, the small piece of the workbench from `src/start_demo.json`) |
| Shared result | `r.html` | `src/permalink.js`, `src/result.js`, `src/verdict.js` and `src/answers.js` (the four answers), `src/placement.js` (thirds among library builds) |
| Workbench | `bench.html` | `src/desk/` |
| Library | `kb.html` | `src/kb.js` (state, table, filters), `src/library_row.js`, `src/library_search.js` (search), `src/kb.css` |
| One library build | `build.html` | `src/build_page.js`, `src/build.css` |
| Tools | `tools.html` (`/tools?t=<key>`) | `src/tools/`, one lazy module per tool (`src/tools/README.md`) |
| Method, legal, 404 | generated | `scripts/build_pages.py` from `policy/legal/*.md` and the validation data |

The library files are static, written by `tools/kb_public.py` (private repository) into `web/kb/` (`index.json`, `styles.json`, `threads.json`, `documents.json`, `meta.json`, `builds/<id>.json`); the page never calls the API for them. Tests: `node --test tests/web/*.test.mjs` and `tests/web/test_*.py`.

## Scripts

| Script | What it does |
|---|---|
| `python3 web/scripts/build_pages.py` | Fill the pages from `config/site.json` (`--check` exits 1 when a file is out of date) |
| `.venv/bin/python web/scripts/make_start_demo.py` | The two documents of the start page's example (after a change of the model) |
| `python3 web/scripts/make_library_facts.py` | Level and item names of the library builds that open on the workbench |
| `python3 web/scripts/sync_catalogue.py` | Copy the engine message catalogue into `src/i18n/` |
| `bash web/scripts/deploy_pages.sh` | Check, then deploy to Cloudflare Pages |

## Deploy

```
export CLOUDFLARE_API_TOKEN_FILE=/path/to/token-file         # mode 600; the token is never on a command line
bash web/scripts/deploy_pages.sh --project <pages-project> --branch staging [--dry-run]
bash web/scripts/deploy_pages.sh --project <pages-project> --branch production --site <site-values.json>
```

Steps: token file check, placeholder guard (production only: any `{{NAME}}`-style placeholder in the pages (any subfolder), `_headers`, `_redirects` or `config/site.json` stops the deploy), `build_pages.py --check`, catalogue check, `node --test tests/web/*.test.mjs`, then `wrangler pages deploy`. `--dry-run` prints the steps and never calls wrangler. `staging` deploys the Pages branch `staging` (`PAGES_STAGING_BRANCH` to change it); `production` deploys the project's production branch (`PAGES_PRODUCTION_BRANCH`, default `main`). `CLOUDFLARE_ACCOUNT_ID` is passed through when set. Rollback and the rest: `MAINTAINING.md`.

## Bug fixes, engine loop 111

- `build_pages.method_body` hard-coded "Rough guess" in the FAQ question and in the "What the page may claim" paragraph, and always said the checks are "too small to justify a stronger badge". Both now follow `badge_now` (escaped, capitalised, with a/an), and the "too small" sentence appears only for the rough guess badge. At the current state (S0, rough guess) the generated page text is identical: `build_pages.py --check` passes and `web/method.html` is unchanged. Test: `tests/web/test_web_pages.py`.

## Bug fixes, engine loop 118

- Scenario table: `service.report.report()` lists `P_played` first, but the catalogue had no `scenario.P_played`, so the row heading
  showed the raw id. Before: `P_played`. After: `As played` (web-only key: the engine catalogue test forbids scenario.* keys there, like scenario.P0).
- `build_pages.method_body` filled the identity values (`fill_identity`) into already escaped HTML, so a contact label such as
  `Tom & Jerry <b>` landed raw. Before: `Tom & Jerry <b>`. After: `Tom &amp; Jerry &lt;b&gt;` (values escaped with `quote=True`).
  The generated `method.html` is byte-identical with the current config (no special characters in the values).

## Workbench (`/bench`)

One build, changed slot by slot, with every figure explained. Modules and how to add a tab: `src/desk/README.md`.
