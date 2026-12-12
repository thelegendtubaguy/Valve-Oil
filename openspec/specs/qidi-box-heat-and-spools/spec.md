# qidi-box-heat-and-spools Specification

## Purpose

A QIDI Box's heater, humidity, and RS-485 link, the spool tags it reads and writes, the filaments it knows, and Spoolman
following its spools.

## Requirements

### Requirement: Moonraker Spoolman accounting for QIDI Box changes
Normal install and update SHALL patch QIDI's Moonraker Spoolman component, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: A newly active spool is charged from the current extruder position
- **WHEN** the active spool changes, including after Klipper restarts and before the toolhead reports a move
- **THEN** the new spool is charged for extrusion past the extruder position at the change, not past the furthest position the previous spool reached

#### Scenario: The Spoolman connection is not pinged on older Tornado
- **WHEN** Moonraker runs with Tornado older than 6.5
- **THEN** its Spoolman websocket is opened without keepalive pings

#### Scenario: A spool picked in Fluidd is the loaded slot's spool
- **WHEN** a client sets the active spool through Moonraker's Spoolman endpoint and Klipper reports a loaded slot through `vo_spoolman`
- **THEN** Moonraker passes the spool to `VO_SPOOLMAN_SLOT` for that slot without delaying the response
- **AND** nothing is sent to Klipper when it has no `vo_spoolman` object or no loaded slot

#### Scenario: Klipper asks for a Box spool tag's spool
- **WHEN** `vo_spoolman` asks Moonraker for the spool of a tag UID read in a Box slot
- **THEN** Moonraker answers `_VO_SPOOLMAN_TAG` with the spool Spoolman lists that UID among the tags of, or with none when Spoolman is disconnected, fails, predates tag links, or links the UID to no spool
- **AND** a slot, tag, or UID that isn't in the form Klipper sends reaches neither Spoolman nor Klipper

#### Scenario: An earlier release's patched file is updated
- **WHEN** Moonraker's Spoolman component holds an earlier release's patch, without the tag lookup
- **THEN** install and update add the tag lookup and keep the rest of that patch

#### Scenario: Unrecognized Spoolman sources are preserved
- **WHEN** Moonraker's Spoolman component is missing or does not contain the reviewed source
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged patched file and restarts Moonraker

### Requirement: Configure Spoolman from Valve Oil
Valve Oil SHALL let an operator configure an existing Spoolman server in Settings → Add-ons without installing Spoolman. It SHALL accept HTTP and HTTPS base URLs, including a reverse-proxy path prefix, without embedded credentials, query, or fragment.

#### Scenario: An idle printer applies a reachable address
- **WHEN** an operator saves a new, reachable address while the printer is idle
- **THEN** Valve Oil changes only the `[spoolman]` server setting in Moonraker's configuration and requests a Moonraker restart
- **AND** existing spool assignments and unrelated settings are preserved

#### Scenario: A save cannot safely proceed
- **WHEN** the address is invalid or unreachable, the saved address no longer matches the operator's copy, or the printer is printing, paused, or its state cannot be verified
- **THEN** Valve Oil reports the problem without writing the configuration or restarting Moonraker

#### Scenario: HTTPS identity cannot be verified
- **WHEN** the HTTPS server presents an untrusted certificate or one that does not match the hostname
- **THEN** Valve Oil rejects the address without writing the configuration or downgrading to HTTP

#### Scenario: The HTTP API is reachable but the connection is not ready
- **WHEN** the Spoolman HTTP API responds but Moonraker has not connected to its WebSocket
- **THEN** Valve Oil does not show Spoolman as connected until Moonraker reports it connected

#### Scenario: Moonraker does not restart
- **WHEN** Moonraker refuses the restart, or keeps answering with the previous address for the whole bounded wait
- **THEN** Valve Oil reports that the change was not applied and restores the previous file if no other process has changed it in the meantime

#### Scenario: Moonraker restarts slowly
- **WHEN** Moonraker stops answering after the restart request and has not reported the new address by the end of the bounded wait
- **THEN** Valve Oil keeps the new file, since Moonraker may already have read it, and reports that the address is saved but not yet confirmed

#### Scenario: A saved address was written by hand
- **WHEN** Moonraker's `[spoolman]` server is an address Valve Oil would not accept as new input, such as one with credentials
- **THEN** Valve Oil shows it as written and lets the operator replace it

#### Scenario: The save takes longer than the page waits
- **WHEN** the printer checks Spoolman and waits for Moonraker
- **THEN** a name lookup is limited on its own, the check runs before Valve Oil takes the locks that keep prints from starting, and the service answers before Valve Oil UI stops waiting

### Requirement: The Spoolman setup card reads on events
The Spoolman setup card SHALL read its state when it opens, when Moonraker reports a change in its Spoolman connection or reconnects, when a print starts or ends, and when the tab is shown again. After a save it SHALL read every 3 seconds for up to a minute, until the saved address connects.

#### Scenario: Add-ons left open
- **WHEN** an operator leaves Settings → Add-ons open with Spoolman connected and nothing changes
- **THEN** the card reads its state once

### Requirement: Spoolman spools follow the loaded QIDI Box slot
Valve Oil's configuration SHALL keep an operator-assigned Spoolman spool for each QIDI Box slot and the external spool, SHALL keep each spool in at most one slot, and SHALL make the loaded slot's spool Moonraker's active spool whenever the slot recorded as loaded changes.

#### Scenario: A slot is loaded
- **WHEN** at least one slot or tag has a spool and the slot recorded as loaded changes
- **THEN** that slot's spool becomes the active spool, or no spool is active when that slot has none
- **AND** the external spool's spool applies when no Box slot is loaded or the Box is disabled

#### Scenario: No slot spools are assigned
- **WHEN** no slot and no tag has a spool
- **THEN** the active spool is left alone, and tag reads print nothing to the console
- **AND** clearing the last spool or tag, or `RESET=1`, clears the spool this feature made active, so extrusion stops being charged to a spool no slot has

#### Scenario: Moonraker is unavailable
- **WHEN** Moonraker is not connected or has no Spoolman section
- **THEN** the change is applied once Moonraker accepts it, without console errors

#### Scenario: Assigning spools
- **WHEN** the operator runs `VO_SPOOLMAN_SLOT` with a slot number and spool ID, with only a spool ID, or with `RESET=1`
- **THEN** the named slot, the loaded slot, or every slot is assigned or cleared, the assignment is saved, and the active spool is updated immediately
- **AND** a spool assigned to a slot leaves any other slot, and `RESET=1` also forgets every tag's spool
- **AND** without parameters the command lists the assignments and the loaded slot, and names a missing Moonraker Spoolman connection

### Requirement: Spoolman spools follow spool tags
On USB Boxes running the Valve Oil Box firmware, a spool assigned to a slot SHALL become the spool of the tag last read in that slot, a tag read in a slot SHALL give the slot that tag's spool, and tags SHALL be told apart by their UIDs without the UIDs being recorded. A tag Spoolman links to a spool SHALL have that spool, whatever Valve Oil had recorded for it, and the UID SHALL go only to the configured Spoolman.

#### Scenario: A tagged spool is inserted
- **WHEN** QIDI's read of a slot accepts a tag that has a spool
- **THEN** that spool becomes the slot's spool and leaves any other slot

#### Scenario: A tag linked in Spoolman is inserted
- **WHEN** QIDI's read of a slot accepts a tag that Spoolman 0.27 or later links to a spool, with or without any slot spools set
- **THEN** that spool becomes the tag's spool and the slot's, and leaves any other slot, once Spoolman answers
- **AND** an answer that arrives after the slot read again, the tag was read in another slot, or the operator gave the slot a spool changes nothing

#### Scenario: A spool with a new tag replaces a slot's spool
- **WHEN** QIDI's read of a slot accepts a tag that has no spool and Spoolman links to none, while any slot or tag has one
- **THEN** the slot's spool is cleared so the spool it held is not charged, the console says how to choose one, and Valve Oil UI lists the slot as needing a spool until one is given
- **AND** while Spoolman is asked, for at most 15 seconds, the console message and the listing wait for its answer

#### Scenario: Spoolman can't be asked
- **WHEN** Moonraker is not connected, has no Spoolman section, or Spoolman doesn't answer or predates tag links
- **THEN** the read uses the spools Valve Oil recorded for its tags, as for a tag Spoolman links to nothing

#### Scenario: A read finds no tag
- **WHEN** QIDI's read of a slot ends without accepting a tag, or its two confirming reads came from different tags
- **THEN** no slot's spool changes

### Requirement: QIDI Box processor temperature
Valve Oil's configuration SHALL provide a temperature sensor named `BoxN_MCU` for the processor of each USB QIDI Box Klipper is configured with, numbered as that Box's MCU, and none when no Box is configured. These sensors SHALL set no temperature limits.

#### Scenario: One sensor per configured Box
- **WHEN** Klipper starts with zero to four USB Boxes configured
- **THEN** Fluidd's temperature card and graph show one `BoxN_MCU` sensor for each of them and no others

#### Scenario: A Box processor temperature never stops a print
- **WHEN** a Box processor temperature reads unusually high or low
- **THEN** the reading is reported and no shutdown or print error results from it

### Requirement: Optional QIDI Box link monitor evidence
The optional QIDI Box link monitor SHALL stay inert until its saved variable enables it. While enabled, it SHALL record each Box's reset reason labeled with the Box that reported it, link counters and print, heater, and Box processor temperature context for up to four Boxes, and, at the first link-failure line in `klippy.log`, each Box's recent sent and received messages with their times together with the kernel USB lines.

#### Scenario: Reset reasons name the reporting Box
- **WHEN** the monitor is enabled on a printer with two or more Boxes and Klipper connects
- **THEN** each Box's reset reason is recorded under that Box's name

#### Scenario: A link failure records what preceded it
- **WHEN** the monitor is enabled and `klippy.log` reports `Got EOF when reading from device`, `Timeout with MCU`, or `shutdown:`
- **THEN** the monitor log gains, once per Klipper connection, each Box's recent message history with host times, a clock reference for aligning them with kernel times, and the recent kernel USB lines

#### Scenario: Disabled monitor records nothing
- **WHEN** the monitor's saved variable is absent or false
- **THEN** no monitor log is written and printing is unaffected

### Requirement: QIDI RS-485 device evidence
Valve Oil's configuration SHALL detect QIDI RS-485 Boxes, buffers, and racks without changing how QIDI's code talks to them. Once detected, it SHALL record RS-485 frames in both directions, QIDI's RS-485 log lines, and status changes outside `klippy.log`, keep a shareable report current, and ask once per Klipper start for an issue. Chip ids and USB serial numbers SHALL be salted hashes. `VO_RS_BOX_REPORT` SHALL write the report on demand.

#### Scenario: Printer without RS-485 hardware
- **WHEN** no RS-485 adapter, device, or non-Klipper USB serial adapter is present
- **THEN** no RS-485 log, report, or salt file is written unless `VO_RS_BOX_REPORT` runs
- **AND** QIDI's code retries its missing adapter every 30 s instead of every 2 s, and detection runs every minute instead of every 10 s, until RS-485 hardware is seen

#### Scenario: RS-485 hardware is attached
- **WHEN** QIDI's RS-485 code opens its adapter, an RS-485 device registers or sends traffic, or a non-Klipper USB serial adapter appears
- **THEN** every frame in both directions is recorded with its time, address, command, and payload, identical repeats are counted rather than repeated, and the console asks once for an issue with the report and log

#### Scenario: Only saved RS-485 Box ids or leases
- **WHEN** saved variables hold RS-485 Box ids or address leases and nothing else points to RS-485 hardware
- **THEN** nothing is recorded and the console asks for nothing, and a report written by `VO_RS_BOX_REPORT` lists them with the ids as salted hashes

### Requirement: RS-485 report keeps Klipper's main loop free
Keeping the RS-485 report current, and writing it for `VO_RS_BOX_REPORT`, SHALL hold Klipper's main loop only to read the printer's state. Hashing QIDI's modules, reading the kernel log, and writing the report SHALL happen outside it, and the hashes and kernel log SHALL be read again only when the modules or the USB serial devices change.

#### Scenario: Report rewritten while recording
- **WHEN** RS-485 hardware is being recorded and the report is due
- **THEN** Klipper's main loop reads the printer's state and moves on, and the report file is written without holding it

#### Scenario: Report asked for
- **WHEN** `VO_RS_BOX_REPORT` runs, while printing or not
- **THEN** it reads the kernel log again and writes the report outside Klipper's main loop, and answers once the report is written
- **AND** the report at shutdown reads the kernel log again and is written before Klipper goes on

### Requirement: QIDI RS-485 code stays off Klipper MCU ports
Valve Oil's configuration SHALL keep QIDI's RS-485 code from opening a serial port that belongs to a Klipper MCU, and SHALL say in the console how to fix `[box485] serial_port`.

#### Scenario: `[box485]` points at a Klipper MCU
- **WHEN** `[box485] serial_port` resolves to the port of a configured `[mcu]` or names a Klipper USB device
- **THEN** QIDI's RS-485 code never opens it, Klipper keeps that MCU's connection, and the console names the MCU and the stock `serial_port` value

### Requirement: Missing RS-485 adapter is logged hourly
QIDI's `Can not find 485 device` SHALL reach `klippy.log` at most once an hour, with the number of lines held back since the last one.

#### Scenario: No RS-485 adapter is attached
- **WHEN** QIDI's RS-485 code looks for its adapter every 2 seconds and doesn't find it
- **THEN** `klippy.log` gains one `Can not find 485 device` line an hour, the later ones with a repeat count

### Requirement: QIDI Box heater refresh
Valve Oil's configuration SHALL give each USB QIDI Box heater QIDI's 5 s heater limit on the Box MCU, with QIDI's Klipper or Valve Oil's, and SHALL make it resend an unchanged output at most about one second after the last one it sent, so that a Klipper main-loop stall of up to about three seconds does not let that limit expire. Other heaters, their limits, and heater verification SHALL be unchanged.

#### Scenario: Steady Box heater through a host stall
- **WHEN** a Box heater holds a steady output, including full power, and Klipper's main loop stalls for up to about three seconds
- **THEN** the Box heater output is refreshed before its MCU limit expires and the Box stays connected

#### Scenario: Box heater limit on Valve Oil's Klipper
- **WHEN** Valve Oil's Klipper configures the Box MCUs
- **THEN** each Box heater's limit is 5 s, and the bed, chamber, and extruder heaters keep Valve Oil's Klipper's limit

#### Scenario: Other heaters keep Klipper's timing
- **WHEN** the extruder, bed, or chamber heater holds a steady output
- **THEN** it is resent on Klipper's normal schedule

### Requirement: QIDI Box heater switching speed
Valve Oil's configuration SHALL let the saved variable `vo_box_heater_pwm_cycle_time` set the PWM cycle time of every USB QIDI Box heater, from 0.01 s to 0.1 s and no longer than the heater sensor's report time, taking effect when Klipper next configures the Box MCUs. Without the variable, or with any other value, Box heaters SHALL keep QIDI's 0.1 s. Other heaters SHALL be unchanged.

#### Scenario: Faster Box heater switching
- **WHEN** `vo_box_heater_pwm_cycle_time` is `0.02` and Klipper restarts
- **THEN** each USB Box heater is configured with a 0.02 s cycle and the bed, chamber, and extruder heaters keep theirs

#### Scenario: Unusable setting
- **WHEN** `vo_box_heater_pwm_cycle_time` is missing, not a number, or outside 0.01 s to 0.1 s
- **THEN** Box heaters keep a 0.1 s cycle and `klippy.log` says why for a value that was set

### Requirement: Timed QIDI Box heat
On USB QIDI Boxes, Valve Oil configuration SHALL run QIDI's drying start commands (`BOX_START_DRYING`, and `ENABLE_BOX_DRY` where the firmware has it) as timed heat, which sets the Box heater target and turns it off once the time has run. QIDI's drying timer and its slot turns SHALL NOT run. The printer's status SHALL report when each timed heat ends. Prints and timed heat SHALL NOT refuse each other's start.

#### Scenario: Print started during a timed heat
- **WHEN** a print starts while Box 1 heats with 3 hours left
- **THEN** the print starts, and Box 1 keeps its target and its end time

#### Scenario: Timed heat started during a print
- **WHEN** `BOX_START_DRYING BOX=2 TEMP=50 TIME=8` runs while a print runs or is paused
- **THEN** Box 2's heater target is 50 °C and its heat ends 8 hours later, and the print carries on

#### Scenario: Drying stopped
- **WHEN** `BOX_STOP_DRYING`, or `DISABLE_BOX_DRY` where the firmware has it, runs for a Box on a timer
- **THEN** that Box's heater target is set to 0 and its timer ends

#### Scenario: The time runs out
- **WHEN** a timed heat's time runs out, with or without a print running
- **THEN** that Box's heater target is set to 0 and nothing else changes

#### Scenario: The heater set by another command
- **WHEN** a Box heater target on a timer is set to 0 by any command other than print end, cancel, or Klipper's idle timeout
- **THEN** its timer ends
- **AND** a target set to another nonzero value keeps the timer running at the new target

#### Scenario: A print ends, is cancelled, or the printer goes idle
- **WHEN** a print ends or is cancelled, or Klipper's idle timeout runs, while Box 1 heats on a timer and Box 2 heats without one
- **THEN** Box 2's heater target is 0 afterwards, and Box 1 keeps its target and its end time

#### Scenario: Started again
- **WHEN** a drying start command runs for a Box that already heats on a timer
- **THEN** its target and end time are replaced by the new ones

#### Scenario: Klipper restart or power loss
- **WHEN** Klipper starts again after a restart or a power loss during a timed heat
- **THEN** no Box heats or turns a spool until an operator starts it again, including when QIDI's saved drying record says a Box was drying

### Requirement: Turning empty QIDI Box slots' spools while the Box heats
While a USB QIDI Box heater has a nonzero target, Valve Oil configuration SHALL turn each empty slot of that Box back 25 mm at 20 mm/s every 300 s, one slot at a time, starting 300 s after the target is set. A slot is empty only when its saved vendor state is `0`, it is neither `slot_sync` nor `last_load_slot`, and its inlet sensor reads no filament. Turns SHALL NOT hold back or reorder toolhead motion.

#### Scenario: Box heat on during a print
- **WHEN** a print runs from a Box slot with that Box's heater target set, and other slots of the Box hold spools with no filament fed
- **THEN** each of those slots turns its spool every 300 s, scheduled on the slot motor's own motion queue after every step Klipper has already generated, and the print does not pause or slow
- **AND** slots with filament at the inlet, parked at the hub, or loaded do not move

#### Scenario: Turning switched off or not due
- **WHEN** the Box heater target is 0, the print is paused, or a vendor Box task or tool change is running
- **THEN** no slot of that Box starts a turn

#### Scenario: The motor after a turn
- **WHEN** a turn has run
- **THEN** the slot motor is handed back to the vendor Box code, disabled again if it was disabled
- **AND** a motor the vendor Box code took during the turn stays enabled and gets its vendor kinematics back once the vendor's moves have run

### Requirement: QIDI Box humidity warning
When a print's vendor Box print start (`BOX_PRINT_START EXTRUDER=`) or tool change (`T_MANAGER T=`) takes a QIDI Box slot whose filament type takes up moisture, while that Box's `aht20_f heater_box<N>` humidity is at or above `vo_box_humidity_threshold`, Valve Oil configuration SHALL warn in the console and as a printer warning, unless `vo_box_humidity_warning` is `0`. The vendor command SHALL run unchanged, and the check SHALL NOT wait, pause, stop, heat, or start drying.

#### Scenario: Moisture-sensitive filament in a humid Box
- **WHEN** a print's tool change takes slot 1C, whose filament type is PETG, while Box 1 reads 52 % humidity with the default warning level
- **THEN** the console and the printer warnings name Box 1, 1C, the filament, and 52 %
- **AND** the tool change and the print run as they would without the check

#### Scenario: No warning
- **WHEN** the slot's filament type is PLA, ABS, or ASA, the Box reads below the warning level, the tool prints from the external spool, the tool change comes outside a print, or `vo_box_humidity_warning` is `0`
- **THEN** nothing is said and no printer warning is raised

### Requirement: QIDI Box humidity warning slots and filament types
The humidity warning SHALL map a tool to its slot by `value_t<tool>`. A tool without a mapping SHALL map to `slot<tool>` where the vendor `multi_color_controller` is loaded, and to the external spool otherwise, which SHALL NOT be checked. A filament type takes up moisture when its family, the part of the vendor filament type before its first dash or space, is PA, PA6, PA11, PA12, PAHT, PPA, UltraPA, PET, PETG, TPU, TPE, TPEE, PEBA, PVA, BVOH, PC, or PPS.

#### Scenario: Unmapped tool without the multi-color controller
- **WHEN** a print's tool change takes a tool with no `value_t<tool>` on firmware without the vendor `multi_color_controller`
- **THEN** the tool is taken as the external spool and nothing is checked

#### Scenario: Filament kinds share their family
- **WHEN** the slot's filament type is PETG-CF, PA12-CF, or TPU-AERO 64D in a humid Box
- **THEN** it warns as PETG, PA12, or TPU would

### Requirement: QIDI Box humidity warning level, lifetime, and report
The warning level SHALL be the saved variable `vo_box_humidity_threshold` from 10 to 90 % RH, and 40 otherwise. A humidity warning SHALL last until the next print start, until that Box's humidity falls below the warning level, or until the check is turned off. `VO_BOX_HUMIDITY` SHALL report each Box's humidity, temperature, time at or above the warning level, and drying state, and both settings.

#### Scenario: Box dries after the print
- **WHEN** a print raised a humidity warning for Box 1 and Box 1 then reads below the warning level
- **THEN** the warning is gone

### Requirement: Box temperatures in status updates
Valve Oil's status update pass SHALL report each Box's `box_extras` `aht20_temp` as its last reported value until the reading moves 0.1 °C from it. Macros SHALL read the current value.

#### Scenario: Box temperature wobble
- **WHEN** a Box's temperature changes by less than 0.1 °C from the value last reported and nothing else in the Box status changes
- **THEN** no `box_extras` update is sent; once it moves 0.1 °C, or another Box field changes, the update carries the Box list with the temperatures last reported or newly moved

### Requirement: Box heater sensors stop polling after a shutdown
Once Klipper has shut down, a failed read of a Box heater's AHT20 SHALL stop that sensor's polling instead of raising, so Klipper stays in its shutdown state with the original reason. While Klipper is not shut down, sensor read errors SHALL propagate unchanged.

#### Scenario: Box stays connected through a shutdown
- **WHEN** Klipper shuts down while a Box running the shutdown-fix firmware stays connected and refuses sensor reads
- **THEN** Klipper remains in its shutdown state showing the original reason and does not restart itself

### Requirement: QIDI Box reads vendor spool tags
On a USB Box running the Valve Oil Box firmware, Valve Oil configuration SHALL answer QIDI's RFID reads by reading the tag according to its type, decoding Anycubic, Elegoo, Bambu Lab, Creality, TigerTag, and OpenTag3D tags to a filament database ID and colors, and handing QIDI's parser the result in QIDI's v1 layout. QIDI's confirmation, slot saving, and clients SHALL stay unchanged, and a Box on any other firmware SHALL keep QIDI's read.

#### Scenario: QIDI spool is recognized
- **WHEN** QIDI reads a Box slot holding a QIDI-tagged spool
- **THEN** the slot's filament and color are set exactly as QIDI's own read sets them

#### Scenario: Anycubic or Elegoo spool is recognized
- **WHEN** QIDI reads a Box slot holding an Anycubic or Elegoo spool whose tag passes the reader
- **THEN** the slot's filament is the database entry with that brand and material name, falling back to the brand's base material, then Generic's entry by name, then a Generic or QIDI entry of that material type, and its color is the tag's

#### Scenario: TigerTag or OpenTag3D spool is recognized
- **WHEN** QIDI reads a Box slot holding a spool with a TigerTag or OpenTag3D tag that passes the reader
- **THEN** the slot's filament is found from the tag's brand and material as for Anycubic and Elegoo spools, and its colors are the tag's up to four

#### Scenario: Bambu Lab spool is recognized
- **WHEN** QIDI reads a Box slot holding a Bambu Lab spool whose tag passes the reader
- **THEN** the tag is read with the MIFARE keys derived from its UID, or the default key on a copy written to a blank tag, and never written
- **AND** the slot's filament is the database entry named for the tag's Bambu filament ID, falling back to the tag's material name as for other brands, and its colors are the tag's one or two colors

#### Scenario: Creality spool is recognized
- **WHEN** QIDI reads a Box slot holding a Creality spool whose tag passes the reader
- **THEN** the tag is opened with the MIFARE key Creality derives from its UID, as key A or key B, or the default key on a copy, and its encrypted record is decrypted and never written
- **AND** the record's material code picks the Creality or Generic filament it names

#### Scenario: Bambu copy opens with QIDI's key
- **WHEN** QIDI's default-key login opens a tag whose block 4 holds text rather than a QIDI block
- **THEN** the tag is read as a Bambu Lab tag, and its text is never handed to QIDI's parser

#### Scenario: Unusable tag is not misread
- **WHEN** the tag opens with none of the known MIFARE keys, or its layout is not recognized
- **THEN** QIDI's parser receives empty data, never an earlier tag's, and the slot keeps its saved filament

#### Scenario: Tag leaves the reader mid-read
- **WHEN** a tag stops answering partway through its read
- **THEN** QIDI's parser receives no tag, so QIDI keeps polling

#### Scenario: Stock Box firmware
- **WHEN** a Box runs QIDI's firmware or the earlier shutdown-fix build
- **THEN** RFID reads behave exactly as stock

### Requirement: Startup tag read waits for the vendor Box controller
Valve Oil's configuration SHALL keep `INIT_RFID_READ` from raising an internal error when it runs before the vendor Box controller's ready callback, by running the vendor command once the controller has its saved variables and Box adapter. If the controller has neither within 60 seconds, or Klipper shuts down first, the startup read SHALL be left out and logged.

#### Scenario: Startup read runs before the controller is ready
- **WHEN** the vendor startup macro runs `INIT_RFID_READ` before the vendor Box controller's ready callback has run
- **THEN** Klipper does not shut down
- **AND** the vendor `INIT_RFID_READ` runs once after the controller is ready

#### Scenario: Controller is ready
- **WHEN** `INIT_RFID_READ` runs after the vendor Box controller's ready callback
- **THEN** the vendor command runs at once, unchanged

### Requirement: Startup tag read during an install
While an install runs on the current boot, Valve Oil's configuration SHALL leave out `INIT_RFID_READ` with a console line saying so, and the read SHALL run again from the next Klipper start after the install ends or the printer reboots. With a Box configured, the console SHALL say when the startup read starts and how long it took, and an install waiting for Klipper to be ready and idle SHALL say when it is waiting for that read.

#### Scenario: Klipper restarts during an install
- **WHEN** an install restarts Klipper and the vendor startup macro runs `INIT_RFID_READ`
- **THEN** the vendor read does not run, and the console says it is skipped until the next Klipper start

#### Scenario: Install interrupted by a reboot
- **WHEN** an install ends without finishing and the printer reboots
- **THEN** the startup read runs at the next Klipper start

### Requirement: Vendor filaments in QIDI's database
At each Klipper start, Valve Oil configuration SHALL add to every QIDI `filament-*.json` the catalog's Anycubic, Elegoo, Bambu Lab, and Creality 1.75 mm filaments for that nozzle size that the file lacks. Except as the nozzle limit requirement below says, it MUST NOT change or remove existing entries, and MUST NOT add an entry whose name or filament ID is already present. Catalog IDs SHALL use `QFX`, `QFY`, `QFZ`, and `QFW` and SHALL never be reassigned.

#### Scenario: Database after a QIDI update
- **WHEN** a QIDI firmware update has replaced the filament files and Valve Oil's configuration is installed again
- **THEN** the next Klipper start adds the catalog filaments again, and QIDI's entries are unchanged

#### Scenario: QIDI already names the filament
- **WHEN** QIDI's stock database has an entry with a vendor filament's name, such as Bambu ABS
- **THEN** the catalog leaves that filament out, and its tags set QIDI's entry

#### Scenario: Operator entry with the same name
- **WHEN** the database already has an entry with a catalog filament's name or ID
- **THEN** that entry is kept and the catalog filament is not added

### Requirement: Filaments the nozzle cannot reach
At each Klipper start, Valve Oil configuration SHALL move out of every QIDI `filament-*.json` each entry whose nozzle maximum (`int(nozzle_temperature[1])`) is above the printer's `[extruder]` `max_temp`, and SHALL NOT add a catalog filament above it. Each moved entry that is not the catalog's own SHALL be recorded, with the entry before it, in `~/printer_data/.vo_removed_filaments.json` before its file is written.

#### Scenario: No readable record
- **WHEN** the record can't be read or written
- **THEN** no entry is moved out

#### Scenario: Limit reaches a recorded entry
- **WHEN** Klipper starts with a `max_temp` that reaches a recorded entry, or Valve Oil is uninstalled
- **THEN** the entry goes back after the entry recorded before it, unless its name or filament ID has been taken, and leaves the record

#### Scenario: Smart 5
- **WHEN** Klipper starts on a Smart 5, whose `max_temp` is 315 °C, with QIDI's list holding PPS-CF at 300–350 °C
- **THEN** PPS-CF is moved out of every nozzle size's file and recorded, and the catalog's filaments above 315 °C are not added

#### Scenario: Firmware update puts QIDI's list back
- **WHEN** a QIDI firmware update has replaced the filament files
- **THEN** the next Klipper start moves the same entries out again and records QIDI's new copies

### Requirement: Spool tag reports
Valve Oil's configuration SHALL save a report in Klipper's log folder for each distinct tag a Box with the Valve Oil Box firmware reads but cannot use, and `VO_BOX_RFID_REPORT SLOT=`, also answering to its earlier name `TLTG_BOX_RFID_REPORT`, SHALL read a slot's tag without slot motion into a report. Reports MUST NOT contain tag UID bytes.

#### Scenario: Unknown tag during a QIDI read
- **WHEN** QIDI reads a tag whose layout is unknown, that opens with no known key, or whose type is unsupported
- **THEN** one report with the tag's type and readable data is saved for that tag contents

#### Scenario: Report on request
- **WHEN** an operator runs `VO_BOX_RFID_REPORT` and turns the spool past the slot's reader
- **THEN** the full readable tag memory and its decoding are saved without the spool's serial number, and the console names the file

### Requirement: Writing a slot's filament to a spool tag
On a USB Box running the Valve Oil Box firmware, Valve Oil configuration SHALL, on operator request, write a filament from the printer's filament database, by default the slot's own, and up to four colors to the tag of the spool in that slot, then read the tag back and report whether the write took. It MUST NOT write a tag that is locked, a Bambu Lab tag, or a tag holding another brand's data.

#### Scenario: Blank tag is written
- **WHEN** an operator asks to write a slot's filament and a spool with a blank MIFARE Classic 1K or NTAG213/215/216 tag comes past the slot's reader
- **THEN** the tag holds the filament and colors, the read-back confirms it, and QIDI's next read of that spool sets the slot from it

#### Scenario: Tag in QIDI's layout is written
- **WHEN** an operator asks to write a slot's filament to a tag holding QIDI's original material, color, and maker codes padded with zeros or `0xFF`, as QIDI's spools and other tag apps write them, opened with the default key or QIDI's `D3F7D3F7D3F7`
- **THEN** the tag holds the filament and colors, the read-back confirms it, and QIDI's next read of that spool sets the slot from it
- **AND** a tag whose QIDI block sits beside other data is not written

#### Scenario: Empty slot's spool is turned
- **WHEN** the slot is empty and its spool sits on the rollers with no filament fed
- **THEN** the slot's motor turns the spool backward until the tag is written or about one turn has passed

#### Scenario: Slot with filament fed
- **WHEN** filament is fed from the slot
- **THEN** no slot motor moves, and the operator turns the spool by hand while the write waits for the tag

#### Scenario: Tag names an entry this printer holds under another ID
- **WHEN** a written tag carries its entry's name and this printer's filament database has an entry of that name with another ID
- **THEN** reading the spool sets the slot to this printer's entry for that name

#### Scenario: Tag can't be written
- **WHEN** the tag is locked, is a Bambu Lab tag, holds another brand's data, or leaves the field before the read-back confirms the write
- **THEN** no further data is written and the console says why

#### Scenario: Box without the Valve Oil Box firmware
- **WHEN** an operator asks to write a tag in a Box on any other firmware
- **THEN** nothing is written and the console says the Box firmware is needed
