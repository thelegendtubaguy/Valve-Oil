# Proposal

## Why

Some VO screen drawing runs for hours on the printers' shared CPU. The Control → Lights effect preview redraws 13
times a second through whole prints, and the default Clock screensaver costs 0.90% of a core all night. Objects
redraws the whole plate for a toolhead move, every dialog blends the whole panel a pixel at a time, and a drag draws
at the touchscreen's report rate. Pages also rebuild their data several times a frame.

## What Changes

- Control → Lights and its effect picker hold their previews still while a print runs or is paused. Between prints
  they animate as before. The printer's lights are untouched.
- A finger's drag draws at most every 16 ms, the panel's own frame rate, and only the latest drag position counts.
- The Clock screensaver keeps 4 frames a second. Its frames ride on the second's status update instead of waking the
  screen a fifth time.
- Drawing gives the same pixels for less work. Translucent fills and text blend with NEON, damage areas grow only for
  polygons and merge only when their union isn't much bigger, and each area's steps are worked out once for its
  bands. Spool pictures are kept wherever they scroll to, glyph extents are kept per glyph, and `/proc/self/smaps` is
  read once.
- Pages work out what they show once a frame. This covers Home's Box model, the print screen, Objects' count, the
  print setup's right column, the Files list and its results, Settings → Screen's layout, the Time zone page's
  regions, Updates' status, and the filament page's lists.
- Updates' install progress card no longer draws steps below itself when it is cut short.

## Capabilities

### New Capabilities

- None.

### Modified Capabilities

- `valve-oil-screen`: adds Lights previews holding still during a print.

## Impact

- `rust/crates/vo-screen/src/{gfx,ui,panel,screens}/**`, `src/app.rs`, `src/app/pace.rs`
- Small edits in `src/app/print_flow.rs`, `src/data/time_zone.rs`, `src/data/filaments.rs`
- `tests/redraw.rs`
