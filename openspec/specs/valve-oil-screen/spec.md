# valve-oil-screen Specification

## Purpose

The VO screen is Valve Oil's touchscreen app. This capability covers the operator's choice between it and QIDI's app, keeping the screen from going blank, how the VO screen looks and performs, and what it shows and controls.

## Requirements

### Requirement: The VO screen's brightness and sleep are set from either UI
VO UI and the VO screen SHALL each set the VO screen's brightness (50% to 100%), its standby time (never, 5, 10, or 30 minutes), whether it may sleep during prints (default off), its screensaver, and whether sleeping turns off the case light (default on), kept on the printer, so a change made on either SHALL show on the other and SHALL hold across restarts, updates, and a reset of VO UI's preferences. A stored value out of range SHALL be used as the nearest allowed brightness, or as the clock.

#### Scenario: Brightness set in VO UI
- **WHEN** an operator changes the VO screen's brightness in VO UI
- **THEN** the VO screen's backlight changes to it, and the VO screen's own setting shows the new value

#### Scenario: Sleep set on the touchscreen
- **WHEN** an operator chooses a sleep time on the VO screen
- **THEN** VO UI shows that sleep time, and the VO screen shows its screensaver after that long without a touch between prints

#### Scenario: Screensaver set in VO UI
- **WHEN** an operator chooses Rain in VO UI
- **THEN** the VO screen's Settings shows Rain, and the VO screen shows Rain the next time it sleeps

#### Scenario: Preferences reset
- **WHEN** an operator resets VO UI's preferences in a browser
- **THEN** the VO screen's brightness, sleep time, and screensaver stay as they were

### Requirement: One touchscreen app at a time, chosen by the operator
While Valve Oil is installed, exactly one of QIDI's app and the VO screen SHALL run on the touchscreen, the one the operator chose. The operator SHALL be able to change the choice from the VO screen and from VO UI, and from nowhere else, and the choice SHALL hold across reboots, updates, QIDI firmware updates, and power cuts, except that where the VO screen is not offered an install or update SHALL record QIDI's app. The VO screen SHALL be offered on an 800x480 or 480x272 touchscreen.

#### Scenario: Installed
- **WHEN** an install finishes without the operator keeping QIDI's app at the install prompt or with `--keep-stock-screen`, and the printer reboots
- **THEN** the touchscreen shows the VO screen, QIDI's app is on the printer but not running, and VO UI shows the VO screen as chosen

#### Scenario: A touchscreen of another size
- **WHEN** an install or update finds a touchscreen that is neither 800x480 nor 480x272
- **THEN** the VO screen is not asked about or installed, QIDI's app is recorded as chosen and stays on the touchscreen, the run says so when the VO screen was chosen or asked for, and a switch to the VO screen is refused with that reason

#### Scenario: Updated from a version without the VO screen
- **WHEN** a printer with no touchscreen app on record updates to a release with the VO screen, over SSH, with `--yes`, from Update now, or as an automatic update, without `--keep-stock-screen`
- **THEN** the VO screen is recorded as chosen without asking and takes the touchscreen when the update ends, never while a print is running, paused, or starting, and it falls back to QIDI's app like any other VO screen that can't run

#### Scenario: Switched from either UI
- **WHEN** an operator switches the touchscreen from the VO screen or from VO UI while no print is running
- **THEN** the other app takes the touchscreen, only it runs, and it is still the app on the screen after a reboot, a Valve Oil update, an automatic update, and a QIDI firmware update

#### Scenario: Switch refused during a print
- **WHEN** an operator asks to switch while a print is running, paused, or starting, or while an install, update, or QIDI firmware update is in progress
- **THEN** the switch is refused with the reason, and the app on the screen keeps running

#### Scenario: The app that isn't chosen is started
- **WHEN** something starts or restarts the app that isn't chosen, such as Fluidd's service control or a QIDI firmware update
- **THEN** that app does not start, and the chosen app keeps running on the touchscreen

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled from SSH, VO UI, or the VO screen
- **THEN** QIDI's app takes the touchscreen once the uninstall has finished its other work, and no VO screen service remains

### Requirement: The touchscreen is never left blank
When the VO screen is chosen but can't run, QIDI's app SHALL take the touchscreen and VO UI SHALL say that the VO screen failed and why; the next boot SHALL try the VO screen again. While Valve Oil updates QIDI firmware or flashes a board, the update's progress screen SHALL own the touchscreen, and the chosen app SHALL return when it finishes.

#### Scenario: The VO screen keeps failing
- **WHEN** the VO screen is chosen and fails to start repeatedly, or doesn't support the printer's panel
- **THEN** QIDI's app runs on the touchscreen, the choice stays on the VO screen, and VO UI shows the failure with the VO screen's last error

#### Scenario: Firmware work
- **WHEN** Valve Oil installs a QIDI firmware update or flashes a board while the VO screen is on the touchscreen
- **THEN** the VO screen stops before the progress screen is drawn, takes no touches meanwhile, and starts again when the work ends

### Requirement: Printer functions outside the screen keep working
With the VO screen on the touchscreen, the functions QIDI's app performs for the printer besides drawing the screen SHALL keep working.

#### Scenario: QIDI Box is connected
- **WHEN** an operator connects a QIDI Box to a printer with the VO screen on the touchscreen
- **THEN** the Box becomes usable as it would on a printer with QIDI's app on the screen

### Requirement: The VO screen offers what VO UI offers, for the printer it is on
The VO screen SHALL read and control the printer only through what VO UI uses, SHALL offer a heater, fan, or tool only when the printer reports having it, and SHALL apply the same guards and confirmations as VO UI. It SHALL keep no printer state that VO UI can't see, and a change made on either SHALL show on the other.

#### Scenario: A printer without a chamber heater
- **WHEN** the VO screen runs on a printer whose Klipper reports no chamber heater or no auxiliary fan
- **THEN** the VO screen offers no chamber or auxiliary fan control anywhere, including in presets and the print start

#### Scenario: Moves while printing
- **WHEN** an operator tries to jog, home, turn the motors off, or save Klipper's configuration from the VO screen while a print is running or paused
- **THEN** the VO screen refuses, as VO UI does

#### Scenario: Presets
- **WHEN** an operator applies a temperature preset made in VO UI from the VO screen
- **THEN** the printer gets the same commands as when the preset is applied from VO UI

### Requirement: System actions go through Valve Oil's status service
The VO screen SHALL offer Valve Oil updates, update checks, uninstall, the touchscreen switch, Wi-Fi, and the USB installer only through status-service actions, with VO UI's refusals and progress. The VO screen SHALL run no system commands itself and SHALL NOT run as root. Settings SHALL stop asking the status service for Valve Oil's status once the VO screen has gone its sleep time without a touch, whether it slept or a print kept it lit, and SHALL ask again at the next touch.

#### Scenario: Update from the VO screen
- **WHEN** an operator starts a Valve Oil update from the VO screen
- **THEN** the update runs as it would from VO UI, and both show its progress and result

#### Scenario: USB install from the VO screen
- **WHEN** an operator starts the USB installer from the VO screen
- **THEN** the status service starts it, and VO UI shows the install's progress and result as for an install started from QIDI's offline update

#### Scenario: Settings left open through a print
- **WHEN** Settings is left open during a print and nobody touches the VO screen for longer than its sleep time
- **THEN** the VO screen stops asking the status service for Valve Oil's status until the next touch, which asks at once

### Requirement: Prints run from the touchscreen
The VO screen SHALL list print files with their time and filaments, start a chosen file, and show a running print's progress, time left, and feeding slot. It SHALL pause, resume, and tune a print, and SHALL cancel one only after a deliberate confirmation. During a print start it SHALL show the start's stages by name with the current one marked, whichever UI started the print.

#### Scenario: Print started from the touchscreen
- **WHEN** an operator starts a file from the VO screen
- **THEN** the print starts as it would from VO UI, and the screen shows the start's stages and then the print's progress

#### Scenario: Accidental cancel
- **WHEN** an operator touches Cancel during a print without confirming
- **THEN** the print continues

#### Scenario: Emergency stop only during a print
- **WHEN** no print is running or paused
- **THEN** the top bar offers no emergency stop, so a stray touch between prints can't shut Klipper down

### Requirement: Print options on the touchscreen
Before starting a file, the VO screen SHALL offer the same one-print choices as VO UI's print dialog, through the same Klipper command. While printing, Tune SHALL set the heater targets, speed, flow, Z offset, and the fans the printer has, stepping the heater targets by 5°, with the keypad for any other target, and the Z offset by VO UI's steps. Where the print dialog offers the polar cooler, Tune and Control → Fans SHALL each offer a switch that turns it on or off at once with VO UI's command.

#### Scenario: Box slots or the external spool
- **WHEN** an operator starts a file from the VO screen with each filament matched to a Box slot or the external spool
- **THEN** the screen offers and saves each filament's source as VO UI's print dialog does, so an external spool choice lasts one print and leaves Use QIDI Box as it was, and shows VO UI's warning when the external spool is chosen with no filament detected at the toolhead, still allowing the start as VO UI does

#### Scenario: Mesh chosen for one print
- **WHEN** an operator picks a saved mesh on the VO screen and starts the print
- **THEN** the print uses that mesh and probes no other, and the next print started from VO UI or a slicer uses the printer's mesh setting

#### Scenario: Polar cooler switched during a print
- **WHEN** a polar cooler is marked attached and an operator touches Polar cooler on Tune or Control → Fans during a print
- **THEN** the cooler turns on or off at once, the switch shows its new state on both pages, and VO UI's Fans and lights card shows the same

#### Scenario: No polar cooler attached
- **WHEN** the printer has no polar cooler pin, or Polar cooler attached is off
- **THEN** neither Tune nor Control → Fans shows a polar cooler switch

### Requirement: Continue from another slot after a runout
When a print pauses because a Box slot ran out, the VO screen SHALL offer the same continue choices as VO UI, through the same Klipper command.

#### Scenario: Operator picks another slot
- **WHEN** an operator continues a paused print from another slot
- **THEN** the print resumes feeding from that slot, and VO UI shows that slot as the one feeding

### Requirement: Moving and homing on the touchscreen
The VO screen SHALL home X, Y, and Z each on their own and all together, and SHALL move an axis that isn't homed only after the operator turns on VO UI's move without homing. Its Z controls SHALL call moving the bed toward the nozzle up and away from it down, and SHALL send Z all the way up and all the way down in one touch each, within the printer's limits.

#### Scenario: Home Z before X and Y
- **WHEN** an operator touches Home Z while X or Y is not homed
- **THEN** the printer homes X and Y first, then Z

#### Scenario: Moving an axis that isn't homed
- **WHEN** an operator turns on No homing on the VO screen while an axis isn't homed, and accepts its warning unless Fluidd's FORCE_MOVE warning is off
- **THEN** the unhomed axes jog with no limits and the motors turn off after each such move, as from VO UI, until every axis is homed, a print starts, or the operator leaves Move

### Requirement: Extruding and retracting on the touchscreen
Control's Move tab SHALL offer VO UI's Extrude section: the nozzle's temperature, Retract, VO UI's lengths, Extrude, and the speed. Retract and Extrude SHALL send VO UI's extrude command for the chosen length and speed, and SHALL be disabled while a print runs, while Klipper reports the extruder can't extrude, and while the speed isn't above zero. They SHALL offer no tool and SHALL run the extruder whatever feeds the nozzle.

#### Scenario: Extrude with a hot nozzle
- **WHEN** the nozzle is hot enough to extrude, no print is running, and an operator chooses 25 mm and touches Extrude
- **THEN** the printer gets the same command as from VO UI's Extrude with 25 mm at the same speed, and pushes 25 mm through the nozzle

#### Scenario: Cold nozzle
- **WHEN** Klipper reports the extruder can't extrude
- **THEN** Retract and Extrude are disabled, and the column says to heat the nozzle to the printer's minimum extrude temperature, as VO UI does

#### Scenario: Paused print
- **WHEN** a print is paused with the nozzle hot and an operator touches Extrude
- **THEN** the filament is pushed through as between prints, as from VO UI

#### Scenario: Box slot or external spool loaded
- **WHEN** a Box slot's filament or the external spool's filament is at the toolhead, or nothing is, and an operator touches Retract or Extrude
- **THEN** the extruder runs the chosen length, and the VO screen asks for no tool and sends no Box command

### Requirement: QIDI Box slots on the touchscreen
The VO screen SHALL show each QIDI Box slot's filament, color, and state as VO UI shows them, and SHALL let an operator set a slot's filament, write it to the spool's tag, and load, unload, or eject a slot. It SHALL show only the slot actions VO UI's Box card shows for where the slot's filament is. The materials and brands it offers SHALL be the lists edited in VO UI, offered as VO UI's filament dialog offers them, with its Same as, In use, and named colors.

#### Scenario: Slot changed on the touchscreen
- **WHEN** an operator sets a slot's filament from the VO screen
- **THEN** VO UI shows the same filament for that slot

#### Scenario: Tag written on the touchscreen
- **WHEN** an operator writes a slot's spool tag from the VO screen
- **THEN** the slot is set to the filament and color written, the printer gets the command VO UI sends for the write, and the VO screen shows how the write ended in VO UI's words

### Requirement: Klipper's stop reason on the touchscreen
When Klipper stops with an error, the VO screen SHALL show Klipper's own message and the action that restarts it.

#### Scenario: Klipper shuts down during a print
- **WHEN** Klipper shuts down with the VO screen on the touchscreen
- **THEN** the touchscreen shows the shutdown reason Klipper reported and offers a firmware restart

### Requirement: The VO screen yields to printing
The VO screen SHALL run with lower priority than the print-critical services, off the CPUs reserved for Klipper, and within a CPU limit. On every supported printer it SHALL use at most 1% of a core while the printer is idle and 2% while it prints, hold at most 10 MB resident, show a tap's result on the panel within 20 ms, and draw its first frame within 1 second of starting.

#### Scenario: Print with the VO screen on the touchscreen
- **WHEN** a print runs with the VO screen on the touchscreen
- **THEN** the VO screen's service stays within its CPU limit and off Klipper's CPUs, and uses at most 2% of a core

#### Scenario: Memory without a unit limit
- **WHEN** the VO screen runs on a supported printer, whose kernel has no memory cgroup controller to enforce a unit's memory limit
- **THEN** the VO screen holds itself to 10 MB resident, which measurement checks

#### Scenario: Tap during a print
- **WHEN** an operator taps a button on the VO screen during a print
- **THEN** the panel shows the result within 20 ms

### Requirement: The VO screen looks like VO UI
The VO screen SHALL use VO UI's dark theme: its colors, type, spacing, corner radii, and components, and the same layout for a thing both show. Each screen SHALL fit and stay readable and tappable on every supported printer's panel, including the smaller glass of the Plus 5 and Smart 5. Settings → Screen SHALL show Language as a full-width row below Brightness and scroll every lower control and warning into the 800×480 content viewport without leaving hidden controls tappable.

#### Scenario: The same thing in both UIs
- **WHEN** an operator looks at a Box slot, a heater, or the print card on the VO screen and in VO UI
- **THEN** both show it with the same colors, type, and layout

#### Scenario: Smaller glass
- **WHEN** the VO screen runs on a Smart 5
- **THEN** every screen fits its panel, its text is readable, and its buttons are large enough to tap with a finger

#### Scenario: Language row and lower Screen settings
- **WHEN** an operator opens Settings → Screen on the 800×480 panel
- **THEN** Language is a full-width row below Brightness, and a drag reveals every lower Screen setting, warning, printer-name control, and accent swatch without exposing touch targets outside the visible content area

#### Scenario: Russian action and status labels fit their controls
- **WHEN** Russian is selected on Box, movement, idle, printing, paused, resuming, finished or object-exclusion screens
- **THEN** tag-reading, all-axis homing, repeat-print and resume controls keep their complete labels and icons inside their bounds with readable spacing, object statuses do not overlap exclusion controls, and main and auxiliary fan readings remain inside their tile without truncation or smaller type
- **AND** homing is named «Базирование», distinct from navigation «Главная», while commands, enabled states and confirmation behavior remain unchanged

### Requirement: The printer's identity on the VO screen
The VO screen SHALL show the printer's name, accent color, and icon as VO UI sets them: the name in the top bar, the icon at the top of the navigation rail in place of Valve Oil's oil can, and the accent wherever VO UI uses its accent. The operator SHALL be able to change the printer's name and choose its accent from VO UI's palette on the VO screen, and SHALL change the icon only in VO UI. A change made on either SHALL show on the other.

#### Scenario: Accent chosen on the touchscreen
- **WHEN** an operator chooses an accent color in the VO screen's Settings
- **THEN** the VO screen and VO UI both use that accent

#### Scenario: Icon set in VO UI
- **WHEN** an operator sets the printer's icon in VO UI
- **THEN** the VO screen shows that icon at the top of its rail and offers no control to change it

### Requirement: Standby
After the idle time the operator sets, while Klipper is ready and Moonraker is connected, the VO screen SHALL show the operator's screensaver between prints, and while a print runs when sleeping during prints is enabled. A paused print SHALL wake it. Off SHALL turn the backlight off, and a screensaver with nothing to show SHALL show the clock. A touch SHALL wake the VO screen at the operator's brightness without acting on what was under the finger.

#### Scenario: Idle printer
- **WHEN** no print is running, paused, or starting and nobody touches the screen for the set idle time
- **THEN** the VO screen shows the operator's screensaver

#### Scenario: Long print with sleep disabled
- **WHEN** sleeping during prints is off and a print runs longer than the set idle time without a touch
- **THEN** the VO screen keeps showing the print

#### Scenario: Long print with sleep enabled
- **WHEN** sleeping during prints is on and a print runs longer than the set idle time without a touch
- **THEN** the VO screen shows its screensaver

#### Scenario: Paused print
- **WHEN** sleeping during prints is on and a print pauses while the VO screen sleeps
- **THEN** the VO screen wakes

#### Scenario: Clock
- **WHEN** the screensaver is Clock and the VO screen sleeps
- **THEN** it shows the clock, the printer's name and icon, and the heater temperatures

#### Scenario: Off
- **WHEN** the screensaver is Off and the VO screen sleeps
- **THEN** the backlight turns off, and a touch turns it back on at the operator's brightness

#### Scenario: A print with a timelapse
- **WHEN** the Gallery shows a finished print whose timelapse saved a picture of its last frame
- **THEN** the Gallery shows that picture, and for a print without one, its slicer thumbnail

#### Scenario: Nothing to show yet
- **WHEN** the screensaver is Gallery on a printer with no finished print, or Spools on one without a Box
- **THEN** the VO screen shows the clock

#### Scenario: Stats from Moonraker's totals
- **WHEN** the screensaver is Stats on a printer with finished prints, and Moonraker reports its job totals as decimals such as `12.0`
- **THEN** the VO screen shows Stats with those totals rather than the clock

### Requirement: Case light on sleep
When case-light sleep is enabled and the case light is on, sleep SHALL turn `output_pin caselight` off with `SET_PIN`, not QIDI's `SMART_STATUS` or `ui:sleep` events, except during a print with timelapse enabled. A light sleep turned off SHALL come back on once Klipper is ready, even after a reconnect or a vo-services restart, when the VO screen wakes, a timelapse print starts, or case-light sleep is turned off. A light changed from elsewhere while the VO screen sleeps SHALL be left as set.

#### Scenario: Sleeping turns the case light off
- **WHEN** case-light sleep is on, the case light is on, and the VO screen sleeps between prints or during a print without timelapse
- **THEN** Valve Oil turns `output_pin caselight` off

#### Scenario: Long print with timelapse enabled
- **WHEN** sleeping during prints is on, timelapse is enabled, and a print runs longer than the set idle time without a touch
- **THEN** the VO screen shows its screensaver without turning `output_pin caselight` off

#### Scenario: Waking restores only a light sleep turned off
- **WHEN** the VO screen turned `output_pin caselight` off on sleep and a touch or a paused print wakes it
- **THEN** the VO screen restores `output_pin caselight` to its configured scale, whereas a light that was already off before sleep stays off

#### Scenario: Wake while Moonraker or Klipper is unavailable
- **WHEN** the VO screen wakes because Moonraker disconnected or Klipper stopped, or vo-services restarts, after sleep turned the case light off
- **THEN** the VO screen turns `output_pin caselight` back on once Moonraker is connected and Klipper is ready

#### Scenario: Case light changed elsewhere while asleep
- **WHEN** sleep turned the case light off and an operator turns it on, or on and off again, from VO UI while the VO screen sleeps
- **THEN** waking leaves the case light as the operator set it

### Requirement: Setting a target on the touchscreen
The VO screen's − and + SHALL step a heater's target through off, its lowest allowed target, every multiple of the step between, and its highest allowed target, and SHALL be disabled at off and at the highest target. The new target SHALL show on the panel at the tap, and a quick run of taps SHALL send one command. Touching the target SHALL open a keypad that accepts only the heater's allowed range or off.

#### Scenario: At the highest target
- **WHEN** a chamber heater's highest target is 68 °C and its target is 65 °C, and an operator touches + and then −
- **THEN** the target becomes 68 °C and then 65 °C

### Requirement: Preheat on the touchscreen
Between prints, the VO screen SHALL offer a preheat that starts from any of VO UI's temperature presets and lets the operator change each heater's target and the auxiliary fan's speed before heating, for the heaters and fans the printer has. A preset heated unchanged SHALL send the same commands as applying it from VO UI.

#### Scenario: Preset changed before heating
- **WHEN** an operator picks a preset, raises the nozzle's target, and heats
- **THEN** the printer heats to the preset's targets with the raised nozzle target

#### Scenario: Heaters already on
- **WHEN** any heater has a target between prints
- **THEN** Home offers Cool down in place of Preheat

### Requirement: Files, folders, and the USB drive on the touchscreen
The VO screen's Files SHALL list the gcodes root's files, its folders, and the USB drive's contents each on its own tab, SHALL offer the USB tab only while a drive is in, and SHALL return from a folder to the folder above it.

#### Scenario: Drive removed
- **WHEN** no USB drive is in the printer
- **THEN** Files offers no USB tab

### Requirement: Nothing stays lit in one place
Every screensaver but Off SHALL move or drift across the panel, so that no part of it stays in one place for more than a few minutes, and SHALL stay within the VO screen's CPU limits while it moves. Clock SHALL move its existing localized content diagonally with DVD-style reflections at the available area's edges, in steps of a few pixels at 4 frames per second, without increasing printer polling.

#### Scenario: Hours idle
- **WHEN** the clock shows for hours on an idle printer
- **THEN** its complete block moves diagonally at constant speed between edge reflections, remaining inside the screen padding rather than jumping once a minute

#### Scenario: A moving screensaver
- **WHEN** Logo, Rain, or Spools shows
- **THEN** only the parts that move are drawn again, once a second

#### Scenario: Clock within the idle budget
- **WHEN** the Clock screensaver shows on an idle printer
- **THEN** the VO screen uses under 1% of a CPU core, each frame redrawing only the pixels its text covers where it is and where it was

#### Scenario: Wake from the moving clock
- **WHEN** the operator touches the Clock screensaver
- **THEN** the screen wakes without activating the control beneath the touch, and the Clock animation deadline is removed

#### Scenario: Russian Clock and its preview
- **WHEN** Russian is selected and the Clock screensaver or its settings preview is rendered
- **THEN** heater labels and the wake hint are Russian while the printer name remains unchanged

### Requirement: Lights on the touchscreen
When the printer has `output_pin caselight` or `gcode_macro VO_LIGHT_EFFECT`, Control SHALL offer a Lights tab with live case-light control (`SET_PIN`), the case-light sleep toggle, and RGB effect controls (`VO_LIGHT_EFFECT`) matching VO UI's Light control—including an effect picker sub-page for Solid, Breathe, Flow, Rainbow, Comet, Spread, Flash, and Printer status.

#### Scenario: Picking an RGB effect on the touchscreen
- **WHEN** an operator opens Control → Lights, taps the RGB effect button, and selects Rainbow
- **THEN** the VO screen sends `VO_LIGHT_EFFECT EFFECT=rainbow` and returns to the Lights tab showing Rainbow

#### Scenario: Toggling case light and sleep behavior on the touchscreen
- **WHEN** an operator toggles the case light or its sleep setting on Control → Lights
- **THEN** the VO screen sends `SET_PIN PIN=caselight` for live control and saves `vo_screen.caselight_sleep` to Moonraker's database so VO UI reflects the same choice

### Requirement: The VO screen starts the USB installer
While the mounted USB drive holds a Valve Oil USB image for the printer, the VO screen's Settings → Updates SHALL show the drive's release beside the installed one and offer to start the USB installer from it, after a confirmation. It SHALL hide the offer while no such drive is in, and SHALL give the status service's reasons when the installer can't start, without stopping anything.

#### Scenario: Drive with a newer release
- **WHEN** a drive holding a newer Valve Oil release than the installed one is in an idle printer and the operator taps Install from USB drive and confirms
- **THEN** the VO screen stops and the USB installer's screens take the touchscreen, as when it starts from QIDI's offline update

#### Scenario: Drive with the installed release
- **WHEN** the drive holds the installed release
- **THEN** the offer is shown, and the installer offers Change settings, Install again, and Restore a backup, as it does from QIDI's offline update

#### Scenario: Drive with an older release
- **WHEN** the drive holds a release older than the installed one
- **THEN** the VO screen shows the drive's release and says it is older than the installed one, and doesn't start the installer

#### Scenario: Printer busy
- **WHEN** a print is running, paused, or starting, a heater has a target, or an install, update, update check, QIDI firmware update, or board recovery is unfinished
- **THEN** the installer doesn't start, the VO screen keeps running, and it shows each reason

#### Scenario: No Valve Oil image on the drive
- **WHEN** no drive is in, or the drive has no Valve Oil USB image for this printer
- **THEN** Settings → Updates shows no USB install offer

### Requirement: Load alert settings on the touchscreen
Settings → Printer on the VO screen SHALL offer the load alert's tune, with Play, and its RGB light on the printers where VO UI's Settings → Printer offers them, saved and played with VO UI's commands.

#### Scenario: Choosing a tune
- **WHEN** an operator picks Sonar for the load alert on the VO screen
- **THEN** the printer saves the same variable as from VO UI, and VO UI shows Sonar

### Requirement: Runout setting on the touchscreen
Settings → Printer on the VO screen SHALL offer `vo_box_runout_auto_continue` as a switch on the printers where VO UI's Settings → Printer offers it, saved with VO UI's command.

#### Scenario: Turning it on
- **WHEN** an operator turns on Continue after a runout on the VO screen
- **THEN** the printer saves the same variable as from VO UI, and VO UI shows it on

### Requirement: Timelapse settings on the touchscreen
While Moonraker has its timelapse component, Settings → Printer on the VO screen SHALL offer the timelapse settings VO UI's Settings → Timelapse offers, with the same rows under the same conditions and VO UI's steps and limits, each change saved at once. A setting the Moonraker configuration sets SHALL be shown and SHALL NOT be changeable.

#### Scenario: Timelapse turned on at the printer
- **WHEN** an operator turns the timelapse on in Settings → Printer → Timelapse on the VO screen
- **THEN** moonraker-timelapse saves it as from VO UI, and VO UI and Fluidd show it on

#### Scenario: A setting from moonraker.conf
- **WHEN** the printer's `moonraker.conf` sets the timelapse camera
- **THEN** the VO screen shows the camera with a note that the Moonraker configuration manages it, and offers no way to change it

### Requirement: Interface language on the VO screen
The VO screen SHALL offer English and Russian as its interface languages, default to English when no valid selection is stored, and retain the selection across restarts and updates. Russian SHALL cover all Valve Oil-owned screen, dialog, confirmation, setting, empty, waiting, error, and screensaver text while preserving user-provided names and filenames, protocol identifiers, and unknown external error text.

#### Scenario: Operator selects Russian
- **WHEN** an operator selects Russian in the VO screen settings
- **THEN** the selected screen and subsequent VO screen views render their Valve Oil-owned text in Russian

#### Scenario: Russian printer settings
- **WHEN** an operator opens Settings → Printer or Timelapse in Russian, including a loading or failed Timelapse read and a picker
- **THEN** each Valve Oil-owned label, status, choice, and unit is Russian while camera names, saved identifiers, and unknown external values remain unchanged

#### Scenario: Language survives a restart
- **WHEN** Russian is selected and the VO screen restarts
- **THEN** the VO screen reads the persisted Russian selection and renders its owned interface in Russian

#### Scenario: External text is displayed
- **WHEN** the VO screen displays a printer name, filename, SSID, user-entered text, protocol identifier, or unknown external error
- **THEN** it preserves that text rather than translating or changing it

### Requirement: An open VO UI tab follows VO screen settings changed elsewhere
VO UI SHALL show a VO screen setting changed on the VO screen or in another browser without a reload, once the tab or the settings showing it are shown again a minute or more after VO UI last read them, or once Moonraker reconnects.

#### Scenario: Sleep set on the touchscreen while VO UI is open
- **WHEN** an operator chooses a sleep time on the VO screen while VO UI's Touchscreen settings are open in a browser tab, and switches back to that tab a few minutes later
- **THEN** VO UI shows the new sleep time without a reload

### Requirement: A sleeping VO screen reads only what it shows
While the VO screen sleeps, it SHALL read from Klipper only what wakes it, what standby acts on, and what its screensaver shows. Waking SHALL show the printer's current state within one answer from Moonraker.

#### Scenario: Clock overnight
- **WHEN** the VO screen sleeps on Clock between prints
- **THEN** Klipper reports to it only the heaters, the print's state and progress, the case light, and the notices that wake it, and the Clock's temperatures and the charts keep following the heaters

#### Scenario: Wake
- **WHEN** a touch wakes the VO screen after it slept
- **THEN** Home shows the printer's current state within one answer from Moonraker

### Requirement: The VO screen checks a stopped Klipper seldom
While Klipper is shut down or in error, the VO screen SHALL ask for Klipper's state every 30 seconds. While Klipper starts or Moonraker reconnects, it SHALL ask every 2 seconds, and a restart Moonraker announces SHALL show at once.

#### Scenario: Klipper shut down for an hour
- **WHEN** Klipper stays shut down for an hour with the VO screen showing its stop reason
- **THEN** the VO screen asks for Klipper's state about every 30 seconds, and a firmware restart brings Home back as soon as Klipper is ready

### Requirement: Lights previews during a print
The effect previews on Control → Lights and its effect picker SHALL animate between prints and hold still while a print runs or is paused, with Printer status showing the print's progress. The printer's own lights SHALL be unaffected.

#### Scenario: Effect previews during a print
- **WHEN** Control → Lights or its effect picker is open while a print runs
- **THEN** the effect previews show a still frame of each effect, and the RGB LEDs keep running the chosen effect

#### Scenario: Effect previews between prints
- **WHEN** Control → Lights or its effect picker is open with no print running or paused
- **THEN** the effect previews animate as before

### Requirement: The touchscreen says why the print paused
While `vo_load_alert` reports a pause reason other than `box_runout` or `spool_choice`, the VO screen's Printing screen SHALL show a card under the progress, in the warning color, saying why the print paused and what to do, as Valve Oil UI's card does.

#### Scenario: External spool runout on the touchscreen
- **WHEN** the reason is `external_runout`
- **THEN** the card says the external spool ran out at the toolhead and to load filament before resuming

#### Scenario: The operator's own pause on the touchscreen
- **WHEN** no reason is reported
- **THEN** Printing shows as it does for any pause

### Requirement: Runout choices on the touchscreen
The VO screen's runout screen SHALL list the sources a runout can continue from, as `VO_RUNOUT_CONTINUE` accepts them: the matching Box slots, the one QIDI's reload would pick first, and the external spool after a Box slot runout. It SHALL show for an external spool runout when a Box is connected, and say before a Box slot is chosen that it loads through the hub.

#### Scenario: External runout with a Box on the touchscreen
- **WHEN** the external spool runs out with a Box connected
- **THEN** the runout screen lists the matching Box slots instead of the pause card

### Requirement: A slot's filament is set from a summary on the touchscreen
The VO screen's slot filament page SHALL show Same as and the chosen Material, Brand, Filament, and Color, each opening a page of its choices. Picking a choice SHALL return to the summary. Filament SHALL be listed only when the brand makes more than one of the type. Save and the tag actions SHALL stay on the summary.

#### Scenario: Setting a slot step by step
- **WHEN** an operator taps Material, picks PLA and then PLA-CF, taps Brand and picks QIDI, and taps Color and picks Black
- **THEN** each pick returns to the summary, which reads PLA · PLA-CF, QIDI, and Black, and Save saves that filament and color

#### Scenario: A family with one type
- **WHEN** an operator picks a family with a single type on the Material page
- **THEN** the summary shows again at once

### Requirement: Touchscreen choices scroll instead of paging
The VO screen's Brand and Filament pages SHALL scroll when their choices don't fit, and Same as and In use SHALL scroll sideways, with no More or page buttons. The Color page SHALL show the whole palette at once, so a picked color always stays in view with its check.

#### Scenario: A brand with many filaments
- **WHEN** an operator opens Filament for Bambu PLA
- **THEN** every Bambu PLA filament is reachable by scrolling the page, and none is behind More

#### Scenario: Picking a color
- **WHEN** an operator picks any palette color
- **THEN** the palette doesn't move, and the picked color shows its check until the summary shows again
