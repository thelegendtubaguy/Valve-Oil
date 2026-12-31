# Spec Delta

## ADDED Requirements

### Requirement: Spool library on the printer
While spools are kept on the printer, Valve Oil SHALL count the filament used from the spool in each QIDI Box slot and from the external spool, with or without a Box, without asking the operator anything or writing to the console. A spool's use SHALL be the grams its extruded length makes, from a typical density for its material and a 1.75 mm diameter. The library MUST NOT delay, pause, or fail a print, or stop Klipper or Moonraker from starting.

#### Scenario: A spool is used for the first time
- **WHEN** a slot whose spool the library doesn't know is loaded, or the external spool is
- **THEN** the library starts counting a new spool with the slot's filament and colors, and with its tag when it has one

#### Scenario: A tagged spool comes back
- **WHEN** a tagged spool is taken out, and its tag is later read in any slot or by the USB tag reader
- **THEN** its use carries on from where it was, however long it was out

#### Scenario: An untagged spool is taken out
- **WHEN** a Box slot's untagged spool is taken out
- **THEN** a spool the operator gave a weight is kept to pick when it goes back in, and one without is dropped
- **AND** a spool that runs out while loaded is charged for the filament still feeding first

#### Scenario: The external spool is changed
- **WHEN** the external spool is changed for an untagged one
- **THEN** use is counted on the same spool until the operator starts a new one, since the printer can't tell

#### Scenario: A slot's filament is corrected
- **WHEN** the operator changes the filament or color of a slot whose spool is counted
- **THEN** the spool takes them too

#### Scenario: The library doesn't answer
- **WHEN** the library's service is stopped or restarts, or its file can't be read, including during a print or pause
- **THEN** the print carries on, the slots show no use, and a file that can't be read is left as it is
- **AND** use of a spool already in its slot is charged once the library answers, unless Moonraker restarted first
- **AND** a slot loaded meanwhile is counted from when the library answers

#### Scenario: Power is lost
- **WHEN** the printer loses power during a print
- **THEN** the library opens again with every spool, missing at most the last few minutes of use

#### Scenario: Update and uninstall
- **WHEN** Valve Oil is updated, or QIDI's firmware is, or Valve Oil is uninstalled and installed again
- **THEN** every spool is still in the library

#### Scenario: Another device asks for the library
- **WHEN** a device on the network asks the printer for the library without going through Moonraker
- **THEN** it can't read or change it

### Requirement: A slot shows its spool's use
While spools are kept on the printer, Valve Oil UI and the VO screen SHALL each show the use of a slot's spool where they show the slot's filament, and of the external spool where they show that. Neither SHALL add a card, warning, or question for it, and Fluidd SHALL show and ask nothing about it.

#### Scenario: No weight entered
- **WHEN** a slot's spool has no starting weight
- **THEN** both UIs show the grams used from it

#### Scenario: Weight entered
- **WHEN** a slot's spool has a starting weight
- **THEN** both UIs show the grams left on it, never below 0

#### Scenario: Nothing counted yet
- **WHEN** a slot has filament whose spool hasn't been loaded or known before
- **THEN** both UIs show the slot as they do with spools turned off, and its spool can still be opened

### Requirement: Changing the library's spools
From a slot or the external spool, Valve Oil UI and the VO screen SHALL each let an operator set the starting weight and the filament left of its spool, start a new spool, give it an earlier spool, and delete a spool.

#### Scenario: Setting a weight
- **WHEN** an operator enters what's left on a spool, its starting weight, or both, including while a print uses it
- **THEN** both UIs show what's left without a reload, and later use is taken off it
- **AND** with only what's left entered, the starting weight is that plus what was used

#### Scenario: Starting a new spool
- **WHEN** an operator starts a new spool for a slot or the external spool
- **THEN** its use starts from 0 on a new spool, which takes over the slot's tag when it has one

#### Scenario: Giving a slot an earlier spool
- **WHEN** an operator picks an earlier spool for a slot
- **THEN** the slot has that spool and its filament, any other slot loses it, and a tag read in the slot becomes that spool's

#### Scenario: The spool's filament was changed since
- **WHEN** an operator picks an earlier spool whose filament was renamed in the filament library
- **THEN** the slot gets that filament under its new name
- **AND** when the filament was deleted, the slot gets one as for a Spoolman spool, and never a later filament that was given the same ID

#### Scenario: Finding an earlier spool
- **WHEN** an operator opens the earlier spools
- **THEN** the most recently used come first, more follow as the operator scrolls, and a search by number, brand, name, or material covers all of them

#### Scenario: Deleting a spool
- **WHEN** an operator deletes a spool and confirms
- **THEN** it is gone from both UIs, and its number is never given to another spool

#### Scenario: A change can't be saved
- **WHEN** the library can't save a change, or the spool was deleted meanwhile
- **THEN** the UI says why and keeps what the operator entered

### Requirement: Size and speed of the spool library
The library SHALL take at most 100 bytes of storage for each spool, averaged over a large library. The time and memory used to read a tag, charge a spool, or show a page of spools SHALL NOT grow in step with the number of spools, anywhere on the printer or in either UI. Neither UI SHALL load the whole library.

#### Scenario: A million spools
- **WHEN** the library holds a million tagged spools
- **THEN** it takes at most 100 MB, and reading a tag, charging a spool, and opening or searching the earlier spools show no wait the operator would notice

#### Scenario: What a UI reads
- **WHEN** Valve Oil UI or the VO screen shows the slots
- **THEN** it reads only the slots' and the external spool's own spools
- **AND** the earlier spools are read a page at a time, only while they are open, and searched and sorted on the printer

#### Scenario: Printing
- **WHEN** a print uses the library's spools
- **THEN** each spool's use is written at most once a minute, and nothing is written while nothing is extruded

## MODIFIED Requirements

### Requirement: Moonraker Spoolman accounting for QIDI Box changes
Normal install and update SHALL patch QIDI's Moonraker Spoolman component, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: A newly active spool is charged from the current extruder position
- **WHEN** the active spool changes, including after Klipper restarts and before the toolhead reports a move
- **THEN** the new spool is charged for extrusion past the extruder position at the change, not past the furthest position the previous spool reached

#### Scenario: The Spoolman connection is not pinged on older Tornado
- **WHEN** Moonraker runs with Tornado older than 6.5
- **THEN** its Spoolman websocket is opened without keepalive pings

#### Scenario: A spool picked in Fluidd is the loaded slot's spool
- **WHEN** a client sets the active spool through Moonraker's Spoolman endpoint and Klipper reports a loaded slot through `vo_spool_library`
- **THEN** Moonraker passes the spool to `VO_SPOOL_LIBRARY` for that slot without delaying the response
- **AND** nothing is sent to Klipper when it has no `vo_spool_library` object or no loaded slot

#### Scenario: Klipper asks for a Box spool tag's spool
- **WHEN** `vo_spool_library` asks Moonraker for the spool of a tag UID read in a Box slot
- **THEN** Moonraker answers `_VO_SPOOL_LIBRARY_TAG` with the spool Spoolman lists that UID among the tags of, or with none when Spoolman is disconnected, fails, predates tag links, or links the UID to no spool
- **AND** a slot, tag, or UID that isn't in the form Klipper sends reaches neither Spoolman nor Klipper

#### Scenario: The Box reports a scan
- **WHEN** a Box slot accepts a confirmed tag and the connected Spoolman supports scans
- **THEN** Spoolman receives the UID from a stable reader shared by the same pair of slots on that printer
- **AND** a test, a tag write, a failed read and an unconfirmed UID report no scan

#### Scenario: An earlier release's patched file is updated
- **WHEN** Moonraker's Spoolman component holds an earlier release's patch, with or without the tag lookup
- **THEN** install and update add reader reporting and keep the rest of that patch

#### Scenario: Unrecognized Spoolman sources are preserved
- **WHEN** Moonraker's Spoolman component is missing or does not contain the reviewed source
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged patched file and restarts Moonraker

### Requirement: Configure Spoolman from Valve Oil
Valve Oil SHALL let an operator choose in Settings → Add-ons where spools are kept, which is on the printer, on an existing Spoolman server, or nowhere. A printer with neither a Spoolman server nor a saved choice SHALL keep them itself, and an install or update SHALL keep the choice. For a server it SHALL accept HTTP and HTTPS base URLs, including a reverse-proxy path prefix, without embedded credentials, query, or fragment.

#### Scenario: An idle printer applies a reachable address
- **WHEN** an operator saves a new, reachable server address while the printer is idle
- **THEN** Valve Oil changes only the `[spoolman]` server setting in Moonraker's configuration and requests a Moonraker restart
- **AND** the slots' Spoolman spools and unrelated settings are preserved

#### Scenario: Changing between the printer and a server
- **WHEN** an operator changes from the printer's library to a Spoolman server, or back, while the printer is idle
- **THEN** Moonraker restarts with the new choice, without a question about slots
- **AND** each slot has the spool it last had there, and one that has emptied since has none
- **AND** no slot is ever charged to the other's spool of the same number

#### Scenario: Spools are turned off
- **WHEN** an operator chooses to keep no spools while the printer is idle
- **THEN** Valve Oil removes Moonraker's `[spoolman]` section if there is one, keeps the rest of its configuration, and requests a Moonraker restart
- **AND** neither UI shows spools, and the library's spools are kept for when it is chosen again

#### Scenario: A save cannot safely proceed
- **WHEN** the address is invalid or unreachable, the saved choice no longer matches the operator's copy, or the printer is printing, paused, or its state cannot be verified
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

### Requirement: Spoolman spools follow the loaded QIDI Box slot
Valve Oil's configuration SHALL keep an operator-assigned Spoolman spool for each QIDI Box slot and the external spool, SHALL keep each spool in at most one slot, and SHALL make the loaded slot's spool Moonraker's active spool whenever the slot recorded as loaded changes. A Box slot QIDI records going from holding filament to empty SHALL lose its spool. The external spool has no inlet sensor and SHALL keep its spool.

#### Scenario: A slot is loaded
- **WHEN** at least one slot or tag has a spool and the slot recorded as loaded changes
- **THEN** that slot's spool becomes the active spool, or no spool is active when that slot has none
- **AND** the external spool's spool applies when no Box slot is loaded or the Box is disabled

#### Scenario: A spool is taken out of a Box slot
- **WHEN** at least one slot or tag has a spool and QIDI records a Box slot that isn't loaded going from holding filament to empty, by an eject or with the spool pulled out, including while Klipper was stopped
- **THEN** the slot loses its spool and the tag last read in it, the console names the spool it lost, and the slot isn't listed as needing a spool
- **AND** the spool stays its tag's, so the same spool put back gives the slot its spool again
- **AND** a spool given to an empty slot stays when it goes in, and a tag with no spool read in the slot then becomes that spool's

#### Scenario: The loaded slot runs out
- **WHEN** QIDI records the loaded Box slot empty, as when it runs out during a print
- **THEN** the slot keeps its spool, through a pause and a Klipper restart, so the filament already fed is charged to it
- **AND** it loses its spool once it is recorded holding filament again or stops being the loaded slot, unless it read a tag or was given a spool after it ran out

#### Scenario: No slot spools are assigned
- **WHEN** no slot and no tag has a spool
- **THEN** the active spool is left alone, and tag reads print nothing to the console
- **AND** clearing the last spool or tag, or `RESET=1`, clears the spool this feature made active, so extrusion stops being charged to a spool no slot has

#### Scenario: Moonraker is unavailable
- **WHEN** Moonraker is not connected or has no Spoolman section
- **THEN** the change is applied once Moonraker accepts it, without console errors

#### Scenario: Assigning spools
- **WHEN** the operator runs `VO_SPOOL_LIBRARY`, also answering to its earlier names `VO_SPOOLMAN_SLOT` and `TLTG_SPOOLMAN_SLOT`, with a slot number and spool ID, with only a spool ID, or with `RESET=1`
- **THEN** the named slot, the loaded slot, or every slot is assigned or cleared, the assignment is saved, and the active spool is updated immediately
- **AND** a spool assigned to a slot leaves any other slot, and `RESET=1` also forgets every tag's spool
- **AND** without parameters the command lists the assignments and the loaded slot, and names a missing Moonraker Spoolman connection

#### Scenario: A spool is deleted
- **WHEN** a spool a slot or tag has is deleted while Moonraker is connected to Spoolman or the library, including during a print or pause
- **THEN** the slot and the tag no longer have it, and the print carries on

### Requirement: Spoolman spools follow spool tags
On USB Boxes running the Valve Oil Box firmware, and for the external spool read on a USB tag reader, a spool assigned to a slot SHALL become the spool of the tag last read in that slot, a tag read in a slot SHALL give the slot that tag's spool, and tags SHALL be told apart by their UIDs. A tag Spoolman links to a spool SHALL have that spool, whatever Valve Oil had recorded for it, and the UID SHALL be kept only by the configured Spoolman or the printer's spool library.

#### Scenario: A tagged spool is inserted
- **WHEN** QIDI's read of a slot accepts a tag that has a spool, or the USB tag reader applies one to the external spool
- **THEN** that spool becomes the slot's spool and leaves any other slot

#### Scenario: A tag linked in Spoolman is inserted
- **WHEN** QIDI's read of a slot accepts a tag that Spoolman 0.27 or later links to a spool, or the USB tag reader applies one to the external spool, with or without any slot spools set
- **THEN** that spool becomes the tag's spool and the slot's, and leaves any other slot, once Spoolman answers
- **AND** an answer that arrives after the slot read again, the tag was read in another slot, or the operator gave the slot a spool changes nothing

#### Scenario: A spool with a new tag replaces a slot's spool
- **WHEN** QIDI's read of a slot accepts a tag, or the USB tag reader applies one to the external spool, that has no spool and Spoolman links to none, while any slot or tag has one and no new spool is registered, other than the first read after a spool given to the empty slot goes in
- **THEN** the slot's spool is cleared so the spool it held is not charged, the console says how to choose one, and Valve Oil UI lists the slot as needing a spool until one is given
- **AND** while Spoolman is asked, for at most 15 seconds, the console message and the listing wait for its answer

#### Scenario: Spoolman can't be asked
- **WHEN** Moonraker is not connected, has no Spoolman section, or Spoolman doesn't answer or predates tag links
- **THEN** the read uses the spools Valve Oil recorded for its tags, as for a tag Spoolman links to nothing

#### Scenario: A read finds no tag
- **WHEN** QIDI's read of a slot ends without accepting a tag, or its two confirming reads came from different tags, or the USB tag reader's tag is taken away
- **THEN** the read changes no slot's spool

#### Scenario: A new spool in an empty inventory
- **WHEN** automatic creation is enabled and Spoolman confirms the tag is unlinked, the Box or the USB tag reader identifies the filament and the starting weight is known
- **THEN** Spoolman gains one tagged spool and any missing vendor and filament, and both interfaces show the assignment for that slot
- **AND** a later read reuses the spool and its remaining weight, even in a different slot

#### Scenario: Choosing how to register new spools
- **WHEN** Spoolman is configured
- **THEN** Valve Oil UI and the VO screen let the operator turn automatic creation on or off and set an optional starting weight in grams for all slots
- **AND** creation starts off, turning it off keeps the starting weight, and both interfaces show the printer's saved choice after a reconnect or restart

#### Scenario: A missing weight
- **WHEN** neither the operator nor the matching filament in Spoolman supplies a starting weight
- **THEN** Valve Oil creates no vendor, filament or spool and leaves the unlinked tag as New spool for manual selection without prompting for grams

#### Scenario: Preserving ownership
- **WHEN** creation is off, a tag belongs to a filament or archived spool, the tag already has a local assignment, or the lookup is inconclusive
- **THEN** no new spool is created and no existing remote link is replaced
- **AND** an operator can still assign an existing spool, and with registration enabled a fresh unlinked tag can be linked to that choice

#### Scenario: A registration is interrupted
- **WHEN** a service disconnects or restarts during registration, including during a print or pause
- **THEN** printing and slot reads continue, no unconfirmed new assignment takes effect and another scan cannot blindly repeat an uncertain spool creation

#### Scenario: A tag's UID stays private
- **WHEN** a tag is read or becomes a spool's
- **THEN** its UID appears in no log, saved variable, or support bundle
