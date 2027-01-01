## ADDED Requirements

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

### Requirement: Motor driver firmware isn't written
Valve Oil's Klipper SHALL NOT send a closed-loop X/Y driver anything that starts its loader, whatever asks for it. QIDI's own Klipper, which stays on the printer, does that during a QIDI firmware update.

#### Scenario: UPGRADE_MOTOR
- **WHEN** `UPGRADE_MOTOR` or `UPGRADE_MOTOR_V13` is sent to Valve Oil's Klipper
- **THEN** nothing is sent to the driver, and the console says so

### Requirement: Smart 5 motor currents stay within limits
On the Smart 5, whose mainboard drives the X, Y and Z motors itself and has no highest current, Valve Oil's Klipper SHALL give a motor only a current from 0.1 to 2.0625 A, and SHALL check every value of `[cuc x]`, `[cuc y]` and `[cuc z]` before the mainboard gets it.

#### Scenario: A current outside the limits
- **WHEN** `SET_CUC_CURRENT` has a `CURRENT` below 0.1 or above 2.0625, or one that isn't a number
- **THEN** the command fails with an error that gives the limits, and the motor keeps its current

#### Scenario: A value the mainboard can't use
- **WHEN** Klipper starts with a motor number, microsteps, current, stall threshold, or gain in `[cuc x]` that the mainboard can't use
- **THEN** Klipper doesn't start, and the error names the section and the value's limits
- **AND** the mainboard isn't shut down for it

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

#### Scenario: The account of a touch is lost or can't be true
- **WHEN** the mainboard doesn't answer how a touch ended, says it is still watching, or gives a time outside the touch
- **THEN** the home fails with an error, X and Y don't count as homed, and the motors follow the next move

#### Scenario: A motor looks stalled as soon as it turns
- **WHEN** two touches of an axis in a row end within 0.02 s of their start
- **THEN** the home fails after the second one, with an error that says the motor looks stalled as soon as it turns
- **AND** the toolhead isn't moved away for another try

#### Scenario: The mainboard's connection is lost during a touch
- **WHEN** the mainboard hears nothing from Klipper during a touch
- **THEN** it stops the motors by itself

## MODIFIED Requirements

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
- **AND** on driver firmware `03.01.10.15`, only after the homing driver reports its end-of-axis detector armed and started since the arm, with no detection since
- **AND** a homing driver still armed from an earlier touch is disarmed (`SET_HOMING_MODE` 2) before the arm
- **AND** `klippy.log` gets one line saying the axis was armed and how long the drivers took to reply

#### Scenario: Drivers don't confirm the arm
- **WHEN** that confirmation doesn't come within the wait
- **THEN** homing arms once more and the console says the driver didn't confirm homing mode and is being armed again
- **AND** when the second arm isn't confirmed either, homing fails before the toolhead moves, with an error that names the axis and what was missing and asks to check the motor cables
