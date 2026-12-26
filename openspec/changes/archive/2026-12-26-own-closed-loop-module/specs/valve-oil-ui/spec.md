## ADDED Requirements

### Requirement: Faults stored in the closed-loop drivers
On a printer with closed-loop X/Y drivers, Valve Oil UI's Diagnostics tab SHALL list the faults stored in each driver by name, and SHALL say that the driver doesn't record when they happened. Other printers SHALL show nothing about them.

#### Scenario: A driver with stored faults
- **WHEN** an operator opens the Diagnostics tab on a Max 4 whose X driver has an overcurrent and an undervoltage stored
- **THEN** the tab names both for X once each, and says for Y that no faults are stored
- **AND** it says an undervoltage is normal after the printer is switched off

#### Scenario: A driver that didn't answer
- **WHEN** a driver hasn't answered with its stored faults
- **THEN** the tab says they couldn't be read, not that there are none

## MODIFIED Requirements

### Requirement: Motor driver temperatures
Valve Oil UI's Home SHALL show, with the printer's other sensors and on the temperature chart, the temperature of each motor driver that measures one. Printers whose drivers don't measure it SHALL list none. A driver that has no reading, as a TMC driver has none while its motor is off, SHALL show no reading and leave a gap in its line.

#### Scenario: Printing on a Plus 5
- **WHEN** a print is running on a printer whose X and Y drivers measure their temperature
- **THEN** Home's Temperatures card shows the X and Y motor drivers' live temperatures

#### Scenario: Motors turned off
- **WHEN** the motors turn off after a print on a printer with TMC drivers
- **THEN** each driver shows `—`, and its chart line ends where the motors turned off

#### Scenario: Max 4
- **WHEN** an operator opens Home on a Max 4, with the motors on or off
- **THEN** the Temperatures card shows the X and Y motor drivers' temperatures, and the chart has a line for each
