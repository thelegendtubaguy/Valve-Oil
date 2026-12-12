## Why

On 2026-12-11 a long Max 4 print paused for a runout with no replacement slot. When the operator pushed new filament into the empty slot, Box 1's firmware hung and its watchdog restarted it, and Klipper shut down with `Lost communication with MCU 'mcu_box1'`. Valve Oil's stand-in for QIDI's app duties then did what QIDI's app does after that error. It restarted Klipper's firmware and, 40 s later, resumed the print through QIDI's power-loss resume, with nobody asking. The printer homed X and Y, heated, and printed while the operator stood at the Box with the slot still empty.

It printed about 5 mm above the part. QIDI's resume record is written only while a print is printing, and the pause had raised Z 5 mm and parked the head. QIDI's resume script starts with `SET_KINEMATIC_POSITION` at the recorded printing height, so Klipper took the raised head to be at print height, and every Z move after that was 5.12 mm high. The same script, from the touchscreen's resume offer, does this after any power cut or Klipper stop during a pause. It is also about 0.1 mm off after a stop while printing, since it sets the G-code position as the toolhead position.

The VO screen has no resume offer at all, so on a printer with the VO screen only VO UI in a browser offers to resume after a power cut. And a job Klipper's shutdown ended is `klippy_shutdown` in Moonraker's history, which neither screen offers.

## What Changes

- After one of the Klipper errors QIDI's app resumes from, Valve Oil still restarts Klipper's firmware, but resumes on its own only a print that was printing. A paused print isn't resumed. Its job is marked interrupted, so the touchscreen and VO UI offer the resume and the operator chooses when.
- Valve Oil records where the toolhead is with QIDI's resume record, while printing and whenever it moves during a pause. The power-loss resume sets that position, never lowers the head before X and Y are homed, and then lowers it to the print's height, so a print resumed after a pause, or after any stop, carries on at the right height. A record without that position resumes as before.
- The VO screen offers the power-loss resume as VO UI does. When the newest job was interrupted past its first layer and the printer can take it, it asks whether to resume or discard the print.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-app-duties`: Klipper errors during a paused print don't resume it, the resume record includes the toolhead's position, and the VO screen offers the resume.
- `printer-behavior`: power-loss resume starts from the toolhead's recorded position.

## Impact

- `rust/vo-services/src/qidi_agent/resume.rs` and `print_state.rs`, and their tests.
- `installer/klipper/extras/box_flow_recovery.py` (where Valve Oil already wraps QIDI's resume), `installer/tests/gcode_flow/test_power_loss_resume.py`.
- `rust/crates/vo-screen/` resume offer.
- `CHANGELOG.md`.
