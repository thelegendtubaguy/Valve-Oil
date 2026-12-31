## Why

Issue #815. On the Q2's 480x272 panel the VO screen draws its 800x480 screens at 9/16, with 15 px bars at the left
and right, and its smallest text (section labels, units, status lines, the lines under values) comes out at 6 to 7
device pixels. The maintainer finds the Plus 5's and Smart 5's 800x480 panels small to read too, because their glass is
smaller than the Max 4's. The maintainer tried larger text on the Plus 5's rail, top bar, printing Home, and Box, and
chose it.

## What Changes

- The VO screen's text is a size or two larger on every printer, most for the smallest text: the rail's labels, the
  top bar, section labels, units, status and detail lines, the lines under values, and button labels. Big figures
  (temperatures, the print's percentage) stay about the size they are. Layouts stay where they are, giving a little
  room to the text where it needs it, such as smaller spools in Box's slot tiles.
- A translation too long for its space at the larger size falls back to today's size there rather than being cut short.
- The Q2 draws the same screens at 0.6 on an 800x453 canvas, filling its panel with no bars. Each screen fits that
  height as it fits 800x480. Text on the Q2 is about a fifth larger than today, before the larger sizes add to it.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: the screen keeps VO UI's look with type sized for the printer's panel rather than VO UI's sizes,
  and every screen fills the Q2's panel.

## Impact

The VO screen's frame, widgets, and screens (`rust/crates/vo-screen/src/screens/`, `src/ui/`), the panel scale and the
height screens lay out in (`src/gfx/geom.rs`, `src/screens/frame.rs`), the render command's panel sizes, its fixtures
and layout tests, the VO screen README, and the changelog.

Left out:

- A separate, denser layout for small panels. At 0.6 the Q2 shows the same layout as the 800x480 printers with the
  same device-pixel sizes a separate 640 px layout would give it, so a second set of screens to keep in step isn't
  needed.
- A text size setting. Every printer gets the larger sizes, which the maintainer chose on the Plus 5, and nothing in
  the change needs a choice between sizes.
- Valve Oil UI's sizes. VO UI runs in a browser with zoom and a keyboard, where its sizes read well.
- The installer's install screens and boot logo on the Q2. They are pictures drawn by the installer, not the VO screen,
  and stay shrunk to fit as they are.
