## Why

An operator asked (issue #666) to run a print through a pile of partly used spools without watching it. They fill the QIDI Box with leftover spools of one material in whatever colors they have and don't mind the color changing mid-print. Today a Box slot runout pauses the print unless QIDI's automatic reload finds a slot with the same filament, color, and vendor. Valve Oil's runout continue already offers every loaded slot of the same material family in any color, but someone has to pick one.

## What Changes

- A saved setting, `vo_box_runout_auto_continue`, off by default. With it on, a Box slot runout that QIDI's reload doesn't take over continues the print by itself from the first offered Box slot whose filament has the same type as the one that ran out, in any color, filament name, or vendor. The slot QIDI's reload would pick comes first, then slot order. It goes through the same continue as the operator's pick, so the tool keeps the new slot for the rest of the print, and no pause alert plays when it loads.
- The print stays paused for the operator, with the alert and the slot list, when the slot that ran out has no type, no other loaded slot has its type, the picked slot doesn't load, or QIDI's own reload already failed. It tries once per runout, and the runout card says why it didn't continue.
- Valve Oil UI's Settings → Printer offers it in the Box group as **Continue after a runout**, on a printer with a Box, and so does the VO screen's Settings → Printer.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: runouts can continue without the operator.
- `valve-oil-screen`: the setting on the VO screen's Settings → Printer.

## What this leaves out

- The exact type, not the material family the operator's list uses. A filled filament can wear a brass nozzle and a support filament would print the part in support material, which an operator sees when picking but an unattended pick wouldn't.
- The external spool. Continuing from it waits for the operator to push filament in, so it can't run unattended.
- External spool runouts. Continuing from a Box slot after one needs the tubes merged before the toolhead, which the printer can't check.
- A per-print choice. The setting suits an operator who loads the Box for it, so it stays saved until turned off.

## Impact

- `installer/klipper/extras/box_runout_continue.py` and `installer/tests/gcode_flow/test_runout_continue.py`.
- `ui/src/state/vo-settings.ts`, its test, and translations.
- `rust/crates/vo-screen/src/screens/settings/printer.rs`, its action, Russian text, and the Settings → Printer fixtures.
- `docs/qidi-box.md`, `docs/settings.md`, `docs/vo-screen.md`, `CHANGELOG.md`.
