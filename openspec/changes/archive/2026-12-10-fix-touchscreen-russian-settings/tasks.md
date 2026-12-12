# Tasks

## 1. Russian setting copy

- [x] 1.1 Localize the remaining Valve Oil-owned Settings → Printer and Timelapse labels, states, tabs, options, and picker titles at their producers while preserving raw external values; verify targeted `vo-screen` unit tests pass.
- [x] 1.2 Add focused catalog/data regression assertions for Russian owned copy and unmodified external camera/saved values; verify `cargo test -p vo-screen` collects and passes them.

## 2. Fixture-backed visual coverage

- [x] 2.1 Add Russian fixtures for printer load-alert controls and Timelapse loading, error, scroll, and picker states; verify redraw tests render all fixtures at 800×480 without mismatch.
- [x] 2.2 Render each changed Russian fixture with `vo-services screen render` into the task artifact directory and inspect that owned copy is legible without shrinkage or truncation. Include long tune names, locked rows, and both ends of scrolling settings; verify controls do not cover text.

## 3. Change validation

- [x] 3.1 Run `openspec validate fix-touchscreen-russian-settings --strict`, scoped Rust tests/build, and `python3 scripts/check_changed.py`; record exact outcomes and artifact paths.

## 4. Separate Screen language row

- [x] 4.1 Move Settings → Screen's language picker to its own full-width row, preserve every existing control and warning, and reuse the local row-scroll pattern with viewport-clipped hits.
- [x] 4.2 Add focused English/Russian layout and reachability coverage, including the lower Screen content after a drag, and fixtures for the long Screen warning.
- [x] 4.3 Render normal and long-warning Settings → Screen fixtures in both locales at 800×480 into the task artifact directory; run format, scoped Rust tests, clippy, and strict OpenSpec validation.
- [x] 4.4 Rebuild the committed ARM64 program and run `python3 scripts/check_changed.py` for the final language-row change; refresh the complete Russian render set.

## 5. DVD-style Clock motion

- [x] 5.1 Replace Clock's minute drift with diagonal reflected motion using the existing triangle wave and measured content bounds.
- [x] 5.2 Schedule Clock frames independently of printer samples; test cadence, stopping after wake, edge containment, reflections and Russian previews.
- [x] 5.3 Render a native animation preview and verify partial redraws match full frames.
- [x] 5.4 Rebuild the ARM64 artifact and run the complete changed-path checks for the combined candidate.

## 6. Reported Russian control defects

- [x] 6.1 Reproduce the six reported surfaces with real-font geometry checks; correct contextual homing/repeat-print/status copy and localized button and fan-tile sizing without changing actions or safety gates.
- [x] 6.2 Check English and Russian idle, printing, paused/resuming, homed/unhomed, Box and object states; render corrected native screenshots and run Rust tests, formatting, Clippy and strict OpenSpec validation.

## 7. Takeover review fixes

- [x] 7.1 Translate Timelapse units in Russian; keep `row_widths` cells inside the row when labels overflow; restore the main spec's language wording.
- [x] 7.2 Read `total_jobs` as Moonraker sends it (`12.0`) so Stats shows; check each screensaver fixture shows its own screensaver.
- [x] 7.3 Make `bench/measure.sh` enter standby through the control file, since the VO screen ignores a one-minute sleep.
- [x] 7.4 Bound text redraws by their glyphs' outlines; test that text never draws outside its bounds.
- [x] 7.5 Run Clock at 4 frames a second in 3 px steps; measure Clock, Logo, Stats, Home, and Printing on the Smart 5 against dev.
