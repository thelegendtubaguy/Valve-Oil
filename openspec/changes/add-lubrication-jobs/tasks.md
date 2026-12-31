# Tasks

## 1. Klipper

- [x] 1.1 Add `installer/klipper/extras/lubricate.py` (`vo_lubricate`) with the dates, skip, undo, days, and due rule from the design, saved in `vo_lubrication`, and `VO_LUBRICATE_RECORD`. Verify with unit tests in `installer/tests/klipper/` for a first start, due after its days, not due without a print, skip, undo, never, a clock set back, unreadable saved values, and a restart.
- [x] 1.2 Add `VO_LUBRICATE JOB=<job>`, which gets the printer ready, and keep `vo_motors_off` waiting while it is. Verify with flow tests in `installer/tests/gcode_flow/` on every printer from homed, unhomed, and inside the chute that the toolhead is at the chute before the bed moves, that the motors stay on for 30 minutes and no longer, and that a print start ends it.
- [x] 1.3 Add `MOVE=spread`. Verify with flow tests on every printer, checking every move against `REAR_LIMITS`, `TRAVEL`, and the cutter's side, and that the toolhead ends at the chute.
- [x] 1.4 Add `MOVE=down` and `MOVE=up`, and record the screws after both. Verify with flow tests on every printer for both moves, for one only, and for a print between the two.
- [x] 1.5 Add the `vo_lubricate/stop` endpoint and queue moves in short pieces. Verify with flow tests that a stop in a home, a sweep, and a bed move ends it as the spec says and records nothing.
- [x] 1.6 Refuse moves while a print prints or is paused, a dry or a Box flow runs, or the installer holds its lock, and hold a print start until a move ends. Verify each refusal's message, that nothing moved, and that a paused print still resumes.
- [x] 1.7 Register the module in `installer/package.yaml` and its include, and describe the saved variable in `scripts/check_docs.py` and the commands in `docs/tools.md`. Verify with `python3 scripts/check_docs.py` and `python3 scripts/check_gcode_paths.py`.

## 2. Valve Oil UI

- [x] 2.1 Add `vo_lubricate` to the fake Moonraker, with states for nothing due, rods due, both due, no date, ready, and moving, and list them in `ui/README.md`. Verify by starting each state.
- [x] 2.2 Add Control → Lubricate and the two jobs, with the picture following the printer, Get ready with the plate question, Stop, recording by hand, Undo, the reminder choice, and the hot nozzle and bed text. Verify with tests for each scenario in the spec, a dropped connection, and a print that starts while a job is open.
- [x] 2.3 Add the line to Home's print card, between prints and with a finished print, and both jobs to the top of the Toolhead card's menu. Verify with tests for due, skipped, both due, and each question the line gives way to.
- [x] 2.4 Translate the text into every language, following `ui/src/i18n/GLOSSARY.md`, and describe the jobs in `docs/valve-oil-ui.md`. Verify with the UI's lint, tests, and build, and no overflow at 320 to 2560 px in English, Russian, and Hungarian.

## 3. VO screen

- [x] 3.1 Add Control → Lubricate and the two jobs with the same text, choices, and states as Valve Oil UI. Verify with fixtures for the tab, each job, the plate question, ready, a move, and a recorded job in English, Russian, and Hungarian, and the crate's tests.
- [x] 3.2 Add the line to Home in the Fans strip's place, and to a finished print. Verify with fixtures that show the last print's name and actions complete in English, Russian, and Hungarian.
- [x] 3.3 Describe the jobs in `docs/vo-screen.md`. Verify with `python3 scripts/check_docs.py`.

## 4. Delivery

- [x] 4.1 Add a CHANGELOG.md line for the two jobs and the reminder. Verify with `python3 scripts/check_docs.py`.
- [ ] 4.2 Run `python3 scripts/check_changed.py` and fix what it finds. Verify that it passes.

## Workflow follow-up

- Sync the change's specs and archive it in the same branch before the PR.
