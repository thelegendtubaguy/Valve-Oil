# Spec Delta

## RENAMED Requirements

- FROM: `### Requirement: Home print actions contain their complete labels`
- TO: `### Requirement: Home actions contain their complete labels`

## MODIFIED Requirements

### Requirement: Home actions contain their complete labels

Home's action buttons SHALL display their complete localized labels within their own buttons without overlapping adjacent controls. Labels or action rows that cannot fit SHALL wrap within the card instead of being clipped, abbreviated, or reduced in font size. At a fixed card width, homing, motor-state and no-homing-toggle changes SHALL NOT move or resize the step column, jog wheel or Z controls.

#### Scenario: Unequal labels in a narrow print card

- **WHEN** a printing, paused, or resuming job is displayed in a card too narrow for all action labels on one row
- **THEN** each action and its label remain inside the card and its own button
- **AND** actions wrap in their reading order
- **AND** Pause pauses the print, Resume continues a paused print, Resume is disabled while resuming, and Tune opens the print controls
- **AND** tapping Cancel asks for confirmation, while holding it cancels the print

#### Scenario: Sufficient width for a single action row

- **WHEN** the current-print card can accommodate all action labels and spacing on one row
- **THEN** the actions occupy one row with their complete labels visible

#### Scenario: Long movement labels

- **WHEN** the operator opens Home's movement controls on a phone or touchscreen with long localized action labels
- **THEN** every label is fully readable inside its button, with words on separate lines where needed
- **AND** the buttons, jog wheel and Z controls remain inside the card without overlapping

#### Scenario: Homing or motor state changes

- **WHEN** homing completes, motors are switched off, or the operator toggles movement without homing at a fixed card width
- **THEN** the step column, jog wheel and Z controls keep their position and size
- **AND** every visible action label remains fully readable inside its button
