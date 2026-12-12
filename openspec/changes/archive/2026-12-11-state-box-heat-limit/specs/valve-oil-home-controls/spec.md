## ADDED Requirements

### Requirement: A Box's heat limit follows every slot with filament
Valve Oil UI and the VO screen SHALL limit a QIDI Box's heater target to the lowest Box maximum among that Box's slots with filament present, and to no more than the heater's own configured limit. A slot counts whether or not its filament is loaded to the toolhead. A slot with a Box maximum of 0 SHALL hold the limit at 0. The heater's dialog SHALL name the slots that set the limit.

#### Scenario: An unloaded spool limits the Box
- **WHEN** a Box holds a loaded PETG spool with a Box maximum of 65 °C and an unloaded PLA spool with a Box maximum of 45 °C
- **THEN** the Box's heater can be set to at most 45 °C, and its dialog names the PLA spool's slot

#### Scenario: A Box maximum of 0 locks the heater
- **WHEN** a slot with filament present has a Box maximum of 0
- **THEN** the Box's heater can't be set above 0, and its dialog names that slot

#### Scenario: Empty slots don't limit the Box
- **WHEN** the only slots with a lower Box maximum have no filament present
- **THEN** the limit comes from the slots with filament present, or from the heater's configured limit when none has a Box maximum
