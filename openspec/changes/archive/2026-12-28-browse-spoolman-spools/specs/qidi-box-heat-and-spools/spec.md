## MODIFIED Requirements

### Requirement: Setting the filament left on a Spoolman spool
Valve Oil UI's Spool selection and the VO screen's spool page SHALL each let an operator set how much filament is left on the spool the slot or the active spool has, and both UIs' Spools page on any spool, in whole grams between none and the spool's initial weight, and Spoolman SHALL record it. A spool whose initial weight Spoolman doesn't know SHALL offer no way to set it.

#### Scenario: Filament left set after weighing
- **WHEN** an operator sets the filament left on a slot's spool in either UI
- **THEN** Spoolman records that weight, and both UIs show it for the spool

#### Scenario: Spoolman refuses the weight
- **WHEN** Spoolman doesn't answer or refuses the new weight
- **THEN** the UI shows Spoolman's error and the spool keeps the weight it had

#### Scenario: Spool with no initial weight
- **WHEN** Spoolman knows neither the spool's nor its filament's weight
- **THEN** neither UI offers to set the filament left on it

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

#### Scenario: Spools kept nowhere
- **WHEN** spools are kept nowhere
- **THEN** neither UI has the Spools page, and the filament library is still in Valve Oil UI's main navigation
