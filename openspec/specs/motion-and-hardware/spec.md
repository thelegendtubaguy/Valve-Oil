# motion-and-hardware Specification

## Purpose

How each printer moves and homes within its hardware: guarded motion, speed limits, step-loss and homing checks,
per-printer motion and fans, and motors off between prints.

## Requirements

### Requirement: Guarded motion and calibration optimization
Valve Oil's configuration SHALL reduce homing, probing, mesh, and filament-transition overhead only where the selected firmware baseline, valid installer state, or explicit saved-mesh preference proves the change safe.

#### Scenario: Recognized state receives Valve Oil behavior
- **WHEN** supported stock or proven prior-managed motion and timing inputs are installed
- **THEN** guarded values and firmware-scoped payloads from `installer/package.yaml` are applied
- **AND** unrecognized live values are preserved as user-modified
- **AND** production payloads remain syntax-valid and exclude diagnostic-only commands

#### Scenario: Closed-loop homing safety remains intact
- **WHEN** X or Y homes
- **THEN** QIDI controller ordering, two-strike validation, retry/error handling, synchronization behavior for the selected firmware, and final backoff remain active
- **AND** reduced waits and speeds do not add firmware behavior absent from that baseline

#### Scenario: Homing and print preparation avoid redundant motion
- **WHEN** full, per-axis, or lazy homing and print preparation run
- **THEN** normal homing performs the requested axes, lazy homing skips requested axes already known, and Z homes required unknown X/Y first
- **AND** temporary motion settings are restored
- **AND** Z tilt and the selected fresh adaptive or named saved-mesh preparation run without redundant homing or stale active mesh state
- **AND** after Z tilt adjust, Z homes again before the mesh is measured or loaded

#### Scenario: Unshaped axes use QIDI's default input shaper
- **WHEN** Klipper starts, or X/Y homing finishes, with `[input_shaper]` loaded and no live frequency on X or Y
- **THEN** each such axis gets QIDI's stock calibration, EI at 54.4 Hz on X and MZV at 36.2 Hz on Y, at runtime only, without writing `printer.cfg`
- **AND** after X/Y homing it is applied before the move to the Z homing point

#### Scenario: Homing limits acceleration until input shaper calibration is saved
- **WHEN** homing finishes and X or Y lacks a saved input shaper calibration, counting one waiting for `SAVE_CONFIG`, or has no live shaper frequency
- **THEN** acceleration is set to the lower of `[printer] max_accel` and QIDI's post-homing 10000 mm/s² instead of `max_accel`
- **AND** once both axes have a saved calibration and a live frequency, including after calibration without a restart, homing restores `max_accel`, even when a measured calibration equals QIDI's stock values

#### Scenario: Printer warnings are published as status
- **WHEN** X or Y lacks a saved input shaper calibration or a live shaper frequency
- **THEN** Klipper status `vo_printer_warnings.warnings` lists one `error` entry with an id, a title, and a message that names the acceleration limit, saying input shaping is off while an axis has no live frequency, and otherwise that QIDI's default shaper is in use
- **AND** the list is empty once both axes have a saved calibration and a live frequency
- **AND** the startup and homing console warnings print each listed entry, so the console and any status reader show the same text

#### Scenario: Runtime Z offset survives preparation
- **WHEN** start G-code captures the saved runtime Z offset
- **THEN** the offset is cleared before homing, tilt, and mesh preparation
- **AND** the captured value is reapplied after mesh preparation
- **AND** saved fallback is used only when the session has no capture

#### Scenario: Print ends before the offset is reapplied
- **WHEN** a print is cancelled or ends after start G-code clears the runtime Z offset but before the captured value is reapplied
- **THEN** end-of-print handling leaves the saved `z_offset` unchanged and reports that it was not saved
- **AND** a print that ends after reapplication saves the runtime offset, including touchscreen adjustments, as before

#### Scenario: The print file's own Z adjustments are not saved
- **WHEN** the print file, or a macro one of its lines calls, adjusts the runtime Z offset by `Z_ADJUST`, such as a filament profile's start G-code
- **THEN** the offset saved at the print's end, finished or cancelled, leaves those adjustments out, so a cancel that skips the profile's end G-code doesn't add them to the saved offset
- **AND** adjustments from the touchscreen, Valve Oil UI, Fluidd, or the console during the print are still saved
- **AND** an absolute Z offset set from anywhere replaces the earlier adjustments, so only the file's adjustments after it are left out

#### Scenario: The Z offset is changed while a print is paused
- **WHEN** the operator changes the runtime Z offset while a print is paused, and resumes it
- **THEN** the print goes on at the new offset from its first move, the rest of the layer it paused in included, and the print's end saves the change as one made while printing

#### Scenario: A print with a measured Z offset ends
- **WHEN** a print that used a measured Z offset ends, finished or cancelled
- **THEN** the saved `z_offset` is unchanged, and only the operator's adjustment to the measured offset is saved, without the print file's own adjustments
- **AND** one resumed after a power cut or a Klipper restart saves nothing

### Requirement: X/Y top speed within each motor's limit
On the Max 4, the toolhead top speed SHALL keep every CoreXY motor at or below 800 mm/s of belt in any direction: `max_velocity`, Z tilt `speed`, and bed mesh `speed` SHALL be at most 565 mm/s, Valve Oil macros and guarded speed patches SHALL not move X/Y faster than that, and `SET_VELOCITY_LIMIT VELOCITY=` SHALL not raise the limit above the configured `max_velocity`.

#### Scenario: Top speed and probing travel are capped
- **WHEN** install or update finds `max_velocity` at QIDI's 800, Z tilt or bed mesh `speed` at QIDI's 150 or this project's earlier 600, or any of them above 565, including an operator's own value
- **THEN** each becomes 565
- **AND** uninstall restores the value each had before install

#### Scenario: Lower operator speeds are kept
- **WHEN** an operator's `max_velocity`, Z tilt `speed`, or bed mesh `speed` is at or below 565 and differs from QIDI's and this project's values
- **THEN** install and update leave it unchanged

#### Scenario: A higher velocity request is lowered
- **WHEN** a slicer, macro, or console command sets `SET_VELOCITY_LIMIT VELOCITY=` above the configured `max_velocity`, including through QIDI's `M203`
- **THEN** the limit becomes the configured `max_velocity` and the console says so
- **AND** a request at or below it, and requests that set only acceleration or corner velocity, are applied unchanged

### Requirement: X/Y step-loss monitor
The X/Y step-loss monitor SHALL be on unless its saved variable turns it off while recovery is off, and SHALL stay inert on printers that can't count slips. While on, it SHALL report an X or Y motor slip from the drivers' position error, measured against a baseline taken after each home, and SHALL send the drivers nothing but the position-error query. Correcting Klipper's position for a slip SHALL stay off until its own saved variable enables it.

#### Scenario: Only position-error queries, one at a time
- **WHEN** the monitor is on and X and Y are homed with their motors on, outside homing
- **THEN** it sends each driver only the position-error query, through the closed-loop drivers' bus, with at most one of its requests outstanding
- **AND** it takes each motor's baseline from a read at rest after every X/Y home, after `RESET_MOTOR_POSITION_ERROR`, and after every cutter strike

#### Scenario: A read over the threshold is checked again at once
- **WHEN** a motor's position error is at least three quarters of an electrical cycle (768 of 1024 counts) from its baseline on one read
- **THEN** the monitor's next read is of that motor, sent no more than 0.1 s after the first read's reply, instead of the other motor's on its usual turn
- **AND** that read decides whether the motor slipped

#### Scenario: Slip during a print
- **WHEN** the monitor is on during a print, after print start, with recovery off, and a motor's position error is at least three quarters of an electrical cycle (768 of 1024 counts) from its baseline on two consecutive reads of that motor
- **THEN** the print pauses
- **AND** the console and Fluidd's warning banner name the motor and the slip in whole electrical cycles and millimeters of belt
- **AND** the warning stays until X and Y have both been homed since the slip

#### Scenario: Slip report names the block before it
- **WHEN** the monitor reports a slip on Valve Oil's Klipper
- **THEN** the console and `klippy.log` add the longest main-loop block of 0.1 s or more, and any step underrun, from 5 s before the first read over the threshold until the report, or say there was neither

#### Scenario: Underrun during X/Y motion
- **WHEN** a step underrun is reported while X or Y was moving and the monitor is on
- **THEN** the monitor reads both motors as soon as the late steps are due to have run, without waiting for their usual turns
- **AND** a print pauses, cancels, or recovers only for a slip those reads confirm

#### Scenario: Slip during print start
- **WHEN** the same slip occurs while QIDI's print status is `print_start`
- **THEN** the print is cancelled at once, breaking any heater wait, as Fluidd's cancel does, instead of pausing after the rest of the start sequence

#### Scenario: Recovery corrects the position once per print
- **WHEN** recovery is enabled and the same slip occurs during a print after print start, for the first time in that print
- **THEN** the nozzle retracts and lifts, and once the toolhead has stopped and each motor has answered twice more, Klipper's X/Y position moves by the net slip, taking each motor's slip as whole electrical cycles behind in the direction a +X move turns it, with `stepper_x` driving X+Y and `stepper_y` X−Y
- **AND** the toolhead returns to where the print's next move starts, lowers, and the print continues, and the warning clears
- **AND** a later slip in the same print, a slip while correcting, or motors that don't answer within 5 seconds pause the print instead, with the position left uncorrected when it couldn't be corrected

#### Scenario: Recovery keeps the monitor on
- **WHEN** `vo_step_loss_recovery` is on and `vo_step_loss_monitor` is saved off
- **THEN** the monitor still reads the motors, and Valve Oil UI shows the monitor on and doesn't let it be turned off until recovery is

#### Scenario: Slip outside a print
- **WHEN** the same slip occurs with no print running
- **THEN** the console and warning banner report it and nothing pauses

#### Scenario: Slip during a resonance test
- **WHEN** the same slip occurs while `SHAPER_CALIBRATE` or `TEST_RESONANCES` runs
- **THEN** the console also names the axis under test and says the toolhead is off position until X and Y are homed
- **AND** when a resonance test runs, it names the test frequencies between the motor's last read within the threshold and its first read over it, and says the test's results above the lower of those frequencies may be wrong
- **AND** when QIDI's own resonance test runs because sweeping is off, it says the test's results may be wrong
- **AND** the test carries on

#### Scenario: Motion, single spikes, and homing offsets are not slips
- **WHEN** a motor's position error swings during motion and returns, exceeds the threshold on a single read, or takes a new whole-cycle offset from an X/Y home or `RESET_MOTOR_POSITION_ERROR`
- **THEN** no slip is reported and the print continues

#### Scenario: A cutter strike is not a slip
- **WHEN** `_VO_CUTTER_STRIKE` presses the cutter, by hand, in a filament change, or in a QIDI Box flow
- **THEN** the monitor sends no query from the strike's start until 0.25 s after the print time its last queued move ends, including the move off the cutter, also when the strike fails
- **AND** it drops each motor's baseline and takes a new one from a read at rest afterwards, so a whole-cycle offset the strike leaves is not reported as a slip

#### Scenario: Disabled or unsupported monitor sends nothing
- **WHEN** the saved variable is false, X or Y is not homed, or the printer has no QIDI closed-loop X/Y drivers
- **THEN** the monitor sends nothing to the drivers

### Requirement: Step-loss monitor on the Smart 5
On a Smart 5 whose mainboard runs Valve Oil's firmware, the X/Y step-loss monitor SHALL take slips from the mainboard's counts. It SHALL be off until its saved variable or recovery turns it on, and while off SHALL only log what the mainboard counts. While off it SHALL ask the mainboard once a second, since each question holds Klipper's main loop, and once turned on it SHALL ask as often as if it had always been on.

#### Scenario: A slip on the Smart 5 with the monitor off
- **WHEN** the Smart 5's mainboard counts a slip while X and Y are homed and neither the monitor nor recovery is turned on
- **THEN** `klippy.log` gets the motor and the slip, and there is no console message, warning, pause, or home before a resume

#### Scenario: A slip on the Smart 5 with the monitor on
- **WHEN** the same count comes with the monitor turned on
- **THEN** it is handled as a slip the Max 4's drivers report, on the first read that shows it
- **AND** a motor that didn't turn for a move pauses or cancels the print, and its position is never corrected

#### Scenario: Homes and cutter strikes on the Smart 5
- **WHEN** X or Y homes, or the cutter is pressed
- **THEN** what the mainboard counts during a home is no slip
- **AND** only the net cycles left once a cutter strike has ended are a slip

### Requirement: Position-error replies stay out of klippy.log
On printers with closed-loop X/Y drivers, `klippy.log` SHALL get no line for each position-error or temperature reply, and SHALL get one for every other reply from a driver.

#### Scenario: Position-error replies stay out of klippy.log
- **WHEN** a closed-loop X/Y driver answers a position-error query, the monitor's or another's
- **THEN** `klippy.log` gets no `$0x39` line for it, and every reader of the reply still gets it
- **AND** a driver's regular temperature replies get no line either
- **AND** other replies are logged by their function code, such as `$0x37`, `$0x40`, `$0x55`, and `$0x56`, and so are each driver's version, setup, faults, and silences

### Requirement: Closed-loop drivers are set up before X and Y home
On printers with closed-loop X/Y drivers, Valve Oil SHALL put each driver in working mode and give it the run current, homing current, microsteps and homing thresholds from `printer.cfg` as Klipper starts, and SHALL check what the driver then holds. Each X or Y home SHALL check both drivers again first, and SHALL NOT move X or Y while one doesn't answer. A driver that doesn't answer SHALL NOT keep Klipper from starting.

#### Scenario: Klipper starts
- **WHEN** Klipper starts or restarts and both drivers answer and report no fault
- **THEN** both have their settings from `printer.cfg`, whatever they held before, when Klipper reports ready
- **AND** neither is rebooted

#### Scenario: A driver has another run current stored
- **WHEN** a driver on firmware `03.01.10.13` or `03.01.10.15` boots on a run current other than `printer.cfg`'s, and is then set up
- **THEN** the one from `printer.cfg` is stored in the driver, which starts on it the next time it boots
- **AND** the homing current is never stored as the run current

#### Scenario: A driver doesn't answer as Klipper starts
- **WHEN** one or both drivers don't answer, or answer only some requests, while Klipper starts
- **THEN** Klipper reports ready no more than 5 seconds later than it would have

#### Scenario: A home finds a driver with other settings
- **WHEN** X or Y homes and a driver holds other settings, because it wasn't answering as Klipper started, rebooted, or was left in homing mode
- **THEN** the driver is set up before X or Y moves, and the home goes on

#### Scenario: A home finds a driver that doesn't answer
- **WHEN** X or Y homes and a driver doesn't answer
- **THEN** the home fails before X or Y moves, with an error that names the driver and says to check its motor's cable
- **AND** this is so whether or not the homing guard is on

#### Scenario: A home finds a driver that keeps its motor off
- **WHEN** X or Y homes for the first time since Klipper started or the motors were turned off, and a driver on firmware `03.01.10.15` still keeps its motor off after an overcurrent
- **THEN** the driver is rebooted and set up before X or Y moves, and the home goes on
- **AND** if it still keeps its motor off, the home fails before X or Y moves, with an error that names the motor and says to turn the printer off and on

#### Scenario: A driver won't take its settings
- **WHEN** a driver answers but refuses a setting, or still holds other values after three tries
- **THEN** the console and `klippy.log` name the driver, the values sent and the values it holds, and the printer can still home
- **AND** later homes don't say so again unless the values it holds change

#### Scenario: Currents set from the console
- **WHEN** a console command such as `SET_OPERATING_CURRENT` changes a driver's setting
- **THEN** homes keep that value until Klipper restarts, when the driver gets `printer.cfg`'s again

#### Scenario: A driver stops answering during a print
- **WHEN** a driver stops answering during a running or paused print and then answers again
- **THEN** the print isn't stopped for it, and nothing is written to the driver until X or Y next homes

#### Scenario: Klipper without Valve Oil's library
- **WHEN** Klipper starts on a printer with closed-loop X/Y drivers and can't load `vo_klippy.so`
- **THEN** Klipper still starts, sends the drivers nothing, and fails an X or Y home before it moves, with an error that says to reinstall Valve Oil

### Requirement: One request at a time on the closed-loop drivers' bus
On printers with closed-loop X/Y drivers, Valve Oil's Klipper SHALL have one request on the drivers' bus at a time and SHALL take a reply only when its start, length and checksum are right, its address is the asked driver's, and it names the asked function. A lost, late, short or damaged reply SHALL count as no answer and SHALL NOT stop Klipper.

#### Scenario: A reply arrives damaged
- **WHEN** a reply's checksum is wrong, or it is shorter than a whole reply, down to no bytes at all
- **THEN** no module gets it, the request it came for counts as unanswered, and the next request goes out
- **AND** Klipper keeps running, during a print or not

#### Scenario: No reply comes
- **WHEN** a driver says nothing for 0.5 s after a request
- **THEN** the request counts as unanswered and the next one goes out

#### Scenario: A late reply
- **WHEN** a driver's reply comes after its time, while the other driver or another function is being asked
- **THEN** it doesn't end that request, and whoever reads the reply it is still gets it

### Requirement: Only UPGRADE_MOTOR writes a motor driver's firmware
Valve Oil's Klipper SHALL write a closed-loop X/Y driver's firmware with `UPGRADE_MOTOR STEPPER=<x|y> FILE=<image>`, with the bytes and timing of QIDI's module. No other request SHALL start a driver's loader.

#### Scenario: A driver is written
- **WHEN** `UPGRADE_MOTOR` runs with no print running and a file of an image's size
- **THEN** the X and Y motors turn off and count as not homed, the command returns once the transfer runs, and `closed_loop <axis>.upgrade_status` follows it
- **AND** afterwards the driver has no version until it reports one, and gets its settings again

#### Scenario: Something else asks the drivers meanwhile
- **WHEN** an X or Y home, another driver command, or a second `UPGRADE_MOTOR` comes while a driver is written
- **THEN** nothing of it reaches the bus, and the console says why

#### Scenario: Klipper is told to restart meanwhile
- **WHEN** `RESTART` or `FIRMWARE_RESTART` comes while a driver is written
- **THEN** Klipper restarts once the transfer is over

#### Scenario: A driver stops answering
- **WHEN** a packet goes unanswered four times, or the driver says nothing for a minute after the last one
- **THEN** the mainboard and the other driver are back to normal, `upgrade_status` says `timeout`, and `UPGRADE_MOTOR` can run again at once

#### Scenario: A file or a printer that can't be used
- **WHEN** the file can't be read or has another size, a print is running or paused, or the command is `UPGRADE_MOTOR_V13`
- **THEN** nothing is sent to the driver, and the console says why

### Requirement: Closed-loop drivers report their temperature and stored faults
On printers with closed-loop X/Y drivers, Klipper's status SHALL give each driver's temperature in °C, with the motor on or off, and the faults stored in the driver. A driver that doesn't answer SHALL have neither, and SHALL NOT be shown with its last temperature or as having no faults. Reading them SHALL NOT delay a home or stop a print.

#### Scenario: Temperature during a print
- **WHEN** a print runs on a Max 4
- **THEN** each driver's temperature is updated about every 10 seconds, apart from while X or Y homes

#### Scenario: Driver stops answering
- **WHEN** a driver stops answering
- **THEN** its temperature is empty until it answers again

#### Scenario: Stored faults
- **WHEN** Klipper has started and a driver has an overcurrent stored in it
- **THEN** the status and one `klippy.log` line name overcurrent among that driver's stored faults, and Klipper keeps running

### Requirement: Closed-loop driver faults stop Klipper
On printers with closed-loop X/Y drivers, Klipper SHALL shut down when a driver reports overcurrent, phase loss, overvoltage, undervoltage, a position error out of tolerance, an encoder fault or overheating. The console, the VO screen and Valve Oil UI SHALL name the motor and the fault and say what to do. Missed, garbled or unknown replies SHALL NOT shut Klipper down.

#### Scenario: Fault while Klipper runs
- **WHEN** a driver reports one of those faults, during a print or not
- **THEN** Klipper shuts down, and a print in progress ends
- **AND** the console shows an error naming the motor, the fault and what to do, and the VO screen and Valve Oil UI show the same text for as long as Klipper is stopped

#### Scenario: Overcurrent on driver firmware 03.01.10.15
- **WHEN** a driver reports status 9, as firmware `03.01.10.15` does for an overcurrent
- **THEN** Klipper shuts down as above, naming overcurrent

#### Scenario: Fault while X or Y homes
- **WHEN** a driver reports a fault during an X or Y home, and the home fails
- **THEN** Klipper shuts down as above, naming the motor and the fault, rather than only failing the home

#### Scenario: Fault as Klipper starts
- **WHEN** a driver reports a fault as Klipper starts
- **THEN** the driver is rebooted once, the console says so, and Klipper shuts down as above if the driver reports a fault again

#### Scenario: Driver stops answering
- **WHEN** a driver misses four status requests in a row
- **THEN** Klipper keeps running and goes on asking, the driver's status shows it isn't connected, and the printer warnings report it until it answers

#### Scenario: Unknown status
- **WHEN** a driver reports a status with no known meaning
- **THEN** Klipper keeps running, the driver shows as not ready, and the printer warnings report it if it lasts

#### Scenario: Garbled reply
- **WHEN** a reply from a driver has a wrong checksum or length
- **THEN** it's ignored, and the request counts as unanswered

### Requirement: X/Y homes keep the bed mesh
Valve Oil's homing SHALL clear the active bed mesh only for a home that includes Z, on every printer, so a paused print whose X and Y are homed resumes on the mesh it started with.

#### Scenario: X and Y homed without Z
- **WHEN** X, Y, or both are homed without Z
- **THEN** the active bed mesh stays loaded

#### Scenario: A home that includes Z
- **WHEN** a home includes Z
- **THEN** the active bed mesh is cleared before homing

### Requirement: A home counts as homed only what it homed
Valve Oil's homing SHALL leave an axis it didn't home counted as homed only if it was homed before, on every printer, so a position Klipper never measured isn't taken as known. While a home runs, an axis it has given a made-up position SHALL be marked until a home finds it, and a cancel or print error that stops the home SHALL leave the marked axes not homed.

#### Scenario: X and Y homed with Z not homed
- **WHEN** X, Y, or both are homed while Z isn't homed, as after the motors were turned off
- **THEN** Z is still not homed afterwards, and a Y-only home, or an X-only home with Y homed, leaves the other of them as it was
- **AND** an X-only home with Y not homed homes Y too, and on the Max 4 an X-only home always homes Y with it
- **AND** on the Max 4 a Y-only home leaves X not homed, since it gives X a made-up position

#### Scenario: A home stopped before it found every axis
- **WHEN** a print is cancelled or fails while a home, on any printer, has given axes made-up positions it hasn't found yet
- **THEN** nothing moves, and the next move to the chute, cut, or print homes those axes first

#### Scenario: A home that fails outside a print
- **WHEN** a home ends with an error and it had given axes made-up positions it hadn't found
- **THEN** those axes are not homed from then on, so the next load, cut, or move to the chute homes them first
- **AND** axes the home had already found, or that were homed before and it hadn't touched, stay homed

### Requirement: X/Y homing guard
On printers with QIDI's closed-loop X/Y drivers, the X/Y homing guard SHALL stop an X or Y homing touch whose motor falls behind before its driver reports the end of the axis, and QIDI's closed-loop homing SHALL back off and touch again, homing X first when Y is stopped twice. The guard SHALL be on unless its saved variable turns it off, and during a homing move SHALL send only the position-error query, and only to the other X/Y motor's driver.

#### Scenario: Touches are no longer than the axis
- **WHEN** a closed-loop X or Y touch starts
- **THEN** it drives no further than the axis range (`position_max` minus `position_min`) and 6 mm, whether or not the guard is on
- **AND** a touch after a back-off may drive that far too, so a touch the driver ended away from the frame is followed by one that reaches it

#### Scenario: Blocked touch is stopped and retried
- **WHEN** the guard is on and, during an X or Y homing move, the other X/Y motor's position error is at least 8 electrical cycles (8192 counts) from its first read in that move
- **THEN** the guard triggers the move's endstop trsync from the host, so the mainboard stops the motors at once
- **AND** homing takes the toolhead to be at the end of that axis, backs off by `homing_retract_dist`, arms the driver again, and repeats the touch
- **AND** the console says the touch was stopped, how far the motor fell behind, and that the axis is homing again

#### Scenario: Second blocked Y touch homes X first
- **WHEN** the repeated Y touch is stopped the same way and X has not homed during this Y home
- **THEN** homing backs off Y by `homing_retract_dist`, homes X, and repeats the Y touch with X at its homed position
- **AND** the console says X homes before Y homes again

#### Scenario: Blocked touches that recovery did not clear fail homing
- **WHEN** the repeated X touch is stopped the same way, the Y touch after X homed is stopped, or a repeated Y touch is stopped after X homed during this Y home
- **THEN** homing fails with an error that names the axis, says it happened twice or again after homing X, and asks to check for obstructions and belt tension

#### Scenario: Failed touch leaves the drivers in working mode
- **WHEN** a closed-loop X or Y touch, or arming the drivers for it, raises an error, whether from the guard, a missing trigger, or anything else
- **THEN** homing runs QIDI's recover script (`SET_HOMING_STATE` 2 and `SET_HOMING_MODE` 2 on both X/Y drivers) before the error propagates
- **AND** an error from the recover script is logged and the touch's own error is the one reported
- **AND** a touch that succeeds runs the recover script once, as QIDI's homing does

#### Scenario: The run current comes back away from the frame
- **WHEN** a closed-loop X or Y touch has ended, by its driver or by the guard
- **THEN** the toolhead backs off 1 mm on the homing current before the recover script gives either motor its run current back
- **AND** after the last touch of an axis it stays there

#### Scenario: Drivers stop answering during a touch
- **WHEN** the guard is on and two position-error queries in a row go unanswered during an X or Y homing move
- **THEN** the guard triggers the move's endstop trsync from the host
- **AND** homing fails at once, without another touch, with an error saying the motor drivers stopped answering

#### Scenario: Touch ending normally
- **WHEN** the driver ends an X or Y homing move before the motor falls 8 cycles behind
- **THEN** the guard changes nothing about homing
- **AND** `klippy.log` gets one line for the move with the number of reads, unanswered requests, the time to the first reply, the first reading, and the largest deviation in counts and millimeters of belt

#### Scenario: Guard off or unsupported
- **WHEN** the saved variable `vo_homing_guard` is false, the move homes Z or probes, or the printer has no QIDI closed-loop X/Y drivers
- **THEN** the guard sends the drivers nothing and homing behaves as without it

### Requirement: X/Y homing arm check
On printers with QIDI's closed-loop X/Y drivers, while the X/Y homing guard is on, an X or Y homing touch SHALL start only once the drivers have confirmed QIDI's arm frames, asking the homing driver only while the toolhead is at rest.

#### Scenario: Touch starts once the drivers are armed
- **WHEN** the guard is on and QIDI's homing arms the drivers for an X or Y touch (`SET_HOMING_STATE` 1 on both X/Y drivers, `SET_HOMING_MODE` 1 on the homing driver)
- **THEN** the touch starts only after both drivers have acknowledged the homing state and the homing driver has acknowledged the homing mode
- **AND** the home goes on, or ends, once both drivers have answered the recover script's frames, or 1.6 s later
- **AND** QIDI's pauses between the arm and recover frames are left out, which stay while the guard is off
- **AND** on driver firmware `03.01.10.15`, only after the homing driver reports its end-of-axis detector armed and started since the arm, with no detection since
- **AND** a homing driver still armed from an earlier touch is disarmed (`SET_HOMING_MODE` 2) before the arm
- **AND** `klippy.log` gets one line saying the axis was armed and how long the drivers took to reply

#### Scenario: Drivers don't confirm the arm
- **WHEN** that confirmation doesn't come within the wait
- **THEN** homing arms once more and the console says the driver didn't confirm homing mode and is being armed again
- **AND** when the second arm isn't confirmed either, homing fails before the toolhead moves, with an error that names the axis and what was missing and asks to check the motor cables

### Requirement: G28 with several X/Y axes homes each
On Valve Oil's Klipper, a CoreXY `G28` that names several axes SHALL home each of them in turn, X, then Y, then Z, as upstream Klipper does. QIDI's Z homing retries SHALL apply to Z only.

#### Scenario: G28 X Y
- **WHEN** `G28 X Y` runs on Valve Oil's Klipper on a CoreXY printer, with no homing macro splitting the axes
- **THEN** X homes, then Y homes, and both are marked homed

#### Scenario: Z homing retry
- **WHEN** a `G28` that includes Z fails with no trigger on the Z endstop
- **THEN** Z homing is retried up to QIDI's five times, and the other axes home once as before

### Requirement: Either motor's stall ends an X or Y touch
On a CoreXY printer whose X and Y endstops are its TMC drivers' stall detection, which are the Plus 5, Q2 and Q2C, the first of the two motors to stall SHALL end an X or Y touch and stop both, since both push on the frame and the other one slips. Everything read from the touch SHALL be the homing axis's own.

#### Scenario: The other motor stalls first
- **WHEN** X homes and the stepper_y motor stalls before the stepper_x motor, or Y homes and the stepper_x motor stalls first
- **THEN** both motors stop at that stall, and the homing axis gets its position from the time of it
- **AND** `klippy.log` names the endstop that ended the touch

#### Scenario: The mainboard waits for every armed endstop
- **WHEN** the mainboard's firmware counts the endstops a move arms, as QIDI's `02.01.01.12` does
- **THEN** each touch resets that count behind both endstops, so the first one triggers, and a touch before it doesn't hold up the next

#### Scenario: The mainboard's firmware isn't known
- **WHEN** the firmware has no `endstop_sync_reset` and isn't one known to trigger at the first of two endstops
- **THEN** the homing motor alone ends the touch, as on stock, and `klippy.log` says so

#### Scenario: A motor stalls on the way
- **WHEN** either motor stalls on the way to the frame in an axis's first touch
- **THEN** its second touch, which starts near where the first ended, finds the frame

#### Scenario: Exact homing learns again
- **WHEN** a printer first homes with either motor ending its touches
- **THEN** exact homing doesn't use what it learned from homes that one motor ended, and learns from new ones

### Requirement: Plus 5 motion follows its own hardware
On the Plus 5, Valve Oil's macros SHALL use the Plus 5's homing sequence, positions, cutter, wiper, and waste-chute coordinates under the same macro names as on the Max 4, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Plus 5 homing uses QIDI's sensorless currents without staging moves
- **WHEN** X or Y homes on a Plus 5
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, Y, and X
- **AND** both X/Y drivers use QIDI's homing current during the home, `run_current` is restored afterwards, and each axis backs off as QIDI's Plus 5 macros do
- **AND** no closed-loop homing mode or enforce-mode command is sent

#### Scenario: Plus 5 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, park, or print-start moves run on a Plus 5
- **THEN** they use the Plus 5's coordinates, all inside its configured X −7–326 and Y −5–340 travel

#### Scenario: Plus 5 rear moves stay inside the chute window
- **WHEN** a Valve Oil macro or a project Plus 5 slicer pack moves the toolhead behind Y 320 on a Plus 5
- **THEN** the toolhead stays between X 75 and X 231 for the whole move, including where it crosses Y 320
- **AND** a move from behind Y 320 onto the bed comes straight forward to Y 320 first, including the travel after a filament change, pause, or cancelled part, and before probing

#### Scenario: Plus 5 cut presses the cutter once
- **WHEN** the filament is cut on a Plus 5, by QIDI's tool change and unload or by Valve Oil's macros
- **THEN** the toolhead presses the Plus 5 cutter once at QIDI's Plus 5 cutter speed, 83 mm/s, without QIDI's held presses, as every printer's cut does

#### Scenario: Plus 5 chute approach is fast up to the chute entrance
- **WHEN** QIDI's or Valve Oil's move to the waste chute runs on a Plus 5
- **THEN** from the bed the toolhead moves in one diagonal move at the Plus 5's top speed to the chute entrance at X 77 Y 320, then pushes from Y 320 into the chute

#### Scenario: Max 4 chute approach is one straight move to the chute entrance
- **WHEN** QIDI's or Valve Oil's move to the waste chute runs on a Max 4 from the bed
- **THEN** the toolhead moves in one diagonal move at the Max 4's top speed to the chute entrance at X 116 Y 383, then pushes in to Y 403 and slides along the chute to X 135, as QIDI's Max 4 macros do

#### Scenario: Plus 5 mainboard fan runs with the X/Y motors
- **WHEN** any X, Y, or Z motor is on on a Plus 5
- **THEN** the mainboard fan runs, where QIDI ran it only with the Z motors

#### Scenario: Plus 5 X/Y drivers switch at 400 V/µs
- **WHEN** Klipper starts on a Plus 5 with Valve Oil installed
- **THEN** both TMC2240 X/Y drivers run with `slope_control` 2, and QIDI's `printer.cfg` driver sections are unchanged

#### Scenario: Plus 5 top speed and probing travel are 450 mm/s
- **WHEN** install or update runs on a Plus 5
- **THEN** `max_velocity` at QIDI's 600 or this project's earlier 400, Z tilt `speed` and bed mesh `speed` at QIDI's 150 or this project's earlier 565 or 400, and any of them above 450, including an operator's own value, become 450
- **AND** a different value at or below 450 is left unchanged
- **AND** uninstall restores QIDI's value where this project set it, and otherwise the value the operator had

#### Scenario: Plus 5 slicer start uses its own prime line
- **WHEN** a print sliced with the project's Plus 5 OrcaSlicer or QIDI Studio pack starts
- **THEN** its start path follows the Plus 5 start-print contract, including the Plus 5 prime line and `M1006 Z` temperature compensation

### Requirement: Plus 5 and Smart 5 extruder current
On the Plus 5 and Smart 5, Valve Oil SHALL run the extruder motor at 0.7 A, below QIDI's 0.857 A, so its toolhead driver doesn't overheat in a hot chamber.

#### Scenario: Extruder runs at 0.7 A
- **WHEN** Klipper starts on a Plus 5 or Smart 5 with Valve Oil installed
- **THEN** the TMC2209 extruder driver's `run_current` is 0.7 A, where QIDI set 0.857 A

#### Scenario: An install at 0.6 A moves to 0.7 A
- **WHEN** Valve Oil is installed over a release that set the extruder to 0.6 A (26.11.23.3 to 26.11.29.1)
- **THEN** the extruder's `run_current` becomes 0.7 A
- **AND** uninstall puts back QIDI's 0.857 A

### Requirement: Smart 5 motion follows its own hardware
On the Smart 5, Valve Oil's macros SHALL use the Smart 5's homing sequence, positions, cutter, wiper, scrape, and waste-chute coordinates under the same macro names as on the other printers, and SHALL issue no TMC driver or QIDI closed-loop driver command.

#### Scenario: Smart 5 homing uses QIDI's touches without staging moves
- **WHEN** X or Y homes on a Smart 5
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, Y, and X
- **AND** each axis's first touch is QIDI's single touch at QIDI's homing current and its second QIDI's checked second homing, and each backs off 20 mm
- **AND** no `SET_TMC_CURRENT`, closed-loop homing mode, or enforce-mode command is sent

#### Scenario: Smart 5 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, scrape, park, or print-start moves run on a Smart 5
- **THEN** they use the Smart 5's coordinates, all inside its configured X −2–185 and Y −4–200 travel

#### Scenario: Smart 5 rear moves stay inside its chute window
- **WHEN** a Valve Oil macro or a project Smart 5 slicer pack moves the toolhead behind Y 180 on a Smart 5
- **THEN** the toolhead stays between X 66 and X 100 for the whole move, including where it crosses Y 180
- **AND** a move from behind Y 180 onto the bed comes straight forward to Y 180 first, including the travel after a filament change, pause, or cancelled part, and before probing

#### Scenario: Smart 5 leaves the chute after a finished load, unload, eject, cancel, or print end
- **WHEN** a QIDI Box or external spool load, unload, or eject finishes at the waste chute between prints, from Valve Oil UI, the VO screen, or the console, or `CANCEL_PRINT` parks at the chute, or a print ends with Valve Oil's end G-code
- **THEN** the toolhead then comes straight forward along Y, keeping X, to Y 169, clear of the rear window
- **AND** a filament change or unload during a print that goes on printing, and a flow that pauses for the operator, waits for filament, or is stopped stay at the chute

#### Scenario: Smart 5 rear-bed scrape follows the probed strip height
- **WHEN** Valve Oil's print start scrapes the nozzle behind the bed on a Smart 5
- **THEN** it probes the strip once and scrapes 0.1 mm above the probed height, as QIDI's Smart 5 nozzle clean does

#### Scenario: Smart 5 top speed and probing travel are 350 mm/s and homing values stay at QIDI's
- **WHEN** install or update runs on a Smart 5
- **THEN** `max_velocity` at QIDI's 400 and bed mesh `speed` at QIDI's 150, or either above 350, including an operator's own value, become 350, and a lower one is kept
- **AND** uninstall puts back the values it changed, while they are still 350
- **AND** X/Y homing speeds and retract distances, and Z homing retract keep the Smart 5's own values

#### Scenario: Smart 5 slicer start keeps the prime line clear of the cutter
- **WHEN** a print sliced with the project's Smart 5 OrcaSlicer or QIDI Studio pack starts
- **THEN** its start path follows the Smart 5 start-print contract, with no chamber command, and the prime line stays at or left of X 160 whichever way it runs

### Requirement: Smart 5 motor currents stay within limits
On the Smart 5, whose mainboard drives the X, Y and Z motors itself and has no highest current, Valve Oil's Klipper SHALL give a motor only a current from 0.1 to 2.0625 A, and SHALL check every value of `[cuc x]`, `[cuc y]` and `[cuc z]` before the mainboard gets it.

#### Scenario: A current outside the limits
- **WHEN** `SET_CUC_CURRENT` has a `CURRENT` below 0.1 or above 2.0625, or one that isn't a number
- **THEN** the command fails with an error that gives the limits, and the motor keeps its current

#### Scenario: A value the mainboard can't use
- **WHEN** Klipper starts with a motor number, microsteps, current, stall threshold, or gain in `[cuc x]` that the mainboard can't use
- **THEN** Klipper doesn't start, and the error names the section and the value's limits
- **AND** the mainboard isn't shut down for it

#### Scenario: A stall threshold that can't tell a stall
- **WHEN** Klipper starts with an `ec` from 0.001 to 1000 that is below 8 or above 25
- **THEN** Klipper starts, the mainboard gets 8 or 25, and `klippy.log` says so

#### Scenario: A home that fails
- **WHEN** an X or Y home ends with an error while X and Y have their homing current
- **THEN** both get their run current as the motors turn off, where QIDI's module waits for the next home that works

#### Scenario: Klipper restarts during a home
- **WHEN** Klipper restarts while X and Y have their homing current
- **THEN** both motors get the current from `printer.cfg` as Klipper starts

#### Scenario: Klipper without Valve Oil's library
- **WHEN** Klipper starts on a Smart 5 and can't load `vo_klippy.so`
- **THEN** Klipper still starts, gives the X, Y and Z motors no current, and fails an X or Y home with an error that says to reinstall Valve Oil

### Requirement: Smart 5 X and Y home by motor stall
On the Smart 5, an X or Y touch SHALL end where the mainboard saw the motor stall, and only when the mainboard's account of the touch agrees that it did. Anything else SHALL fail the home.

#### Scenario: The motor stalls at the end of the axis
- **WHEN** X or Y homes and its motor stalls
- **THEN** the axis is taken to be where the toolhead was at the mainboard's time of the stall

#### Scenario: The mainboard has Valve Oil's stall detector
- **WHEN** Klipper connects to a mainboard whose firmware has Valve Oil's stall detector, also after a restart
- **THEN** it sets the limit of X and Y and reads it back, and `klippy.log` has how far behind the motor was after each touch
- **AND** both motors get 0.6 A as a touch begins, whatever the macros before it set, and QIDI's detector a threshold of at least 18
- **AND** a motor that had more than 0.6 A before the touch has it again after it, so a home without the macros leaves the run current

#### Scenario: The mainboard doesn't have it or can't be asked
- **WHEN** the mainboard runs other firmware, or the limit can't be written or read back
- **THEN** Klipper starts, X and Y home with QIDI's stall detector, current, and threshold, and `klippy.log` says so
- **AND** a limit that can't be read back is switched off

#### Scenario: The account of a touch is lost or can't be true
- **WHEN** the mainboard doesn't answer how a touch ended, says it is still watching, or gives a time outside the touch
- **THEN** the home fails with an error, X and Y don't count as homed, and the motors follow the next move

#### Scenario: A motor looks stalled as soon as it turns
- **WHEN** two touches of an axis in a row end within 0.02 s of their start
- **THEN** the home fails after the second one, with an error that says the motor looks stalled as soon as it turns
- **AND** the toolhead isn't moved away for another try

#### Scenario: Touches keep ending in the middle of the bed
- **WHEN** the touch that checks another, on the Smart 5 or the Max 4, ends less than halfway back to where that one ended, twice in one home
- **THEN** the home fails with an error that says the motor looked stalled before the toolhead was back at the end of the axis
- **AND** the toolhead isn't moved away after either of them

#### Scenario: Something soft is in the toolhead's way
- **WHEN** on the Max 4 three touches in a row each end 2 to 15 mm past where the one before ended, as against a towel that pushes the toolhead back
- **THEN** the home fails with an error that says something in the toolhead's way keeps pushing it back
- **AND** the Smart 5 goes on trying, since QIDI's stall detector there can let the motor slip that far at the frame itself

#### Scenario: The mainboard's connection is lost during a touch
- **WHEN** the mainboard hears nothing from Klipper during a touch
- **THEN** it stops the motors by itself

### Requirement: Motors off between prints
Valve Oil configuration SHALL turn the motors off with `M84` once nothing has moved or run for the minutes `vo_motors_off_minutes` sets, unless a print is running or paused, and the console SHALL say so. It SHALL NOT change heaters, fans, or QIDI's idle timeout, and SHALL NOT move the bed first.

#### Scenario: Idle after a move
- **WHEN** a home, a manual move, or a calibration ends and nothing moves or runs for the set minutes with no print running or paused
- **THEN** `M84` runs once and the console says the motors are off
- **AND** heater targets and fan speeds are unchanged

#### Scenario: Activity restarts the count
- **WHEN** something moves or a command runs before the time is up
- **THEN** the count starts again after it ends

#### Scenario: A print in progress
- **WHEN** a print is running or paused
- **THEN** the motors stay on however long nothing moves

#### Scenario: Something may still need the motors
- **WHEN** the time is up while a command runs, a manual Z calibration is open, the printer is ready for a lubrication job, QIDI's Box code runs a flow or a tool change, or a Box slot motor is still turning
- **THEN** the motors turn off only once that has ended

#### Scenario: Motors already off
- **WHEN** every motor is already off when the time is up
- **THEN** nothing runs and the console says nothing

### Requirement: Motors off setting
The saved variable `vo_motors_off_minutes` SHALL be `0`, `5` (the default), `10`, `30`, or `60`, and any other value SHALL count as `5`. A change SHALL apply from the next move or command. Valve Oil UI and the VO screen SHALL show it in Settings as Never, 5, 10, 30, and 60 minutes.

#### Scenario: Never
- **WHEN** `vo_motors_off_minutes` is `0`
- **THEN** the motors stay on until QIDI's idle timeout or the end of a print turns them off

#### Scenario: A value the settings don't offer
- **WHEN** `vo_motors_off_minutes` is `15`
- **THEN** the motors turn off after 5 minutes, and Valve Oil UI and the VO screen show 5 minutes

### Requirement: The printer gets ready for a lubrication job
To get ready for oiling its rods or greasing its screws, the printer SHALL home the axes that aren't homed, X and Y together before Z, then park the toolhead at the waste chute the way every chute move goes. Only then SHALL the bed move, up to just below the nozzle's height for the screws, and to the middle of its travel for the rods unless it is lower. The nozzle, bed, and chamber targets SHALL stay as they were.

#### Scenario: Ready for the screws
- **WHEN** an operator gets an idle printer ready to have its screws greased
- **THEN** the printer homes, the toolhead parks at the chute, and the bed then goes up and stays there

#### Scenario: Ready for the rods
- **WHEN** an operator gets an idle printer ready to have its rods oiled
- **THEN** the printer homes, the toolhead parks at the chute, and the bed goes halfway down

### Requirement: The motors stay on during a lubrication job
Once the printer is ready for a lubrication job, the motors SHALL stay on, so that the toolhead and the bed stay where they are, until the job is recorded, a print starts, or 30 minutes pass without a move.

#### Scenario: The operator takes a while
- **WHEN** the operator works for 10 minutes after the printer got ready
- **THEN** the next move starts from where the printer stands, without homing again

#### Scenario: Left open
- **WHEN** 30 minutes pass without a move
- **THEN** the motors turn off as after any move, nothing is recorded, and the job starts with getting ready again

### Requirement: The printer spreads oil along the X and Y rods
Once ready, the printer SHALL spread the oil on request, sliding the toolhead back and forth along X and along Y several times at no more than its homing speed, then parking it at the waste chute again. On every printer the sweeps SHALL stay in front of the area behind the bed and off the cutter's side of the bed.

#### Scenario: Oil spread
- **WHEN** the operator starts spreading the oil and the sweeps finish
- **THEN** the toolhead has slid along both axes without going to the cutter's side, or behind the bed other than at the chute, and the rods are recorded as oiled

#### Scenario: Stopped partway
- **WHEN** the operator stops the sweeps
- **THEN** the toolhead slows to a stop within a second and stays there, and the rods aren't recorded as oiled

#### Scenario: The page closes or loses its connection
- **WHEN** the client that started the sweeps closes or loses its connection
- **THEN** the sweeps carry on to their end and are recorded, and any client can stop them meanwhile

### Requirement: The printer moves the bed for greasing its screws
Once ready, the printer SHALL lower the bed to near the bottom of its travel and raise it again, one move for each request, at the speed the printer's own bed moves use, with the toolhead still at the waste chute. The screws SHALL be recorded as greased once the bed has gone down and come back up.

#### Scenario: Down and up
- **WHEN** the operator greases what shows, lowers the bed, greases the rest, and raises the bed again
- **THEN** each move waits for its own request, and the screws are recorded as greased when the second one ends

#### Scenario: Left down
- **WHEN** the operator lowers the bed and leaves it there
- **THEN** the screws aren't recorded as greased

#### Scenario: Stopped partway
- **WHEN** the operator stops the bed
- **THEN** it slows to a stop within a second, and the same move is offered again

### Requirement: Lubrication moves run only between prints
The printer SHALL refuse a lubrication move, with a message that says why, while a print is printing or paused, while filament dries on the bed, while a QIDI Box flow runs or waits, while the installer holds its lock, and when the printer isn't ready for that job or another of its moves comes first. A refused move SHALL move nothing. A print started during a lubrication move SHALL start after it ends.

#### Scenario: A print is paused
- **WHEN** a lubrication move is asked for while a print is paused
- **THEN** it is refused, nothing moves, and the print resumes as before

#### Scenario: Both screens ask for the same move
- **WHEN** Valve Oil UI and the VO screen both ask to spread the oil before the first request has started
- **THEN** the oil is spread once, and the second request is refused

### Requirement: A lubrication move that doesn't finish records nothing
A lubrication move that is stopped, fails, or is cut short by Klipper SHALL record nothing. A stop during a home SHALL take effect once the home has ended.

#### Scenario: Stopped while homing
- **WHEN** the operator stops the printer while it homes to get ready
- **THEN** it finishes homing, and neither the toolhead nor the bed moves after that

#### Scenario: Klipper stops during a move
- **WHEN** Klipper stops or restarts during a lubrication move
- **THEN** nothing moves again by itself, and the job keeps its earlier date

### Requirement: The printer keeps when it was lubricated
The printer SHALL keep, for the rods and for the screws, when they were last done and how often to remind of them, through a Klipper restart, a power cut, an update, and a reinstall. An operator SHALL be able to record a job as done without moving anything, and undo the last record.

#### Scenario: Valve Oil is updated
- **WHEN** Valve Oil is updated or installed again
- **THEN** both jobs keep their dates and reminders

#### Scenario: Recorded by mistake
- **WHEN** the operator records a job as done and then undoes it
- **THEN** the job has its earlier date again, and is due if it was

### Requirement: The operator chooses how often to be reminded
The reminder SHALL be 2 weeks, 4 weeks, or 2 months for the rods, 1, 2, or 3 months for the screws, or never. It SHALL start at 4 weeks and 3 months on every printer.

#### Scenario: Reminder off
- **WHEN** the operator sets a job's reminder to never
- **THEN** the job is never due, and its last date stays

### Requirement: A lubrication job is due after its time and a print
A job SHALL be due once its time has passed since it was last done or skipped, and only if the printer has started a print since it was last done.

#### Scenario: An idle printer
- **WHEN** the rods were oiled 10 weeks ago and nothing has printed since
- **THEN** oiling the rods isn't due, and it becomes due when a print starts

#### Scenario: First install on an older printer
- **WHEN** Valve Oil with this feature is first installed on a printer in use for a year
- **THEN** neither job is due that day, and both say that no date is recorded

#### Scenario: Skipped
- **WHEN** a due job is skipped
- **THEN** it isn't due again until its whole time has passed once more, and its last date stays

#### Scenario: The printer's clock is wrong
- **WHEN** the clock reads earlier than a job's last date, as before the printer has set its time after a power cut
- **THEN** the job isn't due, and its date stays

### Requirement: Hotend fan pin
On every printer, the saved variable `vo_hotend_fan_pin` SHALL choose the hotend fan's toolhead board pin, QIDI's (`THR:PA15` on the Max 4, `THR:PA11` on the others) or `THR:PB10`, in any letter case, from Klipper's next start. Unset, `printer.cfg`'s pin SHALL be used. A value that can't be used SHALL be ignored with a `klippy.log` warning. Valve Oil UI SHALL offer only the printer's own two pins.

#### Scenario: Fan wired to PB10
- **WHEN** `vo_hotend_fan_pin` is `thr:pb10` and Klipper starts
- **THEN** the hotend fan runs on `THR:PB10`, and its speed is still checked on QIDI's tachometer pin unless the speed check is off

#### Scenario: Unset or QIDI's pin
- **WHEN** `vo_hotend_fan_pin` is unset, or the printer's own QIDI pin
- **THEN** the hotend fan uses `printer.cfg`'s pin when unset, and QIDI's when set to it

#### Scenario: Unusable value
- **WHEN** `vo_hotend_fan_pin` is any other value, another printer's QIDI pin included
- **THEN** the hotend fan uses `printer.cfg`'s pin and `klippy.log` says the value was ignored

#### Scenario: Another fan on the pin
- **WHEN** `vo_hotend_fan_pin` is `thr:pb10` and another section of the config uses `THR:PB10`
- **THEN** Klipper starts with the hotend fan on `printer.cfg`'s pin and its speed checked, and `klippy.log` names the section

#### Scenario: Hand-edited pin
- **WHEN** `vo_hotend_fan_pin` is unset and `printer.cfg` has `THR:PB10` when Klipper starts
- **THEN** the hotend fan runs on `THR:PB10`, `vo_hotend_fan_pin` is saved as `thr:pb10` once Klipper is ready, and Valve Oil UI shows **THR:PB10**

#### Scenario: Survives updates
- **WHEN** Valve Oil updates, or a QIDI firmware update resets `printer.cfg` and `saved_variables.cfg`
- **THEN** the saved choice is still in effect after the next Klipper start

### Requirement: Hotend fan speed check
On every printer, the saved variable `vo_hotend_fan_speed_check` set to `0` SHALL run the hotend fan with no speed check from Klipper's next start, for a fan that can't report its speed. Unset, or with a value that doesn't say off, the check SHALL stay as `printer.cfg` has it. Valve Oil UI SHALL say that nothing notices a stopped fan with the check off.

#### Scenario: Fan with two wires
- **WHEN** `vo_hotend_fan_speed_check` is `0` and the nozzle stays hot
- **THEN** the hotend fan runs, and Klipper doesn't shut down for its speed

#### Scenario: Default
- **WHEN** nothing is saved, `printer.cfg` is QIDI's, and the fan reports no speed while the nozzle is hot
- **THEN** Klipper shuts down with `QDE_002_002`

#### Scenario: Saved pin not in use
- **WHEN** `vo_hotend_fan_speed_check` is `0` and `vo_hotend_fan_pin` is a pin that can't be set
- **THEN** the fan's speed is still checked

#### Scenario: Tachometer taken out by hand
- **WHEN** `vo_hotend_fan_speed_check` is unset and `printer.cfg` has no `tachometer_pin` for the hotend fan when Klipper starts
- **THEN** it is saved as `0` once Klipper is ready, and the fan still runs with no speed check after a QIDI firmware update puts the option back

### Requirement: Max 4 mainboard fan speed
On the Max 4, Valve Oil's configuration SHALL let the saved variable `vo_board_fan_speed` set the mainboard fan (`controller_fan board_fan`) speed in %, from 60 to 100, within about a second of the variable changing and without a restart. Where `printer.cfg` leaves the fan's idle speed to follow its speed, the idle speed SHALL follow too. Without the variable, or with any other value, the fan SHALL keep `printer.cfg`'s speeds. Valve Oil UI SHALL show the setting on the Max 4 only.

#### Scenario: Faster mainboard fan
- **WHEN** `vo_board_fan_speed` is saved as `80` while the Z motors are on
- **THEN** the mainboard fan runs at 80% within about a second, and again at the next Klipper start

#### Scenario: Unusable value
- **WHEN** `vo_board_fan_speed` is below `60`, above `100`, or not a number
- **THEN** the fan keeps `printer.cfg`'s speed and `klippy.log` says the value was ignored

#### Scenario: Setting removed
- **WHEN** `vo_board_fan_speed` was applied and is then removed
- **THEN** the fan goes back to `printer.cfg`'s speed

### Requirement: Max 4 Z motors stay quiet while printing
On the Max 4, both Z motor drivers SHALL stay in the quiet StealthChop mode `printer.cfg` sets while a print runs, where QIDI switches them to the louder SpreadCycle. The saved variable `vo_quiet_z_motors` set to `0` SHALL bring QIDI's switch back, taking effect at the next print start or resume. Both drivers SHALL always be in the same mode. Valve Oil UI's Settings and the VO screen's Settings → Printer SHALL show the setting on the Max 4 only, on while nothing is saved.

#### Scenario: Unset
- **WHEN** a Max 4 print starts, pauses, and resumes with `vo_quiet_z_motors` unset
- **THEN** both Z drivers stay in StealthChop throughout

#### Scenario: Turned off
- **WHEN** `vo_quiet_z_motors` is `0` and a Max 4 print starts, pauses, and resumes
- **THEN** both Z drivers run in SpreadCycle while it prints and in StealthChop while it's paused

### Requirement: Q2 motion follows its own hardware
On the Q2, Valve Oil's macros SHALL use QIDI's Q2 homing sequence, positions, wiper, and scrape moves, and QIDI's Q2 cutter and waste-chute positions, under the same macro names as on the other printers, at QIDI's Q2 speeds and accelerations except in the common moves, which keep their own speeds and accelerations up to the Q2's top speed, QIDI's fastest Q2 travel speed, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Q2 homing keeps QIDI's sequence without staging moves
- **WHEN** X or Y homes on a Q2
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, and Y, as QIDI's Q2 does, and then X again, as on every printer
- **AND** both X/Y drivers use QIDI's 0.9 A homing current during each home, `run_current` is restored afterwards, and each axis backs off 10 mm as QIDI's Q2 macros do
- **AND** a full home first lowers the bed 5 mm and waits 2 seconds, as QIDI's does
- **AND** an axis a full home has given a made-up position counts as unhomed until a home finds it, so X alone homes Y first while Y's position is made up, and Z alone is a full home while X's or Y's is, and a lazy home (`G28 O`, as before the cut and the move to the chute, QIDI's names included) homes it again; a lazy home left with Z and one of X and Y is a full home

#### Scenario: Q2 cut presses at QIDI's cutter position
- **WHEN** the filament is cut on a Q2, by QIDI's tool change and unload or by Valve Oil's macros
- **THEN** the toolhead homes only X and Y if they aren't homed, and presses the front-left cutter once to QIDI's X -0.5, without QIDI's second press and 1 second holds, as every printer's cut does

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

#### Scenario: Q2 X/Y drivers switch at 400 V/µs
- **WHEN** Klipper starts on a Q2 or Q2C with Valve Oil installed
- **THEN** both TMC2240 X/Y drivers run with `slope_control` 2, and QIDI's `printer.cfg` driver sections are unchanged

#### Scenario: Q2 top speed is QIDI's fastest Q2 travel and homing values stay at QIDI's
- **WHEN** install or update runs on a Q2
- **THEN** `max_velocity` at QIDI's 600, or any value above 500, including an operator's own value, becomes 500, the fastest X/Y travel in QIDI's Q2 macros, and a lower one is kept
- **AND** uninstall puts back the value it changed, while it is still 500
- **AND** X/Y homing speeds and Z homing retract keep the Q2's own values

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

### Requirement: Z 0 comes from touches that agree
After Z's first touch, homing SHALL touch the bed three more times, and the last of them sets Z 0. All three SHALL be within 0.03 mm of each other, which is QIDI's own limit for the first two. When they aren't, homing SHALL repeat the check, with the load cell zeroed off the bed before each touch, and SHALL fail with an error after 10 checks in a row that fail. A home that fails SHALL leave Z unhomed. This holds for every home of Z, whoever asks for it, on every printer.

#### Scenario: The touches agree
- **WHEN** the two checking touches and the last one are within 0.03 mm of each other
- **THEN** Z homes with the last touch at Z 0, in the time and with the commands of QIDI's check

#### Scenario: The last touch ends in the air
- **WHEN** the load cell's rest drifts past the threshold after the checking touches, such as on a nozzle that is still warming up, or one reading is far off
- **THEN** Z 0 isn't set from that touch, and homing checks again from new zeros

#### Scenario: The checking touches disagree
- **WHEN** the two checking touches are 0.03 mm or more apart
- **THEN** homing makes no last touch, and checks again from new zeros

#### Scenario: The touches never agree
- **WHEN** 10 checks in a row fail
- **THEN** homing fails with an error that says how far apart the last touches were and what to check
- **AND** Z isn't homed, and nothing moves it until the next home

### Requirement: X and Y homes end at one spot
A home ends where the motor's stall is noticed, up to 0.1 mm early or late, while a motor can stand only where its electrical cycle lets it, every 0.78 mm of belt. After every home that leaves X and Y homed, and with the toolhead standing still, Valve Oil's Klipper SHALL read both motors' electrical angles and SHALL correct its X and Y position so that the motors stand where they stood after this printer's first homes. It SHALL move nothing for it, and a home SHALL NOT fail for it.

#### Scenario: A Max 4's motors slip against the frame
- **WHEN** a motor loses one or more whole cycles to the frame as X or Y homes on the Max 4
- **THEN** where it stands is read in its whole turn, 39 mm of belt, from its driver's encoder, without the cycles the driver's position error keeps
- **AND** X and Y are corrected for the lost cycles too

#### Scenario: A power cut moves where a Max 4's encoders count from
- **WHEN** X and Y home for the first time after the printer was off, or after `UPGRADE_MOTOR` wrote a driver, which moves each encoder's count by some whole cycles
- **THEN** each motor's place is taken to be the whole cycle nearest to the one learned, with X within 0.2 mm
- **AND** every home of a print uses the same one
- **AND** with no print running, the middle of the homes since then decides after three of them, and for good after five

#### Scenario: The first homes
- **WHEN** fewer than five homes since Valve Oil first ran, or since the axes' end positions, the motors' steps, or whose firmware the Max 4's motor drivers run changed, agree on where the motors stand
- **THEN** a home stays as it ended, and where the motors stand is saved with Klipper's variables

#### Scenario: A home once that's learned
- **WHEN** each motor stands within 0.3 of a cycle of where it should, or within 1.5 mm of belt on the Max 4
- **THEN** Klipper's X and Y are corrected by what the two motors are off
- **AND** `klippy.log` and `vo_homes.log` say by how much

#### Scenario: A home too far off to tell
- **WHEN** a motor stands further off than that, which could be from either side
- **THEN** the home stays as it ended, and both logs say so

#### Scenario: The belts were tightened
- **WHEN** the last 20 homes agree on a place further than 0.2 of a cycle from the one learned, or 0.6 mm of belt on the Max 4
- **THEN** the homes after them are corrected to the new one

#### Scenario: A motor's angle can't be read
- **WHEN** the driver or the mainboard doesn't answer, or phase correction doesn't know it
- **THEN** the home stays as it ended, and `klippy.log` says why

### Requirement: Every printer homes X and Y in the same order, clear of the rear
Valve Oil's homing SHALL home Y, then X in every full or X/Y home, on every supported printer, from anywhere the toolhead can be, then both again except on the Max 4, whose every X or Y home already touches twice. Each touch SHALL keep the printer's own homing currents, back-offs, homing modes, and speeds, and the Max 4's closed-loop handling and X/Y homing guard. X SHALL never move behind the bed's rear edge while it homes. The command order is in `openspec/contracts/gcode-paths/`.

#### Scenario: A full or X/Y home from the chute
- **WHEN** the toolhead is in or at the waste chute, or anywhere on the bed, and a full or X/Y home runs
- **THEN** Y homes first, toward the front, so the toolhead comes straight forward out of the chute before X moves
- **AND** X then homes, and on every printer but the Max 4 Y and X home again, each backing off as the printer's homing does, and a full home goes on to Z

#### Scenario: X homed alone
- **WHEN** X homes alone, by `G28 X`, by a lazy home with Y homed and X not, as before the cut and the move to the chute, or by a QIDI Box flow
- **THEN** with Y homed and the toolhead behind the bed, the toolhead first comes straight forward along Y to the bed's rear edge, keeping X, then X homes
- **AND** with Y not homed, it is an X/Y home, Y first
- **AND** on the Max 4, whose homing gives both X and Y a made-up position, it is always an X/Y home

### Requirement: The beeper plays notes
Valve Oil configuration SHALL set the beeper's pin up to switch at a note's frequency in place of QIDI's on/off `[output_pin beeper]`, on every printer and firmware except the Max 4's `01.01.06.03` and `01.01.06.04`, whose `[smart_output_pin beeper]` needs QIDI's section. A beeper section the operator changed SHALL be left as it is, and Klipper SHALL NOT start with two sections for the beeper's pin. A beeper left on/off SHALL play every note at the buzzer's own pitch.

#### Scenario: A beeper the operator changed
- **WHEN** the operator changed `[output_pin beeper]` in `printer.cfg` and Valve Oil installs
- **THEN** the install leaves the section, Klipper starts, and `M300` beeps each note at the buzzer's own pitch

### Requirement: M300 plays a note
`M300 [S<Hz>] [P<ms>]` SHALL play a note on the beeper in the G-code stream on every printer, 1000 Hz for 100 ms by default, with `S0` a rest, and the commands after it SHALL wait for it as they do for `G4`. A note that starts as the one before it ends SHALL change pitch with no gap, and the same pitch twice SHALL sound as two notes. Every note and rest SHALL last at least 100 ms, and the beeper SHALL end off.

#### Scenario: A song in a print
- **WHEN** a print file holds a run of `M300` notes and rests between moves
- **THEN** the beeper plays each note's pitch for its length, the next move waits for the song, the print completes, and the beeper ends off

### Requirement: M300 never stops a print
`M300` SHALL NOT raise an error. A frequency outside 20 to 5000 Hz SHALL play at the nearest end, and an `S` or `P` that isn't a number SHALL take its default.

#### Scenario: A note out of range
- **WHEN** a print runs `M300 S99999 P20`
- **THEN** the beeper plays 5000 Hz for 100 ms and the print carries on

### Requirement: QIDI's chute wipe and stream delay sweep start clear of the rear
QIDI's `WIPE_NOZZLE_DROP` SHALL start at the waste chute, and QIDI's `TEST_STREAM_DELAY` SHALL start in front of the printer's rear windows, on every printer, from anywhere the toolhead can be with X and Y homed. Sent where QIDI sends them, at the chute and over the bed, they SHALL run as QIDI's do.

#### Scenario: WIPE_NOZZLE_DROP away from the chute
- **WHEN** `WIPE_NOZZLE_DROP` runs with X and Y homed and the toolhead away from the chute, such as at the cutter
- **THEN** the toolhead moves to the chute the way Valve Oil's moves to the chute go, then QIDI's wipe runs
- **AND** at the chute, as QIDI's Box flows send it, nothing moves before QIDI's wipe

#### Scenario: TEST_STREAM_DELAY from behind the bed
- **WHEN** `TEST_STREAM_DELAY` runs above Z 5 with the toolhead behind the printer's rear windows, such as at the chute
- **THEN** the toolhead first comes straight forward along Y, keeping X, to where the moves to the chute leave the rear, then QIDI's sweep along X runs there
- **AND** in front of the rear windows the sweep runs at the toolhead's Y as QIDI's does, and below Z 5 it is refused as QIDI's is

### Requirement: Levelling and the mesh leave the chute first
`Z_TILT_ADJUST`, `BED_MESH_CALIBRATE`, and `SCREWS_TILT_CALCULATE` SHALL first bring the toolhead straight forward along Y, keeping X, to the bed's rear edge when X and Y are homed and the toolhead is behind it, whoever sends them. In front of the bed's rear edge they SHALL start as Klipper's do.

#### Scenario: Levelling from the chute
- **WHEN** the operator sends `Z_TILT_ADJUST` or `BED_MESH_CALIBRATE` with X and Y homed and the toolhead parked at the chute, such as right after a print
- **THEN** the toolhead first comes straight forward to the bed's rear edge, then travels to the first probe point
- **AND** with X and Y not homed, Klipper refuses the command's moves as before

### Requirement: Quiet hours run between two hours
With `vo_quiet_hours` saved on, quiet hours SHALL run from the hour `vo_quiet_hours_start` to the hour `vo_quiet_hours_end` on the printer's clock, in its time zone, across midnight when the end is earlier, and SHALL never run when the two are the same. They SHALL start and end within a second of the hour or of the setting changing, and a Klipper restart inside them SHALL start them again.

#### Scenario: Across midnight
- **WHEN** quiet hours are set from 22 to 8
- **THEN** they run at 23:00 and at 07:00, and not at noon

#### Scenario: The same hour
- **WHEN** the start and end hours are the same
- **THEN** quiet hours never run

### Requirement: Quiet hours slow a running print
While quiet hours run, a running print's moves along X or Y SHALL run at `vo_quiet_hours_speed` percent of the speed they ask for, and its acceleration SHALL be that percent of the acceleration the print last asked for, whatever M204 or SET_VELOCITY_LIMIT ACCEL it sends. Moves along Z or E alone, M220's speed factor, and moves outside a running print SHALL be unchanged. When they end or the print stops running, it SHALL get back the acceleration it last asked for.

#### Scenario: A print through the night
- **WHEN** quiet hours run from 22 to 8 at 50% and a print runs at 23:00
- **THEN** its moves along X or Y run at half their speed and its acceleration is half of what it asks for, while its retracts keep their speed
- **AND** at 08:00 its moves run at the speed and acceleration it asks for

#### Scenario: A paused print
- **WHEN** a print is paused inside quiet hours
- **THEN** moves the operator makes run at the speed they ask for

### Requirement: Quiet hours hold the exhaust fan down
While quiet hours run, the exhaust fan SHALL run no faster than `vo_quiet_hours_exhaust` percent, whether the print file or the operator asks for more. When they end, it SHALL get back the last speed asked for, unless it was turned down or off meanwhile. The part cooling, auxiliary, hotend, and board fans SHALL be unchanged.

#### Scenario: The print asks for more
- **WHEN** quiet hours with a 40% limit start while the exhaust fan runs at 100%
- **THEN** the fan runs at 40%, and at 40% again when the print asks for 80%
- **AND** when they end it runs at 80%

#### Scenario: Turned off meanwhile
- **WHEN** the exhaust fan is turned off inside quiet hours
- **THEN** it stays off when they end

### Requirement: Quiet hours keep the lights off
While quiet hours run with `vo_quiet_hours_lights` on, the chamber light and the RGB light SHALL turn off as they start and after a print with timelapse on, and SHALL be left as they are during a print with timelapse on. The load alert SHALL leave the RGB light alone. Each light that was on SHALL come back on when they end.

#### Scenario: Through the night
- **WHEN** quiet hours start with the chamber light on
- **THEN** it turns off, and turns back on when they end

#### Scenario: A print with timelapse on
- **WHEN** a print with timelapse on starts inside quiet hours with the lights off
- **THEN** the lights that were on come back on for the print, and go off again when it ends

### Requirement: Quiet hours silence the beeper
While quiet hours run with `vo_quiet_hours_beeper` on, the beeper SHALL play nothing, from M300, a pause, or the load alert, and a print SHALL carry on as it would with the beeper sounding.

#### Scenario: A song in the print file
- **WHEN** the print file plays M300 notes inside quiet hours
- **THEN** the beeper stays silent and the print carries on

### Requirement: Fan PWM frequency
Valve Oil's configuration SHALL let an operator set the PWM frequency of the exhaust fan, and one for the circulation fans of every USB QIDI Box, from 30 to 1000 Hz, taking effect when Klipper next starts. Without a setting, a fan SHALL keep its configured frequency, QIDI's 100 Hz. Other fans, and fans on hardware PWM, SHALL be unchanged. Valve Oil UI SHALL offer each setting on a printer with the fans it is for, and the VO screen SHALL NOT.

#### Scenario: Another exhaust fan frequency
- **WHEN** an operator sets the exhaust fan to 250 Hz and restarts Klipper
- **THEN** the exhaust fan runs at 250 Hz below full speed, and the Box, part cooling, and auxiliary fans keep theirs

#### Scenario: Changed during a print
- **WHEN** an operator changes a frequency while a print runs or is paused
- **THEN** the fan and the print carry on unchanged, and the new frequency applies at the next Klipper start

#### Scenario: Unusable value
- **WHEN** a saved frequency is not a number from 30 to 1000
- **THEN** the fan keeps its configured frequency and `klippy.log` says the value was ignored
