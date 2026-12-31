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
- **WHEN** a printer keeps its spools on a Spoolman server
- **THEN** it has no spools switch and shares none

#### Scenario: Print queue off
- **WHEN** the print queue is off on one of two paired Max 4s
- **THEN** neither shows the other's queued prints

### Requirement: Spools in other printers' slots
While printers share spools, the Spools page of Valve Oil UI and of the VO screen SHALL also list what the others have in their slots, with the printer and slot, searched and sorted with the rest. A spool with neither a tag nor a weight SHALL be listed there and nowhere else, SHALL NOT be opened or changed there, and SHALL be gone once it leaves its slot.

#### Scenario: A spool without a tag or weight
- **WHEN** an untagged spool with no weight is loaded in the Max 4's 1A
- **THEN** the Plus 5 lists it as in the Max 4's 1A, and no longer once it is taken out there

#### Scenario: A spool all printers have
- **WHEN** a tagged spool is in the Max 4's 2B
- **THEN** the Plus 5 lists it once, with its weight and that it is in the Max 4's 2B

#### Scenario: The other printer is off
- **WHEN** the Max 4 is off or can't be reached
- **THEN** the Plus 5 still lists what it last had in its slots

#### Scenario: Unpaired or not sharing any more
- **WHEN** a printer is unpaired, or sharing spools is turned off on this one
- **THEN** what is in the other's slots is no longer listed

#### Scenario: Choosing a slot's spool
- **WHEN** an operator chooses a spool for a slot from the library
- **THEN** a spool known only from another printer's slot isn't offered
