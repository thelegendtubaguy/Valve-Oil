# Spec Delta

## ADDED Requirements

### Requirement: Settings are grouped by what they are for
Valve Oil UI's Settings SHALL have one page for each thing an operator sets, with General first and the rest sorted by name in the language shown. A setting SHALL be in one place, and one that only a single screen uses SHALL be on that screen. Settings few operators need SHALL be under Advanced, closed until opened or searched for. A setting that does nothing while another is off SHALL show once that one is on. A link to a page that moved SHALL open the page that has its settings now.

#### Scenario: Quiet hours turned on
- **WHEN** an operator turns on Quiet hours in Settings → Alerts
- **THEN** the hours, print speed, and what turns off show under the switch, and turning it off hides them

#### Scenario: A searched setting under Advanced
- **WHEN** an operator picks a Box fan's speed from the search results
- **THEN** Filament and Box opens with Advanced open and the fan's row in view

#### Scenario: A bookmark to the old Notifications page
- **WHEN** a browser opens the address Settings → Notifications had
- **THEN** Settings → Alerts opens

### Requirement: Updates are part of System
Valve Oil UI SHALL show Valve Oil's updates as a tab of System, and SHALL mark System in the navigation while an update waits or runs. The address the Updates page had SHALL open the tab.

#### Scenario: An update waits
- **WHEN** a new release waits while an operator is on Home
- **THEN** System is marked in the navigation, and the printer warning links to System → Updates

## MODIFIED Requirements

### Requirement: Valve Oil UI reads Valve Oil's status only as often as it changes
Valve Oil UI SHALL read Valve Oil's status once when Settings opens. It SHALL poll it for Settings → Touchscreen every 30 seconds and when a print starts or ends, for System → Updates every 10 seconds, and every 2 seconds while an update or another job runs. The printer's clock SHALL come with each status answer and be read on its own only when it is a minute old and the tab is shown.

#### Scenario: Settings left open during a print
- **WHEN** an operator leaves Settings → General open in a browser tab for an hour of printing
- **THEN** the page reads Valve Oil's status once, when Settings opened, plus once for each change in Valve Oil's printer warnings

#### Scenario: A print ends with Settings → Touchscreen open
- **WHEN** a print ends while Settings → Touchscreen is shown
- **THEN** the page reads the status at once, and the switch is offered again as soon as the printer allows it

### Requirement: Search settings in Valve Oil UI
Valve Oil UI's Settings SHALL search names, descriptions, and common terms for available settings in the language shown, allowing small typos. Searching SHALL use only data the browser already has. Results SHALL open the page or dialog that has the setting, and bring the setting into view and highlight it when the result points to a row. A setting hidden because another is off SHALL lead to that one. Choosing a result SHALL leave settings unchanged.

#### Scenario: Find a setting by its purpose
- **WHEN** an operator searches in English for “out of filament” with a QIDI Box connected and the Box runout setting available
- **THEN** the results include the Box runout setting and its section
- **AND** activating that result with the keyboard opens the section, brings the setting into view, and highlights it

#### Scenario: A setting is unavailable on this printer
- **WHEN** an operator searches for the Box runout setting on a printer with no QIDI Box
- **THEN** the Box runout setting is absent from the results

#### Scenario: Find a setting in the displayed language
- **WHEN** an operator searches for an available setting's translated name with a small typo in a browser showing that language
- **THEN** the result uses the translated name and opens the same setting

#### Scenario: A setting outside Settings
- **WHEN** an operator searches for the Box link monitor, or for the version installed
- **THEN** the result opens System → Diagnostics or System → Updates, where it is

### Requirement: The camera streams only while seen
Valve Oil UI's cameras on Home and on Tune, and the camera form's preview in Settings, SHALL stream only while the browser tab is shown and the camera is on screen or about to scroll onto it, and SHALL end their stream when they leave the page or the form closes. A camera that comes back into view SHALL start streaming again on its own, asking for its stream once. Until Valve Oil UI knows the printer's cameras, Home SHALL show neither a camera nor the print's layers in the camera card's place.

#### Scenario: Tab hidden or camera scrolled away
- **WHEN** the operator switches to another tab, or scrolls the camera off screen
- **THEN** the printer stops sending that camera's stream to the page
- **AND** coming back shows the live camera again without a reload

#### Scenario: Leaving Home
- **WHEN** the operator opens another screen
- **THEN** Home's camera stream ends

#### Scenario: Closing the camera form
- **WHEN** the operator closes the camera form in Settings
- **THEN** the printer stops sending the form's preview stream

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
- **WHEN** Moonraker runs with neither the spool library nor a Spoolman server
- **THEN** only the slots give the entries colors
