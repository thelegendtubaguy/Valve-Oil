## Context

Each printer's `homing_override` (`installer/klipper/printers/<printer>/homing.cfg`) runs its X and Y touches through `_VO_HOME_Y_AND_BACKOFF` and `_VO_HOME_X_AND_BACKOFF`, which keep the printer's currents, back-offs, and homing modes. The orders differed.

| | Max 4 | Plus 5 | Smart 5 | Q2 |
| --- | --- | --- | --- | --- |
| Full or X/Y home before | Y, X | Y, X | X, X checked, Y, Y checked | Y, X, Y |
| QIDI's stock order | Y, X, Y, X | Y, X, Y | X, Y, X checked, Y checked | Y, X, Y |
| X alone before | X only | X only | X, X checked | leaves the chute, then X |

Y homes toward the front on every printer (Max 4 endstop at Y −1, Plus 5 −3, Smart 5 −4, Q2 −1), so a Y touch from the chute is a straight move forward along Y. An X touch from the chute moves along the rear of the frame, where only the chute window fits (`installer/tests/printer_geometry.py`).

## Goals / Non-Goals

**Goals:**
- One X/Y home order on every printer, Y first.
- No X move behind the bed during any home.
- On the Smart 5, the toolhead ends clear of the rear window after anything that finishes at the chute.

**Non-Goals:**
- Homing speeds, currents, back-offs, and the Max 4's closed-loop touch and guard, which stay as they are for each touch.
- The Max 4 guard's X home before a third Y touch. It runs after Y has already touched.

## Decisions

**Y, X, Y, X on every printer.** QIDI's Max 4 homes Y, X, Y, X, and QIDI's Plus 5 and Q2 Y, X, Y. Every printer now runs the Max 4's four touches, so each axis is found twice, the second time with the other axis at its homed position. The Smart 5 keeps QIDI's single touch for each axis's first touch and its checked second homing (`SET_SECOND_HOMING ENABLE=1`) for the second, through `CHECKED=1` on its touch macros. The alternative, Y once before an unchanged X, Y order, would home Y three times on the Smart 5 and still differ by printer.

**X alone stays in front of the bed.** On the Plus 5, Smart 5, and Q2, X alone with Y homed runs `G90` and `_VO_LEAVE_CHUTE` (straight forward along Y to the bed's rear edge, `print_max` Y, when behind it) before the X touch, as the Q2 already did. With Y not homed, Y's position is unknown, so the override takes it as an X/Y home. The Max 4's `_VO_PREP_XY_HOME` gives both X and Y a made-up position and turns both motors off, so a lone X home there is always an X/Y home. Every caller that homes X goes through the override, among them `G28 X`, `G28 O X Y` in `CUT_FILAMENT_1`, `MOVE_TO_TRASH`, and QIDI's flows, and the `G28 X Y` of the power-loss and slip resumes.

**Park clear of the chute as data.** `_VO_PARK_CLEAR_OF_CHUTE` in `macros/motion.cfg` moves straight forward along Y to the printer's `chute_clear_y`, keeping X, when the toolhead is behind the bed and X and Y are homed. Only the Smart 5's `_vo_printer` sets it, to 169, so the macro does nothing on the other printers. It runs at the end of `_VO_CANCEL_PARK`, the staged print-end wipe, and `VO_UNLOAD_FILAMENT` between prints. `vo_box_flow_recovery` runs it after a QIDI flow returns with no task left, no other flow running, and no print printing or paused, so a flow that pauses or is stopped, and a filament change during a print, stay at the chute.

## Risks / Trade-offs

- [The added touches lengthen every X/Y home] → about 4 to 5 s on the Max 4 (two closed-loop touches with their arm and recover waits) and about 1.5 s on the Plus 5, estimated from the moves and QIDI's homing waits. The Q2 adds one X touch and the Smart 5 none.
- [A Smart 5 flow that QIDI ends at the chute for a reason of its own] → the park runs only once the flow has finished, and QIDI's touchscreen load, which waits at the chute for the operator, isn't a Box flow and is left alone.
