## ADDED Requirements

### Requirement: The add-ons page polls at the pace of what changes
The add-ons page SHALL poll the add-on list every 30 seconds, every 10 seconds while an add-on waits on something done away from the printer (a sign-in, a link, or a network's approval), every 2 seconds while a change runs, and at once when a print starts or ends. It SHALL NOT poll while its tab is hidden.

#### Scenario: Signing in away from the printer
- **WHEN** Tailscale on the printer waits for its sign-in, or OctoEverywhere or Obico isn't linked yet, and the operator finishes it in another tab
- **THEN** the add-ons page shows the add-on signed in or linked within about 10 seconds

### Requirement: Valve Oil UI's Settings read Valve Oil's status only as often as it changes
Valve Oil UI SHALL read Valve Oil's status for Settings' Valve Oil row and for About once when they open. It SHALL poll it for Settings → Klipper and Touchscreen every 30 seconds and when a print starts or ends, for the Updates screen every 10 seconds, and every 2 seconds while an update or another job runs. The printer's clock SHALL come with each status answer and be read on its own only when it is a minute old and the tab is shown.

#### Scenario: Settings left open during a print
- **WHEN** an operator leaves Settings → General open in a browser tab for an hour of printing
- **THEN** the page reads Valve Oil's status once, when Settings opened, plus once for each change in Valve Oil's printer warnings

#### Scenario: A print ends with Settings → Klipper open
- **WHEN** a print ends while Settings → Klipper is shown
- **THEN** the page reads the status at once, and the switch is offered again as soon as the printer allows it

### Requirement: The Spoolman setup card reads on events
The Spoolman setup card SHALL read its state when it opens, when Moonraker reports a change in its Spoolman connection or reconnects, when a print starts or ends, and when the tab is shown again. After a save it SHALL read every 3 seconds for up to a minute, until the saved address connects.

#### Scenario: Add-ons left open
- **WHEN** an operator leaves Settings → Add-ons open with Spoolman connected and nothing changes
- **THEN** the card reads its state once

### Requirement: Settings' camera stills follow the link
Camera stills in Settings SHALL be asked for one at a time, each after the last has loaded or failed and no sooner than the camera's pace, and not while the tab is hidden. A still that failed SHALL be tried again.

#### Scenario: The camera form on a slow link
- **WHEN** an operator previews an adaptive camera in the camera form over a link slower than the camera's frame rate
- **THEN** the preview shows each still whole, as fast as the link carries them, and asks for no still while another is on its way
