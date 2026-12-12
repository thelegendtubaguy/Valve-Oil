## ADDED Requirements

### Requirement: Following a log reads only what's new
Valve Oil UI's log viewer SHALL first read the end of a log, and then, when following or refreshed, only what was written since its last read. Following SHALL wait while the page is hidden and catch up when it's shown. **Show more** SHALL read only the older lines it adds, and SHALL not be offered once the viewer holds its line limit or the whole log. The size the viewer says it shows SHALL be in bytes. A log rolled over while open SHALL be read again from the new file's end.

#### Scenario: Following through a print
- **WHEN** an operator follows `klippy.log` for an hour during a print
- **THEN** each read carries only the lines written in the seconds since the last one

#### Scenario: Rolled over while followed
- **WHEN** `klippy.log` rolls over at midnight while the viewer follows it
- **THEN** the viewer shows the end of the new `klippy.log`, from its first line if it is short

#### Scenario: At the line limit
- **WHEN** the viewer holds its 20,000 lines
- **THEN** **Show more** is not offered

### Requirement: System's tools don't ask the printer from a hidden page
While the page is hidden, Valve Oil UI's Diagnostics charts SHALL stop collecting and the state explorer SHALL stop querying. A chart's lines SHALL break for the hidden time.

#### Scenario: Tab left in the background
- **WHEN** an operator opened Diagnostics with a chart of an unsubscribed `gcode_macro` variable, then switched to another browser tab
- **THEN** the printer gets no query from that page until the operator comes back, and the chart's line breaks for that time

### Requirement: The state explorer reads its objects together
The state explorer SHALL read all its open objects that the page doesn't subscribe to with one request every 2 seconds, and `configfile` and `gcode`, which change only when Klipper restarts, once each time they're opened and after each Klipper start.

#### Scenario: Several objects open
- **WHEN** an operator opens `gcode`, `gcode_macro VARS`, and `gcode_macro PRINT_START` in the state explorer
- **THEN** `gcode` is read once, and the other two are read together every 2 seconds

### Requirement: The console's command help comes with Klipper's command list
Valve Oil UI's console SHALL show each command's help from the command list it reads when Klipper starts, without asking Klipper again for each screen. A Klipper whose command list has no help SHALL be asked for it once per start.

#### Scenario: Opening the Console
- **WHEN** an operator opens Home and then the Console
- **THEN** the command list shows every command's help and Klipper gets no help request
