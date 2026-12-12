## 1. Status, clock, and add-ons

- [x] 1.1 Read-once for Settings' Valve Oil row and About; `switches` pace (30 s, and on print start or end) for Klipper and Touchscreen; settings changes take the status they answer with; unchanged answers keep the same status object; views worked out once per status.
- [x] 1.2 The clock from status answers, a minute-old read only while shown, nothing after a 404.
- [x] 1.3 Add-ons: 30 s idle, 10 s while an add-on waits, on print start or end. Spoolman setup card: event-driven reads, fast only after a save.
- [x] 1.4 Uninstall's check reuses a status answer from the update poll.
- [x] 1.5 Tests: request counts for each screen's pace, the clock from status answers and after a 404, the add-ons pace.

## 2. Spoolman, database, cameras, editor

- [x] 2.1 Spoolman: address once per connection, list reloads at most every 30 s, single spool reads deduplicated with a not-found set, kept across reloads, websocket reopened after a drop with a list read, print refresh skips hidden tabs, selection dialog built once opened.
- [x] 2.2 Database reads batched by top-level key, refreshed on mount, show, and reconnect when a minute old, writes winning over reads in flight.
- [x] 2.3 Snapshot stills chained and paused while hidden; a failed still tried again.
- [x] 2.4 Editor dirty tracking by document trees; permissions from one plain listing.
- [x] 2.5 Settings → Printer, Touchscreen, General, Network, and `version.json` items.
- [x] 2.6 Tests: database batching, refresh, and write races; Spoolman requests and websocket reopening; snapshot pacing and retry.

## 3. Browser checks

- [x] 3.1 With Settings → General open for 10 minutes against the fake Moonraker: one `api/status` and one `api/clock` a minute.
- [x] 3.3 Against the fake Moonraker, Settings → Cameras' tiles ask for a still every 10 seconds while shown, none while the tab is hidden, and one each at once when it's shown again.
- [x] 3.4 With Spoolman configured on the fake Moonraker, take Spoolman away and bring it back: the Spoolman card's live weight updates resume without a reload.
- [x] 3.5 With Settings → Touchscreen open, hide the tab, change the VO screen's brightness from another client, and show the tab after a minute: it shows the new brightness at once.
