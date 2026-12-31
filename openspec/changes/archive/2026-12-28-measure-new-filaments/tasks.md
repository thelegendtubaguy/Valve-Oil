# Tasks

## 1. The measurement during a print

- [x] 1.1 Split `vo_pressure_curve`'s calibration from the operator's commands, so a print can run it without the print refusal and without an error. Verify that the existing pressure curve tests pass unchanged.
- [x] 1.2 Add what a print measures of the loaded filament: the setting, the missing kinds, and the filaments left out. Verify with flow tests for a Generic filament, one not in the library, a slicer's test, and one kind missing.
- [x] 1.3 Take the nozzle temperatures from the print file, and purge at the hottest one before measuring. Verify with flow tests of the temperatures reached.
- [x] 1.4 End a print's measurement on a skip, a pause, a cancel, and an empty toolhead, and put back the nozzle target, part fan, speed limits, and G-code state with the toolhead at the chute. Verify with flow tests on every printer.
- [x] 1.5 Save a failed measurement and don't try it again, and clear it on a measurement by hand or Remove. Verify with a flow test of two prints, and add the variable to `scripts/check_docs.py`.

## 2. Print start and filament changes

- [x] 2.1 Measure after print start's Box load, and on the external spool before the nozzle is cleaned, and don't reuse a kept filament that is still to be measured. Update the start print contracts and views. Verify with `scripts/check_gcode_paths.py` and flow tests of each branch with both slicers' packs.
- [x] 2.2 Measure at the print's first change to a filament, in `T_MANAGER`, only in a print that ran Valve Oil's print start. Verify with flow tests of both slicers' packs on every printer, and that later changes and a print without the start measure nothing.
- [x] 2.3 Report the start stage. Verify with the start stage flow tests.

## 3. Both UIs

- [x] 3.1 Add the setting to Settings → Printer in Valve Oil UI and on the VO screen, with translations. Verify with both UIs' settings tests.
- [x] 3.2 Show the running measurement with **Skip** on the running print in both UIs, and name the stage. Verify in Valve Oil UI on the fake printer, with a VO screen test, and with fixtures.

## 4. Docs

- [x] 4.1 Describe the setting in `docs/tools.md`, including the wait, the part it can leave a line on, and what isn't measured, and add it to `docs/settings.md`. Verify with `scripts/check_docs.py`.
- [x] 4.2 Add the `CHANGELOG.md` line. Verify with the changelog check.

## 5. Whole change

- [x] 5.1 Run `python3 scripts/check_changed.py` and verify it passes.
