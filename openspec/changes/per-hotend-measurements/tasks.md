# Tasks

## 1. The printer

- [x] 1.1 Save and use results by filament and hotend in `vo_pressure_curve`, with results saved before counting as bimetal 0.4 mm. Verify that the existing pressure curve and new filament flow tests pass unchanged.
- [x] 1.2 Add `VO_HOTEND` to choose, add, and remove a hotend, and the hotends to the status. Verify with flow tests of a change during a print, a removal with results, and names that repeat, and add the variables to `scripts/check_docs.py`.
- [x] 1.3 Measure new filaments for the chosen hotend. Verify with a flow test of a print after a change.

## 2. Valve Oil UI

- [x] 2.1 Choose, add, and remove hotends from Tune → Filament, and choose one in Settings → Printer. Verify with unit tests of the status and the commands, and on the fake printer.
- [x] 2.2 Show the chosen hotend's results on filaments, spools, and slots, say when there are others, and edit each hotend's. Verify with unit tests and on the fake printer at phone and desktop widths.
- [x] 2.3 Say in the print dialog when the file is for another nozzle size. Verify on the fake printer.
- [x] 2.4 Translate the new text. Verify with the UI's translation check.

## 3. VO screen

- [x] 3.1 Choose, add, and remove hotends from the Filament page, and choose one in Settings → Printer. Verify with app tests and fixtures on both panel sizes.
- [x] 3.2 Show the chosen hotend's results, name it on the spool's page, and say in the print options when the file is for another nozzle size. Verify with fixtures and tests.
- [x] 3.3 Translate the new text. Verify with fixtures in the longest languages.

## 4. Docs

- [x] 4.1 Describe hotends in `docs/tools.md` and `VO_HOTEND` in `docs/settings.md`. Verify with `scripts/check_docs.py`.
- [x] 4.2 Add the `CHANGELOG.md` line. Verify with the changelog check.

## 5. Whole change

- [ ] 5.1 Run `python3 scripts/check_changed.py` and verify it passes.
