## MODIFIED Requirements

### Requirement: The VO screen looks like VO UI
The VO screen SHALL use VO UI's dark theme: its colors, type, spacing, corner radii, and components, and the same layout for a thing both show. Its text SHALL be a size or two larger than VO UI's. Each screen SHALL fill the panel and stay readable and tappable on every supported printer's panel. Settings → Screen SHALL show Language as a full-width row below Brightness. Lists SHALL scroll by touch without a scrollbar. Only the visible part of a control SHALL respond to taps.

#### Scenario: The same thing in both UIs
- **WHEN** an operator looks at a Box slot, a heater, or the print card on the VO screen and in VO UI
- **THEN** both show it with the same colors, type, and layout, the VO screen's text a size or two larger

#### Scenario: Following a finger
- **WHEN** an operator drags a list on a panel that tells when it refreshes
- **THEN** each refresh shows at most one new frame, drawn after the refresh starts, with the list where the finger was last

#### Scenario: Smaller glass
- **WHEN** the VO screen runs on a Smart 5
- **THEN** every screen fits its panel, its text is readable, and its buttons are large enough to tap with a finger

#### Scenario: The Q2's panel
- **WHEN** the VO screen runs on a Q2
- **THEN** every screen fills the panel with no bars at its sides, shows what it shows on an 800x480 panel, and a tap lands on the control under the finger

#### Scenario: A long translation
- **WHEN** a label in the operator's language is too long for its space at the larger size
- **THEN** the label shows whole at VO UI's size

#### Scenario: Long Box lists
- **WHEN** an operator swipes through spools, brands, filaments or backups
- **THEN** the last choice is reachable without selecting a row or changing the backup order
- **AND** dragging a backup by its handle still moves it in the order

#### Scenario: Scrolling in Settings
- **WHEN** an operator swipes through Screen, Printer, Time zone or Timelapse in Settings
- **THEN** the operator can reach the last row, as in Files
- **AND** while more Time zone or Timelapse rows lie below, the last shown row fades into the card

#### Scenario: Language row and lower Screen settings
- **WHEN** an operator opens Settings → Screen on the 800×480 panel
- **THEN** Language is a full-width row below Brightness, whose button shows the current language and opens the list of languages, and a drag reveals every lower Screen setting, warning, printer-name control, and accent swatch without exposing touch targets outside the visible content area

#### Scenario: Lower Printer settings
- **WHEN** an operator opens Settings → Printer on a printer with a chamber heater, the bed mesh settings, a Box, the load alert, and the timelapse, in English or Russian
- **THEN** a drag reveals Timelapse and every other row without exposing touch targets outside the visible content area, and the tune list over the rows doesn't scroll them

#### Scenario: Russian action and status labels fit their controls
- **WHEN** Russian is selected on Box, movement, idle, printing, paused, resuming, finished or object-exclusion screens
- **THEN** tag-reading, all-axis homing, repeat-print and resume controls keep their complete labels and icons inside their bounds with readable spacing, object statuses do not overlap exclusion controls, and main and auxiliary fan readings remain inside their tile without truncation or smaller type
- **AND** homing is named «Базирование», distinct from navigation «Главная», while commands, enabled states and confirmation behavior remain unchanged
