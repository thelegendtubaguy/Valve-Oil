# Spec Delta

## MODIFIED Requirements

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
- **WHEN** a device on the network that isn't a printer sharing spools with this one asks for the library without going through Moonraker
- **THEN** it can't read or change it

### Requirement: Size and speed of the spool library
The library SHALL take at most 100 bytes of storage for each spool, averaged over a large library, and at most 250 bytes while spools are shared with paired printers. The time and memory used to read a tag, charge a spool, or show a page of spools SHALL NOT grow in step with the number of spools, anywhere on the printer or in either UI. Neither UI SHALL load the whole library.

#### Scenario: A million spools
- **WHEN** the library holds a million tagged spools
- **THEN** it takes at most 100 MB, and reading a tag, charging a spool, and opening or searching the list of spools show no wait the operator would notice

#### Scenario: What a UI reads
- **WHEN** Valve Oil UI or the VO screen shows the slots
- **THEN** it reads only the slots' and the external spool's own spools
- **AND** the list of spools is read a page at a time, only while it is open, and searched and sorted on the printer

#### Scenario: Printing
- **WHEN** a print uses the library's spools
- **THEN** each spool's use is written at most once a minute, and nothing is written while nothing is extruded
- **AND** each paired printer sharing spools writes it at most once a minute too

#### Scenario: Sharing a large library
- **WHEN** a paired printer has the library already and one spool changes
- **THEN** only that spool is sent, whatever the library holds

### Requirement: A slot shows its spool's use
While spools are kept on the printer, Valve Oil UI and the VO screen SHALL each show the use of a slot's spool where they show the slot's filament, and of the external spool where they show that. Wherever either draws a spool, also one kept in Spoolman, the drawing SHALL be filled with the filament that's left, clockwise from the top like a clock. Less than 100 g left SHALL show in the warning color. Neither SHALL add a message or question for it, and Fluidd SHALL show and ask nothing about it.

#### Scenario: No weight entered
- **WHEN** a slot's spool has no starting weight
- **THEN** both UIs show the grams used from it, and the drawn spool is full

#### Scenario: Weight entered
- **WHEN** a slot's spool has a starting weight
- **THEN** both UIs show the grams left on it, never below 0
- **AND** the drawn filament goes round from 12 o'clock by the share that's left, so to 6 o'clock on a half-used spool
- **AND** it never goes round less than a fifth, even with nothing left, so the filament's color can always be told

#### Scenario: Nearly empty
- **WHEN** a spool's grams left, in the whole grams shown, are below 100
- **THEN** both UIs show them in the warning color wherever they show them, and in the normal text color otherwise

#### Scenario: Picking a slot for a print or after a runout
- **WHEN** an operator picks the slot a print uses or continues from
- **THEN** each slot's spool is drawn with what's left on it

#### Scenario: Nothing counted yet
- **WHEN** a slot has filament whose spool hasn't been loaded or known before
- **THEN** both UIs show 0 g used and a full spool, and the slot's spool can be opened

### Requirement: Changing the library's spools
From a slot or the external spool, Valve Oil UI and the VO screen SHALL each let an operator set the starting weight and the filament left of its spool, start a new spool, give it another spool the library has, and delete a spool. Each SHALL also have a Spools page in its main navigation while spools are kept on the printer, where an operator can set the weights of any spool in the library and delete it.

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

#### Scenario: Deleting a spool
- **WHEN** an operator deletes a spool and confirms
- **THEN** it is gone from both UIs, and its number is never given to another spool

#### Scenario: A change can't be saved
- **WHEN** the library can't save a change, or the spool was deleted meanwhile
- **THEN** the UI says why and keeps what the operator entered

#### Scenario: A spool in no slot
- **WHEN** an operator opens a spool that is in no slot on the Spools page
- **THEN** its weights can be changed and it can be deleted, without putting it in a slot

#### Scenario: Spools kept elsewhere
- **WHEN** spools are kept on a Spoolman server or nowhere
- **THEN** neither UI has the Spools page, and the filament library is still in Valve Oil UI's main navigation
