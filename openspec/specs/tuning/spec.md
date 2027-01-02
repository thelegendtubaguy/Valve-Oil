# tuning Specification

## Purpose

Calibrations that measure the printer and tune it: Shake&Tune, phase correction, the live accelerometer, resonance
sweeps, a filament's pressure advance and max flow, and the Tune page.

## Requirements

### Requirement: A hand-installed Shake&Tune is removed
Install and update SHALL remove Shake&Tune that the operator installed by hand into QIDI's Klipper, after the config backup, because Valve Oil's own Shake&Tune replaces it. The removal SHALL take only what belongs to that install, and SHALL leave earlier Shake&Tune results in place. Uninstall SHALL NOT put it back.

#### Scenario: Install finds a hand install
- **WHEN** install or update finds `klippy/extras/shaketune` in QIDI's Klipper as a link into an upstream Shake&Tune checkout
- **THEN** the link, the checkout, Moonraker's update entry for it, links in the config folder into the checkout with the `[include]` lines that load them, and the operator's `[shaketune]` section are removed
- **AND** the install's summary lists what it removed, and Shake&Tune's commands run Valve Oil's tools after Klipper restarts

#### Scenario: Upstream is loaded again later
- **WHEN** the operator installs upstream Shake&Tune again after Valve Oil
- **THEN** Klipper starts, and Valve Oil's tools leave upstream's commands alone until the next install or update removes it

#### Scenario: Something else is at that path
- **WHEN** `klippy/extras/shaketune` is a regular file or folder, or a link that doesn't lead to an upstream Shake&Tune checkout
- **THEN** the install leaves it and everything else alone and says so in its summary

### Requirement: The accelerometer streams while someone watches
While Valve Oil UI shows the Motion tab on a printer with a `[resonance_tester]` section and an accelerometer, the accelerometer SHALL stream to it. The stream SHALL stop within 10 seconds after the last viewer leaves or loses its connection, including when Valve Oil's services stop.

#### Scenario: Operator opens Motion
- **WHEN** the operator opens Motion on an idle printer
- **THEN** several times a second, with no toolhead motion, Motion updates the spectrum of each axis and their sum, a waterfall of recent spectra, each axis's signal and level, and the strongest peaks with frequency, damping ratio and axis
- **AND** it shows the chip's sample rate and overflow count

#### Scenario: Last viewer leaves
- **WHEN** the only page showing Motion closes, or its network connection drops
- **THEN** the accelerometer stops measuring within 10 seconds

### Requirement: Live view never runs during a print or unattended
The live view SHALL NOT start while a print is printing or paused, and it SHALL stop when one starts. It SHALL start again within 10 seconds after the print ends while Motion stays open. A live view with no test or hold running SHALL pause after 10 minutes until the operator resumes it. Tests and holds SHALL keep running however the viewer behaves.

#### Scenario: A print starts while Motion is open
- **WHEN** a print starts while the live view streams
- **THEN** the stream stops, and Motion says the live view waits for the print to end

#### Scenario: A print ends while Motion is open
- **WHEN** a print ends, completes, or is cancelled while Motion waits for it
- **THEN** the stream starts again within 10 seconds

#### Scenario: Left open for a long time
- **WHEN** Motion has streamed for 10 minutes with no test or hold running
- **THEN** the stream pauses, and Motion offers to resume it

### Requirement: Tap test
Motion SHALL offer a tap test that needs no motion. After the operator starts it, the next knock on the toolhead SHALL be recorded until its ringing dies away. Motion then lists the resonances it rang at, each with its frequency, damping ratio and axis. A tap test SHALL end without a result if no knock comes within 15 seconds.

#### Scenario: Operator knocks the toolhead
- **WHEN** the operator starts a tap test and knocks the toolhead once
- **THEN** Motion lists each ringing resonance's frequency, damping ratio and axis, and the waterfall shows the ringing fade

#### Scenario: No knock
- **WHEN** no knock comes within 15 seconds of starting a tap test
- **THEN** the tap test ends and says it heard no knock

### Requirement: Holding one frequency
Motion SHALL let the operator shake the toolhead on X or Y at one frequency between 5 Hz and the configured maximum, at the resonance test's acceleration per Hz. A change of frequency or axis SHALL take effect within one second without stopping the motion. A hold SHALL need a homed printer and confirmation, and SHALL start by moving to the test point.

#### Scenario: Operator sweeps by hand
- **WHEN** the operator holds X at 30 Hz and drags the frequency slider to 45 Hz
- **THEN** the toolhead keeps shaking, follows the slider within a second, and the spectrum shows the peak growing near the resonance

#### Scenario: Hold refused
- **WHEN** the printer prints, is paused, isn't homed, or runs another tool
- **THEN** Motion shows the reason in place of Shake's controls, and nothing moves

### Requirement: A hold always ends
A hold SHALL stop when the operator stops it, after 2 minutes, or when Motion's last viewer leaves. Acceleration and input shaping SHALL then be what they were before the hold.

#### Scenario: Hold ends
- **WHEN** the operator presses Stop, 2 minutes pass, or the page closes
- **THEN** the toolhead stops within a second, and acceleration and input shaping are what they were before the hold

### Requirement: Live stream doesn't burden Klipper
While the accelerometer streams, Klipper's process SHALL hold no sample beyond the batch it is passing on, and SHALL drop a batch rather than wait when the receiver is slow. The stream SHALL add no work to Moonraker.

#### Scenario: A slow receiver
- **WHEN** Valve Oil's services stall for several seconds while the accelerometer streams
- **THEN** Klipper's memory doesn't grow, Klipper keeps serving requests, and the live view resumes with a gap

### Requirement: A viewer connects only while the stream can run
Motion SHALL hold no connection to the live stream while a print is printing or paused, or after the stream has paused for being left unattended until the operator resumes it or a test starts. A page that is hidden SHALL close its connection within 5 seconds, and at once while it holds a frequency.

#### Scenario: Motion open through a print
- **WHEN** a print starts while Motion is shown, and runs for an hour
- **THEN** Motion says the live view waits for the print to end, and holds no connection to the live stream until the print ends, when the stream comes back

#### Scenario: Left open after the pause
- **WHEN** the stream has paused after 10 minutes with no test
- **THEN** Motion holds no connection until the operator presses Resume, which streams again

### Requirement: Phase correction is available where it can work
Phase correction SHALL be available only with a configured accelerometer, on printers whose X and Y motors are driven in one of three ways:
- Trinamic drivers with a readable microstep counter.
- The Max 4's closed-loop drivers, in a setup whose angle read is known.
- The Smart 5's mainboard, on a firmware and microsteps whose angle read is known.

Elsewhere, its commands SHALL refuse without motion, and its status SHALL name the reason.

#### Scenario: Printer that can't use it
- **WHEN** the printer has no accelerometer, or its X or Y motor is driven in none of these ways, or a Max 4 closed-loop driver reports another firmware, work mode or step filter, or the Smart 5's mainboard another firmware or microsteps
- **THEN** every phase correction command fails before any motion with a message naming the reason
- **AND** the status reports phase correction as unavailable with that reason

### Requirement: Calibration measures and stores a profile
`VO_PHASE_CORRECTION_CALIBRATE` SHALL measure each corrected motor at constant speeds across the calibrated range, one motor at a time, with the accelerometer. It SHALL then save a profile of correction tables with the driver setup it was measured with, keep the previous profile for restoring, and switch the correction on. A calibration that yields no usable table for a motor SHALL leave that motor's previous profile and on/off state unchanged.

#### Scenario: Calibration completes
- **WHEN** the operator calibrates a homed, idle printer
- **THEN** the toolhead runs single-motor strokes through the calibration centre inside the printer's calibration area
- **AND** the profile and a calibration report are saved, the previous profile is kept, and the correction is on for each motor with a usable table

#### Scenario: Calibration can't start
- **WHEN** a print is running or paused, the axes aren't homed or a home stopped partway left made-up positions, the accelerometer is missing, or a motor's electrical angle can't be read
- **THEN** the command fails with a message naming what is missing, and the toolhead doesn't move

#### Scenario: Calibration is stopped or fails
- **WHEN** the operator stops a calibration, or a measurement fails partway through
- **THEN** the toolhead stops after the current stroke, acceleration and input shaping are back to what they were, the previous profile stays in use, and no partial profile is saved

### Requirement: Calibration saves only what measures better
Before saving, a calibration SHALL measure each motor with a new table without correction, with its previous tables if its driver setup hasn't changed since, and with the new ones. It SHALL save for each harmonic and direction the one that vibrated least, and SHALL replace the previous one only where another is clearly better. If nothing is better for any motor, it SHALL leave the profile and the on/off state unchanged.

#### Scenario: New calibration is no better than the last
- **WHEN** a motor is calibrated again with the same driver setup, and none of its new tables measures clearly better than the previous ones
- **THEN** its previous correction stays as it was, and the console and the report say so

#### Scenario: New calibration is better at some harmonics
- **WHEN** the new tables measure clearly better at some of a motor's harmonics and directions, and the previous ones at others
- **THEN** the saved profile has the new tables where they measured better and the previous ones elsewhere

#### Scenario: No correction measures best
- **WHEN** a harmonic vibrates clearly less without correction than with the previous and new tables
- **THEN** the saved profile has no correction for that harmonic and direction

### Requirement: Calibration moves stay inside the printer's calibration area
Calibration and verification strokes, and the moves to and from them, SHALL stay inside the axis limits minus a margin and inside the printer's calibration area, which excludes regions where the printer's rear limits narrow X. A speed whose stroke doesn't fit SHALL be skipped and reported, not shortened past its minimum length.

#### Scenario: Stroke would leave the area
- **WHEN** a requested speed's stroke can't fit inside the calibration area around the calibration centre
- **THEN** that speed isn't measured, and the report names it as skipped for lack of room

### Requirement: Verification compares the correction off and on
`VO_PHASE_CORRECTION_VERIFY` SHALL measure each corrected motor at a set of speeds with the correction off and on in randomised pairs, and report each motor's change in motor-harmonic vibration and in all vibration above 20 Hz, per speed and over the range, with confidence intervals. Verification SHALL NOT change the profile or the on/off state.

#### Scenario: Verification completes
- **WHEN** the operator verifies a calibrated, homed, idle printer
- **THEN** a verification report is saved, and the console shows each motor's overall change with its confidence interval
- **AND** the correction's on/off state is what it was before

### Requirement: The correction applies only with a matching setup and a known angle
At startup and whenever the printer stands still, a motor SHALL be corrected only when its driver setup matches the profile's and its electrical angle was read at a standstill: the microstep counter on Trinamic drivers, the encoder and position error on closed-loop drivers, the step count on the Smart 5's mainboard. A mismatch SHALL switch that motor's correction off with a message, and a later match SHALL switch it back on.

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

#### Scenario: Smart 5 mainboard restarts
- **WHEN** the Smart 5's mainboard restarts, and its step count with it
- **THEN** its motors are corrected from the first home after, with the saved profile and no new measurement

#### Scenario: Closed-loop driver re-seeds its angle
- **WHEN** a closed-loop motor is disabled and enabled, homed, its position error is reset, or Klipper starts
- **THEN** its angle is read again at the next standstill before it is corrected

#### Scenario: Closed-loop angle reads don't agree
- **WHEN** a closed-loop driver's repeated angle reads at a standstill don't agree, or fall between the angles its step input can take
- **THEN** that motor isn't corrected until a later read succeeds, and the status says its angle couldn't be read
- **AND** reading an angle never shuts Klipper down

### Requirement: Homing, probing and slow moves are never corrected
The correction SHALL shift no step of a homing or probing move, SHALL be zero at standstill, and SHALL fade in only above a low motor speed. With the correction off, or for a motor without a usable table, step output SHALL be identical to Valve Oil's Klipper without phase correction.

#### Scenario: Homing with the correction on
- **WHEN** the printer homes or probes while the correction is on
- **THEN** those moves' steps are the same as with the correction off

#### Scenario: Correction off
- **WHEN** the correction is off
- **THEN** the printer's step output is the same as without phase correction

### Requirement: Only the on/off switch runs during a print
`VO_PHASE_CORRECTION_RESTORE`, calibration and verification SHALL be refused while a print is running or paused. `VO_PHASE_CORRECTION_ENABLE` and `_DISABLE` SHALL also run from a print's G-code, so a test print can compare the correction off and on. Each SHALL wait for the toolhead to stop, then switch and read the drivers' counters at that standstill as it does at idle. The on/off choice SHALL persist across restarts.

#### Scenario: Operator restores or measures during a print
- **WHEN** the operator restores the previous profile, calibrates or verifies while a print is running or paused
- **THEN** the command fails with a message, and the correction stays as it was

#### Scenario: A print switches the correction
- **WHEN** a print's G-code runs `VO_PHASE_CORRECTION_DISABLE` or `VO_PHASE_CORRECTION_ENABLE` at a layer change
- **THEN** the toolhead stops, the correction switches, and the print goes on with the next move
- **AND** a counter that disagrees with the steps sent leaves that motor uncorrected until the next home

#### Scenario: Restart keeps the choice
- **WHEN** the operator switched the correction off and Klipper restarts
- **THEN** the correction stays off until the operator switches it on

### Requirement: Phase correction measurement and analysis don't burden Klipper
While calibrating or verifying, Klipper's process SHALL hold no accelerometer sample beyond the batches waiting for the disk, at most 2 seconds of them, SHALL write them outside its main loop, and SHALL load no numeric library for the analysis. The analysis SHALL run in a separate low-priority process, and Klipper SHALL keep serving other requests while it waits.

#### Scenario: Long calibration
- **WHEN** a calibration records for many minutes
- **THEN** Klipper's memory doesn't grow with the samples recorded, and its main loop isn't held by the analysis

### Requirement: Phase correction in Valve Oil UI
Tune → Motion SHALL list Phase correction as a tool when it is configured and the printer's X and Y motors are driven in one of the three ways it can use. Selected, it SHALL show each motor's correction state and why a motor isn't corrected, switch the correction on and off, start calibration and verification after a confirmation naming the moves and duration, stop a running measurement, and restore the previous profile. Its actions SHALL be disabled while the printer prints or is busy.

#### Scenario: Operator calibrates from Motion
- **WHEN** the operator starts a calibration from Phase correction and confirms
- **THEN** Motion selects Phase correction, its row shows the progress, and Motion's main area shows live progress, the motor, speed and direction being measured, and the vibration measured so far
- **AND** when it ends, the new calibration report shows in its place, and the row says the correction is on

#### Scenario: Unavailable printer
- **WHEN** phase correction is unavailable on a printer whose X and Y drivers it can use, such as without an accelerometer
- **THEN** Phase correction shows the reason and offers no action

#### Scenario: Printer without drivers it can use
- **WHEN** the printer's X or Y motor is driven in none of these ways
- **THEN** Tune → Motion doesn't list Phase correction

### Requirement: Past phase correction reports
Phase correction SHALL list past calibration and verification reports newest first, with open, download and delete, and SHALL show the opened report, or the newest, in Motion's main area.

#### Scenario: Operator deletes a report
- **WHEN** the operator deletes a report and confirms
- **THEN** the report is removed from the list and from `config/vo_phase_correction/`, and the profile is untouched

### Requirement: Phase correction charts are drawn from report data
Valve Oil UI SHALL draw every phase correction chart from the saved reports and profile, with no images generated on the printer. Each chart SHALL have a one-line plain-language caption, follow the light and dark themes, distinguish before and after or off and on without relying on colour alone, and skip animation when the browser asks for reduced motion.

#### Scenario: Operator opens a calibration report
- **WHEN** the operator opens a calibration report
- **THEN** Motion shows per motor the headline expected reduction, the vibration by harmonic, direction and speed before and after, each harmonic's vibration by speed before and after, and the stored correction by speed and direction

#### Scenario: Operator opens a verification report
- **WHEN** the operator opens a verification report
- **THEN** Motion shows per motor the headline vibration removed, motor-harmonic vibration by speed off and on, the change per speed with confidence intervals for motor harmonics and for all vibration above 20 Hz, the off and on spectra at a chosen speed with the motor harmonics marked, and the off/on change over speed and frequency

#### Scenario: Operator explores how the correction works
- **WHEN** the operator opens the explanation view on a calibrated printer
- **THEN** Motion shows, from the profile, the motor's ripple over one electrical cycle and the correction applied against it, at a motor speed the operator picks, without moving the printer

### Requirement: Closed-loop drivers are corrected at the harmonics that stay put
On the Max 4's closed-loop drivers, calibration, verification and the correction SHALL cover the second and fourth harmonics only. Their first harmonic changes with each driver boot and drifts as the printer warms, so a saved correction can't follow it. A profile SHALL stay valid across Klipper restarts and power cycles without a new measurement.

#### Scenario: Max 4 calibration completes
- **WHEN** the operator calibrates a homed, idle Max 4
- **THEN** each motor is measured and corrected at its second and fourth harmonics, and the profile is saved and switched on as on other printers

#### Scenario: After a power cycle
- **WHEN** the Max 4 is switched off and on after calibration
- **THEN** the correction applies after the first home, with no measurement

### Requirement: Sweeping resonance test
Valve Oil's configuration SHALL run upstream Klipper's sweeping resonance test for `SHAPER_CALIBRATE` and `TEST_RESONANCES` unless the saved variable `vo_resonance_sweep` is false or the command passes `SWEEPING_PERIOD=0`, in which case the test SHALL run without the sweep, as QIDI's does.

#### Scenario: Default calibration
- **WHEN** `SHAPER_CALIBRATE` runs with no sweeping parameters and `vo_resonance_sweep` absent or true
- **THEN** QIDI's vibration test runs with a slow 400 mm/s² back-and-forth of 1.2 s period added, along the tested axis only
- **AND** each move starts at the speed the previous one was planned to end at, with junctions planned as upstream does
- **AND** the calibration data fades out below 10 Hz instead of being zeroed below 5 Hz
- **AND** the console names the test and its `ACCEL_PER_HZ`, `SWEEPING_PERIOD`, and `SWEEPING_ACCEL`

#### Scenario: Sweeping off
- **WHEN** `vo_resonance_sweep` is false, or the command passes `SWEEPING_PERIOD=0`
- **THEN** the test shakes the toolhead about the test point without the sweep, at the command's `ACCEL_PER_HZ` when given, and the console names it and its `ACCEL_PER_HZ`

#### Scenario: Default test beyond the acceleration limit
- **WHEN** a sweeping test needs more acceleration than `max_accel` and its command sets none of `ACCEL_PER_HZ`, `SWEEPING_ACCEL`, and `FREQ_END`
- **THEN** it runs at the largest whole `ACCEL_PER_HZ` that fits within `max_accel`
- **AND** the console says what it was lowered from and to

#### Scenario: Requested test beyond the acceleration limit
- **WHEN** a sweeping test needs more acceleration than `max_accel` and its command sets `ACCEL_PER_HZ`, `SWEEPING_ACCEL`, or `FREQ_END`
- **THEN** the command fails before any move and before the accelerometer starts measuring

#### Scenario: Q2 input shaper calibration
- **WHEN** `SHAPER_CALIBRATE` runs on a Q2
- **THEN** QIDI's Q2 range of 20 to 150 Hz runs at an `ACCEL_PER_HZ` of 130 instead of QIDI's 150, sweeping or not, which a sweeping run fits within `max_accel` 20000
- **AND** the command's own parameters are passed on, and its `FREQ_START`, `FREQ_END`, or `ACCEL_PER_HZ` replaces the Q2's
- **AND** uninstall puts back QIDI's Q2 `SHAPER_CALIBRATE`
- **AND** after a stopped home, `SHAPER_CALIBRATE` fails with "Home X, Y and Z first." before any move, and so does `TEST_RESONANCES`

### Requirement: Klipper's own calibration doesn't burden Klipper
`SHAPER_CALIBRATE` and `TEST_RESONANCES` SHALL write each accelerometer batch to a file as it arrives, keep no samples in Klipper, and have a low-priority process of its own work out the results. They SHALL recommend the shapers and frequencies Klipper's own `shaper_calibrate.py` gives for the same recording, with its console lines and files.

#### Scenario: Calibration completes
- **WHEN** `SHAPER_CALIBRATE` has measured its axes
- **THEN** for each axis the console lists every shaper's fit and the recommended one, Klipper uses it at once, `SAVE_CONFIG` saves it, and `/tmp/calibration_data_<axis>_<name>.csv` holds the spectrum and each shaper's response at each row's frequency

#### Scenario: Resonance test's outputs
- **WHEN** `TEST_RESONANCES` runs with `OUTPUT` naming `resonances`, `raw_data`, or both
- **THEN** each is written to `/tmp`, under the name and in the format Klipper gives it, by the time the command ends

#### Scenario: The analysis program is missing
- **WHEN** either command runs and Valve Oil's program isn't on the printer
- **THEN** the command fails before the toolhead moves and says to install Valve Oil again

#### Scenario: The recording or the analysis fails
- **WHEN** the accelerometer sends no data, the disk fails, or the analysis fails or doesn't finish in 10 minutes
- **THEN** the command fails with the reason, Klipper keeps running, and the axis keeps the shaper it had

### Requirement: Shake&Tune's tools run in Valve Oil
Valve Oil SHALL provide Shake&Tune's five tools under their upstream command names and parameters: input shaper per axis, belt comparison, vibrations profile, accelerometer axes map, and holding one excitation frequency. A tool SHALL refuse to start, before any motion, when the printer lacks what it needs. A tool SHALL never set the toolhead's acceleration to zero.

#### Scenario: A tool runs and reports
- **WHEN** the operator runs one of the tools from the console, a macro or Valve Oil UI on a homed printer
- **THEN** the toolhead makes the tool's moves while the accelerometer records
- **AND** once the analysis finishes, the console reports the result: the recommended shapers and damping ratio, the belts' similarity and mechanical health, the vibrations' best speeds, the axes map, or the end of the excitation
- **AND** the result is saved for Valve Oil UI

#### Scenario: A tool can't run
- **WHEN** a `[resonance_tester]` section, an accelerometer for the measured axes, homed axes, or supported kinematics are missing, or a parameter is outside its range
- **THEN** the command fails with a message naming what is missing, and the toolhead doesn't move

#### Scenario: A test ends or is interrupted
- **WHEN** a test ends normally, or a measurement fails or Klipper reports an error partway through
- **THEN** acceleration, minimum cruise ratio, square corner velocity and input shaping are back to what they were before it started, and the accelerometer has stopped recording
- **AND** a failed test saves no partial result

### Requirement: Shake&Tune measurement and analysis don't burden Klipper
While a tool records, Klipper's process SHALL hold no accelerometer sample beyond the batches waiting for the disk, at most 2 seconds of them, and SHALL write them outside its main loop. The analysis SHALL run in a separate low-priority process that loads nothing into Klipper. Klipper SHALL keep serving other requests while it waits, up to the configured timeout.

#### Scenario: A long recording
- **WHEN** a test records for minutes, as a vibrations profile or a belt comparison does
- **THEN** Klipper's memory doesn't grow with the samples recorded

#### Scenario: The disk fails mid-recording
- **WHEN** writing the recording fails, such as on a full disk
- **THEN** the test fails when it ends with the write's error, and the recording is deleted

#### Scenario: The analysis fails or times out
- **WHEN** the analysis exits with an error or exceeds the timeout
- **THEN** the command fails with the analysis's message, or with the timeout, and the raw recording is deleted unless the operator asked to keep raw data

### Requirement: Shake&Tune results
Each tool run SHALL save one result per measured axis or test in `config/vo_shaketune/<tool>/`, holding the test's parameters and everything Valve Oil UI draws. The analysis SHALL reproduce upstream Shake&Tune's numbers for the same recording, except where `docs/tools.md` lists a correction. Damping ratios SHALL come from the half-power points of the power spectrum. A result SHALL report a case it can't decide in words, never as an error or a guess.

#### Scenario: Results accumulate
- **WHEN** a tool has saved more results than `number_of_results_to_keep`
- **THEN** the oldest of that tool's results are deleted, and other tools' results are untouched

#### Scenario: One belt much stronger than the other
- **WHEN** a belt comparison finds one belt at least 25% stronger than the other across 30 Hz or more of the swept range
- **THEN** the mechanical health is lowered, and the result names the stronger belt, the ratio and the range

#### Scenario: Best shaper at the top of the range
- **WHEN** the recommended shaper's frequency is the highest the search tried
- **THEN** the result warns that the resonance may be higher, and the search covered the whole tested range, above 150 Hz if tested

#### Scenario: Resonance past the end of the test
- **WHEN** an input shaper test ends before its strongest resonance has fallen again
- **THEN** the result warns that the resonance may be higher, and reads no damping ratio from it

#### Scenario: A few readings lost
- **WHEN** a recording lost at most 5% of the accelerometer's readings, with no more than 0.2 seconds lost in a row
- **THEN** the lost readings are filled in, and the result says how many there were

#### Scenario: Unreliable recording
- **WHEN** a recording lost more than that, or the accelerometer stopped measuring partway
- **THEN** the result warns that it isn't reliable, and an input shaper result recommends no shaper
- **AND** a vibrations profile leaves out only the speeds it happened at, and names them

#### Scenario: Axes map can't decide
- **WHEN** two measured directions match the same chip axis, or every move looks like noise
- **THEN** the result says it can't determine the map, or that no motion was seen, and suggests no `axes_map`

#### Scenario: Vibrations profile has no good range
- **WHEN** a vibrations profile finds no speed range to recommend
- **THEN** the result says so, and still shows the measured energy

### Requirement: Input shaper calibration uses and saves its shapers
After `AXES_SHAPER_CALIBRATION` analyzes, each measured axis SHALL use its low vibrations shaper, or its best one where the analysis gives no performance choice, with the measured damping ratio, saved to `printer.cfg` without restarting Klipper. `VO_SHAKETUNE_APPLY` with `SAVE=1` SHALL save the same way. `vo_shaketune`'s status SHALL name the shaper type, frequency and damping ratio each of X and Y uses now.

#### Scenario: Calibration ends
- **WHEN** an input shaper calibration of X and Y ends with a recommendation for each axis
- **THEN** each axis uses its low vibrations shaper at once, `printer.cfg` holds both, and Klipper doesn't restart

#### Scenario: No recommendation for an axis
- **WHEN** the analysis recommends no shaper for an axis
- **THEN** that axis keeps its shaper, and the console names the axis

#### Scenario: Calibration without applying
- **WHEN** `AXES_SHAPER_CALIBRATION` runs with `APPLY=0`
- **THEN** the shapers stay as they were

#### Scenario: Klipper can't save without restarting
- **WHEN** a shaper is used where Klipper has no way to save without restarting
- **THEN** the shaper is in use and left for `SAVE_CONFIG`, and the console says so

### Requirement: Shake&Tune in Valve Oil UI
Tune → Motion SHALL show Shake&Tune's tools on printers with a `[resonance_tester]` section. Each tool's row SHALL show its last result, and the input shaper's row the shapers in use. Selecting a tool SHALL show its Run, its options closed under Advanced, its saved values and its past runs newest first, with open, download and delete. Running SHALL need a confirmation naming the moves. Starting SHALL be disabled while the printer prints or is busy.

#### Scenario: Past input shaper runs
- **WHEN** an input shaper calibration measured both axes
- **THEN** its two results list as one run naming X and Y

#### Scenario: Input shaper run
- **WHEN** an input shaper run is shown
- **THEN** Motion leads with the shaper each axis uses and whether it's saved, says whether the printer uses this run's shapers, and marks for each axis which of its recommended shapers is in use

#### Scenario: Choosing the other recommended shaper
- **WHEN** the operator presses Use on an axis's recommended shaper that isn't in use
- **THEN** Klipper uses that shaper type, frequency and damping ratio for the axis at once and saves it to `printer.cfg` without restarting
- **AND** Motion shows it in use in place of its Use button

### Requirement: Motion shows a tool's result where the live view was
The live accelerometer view SHALL show on Live and while a tool runs or a frequency is held, with the tool's progress over it. A selected tool SHALL otherwise show its opened run, or its newest, in the live view's place, and say what to do when it has none.

#### Scenario: Operator runs a belt comparison from the card
- **WHEN** the operator starts a belt comparison from Motion and confirms
- **THEN** the command runs, Motion shows the live view with its progress, and when it ends the new result replaces the live view with its charts

#### Scenario: A sweep draws as it runs
- **WHEN** the input shaper or belt comparison sweeps
- **THEN** the live spectrum shows the frequency being swept and the response measured so far, and the waterfall shows the sweep

#### Scenario: A stepped test shows its step
- **WHEN** a vibrations profile or axes map runs
- **THEN** Motion shows which speed and angle, or which move, is being measured, and how many remain

#### Scenario: Opening a result
- **WHEN** the operator opens a result
- **THEN** Motion draws the tool's charts where the live view was:
  - input shaper: the spectra with each shaper's response, the peaks, the damping ratio and the recommended shapers
  - belts: both belts' spectra with paired peaks, the similarity and the mechanical health
  - vibrations: energy by speed and angle, and the motor resonance
  - axes map: the detected `axes_map` with each axis's error
  - excitation: the spectrogram
- **AND** any warning the analysis gave is shown with the result

### Requirement: Homing status does not claim printer readiness

Tune's header SHALL show, on every tab, whether coordinates are homed without claiming that the printer is ready for calibration. It SHALL retain the homing prerequisite hint when axes are not fully homed and keep homing disabled while the printer is busy.

#### Scenario: Homed printer is printing or paused

- **WHEN** all axes are homed and a print is running or paused
- **THEN** the header shows the homed status without a readiness message
- **AND** the homing action is disabled

#### Scenario: Idle printer with or without homed coordinates

- **WHEN** an idle printer's axes change from not fully homed to fully homed
- **THEN** the prerequisite hint is shown only before all axes are homed
- **AND** the existing homing action remains available without a generic readiness message

### Requirement: Russian calibration labels describe their effects

Russian labels SHALL describe the bed-soak option as completing the test when bed geometry stabilizes and the wireframe option as showing mesh lines. Relabeling SHALL preserve their settings, commands, and existing behavior.

#### Scenario: Operator reads bed-soak and mesh controls

- **WHEN** the operator opens bed-soak setup or the 3D bed mesh in Russian
- **THEN** the controls read "Завершить тест, когда геометрия стола стабилизируется" and "Показать линии сетки", respectively
- **AND** each complete label remains visible within its control area

### Requirement: Pending configuration notice separates heading and action

The pending-save notice SHALL give its heading a full-width row above the change description and save action. Its Russian heading SHALL read "Несохранённые изменения". Its description SHALL name what is not yet saved to printer.cfg, or, with nothing listed, say that the last save couldn't be confirmed. All content SHALL remain contained at narrow widths, preserving pending-item filtering, save confirmation and print-state safeguards.

#### Scenario: Pending changes during printing or pause

- **WHEN** pending configuration changes are shown while a print is running or paused
- **THEN** the heading occupies its own full-width row
- **AND** the description and disabled save button appear below without overlapping the heading or exceeding the notice

#### Scenario: Operator requests saving while idle

- **WHEN** the printer is idle and the operator activates the notice's save button
- **THEN** the existing confirmation explains the configuration write and restart
- **AND** dismissing it sends no save command

### Requirement: Tune groups calibrations by what they measure
Tune SHALL show Full calibration first where its commands exist, then Bed, Probe, Motion and Skew. Bed holds mesh, soak, Z tilt and screws; Probe holds accuracy (charting each sample against the median), the load-cell check and endstops; Motion holds accelerometer tools; Skew holds skew profiles. Probe's factory Z offset calibration SHALL NOT appear. A tab or tool SHALL appear only where supported. Old Calibrate and bed soak links SHALL open Probe and Bed, respectively.

#### Scenario: Operator opens Tune
- **WHEN** the operator opens Tune on a printer with Shake&Tune, a probe, a bed mesh and a `[resonance_tester]` section
- **THEN** Tune shows Full calibration first, followed by Bed, Probe, Motion and Skew, and preserves each individual tool

#### Scenario: Probe accuracy result
- **WHEN** a probe accuracy run has finished and the console still holds every one of its samples
- **THEN** Probe charts each of the run's samples in order with its range, and shows the run's range, deviation, average, median, lowest and highest

#### Scenario: Printer without an accelerometer test
- **WHEN** the printer has no `[resonance_tester]` section
- **THEN** Tune shows no Motion tab

### Requirement: Motion stays dark
Motion's panel SHALL use the dark theme whichever theme the operator chose, and SHALL fit narrow screens by stacking its tool list, controls and scope.

#### Scenario: Light theme
- **WHEN** the operator uses the light theme and opens Motion
- **THEN** Motion's panel is dark, and the rest of the page and the results under it follow the light theme

### Requirement: Tune shows the camera and explains each calibration
Tune SHALL use the page's full width. Full calibration, Bed, Probe and Motion SHALL show the printer's camera beside their calibrations, the camera Home shows first or else the first camera, and none on a printer without one. Each individual tool SHALL have a help button beside its title that opens what it does and how to use what it finds, and shows nothing until opened. Full calibration SHALL explain each ordered step and its risks in place.

#### Scenario: Watching a calibration run
- **WHEN** the operator runs a calibration from Bed, Probe or Motion on a printer with a camera
- **THEN** the camera shows beside the calibration's controls while it runs

#### Scenario: Opening help
- **WHEN** the operator opens a calibration's help on any screen width
- **THEN** a panel says what the calibration does and how to use its result, fits on the screen, and closes on a click elsewhere, Escape, or scrolling

#### Scenario: Full calibration guidance
- **WHEN** the operator opens Full calibration
- **THEN** the ordered steps explain their effects and risks without requiring the operator to open a separate help panel

### Requirement: Guided full calibration follows the printer's safe sequence
Valve Oil UI and the VO screen SHALL offer a full calibration path in the order input shaper, optional chopper tuning and phase correction where supported, a full bed mesh, the nozzle's MPC calibration, and print Z offset. Input shaper SHALL run Shake&Tune's two-axis calibration. The bed step SHALL run Z tilt where the printer has it, then save a full mesh as `default`, without QIDI's `M4029` or a change to the print Z offset. Individual tools SHALL remain available.

#### Scenario: Finding and following calibration
- **WHEN** an operator opens Settings → Calibration on the VO screen or Tune → Full calibration in the browser
- **THEN** the guide shows each step with what it does and about how long it takes, and the next action, without adding a main navigation item or showing firmware commands
- **AND** localized controls remain readable on both touchscreen sizes and narrow browsers

#### Scenario: After a toolhead firmware flash
- **WHEN** Valve Oil UI reports that input shaper needs recalibration after a toolhead firmware flash
- **THEN** its warning opens the full calibration path, where input shaper runs before the bed mesh and print Z offset is last

#### Scenario: Existing calibrated printer
- **WHEN** the printer has a saved input shaper with no recalibration warning, motors whose chopper was tuned or kept for their current setup, motors that need no phase correction, a saved `default` mesh, and a nozzle on MPC
- **THEN** those steps show as done, each with a way to run it again, and the path leads to print Z offset

#### Scenario: Chopper tuning is optional
- **WHEN** the printer supports chopper tuning and it hasn't run for the motors' current setup
- **THEN** the guide marks it optional and says a save means calibrating phase correction again, and phase correction and the bed mesh can run without it
- **AND** after chopper tuning saves new registers, phase correction shows as needing a run, says chopper tuning changed the motor settings, and the bed mesh waits for it

#### Scenario: The nozzle step waits for the bed mesh
- **WHEN** the bed mesh isn't done
- **THEN** the nozzle step can't start, since the mesh probes with the nozzle and filament oozes from a heated one
- **AND** print Z offset waits for the nozzle step

#### Scenario: The nozzle is measured at the waste chute
- **WHEN** the operator starts the nozzle step
- **THEN** the bed lowers and the nozzle heats at the waste chute, and its calibration for model predictive control (MPC) is in use and saved without restarting Klipper
- **AND** the nozzle is wiped at the chute before anything touches the bed with it

#### Scenario: More steps than fit on the touchscreen
- **WHEN** the printer has more steps than the VO screen's page has room for
- **THEN** the steps scroll, and the one offered next or running shows without scrolling, while its text and button stay in place

#### Scenario: Following measurements
- **WHEN** input shaper sweeps, chopper tuning measures, or the bed mesh probes during full calibration
- **THEN** both interfaces show the axis and frequency the sweep has reached, the motor and stage chopper tuning is on, or mark each probed mesh point, counting a point probed twice once and Z tilt's probes not at all
- **AND** the touchscreen animates only while the guide shows, and time alone never adds a measurement

### Requirement: Full calibration never implies a printer action finished early
The full calibration path on either interface SHALL show an action as in progress until the printer confirms its completion. A failed or interrupted action SHALL NOT advance to the next step or be retried automatically. A restart or lost connection during a save SHALL leave the result unconfirmed until the operator checks it.

#### Scenario: A calibration is still moving
- **WHEN** homing, resonance measurement, motor measurement, Z tilt, or mesh probing has not finished
- **THEN** the path shows the active step and does not send its command again

#### Scenario: Returning to the guide
- **WHEN** an operator leaves the guide and returns during a run
- **THEN** the same operation remains in progress and a late reply from an interrupted run cannot complete a later one

#### Scenario: Connection lost after a bed save
- **WHEN** the printer disconnects or restarts before it confirms the bed mesh
- **THEN** the path does not label the step done, and offers a way to inspect the saved mesh before the operator confirms it

### Requirement: Calibration actions respect printer state and preserved settings
The path on either interface SHALL refuse to start a calibration while a print is running or paused, another command runs, or Klipper is unavailable. Each step SHALL home first and start only after the operator confirms what the printer will do. A refused, failed, or interrupted calibration SHALL NOT claim saved results or silently start the next step.

#### Scenario: Printing or paused
- **WHEN** the operator opens full calibration while a print is printing or paused
- **THEN** the ordered path remains visible, but its moving actions cannot start and say why

#### Scenario: Heater still on before shaper
- **WHEN** the nozzle, bed, or chamber heater has a nonzero target before input shaper calibration
- **THEN** the action cannot start until heating is stopped

#### Scenario: Box heater on before shaper
- **WHEN** a Box heater has a nonzero target before input shaper calibration, and the printer's own heaters are off
- **THEN** the Box heater doesn't hold the calibration back, in Valve Oil UI or on the VO screen

#### Scenario: A step asks first
- **WHEN** the operator starts a step on an idle printer
- **THEN** the interface names the movement and asks to clear the bed, and runs the step only after confirmation

### Requirement: Bed-soak history loads when it is needed
Tune's Bed tab SHALL load the newest matching bed-soak run needed by Setup and SHALL keep an active run current. It SHALL load older runs only after the operator opens Past runs, in bounded batches that preserve the existing order, open, and delete behavior.

#### Scenario: Operator opens Bed setup
- **WHEN** the Bed tab opens while Past runs is closed
- **THEN** Setup loads only the newest run for each bed and chamber target pair needed for its guidance
- **AND** older runs for the same pair are not downloaded

#### Scenario: Operator opens Past runs
- **WHEN** the operator opens Past runs
- **THEN** the remaining archive loads in bounded batches rather than one unbounded group
- **AND** runs keep the same newest-first order and can be opened or deleted as before

#### Scenario: A bed-soak test is active
- **WHEN** the current run receives new temperatures, meshes, or results
- **THEN** Tune refreshes that run with priority whether or not Past runs is open
- **AND** closing Past runs does not stop live progress or Setup's latest-run guidance

### Requirement: What Z tilt measured in both UIs
On printers with `[z_tilt]`, Valve Oil UI's Tune → Bed and the VO screen's Bed screws page SHALL show, from Klipper's `z_tilt` status, how far apart the probed points were on each pass of the last Z tilt adjust, the first and the latest among them, and the tolerance it levels to. It SHALL show whatever started the run, and SHALL mark the latest pass level only while Klipper reports Z tilt applied.

#### Scenario: Z tilt adjust running
- **WHEN** a pass finishes, or the operator opens the page partway through a run
- **THEN** both UIs show the passes measured so far

#### Scenario: Z tilt adjust fails
- **WHEN** a run stops because the bed doesn't come level
- **THEN** both UIs keep the passes it measured

#### Scenario: Motors turned off after a run
- **WHEN** the motors turn off after a run that leveled the bed
- **THEN** both UIs keep its passes and no longer mark the bed level

#### Scenario: Nothing measured
- **WHEN** no run has started since Klipper started, or Klipper doesn't report the passes
- **THEN** neither UI shows a result

### Requirement: Bed screw check in both UIs
Between prints, on printers with `[screws_tilt_adjust]`, Valve Oil UI's Tune → Bed and the VO screen's Settings → Calibration SHALL offer the bed screw check: home only when the printer isn't homed, Z tilt where it isn't applied, then `SCREWS_TILT_CALCULATE`. Both SHALL show the bed from above, the stage running, and the screw being probed. Results SHALL show each screw's turn and direction, its height against the base screw, and whether it is level, within 6 minutes of a turn.

#### Scenario: Screws to turn
- **WHEN** the check finishes with screws more than 6 minutes of a turn from the base screw
- **THEN** both UIs show how many screws to turn, a dial at each one with its turn and direction, and the largest height difference from the base screw

#### Scenario: Level bed
- **WHEN** every screw is within 6 minutes of a turn
- **THEN** both UIs say the bed is level

#### Scenario: Checking again after turning screws
- **WHEN** the operator starts the check while the printer is still homed and Z tilt is still applied
- **THEN** both UIs run only `SCREWS_TILT_CALCULATE`, without homing or Z tilt
- **AND** neither UI offers a check that homes a homed printer

#### Scenario: Homed without Z tilt
- **WHEN** the operator starts the check on a homed printer with Z tilt that Klipper doesn't report applied
- **THEN** both UIs run Z tilt, then `SCREWS_TILT_CALCULATE`, without homing

#### Scenario: A command fails or the connection drops
- **WHEN** Klipper refuses one of the check's commands, or the connection drops while one runs
- **THEN** the check stops there, the next command isn't sent, and both UIs say why rather than showing it done

#### Scenario: During a print
- **WHEN** a print runs or is paused
- **THEN** neither UI offers the check

### Requirement: Klipper's by-hand helper in both UIs
Neither UI SHALL offer a button that starts `BED_SCREWS_ADJUST`, since the bed screw check measures the screws with the probe. While Klipper's helper waits at a screw, started from the console, a macro, or another client, both SHALL show the bed from above with that screw, the screws accepted, and Accept, Adjusted, and Abort. A printer without `[screws_tilt_adjust]` SHALL show no bed screws.

#### Scenario: Helper started from the console
- **WHEN** `BED_SCREWS_ADJUST` starts from the console, a macro, or another client
- **THEN** the VO screen opens its Bed screws page at the screw the nozzle waits at, and Valve Oil UI opens its helper dialog where its setting asks it to

#### Scenario: Printer without the check
- **WHEN** the printer has no `[screws_tilt_adjust]`
- **THEN** Valve Oil UI's Tune → Bed and the VO screen's Settings → Calibration show no bed screws

### Requirement: Chopper tuning is available where it can work
Chopper tuning SHALL be available on printers whose X and Y motors have Trinamic drivers with chopper registers and a configured accelerometer, with no other tool setting their chopper registers. Elsewhere its commands SHALL refuse without motion, and its status SHALL name the reason.

#### Scenario: Printer that can't use it
- **WHEN** the printer's X or Y motor has no Trinamic driver (Max 4, Smart 5), or the accelerometer is missing
- **THEN** every chopper tuning command fails before any motion with a message naming the reason
- **AND** the status reports chopper tuning as unsupported with that reason

#### Scenario: Another tuner is installed
- **WHEN** printer.cfg has an `[autotune_tmc stepper_x]` or `[autotune_tmc stepper_y]` section, or a hand-installed chopper-autotune's commands are loaded
- **THEN** chopper tuning refuses with a message naming the other tool, which sets the same registers

### Requirement: Chopper tuning searches each motor's registers at its resonance speed
`VO_CHOPPER_TUNING_CALIBRATE` SHALL tune X/Y motors one at a time. It first finds the motor's resonance speed on the stock chopper registers. It then searches `TBL`, `TOFF`, `HSTRT`, `HEND` and, where the driver has it, `TPFD` within the drivers' datasheet limits, scoring toolhead vibration with penalties for an estimated chopper frequency below 30 kHz and for clicks.

#### Scenario: Tuning runs
- **WHEN** the operator tunes a homed, idle printer
- **THEN** the toolhead runs single-motor strokes through the calibration centre, first across a range of speeds and then at the motor's resonance speed with candidate registers
- **AND** the console and status show the motor, the stage and the progress

#### Scenario: No clear resonance
- **WHEN** a motor's speed scan finds no clear resonance peak within the speeds that fit
- **THEN** that motor's registers are left as they are, and the report says no resonance was found and names the loudest speed

#### Scenario: Tuning can't start
- **WHEN** a print is running or paused, X, Y or Z isn't homed, or another measurement is running
- **THEN** the command fails with a message naming what is missing, and the toolhead doesn't move

### Requirement: A tuned result is saved only when it beats the current registers
A motor's tuned registers SHALL replace its current ones only when they measure lower than the current registers in every back-to-back round, in each direction. Where the speed scan found further resonances, they SHALL also measure no higher at any of them. A saved result SHALL go to printer.cfg without restarting Klipper and apply at once. The registers it replaced SHALL be kept for restoring.

#### Scenario: Tuning finds better registers
- **WHEN** a motor's winner is lower in every round in both directions, and lower or within noise at every other resonance
- **THEN** printer.cfg holds the motor's new registers, the driver uses them at once, Klipper doesn't restart, and a report is saved

#### Scenario: Tuning finds nothing better
- **WHEN** the winner isn't lower in every round in one direction, or measures higher at another resonance
- **THEN** the motor keeps its registers, and the report says which check failed and by how much

#### Scenario: Phase correction after tuning
- **WHEN** tuning saves new registers for a motor with a phase correction profile
- **THEN** phase correction reports that motor's setup changed and suggests recalibrating

### Requirement: Chopper tuning never homes on test registers and always puts them back
Tuning and verification SHALL keep the printer homed and SHALL NOT home X or Y while candidate registers are loaded. When a session ends, is stopped, or fails, each motor's registers, acceleration, input shaping and phase correction SHALL be back to what they were, unless the session saved new registers. A Klipper restart SHALL load the saved registers.

#### Scenario: Operator stops tuning
- **WHEN** the operator stops tuning, or a measurement fails partway through
- **THEN** the toolhead stops after the current stroke, the motors' registers are what they were before the session, and nothing is saved
- **AND** phase correction is back on wherever it was on before

#### Scenario: Klipper restarts mid-session
- **WHEN** Klipper restarts or loses its MCU during tuning
- **THEN** the drivers start on the registers saved in printer.cfg, and no partial result is saved

### Requirement: Driver temperature stops chopper tuning
Before every stroke, tuning and verification SHALL read each measured driver's overtemperature flags and die temperature where the driver reports it, and stop the session at an overtemperature warning or at 100 °C.

#### Scenario: Driver runs hot
- **WHEN** a driver reports an overtemperature warning or 100 °C or more during tuning
- **THEN** the session stops before the next stroke, the registers are put back, and the console says which driver ran hot and to let it cool

### Requirement: Chopper tuning moves stay inside the printer's calibration area
Tuning and verification strokes, and the moves to and from them, SHALL stay inside the axis limits minus a margin and inside the printer's calibration area, the same area phase correction uses. A speed whose stroke doesn't fit SHALL be skipped and reported.

#### Scenario: Stroke would leave the area
- **WHEN** a speed's stroke can't fit inside the calibration area around the calibration centre
- **THEN** that speed isn't measured, and the report names it as skipped for lack of room

### Requirement: Chopper tuning verification compares the saved and previous registers
`VO_CHOPPER_TUNING_VERIFY` SHALL measure each tuned motor at its resonance speed and its further resonances, with the saved and the previous registers in alternating rounds, and report each speed and direction as lower, higher, unclear or near the noise floor. Verification SHALL NOT change the saved registers.

#### Scenario: Verification completes
- **WHEN** the operator verifies a tuned, homed, idle printer
- **THEN** a verification report is saved, the console names each motor's result, and the drivers are on their saved registers

### Requirement: Chopper registers can be restored
`VO_CHOPPER_TUNING_RESTORE` SHALL put back each motor's registers from before the last save. With `STOCK=1` it SHALL put back the stock registers. Either SHALL save to printer.cfg without restarting Klipper, and SHALL be refused while a print is running or paused.

#### Scenario: Operator restores
- **WHEN** the operator restores on an idle printer
- **THEN** the drivers use the previous registers at once, and printer.cfg holds them

#### Scenario: Valve Oil is uninstalled
- **WHEN** Valve Oil is uninstalled from a printer with tuned chopper registers
- **THEN** printer.cfg no longer sets the X/Y chopper registers, and the drivers start on the stock registers, which the sensorless home was set up on

#### Scenario: Operator restores during a print
- **WHEN** the operator restores, tunes or verifies while a print is running or paused
- **THEN** the command fails with a message, and the registers stay as they are

### Requirement: Sensorless homing uses the stock chopper registers
On a printer whose X/Y motors home sensorlessly, each X or Y homing move SHALL run on the stock chopper registers, and the saved registers SHALL be back in the drivers once the move ends, whether it succeeded or failed.

#### Scenario: Homing a tuned printer
- **WHEN** X or Y homes on a printer with tuned chopper registers, between prints or in a print's start
- **THEN** the homing move runs on the stock registers and homes as it did before tuning
- **AND** after the move the drivers are on the tuned registers again

#### Scenario: Homing fails
- **WHEN** an X or Y homing move fails
- **THEN** the drivers are on the tuned registers again once the failed home has ended, before any later move

### Requirement: Chopper tuning measurement and analysis don't burden Klipper
While tuning or verifying, Klipper's process SHALL hold no accelerometer sample beyond the batches waiting for the disk, at most 2 seconds of them, SHALL write them outside its main loop, and SHALL load no numeric library. The planning and scoring SHALL run in a separate low-priority process, and Klipper SHALL keep serving other requests while it waits.

#### Scenario: Long tuning
- **WHEN** tuning records for many minutes
- **THEN** Klipper's memory doesn't grow with the samples recorded, and its main loop isn't held by the analysis

### Requirement: Chopper tuning in Valve Oil UI
Tune → Motion SHALL list Chopper tuning just before Phase correction where chopper tuning is supported. Selected, it SHALL show each motor's registers and whether they are stock, tuned or kept, start tuning and verification after a confirmation naming the moves and duration, stop a running session, restore, and list past reports newest first with open, download and delete.

#### Scenario: Operator tunes from Motion
- **WHEN** the operator starts tuning from Chopper tuning and confirms
- **THEN** Motion shows the motor, stage and progress, and the vibration measured so far
- **AND** when it ends, its report shows in Motion's main area, and the row shows the registers in use

#### Scenario: Operator opens a tuning report
- **WHEN** the operator opens a tuning report
- **THEN** Motion shows per motor the speed scan with the resonance chosen, the candidates' scores, and each back-to-back round's vibration for the current and tuned registers in each direction, drawn from the report

#### Scenario: Printer it can't run on
- **WHEN** the printer's X or Y motor has no Trinamic driver
- **THEN** Tune → Motion doesn't list Chopper tuning

### Requirement: Skew profiles are saved from a calculator's line
Tune's Skew tab SHALL save a named skew profile from a pasted Klipper `SET_SKEW` line that gives one or more of the XY, XZ and YZ planes, and SHALL show the skew it gives for each plane before saving. A plane the line leaves out SHALL have no correction. Saving SHALL choose the new profile, and saving under a name already used SHALL replace that profile. Klipper SHALL NOT restart for any of it.

#### Scenario: Calilantern line pasted
- **WHEN** the operator pastes the `SET_SKEW` line from the Calilantern's calculator, names it and saves it
- **THEN** the page has shown the skew of each plane in degrees, the profile is in the list and chosen, and Klipper hasn't restarted

### Requirement: A skew line that can't be right is refused
A line that isn't a `SET_SKEW` line, lengths no part could have, and a skew of more than 1° in a plane SHALL be refused with the reason, on the page and by the printer.

#### Scenario: Lengths in the wrong order
- **WHEN** the pasted line's lengths can't belong to one part
- **THEN** the page names the plane and saves nothing

### Requirement: Skew profiles outlast restarts and updates
Profiles and the choice SHALL be kept through a restart, an update and a QIDI firmware update, and SHALL never keep Klipper from starting, also after an uninstall.

#### Scenario: Uninstall with profiles saved
- **WHEN** Valve Oil is uninstalled while profiles are saved
- **THEN** QIDI's Klipper starts

### Requirement: The chosen skew profile corrects prints
Off or one profile SHALL be chosen, Off by default, and the choice SHALL apply to every print sliced with Valve Oil's start G-code until it changes. A print SHALL be corrected from the end of its prime line until it finishes, is cancelled or fails, with the profile chosen when its prime line ended. Nothing before the prime line's end or between prints SHALL be corrected.

#### Scenario: Print with a profile chosen
- **WHEN** a file sliced with Valve Oil's start G-code prints with a profile chosen
- **THEN** the part's moves are corrected, and the moves before the end of the prime line and after the print aren't

#### Scenario: Cancelled print
- **WHEN** a corrected print is cancelled, or stops on an error
- **THEN** the toolhead parks at its usual place, and the next print's homing and prime line aren't corrected

#### Scenario: Choice changed during a print
- **WHEN** the operator chooses another profile, or removes the chosen one, while a print runs or is paused
- **THEN** the print keeps the correction it has, both UIs say so, and the next print uses the new choice

#### Scenario: Chosen profile removed
- **WHEN** the operator removes the chosen profile
- **THEN** the choice becomes Off

#### Scenario: Klipper restarts between prints
- **WHEN** Klipper restarts and a print starts
- **THEN** the print is corrected with the chosen profile

### Requirement: Klipper's own skew commands keep working
With Off chosen, Klipper's own skew commands SHALL work as they do without Valve Oil. A print SHALL never be corrected twice.

#### Scenario: Profile loaded in the start G-code as well
- **WHEN** a print with a profile chosen also runs `SKEW_PROFILE LOAD` after the prime line
- **THEN** the print is corrected once, with the profile loaded last

### Requirement: Skew correction never fails a print
During a corrected print, filament changes, pauses, parking, the cutter and the waste chute SHALL use the same positions as without correction, on every printer, and the print SHALL go on corrected afterwards. When the correction alone would take a move past the X or Y travel, the move SHALL stop at the travel's end and the print SHALL go on.

#### Scenario: Filament change in a corrected print
- **WHEN** a corrected print changes filament with a QIDI Box
- **THEN** the cut, purge and wipe are where they are without correction, and the next part line is corrected

#### Scenario: Pause and resume
- **WHEN** a corrected print is paused and resumed
- **THEN** it parks where it does without correction and carries on in line with the layers below

#### Scenario: Part at the bed's edge
- **WHEN** the correction would take a move at the bed's edge past the printer's travel
- **THEN** the nozzle goes to the end of the travel, and the print doesn't stop

### Requirement: A filament is measured at the waste chute
On a printer whose toolhead firmware sends every load cell reading, Valve Oil UI and the VO screen SHALL each measure the loaded filament's pressure advance, and its max flow, at a nozzle temperature the operator chooses. The other printers SHALL NOT offer it.

#### Scenario: Pressure advance measured
- **WHEN** the operator measures the loaded filament and the force follows the extruder
- **THEN** the pressure advance for each flow is saved for that filament, and both UIs draw it
- **AND** the curve is worked out by a low-priority process of its own

### Requirement: Measuring a filament is safe and leaves the printer as it was
A measurement SHALL extrude only at the waste chute, home only X and Y, never move Z, leave the bed and chamber heaters alone, and stop raising the flow at the force limit on the nozzle. One the operator starts SHALL be refused while a print runs or is paused, while filament dries on the bed, when the toolhead's filament sensor sees no filament, and when the printer doesn't know which filament is loaded.

#### Scenario: Nothing at the toolhead
- **WHEN** a Box slot was unloaded, which leaves the external spool's slot recorded as loaded, and nothing was loaded since
- **THEN** both UIs ask for a filament to be loaded and offer no measurement, and the console commands are refused before anything heats or moves

#### Scenario: Measurement stopped or failed
- **WHEN** the operator stops a measurement, the extruder slips at low flows, or the load cell stops answering
- **THEN** both UIs say why, an earlier result stays, and the nozzle heater is off with the speed limits, pressure advance, and G-code state as they were

#### Scenario: The force sinks while the extruder grips
- **WHEN** a higher flow presses less than the one before, and the force still follows the extruder's steps
- **THEN** the measurement goes on, since a slipping extruder's force doesn't follow them

#### Scenario: A failed measurement says what to check
- **WHEN** a measurement fails because the filament presses too hard, its force doesn't rise with the flow, or the lowest flow isn't steady
- **THEN** the reason says the nozzle may be partly blocked or colder than it reads
- **WHEN** it fails because no filament was felt
- **THEN** the reason points at the filament and the extruder when the load cell felt the wipe, and also at the load cell when it didn't

#### Scenario: Measurement during a print
- **WHEN** a measurement a print makes ends, however it ends
- **THEN** the toolhead is at the chute at the height it had, and the nozzle's target, the part fan, the speed limits, the print file's pressure advance, and the G-code state are as they were

#### Scenario: A wipe presses hard on the nozzle
- **WHEN** wiping the nozzle between two flows presses it past the force limit
- **THEN** the measurement goes on, since only the force while filament flows counts toward the limit

#### Scenario: The force limit ends a max flow measurement
- **WHEN** the filament presses as hard as allowed while the hotend still keeps up
- **THEN** the result is the highest flow that held, marked as at least that much

### Requirement: What was measured belongs to a filament, a hotend, and a printer
A result SHALL be used for every spool of its filament, only on the printer that measured it and while the hotend it was measured with is chosen. It SHALL outlast restarts and updates, follow its filament to a new ID, and never pass to another filament that takes the ID. Removing it SHALL remove both the pressure advance and the max flow for that hotend, and leave the results for other hotends.

#### Scenario: The ID now belongs to another filament
- **WHEN** a filament that was never measured has the ID a measured one had
- **THEN** its prints use the print file's pressure advance and aren't slowed

#### Scenario: Results saved without a hotend
- **WHEN** the printer has results saved before hotends could be chosen
- **THEN** they are bimetal 0.4 mm's

#### Scenario: Another hotend chosen
- **WHEN** a filament was measured with bimetal 0.4 mm and the operator chooses tungsten carbide 0.4 mm
- **THEN** its prints use the print file's pressure advance and aren't slowed until it's measured with that hotend, and choosing bimetal 0.4 mm again brings its results back

### Requirement: Measurements are cleared where the spool is
Valve Oil UI SHALL show what this printer measured of a filament with the chosen hotend, with Clear, on the selected slot's panel and on a spool's page, and the VO screen SHALL offer Clear on a spool's page. Clear SHALL ask first, name the filament and the hotend, and remove its pressure advance and max flow for that hotend together. It SHALL show only once something was measured and while nothing prints, runs, or measures.

#### Scenario: Clearing from a slot
- **WHEN** the operator clears the measurements of the filament in 1C and confirms
- **THEN** both results for the chosen hotend are gone for every spool of that filament on this printer, and prints use the print file's values

#### Scenario: While a print runs
- **WHEN** a print is printing or paused
- **THEN** neither UI offers Clear

### Requirement: Measured values can be edited
Valve Oil UI SHALL let an operator change a filament's measured max flow, and its pressure advance at each flow that was measured for each hotend, by typing a value or dragging the curve's point, wherever it shows what was measured. The VO screen, which has no filament library to edit in, SHALL show the edited values. Only a curve that pushes the filament further ahead at each higher flow SHALL be saved. What was measured SHALL be kept, and Reset or another measurement SHALL replace the edit.

#### Scenario: Edited during a print
- **WHEN** the operator saves an edit of the loaded filament while a print is printing or paused
- **THEN** the print goes on with the new values, unless it uses the print file's or tests them itself

#### Scenario: Max flow that was a lower bound
- **WHEN** the operator types a max flow where the result was only a lower bound
- **THEN** prints with that filament are held to it

#### Scenario: Reset
- **WHEN** the operator resets an edited filament and confirms
- **THEN** its curve and max flow are what was measured

#### Scenario: The edit can't be saved
- **WHEN** Klipper is stopped or refuses the values
- **THEN** nothing is changed, and what the operator entered stays

### Requirement: Prints use the loaded filament's measured pressure advance
While a filament measured with the chosen hotend is loaded, the printer SHALL use its measured pressure advance at every flow and ignore the print file's values. It SHALL change over with the filament, before the print goes on. Both UIs SHALL say whether the measured or the print file's pressure advance is in use. The operator SHALL be able to go back to the print file's until the print is over.

#### Scenario: Tool change to a filament that wasn't measured
- **WHEN** a print changes from a measured filament to one that wasn't
- **THEN** the print file's pressure advance is used from there on

#### Scenario: Slicer's pressure advance test
- **WHEN** a slicer's pressure advance test prints with a measured filament
- **THEN** it prints with its own values

### Requirement: Prints are held to the loaded filament's max flow
While a filament whose measurement found its max flow is loaded, a printing move that would push more SHALL slow down to it, in any print file. Its path and acceleration SHALL NOT change, no move SHALL get faster, and moves that only extrude or retract SHALL NOT change. A result that is only a lower bound SHALL slow nothing, and neither SHALL any result during a measurement or a slicer's pressure advance or max flow test. Both UIs SHALL show the limit and when it slows the print.

#### Scenario: Limit turned off for a print
- **WHEN** the operator turns the limit off during a print
- **THEN** the print goes at its own speed through pauses and filament changes until it ends, is cancelled, or Klipper restarts, or the operator turns the limit on again

#### Scenario: Next print
- **WHEN** a print starts after one that ran with the limit off
- **THEN** it is held to the loaded filament's max flow

### Requirement: Prints measure new filaments
With `vo_measure_new_filaments` on, a print with Valve Oil's start G-code SHALL measure what is missing of a filament's results for the chosen hotend when it first loads it: the first filament at print start, and each other one at the print's first change to it, before the print goes on. It SHALL use the nozzle temperature the print file has for that filament, and the rest of the print SHALL use the results. The setting SHALL be off until the operator turns it on, in either UI.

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
A measurement a print makes that fails SHALL leave the print going on with the print file's values, and the console SHALL say why. The printer SHALL NOT try that measurement of that filament again by itself with that hotend until the operator measures the filament or removes what was measured of it.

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

### Requirement: The operator chooses the fitted hotend
On a printer that measures filaments, or has measured one, both UIs SHALL let the operator choose the fitted hotend, a type and a nozzle size, where filaments are measured and in the printer's settings. The choices SHALL be the hotends QIDI sells and the operator's own, the same on every printer, with bimetal 0.4 mm chosen until the operator chooses. The choice SHALL outlast restarts and updates and take effect at once, also during a print. It SHALL wait for a measurement that runs.

#### Scenario: Chosen during a print
- **WHEN** the operator chooses another hotend while a print is printing or paused
- **THEN** the print goes on with the loaded filament's results for that hotend, or with the print file's values where there are none

#### Scenario: Klipper is stopped
- **WHEN** the operator opens the choice while Klipper is stopped or the connection is lost
- **THEN** the chosen hotend stays as it was

### Requirement: Operators add their own hotends
Both UIs SHALL let the operator add a hotend with a name and a nozzle size, which is then the chosen one, and remove one they added. Removing SHALL ask first, and remove what was measured with it. The chosen hotend and QIDI's SHALL NOT be removable. Adding one that is already listed SHALL choose it.

#### Scenario: Another size of a hotend
- **WHEN** the operator adds a hotend with the name of one they added before and another nozzle size
- **THEN** both sizes are listed under that name

#### Scenario: Removed with results
- **WHEN** the operator removes a hotend that filaments were measured with and confirms
- **THEN** those results are gone, and the filaments' results for other hotends stay

### Requirement: Print options name a file for another nozzle size
Before a print, both UIs SHALL say when the file was sliced for another nozzle size than the chosen hotend's, and offer to change the hotend. The print SHALL start all the same when the operator goes on, with the chosen hotend's results. Nothing SHALL be said for a file that names no nozzle size.

#### Scenario: Forgotten after a swap
- **WHEN** the operator opens a file sliced for a 0.6 mm nozzle while bimetal 0.4 mm is chosen
- **THEN** the print options name both and offer to change the hotend, and Start print works as before
