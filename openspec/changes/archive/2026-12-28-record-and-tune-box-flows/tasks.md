# Tasks

## 1. Recording in Klipper

- [x] 1.1 Add `installer/klipper/extras/box_flow_record.py` with the `Recorder` and the record's shape (design D1), and install it through `installer/package.yaml`. Verify with unit tests of steps, moves, sensor changes, a retry, a stop, a replaced flow, and a shutdown, and that an error inside the recorder leaves the flow running.
- [x] 1.2 Record from `FlowEngine`, `SlotRail`, the sensor callbacks, the load cell check, and the load recovery. Verify with flow tests of a load, unload, eject, cold unload, failed and retried load, and an external spool load on every printer, and that the G-code and slot moves they already check are unchanged.
- [x] 1.3 Record a print's filament change from `TOOL_CHANGE_START` to `TOOL_CHANGE_END` with its purge, print start's load, a runout reload, the run to the hub after insertion, a spare slot's eject, and the stranded pull-back. Verify with the flow tests of both slicers' packs.
- [x] 1.4 Keep finished records and hand them over on `vo_box_flows/follow` with an answer for each (design D2). Verify with tests of a late connection, a lost one, a repeated record, and more than 50 waiting.
- [x] 1.5 Measure the time to finish a record in the flow tests' host run, and verify it stays under 5 ms.

## 2. Measured lengths

- [x] 2.1 Save the last 10 distances of each kind for each slot in `vo_box_measured` and resolve each length in design D4's order. Verify with unit tests of each step of the order, an unreadable saved value, two Boxes, and a slot with 2 loads.
- [x] 2.2 Use the measured fast push, counting only loads from the hub without recovery. Verify with flow tests on simulated tubes of the default length, 200 mm shorter, and 200 mm longer, over 12 loads each, that the filament never goes past the toolhead sensor further than today and the approach still reaches as far.
- [x] 2.3 Use the measured pull-back limit, with a retry's pull added to the one before it and the 120 mm cap. Verify with flow tests of a late clear, a stopped pull and its retry, and filament that never clears.
- [x] 2.4 Publish the measured lengths in `vo_box_motion`'s status, name them in `VO_BOX_MOTION`'s output, and clear them on `RESET=1`. Verify with the motion settings tests.
- [x] 2.5 Set the profiles' default fast push to 950 mm on the Max 4 and 820 mm on the Plus 5, stop saving release defaults, and have an update unset the value the installer saved. Verify with lifecycle tests of an install, updates with 950, 850, and an operator's value, and an uninstall.

## 3. Cut count

- [x] 3.1 Count each strike in `cold_cut.py`, save and publish the counts, and add `VO_BLADE_REPLACED`. Verify with flow tests of a cut by hand, in a filament change, and one that ends with an error, and that a failed save doesn't fail the cut.
- [x] 3.2 Add the new saved variables to `scripts/check_docs.py`. Verify that the check passes.

## 4. The store

- [x] 4.1 Keep records in `box_flows.db` in `vo-filaments`, with the traces trimmed to the newest 500 and the newest 100 that failed or recovered (design D3). Verify with unit tests of trimming, a repeated ID, a damaged file, and a full disk.
- [x] 4.2 Follow Klipper's socket, answer each stored record, and connect again after a Klipper or service restart. Verify with interface tests on `FakeKlipper`.
- [x] 4.3 Answer the list, one record, and the lengths under `/vo-filaments/api/flows`. Verify with interface tests of the filters, pages, and an unauthorized request.
- [x] 4.4 Add the database to the support bundle. Verify with the bundle's tests.
- [x] 4.5 Build and commit `vo-services`, and measure the service's memory and CPU against `host-optimizations`' limits on the host build. Verify with `scripts/check_vo_services.py`.

## 5. Valve Oil UI

- [x] 5.1 Work out the filament's end, sensors, and step at any time from a record, as a function without drawing. Verify with tests on records the flow tests wrote: a load, a filament change, a failed load, a recovered load, and an external spool load.
- [x] 5.2 Add the replay with its scene, timeline, and controls, usable with a keyboard and with reduced motion. Verify on the fake printer at every breakpoint, in light and dark.
- [x] 5.3 Save a replay to a file and open one, and say why a file can't be played. Verify with tests of a saved file, a newer version, and a file that isn't a replay.
- [x] 5.4 Add History's Box tab with the list, its filters, and each slot's lengths. Verify on the fake printer with no flows, 1,000 flows, Klipper stopped, and the service away.
- [x] 5.5 Show measured lengths in Load/unload motion. Verify with `BoxMotion` tests of a measured, saved, and reset length.
- [x] 5.6 Show the cut count with Blade replaced in the Box's settings. Verify with its test and on the fake printer.

## 6. VO screen

- [x] 6.1 Show the cut count with Blade replaced in Settings → Printer, with Valve Oil UI's wording. Verify with the screen's tests and its memory limit.

## 7. Docs and translations

- [x] 7.1 Translate the new text in both UIs. Verify with their translation checks.
- [x] 7.2 Rewrite "Load and unload speed" and "Choosing values" in `docs/qidi-box.md` for measured lengths, with when to set `FAST_LENGTH` by hand, and add the cut count. Describe the Box tab and the replay in `docs/valve-oil-ui.md`, the cut count in `docs/vo-screen.md`, and sending a replay with a report in `docs/troubleshooting.md`. Verify with `scripts/check_docs.py`.
- [x] 7.3 Add the `CHANGELOG.md` lines, including that the `FAST_LENGTH` the installer saved is removed. Verify with the changelog check.

## 8. Whole change

- [x] 8.1 Merge the latest `origin/dev`, run `python3 scripts/check_changed.py`, and verify it passes.
- [x] 8.2 Sync the specs and archive the change. Verify with `openspec validate --all --strict`.
