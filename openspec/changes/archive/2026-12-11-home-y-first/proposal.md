## Why

A Smart 5 operator's toolhead hit the rear window. An unload had left it in the waste chute, and the next home moved X first, to the left, behind the bed where only the chute fits. The Smart 5 homed X, then Y, and the Plus 5 and Max 4 had no rule that kept a lone X home from moving behind the bed either. Behind the bed each printer has only its chute window (`installer/tests/printer_geometry.py`), so any X move there can hit the frame or the window.

## What Changes

- Every printer homes X and Y in the same order, Y, then X, then Y again, then X again. Y homes toward the front, so the first touch brings the toolhead straight forward out of the chute before X moves. Each touch keeps the printer's homing currents, back-offs, homing modes, and speeds, and the Max 4's closed-loop handling and homing guard. The Max 4 and Plus 5 gain a second Y and X touch, the Q2 a second X touch, and the Smart 5 moves from X, X, Y, Y to Y, X, Y, X with its checked second homing on each axis's second touch.
- X homed alone never moves X behind the bed. With Y homed and the toolhead behind the bed, it first comes straight forward along Y to the bed's rear edge. With Y not homed, it homes Y first, as an X/Y home. On the Max 4, whose homing makes up both X and Y, X alone is always an X/Y home. This covers `G28 X`, the lazy homes before the cut and the move to the chute, QIDI's Box flows, and the power-loss and slip resumes.
- On the Smart 5, a load, unload, eject, cancel, or print end that finishes at the waste chute then brings the toolhead straight forward along Y, keeping X, to Y 169, clear of the rear window. The position is data in the Smart 5's `_vo_printer` (`chute_clear_y`). A filament change that goes on printing, and a flow that pauses or stops, stay at the chute.

## What it leaves out

- The Max 4's homing guard still homes X before a third Y touch when Y is stopped twice. It runs only after Y has touched, so the toolhead is already off the chute.
- A Y-only home on the Max 4 still gives X a made-up position, as before. It moves only Y.
- QIDI's touchscreen load on a stock Smart 5 config waits at the chute for the operator, so it isn't finished there and stays.
- Other printers keep their chute park. Their rear limits leave room for the moves that follow, and nobody has reported a hit.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: one X/Y home order on every printer, a lone X home that stays clear of the rear, and the Smart 5's park clear of the chute after a finished flow, cancel, or print end.

## Impact

- Homing overrides in `installer/klipper/printers/<printer>/homing.cfg`. The Smart 5's touch macros take `CHECKED=1` for QIDI's checked second homing.
- `_VO_PARK_CLEAR_OF_CHUTE` in `installer/klipper/macros/motion.cfg`, run by `_VO_CANCEL_PARK`, the staged print-end wipe, `VO_UNLOAD_FILAMENT` between prints, and `vo_box_flow_recovery` after a QIDI flow that finished between prints. `chute_clear_y` in the Smart 5's `printer_profile.cfg`.
- Homing contracts (a new one for the Smart 5) and `end-print.path.json`, with regenerated views. Tests in `installer/tests/gcode_flow/` and `installer/tests/klipper/test_macro_contract.py`.
- An X/Y home takes longer by the added touches, about 4 to 5 s on the Max 4 and about 1.5 s on the Plus 5, estimated from the moves and QIDI's homing waits.
