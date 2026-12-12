## 1. VO screen

- [x] 1.1 `box_model.rs`: the nozzle's reading while a running step heats the nozzle, and the step's text without the target while the reading shows it, with unit tests.
- [x] 1.2 `qbox/slots.rs`: draw the reading at the right of the step's line on the Box tab and the External spool card, and fit the step's text in what's left.
- [x] 1.3 Fixtures for a load heating with a Box, the same in Russian, and the external spool heating without a Box, checked at 800×480 and 480×272.
- [x] 1.4 Rebuild and commit `installer/system/vo_services/vo-services`.

## 2. Valve Oil UI

- [x] 2.1 `box-model.ts`: `heatingNozzle`, and the step's text without the target while it's set, with tests.
- [x] 2.2 `Operation.tsx`: the nozzle's reading beside a running heat step, with its messages in English, Spanish, and Russian.

## 3. Release

- [x] 3.1 `CHANGELOG.md` line under the unreleased package version.
- [x] 3.2 Leave `docs/` unchanged, since the reading is on the screen beside the step it belongs to (`DEVELOPMENT.md`, Writing docs).
- [x] 3.3 Run `scripts/check_changed.py`.
