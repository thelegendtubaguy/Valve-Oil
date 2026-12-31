## Context

Screens are laid out in CSS px on an 800x480 canvas, inside `screens::frame::CONTENT`, and drawn on the panel through a
`Scale`: 1 on 800x480 panels, and 9/16 with 15 px margins left and right on the Q2's 480x272 panel. The height 480 is a
constant through the frame, `CONTENT`, full-screen scrims and sheets, and `Scale::snap`. Text sizes are literals at each
call (about 450 of them), mostly VO UI's 11 to 20 px, with line boxes derived from them (`widgets::lh`) or written out.
The Plus 5 trial changed the rail, top bar, printing Home (print card and heater column), and Box's slots page.

## Goals / Non-Goals

**Goals:**

- One layout for every printer, with the Q2 drawing it at 0.6.
- The larger sizes the maintainer chose on the Plus 5, on every screen.
- Each fixture checked to fit at 800x480 and 800x453.

**Non-Goals:**

- Changing what a screen shows or does, or its layout beyond giving room to text.
- Valve Oil UI's sizes.

## Decisions

**The Q2 draws at 0.6 on an 800x453 canvas.** 480 / 0.6 is 800, so the width fills the panel, and 272 / 0.6 is 453.3.
The canvas height becomes part of the panel's `Scale` (480 for 800x480, 453 for 480x272), and everything that used 480
reads it: the frame's rail and progress line, `CONTENT`, scrims, sheets and pickers centred on the screen, and `snap`,
which keeps reaching the panel's edges for a box that touches two edges of the canvas. `CONTENT` becomes a function of
the canvas. 0.6 is 3/5, so whole CSS px land on fifths of a device pixel, and boxes snap as they do at 9/16. Touch maps
back through the same scale. Alternatives: an 853x484 canvas at 9/16 fills the panel but leaves text as small as
today's, and a separate 640x363 layout at 3/4 gives the same device sizes as 0.6 does with the larger text, at the cost
of a second set of screens to keep in step.

**One table of sizes.** Each size moves by the same step everywhere, so the screens stay consistent with each other and
with the Plus 5 trial:

| VO UI | VO screen | Used for |
|---|---|---|
| 11 (section label, overline) | 12.5 | `widgets::SECTION_LABEL`, with its line box |
| 12, 12.5 | 13.5 | pills, small badges |
| 13 | 14 | units, lines under values, notes, hints; 15 for a status line under a name |
| 14 | 15 | detail lines, secondary text |
| 15 | 16 | rows, controls, segments |
| 16 | 17 | button labels; 18 for a line of figures |
| 17, 18 | 19 | names, titles |
| 19, 20 | 20, 21 | panel and card titles |
| 22 and over | the same, or 1 to 2 larger where room allows | big figures |

The rail's labels go from 13 to 15. A line box written out for a size follows it (`lh` of the new size, or the same
leading). Where a size is a named constant, the constant changes. Elements that only frame text (a tile, a pill, a row)
grow by what their text needs, and a picture or spool beside them shrinks where the height is fixed, as Box's slot
spools go from 68 to 56.

**A long translation falls back to VO UI's size there.** A label measured too wide for its space at the larger size is
drawn at its old size. Widths shared out by text (a row of tiles or buttons) are worked out from the larger sizes so
English and most translations get them, and a row whose labels don't fit at the larger size uses the old size for the
row, before it stacks icons over labels as it does today. Russian's fan reading keeps its full size, as the spec has it.
Alternative: a global factor applied inside text measuring and drawing. Line boxes and fixed heights written beside the
text wouldn't follow it, so text would crowd or clip where nothing checks it.

**Fitting 453 tall.** Screens that share their height out (heater columns, card stacks, lists) already follow
`CONTENT`. A screen that stacks fixed heights is fixed by sharing the spare height out, or by a smaller gap or picture,
not by a different layout for the Q2. A test draws every fixture at 800x453 and fails on text or a touch target outside
the canvas, alongside the redraw tests that already run each fixture on both panels.

## Risks / Trade-offs

- [The Q2 is community-supported and nobody here checks it on the panel.] → Every fixture is drawn and checked at
  800x453, the redraw tests run at 0.6, and the touch mapping's tests move to 0.6.
- [Larger text crowds a screen in a language its fixtures don't cover.] → The layout tests run each fixture in every
  language, and the fallback to the old size keeps a long label whole.
- [Screens keep their mockups' layouts with larger text, so they no longer match VO UI's sizes.] → The spec names the
  difference, and VO UI keeps its own sizes.

## Migration Plan

Nothing is stored. An update installs the new screen, and the previous release's screen comes back with a downgrade.
