# Proposal

## Why

A QIDI Box load's speed depends on `FAST_LENGTH` matching the length of the tube from the Box hub to the toolhead, and operators have to measure or guess it. Every 100 mm it falls short adds about 3 s to each load at the default speeds. The Smart 5 and Q2 still use QIDI's value, since nobody has measured one, and a Max 4's filament reached the sensor 1001–1016 mm into a push the installer sets to 950 mm. Every load already measures this distance, but only `klippy.log` gets it, and the log rotates. The last 4 MB of the maintainer's three printers' logs (2026-12-28) held two ejects and no loads. An operator whose load failed has nothing to look back at either, and nobody knows how many cuts a cutter blade has made.

The maintainer asked for the printer to measure this itself, tune itself with a margin, keep the measurements, and replay a load, unload, or filament change.

## What Changes

- The printer records every Box flow: its steps, each filament move with the distance it took, each sensor change, retries, errors, and how it ended. A filament change during a print includes the slicer's purge.
- One line for each flow is kept for good. The full record is kept for the newest 500 flows, and for the newest 100 that failed or needed a retry.
- `FAST_LENGTH` tunes itself for each slot, to 25 mm short of the shortest of its last 10 loads, once there are 3. A longer or shorter tube needs nothing from the operator.
- `UNLOAD_EXTRUDER_LENGTH` rises by itself, up to 120 mm, when filament takes longer to clear the toolhead sensor than the default allows for. It never goes below the default by itself.
- A value the operator sets still wins, and `default` goes back to the measured one. The installer stops saving its own `FAST_LENGTH`, and an update unsets the one it saved.
- Valve Oil UI's History gets a **Box** tab that lists the flows, shows each slot's measured lengths, and replays a flow on a timeline. A replay can be saved to a file, and a saved file opened on any printer.
- The printer counts every cut, in total and since the blade was replaced. Both UIs show the count and have **Blade replaced**.
- The support bundle includes the records.

### Left out

- Prometheus or another metrics database. The printers have 486 MB of memory, and sampling at intervals misses most of a 10 s load.
- Tuning speeds, accelerations, and the park and feed lengths. No measurement so far shows a better value, and the records are what would show one. How far behind the hub a slot can park depends on where its tube joins the others, which no sensor sees.
- A reminder to replace the blade. QIDI gives no number of cuts for it, and we have none of our own yet.
- Warning about a cut that missed, and retracting further before a cut to purge less. Both need the normal distances these records collect, and each is a proposal of its own.
- The replay on the VO screen. Stepping through a timeline and saving a file suit a browser. The VO screen gets the cut count.
- The toolhead's path during a cut or wipe, and the Box's feeding during a print.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-motion`: flows are recorded, kept, and replayed, and the fast push and the extruder's pull-back limit follow what the printer measures.
- `qidi-box-filament`: cuts are counted.

## Impact

- `installer/klipper/extras/`: `box_motion.py` and its parts, `cold_cut.py`, and a new `box_flow_record.py`.
- `installer/klipper/printers/*/printer_profile.cfg` and `installer/runtime/box_enablement.py`: the default fast push and the values the installer saved.
- `rust/vo-services/src/filaments/`: a store in `printer_data/valve_oil/box_flows.db`, and `status/support_extras.rs`.
- `ui/`: History's Box tab, the replay, Load/unload motion, and the cut count. `rust/crates/vo-screen/`: the cut count. Both with translations.
- `docs/qidi-box.md`, `docs/valve-oil-ui.md`, `docs/vo-screen.md`, `docs/troubleshooting.md`, and `CHANGELOG.md`.
- One more saved-variable write after a load or unload that measured something, and one after each cut.
