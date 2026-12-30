## ADDED Requirements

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

## RENAMED Requirements

- FROM: `### Requirement: What was measured belongs to a filament and a printer`
- TO: `### Requirement: What was measured belongs to a filament, a hotend, and a printer`

## MODIFIED Requirements

### Requirement: What was measured belongs to a filament, a hotend, and a printer
A result SHALL be used for every spool of its filament on the printer that measured it while the hotend it was measured with is the chosen one, and SHALL NOT be shared with paired printers. A result saved before hotends could be chosen SHALL count as bimetal 0.4 mm. It SHALL outlast restarts and updates, follow its filament to a new ID, and never pass to another filament that takes the ID. Removing it SHALL remove both the pressure advance and the max flow for that hotend, and leave the filament's results for other hotends.

#### Scenario: The ID now belongs to another filament
- **WHEN** a filament that was never measured has the ID a measured one had
- **THEN** its prints use the print file's pressure advance and aren't slowed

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
Valve Oil UI SHALL let an operator change a filament's measured max flow, and its pressure advance at each flow that was measured, by typing a value or dragging the curve's point, wherever it shows what was measured of the filament, for each hotend it was measured with. The VO screen, which has no filament library to edit in, SHALL show the edited values. Only a curve that pushes the filament further ahead at each higher flow SHALL be saved. What was measured SHALL be kept, and Reset or another measurement SHALL replace the edit.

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

### Requirement: Prints measure new filaments
With `vo_measure_new_filaments` on, a print with Valve Oil's start G-code SHALL measure what is missing of a filament's pressure advance and max flow for the chosen hotend when it first loads it: the first filament at print start, and each other one at the print's first change to it, before the print goes on. It SHALL use the nozzle temperature the print file has for that filament, and the rest of the print SHALL use the results. The setting SHALL be off until the operator turns it on, in either UI.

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

### Requirement: Measuring during a print never fails it
A measurement a print makes that fails SHALL leave the print going on with the print file's values, and the console SHALL say why. The printer SHALL NOT try that measurement of that filament again by itself with that hotend until the operator measures the filament or removes what was measured of it.

#### Scenario: The filament can't be measured
- **WHEN** the extruder slips during a print's measurement
- **THEN** the print goes on, and the next print with that filament doesn't try again
