## Context

QIDI's app, and Valve Oil's stand-in for it (`vo-qidi-agent`), watch `webhooks.state_message`. On `Lost communication with MCU`, `Heater extruder not heating at expected rate`, or `Move queue overflow` while printing or paused past layer 1, they send `FIRMWARE_RESTART`, wait for ready, wait 40 s, and call `printer.print.power_off_print`. QIDI's Moonraker reads the `print_state` section of its config table, packs every key in it, and sends it to Klipper's `SDCARD_POWER_OFF_CONTINUES_PINT_FILE`. QIDI's `virtual_sdcard._set_printer_state_internal`, the same source in QIDI's and Valve Oil's Klipper, builds the script.

```
SET_KINEMATIC_POSITION X=<gcode x> Y=<gcode y> Z=<gcode z>
G90
G1 Z<gcode z + 5> F300
M400
G28 X Y
BED_MESH_PROFILE LOAD=<profile>
SET_GCODE_OFFSET X=<homing x> Y=<homing y> Z=<homing z>
CLEAR_NOZZLE_PLR HOTEND=<target>
G1 X<gcode x> Y<gcode y> F3000
M109 S<target>
G1 Z<gcode z> F300
...
```

Z is never homed. Klipper takes the head to be at the recorded G-code Z, which is where it physically is only while printing and only up to the G-code offset.

## Decisions

**Only printing prints resume on their own.** A pause is an operator's or a runout's decision to stop, and the operator may be at the printer. The stand-in still restarts Klipper's firmware, with its retry after `Failed automated reset of MCU`, since nothing can resume until Klipper is ready, and the restart moves nothing. It then marks the newest job, the one the shutdown ended, `interrupted` with `server.history.update.one_job_id`, which QIDI's Moonraker provides and VO UI already uses to discard an offer. Both screens offer the resume for an interrupted job past layer 1. Only a job whose status is `klippy_shutdown` or `klippy_disconnect` is changed. Alternatives were to leave the print to be restarted from the start (losing hours of print) or to resume into a paused state (QIDI's script has no such mode).

**The toolhead's position goes in QIDI's record.** The stand-in writes `vo_toolhead_position`, `toolhead.position` as compact JSON, into `print_state` with each record it writes while printing, and while paused every time the position changes, at once. QIDI's Moonraker sends every key in the section and deletes the section when a job starts or ends, so the key needs no Moonraker change and goes away with the rest. A record written by QIDI's app, or by an older Valve Oil, has no key and resumes as before.

**The resume script is changed where Valve Oil already wraps it.** `vo_box_flow_recovery` wraps `_set_printer_state_internal` when its source hash matches. After QIDI's method builds the script, the wrapper rewrites two lines of it in place. `SET_KINEMATIC_POSITION` gets the recorded toolhead position, and the lift before `G28 X Y` goes to the higher of QIDI's lift and the recorded Z, so the head never moves toward the print before X and Y are homed. The final `G1 Z<gcode z>` then lowers it to print height with QIDI's restored offset. A script without those lines, or a position that isn't three numbers within the axis limits, is left as QIDI's.

**The VO screen offers the resume as VO UI does.** It reads the newest job and `print_state.current_layer`, offers when the job is interrupted, the layer is above 1, Klipper is ready, and no print is running or paused, and sends `printer.print.power_off_print` on Resume or marks the job cancelled on Discard.

## Risks

- A power cut between the pause's lift and the write of the new position leaves the old one. The write follows the status update that carries the move, within about a second. The record is no worse than QIDI's.
- Jogging Z during a pause is recorded the same way.
