## MODIFIED Requirements

### Requirement: The correction applies only with a matching setup and a known angle
At startup and whenever the printer stands still, a motor SHALL be corrected only when its driver setup matches the profile's and its electrical angle is read from its driver at a standstill: the microstep counter on Trinamic drivers, the encoder and position error on closed-loop drivers. A mismatch SHALL switch that motor's correction off with a message, and a later match SHALL switch it back on. A driver resting between microsteps SHALL be corrected at its measured angle.

#### Scenario: Driver setup changed after calibration
- **WHEN** a motor's run current, microsteps, chopper, work mode or step filter differ from the profile's
- **THEN** that motor isn't corrected, the console and status say its setup changed since calibration, and recalibrating is suggested

#### Scenario: Homing lowers the motor current
- **WHEN** the printer's homing lowers the X/Y current or changes the drivers' chopper while it homes, and puts them back after
- **THEN** the correction doesn't switch off, and no setup change is reported
- **AND** a setup still changed once the printer is idle switches the correction off as above

#### Scenario: A closed-loop driver's current is written
- **WHEN** a closed-loop driver's run current is written, as the driver is set up or for `SET_OPERATING_CURRENT`
- **THEN** the run current compared with the profile, and saved by a calibration, is the one the driver has after the write
- **AND** no setup change is reported before the driver is set up, and a running print isn't held up to read the driver

#### Scenario: Closed-loop driver doesn't answer with its settings
- **WHEN** a closed-loop driver doesn't answer when its settings are read
- **THEN** that motor isn't corrected, the status says why, and a running print carries on
- **AND** the driver is asked again at the next home, motor enable or phase correction command, not over and over at idle

#### Scenario: Driver rests between microsteps
- **WHEN** a driver's microstep counter rests between whole microsteps and Klipper's own phase tracking rounds it differently after a home
- **THEN** the motor stays corrected, using the angle its counter reports

#### Scenario: A home's read is a microstep off
- **WHEN** the counter read where an endstop stopped the motor is up to a microstep off the steps sent, and the first read after the motor moves again follows the steps
- **THEN** the motor stays corrected, at the angle from the read after the move
- **AND** if the printer homes and then probes before standing idle, that read is taken at a standstill before the probing move

#### Scenario: Closed-loop driver re-seeds its angle
- **WHEN** a closed-loop motor is disabled and enabled, homed, its position error is reset, or Klipper starts
- **THEN** its angle is read again at the next standstill before it is corrected

#### Scenario: Closed-loop angle reads don't agree
- **WHEN** a closed-loop driver's repeated angle reads at a standstill don't agree, or fall between the angles its step input can take
- **THEN** that motor isn't corrected until a later read succeeds, and the status says its angle couldn't be read
- **AND** reading an angle never shuts Klipper down
