## ADDED Requirements

### Requirement: Every printer homes X and Y in the same order, clear of the rear
Valve Oil's homing SHALL touch Y, then X, then Y again, then X again in every full or X/Y home, on every supported printer, from anywhere the toolhead can be. Each touch SHALL keep the printer's own homing currents, back-offs, homing modes, and speeds, and on the Max 4 QIDI's closed-loop handling and the X/Y homing guard. X SHALL never move behind the bed's rear edge while it homes, where only the chute fits. The command order is the homing contracts' in `openspec/contracts/gcode-paths/`.

#### Scenario: A full or X/Y home from the chute
- **WHEN** the toolhead is in or at the waste chute, or anywhere on the bed, and a full or X/Y home runs
- **THEN** Y homes first, toward the front, so the toolhead comes straight forward out of the chute before X moves
- **AND** X then homes, and Y and X touch again, each backing off as the printer's homing does, and a full home goes on to Z

#### Scenario: X homed alone
- **WHEN** X homes alone, by `G28 X`, by a lazy home with Y homed and X not, as before the cut and the move to the chute, or by a QIDI Box flow
- **THEN** with Y homed and the toolhead behind the bed, the toolhead first comes straight forward along Y to the bed's rear edge, keeping X, then X homes
- **AND** with Y not homed, it is an X/Y home, Y first
- **AND** on the Max 4, whose homing gives both X and Y a made-up position, it is always an X/Y home

## MODIFIED Requirements

### Requirement: A home counts as homed only what it homed
Valve Oil's homing SHALL leave an axis it didn't home counted as homed only if it was homed before, on every printer, so a position Klipper never measured isn't taken as known.

#### Scenario: X and Y homed with Z not homed
- **WHEN** X, Y, or both are homed while Z isn't homed, as after the motors were turned off
- **THEN** Z is still not homed afterwards, and a Y-only home, or an X-only home with Y homed, leaves the other of them as it was
- **AND** an X-only home with Y not homed homes Y too, and on the Max 4 an X-only home always homes Y with it

### Requirement: Plus 5 motion follows its own hardware
On the Plus 5, Valve Oil's macros SHALL use the Plus 5's homing sequence, positions, cutter, wiper, and waste-chute coordinates under the same macro names as on the Max 4, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Plus 5 homing uses QIDI's sensorless currents without staging moves
- **WHEN** X or Y homes on a Plus 5
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, Y, and X, as on every printer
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
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, Y, and X, as on every printer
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
- **WHEN** a QIDI Box or external spool load, unload, or eject finishes at the waste chute between prints, from Valve Oil UI, the VO screen, QIDI's touchscreen, or the console, or `CANCEL_PRINT` parks at the chute, or a print ends with Valve Oil's end G-code
- **THEN** the toolhead then comes straight forward along Y, keeping X, to Y 169, clear of the rear window
- **AND** a filament change or unload during a print that goes on printing, a flow that pauses for the operator or is stopped, and QIDI's touchscreen load waiting for filament stay at the chute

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
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, and Y, as QIDI's Q2 does, and then X again, as on every printer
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
