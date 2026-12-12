## ADDED Requirements

### Requirement: Every printer changes filament the same way up to and through the cut
Valve Oil's slicer filament change, every cut, by hand, in a filament change, or in a vendor Box flow, and every move to the waste chute SHALL run the same commands on every supported printer. Only the cutter's and the chute's positions SHALL differ by printer. Travel to the cutter and to the chute SHALL run at the printer's top speed, its configured `max_velocity`. The command order is `openspec/contracts/gcode-paths/filament-change.path.json`'s.

#### Scenario: Slicer filament change before the cut
- **WHEN** a print sliced with any of the project's slicer packs reaches a filament change
- **THEN** the nozzle rises 3 mm above the highest layer printed, or to the printer's maximum print height where that is lower, retracts the slicer's cut retraction length, or 2 mm with long retractions off, and turns the part fan off after the tool change, the same on every printer

#### Scenario: The cut goes diagonally to the cutter and presses once
- **WHEN** any cut runs, on any supported printer
- **THEN** the toolhead moves in one diagonal move at the printer's top speed to the printer's cutter approach point, presses the cutter once along X to the printer's cut position at 83 mm/s, pulls the filament back 4 mm at 30 mm/s, and backs out along X to the printer's exit position at 83 mm/s
- **AND** the extruder is never released, and no dwell or wait runs from the start of the cut to the press, at the cutter, or between the pull-back and the move back out
- **AND** from behind the bed the toolhead first leaves straight forward to the bed's rear edge, and from the cutter's side of the frame it first moves along X off it, both at the printer's top speed

#### Scenario: Every move to the chute goes diagonally to its entrance
- **WHEN** QIDI's or Valve Oil's move to the waste chute runs from the bed, on any supported printer
- **THEN** the toolhead moves in one diagonal move at the printer's top speed and the package's chute travel acceleration to the printer's chute entrance, then pushes into the chute at 58 mm/s, and where the chute position is to the side of the entrance, as on the Max 4, slides along X to it at 58 mm/s
- **AND** from behind the bed outside the chute's window the toolhead first leaves straight forward at the printer's top speed, and inside the window it moves straight to the chute position at 58 mm/s

## MODIFIED Requirements

### Requirement: Safe print transitions and helpers
Valve Oil's cut, purge, cooldown, cleaning, calibration, and cancel helpers MUST preserve caller state, guard optional hardware, and avoid delayed or error-path actions that can affect a later print. Print-start cleaning SHALL keep staged cooldown wiping with mixed-speed pre-scrape motion and fast finishing after the cooled rear-bed scrape, as ordered by `openspec/contracts/gcode-paths/start-print.path.json`. Chute wipes SHALL release waste with package-owned motion, not vendor cleanup commands.

#### Scenario: Cut and cleanup preserve caller state
- **WHEN** Valve Oil cut, purge, chute, chamber, or Box-heater helpers run
- **THEN** motion modes, extrusion modes, and temporary acceleration are restored
- **AND** optional Box objects are called only when available and valid
- **AND** fixed waits are reduced without replacing required motion completion waits

#### Scenario: Slicer filament change avoids a double cut on every firmware
- **WHEN** a Valve Oil slicer filament change runs
- **THEN** exactly one cut occurs: Valve Oil's cut when the vendor tool-change flow is absent, or the vendor flow's cut when it is present
- **AND** when the vendor flow is present, the toolhead goes from the print to the cutter without first visiting the chute; the vendor flow moves to the chute after cutting
- **AND** when the vendor flow returns without moving the toolhead, as it does with no USB Box, with **Use QIDI Box** off, or when the new tool keeps the loaded slot, nothing is cut and the toolhead moves to the chute before the change's heat-up and purge, as stock G-code does
- **AND** Valve Oil's macros recognize a slicer filament change from print state, so slicer G-code passes no tool-change parameter
- **AND** the same slicer G-code remains correct with older supported firmware

#### Scenario: Slicer filament change that keeps the loaded Box slot skips the reheat
- **WHEN** a Valve Oil slicer filament change runs during a print under the vendor tool-change flow
- **AND** the Box slot loaded before the change is still loaded, with filament at the toolhead, when the slicer's filament-change heat wait runs
- **THEN** the nozzle returns to its pre-change target instead of waiting at the filament-change temperature
- **AND** the chute visit, purge, wipe, and the slicer's later temperature commands run unchanged
- **AND** a change that loads another slot, a direct-feed spool change, a stale record from an earlier change, and older firmware keep the slicer's heat wait

#### Scenario: Valve Oil's cut keeps the vendor reliability sequence
- **WHEN** Valve Oil's filament cut or the stock-named cutter macro used by vendor flows runs
- **THEN** the move off the cutter's side, the cutter approach point, how far the press goes, and the exit position are the newest supported stock cut's for that printer
- **AND** the toolhead reaches the approach point in one diagonal move and presses once, and the stock cut's extruder release, its dwells and held presses, and its idle dwell after the toolhead leaves the cutter are omitted
- **AND** the stock-named cutter macro homes only X and Y, and only when they need it, sets absolute positioning, and otherwise leaves the same modal state as stock for vendor callers

#### Scenario: Pre-scrape wiping retains the cooldown stages
- **WHEN** a fresh Box or external-spool start reaches an existing guarded pre-scrape chute wipe
- **THEN** each wipe uses two broad alternating-speed cycles followed by three finishing cycles at commanded 100 mm/s
- **AND** existing repeated cooldown wipe stages, temperature thresholds, conditional execution, purge quantities, and waste-release positioning are preserved rather than collapsed into one wipe
- **AND** the existing cooled rectangular rear-bed scrape is followed by three small circles with its cable-chain orientation and temperature safety gate intact

#### Scenario: Cooled scraping finishes with fast chute wiping
- **WHEN** a fresh Box or external-spool start completes its rear-bed scrape and guarded chute cleanup is available
- **THEN** the nozzle lifts clear and returns safely to the chute before performing four back-and-forth finishing cycles at commanded 200 mm/s
- **AND** waste-release positioning completes before leveling
- **AND** unavailable vendor cleanup objects are not called

#### Scenario: Valve Oil's cleanup uses fast non-extruding silicone wipes
- **WHEN** retained-filament startup, non-start purge cleanup, unload cleanup, or staged end cleanup reaches an existing silicone-wiper pass
- **THEN** it retains four back-and-forth finishing cycles at commanded 200 mm/s and its existing exit motion
- **AND** no mixed-speed pre-scrape pattern is substituted into these unrelated cleanup paths

#### Scenario: Wipe motion preserves state and unrelated cleanup
- **WHEN** either Valve Oil wipe pattern executes with the nozzle already positioned at the rear wiper
- **THEN** it preserves caller motion and extrusion modes, feed settings, and acceleration
- **AND** the wipe itself performs no extrusion, Y/Z repositioning, heater changes, fixed dwell, or bed scraping
- **AND** retained-filament startup, non-start purge cleanup, manual loading, unload cleanup, staged end cleanup, vendor cleanup commands, and slicer filament-change sequences retain their existing behavior
- **AND** retained-filament startup does not gain a rear-bed scrape or post-scrape sequence

#### Scenario: Chute waste release does not depend on vendor cleanup commands
- **WHEN** a Valve Oil chute wipe finishes
- **THEN** the toolhead leaves the chute and re-enters it at the trash position so the waste drops
- **AND** vendor `CLEAR_FLUSH` and `CLEAR_OOZE` are not called, so the release still happens on firmware that removes them
- **AND** caller motion modes and acceleration are restored

#### Scenario: End-print performs staged cooldown safely
- **WHEN** normal slicer end G-code runs
- **THEN** the toolhead reaches the chute, filament preparation and heater shutdown occur, and staged cooling and wiping complete before print end
- **AND** bed lowering follows the shared slicer rule
- **AND** delayed fan shutdown cannot turn off a fan used by a new or paused print
- **AND** OrcaSlicer applies the configured completion exhaust only when the last filament has both air filtration and its on-completion option on, while QIDI Studio passes zero and omits unsupported indexed completion-air placeholders

#### Scenario: Operator cancellation cools the nozzle before parking
- **WHEN** the operator stops a print with `CANCEL_PRINT`, from Fluidd, the touchscreen, or the console
- **THEN** the nozzle heater turns off and, with the nozzle at or above 170°C, the part fan runs at full before any park move
- **AND** the toolhead parks at the waste chute as the next scenario describes
- **AND** the part fan stays at full through the vendor print end until the nozzle is below 170°C, without holding the G-code queue
- **AND** a print started since, or an operator fan command, keeps the fan where it set it

#### Scenario: Operator cancellation drops the bed and parks at the chute without homing
- **WHEN** `CANCEL_PRINT` parks the toolhead, on every supported printer
- **THEN** with Z homed in Klipper's toolhead, the bed first drops 20 mm, or less where Z's travel ends sooner
- **AND** with X and Y homed in Klipper's toolhead, the toolhead then moves to the waste chute by the printer's chute approach, within its rear limits, at the height the drop left it
- **AND** the park follows Klipper's homed axes, not the vendor's own homed flag, so a print resumed after a power loss, whose Z the vendor resume sets without homing, still drops and parks
- **AND** an axis that isn't homed isn't moved, so without Z homed the toolhead goes to the chute at its height, and without X and Y homed it stays where it is
- **AND** the park never homes, cuts, wipes, purges, or extrudes

#### Scenario: Operator cancellation ends probing in progress
- **WHEN** the operator cancels a print through Klipper's `pause_resume/cancel` endpoint, as Fluidd and Valve Oil UI do, while print start probes the bed, on QIDI's Klipper or Valve Oil's
- **THEN** the probing ends before its next probe touch, with an error, and `CANCEL_PRINT` runs
- **AND** the print stays recorded as cancelled, and the error that ended the probing does not run the error cancellation
- **AND** scripts started after the cancel, `CANCEL_PRINT` and the next print's mesh included, probe as before

#### Scenario: Error cancellation drops the bed and parks nothing
- **WHEN** Valve Oil error cancellation executes
- **THEN** heaters, fans, optional Box heat, pause state, and print state are cleaned up before base cancellation
- **AND** with Z homed in Klipper's toolhead, the bed drops 50 mm, or less where Z's travel ends sooner, and without Z homed it doesn't move
- **AND** no homing, parking, wiping, or other toolhead motion occurs

#### Scenario: Operator helpers remain guarded and available
- **WHEN** Valve Oil macros load
- **THEN** supported bed-screw, probe-accuracy, mapping-reset, and startup reporting helpers are available
- **AND** each helper validates required printer state and hardware bounds before acting

### Requirement: Filament cut with the nozzle cold
Valve Oil's configuration SHALL provide a console command that cuts the filament at the toolhead with Valve Oil's cutter sequence at any nozzle temperature, without changing the heater, and SHALL refuse it while a print is running or paused or a vendor Box task is running or paused. While the cut runs, Klipper's cold-extrusion check SHALL let extruder retracts through and SHALL still refuse extrusion below `min_extrude_temp`; outside the cut the check SHALL be unchanged.

#### Scenario: A cut with the nozzle cold
- **WHEN** the printer is idle and the nozzle is below `min_extrude_temp`
- **THEN** X and Y are homed first if either is not, then the cutter sequence runs, including its 4 mm extruder retract
- **AND** the acceleration and G-code state are restored afterwards, also when the cut ends with an error
- **AND** after the cut, extruder moves below `min_extrude_temp` are refused again

#### Scenario: Extrusion during a cold cut
- **WHEN** an extruder move that extrudes is queued during the cut with the nozzle below `min_extrude_temp`
- **THEN** it is refused as Klipper refuses cold extrusion

#### Scenario: A cut while the printer or Box is busy
- **WHEN** a print is running or paused, or a vendor Box task is running or paused at a failed step
- **THEN** the command refuses without moving, and the console says why

### Requirement: Plus 5 motion follows its own hardware
On the Plus 5, Valve Oil's macros SHALL use the Plus 5's homing sequence, positions, cutter, wiper, and waste-chute coordinates under the same macro names as on the Max 4, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Plus 5 homing uses QIDI's sensorless currents without staging moves
- **WHEN** X or Y homes on a Plus 5
- **THEN** X and Y don't move before they home, and a full or X/Y home homes Y once, then X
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

### Requirement: Smart 5 motion follows its own hardware
On the Smart 5, Valve Oil's macros SHALL use the Smart 5's homing sequence, positions, cutter, wiper, scrape, and waste-chute coordinates under the same macro names as on the other printers, and SHALL issue no TMC driver or QIDI closed-loop driver command.

#### Scenario: Smart 5 homing uses QIDI's touches without staging moves
- **WHEN** X or Y homes on a Smart 5
- **THEN** X and Y don't move before they home, and a full or X/Y home homes X, then Y
- **AND** each axis takes QIDI's single touch at QIDI's homing current, then QIDI's checked second homing, then backs off 20 mm
- **AND** no `SET_TMC_CURRENT`, closed-loop homing mode, or enforce-mode command is sent

#### Scenario: Smart 5 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, scrape, park, or print-start moves run on a Smart 5
- **THEN** they use the Smart 5's coordinates, all inside its configured X −2–185 and Y −4–200 travel

#### Scenario: Smart 5 rear moves stay inside its chute window
- **WHEN** a Valve Oil macro or a project Smart 5 slicer pack moves the toolhead behind Y 180 on a Smart 5
- **THEN** the toolhead stays between X 66 and X 100 for the whole move, including where it crosses Y 180
- **AND** a move from behind Y 180 onto the bed comes straight forward to Y 180 first, including the travel after a filament change, pause, or cancelled part, and before probing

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
- **THEN** its start path follows the Smart 5 start-print contract, with no chamber command, and the prime line starts no further right than X 160

### Requirement: Q2 motion follows its own hardware
On the Q2, Valve Oil's macros SHALL use QIDI's Q2 homing sequence, positions, wiper, and scrape moves, and QIDI's Q2 cutter and waste-chute positions, under the same macro names as on the other printers, at QIDI's Q2 speeds and accelerations except in the common moves, which keep their own speeds and accelerations up to the Q2's top speed, QIDI's fastest Q2 travel speed, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Q2 homing keeps QIDI's sequence without staging moves
- **WHEN** X or Y homes on a Q2
- **THEN** X and Y don't move before they home, and a full or X/Y home homes Y, then X, then Y again, as QIDI's Q2 does
- **AND** both X/Y drivers use QIDI's 0.9 A homing current during each home, `run_current` is restored afterwards, and each axis backs off 10 mm as QIDI's Q2 macros do
- **AND** a full home first lowers the bed 5 mm and waits 2 seconds, as QIDI's does
- **AND** an axis a full home has given a made-up position counts as unhomed until a home finds it, so X alone homes Y first while Y's position is made up, and Z alone is a full home while X's or Y's is, and a lazy home (`G28 O`, as before the cut and the move to the chute, QIDI's names included) homes it again; a lazy home left with Z and one of X and Y is a full home

#### Scenario: Q2 cut presses at QIDI's cutter position
- **WHEN** the filament is cut on a Q2, by QIDI's tool change and unload or by Valve Oil's macros
- **THEN** the toolhead homes only X and Y if they aren't homed, and presses the front-left cutter once to QIDI's X -0.5, without QIDI's second press and 1 second holds, as every printer's cut does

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

### Requirement: QIDI Box unload and eject with the nozzle cold
Valve Oil's configuration SHALL run `UNLOAD_FILAMENT_CONTROL` and `EJECT_FILAMENT_CONTROL` of a Box slot or the external spool without heating the hotend while no print is running or paused, with `COLD=1` or no `COLD`, when the vendor flow has only heat, cut, unload, and eject steps of the Box or the external spool; `COLD=0` SHALL leave them unchanged. Cold extruder retracts SHALL pass as during a cold cut, and extrusion below `min_extrude_temp` SHALL still be refused.

#### Scenario: A cold unload or eject
- **WHEN** a Box slot's unload or eject runs with `COLD=1` or no `COLD`, no print is running or paused, and the nozzle is below `min_extrude_temp`
- **THEN** the vendor flow cuts, retracts, and unloads or ejects without any `M109`, and finishes at the chute with the hotend off and without the vendor's post-heat dwell and wipe
- **AND** when the flow cuts, the heat step's move to the chute is skipped, so the toolhead goes from the bed drop and any X/Y home straight to the cutter
- **AND** afterwards extruder moves below `min_extrude_temp` are refused again

#### Scenario: QIDI's touchscreen unload
- **WHEN** QIDI's touchscreen unloads (`M603`) on any printer, with no print running or paused
- **THEN** it runs `UNLOAD_FILAMENT_CONTROL` of the external spool's slot 16, as Valve Oil UI and the VO screen do, which unloads the external spool or the loaded Box slot cold, drops the bed first, homes only X and Y, and ends at the chute
- **AND** QIDI's touchscreen gets the states and messages QIDI's `M603` sends, in QIDI's order, and none of the 250 °C heating, Z home, or wipe moves of QIDI's own `M603`

#### Scenario: A cold external spool unload
- **WHEN** the external spool's unload runs with `COLD=1` or no `COLD`, and no print is running or paused
- **THEN** the vendor flow cuts, retracts, and wipes without any `M109`, and finishes at the chute with the hotend off
- **AND** the heat step's move to the chute is skipped, so the toolhead goes from the bed drop and any X/Y home straight to the cutter

#### Scenario: Retrying a cold flow
- **WHEN** a cold flow pauses at a failed step and `FLOW_RETRY` runs
- **THEN** the step reruns cold, without heating

#### Scenario: A flow with other steps
- **WHEN** the vendor chooses a flow with steps other than heat, cut, unload, and eject, such as one that loads
- **THEN** the flow runs and heats as the vendor's does, and with `COLD=1` the console says why it heats

#### Scenario: A heated unload or eject
- **WHEN** an unload or eject runs with `COLD=0`, during a print, or without `vo_cold_cut`, and gives no `COLD=1`
- **THEN** the vendor flow runs and heats as the vendor's does, moving to the chute before it heats

#### Scenario: Cold during a print
- **WHEN** `COLD=1` is given while a print is running or paused
- **THEN** the command refuses without moving, and the console says why
