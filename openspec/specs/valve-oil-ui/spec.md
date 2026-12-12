# valve-oil-ui Specification

## Purpose

Valve Oil UI's Home, files and history, heater controls, connection to the printer, and how it is built and served.

## Requirements

### Requirement: Package-built Valve Oil UI
Normal install and update SHALL serve the package's Valve Oil UI build as the Fluidd nginx site's root page and at `/valve-oil/`, with the package Fluidd at `/fluidd/`, independently of optional OS optimization policy. The release bundle builder SHALL build it from the repository's `ui/` source for the package version and pin the archive's checksum in the bundled manifest; the installer verifies, extracts, marks, replaces, and removes it under the same rules as the package-built Fluidd.

#### Scenario: The release bundle carries a pinned build
- **WHEN** the release bundle is built
- **THEN** the builder builds Valve Oil UI from source with the package version, archives it with sorted entries and fixed timestamps and permissions, and records the archive's checksum in the bundled manifest
- **AND** the bundle build fails when Node.js or npm is unavailable or the UI build fails

#### Scenario: The build is the site's root page
- **WHEN** install or update runs with the build in the package, the build directory free or package-owned, and a recognized Fluidd nginx site that serves the package Fluidd
- **THEN** the build is extracted, verified against the pinned checksum, and marked as package-owned before the nginx site serves it, in the same guarded change as the package Fluidd and printer-screen route
- **AND** the site's root and `/valve-oil/` serve the build's files, `/valve-oil` redirects to `/valve-oil/`, and the build's page and `version.json` are served with caching disabled at both
- **AND** `/fluidd/` serves the package Fluidd with its page uncached, and `/fluidd` redirects to `/fluidd/`
- **AND** a site an earlier package version patched to serve the package Fluidd at its root, with or without Valve Oil UI at `/valve-oil/`, is updated in place to the same site an install makes

#### Scenario: Content-named files stay in browsers
- **WHEN** a browser requests a file in Valve Oil UI's `assets/` folder at the root or `/valve-oil/`, or in the package Fluidd's at `/fluidd/`
- **THEN** a file the build has is served with a one-year immutable cache
- **AND** a file the build doesn't have is answered as not found, never with a page

#### Scenario: A release that doesn't change Valve Oil UI
- **WHEN** a release's Valve Oil UI source is unchanged apart from the package version
- **THEN** its build names every file in `assets/` as the previous build did, so browsers keep them

#### Scenario: A tab left open across an update
- **WHEN** a Valve Oil UI tab loaded before an update opens a screen whose files the new build no longer has
- **THEN** the tab reloads onto the new build, at most once for each version
- **AND** when reloading can't help, that screen says it couldn't be shown and offers Reload, and the rest of the page keeps working

#### Scenario: A browser that kept Fluidd's service worker reaches Valve Oil UI
- **WHEN** a browser that registered Fluidd's service worker at the site's root opens the root after update
- **THEN** that service worker is replaced by one that unregisters itself and reloads the pages it controlled, so the tab shows Valve Oil UI without a manual reload or clearing site data

#### Scenario: Nginx never serves a directory the package does not own
- **WHEN** the package has no Valve Oil UI build, or the build directory is not the current package build
- **THEN** the nginx site serves the package Fluidd at its root and has no Valve Oil UI or `/fluidd/` routes, and routes added by an earlier run are removed in place
- **AND** an existing directory without the package marker is left unchanged and the outcome is recorded without failing other host operations

#### Scenario: Restoration removes Valve Oil UI
- **WHEN** uninstall runs
- **THEN** the unchanged nginx site is restored before the build is removed
- **AND** the build is removed only while it carries the package marker and nginx no longer serves it; otherwise it is preserved and reported

### Requirement: Valve Oil UI's Settings read Valve Oil's status only as often as it changes
Valve Oil UI SHALL read Valve Oil's status for Settings' Valve Oil row and for About once when they open. It SHALL poll it for Settings → Klipper and Touchscreen every 30 seconds and when a print starts or ends, for the Updates screen every 10 seconds, and every 2 seconds while an update or another job runs. The printer's clock SHALL come with each status answer and be read on its own only when it is a minute old and the tab is shown.

#### Scenario: Settings left open during a print
- **WHEN** an operator leaves Settings → General open in a browser tab for an hour of printing
- **THEN** the page reads Valve Oil's status once, when Settings opened, plus once for each change in Valve Oil's printer warnings

#### Scenario: A print ends with Settings → Klipper open
- **WHEN** a print ends while Settings → Klipper is shown
- **THEN** the page reads the status at once, and the switch is offered again as soon as the printer allows it

### Requirement: Settings' camera stills follow the link
Camera stills in Settings SHALL be asked for one at a time, each after the last has loaded or failed and no sooner than the camera's pace, and not while the tab is hidden. A still that failed SHALL be tried again.

#### Scenario: The camera form on a slow link
- **WHEN** an operator previews an adaptive camera in the camera form over a link slower than the camera's frame rate
- **THEN** the preview shows each still whole, as fast as the link carries them, and asks for no still while another is on its way

### Requirement: Files and history follow the printer's notices
Valve Oil UI SHALL read the G-code file list and the recent print history once while connected and keep them current from Moonraker's file and history notices, without reading them again when Home, Files, or History opens. It SHALL read a list again for a change a notice doesn't describe, at most once a second and only while a screen shows the list, and once after a reconnect.

#### Scenario: Upload
- **WHEN** a file is uploaded while Home shows recent files
- **THEN** it appears on Home, and Valve Oil UI asks Moonraker for that file's metadata only

#### Scenario: New folder
- **WHEN** a USB drive is mounted as a folder in the G-code folder while Files is open
- **THEN** Valve Oil UI reads the file list again and shows the drive's files

### Requirement: File metadata is asked for once per version
Valve Oil UI SHALL ask Moonraker for a file's metadata only when its row comes near the screen and no metadata for the file's current version is kept. A file Moonraker has no metadata for SHALL be asked for again only after the next change in the G-code folder or after 2 minutes. A failed request SHALL NOT be kept.

#### Scenario: Long folder
- **WHEN** Files opens a folder of 2000 files
- **THEN** only the rows near the screen ask for metadata, and more as the list scrolls

### Requirement: Thumbnails follow the file's version
Thumbnails and the G-code preview's download SHALL be requested so the browser keeps them until the file changes. A file uploaded again under the same name SHALL show its new thumbnail.

#### Scenario: Re-upload
- **WHEN** a file is uploaded again with a different picture
- **THEN** Home and Files show the new thumbnail without a page reload

### Requirement: Search shows every match
A search in Files SHALL list every matching file in the chosen sort order.

#### Scenario: Many matches
- **WHEN** a search matches more than 300 files and the list is sorted newest first
- **THEN** the newest matching file is first and every match can be scrolled to

### Requirement: The preview asks before loading a large file
The G-code preview screen SHALL wait for a tap before loading a file larger than 200 MB on a device with 8 GB of memory or more, 100 MB with 4 GB, and 50 MB with less or on a touch device that doesn't report its memory.

#### Scenario: Large file on a phone
- **WHEN** a phone opens the preview of a 120 MB file
- **THEN** the screen shows the file's size and a Load button, and loads the file when tapped

### Requirement: Zips made during a print are stored
A zip of several files made while a print runs or is paused SHALL store the files without compressing them, so Moonraker spends less CPU beside the print.

#### Scenario: Download during a print
- **WHEN** an operator downloads three files as a zip during a print
- **THEN** the zip holds the three files uncompressed

### Requirement: Home actions contain their complete labels

Home's action buttons SHALL display their complete localized labels within their own buttons without overlapping adjacent controls. Labels or action rows that cannot fit SHALL wrap within the card instead of being clipped, abbreviated, or reduced in font size. At a fixed card width, homing, motor-state and no-homing-toggle changes SHALL NOT move or resize the step column, jog wheel or Z controls.

#### Scenario: Unequal labels in a narrow print card

- **WHEN** a printing, paused, or resuming job is displayed in a card too narrow for all action labels on one row
- **THEN** each action and its label remain inside the card and its own button
- **AND** actions wrap in their reading order
- **AND** Pause pauses the print, Resume continues a paused print, Resume is disabled while resuming, and Tune opens the print controls
- **AND** tapping Cancel asks for confirmation, while holding it cancels the print

#### Scenario: Sufficient width for a single action row

- **WHEN** the current-print card can accommodate all action labels and spacing on one row
- **THEN** the actions occupy one row with their complete labels visible

#### Scenario: Long movement labels

- **WHEN** the operator opens Home's movement controls on a phone or touchscreen with long localized action labels
- **THEN** every label is fully readable inside its button, with words on separate lines where needed
- **AND** the buttons, jog wheel and Z controls remain inside the card without overlapping

#### Scenario: Homing or motor state changes

- **WHEN** homing completes, motors are switched off, or the operator toggles movement without homing at a fixed card width
- **THEN** the step column, jog wheel and Z controls keep their position and size
- **AND** every visible action label remains fully readable inside its button

### Requirement: Fan status updates preserve the control layout

In Home's expanded Fans and lights card, the Fans tab SHALL show the shutdown action whenever controllable fans exist, disabling it when none are running. The action SHALL sit beside the title when space permits. The tab selector SHALL sit on its own row below the switch and light power pills, directly above the panes it chooses between. Narrower layouts SHALL keep all controls and labels contained.

#### Scenario: A controllable fan starts or stops

- **WHEN** fan status changes between all controllable fans stopped and at least one running, at a fixed card width
- **THEN** only the shutdown action's enabled state changes, without moving or resizing the title, action, or tab selector
- **AND** activating the enabled action retains the existing fan shutdown commands

#### Scenario: Light controls or a folded phone card

- **WHEN** the operator selects Light control or folds the card on a phone
- **THEN** the fan shutdown action is not shown
- **AND** switching tabs does not change the title row's height
- **AND** the existing tab selection and folding behavior is preserved

### Requirement: Home's print card shows the print start's stages
While a print start runs, Home's print card SHALL list the start's stages as the printer reports them, in order, with those done ticked, the current one marked, and the ones to come plain, in place of the print's progress, and SHALL say the print is starting. Heating stages SHALL show their targets, loading filament the Box slot, and the bed mesh the saved mesh or that it is adaptive. The card SHALL keep its print actions during the start and SHALL show the progress again once the start ends.

#### Scenario: Start under way
- **WHEN** a print started from any UI is in its start
- **THEN** the card lists the stages with the current one marked, and Pause, Tune, and Cancel work as during the print

#### Scenario: Start ends
- **WHEN** the start ends and the print begins, or the print is cancelled or fails
- **THEN** the card shows no stages

### Requirement: Box slot actions fit where the filament is
VO UI's Box card SHALL show a Box slot's Unload and Eject while its filament is at the toolhead, its Load and Eject while its filament is at the slot, Cut only for the filament at the toolhead, and none of them for an empty slot. With no Box, the external spool SHALL show Load or Unload as the toolhead's filament sensor reads, and both when the sensor reads nothing.

#### Scenario: Filament waiting at its slot
- **WHEN** an operator selects a slot whose filament is at the slot and not loaded
- **THEN** the card shows Load and Eject, and no Unload or Cut

#### Scenario: Filament at the toolhead
- **WHEN** an operator selects the slot whose filament is loaded to the toolhead
- **THEN** the card shows Unload, Eject, and Cut, and no Load

### Requirement: The external spool shows as not loaded away from the toolhead
VO UI's Box card and External spool card, and the VO screen's Box tab, SHALL show the external spool as not loaded, with an empty spool and its saved filament dimmed, while the printer reports that the external spool's filament isn't at the toolhead. They SHALL show it as before while it is loaded, and while the toolhead's filament sensor reads nothing.

#### Scenario: A Box slot is loaded
- **WHEN** a Box slot feeds the toolhead
- **THEN** the external spool reads not loaded, with an empty spool and its saved filament dimmed

#### Scenario: The external spool is loaded
- **WHEN** the external spool's filament is at the toolhead
- **THEN** it shows its filament's color and name as loaded

### Requirement: Use QIDI Box is switched on the Box card
VO UI's Box card and the VO screen's Box tab SHALL show whether Use QIDI Box is on and SHALL switch it for every later print, whichever client starts it. The switch SHALL be offered only while a Box is attached and Klipper is ready, and SHALL be disabled while a print is running or paused. VO UI's Box settings dialog SHALL NOT list it.

#### Scenario: Turned off for the external spool
- **WHEN** an operator turns Use QIDI Box off on the Box card while the printer is idle
- **THEN** later prints, including prints sent from a slicer, print from the external spool until it is turned back on

#### Scenario: During a print
- **WHEN** a print is running or paused
- **THEN** the switch shows the current setting and can't be changed

#### Scenario: Box slots while Use QIDI Box is off
- **WHEN** Use QIDI Box is off
- **THEN** VO UI's Box card and the VO screen's Box tab show no Load for any Box slot, and still show Unload and Eject where the slot's filament allows them

#### Scenario: Either UI shows the same setting
- **WHEN** Use QIDI Box changes from any client
- **THEN** VO UI's Box card and the VO screen's Box tab both show the new setting

### Requirement: The camera streams only while seen
Valve Oil UI's cameras on Home and on Tune SHALL stream only while the browser tab is shown and the camera is on screen or about to scroll onto it, and SHALL end their stream when they leave the page. A camera that comes back into view SHALL start streaming again on its own.

#### Scenario: Tab hidden or camera scrolled away
- **WHEN** the operator switches to another tab, or scrolls the camera off screen
- **THEN** the printer stops sending that camera's stream to the page
- **AND** coming back shows the live camera again without a reload

#### Scenario: Leaving Home
- **WHEN** the operator opens another screen
- **THEN** Home's camera stream ends

### Requirement: The light effect preview holds still during a print
Home's Fans and lights card SHALL animate its light effect previews only while the Light control tab is shown and on screen, and SHALL hold them still while a print is running or paused. Outside prints the previews SHALL move as the effects do, updating no more than 15 times a second. A preview that isn't animating SHALL draw once and then do no further animation or style work. When the browser asks for reduced motion, every preview SHALL stay still.

#### Scenario: A print starts
- **WHEN** a print starts with the Light control tab shown
- **THEN** the previews stop moving and the real light carries on with its effect

#### Scenario: Between prints
- **WHEN** no print is running or paused and the Light control tab is shown
- **THEN** the previews move at the effect's speed, color, brightness, and direction
- **AND** they update no more than 15 times a second

#### Scenario: Fans is the shown tab
- **WHEN** the operator leaves the Fans control tab shown for five seconds
- **THEN** the hidden light previews do not change their cells' styles or keep an animation loop running
- **AND** the card and the cards around it keep the same size and position

#### Scenario: Reduced motion is requested
- **WHEN** the browser reports `prefers-reduced-motion: reduce`
- **THEN** every light preview stays still on either tab
- **AND** the light controls and printer commands are unchanged

### Requirement: Quick input on steppers and sliders is kept
Valve Oil UI's − and + steppers SHALL step each click from the value the previous click asked for, show it at once, and send one change once the clicks stop. A slider SHALL keep the value being dragged, or set with arrow keys, when the printer reports a new value meanwhile, and SHALL send it when the drag or the keys end. A jog made before the printer reports the previous one SHALL be limited to the axis travel from where the previous jog went.

#### Scenario: Three quick clicks on a heater target
- **WHEN** the operator clicks + three times within a second on a nozzle target of 200 °C with 5 °C steps
- **THEN** the target shows 215 °C and the printer is set to 215 °C

#### Scenario: A print changes the fan mid-drag
- **WHEN** the operator drags the part fan's slider and the print changes the fan's speed before the release
- **THEN** the thumb stays where it is dragged and the release sets the fan to it

#### Scenario: Two quick jogs at the end of travel
- **WHEN** the operator jogs X by 25 mm twice within a second, ending past the axis maximum
- **THEN** the second jog stops at the axis maximum, or says the toolhead is at the end of travel, instead of failing as out of range

### Requirement: Home says why the print paused
While `vo_load_alert` reports a pause reason other than `box_runout` or `spool_choice`, Valve Oil UI's Home SHALL show, on the print card above the progress, why the print paused and what to do, with Resume.

#### Scenario: External spool runout
- **WHEN** the reason is `external_runout`
- **THEN** the card says the external spool ran out at the toolhead and to load filament before resuming

#### Scenario: A Box step failed
- **WHEN** the reason is `box_step`
- **THEN** the card names the Box step and shows the Box's last error when there is one

#### Scenario: The operator's own pause
- **WHEN** no reason is reported
- **THEN** no card shows

### Requirement: Runout choices on Home
Valve Oil UI's Home SHALL list the sources a runout can continue from, as `VO_RUNOUT_CONTINUE` accepts them: the matching Box slots, the one QIDI's reload would pick first, and the external spool after a Box slot runout. It SHALL show for an external spool runout when a Box is connected, and say before a Box slot is chosen that it loads through the hub.

#### Scenario: External runout with a Box
- **WHEN** the external spool runs out with a Box connected
- **THEN** the runout screen lists the matching Box slots instead of the pause card

### Requirement: Box slot materials are offered by family
With QIDI's filament database, VO UI's filament and spool tag dialogs SHALL offer materials as families, and SHALL show the chosen family's types under it when it has more than one. Each support filament SHALL sit in the family it supports, and every nylon type in PA. Firmware without the database SHALL keep QIDI's numbered filaments and vendors.

#### Scenario: A family with several types
- **WHEN** an operator picks PLA as the material
- **THEN** the dialog shows PLA's types, PLA, PLA-CF, PLA Aero, and Support, with PLA itself first, and picking one offers that type's brands
- **AND** picking a type keeps the brand when it makes that type, or else picks Generic, then QIDI, then the first brand that does

#### Scenario: A family with one type
- **WHEN** an operator picks a family with a single type, such as PVA
- **THEN** no types are shown and the dialog offers that type's brands

#### Scenario: Firmware without the database
- **WHEN** the printer's firmware has no filament database
- **THEN** the dialog offers QIDI's numbered filaments and vendors and QIDI's colors, as before

### Requirement: Every brand and filament of a type is shown
VO UI's filament and spool tag dialogs SHALL show every brand making the chosen type, Generic first and the rest A to Z, and every filament that brand makes of the type. Each filament SHALL be named without the brand and type already chosen. Neither row SHALL hide choices behind More.

#### Scenario: Brands for PLA
- **WHEN** PLA is the chosen type
- **THEN** the brands read Generic, then Anycubic, Bambu, Creality, Elegoo, HATCHBOX, Overture, Polymaker, and QIDI

#### Scenario: Filaments named by what sets them apart
- **WHEN** QIDI and PLA are chosen
- **THEN** every QIDI PLA filament is offered, as Basic, Matte Basic, Rapido, and so on, and the dialog's heading names the whole filament, QIDI PLA Matte Basic

### Requirement: Same as copies another slot
VO UI's filament dialog SHALL offer Same as, listing every other Box slot holding filament and the external spool when it has a saved filament, each with its slot, filament, and color. Picking one SHALL set the edited slot's filament and color to that slot's, saved only when the operator saves. The list SHALL scroll sideways when it doesn't fit.

#### Scenario: Running one spool into the next
- **WHEN** an operator edits slot 1B, picks 1A under Same as, and saves
- **THEN** 1B holds 1A's filament and color, and on firmware without the database also 1A's vendor

#### Scenario: Four Boxes
- **WHEN** four Boxes and the external spool hold filament
- **THEN** Same as lists all of them except the edited slot, and the operator can scroll to each

### Requirement: Colors in use are shown first
VO UI's filament dialog SHALL show the colors of every slot holding filament, including the edited slot and the external spool, ahead of the palette, each color once with the slots holding it. Picking one SHALL set that exact color.

#### Scenario: Two slots share a color
- **WHEN** slots 2B and 3B both hold black filament
- **THEN** In use shows one black swatch labeled 2B and 3B

#### Scenario: A color not in the palette
- **WHEN** a slot holds a color outside the palette, such as one read from a spool tag
- **THEN** that color is offered under In use and picking it sets it unchanged

### Requirement: Named filament colors
With QIDI's filament database, VO UI SHALL offer 36 filament colors, each with a name in the interface language, and a custom color. The dialog SHALL name the chosen color, or give its hex code when it is custom. A saved color that isn't one of the 36 SHALL stay saved until the operator picks another.

#### Scenario: A palette color is chosen
- **WHEN** an operator picks the palette's dark gray
- **THEN** the dialog names it Charcoal

#### Scenario: A slot saved with a removed color
- **WHEN** a slot holds a color the palette no longer has, such as the earlier palette's off-white
- **THEN** the dialog shows it as a custom color with its hex code, and saving without changing the color leaves it as it was

### Requirement: A Box step heating the nozzle shows the nozzle's temperature
While a QIDI Box step heats the nozzle for a load, unload, or eject, VO UI's Box card and External spool card and the VO screen's Box tab SHALL show the nozzle's live temperature and target beside the step's text, and the step's text SHALL then leave the target out. With no target set, they SHALL show the temperature alone. A failed heat step SHALL show its text with the target and no reading.

#### Scenario: Heating for a load
- **WHEN** an operator loads a Box slot or the external spool and the Box heats the nozzle to 240 °C
- **THEN** the step reads `Heating nozzle for 1C`, or `for the external spool`, beside the nozzle's temperature and target, such as `187 / 240 °C`, which rises as the nozzle heats

#### Scenario: Heat step fails
- **WHEN** the heat step fails and waits for Retry or Stop
- **THEN** the step reads `Heating nozzle to 240 °C for 1C failed` with no reading

### Requirement: A Box's heat limit follows every slot with filament
Valve Oil UI and the VO screen SHALL limit a QIDI Box's heater target to the lowest Box maximum among that Box's slots with filament present, and to no more than the heater's own configured limit. A slot counts whether or not its filament is loaded to the toolhead. A slot with a Box maximum of 0 SHALL hold the limit at 0. The heater's dialog SHALL name the slots that set the limit.

#### Scenario: An unloaded spool limits the Box
- **WHEN** a Box holds a loaded PETG spool with a Box maximum of 65 °C and an unloaded PLA spool with a Box maximum of 45 °C
- **THEN** the Box's heater can be set to at most 45 °C, and its dialog names the PLA spool's slot

#### Scenario: A Box maximum of 0 locks the heater
- **WHEN** a slot with filament present has a Box maximum of 0
- **THEN** the Box's heater can't be set above 0, and its dialog names that slot

#### Scenario: Empty slots don't limit the Box
- **WHEN** the only slots with a lower Box maximum have no filament present
- **THEN** the limit comes from the slots with filament present, or from the heater's configured limit when none has a Box maximum

### Requirement: Heater target − and + step through fixed stops

Every − and + for a heater's target in Valve Oil UI SHALL step through off, the lowest target the heater accepts, every multiple of the step above that and below the highest target, and the highest target. A target between stops SHALL go to the next stop each way. + from off SHALL go to the heater's usual first target, kept within its range. − SHALL be disabled at off and + at the highest target. A Box heater's highest target SHALL be its loaded-filament limit.

#### Scenario: At the highest target

- **WHEN** a chamber heater's lowest target is 30 °C and its highest is 68 °C, the step is 5, its target is 65 °C, and an operator touches + and then −
- **THEN** the target becomes 68 °C and then 65 °C
- **AND** + is disabled at 68 °C

#### Scenario: A target between stops

- **WHEN** a macro set the same chamber heater's target to 66 °C
- **THEN** − sets 65 °C and + sets 68 °C

#### Scenario: Off and the lowest target

- **WHEN** the chamber heater's target is 30 °C, or it is off
- **THEN** − from 30 °C turns it off, and − is disabled while it is off
- **AND** + from off sets the heater's usual first target, raised to 30 °C or lowered to 68 °C when it is outside the range

#### Scenario: A heater its Box filaments lock

- **WHEN** a Box heater's loaded filaments allow no heating
- **THEN** + is disabled, and − is disabled while the heater is off and turns it off while it heats

### Requirement: Hidden tabs follow the printer with a slim subscription
A Valve Oil UI tab hidden for 60 s SHALL subscribe only to what a hidden tab shows or reacts to: the print's state, file and progress, Valve Oil's printer warnings and update state, and the pause, runout, external spool question, Box failure, and probe offset notices. It SHALL keep its websocket open, with console lines and Moonraker's notifications.

#### Scenario: Tab left in the background during a print
- **WHEN** a tab showing Home is hidden for more than a minute while a print runs and the print pauses
- **THEN** the pause's notice shows when the tab is shown

### Requirement: Hidden tabs come back without reloading
When a tab with the slim subscription is shown again, it SHALL subscribe to everything at once and show the full answer, without reconnecting and without leaving the screen it was on.

#### Scenario: Back to the tab
- **WHEN** the tab is shown again
- **THEN** it shows the printer's current state within one answer from Moonraker, on the same screen, with Klipper shown as ready throughout

### Requirement: The tab title follows the print in the background
While a tab is hidden, its title's print state and percentage SHALL keep following the print.

#### Scenario: Title of a hidden tab
- **WHEN** a print moves from 40% to 41% while the tab is hidden
- **THEN** the tab's title shows 41%

### Requirement: Temperature history covers hidden time
Valve Oil UI's temperature charts SHALL NOT draw readings it didn't take. When a tab is shown after it missed samples, it SHALL replace its temperature history with Moonraker's.

#### Scenario: Heating while hidden
- **WHEN** the bed heats from 25 °C to 60 °C while the tab is hidden for five minutes
- **THEN** the chart shows the rise once the tab is shown, not a flat line

### Requirement: A dead connection is noticed and replaced
Valve Oil UI SHALL treat a websocket that has carried nothing for 10 s and doesn't answer within 5 s more as lost, and connect again. Attempts after a loss SHALL be spread so tabs don't reconnect in step, and a page shown again or a browser back online SHALL try at once.

#### Scenario: Printer loses power without closing the connection
- **WHEN** the printer stops answering without closing the websocket
- **THEN** within 20 s the top bar shows Offline

#### Scenario: Phone unlocked
- **WHEN** a phone is unlocked with the page open after its connection dropped while locked
- **THEN** the page connects again at once

### Requirement: Screens stay through a dropped connection
After a connection that was open drops, the screens SHALL keep the printer's last state under a notice that the printer can't be reached, until the connection is back.

#### Scenario: Wi-Fi blip
- **WHEN** the connection drops for a few seconds while Home shows the camera and a dialog is open
- **THEN** Home, the camera and the dialog stay, the notice shows until the connection is back, and then the values update
