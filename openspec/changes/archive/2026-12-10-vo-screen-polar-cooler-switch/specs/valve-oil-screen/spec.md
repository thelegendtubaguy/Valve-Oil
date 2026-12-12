## MODIFIED Requirements

### Requirement: Print options on the touchscreen
Before starting a file, the VO screen SHALL offer the same one-print choices as VO UI's print dialog, through the same Klipper command. While printing, Tune SHALL set the heater targets, speed, flow, Z offset, and the fans the printer has, stepping the heater targets by 5°, with the keypad for any other target, and the Z offset by VO UI's steps. Where the print dialog offers the polar cooler, Tune and Control → Fans SHALL each offer a switch that turns it on or off at once with VO UI's command.

#### Scenario: Box slots or the external spool
- **WHEN** an operator starts a file from the VO screen with each filament matched to a Box slot or the external spool
- **THEN** the screen offers and saves each filament's source as VO UI's print dialog does, so an external spool choice lasts one print and leaves Use QIDI Box as it was, and shows VO UI's warning when the external spool is chosen with no filament detected at the toolhead, still allowing the start as VO UI does

#### Scenario: Mesh chosen for one print
- **WHEN** an operator picks a saved mesh on the VO screen and starts the print
- **THEN** the print uses that mesh and probes no other, and the next print started from VO UI or a slicer uses the printer's mesh setting

#### Scenario: Polar cooler switched during a print
- **WHEN** a polar cooler is marked attached and an operator touches Polar cooler on Tune or Control → Fans during a print
- **THEN** the cooler turns on or off at once, the switch shows its new state on both pages, and VO UI's Fans and lights card shows the same

#### Scenario: No polar cooler attached
- **WHEN** the printer has no polar cooler pin, or Polar cooler attached is off
- **THEN** neither Tune nor Control → Fans shows a polar cooler switch
