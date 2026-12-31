# Tasks

## 1. Statistics between printers

- [x] 1.1 Start from a `dev` that has `spools-in-other-printers` (#1014) and `multiplate`. `git log` shows both merged.
- [x] 1.2 Work out the totals by day from history jobs in `peers/stats.rs`. Unit tests cover a print over midnight and over a clock change, a cancelled print, several plates, a job without a weight, one without an end, and jobs over 365 days old.
- [x] 1.3 Read the history in pages when a print has ended, at the start, and on pairing, and stop when a print starts. Tests cover a pause, a Klipper and a Moonraker restart, a print that ended while the service was down, deleted jobs, and a printer without history.
- [x] 1.4 Add the `stats` kind with its owner and file, without a switch. Tests in `sim.rs` cover a printer that was off, news through a third printer, an unpaired printer, a lost file, and a printer on an earlier release.
- [x] 1.5 Give the statistics at `/api/v1/stats`, say in the state that the printer has them and when they change, and rebuild `vo-services`. `installer/tests/interface/test_peers_shared.py` finds a print that ended on one printer in the other's answer.

## 2. The Printers page

- [x] 2.1 Give the fake Moonraker's paired printers cameras that stream at an address of their own, prints, and statistics, with one off, one on an earlier release, and a state with 16 printers. `ui/README.md` lists the new options.
- [x] 2.2 Add the route and its navigation entry, which leads to the first printer's page and is there only while printers are paired. Tests cover the entry on both printers' pages, an earlier release, and unpairing with the page open.
- [x] 2.3 Add the cards, with the time left, plate, and camera code shared with Home. Cameras stream from their own printer's address, with stills through the first one where that can't be reached. Tests show that only cards on screen in a shown tab stream and ask, that no stream passes through the first printer, that a stream without a picture and an HTTPS page fall back to stills, that those keep to one a second while the first printer prints, and what a card shows for a printer that is off, stopped, without a camera, or wants a login.
- [x] 2.4 Add the statistics with the period, chart, table, and totals for fun. Tests cover each period's days, a shorter history, a printer that is off or needs an update, and a period without prints.
- [x] 2.5 Translate the new text in every language, following `GLOSSARY.md`. The translation checks pass.
- [x] 2.6 Check the page at every width from a phone to a wide window, in light and dark, with 2 and 16 printers. Nothing overflows or is cut off.

- [x] 2.7 Show the print start's stage and the last print on the cards, with the start's row and the last print's wording from Home. Tests cover a start, a print that Moonraker hasn't ended yet, and a printer that wants a login.
- [x] 2.8 Warn on Home and the VO screen that the running print's spool may not last. Tests in both cover a print that comes to need less than is left, and one that two slots feed.

## 3. Docs and checks

- [x] 3.1 Describe the page and what its statistics count in `docs/paired-printers.md`, and add the changelog line. `scripts/check_docs.py` passes.
- [x] 3.2 Run `python3 scripts/check_changed.py` with everything passing.
