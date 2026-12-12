## ADDED Requirements

### Requirement: Box slot materials are offered by family
With QIDI's filament database, VO UI's filament and spool tag dialogs SHALL offer materials as families, and SHALL show the chosen family's types under it when it has more than one. Each support filament SHALL sit in the family it supports, and every nylon type in PA. Firmware without the database SHALL keep QIDI's numbered filaments and vendors.

#### Scenario: A family with several types
- **WHEN** an operator picks PLA as the material
- **THEN** the dialog shows PLA's types, PLA, PLA-CF, PLA Aero, and Support, with PLA itself first, and picking one offers that type's brands
- **AND** picking a type keeps the brand when it makes that type, or else picks Generic, then QIDI, then the first brand that does

#### Scenario: A family with one type
- **WHEN** an operator picks a family with a single type, such as PVA
- **THEN** no types are shown and the dialog offers that type's brands

#### Scenario: Firmware without the database
- **WHEN** the printer's firmware has no filament database
- **THEN** the dialog offers QIDI's numbered filaments and vendors and QIDI's colors, as before

### Requirement: Every brand and filament of a type is shown
VO UI's filament and spool tag dialogs SHALL show every brand making the chosen type, Generic first and the rest A to Z, and every filament that brand makes of the type. Each filament SHALL be named without the brand and type already chosen. Neither row SHALL hide choices behind More.

#### Scenario: Brands for PLA
- **WHEN** PLA is the chosen type
- **THEN** the brands read Generic, then Anycubic, Bambu, Creality, Elegoo, HATCHBOX, Overture, Polymaker, and QIDI

#### Scenario: Filaments named by what sets them apart
- **WHEN** QIDI and PLA are chosen
- **THEN** every QIDI PLA filament is offered, as Basic, Matte Basic, Rapido, and so on, and the dialog's heading names the whole filament, QIDI PLA Matte Basic

### Requirement: Same as copies another slot
VO UI's filament dialog SHALL offer Same as, listing every other Box slot holding filament and the external spool when it has a saved filament, each with its slot, filament, and color. Picking one SHALL set the edited slot's filament and color to that slot's, saved only when the operator saves. The list SHALL scroll sideways when it doesn't fit.

#### Scenario: Running one spool into the next
- **WHEN** an operator edits slot 1B, picks 1A under Same as, and saves
- **THEN** 1B holds 1A's filament and color, and on firmware without the database also 1A's vendor

#### Scenario: Four Boxes
- **WHEN** four Boxes and the external spool hold filament
- **THEN** Same as lists all of them except the edited slot, and the operator can scroll to each

### Requirement: Colors in use are shown first
VO UI's filament dialog SHALL show the colors of every slot holding filament, including the edited slot and the external spool, ahead of the palette, each color once with the slots holding it. Picking one SHALL set that exact color.

#### Scenario: Two slots share a color
- **WHEN** slots 2B and 3B both hold black filament
- **THEN** In use shows one black swatch labeled 2B and 3B

#### Scenario: A color not in the palette
- **WHEN** a slot holds a color outside the palette, such as one read from a spool tag
- **THEN** that color is offered under In use and picking it sets it unchanged

### Requirement: Named filament colors
With QIDI's filament database, VO UI SHALL offer 36 filament colors, each with a name in the interface language, and a custom color. The dialog SHALL name the chosen color, or give its hex code when it is custom. A saved color that isn't one of the 36 SHALL stay saved until the operator picks another.

#### Scenario: A palette color is chosen
- **WHEN** an operator picks the palette's dark gray
- **THEN** the dialog names it Charcoal

#### Scenario: A slot saved with a removed color
- **WHEN** a slot holds a color the palette no longer has, such as the earlier palette's off-white
- **THEN** the dialog shows it as a custom color with its hex code, and saving without changing the color leaves it as it was
