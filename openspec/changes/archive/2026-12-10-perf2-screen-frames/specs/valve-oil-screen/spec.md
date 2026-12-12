# Spec Delta

## ADDED Requirements

### Requirement: Lights previews during a print
The effect previews on Control → Lights and its effect picker SHALL animate between prints and hold still while a print runs or is paused, with Printer status showing the print's progress. The printer's own lights SHALL be unaffected.

#### Scenario: Effect previews during a print
- **WHEN** Control → Lights or its effect picker is open while a print runs
- **THEN** the effect previews show a still frame of each effect, and the RGB LEDs keep running the chosen effect

#### Scenario: Effect previews between prints
- **WHEN** Control → Lights or its effect picker is open with no print running or paused
- **THEN** the effect previews animate as before
