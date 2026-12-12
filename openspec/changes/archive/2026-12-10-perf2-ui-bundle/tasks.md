## 1. Build and first load

- [x] 1.1 Version from `index.html`; React and lucide chunks; Spanish and Russian first parts preloaded with the Latin and Cyrillic fonts.
- [x] 1.2 Messages split into the first page's and the rest (`scripts/messages-plugin.ts`), with every dynamic import waiting for the rest; tests for the split, the transform, loading order, failure and language switches.
- [x] 1.3 Lazy Tune tabs and Phase correction, tag writer, Spoolman card, add-ons settings off the Updates screen, editor highlighting for other files.
- [x] 1.4 Cached `locale()`, `dateTimeFormat()`, `collator()`, `numberFormat()`; `lib/format.ts` uses them.
- [x] 1.5 First draw waits up to a second for the printer's clock on a new browser.
- [x] 1.6 Tailwind scans `src/` only; gzip copies of the page, JSON and public files.

## 2. Load failures

- [x] 2.1 `vite:preloadError` and `LoadBoundary` reload onto a new build, or show the failure with Reload; tests.

## 3. nginx

- [x] 3.1 Immutable `assets/` at the root, `/valve-oil/` and `/fluidd/`, 404 for a missing one; flow test; checked with nginx 1.18 against the patched QIDI site.

## 4. Browser checks

- [x] 4.2 With a tab open on Home against the fake Moonraker, build a UI change, then open Tune in that tab without reloading: the tab reloads onto the new build.
- [x] 4.3 Open every screen, Tune tab, System tab and Settings section in English, Spanish and Russian against the fake Moonraker, moving between them without reloading: no message shows as its key (84 views).
