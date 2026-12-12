## 1. Slicer packs

- [x] 1.1 Make every printer's `change_filament.gcode`, in both packs, identical from the Z lift through `T[next_extruder]` and the fan off after it: the Max 4's lift capped at `max_print_height`, the 2 mm fallback retract on the Plus 5 and Q2, and the Smart 5's `M106 S0` after `T[next_extruder]`.

## 2. One cut and one move to the chute

- [x] 2.1 Move `CUT_FILAMENT_1`, `_VO_CUT_FILAMENT_MOTION`, and `_VO_CUTTER_STRIKE_MOTION` from each printer's `nozzle_motion.cfg` into `macros/cold_cut.cfg`, with the guard moves in `_VO_CUTTER_CUT`, rendered after the home, the diagonal approach at the printer's top speed, one press at F5000, the 4 mm pull-back at F1800, and the exit at F5000, and remove each printer's `_VO_CUTTER_PRESS`.
- [x] 2.2 Move `MOVE_TO_TRASH` and `_VO_CHUTE_APPROACH` from each printer's `nozzle_motion.cfg` into `macros/motion.cfg`, sharing `_VO_CHUTE_MOVES`, with the diagonal to the chute entrance at the printer's top speed and the push and slide at `trash_final_approach_speed_xy`.
- [x] 2.3 Put each printer's cutter and chute positions in its `_vo_printer` (`cutter_side`, `cutter_guard_x`, `cutter_clear_x`, `cutter_approach_x`, `cutter_approach_y`, `cutter_press_x`, `cutter_exit_x`, `chute_window_min_x`, `chute_window_max_x`, `chute_leave_y`, `chute_entrance_x`, `chute_entrance_y`), and drop the unused `trash_travel_speed_xy`.
- [x] 2.4 Update `vo_cold_cut`'s description of the strike, keeping its begin and end events around every strike.
- [x] 2.5 Skip the heat step's `MOVE_TO_TRASH` in a cold Box or external-spool flow whose cut follows the heat step, in `vo_box_flow_recovery`, and check with QIDI's real `multi_color_controller` on each printer's firmware that its heat steps send `MOVE_TO_TRASH` through the G-code dispatcher.

## 3. Top speeds

- [x] 3.1 Set the guarded `printer_max_velocity` patch to 450 on the Plus 5 and add the Smart 5 (350) and Q2 (500) variants, with each variant's maximum, and move the Plus 5's `z_tilt_speed` and `bed_mesh_speed` to 450.
- [x] 3.2 Add the Smart 5's `bed_mesh_speed` variant at 350.
- [x] 3.3 Update `docs/fixes.md` for the new top speeds.
- [x] 3.4 Make the firmware update's config carry count only the updated printer's patch values as Valve Oil's, matched by its firmware keys, with tests for a Max 4 at the Q2's top speed, a Plus 5 at the Max 4's, and the Plus 5's own value, and update the `qidi-firmware-updates` spec.

## 4. Contracts, specs, and tests

- [x] 4.1 Update `filament-change.path.json` and `end-print.path.json` for the shared cut and chute macros, and regenerate their views.
- [x] 4.2 Macro contract tests: each printer's cutter and chute positions are QIDI's, every cut presses once at F5000 with no hold, no printer has its own press or chute macro, and the cut and chute stay inside each printer's travel and rear limits.
- [x] 4.3 G-code flow tests: on every printer and from both packs, a slicer filament change goes diagonally to the cutter at the printer's top speed with no extruder release and no dwell before the press, presses once and backs out at 83 mm/s, then goes diagonally to the chute entrance at the top speed and pushes in at 58 mm/s; `MOVE_TO_TRASH` and `_VO_CHUTE_APPROACH` do the same from the bed; the Q2's cancel and pause enter the chute pocket straight along Y; a cold unload or eject, by `M603` or the Box commands, from X and Y homed or not, goes from the bed drop and any home straight to the cutter and ends at the chute, while a heated one goes to the chute first.
- [x] 4.4 Lifecycle tests for the new top speeds.
- [x] 4.5 Sync the delta specs into `openspec/specs/printer-behavior/spec.md`.

## 5. Release

- [x] 5.1 Add the operator changes to `CHANGELOG.md`'s unreleased 26.12.06.1 section, telling operators to re-export the slicer packs.
- [x] 5.2 Run `scripts/check_changed.py`.
