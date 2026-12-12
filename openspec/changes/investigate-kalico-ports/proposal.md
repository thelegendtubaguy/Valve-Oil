# Proposal

## Why

Kalico, a community fork of Klipper, carries features upstream turned down that could help these printers. They cover hotend and chamber temperature control, motion limits per axis, mesh checks before a print, and extruder motion. Three small ones are being ported now (`SAVE_CONFIG RESTART=0`, `RELOAD_GCODE_MACROS`, and the resonance-test fan warning). The larger ones need a look at what each would change on QIDI's hardware, and what it would cost against QIDI's compiled modules, before any is adopted.

## What Changes

This change investigates and records a decision for each feature below. It adopts none of them. Each feature adopted gets its own change, with its specs.

- **MPC temperature control** (KalicoCrew/kalico#333): model-based heater control in place of PID, for the hotend and possibly the bed and chamber.
- **Independent X and Y acceleration and velocity limits** (KalicoCrew/kalico#4): `limited_corexy` kinematics with `max_x_accel`, `max_y_accel`, `max_x_velocity`, `max_y_velocity`, and `SET_KINEMATICS_LIMIT`.
- **Curve control for `temperature_fan`** (KalicoCrew/kalico#193): a fan speed that follows a temperature-to-speed curve, with hysteresis.
- **`BED_MESH_CHECK`** (KalicoCrew/kalico#629): checks the loaded mesh's range and the slope between neighbouring points, and fails when either is over a limit.
- **Extruder motion changes** from Kalico's bleeding-edge branch: pressure advance that smooths only the advance (KalicoCrew/kalico#266), and from dmbutyugin's advanced features (KalicoCrew/kalico#262) extruder motion synced with input shaping, smooth input shapers, and the high-precision stepping protocol.

## Capabilities

### New Capabilities

None. Specs come with the change that adopts a feature.

### Modified Capabilities

None. This change records investigation findings and decisions only, so it sets `skip_specs`.

## Impact

- Reads only: Kalico's pull requests and branches, Valve Oil's Klipper tree (`klipper/`), QIDI's stock configs (`installer/stock/`), and QIDI's compiled modules' use of the code each feature touches.
- Measurements on test printers need the user's go-ahead for any motion or heating, per printer.
- Output: `design.md` filled in with findings and a decision per feature, and a follow-up change named for each feature adopted.
