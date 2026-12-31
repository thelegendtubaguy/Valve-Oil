# Tasks

## 1. The library service

- [x] 1.1 Add the spool database to `rust/vo-services/src/filaments/`, created when missing and never replaced when damaged. Verify with unit tests for both, for numbers that aren't reused, for a deleted spool's tag, for a deleted filament whose ID a new one takes, with and without a power cut in between, and for `loose` holding at most one spool a slot.
- [x] 1.2 Add the density table and the length to grams conversion. Verify with a test that every type in `installer/filaments/library.json` resolves by its own entry or its base type.
- [x] 1.3 Answer the calls in design.md under `/spools/api/v1/`, refusing a `Host` that isn't the loopback address. Verify with unit tests for each call, an unknown spool, use past the starting weight, setting only what's left, and a page limit above 200.
- [x] 1.4 Verify with a generated library that a spool averages at most 100 bytes, and that the plans of the tag, charge, page, and search queries scan neither `spool` nor `tag`.
- [x] 1.5 Serve the `spool` WebSocket with change events, answering pings and dropping a client that stops reading. Verify with unit tests.
- [x] 1.6 Update `rust/README.md` and rebuild `vo-services`. Verify that the Rust checks pass.

## 2. Klipper

- [x] 2.1 Rename the module, status object, and command to `vo_spool_library` and `VO_SPOOL_LIBRARY`, with the old commands in `renamed_commands.py` and the saved variables kept. Verify in `installer/tests/klipper/` that an earlier release's saved slots and tags carry over and that both old commands work.
- [x] 2.2 Follow the place that's connected, with separate slots for each. Verify with tests for changing from one to the other and back, a slot that empties in between, and Moonraker disconnecting during a print and a pause.
- [x] 2.3 Start and find the library's spools through `vo_spool_library_slot`, and add `NEW=1` and `FORGET=`. Verify with tests for a first load, a tag read before and after loading, a runout while loaded, no Box, a changed filament, no answer and a late answer, and that nothing is written to the console.

## 3. Moonraker

- [x] 3.1 Update the Spoolman patch for the new names and for deletions, upgrading files that hold an earlier patch. Verify in `installer/tests/host/test_moonraker_spoolman.py` with a fixture of the current patch.
- [x] 3.2 Add the `vo_spool_library` component and load it from `vo_moonraker_fixes`. Verify in the host tests that it loads with no choice saved, not with `[spoolman]` or Off, that `spoolman` isn't among the components, and that a failure leaves Moonraker starting.
- [x] 3.3 Add an interface test that runs the component against the built service. Verify counting across a tool change, the service restarting mid-print, a tagged spool returning in another slot, an untagged one taken out with and without a weight, and a deletion.

## 4. Choosing where spools are kept

- [x] 4.1 Accept `printer` and `null` in the add-ons service and report `keeps`. Verify in `installer/tests/interface/test_addons_spoolman.py` for each choice, a busy printer, a refused restart that puts everything back, and a section with other options and comments.
- [x] 4.2 Give the card in Settings → Add-ons the three choices, with the address only for a server. Verify with UI tests and the fake printer in `ui/dev/fake/`.

## 5. Both UIs

- [x] 5.1 Show the count on Valve Oil UI's slot tiles, slot details, and External spool card. Verify with UI tests for used, left, nothing counted, and a stopped library, and that only the slots' spools are read.
- [x] 5.2 Add Valve Oil UI's spool page with weights, **New spool**, **Earlier spools**, and **Delete**, reading earlier spools a page at a time. Verify with UI tests for a spool whose filament was renamed or deleted since, scrolling, searching, a refused save that keeps the entry, and a page that never asks for more than its limit.
- [x] 5.3 Do the same on the VO screen, dropping pages that have scrolled away. Verify with `vo-screen` tests for the same cases and its rendered pages.
- [x] 5.4 Add the new text in every language. Verify that the translation checks pass.

## 6. Install and support bundle

- [x] 6.1 Install and remove the component with Valve Oil's other Moonraker files. Verify with installer tests for an update with and without `[spoolman]`, a rolled back install, and an uninstall, each leaving `spools.db` untouched.
- [x] 6.2 Verify with a support bundle test that a bundle holds neither `spools.db` nor a tag's UID.

## 7. Docs

- [x] 7.1 Add the spool library to `docs/qidi-box.md` and the settings docs, and the choice and new command name to `docs/spoolman.md`, saying that grams are an estimate and that the external spool needs **New spool**. Verify with the docs checks.
- [x] 7.2 Add the `CHANGELOG.md` lines, linking issue #859. Verify with the changelog check.

## 8. Integration

- [x] 8.1 Merge the latest `origin/dev` and run `python3 scripts/check_changed.py`. Verify that every check passes.

## Workflow follow-up

- Sync the spec delta and archive the change in the same branch before opening the PR.
