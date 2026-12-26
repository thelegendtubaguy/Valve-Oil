# Design

## Context

See proposal.md for why. These facts shape the approach.

- Klipper's `skew_correction` is a G-code move transform. `SET_SKEW` turns three lengths a plane into a factor, and each move's X and Y shift by the factors times Y and Z. It takes its place among the transforms when Klipper connects and then sees every move, corrected or not.
- `vo_box_flow_recovery`'s chute exit asks the transform below it for the position on every move unless only the bed mesh is below, since asking costs the bed mesh a Z lookup.
- `_VO_PRIME_RETRACT` ends the prime line in every start G-code pack since 26.11.20.1 and sends the event `vo_prime_handoff:retract`, which `vo_start_stages` already uses as the end of the print start.
- Klipper refuses to start with a `[skew_correction <name>]` section when `[skew_correction]` isn't loaded.
- Issue #936's lines give -0.0012 rad in XY, 0.0003 in XZ and -0.00007 in YZ, which moves the Max 4's far corner by 0.47 mm. On the fake Max 4, whole prints with those values, a filament change, a pause, and a part at the rear right ran without an error with both slicers' G-code.
- At 1° the shift is about 7 mm over 390 mm. The Max 4 has 2 mm of X travel past its 390 mm bed, and its cutter and chute are at fixed places in the frame.

## Goals / Non-Goals

**Goals:**

- One place holds the correction, so two sources can't add up.
- No cost to a print without correction.
- The same behavior on every printer.

**Non-Goals:**

- Changing the slicer's G-code.
- Replacing Klipper's skew commands for operators who already use them.

## Decisions

### Klipper's own correction, in the chain only while it corrects

Valve Oil's copy of `skew_correction.py` puts its transform in when a factor becomes nonzero and takes it out when all are zero, as `exclude_object` does. A new `vo_skew` module loads it on every printer and sets its factors. An operator's own `[skew_correction]` section, `SET_SKEW`, and `SKEW_PROFILE LOAD` then set the same factors rather than adding a second correction. A `SKEW_PROFILE LOAD` left at the end of the start G-code still wins over the choice, so the docs say to take it out.

*Alternative: a transform of Valve Oil's own.* It would correct twice for an operator who also loads a Klipper profile.

*Alternative: leave Klipper's transform in the chain always.* Every move of every print would pass it, and the chute exit would lose its shortcut.

### Profiles in saved variables

`vo_skew_profiles` holds each name's three factors and `vo_skew_profile` the chosen name. `VO_SKEW_PROFILE` saves, removes, and chooses them, and checks each line on the printer. Profiles in Klipper's own `[skew_correction <name>]` sections show in the list and can be chosen, without **Remove**, since they're in the operator's `printer.cfg`. `SKEW_PROFILE` is there only with the operator's own `[skew_correction]`, because its `SAVE` writes a section that would keep QIDI's Klipper from starting after an uninstall.

*Alternative: `SKEW_PROFILE SAVE` and `SAVE_CONFIG`.* That restarts Klipper for each change, and a section left after an uninstall would keep QIDI's Klipper from starting, the worst outcome in `openspec/contracts/safety/README.md`.

### When a print is corrected

| Moment | What happens |
|---|---|
| `vo_prime_handoff:retract` during a print | The chosen profile's factors are copied for this print and set |
| `TOOL_CHANGE_START`, a tool change, a pause | The correction is held, moves run at the printer's own positions |
| `TOOL_CHANGE_END`, the tool change's end, the resume's end | The correction goes on |
| Main status `print_end` or `cancelling`, or the print finished, cancelled, or failed | The factors go to zero |

The holds are the scopes `vo_box_flow_recovery` already keeps so filament changes and pauses move inside cancelled parts. The print's own position is kept across each change, so nothing moves when the correction goes on or off. The first line after one starts with a move to its own corrected start. Until then a travel along X or Y alone stays uncorrected, since that is how a filament change leaves the chute, and a 1° correction would slant the Q2's way out by almost 5 mm. The end comes from the status the end G-code and `CANCEL_PRINT` set first, before either parks.

With Off chosen, the module sets nothing, so factors an operator sets by hand stay as they set them.

### Limits

A plane over 1° is refused. That is far past what these printers show, and an error that large is a mistake in the line or a frame to square first, which Klipper's docs also advise. When a move is inside the X and Y travel and its corrected position isn't, the corrected position stops at the travel's end. A move that is outside the travel before correction still fails as it does now.

### Power-loss resume

The print-state recorder already adds `vo_toolhead_position` to QIDI's record, and it adds the print's factors the same way. The resume sets them once QIDI's restore has put the toolhead back and before the file runs on. The record is empty before the prime line's end, so a resume that reruns the start G-code isn't corrected through homing.

## Risks / Trade-offs

- [A hold ends in the wrong place and the next line starts up to the correction's size away] → Flow tests compare each part line after a filament change, pause, tool change, and timelapse with the line's own corrected position, on every printer.
- [A resume with wrong factors shifts the rest of a print] → The record holds the factors, not the profile's name, and tests resume with the profile changed and removed.
- [Stopping at the travel's end distorts a part's edge] → By less than a failed print costs, and only within the correction's size of the edge.
- [An operator measures a new test part with a profile still chosen] → The tab's help says to choose Off first.
