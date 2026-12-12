# Design

## Context

Valve Oil's Klipper (`klipper/`) is upstream Klipper v0.14 with QIDI's Max 4 `01.01.07.01` changes and Valve Oil's fixes. It runs QIDI's compiled modules (Box, closed-loop, load cell), which were written for pre-0.14 interfaces and are kept working through compatibility shims. A feature ported from Kalico has to fit that tree, leave QIDI's compiled modules working, and either work with QIDI's Klipper too or be clearly a feature of Valve Oil's Klipper only. Changes to `klippy/chelper` need a new prebuilt `c_helper.so` (`scripts/build_klipper_chelper.py`). Changes to MCU code need board firmware, and Valve Oil only flashes its own builds of specific fixes.

Valve Oil defaults to safe behavior. A feature that Kalico ships as a "danger" option needs a safe default here, or stays off.

## Goals / Non-Goals

**Goals:**
- For each feature, find out what it would change on the Max 4, Plus 5, and Smart 5, what it touches in the tree and in QIDI's code, and what it would take to port, test, and support.
- Record a decision for each one: adopt (with a follow-up change), defer (with what would change the answer), or drop (with why).

**Non-Goals:**
- Porting any feature in this change.
- Switching Valve Oil's Klipper to Kalico as a whole.

## Questions per feature

### MPC temperature control (kalico#333)

- Which heaters would use it? The hotend first. Also the bed, `heater_generic chamber` (Max 4, Plus 5), and the QIDI Box heaters.
- Does it touch the heater interfaces QIDI's compiled modules call, such as QIDI's Box code? Does the Smart 5's `heaters.py` override still merge?
- MPC models part-fan cooling through a `cooling_fan`. QIDI's part fan is `[fan_generic cooling_fan]`, and the auxiliary side fan is another `fan_generic`. Does MPC accept those, and should it count the auxiliary fan?
- How is it calibrated (`MPC_CALIBRATE`), how long does that take, and what does it save? How does it relate to QIDI's PID calibration in its macros and touchscreen, and to the temperature controls in Valve Oil UI and on the VO screen?
- Measure the hotend's temperature swing on a layer-time-heavy print, and when the part fan switches, with PID and with MPC. This needs heating and printing on a test printer.

### Independent X and Y limits (kalico#4)

- `limited_corexy` replaces the CoreXY kinematics. Valve Oil's `corexy.py` carries QIDI's Z homing retry and Valve Oil's fix that makes `G28 X Y` home both axes. How much merging does it take?
- How does it combine with QIDI's acceleration cap, `M204` and `SET_VELOCITY_LIMIT` clamping to `max_accel`, `vo_resonance_sweep`'s acceleration fitting, and the slicer packs' acceleration settings?
- Which axis is weaker on each printer, if either? Check against the step-loss and slip history (the Max 4's closed-loop X/Y, the Smart 5's sweep limit) to see whether a per-axis limit would have prevented slips without slowing prints.

### Curve control for temperature_fan (kalico#193)

- QIDI's stock configs have no `temperature_fan`. The chamber and board fans are `controller_fan`, and Valve Oil's macros drive the exhaust and polar cooler. Would any fan be better as a `temperature_fan` on a curve, such as the chamber exhaust holding a chamber temperature, or the Box fans?
- If none, record that and drop it.

### BED_MESH_CHECK (kalico#629)

- Where would print start run it: after a fresh adaptive mesh, after loading a saved mesh, or both?
- What limits fit each printer's bed? Use the bed soak test's meshes and saved meshes to see the normal range and slope, and what a bad point looks like.
- What should a failed check do before the first layer: stop the print with a message, retry the mesh once, or ask in Valve Oil UI and on the VO screen? It should fit Valve Oil's handling of probe retries and the points that bed soak marks.

### Extruder motion changes (kalico#266, kalico#262)

- What does upstream v0.14 already have of this work, and what is only in Kalico's bleeding-edge branch? Check against upstream's extruder and input shaper code at the tree's base (`c9559fa04`).
- #266 and the extruder sync with input shaping change `kin_extruder.c` and `kin_shaper.c`, so they need a rebuilt `c_helper.so`. Do they keep the step output the same for prints that don't use them?
- Smooth input shapers change shaper calibration. How would they fit `vo_resonance_sweep`, Shake&Tune's analysis in Valve Oil UI, and the shaper choices Valve Oil UI applies?
- High-precision stepping changes MCU firmware (`src/stepper.c`). Can any of these printers' boards take it? The mainboard and THR run QIDI's firmware or Valve Oil's builds of specific fixes. If none can, drop it.
- How do these interact with Valve Oil's phase correction and step-loss monitor on the Max 4?
- Measure print quality on the extruder changes with test prints, such as pressure advance and ringing towers. This needs printing on a test printer.

## Decisions

To be filled in per feature as the investigation runs.

## Risks / Trade-offs

- [Each port widens the gap between Valve Oil's Klipper and upstream] → Prefer features that are self-contained in one module, and record each one in `klipper/README.md`.
- [A feature only Valve Oil's Klipper has behaves differently when QIDI's Klipper runs] → Docs and console messages say which Klipper a feature needs, as with `RELOAD_GCODE_MACROS`.
- [Heater and motion changes can damage prints or hardware] → Measurements on printers only with the user's go-ahead, and any adopted feature ships off or with a safe default first.
