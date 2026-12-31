## ADDED Requirements

### Requirement: Load-cell touches
Every home of Z, probe, bed mesh, Z tilt and screw adjustment SHALL measure with the toolhead's load cell through Valve Oil's own Klipper module, on the same commands to the toolhead board as QIDI's module and with the same contact, so saved Z offsets stay right. A touch SHALL count only when the board's own account of it agrees with the trigger, and anything else SHALL end the command with an error. After a touch, failed or not, the Z motors SHALL follow the next move.

#### Scenario: Contact
- **WHEN** the nozzle touches the bed during a touch
- **THEN** the touch's height is the nozzle's at the reading the board triggered on, the same as with QIDI's module

#### Scenario: No contact
- **WHEN** the touch reaches the end of its travel without contact
- **THEN** the command fails with `No trigger on probe after full movement`

#### Scenario: The load cell or a board stops during a touch
- **WHEN** the board ends the touch because the load cell gives no usable readings, or a board falls silent
- **THEN** Z stops and the command fails with `WEIGHT sensor error`

#### Scenario: The board's answer is lost
- **WHEN** the board's account of a touch never arrives, or doesn't fit the touch
- **THEN** the command fails with an error that says so
- **AND** the next move raises the nozzle, and the next probe measures as usual

#### Scenario: The load cell can't be zeroed
- **WHEN** the zero before a touch never arrives or is at the end of the load cell's range
- **THEN** the command fails and Z doesn't move

#### Scenario: Two readings at once
- **WHEN** a second reading is asked for while the first still waits, such as by two of QIDI's Box modules
- **THEN** both get a reading

#### Scenario: A threshold the board can't use
- **WHEN** `delta_v` in `[probe_air]` is below 0.001 mV or above 20 mV
- **THEN** Klipper stops at start with an error that names it

## MODIFIED Requirements

### Requirement: Motion-free nozzle load-cell signal check
Valve Oil's configuration SHALL provide an operator-invoked load-cell response check with console prompts and an automatic signal assessment, without homing, movement, heating, calibration changes, or homing-safety certification.

#### Scenario: Operator checks the cold sensor response
- **WHEN** the printer is idle, all heater targets are off, the nozzle and bed are below 40 °C, the printer's probe is the load cell, and the operator confirms nozzle access and bed clearance
- **THEN** Fluidd exposes a `CONFIRM` input that must be set to `1`
- **AND** the test prompts the operator to leave the nozzle untouched, get ready to press lightly upward without forcing it, and stop touching it after the pressure interval
- **AND** each preparation instruction repeats three times, one second apart, followed by a five-second wait before measurement
- **AND** each six-second measurement interval repeats `Measuring...` or `PRESS` three times, with sampling throughout the `PRESS` interval
- **AND** the console shows only the prompts and the result, not the raw readings
- **AND** a sustained pressure change must exceed baseline noise and the signal must settle near baseline after release to report `RESPONSE_DETECTED` with a plain-language message that the readings look correct
- **AND** an insufficient pressure change reports `INCONCLUSIVE`, while saturated, unsustained, or non-recovering readings report `NO_RELIABLE_RESPONSE`, with plain-language advice to investigate further and the measured reason
- **AND** up to two isolated outlier readings per interval do not change the result

#### Scenario: Unsafe or unsupported test is refused
- **WHEN** a print is active or paused, motion activity is reported, a heater target is nonzero, the nozzle or bed is too hot, clearance is unconfirmed, or the printer's probe isn't the load cell
- **THEN** the test stops before sampling and explains the unmet condition
- **AND** it does not substitute `QUERY_PROBE` or a motion-based probe command

#### Scenario: Conditions change or a read fails during sampling
- **WHEN** an admission condition becomes unsafe during the test, or a reading still fails after brief retries
- **THEN** the test stops sampling and reports `INCONCLUSIVE` without a stale successful result
- **AND** a failed reading does not shut down Klipper
- **AND** it does not alter the changed printer state
- **AND** concurrent test requests cannot replace the active measurements

#### Scenario: Signal response is not a homing certification
- **WHEN** the signal check ends
- **THEN** it explains that the homing-trigger path remains unverified, including after a detected response
- **AND** an unsuccessful check instructs the operator not to apply more force or home/probe until the cause is understood
- **AND** normal homing and print-start behavior remain unchanged
