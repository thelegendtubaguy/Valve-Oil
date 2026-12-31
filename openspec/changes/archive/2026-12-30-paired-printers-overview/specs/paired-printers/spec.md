# Spec Delta

## ADDED Requirements

### Requirement: An overview of the paired printers
While printers are paired, Valve Oil UI SHALL have a Printers page with each printer's name, state, and live camera, its temperatures, and the file, progress, and time left of one that prints or is paused. Picking a printer SHALL open its own page. The overview SHALL hold no control of a printer. The VO screen SHALL have no such page, since it is for the printer it is on.

#### Scenario: Two printers printing
- **WHEN** the Max 4 and the Plus 5 print and an operator opens Printers
- **THEN** both show their camera live, and their file, progress, time left, and temperatures, and picking the Plus 5 opens its Home

#### Scenario: Opened from another printer's page
- **WHEN** an operator who opened the Max 4's address is on the Plus 5's page and opens Printers
- **THEN** the overview of the printer whose address is open shows

#### Scenario: One plate of several
- **WHEN** a printer prints the second plate of a file
- **THEN** its time left is that plate's

#### Scenario: A printer without a camera
- **WHEN** a printer has no camera
- **THEN** it shows everything else

#### Scenario: A printer is off or stopped
- **WHEN** a printer can't be reached, or its Klipper has stopped
- **THEN** the overview says so in its place, keeps no old temperatures or picture as if they were current, and shows the others
- **AND** a printer whose Klipper has stopped still has its live camera

#### Scenario: A printer that wants a login
- **WHEN** a printer's Moonraker doesn't let the first printer's address in
- **THEN** the overview still shows its name, state, and progress

#### Scenario: No paired printer
- **WHEN** a printer has no paired printers, or its last one is unpaired while the page is open
- **THEN** the navigation has no Printers page, and its address says that none are paired and leads to where they are

### Requirement: The overview shows a print's start and the last print
While a print start runs, its current stage SHALL stand in for the progress and time left. Between prints, a printer SHALL show its last print and how it ended.

#### Scenario: A print starting
- **WHEN** a printer heats its bed for a print that hasn't begun
- **THEN** its card says so and to what temperature, with no percentage or time left

#### Scenario: Between prints
- **WHEN** the Plus 5's last print was cancelled 2 hours ago and nothing prints on it
- **THEN** its card names that print and says it was cancelled 2 hours ago

### Requirement: The overview asks only for what is seen
The overview SHALL ask a printer for its camera, temperatures, and file only while its place on the page is on screen and the page is shown. No camera's video SHALL pass through another printer.

#### Scenario: More printers than fit
- **WHEN** 16 printers are paired and 4 fit on screen
- **THEN** only those 4 are asked, and others as they are scrolled to

#### Scenario: In a hidden tab
- **WHEN** the browser tab is hidden
- **THEN** every camera's stream ends and no printer is asked for temperatures, and the cameras are live again when the tab is back

#### Scenario: The first printer prints
- **WHEN** 6 cameras are on screen while the printer whose address is open prints
- **THEN** all are live, and the other printers' video takes nothing from the printer that prints

#### Scenario: Only the first printer can be reached
- **WHEN** the browser can't reach another printer's own address, or the page is open over HTTPS
- **THEN** that printer's camera shows as stills through the first one, at most one a second

#### Scenario: A camera set to stills
- **WHEN** an operator set a printer's camera to be shown as stills at an FPS target
- **THEN** it shows so here too

### Requirement: Print statistics of the paired printers
The Printers page SHALL show the hours printed, the filament used, and the prints finished out of all prints for the last 7, 30, 60, 90, 180, or 365 days, for each printer and for all together, with how they spread over the period. A printer that is off SHALL count with what it last gave. A printer that is unpaired SHALL no longer count.

#### Scenario: Another period
- **WHEN** an operator picks 90 days
- **THEN** every total and the chart cover the last 90 days, today included, and this browser keeps the choice

#### Scenario: A shorter history
- **WHEN** a printer's history begins 43 days ago and 90 days are picked
- **THEN** the page says since when that printer's prints are known

#### Scenario: A printer is off
- **WHEN** the Plus 5 is off
- **THEN** its prints from before are in its own totals and in those of all printers

#### Scenario: Nothing printed
- **WHEN** no printer printed in the period
- **THEN** the page says so in place of the chart and the totals for fun

#### Scenario: A printer without statistics yet
- **WHEN** a paired printer's release gives none, or it has printed since before it was paired
- **THEN** the page says that it counts once it is up to date and isn't printing, and the totals leave it out

### Requirement: What print statistics count
Print statistics SHALL come from the printer's own job history, prints from before pairing included. The time SHALL be that spent printing, and the filament what was used, whether the print finished or not. A running print SHALL count once it ends. Weights SHALL be marked as approximate.

#### Scenario: A print over midnight
- **WHEN** a print runs from 18:00 to 06:00
- **THEN** each of the two days gets its share of the hours and filament, and the print counts on the day it ended

#### Scenario: A cancelled print
- **WHEN** a print is cancelled after 3 hours and 40 g
- **THEN** its 3 hours and 40 g count, and it isn't among the prints that finished

#### Scenario: A file with several plates
- **WHEN** Print all prints a file's 3 plates
- **THEN** they count as 3 prints, each with the filament it used

#### Scenario: A job without a weight
- **WHEN** a job in the history doesn't say what its filament weighs
- **THEN** its length counts as recorded, and its weight as that of PLA

#### Scenario: Jobs deleted from the history
- **WHEN** an operator deletes jobs from a printer's history
- **THEN** they no longer count after that printer's next print or restart

### Requirement: Sharing print statistics
A paired printer SHALL give the others its totals by day when a print has ended, when it starts, and when it is paired, and only if they changed. It SHALL have no switch. Opening the Printers page SHALL ask no other printer for statistics. Making and sharing them SHALL NOT delay a print, and a printer without them SHALL work as before.

#### Scenario: A print ends
- **WHEN** a print ends on the Plus 5
- **THEN** the Max 4's page counts it within two minutes, or within a few in a group of more than four, without a reload

#### Scenario: A printer was off
- **WHEN** a print ended on the Plus 5 while the Max 4 was off
- **THEN** the Max 4 counts it after it is turned on, also if only a third printer that had heard of it is on

#### Scenario: Paused, or Klipper restarts
- **WHEN** a print is paused, or Klipper or Moonraker restarts
- **THEN** the totals stay as they were, and what ended meanwhile is counted once Moonraker answers

#### Scenario: No job history
- **WHEN** a printer's Moonraker keeps no history
- **THEN** it counts as having printed nothing, and everything else is shared as before
