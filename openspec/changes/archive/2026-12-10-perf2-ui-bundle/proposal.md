## Why

Every Valve Oil release renamed nearly all of Valve Oil UI's scripts, React included, even when no UI code changed, because the version was compiled into them. Browsers then downloaded the whole UI again on every device. The scripts carried no cache header, so browsers asked the printer about each one on most visits, and a script a build no longer had came back from the site's root as the app's page with 200. A tab left open across an update went blank when it opened a screen it hadn't loaded yet. The first page also carried every English message, Tune's every tab, the add-ons' settings, the tag writer, and the Spoolman card, and a Spanish or Russian page waited for 16 more requests before it drew.

## What Changes

- Valve Oil UI's version is set by its page, not compiled into its scripts. React and lucide's shared code have their own chunks, so a release that doesn't change them keeps their names.
- The nginx site serves Valve Oil UI's and the package Fluidd's `assets/` folders with a one-year immutable cache, and answers a file the build doesn't have with 404.
- A screen that fails to load reloads the tab when a newer build is installed, and otherwise shows that it couldn't be shown, with a Reload button, instead of blanking the page.
- The first page loads only the messages its own modules name. The rest load with the first screen opened later. Another language's first page is one chunk, preloaded by the page with its font.
- Tune's Bed, Probe and Motion tabs and Phase correction, the tag writer, the Spoolman card, the add-ons' settings, and the editor's highlighting of files other than Klipper config and G-code load when first used.
- `locale()` is worked out once per language, clock, and browser language, with cached date, collator and number formats.
- A new browser waits up to a second for the printer's clock before the first draw, so it isn't drawn and then remounted.
- Tailwind scans `src/` only. The page, JSON and public files ship with gzip copies, and the Latin font is preloaded.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: Package-built Valve Oil UI caches content-named files, answers missing ones with 404, and keeps a tab left open across an update working.

## Impact

- `ui/vite.config.ts`, `ui/scripts/messages-plugin.ts`, `ui/src/i18n/`, `ui/src/main.tsx`, `ui/src/lib/load-recovery.tsx`, `ui/src/App.tsx`, `ui/src/styles.css`, `ui/tsconfig.json`, and small code-splitting edits in `ui/src/screens/Tune.tsx`, `ui/src/screens/Home.tsx`, `ui/src/screens/Updates.tsx`, `ui/src/components/` (tune, box, settings, spoolman, editor, updates, history).
- `installer/runtime/remote_screen.py` (the Valve Oil UI nginx block), `installer/tests/host/test_system_optimization_flow.py`.
