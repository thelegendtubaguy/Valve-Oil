## ADDED Requirements

### Requirement: A Box step heating the nozzle shows the nozzle's temperature
While a QIDI Box step heats the nozzle for a load, unload, or eject, VO UI's Box card and External spool card and the VO screen's Box tab SHALL show the nozzle's live temperature and target beside the step's text, and the step's text SHALL then leave the target out. With no target set, they SHALL show the temperature alone. A failed heat step SHALL show its text with the target and no reading.

#### Scenario: Heating for a load
- **WHEN** an operator loads a Box slot or the external spool and the Box heats the nozzle to 240 °C
- **THEN** the step reads `Heating nozzle for 1C`, or `for the external spool`, beside the nozzle's temperature and target, such as `187 / 240 °C`, which rises as the nozzle heats

#### Scenario: Heat step fails
- **WHEN** the heat step fails and waits for Retry or Stop
- **THEN** the step reads `Heating nozzle to 240 °C for 1C failed` with no reading
