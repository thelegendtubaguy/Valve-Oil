## MODIFIED Requirements

### Requirement: Power-loss resume works whichever app is on the screen
While a print runs, Valve Oil SHALL record the print state QIDI's Moonraker resumes from, in the keys and form QIDI's app writes, whether or not any touchscreen app runs, and SHALL record with it where the toolhead is, while printing and whenever it moves during a pause. Whichever app is on the touchscreen SHALL offer to resume a print whose newest job was interrupted past its first layer. Valve Oil SHALL resume a print without an operator only when it was printing.

#### Scenario: Power cut during a print
- **WHEN** the printer loses power during a print and starts again
- **THEN** the touchscreen app, QIDI's or the VO screen, offers to resume, and resuming continues the print from where it stopped

#### Scenario: Touchscreen app stopped
- **WHEN** a print runs while no touchscreen app runs
- **THEN** the print state is still recorded

#### Scenario: Klipper loses the mainboard during a print
- **WHEN** Klipper stops with `Lost communication with MCU` during a print past its first layer, while printing
- **THEN** Klipper's firmware is restarted and the print resumes as with the stock app

#### Scenario: Klipper loses a board during a pause
- **WHEN** Klipper stops with `Lost communication with MCU` while the print is paused past the first layer
- **THEN** Klipper's firmware is restarted, the print is not resumed, and the touchscreen and VO UI offer to resume it

#### Scenario: A board kept Klipper's configuration through the restart
- **WHEN** Klipper comes back from that restart stopped with `Failed automated reset of MCU`, as after a Box's USB link dropped without the Box losing power
- **THEN** Klipper's firmware is restarted once more, and the print resumes, or is offered, once Klipper is ready
- **AND** Klipper stopped by any other error after the restart is left stopped, without the print resumed
