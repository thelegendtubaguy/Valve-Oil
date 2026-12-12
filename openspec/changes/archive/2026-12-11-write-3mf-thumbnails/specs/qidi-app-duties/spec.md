## MODIFIED Requirements

### Requirement: QIDI's app only draws and answers its operator
Valve Oil SHALL patch the touchscreen app so that, besides drawing the screen and acting on what an operator does on it, it does none of the duties this capability gives Valve Oil, none of its QIDI cloud work, and does not register as a Moonraker extension agent. The app's power-loss resume prompt SHALL keep working. While Valve Oil is installed, its services SHALL do these duties without checking which app build is on disk.

#### Scenario: Patched app running
- **WHEN** the patched app runs, a print runs, a Box or USB drive is connected, a `.gcode.3mf` file is added or deleted, and the network comes up
- **THEN** the app writes no `print_state`, `MCU_ID.cfg`, or `box_count`, deletes no `printer-*.cfg`, mounts nothing, writes or removes no print file thumbnails, pauses no print for QIDI's AI service, sends QIDI's cloud nothing an operator didn't start, announces nothing on the LAN, starts no FRP or P2P, and is not among Moonraker's agents

#### Scenario: Account screen of QIDI's app
- **WHEN** an operator opens the patched app's account screen
- **THEN** it shows LAN Only Mode instead of a cloud login QR code

#### Scenario: Unreviewed app
- **WHEN** Valve Oil is installed and the touchscreen app on disk isn't a reviewed build, or isn't running, as with the VO screen on the touchscreen
- **THEN** Valve Oil's services still do the duties this capability gives Valve Oil, and the printer is kept off QIDI's servers

## ADDED Requirements

### Requirement: Print file thumbnails are written for every app
Valve Oil SHALL write each `.gcode.3mf` print file's plate pictures where QIDI's Moonraker names its thumbnails, whichever app is on the screen, for files added to the G-code folder, files on a mounted USB drive, and files without them when its agent starts, and SHALL remove them with their file or folder. A client SHALL never read a partly written picture.

#### Scenario: File uploaded or drive connected
- **WHEN** an operator uploads or copies a `.gcode.3mf` file into the G-code folder, or connects a USB drive holding one
- **THEN** Fluidd, Valve Oil UI, and the touchscreen app show its plate thumbnail

#### Scenario: File renamed, moved, or deleted
- **WHEN** an operator renames, moves, or deletes a `.gcode.3mf` file or its folder
- **THEN** a renamed or moved file shows its thumbnail under its new name, and no picture is left under the old one

#### Scenario: Thumbnail folder made by QIDI's app
- **WHEN** QIDI's app, running unpatched, left the G-code thumbnail folder owned by root
- **THEN** the next start of Valve Oil's agent writes thumbnails there again
