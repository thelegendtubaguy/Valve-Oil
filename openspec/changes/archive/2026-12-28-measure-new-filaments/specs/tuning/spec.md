# Spec Delta

## MODIFIED Requirements

### Requirement: Measuring a filament is safe and leaves the printer as it was
A measurement SHALL extrude only at the waste chute, home only X and Y, never move Z, leave the bed and chamber heaters alone, and stop raising the flow at the force limit on the nozzle. One the operator starts SHALL be refused while a print runs or is paused, while filament dries on the bed, and when the printer doesn't know which filament is loaded.

#### Scenario: Measurement stopped or failed
- **WHEN** the operator stops a measurement, the extruder slips at low flows, or the load cell stops answering
- **THEN** both UIs say why, an earlier result stays, and the nozzle heater is off with the speed limits, pressure advance, and G-code state as they were

#### Scenario: Measurement during a print
- **WHEN** a measurement a print makes ends, however it ends
- **THEN** the toolhead is at the chute at the height it had, and the nozzle's target, the part fan, the speed limits, the print file's pressure advance, and the G-code state are as they were

#### Scenario: The force limit ends a max flow measurement
- **WHEN** the filament presses as hard as allowed while the hotend still keeps up
- **THEN** the result is the highest flow that held, marked as at least that much

## ADDED Requirements

### Requirement: Prints measure new filaments
With `vo_measure_new_filaments` on, a print with Valve Oil's start G-code SHALL measure what is missing of a filament's pressure advance and max flow when it first loads it: the first filament at print start, and each other one at the print's first change to it, before the print goes on. It SHALL use the nozzle temperature the print file has for that filament, and the rest of the print SHALL use the results. The setting SHALL be off until the operator turns it on, in either UI.

#### Scenario: Print with two new filaments
- **WHEN** a print starts on a filament nobody measured and later changes to another one
- **THEN** the first is measured before the nozzle is cleaned and the bed is probed, and the second at the chute after it loads and before the slicer's flush
- **AND** later changes to either measure nothing

#### Scenario: One measurement missing
- **WHEN** the filament has a pressure advance but no max flow
- **THEN** only the max flow is measured

#### Scenario: File sliced before the setting existed
- **WHEN** a file sliced earlier with Valve Oil's start G-code prints with the setting on
- **THEN** its filaments are measured like any other's

### Requirement: Filaments a print leaves unmeasured
A print SHALL NOT measure a Generic filament, a slot whose filament isn't in the library, or the slot a runout moves to. It SHALL measure nothing with QIDI's start G-code, after a power-loss resume or a Klipper restart during the print, in a slicer's pressure advance or max flow test, or on a printer that can't measure.

#### Scenario: Generic filament
- **WHEN** a print uses a slot set to a Generic filament with the setting on
- **THEN** it prints with the print file's values without waiting

#### Scenario: Slicer's test
- **WHEN** a slicer's pressure advance or max flow test starts with an unmeasured filament and the setting on
- **THEN** nothing is measured

### Requirement: Measuring during a print never fails it
A measurement a print makes that fails SHALL leave the print going on with the print file's values, and the console SHALL say why. The printer SHALL NOT try that measurement of that filament again by itself until the operator measures the filament or removes what was measured of it.

#### Scenario: The filament can't be measured
- **WHEN** the extruder slips during a print's measurement
- **THEN** the print goes on, and the next print with that filament doesn't try again

### Requirement: A print's measurement can be ended
Both UIs SHALL show a print's measurement on the running print, with the filament and a way to skip it. A skip, a pause, a cancel, and the filament running out SHALL each end it at once and save nothing, and SHALL NOT count as a failed measurement.

#### Scenario: Skipped
- **WHEN** the operator skips the measurement
- **THEN** the print goes on with the print file's values and measures nothing more of that filament, and the next print with it does

#### Scenario: Paused at a filament change
- **WHEN** the operator pauses the print during a measurement
- **THEN** the measurement ends, the print pauses, and resuming carries on with the change

#### Scenario: Cancelled
- **WHEN** the operator cancels the print during a measurement
- **THEN** the measurement ends and the cancel runs as at any other point of the print
