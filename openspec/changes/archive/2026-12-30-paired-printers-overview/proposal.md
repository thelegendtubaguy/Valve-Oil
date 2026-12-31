# Proposal

## Why

An operator with several paired printers has to open them one after another to see their cameras, time left, and temperatures. The printer menu shows only a state and a percentage. Nothing says how much the printers printed lately either. History has one printer's totals since they were last reset, and none for a week or a month, although Moonraker keeps every job with its date. On the maintainer's three printers those jobs go back 43 to 113 days.

LayerDeck and 3D-PrintDash show such a page, but both need a computer or a server that is always on. Paired printers already reach each other from one address.

## What Changes

- **A Printers page in Valve Oil UI,** there only while printers are paired. Each printer has a card with its live camera, state, file, progress, time left, and temperatures, the print start's stage while one runs, and the last print between prints. Pressing a card opens that printer.
- **Print statistics below the cards** for the last 7, 30, 60, 90, 180, or 365 days, with the hours printed, the filament used, and how many prints finished. They are given for each printer and for all together, with a chart over the period.
- **A few totals for fun,** which are the longest print, the busiest printer, and how far the filament would reach.
- **A warning during a print that its spool may not last,** on Home in Valve Oil UI and on the VO screen. The printer already works this out for the prints in the queue.
- **Printers that are off still count.** Each printer gives the others its totals by day after a print ends, so the page asks no printer for them.

Left out:

- **Controls on the cards.** It is easy to stop the wrong printer from a grid. Every control is one press away, on the printer's own page.
- **The VO screen.** The touchscreen is for the printer it is on, as with alerts.
- **A switch for the statistics.** Whoever can open one paired printer can already read the history of the others.
- **Filament by material, color, or spool, and what it cost.** Older jobs don't name their filament, and the spool library keeps no dates.
- **The same statistics for a printer that isn't paired.** History is the place for that, as a change of its own.
- **Live cameras through the printer in between.** The browser gets each camera from its own printer. Where it can only reach the first one, such as over Tailscale on one printer or an HTTPS proxy, the others show stills, as their own pages do there.
- **Layouts to choose from.** The cards fit the window by themselves.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `paired-printers`: new requirements for the Printers page, what it asks of the printers, and the shared print statistics.
- `print-start`: a new requirement for the warning about the running print's spool.

## Impact

- `vo-services peers`: a printer's daily totals, made from Moonraker's history, carried between printers, and given to the page.
- Valve Oil UI: the page, its place in the navigation, its text in every language, and the fake Moonraker.
- `docs/paired-printers.md` and `CHANGELOG.md`.
- It builds on `spools-in-other-printers` (#1014), which adds shared kinds without a switch, and on the `multiplate` branch, which gives each plate its own time, filament, and picture. Work starts once both are in `dev`.
