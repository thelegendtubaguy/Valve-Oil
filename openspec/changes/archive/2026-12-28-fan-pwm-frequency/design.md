## Context

Klipper drives these fans with software PWM, whose cycle time a board gets once, when Klippy configures it. `vo_box_heater_refresh` already sets the Box heaters' cycle time that way, from `klippy:mcu_identify`.

## Goals / Non-Goals

**Goals:** an owner can try frequencies without editing `printer.cfg`, which a QIDI update resets, or `box.cfg`, which Valve Oil stops updating once edited.

**Non-Goals:** hardware PWM, which some of these pins can't do; changing the frequency while Klipper runs.

## Decisions

- **One module for both.** The two fans take the same setting the same way, and a printer without one of them has nothing to change.
- **At Klipper's start.** Klipper's boards also take a new cycle time while running, but only with no fan update queued, and one sent at the wrong moment shuts the board down. A restart avoids that during a print.
- **30 to 1000 Hz.** On the Max 4 the Box fans still ran at 1000 Hz, and the exhaust fan didn't work at 2000 Hz.
- **Software PWM only.** An owner's own `hardware_pwm` setup keeps its frequency.

## Risks / Trade-offs

- A fan may not turn at a frequency it can't follow. The docs say to go back to 100 Hz. The exhaust fan at full speed isn't switched, so it runs at any frequency.
