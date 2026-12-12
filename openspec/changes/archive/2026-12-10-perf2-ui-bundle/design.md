## Context

Valve Oil UI is a Vite build served by the printer's nginx at the site's root and at `/valve-oil/`, with the package Fluidd at `/fluidd/`. Its files in `assets/` are named for their content. The installer's guarded nginx patch writes the Valve Oil UI block between its markers and replaces any earlier form whole.

## Goals / Non-Goals

**Goals:** fewer bytes and requests on the first load and after each release, browsers that keep what hasn't changed, and a tab that survives an update. No screen loses a feature.

**Non-Goals:** changing QIDI's own `location = /index.html` (stock, left as it is), brotli (browsers only ask for it over HTTPS), and moving the Control tabs' code out of the modules Home shares with them.

## Decisions

### The version comes from the page
`index.html` sets `window.__APP_VERSION__` in an inline script, and the scripts read that global. The page is never cached and names the scripts it loads, so the version and the scripts always agree. A version-only rebuild renames no asset.

### Chunks that stay put
React, React DOM and the scheduler form one chunk, and lucide's shared code another, so icon chunks import only those two and keep their names when the app changes. A single chunk for every icon was tried and rejected: it put all icons on the first page (about 10 kB more gzipped) and split the app's shared code into ten more first-load requests, because rolldown can't tell which icons the first page uses through lucide's barrel.

### Messages split by what the first page names
`scripts/messages-plugin.ts` serves `virtual:vo-messages`. After the module graph is complete (`buildEnd`), the build walks static imports from the entries and collects the string literals and the fixed starts of template literals in those modules, the same rule `scripts/check-i18n.mjs` uses to count a message as used. Each language's messages are split into that first part and the rest, written into placeholders in `renderChunk`, so chunk hashes follow the messages. A post-order transform wraps every relative dynamic `import()` in `src/` (outside `src/i18n/`) with `withMessages`, which resolves the module only once English's rest and the shown language's rest have loaded. A failed English rest fails the import, so the screen shows the load failure. A failed rest of another language falls back to English. The dev server and tests put every message in the first part.

A hand-kept list of first-page areas with a build check was considered and rejected, because the first page uses keys from areas (tune, settings, system) that are mostly lazy, and the list would need care with every change.

### Loading failures
`vite:preloadError` and a `LoadBoundary` around each screen (keyed by route) and the lazily loaded hosts call the update check, which reloads once per new version. A screen that still can't load shows a message with Reload. With nginx answering a missing asset with 404, a renamed chunk fails cleanly at the root too.

### Immutable assets
`location ^~ /assets/` (`try_files $uri =404`), `^~ /valve-oil/assets/` and `^~ /fluidd/assets/` (alias) send `Cache-Control: public, max-age=31536000, immutable`. Both builds put only content-named files in `assets/` (checked against the pinned Fluidd archive). `gzip_static` stays server-wide. `version.json` and the pages keep `no-store`.

### First draw on a new browser
With no saved printer clock, the first render waits for the clock store or one second, whichever comes first. A clock learnt later still remounts as before.

## Risks / Trade-offs

- A key built without a literal or a fixed `area.` template start would be missing on the first page until a later screen loads. `check-i18n.mjs` already fails a message no literal or template names, so such a key can't ship.
- A message change still renames the `i18n` chunk and its importers, as before, since they reference the message chunks by hashed name.
- Opening a Tune tab for the first time shows the loading spinner while its chunk loads.
