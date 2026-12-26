## MODIFIED Requirements

### Requirement: Filament and QIDI Box state lifecycle
Valve Oil's macros SHALL keep external-spool runout policy independent from Box runout handling, retain filament only when the saved preference equals `1` and physical Box state is provable, and normalize tool mappings only at safe lifecycle boundaries. Box-dependent behavior SHALL use one transport-independent Box-availability definition.

#### Scenario: Box availability is transport-independent
- **WHEN** a QIDI Box is attached through either the legacy USB configuration or the RS-485 Box stack
- **THEN** Valve Oil start, retention, unload, cleanup, runout, and resume paths take their Box branches
- **AND** with no attached Box they take their non-Box branches even though firmware always loads Box controller objects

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
- **THEN** print start turns the Box off, records that print start turned it off, and prepares the external spool without `BOX_PRINT_START`
- **AND** the start tool change and the rest of the print take their external-spool paths
- **AND** a tool mapped to a connected Box slot, or any tool on a printer without the USB Box stack, keeps the Box start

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
Valve Oil's Box flows SHALL heat for a load, unload, or swap at the higher of the two filaments' temperatures, as QIDI's flows did, using QIDI PLA Basic (`QFA00`) temperatures for a saved filament ID missing from the filament library, and SHALL refuse an external-spool filament update whose filament and vendor the library does not know, as the vendor does for a Box slot.

#### Scenario: A saved filament ID the database doesn't know
- **WHEN** a Box flow compares the temperatures of a saved filament ID that is missing from the filament library, such as `filament_slot16 = 'None'`
- **THEN** the flow proceeds with QIDI PLA Basic temperatures for that ID instead of shutting Klipper down
- **AND** the console names the ID and says to set the slot's filament

#### Scenario: Known filament IDs are unchanged
- **WHEN** both compared filament IDs are in the filament library
- **THEN** the flow heats to the higher of their temperatures

#### Scenario: An unknown external-spool filament is refused
- **WHEN** the external spool's filament is set to a filament and vendor missing from the filament library
- **THEN** neither its filament nor its color is saved
- **AND** the console says the external spool filament was not changed and names the filament

#### Scenario: Known external-spool filaments and Box slots are unchanged
- **WHEN** the external spool's filament is set to a known filament, or a Box slot's filament is set
- **THEN** the vendor update runs unchanged

#### Scenario: Unrecognized controllers are unchanged
- **WHEN** QIDI's Box controller lacks the traced external spool adapter
- **THEN** the external spool's filament update is QIDI's, unchanged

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
Valve Oil SHALL stop the touchscreen app from writing `box.cfg` or `MCU_ID.cfg` or restarting Klipper for the Boxes, and SHALL write `box.cfg` itself in one layout on every printer, with `[box_autofeed]`, for the USB Boxes connected whose USB product is the Valve Oil Box firmware's, and `MCU_ID.cfg` in the app's form for the mainboard connected. A USB Box on any other firmware MUST NOT stop Klipper from starting with the other Boxes, and SHALL be left out.

#### Scenario: The touchscreen app starts or sees a Box
- **WHEN** the patched app starts, or a USB Box connects or disconnects
- **THEN** the app writes no `box.cfg` or `MCU_ID.cfg`, saves no `box_count`, and restarts no Klipper for the Boxes
- **AND** it still shows the Boxes' firmware versions and notices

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
- **THEN** Valve Oil leaves it as it is, leaves no Box out of it, and restarts nothing

#### Scenario: Unreviewed touchscreen app
- **WHEN** Valve Oil is installed and the touchscreen app on disk isn't a reviewed build, or isn't running, as with the VO screen on the touchscreen
- **THEN** Valve Oil's monitor still writes `box.cfg` and `MCU_ID.cfg`

#### Scenario: A Q2's box.cfg in QIDI's Q2 layout
- **WHEN** a Q2 or Q2C's `box.cfg` is in the layout QIDI's Q2 app writes, with `[box_extras] buffer_pin` and no `[box_autofeed]`
- **THEN** Valve Oil writes it in the shared layout, and restarts Klipper as for any Box change, only while no print runs or is paused

## REMOVED Requirements

### Requirement: QIDI Box motion release defaults
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box motion release defaults".

### Requirement: Operator-configurable QIDI Box feed motion
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box motion settings".

### Requirement: Published QIDI Box feed motion
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Published Box motion".

### Requirement: QIDI Box eject without an unneeded toolhead park
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box eject".

### Requirement: QIDI Box unload of hub filament with no recorded slot
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box hub record".

### Requirement: Manual QIDI Box slot jog
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Manual QIDI Box slot jog".

### Requirement: QIDI Box unload and eject with the nozzle cold
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box unload and eject with the nozzle cold".

### Requirement: QIDI Box chute wipes cool the nozzle
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box chute wipes cool the nozzle".

### Requirement: QIDI Box flows never home Z
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box flows never home Z".

### Requirement: QIDI Box flow stop
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box flow retry and stop".

### Requirement: QIDI Box filament stranded between the hub and the toolhead
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box filament stranded between the hub and the toolhead".

### Requirement: External spool unload with a QIDI Box attached
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "External spool with a QIDI Box attached".

### Requirement: Unload of the Box slot at the toolhead
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Unload of the Box slot at the toolhead".

### Requirement: External spool load with a QIDI Box attached
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "External spool with a QIDI Box attached".

### Requirement: QIDI Box slots load only with Use QIDI Box on
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box slots load only with Use QIDI Box on".

### Requirement: QIDI Box tool change only during a print
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box tool change only during a print".

### Requirement: QIDI Box unload with filament caught at the toolhead
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Box unload from the toolhead".

### Requirement: QIDI Box slot inserts grab at once
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Inserted filament runs to the hub and parks".

### Requirement: Valve Oil QIDI Box slot moves take turns
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "QIDI Box slot moves take turns".

### Requirement: Eject of a QIDI Box slot the print doesn't use
**Reason**: Valve Oil now runs this flow itself, the same on every printer, so the rule no longer wraps QIDI's code.

**Migration**: See `qidi-box-motion` "Eject of a QIDI Box slot the print doesn't use".

### Requirement: QIDI Box slot step clock before an unload's pull-back
**Reason**: QIDI's auto-feed no longer runs, and Valve Oil's feed stops before any move of the fed slot, so the slot's step clock is always Klipper's when an unload starts.

**Migration**: See `qidi-box-motion` "Feeding during a print".

### Requirement: QIDI Box auto-feed arms stop a running feed first
**Reason**: QIDI's auto-feed no longer arms. Valve Oil's feed stops before it arms again.

**Migration**: See `qidi-box-motion` "Feeding during a print".

### Requirement: The Q2's Box feeds what the print takes
**Reason**: The Q2 and Q2C feed from the Box as every other printer does, and `BUFFER_MONITORING` and the slot geared to the extruder during a print are gone.

**Migration**: See `qidi-box-motion` "Feeding during a print". A Q2 or Q2C Box is flashed to the Valve Oil Box firmware.
