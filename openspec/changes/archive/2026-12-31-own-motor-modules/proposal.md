# Proposal

## Why

Two of QIDI's compiled Klipper modules stand between Klipper and the motors. On the Max 4, `cl_interface.so` runs the bus to the X and Y closed-loop drivers, and `upgrade_motor.so` writes their firmware. On the Smart 5, `cuc.so` sets the motors' currents and homes X and Y by their stall. They load only under Python 3.9 on arm64, so Valve Oil's Klipper can't move to a newer Python while it needs them. Running them against simulated boards (`research/qidi-modules.md`) also showed failures they handle badly.

- **A reply of no bytes or one shuts the Max 4's Klipper down**, in a print as well. Noise on the bus is enough.
- **A damaged reply counts.** `cl_interface.so` checks neither the sum nor the length, and hands it to every module that listens.
- **Any reply of a driver ends the wait for another.** A late answer can pass for the next one's.
- **On the Smart 5, a motor that looks stalled as soon as it turns pushes the toolhead up to 1000 mm.** Each of ten retries first moves it 50 mm away from where it takes the end to be.
- **On the Smart 5, a home whose account the mainboard doesn't give breaks the next home too**, since the trigger synchronisation is never stopped.
- **A restart of Klipper in the middle of a Smart 5 home leaves X and Y on their homing current** until the next home.

## What changes

- Valve Oil's Klipper has its own `[cl_interface]` and `[cuc x]`. What they decide is in `vo_klippy.so`.
- `closed_loop.py`, which replaced `closed_loop.so` before, keeps what it does, and its logic moves to `vo_klippy.so` too.
- A reply counts only when it's whole and answers what was asked. Anything else is a lost reply, and a lost reply never stops Klipper.
- Homes send the same commands at the same times, so X and Y stop at the same step.
- Valve Oil's Klipper doesn't write driver firmware. `UPGRADE_MOTOR` says so and sends nothing. QIDI's own Klipper does it during a QIDI firmware update, as before.
- On the Smart 5, a home ends with an error after the second touch in a row that ended as it began, and when the mainboard's account of a touch is missing or can't be true. A motor's current is from 0.1 to 2.0625 A.
- `cl_interface.so`, `upgrade_motor.so` and `cuc.so` are no longer installed. The tests keep them pinned as the reference.

## What this leaves out

- **The drivers' and the mainboard's side.** Their firmware finds the stall and stops the motors, and doesn't change.
- **`homing.py`**, its retries, and the currents its macros set.
- **`CUC_SET_THRESH`, `CUC_TEST_EN`, `CUC_TEST_CLOSE` and `CUC_LOG`**, which nothing uses. The first changed the stall threshold until the next restart. `ec` in `printer.cfg` sets it for good.
- **Writing driver firmware.** A new motor whose driver has older firmware can't be updated from Valve Oil's Klipper.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `motion-and-hardware`: the drivers' bus, no driver firmware writing, and the Smart 5's motor currents and stall homing.

## Impact

- `klipper/klippy/extras/cl_interface.py`, `klipper/klippy/extras/closed_loop.py` and `klipper/printers/smart5/klippy/extras/cuc.py`.
- `rust/crates/vo-klippy/src/`: `motor_bus.rs`, `closed_loop.rs` and `stall.rs`, with the library's declarations.
- The three modules' pins in `installer/package.yaml`.
- The homing guard, the step-loss monitor and phase correction, which no longer ask whether a driver update runs.
- `installer/tests/motors/`, which runs QIDI's modules and Valve Oil's side by side.
- Uninstalling returns to QIDI's Klipper and its modules, which Valve Oil never changes.
- It ships only after it has been tried on a Max 4 and a Smart 5 with the maintainer present.
