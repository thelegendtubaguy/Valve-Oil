## ADDED Requirements

### Requirement: Load alert settings on the touchscreen
Settings → Printer on the VO screen SHALL offer the load alert's tune, with Play, and its RGB light on the printers where VO UI's Settings → Printer offers them, saved and played with VO UI's commands.

#### Scenario: Choosing a tune
- **WHEN** an operator picks Sonar for the load alert on the VO screen
- **THEN** the printer saves the same variable as from VO UI, and VO UI shows Sonar

### Requirement: Timelapse settings on the touchscreen
While Moonraker has its timelapse component, Settings → Printer on the VO screen SHALL offer the timelapse settings VO UI's Settings → Timelapse offers, with the same rows under the same conditions and VO UI's steps and limits, each change saved at once. A setting the Moonraker configuration sets SHALL be shown and SHALL NOT be changeable.

#### Scenario: Timelapse turned on at the printer
- **WHEN** an operator turns the timelapse on in Settings → Printer → Timelapse on the VO screen
- **THEN** moonraker-timelapse saves it as from VO UI, and VO UI and Fluidd show it on

#### Scenario: A setting from moonraker.conf
- **WHEN** the printer's `moonraker.conf` sets the timelapse camera
- **THEN** the VO screen shows the camera with a note that the Moonraker configuration manages it, and offers no way to change it
