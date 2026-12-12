## Context

QIDI's Max 4 `printer.cfg`, the same in firmware `01.01.06.03` to `01.01.07.02` apart from the tachometer poll interval, has `[heater_fan hotend_fan]` with `pin:THR:PA15` and `tachometer_pin:THR:PB5`, and `[controller_fan board_fan]` with `fan_speed: 0.6`, `stepper:stepper_z,stepper_z1`, no `heater`, and no `idle_speed`. Both QIDI's Klipper and Valve Oil's read `controller_fan`'s `fan_speed` while a listed stepper is on or the extruder (its default heater) has a target, and `idle_speed`, which defaults to `fan_speed`, for 30 s after. Both check the hotend fan's tachometer from `fan.Fan`, which takes the pin once, when `heater_fan` builds it.

Both Klippers read the whole config, includes in place, into one `RawConfigParser`, and load sections in the order they first appear. `printer.cfg` includes `vo-macros/*.cfg` right after `klipper-macros-qd/*.cfg` (line 17), before `[mcu THR]` (line 25) and `[heater_fan hotend_fan]` (line 380). The installer layers `installer/klipper/printers/max4/` into `vo-macros/` on the Max 4 only.

## Goals / Non-Goals

**Goals:** a PB10-wired Max 4 keeps working through QIDI updates; a faster mainboard fan without editing `printer.cfg`.

**Non-Goals:** free pin entry; a mainboard fan slower than QIDI's; these settings on the VO screen or on other printers; any installer edit of `printer.cfg`.

## Decisions

- **The pin is set in the config before the fan is built.** `[vo_max4_fans]` sits in `vo-macros/fans.cfg`, so its module loads before `[heater_fan hotend_fan]` on both Klippers. Its constructor loads `save_variables` (as `vo_save_variables_fast` already does from `vo-macros/`) and, for a valid `vo_hotend_fan_pin`, sets the section's `pin` in the shared config. `heater_fan` then builds its fan on that pin with every other option, the tachometer included, as written. Klipper's `configfile.settings` shows the pin in use. If the fan were already built (a config that defines the section earlier), the module logs that the pin can't be applied rather than changing it too late. A guarded `printer.cfg` patch was ruled out because the installer would then own an option an operator may have edited by hand, and a QIDI update resets it until the next Valve Oil run.
- **Only two pins, matched case-insensitively.** Valve Oil UI saves a choice lowercased (`"thr:pb10"`), and Klipper's pin names are upper case, so the module upper-cases. A hand-typed `"THR:PB10"` works the same.
- **The mainboard fan speed is live.** A 1 s timer from `klippy:ready` reads `vo_board_fan_speed` and, when the value in effect changes, sets the fan's `fan_speed`, and `idle_speed` when it equalled `fan_speed` at startup. `controller_fan`'s own 1 s callback sends the new speed at its next pass. It needs no restart and no extra command, since Valve Oil UI's `SAVE_VARIABLE` alone is enough. The timer only compares a dictionary value until something changes.
- **Percent, 60 to 100.** The saved value is a percentage like Valve Oil's other % settings. Below 60 is refused rather than raised, so a fraction typed by hand (`0.8`) is ignored and logged rather than read as 0.8%.
- **Max 4 only by install, shown by object.** The section is installed only from the Max 4's folder, and Valve Oil UI shows both settings where `vo_max4_fans` is listed. The module has a status (the pin and speed in use) so Klipper lists it.
- **Persistence is the saved variables'.** QIDI's preinst keeps `saved_variables.cfg`, the firmware update restores it when QIDI's postinst resets it, and repairs a value the postinst unquoted. A Valve Oil update doesn't rewrite it.

## Risks / Trade-offs

- Choosing `THR:PB10` on a printer whose fan is on `PA15` leaves the fan off, and QIDI's speed check shuts Klipper down once the nozzle passes 50 °C, which is QIDI's existing protection. Setting it back needs Klipper running, which it is after the shutdown.
- An operator's own pin modifier (`!THR:PA15`) is replaced by the chosen pin when the setting is set.
