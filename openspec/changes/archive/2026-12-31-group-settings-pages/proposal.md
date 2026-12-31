## Why

Operators couldn't find settings. [Issue #1021](https://github.com/thelegendtubaguy/Valve-Oil/issues/1021) asked for a search because looking through the sections didn't work. Settings had 17 sections, some with one switch and one with every Valve Oil setting in it. Settings, System, and Updates repeated each other, and 19 settings changed nothing.

## What Changes

- Settings has 10 pages named for what they set, General first and the rest by name. Settings few people need are under Advanced, and a setting that does nothing while another is off shows once that one is on.
- Updates is a tab of System, which is marked while an update waits or runs. Versions, boards, and installer logs are each in one place.
- Toolhead and G-code preview options are where they are used. The 19 settings nothing read are gone.
- Search reaches settings wherever they are. Old addresses open the page that has the setting now.
- Spools are kept on the printer or on a Spoolman server. A printer with spools turned off keeps them itself after the update.
- Settings → Printer on the VO screen groups its settings under the same names.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-ui` gains the grouping of Settings and Updates' place in System, and its search covers settings outside Settings.
- `valve-oil-screen` gains the headings of Settings → Printer.
- `qidi-box-heat-and-spools` and `paired-printers` lose keeping spools nowhere.
- `print-start`, `pause-cancel-and-resume`, `motion-and-hardware`, and `bed-probe-and-diagnostics` name Settings instead of its old Printer section.

## Impact

Valve Oil UI's Settings, System, and Updates, the VO screen's Printer tab, the add-ons service's spool endpoint, Moonraker's loading of the spool library, translations, docs, and the changelog.
