## ADDED Requirements

### Requirement: A sleeping VO screen reads only what it shows
While the VO screen sleeps, it SHALL read from Klipper only what wakes it, what standby acts on, and what its screensaver shows. Waking SHALL show the printer's current state within one answer from Moonraker.

#### Scenario: Clock overnight
- **WHEN** the VO screen sleeps on Clock between prints
- **THEN** Klipper reports to it only the heaters, the print's state and progress, the case light, and the notices that wake it, and the Clock's temperatures and the charts keep following the heaters

#### Scenario: Wake
- **WHEN** a touch wakes the VO screen after it slept
- **THEN** Home shows the printer's current state within one answer from Moonraker

### Requirement: The VO screen checks a stopped Klipper seldom
While Klipper is shut down or in error, the VO screen SHALL ask for Klipper's state every 30 seconds. While Klipper starts or Moonraker reconnects, it SHALL ask every 2 seconds, and a restart Moonraker announces SHALL show at once.

#### Scenario: Klipper shut down for an hour
- **WHEN** Klipper stays shut down for an hour with the VO screen showing its stop reason
- **THEN** the VO screen asks for Klipper's state about every 30 seconds, and a firmware restart brings Home back as soon as Klipper is ready
