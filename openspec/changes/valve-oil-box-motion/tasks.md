# Tasks

Progress and the context to pick this up are in `handoff.md`.

## 1. Rule and hardware fakes

- [x] 1.1 Change `AGENTS.md`'s product rule so a printer differs only where its hardware forces it, not where QIDI's software does, and verify `check_docs` passes
- [x] 1.2 Extend the Box hardware fakes in `installer/tests/gcode_flow/` with slot steppers, the hub, toolhead, inlet, and buffer endstops, `mcb_auto_start`/`mcb_auto_abort`/`set_limit_a`, and the load cell, the same on all five printers, and verify the existing `gcode_flow` tests still pass

## 2. Motion primitives

- [x] 2.1 Add `installer/klipper/extras/box_motion.py` with slot moves on the slot's own trapq, homing moves to the hub, toolhead, and inlet endstops through Klipper's `HomingMove`, gearing to the extruder, and the step-clock reset, and verify unit tests cover a stop on each sensor, a miss, and Klipper's homing code against the Box MCU fake
- [x] 2.2 Add the one motion settings table (D8) with all-slot and per-slot values, bounds, and fallback reasons, `VO_BOX_MOTION`, and the published status, and verify unit tests cover each setting, a slot override, `global`, and an invalid saved value
- [x] 2.3 Move `box_slot_jog`, `box_spare_slots`, and `box_spool_roll` onto the primitives and the one slot-move queue, and verify their existing tests pass unchanged in outcome

## 3. Flow engine and flows

- [x] 3.1 Add the flow engine with QIDI's step names, `vo_box_motion.task`, failed-step pause, `FLOW_RETRY`, and `FLOW_STOP` without holding the G-code lock, and verify tests cover retry, stop while idle, stop during a print, stop with no flow, and a step that raises
- [ ] 3.2 Take over the commands in D1 at `klippy:ready` and cut QIDI's button callbacks, buffer callback, `auto_start`/`auto_abort`, and `slot_sync` (D2), and verify a harness run beside QIDI's real modules on each build shows no QIDI callback moving a slot, saving a variable, or sending G-code during an insert, a runout, or a buffer change
- [x] 3.3 Implement the insert run to the hub and park, and the start-up and slot tag reads, calling `box_rfid` for the tag, and verify `gcode_flow` scenarios for an insert between prints, during a print, with the hub busy, a hub miss, and the start-up read with untagged slots left out
- [x] 3.4 Record QIDI's load recovery (retry positions, shake scripts, how the load-cell check compares readings with `diff_mv`, which way a lower value cuts, and whether anything bounds or raises it) in the `extruder_load_single_func` stand-in in `installer/tests/gcode_flow/qidi.py` for all four builds, and verify a test replays each build's sequence
- [x] 3.5 Add each printer's two retry positions and shake strokes to the printer profiles, and verify a test checks every position and shake stroke against the printer's X and Y travel and stays clear of its cutter guard (`installer/tests/printer_geometry.py`)
- [x] 3.6 Implement the load with the fast push, approach, load recovery, and load-cell check, and verify `gcode_flow` scenarios for a load, a stall cleared at each recovery step, a stall nothing clears, a load cell that responds during the recovery and one that never does, an empty inlet, and another slot at the hub on all five printers
- [x] 3.7 Implement the unload with the stranded, caught-filament, and hub-record rules from `box_flow_recovery`, and the park, and verify `gcode_flow` scenarios for an unload, caught filament, a hub that never clears, stranded filament, the unload log line, and the park length
- [ ] 3.8 Implement eject, the cold unload and eject, `M603`, the bed drop and X/Y-only homing, the chute wipe fan, and the external spool flows, and verify the scenarios the moved requirements name pass against `vo_box_motion`
- [x] 3.9 Implement tool changes, `TOOL_CHANGE_START/END`, `BOX_PRINT_START`, `TRY_RESUME_PRINT`, and the runout reload with the chute purge, with `box_runout_continue` calling the engine, and verify the runout, tangle, backup-order, and tool-change scenarios in `pause-cancel-and-resume` pass
- [ ] 3.10 Keep saved slot state in QIDI's meaning (D9), and verify an uninstall test runs QIDI's stand-ins on the state Valve Oil leaves after a load, an unload, and an eject

## 4. Feed during a print

- [x] 4.1 Implement the feed on the Valve Oil Box firmware with the buffer switch, `set_limit_a`, `mcb_auto_start` at the feed speed and length, stops before any move of the fed slot and on pause, cancel, end, unload, and Klipper start, and arming on load, resume, and print start, and verify `gcode_flow` tests on all five printers
- [x] 4.2 Implement the tangle and tail checks after eight pushes, and verify tests for a tangle with filament at the inlet and a tail with the inlet clear
- [x] 4.3 Remove `BUFFER_MONITORING` and `INIT_SYNC_BUFFER_STATE` handling from Valve Oil's macros and the Q2 profile, and verify the Q2 `gcode_flow` and safety ordering flows pass with the shared feed

## 5. box.cfg and the installer

- [x] 5.1 Write `box.cfg` in one layout on every printer, admitting only the Valve Oil Box firmware and rewriting a Q2's QIDI layout while idle, and verify the Box monitor tests for each printer, an unflashed Box, and a Q2 file in QIDI's layout
- [x] 5.2 Save release defaults and carry the Max 4's `vo_box_load_fast_speed_1`/`_2` and `vo_box_unload_speed_1`/`_2` over to the single settings, per slot included, in `installer/runtime/box_enablement.py`, and verify installer tests for a fresh install, a saved setting, and each Max 4 migration case
- [x] 5.3 Add the new admitted provenance to `installer/supported_upgrade_sources.yaml` where a guarded patch target changes, and verify `check_changed` covers it

## 6. Retire the wrappers

- [ ] 6.1 Remove `box_feed_motion`, `box_eject`, the staged hooks in `box_watch`, the unload patch in `box_loaded_slot`, the `get_max_temp_id` part of `box_filament_guard`, and the load-cell timer cleanup in `klipper_health`, with their tests and stand-ins, and verify `core-tests` pass
- [ ] 6.2 Cut `box_flow_recovery` down to the bed drop, cold context, cancelled parts, power-loss resume, and the stranded and caught-filament rules the engine calls, and verify `core-tests` and the safety checks pass
- [ ] 6.3 Shrink the QIDI stand-ins in `installer/tests/gcode_flow/qidi.py` to the hardware QIDI's modules still provide, and update the G-code path contracts in `openspec/contracts/gcode-paths/` for the flows that changed, and verify the contract checks pass

## 7. Valve Oil UI and the VO screen

- [x] 7.1 Switch Valve Oil UI's Box card from `multi_color_controller.task` to `vo_box_motion.task`, and show the one settings table on the Load/unload motion card on every printer with all locales, and verify the UI vitest suite and `ui/dev/fake-moonraker.mjs` cover the Max 4 and Q2
- [x] 7.2 Switch the VO screen's Box tab and flow progress to `vo_box_motion.task` with the same wording, and verify the `vo-screen` tests pass

## 8. Docs and changelog

- [ ] 8.1 Update `docs/qidi-box.md` with one settings table for every printer, the park length for slots that join before the hub, and the Q2 and Q2C needing the Valve Oil Box firmware, and `docs/firmware.md` and `docs/settings.md` where they name the Q2's buffer or staged settings, and verify `check_docs` passes
- [ ] 8.2 Add `CHANGELOG.md` lines for Valve Oil running every Box flow, the shared settings, the park settings from #856, the Max 4 setting migration, and the Q2 and Q2C feeding from the Box, and verify `check_changed` passes

## 9. Integration

- [ ] 9.1 Merge the latest `origin/dev`, run `python3 scripts/check_changed.py`, and verify every check passes
- [ ] 9.2 Sync this change's specs into `openspec/specs/` and archive the change in this branch, and verify `openspec validate --all` passes
