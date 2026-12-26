# Proposal

## Why

Skew correction can't be set up on a Valve Oil printer by following a calculator's steps. In [issue #936](https://github.com/thelegendtubaguy/valve-oil/issues/936) an operator has measured a Calilantern on a Max 4, and the calculator tells them to load the profile in `PRINT_START` and clear it in `PRINT_END`. Valve Oil's start G-code never runs `PRINT_START`, so the profile would never load, and the operator is left editing the slicer's start G-code by hand and again after each update of it.

## What Changes

- Tune in Valve Oil UI gets a **Skew** tab. The operator pastes the calculator's `SET_SKEW` line, sees the skew it gives for each plane, and saves it under a name.
- The tab lists **Off** and the saved profiles, and the one chosen applies to every print until it's changed. Off is the default.
- The VO screen offers the same choice in Settings → Printer once there's a profile.
- The printer applies the chosen profile when the prime line is done and ends it when the print ends, however it ends. Nothing changes in the slicer, and files already sliced with Valve Oil's start G-code are corrected too.
- Filament changes, pauses, parking, and the cutter keep the printer's own positions, so a correction never moves them off the cutter or the waste chute.
- A correction that would take a move past the printer's travel stops at the travel's end instead of failing the print.
- A print resumed after a power loss carries on with the correction it was printed with.

### Left out

- Prints with QIDI's start G-code, since new features come with Valve Oil's own.
- Measuring the skew. The operator prints and measures the test part, and its calculator does the arithmetic.
- Scaling for shrinkage, which the Calilantern's calculator also reports. That belongs to the filament, in the slicer.
- Choosing a profile for one print in the print dialog. Skew belongs to the printer, and nobody has asked to change it from print to print.
- Adding a profile on the VO screen, where the calculator's line can't be pasted.

## Capabilities

### New Capabilities

None. Skew correction joins the existing calibrations.

### Modified Capabilities

- `tuning`: adds skew profiles, how and when a print is corrected, and the Skew tab.
- `pause-cancel-and-resume`: a power-loss resume keeps the print's skew correction.
- `valve-oil-screen`: adds the choice of profile.

## Impact

- `klipper/klippy/extras/skew_correction.py`, and a new Valve Oil module and macro file in `installer/klipper/`.
- `installer/klipper/extras/box_flow_recovery.py` and `rust/vo-services/src/qidi_agent/print_state.rs` for the power-loss resume.
- `ui/` and `rust/crates/vo-screen/`, with translations.
- `docs/tools.md`, `docs/settings.md`, and `CHANGELOG.md`.
- The VO screen's mockup is in `ui/dev/vo-screen/skew.tsx`.
