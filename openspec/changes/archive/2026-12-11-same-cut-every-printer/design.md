## Context

Each printer folder (`installer/klipper/printers/<printer>/nozzle_motion.cfg`) had its own `CUT_FILAMENT_1`, `_VO_CUT_FILAMENT_MOTION`, `_VO_CUTTER_STRIKE_MOTION`, `MOVE_TO_TRASH`, and `_VO_CHUTE_APPROACH`, copied from that printer's QIDI macros. They differed in more than positions.

| | Max 4 | Plus 5 | Smart 5 | Q2 |
| --- | --- | --- | --- | --- |
| Extruder release and 400 ms settle | before the first move, over the print | before the first move, over the print | none | none |
| Approach | `Y0`, then `X30` | diagonal to `X15 Y-2` | `Y1`, then `X175`, at F5000 | `Y0.5`, then `X15` |
| Press | `X3` F20000, `X4` F1000, `X3` F8000 | `X-2` F5000 | `X178`, `X180` at F60 | two presses to `X-0.5` with 1 s holds |
| Pull-back | 4 mm at F1800 | 4 mm at F1800 | 4 mm at F1000, then `G4 P2000` while pressed | none |
| Exit, Valve Oil's cut | F8000 | F8000 | F3000 | F3000 |
| Chute from the bed | diagonal to `X116 Y383`, push F2000 or F3500, slide to `X135` | diagonal to `X77 Y320`, push F3500 | diagonal to `X100 Y179`, push F3500 | `X85`, then `Y260`, push F1500, at M204 S5000 |

The slicer packs differed too. The Max 4 lifted Z without the `max_print_height` cap, the Plus 5 and Q2 retracted 5 mm before the cut with long retractions off where the others retracted 2 mm, and the Smart 5 turned the part fan off before `UNLOAD_T`/`T` where the others did it after `T`.

## Goals / Non-Goals

**Goals:**
- One filament-change sequence on every printer from the Z lift through the cutter strike and on to the chute, with per-printer data only for positions.
- Travel to the cutter and the chute at the printer's top speed, with no extruder release and no wait before the press.

**Non-Goals:**
- The flush, wipe, and chute drop sequences after the cut, which still differ by printer.
- QIDI's compiled Box flows, which run `CUT_FILAMENT_1` and `MOVE_TO_TRASH` and then their own unload.

## Decisions

**One cut in `macros/cold_cut.cfg`.** `CUT_FILAMENT_1` homes X and Y lazily, sets absolute positioning, raises acceleration, and runs `_VO_CUTTER_CUT`, which Klipper renders only after the home, so its checks of where the toolhead is read the homed position. `_VO_CUTTER_CUT` leaves straight forward to the bed's rear edge from behind it and along X to `cutter_clear_x` from the cutter's side, both at the printer's top speed, then calls `_VO_CUTTER_STRIKE`. `_VO_CUT_FILAMENT_MOTION` saves the G-code state, runs `CUT_FILAMENT_1`, and restores acceleration and state. `_VO_CUTTER_STRIKE_MOTION` moves diagonally to the approach point at `printer.toolhead.max_velocity * 60`, presses once with `G1 X{cutter_press_x} F5000`, and pulls back 4 mm at F1800. `vo_cold_cut`'s `_VO_CUTTER_STRIKE` is unchanged. It sends the strike's begin event, runs the strike macro with cold retracts allowed, backs out to `EXIT_X` at `EXIT_F` (F5000), also after an error, and sends the end event with the strike's last move time.

**One move to the chute in `macros/motion.cfg`.** `MOVE_TO_TRASH` homes X and Y lazily, sets absolute positioning, and runs `_VO_CHUTE_MOVES`. `_VO_CHUTE_APPROACH` saves the G-code state, sets absolute positioning, runs `_VO_CHUTE_MOVES`, and restores acceleration and state. `_VO_CHUTE_MOVES` runs at M204 S10000. Behind the bed inside the chute's window it moves straight to the chute position at `trash_final_approach_speed_xy` (58 mm/s). Otherwise it leaves straight forward to `chute_leave_y` from behind the bed, then moves diagonally to the chute entrance at the printer's top speed and `trash_travel_accel`, pushes along Y to `park_y` at 58 mm/s, and slides along X to `park_x` at 58 mm/s where the entrance's X differs, as on the Max 4.

**A cold unload goes straight to the cutter.** QIDI's `BOX_HEAT` and `EXT_HEAT` steps send `MOVE_TO_TRASH` before their `M109`, read from the real `multi_color_controller` on the Max 4 01.01.07.02, Plus 5 01.01.02.02, Smart 5 01.01.02.01, and Q2 01.01.03.04. A cold flow skips the `M109`, so that move only sent the toolhead to the chute and back out to the cutter. `vo_box_flow_recovery` already runs cold flows inside its own context, so for a cold `start_flow` whose first step is a heat step and whose second is a cut (flows 3, 5, and 7), it runs the heat step with `MOVE_TO_TRASH` answered by a no-op and puts the macro back after the step. `CUT_FILAMENT_1` homes X and Y when needed. `MOVE_TO_TRASH` itself is unchanged for every other caller, and heated flows, retries, and flows without a cut after the heat step keep QIDI's move to the chute. The bed drop before the flow's steps is unchanged.

**Per-printer data in `_vo_printer`.** `cutter_side` (1 with the cutter at the left, -1 at the right), `cutter_guard_x`, `cutter_clear_x`, `cutter_approach_x`, `cutter_approach_y`, `cutter_press_x`, and `cutter_exit_x` are QIDI's numbers for that printer, with `cutter_press_x` the deepest X of QIDI's press. `chute_window_min_x`, `chute_window_max_x`, `chute_leave_y`, `chute_entrance_x`, and `chute_entrance_y` are QIDI's chute window, its step forward out of the chute, and where its move from the bed reaches before the push. The Plus 5's entrance stays Valve Oil's Y320, the bed's rear edge, nearer the chute than QIDI's Y308. The park position stays `_km_globals`'.

**Top speed from the toolhead.** The diagonals and the guard moves read `printer.toolhead.max_velocity` when they run, so they follow the guarded `printer_max_velocity` patch, an operator's lower value, and `SET_VELOCITY_LIMIT`. The patch sets 565 mm/s on the Max 4, 450 on the Plus 5, 350 on the Smart 5, and 500 on the Q2, QIDI's fastest Q2 travel, which keeps every Q2 move within the Q2's existing speed rule. Probing travel follows each printer's top speed, to 450 on the Plus 5 and, for its bed mesh, to 350 on the Smart 5, which has no Z tilt.

**Config carry by printer.** `config_carry.valve_oil_edits` took every printer's patch values as Valve Oil's, so with the Q2 at 500 a Max 4 owner's hand-set 500 would be dropped at a QIDI firmware update and the install would set 565. It now takes only the variants naming one of the updated printer's firmware keys. Keys, not QIDI versions, because the Plus 5's `01.01.02.01` and the Smart 5's `smart5-01.01.02.01` are the same QIDI version. The replaced install's ledger still counts as Valve Oil's.

**No release and no wait.** Only QIDI's Max 4 01.01.07.01 cut released the extruder, and the release moved the wait over the print on the Max 4 and Plus 5. The shared cut has no `SET_STEPPER_ENABLE`, `M400`, or `G4` between its start and the press.

**The Q2's pull-back.** QIDI's Q2 cut moves no filament. The Q2's Box and external-spool unloads pull the filament back themselves after the cut, as every printer's do, so nothing Valve Oil owns pulls back a second time after the strike on the Q2. The Q2 now pulls back 4 mm in the strike like the others.

**Slicer packs.** The Max 4 takes the others' capped lift, every printer retracts 2 mm with long retractions off, and the Smart 5 turns the part fan off after `T[next_extruder]`. Both packs stay identical per printer.

## Risks / Trade-offs

- [One press at 83 mm/s replaces the Smart 5's slow crawl, the Q2's double press with holds, and the Max 4's re-press] → the Plus 5 already cut with exactly this press. A cold walk and cut checks on each printer before release would show a problem.
- [The diagonals run at the printer's top speed] → every printer's top speed is one its motors run without skipping, and the guard moves keep the diagonals out of the chute's surround and off the cutter's lever (macro contract and flow tests walk each printer's rear limits).
- [The Q2's chute move is now diagonal at the other printers' accelerations] → it ends in front of the bed's rear edge at Y260 and enters the pocket straight along Y, as QIDI's does.
- [The Q2's 4 mm pull-back is new on that printer] → the Q2's extruder is above its cutter as on the others, and the cold cut lets the pull-back through with the nozzle cold.

## Migration Plan

The installer replaces the macros and applies the top speed patches on update. Prints sliced with older packs keep their old lift, retract, and fan order until the operator re-exports the slicer packs. The cut and the move to the chute change for every print once installed.

## Open Questions

None.
