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
- **THEN** exactly one cut occurs: Valve Oil's cut when the Box tool-change flow is absent, or the Box flow's cut when it is present
- **AND** when the Box flow is present, the toolhead goes from the print to the cutter without first visiting the chute; the Box flow moves to the chute after cutting
- **AND** when the Box flow returns without moving the toolhead, as it does with no USB Box, with **Use QIDI Box** off, or when the new tool keeps the loaded slot, nothing is cut and the toolhead moves to the chute before the change's heat-up and purge, as stock G-code does
- **AND** Valve Oil's macros recognize a slicer filament change from print state, so slicer G-code passes no tool-change parameter
- **AND** the same slicer G-code remains correct with older supported firmware

#### Scenario: Slicer filament change that keeps the loaded Box slot skips the reheat
- **WHEN** a Valve Oil slicer filament change runs during a print under the Box tool-change flow
- **AND** the Box slot loaded before the change is still loaded, with filament at the toolhead, when the slicer's filament-change heat wait runs
- **THEN** the nozzle returns to its pre-change target instead of waiting at the filament-change temperature
- **AND** the chute visit, purge, wipe, and the slicer's later temperature commands run unchanged
- **AND** a change that loads another slot, a direct-feed spool change, a stale record from an earlier change, and older firmware keep the slicer's heat wait

#### Scenario: Valve Oil's cut keeps the vendor reliability sequence
- **WHEN** Valve Oil's filament cut or the stock-named cutter macro used by Box flows runs
- **THEN** the move off the cutter's side, how far the press goes, and the exit position are the newest supported stock cut's for that printer, and so is the cutter approach point where it is clear of the stock cut's guard, and otherwise it is the stock cut's X off the cutter's side at the stock approach Y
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

### Requirement: A Box runout waits for the toolhead sensor
With a USB Box, Valve Oil SHALL have no distance-based runout (`AUTO_RELOAD_FUNC` does nothing), so a print uses the filament in the tube and the toolhead sensor takes the runout. It SHALL keep `auto_reload_detect` on, so a tool change after a slot runs out purges the rest at the chute. Until saved, `vo_box_runout` SHALL follow the settings it replaced (`vo_box_runout_auto_continue` on is `type`, `auto_reload_detect` on is `type_color`, else `pause`), and Klipper's first start SHALL save it.

#### Scenario: Pause
- **WHEN** a Box slot's tail passes the hub without an order with `pause`
- **THEN** the print carries on without a purge and pauses for the operator when the toolhead sensor runs out, with the pause alert and the slots offered

#### Scenario: The tail leaves the slot's drive
- **WHEN** a Box slot's inlet clears and eight feeds in a row then leave the Box buffer asking for filament, so the feed unties the slot without pausing
- **THEN** the print carries on with the tail in the tube until the toolhead sensor runs out

#### Scenario: The toolhead sensor is off
- **WHEN** a Box slot runs out with the toolhead filament sensor turned off
- **THEN** the print carries on without pausing

#### Scenario: Updating from QIDI's reload
- **WHEN** Klipper starts with `auto_reload_detect` on and `vo_box_runout` unsaved
- **THEN** `vo_box_runout` is saved as `type_color` and `auto_reload_detect` stays on

### Requirement: When a runout doesn't continue by itself
A continue without the operator SHALL be tried once per runout. The print SHALL stay paused, with the pause alert and the slots offered, and `vo_box_runout_continue`'s error SHALL say why, when the filament that ran out has no type, no slot qualifies, or the picked slot doesn't load. After an external spool runout it SHALL NOT be tried.

#### Scenario: Nothing to pick
- **WHEN** 1A with PLA runs out with the setting on and the only other loaded slot holds PETG
- **THEN** the print stays paused, the pause alert plays, and the runout card says no other loaded slot holds PLA

#### Scenario: The picked slot doesn't load
- **WHEN** the picked slot fails to load
- **THEN** the print stays paused on the slot it had, with the load's reason, and no other slot is tried until the operator picks one

### Requirement: Continue after a tangled Box spool
When Valve Oil's Box feed pauses a print because the Box can't feed the printing slot (`QDE_004_013`), Valve Oil SHALL treat the pause as a runout of the tool's slot, reported as tangled, with the same automatic continue and choices except the external spool. Continuing SHALL first unload the tangled slot and SHALL load the chosen slot only when the toolhead and hub sensors then read clear.

#### Scenario: Same type takes over
- **WHEN** 1A's PETG spool stops turning with `type`, the Box feed pauses the print, and 1B holds PETG
- **THEN** 1A unloads, 1B loads, the print carries on from 1B at its temperature, and no pause alert plays

#### Scenario: Pause
- **WHEN** the same happens with `pause` and no backups
- **THEN** the print stays paused, the pause alert plays with the reason `tangled`, and 1B is offered but not 1A or the external spool

#### Scenario: The tangled slot doesn't unload
- **WHEN** 1A's filament stays at the toolhead after its unload
- **THEN** nothing else loads, the tool keeps 1A, and the runout card says 1A didn't unload

### Requirement: Tangled Box slots
A Box slot the Box feed paused a print for SHALL be saved as Tangled in `vo_box_tangled`, across restarts, until `VO_BOX_TANGLE_CLEAR SLOT=<n>` clears it or the print resumes from it. A Tangled slot SHALL NOT be offered or picked after a runout, offered as a backup, or loaded with `LOAD_FILAMENT_CONTROL`, and SHALL eject as before.

#### Scenario: Freed by hand
- **WHEN** the operator frees 1A's filament during the pause and resumes
- **THEN** the print carries on from 1A, and 1A is no longer Tangled

#### Scenario: Loading a Tangled slot
- **WHEN** an operator loads a Tangled slot
- **THEN** the load is refused with how to clear the mark, and the slot loads once it's cleared

#### Scenario: Between prints
- **WHEN** a Box can't feed a slot with no print running, as when filament is pulled by hand
- **THEN** nothing pauses and no slot is marked

### Requirement: Every resume waits for filament at the toolhead
The operator's `RESUME_PRINT` on a paused print SHALL apply `RESUME`'s filament check. While the toolhead's filament switch reports no filament it SHALL be refused, saying to load filament first, unless Use QIDI Box is off and the operator turned external-spool runout pausing off with `VO_FILAMENT_SENSOR ENABLE=0`. `RESUME_PRINT` run inside `RESUME` or Valve Oil's Box resume `TRY_RESUME_PRINT` SHALL run as before.

#### Scenario: RESUME_PRINT on a runout pause
- **WHEN** the operator sends `RESUME_PRINT` while a print is paused for a runout and the toolhead has no filament
- **THEN** it's refused with `Load filament before resuming the print. The toolhead's filament sensor sees none.`, the print stays paused, and nothing moves
