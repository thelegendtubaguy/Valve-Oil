# Spec Delta

## MODIFIED Requirements

### Requirement: Interface language on the VO screen
The VO screen SHALL offer English and Russian as its interface languages, default to English when no valid selection is stored, and retain the selection across restarts and updates. Russian SHALL cover all Valve Oil-owned screen, dialog, confirmation, setting, empty, waiting, error, and screensaver text while preserving user-provided names and filenames, protocol identifiers, and unknown external error text.

#### Scenario: Operator selects Russian
- **WHEN** an operator selects Russian in the VO screen settings
- **THEN** the selected screen and subsequent VO screen views render their Valve Oil-owned text in Russian

#### Scenario: Russian printer settings
- **WHEN** an operator opens Settings → Printer or Timelapse in Russian, including a loading or failed Timelapse read and a picker
- **THEN** each Valve Oil-owned label, status, choice, and unit is Russian while camera names, saved identifiers, and unknown external values remain unchanged

#### Scenario: Language survives a restart
- **WHEN** Russian is selected and the VO screen restarts
- **THEN** the VO screen reads the persisted Russian selection and renders its owned interface in Russian

#### Scenario: External text is displayed
- **WHEN** the VO screen displays a printer name, filename, SSID, user-entered text, protocol identifier, or unknown external error
- **THEN** it preserves that text rather than translating or changing it

### Requirement: The VO screen looks like VO UI
The VO screen SHALL use VO UI's dark theme: its colors, type, spacing, corner radii, and components, and the same layout for a thing both show. Each screen SHALL fit and stay readable and tappable on every supported printer's panel, including the smaller glass of the Plus 5 and Smart 5. Settings → Screen SHALL show Language as a full-width row below Brightness and scroll every lower control and warning into the 800×480 content viewport without leaving hidden controls tappable.

#### Scenario: The same thing in both UIs
- **WHEN** an operator looks at a Box slot, a heater, or the print card on the VO screen and in VO UI
- **THEN** both show it with the same colors, type, and layout

#### Scenario: Smaller glass
- **WHEN** the VO screen runs on a Smart 5
- **THEN** every screen fits its panel, its text is readable, and its buttons are large enough to tap with a finger

#### Scenario: Language row and lower Screen settings
- **WHEN** an operator opens Settings → Screen on the 800×480 panel
- **THEN** Language is a full-width row below Brightness, and a drag reveals every lower Screen setting, warning, printer-name control, and accent swatch without exposing touch targets outside the visible content area

#### Scenario: Russian action and status labels fit their controls
- **WHEN** Russian is selected on Box, movement, idle, printing, paused, resuming, finished or object-exclusion screens
- **THEN** tag-reading, all-axis homing, repeat-print and resume controls keep their complete labels and icons inside their bounds with readable spacing, object statuses do not overlap exclusion controls, and main and auxiliary fan readings remain inside their tile without truncation or smaller type
- **AND** homing is named «Базирование», distinct from navigation «Главная», while commands, enabled states and confirmation behavior remain unchanged

### Requirement: Nothing stays lit in one place
Every screensaver but Off SHALL move or drift across the panel, so that no part of it stays in one place for more than a few minutes, and SHALL stay within the VO screen's CPU limits while it moves. Clock SHALL move its existing localized content diagonally with DVD-style reflections at the available area's edges, in steps of a few pixels at 4 frames per second, without increasing printer polling.

#### Scenario: Hours idle
- **WHEN** the clock shows for hours on an idle printer
- **THEN** its complete block moves diagonally at constant speed between edge reflections, remaining inside the screen padding rather than jumping once a minute

#### Scenario: A moving screensaver
- **WHEN** Logo, Rain, or Spools shows
- **THEN** only the parts that move are drawn again, once a second

#### Scenario: Clock within the idle budget
- **WHEN** the Clock screensaver shows on an idle printer
- **THEN** the VO screen uses under 1% of a CPU core, each frame redrawing only the pixels its text covers where it is and where it was

#### Scenario: Wake from the moving clock
- **WHEN** the operator touches the Clock screensaver
- **THEN** the screen wakes without activating the control beneath the touch, and the Clock animation deadline is removed

#### Scenario: Russian Clock and its preview
- **WHEN** Russian is selected and the Clock screensaver or its settings preview is rendered
- **THEN** heater labels and the wake hint are Russian while the printer name remains unchanged

### Requirement: Standby
After the idle time the operator sets, while Klipper is ready and Moonraker is connected, the VO screen SHALL show the operator's screensaver between prints, and while a print runs when sleeping during prints is enabled. A paused print SHALL wake it. Off SHALL turn the backlight off, and a screensaver with nothing to show SHALL show the clock. A touch SHALL wake the VO screen at the operator's brightness without acting on what was under the finger.

#### Scenario: Idle printer
- **WHEN** no print is running, paused, or starting and nobody touches the screen for the set idle time
- **THEN** the VO screen shows the operator's screensaver

#### Scenario: Long print with sleep disabled
- **WHEN** sleeping during prints is off and a print runs longer than the set idle time without a touch
- **THEN** the VO screen keeps showing the print

#### Scenario: Long print with sleep enabled
- **WHEN** sleeping during prints is on and a print runs longer than the set idle time without a touch
- **THEN** the VO screen shows its screensaver

#### Scenario: Paused print
- **WHEN** sleeping during prints is on and a print pauses while the VO screen sleeps
- **THEN** the VO screen wakes

#### Scenario: Clock
- **WHEN** the screensaver is Clock and the VO screen sleeps
- **THEN** it shows the clock, the printer's name and icon, and the heater temperatures

#### Scenario: Off
- **WHEN** the screensaver is Off and the VO screen sleeps
- **THEN** the backlight turns off, and a touch turns it back on at the operator's brightness

#### Scenario: A print with a timelapse
- **WHEN** the Gallery shows a finished print whose timelapse saved a picture of its last frame
- **THEN** the Gallery shows that picture, and for a print without one, its slicer thumbnail

#### Scenario: Nothing to show yet
- **WHEN** the screensaver is Gallery on a printer with no finished print, or Spools on one without a Box
- **THEN** the VO screen shows the clock

#### Scenario: Stats from Moonraker's totals
- **WHEN** the screensaver is Stats on a printer with finished prints, and Moonraker reports its job totals as decimals such as `12.0`
- **THEN** the VO screen shows Stats with those totals rather than the clock
