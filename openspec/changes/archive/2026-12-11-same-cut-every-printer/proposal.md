## Why

The printers ran different filament-change code before the cutter and to the chute even where only the cutter's and chute's positions differ. On the Max 4 and Plus 5 the cut released the extruder and waited about 1.2 to 1.5 s before its first move, so the hot nozzle sat over the part it had just printed (a Plus 5 field complaint), while the Smart 5 and Q2 never released it. Each printer pressed its cutter its own way, the Smart 5 crawling in for 5 s, the Q2 pressing twice with 1 s holds, and the Max 4 hitting it at 333 mm/s. Each printer reached its chute along its own path. The slicer packs also lifted, retracted, and turned the fan off differently per printer.

## What Changes

- Every printer's slicer filament change runs the same lines from the Z lift through the tool change. The lift is capped at the maximum print height on the Max 4 too, the fallback retract before the cut is 2 mm on every printer (it was 5 mm on the Plus 5 and Q2), and the Smart 5 turns the part fan off after the tool change, as the others do. Operators re-export the slicer packs.
- Every cut, by hand, in a filament change, or in a vendor Box flow, runs one shared sequence. It homes X and Y if needed, leaves the chute straight forward or the cutter's side along X if the toolhead is there, moves diagonally to the printer's cutter approach point at the printer's top speed, presses once along X to the printer's cut position at 83 mm/s, pulls the filament back 4 mm at 30 mm/s, and backs out along X at 83 mm/s. Nothing releases the extruder or waits before the press.
- Every move to the chute, QIDI's `MOVE_TO_TRASH` and Valve Oil's `_VO_CHUTE_APPROACH`, runs one shared sequence. From the bed it moves diagonally to the printer's chute entrance at the printer's top speed, pushes into the chute at 58 mm/s, and on the Max 4 slides along it to the chute position at 58 mm/s. Behind the bed it goes straight in from inside the chute's window and leaves straight forward first from elsewhere. The Q2's chute move is diagonal now, at the same accelerations and speeds as the other printers.
- Only the cutter's and chute's positions differ by printer, as data in each printer's `_vo_printer`. No printer has a press or chute macro of its own.
- The top speed (`max_velocity`) becomes 450 mm/s on the Plus 5 (from 400), 350 mm/s on the Smart 5 (QIDI's 400), and 500 mm/s on the Q2 (QIDI's 600), with the Plus 5's probing travel at 450 mm/s and the Smart 5's bed mesh travel at 350 mm/s.
- A QIDI firmware update's config carry counts a value as Valve Oil's only where Valve Oil sets it on the printer being updated, found by the printer's firmware keys. Before, a value any printer's patch set was Valve Oil's on every printer, so a Max 4's hand-set `max_velocity: 500`, now the Q2's top speed, was dropped.
- A cold unload or eject between prints, whose QIDI flow starts with a heat step and then its cut, skips the heat step's move to the chute. QIDI's heat steps move to the chute before they heat, so with nothing to heat the toolhead went from homing to the chute, then to the cutter, then back. It now goes from the bed drop and any X/Y home straight to the cutter, and still ends at the chute. Heated unloads keep QIDI's move to the chute.
- QIDI's cutter macro `CUT_FILAMENT_1` and chute macro `MOVE_TO_TRASH` home X and Y when needed and set absolute positioning on every printer, as they already did on the Q2.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: one filament change, cut, and move to the chute on every printer, keeping each printer's cutter and chute positions; the Plus 5's, Smart 5's, and Q2's cut, chute, and top speed scenarios and the cold cut's pull-back follow; a cold unload or eject goes straight to the cutter.
- `qidi-firmware-updates`: the config carry's own-changes scenario counts only the updated printer's Valve Oil values.

## Impact

- Slicer packs: `orcaslicer_gcode/<printer>/change_filament.gcode` and `qidistudio_gcode/<printer>/change_filament.gcode` for every printer. Operators re-export them.
- Klipper macros: `installer/klipper/macros/cold_cut.cfg` holds the shared `CUT_FILAMENT_1`, `_VO_CUTTER_CUT`, `_VO_CUT_FILAMENT_MOTION`, and `_VO_CUTTER_STRIKE_MOTION`, and `installer/klipper/macros/motion.cfg` the shared `MOVE_TO_TRASH`, `_VO_CHUTE_APPROACH`, and `_VO_CHUTE_MOVES`. Each printer's `printer_profile.cfg` holds the `cutter_*` and `chute_*` positions, and its `nozzle_motion.cfg` no longer has a cut, press, or chute macro.
- `vo_box_flow_recovery` (`installer/klipper/extras/box_flow_recovery.py`) skips a cold flow's heat-step `MOVE_TO_TRASH` when the cut follows.
- `installer/package.yaml`'s guarded `printer_max_velocity`, `z_tilt_speed`, and `bed_mesh_speed` patches, and `installer/runtime/config_carry.py` with its caller in `firmware_update.py`.
- `vo_cold_cut` (`installer/klipper/extras/cold_cut.py`) is unchanged apart from its description of the strike. The strike's begin and end events still bracket every strike for the step-loss monitor.
- Contracts `openspec/contracts/gcode-paths/filament-change.path.json` and `end-print.path.json` and their generated views; tests in `installer/tests/klipper/`, `installer/tests/gcode_flow/`, and `installer/tests/lifecycle/`; `docs/fixes.md`.
- The post-cut flush, wipe, and chute drop sequences are unchanged.
