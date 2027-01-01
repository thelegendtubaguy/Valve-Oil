# qidi-box-filament Specification

## Purpose

Moving filament with a QIDI Box and without one: feeding, loading, unloading, ejecting, cutting, wiping, stopping a
flow, the external spool, and the Box configuration Valve Oil writes.

## Requirements

### Requirement: Non-owning QIDI Box reconciliation
The installer SHALL keep an available QIDI Box usable without claiming ownership of vendor saved variables or silently replacing existing non-empty tool mappings. Only a USB Box in `box.cfg` SHALL count as an available Box.

#### Scenario: Optional Box state is reconciled conservatively
- **WHEN** the Box stack is available
- **THEN** a new install turns Box support on without asking, and a later install or update leaves Box support as the operator set it
- **AND** missing active mappings are created as identity mappings
- **AND** existing non-empty mappings are left as they are, and no run asks about them

#### Scenario: Only a USB Box is available
- **WHEN** `box.cfg` sets up a USB Box
- **THEN** Box enablement and tool-mapping reconciliation treat the Box as available
- **AND** a printer with no USB Box is not treated as Box-capable because QIDI's software loads its Box controller or counts an RS-485 Box

#### Scenario: Automatic reconciliation preserves vendor state
- **WHEN** noninteractive install or update observes Box topology while the printer is idle
- **THEN** missing active mappings are created and existing non-empty mappings are preserved
- **AND** busy, unavailable, or not-ready Klipper state causes no reconciliation writes
- **AND** every write uses Klipper's live `SAVE_VARIABLE` command through Moonraker, verifies its live value and, when a source-patch restart occurs, verifies it again after the replacement process; it never restores a whole saved-variable file during rollback
- **AND** a write Moonraker accepted but Klipper has not answered within 10 seconds, as while QIDI's start-up Box check holds the G-code queue, is not sent again: the operator is told the installer is waiting, and the install fails only when the live value has not appeared after 10 minutes
- **AND** saved-variable changes are excluded from installer ownership and uninstall

### Requirement: Filament and QIDI Box state lifecycle
Valve Oil's macros SHALL keep external-spool runout policy independent from Box runout handling, retain filament only when the saved preference equals `1` and physical Box state is provable, and normalize tool mappings only at safe lifecycle boundaries. Box-dependent behavior SHALL use one definition of an available Box, a USB Box in `box.cfg`.

#### Scenario: Only a USB Box takes the Box branches
- **WHEN** `box.cfg` sets up a USB Box
- **THEN** Valve Oil start, retention, unload, cleanup, runout, and resume paths take their Box branches
- **AND** with no USB Box they take their non-Box branches, although QIDI's software always loads its Box controller and may count an RS-485 Box

#### Scenario: External runout pause is independently switchable
- **WHEN** automatic external-spool pause is disabled
- **THEN** sensor events and exhausted status remain visible while automatic external pause is suppressed
- **AND** QIDI Box runout, reload, status, and resume still run through Valve Oil's Box flows
- **AND** the setting returns enabled after Klipper restart

#### Scenario: A toolhead runout acts only while still true
- **WHEN** the toolhead sensor's runout handling runs, which Klipper delays until the command running when the sensor emptied finishes
- **AND** the sensor detects filament again, or no print is running unpaused
- **THEN** it reports the trip as ignored and sends no pause, reload, runout message, or exhausted status
- **AND** otherwise it handles the runout as for a Box or external-spool print

#### Scenario: Resume follows vendor recovery unless the operator overrides the sensor
- **WHEN** a paused print is resumed
- **THEN** an active Box print resumes through Valve Oil's Box resume (`TRY_RESUME_PRINT`)
- **AND** before it, the hotend is reheated in the waste chute to the temperature saved at pause, so the resume's cut cannot fail with `Extrude below minimum temp`
- **AND** an external-spool print with automatic external pause disabled resumes without a filament-present gate
- **AND** an external-spool print with automatic external pause enabled resumes only through a path that refuses to continue while the toolhead sensor reports no filament

#### Scenario: Absent runtime preference disables retention
- **WHEN** `vo_keep_loaded_between_prints` is absent from Klipper saved variables or does not equal `1`
- **THEN** normal Valve Oil print completion clears retained-filament state and runs the Box unload flow to cut and unload
- **AND** runout sensors are disabled before the intentional end-of-print unload so it cannot pause the remaining shutdown routine
- **AND** Valve Oil print start does not reuse retained filament

#### Scenario: Retention follows the synchronized physical slot
- **WHEN** `vo_keep_loaded_between_prints` equals `1`
- **AND** normal end-print retention runs with Box filament loaded
- **THEN** retained tool, slot, material, and vendor identity derive from the synchronized physical slot and current mapping
- **AND** unload clears retained state before the Box unload while preserving caller motion and extrusion modes

#### Scenario: Retention preference is operator-controlled
- **WHEN** the operator saves `1` or `0` to `vo_keep_loaded_between_prints`
- **THEN** subsequent Valve Oil starts and normal completions respectively enable or disable retention until the saved value changes
- **AND** installation initializes an absent preference to `1` and does not overwrite an existing value

#### Scenario: Start repairs only missing active mappings
- **WHEN** print start requires active Box mappings
- **THEN** missing or empty active mappings become identity mappings before filament preparation
- **AND** every existing non-empty mapping is preserved
- **AND** non-Box start remains available

#### Scenario: Normal completion restores predictable mappings
- **WHEN** slicer end G-code completes retention or unloading
- **THEN** cooldown begins before existing mappings are normalized to identity
- **AND** missing mappings are created only for active Box slots
- **AND** normalization completes before print-end cleanup

#### Scenario: Interrupted prints preserve operator recovery state
- **WHEN** cancellation, error, power loss, or another interruption bypasses normal slicer end G-code
- **THEN** current tool mappings are not normalized
- **AND** manual mapping reset is permitted only while the printer is idle

#### Scenario: A start tool on no connected USB Box prints from the external spool
- **WHEN** a print starts with the USB Box stack loaded and the Box enabled
- **AND** the start tool's slot is on no connected USB Box, such as T4 with one Box or a tool mapped to the external spool
- **AND** the print uses only that tool, every tool it uses is mapped to the external spool, or the file doesn't say which tools it uses
- **THEN** print start turns the Box off, records that print start turned it off, and prepares the external spool without `BOX_PRINT_START`
- **AND** the start tool change and the rest of the print take their external-spool paths
- **AND** a tool mapped to a connected Box slot, or any tool on a printer without the USB Box stack, keeps the Box start

#### Scenario: A print that uses several tools asks for the missing slots
- **WHEN** a print starts with the Box enabled, its start G-code doesn't rule out tool changes, and its file uses several tools, at least one of them on no connected USB Box
- **THEN** the print pauses before anything loads or leaves the nozzle, with every such tool to be given a slot through `VO_RUNOUT_CONTINUE`
- **AND** the start goes on once each has one
- **AND** filament at the toolhead with the hub clear asks about the external spool first

#### Scenario: Use QIDI Box on with no Box attached prints from the external spool
- **WHEN** a print starts with the Box enabled and no Box attached, by the Box-availability definition
- **THEN** print start turns the Box off, says that no Box is attached, and prepares the external spool without `BOX_PRINT_START`
- **AND** the Box stays off after the print, and any record that print start turned it off for a tool is cleared, so neither the print end nor a later print start turns it back on
- **AND** the start tool change and the rest of the print take their external-spool paths

#### Scenario: The Box returns after an external-spool tool print
- **WHEN** print start turned the Box off for a tool on no connected Box
- **THEN** normal slicer end G-code turns the Box back on
- **AND** a later print start whose tool is on a connected Box slot turns it back on when an interruption skipped the end
- **AND** any client that sets whether to use the Box in the meantime keeps its choice

### Requirement: Unknown QIDI Box filament IDs do not shut Klipper down
Valve Oil's Box flows SHALL heat for a load, unload, or swap at the higher of the two filaments' temperatures, as QIDI's flows did, using QIDI PLA Basic (`QFA00`) temperatures for a saved filament ID missing from the filament library, and SHALL refuse a slot's or the external spool's filament update (`UPDATE_FILAMENT_INFORMATION`) whose filament and vendor the library does not know.

#### Scenario: A saved filament ID the database doesn't know
- **WHEN** a Box flow compares the temperatures of a saved filament ID that is missing from the filament library, such as `filament_slot16 = 'None'`
- **THEN** the flow proceeds with QIDI PLA Basic temperatures for that ID instead of shutting Klipper down
- **AND** the console names the ID and says to set the slot's filament

#### Scenario: Known filament IDs are unchanged
- **WHEN** both compared filament IDs are in the filament library
- **THEN** the flow heats to the higher of their temperatures

#### Scenario: An unknown filament is refused
- **WHEN** a client such as QIDI Studio sets a Box slot or the external spool to a filament and vendor missing from the filament library
- **THEN** neither its filament nor its color is saved
- **AND** the console says the filament was not changed and names the slot and the filament

#### Scenario: A known filament is saved
- **WHEN** a client sets a Box slot or the external spool to a filament in the library and a color
- **THEN** both are saved and every client shows them

#### Scenario: An update that can't be read
- **WHEN** an update leaves out a value, names a slot no Box has, or has a color that isn't hexadecimal digits
- **THEN** the command fails, nothing is saved, and Klipper keeps running

### Requirement: Box status for clients
Valve Oil's Klipper SHALL publish the Box's status as `multi_color_controller` with the names, types, and units QIDI's module gives with a USB Box, which Valve Oil UI, the VO screen, Fluidd, QIDI Studio, and other clients read, on every printer and with no Box too. It SHALL make the status from the saved variables, the filament library, and the Box's sensors. Nothing saved, and no failure to make the status, SHALL stop a print or shut Klipper down.

#### Scenario: A slot's filament
- **WHEN** a slot's saved filament is in the filament library
- **THEN** the status has its name without the vendor, its vendor, type, colors, and nozzle and Box temperatures
- **AND** a saved filament the library doesn't know shows as `Unknown` with its ID

#### Scenario: A saved value that isn't what its name says
- **WHEN** a slot's saved filament or color is unset or isn't text, or the saved Box count isn't a number
- **THEN** the slot shows QIDI PLA Basic, the color shows as `#FAFAFA`, and the count is 0

#### Scenario: No Box
- **WHEN** no Box is connected
- **THEN** the status has every field, with each Box offline and its slots as if nothing was saved for them, and the external spool as it was saved

#### Scenario: Slots that hold the same filament
- **WHEN** two or more slots have filament at their inlets, and the same filament and colors
- **THEN** the status lists them together as slots a runout can continue from

#### Scenario: Nothing the status shows has changed
- **WHEN** Klipper's status pass reads the status again, and no saved value, library entry, or sensor it shows has changed, with each Box's temperature within 0.1 °C of the one shown
- **THEN** the pass has nothing of it to compare or send

#### Scenario: The status can't be made
- **WHEN** making the status fails
- **THEN** clients keep the last one, `klippy.log` has the error once, and a print goes on
- **AND** when it can't be made since Klipper started, clients see no Box and the console says why

### Requirement: QIDI's Box commands without QIDI's modules
Valve Oil's Klipper SHALL run the commands that slicers, QIDI Studio, Fluidd, and QIDI's stock G-code and macros send and QIDI's Box modules had: `BOX_TEMP_SET`, `DISABLE_BOX_HEATER`, `EXTRUSION_AND_FLUSH`, `SET_BOX_TEMP_CONTROL`, `SET_ENABLE_RFID_READ`, `SET_ENABLE_INIT_READ_RFID`, `SET_ENABLE_AUTO_RELOAD`, `UPDATE_FILAMENT_INFORMATION`, `CLEAR_OOZE`, and `CLEAR_FLUSH`, with the flow, tag, and drying commands that other requirements cover. Each SHALL do what QIDI's did.

#### Scenario: A print sliced in QIDI Studio heats its Boxes
- **WHEN** a print's G-code has `BOX_TEMP_SET VT0=45` with Use QIDI Box on, and `DISABLE_BOX_HEATER` at its end
- **THEN** the Box that holds tool 0's slot heats to 45 °C or to the lowest Box temperature of the filaments in it, and turns off at the end
- **AND** it doesn't heat when one of those filaments stands no heat, such as PLA
- **AND** a tool with no slot, or a temperature that isn't a whole number, only says so on the console, and the print goes on

#### Scenario: A print that went on from the external spool fails
- **WHEN** a print's `BOX_TEMP_SET` heated a Box, the print went on from the external spool, which turns Use QIDI Box off, and it ends with an error
- **THEN** the Box turns off, where QIDI's module left it on

#### Scenario: A flush before a print
- **WHEN** QIDI's stock start G-code sends `EXTRUSION_AND_FLUSH` with the hotend's temperature
- **THEN** the nozzle flushes at the higher of that and the top of the last loaded filament's nozzle range

#### Scenario: The nozzle wipe of QIDI's stock G-code
- **WHEN** QIDI's stock G-code or macros send `CLEAR_OOZE` or `CLEAR_FLUSH` with a USB Box connected
- **THEN** the toolhead makes the wipe's moves, and without a USB Box it makes none, as on stock

#### Scenario: A command in a print without a value it needs
- **WHEN** a print file sends one of the settings, Box temperature, or flush commands without its value
- **THEN** the console says what it needs, and the print goes on

#### Scenario: QIDI's commands that nothing sends
- **WHEN** the console gets `DIS_STEP`, `SLOT_PROMPT_MOVE`, `INIT_MAPPING_VALUE`, `CLEAR_RUNOUT_NUM`, `RFID_READ_BOX1`, `RUN_STEPPER`, `MCB_CONFIG`, `MCB_QUERY`, `MCB_AUTO_START`, `MCB_AUTO_ABORT`, `SET_LIMIT_A`, `INIT_BUFFER_STATE`, or `SET_INIT_ROTATION_DISTANCE`, which no stock macro, slicer, or client sends
- **THEN** it says the command is unknown, and nothing moves

### Requirement: The Box's slots, sensors, and lights
Valve Oil's Klipper SHALL set up each USB Box from the `[box_config]`, `[box_extras]`, and `[box_autofeed]` sections QIDI writes, in every form QIDI writes them, with QIDI's object and sensor names, and SHALL drive the same pins. No setting in them SHALL let a Box heat above 65 °C. A slot's lights SHALL show its saved state as QIDI's did.

#### Scenario: One to four Boxes
- **WHEN** Klipper starts with one to four USB Boxes connected, on any printer
- **THEN** `box_stepper slot<n>` gives each slot's inlet sensor and `box_extras` the hub sensor and each slot's filament, as QIDI's modules did

#### Scenario: A slot's lights
- **WHEN** a slot is empty, ready, moving or loaded, failed, or ran out
- **THEN** its white light blinks, is steady, or breathes, or its red light is steady or breathes, in that order

#### Scenario: A Box without the feed
- **WHEN** a connected Box's firmware has no feed, or `box.cfg` sets none up
- **THEN** Klipper starts, and that Box's slots don't load

#### Scenario: Klipper stops
- **WHEN** Klipper shuts down or restarts, or a Box's connection is lost, at any point of a Box move
- **THEN** no slot's motor stays on or geared to the extruder, and no Box feeds a slot

### Requirement: Filament cut with the nozzle cold
Valve Oil's configuration SHALL provide a console command that cuts the filament at the toolhead with Valve Oil's cutter sequence at any nozzle temperature, without changing the heater, and SHALL refuse it while a print is running or paused or a Box flow is running or paused. While the cut runs, Klipper's cold-extrusion check SHALL let extruder retracts through and SHALL still refuse extrusion below `min_extrude_temp`; outside the cut the check SHALL be unchanged.

#### Scenario: A cut with the nozzle cold
- **WHEN** the printer is idle and the nozzle is below `min_extrude_temp`
- **THEN** X and Y are homed first if either is not, then the cutter sequence runs, including its 4 mm extruder retract
- **AND** the acceleration and G-code state are restored afterwards, also when the cut ends with an error
- **AND** after the cut, extruder moves below `min_extrude_temp` are refused again

#### Scenario: Extrusion during a cold cut
- **WHEN** an extruder move that extrudes is queued during the cut with the nozzle below `min_extrude_temp`
- **THEN** it is refused as Klipper refuses cold extrusion

#### Scenario: A cut while the printer or Box is busy
- **WHEN** a print is running or paused, or a Box flow is running or paused at a failed step
- **THEN** the command refuses without moving, and the console says why

### Requirement: Cuts never stop at the cutter
Valve Oil's cut and the stock-named cutter macro SHALL let their post-cut retract through the cold-extrusion check as the cold-cut command does, wherever they run, and SHALL move the toolhead off the cutter when a cut ends with an error.

#### Scenario: Any cut with the nozzle cold
- **WHEN** Valve Oil's cut or the stock-named cutter macro runs, by hand, while a print is paused, in a filament change, or in a Box flow, with the nozzle below `min_extrude_temp`
- **THEN** its post-cut retract passes the cold-extrusion check as during the cold-cut command, and extrusion below `min_extrude_temp` is still refused

#### Scenario: A cut that ends with an error
- **WHEN** a cut ends with an error after the toolhead reached the cutter, and Klipper is not shut down
- **THEN** the toolhead still moves off the cutter to the cut's normal exit position before the error is reported

### Requirement: Every printer changes filament the same way up to and through the cut
Valve Oil's slicer filament change, every cut, by hand, in a filament change, or in a Box flow, and every move to the waste chute SHALL run the same commands on every supported printer. Only the cutter's and the chute's positions SHALL differ by printer. Travel to the cutter and to the chute SHALL run at the printer's top speed, its configured `max_velocity`. The command order is `openspec/contracts/gcode-paths/filament-change.path.json`'s.

#### Scenario: Slicer filament change before the cut
- **WHEN** a print sliced with any of the project's slicer packs reaches a filament change
- **THEN** the nozzle rises 3 mm above the highest layer printed, or to the printer's maximum print height where that is lower, retracts the slicer's cut retraction length, or 2 mm with long retractions off, and turns the part fan off after the tool change, the same on every printer

#### Scenario: The cut goes diagonally to the cutter and presses once
- **WHEN** any cut runs, on any supported printer
- **THEN** the toolhead moves in one diagonal move at the printer's top speed to the printer's cutter approach point, presses the cutter once along X to the printer's cut position at 83 mm/s, pulls the filament back 4 mm at 30 mm/s, and backs out along X to the printer's exit position at 83 mm/s
- **AND** the extruder is never released, and no dwell or wait runs from the start of the cut to the press, at the cutter, or between the pull-back and the move back out
- **AND** from behind the bed the toolhead first leaves straight forward to the bed's rear edge, and from the cutter's side of the frame it first moves along X off it, both at the printer's top speed
- **AND** the approach point is clear of the cutter's lever, so the diagonal to it never passes the printer's guard X, and the press reaches the lever only along X

#### Scenario: Every move to the chute goes diagonally to its entrance
- **WHEN** a move to the waste chute runs from the bed, on any supported printer
- **THEN** the toolhead moves in one diagonal move at the printer's top speed and the package's chute travel acceleration to the printer's chute entrance, then pushes into the chute at 58 mm/s, and where the chute position is to the side of the entrance, as on the Max 4, slides along X to it at 58 mm/s
- **AND** from behind the bed outside the chute's window the toolhead first leaves straight forward at the printer's top speed, and inside the window it moves straight to the chute position at 58 mm/s

### Requirement: Valve Oil writes box.cfg for USB Boxes
Valve Oil SHALL write `box.cfg` in one layout on every printer, with `[box_autofeed]`, for the USB Boxes connected whose USB product is the Valve Oil Box firmware's, and `MCU_ID.cfg` in the app's form for the mainboard connected. A USB Box on any other firmware MUST NOT stop Klipper from starting with the other Boxes, and SHALL be left out.

#### Scenario: Mainboard name changes
- **WHEN** the mainboard's `/dev/serial/by-id` name differs from `MCU_ID.cfg`, as after a mainboard flash
- **THEN** Valve Oil rewrites `MCU_ID.cfg` in the app's form and removes `SAVE_CONFIG`'s `printer-*.cfg` backups, as the app does, and leaves Klipper running; Klipper reads the new name at its next start

#### Scenario: The set of Boxes changes
- **WHEN** a USB Box connects or disconnects and the Box list then stays the same for 5 seconds
- **THEN** Valve Oil writes `box.cfg` atomically in that layout, with `# No Box Config` for no Box, only when the file would change
- **AND** a list that returns to what the file already holds, as after a Box board reset, writes nothing and restarts nothing

#### Scenario: The Q2's layout
- **WHEN** Valve Oil writes `box.cfg` for one or more USB Boxes on a Q2 or Q2C
- **THEN** it is in the same layout as on every other printer, with `[box_autofeed]` and no `[box_extras] buffer_pin`
- **AND** Klipper starts with it on QIDI's Q2 Box code, which needs that pin, and the Box feeds a print as on the other printers

#### Scenario: Nothing names the printer
- **WHEN** neither QIDI's firmware manifest nor Valve Oil's install state can be read to name the printer
- **THEN** Valve Oil writes `box.cfg` in the same layout, since the layout no longer depends on the printer

#### Scenario: A Box whose firmware Klipper can't use
- **WHEN** a USB Box is connected whose USB product names firmware other than the Valve Oil Box firmware and QIDI's `02.03.01.21`, which share one, QIDI's `02.03.01.13` included
- **THEN** `box.cfg` leaves it out, so Klipper starts with the other Boxes, and while Klipper runs a printer warning, which Valve Oil UI shows and the VO screen shows on its Box tab, names the Box, numbered after the Boxes `box.cfg` lists, with its USB product, and says to run `box-firmware.sh install` for it, or once a read found it unsupported, that its own firmware warning links the support issue
- **AND** it takes no number in the Box record: a recorded Box keeps its number as a disconnected Box does, and a new one gets the lowest free number once it runs the Valve Oil Box firmware
- **AND** a `box.cfg` that lists it, as written before this rule, is written without it and Klipper restarted as for any Box change, so only while no print runs or is paused, and at once when Klipper stopped on that Box and reports no print
- **AND** while a print runs or is paused, connecting or disconnecting such a Box changes neither `box.cfg` nor Klipper, and its warning comes and goes without a Klipper restart
- **AND** the monitor names it again at each run, so the warning survives a restart of the monitor, Moonraker, or Klipper, and goes once the Box is disconnected or listed

#### Scenario: A listed Box on QIDI's firmware
- **WHEN** Klipper starts with `box.cfg` listing a Box that reports a firmware other than the Valve Oil Box firmware, as QIDI's `02.03.01.21` with the same USB product does
- **THEN** Klipper starts with no config error and the Box is left out, and a printer warning names the Box and its firmware and says to run `box-firmware.sh install` for it, or, when a read found firmware this release can't update, points at the Box's own warning with the support issue instead
- **AND** loads, tool changes, and tag reads of its slots are refused before anything moves, it feeds no print, and its slots aren't offered or picked after a runout or as backups
- **AND** unloads and ejects of its slots run, so its filament can still come out

#### Scenario: box.cfg in another layout
- **WHEN** `box.cfg` is in neither Valve Oil's layout, nor the layout any printer's QIDI app writes, nor lists no Box, such as a file edited by hand
- **THEN** Valve Oil leaves it as it is, leaves no Box out of it, and restarts nothing, except as the next two scenarios say
- **AND** while it gives a USB Box no feed, loads of that Box's slots are refused with `box.cfg` as the reason, never the Box's firmware, and a printer warning says how to have `box.cfg` written again

#### Scenario: An edited box.cfg in QIDI's Q2 layout
- **WHEN** an edited `box.cfg` has QIDI's Q2 `[box_extras] buffer_pin` and no `[box_autofeed]`, and every Box it lists has the Valve Oil Box firmware's USB product
- **THEN** Valve Oil puts `[box_autofeed]` in place of `buffer_pin`, keeps every other line, and restarts Klipper as for any Box change

#### Scenario: A Box fan temperature set in box.cfg
- **WHEN** an install or update finds a Box fan temperature in `box.cfg` other than the 35 °C every `box.cfg` has
- **THEN** it saves it as `vo_box_fan_threshold` in whole degrees within that setting's 35 to 45 °C, the lowest where the fans differ, unless that setting is already saved, and then puts `box.cfg`'s temperatures back to 35 °C and leaves its other lines as they are
- **AND** the output says what the setting is now, and an install that fails puts `box.cfg` back as it was
- **AND** once the run ends, Valve Oil brings `box.cfg` up to date as for any Box change

#### Scenario: A Q2's box.cfg in QIDI's Q2 layout
- **WHEN** a Q2 or Q2C's `box.cfg` is in the layout QIDI's Q2 app writes, with `[box_extras] buffer_pin` and no `[box_autofeed]`
- **THEN** Valve Oil writes it in the shared layout, and restarts Klipper as for any Box change, only while no print runs or is paused

### Requirement: Box numbers stay with each Box
Each USB Box SHALL keep its number, and so its slots, wherever it is plugged in and whatever its firmware names it over USB, from a record Valve Oil keeps on the printer. A Box SHALL be told by the USB serial number in its `/dev/serial/by-id` name.

#### Scenario: Existing printer
- **WHEN** the monitor first runs on a printer
- **THEN** its record takes each Box's number from the current `box.cfg`, and nothing is rewritten or restarted

#### Scenario: A Box moves to another port
- **WHEN** a recorded Box is connected to another USB port
- **THEN** it keeps its number

#### Scenario: A Box's firmware changes its USB name
- **WHEN** a recorded Box comes back under another `/dev/serial/by-id` name with the same USB serial number, as when a flash takes it between QIDI's `02.03.01.13` (`QIDI_BOX_V2_1.1.3`) and an image built from `02.03.01.21` (`QIDI_BOX_V2_1.2.1`), whoever flashed it
- **THEN** it keeps its number, and `box.cfg` names it by its new path
- **AND** after a Box flash, restore, or rescue by Valve Oil, `box.cfg` names every flashed Box that is back on USB within 15 seconds by its new path before Klipper is started again, and the monitor writes it for a Box that comes back later

#### Scenario: A new Box
- **WHEN** a Box the record doesn't hold connects
- **THEN** it gets the lowest number no connected Box uses, and `box.cfg` numbers the Boxes without gaps

### Requirement: Klipper restarts for the Boxes only when idle
Valve Oil SHALL restart Klipper for a Box change only while no print runs or is paused and every heater target is 0, and SHALL never change a heater target to do so.

#### Scenario: The printer is idle
- **WHEN** `box.cfg` changed and the printer is idle
- **THEN** the Klipper service is restarted once

#### Scenario: A print runs or a heater is on
- **WHEN** a Box change waits while a print runs or a heater is on
- **THEN** `box.cfg` and Klipper are left as they are and a printer warning says the Box change applies once the printer is idle
- **AND** the change is written and Klipper restarted once the printer is idle
- **AND** a print that starts after `box.cfg` was written holds Klipper's restart until no print is running

#### Scenario: A board operation runs
- **WHEN** Valve Oil holds the installer lock or a board recovery record exists
- **THEN** the monitor changes nothing, and it runs once after the operation ends

### Requirement: Uninstall gives box.cfg back to QIDI
Uninstall SHALL remove the monitor and its record and let QIDI's touchscreen app run again.

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled
- **THEN** QIDI's app runs again, the monitor's rule and service are gone, and the app rebuilds `box.cfg` at its next start

### Requirement: The QIDI Box slots a print uses are published
While a print is printing or paused, Valve Oil's configuration SHALL publish the Box slots it uses or may switch to: the slots its file's tools map to, or every tool's slot until those are read or when the file names none, the slots at the hub, toolhead, or auto-feed, and any slot `vo_box_runout` could switch to, including the remaining backups in a saved order. It SHALL also publish the slots it is moving and has queued.

#### Scenario: Tools the file names
- **WHEN** a print file names its tools as QIDI Studio, OrcaSlicer, or PrusaSlicer write them
- **THEN** each tool's mapped slot is published, an unmapped tool counting as its own slot number with QIDI's Box controller

#### Scenario: Before the file's tools are read
- **WHEN** a print has just started, or its file names no tools
- **THEN** every tool's slot is published, so an eject can't empty a slot an unmapped tool prints from

#### Scenario: Outside a print
- **WHEN** no print is printing or paused
- **THEN** no slots are published as in use

#### Scenario: Ordered backups during a print
- **WHEN** a tool switches from 1A to its first backup 1D with 1B still to come
- **THEN** 1B stays in use and cannot be ejected as a spare, even while paused

### Requirement: Cuts are counted
The printer SHALL count every press of the filament cutter, by hand, in a Box flow, and in a print, in total and since the operator last replaced the blade. Both counts SHALL last across restarts and updates. Valve Oil UI and the VO screen SHALL show them in their settings and offer Blade replaced once the blade in use has cut, which starts the second count again. Counting SHALL NOT fail a cut.

#### Scenario: Cuts add up
- **WHEN** a print with 40 filament changes ends and the operator then cuts once by hand
- **THEN** both counts are 41 higher on both UIs

#### Scenario: A new blade
- **WHEN** the operator presses Blade replaced and confirms
- **THEN** the count since the blade was replaced is 0, both UIs say when it was replaced, and the total stays

#### Scenario: A cut that stops with an error
- **WHEN** a cut presses the cutter and then stops with an error
- **THEN** it counts as a cut

#### Scenario: A printer updated to this release
- **WHEN** a printer that has made cuts before gets this release
- **THEN** both counts start at 0, and from the first cut on both UIs say when counting started
