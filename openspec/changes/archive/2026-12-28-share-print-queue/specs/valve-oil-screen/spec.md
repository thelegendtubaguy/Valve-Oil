# Spec Delta

## ADDED Requirements

### Requirement: Past prints on the touchscreen
Prints on the VO screen SHALL have a History tab with the printer's past prints, newest first, each with its picture, result, date, and time taken. Touching one SHALL show its details as Valve Oil UI's History does, with **Print again**, or **Add to queue** during a print, only where its file can still be printed, and **Delete**, which asks first and leaves the file. The tab SHALL hold only what was scrolled to, and nothing once left.

#### Scenario: A print ends while the list is open
- **WHEN** a print ends while an operator reads older prints in the list
- **THEN** it is added at the top without moving the rows they are reading

#### Scenario: Deleted file
- **WHEN** the file of a past print was deleted
- **THEN** its details are shown without **Print again**

#### Scenario: Moonraker away
- **WHEN** the history can't be read
- **THEN** the tab says so and offers to try again, and the other tabs work meanwhile
