## Context

`vo_box_flow_recovery` wraps QIDI's `DROP_TRASH` and `WIPE_NOZZLE_DROP`. Each Box flow run (`start_flow`, `FLOW_RETRY`) and each print's `T_MANAGER` is a fan scope. The first wrapped wipe recorded the part fan's speed as the one to put back, set the fan to full, and the end of the last scope put it back, or, between prints with the nozzle at 170 °C or hotter and its heater off, held it at full on a timer until the nozzle cooled.

QIDI's scripts set the fan before their wipes (QIDI's real `multi_color_controller` on the Max 4, Plus 5, and Q2 build `f87e3141…` and the Smart 5's `caee552f…`, 2026-12-11, and the recorded stand-ins in `installer/tests/gcode_flow/qidi.py`):

| Script | Fan before the wrapped wipe | Speed put back before this change |
| --- | --- | --- |
| `EXT_WIPE` (flows 6, 9, 12) | `M106 S255`, then `WIPE_NOZZLE_DROP`, then `M106 S0` | full, held for good once the cooldown ended |
| `BOX_LOAD` then `BOX_WIPE` (flows 1, 2, 8, 10) | `M106 S0` in the slot load, then `DROP_TRASH` | off |
| `T_MANAGER`'s auto-reload purge | `M106 S255`, `G4 P5000`, `M106 S0`, then `DROP_TRASH` | off |
| Unloads, ejects, `EXT_UNLOAD`, the completion wipe | nothing | the speed before the flow |

## Goals / Non-Goals

**Goals:** put back the speed from before the flow or tool change, keeping every other part of the fan behavior in the printer-behavior spec.

**Non-Goals:** a flow or tool change without a wrapped wipe still leaves the fan to QIDI and the print.

## Decisions

**Record the speed when the first scope opens.** When no fan scope is open and no speed to put back is held (none taken over from a cooldown), opening a scope reads the part fan's speed. The first wipe in the scope takes that as the speed to put back. A wipe with no scope open reads the speed when it starts, as before. The speed is dropped when the last scope closes, so a flow paused between steps reads it again when `FLOW_RETRY` resumes it; the operator may have set the fan meanwhile. Recording at the first wipe and correcting for each QIDI script's fan commands was rejected, as it would depend on every QIDI build's scripts.

**Cooldown handover unchanged.** A scope opening during a between-prints cooldown still takes the cooldown's saved speed and stops the timer. That saved speed is now itself from before the earlier flow. A cancel's cooldown, which sets the fan to full before a Box flow starts, is read as full when the scope opens, the same value the first wipe read before, so `vo_part_fan` still turns the fan off once the nozzle cools.

## Risks / Trade-offs

- [The operator changes the fan during a running flow, before its first wipe] → that speed is lost, where it was kept before. A flow runs for a minute or two, and the fan goes back to what it was when the operator started the flow.

## Migration Plan

Installed with the Klipper module on update. Nothing to migrate.
