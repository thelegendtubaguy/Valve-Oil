## Why

Some Max 4s, including the owner's, have the hotend fan wired to the toolhead board's `PB10` instead of QIDI's `PA15`. Every QIDI package install puts `[heater_fan hotend_fan] pin` back to `THR:PA15`, and the printer then shuts down with QIDI's `QDE_002_002` hotend fan speed check (0 rpm) once the nozzle passes 50 °C. The Max 4's mainboard fan runs at QIDI's 60% (`[controller_fan board_fan] fan_speed: 0.6`), and owners who want it faster have to edit `printer.cfg`, which a QIDI update also resets.

## What Changes

- A Max 4-only Klipper module, `vo_max4_fans`, installed with the Max 4's own Valve Oil config.
- Saved setting `vo_hotend_fan_pin`: `thr:pa15` (QIDI's) or `thr:pb10`, applied to the hotend fan when Klipper next starts. Unset leaves `printer.cfg`'s pin as it is; any other value is ignored with a `klippy.log` warning. The fan's tachometer check is unchanged.
- Saved setting `vo_board_fan_speed`: the mainboard fan's speed in %, `60` to `100`, applied within a second without a restart. Unset, or any other value, leaves `printer.cfg`'s speed.
- Valve Oil UI's Settings → Printer gets a **Fans** group with both settings, shown only on a printer with `vo_max4_fans`. The VO screen doesn't offer them.
- Both are saved variables, so they survive Valve Oil updates and QIDI firmware updates as every other Valve Oil setting does. `printer.cfg` is not edited.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: Max 4 hotend fan pin and mainboard fan speed settings.

## Impact

- `installer/klipper/extras/max4_fans.py`, `installer/klipper/printers/max4/fans.cfg`, `installer/package.yaml`.
- `ui/src/state/vo-settings.ts`, `ui/src/components/settings/PrinterSettings.tsx`, translations.
- Tests in `installer/tests/klipper/` and `installer/tests/firmware/`, `ui/src/state/vo-settings.test.ts`.
- `docs/tools.md`, `docs/settings.md`, `docs/valve-oil-ui.md`, `CHANGELOG.md`.
