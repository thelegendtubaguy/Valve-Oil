## MODIFIED Requirements

### Requirement: Box numbers stay with each Box
Each USB Box SHALL keep its number, and so its slots, wherever it is plugged in and whatever its firmware names it over USB, from a record Valve Oil keeps on the printer. A Box SHALL be told by the USB serial number in its `/dev/serial/by-id` name.

#### Scenario: Existing printer
- **WHEN** the monitor first runs on a printer
- **THEN** its record takes each Box's number from the current `box.cfg`, and nothing is rewritten or restarted

#### Scenario: A Box moves to another port
- **WHEN** a recorded Box is connected to another USB port
- **THEN** it keeps its number

#### Scenario: A Box's firmware changes its USB name
- **WHEN** a recorded Box comes back under another `/dev/serial/by-id` name with the same USB serial number, as when a flash takes it between QIDI's `02.03.01.13` (`QIDI_BOX_V2_1.1.3`) and an image built from `02.03.01.21` (`QIDI_BOX_V2_1.2.1`), whoever flashed it
- **THEN** it keeps its number, and `box.cfg` names it by its new path
- **AND** after a Box flash, restore, or rescue by Valve Oil, `box.cfg` names every flashed Box that is back on USB within 15 seconds by its new path before Klipper is started again, and the monitor writes it for a Box that comes back later

#### Scenario: A new Box
- **WHEN** a Box the record doesn't hold connects
- **THEN** it gets the lowest number no connected Box uses, and `box.cfg` numbers the Boxes without gaps
