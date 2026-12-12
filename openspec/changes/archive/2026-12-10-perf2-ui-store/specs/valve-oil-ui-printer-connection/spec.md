## ADDED Requirements

### Requirement: Hidden tabs follow the printer with a slim subscription
A Valve Oil UI tab hidden for 60 s SHALL subscribe only to what a hidden tab shows or reacts to: the print's state, file and progress, Valve Oil's printer warnings and update state, and the pause, runout, external spool question, Box failure, and probe offset notices. It SHALL keep its websocket open, with console lines and Moonraker's notifications.

#### Scenario: Tab left in the background during a print
- **WHEN** a tab showing Home is hidden for more than a minute while a print runs and the print pauses
- **THEN** the pause's notice shows when the tab is shown

### Requirement: Hidden tabs come back without reloading
When a tab with the slim subscription is shown again, it SHALL subscribe to everything at once and show the full answer, without reconnecting and without leaving the screen it was on.

#### Scenario: Back to the tab
- **WHEN** the tab is shown again
- **THEN** it shows the printer's current state within one answer from Moonraker, on the same screen, with Klipper shown as ready throughout

### Requirement: The tab title follows the print in the background
While a tab is hidden, its title's print state and percentage SHALL keep following the print.

#### Scenario: Title of a hidden tab
- **WHEN** a print moves from 40% to 41% while the tab is hidden
- **THEN** the tab's title shows 41%

### Requirement: Temperature history covers hidden time
Valve Oil UI's temperature charts SHALL NOT draw readings it didn't take. When a tab is shown after it missed samples, it SHALL replace its temperature history with Moonraker's.

#### Scenario: Heating while hidden
- **WHEN** the bed heats from 25 °C to 60 °C while the tab is hidden for five minutes
- **THEN** the chart shows the rise once the tab is shown, not a flat line

### Requirement: A dead connection is noticed and replaced
Valve Oil UI SHALL treat a websocket that has carried nothing for 10 s and doesn't answer within 5 s more as lost, and connect again. Attempts after a loss SHALL be spread so tabs don't reconnect in step, and a page shown again or a browser back online SHALL try at once.

#### Scenario: Printer loses power without closing the connection
- **WHEN** the printer stops answering without closing the websocket
- **THEN** within 20 s the top bar shows Offline

#### Scenario: Phone unlocked
- **WHEN** a phone is unlocked with the page open after its connection dropped while locked
- **THEN** the page connects again at once

### Requirement: Screens stay through a dropped connection
After a connection that was open drops, the screens SHALL keep the printer's last state under a notice that the printer can't be reached, until the connection is back.

#### Scenario: Wi-Fi blip
- **WHEN** the connection drops for a few seconds while Home shows the camera and a dialog is open
- **THEN** Home, the camera and the dialog stay, the notice shows until the connection is back, and then the values update
