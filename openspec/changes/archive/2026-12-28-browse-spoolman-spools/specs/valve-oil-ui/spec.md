## MODIFIED Requirements

### Requirement: Finding a filament on the Filaments page
VO UI's Filaments page SHALL group the library's entries by material and SHALL filter them by search, material, brand, color, and what or where they are, such as in a slot. An entry's colors SHALL be those of the operator's spools of it and of the slots holding it, as the library has none.

#### Scenario: Finding a filament
- **WHEN** an operator picks two brands and a material
- **THEN** the page lists that material's entries of either brand, says how many there are, and shows each pick with a way to take it off

#### Scenario: Options that find nothing
- **WHEN** no entry the other filters leave has a filter's option
- **THEN** that option isn't offered, unless it is picked, and the others show how many entries they would find

#### Scenario: Finding a filament by color
- **WHEN** an operator picks red
- **THEN** the page lists the entries with a red spool or in a slot with red filament

#### Scenario: Filaments at hand come first
- **WHEN** the page lists a material's entries
- **THEN** those in a slot come first, then those with a spool, then the rest by brand

#### Scenario: Colors from a Spoolman server's spools
- **WHEN** a Spoolman server keeps the spools
- **THEN** each unarchived spool counts for the entry a slot given that spool would get, and a spool of a material the library lacks for none
- **AND** the page still lists the entries, with the slots' colors, while Spoolman can't be read

#### Scenario: Colors without spools
- **WHEN** spools are kept nowhere
- **THEN** only the slots give the entries colors
