# Design

## Context

`vo_bed_dry` already does most of what the moves need. It runs only between prints, homes only what Klipper reports unhomed (`G28 X Y`, then `G28 Z`), lowers the bed, and refuses a print start through `vo_print_guard`. Both UIs ask for an empty bed before it starts.

These facts from the printers' profiles and tests shape the moves:

- Z homes by touching the plate with the nozzle, so anything on the plate is in its way.
- Behind the bed the toolhead fits only between narrow X limits (`REAR_LIMITS` in `installer/tests/printer_geometry.py`), Y384 on the Max 4, Y320 on the Plus 5, Y180 on the Smart 5, and Y270 on the Q2. Each profile has it as `rear_window_y`.
- On the cutter's side of `cutter_guard_x` a toolhead that moves along Y meets the cutter's lever. `cutter_side` says which side.
- A running G-code command holds Klipper's G-code lock, so a Stop sent as G-code waits for the move to end. Phase correction, chopper tuning, and pressure advance measuring each take their Stop through an API endpoint instead.
- `vo_motors_off` turns the motors off after 5 idle minutes unless the operator changed it, and Klipper then no longer knows where the axes are.
- Every load, unload, and filament change already moves the toolhead to the waste chute with the same macros.

## Goals / Non-Goals

**Goals:**
- One Klipper module owns the moves, the dates, and what is due, so both UIs and the console show and do the same thing.
- No new position per printer. The sweeps come from values each profile already has.

**Non-Goals:**
- A general maintenance list, or a place for other tasks to join.
- A setting for sweep speed, passes, or distance.

## Decisions

### One module, `vo_lubricate`

| Command | What it does |
|---|---|
| `VO_LUBRICATE JOB=<rods or screws>` | Gets the printer ready for that job |
| `VO_LUBRICATE JOB=rods MOVE=spread` | Sweeps |
| `VO_LUBRICATE JOB=screws MOVE=down` or `MOVE=up` | Moves the bed to that end |
| `VO_LUBRICATE_RECORD JOB=<job>` | Records it as done now. `UNDO=1` puts the previous date back, `SKIP=1` skips it this time, and `EVERY=<days>` sets the reminder, 0 for never |

A move is refused unless the printer is ready for its job and that move comes next. Klipper runs one command at a time, so a move sent by both UIs would otherwise run again after the first, with the operator's hands perhaps back in the printer.

The endpoint `vo_lubricate/stop` ends a move. The status has the job the printer is ready for, the move that runs, the move that comes next, the stretch of each axis the job has covered, and for each job its last date, its days, and whether it's due. The UIs draw the position from Klipper's `motion_report`, which they already follow.

The alternative was macros with the dates in each UI's own storage. A macro can't be stopped partway, and the two UIs would disagree about what is due.

### Moves

**Get ready.** It homes what isn't homed as a dry does, then runs `_VO_CHUTE_APPROACH` and `_VO_PARK_CLEAR_OF_CHUTE`, which is where a finished load leaves the toolhead (in the chute on most printers, just in front of it on the Smart 5). The toolhead leaves before the bed moves, so the bed rises with nothing over it but the back of the toolhead.

The bed's top is Z 5 and its bottom is 10 mm above the end of Z's travel, both at `travel_speed_z`. A filament change in a print's first layers already puts the toolhead at the chute with the bed about this high, on every printer. The last 5 mm would uncover no useful length of screw, and leaves room for a bed that has lost its level with the motors off. The bed isn't held to the dry's `bed_dry_z`, which keeps a heating bed off the chamber heater's outlet and would leave the lower part of the screw covered.

For the rods the bed goes halfway down instead of up. The sweeps pass over the bed, and an operator who reaches for the rods needs the room.

**Rods.** X sweeps at `bed_center_y`, from 5 mm inside `cutter_guard_x` on the cutter's side to 10 mm short of the other end of X's travel. Y sweeps at `bed_center_x`, from 10 mm inside the front to 5 mm in front of `rear_window_y`. Each goes there and back four times at 50 mm/s, every printer's X/Y homing speed, which is about a minute on each axis of a Max 4. The toolhead leaves the chute with `_VO_LEAVE_CHUTE` first and goes back to it after.

**Holding still.** `vo_motors_off` turns the motors off after 5 idle minutes, less than greasing takes. Z would then be unknown, and the next press would send the bed up to touch the nozzle. So `vo_motors_off` waits while `vo_lubricate` is ready for a job, for up to 30 minutes after its last move.

**Stop.** Moves are sent in pieces of 0.4 s with about half a second queued ahead, and the module checks for a stop between them. Each piece ends at rest, since Klipper plans 2.5 s of moves ahead when they join up, and a stop would come that much later. At these speeds a piece takes a few milliseconds to slow down and start again. A home can't be split, so a stop during one takes effect when it ends. The chute moves are QIDI's own positions and short, and also run to their end. Emergency stop works throughout.

### The plate question belongs to the UIs

Both UIs ask when the operator chooses Get ready, whatever is homed, as Dry does. Asking only when Z needs a home would be fewer questions, but raising the bed under a tall print is as bad as homing onto it. The later moves don't ask again, since the operator is at the printer by then. The console commands don't ask, as `G28` doesn't.

The alternative was one button that homed as part of the first sweep. The operator would have oiled the rods with the toolhead in the way, and the home would have come as a surprise.

### What is due

`vo_lubrication` in Klipper's saved variables holds, for each job, its last date, the one before it, the skip date, the days, and whether a print has started since. The first start with this release saves that day as the date to count from. A clock that hasn't been set doesn't start the count. The module works out what is due whenever its status is read, and saves only when something changes, which is at most once for a print. The installer already carries saved variables through updates and reinstalls.

Requiring a print since the last time keeps an idle printer quiet and needs no second unit beside weeks. Counting only the days the printer printed was considered, but "last oiled 10 weeks ago" beside "every 4 weeks" with nothing due would look broken.

### Where it shows

- **Control → Lubricate** comes last in both. It's hidden while a print runs or is paused and while a dry runs, as Move is on the VO screen during a dry.
- **Home's line** is inside the print card in Valve Oil UI. On the VO screen it takes the Fans strip's place while it shows, because squeezing it in hides the last print's name. Fans stay under Control. With a finished print it goes under the picture, unless a failed print's message is there.
- **The picture** is drawn once for each UI from the same shapes, dull where dry and amber where covered.

## Risks / Trade-offs

- [The operator says the plate is clear when it isn't] → The same risk as Dry and every home. The sweeps run with the bed lowered, so only a Z home or raising the bed can reach a part.
- [Oil drips on the build plate, and prints stop sticking there] → The text says to cover the plate or take it out once the printer is ready. No later move of the job touches the plate or homes Z.
- [Hands in the printer when a move starts] → A move starts only from a press, one move for each press, and the job says to keep hands out beside the button. The moves are at homing speed or slower.
- [A scheduled print starts while someone is greasing] → The start waits for a running move, but not for the operator. This is so today for anyone working in the printer, and a job doesn't cancel a schedule the operator set.
- [The ends of the rods get no fresh oil] → The sweeps cover about 90% of each axis on the Max 4 and about 82% on the Smart 5. The toolhead only goes further to cut, wipe, and purge. The text says to oil the whole rod by hand.
- [The Smart 5 page suggests a dry lubricant] → The same page says light oil suits the rods and grease the screw, so the wording is the same on every printer.
