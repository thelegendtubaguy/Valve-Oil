## ADDED Requirements

### Requirement: Continue a Box runout without the operator
With `vo_box_runout_auto_continue` at `1` (default `0`), a print paused by a Box slot runout that QIDI's reload didn't take over SHALL continue by itself, as the operator's pick does, from the first slot `vo_box_runout_continue` offers whose filament has the same type as the one that ran out, in any color. It SHALL NOT pick the slot that ran out or the external spool, and no pause alert SHALL play when the slot loads. Valve Oil UI SHALL offer the setting in Settings → Printer with a Box.

#### Scenario: Runout to another color of the same type
- **WHEN** slot 1A with black PLA Matte runs out with the setting on, 1B holds white PLA Silk, and 1C holds PLA-CF
- **THEN** the print continues from 1B at its temperature, the tool uses 1B for the rest of the print, and no pause alert plays

#### Scenario: Several spools in turn
- **WHEN** 1A runs out and the print continues from 1B, and later 1B runs out while 1C holds PLA
- **THEN** the print continues from 1C

#### Scenario: Off
- **WHEN** a Box slot runs out with the setting unset
- **THEN** the print pauses for the operator as before

### Requirement: When a runout doesn't continue by itself
A continue without the operator SHALL be tried once per runout. The print SHALL stay paused, with the pause alert and the slots offered, and `vo_box_runout_continue`'s error SHALL say why, when the filament that ran out has no type, no slot qualifies, or the picked slot doesn't load. After QIDI's own reload failed, or after an external spool runout, it SHALL NOT be tried.

#### Scenario: Nothing to pick
- **WHEN** 1A with PLA runs out with the setting on and the only other loaded slot holds PETG
- **THEN** the print stays paused, the pause alert plays, and the runout card says no other loaded slot holds PLA

#### Scenario: The picked slot doesn't load
- **WHEN** the picked slot fails to load
- **THEN** the print stays paused on the slot it had, with QIDI's reason, and no other slot is tried until the operator picks one
