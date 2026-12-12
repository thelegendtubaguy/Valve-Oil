# pause-cancel-and-resume Specification

## Purpose

What happens when a print stops short of its end: pauses and their alerts, runouts and continuing from them, cancelling,
cancelled parts, and resuming after a power loss.

## Requirements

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

### Requirement: Any part-fan command ends the cancel cooldown
After a cancel starts its nozzle cooldown, any command that sets the part fan's speed, `M106`, `M107`, or `SET_FAN_SPEED FAN=cooling_fan` from the console, Fluidd, or Valve Oil UI, SHALL end the cooldown, so the cooldown no longer changes the fan. `M107` during the cancel's own print end SHALL still leave the fan at full.

#### Scenario: Fan slider during the cooldown
- **WHEN** an operator sets the part fan with a fan slider while the cancel cooldown holds it at full
- **THEN** the fan stays at the operator's speed after the nozzle cools below 170 °C

#### Scenario: Commands with no cooldown running
- **WHEN** a print sends part-fan commands and no cancel cooldown is active
- **THEN** the cooldown's state is not written

### Requirement: Paused prints cancel after the pause timeout
A paused print's idle timeout SHALL be the hours in the `vo_pause_timeout_hours` saved variable, or QIDI's 72 when it is absent or not a positive number. When that idle timeout runs out with the print still paused, the print SHALL be cancelled as Fluidd's cancel does.

#### Scenario: Pause sets the timeout
- **WHEN** `PAUSE` pauses a print, including a `PAUSE` that fails after pausing
- **THEN** Klipper's idle timeout becomes `vo_pause_timeout_hours` hours, or 72 hours
- **AND** a `PAUSE` while already paused leaves the timeout unchanged

#### Scenario: Timeout on a paused print
- **WHEN** the idle timeout runs out while the print is paused
- **THEN** after QIDI's idle G-code, the file print ends, `CANCEL_PRINT` runs, and the console says why
- **AND** if `CANCEL_PRINT` fails, the error cancellation ends the print instead

#### Scenario: Timeout without a paused print
- **WHEN** the idle timeout runs out with no paused print
- **THEN** only QIDI's idle G-code runs

#### Scenario: The idle G-code's message
- **WHEN** QIDI's idle G-code runs, paused or not
- **THEN** its `Pause Timeout: Turn off heaters` line instead says how many hours nothing ran and that the heaters and part fan are off, and `klippy.log` records it
- **AND** an idle G-code without QIDI's line is left as it is

### Requirement: Nozzle off after CLEAR_NOZZLE outside a print
QIDI's `CLEAR_NOZZLE` SHALL run unchanged. When it ends or fails while no print is running or paused and QIDI's main status is ready, the nozzle heater SHALL be turned off and the console SHALL say so.

#### Scenario: Run on its own
- **WHEN** `CLEAR_NOZZLE` is run from the console or a macro button with no print or calibration running
- **THEN** after QIDI's purge and wipe the nozzle heater is off instead of at 140 °C, also when `CLEAR_NOZZLE` stops with an error

#### Scenario: Print start, calibration, and prints
- **WHEN** `CLEAR_NOZZLE` runs in a print, a paused print, QIDI's print start, or QIDI's bed calibration
- **THEN** the nozzle stays at QIDI's 140 °C for what follows

### Requirement: A print resuming is shown
Klipper's status SHALL report a `RESUME` as resuming for as long as it runs, however it was sent, and no longer once it ends, also when it ends with an error. While a paused print resumes, Valve Oil UI SHALL show it resuming, with the nozzle heating to its target until it reaches it and the purge and wipe after, and SHALL NOT offer **Resume** again.

#### Scenario: Resume heats, purges, and prints
- **WHEN** `RESUME` runs on a paused print, from Valve Oil UI, Fluidd, or the touchscreen
- **THEN** Valve Oil UI's top bar says **Resuming** and the print card names the nozzle heating, then the purge and wipe, without the card changing size
- **AND** once Klipper reports the print printing, the print card shows it printing

#### Scenario: Resume that stops with an error
- **WHEN** `RESUME` stops with an error and the print stays paused
- **THEN** Valve Oil UI shows the print paused, with **Resume**

### Requirement: Continue from another slot after a Box runout
While a print is paused because a QIDI Box slot ran out, VO UI SHALL show which slot ran out, suggest a loaded slot holding the same filament, and let the operator continue the print from any loaded slot or after loading a new spool into the empty slot. Continuing SHALL be refused unless the print is paused for a Box slot runout and the chosen slot has filament.

#### Scenario: Continue from another slot
- **WHEN** an operator continues a print paused by a Box slot runout from another loaded slot
- **THEN** the slot loads, the print resumes feeding from it, VO UI shows it as the feeding slot, and later tool changes to that tool use it

#### Scenario: Refill the same slot
- **WHEN** the operator loads a new spool into the slot that ran out and continues from it
- **THEN** the print resumes feeding from that slot

#### Scenario: Load fails
- **WHEN** the chosen slot fails to load
- **THEN** the print stays paused and VO UI shows why

### Requirement: Filament changes and pauses move inside cancelled parts
Valve Oil's configuration SHALL let moves through Klipper's object exclusion during a print from `TOOL_CHANGE_START` to `TOOL_CHANGE_END`, while the vendor tool change `T_MANAGER` runs, and while the print is paused, on every printer and whatever slicer wrote the file. A cancelled part's own lines outside those times SHALL still be dropped.

#### Scenario: Filament change inside a cancelled part
- **WHEN** a print reaches `TOOL_CHANGE_START` while inside a cancelled part, after the slicer's lift was dropped
- **THEN** before any other move, the nozzle moves straight up to the G-code's height at its position, and the cut, the extruder's pull-back and load, and the purge and wipe all move the toolhead and extruder
- **AND** after `TOOL_CHANGE_END`, the cancelled part's lines are dropped and the next part prints where the G-code puts it

#### Scenario: Paused inside a cancelled part
- **WHEN** the print is paused while inside a cancelled part
- **THEN** the pause's moves, from the pause's start, and any moves or extrusion made while paused move the toolhead and extruder, so the pause parks at the chute as it does outside a cancelled part
- **AND** once the print runs again, the cancelled part's lines are dropped

#### Scenario: A filament change that never ends
- **WHEN** `TOOL_CHANGE_START` is not followed by `TOOL_CHANGE_END` before the next `EXCLUDE_OBJECT_START` or `EXCLUDE_OBJECT_END`, or before the print file is reset
- **THEN** the filament change ends there, and the cancelled part's lines after it are dropped

### Requirement: Power-loss resume keeps cancelled parts skipped
When parts were cancelled before a power loss, optimized configuration SHALL, after the vendor power-loss resume puts the toolhead back, start the part the print file restarts inside, from the last part label before that point, on every printer. A cancelled part's lines SHALL be dropped from the first, and a restart inside a filament change SHALL move as a filament change inside a cancelled part does. A vendor resume that differs from the version this was written for SHALL run unchanged.

#### Scenario: Power lost inside a cancelled part
- **WHEN** power is lost while the print is inside a cancelled part and the vendor resume restarts the file inside it
- **THEN** none of the cancelled part's lines move the toolhead or extruder, and the next part prints where the G-code puts it

#### Scenario: Power lost during a filament change inside a cancelled part
- **WHEN** the vendor resume restarts the file between `TOOL_CHANGE_START` and `TOOL_CHANGE_END` inside a cancelled part
- **THEN** the toolhead lifts and goes to the chute before the rest of the filament change, which moves the toolhead and extruder, and the cancelled part's lines after `TOOL_CHANGE_END` are dropped

### Requirement: Power-loss resume starts from where the toolhead is
When the resume record holds the toolhead's position, the vendor power-loss resume SHALL take the toolhead to be there, SHALL NOT move it toward the print before X and Y are homed, and SHALL then put it at the print's height as the vendor resume does. A record without the position, or a vendor resume that differs from the version this was written for, SHALL resume unchanged.

#### Scenario: Resumed after a pause
- **WHEN** a print paused, its pause raised Z, and the print is resumed after a power cut or a Klipper stop
- **THEN** the nozzle comes down to the height the print stopped at, not the pause's raise above it

#### Scenario: Resumed after a stop while printing
- **WHEN** the print stopped while printing with a Z offset applied
- **THEN** the first move after the resume is at the height the print stopped at, with the vendor's restored offset

### Requirement: Power-loss resume waits for filament at the toolhead
The vendor power-loss resume SHALL NOT start while the toolhead's filament switch reports no filament, from any app or command, and the touchscreen and VO UI SHALL say to load filament first instead of offering to resume. A printer without the switch SHALL resume as before.

#### Scenario: Paused for a runout when the power went off
- **WHEN** a print paused for a runout loses power, the printer starts again, and the toolhead has no filament
- **THEN** the resume offer says to load filament first, a resume sent anyway is refused with that reason, and once filament reaches the toolhead the resume can start

### Requirement: External spool load alert
While QIDI's external spool load is in its bite or load step and the toolhead filament sensor has read no filament for at least 1 s, Valve Oil configuration SHALL play the call of the tune in `vo_load_alert_tune` on the beeper, again 20 s later, then every 45 s until 5 minutes after the wait started. When the sensor sees filament, it SHALL play the tune's answer. A wait that ends without filament SHALL end without the answer.

#### Scenario: Filament back out
- **WHEN** filament goes in, gets the answer, and comes back out while the load still waits
- **THEN** the next call plays 20 s after the answer

#### Scenario: Filament pushed in after a call
- **WHEN** an external spool load reaches its load step with the toolhead empty and the default tune
- **THEN** the beeper knocks shave-and-a-haircut, and when the sensor sees filament it knocks two bits

#### Scenario: Load stopped
- **WHEN** the operator stops the load while it waits
- **THEN** no answer plays and no further call plays

### Requirement: External spool load alert tunes
`vo_load_alert_tune` SHALL be `knock` (the default), `heartbeat`, `morse`, `clave`, `sonar`, `bounce`, or `off`, which plays nothing. Each note and gap SHALL be at least 100 ms, and the beeper SHALL end off. The alert SHALL NOT move a motor, heat, or change QIDI's flow.

#### Scenario: Tune off
- **WHEN** `vo_load_alert_tune` is `off` and an external spool load waits for filament
- **THEN** the beeper stays silent, and the light still breathes amber unless `vo_load_alert_light` is `0`

### Requirement: External spool load alert light
On printers with QIDI's RGB light, while the alert's wait lasts, the light SHALL breathe amber, unless `vo_load_alert_light` is `0`. When the sensor sees filament, the light SHALL show green for 2 s and then return to the effect `VO_LIGHT_EFFECT` last set. A wait that ends without filament SHALL return the light at once. The alert SHALL NOT change `VO_LIGHT_EFFECT`'s saved effect.

#### Scenario: Light returns to the operator's effect
- **WHEN** the light was off and filament goes in during the wait
- **THEN** the light breathes amber during the wait, shows green for 2 s, and turns off

### Requirement: External spool load alert settings and test
Valve Oil UI SHALL show `vo_load_alert_tune` and, on printers with the RGB light, `vo_load_alert_light` in Settings → Printer, with a Play button that runs `VO_LOAD_ALERT_TEST` for the chosen tune. `VO_LOAD_ALERT_TEST [TUNE=] [PART=call|answer|both]` SHALL play a tune's call, answer, or both on the beeper, defaulting to the saved tune and both. It SHALL refuse an unknown tune or part, and a printer without `[output_pin beeper]`.

#### Scenario: Previewing a tune
- **WHEN** the operator chooses Sonar and presses Play
- **THEN** the beeper plays Sonar's call, then its answer

### Requirement: Pause alert
When a print pauses without the operator asking, Valve Oil configuration SHALL play the call of the tune in `vo_load_alert_tune` on the beeper and breathe the RGB light amber when `vo_load_alert_light` is on, once the pause settles (no command running for 1 s), again 20 s later, then every 45 s until 5 minutes on. The alert SHALL end quietly when the print resumes or is cancelled.

#### Scenario: External spool runout
- **WHEN** the toolhead sensor runs out while printing from the external spool and the print pauses
- **THEN** the tune plays and the light breathes amber, and the reason is `external_runout`

#### Scenario: QIDI's automatic reload takes over
- **WHEN** a Box slot runs out, the print pauses, and QIDI's automatic reload loads another slot and resumes inside the runout's command
- **THEN** no tune plays and no reason is reported

#### Scenario: The operator pauses
- **WHEN** the operator presses Pause in Valve Oil UI, the VO screen, or Fluidd
- **THEN** no tune plays and no reason is reported

#### Scenario: Resumed before the reminders end
- **WHEN** the print resumes 30 s after an alerting pause
- **THEN** no further call plays and the light goes back to what `VO_LIGHT_EFFECT` last set

#### Scenario: Loading during the pause
- **WHEN** an external spool load waits for filament while the print is paused on a runout
- **THEN** the load alert's call and answer play, and the pause alert plays nothing meanwhile

#### Scenario: Tune off
- **WHEN** `vo_load_alert_tune` is `off`
- **THEN** a pause plays nothing, and the light still breathes when `vo_load_alert_light` is on

### Requirement: The operator's own pause is quiet
A pause from Klipper's `pause_resume/pause` endpoint, or from a console script that is only `PAUSE`, `M601`, or `M25`, SHALL NOT alert or report a reason.

#### Scenario: PAUSE typed in a console
- **WHEN** the operator types `PAUSE` in Fluidd's console during a print
- **THEN** no tune plays and no reason is reported

### Requirement: Pause reason
While a print is paused without the operator asking, `vo_load_alert` SHALL report the reason, read once the pause settles and kept until the print resumes or is cancelled: `spool_choice`, `external_runout`, `box_runout`, `reload_failed`, `box_step` with the Box step, `step_loss`, or `paused_by_print`.

#### Scenario: A Box step fails
- **WHEN** QIDI's Box code pauses the print with its task paused on `EXT_CUT`
- **THEN** the reason is `box_step` and the step is `EXT_CUT`

#### Scenario: A slicer pause
- **WHEN** the print file's `M600` pauses the print
- **THEN** the reason is `paused_by_print`

### Requirement: Continue after any runout
A print paused by a Box slot runout or an external spool runout SHALL be able to continue, through `VO_RUNOUT_CONTINUE SLOT=<n>`, from a loaded Box slot of the same material family as the filament that ran out, in any color, or, after a Box slot runout, from the external spool (`SLOT=16`). When the filament that ran out has no type, every loaded slot SHALL be offered. `vo_box_runout_continue` SHALL report the choices, and any other slot SHALL be refused.

#### Scenario: Box runout to a slot of another color
- **WHEN** slot 1A with red PLA Matte runs out and 2B holds blue PLA Silk
- **THEN** 2B is offered, and continuing from it loads 2B and resumes at the print's temperature

### Requirement: Material families for runouts
A filament's family SHALL be its `type` in QIDI's filament list or Valve Oil's filament catalog, without a trailing `+`, a filler suffix (`-CF`, `-GF`, with or without a number), an `-AERO` variant, or a support `-S`, with PET counted as PETG and every nylon (PA, PA6, PA12, UltraPA, PAHT) as PA.

#### Scenario: A filled filament to its plain one
- **WHEN** slot 1A with PLA-CF runs out and 1B holds PLA Basic
- **THEN** 1B is offered

#### Scenario: Another material isn't offered
- **WHEN** slot 1A with PLA runs out and 1B holds PETG
- **THEN** 1B isn't offered, and `VO_RUNOUT_CONTINUE SLOT=1` is refused

### Requirement: Continuing keeps the print's settings
Continuing after a runout SHALL keep the print's temperatures. A continue that changes between the Box and the external spool SHALL set Use QIDI Box for the rest of the print and put it back when the print ends.

#### Scenario: External runout to a Box slot
- **WHEN** the external spool set to PLA runs out during a print with a Box connected and 1C holds PLA
- **THEN** 1C is offered, and continuing from it turns Use QIDI Box on for the rest of the print, loads 1C, and resumes

#### Scenario: Box runout to the external spool
- **WHEN** a Box slot runs out and the operator chooses the external spool
- **THEN** Use QIDI Box is off for the rest of the print, the external load waits for filament, and the print resumes once it's loaded

#### Scenario: Unknown material
- **WHEN** the external spool has no filament set and runs out with a Box connected
- **THEN** every loaded Box slot is offered with its filament shown

### Requirement: Paused state and resume temperature follow stock PAUSE
Valve Oil's cancel of a paused print SHALL restore the G-code state named by the printer profile's `pause_state`, or `_KM_PAUSE_OVERRIDE_STATE` when the profile sets none. Valve Oil's resume of a paused Box print SHALL heat the nozzle in the chute to `RESUME_PRINT`'s `saved_extruder_temp`, or to its `etemp` where the firmware's `RESUME_PRINT` keeps the paused temperature there.

#### Scenario: Cancelling a paused print on a Q2
- **WHEN** a paused print is cancelled on a Q2
- **THEN** the G-code state QIDI's Q2 `PAUSE` saved as `PAUSE` is restored

#### Scenario: Resuming a Box print on firmware that keeps `etemp`
- **WHEN** a paused Box print resumes and `RESUME_PRINT` holds its paused temperature in `etemp`
- **THEN** the nozzle heats to that temperature in the chute before QIDI's Box resume cuts

#### Scenario: Pausing a Q2 print fed from the Box
- **WHEN** a Q2 print pauses while a Box slot feeds the extruder
- **THEN** every step of QIDI's Q2 `PAUSE` runs except the one that disables the Box feeder under a name Klipper does not know
- **AND** while a stopped home's made-up position stands, the lift and the park to QIDI's clear position are skipped, and the moves to the chute are absolute
- **AND** the pause raises no error

#### Scenario: Travelling away from the Q2 waste chute
- **WHEN** a print start, a lone X or Z home, or the bed soak test travels on a Q2 whose toolhead is behind the bed
- **THEN** the toolhead first moves straight forward to the bed's rear edge, Y270
- **AND** a lone X or Z home on another printer is unchanged

### Requirement: Continue a Box runout without the operator
With `vo_box_runout_auto_continue` at `1` (default `0`), a print paused by a Box slot runout that QIDI's reload didn't take over SHALL continue by itself, as the operator's pick does, from the first slot `vo_box_runout_continue` offers whose filament has the same type as the one that ran out, in any color. It SHALL NOT pick the slot that ran out or the external spool, and no pause alert SHALL play when the slot loads. Valve Oil UI SHALL offer the setting in Settings → Printer with a Box.

#### Scenario: Runout to another color of the same type
- **WHEN** slot 1A with black PLA Matte runs out with the setting on, 1B holds white PLA Silk, and 1C holds PLA-CF
- **THEN** the print continues from 1B at its temperature, the tool uses 1B for the rest of the print, and no pause alert plays

#### Scenario: Several spools in turn
- **WHEN** 1A runs out and the print continues from 1B, and later 1B runs out while 1C holds PLA
- **THEN** the print continues from 1C

#### Scenario: Off
- **WHEN** a Box slot runs out with the setting unset
- **THEN** the print pauses for the operator as before

### Requirement: When a runout doesn't continue by itself
A continue without the operator SHALL be tried once per runout. The print SHALL stay paused, with the pause alert and the slots offered, and `vo_box_runout_continue`'s error SHALL say why, when the filament that ran out has no type, no slot qualifies, or the picked slot doesn't load. After QIDI's own reload failed, or after an external spool runout, it SHALL NOT be tried.

#### Scenario: Nothing to pick
- **WHEN** 1A with PLA runs out with the setting on and the only other loaded slot holds PETG
- **THEN** the print stays paused, the pause alert plays, and the runout card says no other loaded slot holds PLA

#### Scenario: The picked slot doesn't load
- **WHEN** the picked slot fails to load
- **THEN** the print stays paused on the slot it had, with QIDI's reason, and no other slot is tried until the operator picks one
