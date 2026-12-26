## MODIFIED Requirements

### Requirement: Closed-loop driver that doesn't answer
On a printer with QIDI's closed-loop X/Y motor drivers, Valve Oil's Klipper configuration SHALL say in `klippy.log` and the console, and as a printer warning until the driver answers, when a driver has reported no firmware version, or has been not ready or not connected, for 30 seconds. The Diagnostics check SHALL find the `klippy.log` line.

#### Scenario: Drivers answer after Klipper starts
- **WHEN** Klipper becomes ready and both drivers report their firmware version within a few seconds
- **THEN** nothing is said and no printer warning is raised

#### Scenario: A driver never answers
- **WHEN** the Y driver still reports no firmware version 30 seconds after Klipper is ready
- **THEN** `klippy.log` and the console get one line naming Y, and the printer warnings name Y until it answers
- **AND** once it answers, `klippy.log` and the console say so and the warning is gone

#### Scenario: A driver stops answering later
- **WHEN** a driver that answered shows as not ready or not connected for 30 seconds
- **THEN** it is said the same way, counted from when it first showed so

#### Scenario: A driver's firmware is being updated
- **WHEN** a driver reports no firmware version while its firmware update runs
- **THEN** nothing is said
