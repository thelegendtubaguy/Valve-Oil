# Design

## Context

The VO screen already localizes only owned literals through `Ui::tr` and the `data::i18n` catalog. Settings rows localize their titles through `row`, but direct text, `Label`, segmented controls, pickers, and option tables retain their supplied strings.

## Goals / Non-Goals

**Goals:**
- Localize the remaining owned Settings → Printer and Timelapse copy at its producer.
- Preserve Moonraker keys, commands, camera names, and unknown saved values. Units are owned text and follow the language, as `мм/с` does on the print card.
- Exercise visible Russian states with normal fixtures and the native renderer.
- Give Settings → Screen's language choice a full row without losing any Screen setting or warning below the 800×480 viewport.
- Animate the existing Clock block with continuous diagonal travel and edge reflections, keeping all of it on screen.

**Non-Goals:**
- Translating common renderer primitives, user/external content, brands, or unrelated settings screens.
- Redesigning unrelated screens, reducing font size, or changing actions or persistence.

## Decisions

- Use the existing `Ui::tr` catalog for direct owned literals and make the Timelapse metadata expose localized display labels selected by the current language. This keeps identifiers separate from display copy and avoids a renderer-wide translation path.
- Keep camera names and unmatched saved values on their current raw path. They originate outside Valve Oil and can be intentionally named in another language.
- Add focused Russian fixtures by copying representative existing printer/Timelapse states and selecting `language: "ru"`; cover loading, failed read, scrollable parking, and picker overlays. The redraw fixture test will include each file automatically.
- Render every changed fixture at 800×480 with the existing `vo-services screen render` command. Fix text space by normal layout/translation choices, not smaller type or truncation.
- When the localized printer row title and its measured controls do not fit side by side, place the title above the controls. Apply this to motors-off choices and load-alert tunes; retain the compact row where it fits. Check that later controls do not cover text, including the longest tune name.
- Keep Screen's existing 52 px control rows, make Language the second full-width row, and scroll the Screen card only by its measured overflow. Reuse the local drag pattern used by Timelapse, draw the existing page mask over scrolled content, and copy only the visible portions of touch targets into the finished frame so controls under the bar or below the viewport cannot fire.

- Reuse Logo's triangle-wave motion for Clock, with the measured standby bounds and existing edge padding, at 4 frames a second and 12 px a second, on whole pixels. Add a Clock-only animation deadline to the event loop; do not increase printer polling or change the cadence of other screensavers. Use the selected language when recording screensaver previews too.
- Each Clock frame redraws the whole column, so the frame rate sets its CPU. At 10 frames a second it took 2.72% of a core in standby on the Smart 5, against the 1% budget. Text items' redraw bounds use their glyphs' outline extents instead of the typeface's tallest reach, which roughly halves a Clock frame's pixels and shrinks every screen's text redraws; 4 frames a second with 3 px steps keeps the motion a glide. Measured on the Smart 5 in standby, Clock takes 0.90% of a core (dev's minute drift 0.20%), Logo 0.33% (0.37% before), and Stats 0.17%; Home and Printing are unchanged at 0.30% and about 0.4%.

- Measure localized button contents including icons and padding before dividing a row. Keep horizontal labels when they fit; stack icons above full labels in the narrow print action row. Allow the motors-off label to wrap where the unhomed controls share the row. Preserve all commands, enabled states and touch-target sizes.
- Use a homing-specific catalog key rather than the navigation Home key. Name the repeat action «Повторить печать» and the current object «Печатается». Size live-stat tiles from their complete headings, values and sublabels; identify auxiliary cooling explicitly. Check text and icon bounds against buttons and neighboring controls using the actual font.

## Risks / Trade-offs

- [A longer Russian option may collide with the fixed row controls] → measure the actual localized labels in the existing layout and inspect native renders; retain readable controls rather than truncating.
- [A generic translation could alter external data] → translate only owned literals before data is merged into controls, and keep camera/saved fallback values raw.
- [Adding the Language row can hide identity or warning controls] → clamp scrolling to the measured card overflow, indicate it with a scrollbar, cover scrolled pixels outside `CONTENT`, and clip touch targets to that same rectangle. Draw the Screen rows below the fixed navigation frame, with dialogs and keyboards above it; verify that scrolling leaves every header pixel unchanged.

## Migration Plan

No stored format, command, or rollout change is required. Reverting the catalog/display changes restores English presentation without affecting persisted settings.
