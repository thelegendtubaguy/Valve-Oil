## MODIFIED Requirements

### Requirement: QIDI Box auto-feed arms stop a running feed first
Valve Oil's configuration SHALL stop auto-feed on the Box that drives a slot, as for an unload's step clock reset, and let Klipper's queued moves run, before each vendor arm of auto-feed on that slot (`box_autofeed.auto_start`), then run the vendor's arm unchanged, calling whatever was installed on that method before it. Where Klipper cannot wait, such as outside Klipper's main thread, the vendor's arm SHALL run unchanged and `klippy.log` SHALL say so.

#### Scenario: Print start re-arms auto-feed during a feed
- **WHEN** the vendor arms auto-feed on a slot while its Box is feeding it, or in the moments after a feed
- **THEN** the feed is stopped and the slot's step clock put back first, the slot's step clock stays Klipper's, and auto-feed is armed on the slot with the buffer switch's state
- **AND** when Valve Oil's Box watcher had a feed running, `klippy.log` says the feed was stopped first

#### Scenario: Arm with slot moves still queued
- **WHEN** the vendor arms auto-feed on a slot while Klipper still has moves queued, as `TIGHTEN_FILAMENT` does after queuing its pulls
- **THEN** the Box is told the buffer wants no feed, the arm waits until those moves have run, so no feed queues behind them, and then auto-feed is stopped and armed as above
- **AND** a wait of 0.5 s or more is logged in `klippy.log` with how long it took and the slot
