## ADDED Requirements

### Requirement: Fan PWM frequency
Valve Oil's configuration SHALL let an operator set the PWM frequency of the exhaust fan, and one for the circulation fans of every USB QIDI Box, from 30 to 1000 Hz, taking effect when Klipper next starts. Without a setting, a fan SHALL keep its configured frequency, QIDI's 100 Hz. Other fans, and fans on hardware PWM, SHALL be unchanged. Valve Oil UI SHALL offer each setting on a printer with the fans it is for, and the VO screen SHALL NOT.

#### Scenario: Another exhaust fan frequency
- **WHEN** an operator sets the exhaust fan to 250 Hz and restarts Klipper
- **THEN** the exhaust fan runs at 250 Hz below full speed, and the Box, part cooling, and auxiliary fans keep theirs

#### Scenario: Changed during a print
- **WHEN** an operator changes a frequency while a print runs or is paused
- **THEN** the fan and the print carry on unchanged, and the new frequency applies at the next Klipper start

#### Scenario: Unusable value
- **WHEN** a saved frequency is not a number from 30 to 1000
- **THEN** the fan keeps its configured frequency and `klippy.log` says the value was ignored
