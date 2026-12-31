# Spec Delta

## MODIFIED Requirements

### Requirement: Z offset measurement setting in both UIs
Settings in Valve Oil UI and on the VO screen SHALL offer **Measure Z offset before each print** and, while it is on, **Pause if the Z offset can't be measured**, saved with the same commands, on printers whose Klipper has the measurement.

#### Scenario: Turned on from either UI
- **WHEN** an operator turns the setting on in one UI
- **THEN** the other shows it on, and it applies from the next print start
