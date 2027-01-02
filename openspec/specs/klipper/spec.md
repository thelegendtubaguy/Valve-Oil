# klipper Specification

## Purpose

Valve Oil's Klipper beside QIDI's, the fixes and extra modules it carries, and keeping Klipper's main loop and MCUs on
time.

## Requirements

### Requirement: Managed Klipper source activation
Normal install and update SHALL leave QIDI's own files in `~/klipper/klippy/extras` as QIDI ships them, since QIDI's Klipper runs only after an uninstall, and SHALL put back QIDI's `homing.py` where an earlier release replaced it. The installer SHALL consider a change to its modules there active only after a replacement Klipper process is verified ready.

#### Scenario: A printer an earlier release patched
- **WHEN** install, update, or uninstall finds an earlier release's `homing.py`, recorded in installed state or not, as after a power cut stopped the install that wrote it
- **THEN** it puts back QIDI's file for that firmware, from installed state or from the release's hash-checked copy, before installed state commits without a record of it
- **AND** an install that fails puts the earlier release's file back with its configuration and its state

#### Scenario: A file that is neither QIDI's nor an earlier release's
- **WHEN** install, update, or uninstall finds any other `homing.py`
- **THEN** it leaves the file alone and goes on

#### Scenario: An earlier release's restore reads a newer backup
- **WHEN** an update fails and the operator runs the `restore.sh` of the release still installed on the backup the update made
- **THEN** the backup holds `homing.py` as that release needs it to

#### Scenario: Activation requires a replacement process
- **WHEN** Valve Oil's modules in QIDI's Klipper change or pending source activation exists
- **THEN** activation remains pending until Klipper becomes ready under a different valid process identity
- **AND** source-changing install and uninstall operations automatically restart Klipper after a fresh idle-state check without requesting separate confirmation
- **AND** restart verification allows at least 60 seconds for Klipper to become ready under the replacement process identity
- **AND** active, unknown, failed, or drifted activation remains pending and blocks unsafe continuation
- **AND** every installer entrypoint resolves pending activation before further release work
- **AND** a post-activation saved-variable mismatch retains its exact authorized expectations and blocks later install or automatic-update work until an exact live Moonraker verification succeeds; dry-run verification preserves the marker, and terminal uninstall removes it only after successful postflight while rollback preserves it
- **AND** while Klipper is halted on an error, install retains the expectations and verifies them after it restarts Klipper

### Requirement: Heater targets stay within the printer's limits
Valve Oil's configuration SHALL hold every heater's target, however it is set, to the lowest of the temperature QIDI advertises for that heater (`printer_profile.cfg`), its `target_max_temp`, and its `max_temp`. A higher target SHALL heat to that limit and the console SHALL say so, once for a repeated request. Klipper's `max_temp` and shutdown checks SHALL be unchanged. A macro waiting for a requested temperature above the limit SHALL wait for the limit.

#### Scenario: A print file asks for a hotter bed
- **WHEN** a print file sends `M140 S125` twice on a Q2, whose bed QIDI advertises up to 120 °C and whose bed `max_temp` is 125 °C
- **THEN** the bed heats to 120 °C, the console says once that the target is above the printer's 120 °C limit, and the print carries on
- **AND** on the Max 4, Plus 5, and Smart 5, QIDI's own `M140` holds the bed to the same limit without a message, as on stock

#### Scenario: The console sets a hotter chamber
- **WHEN** the console sends `SET_HEATER_TEMPERATURE HEATER=chamber TARGET=68` on a Max 4
- **THEN** the chamber heats to 65 °C and the console says so

#### Scenario: A Box heater above its limit
- **WHEN** any command sets a QIDI Box heater's target to 70 °C, with its `target_max_temp` of 65 °C
- **THEN** the Box heats to 65 °C and the console says so

#### Scenario: A target that isn't a number
- **WHEN** a command sends `SET_HEATER_TEMPERATURE HEATER=extruder TARGET=nan`, as a macro whose arithmetic went wrong can
- **THEN** the command fails with an error, the nozzle keeps its target, and Klipper keeps running

#### Scenario: A setting that isn't a number
- **WHEN** `printer.cfg` sets a numeric option to `nan`
- **THEN** Klipper stops with an error that names the option

#### Scenario: An infinite value
- **WHEN** a command or `printer.cfg` gives a number as `inf`, such as `SET_VELOCITY_LIMIT ACCEL=inf`
- **THEN** it meets the same limits as any other number, and is taken where they allow it

#### Scenario: A reading that isn't a number
- **WHEN** a heated heater's sensor gives a reading that isn't a finite number
- **THEN** the heater is off until the next good reading, and Klipper's heater check faults if none comes

#### Scenario: A filament change for a hotter filament
- **WHEN** the slicer's filament change sends `M104 S395` and `M109.0 S395` on a printer whose nozzle QIDI advertises up to 370 °C
- **THEN** the nozzle heats to 370 °C and the change waits for 369 °C before it carries on

#### Scenario: Targets at or below the limit
- **WHEN** a heater's target is set at or below its limit, or to 0
- **THEN** the target is set as given and the console says nothing about it

Install and update SHALL place each bundled package-owned Klipper extra module, together with Valve Oil's configuration section that loads it, and uninstall SHALL remove the module only when it still matches the bundled payload.

#### Scenario: Install places and verifies the module
- **WHEN** install or update runs, including an automatic update and an install that skips optional OS optimizations
- **THEN** each bundled extra module, including the probe diagnostic helper, is written atomically to its `klippy/extras/vo_*.py` destination and verified against the bundled payload before the configuration that loads it is written
- **AND** an identical installed module is left unchanged

#### Scenario: Changed module code needs a replacement process
- **WHEN** install or update, including a `--yes` install and an automatic update, adds an extra module or changes an installed module's code
- **THEN** the change is a source change under Managed Klipper source activation, because Klipper keeps an imported module until its process ends
- **AND** the install restarts the Klipper service after a fresh idle-state check without asking, and the change is active once Klipper is ready under a different process

#### Scenario: Earlier host ownership of the probe helper is retired
- **WHEN** installed state from an earlier build records the probe diagnostic helper as an OS optimization
- **THEN** loading that state drops the record, so system restoration never acts on the helper
- **AND** the helper is managed as an extra module from then on

#### Scenario: Uninstall respects modified modules
- **WHEN** uninstall runs
- **THEN** an installed extra module that matches the bundled payload is removed along with Valve Oil's configuration that loads it
- **AND** a modified module is left in place

### Requirement: The nozzle can run on a model of the hotend
Valve Oil's Klipper SHALL offer model predictive control (MPC) of the nozzle's heater in place of PID, on every printer. PID SHALL stay the default until the operator calibrates MPC. MPC SHALL set the heater's power from a model of the hotend, which each reading corrects, and SHALL count the heat the part fan and the filament being extruded take. It SHALL keep each printer's soft start, power limit, and heater checks.

#### Scenario: Calibrating
- **WHEN** `MPC_CALIBRATE HEATER=extruder` runs on an idle printer
- **THEN** it cools a hot nozzle to 80 °C, heats it to the target, turns the heater on and off around the target at several part fan speeds, and gives the results to `SAVE_CONFIG`
- **AND** the nozzle runs on MPC from then on without a restart, and after one once the results are saved
- **AND** it doesn't move the printer
- **AND** the nozzle is off and the part fan is at its earlier speed when it ends, whether it finished, failed, or was stopped
- **AND** a stray sensor reading doesn't spoil the result, and temperatures the model can't match save nothing

#### Scenario: The nozzle runs on a saved calibration
- **WHEN** Klipper starts with MPC chosen and its calibration complete, or a calibration finishes
- **THEN** Valve Oil UI shows **MPC** beside the nozzle's name on its temperature charts, Home's Temperatures card, and Control's heaters, and the VO screen shows it on Control's Temperatures

#### Scenario: Calibrating during a print
- **WHEN** `MPC_CALIBRATE` is sent while a print runs or is paused
- **THEN** it is refused as the other calibrations are

#### Scenario: The flow changes
- **WHEN** a print on MPC goes from slow to fast extrusion
- **THEN** the heater's power rises with the flow rather than after the temperature has dropped

#### Scenario: Going back to PID
- **WHEN** `PID_CALIBRATE HEATER=extruder` finishes while the nozzle is on MPC
- **THEN** the nozzle runs on PID from then on, and after a restart once `SAVE_CONFIG` ran

#### Scenario: An incomplete calibration
- **WHEN** Klipper starts with MPC chosen and one of the calibrated values missing
- **THEN** the nozzle runs on PID, Klipper starts, and a warning says to run `MPC_CALIBRATE`
- **AND** Valve Oil UI and the VO screen don't say the nozzle is on MPC

#### Scenario: Uninstalling with MPC in use
- **WHEN** Valve Oil is uninstalled while the nozzle runs on MPC
- **THEN** `printer.cfg` has the nozzle on its PID values, with none of MPC's options, so QIDI's Klipper starts

### Requirement: A PID calibration takes effect at once and can be stopped
`PID_CALIBRATE` SHALL switch its heater to the values it measured when it finishes, without a restart. While it runs, Klipper's status SHALL say which heater it measures and how far it is, and a request outside the G-code queue SHALL stop it.

#### Scenario: Calibrating the bed
- **WHEN** the operator calibrates the bed from Settings → Calibration → Bed PID on the VO screen, or from the bed's menu in Valve Oil UI
- **THEN** both show its progress with Stop, and the bed runs on the result, which is saved without restarting Klipper

#### Scenario: Stopped
- **WHEN** the operator stops it
- **THEN** the heater is off, keeps the values it had, and nothing is saved

#### Scenario: A change from elsewhere waits to be saved
- **WHEN** the configuration has a pending change
- **THEN** neither UI starts a calibration until the operator saves or discards it, since its save would write that change too

### Requirement: Klipper C helper library carries upstream fixes
Normal install and update SHALL replace a reviewed build of QIDI's Klipper C helper library, `klippy/chelper/c_helper.so`, with the package's build of the same Klipper sources with upstream's later fixes for expired pressure advance entries, trsync timeout extension, step queue appends far in the future, and serial queue pipe descriptors, independently of optional OS optimization policy, with the same preservation and restoration as the other guarded host patches.

#### Scenario: A reviewed library is replaced
- **WHEN** install or update finds a C helper library whose SHA-256 is a reviewed QIDI build
- **THEN** it backs up QIDI's library, renames the package's build into place, keeps its mode and owner, and restarts the Klipper service once
- **AND** QIDI's C sources are left unchanged and the library is never older than them, so Klipper loads it without rebuilding it
- **AND** a library that is already the package's build is left unchanged

#### Scenario: Pressure advance changes are freed
- **WHEN** `SET_PRESSURE_ADVANCE` changes the value repeatedly while step generation advances
- **THEN** each pressure advance entry step generation no longer needs is freed, so Klipper's memory does not grow with the number of changes

#### Scenario: Other libraries are preserved
- **WHEN** the library is missing, is not a reviewed build, or was modified after installation
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged package library to QIDI's library and restarts the Klipper service

#### Scenario: The libraries are reproducible
- **WHEN** `scripts/build_klipper_chelper.py` builds upstream Klipper at QIDI's snapshot, unpatched and with the patches in `chelper/`
- **THEN** the unpatched build is QIDI's library byte for byte and the patched build is the package's

### Requirement: Valve Oil's Klipper is the only Klipper
Normal install and update SHALL install the package's Klipper tree (`klipper/`, upstream Klipper v0.14 with QIDI's changes) as its own directory beside QIDI's untouched `~/klipper`, independently of optional OS optimization policy, and SHALL start it in place of QIDI's Klipper at every Klipper start while Valve Oil is installed. QIDI's Klipper SHALL NOT be offered as a choice, and SHALL run again only once uninstall has removed Valve Oil's.

#### Scenario: The tree is installed for supported firmware
- **WHEN** install or update runs on firmware listed under `system_optimizations.klipper_tree` and QIDI's `~/klipper` has no compiled module Valve Oil doesn't know
- **THEN** it stages the tree with the printer's overlay, every package extra module, the prebuilt C helper library as the newest file in its directory, and the prebuilt Rust library `vo_klippy.so`, writes the tree's marker last, and moves it into place, keeping the replaced tree until the host transaction ends
- **AND** it compiles the tree's Python modules with Klipper's Python before moving it into place, so Klipper's first start on the tree doesn't, and a module that doesn't compile is left for Klipper to report
- **AND** it installs the launcher and the `klipper.service` drop-in that starts Klipper through it
- **AND** nothing of QIDI's `~/klipper` goes into the tree, and `~/klipper` is left unchanged

#### Scenario: An earlier release's Klipper choice is dropped
- **WHEN** install or update finds `~/printer_data/.vo_klipper.json`, which earlier releases wrote for the operator's choice
- **THEN** it removes the file, and when the file chose QIDI's Klipper, or couldn't be read, its output says that Valve Oil's Klipper runs from the next Klipper start

#### Scenario: QIDI's own compiled modules don't matter
- **WHEN** QIDI's `~/klipper/klippy` holds a compiled module whose import name the tree has its own Python module for, such as `extras/closed_loop.so`, `extras/box_rfid.so`, or `extras/multi_color_controller.so` beside the tree's `extras/closed_loop.py`, `extras/box_rfid.py`, and `extras/multi_color_controller.py`, or one that nothing in the tree, a stock config, or a macro uses, such as `extras/box_detect.so`, `extras/box_device.so`, or `extras/box_stepper.so`, whose slots the tree's `extras/box_config.py` has
- **THEN** install, update, and the launcher's record of each start know it, whatever that file holds, and a missing one doesn't matter either
- **AND** any other compiled module there is one Valve Oil doesn't know

#### Scenario: Install refuses where Valve Oil's Klipper can't be installed
- **WHEN** install or update, an automatic one included, starts on firmware Valve Oil's Klipper isn't listed for, with a compiled module in QIDI's Klipper that Valve Oil doesn't know, with `~/vo-klipper` existing without the package marker, or with `klipper.service` not starting Klipper as `~/klippy-env/bin/python $KLIPPER_ARGS`
- **THEN** it installs nothing, says why, and leaves the printer running what it ran
- **AND** it stops before it reads a board or backs up the configuration, except on an older firmware this release updates from, where the QIDI firmware update is started first as before and the install refuses only when that update doesn't start

#### Scenario: The config uses a QIDI module Valve Oil's Klipper leaves out
- **WHEN** install or update, an automatic one included, starts with `[motion_accuracy_calibration]`, `[heater_feng]`, or `[heater_air]` active in `printer.cfg` or a file it includes, which Klipper wouldn't start with
- **THEN** it installs nothing, starts no QIDI firmware update, and leaves the printer running what it ran
- **AND** it names the section, its file, and what to do, and an automatic update or **Update now** reports that as the reason it failed

#### Scenario: An automatic run's reconcile finds Valve Oil's Klipper can't be installed
- **WHEN** the reconcile of an installation finds firmware Valve Oil's Klipper isn't listed for, a compiled module it doesn't know in QIDI's Klipper, or `klipper.service` changed
- **THEN** it says so in its log and leaves the installed tree, drop-in, and launcher as they are

#### Scenario: A compiled module Valve Oil doesn't know is reported for an issue
- **WHEN** install or update finds one in QIDI's Klipper
- **THEN** before it refuses, it writes a report to Klipper's log folder naming each, with its size and SHA-256
- **AND** the output names that report and gives a link to the printer-support issue form with the printer, firmware, printer details, and those modules filled in, asking the operator to attach the report
- **AND** a later install or update that finds none removes the report

#### Scenario: Every Klipper start runs Valve Oil's Klipper
- **WHEN** Klipper starts through the launcher, during an install, a QIDI firmware update, or after starts that didn't reach ready included
- **THEN** it runs the package tree's `klippy.py` with QIDI's other arguments, and records the start, the starts in a row without a ready acknowledgement, whether the tree or the firmware no longer match the tree's marker, and whether QIDI's Klipper has a compiled module Valve Oil doesn't know
- **AND** an error while recording still starts the package tree, and a tree whose `klippy.py` is gone fails to start rather than starting QIDI's Klipper

#### Scenario: Valve Oil's Klipper no longer matches what was installed
- **WHEN** Valve Oil's Klipper starts and the launcher recorded that its files or the firmware changed, or a compiled module was added to QIDI's Klipper, since it was installed
- **THEN** a printer warning says which, and to install Valve Oil again, until a start finds them matching
- **AND** `VO_KLIPPER` says the same, with the running version

#### Scenario: Macros reload without a restart
- **WHEN** `RELOAD_GCODE_MACROS` runs on Valve Oil's Klipper after macro files changed
- **THEN** every loaded macro whose G-code changed runs its new G-code from then on, keeping its variables' current values, and the console names those macros and any macros added or removed, which take a restart
- **AND** when a changed macro's template doesn't compile, the command fails naming it and no macro changes

#### Scenario: Resonance tests name running fans
- **WHEN** `SHAPER_CALIBRATE` or `TEST_RESONANCES` starts on Valve Oil's Klipper with a part, generic, heater, or temperature fan running
- **THEN** the console names those fans before the test moves, leaving out controller fans, which run whenever the motors are on

#### Scenario: Modules added to QIDI's Klipper load in Valve Oil's
- **WHEN** Valve Oil's Klipper loads a config section whose module its tree doesn't have, and QIDI's `~/klipper/klippy/extras` has a Python module or package of that name, linked or copied there by the operator or a third-party installer
- **THEN** it loads that module as one of its own extras, so the section loads as it does on QIDI's Klipper, across updates that replace the tree
- **AND** the tree's own modules are always used over QIDI's, and QIDI's compiled modules are never loaded from there

#### Scenario: Uninstall returns to QIDI's Klipper
- **WHEN** uninstall runs
- **THEN** it removes the drop-in first, then the launcher, then the tree and the status and acknowledgement files, and any choice or hold file an earlier release left, so QIDI's Klipper starts

#### Scenario: The tree's C helper library is reproducible
- **WHEN** `scripts/build_klipper_chelper.py` builds `klipper/klippy/chelper` with the printers' toolchain
- **THEN** the library and the digest of its sources match the package's pinned build
- **AND** the tree's prepared C declarations are the ones cffi makes from the declarations in `klippy/chelper/__init__.py`
- **AND** `scripts/build_vo_services.py` builds the tree's `vo_klippy.so`, linked against no shared library, and the tree's prepared C declarations include its functions

#### Scenario: Klipper starts without parsing its C declarations
- **WHEN** Valve Oil's Klipper opens its C helper library
- **THEN** it uses the prepared declarations when they record a digest of its current declarations, and parses the declarations as before when they don't or can't be loaded

### Requirement: Klipper's compiled templates kept between starts
Normal install and update SHALL make Klipper keep each G-code template it compiles, in memory across `RESTART`, `FIRMWARE_RESTART`, and `SAVE_CONFIG` and in `~/printer_data/.vo_klipper_jinja_cache` across Klipper starts, independently of optional OS optimization policy, without replacing anything in QIDI's Klipper virtualenv, and SHALL keep the change reversible. A template SHALL run the code Jinja2 compiles from its text.

#### Scenario: Install adds the cache beside QIDI's virtualenv
- **WHEN** QIDI's Python 3.9 Klipper virtualenv exists
- **THEN** the installer adds the cache module to it, and only then a path file that imports it when that Python starts, before Klipper reads its configuration, and Klipper restarts once
- **AND** an existing module or path file that is not the package's is left unchanged and reported

#### Scenario: A start reuses the templates the last one compiled
- **WHEN** Klipper becomes ready after a start that compiled any template
- **THEN** it writes the templates its configuration uses to the cache file, and the next start compiles only templates whose text, Jinja2 version, or Python version differ

#### Scenario: Macro edits and bad cache files
- **WHEN** an operator edits a macro, or the cache file is damaged, truncated, or written by another Jinja2 or Python
- **THEN** Klipper compiles the changed or unreadable templates as it would without the cache, and a template that fails to compile reports the same error and is not kept

#### Scenario: Uninstall removes the cache
- **WHEN** uninstall finds the package's path file and module
- **THEN** it removes the path file, then the module and the cache file, and restarts Klipper, leaving QIDI's virtualenv as it was

### Requirement: Valve Oil's Klipper sends a board on a UART nothing before its session
Valve Oil's Klipper SHALL send a board on a UART nothing, and keep the port at the board's speed, before the first message of its own session.

#### Scenario: Klipper connects to the Smart 5's mainboard
- **WHEN** Klipper opens the mainboard's port, at a start or for another try
- **THEN** the first bytes the mainboard gets are Klipper's `identify` at 500000 baud

### Requirement: Valve Oil's Klipper answers status queries at once
Valve Oil's Klipper SHALL answer a status query that isn't a subscription with the objects' status when it is asked, rather than at the next pass of its subscription updates, and SHALL keep sending each subscriber every change once a second as before.

#### Scenario: A client asks for the printer's state
- **WHEN** a client, through Moonraker or Klipper's API socket, queries the status of Klipper's objects without subscribing, as Valve Oil's status service does
- **THEN** Klipper answers at once with the fields asked for, each field it doesn't have as null and an object it doesn't have as empty
- **AND** the next subscription update still carries every change since the last one, including a change the query already showed
- **AND** a Box temperature reads as the subscription last reported it while it stays within 0.1 °C of that

#### Scenario: An object's fields come and go
- **WHEN** a client subscribes to a whole object, and the object later gains a field or loses one
- **THEN** the next subscription update carries the new field's value, and null for the field it lost
- **AND** a client subscribed to some of the object's fields is sent only those

### Requirement: QIDI's config save without restart doesn't block Klipper
QIDI's `SAVE_CONFIG_QD`, which QIDI's calibration macros and touchscreen use, SHALL write `printer.cfg` with QIDI's own checks, file contents, errors, and system-wide `sync`, without holding Klipper's main loop while it reads, parses, writes, and syncs. The command SHALL finish only once the file is written and on storage, and an error SHALL stop the command and the macro that ran it, as before.

#### Scenario: QIDI calibration saves a value
- **WHEN** a QIDI calibration macro runs `SAVE_CONFIG_QD` with a pending value
- **THEN** Klipper's timers and heater checks keep running while it saves, and the next command runs once `printer.cfg` holds the value and is on storage

#### Scenario: Save refused
- **WHEN** `SAVE_CONFIG_QD` runs with a pending value that an included file also sets
- **THEN** it stops with QIDI's error and `printer.cfg` is unchanged

#### Scenario: SAVE_CONFIG without a restart
- **WHEN** `SAVE_CONFIG RESTART=0` runs
- **THEN** it saves as `SAVE_CONFIG_QD` does, Klipper doesn't restart, and the console says that values Klipper reads only at start take effect at the next restart
- **AND** with nothing pending it writes nothing and says so, and `RESTART=1` or no `RESTART` saves and restarts as `SAVE_CONFIG` does

### Requirement: Config saves reach storage before Klipper restarts
With the root filesystem mounted without `sync`, `SAVE_CONFIG` and `SAVE_CONFIG_QD` SHALL flush the `printer.cfg` they wrote, and its folder, to storage before Klipper restarts or the command finishes, so a power cut after the command leaves either the old or the new file, never an empty one.

#### Scenario: Power cut after input shaper calibration
- **WHEN** input shaper calibration from the touchscreen ends with `SAVE_CONFIG` and the printer loses power a few seconds later
- **THEN** `printer.cfg` holds the new calibration after the next boot

### Requirement: Fast variable saves
Valve Oil's configuration SHALL make `SAVE_VARIABLE` and the vendor Box modules' own variable saves leave `saved_variables.cfg` and the saved values Klipper reports exactly as the vendor code would, without rewriting an unchanged file or re-reading it after a write. A completed write SHALL replace the file whole. Names and values whose round trip through the file is not exact SHALL use the vendor code unchanged.

#### Scenario: Unchanged value
- **WHEN** `SAVE_VARIABLE` stores the value a variable already has, such as print end resetting retained-filament state that is already reset
- **THEN** the file is not rewritten and the saved values are unchanged

#### Scenario: Changed value
- **WHEN** `SAVE_VARIABLE` stores a new value
- **THEN** the file contents and the saved values Klipper reports match what QIDI's handler produces

#### Scenario: Box print start and tool changes
- **WHEN** a Box flow saves retry, runout, slot, and tool-change variables, most of them unchanged
- **THEN** only saves that change the file write it, and the file and saved values match what the vendor save produces, including a mixed-case name such as `BOX_DRYING_ROLL_ENABLE`

### Requirement: Klipper main-loop health
Valve Oil's Box flows SHALL leave no timer registered once they end. Valve Oil's configuration SHALL warn when Klipper's timers pile up or its main loop stays saturated, SHALL report Klipper's recent load when an endstop sync fails, and SHALL log MCU commands that Klipper sends too late to take effect on time.

#### Scenario: Timers pile up or the main loop stays busy
- **WHEN** Klipper's timer count grows 50 or more past its count a minute after starting, or its main thread stays at least 45% busy for five minutes
- **THEN** the console and `klippy.log` say so, at most once an hour for each

#### Scenario: Many Box loads in one Klipper session
- **WHEN** a print runs hundreds of QIDI Box loads
- **THEN** Klipper's timer count stays near its count after starting

#### Scenario: Load-cell check still in use
- **WHEN** a Box load's load-cell check runs
- **THEN** its timer runs until the check ends, by the load cell feeling the filament or by its limits, and is then unregistered

#### Scenario: Endstop sync timeout
- **WHEN** a homing move fails with `Communication timeout during homing`, or a load-cell probe move fails with `WEIGHT sensor error`, QIDI's report of a failed endstop sync
- **THEN** the console and `klippy.log` name the MCUs involved, the MCUs whose sync timed out, and for each MCU the largest gap between its status reports by its own clock and by Klipper's receive time, along with Klipper's main-thread load and largest timer delay over the previous 10 seconds and the timer count
- **AND** the console also gives, for each MCU, the least time it had left before its timeout when Klipper read the report that renews it and whose report that was, the longest time a report took from the MCU to Klipper, and any retransmits, invalid bytes, or serial-port errors during the sync
- **AND** `klippy.log` lists each MCU's last status reports with their receive and send spacing, and how often Klipper's threads were preempted and the per-CPU serial and USB interrupt and softirq counts during the sync
- **AND** the error is otherwise unchanged

#### Scenario: The load cell ends a probe
- **WHEN** a load-cell probe move fails with `WEIGHT sensor error` because the THR reported that the load cell gave no usable reading
- **THEN** the console says so, and doesn't call it a failed endstop sync

#### Scenario: Passing endstop syncs
- **WHEN** homing or probing moves pass their endstop syncs
- **THEN** once none has run for 3 seconds, `klippy.log` gets one line for them with the sync count and, for each MCU, the least time it had left before its timeout, whose report renewed it, the longest report delay, and any link errors
- **AND** the console gets nothing

#### Scenario: Late MCU command
- **WHEN** Klipper sends an MCU a command whose format has a `clock` or `report_clock` parameter, through Klipper's Python command wrappers, and that clock is less than 5 ms ahead of the MCU's estimated time, or of the clock of an earlier command it is held behind, or 2^31 MCU ticks or more ahead, which the MCU's 32-bit clock reads as past
- **THEN** `klippy.log` gets a warning naming the MCU, the command, how many ms late or ahead it is, for one too far ahead how far the MCU's clock reaches, and the Python calls that sent it, at most once every 10 s for each MCU and command, with a count of the ones in between
- **AND** the command is sent unchanged, and commands without a clock parameter are not checked

### Requirement: MCU command stalls are reported
Valve Oil's configuration SHALL report an MCU that leaves Klipper's commands unacknowledged, which Klipper itself reports only when the MCU sends nothing at all.

#### Scenario: MCU stops taking commands
- **WHEN** an MCU leaves commands Klipper sent it unacknowledged for 3 seconds, by its serial counters read once a second
- **THEN** the console and `klippy.log` name the MCU, how long it has taken no commands, and whether it still sends data
- **AND** when it acknowledges commands again, or Klipper shuts down first, the console and `klippy.log` give how long it took none, from when, and how many bytes Klipper resent to it
- **AND** Diagnostics reports each such stall with its length

### Requirement: Lost MCU connections are recorded
Valve Oil's configuration SHALL name each MCU whose connection ends while Klipper runs, and SHALL record what a power cycle erases about it in `klippy.log` and in a log that outlives `klippy.log`'s rotation and that the support bundle holds. It SHALL NOT change when or how Klipper stops, and SHALL NOT stop Klipper when a detail can't be read.

#### Scenario: The mainboard and a Box drop off USB during a print
- **WHEN** the connections of `mcu` and `mcu_box1` end while the bed is heated
- **THEN** within about a second the console and `klippy.log` name both boards, say that Klipper's error can name something else, and ask for the support bundle before the printer is turned off
- **AND** both logs get each lost board's device and serial counters, the boards still connected, what the printer was doing, the USB devices, the hub ports' over-current counts, and the kernel's messages from 2 minutes before the loss on
- **AND** they get the USB devices, the kernel's new messages, and whether each lost board's device is back again 5 and 30 seconds later
- **AND** Diagnostics reports the loss with the boards' names

#### Scenario: Klipper restarts or disconnects
- **WHEN** Klipper closes its connections itself, as for a restart
- **THEN** no board is reported lost

### Requirement: Lossy MCU links are reported
Valve Oil's configuration SHALL report an MCU whose commands Klipper keeps resending after Klipper is ready, before the losses grow into a stall that stops a print, and SHALL keep a printer warning naming it until its link has gone an hour without a resend or Klipper restarts. It SHALL NOT pause or stop a print for it.

#### Scenario: Klipper keeps resending an MCU its commands
- **WHEN** Klipper's resends to one MCU, by its serial counters read once a second, come in 3 or more separate runs of readings within 10 minutes
- **THEN** the console and `klippy.log` name the MCU, how many runs the last 10 minutes held and how many Klipper has had since it started, and say to reseat the board's cable, loosening any screws that hold a plug and tightening them again once it's fully in, and, if it keeps happening, to replace the cable or contact QIDI support
- **AND** while the link stays that way, the report comes again at most once an hour
- **AND** Diagnostics reports each such report with the MCU and its count

#### Scenario: A lossy MCU stays warned about
- **WHEN** an MCU's link has been reported lossy
- **THEN** the printer warnings name the MCU and give the same advice at once, whether a print runs, is paused, or none runs
- **AND** the warning goes once an hour passes without a resend to that MCU, or when Klipper restarts

#### Scenario: Occasional resends or a stall
- **WHEN** an MCU's resends come in fewer than 3 runs in any 10 minutes, or all come during a reported command stall
- **THEN** no lossy link is reported and no printer warning is raised

### Requirement: Valve Oil's Klipper keeps about 2 s of steps queued
While the toolhead moves, Valve Oil's Klipper SHALL send the boards motor steps 1.95 to 2.2 s before they run, and SHALL plan moves up to 2.5 s ahead, or 5 s for a print file's, so a lone main-loop block shorter than 1.95 s leaves motion unbroken. Work a block leaves queued, such as an accelerometer's samples during a resonance test, holds the loop again afterwards and counts toward that time.

#### Scenario: Main-loop block during motion
- **WHEN** Klipper's main loop is held for less than 1.95 s while the toolhead moves on Valve Oil's Klipper, and nothing holds it for long in the seconds after
- **THEN** the boards run every step on time and no step underrun is reported

#### Scenario: Block during a resonance test
- **WHEN** Klipper's main loop is held for 1.5 s during a resonance test, and the accelerometer's queued samples hold it again for 0.2–0.6 s at a time afterwards
- **THEN** the boards can run out of steps, and the underrun is reported as for any other

#### Scenario: Accelerometer samples on Valve Oil's Klipper
- **WHEN** an accelerometer that sends three 16-bit axes per sample, such as an LIS2DW, streams samples on Valve Oil's Klipper
- **THEN** its samples wait outside Klipper's main loop until a batch is read and are decoded together, and every reader gets the values Klipper's own decoding gives
- **AND** Klipper makes each sample a Python value only for a reader that asks for them so, and a client of the `lis2dw/dump_lis2dw` API gets each batch as stock Klipper sends it
- **AND** where `vo_klippy.so` is missing or doesn't load, Klipper decodes them as before and says so in its log

#### Scenario: Resonance test moves on Valve Oil's Klipper
- **WHEN** a resonance test along X, Y, or a direction between them runs on Valve Oil's Klipper, and printer.cfg's `max_accel` allows the test's acceleration
- **THEN** `vo_klippy.so` makes the test's sequence, the same values Klipper's and Shake&Tune's generators give, plans the test's moves, and queues them for the boards in place of Klipper's lookahead, with the motion stock Klipper's moves give, and the console and the X/Y step-loss monitor see each whole hertz at the print time stock gives
- **AND** a test that would leave the axis limits, counting the distance a stop during it could take, is refused before the toolhead moves
- **AND** where Klipper falls so far behind that the boards would run out of the test's steps, the toolhead decelerates to a stop at the test's acceleration, and the test ends with an error saying Klipper fell behind, once the acceleration limits and input shaper are put back
- **AND** without the library, for a test with a Z component, or where printer.cfg's `max_accel` would lower the test's acceleration, the test runs through Klipper's moves as before

#### Scenario: Catching up after a block
- **WHEN** Klipper's main loop was held while the toolhead moves on Valve Oil's Klipper, or the toolhead starts moving after it was still, and steps are now less than 1.7 s ahead of the boards
- **THEN** Klipper's next step generation sends steps up to 2.2 s ahead, or to the end of the planned moves if sooner, instead of a quarter second at a time
- **AND** when steps are less than 0.7 s ahead, it sends the steps up to 0.7 s ahead to the boards before it generates the rest

#### Scenario: Pause or cancel during a print
- **WHEN** a print file's print is paused, also for a runout, or cancelled
- **THEN** the toolhead stops about 2.3 s later, also inside a long line, and moves Klipper had planned past that don't run
- **AND** a resumed print goes on from there with every move of the file made once, and each macro in the file runs once
- **AND** within 5 s after a macro in the file that changes how it moves, a cancelled part, or a speed or flow change, the stop can take up to 5 s

#### Scenario: Pause as the file ends
- **WHEN** a print is paused after Klipper has read the last of its file
- **THEN** every move of the file still runs

#### Scenario: Z offset change during a print
- **WHEN** an operator changes the Z offset with a move while a file prints
- **THEN** the toolhead reaches the new height about 2.3 s later, spread over moves it makes anyway, without stopping or changing their speed
- **AND** a pause and resume right after it keeps the new offset

#### Scenario: Fan, light, or pin change during a print
- **WHEN** an operator changes a fan, a light, or an output pin while a file prints
- **THEN** it changes at once, and the file's own changes still come with the moves they're at
- **AND** it is set to the operator's value again after the changes Klipper had read already

#### Scenario: Speed or flow change during a print
- **WHEN** the speed or flow of a print is changed
- **THEN** the change takes effect after the moves already planned, up to 5 s of them

#### Scenario: Short lines the acceleration keeps slow
- **WHEN** a print file on Valve Oil's Klipper has many short lines that the acceleration keeps well below their commanded speed, such as infill of 0.4 mm lines at F27000
- **THEN** the toolhead keeps moving through them while Klipper has read moves past the planned ones, and stops at the end of the planned moves only when it hasn't

### Requirement: A print doesn't stop because its file is slow to read
Where a print file's moves take longer to read than to print, Valve Oil's Klipper SHALL slow the shortest extruding moves to the speed it reads them at as its planned moves run low, and SHALL NOT leave the toolhead standing until it has caught up while it can read on. Slowing and stops SHALL be reported.

#### Scenario: Fuzzy skin at a fine resolution
- **WHEN** a file's walls are made of moves a few hundredths of a millimeter long, with a pressure advance change every few of them
- **THEN** the toolhead keeps moving through them, at the sliced speed where Klipper keeps up and slower where it doesn't

#### Scenario: Print slowed down
- **WHEN** Klipper slows a print so that it can keep up
- **THEN** the console says so once in the print, Tune in Valve Oil UI and on the VO screen says so while it lasts, and `klippy.log` has the print's totals at its end

#### Scenario: Toolhead stopped anyway
- **WHEN** the toolhead runs out of moves while the file is still being read, as when Klipper is held for longer than the planned moves last
- **THEN** `klippy.log` says for how long, at what height, and where in the file, the console says so at most once a minute, and Diagnostics and the support bundle list it with what to do

### Requirement: Waits for the toolhead end with its moves
A wait for the toolhead's queued moves, such as `M400`, SHALL end within 5 ms after the last of them on Valve Oil's Klipper while its main loop is free, and SHALL NOT end before it.

#### Scenario: M400 after moves
- **WHEN** a macro or the print file runs `M400` while moves are queued
- **THEN** the next command runs once the toolhead has stopped, without a further wait

### Requirement: Long main-loop blocks are logged
Valve Oil's configuration SHALL log each block of Klipper's main loop by one task lasting 0.4 s or more, with its length and the calls the main thread was running during it.

#### Scenario: A long block
- **WHEN** Klipper's main loop is held by one task for 0.4 s or more
- **THEN** `klippy.log` gives the block's length and the three call stacks sampled most often during it, each with its share of the samples, innermost call first
- **AND** a block within 10 s of the last report is not reported itself and is counted in the next report

### Requirement: Step underruns are reported
On Valve Oil's Klipper, Valve Oil's configuration SHALL say in `klippy.log` and the console when the boards run out of steps while the toolhead has moves to make, and SHALL raise no printer warning for it.

#### Scenario: Block longer than the step lead during motion
- **WHEN** Klipper's main loop is held longer than the steps already sent while the toolhead moves, so steps are generated after their time has passed
- **THEN** `klippy.log` and the console say the boards ran out of steps, how late the first late steps were in milliseconds, and which of X, Y, Z, and the extruder were moving then
- **AND** an underrun within 10 s of the last report is not reported itself and is counted in the next report

#### Scenario: Motion after the toolhead was still
- **WHEN** the toolhead starts moving after it was still, or after the main loop was held while it was still
- **THEN** no underrun is reported

### Requirement: Macros read cheap printer facts
Valve Oil's macros SHALL NOT read `printer.configfile`, `printer.gcode`, `printer.multi_color_controller`, or `printer.box_extras`, whose whole status Klipper copies on its main loop. They SHALL read Box availability, whether `T_MANAGER` is registered, the loaded slot, and the configured `max_accel` from `vo_macro_status`, which SHALL report the values those objects gave.

#### Scenario: Filament change with a USB Box
- **WHEN** a print's filament change and its temperature wait run
- **THEN** the macros reach the same branches as before without copying the Box or configuration status

#### Scenario: No USB Box
- **WHEN** no `box_extras` exists, whether or not an RS-485 Box is connected
- **THEN** no Box is available, and without `multi_color_controller` the loaded slot is empty

### Requirement: Light status copies
Valve Oil's configuration SHALL copy each printer object's status a macro reads without `copy.deepcopy` when it holds only plain dicts, lists, tuples, and values, and SHALL leave anything else to `copy.deepcopy`.

#### Scenario: Macro reads a printer object
- **WHEN** a stock or Valve Oil macro reads an object such as `printer.configfile` or `printer.toolhead`
- **THEN** it receives the same values and types as with Klipper's deep copy, and changing them does not change the object

### Requirement: Upstream Klipper fixes
Valve Oil's Klipper SHALL carry upstream Klipper's fixes for homing endstop sync timing, MCU restart shutdowns, command waits on lost MCUs, TMC enable order, heater main-loop and stale-temperature checks, and concurrent timer runs.

#### Scenario: Lost MCU
- **WHEN** Klipper declares communication with an MCU lost while a command waits for that MCU's acknowledgement
- **THEN** the waiting command and later ones fail with `No communication with MCU` as a G-code error

#### Scenario: Main loop stops
- **WHEN** Klipper's main loop stops for 5 s while a heater's readings keep arriving
- **THEN** that heater's output is set to 0

#### Scenario: Timer rescheduled while its run is paused
- **WHEN** a timer's callback pauses and another task calls `update_timer` for it
- **THEN** the callback is not started again until the paused run returns

### Requirement: Fan and pin requests stay within their MCU's reach
Valve Oil's Klipper SHALL queue `M106`, `M107`, `SET_FAN_SPEED`, and `SET_PIN` requests in upstream Klipper's G-code request queue and send each no earlier than 3 s before it takes effect.

#### Scenario: Fan or pin request after a long move
- **WHEN** `M106`, `M107`, `SET_FAN_SPEED`, or `SET_PIN` follows a move that ends more than 3 s ahead of the MCU
- **THEN** its MCU command is sent no earlier than 3 s before the move ends, for the move's end
- **AND** requests for the same time collapse to the last, and a request that changes nothing sends nothing

#### Scenario: Shutdown with requests queued
- **WHEN** Klipper shuts down while fan or pin requests are queued
- **THEN** they are dropped unsent

### Requirement: Early stepper enables stay schedulable
Valve Oil's Klipper SHALL schedule a stepper's enable when QIDI's does, `ENABLE_DELAY_TIME` before its first step, which is 0 on the Plus 5 and Q2, but no earlier than 20 ms after the later of the stepper MCU's estimated time and the enable pin's previous change, and no later than the first step. The enable callbacks, the pin, and QIDI's `ENABLE delay` log line SHALL use that same time.

#### Scenario: First X/Y homing move after a disable
- **WHEN** X and Y are disabled for homing and the first homing move starts less than `ENABLE_DELAY_TIME` plus 20 ms ahead of the MCU
- **THEN** each enable is scheduled 20 ms ahead of the MCU, before the move starts, instead of in the past

#### Scenario: Enough lead
- **WHEN** the time `ENABLE_DELAY_TIME` before the first step is at least 20 ms ahead of the MCU and of the pin's previous change
- **THEN** the enable is scheduled at that time, as in QIDI's code

#### Scenario: Disable still pending on the pin
- **WHEN** the enable pin's disable is scheduled later than QIDI's enable time
- **THEN** the enable is scheduled 20 ms after that disable, unless the first step comes sooner

#### Scenario: Shared or absent enable pin
- **WHEN** a stepper has no enable pin, or shares one another stepper already enabled
- **THEN** it is marked enabled and its callbacks receive the same scheduled time, and no pin change is sent

### Requirement: Cheaper status updates
Valve Oil's Klipper SHALL send each subscriber the updates QIDI's once-a-second status pass would, while skipping objects whose status is the same object as in the previous pass and comparing `multi_color_controller` values natively before QIDI's nested comparison. When it can import `msgspec`, it SHALL encode what it sends Moonraker with `msgspec`.

#### Scenario: Subscriber updates
- **WHEN** Moonraker is subscribed and printer objects change between passes
- **THEN** each update carries only the changed fields, and only the changed nested values of `multi_color_controller`, as with the vendor pass

#### Scenario: Data msgspec cannot encode
- **WHEN** an update holds data `msgspec` rejects, such as a dict key that is not a string
- **THEN** that update is encoded with `json` as the vendor send does, and Klipper keeps running

### Requirement: Extended parameters parsed cheaply
Klipper SHALL parse an extended command's parameters without Python's `shlex` when its parameter text holds no quote, backslash, `#`, or `;`, giving the parameters `shlex` gives, and SHALL parse a command a wrapper passes on only once.

#### Scenario: Plain parameters
- **WHEN** a macro sends `SET_FAN_SPEED FAN=cooling_fan SPEED=0.5`
- **THEN** the command gets the same parameters as with `shlex`

#### Scenario: Quoted or commented parameters
- **WHEN** a command's parameter text holds a quote, backslash, `#`, or `;`
- **THEN** it is parsed with `shlex` as before, including its errors

### Requirement: Blank script lines skipped
Klipper SHALL skip blank lines from macros and scripts while the printer is ready, with the result its default handler gives them today. It SHALL skip comment lines the same way, logging each at debug level as its default handler does.

#### Scenario: Macro with blank lines
- **WHEN** a macro renders blank lines between its commands while the printer is ready
- **THEN** its commands run as before and the blank lines produce no reply or error

#### Scenario: Blank line while Klipper is not ready
- **WHEN** a blank line arrives while the printer is not ready, or from a source that needs an acknowledgement
- **THEN** it is handled as before

#### Scenario: Comment lines in a print file
- **WHEN** a print file or macro sends a line starting with `;` to Valve Oil's Klipper while the printer is ready
- **THEN** the line produces no reply or error, as before, and is logged at debug level
- **AND** from the console, which needs an acknowledgement, or while the printer is not ready, it is handled as before

### Requirement: Speed-only moves
A `G1` or `G0` with `F` and no axis word SHALL set the G-code speed without queuing a move when the toolhead is where G-code last moved it. When something else has moved the toolhead since, when G-code's position has been read back from the move transforms since, or once a part of the print has been cancelled, it SHALL move as before.

#### Scenario: Speed change in a print
- **WHEN** a print sends `G1 F3000` between moves
- **THEN** the next move runs at that speed, and no move is queued for the `G1 F3000` itself

#### Scenario: Toolhead moved outside G-code
- **WHEN** a module moved the toolhead without updating G-code's position and the next line is `G1 F3000`
- **THEN** the toolhead moves back to G-code's position, as before

#### Scenario: Cancelled part
- **WHEN** a part of the print has been cancelled and `G1 F3000` follows `EXCLUDE_OBJECT_END`
- **THEN** the travels and retracts around the cancelled part are the same as before

### Requirement: Arcs follow the curve
Valve Oil's Klipper SHALL turn a `G2` or `G3` arc into straight moves that stay within 0.0125 mm of the arc at any radius and are no longer than `resolution` in `[gcode_arcs]`, and SHALL spread the arc's extrusion and its travel along the third axis evenly over them. It SHALL use no more moves than those two limits need, beyond four in a full circle. An arc SHALL never shut Klipper down.

#### Scenario: Small arc
- **WHEN** a print sends a full circle of 1 mm radius
- **THEN** the toolhead stays within 0.0125 mm of the circle and extrudes what its `E` asks for

#### Scenario: Large arc
- **WHEN** a print sends an arc of more than 10 mm radius with the stock `resolution` of 1 mm
- **THEN** its moves are at most 1 mm long, as on stock, so it prints as fast as on stock

#### Scenario: Arc back to its start
- **WHEN** an arc ends where it starts, as a spiral lift or a nozzle wipe does
- **THEN** the toolhead makes one full circle in the arc's direction, wherever on the bed it is

#### Scenario: Arc that turns by nothing
- **WHEN** an arc's end differs from its start but lies in the same direction from its center
- **THEN** the toolhead moves straight to the end, and the print carries on

### Requirement: Part-fan commands skip the macro
When Valve Oil's `M106` and `M107` macros are the ones installed, unchanged, Valve Oil's configuration SHALL run a part-fan `M106` (no `P` or `P0`, with a numeric `S`) and a plain `M107` without rendering the macros, with the same fan speed, cancel-cooldown state, and console output as the macros. Every other `M106` or `M107` SHALL run the macro.

#### Scenario: Slicer part-fan commands
- **WHEN** a print sends `M106 S<n>` and `M107` for the part fan
- **THEN** the part fan is set as the macro would set it, and no macro is rendered

#### Scenario: Other fans and unusual parameters
- **WHEN** `M106` names `P2`, `P3`, or `P4`, has no `S`, or has an `S` that is not a number
- **THEN** the `M106` macro runs, including the exhaust guard and its warnings

#### Scenario: Operator's own macro
- **WHEN** the installed `M106` or `M107` macro differs from Valve Oil's
- **THEN** every `M106` and `M107` runs that macro, and `klippy.log` says the fast path is off and why

### Requirement: Quiet per-layer commands
`SET_PRESSURE_ADVANCE` SHALL apply every call but write its `klippy.log` line and console reply only when it changes the pressure advance or smoothing time, or is sent with neither. Of the changes a print file makes, only the first SHALL be written. A disabled timelapse SHALL NOT post a console message for each frame unless an operator turned its verbose setting on.

#### Scenario: Slicer repeats the same pressure advance each layer
- **WHEN** a print sends `SET_PRESSURE_ADVANCE ADVANCE=0.034` at every layer with an unchanged value
- **THEN** only the first changes the log and console

#### Scenario: Adaptive pressure advance
- **WHEN** a print file changes the pressure advance thousands of times, as OrcaSlicer's adaptive pressure advance does
- **THEN** each change applies, only the first shows in the log and console, and a new log file starts with the latest value

#### Scenario: Operator asks for the values
- **WHEN** an operator sends `SET_PRESSURE_ADVANCE` with no parameters
- **THEN** the console shows the current values

#### Scenario: Timelapse off
- **WHEN** a print runs `TIMELAPSE_TAKE_FRAME` at each layer with timelapse disabled and verbose not turned on by the operator
- **THEN** the console gets no timelapse message

### Requirement: The print file shares the main loop
On Valve Oil's Klipper, the print file's reader SHALL let Klipper's due timers and requests run once it has run lines for 25 ms since it last did, as well as at each read of the file, and the print SHALL make the same moves and steps at the same times.

#### Scenario: Restart after a standstill
- **WHEN** the toolhead primes its moves after an `M400`, a dwell, a heater wait or a tool change, and the reader runs lines without the toolhead pausing it
- **THEN** heaters, MCU traffic and Moonraker requests run at least every 25 ms plus one line, instead of once per 8 KB of the file

#### Scenario: Same print
- **WHEN** a print file runs through Valve Oil's Klipper in batch mode
- **THEN** every planned move and every step sent to the boards is the same as without the timed yield

### Requirement: Valve Oil's Klipper keeps Klipper's timer order
On Valve Oil's Klipper, the reactor SHALL run the timers due at each wake in the order they were registered, each at most once a wake and judged by its due time when its turn comes, and SHALL wake at the times Klipper's scan of every timer would, however it stores the timers.

#### Scenario: A timer yields until now
- **WHEN** a timer's callback pauses until now, as the toolhead does when it may be falling behind and the print file's reader does every 25 ms
- **THEN** every other timer already due runs before the callback carries on

#### Scenario: A callback changes timers
- **WHEN** a timer's callback reschedules, registers, or unregisters timers
- **THEN** a timer registered after it runs in the same wake if it is due by its turn, and one registered before it, or during the wake, waits for the next wake

#### Scenario: Same print
- **WHEN** a print file runs through Valve Oil's Klipper in batch mode on a fixed clock
- **THEN** every timer runs in the same order and at the same times, and every planned move and step is the same, as with Klipper's scan

### Requirement: Background actions wait for what the printer is doing
A Valve Oil timer, delayed command, or event handler that moves, heats, sets a fan, or acts on a print SHALL check the printer's state when it runs, not when it was scheduled. It SHALL leave a print, a probe, a home, and another flow's motors alone, except the listed safety stops.

#### Scenario: Background work comes due during homing or probing
- **WHEN** a background action comes due while the printer homes or probes
- **THEN** it doesn't move the toolhead or a motor the probe uses, and Klipper doesn't shut down

#### Scenario: Background work comes due during a print
- **WHEN** a background action comes due while a print is running, paused, or ending, or during a Box flow
- **THEN** it doesn't start, pause, resume, or end the print, or move what the print or flow is using, except the step-loss monitor's stops, the pause timeout's cancel, the Box feed's pause for a tangled spool or a buffer that never asks, the continue from another slot after a tangle where the operator set it to, and `box_spool_roll` turning empty slots on their own queue

#### Scenario: Between prints and after a restart
- **WHEN** a background action comes due after a print ends with the part on the bed, or after Klipper restarts with a print paused
- **THEN** it doesn't home or probe Z, and a resume starts at the print's height with filament at the toolhead

### Requirement: No probe without its library
On a printer whose probe is the load cell, Valve Oil's Klipper SHALL refuse to start when its Rust library can't be loaded or lacks a function, since nothing else in it reads the load cell, checks a touch or stops one.

#### Scenario: The library is missing
- **WHEN** Klipper starts with `[probe_air]` in its config and `vo_klippy.so` is missing, damaged or older than the tree
- **THEN** Klipper stops with an error that names the library and says to run Valve Oil's installer again
- **AND** no home, probe or heater runs
