## Why

Setting a Box slot's filament is slow and confusing, on the VO screen most of all. QIDI's database lists 40 flat material types, so PLA-CF sits between PC and TPU and PLA Aero hides behind More. Brands come by count with Generic wherever its count puts it. On the screen, the three choice rows leave room for one row of 8 colors, so the 43 colors span six pages, and picking a color on a later page turns to a different page and hides the check. Several of the 43 colors can't be told apart on the panel. There's also no way to give a slot the same filament as another, which an operator needs when a spool will run out into the next slot.

## What Changes

- Material offers families (PLA, PETG, ABS, ASA, TPU, PA, PC, PET, PPS, PPA, PEBA, PVA). A family with several types shows them under it, for example PLA, PLA-CF, PLA Aero, and Support. Nylons (PA6, PA12, PAHT, UltraPA) go under PA, and each support filament goes under the material it supports.
- Brand puts Generic first, then the others A to Z, and shows every brand making the chosen type.
- Filament shows every product of that brand and type, named without the brand and type it repeats (Matte Basic, not QIDI PLA Matte Basic).
- Same as copies another slot's filament and color in one tap. Its row scrolls sideways when there are more slots than fit (four Boxes and the external spool).
- In use shows the colors in the loaded slots, each once with every slot holding it, ahead of the palette.
- The palette goes from 43 colors to 36, each with a name. Peach, dark green, ivory, off-white, slate, lilac, and periwinkle are removed. The chosen color shows by name instead of its hex code, and custom colors keep their hex code.
- VO UI's filament dialog lays the filament choices out on the left and the colors on the right (mockup B), with Same as across the top.
- The VO screen's filament page becomes a summary (mockup B). It has Same as, then Material, Brand, Filament, and Color, each opening a full page of large choices. Picking a choice returns to the summary. The Brand and Filament pages scroll instead of offering More, and the Color page shows all 36 colors without paging.
- Spool tag writing in VO UI and on the VO screen uses the same Material, Brand, and Filament choices and the same palette.
- Firmware before 01.01.07.01 keeps QIDI's numbered filaments, vendors, and colors. Only Same as and In use are added there.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-home-controls`: a new requirement for how VO UI's filament dialog offers materials, brands, filaments, Same as, In use, and colors.
- `valve-oil-screen`: the Box slot requirement points to the same choices and adds the summary page, scrolling pages, and a color page with no paging.

## Impact

- `ui/src/components/box/FilamentPicker.tsx`, `FilamentDialog.tsx`, and `ui/src/components/TagWriteDialog.tsx`, with the material grouping in `ui/src/state/` or `ui/src/qidi/`, and translations in `ui/src/i18n/locales/{en,es,ru}/box.json` for the color names and new labels.
- `rust/crates/vo-screen/`: `src/data/filaments.rs` (families, brand order, palette and names), `src/screens/qbox/edit.rs` and `parts.rs` (summary page, full-page choices, sideways and vertical scrolling), `src/app` gesture handling, `src/data/i18n.rs` (Russian), fixtures, and the committed `vo-services` build.
- `ui/dev/vo-screen/`: the approved screen mockups move here from `ui/dev/filament-ux/`.
- `docs/vo-screen.md`, the Box section of the operator docs, and `CHANGELOG.md`.
- Saved slot values don't change. Slots keep the same `filament_slotN`, `color_slotN`, and `vendor_slotN` values, and a slot whose color isn't in the new palette shows it as a custom color.
