# Proposal

## Why

QIDI tells owners to oil the X and Y rods and grease the Z screws, and to move the toolhead and the bed while they do it. Nothing on the printer remembers when that was last done, and operators jog the axes by hand with oil on their fingers ([issue #1030](https://github.com/thelegendtubaguy/valve-oil/issues/1030)).

QIDI's maintenance pages, read on 2026-12-31, give these intervals.

| Printer | X and Y rods | Z screws |
|---|---|---|
| [Max 4](https://wiki.qidi3d.com/en/Max4/Maintenance-Manual), [Plus 5](https://wiki.qidi3d.com/en/Plus5/Maintenance-Manual), [Q2](https://wiki.qidi3d.com/en/Q2/Maintenance-Manual) | 2 to 4 weeks | 1 to 3 months |
| [Smart 5](https://wiki.qidi3d.com/en/Smart5/Maintenance-Manual) | none given | 3 months, or monthly with frequent use |
| Q2C | no page found | no page found |

## What Changes

- Control gets a **Lubricate** tab in Valve Oil UI and on the VO screen, with two jobs, **Oil the rods** and **Grease the screws**. Both have the same names, wording, choices, and states.
- Each job starts with **Get ready**. It asks whether the build plate is clear, homes the printer, and parks the toolhead at the waste chute, out of the way. For the screws the bed then goes up as far as it can, and for the rods it goes halfway down.
- **Oil the rods** then has **Spread the oil**. The printer slides the toolhead along X and Y, and the picture shows the oil spreading as it goes.
- **Grease the screws** then has **Lower the bed** and **Raise the bed**, so the operator can reach the whole screw.
- Each job shows one button at a time, for the next move, and **Stop** while the printer moves.
- A job that finishes is recorded by itself. **Already oiled** and **Already greased** record one done by hand.
- When a job is due, Home's print card shows one line between prints, such as "Rods last oiled 5 weeks ago", with the job and a way to skip it this time. Nothing else announces it.
- The operator sets how often to be reminded for each job, or never. It starts at the long end of QIDI's range, 4 weeks for the rods and 3 months for the screws, on every printer.
- Home's Toolhead menu in Valve Oil UI also opens both jobs, above Klipper's commands. The VO screen's Home has no Toolhead card, so it has no such menu.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `motion-and-hardware`: spread oil along the X and Y rods, move the bed for greasing its screws, and keep when each job was last done.
- `valve-oil-ui`: offer both jobs under Control and remind of them on Home, in Valve Oil UI and on the VO screen.

## Impact

This adds a Klipper module with its commands, status, and saved settings, a tab and a job view in both UIs, a line on both Homes, translations, docs, and tests.

Left out of what the issue asks for:

- **The QIDI Box, fans, nozzle, and desiccant.** The printer has nothing to move for them, so they would only be entries to tick off, and the maintainer doesn't want a checklist.
- **Intervals in print hours or filament used.** QIDI gives its intervals in weeks and months. An idle printer isn't reminded, which covers the common complaint about reminders by date.
- **Phone and email notifications.** The line on Home is enough until an operator asks for more.
- **Running the last stretch of each rod.** Behind the bed the toolhead fits only between narrow limits, and beside the cutter it can hit the lever, so the sweeps stay clear of both.
