# Spec Delta

## MODIFIED Requirements

### Requirement: Each printer chooses what it shares
Settings → Paired printers and the VO screen SHALL each have a switch for filaments, spools, temperature presets, notification services, alerts, update downloads, and the print queue. Two printers SHALL share something only while both have it on. The print queue SHALL have its switch only beside a printer of the same model. The switches SHALL start on, show as soon as another printer is found, and be kept by updates. Turning one off SHALL leave what the printer has.

#### Scenario: Presets off on one printer
- **WHEN** temperature presets are off on the Smart 5 and on on the Max 4 and Plus 5
- **THEN** a preset made on the Max 4 reaches the Plus 5 and not the Smart 5, and one made on the Smart 5 stays there

#### Scenario: Turned off before pairing
- **WHEN** temperature presets are turned off on a printer before it is paired
- **THEN** the pairing question on both printers leaves them out of what will be shared, and no preset is exchanged
- **AND** a switch changed on either printer while the question is open changes it on both

#### Scenario: Turned on again
- **WHEN** a switch that was off is turned on
- **THEN** the printer shares it again as in a first pairing, and items it had shared before are still the same ones

#### Scenario: Spools kept elsewhere
- **WHEN** a printer keeps its spools on a Spoolman server or nowhere
- **THEN** it has no spools switch and shares none

#### Scenario: Print queue off
- **WHEN** the print queue is off on one of two paired Max 4s
- **THEN** neither shows the other's queued prints

## ADDED Requirements

### Requirement: Queued prints of paired printers of the same model
While no print runs or is paused on a printer, Valve Oil UI and the VO screen SHALL show the prints queued on paired printers of the same model that are on, with each print's printer, time, and filaments, beside the printer's own queue. Home SHALL say that they are waiting while the printer's own queue is empty. Showing them SHALL change nothing on either printer.

#### Scenario: One Max 4 free
- **WHEN** a Max 4 is printing with two prints queued and a paired Max 4 is free
- **THEN** the free one shows both, under the first printer's name

#### Scenario: Own prints first
- **WHEN** the free Max 4 has prints of its own queued
- **THEN** Home shows its own next print, and the other's are on the queue page only

#### Scenario: Another model
- **WHEN** a paired Plus 5 has prints queued
- **THEN** the Max 4 doesn't show them

#### Scenario: The other printer goes off
- **WHEN** a paired printer is switched off
- **THEN** its queued prints are no longer offered

### Requirement: Printing another printer's queued print here
An operator SHALL be able to start a print queued on a paired printer of the same model on this one, after choosing its Box slots here and confirming that this printer's build plate is clear. The file SHALL arrive whole before the print starts and SHALL be kept in this printer's files. One copy SHALL leave the other printer's queue once the print has started here.

#### Scenario: Taken over
- **WHEN** the operator picks a print queued on the busy Max 4, chooses slots 1A and 1B of the free one, and confirms the plate
- **THEN** the free one prints it from 1A and 1B, and it is gone from the busy one's queue

#### Scenario: A file of the same name
- **WHEN** this printer has a different file with that name
- **THEN** both files are kept, and the one from the other printer prints

#### Scenario: Filament not loaded here
- **WHEN** a queued print needs red PLA and this printer has none loaded
- **THEN** the operator has to pick a slot before it can start

#### Scenario: The print fails here
- **WHEN** a print taken from the busy Max 4 has started here and is cancelled or fails
- **THEN** it can be run again here, and doesn't return to the other printer's queue

#### Scenario: The copy fails
- **WHEN** the network drops while the file is copied
- **THEN** nothing prints here, the operator sees why, and the print is back in its place on the other printer once they reach each other

### Requirement: A queued print is taken once
A copy that another printer is taking SHALL NOT start anywhere else. The printer that holds the queue SHALL show which printer has it, go on with the next print meanwhile, and let its operator take the copy back. A restart or a lost connection SHALL NOT put the copy back by itself once the print may have started.

#### Scenario: Two free printers
- **WHEN** operators at two free Max 4s take the same print, which has one copy
- **THEN** one prints it, and the other says that it was taken

#### Scenario: Connection lost after the start
- **WHEN** the print has started here and the other printer can't be told
- **THEN** its queue keeps the copy marked with this printer's name, doesn't start it, and drops it when they reach each other again

### Requirement: Giving a file never costs a print
Sending a queued print's file SHALL NOT delay, pause, or fail a print on the printer it comes from.

#### Scenario: A large file during a print
- **WHEN** a 200 MB file is taken from a printer that is printing
- **THEN** it is sent at a limited rate, without being held in memory, and the print carries on
