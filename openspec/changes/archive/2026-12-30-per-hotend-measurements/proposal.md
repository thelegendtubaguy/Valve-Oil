# Proposal

## Why

The printer keeps one measured pressure advance and one max flow for each filament. Operators swap between nozzle sizes and between bimetal, tungsten carbide, and third-party hotends, and each of them melts and holds back filament differently, so one result per filament is wrong for every hotend but the one it was measured with. The maintainer asked for values per hotend and nozzle size, with options to start from and a way to add others. The only remedy now is to measure every filament again after each swap.

## What Changes

- The printer has one chosen hotend, a type and a nozzle size. The choices are the ones QIDI sells, bimetal in 0.2, 0.4, 0.6, and 0.8 mm and tungsten carbide in 0.4, 0.6, and 0.8 mm. Bimetal 0.4 mm is chosen until the operator chooses another.
- The operator can add a hotend with a name and a nozzle size, and remove it again with what was measured with it.
- What is measured of a filament is saved for the chosen hotend and used only while that hotend is chosen. Results saved before this change count as bimetal 0.4 mm.
- Prints that measure new filaments measure what is missing for the chosen hotend.
- Both UIs choose, add, and remove hotends from the page that measures filaments, and choose one from the printer's settings.
- The print options in both UIs say when a file was sliced for another nozzle size than the chosen hotend's, and offer to change it.
- Valve Oil UI shows and edits a filament's results for every hotend it was measured with.

### Left out

- Temperatures. The maintainer wants them left as they are.
- Finding out which hotend is fitted. No printer can tell.
- Doing anything about a print started on a file for another nozzle size. The operator was told, and the print goes on with the chosen hotend's values.
- Sharing hotends or results between paired printers. A result belongs to the printer that measured it.
- Editing on the VO screen, which has no editor for measured values.
- The nozzle heater's calibration and the Z offset, which a swap can change too.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `tuning`: what was measured belongs to a filament, a hotend, and a printer, choosing and adding hotends, and the notice about a file's nozzle size.

## Impact

- `installer/klipper/extras/pressure_curve.py`, with a new command `VO_HOTEND` and saved variables `vo_hotend` and `vo_hotends`.
- Valve Oil UI's Tune, Library, Settings, Box card, and print dialog, and the VO screen's Filament, Settings, spool, and print options pages.
- `docs/tools.md`, `docs/settings.md`, and `CHANGELOG.md`.
