# Spec Delta

## MODIFIED Requirements

### Requirement: Configure Spoolman from Valve Oil
Valve Oil SHALL let an operator choose in Settings where spools are kept, which is on the printer or on an existing Spoolman server. A printer without a Spoolman server SHALL keep them itself, and an install or update SHALL keep the choice. Spools SHALL always be kept in one of the two. For a server it SHALL accept HTTP and HTTPS base URLs, including a reverse-proxy path prefix, without embedded credentials, query, or fragment.

#### Scenario: An idle printer applies a reachable address
- **WHEN** an operator saves a new, reachable server address while the printer is idle
- **THEN** Valve Oil changes only the `[spoolman]` server setting in Moonraker's configuration and requests a Moonraker restart
- **AND** the slots' Spoolman spools and unrelated settings are preserved

#### Scenario: Changing between the printer and a server
- **WHEN** an operator changes from the printer's library to a Spoolman server, or back, while the printer is idle
- **THEN** Moonraker restarts with the new choice, without a question about slots
- **AND** each slot has the spool it last had there, and one that has emptied since has none
- **AND** no slot is ever charged to the other's spool of the same number

#### Scenario: Spools turned off in an earlier version
- **WHEN** Valve Oil is updated on a printer whose operator had turned spools off
- **THEN** the printer keeps its spools itself, with those its library already had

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

### Requirement: The Spoolman setup card reads on events
The Spoolman setup card SHALL read its state when it opens, when Moonraker reports a change in its Spoolman connection or reconnects, when a print starts or ends, and when the tab is shown again. After a save it SHALL read every 3 seconds for up to a minute, until the saved address connects.

#### Scenario: Settings left open
- **WHEN** an operator leaves Settings → Filament and Box open with Spoolman connected and nothing changes
- **THEN** the card reads its state once

### Requirement: Changing the library's spools
From a slot or the external spool, Valve Oil UI and the VO screen SHALL each let an operator set the starting weight and the filament left of its spool, start a new spool, give it another spool the library has, and delete a spool. Each SHALL also have a Spools page in its main navigation while spools are kept on the printer or a Spoolman server. With the library, an operator can set the weights of any spool there and delete it.

#### Scenario: Setting a weight
- **WHEN** an operator enters what's left on a spool, its starting weight, or both, including while a print uses it
- **THEN** both UIs show what's left without a reload, and later use is taken off it
- **AND** with only what's left entered, the starting weight is that plus what was used

#### Scenario: Starting a new spool
- **WHEN** an operator starts a new spool for a slot or the external spool
- **THEN** its use starts from 0 on a new spool, which takes over the slot's tag when it has one

#### Scenario: Giving a slot an earlier spool
- **WHEN** an operator picks a spool from the library for a slot
- **THEN** the slot has that spool and its filament, any other slot loses it, and a tag read in the slot becomes that spool's

#### Scenario: The spool's filament was changed since
- **WHEN** an operator picks a spool whose filament was renamed in the filament library
- **THEN** the slot gets that filament under its new name
- **AND** when the filament was deleted, the slot gets one as for a Spoolman spool, and never a later filament that was given the same ID

#### Scenario: Finding an earlier spool
- **WHEN** an operator opens the Spools page, or the list to choose a slot's spool from
- **THEN** the most recently used come first, more follow as the operator scrolls, and a search by number, brand, name, or material covers all of them

#### Scenario: A slot's spool with no tag and no weight
- **WHEN** a slot counts on a spool that has neither a tag nor an entered weight
- **THEN** the Spools page lists it while the slot has it

#### Scenario: Deleting a spool
- **WHEN** an operator deletes a spool and confirms
- **THEN** it is gone from both UIs, and its number is never given to another spool

#### Scenario: A change can't be saved
- **WHEN** the library can't save a change, or the spool was deleted meanwhile
- **THEN** the UI says why and keeps what the operator entered

#### Scenario: A spool in no slot
- **WHEN** an operator opens a spool that is in no slot on the Spools page
- **THEN** its weights can be changed and it can be deleted, without putting it in a slot

#### Scenario: Spools kept on a Spoolman server
- **WHEN** an operator opens the Spools page while a Spoolman server keeps the spools
- **THEN** it lists Spoolman's unarchived spools with the slot each is in, to search, sort, and filter as when choosing a slot's spool, and follows changes made in Spoolman
- **AND** opening one shows its details and offers to set the filament left where Spoolman can take it, and nothing else about the spool can be changed there

#### Scenario: Spoolman can't be reached from the Spools page
- **WHEN** Spoolman doesn't answer, or Moonraker's connection is lost, while the Spools page is open
- **THEN** it says Spoolman isn't available and gives the reason, and lists the spools again once it is back or the operator retries

#### Scenario: An open spool is deleted in Spoolman
- **WHEN** the spool open on the Spools page is deleted in Spoolman, also while the connection was away
- **THEN** the page goes back to the list and says the spool was deleted

#### Scenario: No spool library
- **WHEN** Moonraker runs with neither the spool library nor a Spoolman server
- **THEN** neither UI has the Spools page, and the filament library is still in Valve Oil UI's main navigation
