# Spec Delta

## ADDED Requirements

### Requirement: Printer settings follow VO UI's pages
Settings → Printer on the VO screen SHALL group its settings under the names of VO UI's Settings pages that have them: Alerts, Camera and timelapse, Filament and Box, Hardware, and Printing. A heading SHALL show only over a setting this printer has. A setting that does nothing while another is off SHALL show once that one is on.

#### Scenario: Finding a setting on both
- **WHEN** an operator who set the runout choice under Filament and Box in VO UI opens Settings → Printer on the VO screen
- **THEN** it is under Filament and Box there too

#### Scenario: Z offset measurement turned off
- **WHEN** Measure Z offset before each print is off
- **THEN** Pause if the Z offset can't be measured isn't shown, and turning the measurement on shows it

## MODIFIED Requirements

### Requirement: Polar cooler attached on the touchscreen
Settings → Printer on the VO screen SHALL offer Polar cooler attached on the printers where VO UI's Settings offers it, saved with VO UI's command while Klipper is ready.

#### Scenario: Polar cooler attached set on the touchscreen
- **WHEN** an operator turns Polar cooler attached off or on in the VO screen's Settings → Printer
- **THEN** VO UI's Settings shows the same, and the polar cooler's switches and print choice hide or show on both

### Requirement: Load alert settings on the touchscreen
Settings → Printer on the VO screen SHALL offer the load alert's tune, with Play, its RGB light, and the finished print light on the printers where VO UI's Settings offers them, saved and played with VO UI's commands.

#### Scenario: Choosing a tune
- **WHEN** an operator picks Robot for the load alert on the VO screen
- **THEN** the printer saves the same variable as from VO UI, and VO UI shows Robot

### Requirement: Runout setting on the touchscreen
Settings → Printer on the VO screen SHALL offer `vo_box_runout` as a choice of Pause, Same type, and Same type and color on the printers where VO UI's Settings offers it, saved with VO UI's command, showing the mode Klipper reports in use until one is saved.

#### Scenario: Choosing Same type
- **WHEN** an operator picks Same type under When a spool runs out on the VO screen
- **THEN** the printer saves the same variable as from VO UI, and VO UI shows Same type

### Requirement: Timelapse settings on the touchscreen
While Moonraker has its timelapse component, Settings → Printer on the VO screen SHALL offer the timelapse settings VO UI's Settings offers, with the same rows under the same conditions and VO UI's steps and limits, each change saved at once. A setting the Moonraker configuration sets SHALL be shown and SHALL NOT be changeable.

#### Scenario: Timelapse turned on at the printer
- **WHEN** an operator turns the timelapse on in Settings → Printer → Timelapse on the VO screen
- **THEN** moonraker-timelapse saves it as from VO UI, and VO UI and Fluidd show it on

#### Scenario: A setting from moonraker.conf
- **WHEN** the printer's `moonraker.conf` sets the timelapse camera
- **THEN** the VO screen shows the camera with a note that the Moonraker configuration manages it, and offers no way to change it

### Requirement: Chamber auxiliary fan setting on the touchscreen
Settings → Printer on the VO screen SHALL offer `vo_chamber_heat_aux_fan` as a row of choices, Off, 25, 50, 75, and 100%, on the printers where VO UI's Settings offers it, saved with VO UI's command while Klipper is ready.

#### Scenario: Choosing a speed
- **WHEN** an operator picks 75% for the auxiliary fan while the chamber heats on the VO screen
- **THEN** the printer saves the same variable as from VO UI, and VO UI shows 75%

### Requirement: Quiet hours on the touchscreen
Settings → Printer on the VO screen SHALL offer the quiet hours settings VO UI's Settings offers on the printer, with the hours in the printer's clock format, saved with VO UI's commands. While quiet hours are off, only their switch SHALL show. It SHALL refuse a start hour the same as the end hour, as VO UI does. While quiet hours slow a running print, the VO screen's in-print Tune SHALL say so as VO UI does.

#### Scenario: Setting the hours
- **WHEN** an operator sets quiet hours from 23 to 7 on the VO screen
- **THEN** the printer saves the same variables as from VO UI, and VO UI shows 23 to 7
