# Tasks

## 1. The correction

- [x] 1.1 Make Valve Oil's `skew_correction.py` join the move transforms only while a factor is nonzero, and stop a corrected move at the X and Y travel's end. Verify with unit tests of the transform chain with a cancelled part, the bed mesh and quiet hours, and of moves at each printer's limits.
- [x] 1.2 Add `vo_skew` with `VO_SKEW_PROFILE` to save, remove, and choose profiles, refusing a malformed line, impossible lengths, and more than 1°. Verify with unit tests that include issue #936's line and an operator's own `[skew_correction]` profiles.
- [x] 1.3 Load both on every printer from `installer/klipper/macros/`, and keep the saved variables through an update and a QIDI firmware update. Verify with the lifecycle tests, and with an uninstall after which QIDI's config has no skew section.

## 2. Prints

- [x] 2.1 Set the chosen profile at the prime line's end and clear it at the print's end, before parking. Verify with flow tests on every printer and both slicers for a finished, cancelled, and failed print, Off, a choice changed partway, and a `SKEW_PROFILE LOAD` in the start G-code.
- [x] 2.2 Hold the correction through filament changes, tool changes, pauses, and timelapse parking. Verify with flow tests at 1° on every printer that the cutter, chute, and park positions match an uncorrected print's, and that the next part line is corrected.
- [x] 2.3 Record the print's factors with the power-loss state and set them after the resume's restore. Verify with the recorder's tests and flow tests for a corrected and an uncorrected print, a removed profile, and a record from before the prime line's end.
- [x] 2.4 Update the start, end, and filament change contracts where they cover this. Verify with `scripts/check_gcode_paths.py`.

## 3. Valve Oil UI and the VO screen

- [x] 3.1 Add the Skew tab with the add dialog, its preview and errors, the help, and translations, teach the fake Moonraker `VO_SKEW_PROFILE`, and scroll Tune's tab row to the open tab on a phone, where five tabs don't fit. Verify with tests of the line's parser against the printer's results, the tabs, and the list during a print.
- [x] 3.2 Add the choice to the VO screen's Settings → Printer from `ui/dev/vo-screen/skew.tsx`, with translations. Verify with fixtures for the row, the list, and no profiles.
- [x] 3.3 Describe it in `docs/tools.md`, with taking hand-made skew lines out of the start G-code, add the command and setting to `docs/settings.md`, and add the `CHANGELOG.md` line, linking issue #936. Verify with the docs and changelog checks.

## 4. Whole change

- [x] 4.1 Run `python3 scripts/check_changed.py` and verify it passes.
