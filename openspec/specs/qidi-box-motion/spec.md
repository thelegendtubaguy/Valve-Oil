# qidi-box-motion Specification

## Purpose

Valve Oil's own QIDI Box filament motion and flows: the run to the hub after insertion, load, unload, eject, tool change, runout reload, and feeding the loaded slot, run by Valve Oil the same way on every printer, with one set of motion settings.

## Requirements

### Requirement: Valve Oil runs every QIDI Box flow
On every printer with USB Boxes, Valve Oil SHALL run every Box filament flow itself: the run to the hub after insertion, load, unload, eject, tool change, the Box part of print start and resume, runout reload, and feeding the loaded slot. While Valve Oil is installed, none of QIDI's Box code SHALL run. The commands clients and slicer G-code send SHALL keep their names.

#### Scenario: A client loads, unloads, or ejects
- **WHEN** Valve Oil UI, the VO screen, the console, or slicer G-code sends `LOAD_/UNLOAD_/EJECT_FILAMENT_CONTROL SLOT=<n>`, `T<n>`, `M603`, `M604`, `RELOAD_ALL`, `FLOW_RETRY`, or `FLOW_STOP`
- **THEN** Valve Oil's flow runs

#### Scenario: QIDI's start-up macros
- **WHEN** Klipper starts on a printer whose config has QIDI's start-up scripts that send `INIT_BOX_STATE` or `INIT_RFID_READ`
- **THEN** neither moves a slot, gears one to the extruder, saves Box state, or arms a feed

#### Scenario: Klipper restarts during a flow
- **WHEN** Klipper restarts or shuts down while a Box flow runs
- **THEN** the flow is dropped, no feed is armed after the restart, and the slots' saved state is what the last finished step saved

### Requirement: QIDI Box flows are the same on every printer
Box flows SHALL run the same steps, sensor checks, retries, errors, and settings on the Max 4, Plus 5, Smart 5, Q2, and Q2C. Only the default fast push length, the approach limit after it, and the toolhead positions of a load's recovery SHALL differ by printer, set by its bed size, and the lengths each printer measures.

#### Scenario: The same load on two printers
- **WHEN** a Box slot loads on a Q2 and on a Max 4 with the same saved settings
- **THEN** both run the same moves in the same order, stopping on the same sensors, except for their fast push and approach limit

#### Scenario: The same recovery on two printers
- **WHEN** a load's filament stalls on a Q2 and on a Max 4
- **THEN** both retry from two toolhead positions and shake the toolhead in the same pattern, extruding the same amounts at the same speed and acceleration, each scaled to its own bed

### Requirement: Inserted filament runs to the hub and parks
When filament is inserted at a slot's inlet, Valve Oil SHALL grab it 50 mm into the slot. Between prints, with tag reads on insertion on and the hub sensor clear, it SHALL then run each inserted slot to the hub at the hub speed and acceleration until the hub sensor detects it once, park it the park length behind the hub at the park speed and acceleration, read its tag, and save it parked. Every run that reads a tag SHALL go at most 60 mm/s to the hub.

#### Scenario: Filament inserted between prints
- **WHEN** filament is inserted at one or more slots between prints, with tag reads on insertion on and the hub sensor clear
- **THEN** every slot grabs at once, and once all have grabbed, each runs to the hub and parks, one at a time in slot order, reading its tag

#### Scenario: The hub never triggers
- **WHEN** a slot's run to the hub ends without the hub sensor detecting filament
- **THEN** the slot is saved failed, the console reports `QDE_004_001`, and the slots after it stay grabbed

#### Scenario: Filament inserted while printing or paused
- **WHEN** filament is inserted at a slot while a print is printing or paused
- **THEN** the print runs on without waiting, the slot grabs its filament and stays saved with filament at its inlet, and no runout is counted

#### Scenario: Tag reads off or filament at the hub
- **WHEN** filament is inserted between prints with tag reads on insertion off, or with filament at the hub
- **THEN** the slot grabs its filament and stays saved with filament at its inlet

#### Scenario: A new spool in the slot that ran out
- **WHEN** filament is inserted at the slot still saved as loaded, and neither the toolhead sensor nor the hub sensor detects filament
- **THEN** the slot grabs it as any other slot does, during a print, while one is paused, and between prints

#### Scenario: Filament moves at the inlet of the loaded slot
- **WHEN** the inlet of the slot saved as loaded detects filament again while the toolhead sensor or the hub sensor detects filament
- **THEN** the slot doesn't grab

#### Scenario: Klipper restarts before a grab or hub run
- **WHEN** Klipper restarts or shuts down before a queued grab or hub run starts
- **THEN** it is dropped, and the slot stays saved with filament at its inlet

### Requirement: Box load to the toolhead
A Box slot's load SHALL run its filament to the hub, then push it at the fast speed for the fast length and at the approach speed until the toolhead feed sensor trips within the approach limit. It SHALL then turn the extruder with the slot until the toolhead load cell responds, within 140 mm, save the slot loaded and `last_load_slot`, and arm the feed before the purge.

#### Scenario: A load
- **WHEN** a Box slot with filament at its inlet loads into an empty toolhead
- **THEN** the filament reaches the toolhead feed sensor, the extruder takes it until the load cell responds, the slot is saved loaded, and `last_load_slot` names it from when its filament reached the hub

#### Scenario: The purge after a load
- **WHEN** a load purges at the chute, during a print, between prints, or while paused, and the buffer switch asks for filament
- **THEN** the Box pushes the slot until the buffer stops asking

#### Scenario: The toolhead sensor never trips
- **WHEN** the approach limit runs out with the toolhead feed sensor clear
- **THEN** the load's recovery runs, and the step fails with `QDE_004_006` only once it has

#### Scenario: The load cell never responds
- **WHEN** the extruder has turned 140 mm without the load cell responding
- **THEN** the load's recovery runs, and the step fails with `QDE_004_024` only once it has

#### Scenario: Empty inlet or another slot at the hub
- **WHEN** the slot's inlet is empty, or another slot's filament is at the hub
- **THEN** the step fails with `QDE_004_005` or `QDE_004_006` before the slot moves

### Requirement: Box load recovery
When a load's toolhead feed sensor doesn't trip, Valve Oil SHALL push the slot again from each of the printer's two retry positions, then shake the toolhead with the slot geared to the extruder, then push once more, before failing. When the sensor trips but the load cell doesn't respond, it SHALL shake the toolhead with the slot geared to the extruder, check the load cell again over up to 140 mm, then untie the slot and extrude 30 mm and 50 mm at the chute checking it, before failing.

#### Scenario: A snag the first retry clears
- **WHEN** the filament stalls before the toolhead sensor and trips it while the slot pushes at the first retry position
- **THEN** the load carries on to the load-cell check with no shake, and the console says the load recovered

#### Scenario: Nothing clears it
- **WHEN** the sensor still hasn't tripped after both positions, the shake, and the last push
- **THEN** the toolhead ends at the chute, the slot is saved failed, and the step fails with `QDE_004_006`
- **AND** the slot's motor is off

#### Scenario: The shakes
- **WHEN** a load's recovery shakes the toolhead
- **THEN** it extrudes as QIDI's shake does at QIDI's positions for the printer, 30 mm in all on a stall and 12 mm when the load cell doesn't respond, at the same speed and acceleration on every printer

#### Scenario: The extruder doesn't grip
- **WHEN** the sensor trips but the load cell doesn't respond, and it responds during the second check or the chute extrusions
- **THEN** the load finishes, and the slot is saved loaded

#### Scenario: The extruder never grips
- **WHEN** the load cell doesn't respond to the chute extrusions either
- **THEN** the slot is saved failed, its motor is off, and the step fails with `QDE_004_024`

#### Scenario: Every recovery is logged
- **WHEN** a load's recovery runs
- **THEN** `klippy.log` records each step it ran, where the toolhead was, and which step cleared the stall, if any

### Requirement: Load-cell threshold
The load-cell check SHALL pass once five readings in a row, 0.2 s apart, each differ from the load cell's reading before the check by more than the saved `diff_mv`, either way, or by more than 0.1 when none is saved, on every printer. A load that fails the check SHALL save `diff_mv` 0.01 lower but not below 0.07, once for the load, as QIDI's code does. A saved value below 0.07 SHALL be raised to 0.07. An update SHALL keep a saved value.

#### Scenario: A failed check lowers the threshold
- **WHEN** a load fails the load-cell check on a printer with no saved `diff_mv`
- **THEN** `diff_mv` is saved as 0.09 once, even when the load's second check fails too, and the next load's check uses it

#### Scenario: The threshold's floor
- **WHEN** a load fails the load-cell check with `diff_mv` saved at 0.07 or lower
- **THEN** `diff_mv` is saved as 0.07

#### Scenario: A printer QIDI already lowered
- **WHEN** Valve Oil is installed on a printer whose saved `diff_mv` is 0.09
- **THEN** its loads check against 0.09

### Requirement: Box unload from the toolhead
A Box slot's unload SHALL stop the feed and pull back with the extruder's and the slot's motors together, in one move, until the toolhead sensor clears, at most 50 mm more than the extruder retract length. It SHALL then at once pull the slot back at the unload speed and acceleration until the hub sensor clears, park the filament the park length behind the hub at the park speed and acceleration, and save the slot parked and `last_load_slot` `slot16`.

#### Scenario: An unload
- **WHEN** a Box slot loaded at the toolhead unloads
- **THEN** the pull ends within a few mm of the toolhead sensor clearing, the hub sensor clears during the slot's pull-back, and the filament ends the park length behind the hub

#### Scenario: Filament caught at the toolhead
- **WHEN** the toolhead sensor still detects filament at the end of the pull
- **THEN** no further extruder or slot pull runs, the slot's motor is switched off, and the step fails with an error that names the slot, how far the extruder pulled, and why it stopped

#### Scenario: The pull stops partway
- **WHEN** the pull ends on an error or a Klipper shutdown
- **THEN** the extruder's motor follows its G-code moves again from the same position, and the slot's motor is off

#### Scenario: The slot's motor slips
- **WHEN** the slot's pull-back runs 1500 mm with the hub sensor still detecting filament
- **THEN** one more pull runs at 20 mm/s without stopping until the hub clears, for at most 500 mm, and the filament is parked, the console says the motor slipped, and the flow is recorded as recovered

#### Scenario: The hub never clears
- **WHEN** the slow pull ends with the hub sensor still detecting filament, or the slot's inlet clears first
- **THEN** the pull stops, the step fails with `QDE_004_009`, and the error says so if the filament is out of its feeder

#### Scenario: Every unload is logged
- **WHEN** an unload from the toolhead ends, however it ends
- **THEN** `klippy.log` records the toolhead and hub sensors before and after it, how far the extruder and the slot moved in the pull, the feeds since the last unload, and where the toolhead sensor cleared

### Requirement: Box eject
A Box slot's eject SHALL pull its filament back until the inlet sensor clears and save the slot empty. An eject with filament at the toolhead SHALL unload it first, and between prints SHALL end with the hotend off, as an unload does. An eject that only moves the slot SHALL leave the toolhead where it is and the hotend's target as it was, except that between prints it SHALL turn the hotend off when it ends a flow paused at a failed step.

#### Scenario: Eject of a parked slot
- **WHEN** a parked slot is ejected with the hub clear
- **THEN** the slot pulls back until its inlet clears, the toolhead neither homes nor moves, the hotend's target doesn't change, and the slot is saved empty with no runout counted

#### Scenario: The inlet never clears
- **WHEN** the inlet sensor still detects filament after 3000 mm
- **THEN** the step fails with `QDE_004_003` and the slot is saved failed

#### Scenario: Eject during a print
- **WHEN** a slot the print uses is ejected with `EJECT_FILAMENT_CONTROL` while a print is printing
- **THEN** it's refused with `QDE_004_004`

### Requirement: Feeding the loaded slot
While a Box slot's filament is at the toolhead, its Box SHALL feed it whenever the buffer switch asks, at the feed speed and acceleration for the feed length per push, on every printer and in every print state. Only a load, an unload, or another Box move SHALL hold the feed off, from before the filament is cut or the slot moves until it is at the toolhead again. A Klipper start SHALL stop the feed first. No QIDI rotation-distance switching or gearing to the extruder SHALL feed it.

#### Scenario: The print takes filament
- **WHEN** the buffer switch asks for filament during a print on any printer
- **THEN** the Box pushes the loaded slot the feed length at the feed speed, and pushes again while the switch still asks

#### Scenario: Extruding with no print running
- **WHEN** the extruder pulls filament from a loaded slot between prints, while a print is paused, or after a print ended or was cancelled, and the buffer switch asks
- **THEN** the Box pushes the slot until the buffer stops asking

#### Scenario: Filament from another source at the toolhead
- **WHEN** the external spool's filament is at the toolhead, or the toolhead sensor clears with no print running
- **THEN** no Box slot is fed

#### Scenario: A restart
- **WHEN** Klipper is told to restart with a Box slot loaded
- **THEN** the feed stops before the restart, and is on again once Klipper is ready

#### Scenario: A move of the fed slot
- **WHEN** an unload, jog, spool turn, or pull-back moves the fed slot
- **THEN** the feed has stopped and the slot's step clock is Klipper's before the move starts

#### Scenario: A push the Box rejects
- **WHEN** the Box firmware answers that it can't plan the push it was set up with
- **THEN** `klippy.log` names the Box, the slot, and the push, and Valve Oil sets it up again with a slightly higher acceleration until the Box takes it

### Requirement: Retracting by hand
With a Box slot's filament at the toolhead and no print printing, a retract from Valve Oil UI or the VO screen SHALL pull the slot back as far as the extruder and at the same speed and acceleration, held to what both motors take. With no Box slot loaded, it SHALL retract the extruder alone. It SHALL move neither with the nozzle too cold to extrude.

#### Scenario: Retract with a Box slot loaded
- **WHEN** an operator retracts 50 mm with a Box slot loaded, between prints or while a print is paused
- **THEN** the extruder and the slot's motor both pull the filament back 50 mm, together

#### Scenario: Retract with the external spool loaded
- **WHEN** an operator retracts with the external spool's filament at the toolhead
- **THEN** only the extruder turns

### Requirement: A Box that can't feed
When eight pushes in a row end with the buffer switch still asking, Valve Oil SHALL stop the feed until the buffer is full, a print starts or resumes, a load, or a retry. While printing with filament at the slot's inlet it SHALL pause the print as a tangled spool of the slot it fed with `QDE_004_013`. With the inlet clear, the tail has left the slot's drive, so it SHALL not pause and SHALL let the toolhead sensor take the runout. With no print running it SHALL only stop.

#### Scenario: A tangled spool
- **WHEN** a spool tangles and the Box can't pull filament from it, with filament at the slot's inlet
- **THEN** after eight pushes the feed stops and the print pauses as a tangled spool of the slot it fed

#### Scenario: The tail leaves the slot's drive
- **WHEN** the slot's inlet has cleared and eight pushes then leave the buffer asking
- **THEN** the feed stops without a pause, and the print carries on with the tail in the tube until the toolhead sensor runs out

#### Scenario: A spool caught with no print running
- **WHEN** an operator extrudes from a loaded slot whose spool can't turn, between prints or while a print is paused
- **THEN** after eight pushes the feed stops, and the console names the slot and says to check its spool and run `VO_BOX_FEED_RETRY`
- **AND** `VO_BOX_FEED_RETRY` has the Box feed the slot again

#### Scenario: Every push rejected
- **WHEN** the Box still rejects the push after every correction
- **THEN** the feed stops, the console and `klippy.log` say the Box can't feed that slot with its feed settings, and a running print pauses, not marked as a tangled spool

### Requirement: A Box whose buffer never asks
While a print extrudes from a Box slot with filament at its inlet, and the extruder's motor has pulled more than 50 mm since the buffer switch last asked or filled, or since a load, Valve Oil SHALL pause the print. The console, Valve Oil UI, the VO screen, and notifications SHALL say where the buffer is, what to check, and what to do.

#### Scenario: A buffer switch stuck on full
- **WHEN** a print extrudes from 1A and the buffer switch never asks
- **THEN** the print pauses once the extruder has pulled 50 mm, with the reason `box_buffer`, and 1A isn't marked Tangled

#### Scenario: The buffer freed during the pause
- **WHEN** the operator frees a stuck buffer during the pause and its switch asks
- **THEN** the Box pushes filament, since its feed is still armed

#### Scenario: An overfilled buffer
- **WHEN** the feed length is above the default, or a jog pushed the slot toward the toolhead
- **THEN** the 50 mm grow by what that pushed beyond the default

#### Scenario: The tail in the tube
- **WHEN** the slot's inlet has cleared
- **THEN** the print doesn't pause for a buffer that doesn't ask

#### Scenario: Resumed without a fix
- **WHEN** the operator resumes and the buffer still doesn't ask
- **THEN** the print pauses again once the extruder has pulled another 50 mm

#### Scenario: A buffer that works
- **WHEN** the buffer asks within 50 mm of pull throughout a print
- **THEN** the print doesn't pause

### Requirement: Box motion settings
Valve Oil SHALL let operators set, for all slots or one slot, the hub speed and acceleration, the fast length and speed, the approach speed, the load acceleration, the extruder retract length, the unload speed and acceleration, the park length, speed, and acceleration, and the feed speed, acceleration, and length, in Klipper saved variables. Each SHALL be bounded, and an unset or invalid setting SHALL use the length the printer measured, where there is one, or else its default.

#### Scenario: A setting for all slots
- **WHEN** `VO_BOX_MOTION <SETTING>=<value>` saves a setting within its bounds
- **THEN** every slot's next flow uses it, except a slot with its own value

#### Scenario: A feed setting during a print
- **WHEN** a feed setting is saved while a print feeds from that slot
- **THEN** the Box uses it within a few seconds, without stopping the print

#### Scenario: Feed settings the Box can feed
- **WHEN** any feed speed, acceleration, and length within their bounds are saved together
- **THEN** the Box firmware takes that push, exactly or with its acceleration raised by at most 4 mm/s²

#### Scenario: Another feed length
- **WHEN** `VO_BOX_MOTION` saves a feed length other than the default
- **THEN** the console warns that it can overfill the Box's buffer or leave it empty and stop a print, and says how to put it back

#### Scenario: A setting for one slot
- **WHEN** `VO_BOX_MOTION SLOT=<n> <SETTING>=<value>` saves a setting
- **THEN** that slot's next flow uses it, other slots are unaffected, and `<SETTING>=global` returns the slot to the value for all slots

#### Scenario: An invalid saved value
- **WHEN** a saved setting is out of its bounds or not a whole number
- **THEN** flows use it as if it were unset, and the console and the published status say which setting and why

#### Scenario: The park length
- **WHEN** a park length is saved
- **THEN** the unload's park, the park after insertion, and Valve Oil's pull-back of stranded filament all leave the filament that far behind the hub

#### Scenario: The same settings on every printer
- **WHEN** `VO_BOX_MOTION` runs on any printer
- **THEN** it shows and takes the same settings with the same bounds, and the same defaults except the fast length

#### Scenario: Back to the measured length
- **WHEN** `VO_BOX_MOTION FAST_LENGTH=default` runs on a printer that has measured its loads
- **THEN** the next load uses the measured length, and the console says it was measured

#### Scenario: Everything reset
- **WHEN** `VO_BOX_MOTION RESET=1` runs
- **THEN** every saved setting and every measured length is cleared, and the printer measures again from its next loads

### Requirement: Published Box motion
Valve Oil SHALL publish, as Klipper printer-object status, each motion setting's saved value, bounds, default, and effective value, every slot's own values, its measured lengths and how many flows gave them, and why any setting falls back. Valve Oil UI's Load/unload motion SHALL edit them for all slots and for each slot on every printer. While printing, it SHALL edit only the feed settings. It SHALL warn beside the feed length that changing it can overfill the Box's buffer or leave it empty.

#### Scenario: A client reads the motion
- **WHEN** Valve Oil UI or a client queries the motion status
- **THEN** it gets the same fields on every printer, and each slot's effective values

#### Scenario: One setting is reset in Valve Oil UI
- **WHEN** the operator resets one saved setting in Load/unload motion
- **THEN** it goes back to the measured length or its default, or to the value for all slots when it was one slot's own, and every other setting keeps its value

#### Scenario: A measured length in Valve Oil UI
- **WHEN** a slot's fast length or extruder retract length comes from its measurements
- **THEN** Load/unload motion shows the length and that the printer measured it, and a value the operator types replaces it

### Requirement: Box motion release defaults
The installer SHALL save no Box motion setting of its own. While a printer has measured nothing yet, an update SHALL unset a fast length or extruder retract length for all slots that is one an earlier release saved for that printer, so the printer's measurements apply. On update it SHALL carry each setting the operator saved under a name this release retires over to the setting that replaces it, keeping its slot overrides.

#### Scenario: Printers without motion settings receive the release defaults
- **WHEN** install, update, or idle automatic-update repair finds none of the Box motion settings
- **THEN** it saves none, and loads start from the printer's default fast push, 950 mm on a Max 4 and 820 mm on a Plus 5

#### Scenario: A length an earlier release saved
- **WHEN** an update finds `vo_box_load_fast_length` at 950 or `vo_box_unload_extruder_length` at 50 or 55 on a Max 4, or `vo_box_load_fast_length` at 850 on a Plus 5, saved for all slots, on a printer that hasn't measured a load
- **THEN** it is unset, and every other setting and every slot's own lengths stay

#### Scenario: Operator motion settings are preserved
- **WHEN** any other Box motion setting exists, including one saved as `None` to use the default
- **THEN** no motion setting is written or removed except as carried over below
- **AND** uninstall does not remove or reset the settings

#### Scenario: The same number typed later
- **WHEN** an operator saves 950 on a Max 4 that has measured its loads, and then updates
- **THEN** it stays

#### Scenario: The Max 4's two-stage speeds
- **WHEN** an update finds the Max 4's `vo_box_load_fast_speed_1` or `_2`, or `vo_box_unload_speed_1` or `_2`, saved for all slots or one slot
- **THEN** the fast speed takes `vo_box_load_fast_speed_1`'s value and the unload speed takes the faster of the two unload speeds, for all slots and each slot, and the retired names are removed from `saved_variables.cfg` once the install has committed
- **AND** a pair for all slots still at the values an earlier release saved isn't carried over, so it takes the default every printer has

### Requirement: Box flow status
Valve Oil SHALL publish the running Box flow: its steps, the current step, whether it is paused at a failed step, the slot it acts on, the slot an unload step pulls back, whether a chute wipe has started, and the last error with its `QDE_004_*` code. Beside it, Valve Oil SHALL publish whether a Valve Oil slot move runs outside a flow and whether a tool change is under way. Valve Oil UI and the VO screen SHALL show a flow's progress and errors from it, with the same wording on both.

#### Scenario: A load runs
- **WHEN** a Box load runs from any client
- **THEN** both screens show its steps, the current one, and the slot, and show the purge before the wipe and the wipe after

#### Scenario: A step fails
- **WHEN** a step fails
- **THEN** both screens show the paused step, the error and its code, and offer Retry and Stop

### Requirement: Box flow retry and stop
A failed Box flow step, or one that raises an error, SHALL pause the flow on that step with the hotend target unchanged. `FLOW_RETRY` SHALL rerun the step, first heating again at the chute for a heated flow whose nozzle or hotend target has fallen below the flow's temperature, and `FLOW_STOP` SHALL end the flow and return without blocking later G-code, turning the hotend off only when no print is running or paused.

#### Scenario: Retrying a failed tool change after the nozzle cooled
- **WHEN** a print paused on a failed tool-change step, which turned the nozzle off, and `FLOW_RETRY` runs
- **THEN** the nozzle heats at the chute to the temperature the pause saved before the step reruns, the rest of the change runs, and the print stays paused until `RESUME`, with the nozzle off again whether the change finished or not

#### Scenario: Stopping a paused flow while idle
- **WHEN** `FLOW_STOP` runs while a flow is paused at a failed step and no print is running or paused
- **THEN** the flow ends, the command returns, later commands run, and the hotend target is set to 0

#### Scenario: Stopping a flow during a print
- **WHEN** a flow is stopped while a print is running or paused
- **THEN** the flow ends, the hotend target is unchanged, and the console says the nozzle stays hot for the print only when it has a target

#### Scenario: Stopping through Klipper's endpoint
- **WHEN** a client stops a flow through Klipper's `multi_color_controller/flow_stop` endpoint
- **THEN** Valve Oil's flow ends as `FLOW_STOP` ends it

#### Scenario: Stopping with no flow
- **WHEN** `FLOW_STOP` runs with no flow running or paused
- **THEN** nothing changes and the console says there is nothing to stop

#### Scenario: A step raises an error
- **WHEN** a step raises an error, such as a communication timeout from a Box motor move
- **THEN** the flow pauses on that step, the console says `Step <step> failed. Pausing flow.`, and `FLOW_RETRY` and `FLOW_STOP` apply

### Requirement: Heat left on by a failed Box load or unload
With no print running or paused, Valve Oil SHALL turn the hotend off 5 minutes after a load, unload, or eject failed and left it on, and say so on the console, with the failed step still there to retry or stop. It SHALL do nothing if the hotend's target was set since by anything else, or if a print or another flow runs by then. While another command runs, it SHALL wait for that to end.

#### Scenario: Nobody comes back
- **WHEN** a load fails with no print and nothing else happens for 5 minutes
- **THEN** the hotend target is set to 0, and a later retry, load, or heated unload heats the nozzle and waits before anything feeds or pulls

#### Scenario: A retry as the nozzle turns off
- **WHEN** `FLOW_RETRY` runs just before, as, or just after the 5 minutes end
- **THEN** the step runs with the nozzle at the flow's temperature

#### Scenario: The operator takes over the heat
- **WHEN** the hotend's target is set after the failure, also to the same temperature
- **THEN** it stays as set

#### Scenario: A paused print
- **WHEN** a load fails while a print is paused
- **THEN** the hotend is left as it is

#### Scenario: Waiting for the external spool
- **WHEN** the external spool's load waits for its filament
- **THEN** it hasn't failed, and the hotend stays on

### Requirement: Box unload and eject with the nozzle cold
Valve Oil SHALL run `UNLOAD_FILAMENT_CONTROL` and `EJECT_FILAMENT_CONTROL` of a Box slot or the external spool without heating the hotend while no print is running or paused, with `COLD=1` or no `COLD`. `COLD=0` SHALL heat as before. Cold extruder retracts SHALL pass as during a cold cut, and extrusion below `min_extrude_temp` SHALL still be refused.

#### Scenario: A cold unload or eject
- **WHEN** a Box slot's unload or eject runs with `COLD=1` or no `COLD`, no print is running or paused, and the nozzle is below `min_extrude_temp`
- **THEN** the flow cuts, retracts, and unloads or ejects without heating, and finishes at the chute with the hotend off, with no dwell or wipe
- **AND** the toolhead goes from the bed drop and any X/Y home straight to the cutter

#### Scenario: M603 is the external spool's unload
- **WHEN** `M603` runs with no print running or paused
- **THEN** it runs `UNLOAD_FILAMENT_CONTROL SLOT=16`, which unloads the external spool or the loaded Box slot cold, drops the bed first, homes only X and Y, and ends at the chute

#### Scenario: Retrying a cold flow
- **WHEN** a cold flow pauses at a failed step and `FLOW_RETRY` runs
- **THEN** the step reruns cold

#### Scenario: A flow that loads, or a heated unload
- **WHEN** a flow loads, or an unload or eject runs with `COLD=0` or during a print
- **THEN** it heats, moving to the chute before it heats, and with `COLD=1` the console says why it heats

#### Scenario: Cold during a print
- **WHEN** `COLD=1` is given while a print is running or paused
- **THEN** the command refuses without moving, and the console says why

### Requirement: Box flows never home Z
A `G28` in a Box or external-spool flow SHALL home only X and Y. Before a flow with a cut or unload starts with no print running or paused, and before anything else moves, Valve Oil SHALL move a homed Z below 10 mm to 10 mm, or to the end of Z's travel if that's sooner, and SHALL drop the bed 10 mm with Z not homed and leave Z not homed.

#### Scenario: A flow after a print with the motors off
- **WHEN** a flow homes with no axis homed, as after print end turns the motors off with a part on the bed
- **THEN** X and Y home, Z doesn't, and the bed stays where the drop left it

#### Scenario: Z not homed or homed low
- **WHEN** an unload, eject, or load that cuts first starts between prints with Z not homed, or homed below 10 mm
- **THEN** the bed drops 10 mm, or to Z 10 mm, before the toolhead moves

#### Scenario: A flow that doesn't cut or unload, or one during a print
- **WHEN** a flow without a cut or unload runs, or a flow runs while a print is running or paused
- **THEN** the bed doesn't drop for it

### Requirement: Box chute wipes cool the nozzle
Valve Oil SHALL run the part fan at full speed from a Box flow's or tool change's first chute wipe until it ends, then put the part fan back to its speed from before the flow or tool change. After a flow between prints that leaves the nozzle at 170 °C or hotter with its heater off, the fan SHALL stay at full speed until the nozzle is below 170 °C, without holding up later commands.

#### Scenario: Wipes after a load or unload
- **WHEN** a flow wipes the nozzle at the chute
- **THEN** the part fan runs at full speed from the first wipe until the flow ends, then returns to its earlier speed

#### Scenario: Cooling after a flow between prints
- **WHEN** such a flow ends with no print running or paused, the heater off, and the nozzle at 170 °C or hotter
- **THEN** the fan stays at full speed until the nozzle is below 170 °C, and heating the nozzle or starting a print returns it at once

#### Scenario: A wipe on its own
- **WHEN** a chute wipe runs outside a flow or tool change
- **THEN** the part fan runs at full speed during the wipe and returns to its earlier speed after

### Requirement: Box filament stranded between the hub and the toolhead
When the hub sensor detects filament, the toolhead sensor does not, and no print is running or paused, an unload or eject of the hub's slot SHALL pull its filament back until the hub sensor clears without heating, after stopping a paused flow. An unload SHALL then park it the park length behind the hub and an eject SHALL eject it. When nothing would move, the console SHALL say why.

#### Scenario: Naming the hub's slot
- **WHEN** an unload or eject runs in that state
- **THEN** the hub's slot is the recorded hub slot or `last_load_slot`, or else the only slot holding filament, each only while that slot's inlet detects filament, never a guess among several

#### Scenario: The slot cannot be told, or another slot is requested
- **WHEN** the rules name no slot, two slots, or a slot other than the requested one
- **THEN** nothing moves, the console gives the reason and how to proceed, and a paused flow is stopped

#### Scenario: The hub filament is not the slot's
- **WHEN** the slot's inlet clears before the hub sensor does, or the hub sensor still detects filament after 1500 mm
- **THEN** the pull-back stops, saved slot state is unchanged, and the console says to remove the filament by hand

#### Scenario: Unload with nothing past the hub
- **WHEN** a slot is unloaded with the hub and toolhead sensors both clear
- **THEN** nothing moves and the console says the filament is already in the Box

#### Scenario: Stranded filament during a print
- **WHEN** such an unload runs while a print is running or paused
- **THEN** it doesn't run, and the console says to resume or cancel the print first

### Requirement: Box hub record
Valve Oil SHALL record which slot's motion brought filament to the hub sensor, across a Box disconnect or Klipper restart, and clear it when a slot's motion leaves the hub clear. When filament is at the hub and `last_load_slot` is `slot16` or missing, an unload SHALL take the hub's slot only from that record or from the only slot holding filament, never by guessing among several.

#### Scenario: The recorded slot still has filament
- **WHEN** an unload finds filament at the hub, no slot in `last_load_slot`, and the recorded slot's inlet detects filament
- **THEN** that slot unloads and the console names it

#### Scenario: The slot cannot be told
- **WHEN** neither rule names a slot
- **THEN** the step fails, the console lists the slots with filament and says how to save `last_load_slot` and retry, and with no print running or paused the hotend target is set to 0

### Requirement: External spool with a QIDI Box attached
With a USB Box attached, the external spool SHALL load and unload with Valve Oil's external-spool flow whenever the hub sensor is clear, even when `last_load_slot` names a Box slot, saving `last_load_slot` `slot16` first. Valve Oil UI and the VO screen SHALL offer the external spool's Load with the toolhead and hub clear, and its Unload with filament at the toolhead and the hub clear, while no print is running or paused.

#### Scenario: Unloading the external spool
- **WHEN** `UNLOAD_FILAMENT_CONTROL SLOT=16` runs with filament at the toolhead and the hub clear
- **THEN** the external spool unloads, and the console says the filament is the external spool's when `last_load_slot` named a Box slot

#### Scenario: Loading the external spool
- **WHEN** `LOAD_FILAMENT_CONTROL SLOT=16` runs with the toolhead and hub clear
- **THEN** no Box slot moves, and the load heats, waits for filament at the toolhead, and purges it at the chute
- **AND** while it waits, both screens show that it's waiting with a Stop button
- **AND** in a paused print the nozzle is off again once the load is done, until the resume

#### Scenario: M604 is the external spool's load
- **WHEN** `M604`, with `T0` or no `T`, runs on any printer
- **THEN** it runs `LOAD_FILAMENT_CONTROL SLOT=16`, as Valve Oil UI and the VO screen do, which homes only X and Y if they aren't homed and never Z, heats to the external spool's filament whatever `S` says, waits for filament at the toolhead, purges it at the chute, and turns the hotend off
- **AND** QIDI's later steps, `M604 T1` and `M604 T2`, move and heat nothing, while that load waits and after it ends

#### Scenario: Print start with the external spool's filament at the toolhead
- **WHEN** a print starts with Use QIDI Box on, filament at the toolhead, and the hub clear or holding the external spool's filament
- **THEN** that filament is treated as the external spool's before any Box motion, a one-filament print prints from it, and a print of several filaments pauses and asks to print from the external spool or cancel

### Requirement: External spool fed through the Box hub
Filament that reaches a hub that was clear as the external spool's load started, with no Box slot's motion bringing any there, SHALL be recorded as the external spool's (`vo_box_hub_slot` `slot16`), across a Klipper restart. Until the hub reads clear, the external spool SHALL load, unload, show, and start prints as with the hub clear, no Box slot SHALL load, and the filament at the hub SHALL NOT be taken for a slot's.

#### Scenario: Loading and unloading through the hub
- **WHEN** the external spool's filament passes the hub sensor and then the toolhead sensor during its load
- **THEN** both screens show it as loaded and offer its Unload between prints, and its unload turns no Box slot's motor, with any number of slots filled
- **AND** after the unload the console says to pull the filament out of the hub by hand

#### Scenario: Box slots while the external spool's filament is in the hub
- **WHEN** the hub still holds the external spool's filament, before or after its unload
- **THEN** a Box slot's load is refused with the reason, and both screens show the reason in place of the slot's Load
- **AND** a slot's Eject moves only that slot

### Requirement: Unload of the Box slot at the toolhead
With the toolhead and hub sensors both detecting filament and `last_load_slot` naming a Box slot, `UNLOAD_FILAMENT_CONTROL` of any other slot, slot 16 included, SHALL unload the `last_load_slot` slot and say so on the console. `EJECT_FILAMENT_CONTROL SLOT=16` SHALL be refused. Neither SHALL shut Klipper down.

#### Scenario: Unloading another slot while a Box slot is loaded
- **WHEN** `UNLOAD_FILAMENT_CONTROL` of slot 16 or another slot runs in that state
- **THEN** the loaded Box slot unloads, cold between prints, the console names it, and no other slot's motor turns

#### Scenario: The loaded slot is on no connected Box
- **WHEN** `last_load_slot` names a slot no connected Box has
- **THEN** nothing moves and the console says to unload the filament by hand

#### Scenario: Ejecting the external spool
- **WHEN** `EJECT_FILAMENT_CONTROL SLOT=16` runs
- **THEN** nothing moves, heats, or cuts, and the console says to unload it instead

### Requirement: Box slots load only with Use QIDI Box on
Valve Oil SHALL refuse `LOAD_FILAMENT_CONTROL` of a Box slot while Use QIDI Box is off, moving and heating nothing and saying in the console that Use QIDI Box is off and how to turn it on. The external spool's load, and every unload and eject, SHALL run as with it on.

#### Scenario: A Box slot's load with Use QIDI Box off
- **WHEN** `LOAD_FILAMENT_CONTROL SLOT=<n>` names a Box slot while saved `enable_box` is not 1
- **THEN** the command fails with that message, no flow starts, nothing moves, and no heater target changes

### Requirement: Box tool change only during a print
Valve Oil SHALL run a tool change, `T0`–`T15`, only while a print is running or paused, and otherwise SHALL move nothing and say how to load a slot. During a print, a change to a tool on no connected Box SHALL be refused from the operator, and SHALL pause to ask for a slot from the print file. A step that fails or raises SHALL pause the print and the flow, unless Klipper has shut down, and `RESUME` SHALL finish the change first.

#### Scenario: Tool change outside a print
- **WHEN** `T<n>` runs with no print running or paused
- **THEN** no flow starts, no heater target changes, and the console says to use the Box card's Load or `LOAD_FILAMENT_CONTROL SLOT=<n>`

#### Scenario: Tool change to the loaded slot
- **WHEN** `T<n>` names the slot already loaded during a print
- **THEN** nothing moves and the feed stays armed on that slot

#### Scenario: Tool change to another slot
- **WHEN** `T<n>` names another slot during a print
- **THEN** the tool change cuts, unloads the loaded slot, and loads the new one, with no heat step or wipe, and the print continues

#### Scenario: The operator's tool change to a slot on no Box
- **WHEN** the operator sends `T<n>` during a print for a tool whose slot is on no connected Box
- **THEN** it's refused with an error that names the tool and its slot, and the saved tool stays as it was

#### Scenario: The print file's tool change to a slot on no Box
- **WHEN** the print file sends `T<n>` with Use QIDI Box on and the tool's slot is on no connected Box
- **THEN** the tool is saved as the print's, no flow starts, and the print pauses at the chute with the nozzle off to ask for a slot

#### Scenario: A tool-change step fails during a print
- **WHEN** a tool-change step fails or raises during a print and Klipper has not shut down
- **THEN** the print pauses, the flow is paused on that step, the console names the tool, the step, and the error, and `RESUME` retries the tool change
- **AND** a `RESUME` whose load fails again leaves the print paused with the nozzle off

#### Scenario: A load stopped with its filament at the toolhead
- **WHEN** a slot's load ended with an error after its filament reached the toolhead sensor and before the extruder took it
- **THEN** `RESUME`, or a print that starts on that slot, finishes the load without a cut or an unload, and the print goes on only once it has

#### Scenario: Two tools on one slot
- **WHEN** slicer G-code's `TOOL_CHANGE_START` and `TOOL_CHANGE_END` wrap a change between two tools on one slot
- **THEN** the toolhead parks at the chute and no G1 move runs until `TOOL_CHANGE_END`, and a change left without its end is ended at the next print start or cancel

### Requirement: Box runout reload purges the rest at the chute
When another slot loads after the loaded slot ran out, with QIDI's `auto_reload_detect` on, Valve Oil SHALL first purge the filament left in the tube at the chute, 100 mm at a time, until the toolhead sensor clears, and SHALL pause the print if it hasn't after 40 purges (4 m). After each purge, and after the last 25 mm once the sensor clears, it SHALL wipe the nozzle and drop the waste. The empty slot's tools SHALL move to the slot its backup order or the runout setting picks.

#### Scenario: Continuing after a runout
- **WHEN** the loaded slot ran out and the print continues from another slot
- **THEN** the rest of the old filament is purged at the chute until the toolhead sensor clears, with the nozzle wiped and the waste dropped after each purge, then the new slot loads and the print resumes

#### Scenario: The sensor never clears
- **WHEN** the toolhead sensor still detects filament after 40 purges of 100 mm
- **THEN** the print pauses with `QDE_004_017`, and nothing loads
- **AND** `vo_box_motion.task` gives the code and message in `pause_error`, with no failed step to retry, until the print resumes, is cancelled, or a flow starts

#### Scenario: Resuming with the filament pulled out
- **WHEN** the operator pulls the rest out of the toolhead after that pause and resumes, with the slot that ran out still empty
- **THEN** the print's new slot loads without another purge, the empty slot's tools move to its backup slot, and the print resumes

### Requirement: The rest of a slot that ran out is purged between prints
When the loaded slot's inlet clears with its filament at the toolhead, Valve Oil SHALL remember that the slot ran out until the toolhead sensor clears, across Klipper restarts. Between prints `VO_BOX_PURGE_REST` SHALL purge the rest at the chute as a runout reload does, and Valve Oil UI and the VO screen SHALL offer it on the slot. Nothing SHALL try to pull the rest back.

#### Scenario: A print ends on a slot that ran out
- **WHEN** a print completes or is cancelled with the rest of a slot that ran out at the toolhead, and no queued print can start
- **THEN** Valve Oil UI and the VO screen ask whether to purge the rest or leave it, and nothing heats or moves until the operator answers
- **AND** leaving it on either closes the question on both, and the slot keeps **Purge the rest**

#### Scenario: Purging the rest
- **WHEN** the operator purges the rest
- **THEN** the nozzle heats and the rest is purged at the chute until the toolhead sensor clears, with the nozzle wiped and the waste dropped after every 100 mm, both screens show how much came out, and the heater goes off
- **AND** no slot is recorded as loaded, and new filament waiting in the slot is grabbed

#### Scenario: The purge is stopped
- **WHEN** the operator stops the purge
- **THEN** it ends within one 100 mm purge with the heater off, and the slot can still be purged

#### Scenario: Loading with the rest at the toolhead
- **WHEN** a slot with filament at its inlet, or the external spool, is loaded between prints
- **THEN** the rest is purged first, and then it loads

#### Scenario: Unloading or ejecting the slot that ran out
- **WHEN** an unload, or an eject of that slot, is sent
- **THEN** nothing moves, and the console says to purge the rest

#### Scenario: The rest is past the hub, or the slot has a new spool
- **WHEN** the hub sensor is clear, or the slot's inlet detects filament again, while the rest is at the toolhead
- **THEN** it's still offered as that slot's, not as the external spool's or as a loaded slot's

#### Scenario: The rest is taken out by hand
- **WHEN** the toolhead sensor clears
- **THEN** the slot is forgotten, and filament fed in afterwards is never purged as its rest

### Requirement: Manual QIDI Box slot jog
Valve Oil SHALL provide a console command that moves one Box slot's filament a requested distance toward the toolhead or back toward the spool regardless of the sensors and saved Box state, and SHALL refuse it while a print is printing or a Box flow is moving. It SHALL run while a print is paused and while a flow is paused at a failed step.

#### Scenario: An idle jog
- **WHEN** the printer is idle and the command names a configured slot, a distance, and optionally a speed
- **THEN** that slot's motor moves the distance, positive toward the toolhead, with the extruder still, saved Box state unchanged, and no runout pause

#### Scenario: A jog while the printer or Box is busy
- **WHEN** a print is printing, or a flow is running and not paused
- **THEN** the command refuses without moving the slot

#### Scenario: A jog of the fed slot
- **WHEN** a jog moves the slot the feed is armed on
- **THEN** the feed is stopped before the move and armed again after it

#### Scenario: A jog changes the hub sensor
- **WHEN** a jog brings filament to the hub or leaves it clear
- **THEN** the hub record updates as for a flow's motion

### Requirement: QIDI Box slot moves take turns
Only one Valve Oil move SHALL drive a Box slot at a time. While a print is printing, grabs and ejects of unused slots SHALL move one slot at a time, in the order asked, without holding back the print. Both SHALL wait while a flow runs or is paused, a tool change is under way, or the Box's button is in use, and an eject SHALL also wait while a print is paused or the toolhead homes or probes. Between prints and while a print is paused the grabs SHALL run together, a moment apart.

#### Scenario: The Box is busy
- **WHEN** a grab or eject is waiting while a flow runs, or an eject while a print is paused
- **THEN** it starts once that ends, and a grab whose slot's filament was pulled out by then is dropped

#### Scenario: Homing or probing starts during an eject
- **WHEN** the toolhead starts to home or probe, or a flow starts, while an eject runs
- **THEN** the slot stops first, and the eject carries on once that ends

#### Scenario: Several slots while printing
- **WHEN** several slots are inserted or ejected while a print is printing
- **THEN** their moves run one after another in the order asked, and none runs while a spool is turned on its rollers

### Requirement: Eject of a QIDI Box slot the print doesn't use
While a print is printing, `VO_BOX_SLOT_EJECT SLOT=<n>` SHALL eject a slot with filament at its inlet that the print doesn't use and can't switch to, without holding back the print or waiting for the G-code queue, by moving its filament back in one run until the inlet sensor clears and then far enough to free it. It SHALL refuse with a console error, moving nothing, outside printing and for a slot the print may use, a slot moving or waiting to, or one without filament at its inlet.

#### Scenario: Ejecting an unused slot
- **WHEN** `VO_BOX_SLOT_EJECT` names a slot the printing print doesn't use, with filament at its inlet
- **THEN** the command returns at once, the print runs on, and the slot is saved empty with no runout counted

#### Scenario: Ejecting while a print starts
- **WHEN** the operator ejects an unused slot while `PRINT_START` runs
- **THEN** the slot moves at once, or once a Box load, homing, or probing under way is done

#### Scenario: A slot the print uses, or no print printing
- **WHEN** it names a slot the print uses or may switch to, or no print is printing
- **THEN** it refuses with a console error and nothing moves

#### Scenario: The inlet never clears
- **WHEN** the inlet sensor still detects filament after 3000 mm
- **THEN** the eject stops, the slot is saved failed, and the console reports an error

#### Scenario: Klipper restarts during an eject
- **WHEN** Klipper restarts or shuts down while an eject runs
- **THEN** the eject is dropped and the slot stays saved with filament at its inlet

### Requirement: Box tag reads
A tag read of a Box slot, `READ_RFID` or the start-up read, SHALL run the slot's filament to the hub and park it as after insertion, reading its tag on the way, only with the hub clear and between prints. The start-up read SHALL be Valve Oil's own, run once at the same time after Klipper is ready on every printer, after the other start-up scripts, one slot at a time in slot order, for each slot with filament at its inlet that isn't left out.

#### Scenario: A read from the slot
- **WHEN** `READ_RFID` names a slot with filament at its inlet, the hub clear, and no print running or paused
- **THEN** the slot runs to the hub and parks, its tag is read on the way, and the slot is saved parked

#### Scenario: The start-up read
- **WHEN** Klipper becomes ready with filament at several slots' inlets and the hub clear
- **THEN** each of those slots runs to the hub, is read, and parks, one after another

#### Scenario: The tag comes past on the way to the hub
- **WHEN** a slot's tag is read before its filament reaches the hub
- **THEN** the slot parks from the hub without turning its spool further

#### Scenario: The tag is on another part of the turn
- **WHEN** a slot's tag hasn't been read once its filament is at the hub
- **THEN** the slot goes back from the hub at 30 mm/s at most until the read ends, no more than 700 mm, and then to its parking place
- **AND** it goes back no further than the shortest distance grabbed filament ran to the hub in the slot's last 10, or while it has none, its Box's shortest less 200 mm, or while that has none, 120 mm past its parking place

#### Scenario: Filament that leaves its inlet during a read
- **WHEN** a slot's inlet sensor clears while the slot goes back for its tag
- **THEN** the slot stops and is saved empty, and the console says to push the filament back in

#### Scenario: Filament at the hub
- **WHEN** a read is asked for with filament at the hub, or while a print is running or paused
- **THEN** no slot moves, and the console says why

### Requirement: Saved Box state keeps QIDI's meaning
Valve Oil SHALL save each slot's state (`slot<n>`), `last_load_slot`, `slot_sync`, the tool mapping (`value_t<n>`), `extrude_state`, and `last_load_filament_id` with the values QIDI's Box code uses for them, so QIDI's Box code reads a consistent Box after Valve Oil is uninstalled.

#### Scenario: No Box slot loaded
- **WHEN** an unload or eject takes the loaded slot's filament out of the toolhead
- **THEN** no saved value names that slot as loaded, and filament put back into an ejected slot runs to the hub as in any empty slot

#### Scenario: Klipper starts with a saved slot that isn't loaded
- **WHEN** Klipper starts on any printer with `slot_sync` naming a slot, and the hub or the toolhead has no filament
- **THEN** Valve Oil saves that no slot is loaded in `slot_sync`, without QIDI's start-up code or macros

#### Scenario: Filament taken out while Klipper was off
- **WHEN** Klipper starts and a slot's inlet sensor detects no filament, whatever was saved for the slot
- **THEN** Valve Oil saves the slot as empty

#### Scenario: Uninstall after a load
- **WHEN** Valve Oil is uninstalled with a Box slot loaded
- **THEN** QIDI's Box code finds that slot loaded at the toolhead and can unload it

### Requirement: Every Box flow is recorded
Valve Oil SHALL record every load, unload, eject, filament change, print-start load, runout reload, and run to the hub after insertion, whichever client started it. A record SHALL hold the slots and filament, each step, each filament move with the distance it took, each change of the inlet, hub, buffer, and toolhead sensors, every cut and retry, the time of each, and how the flow ended. A filament change's record SHALL include the purge after its load.

#### Scenario: A filament change during a print
- **WHEN** a print changes from slot 1A to slot 1C
- **THEN** one record holds the cut, 1A's unload, 1C's load, and the purge up to the change's end, with their times and distances

#### Scenario: A failed step that is retried
- **WHEN** a load fails, the operator presses Retry, and the load finishes
- **THEN** one record holds the failure with its code, the wait, and the retry, and says the load recovered

#### Scenario: Klipper stops during a flow
- **WHEN** Klipper shuts down during a flow
- **THEN** the flow's record ends there and says Klipper stopped

#### Scenario: The external spool
- **WHEN** the external spool loads or unloads with a Box attached
- **THEN** it is recorded with the moves the extruder made

### Requirement: Recording never affects a flow
Recording and measuring SHALL NOT delay, change, or fail a Box flow, a print, or Klipper's start. While the service that keeps the records is away, Klipper SHALL hold the newest 50 and hand them over once it is back.

#### Scenario: The service is stopped
- **WHEN** the service is stopped or restarts during a print with filament changes
- **THEN** the changes run as they do with it, measured lengths still apply, and their records are there once the service is back

#### Scenario: Recording itself fails
- **WHEN** an error happens while a flow is being recorded
- **THEN** the flow goes on, `klippy.log` has the error, and only that record is missing

#### Scenario: The records can't be read
- **WHEN** the file that keeps the records is damaged
- **THEN** it is set aside, new flows are recorded, and nothing else in Valve Oil changes

### Requirement: Flow records are kept
The printer SHALL keep each flow's time, kind, slots, filament, distances, duration, and result for as long as Valve Oil is installed, across updates and restarts. It SHALL keep the full record of the newest 500 flows, and of the newest 100 that failed or recovered. The support bundle SHALL include them.

#### Scenario: A long print
- **WHEN** a print of 800 filament changes ends, with one early change that needed a retry
- **THEN** all 800 are listed with their distances, the newest 500 can be replayed, and so can the one that needed a retry

#### Scenario: A support bundle
- **WHEN** the operator saves a support bundle after a failed load
- **THEN** the bundle holds that load's full record

### Requirement: The fast push follows the measured tube
With no fast length saved by the operator, a slot's fast push SHALL end 25 mm short of the shortest distance from the hub to the toolhead sensor in its last 10 loads, once it has 3. A slot without 3 SHALL use those of the other slots on its Box, and else the printer's default. Only a load that ran from the hub to the sensor without recovery SHALL count.

#### Scenario: The first loads on a new printer
- **WHEN** a slot has loaded three times, its filament reaching the toolhead sensor 1001, 1008, and 1016 mm past the hub
- **THEN** its fourth load, and the first load of the Box's other slots, push fast for 976 mm

#### Scenario: A shorter tube
- **WHEN** the operator fits a tube 200 mm shorter
- **THEN** the first load still stops at the toolhead sensor, and the next one's fast push ends 25 mm short of it

#### Scenario: A longer tube
- **WHEN** the operator fits a tube 200 mm longer
- **THEN** loads reach the toolhead sensor at the approach speed, and the fast push has followed after 10 loads

#### Scenario: A load that needed recovery
- **WHEN** a load reaches the toolhead sensor only after a recovery push or shake
- **THEN** its distance is recorded and changes no fast push

#### Scenario: The operator's own value
- **WHEN** a fast length is saved for all slots or for the slot
- **THEN** its loads use that value, and measuring goes on

### Requirement: The extruder's pull rises to what unloads need
With no extruder retract length saved by the operator, a slot's SHALL be the longest distance the extruder pulled before the toolhead sensor cleared in its last 10 unloads, never below the default and never above 120 mm. Pulls that a retry adds to SHALL count together.

#### Scenario: Filament that clears late
- **WHEN** a slot's unload clears the toolhead sensor only 90 mm into the pull
- **THEN** its next unload may pull up to 140 mm before it stops

#### Scenario: Filament that needed a retry
- **WHEN** an unload stops at 105 mm and its retry clears the sensor after 10 mm more
- **THEN** the slot's next unload may pull up to 165 mm

#### Scenario: Unloads that clear early
- **WHEN** every unload clears the sensor within 40 mm
- **THEN** the extruder's limit stays at its default

### Requirement: Looking back at Box flows
Valve Oil UI's History SHALL list the recorded flows, newest first, filtered by slot, kind, and result. It SHALL draw a load's parking distance, the measured distance from the hub to the toolhead, and the fast and slow pushes that share it, and SHALL set them there for all slots, except while a print runs. Changing one push changes the other. It SHALL be there while a Box is attached or flows are recorded, and work during a print.

#### Scenario: How far the toolhead is from the hub
- **WHEN** the operator opens History's Box tab after 20 loads
- **THEN** it shows the usual distance from the hub to the toolhead and the fast push the printer chose

#### Scenario: Setting the slow push
- **GIVEN** loads measured 1010 mm from the hub to the toolhead
- **WHEN** the operator sets the slow push to 60 mm and applies it
- **THEN** the fast push for all slots is saved as 950 mm

#### Scenario: Finding a failed load
- **WHEN** the operator filters the list to flows that failed
- **THEN** each shows its time, slot, step, and error, and opens its replay if its full record is kept

#### Scenario: Klipper is stopped
- **WHEN** Klipper is stopped or restarting
- **THEN** the recorded flows can still be listed and replayed

### Requirement: Replaying a Box flow
Valve Oil UI SHALL replay a flow from its record alone. The replay shows where the filament's end was, what each sensor read, the step, and each move's distance at any moment. The operator can play it, step through its moves, and move to any time. A replay SHALL move nothing on the printer. It SHALL save to a file that any printer's Valve Oil UI opens.

#### Scenario: Stepping through a load
- **WHEN** the operator steps through a load
- **THEN** each step shows the filament's end at the hub, the end of the fast push, the toolhead sensor, and the extruder, with the distance and time of each

#### Scenario: A failed load
- **WHEN** the operator replays a load that failed
- **THEN** the timeline marks the failure and each recovery push, and shows the sensors at that moment and the error

#### Scenario: A file from another printer
- **WHEN** the operator opens a replay saved on another printer
- **THEN** it plays with that printer's distances and says which file it came from

#### Scenario: A file that can't be played
- **WHEN** the operator opens a file that isn't a replay, or one a newer release saved
- **THEN** Valve Oil UI says which, and shows nothing of it
