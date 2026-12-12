## Context

VO UI's `FilamentPicker.tsx` (`FilamentPicker`, `PillRow`, `ColorSwatches`, `FILAMENT_PALETTE`) serves the filament dialog and the spool tag dialog. The VO screen ports it in `rust/crates/vo-screen/src/data/filaments.rs` (`materials`, `brands`, `filaments`, `PALETTE`) and draws it in `src/screens/qbox/edit.rs` with `parts::chip_row` / `chip_grid`, which page with More. QIDI's database (`qidi_filament_config/filament-0.4.json`, 202 entries on the Max 4's 01.01.07.02) carries a flat `type` per filament, from `PLA` to `UltraPA-CF25`, and that type is the only material data there is.

The screen already scrolls lists by dragging. A press records the starting scroll, and the drag sets `base + from.y − to.y` clamped to a maximum within a clipped viewport (Settings → Screen, Time zone, Timelapse, Objects in `src/app/system.rs` and `print_flow.rs`). Nothing scrolls sideways yet, though `Gesture::Drag` carries x as well as y.

The approved mockups are B for VO UI and B for the screen in `ui/dev/filament-ux/main.tsx`, which run on a copy of the Max 4's database.

## Goals / Non-Goals

**Goals:**
- One family and type grouping, used by both VO UI and the screen, derived from the database's `type` alone, so filaments QIDI adds later group without a code change.
- VO UI's and the screen's palettes and color names stay identical, as they are today.
- No change to what is saved. The same `SAVE_VARIABLE` lines are sent, and a saved color outside the palette is never rewritten.

**Non-Goals:**
- The Fluidd fork's Box filament dialog. It isn't Valve Oil UI and keeps its own picker.
- The Spoolman card and VO UI's Filaments page, which edits the database.
- Grouping QIDI's numbered list on earlier firmware. It has no types to group.

## Decisions

**Families from the type's first segment.** `familyOf(type)` takes the text before the first `-`, and maps `PA<n>`, `PAHT`, and `UltraPA` to `PA`. Support types (ending `-S`) fall into their base's family by the same rule. Families come in a fixed order (PLA, PETG, ABS, ASA, TPU, PA, PC, PET, PPS, PPA, PEBA, PVA), followed by any others A to Z. Within a family the plain type comes first, then by filament count, then Support last. Type labels replace `-AERO` with ` Aero` and an `-S` type with Support, keeping the prefix when the family has several supports (PAHT Support). The alternative was a hand-kept table of every type. It would go stale on the next QIDI database update, and the mockup shows the prefix rule groups all 40 current types correctly. A test over the real database snapshot pins the grouping.

**Brand order and fallback.** Brands are Generic, then the rest A to Z case-insensitively. When the type changes and the current brand doesn't make it, the pick falls back to Generic, then QIDI, then the first brand. Today it tries QIDI first. The new order follows the operator's preference for Generic and matches the row's order.

**Filament labels.** A product's label drops `"<vendor> "` and then `"<type> "` when the rest isn't empty, so QIDI PLA Matte Basic reads Matte Basic and Bambu PLA stays PLA. Creality names such as CR-PLA Fluo keep everything after the vendor. Headings and summaries still show the full name.

**Palette as named pairs.** `FILAMENT_PALETTE` becomes `{ hex, name }[]` in VO UI, with names as i18n keys (`box.colors.<slug>`) in en, es, and ru. The screen's `PALETTE` becomes `[(u32, &str)]` with English names, translated through `data/i18n.rs` for Russian. The 36 colors are the 43 minus peach `#FFD6A5`, dark green `#1E7F5C`, ivory `#F4E9D0`, off-white `#F2EFE8`, slate `#5A6068`, lilac `#E7C6FF`, and periwinkle `#A2B9FF`. A test keeps the two lists equal, as one does for the accent palette. Colors compare case-insensitively by hex. A color not in the palette shows as custom with its hex.

**Same as and In use come from the Box model.** Same as lists the other slots with `present` (the external spool counts when it has a saved filament), in slot order. In use groups those slots plus the edited one by color. The tag-only screen page (an empty slot) and the tag dialog show In use but not Same as, because a tag write sets a spool, not another slot. On firmware before the database, Same as also copies `vendor_slotN`, and In use offers only colors that are in QIDI's `colordict`. Other colors can't be saved as an ID there.

**VO UI layout.** Same as is a sideways-scrolling strip of spool cards across the dialog's top. Below it are two columns. The left holds Material, the type row on an accent rule, Brand, and Filament as wrapping pills. The right is a fixed 9-wide color column with In use above the palette and the custom swatch. The dialog stays `wide` (880 px). The tag dialog gets the same rows and palette in its existing layout, because its size and multi-color logic stay as they are.

**Screen summary page.** `Edit` gains a `step: Option<Step>` (Material, Brand, Filament, Color) and scroll offsets (`same_as_x`, `in_use_x`, `list_y`). `step == None` draws the summary: the Same as strip (164 px cards), a card of four 52 px rows, and the existing bottom row (Read tag, Write tag, name, Save). Each step draws its page with Back in the top bar. Picking a type, brand, filament, or color sets `step = None`. Picking a family sets it only when the family has one type. `color_page`, `more`, and `more_page` go away, which removes the page-turn bug at its source.

**Scrolling on the screen.** Vertical lists (Brand, Filament) use the existing pattern, with a press saving `list_y` and the drag clamping it to the content height and drawing into a clipped viewport. Sideways strips add the same pattern on x, chosen by where the press lands. A drag moves the strip only when it starts inside the strip's rect. The existing tap and drag split keeps a drag from also picking a chip. Material (12 families and at most 12 types) and Color (one In use row plus 4×9) fit 800×480 without scrolling.

## Risks / Trade-offs

- [QIDI adds a type the prefix rule groups wrongly, such as a brand-new nylon name] → It lands in its own family at the end of the row, which is still pickable. The snapshot test is updated with the database.
- [Operators used to the flat material list look for PLA-CF in the first row] → It is one tap away under PLA, and the summary shows "PLA · PLA-CF".
- [Slots saved with a removed color show as custom] → This is intended, because the value isn't changed. It reads as a hex code until the operator picks a named color.
- [Sideways and vertical drags on the same page] → Each drag goes to the region the press started in. The summary has only the sideways strip, and the Brand and Filament pages only the vertical list.

## Migration Plan

Nothing is migrated. The saved variables are unchanged, so rolling back restores the old picker with every slot as it was.
