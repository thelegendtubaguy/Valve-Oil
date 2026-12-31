## ADDED Requirements

### Requirement: USB QIDI Box circulation fan speed
Valve Oil's configuration SHALL let an operator set the speed of each circulation fan of each USB QIDI Box, from 0 to 100% and 100% unless changed, without a restart and with no lowest speed enforced, also while the Box heats. When the fans run SHALL be unchanged, except that a fan whose speed was just changed runs for about 20 seconds. Valve Oil UI SHALL offer the settings, and the VO screen SHALL NOT.

#### Scenario: Finding a quiet speed
- **WHEN** an operator changes Box 1's left fan to 60% while the Box is off and cool
- **THEN** that fan runs at 60% for about 20 seconds and stops, and the right fan stays off
- **AND** the speed is kept after a Klipper restart, which doesn't start the fan

#### Scenario: No setting saved
- **WHEN** an operator has set no Box fan speed
- **THEN** the fans run at full speed as QIDI runs them, and Valve Oil UI doesn't show the two heating plate temperatures

#### Scenario: Unusable value
- **WHEN** a saved speed is not a number from 0 to 100
- **THEN** that fan runs at full speed and `klippy.log` says the value was ignored

### Requirement: Slowed Box circulation fans follow the heating plate
A circulation fan set below 100% SHALL run at its set speed up to 80 °C on its own side of the heating plate and rise evenly to full speed at 100 °C, and SHALL run at full speed while that side's sensor gives no reading. An operator SHALL be able to change both temperatures for every Box. The heating plate limit SHALL be unchanged.

#### Scenario: The heating plate gets hot
- **WHEN** both fans of a heating Box are set to 60% and the left side of its plate reads 90 °C and the right side 75 °C
- **THEN** the left fan runs at 80% and the right fan at 60%
- **AND** each runs at full speed once its side reads 100 °C, during a print or not

#### Scenario: The plate sensor fails
- **WHEN** a slowed fan's plate sensor gives no reading
- **THEN** that fan runs at full speed, and the other fan follows its own sensor
