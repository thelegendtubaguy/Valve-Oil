# print-start Specification

## Purpose

How a print starts: the slicer start paths, chamber and staggered heating, the start's reported stages, the bed mesh and
leveling a print runs, and the choices made for one print.

## Requirements

### Requirement: Controlled slicer start paths
OrcaSlicer and QIDI Studio packs SHALL implement the same functional print-start branches while printer-side Klipper state selects mesh preparation and parser-specific syntax and ordered invariants remain controlled by `openspec/contracts/gcode-paths/start-print.path.json`.

#### Scenario: Slicer entrypoints satisfy the path contract
- **WHEN** either slicer pack is validated
- **THEN** its required and forbidden commands, ordering, temperature inputs, selected tool, and parser-specific placeholders satisfy the controlled path contract
- **AND** no slicer start call supplies or configures a bed-mesh profile preference
- **AND** first-layer temperature and the selected tool are established before front-bed priming

#### Scenario: Existing printer state retains adaptive meshing
- **WHEN** `vo_start_bed_mesh_profile` is absent from Klipper saved variables or contains an empty string
- **THEN** Valve Oil print start reports fresh adaptive `kamp` calibration to the Klipper console
- **AND** it performs fresh adaptive `kamp` calibration
- **AND** the behavior applies to existing sliced files and both repository slicer packs
- **AND** the behavior applies to retained Box filament, fresh Box filament, and external-spool starts

#### Scenario: Named saved profile is selected persistently
- **WHEN** `vo_start_bed_mesh_profile` contains a non-empty profile name
- **AND** the named saved profile exists
- **THEN** Valve Oil print start reports the named saved profile to the Klipper console
- **AND** it clears stale active mesh state and asks Klipper to load that exact profile name
- **AND** it skips print-start bed-mesh calibration
- **AND** the behavior applies to existing sliced files and both repository slicer packs
- **AND** the behavior applies to retained Box filament, fresh Box filament, and external-spool starts

#### Scenario: Named profile is unavailable
- **WHEN** `vo_start_bed_mesh_profile` contains a non-empty profile name
- **AND** Klipper cannot load that saved profile name
- **THEN** print preparation stops with Klipper's profile-load error
- **AND** it does not silently continue without mesh compensation or create a new mesh

#### Scenario: Saved-profile preference is operator-controlled
- **WHEN** the operator saves a non-empty string to `vo_start_bed_mesh_profile`
- **THEN** subsequent Valve Oil starts use that named profile until the saved value changes
- **AND** saving an empty string restores fresh adaptive calibration
- **AND** installation does not create or overwrite the optional preference

#### Scenario: Proven retained Box filament avoids reload
- **WHEN** Box availability, filament detection, logical mapping, synchronized physical slot, material, and vendor identity all prove retained-filament reuse
- **THEN** vendor loading and rear purge/cleanup actions are skipped
- **AND** common temperature waits, tilt, selected mesh preparation, offset, and sensor preparation still run

#### Scenario: Retained material identity compares saved filament IDs as text
- **WHEN** retained-filament reuse compares the slot's saved filament ID with the retained one
- **THEN** both compare as trimmed text, so string IDs such as `QFA94` and `QFA00` stay distinct and numeric IDs keep matching themselves
- **AND** end-print retention saves the filament ID as a string
- **AND** a retained filament ID that is not a string, such as one saved by an earlier release, does not prove reuse

#### Scenario: Fresh Box filament retains vendor ownership
- **WHEN** the Box is enabled and retained reuse is not proven
- **THEN** start delegates feeder, cutter, retry, runout, RFID, and vendor cleaning ownership to the Box stack
- **AND** Valve Oil purge cleanup runs before a full-width cable-chain orientation traverse and rear scraping across the stock Y395–Y397 footprint

#### Scenario: External spool avoids Box-only actions
- **WHEN** the Box is unavailable or disabled
- **THEN** retained Box state is invalidated and Box load or purge actions are not called
- **AND** non-extruding rear cleaning uses the same cable-chain orientation and stock Y395–Y397 scrape footprint before common print preparation

#### Scenario: Exhaust fan is off when printing begins
- **WHEN** print start has turned the exhaust fan on at full speed after the purge or nozzle cleaning because there is no chamber target
- **THEN** OrcaSlicer start G-code ends by turning the exhaust fan off
- **AND** OrcaSlicer's own exhaust command, written after the start G-code when a used filament has air filtration on during the print, still sets the print's exhaust speed

#### Scenario: Prime line remains first-layer aware
- **WHEN** common preparation completes
- **THEN** the prime line uses available room ahead of first-layer bounds or a fixed safe fallback
- **AND** ahead of the first-layer bounds, the line ends in front of where the print first extrudes after the start G-code, reached from the right, or from the left when there's no room on that point's right, and stays on the bed and clear of the printer's cutter
- **AND** a print whose file Klipper can't read ahead in, or that doesn't extrude within the read-ahead, gets its line ending at the first layer's left edge
- **AND** nozzle-temperature Z compensation is applied from a known absolute reference after mesh and offset application

#### Scenario: Prime line retract is put back at the first part
- **WHEN** compatible slicer start G-code finishes the prime line's tapered end
- **THEN** it calls `_VO_PRIME_RETRACT`, which retracts 0.8 mm before the nozzle lifts off and travels to the first part
- **AND** the next G0, G1, G2 or G3 that extrudes, after that travel, first extrudes the same 0.8 mm back, once, without changing the G-code E position
- **AND** a print that ends before anything extrudes puts nothing back, and G0 through G3 go straight to Klipper again either way

### Requirement: Optional minimum chamber startup temperature
Valve Oil's print start SHALL accept a chamber startup minimum independently of the chamber heating target, with compatible slicer G-code for OrcaSlicer 2.4.2 and later.

#### Scenario: Positive minimum releases startup while heating continues
- **WHEN** OrcaSlicer start G-code supplies a positive minimum from the initial tool's filament profile
- **THEN** retained Box filament, fresh Box filament, and external-spool starts wait for that exact minimum before leveling
- **AND** the minimum is capped at the requested chamber target
- **AND** chamber heating retains the requested target throughout subsequent leveling and printing without another full-target wait
- **AND** a zero chamber target or unavailable chamber heater causes no chamber wait

#### Scenario: Independent slicer and macro updates preserve startup
- **WHEN** the minimum is omitted or zero
- **THEN** updated macros preserve the existing chamber startup wait threshold of target minus 3 degrees, bounded at zero
- **AND** existing sliced files and QIDI Studio starts retain their established behavior

#### Scenario: Updated slicer G-code remains usable with older macros
- **WHEN** updated OrcaSlicer start G-code runs against older Valve Oil macros
- **THEN** the optional minimum parameter is ignored and the established chamber wait remains active

#### Scenario: Minimum applies to staggered heating
- **WHEN** staggered heating is enabled and target-bearing start G-code supplies a positive chamber minimum
- **THEN** the chamber stage waits for the minimum before its configured dwell and nozzle activation
- **AND** subsequent filament preparation uses the same minimum rather than waiting for the full target
- **AND** prior no-argument starts preserve their active-target heating behavior

### Requirement: Exhaust fan leaves the chamber heater on
`M106 P3` SHALL set the exhaust fan without changing the chamber heater target, replacing QIDI's `M106`, which set the chamber target to zero whenever P3 was set above zero. The other fan indexes SHALL keep QIDI's behavior.

#### Scenario: Exhaust turned on while the chamber heats
- **WHEN** `M106 P3` turns the exhaust fan on from off while the chamber heater has a positive target
- **THEN** the chamber heater keeps its target
- **AND** the console warns that the exhaust fan is on while the chamber heats, naming the fan speed and chamber target, and that the filament profile's exhaust fan can be turned off

#### Scenario: Exhaust turned off before the chamber heater check fails
- **WHEN** the exhaust fan is on while the chamber heater has a positive target
- **AND** the chamber either accrues half the heater check's maximum error, stays below the line 1 °C above the lower edge of the check's hysteresis band for 10 readings in a row after holding at or above it for 10 readings in a row, or goes half the check's gain time without the required gain while approaching its target
- **THEN** the exhaust fan is turned off before the check can stop the printer, and the console warns with the chamber temperature and target
- **AND** the chamber heater target and the heater check are unchanged

#### Scenario: Print file can't turn the exhaust back on
- **WHEN** the exhaust fan was turned off this way during a print
- **AND** `M106 P3` above zero comes from the print file, or a macro it ran, while the chamber heater has a positive target
- **THEN** the fan stays off and the console says the console, Valve Oil UI, or the touchscreen can still turn it on, until no print is running or paused
- **AND** `M106 P3` from anywhere else sets the fan, and the exhaust fan is turned off again if the chamber falls behind

#### Scenario: Chamber keeping up leaves the exhaust on
- **WHEN** the exhaust fan is on and the chamber stays within the band or keeps gaining at the heater check's required rate
- **AND** single readings wander across the band's edge or the line above it
- **THEN** the exhaust fan is left at its requested speed

#### Scenario: Exhaust speed changes without a repeated warning
- **WHEN** `M106 P3` sets the exhaust fan while it is already on, sets it off, or sets it while the chamber heater has no target
- **THEN** the fan speed changes and no warning is printed

### Requirement: Optional staggered print-start heating
Valve Oil's configuration SHALL provide a default-disabled print-start mode that orders requested heater warm-up as bed, chamber, then nozzle, applies a configurable non-negative dwell between active stages, and preserves the existing start entrypoint for previously installed slicer G-code.

#### Scenario: Default startup behavior remains compatible
- **WHEN** staggered heating is disabled or not configured
- **THEN** the established concurrent print-start heating behavior remains active
- **AND** target-bearing and prior no-argument start invocations both continue through homing and filament preparation without requiring a slicer profile migration

#### Scenario: Target-bearing start uses ordered heating
- **WHEN** staggered heating is enabled and the start entrypoint receives bed and chamber targets
- **THEN** the requested bed reaches its startup wait threshold and the configured dwell completes before requested chamber heating begins
- **AND** the requested chamber reaches its startup wait threshold and the configured dwell completes before nozzle heating begins
- **AND** the inter-stage dwell defaults to 10 seconds
- **AND** saved enablement and dwell overrides survive Valve Oil installer updates
- **AND** homing and subsequent print preparation retain their established probing-temperature and safety behavior

#### Scenario: Zero dwell retains ordered activation
- **WHEN** staggered heating is enabled and the inter-stage dwell is configured to zero
- **THEN** no fixed inter-stage delay is added
- **AND** each requested heater still reaches its startup wait threshold before the next heater is activated

#### Scenario: Prior slicer G-code uses active targets
- **WHEN** staggered heating is enabled and prior slicer G-code establishes bed and chamber targets before invoking the start entrypoint without temperature arguments
- **THEN** Valve Oil's start derives the requested stages from the active targets
- **AND** assumes ordered heater control without rejecting the prior invocation

#### Scenario: Unrequested heater stages are skipped
- **WHEN** staggered heating is enabled and the bed or chamber target is zero or its heater is unavailable
- **THEN** that stage is skipped without waiting
- **AND** the remaining requested stages retain bed-before-chamber-before-nozzle order

### Requirement: The chamber keeps heating through homing
Where QIDI's config sets `z_max_limit` on the chamber heater, as it does on the Q2, whose bed blocks the heater's outlet when it's lower, the chamber heater SHALL turn off while the bed is below that Z. The position Klipper makes up to start a Z home, past the end of Z's travel, SHALL NOT count as one. Print start SHALL NOT wait for a chamber whose heater the bed's height keeps off.

#### Scenario: Chamber target set before homing
- **WHEN** a Q2 print with a chamber target starts without staggered heating
- **THEN** the chamber heats from before homing until the print, through every Z home, leveling, and the bed mesh

#### Scenario: Start after a tall print
- **WHEN** a Q2 print whose start G-code gives the start entrypoint a chamber target starts with the bed below Z 230
- **THEN** without staggered heating, the chamber gets its target again once the printer has homed
- **AND** with staggered heating, the printer homes before it heats the bed and chamber, and again after

#### Scenario: Bed below the outlet
- **WHEN** a Q2's bed is between Z 230 and the end of Z's travel
- **THEN** a chamber target is set back to 0

### Requirement: Print start reports its stages
Valve Oil's print start SHALL report, while it runs, every stage of that start in the order it runs them and the current one, as status any client can read, whichever UI started the print, with the start G-code Valve Oil has shipped and without new start G-code. A planned stage the start doesn't run SHALL leave the list. Reporting SHALL NOT wait, move, or copy another object's status. `openspec/contracts/gcode-paths/` holds where each start path reports its stages.

#### Scenario: Box print start
- **WHEN** a print starts on a Box slot on a Max 4 or Plus 5 without staggered heating
- **THEN** the stages are homing, loading filament, cleaning the nozzle, heating the bed, leveling, homing Z, the bed mesh, and heating the nozzle with the prime line, each current while it runs
- **AND** heating stages carry their targets, the last stage the first layer's temperature, loading the Box slot, and the bed mesh the saved mesh it uses or that it is adaptive

#### Scenario: Staggered heating with a chamber
- **WHEN** staggered heating is on and the print has bed and chamber targets
- **THEN** heating the bed and heating the chamber come before homing and don't appear again later

#### Scenario: Printer without leveling
- **WHEN** a print starts on a Smart 5
- **THEN** the stages have no leveling, and homing Z comes before the bed mesh

#### Scenario: Start that measures the Z offset
- **WHEN** a print starts with Z offset measurement on
- **THEN** measuring the Z offset is a stage between the bed mesh and heating the nozzle with the prime line
- **AND** a start that skips the measurement drops the stage

#### Scenario: Start that measures a new filament
- **WHEN** a print starts with measuring new filaments on and its first filament has something to measure
- **THEN** measuring the filament is a stage before cleaning the nozzle
- **AND** a start that measures nothing doesn't list it

### Requirement: Print start homes Z on a clean nozzle
On every printer and every start path, print start SHALL home Z after the nozzle's last wipe or scrape and before it levels or probes the bed mesh, and again after leveling.

#### Scenario: Filament under the nozzle at the first home
- **WHEN** filament hanging from the nozzle touches the bed first at the start's first Z home, which leaves Z 0 above the bed
- **THEN** Z homes again once the nozzle is clean, so leveling and the bed mesh reach the bed and the print starts

#### Scenario: Printer without leveling
- **WHEN** a print starts on a printer without `[z_tilt]`
- **THEN** Z homes once between cleaning the nozzle and the bed mesh

### Requirement: A failed Box load stops print start
When the Box load at print start fails, print start SHALL stop, pause the print, and turn the nozzle off before it purges, waits for the bed or chamber, levels, or probes.

#### Scenario: The filament sticks before the toolhead
- **WHEN** the first load ends with `QDE_004_006`
- **THEN** the print pauses without a purge, a leveling probe, or a mesh
- **AND** resuming with the filament free loads it, levels, meshes, primes, and prints

#### Scenario: The load cell doesn't respond
- **WHEN** the first load ends with `QDE_004_024` and filament is at the toolhead sensor
- **THEN** the print pauses and the console says to fix what the Box's error says
- **AND** resuming purges, levels, meshes, primes, and prints without another load, since QIDI takes the slot as loaded

#### Scenario: Another Box error with filament at the toolhead
- **WHEN** print start's Box step pauses for another reason with filament at the toolhead, such as `QDE_004_021` or a failed unload
- **THEN** the print pauses with the same message, which names no one cause

### Requirement: Resume retries a failed Box load
Resume, from any client, SHALL run print start's filament prep again, with the tool's slot as mapped then, and carry the print on only once filament is at the toolhead and the prep has finished. A retry that fails or ends with an error SHALL leave the print paused and able to be retried. Cancel, a print error, and a Klipper restart SHALL clear the retry, and no other file SHALL start over it.

#### Scenario: The retry fails too
- **WHEN** the operator resumes and the load fails again
- **THEN** the print stays paused with the nozzle off, and the next resume tries the load again

#### Scenario: The retry ends with an error
- **WHEN** the operator resumes and a step after the load raises an error
- **THEN** the print stays paused with the nozzle off, and the next resume runs the whole prep again

#### Scenario: QIDI's resume command
- **WHEN** `RESUME_PRINT` or `TRY_RESUME_PRINT` is sent during the pause
- **THEN** the prep runs again as for Resume, and the print doesn't carry on without it

#### Scenario: Another print started instead
- **WHEN** the operator starts another file during the pause
- **THEN** it's refused and the retry stays, and once the print is cancelled, a pause in the next print resumes without the first print's prep

#### Scenario: The tool no longer loads from the Box
- **WHEN** the operator turns Use QIDI Box off, or maps the tool to the external spool, during the pause and resumes with no filament at the toolhead
- **THEN** the print stays paused without moving and the console says to load filament

### Requirement: Print start stages end with the start
The reported stages SHALL clear when the start ends, is cancelled, or fails, and SHALL stay through a pause during the start, all without new start G-code.

#### Scenario: Start ends
- **WHEN** the prime line's retract runs, or the start G-code sets the print going without a pause during the start
- **THEN** no stage is reported afterwards

#### Scenario: Start stops
- **WHEN** the start is cancelled or a command in it fails
- **THEN** no stage is reported afterwards

#### Scenario: Pause during the start
- **WHEN** the start pauses, such as for a Box load that fails, and resumes
- **THEN** the stages stay until the prime line's retract, or the print's first layer with start G-code that has no retract

### Requirement: QIDI's start sub status gets values it takes
During a print start Valve Oil SHALL NOT pass QIDI's `print_stats_manager` a sub status its start list refuses. A refused value SHALL become QIDI's value for the same step where one exists, and SHALL be left out where none does. Outside a start, sub statuses SHALL reach QIDI unchanged.

#### Scenario: Homing and heating during a start
- **WHEN** a print start homes, waits for the bed or chamber, waits for the nozzle, or meshes
- **THEN** QIDI's sub status is its own value for that step or stays as it was, and the console has no `not valid for main status` line

#### Scenario: Homing outside a print
- **WHEN** the printer homes outside a print
- **THEN** QIDI's sub status is `homing`, as before

### Requirement: Print-start mesh save does not block Klipper
When Valve Oil print start calibrates a fresh adaptive mesh, it SHALL save the pending configuration to `printer.cfg` for power-loss recovery without blocking Klipper's main thread for the read, parse, and write. The saved file SHALL match what QIDI's `SAVE_CONFIG_QD` writes for the same pending values, `printer.cfg` SHALL exist at every moment of the save, and `SAVE_CONFIG` or `SAVE_CONFIG_QD` issued during the save SHALL wait for it to finish.

#### Scenario: Fresh mesh saved in the background
- **WHEN** Valve Oil print start calibrates a fresh `kamp` mesh
- **THEN** the mesh and `profile_name` are saved for power-loss recovery
- **AND** print start continues while the file is written, with no Klipper stall from the save

#### Scenario: Background save fails
- **WHEN** the background save cannot write `printer.cfg` or a pending value conflicts with an included file
- **THEN** `printer.cfg` is left unchanged and the console reports the failure
- **AND** the print continues

#### Scenario: Config save during a background save
- **WHEN** `SAVE_CONFIG` or `SAVE_CONFIG_QD` runs while a background save is writing
- **THEN** it starts only after the background save finishes

### Requirement: Bed mesh fade
Valve Oil's configuration SHALL fade the bed mesh from 1 mm to the height in the saved variable `vo_bed_mesh_fade_end`, default `10`, converging on the mesh's average, and SHALL leave fade off when it is `0`. A height above `0` and below `5` SHALL count as `5`. A change SHALL take effect when Klipper next restarts. A `fade_start`, `fade_end`, or `fade_target` in `printer.cfg`'s `[bed_mesh]` SHALL leave the fade as configured there. Valve Oil UI SHALL show the setting in Settings.

#### Scenario: Default fade
- **WHEN** a print starts with a bed mesh and `vo_bed_mesh_fade_end` unset
- **THEN** mesh correction fades out by 10 mm, and moves above 10 mm are not split by the mesh

#### Scenario: Fade turned off
- **WHEN** `vo_bed_mesh_fade_end` is `0` and Klipper has restarted
- **THEN** the mesh applies at every height, as in QIDI's configuration

#### Scenario: Small fade height
- **WHEN** `vo_bed_mesh_fade_end` is `2` and a print start loads a mesh with a point 1.5 mm below Z0
- **THEN** the mesh fades out by 5 mm and loads, where Klipper would refuse a mesh with a point further from Z0 than the fade distance

### Requirement: One adaptive bed mesh on every printer
`BED_MESH_CALIBRATE` SHALL work the same way on every printer. During a running or paused print, unless given its own area or probe count, it SHALL probe the parts the file defines plus 5 mm, inside the mesh area and at least 20 mm a side, with points no farther apart than the whole-bed mesh's and at least 3 a side, and SHALL save the mesh under the profile it is given. Otherwise, or when the file gives any part without its outline, it SHALL probe the whole mesh area.

#### Scenario: Small print on a Q2
- **WHEN** a print whose parts cover a small area near the front of the bed starts with a fresh adaptive mesh, on a Q2 or any other printer
- **THEN** the mesh probes those parts plus 5 mm along both X and Y, not the bed's whole depth
- **AND** it is saved as `kamp`, which QIDI's power-loss resume loads

#### Scenario: A part without an outline
- **WHEN** a print whose file gives a part's center but not its outline starts with a fresh adaptive mesh
- **THEN** the mesh probes the whole configured area and the print goes on

#### Scenario: Calibrate between prints
- **WHEN** the operator sends `BED_MESH_CALIBRATE` after a print, with that print's parts still defined
- **THEN** the mesh probes the whole configured area

#### Scenario: The operator's own macro
- **WHEN** the operator's config defines its own `BED_MESH_CALIBRATE` that Klipper reads after Valve Oil's, such as in `printer.cfg`
- **THEN** the operator's runs, and the install leaves it alone
- **AND** a printer warning names the file it's in

### Requirement: Bed mesh area and probe points
Valve Oil's configuration SHALL set `[bed_mesh]`'s `mesh_min`, `mesh_max`, and `probe_count` from the saved variables `vo_bed_mesh_min`, `vo_bed_mesh_max`, and `vo_bed_mesh_probe_count`, each an X and a Y, before Klipper builds the bed mesh. An unset or `None` value SHALL leave `printer.cfg`'s. A change SHALL take effect when Klipper next restarts. Valve Oil UI and the VO screen SHALL offer them in Settings, with a way back to `printer.cfg`'s.

#### Scenario: More probe points for a warped bed
- **WHEN** `vo_bed_mesh_probe_count` is `[11,11]` on a printer whose `printer.cfg` probes 7 by 7 with `bicubic`, and Klipper has restarted
- **THEN** a full bed mesh probes 11 by 11, and print start's adaptive mesh scales its points from 11

#### Scenario: Values kept through a QIDI firmware update
- **WHEN** the bed mesh values are saved and a QIDI firmware update puts `printer.cfg` back to stock
- **THEN** Klipper's next start uses the saved values, as before the update

### Requirement: Bed mesh values Klipper can build
The bed mesh settings SHALL take only whole probe counts of 3 to 6 for `lagrange` and 4 to 11 for `bicubic`, and an area inside `printer.cfg`'s `mesh_min` and `mesh_max` at least 20 mm a side, and SHALL otherwise use `printer.cfg`'s value and log why. A round mesh, or a `zero_reference_position`, `relative_reference_index`, or `faulty_region` in `[bed_mesh]`, SHALL leave the mesh as configured, and the settings SHALL NOT be shown.

#### Scenario: An area or count the mesh can't take
- **WHEN** a saved area reaches outside `printer.cfg`'s, is under 20 mm a side, or a saved count is outside the algorithm's limits
- **THEN** Klipper starts with `printer.cfg`'s value for it, and the log says why

### Requirement: Bed mesh and polar cooler chosen for one print
VO UI's print dialog SHALL let the operator choose, for the print it starts, an adaptive bed mesh or any mesh saved in Klipper by name, and, where the polar cooler is offered, whether to run it. The dialog SHALL start from the printer's settings. The choice SHALL apply to that print only and SHALL NOT change the printer's settings. The dialog SHALL NOT offer a full-bed mesh.

#### Scenario: Saved mesh chosen for one print
- **WHEN** an operator picks a saved mesh in the print dialog and starts the file
- **THEN** that print loads the chosen mesh and calibrates no other, the printer's mesh setting is unchanged, and the next print started from a slicer uses the setting

#### Scenario: Polar cooler turned off for one print
- **WHEN** an operator turns the polar cooler off in the print dialog on a printer that has one and starts the file
- **THEN** that print runs without the polar cooler, and the next print uses the printer's polar cooler setting

#### Scenario: Polar cooler with no choice
- **WHEN** a file sliced with Valve Oil's OrcaSlicer or QIDI Studio start G-code starts with no choice made for it
- **THEN** the polar cooler runs only if the printer's polar cooler setting is on, on every printer, and the print dialog opens on that setting

#### Scenario: A choice that isn't used
- **WHEN** a choice is made but that file's print doesn't start, or another file starts first
- **THEN** no print uses the choice, and the print that starts uses the printer's settings

### Requirement: Polar cooler offered where one may be attached
Valve Oil SHALL offer the polar cooler, as a print choice and as a switch with the fans, on printers whose configuration defines its pin while the saved setting `vo_polar_cooler_attached` is on, as it is until the operator turns it off, since the printer can't tell whether one is plugged in. VO UI's Fans and lights and Output pins SHALL show its switch only where it is offered.

#### Scenario: Polar cooler offered by default
- **WHEN** the print dialog opens on a Max 4 or Plus 5 where Polar cooler attached was never saved
- **THEN** the dialog offers the polar cooler choice, and Fans and lights shows its switch

#### Scenario: No polar cooler attached
- **WHEN** the print dialog opens on a printer whose configuration has no polar cooler pin, or with Polar cooler attached turned off
- **THEN** the dialog offers no polar cooler choice, and neither Fans and lights nor Output pins shows its switch

### Requirement: Filament source chosen for one print
VO UI's print dialog SHALL offer each Box slot that suits a filament and the external spool as that filament's source, for the print it starts. With Use QIDI Box on, choosing the external spool for any filament SHALL choose it for every filament, and the print SHALL run from the external spool with the Box back on at its end. With Use QIDI Box off, the dialog SHALL show every filament on the external spool and say the Box is off.

#### Scenario: External spool chosen with the Box on
- **WHEN** an operator chooses the external spool for a filament and starts the print
- **THEN** every filament in the dialog shows the external spool, print start prints from the external spool without loading a Box slot, and Use QIDI Box is on again after the print ends normally

#### Scenario: Box slots chosen
- **WHEN** an operator chooses a Box slot for every filament and starts the print
- **THEN** each tool's slot is saved before the print starts and Use QIDI Box is unchanged

#### Scenario: Use QIDI Box is off
- **WHEN** the print dialog opens with Use QIDI Box off and a Box attached
- **THEN** every filament shows the external spool, the dialog says the Box is off and where to turn it on, and starting the print saves no tool's slot and leaves Use QIDI Box off

### Requirement: A print scheduled for a set time
Valve Oil UI's print dialog and the VO screen's print options SHALL offer to start the file later, at a date and time up to 7 days ahead, wherever they offer to start it now. The printer SHALL hold one scheduled print, which a new schedule replaces, with the choices made for it, and SHALL start it at its time as the print dialog starts a print. It SHALL refuse a schedule while a print runs or is paused. Once another print has started, it SHALL join the queue at its time instead.

#### Scenario: Scheduled print starts
- **WHEN** an operator schedules a file with Box slots, a mesh, and the polar cooler chosen, and its time comes with the printer idle
- **THEN** the print starts with those choices, as it would from Start

#### Scenario: Another print starts first
- **WHEN** a print starts before the scheduled time, from a slicer, either UI, or the power-loss resume
- **THEN** the scheduled print stays scheduled, and at its time it is the next print in the queue and starts only once the operator says that the plate is clear

#### Scenario: Scheduling during a print
- **WHEN** a print runs or is paused
- **THEN** neither UI offers Later, and the printer refuses a schedule

### Requirement: A scheduled print through restarts and on Home
A scheduled print SHALL survive a Klipper restart and a power cut, and SHALL start no later than 10 minutes after its time. While a print is scheduled, Home SHALL show it with Cancel schedule. A schedule dropped without the operator SHALL leave a notice on Home saying why, until the operator dismisses it, schedules again, or a print starts.

#### Scenario: Klipper restarts before the time
- **WHEN** Klipper restarts or the printer loses power and is back before the scheduled time
- **THEN** the print starts at its time

#### Scenario: Printer off at the time
- **WHEN** the printer is off or Klipper is stopped from the scheduled time until 10 minutes after it
- **THEN** the print never starts, and Home says the printer was off or Klipper was stopped at that time

#### Scenario: Start refused at the time
- **WHEN** the start is refused at its time, such as while filament dries on the bed or the installer runs
- **THEN** the printer tries again until 10 minutes after the time, and if the start is still refused, Home shows Klipper's reason

#### Scenario: Another print started first
- **WHEN** a print starts before the scheduled time
- **THEN** Home says that the scheduled print will join the queue at its time, and Cancel schedule still drops it

#### Scenario: Cancelled
- **WHEN** the operator touches Cancel schedule
- **THEN** the print doesn't start, and nothing is shown in its place

### Requirement: Leveling steps run only on printers that have them
Valve Oil's macros SHALL run `Z_TILT_ADJUST` only when Klipper has a `z_tilt` object, and the bed screw check only when screw positions are configured.

#### Scenario: Print start without Z tilt
- **WHEN** a Valve Oil print start or bed soak test runs on a printer without `[z_tilt]`
- **THEN** it skips the Z tilt step and its sub-status and continues to the bed mesh

#### Scenario: Bed screw check without screw positions
- **WHEN** `VO_CORNER_BED_SCREW_CHECK` runs on a printer without `[screws_tilt_adjust]`
- **THEN** it stops before homing and says the printer has no bed screw positions set up

### Requirement: Chamber heating stays within the printer's cap
Where a printer profile sets `chamber_max_temp`, Valve Oil's chamber wait, the staggered start, the bed soak test, and a bed dry SHALL lower a higher chamber target to it, and the chamber wait SHALL wait for at most 3 °C below it. A bed dry on a printer without the value SHALL hold the chamber at least 3 °C below the chamber heater's `max_temp`. Printers without the value SHALL otherwise behave as before.

#### Scenario: A chamber target above the Q2's cap
- **WHEN** a print start, bed soak test, or bed dry asks a Q2 for a chamber above 65 °C
- **THEN** the chamber heats to 65 °C, as QIDI's Q2 `M141` does, and print start waits for no more than 62 °C

#### Scenario: A bed dry hotter than the chamber heater allows
- **WHEN** a 90 °C bed dry runs on a Max 4 or Plus 5, whose chamber heater's `max_temp` is 68 °C
- **THEN** the bed heats to 90 °C and the chamber to 65 °C

### Requirement: Auxiliary fan while the chamber heats
While Valve Oil's print start waits for the chamber, on a printer with a chamber heater and an auxiliary fan, it SHALL run the auxiliary fan at the saved variable `vo_chamber_heat_aux_fan`, in % from `0` to `100`, default `50`, and SHALL put back the fan's earlier speed when the wait ends. It SHALL NOT slow a faster fan. Valve Oil UI SHALL show the setting in Settings as Off, 25, 50, 75, and 100%.

#### Scenario: A cold chamber at print start
- **WHEN** a print starts with a chamber target on a Max 4, Plus 5, or Q2, with or without staggered heating, and the setting unsaved
- **THEN** the auxiliary fan runs at 50% until the chamber reaches its start threshold, then goes back to its earlier speed

#### Scenario: A fan already running faster
- **WHEN** the auxiliary fan runs at 100% when print start begins waiting for the chamber
- **THEN** the fan stays at 100% through the wait

#### Scenario: Turned off, or nothing to wait for
- **WHEN** `vo_chamber_heat_aux_fan` is `0`, or the chamber is already at its start threshold
- **THEN** print start leaves the auxiliary fan as it is

#### Scenario: Outside print start
- **WHEN** QIDI's `M191` waits for the chamber, or a print is printing
- **THEN** Valve Oil leaves the auxiliary fan to whatever sets it

#### Scenario: A start that stops during the wait
- **WHEN** a print is cancelled or Klipper restarts while print start waits for the chamber
- **THEN** the cancel turns the auxiliary fan off as it does for any cancel, a restart leaves it off, and the next print start runs the fan again from its current speed

### Requirement: Filament drying on the bed
Between prints, Valve Oil configuration SHALL dry filament on the bed at a temperature from 40 to 100 °C for 1 to 24 hours. It SHALL home what isn't homed, lower the bed, move the toolhead just in front of the waste chute, then heat the bed and, where the printer has one, the chamber to the drying temperature. It SHALL hold the bed at least 3 °C below the bed heater's `max_temp`. The printer's status SHALL report the dry's temperature and when it ends.

#### Scenario: A dry started
- **WHEN** an operator starts a 70 °C dry for 12 hours on a Max 4 with X and Y homed and Z unhomed
- **THEN** the printer homes Z, lowers the bed to Z 302, just above the chamber heater's outlet, parks the toolhead just in front of the waste chute, heats the bed to 70 °C and the chamber to 65 °C, and reports that the dry ends 12 hours later

#### Scenario: Asked for more than 24 hours or outside 40 to 100 °C
- **WHEN** a dry is asked for 30 hours, or at 120 °C
- **THEN** the dry doesn't start, nothing moves or heats, and the console says the allowed range

#### Scenario: During a print
- **WHEN** a dry is asked for while a print is printing or paused, or while Valve Oil's installer runs
- **THEN** the dry doesn't start, nothing moves or heats, and the console says why

#### Scenario: A printer without a chamber heater
- **WHEN** a dry starts on a Smart 5
- **THEN** only the bed heats, and the exhaust fan stays off

#### Scenario: A dry hotter than the bed allows
- **WHEN** a 90 °C dry starts on a Smart 5, whose bed QIDI advertises up to 80 °C
- **THEN** the bed heats to 80 °C, and the console says the bed holds at most 80 °C for a dry

### Requirement: Where the bed waits during a bed dry
During a bed dry the bed SHALL wait as low as it can without blocking the chamber heater's outlet. That's Z 302 on the Max 4, Z 142 on the Plus 5, Z 217 on the Q2, and 10 mm above the bottom of Z's travel on the Smart 5.

#### Scenario: Where the bed waits
- **WHEN** a dry starts on a Plus 5, a Q2, or a Smart 5
- **THEN** the bed goes to Z 142 on the Plus 5 and Z 217 on the Q2, just above the chamber heater's outlet, and 10 mm above the bottom of Z's travel on the Smart 5

### Requirement: No bed dry without a chamber
A printer without an enclosed chamber SHALL NOT offer a bed dry.

#### Scenario: A printer without a chamber
- **WHEN** Klipper starts on a Q2C, which has no chamber
- **THEN** it has no `VO_BED_DRY` command and no bed dry status, and Valve Oil UI and the VO screen offer no Dry

### Requirement: A bed dry ends on its own schedule
A bed dry SHALL turn the bed and the chamber off when its time runs out, when the operator stops it, or when any command turns the bed off. Klipper's idle timeout SHALL NOT end it. A bed target changed to another nonzero value SHALL keep the dry running. Nothing SHALL move when a dry ends. After a Klipper restart or a power cut, nothing SHALL heat until an operator starts it.

#### Scenario: The time runs out
- **WHEN** a dry's time runs out
- **THEN** the bed and the chamber turn off, the auxiliary fan goes back to its earlier speed, the bed and toolhead stay where they are, and the status reports no dry

#### Scenario: Stopped, or the bed turned off
- **WHEN** the operator stops the dry, or a cool down or `M140 S0` turns the bed off during it
- **THEN** the dry ends as when its time runs out

#### Scenario: Longer than the idle timeout
- **WHEN** a 24-hour dry passes Klipper's 12-hour idle timeout
- **THEN** the bed and the chamber keep their targets, and the dry ends after 24 hours

#### Scenario: Klipper restart or power cut
- **WHEN** Klipper starts again after a restart or a power cut during a dry
- **THEN** no heater has a target, and the status reports no dry

### Requirement: Fans during a bed dry
While a bed dry heats the chamber, it SHALL run the auxiliary fan at the saved chamber-heat speed `vo_chamber_heat_aux_fan` without slowing a faster fan, and SHALL keep the exhaust fan off. The dry SHALL put back the auxiliary fan's earlier speed when it ends.

#### Scenario: Default speed
- **WHEN** a dry starts on a Max 4, Plus 5, or Q2 with `vo_chamber_heat_aux_fan` unsaved
- **THEN** the auxiliary fan runs at 50% and the exhaust fan stays off until the dry ends

#### Scenario: Auxiliary fan turned off
- **WHEN** `vo_chamber_heat_aux_fan` is `0`
- **THEN** the dry leaves the auxiliary fan as it is

### Requirement: No print start or homing during a bed dry
While a bed dry runs, Valve Oil configuration SHALL refuse a print start, a power-loss resume, and homing, and SHALL say that filament is drying on the bed and the dry must be stopped first. The refusal SHALL leave the dry, the heaters, and the fans as they were.

#### Scenario: Print started during a dry
- **WHEN** a print is started from Valve Oil UI, the VO screen, the slicer, or QIDI's touchscreen while the bed dries
- **THEN** the print doesn't start, nothing moves, and the operator is told to stop the dry first

#### Scenario: Homing during a dry
- **WHEN** `G28`, or a command that homes before probing, runs while the bed dries
- **THEN** nothing moves, the command stops with the same message, and the dry carries on

#### Scenario: After the dry
- **WHEN** a print is started after the dry has ended or been stopped
- **THEN** the print starts as it would have without the dry

### Requirement: A scheduled print joins the queue after another print
Once any print has started before a scheduled print's time, the scheduled print SHALL NOT start by itself. At its time it SHALL become the next print in the queue, checked and confirmed as any queued print, whether a print then runs, has ended, or the printer was off.

#### Scenario: Its time comes during a print
- **WHEN** a queued print is running at the scheduled time
- **THEN** the running print carries on, and the scheduled print is first in the queue

#### Scenario: The other print is over by then
- **WHEN** a print started and ended before the scheduled time, and nobody has said that the plate is clear
- **THEN** the scheduled print doesn't start on its part, and both UIs ask about the plate

#### Scenario: Filament gone by then
- **WHEN** the print before used up a spool that the scheduled print needs
- **THEN** it joins the queue missing that filament, as any queued print

#### Scenario: Printer off after another print
- **WHEN** another print started before the scheduled time, and the printer is off at that time
- **THEN** the scheduled print is in the queue once the printer is on again

### Requirement: Prints wait in a queue
The printer SHALL keep an ordered queue of prints, each with its file, number of copies, Box slots, bed mesh, and polar cooler. Valve Oil UI and the VO screen SHALL add a print from the choices they offer to start one, while the printer is idle and while a print runs or is paused, and SHALL list, reorder, edit, and remove queued prints. Changing the queue SHALL NOT change the running print or the slots its tools use.

#### Scenario: Added while a print runs
- **WHEN** an operator uploads a file during a print, picks slots 1C and 1D for it, and adds it to the queue
- **THEN** both UIs show it in the queue with those slots, and the running print's tools keep their slots

#### Scenario: Added during a print start
- **WHEN** an operator adds a print while the running print is still heating
- **THEN** it is in the queue at once

#### Scenario: Queued before the spools are in
- **WHEN** an operator adds a print without a slot for one of its filaments
- **THEN** it is queued and says that it needs a slot

#### Scenario: Copies
- **WHEN** a queued print has 3 copies and one starts
- **THEN** it stays first in the queue with 2

### Requirement: Several copies of a print
Valve Oil UI SHALL take a number of copies when a print is started now or added to the queue. Started now, one SHALL print and the rest SHALL wait first in the queue with the same choices. While a print runs or is paused, Valve Oil UI SHALL offer to print more of it, whoever started it, and SHALL queue them first with the choices and filaments that print started with. Each copy SHALL wait for the build plate as any queued print does.

#### Scenario: Four of these
- **WHEN** an operator starts a file now with 4 copies
- **THEN** one prints, and 3 are first in the queue with its slots, mesh, and polar cooler

#### Scenario: Start refused with copies
- **WHEN** the printer refuses the start of a print with 4 copies
- **THEN** nothing is added to the queue

#### Scenario: More of the running print
- **WHEN** a print started from a slicer is running with one print queued, and the operator asks for 3 more of it
- **THEN** 3 copies are first in the queue with the slots the running print started with, and the other print follows them

#### Scenario: More of a print already queued first
- **WHEN** 2 copies of the running print are first in the queue with the same choices, and the operator asks for 3 more
- **THEN** the queue shows it once, with 5 copies

### Requirement: Each plate of a file is a print of its own
When a print of a `.gcode.3mf` file with several plates starts from a slicer, a UI, or a schedule, the printer SHALL print the plate the start names, else the first, and SHALL queue the other plates first, each with the slots of its own filaments. Adding such a file to the queue SHALL add every plate. A queued print, printing the last one again, more of the running print, and a copy a paired printer takes SHALL each be of its one plate. Both UIs SHALL name the plate of such a print.

#### Scenario: Print all from the slicer
- **WHEN** a slicer sends a file with plates 1, 2, and 3 and starts plate 2
- **THEN** plate 2 prints, plates 1 and 3 are first in the queue, and neither starts before the operator confirms the build plate

#### Scenario: One plate from the slicer
- **WHEN** a slicer sends a file with one plate and starts it
- **THEN** nothing is added to the queue

#### Scenario: Sent again
- **WHEN** plates of a file are still queued and the file is sent again and started
- **THEN** the new file's other plates take their place in the queue

#### Scenario: Started again unchanged
- **WHEN** a file is started whose other plates are still queued as they are in the file
- **THEN** they aren't queued twice

### Requirement: The queue survives restarts
The queue SHALL be kept through a Klipper or Moonraker restart, a lost connection, a power cut, and a Valve Oil update. None of these SHALL start a print from it.

#### Scenario: Power cut during a print
- **WHEN** the power goes out during a print with two prints queued, and the printer starts again
- **THEN** both are still queued, and the offer to resume the interrupted print comes before the queue

### Requirement: The build plate is confirmed before a queued print
A queued print SHALL start only when the operator answers that the build plate is clear. When a print ends in any way with prints queued, both UIs SHALL ask, naming the next print and its slots, until the operator answers on either or another print starts. Putting the question off SHALL leave the queue as it is, with the next print on Home. The question SHALL NOT wake a sleeping VO screen, and SHALL be the first thing it shows when touched.

#### Scenario: Plate cleared
- **WHEN** a print completes with another queued and the operator answers on the VO screen that the plate is clear
- **THEN** the queued print starts with the choices it was queued with, and Valve Oil UI stops asking

#### Scenario: Nobody answers
- **WHEN** a print completes with another queued and nobody answers
- **THEN** nothing starts, however long it takes

#### Scenario: After a cancel
- **WHEN** the operator cancels a print with another queued
- **THEN** the printer asks as it does after a completed print

#### Scenario: Queued with the printer idle
- **WHEN** no print has run since the prints were queued and the operator starts the next one from Home
- **THEN** the printer asks about the plate first

#### Scenario: Answered twice
- **WHEN** the question is answered on both UIs at nearly the same time
- **THEN** one print starts and one copy leaves the queue

#### Scenario: Start refused
- **WHEN** the start is refused, such as while filament dries on the bed or the installer runs
- **THEN** both UIs show the printer's reason, and the print stays queued

### Requirement: The last print can be run again from the plate question
When a print ends in any way with prints queued, the plate question SHALL also offer to run that print again, with the choices and filaments it started with, whoever started it. It SHALL be checked as a queued print is, and SHALL take nothing from the queue.

#### Scenario: Cancelled print
- **WHEN** the operator cancels a print with another queued, and answers that the plate is clear and to run it again
- **THEN** the cancelled file prints again with its slots, mesh, and polar cooler, and the queue is unchanged

#### Scenario: Ended on another color
- **WHEN** a print that started on red PLA ran out, continued on blue, and completed, and the operator runs it again with no red loaded
- **THEN** the printer asks for a slot instead of printing it in blue

#### Scenario: Nothing queued
- **WHEN** a print ends with an empty queue
- **THEN** neither UI asks about the plate

### Requirement: A queued print's filament is checked before it starts
Before a queued print starts, the printer SHALL check that each of its Box slots still has filament with the filament, vendor, and color it had when it was queued. For a slot that doesn't, it SHALL use another slot with the same three that none of the print's other tools uses. Without one, or when Use QIDI Box was turned on or off since, it SHALL NOT start the print until the operator puts that right or chooses, whatever the runout setting.

#### Scenario: Nothing changed
- **WHEN** every slot holds what it held when the print was queued
- **THEN** the print starts from those slots

#### Scenario: The spool ran out in the print before
- **WHEN** the print before used up black PLA Basic in 1C, a queued print uses 1C, and 1D holds the same black PLA Basic
- **THEN** the question shows 1D for that filament, and the print starts from it

#### Scenario: The print before continued on this print's spool
- **WHEN** the print before ran out of red PLA in 1A and continued on blue PLA in 1B, and a queued print uses the blue in 1B
- **THEN** the queued print starts from 1B

#### Scenario: The queued color is gone
- **WHEN** the print before ran out of red PLA and continued on blue, a queued print uses that red, no other slot holds it, and the runout setting allows any color
- **THEN** the queued print doesn't start, and the operator is asked

#### Scenario: Same color from another brand
- **WHEN** the queued print's red PLA is gone and another slot holds red PLA of another brand
- **THEN** the operator is asked

#### Scenario: Another filament in the slot
- **WHEN** 1C now holds PETG and no other slot has the queued filament
- **THEN** both UIs say what 1C holds and what the print was queued with, and the print starts only after the operator picks a slot or the external spool

#### Scenario: Runout during the queued print
- **WHEN** a spool runs out during a print started from the queue
- **THEN** the runout is handled as in any other print

#### Scenario: Use QIDI Box turned off since
- **WHEN** a print queued with Box slots is next and Use QIDI Box is now off
- **THEN** the printer says so and doesn't print it from the external spool

### Requirement: A print that can't start can be skipped
When the next queued print can't start, the question SHALL say why and SHALL also offer the first print after it that can. A skipped print SHALL keep its place.

#### Scenario: Skipped for a missing spool
- **WHEN** the first queued print's red PLA isn't loaded, the second has its filament, and the operator skips to the second
- **THEN** the second prints, and the first is offered again after it

#### Scenario: None can start
- **WHEN** no queued print has its filament
- **THEN** the question offers to choose slots, and nothing to skip to

### Requirement: Missing filament for a queued print shows at once
Both UIs SHALL mark a queued print as missing a filament as soon as no slot has it, also while another print runs or is paused, and SHALL take the mark away once a slot has it again. The mark SHALL NOT affect the running print.

#### Scenario: Runs out during the print before
- **WHEN** red PLA runs out during a print and a queued print needs the same red
- **THEN** both UIs show at once which filament the queued print is missing

#### Scenario: Spool put in during the print
- **WHEN** the operator puts the same red PLA in an unused slot while the print still runs
- **THEN** the mark goes away, and the queued print uses that slot

### Requirement: A queued print warns when its spool may be too short
Where the weights are known, both UIs SHALL warn when a queued print needs more filament than is left after the running print and the prints ahead of it, when it is added, in the queue, and in the plate question. The warning SHALL say how much is left and how much is needed, and SHALL NOT keep the print from being queued or started.

#### Scenario: Two prints on one spool
- **WHEN** a spool has 300 g left, the running print still needs 200 g of it, and a print that needs 150 g of it is added
- **THEN** both UIs warn that the spool may be too short, and the print is queued

#### Scenario: Weight not known
- **WHEN** the slot has no spool with a known weight, or the file doesn't say how much of its filament it uses
- **THEN** nothing is said about it

### Requirement: The warning counts every copy and backup spool
The short spool warning SHALL count all of a print's copies, and with its own spool the loaded ones the print would go on to by itself at a runout. A spool the print wouldn't go on to SHALL NOT count, even with the same filament. With several copies it SHALL say how many there is enough for, and SHALL follow the number as the operator changes it.

#### Scenario: More copies than filament
- **WHEN** 1A has 45 g left, nothing takes over from it, and the operator sets 4 copies of a print that needs 14 g
- **THEN** the UI says that 4 copies need 56 g and that there is enough for 3, and the copies can still be queued

#### Scenario: A backup spool covers the copies
- **WHEN** 1A has 45 g left, its backup 1B has 500 g, and the operator sets 4 copies of a print that needs 14 g
- **THEN** nothing is said about it

#### Scenario: The same filament that wouldn't take over
- **WHEN** 1A has 45 g left and no backup, a runout pauses the print, 1B has 500 g of the same filament, and the operator sets 4 copies of a print that needs 14 g
- **THEN** the UI warns that there is enough for 3

### Requirement: A backup slot can be chosen from the plate question
When the plate question warns about a spool, both UIs SHALL offer to choose a backup slot for it, and SHALL name the slot that takes over once one is set.

#### Scenario: A backup for the next print
- **WHEN** the plate question warns that 1C may run out, and the operator chooses 1D, with the same filament type, as its backup
- **THEN** the question says that 1D takes over, and a runout of 1C in that print continues from 1D

#### Scenario: Backup spool put in now
- **WHEN** no loaded slot can be the backup, and the operator puts a spool of the same type in an empty slot
- **THEN** that slot can be chosen as the backup without leaving the question

### Requirement: A queued file that changed asks again
A queued print whose file was replaced since it was queued SHALL need its slots chosen again, and one whose file is gone SHALL say so and SHALL NOT start. Neither SHALL keep the prints after it from starting.

#### Scenario: Sliced again under the same name
- **WHEN** a queued file is uploaded again with other filaments
- **THEN** the queue says that the file changed, and the print doesn't start with the slots of the earlier file

#### Scenario: File deleted
- **WHEN** the next print's file was deleted
- **THEN** the queue shows the file as missing, and the operator is asked about the print after it

### Requirement: A queued print waits for the timelapse
After the plate is confirmed, a queued print SHALL wait while the last print's timelapse video or frames are being saved. Both UIs SHALL show the progress and offer to start without the video, or to stop waiting. The wait SHALL end when saving ends or fails, and Klipper restarting SHALL end it without a start.

#### Scenario: Video still being made
- **WHEN** the operator confirms the plate with the last print's video at 40 percent
- **THEN** both UIs show the video's progress, and the print starts once the video is saved

#### Scenario: Start without the video
- **WHEN** the operator chooses to start without the video
- **THEN** the video is given up and the print starts

#### Scenario: Moonraker stops during the video
- **WHEN** Moonraker stops while the video is being made
- **THEN** the queued print doesn't wait for it longer than about a minute

### Requirement: A running print warns when its spool may not last
Where the weights are known, both UIs SHALL warn while a print runs that its spool, with the ones that take over from it, may have less left than the rest of the print needs, and SHALL say how much is left and how much is needed where there is room. The warning SHALL NOT pause the print. Nothing SHALL be said about a print that several slots feed, since how much of each is still to come isn't known.

#### Scenario: Too little left
- **WHEN** a print from 1B still needs 65 g, 1B has 41 g left, and nothing takes over from it
- **THEN** both UIs say that 1B may run out, and the print goes on

#### Scenario: A spool takes over
- **WHEN** 1B has 41 g left of the 65 g needed and 1C, with 500 g, takes over from it
- **THEN** nothing is said

#### Scenario: Several filaments
- **WHEN** a print from 1A and 1B is halfway
- **THEN** nothing is said about either spool
