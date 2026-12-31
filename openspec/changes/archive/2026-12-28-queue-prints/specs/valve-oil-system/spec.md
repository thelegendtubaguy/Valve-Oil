# Spec Delta

## ADDED Requirements

### Requirement: Notifications about queued prints
The printer SHALL tell every service that picked it, once for each queued print, when a spool that print needs runs out during a print and no other slot has the same filament. Services that get pauses SHALL get it unless the operator turns it off. The message that a print ended SHALL name the next queued print when one waits for the plate.

#### Scenario: A queued print's spool runs out
- **WHEN** red PLA runs out during a print, the print continues on another spool, and a queued print needs that red
- **THEN** the services that picked it get one message at once, naming the queued print and the filament

#### Scenario: Another spool of the same filament
- **WHEN** the same happens with the same red PLA in another slot
- **THEN** no message is sent

#### Scenario: The operator takes the spool out
- **WHEN** the operator ejects or edits a slot that a queued print uses
- **THEN** no message is sent

#### Scenario: Finished with a print queued
- **WHEN** a print finishes with another queued
- **THEN** one message says that it finished and names the print that waits for the plate to be cleared
