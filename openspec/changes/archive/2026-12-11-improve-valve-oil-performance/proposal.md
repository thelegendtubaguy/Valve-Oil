# Proposal

## Why

An audit of Valve Oil at `fbe867bd` found work repeated in the QIDI agent's file methods, in Home's light previews, and in Tune's bed-soak history. QIDI Studio asks for the file list and the file stats together, and each one walked the whole library. Home's light previews drew at the display's rate. Tune read every saved bed-soak run when the Bed tab opened, though Setup needs only the newest run for each target.

A second audit, of the whole product at `a5d5b23e`, found two more. QIDI's Z homing touches the bed twice to check itself and tries again for as long as the touches disagree, so a bed sensor that never settles keeps Z probing forever. The VO screen, sorting a folder by print time during a print, redid the whole order after every metadata answer instead of every 25.

## What Changes

- The QIDI agent answers file list and file stats from one library scan, kept for up to a second and dropped when Moonraker reports a file change.
- Home's light previews draw at most 15 times a second, still only while the Light control tab is shown and no print runs.
- Tune's Bed tab reads the newest run for each bed and chamber target, and the rest of the archive only when Past runs opens, four files at a time.
- The Klipper switch builds its answer before the restart thread starts.
- The interface tests give each test worker its own ports.
- Z homing stops with an error after 10 checking pairs in a row disagree.
- The VO screen redoes a folder's time order every 25 answers and with the last during a print too.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-app-duties`: file list and stats share one library scan.
- `valve-oil-home-controls`: light previews draw at most 15 times a second.
- `valve-oil-calibration-controls`: bed-soak history loads when Past runs opens.
- `printer-behavior`: Z homing's check stops after 10 disagreeing pairs.

## Impact

- `rust/vo-services/src/qidi_agent/`, `rust/vo-services/src/status/klipper.rs`, and the committed `vo-services` binary.
- `ui/src/components/home-deck/OutputsCard.tsx`, `ui/src/components/tune/BedSoakCard.tsx`, `ui/src/qidi/vo-bed-soak.ts`.
- `installer/tests/interface/`, `scripts/run_installer_core_tests.py`.
- Every copy of QIDI's `homing.py` Valve Oil installs (`installer/klipper/qidi/` and Valve Oil's Klipper in `klipper/`), with new patch hashes in `installer/package.yaml` and `installer/supported_upgrade_sources.yaml`.
- `rust/crates/vo-screen/src/app/files.rs`.
- No new process, setting, endpoint, or dependency.
