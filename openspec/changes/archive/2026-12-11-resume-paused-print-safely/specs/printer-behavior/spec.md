## ADDED Requirements

### Requirement: Power-loss resume starts from where the toolhead is
When the resume record holds the toolhead's position, the vendor power-loss resume SHALL take the toolhead to be there, SHALL NOT move it toward the print before X and Y are homed, and SHALL then put it at the print's height as the vendor resume does. A record without the position, or a vendor resume that differs from the version this was written for, SHALL resume unchanged.

#### Scenario: Resumed after a pause
- **WHEN** a print paused, its pause raised Z, and the print is resumed after a power cut or a Klipper stop
- **THEN** the nozzle comes down to the height the print stopped at, not the pause's raise above it

#### Scenario: Resumed after a stop while printing
- **WHEN** the print stopped while printing with a Z offset applied
- **THEN** the first move after the resume is at the height the print stopped at, with the vendor's restored offset

### Requirement: Power-loss resume waits for filament at the toolhead
The vendor power-loss resume SHALL NOT start while the toolhead's filament switch reports no filament, from any app or command, and the touchscreen and VO UI SHALL say to load filament first instead of offering to resume. A printer without the switch SHALL resume as before.

#### Scenario: Paused for a runout when the power went off
- **WHEN** a print paused for a runout loses power, the printer starts again, and the toolhead has no filament
- **THEN** the resume offer says to load filament first, a resume sent anyway is refused with that reason, and once filament reaches the toolhead the resume can start
