# Tasks

## 1. The canvas and the Q2's scale

- [x] 1.1 Make the canvas height part of the panel's scale, 480 on 800x480 and 453 on 480x272 at 0.6 with no margins, and have the frame, `CONTENT`, scrims, sheets, pickers, overlays, and box snapping read it in place of 480. Verify with the scale, touch mapping, and redraw tests moved to 0.6, and with `vo-services screen render --panel 480x272` drawing the printing fixture edge to edge.
- [x] 1.2 Add a test that draws every fixture at 800x453 in every language and fails on text or a touch target outside the canvas, and fix each screen it fails on by sharing out its height or trimming a gap or picture. Verify with `cargo test -p vo-screen`.
- [x] 1.3 Update the VO screen README's description of the 480x272 panel and the render command.

## 2. Shared parts

- [x] 2.1 Move the rail, top bar, `widgets` (section label and its line box, buttons, pills, confirm), and `src/ui/` components (keypad, keyboard, picker, segments, slider, toast, toggle) to the design's sizes, with a row of buttons falling back to the old size before stacking. Verify with `cargo test -p vo-screen` and renders of the control, keypad, picker, and confirm fixtures at both panel sizes.

## 3. Home and the print

- [x] 3.1 Move Home, the printing page, the print's start, runout, spool choice, objects, tune, cancel and finished pages, print setup, and preheat to the design's sizes, keeping Russian's fan reading at full size. Verify with `cargo test -p vo-screen` and renders of their fixtures in English and Russian at both panel sizes.

## 4. Box and spools

- [x] 4.1 Move Box's slots, slot editing, tags, heater, backups, spool library, and spools pages to the design's sizes. Verify with `cargo test -p vo-screen` and renders of the `box-*`, `spool*`, and `spoolman*` fixtures at both panel sizes.

## 5. The other screens

- [x] 5.1 Move Files, Control, Settings, calibration, bed screws, drying, filament measuring, paired printers, standby, the screensavers, Klipper stopped, the probe notices, and the blank tag page to the design's sizes. Verify with `cargo test -p vo-screen` and renders of their fixtures at both panel sizes.

## 6. Release and checks

- [x] 6.1 Add the CHANGELOG.md line for larger text on the touchscreen and the Q2's full panel, and rebuild the printers' program with `scripts/build_vo_services.py --install`.
- [x] 6.2 Sync the change's spec into `openspec/specs/valve-oil-screen/spec.md`, archive the change, and pass `python3 scripts/check_changed.py`.
