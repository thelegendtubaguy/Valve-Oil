# Design

## Context

The VO screen records each frame as a list of steps and redraws only the areas where steps changed
(`ui::damage`), a band of rows at a time. `tests/redraw.rs` holds every fixture's partial redraw to the pixels of
drawing it whole. The screen runs on CPUs 0 and 3 at Nice 10, next to Moonraker.

## Goals / Non-Goals

**Goals:**
- Cut the drawing that runs for hours (Lights preview during prints, Clock standby, Objects during prints, dialogs).
- Keep every pixel a person sees the same, except the Lights preview during prints, which the operator chose.

**Non-Goals:**
- Changing the Clock's frame rate, the Lights preview's rate between prints, or any screensaver's look.
- Requests, subscriptions and polling, which `perf2-screen-requests` changes.

## Decisions

- **Lights preview.** `control::led_time` gives the previews a fixed mid-cycle moment (2250 ms, the moment whole-minute
  fixtures show) while `print_progress` says a print runs or is paused, and `light_animating` stops the 75 ms timer
  then. Printer status already shows progress during a print, which still follows the status.
- **Drags.** `gesture_at` keeps the latest drag and shows it at most every 16 ms (`DRAG_EVERY`), on a timer in the loop's
  wake time. Every drag handler measures from where the finger went down, so the latest drag alone gives the same
  scroll. A press, tap, hold or release shows the waiting drag first.
- **Clock.** The status update's sample already draws a Clock frame; it now starts the Clock's next quarter second,
  so a second has four wakes, not five. Each frame shows the same quarter-second step as before.
- **Blending.** `blend_span` and `blend_mask` do `blend`'s arithmetic four pixels at a time with NEON (widening
  multiply-accumulate, then `vaddhn` for the `(v + (v >> 8)) >> 8` rounding). Unit tests compare them with the scalar
  code over many alphas, colors and lengths. Every canvas pixel is opaque, so forcing alpha to 255 changes nothing.
- **Damage.** Every step but `Step::Polygon` is drawn by the canvas's own per-pixel code, which `regions_match_the_whole`
  now checks for layers, pictures and highlights too, so areas grow only to hold polygons. Two areas merge only when
  their union is at most 1.5 times their areas plus 4096 px, so the toolhead's crosshairs stay two lines. Overlapping
  areas are each drawn from the page up, so the overlap is drawn twice with the same pixels.
- **Spool layers** draw with the box's corner at the origin and are keyed by the look, the centre's fraction of a
  pixel and the box size. Whole-pixel scrolling hits the cache.
- **Print setup.** The right column is drawn once at its scroll and drawn again only when the column got shorter than
  the scroll, using `Ui::mark`/`Ui::rewind`.
- **Settings → Screen** records its rows straight into the frame and cuts the touch targets recorded after a mark to
  the viewport (`Ui::clip_hits`), as the child frame did.

## Risks / Trade-offs

- [A future step kind drawn inexactly when cut] → `tests/redraw.rs` checks every fixture redrawn in part against the
  whole, and `regions_match_the_whole` checks each kind the canvas draws.
- [Drags look less smooth] → 16 ms is the panel's own frame time, so no frame a person could see is dropped.
- [Overlapping areas draw some pixels twice] → bounded by the 1.5 ratio; the Objects plate drops from 128,663 px to
  61,209 px a toolhead move.
