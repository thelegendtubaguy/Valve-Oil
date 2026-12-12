## ADDED Requirements

### Requirement: Q2 motion follows its own hardware
On the Q2, Valve Oil's macros SHALL use QIDI's Q2 homing sequence, positions, cutter, wiper, scrape, and waste-chute moves under the same macro names as on the other printers, at QIDI's Q2 speeds and accelerations except in the common moves, which keep their own speeds up to QIDI's fastest Q2 travel speed, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Q2 homing keeps QIDI's sequence without staging moves
- **WHEN** X or Y homes on a Q2
- **THEN** X and Y don't move before they home, and a full or X/Y home homes Y, then X, then Y again, as QIDI's Q2 does
- **AND** both X/Y drivers use QIDI's 0.9 A homing current during each home, `run_current` is restored afterwards, and each axis backs off 10 mm as QIDI's Q2 macros do
- **AND** a full home first lowers the bed 5 mm and waits 2 seconds, as QIDI's does
- **AND** an axis a full home has given a made-up position counts as unhomed until a home finds it, so X alone homes Y first while Y's position is made up, and Z alone is a full home while X's or Y's is, and a lazy home (`G28 O`, as before the cut and the move to the chute, QIDI's names included) homes it again; a lazy home left with Z and one of X and Y is a full home

#### Scenario: Q2 cut keeps QIDI's presses
- **WHEN** the filament is cut on a Q2, by QIDI's tool change and unload or by Valve Oil's macros
- **THEN** the toolhead homes only X and Y if they aren't homed, presses the front-left cutter twice with QIDI's 1 second holds, and makes no extruder move

#### Scenario: Q2 touchscreen load leaves Z alone
- **WHEN** QIDI's touchscreen loads (`M604`) filament on a Q2, with Z not homed after a print
- **THEN** only X and Y are homed, and Z stays unhomed
- **AND** the load heats, pushes, and purges at the chute as QIDI's Q2 load does

#### Scenario: Q2 stock-named cut and chute moves set absolute positioning
- **WHEN** the stock-named cutter macro `CUT_FILAMENT_1` or chute macro `MOVE_TO_TRASH` runs on a Q2
- **THEN** it switches to absolute positioning before its moves and leaves absolute positioning set for its caller
- **AND** it otherwise leaves the same modal state as stock

#### Scenario: Q2 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, scrape, park, or print-start moves run on a Q2
- **THEN** they use QIDI's Q2 coordinates, all inside its configured X −1–275 and Y −1–295 travel

#### Scenario: Q2 rear moves stay inside QIDI's chute range
- **WHEN** a Valve Oil macro or a project Q2 slicer pack moves the toolhead behind Y 270 on a Q2
- **THEN** the toolhead stays between X 85 and X 180, and behind Y 283 no further right than X 141.5, just past QIDI's scrape arcs, which reach X 141.2

#### Scenario: Q2 Z tilt starts from QIDI's first Z tilt point
- **WHEN** Valve Oil's Box print start or the bed soak test moves the toolhead for Z tilt on a Q2
- **THEN** it moves to X 10 Y 137, QIDI's first Z tilt point

#### Scenario: Q2 mainboard fan runs with the X/Y motors
- **WHEN** any X, Y, or Z motor is on on a Q2
- **THEN** the mainboard fan runs, where QIDI ran it only with the Z motors

#### Scenario: Q2 speed and homing values stay at QIDI's
- **WHEN** install or update runs on a Q2
- **THEN** `max_velocity` stays QIDI's 600 mm/s, and X/Y homing speeds and Z homing retract keep the Q2's own values

#### Scenario: Q2 probing travel runs at the measured speed
- **WHEN** install or update runs on a Q2
- **THEN** a Z tilt `speed` of QIDI's 150 and a bed mesh `speed` of QIDI's 100 become 500
- **AND** another `speed` above 500 in either is lowered to 500, and a lower one is kept
- **AND** uninstall puts back the values it changed, while they are still 500

#### Scenario: Q2 X/Y moves run no faster than QIDI's Q2 travel
- **WHEN** a Valve Oil macro, the bed soak test, or a project Q2 slicer pack moves X or Y on a Q2
- **THEN** no move's feed rate is above the fastest X/Y travel in QIDI's Q2 macros, 500 mm/s in its `PRINT_START`
- **AND** the travel to the Z tilt wait of a Box print start or the bed soak test runs at that 500 mm/s, where the other printers' macros ask for 565 mm/s
- **AND** the travel to the Z-home point before every Z home runs at QIDI's speed for it in its Q2 `homing_override`, 130 mm/s

#### Scenario: Q2 slicer start follows its contract
- **WHEN** a print sliced with the project's Q2 OrcaSlicer or QIDI Studio pack starts
- **THEN** its start path follows the Q2 start-print contract, with no `M1006` nozzle-temperature Z compensation, which the Q2 lacks
- **AND** print start clears the resume temperature `RESUME_PRINT` kept from an earlier pause
- **AND** the prime line and every pack move keep out of the front-left corner QIDI's Q2 slicer profile keeps clear for the cutter

### Requirement: Paused state and resume temperature follow stock PAUSE
Valve Oil's cancel of a paused print SHALL restore the G-code state named by the printer profile's `pause_state`, or `_KM_PAUSE_OVERRIDE_STATE` when the profile sets none. Valve Oil's resume of a paused Box print SHALL heat the nozzle in the chute to `RESUME_PRINT`'s `saved_extruder_temp`, or to its `etemp` where the firmware's `RESUME_PRINT` keeps the paused temperature there.

#### Scenario: Cancelling a paused print on a Q2
- **WHEN** a paused print is cancelled on a Q2
- **THEN** the G-code state QIDI's Q2 `PAUSE` saved as `PAUSE` is restored

#### Scenario: Resuming a Box print on firmware that keeps `etemp`
- **WHEN** a paused Box print resumes and `RESUME_PRINT` holds its paused temperature in `etemp`
- **THEN** the nozzle heats to that temperature in the chute before QIDI's Box resume cuts

#### Scenario: Pausing a Q2 print fed from the Box
- **WHEN** a Q2 print pauses while a Box slot feeds the extruder
- **THEN** every step of QIDI's Q2 `PAUSE` runs except the one that disables the Box feeder under a name Klipper does not know
- **AND** while a stopped home's made-up position stands, the lift and the park to QIDI's clear position are skipped, and the moves to the chute are absolute
- **AND** the pause raises no error

#### Scenario: Travelling away from the Q2 waste chute
- **WHEN** a print start, a lone X or Z home, or the bed soak test travels on a Q2 whose toolhead is behind the bed
- **THEN** the toolhead first moves straight forward to the bed's rear edge, Y270
- **AND** a lone X or Z home on another printer is unchanged

### Requirement: Chamber heating stays within the printer's cap
Where a printer profile sets `chamber_max_temp`, Valve Oil's chamber wait, the staggered start, and the bed soak test SHALL lower a higher chamber target to it, and the chamber wait SHALL wait for at most 3 °C below it. Printers without the value SHALL behave as before.

#### Scenario: A chamber target above the Q2's cap
- **WHEN** a print start or bed soak test asks a Q2 for a chamber above 65 °C
- **THEN** the chamber heats to 65 °C, as QIDI's Q2 `M141` does, and print start waits for no more than 62 °C

## MODIFIED Requirements

### Requirement: QIDI Box unload and eject with the nozzle cold
Valve Oil's configuration SHALL run `UNLOAD_FILAMENT_CONTROL` and `EJECT_FILAMENT_CONTROL` of a Box slot or the external spool without heating the hotend while no print is running or paused, with `COLD=1` or no `COLD`, when the vendor flow has only heat, cut, unload, and eject steps of the Box or the external spool; `COLD=0` SHALL leave them unchanged. Cold extruder retracts SHALL pass as during a cold cut, and extrusion below `min_extrude_temp` SHALL still be refused.

#### Scenario: A cold unload or eject
- **WHEN** a Box slot's unload or eject runs with `COLD=1` or no `COLD`, no print is running or paused, and the nozzle is below `min_extrude_temp`
- **THEN** the vendor flow parks, cuts, retracts, and unloads or ejects without any `M109`, and finishes with the hotend off and without the vendor's post-heat dwell and wipe
- **AND** afterwards extruder moves below `min_extrude_temp` are refused again

#### Scenario: QIDI's touchscreen unload
- **WHEN** QIDI's touchscreen unloads (`M603`) on any printer, with no print running or paused
- **THEN** it runs `UNLOAD_FILAMENT_CONTROL` of the external spool's slot 16, as Valve Oil UI and the VO screen do, which unloads the external spool or the loaded Box slot cold, drops the bed first, homes only X and Y, and ends at the chute
- **AND** QIDI's touchscreen gets the states and messages QIDI's `M603` sends, in QIDI's order, and none of the 250 °C heating, Z home, or wipe moves of QIDI's own `M603`

#### Scenario: A cold external spool unload
- **WHEN** the external spool's unload runs with `COLD=1` or no `COLD`, and no print is running or paused
- **THEN** the vendor flow parks, cuts, retracts, and wipes without any `M109`, and finishes with the hotend off

#### Scenario: Retrying a cold flow
- **WHEN** a cold flow pauses at a failed step and `FLOW_RETRY` runs
- **THEN** the step reruns cold, without heating

#### Scenario: A flow with other steps
- **WHEN** the vendor chooses a flow with steps other than heat, cut, unload, and eject, such as one that loads
- **THEN** the flow runs and heats as the vendor's does, and with `COLD=1` the console says why it heats

#### Scenario: A heated unload or eject
- **WHEN** an unload or eject runs with `COLD=0`, during a print, or without `vo_cold_cut`, and gives no `COLD=1`
- **THEN** the vendor flow runs and heats as the vendor's does

#### Scenario: Cold during a print
- **WHEN** `COLD=1` is given while a print is running or paused
- **THEN** the command refuses without moving, and the console says why

### Requirement: Filament cut with the nozzle cold
Valve Oil's configuration SHALL provide a console command that cuts the filament at the toolhead with Valve Oil's cutter sequence at any nozzle temperature, without changing the heater, and SHALL refuse it while a print is running or paused or a vendor Box task is running or paused. While the cut runs, Klipper's cold-extrusion check SHALL let extruder retracts through and SHALL still refuse extrusion below `min_extrude_temp`; outside the cut the check SHALL be unchanged.

#### Scenario: A cut with the nozzle cold
- **WHEN** the printer is idle and the nozzle is below `min_extrude_temp`
- **THEN** X and Y are homed first if either is not, then the cutter sequence runs, including the 4 mm extruder retract of a printer whose cutter sequence has one
- **AND** the acceleration and G-code state are restored afterwards, also when the cut ends with an error
- **AND** after the cut, extruder moves below `min_extrude_temp` are refused again

#### Scenario: Extrusion during a cold cut
- **WHEN** an extruder move that extrudes is queued during the cut with the nozzle below `min_extrude_temp`
- **THEN** it is refused as Klipper refuses cold extrusion

#### Scenario: A cut while the printer or Box is busy
- **WHEN** a print is running or paused, or a vendor Box task is running or paused at a failed step
- **THEN** the command refuses without moving, and the console says why


### Requirement: Sweeping resonance test
Valve Oil's configuration SHALL run upstream Klipper's sweeping resonance test for `SHAPER_CALIBRATE` and `TEST_RESONANCES` unless the saved variable `vo_resonance_sweep` is false or the command passes `SWEEPING_PERIOD=0`, in which case the vendor test SHALL run unchanged.

#### Scenario: Changed vendor Klipper
- **WHEN** the vendor resonance tester, junction calculation, `M204`, or calibration-data normalization differs from the original this was written for
- **THEN** the vendor test stays in place and `klippy.log` says which code differs

#### Scenario: Default calibration
- **WHEN** `SHAPER_CALIBRATE` runs with no sweeping parameters and `vo_resonance_sweep` absent or true
- **THEN** the vendor vibration sweep runs with a slow 400 mm/s² back-and-forth of 1.2 s period added, along the tested axis only
- **AND** each move starts at the speed the previous one was planned to end at, with junctions planned as upstream does, for that run only
- **AND** that run's calibration data fades out below 10 Hz instead of being zeroed below 5 Hz
- **AND** the console names the test and its `ACCEL_PER_HZ`, `SWEEPING_PERIOD`, and `SWEEPING_ACCEL`

#### Scenario: Sweeping off
- **WHEN** `vo_resonance_sweep` is false, or the command passes `SWEEPING_PERIOD=0`
- **THEN** the vendor test runs with its own moves and calibration data, at the command's `ACCEL_PER_HZ` when given

#### Scenario: Default test beyond the acceleration limit
- **WHEN** a sweeping test needs more acceleration than `max_accel` and its command sets none of `ACCEL_PER_HZ`, `SWEEPING_ACCEL`, and `FREQ_END`
- **THEN** it runs at the largest whole `ACCEL_PER_HZ` that fits within `max_accel`
- **AND** the console says what it was lowered from and to

#### Scenario: Requested test beyond the acceleration limit
- **WHEN** a sweeping test needs more acceleration than `max_accel` and its command sets `ACCEL_PER_HZ`, `SWEEPING_ACCEL`, or `FREQ_END`
- **THEN** the command fails before any move and before the accelerometer starts measuring

#### Scenario: Failed run
- **WHEN** a move fails during a sweeping run
- **THEN** later moves are planned with the vendor junction calculation

#### Scenario: Q2 input shaper calibration
- **WHEN** `SHAPER_CALIBRATE` runs on a Q2
- **THEN** QIDI's Q2 range of 20 to 150 Hz runs at an `ACCEL_PER_HZ` of 130 instead of QIDI's 150, sweeping or not, which a sweeping run fits within `max_accel` 20000
- **AND** the command's own parameters are passed on, and its `FREQ_START`, `FREQ_END`, or `ACCEL_PER_HZ` replaces the Q2's
- **AND** uninstall puts back QIDI's Q2 `SHAPER_CALIBRATE`
- **AND** after a stopped home, `SHAPER_CALIBRATE` fails with "Home X, Y and Z first." before any move, and so does `TEST_RESONANCES` where the sweeping test is installed
