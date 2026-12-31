# Spec Delta

## MODIFIED Requirements

### Requirement: External spool load alert settings and test
Valve Oil UI SHALL show `vo_load_alert_tune` and, on printers with the RGB light, `vo_load_alert_light` in Settings, with a Play button that runs `VO_LOAD_ALERT_TEST` for the chosen tune. `VO_LOAD_ALERT_TEST [TUNE=] [PART=call|answer|both]` SHALL play a tune's call, answer, or both on the beeper, defaulting to the saved tune and both. It SHALL refuse an unknown tune or part, and a printer without a beeper.

#### Scenario: Previewing a tune
- **WHEN** the operator chooses Robot and presses Play
- **THEN** the beeper plays Robot's call, then its answer

### Requirement: Continue a Box runout without the operator
Without a saved order, `vo_box_runout` SHALL decide a Box slot runout: `pause` pauses, `type` continues from the first offered slot of the same type in any color, and `type_color` from the first of the same type and color, a slot with the same filament, vendor, and color first, and among equals one that no queued print uses. It SHALL skip the empty slot and the external spool and suppress the pause alert on success. Valve Oil UI and the VO screen SHALL offer it in Settings with a Box.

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

### Requirement: Finished print light ends
The finished print light SHALL go back to the status light, with the colors `VO_LIGHT_EFFECT` had before, when the next print starts or `vo_finish_light` is turned off. An effect or color set meanwhile SHALL be left as set, and turning the light on after turning it off SHALL bring back the status light. Valve Oil UI SHALL offer `vo_finish_light` in Settings on printers with the RGB light.

#### Scenario: The next print starts
- **WHEN** the next print starts while the light breathes for the last one
- **THEN** the light goes back to QIDI's status light

#### Scenario: The operator changes the light
- **WHEN** the operator picks Solid while the light breathes for a finished print, then starts a print
- **THEN** the light stays Solid

#### Scenario: Turned off and on again
- **WHEN** the operator turns the light off while it breathes for a finished print, then turns it on
- **THEN** the light shows QIDI's status light
