# Spec Delta

## MODIFIED Requirements

### Requirement: Continue a Box runout without the operator
Without a saved order, `vo_box_runout` SHALL decide a Box slot runout: `pause` pauses, `type` continues from the first offered slot of the same type in any color, and `type_color` from the first of the same type and color, a slot with the same filament, vendor, and color first, and among equals one that no queued print uses. It SHALL skip the empty slot and the external spool and suppress the pause alert on success. Valve Oil UI and the VO screen SHALL offer it in Settings → Printer with a Box.

#### Scenario: Same type in another color
- **WHEN** slot 1A with black PLA Matte runs out with `type`, 1B holds white PLA Silk, and 1C holds PLA-CF
- **THEN** the print continues from 1B at its temperature, the tool uses 1B for the rest of the print, and no pause alert plays

#### Scenario: Same type and color
- **WHEN** slot 1A with black PLA Matte runs out with `type_color`, 1B holds white PLA Silk, and 1C holds black PLA Basic
- **THEN** the print continues from 1C

#### Scenario: Several spools in turn
- **WHEN** 1A runs out and the print continues from 1B, and later 1B runs out while 1C holds PLA
- **THEN** the print continues from 1C

#### Scenario: A spool set aside for a queued print
- **WHEN** 1A runs out with `type`, 1B and 1C hold the same filament as 1A, and a queued print uses 1B
- **THEN** the print continues from 1C
- **AND** with only 1B left, it continues from 1B
