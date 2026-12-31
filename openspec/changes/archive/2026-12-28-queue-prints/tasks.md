# Tasks

## 1. The queue in Klipper

- [x] 1.1 Move filling `.cache`, the 3MF plate, and the start script from `print_schedule.py` to a helper, with `test_print_schedule.py` in both test folders passing unchanged.
- [x] 1.2 Add `vo_print_queue` with its endpoint for adding, editing, moving, and removing entries, its status, and its saved list. Unit tests cover the limits, an unreadable entry, a restart, and a change while the G-code lock is held.
- [x] 1.3 Add the start that names an entry, with its copies, the refusals of `vo_print_guard`, a missing or replaced file, and a second answer. Flow tests on every printer show that no end of a print, restart, or power cut starts one.
- [x] 1.4 Add the filament check and its replacement slot, with flow tests for an empty slot, another filament, a slot another tool uses, a tool without a slot, the external spool, and each row of the design's table. The status names what each entry is missing, and which entry can be skipped to.
- [x] 1.5 Record each print that starts and start it again, with tests for a slicer's print, a slot given during the start, a runout that changed the slots, a cancel, and a restart after the end.
- [x] 1.6 Add starting with several copies, and more of the running print from its record. Tests cover a refused start, a slicer's print, a runout that changed the slots, joining an equal first entry, and the limit of 100.
- [x] 1.7 Prefer slots no queued print uses among equals in `box_runout_continue.py`, with tests for `type`, `type_color`, a saved order, and only the queued slot left.
- [x] 1.8 Hand a schedule over to the queue once another print has started, in place of dropping it. Tests cover its time during a print, after one ended, with the printer off, across a Klipper restart, a used-up spool, a cancelled schedule, and that it never starts by itself after another print.
- [x] 1.9 Add the module to `installer/package.yaml`, its `# vo-actor:` lines, and its start to the ordering events. `scripts/check_actors.py` and the lifecycle tests pass.

## 2. Timelapse

- [x] 2.1 Report the video and the frame zip from `vo_moonraker_fixes.py`, and stop the video on request. Tests run against moonraker-timelapse's component for success, failure, and a stop.
- [x] 2.2 Hold a confirmed start for it, with tests for progress, starting without the video, stopping the wait, 60 seconds without word, and a Klipper restart.

## 3. Valve Oil UI

- [x] 3.1 Offer the queue in the print dialog, beside Now and Later when idle and alone during a print, and open the dialog for a queued print. Files adds several at once. Tests cover each state.
- [x] 3.2 Show this queue in the Queue tab, with its slots and what each entry needs, and remove the use of Moonraker's queue. The fake Moonraker serves the endpoint.
- [x] 3.3 Ask about the plate after a print and from Home, with running the last print again, skipping, the slots, the camera, the video's progress, and the printer's refusal. Tests cover an answer given on the other UI and a lost connection.
- [x] 3.4 Warn about a spool that may be too short when adding, in the queue, and in the question, with tests for the running print's share, prints ahead on the same slot, every copy, the spools that take over, and an unknown weight. The question offers a backup slot and names the one that takes over.
- [x] 3.5 Offer copies in the print dialog and Print more on Home during a print, with a test for each.
- [x] 3.6 Say on Home that a scheduled print will join the queue, in place of the notice that another print started first, with a test.
- [x] 3.7 Translate the new text in every language. The UI's translation check passes.
- [x] 3.8 Add each filament's weight, `filament_weights`, to the file metadata in Valve Oil's patch to QIDI's metadata reader. Tests cover G-code with one and several filaments, a multi-plate 3MF, and a file without weights.

## 4. VO screen

- [x] 4.1 Offer the queue in the print options, during a print too, with the sent change tested.
- [x] 4.2 Rename Files to Prints with the boat icon, make room for the tabs in the longest language, add the Queue tab, and add Home's next print, with fixtures at 800x480 and 480x272.
- [x] 4.3 Ask about the plate after a print and on the first touch of a sleeping screen, with fixtures for ready, running again, a missing filament with and without a print to skip to, a short spool, the video's progress, and a refusal.
- [x] 4.4 Warn about a short spool as Valve Oil UI does, from the same cases, with a page to choose the backup.
- [x] 4.5 The same on the VO screen's Home, with a fixture.
- [x] 4.6 Translate the new text and rebuild `vo-services`. `cargo test -p vo-screen` passes.

## 5. Notifications

- [x] 5.1 Add the event for a spool a queued print needs, on for services that get pauses, and the next print in the message that a print ended. Tests cover one message for each entry, a restart, an eject, and another slot with the same filament.

## 6. Docs and checks

- [x] 6.1 Write "Queue prints" in `docs/print-start.md`, update the Valve Oil UI, VO screen, QIDI Box, and notification pages, and add the changelog lines. `scripts/check_docs.py` passes.
- [x] 6.2 Run `python3 scripts/check_changed.py` with everything passing.
