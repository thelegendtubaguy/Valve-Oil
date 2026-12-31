# Proposal

## Why

The probe, which is also Z's endstop on every printer, runs through three of QIDI's compiled Klipper modules, `air.so`, `cs1237.so` and `hx711.so`. They load only under Python 3.9 on arm64, so Valve Oil's Klipper can't move to a newer Python while it needs them. Running them against Valve Oil's own toolhead firmware (`research/qidi-modules.md`) also showed failures they handle badly.

- **A lost answer at the end of a touch loses Z.** The touch fails with an error, but the module leaves Klipper's trigger synchronisation running, so the Z motors ignore every move after it. Klipper then takes the nozzle for 5 mm up while it still touches the bed.
- **`delta_v` under 0.001 turns the trigger off.** `G28 Z` then drives the nozzle into the bed until the travel limit.
- **A reply cut short shuts Klipper down**, with an internal error that names a list index.
- **Two readers at once lose their readings.** One gets an error, which ended a Box load in an operator's log.

## What changes

- Valve Oil's Klipper has its own `[probe_air]` (`klipper/klippy/extras/probe_air.py`), whose commands, checks, retries and results are in `vo_klippy.so`.
- It sends the board the same commands, waits as long, and takes the same trigger time as the contact, so saved Z offsets and the probe offset stay right.
- After any failed touch the Z motors follow the next move again.
- A trigger counts only when the board's own account of the touch agrees with it.
- A `delta_v` the board can't use stops Klipper at start with a message that names it.
- Klipper doesn't start without `vo_klippy.so`, since nothing else reads the load cell.
- `air.so`, `cs1237.so` and `hx711.so` are no longer installed. The tests keep them pinned as the reference.
- The Box's load check, the load-cell check, the pressure advance measurement and the probe failure report use the module directly instead of QIDI's internals and console text.
- `WEIGHTING_DEBUG_QUERY`, `WEIGHTING_DEBUG_ZERO_DATA`, `WEIGHTING_TEST`, `CS_WEIGHT_READ_CONFIG` and `CS_WEIGHT_BEGIN` answer in English.

## What this leaves out

- **The board's side.** The toolhead firmware takes the readings, holds the zero and stops Z, and doesn't change.
- **`homing.py`'s checking touches and `probe.py`'s samples**, which stay as they are.
- **Upstream's `load_cell_probe`**, which works another way and would move the trigger point.
- **When the zero is taken.** `PROBE` right after a queued move still zeroes the load cell before that move is done, as QIDI's does.
- **Python 3.15 itself.** The Box's modules still need 3.9.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `bed-probe-and-diagnostics`: adds what a touch does and how it fails, and the load-cell check reads the load cell directly.
- `klipper`: a printer whose probe is the load cell needs `vo_klippy.so`.

## Impact

- `klipper/klippy/extras/probe_air.py`, `rust/crates/vo-klippy/src/load_cell.rs`, `klipper/klippy/vo_klippy.py` and the library's declarations.
- The three modules' pins in `installer/package.yaml`, gone for every firmware.
- `installer/klipper/extras/`: `box_motion_load.py`, `probe_test.py`, `pressure_curve.py` and `klipper_health.py`.
- `installer/tests/load_cell/`, which runs QIDI's modules and Valve Oil's through the same scenarios on every printer.
- Uninstalling returns to QIDI's Klipper and its modules, which Valve Oil never changes.
- It ships only after it has been tried on real printers with the maintainer present.
