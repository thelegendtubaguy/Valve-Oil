# Spec Delta

## ADDED Requirements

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

## MODIFIED Requirements

### Requirement: QIDI Box flows are the same on every printer
Box flows SHALL run the same steps, sensor checks, retries, errors, and settings on the Max 4, Plus 5, Smart 5, Q2, and Q2C. Only the default fast push length, the approach limit after it, and the toolhead positions of a load's recovery SHALL differ by printer, set by its bed size, and the lengths each printer measures.

#### Scenario: The same load on two printers
- **WHEN** a Box slot loads on a Q2 and on a Max 4 with the same saved settings
- **THEN** both run the same moves in the same order, stopping on the same sensors, except for their fast push and approach limit

#### Scenario: The same recovery on two printers
- **WHEN** a load's filament stalls on a Q2 and on a Max 4
- **THEN** both retry from two toolhead positions and shake the toolhead in the same pattern, extruding the same amounts at the same speed and acceleration, each scaled to its own bed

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
