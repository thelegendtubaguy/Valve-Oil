# Tasks

Start once `add-spool-library` is merged and archived.

## 1. Finding and pairing

- [x] 1.1 Add `vo-services peers` with the group's file, the greeting, and finding printers. Verify with unit tests for a stock printer's announcement, a changed address, a turned down offer, and a damaged file, and that no answer, log line, or support bundle holds a key.
- [x] 1.2 Add sealed messages. Verify with unit tests that a changed, repeated, or wrongly addressed message and one from an unpaired printer are refused, and that both sides carry on after either restarts.
- [x] 1.3 Add pairing, joining a group, and unpairing. Verify in `installer/tests/interface/` with several services as printers for accept, decline, timeout, a restart midway, repeated requests, a changed key giving other digits, a third printer joining while one is off, a full group, and a printer unpaired while off.
- [x] 1.4 Install, update, and uninstall the unit and its nginx routes, recognizing each earlier form of the block. Verify with the lifecycle tests and `nginx -t` on each printer's stock site.
- [x] 1.5 Update `rust/README.md` and `docs/under-the-hood.md`, and rebuild `vo-services`. Verify that the Rust and docs checks pass.
- [x] 1.6 Keep up with the group by gossip through `foca`, with signed keys between any two members and changes read from at most 3 others. Verify with tests of 16 services in one process for a printer that goes away and comes back, one that restarts, a group cut in two and joined again, a member removed while its messages are under way, and a stranger's message, that a change made anywhere reaches all within a minute, and that one printer's requests in a minute are no more in a group of 16 than in one of 5.

## 2. One address

- [x] 2.1 Add the `/printer/<id>/` route and its access check. Verify with interface tests against a real nginx for encoded file names, WebSockets, an upload and a download larger than its buffers with nothing written to disk, an unknown ID, a page, a POST, and a WebSocket of a browser that this printer's Moonraker doesn't let in without a login, also with a made-up cookie, a login on the other printer, another website's POST, and a printer that is off.
- [x] 2.2 Make Valve Oil UI work under a path and keep each printer's browser data apart, with the check on new uses of the page's origin and storage. Verify by running the UI tests at the root and under a path, including cameras, uploads, the SSH console, and the printer screen.
- [x] 2.3 Add the printer menu and the page for a printer that isn't answering. Verify with UI tests and two fake printers in `ui/dev/fake/` for switching on the same screen, reloading, no paired printers, and the first printer restarting.
- [x] 2.4 Show another printer's camera as stills, at most one a second while the printer in between prints. Verify with UI tests.

## 3. Settings and the pairing questions

- [x] 3.1 Add Settings → Paired printers to Valve Oil UI, with the offer, the pairing question, adding by address, unpairing, and the switches, in every language. Verify with UI tests for each and the translation checks.
- [x] 3.2 Add the same to the VO screen. Verify with `vo-screen` tests for the same cases, a request during a print, and one that arrives with a question about the print open.
- [x] 3.3 Add `docs/paired-printers.md` with pairing, the one address, what is shared, and who can control what, and link it from `docs/README.md` and `docs/valve-oil-ui.md`. Verify with the docs checks.
- [x] 3.4 Add a **Network and ports** section to `docs/paired-printers.md` with a table of each port, its direction, what uses it, and whether it's encrypted. Say what to allow between two networks or VLANs, that a guest network or client isolation keeps printers apart, what a paired printer's page sends unencrypted, what goes to the internet, and that no port has to be opened on the router. Link it from `docs/troubleshooting.md` for a printer that isn't found or isn't answering, and from `docs/under-the-hood.md`. Add the check to `scripts/check_docs.py` that the table has every port `vo-peers` listens on or connects to. Verify with the docs checks, and that they fail with a port left out.
- [x] 3.5 Show only the latest alert with a count of the others, say in the pairing question what will be shared, and move the switches to Settings from when a printer is found. Verify with UI tests and VO screen fixtures.
- [x] 3.6 Add the Spools page to both UIs' navigation, with a spool's weights and Delete for one in no slot, and the filament library beside it in Valve Oil UI. Verify with UI tests, VO screen fixtures, and the size test on the page's reads.
- [x] 3.7 Draw every spool with the filament that's left going round like a clock, by one rule in both UIs, and grams left under 100 g in the warning color. Verify with tests for full, half, a fifth, less than that, nothing left, and unknown, and VO screen fixtures.

## 4. Sharing filaments and presets

- [x] 4.1 Give own filaments, presets, and notification services a UUID when they are made, and existing ones at the update. Verify with tests that it survives a rename, an edit in either UI, an edit of a preset in Fluidd, an install, and a rolled back install, and that a second update makes no new ones.
- [x] 4.2 Add the order of changes, the pages of changes, and passing them on. Verify with a test that makes random changes, deletions, restarts, and cut connections on four printers with wrong clocks and ends with the same items on all, one that puts an earlier database back and then adds items, and one that gives different items the same names and local IDs throughout and never mixes them.
- [x] 4.3 Share filaments. Verify with unit tests for one ID used twice, one name used twice, a rename, a deleted filament added again under its name, edits of a filament the other doesn't ship, a deletion while a slot has the filament, a print and a pause, Moonraker away, and an install that is rolled back, and that Klipper reads the library again only when a filament changed.
- [x] 4.4 Add joining, and the list that asks about items that look the same, in both UIs. Verify with tests for identical items joined at once, different values, keeping both, the same pair joined on two printers apart, a printer that was off, slots and spools that had the item that gave way, and that everything else is shared before the answer.
- [x] 4.5 Read a tag by every ID and name its filament has had. Verify in `installer/tests/klipper/` for a tag written before a rename, one written on the other printer, and one from an earlier release.
- [x] 4.6 Share presets. Verify with unit tests for a missing heater, a target out of reach, an unknown command, a preset changed in Fluidd, one that starts to fit, and a deletion.
- [x] 4.7 Update the Export and Import text in `docs/qidi-box.md`. Verify with the docs checks.

## 5. Sharing spools

- [x] 5.1 Add the tables, each spool's UUID, its filament sent by UUID or shipped ID, and the sum of each printer's use. Verify with unit tests for a new spool after an earlier library is put back, a filament with another local ID on each printer, one the other printer doesn't have, use while apart, the same count arriving twice and out of order, a weight set on either printer, a tag both knew, a deletion while the other has it loaded, and a database opened by the release before.
- [x] 5.2 Verify with a generated library that a shared spool averages at most 250 bytes, that a tag, a charge, and a page still scan neither `spool` nor `tag`, and that one change sends one spool.
- [x] 5.3 Show a spool's printer and its number there in both UIs and find it by that number. Verify with tests in both.
- [x] 5.4 Update the spool library's part of `docs/qidi-box.md` and `docs/spoolman.md`. Verify with the docs checks.

## 6. Notification services and alerts

- [x] 6.1 Share notification services. Verify with unit tests for the same service on both, joined and not, more than 10 together, an edit without the address, and that no answer to a UI holds a whole address.
- [x] 6.2 Follow the printer for alerts and show them in Valve Oil UI. Verify with interface and UI tests for each event, one that is over, a page opened later, a restart, and a printer without a service or an alert to give, which isn't followed.
- [x] 6.3 Update `docs/notifications.md`. Verify with the docs checks.

## 7. Release downloads

- [x] 7.1 Tell paired printers of a new release and check on their word. Verify with tests for a release GitHub doesn't have, another feed, a repeated word, and a print under way.
- [x] 7.2 Copy a release from a paired printer and keep it for the others. Verify with tests for a wrong checksum, a copy cut off, a slow one, a printing printer, a download under way on the other, a stopped `vo-peers`, little free space, and an archive kept past 7 days, each ending with the release installed.
- [x] 7.3 Add the kept archive to the safety checks' states and run `python3 scripts/check_safety.py --only` for the update operations with the maintainer's OK. Verify that every property holds.
- [x] 7.4 Update `docs/install.md`. Verify with the docs checks.

## 8. Integration

- [x] 8.1 Test two printers on neighboring releases against each other, with each kind of sharing at a number the other doesn't know. Verify that only that kind stops and Settings names the older printer.
- [x] 8.2 Add the `CHANGELOG.md` lines, linking issue #498. Verify with the changelog check.
- [x] 8.3 Merge the latest `origin/dev` and run `python3 scripts/check_changed.py`. Verify that every check passes.

## Workflow follow-up

- Sync the spec deltas and archive the change in the same branch before opening the PR.
