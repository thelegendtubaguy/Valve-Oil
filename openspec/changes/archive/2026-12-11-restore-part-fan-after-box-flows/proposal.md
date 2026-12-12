## Why

On a Smart 5 with a QIDI Box, the part fan stayed at full for hours after the external spool was loaded between prints, until the operator turned it off (field report, 2026-12-11). Its klippy.log shows the load's flow completing at 17:08:05 and nothing else setting the fan. Valve Oil runs the part fan at full through QIDI's chute wipes and puts it back afterwards, but it took the speed to put back from the moment of the first wipe. QIDI's external-spool wipe turns the fan to full just before its `WIPE_NOZZLE_DROP`, read from QIDI's real `multi_color_controller` on every printer's firmware, so full speed was what the fan went back to once the nozzle had cooled. A Box slot's load turns the fan off before its wipe, so a fan the operator had on went off after the load, and QIDI's auto-reload purge in a print's tool change does the same, so the print's fan went off.

## What Changes

- After a Box flow, a print's tool change, or a chute wipe run on its own, the part fan goes back to the speed it had when the flow or tool change started, or when the wipe on its own started, not the speed at the first wipe.
- Everything else about the chute wipes' fan stays: full speed from the first wipe until the flow or tool change ends, full speed between prints until the nozzle is below 170 °C, heating or a print start ending that at once, a speed set by anything else staying, a Box flow started meanwhile taking it over, and a cancel's cooldown going on through a Box flow.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: QIDI Box chute wipes put the part fan back to its speed from before the flow or tool change, not from before the first wipe.

## Impact

- `vo_box_flow_recovery` (`installer/klipper/extras/box_flow_recovery.py`) and its header comment.
- Tests in `installer/tests/gcode_flow/test_box_flows.py` and `test_slicer_filament_change.py`.
- `docs/qidi-box.md`, `CHANGELOG.md`, and the external wipe's observation in `openspec/observations/qidi-platform.md`.
- Left out: a flow or tool change with no chute wipe, such as a print's ordinary tool change, where QIDI's load turns the fan off and the slicer pack sets it again after the change. Valve Oil sets the fan only where it turned the fan up, so those keep whatever QIDI and the print set.
