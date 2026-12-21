## Why

QIDI's compiled Box code moves filament differently on each printer, and Valve Oil can only wrap it. Each fault seen in the field has added a wrapper, so `box_flow_recovery.py` alone is 2,690 lines. The faults it patches include:

- the flow stop that deadlocked Klipper (#174)
- unloads that failed because QIDI re-armed auto-feed mid-feed and left the slot's step clock 22–44 s off
- the Q2 buffer stall and false wrap pauses (#795, #809)
- unknown filament IDs that shut Klipper down
- the runout reload that raises on every build (#722)

Issue #856 is the latest. A slot parks only 260 mm behind the hub, so on a Box whose slots join before the hub it blocks the others, and Valve Oil can change that only through QIDI's lookups. The same Box, on the same Valve Oil Box firmware, behaves differently on the Max 4, Plus 5, Smart 5, Q2, and Q2C only because QIDI's host code differs between them.

## What Changes

- **Valve Oil runs every QIDI Box filament move and flow itself, the same on every printer:**
  - the run to the hub and park when filament is inserted
  - load to the toolhead
  - unload
  - eject
  - the runout reload from another slot
  - tag reads, at start-up and from a slot
  - the Box part of print start and resume
  - feeding during a print

  QIDI's `box_stepper`, `box_extras`, `box_autofeed`, and `multi_color_controller` stay loaded only for what Valve Oil doesn't replace: the Box MCUs, slot steppers, sensors, heaters, and tag readers. None of their flow, callback, or feed logic runs.
- **One feed during printing on every printer.** The Box pushes filament when the buffer switch asks, on the Valve Oil Box firmware, driven by Valve Oil's host code. **BREAKING (Q2, Q2C):**
  - The Q2's slot motor no longer follows the extruder at two rotation distances.
  - `BUFFER_MONITORING` and `INIT_SYNC_BUFFER_STATE` are no longer used.
  - A Box that isn't on the Valve Oil Box firmware is left out until it's flashed, as a Box on unusable firmware is today.
- **One set of motion settings on every printer, each settable for all slots or one slot.** The settings are `HUB_SPEED`, `HUB_ACCEL`, `FAST_LENGTH`, `FAST_SPEED`, `APPROACH_SPEED`, `LOAD_ACCEL`, `UNLOAD_EXTRUDER_LENGTH`, `UNLOAD_SPEED`, `UNLOAD_ACCEL`, `PARK_LENGTH`, `PARK_SPEED`, `PARK_ACCEL`, `FEED_SPEED`, and `FEED_LENGTH`. Printers differ only in measured path lengths. **BREAKING:** the Max 4's `FAST_SPEED_1`/`_2` and `UNLOAD_SPEED_1`/`_2` are gone, and an update carries a saved value over to the single setting.
- **The same commands keep working**, now run by Valve Oil: `LOAD_/UNLOAD_/EJECT_FILAMENT_CONTROL`, `T0`–`T15`, `FLOW_RETRY`, `FLOW_STOP`, `RELOAD_ALL`, `READ_RFID`, `INIT_RFID_READ`, and `M603`. Their errors keep QIDI's `QDE_004_*` codes where one fits. Valve Oil UI and the VO screen read Valve Oil's flow status instead of `multi_color_controller.task`.
- **The park settings from issue #856** (`PARK_LENGTH`, `PARK_ACCEL`, and `PARK_SPEED` for both parks) become part of this set. PR #857 folds into this change.
- **The modules that patch QIDI's flows are retired or cut down to what still applies.** These are `box_feed_motion`, `box_eject`, the flow wrappers in `box_flow_recovery`, the unload patch in `box_loaded_slot`, the staged-move hooks in `box_watch`, and the load-cell timer workaround in `klipper_health`.
- **`AGENTS.md`'s product rule changes.** A printer differs only where its hardware forces it, not where QIDI's software does.

**Left out:**
- RS-485 Boxes, buffers, and racks. None has been seen on a printer, and Valve Oil keeps only watching for them.
- Box drying and heat. `box_heat` already owns them.
- Tag decoding. `box_rfid` already owns it.
- The cutter and nozzle wipe macros. They already run the same way on every printer, and stay as they are.

## Capabilities

### New Capabilities

- `qidi-box-motion`: Valve Oil's own QIDI Box filament motion and flows. It covers the slot moves, insert, load, unload, eject, runout reload, feeding during a print, the motion settings, the flow status, and errors, the same on every printer.

### Modified Capabilities

- `qidi-box-filament`:
  - Removes the requirements that wrap or patch QIDI's flows, moving their outcomes into `qidi-box-motion`, the motion settings and release defaults included.
  - Removes "The Q2's Box feeds what the print takes" and the step-clock and auto-feed arm rules.
  - `box.cfg` gets one layout on every printer and admits only the Valve Oil Box firmware.
  - The cut, lifecycle, and unknown filament ID rules name Valve Oil's flows instead of QIDI's.
- `pause-cancel-and-resume`: the Box runout, tangle, and resume requirements name Valve Oil's feed, reload, and resume instead of QIDI's `AUTO_RELOAD_FUNC`, wrap check, and `TRY_RESUME_PRINT`.
- `qidi-box-heat-and-spools`: the start-up tag read is Valve Oil's, spool turns no longer hand the motor back to QIDI, and the humidity warning names the Box print start and tool change.
- `klipper`: Valve Oil's Box flows leave no timer behind, so nothing unregisters QIDI's load-cell timers.

`board-firmware` already flashes every USB Box, the Q2's and Q2C's included, so it doesn't change.

## Impact

- **Klipper modules:**
  - new `installer/klipper/extras/box_motion.py` and its flow engine
  - `box_flow_recovery`, `box_feed_motion`, `box_eject`, `box_loaded_slot`, `box_spare_slots`, `box_runout_continue`, `box_watch`, `box_filament_guard`, `box_rfid`, `klipper_health`, `macro_status`
  - `installer/klipper/macros/filament.cfg` and the printer profiles
- **Installer:**
  - `box.cfg` writing, so feed setup is the same on every printer
  - saved-variable migration for the Max 4's staged settings
  - `box_enablement.py`
- **Box firmware:** the Q2 and Q2C now need the Valve Oil Box firmware, and the host drives its feed commands.
- **UI and screen:** Valve Oil UI's Box card and motion settings, and the VO screen's Box tab and flow progress.
- **Fluidd:** the fork's Box display reads `multi_color_controller`'s flow state, which no longer changes during a flow. Its Load and Unload still work, since the commands keep their names.
- **Tests:**
  - `installer/tests/gcode_flow/` flows now run Valve Oil's code, and the QIDI stand-ins shrink to the hardware they still provide.
  - The safety ordering flows are updated.
  - The `klipper` unit tests are updated.
- **Docs and specs:** `docs/qidi-box.md`, `docs/settings.md`, `docs/firmware.md`, `CHANGELOG.md`, `AGENTS.md`, and the specs above.
- **Risk:** every Box tool change in a print runs new code. Before release, the maintainer checks loads, unloads, tool changes, runouts, and feeding on printers with Boxes.
