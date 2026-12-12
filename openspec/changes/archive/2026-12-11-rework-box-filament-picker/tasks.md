## 1. Shared model

- [x] 1.1 In VO UI, add the family and type grouping, brand order, brand fallback, and filament labels from design.md beside `FilamentPicker.tsx` (or in `ui/src/qidi/`). Add a test over a fixture copy of the Max 4's `filament-0.4.json` that pins the families, PLA's and PA's types, PLA's brand order, QIDI PLA's labels, and the Generic → QIDI → first fallback. Verify with `npm test` in `ui/`.
- [x] 1.2 Replace `FILAMENT_PALETTE` with the 36 named colors and add `box.colors.*` names in en, es, and ru. Verify with the i18n check and a test that a removed color (`#F2EFE8`) reads as custom with its hex.
- [x] 1.3 Port 1.1 and 1.2 to `rust/crates/vo-screen/src/data/filaments.rs` (`families`, `types`, `brands`, `product_label`, named `PALETTE`), with Russian names in `data/i18n.rs`. Add tests on the same database fixture and one that checks VO UI's and the screen's palettes are equal. Verify with `cargo test -p vo-screen`.

## 2. VO UI dialogs

- [x] 2.1 Rebuild `FilamentPicker` as Material with the type row on the accent rule, Brand, and Filament, all shown with no More, and rework `ColorSwatches` to name the chosen color and accept an In use group. Update `FilamentPicker`'s tests. Verify with `npm test` and by checking the dialog in `npm run dev` against the fake Moonraker.
- [x] 2.2 Lay out `FilamentDialog` as mockup B, with the Same as strip scrolling sideways across the top, filament choices on the left, and In use and the palette in a 9-wide right column. Same as copies the filament and color, plus `vendor_slotN` on earlier firmware. Add tests that Same as plus Save sends the source slot's `SAVE_VARIABLE` lines, and that In use groups shared colors. Verify with `npm test`, and with the dev dialog on four Boxes in the fake Moonraker.
- [x] 2.3 Give `TagWriteDialog` the new rows, palette, and In use, without Same as. Verify with its existing tests and a dev check of a write dialog.
- [x] 2.4 Update the Box section of `docs/qidi-box.md` for Same as, In use, and family-then-type materials. Verify by reading it against the dialog.

## 3. VO screen

- [x] 3.1 Move the approved screen mockups (summary, Material, Filament, and Color pages) from `ui/dev/filament-ux/` into `ui/dev/vo-screen/home-box-files.tsx` in place of `box-slot-edit`, and remove `ui/dev/filament-ux/`. Verify the mockups render at `/dev/vo-screen/#box-slot-edit` and the new ids under `npm run dev`.
- [x] 3.2 In `screens/qbox/edit.rs`, replace `color_page`, `more`, and `more_page` with `step` and the scroll offsets. Draw the summary and the four step pages, where picking returns to the summary and a single-type family returns at once. Same as copies like 2.2, and the tag-only page leaves Same as out. Add `qbox/tests.rs` cases for each pick returning, Same as copying, and Save sending the same lines as VO UI. Verify with `cargo test -p vo-screen`.
- [x] 3.3 Add vertical scrolling for the Brand and Filament pages and sideways scrolling for the Same as and In use strips, following the Settings → Screen press and drag pattern, with clipped viewports. Add app tests showing a drag scrolls only the strip or list it started in and picks nothing, and that the last Bambu PLA filament can be reached. Verify with `cargo test -p vo-screen`.
- [x] 3.4 Replace `box-slot-edit` and add fixtures `box-slot-edit-material`, `box-slot-edit-filament` (Bambu PLA, scrolled), `box-slot-edit-color`, and `box-slot-edit-four-boxes`. Verify by rendering each with `vo-services screen render` against its mockup, and with `tests/redraw.rs` on both panel sizes.
- [x] 3.5 Update `docs/vo-screen.md` for the summary page, and the `edit.rs` and `filaments.rs` module comments. Verify by reading them against the mockups.
- [x] 3.6 Rebuild the committed `vo-services` with `python3 scripts/build_vo_services.py --install`. Verify with the `rust` check.

## 4. Integration

- [x] 4.1 Add the picker changes to the unreleased section of `CHANGELOG.md` in operator terms. Verify with `python3 scripts/check_changed.py`.
