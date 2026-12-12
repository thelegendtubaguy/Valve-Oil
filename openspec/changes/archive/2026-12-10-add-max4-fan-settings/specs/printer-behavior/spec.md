## ADDED Requirements

### Requirement: Max 4 hotend fan pin
On the Max 4, Valve Oil's configuration SHALL let the saved variable `vo_hotend_fan_pin` choose the hotend fan's toolhead board pin, `THR:PA15` (QIDI's) or `THR:PB10`, in any letter case, taking effect when Klipper next starts. Without the variable `printer.cfg`'s pin SHALL be used as written, and any other value SHALL be ignored with a `klippy.log` warning. The fan's tachometer and QIDI's speed check SHALL be unchanged. Valve Oil UI SHALL show the setting on the Max 4 only.

#### Scenario: Fan wired to PB10
- **WHEN** `vo_hotend_fan_pin` is `thr:pb10` and Klipper starts
- **THEN** the hotend fan runs on `THR:PB10`, and its speed is still checked on QIDI's tachometer pin

#### Scenario: Unset or QIDI's pin
- **WHEN** `vo_hotend_fan_pin` is unset, or `thr:pa15`
- **THEN** the hotend fan uses `printer.cfg`'s pin when unset, and `THR:PA15` when set to it

#### Scenario: Unusable value
- **WHEN** `vo_hotend_fan_pin` is any other value
- **THEN** the hotend fan uses `printer.cfg`'s pin and `klippy.log` says the value was ignored

#### Scenario: Hand-edited pin in Valve Oil UI
- **WHEN** `vo_hotend_fan_pin` is unset and `printer.cfg` has `THR:PB10`
- **THEN** Valve Oil UI shows **THR:PB10** with **Keep THR:PB10**, which saves `thr:pb10`

#### Scenario: Survives updates
- **WHEN** Valve Oil updates, or a QIDI firmware update resets `printer.cfg` and `saved_variables.cfg`
- **THEN** the saved choice is still in effect after the next Klipper start

### Requirement: Max 4 mainboard fan speed
On the Max 4, Valve Oil's configuration SHALL let the saved variable `vo_board_fan_speed` set the mainboard fan (`controller_fan board_fan`) speed in %, from 60 to 100, within about a second of the variable changing and without a restart. Where `printer.cfg` leaves the fan's idle speed to follow its speed, the idle speed SHALL follow too. Without the variable, or with any other value, the fan SHALL keep `printer.cfg`'s speeds. Valve Oil UI SHALL show the setting on the Max 4 only.

#### Scenario: Faster mainboard fan
- **WHEN** `vo_board_fan_speed` is saved as `80` while the Z motors are on
- **THEN** the mainboard fan runs at 80% within about a second, and again at the next Klipper start

#### Scenario: Unusable value
- **WHEN** `vo_board_fan_speed` is below `60`, above `100`, or not a number
- **THEN** the fan keeps `printer.cfg`'s speed and `klippy.log` says the value was ignored

#### Scenario: Setting removed
- **WHEN** `vo_board_fan_speed` was applied and is then removed
- **THEN** the fan goes back to `printer.cfg`'s speed
