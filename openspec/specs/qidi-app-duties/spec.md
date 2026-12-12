# qidi-app-duties Specification

## Purpose

What QIDI's touchscreen app and cloud did that Valve Oil takes over or stops, so the printer keeps working whichever app
is on the screen and stays off QIDI's servers.

## Requirements

### Requirement: Touchscreen P2P remote access stays out of Peergine's relay mesh
The reviewed patched builds of QIDI's touchscreen executable SHALL keep its P2P remote access (Peergine's pgLibConnect) from forwarding other peers' sessions, routing its own through other peers, and answering NAT test requests, and SHALL ignore pushed options except the server list, while QIDI's phone app still reaches the camera and files directly and through QIDI's relay server. The patch travels with the firmware notice patch.

#### Scenario: The printer is offered as a relay
- **WHEN** QIDI's P2P server or another peer asks the printer to forward a session, or QIDI's init string or a pushed option sets a forwarding rate, use of forwarders, or session limit
- **THEN** the printer's forwarding rate, use of forwarders, and session limit stay zero, it reports no forwarding capacity, and every incoming forwarding message is dropped

#### Scenario: The phone can't reach the printer directly
- **WHEN** QIDI's phone app opens the camera or files without a direct path to the printer
- **THEN** the printer neither creates a forwarding key nor sends one to QIDI's server, and the session uses QIDI's relay server instead of another peer

#### Scenario: A NAT test request arrives
- **WHEN** the printer's P2P port receives a NAT test request (`0x8b`) naming any address, from QIDI's server or anyone else
- **THEN** the printer sends nothing in reply and never names its public address to the address in the request

#### Scenario: The server pushes options
- **WHEN** QIDI's P2P server pushes forwarding or remote log pull options
- **THEN** they are ignored, and a pushed server list is still applied

### Requirement: Touchscreen filament match compares filament types
The reviewed patched builds of QIDI's touchscreen executable SHALL label each Box slot and the external spool with the `filament_type` Klipper publishes for it, so a print's filament match offers every loaded slot whose type is the file's filament type, while the slot's filament name stays as QIDI reads it. The patch travels with the firmware notice patch.

#### Scenario: A slot's filament name doesn't start with its type
- **WHEN** a loaded Box slot or the external spool holds a filament of the file's type whose name doesn't start with that type as a separate word, such as Generic PLA+, Polymaker PLA-HT, or Elegoo Rapid PLA+ for a PLA file
- **THEN** the filament match offers the slot and labels it with the type

#### Scenario: A slot of another type
- **WHEN** a loaded slot's filament type differs from the file's, such as PLA-CF or ABS for a PLA file
- **THEN** the filament match greys the slot out, as QIDI's app does

#### Scenario: The slot's filament changes
- **WHEN** a slot's filament changes while the touchscreen app runs, from the touchscreen, Fluidd, a spool tag, or `SAVE_VARIABLE`
- **THEN** the slot's label follows the new filament's type, and the slot's edit screen preselects the slot's filament by vendor and full name

### Requirement: Touchscreen never raises its MQTT connection error
The reviewed patched builds of QIDI's touchscreen executable SHALL never raise the MQTT connection error `QDC_400_004_010_001`, while the app's other errors, its MQTT handling, and LAN only mode stay as QIDI wrote them. The patch travels with the firmware notice patch, with and without QIDI's package updates blocked.

#### Scenario: Moonraker reports MQTT not connected
- **WHEN** the touchscreen app starts, or Moonraker's MQTT status, the app's QIDI account, or LAN only mode changes, and QIDI's condition for the error holds
- **THEN** the error is not raised, and the app's later check to clear it finds nothing to clear

### Requirement: Touchscreen never raises the closed-loop version error
The reviewed patched builds of QIDI's Max 4 touchscreen executable that raise the closed-loop motor firmware version error `QDC_100_005_005_005` SHALL never raise it, while the closed-loop board's firmware notice still compares the drivers' versions with QIDI's manifest. The patch travels with the firmware notice patch, with and without QIDI's package updates blocked.

#### Scenario: Klipper starts before the closed-loop drivers report their versions
- **WHEN** Klipper is ready and either closed-loop driver has not yet reported its firmware version
- **THEN** the touchscreen shows no closed-loop version error

### Requirement: Moonraker keeps running while its cloud MQTT connection is made
The package's Moonraker fixes module SHALL run the TLS handshake of the vendor Moonraker's MQTT connection off Moonraker's event loop, bounded to 10 seconds, and hand the vendor reconnect code the socket after its handshake. The vendor's credentials, broker choice, retry loop, and error handling SHALL stay unchanged, and plain MQTT connections and vendor code the module does not recognize SHALL be left as they are.

#### Scenario: Broker does not answer the handshake
- **WHEN** the broker accepts the TCP connection and does not answer the TLS handshake
- **THEN** Moonraker keeps serving API requests, websockets, and Klipper while the handshake waits
- **AND** the vendor retry loop receives the handshake timeout as its connection error and retries as before

#### Scenario: Broker answers
- **WHEN** the broker completes the TLS handshake
- **THEN** the vendor reconnect code sends its MQTT connect over that connection and the client's TLS context is as the vendor set it

#### Scenario: Unrecognized vendor code
- **WHEN** the vendor MQTT component lacks the attributes the module was written for
- **THEN** the module changes nothing and Moonraker's log says the fix was not applied

### Requirement: Moonraker starts when its D-Bus startup checks go unanswered
The package's Moonraker fixes module SHALL bound each D-Bus call the vendor D-Bus component makes while it starts, such as its checks that the touchscreen app and Klipper answer, to 5 seconds, and SHALL give a call that times out the error result the vendor code returns for a failed call. Calls the vendor component makes after it has started SHALL keep the vendor's wait.

#### Scenario: Klipper does not answer
- **WHEN** Moonraker starts while Klipper holds its D-Bus name and does not answer the vendor startup check
- **THEN** Moonraker finishes starting within seconds, and its log names the service that did not answer

#### Scenario: Calls after startup
- **WHEN** the vendor D-Bus component calls another service after Moonraker has started
- **THEN** the call waits for its answer as the vendor code does

#### Scenario: Unrecognized vendor D-Bus code
- **WHEN** the vendor D-Bus component lacks the methods the module was written for
- **THEN** the module changes nothing and Moonraker's log says the fix was not applied

### Requirement: LAN-only mode stops the cloud MQTT retries
When a vendor config update turns LAN-only mode on (`general.lan_mode` `"1"`) while the vendor MQTT component is not connected, the package's Moonraker fixes module SHALL, after the vendor handler succeeds, send that component its own disconnect request and clear Moonraker's MQTT warning and failed `mqtt` component.

#### Scenario: Retries that never connected
- **WHEN** LAN-only mode is turned on while the vendor MQTT component is retrying a connection that the broker refuses
- **THEN** the retries stop, and Moonraker reports no MQTT warning or failed `mqtt` component

#### Scenario: Connected printer
- **WHEN** LAN-only mode is turned on while the vendor MQTT component is connected
- **THEN** only the vendor handler closes the connection

#### Scenario: LAN-only mode turned off
- **WHEN** a config update turns LAN-only mode off or changes another setting
- **THEN** the vendor MQTT component's connection and retries are as the vendor handler leaves them

#### Scenario: Unrecognized vendor database code
- **WHEN** the vendor database component has no config update handler the module was written for
- **THEN** the module leaves it unpatched and Moonraker's log says the fix was not applied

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

### Requirement: Power-loss resume works whichever app is on the screen
While a print runs, Valve Oil SHALL record the print state QIDI's Moonraker resumes from, in the keys and form QIDI's app writes, whether or not any touchscreen app runs, and SHALL record with it where the toolhead is, while printing and whenever it moves during a pause. Whichever app is on the touchscreen SHALL offer to resume a print whose newest job was interrupted past its first layer. Valve Oil SHALL resume a print without an operator only when it was printing.

#### Scenario: Power cut during a print
- **WHEN** the printer loses power during a print and starts again
- **THEN** the touchscreen app, QIDI's or the VO screen, offers to resume, and resuming continues the print from where it stopped

#### Scenario: Touchscreen app stopped
- **WHEN** a print runs while no touchscreen app runs
- **THEN** the print state is still recorded

#### Scenario: Klipper loses the mainboard during a print
- **WHEN** Klipper stops with `Lost communication with MCU` during a print past its first layer, while printing
- **THEN** Klipper's firmware is restarted and the print resumes as with the stock app

#### Scenario: Klipper loses a board during a pause
- **WHEN** Klipper stops with `Lost communication with MCU` while the print is paused past the first layer
- **THEN** Klipper's firmware is restarted, the print is not resumed, and the touchscreen and VO UI offer to resume it

#### Scenario: A board kept Klipper's configuration through the restart
- **WHEN** Klipper comes back from that restart stopped with `Failed automated reset of MCU`, as after a Box's USB link dropped without the Box losing power
- **THEN** Klipper's firmware is restarted once more, and the print resumes, or is offered, once Klipper is ready
- **AND** Klipper stopped by any other error after the restart is left stopped, without the print resumed

### Requirement: The printer stays off QIDI's servers
On every install, whichever touchscreen app is installed, Valve Oil SHALL keep every program on the printer from reaching QIDI's servers and the third-party services QIDI's software uses, from before QIDI's app and Moonraker start, and SHALL NOT block the printer's network, other internet hosts, or the services of add-ons the operator installs. Valve Oil SHALL keep QIDI's LAN-only mode on.

#### Scenario: A program connects to QIDI
- **WHEN** a program on the printer connects to QIDI's cloud, QIDI's MQTT broker or P2P server, Peergine, an address lookup service, or the time server QIDI's app names
- **THEN** the connection fails without leaving the printer, and the printer's network, Valve Oil's updates, and installed add-ons such as ZeroTier and OctoEverywhere stay reachable

#### Scenario: The printer's DNS servers
- **WHEN** the printer's DNS servers are the public ones QIDI's DHCP hook adds, such as `1.1.1.1` and `8.8.8.8`, alone or after the network's own
- **THEN** the printer resolves names through them, and QIDI's names still resolve nowhere

#### Scenario: LAN-only mode turned off
- **WHEN** an operator turns QIDI's LAN-only mode off on the touchscreen or in Fluidd, or a batch config write sets it off
- **THEN** the setting reads on again at once, and nothing connects to QIDI

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled
- **THEN** nothing Valve Oil blocked stays blocked, and LAN-only mode stays as it was

### Requirement: Moonraker's MQTT reaches the operator's broker
Valve Oil SHALL make QIDI's Moonraker load upstream Moonraker's MQTT component in place of QIDI's, so an `[mqtt]` section in `moonraker.conf` connects Moonraker to that broker as upstream Moonraker documents, and without one Moonraker connects to no broker and reports no failed component.

#### Scenario: Operator adds an [mqtt] section
- **WHEN** `moonraker.conf` has an `[mqtt]` section naming a broker on the operator's network and Moonraker restarts
- **THEN** Moonraker connects to it, publishes its status there, and answers API requests sent over it

#### Scenario: No [mqtt] section
- **WHEN** `moonraker.conf` has no `[mqtt]` section
- **THEN** Moonraker connects to no MQTT broker and shows no MQTT warning or failed component

### Requirement: The printer is found on the LAN
Valve Oil SHALL send the SSDP announcements and answer the `mkswifi` discovery requests QIDI's app does, so QIDI Studio finds the printer on the LAN.

#### Scenario: QIDI Studio looks for printers
- **WHEN** QIDI Studio on the same network searches for printers
- **THEN** it finds the printer by name as with the stock app

### Requirement: USB drives are mounted for every app
With QIDI's app's mounter patched out, a USB drive's partition SHALL be mounted at `printer_data/gcodes/USB` when it is connected or present at boot, with the options QIDI's app uses, and unmounted when it is removed, whichever app is on the screen.

#### Scenario: Drive connected
- **WHEN** an operator connects a USB drive
- **THEN** its files appear under `USB` in Fluidd and in the touchscreen app's file list

#### Scenario: Drive removed
- **WHEN** the drive is removed
- **THEN** it is unmounted and `USB` is empty

### Requirement: Klipper and its configuration are kept as QIDI's app keeps them
Valve Oil SHALL save `box_count` when Klipper's Box count differs from the saved one and delete `printer-*.cfg` in the config folder at boot, as QIDI's app does, whichever app is on the screen.

#### Scenario: Box count changes
- **WHEN** Klipper starts with a different number of Boxes than the saved `box_count`
- **THEN** `box_count` is saved with the new number

### Requirement: QIDI's AI detection stays off
On every install, whichever touchscreen app is installed, Valve Oil SHALL keep QIDI's AI detection service stopped and disabled without asking the operator, and SHALL keep the AI detection settings in QIDI's config table (`ai.*`) that the touchscreen app turns on and off at their off value.

#### Scenario: Install or update
- **WHEN** an install, `--yes` install, automatic update, or already-current automatic-update check runs on a printer whose AI detection service is enabled or running, also where an earlier install recorded keeping it on
- **THEN** the service is stopped and disabled without a question, and an attended install's summary says AI detection is turned off
- **AND** on a printer without the service nothing is changed for it

#### Scenario: A QIDI firmware update starts it again
- **WHEN** a QIDI firmware package enables and starts the AI detection service
- **THEN** the next install, or the next automatic-update check while automatic updates are on, stops and disables it again

#### Scenario: An AI detection setting turned on
- **WHEN** the touchscreen app or another Moonraker client writes an AI detection setting on, alone or in a batch config write
- **THEN** the setting is stored and answered as off, and the write is logged in `moonraker.log`
- **AND** Moonraker starts with every AI detection setting off

#### Scenario: Uninstalled with AI detection off
- **WHEN** Valve Oil is uninstalled
- **THEN** the service is put back as Valve Oil first found it when the operator accepts restoring the OS optimizations, and stays off when the operator declines or passes `--keep-system-optimizations`
- **AND** the AI detection settings stay off until the operator turns them on

### Requirement: Uninstall gives the duties back to QIDI's app
Uninstall SHALL restore QIDI's app bytes and remove Valve Oil's services, rules, the block of QIDI's servers, and the Moonraker changes, so QIDI's MQTT component loads again.

#### Scenario: Uninstalled
- **WHEN** Valve Oil is uninstalled and the printer restarts
- **THEN** QIDI's app is QIDI's file, registers as Moonraker's agent, and does its duties, and no Valve Oil duty service remains

### Requirement: QIDI file inventory work is shared across related requests
Valve Oil's QIDI agent SHALL answer file-list and file-stats methods from one ordered inventory snapshot while that snapshot is fresh. The results SHALL preserve the existing agent schema, sorting, metadata, corrupt-file handling, cache exclusions, and USB behavior.

#### Scenario: List and stats are requested together
- **WHEN** a client asks for the file list and file stats without an intervening file change
- **THEN** both answers are derived from the same inventory pass
- **AND** stats is worked out from that pass without serializing the list
- **AND** both replies match the existing interface results

#### Scenario: Moonraker reports a file change
- **WHEN** the QIDI agent receives its existing file-list-changed notification after a create, upload, rename, modify, or delete
- **THEN** the next list or stats request uses a refreshed inventory
- **AND** concurrent requests share that refresh rather than starting parallel scans

#### Scenario: A file changes outside Moonraker
- **WHEN** a USB or external process changes a file without the existing notification
- **THEN** a list or stats request reflects the change no later than one second after the prior snapshot was built
- **AND** symlinks, `.cache`, malformed archives, and disappearing files retain their existing handling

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
