# Proposal

## Why

Valve Oil measures a filament's pressure advance and max flow at the waste chute and prints with them (#729), but only when the operator opens the page and starts each measurement by hand, with the filament loaded and nothing printing. A filament nobody measured prints with the file's values, and nothing measures it later. The maintainer asked for the printer to do it by itself the first time a print uses such a filament.

## What Changes

- A new setting, `vo_measure_new_filaments`, off by default, measures what is missing of a filament when a print first loads it.
- Print start measures the print's first filament after it loads, before the purge, the nozzle cleaning, and the bed probing.
- Every other filament is measured at the print's first change to it, after the QIDI Box loads it and before the slicer's flush and wipe. The print waits at the chute with the bed and chamber at their temperatures.
- Only the missing measurement runs: pressure advance, max flow, or both. The nozzle temperature is the one the print file has for that filament.
- A measurement never fails a print. When one can't be made, the print goes on with the file's values, and that filament isn't tried again by itself until the operator measures or removes it by hand.
- **Skip** in both UIs, a pause, and a cancel each end the measurement at once.
- Both UIs get the setting, and show the measurement on the running print. The start's stages include it.
- Nothing changes in the slicer G-code. Files already sliced with Valve Oil's start G-code are measured too.

### Left out

- Measuring every filament before the print. It would load and unload each one an extra time. The maintainer chose the first change instead, knowing that a filament first used high up in a part leaves the part waiting there.
- Generic filaments, since one entry stands for spools of many brands, and a slot whose filament isn't in the library.
- The slot a runout moves to, which is the same filament or one the operator allowed for that print. Stopping there would hold up a print nobody is watching.
- Prints with QIDI's start G-code, since new features come with Valve Oil's own.
- Measuring again when a print's temperature differs from the one a filament was measured at. The manual measurements have the same limit.
- A choice for one print in the print dialog. **Skip** covers it.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `tuning`: measuring a new filament during a print, when it isn't measured, and what a measurement leaves behind during a print.
- `print-start`: the start's stages include the measurement.

## Impact

- `installer/klipper/extras/pressure_curve.py` and `box_motion_print.py`, and the print start macros.
- `openspec/contracts/gcode-paths/` for start print.
- `ui/` and `rust/crates/vo-screen/`: the setting, the stage, and the running measurement on the print, with translations.
- `docs/tools.md`, `docs/settings.md`, and `CHANGELOG.md`.
- A print takes about 12 minutes and 4 g of filament longer for each filament it measures.
