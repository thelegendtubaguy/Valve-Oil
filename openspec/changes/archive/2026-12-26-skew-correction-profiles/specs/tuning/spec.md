# Spec Delta

## ADDED Requirements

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

## MODIFIED Requirements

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
