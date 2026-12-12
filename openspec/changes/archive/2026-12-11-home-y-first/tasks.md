## 1. Homing order

- [x] 1.1 Make every full and X/Y home in the Max 4's, Plus 5's, and Q2's `homing_override` touch Y, X, Y, and X through the printer's own touch macros.
- [x] 1.2 Give the Smart 5's `_VO_HOME_Y_AND_BACKOFF` and `_VO_HOME_X_AND_BACKOFF` a `CHECKED=1` touch with QIDI's checked second homing, and make its full and X/Y homes touch Y, X, Y checked, and X checked.
- [x] 1.3 Make X alone an X/Y home while Y isn't homed, and with Y homed run `G90` and `_VO_LEAVE_CHUTE` before the X touch, on the Plus 5 and Smart 5, and make X alone always an X/Y home on the Max 4.

## 2. Smart 5 park clear of the chute

- [x] 2.1 Add `chute_clear_y: 169` to the Smart 5's `_vo_printer` and `_VO_PARK_CLEAR_OF_CHUTE` to `macros/motion.cfg`.
- [x] 2.2 Run it at the end of `_VO_CANCEL_PARK`, the staged print-end wipe, and `VO_UNLOAD_FILAMENT` between prints.
- [x] 2.3 Run it in `vo_box_flow_recovery` after a QIDI flow that finished between prints, and not after a flow that paused or stopped or one during a print.

## 3. Contracts, specs, and tests

- [x] 3.1 Update the Max 4, Plus 5, and Q2 homing contracts, add one for the Smart 5, add the park to `end-print.path.json`, and regenerate their views.
- [x] 3.2 Macro contract tests for the Y, X, Y, X order, QIDI's Q2 order with the added X touch, and a lone X home leaving the chute first.
- [x] 3.3 G-code flow tests on every printer for a full home from mid-bed and from inside the chute, Y first and straight forward, a lone X home from behind the rear limit, the axes each home counts as homed, and the Q2's chute and home-shift expectations.
- [x] 3.4 G-code flow tests for the Smart 5 ending at the chute's X and Y 169 after a cold or heated unload, an eject, a load, `M603`, a cancel, and a print end with and without a Box, the other printers ending at the chute, and a paused flow staying at the chute.
- [x] 3.5 Sync the delta specs into `openspec/specs/printer-behavior/spec.md`.

## 4. Release

- [x] 4.1 Add the homing order and the Smart 5's park to `CHANGELOG.md`'s unreleased 26.12.06.1 section.
- [x] 4.2 Update `docs/qidi-box.md` and `docs/print-start.md` where they say the toolhead ends at the chute, and `docs/fixes.md` for the homing order.
- [x] 4.3 Run `scripts/check_changed.py`.
