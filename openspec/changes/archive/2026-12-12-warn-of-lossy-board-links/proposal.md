## Why

Issue #544: a Max 4's THR link lost commands in bursts for two days before a print stopped with `MCU 'THR' shutdown: Missed scheduling of next digital out event`. Issue #680 is the same failure, ending in `mcu 'THR': Unable to connect`. Valve Oil now says in the console when Klipper keeps resending a board its commands, but a console line scrolls away, and an operator who wasn't watching it never sees it.

## What Changes

- A board reported as lossy gets a printer warning naming it, which Valve Oil UI and Fluidd show and the console prints at startup and after each home. It says to turn the printer off and reseat the board's cable at both ends, and if it keeps happening, to replace the cable or contact QIDI support.
- The warning stays until the board has gone an hour without a resend, or Klipper restarts.
- The console line and Diagnostics give the same advice.

## What's left out

- The warning doesn't pause or stop a print. A lossy link often keeps printing, and stopping a print would fail it for a problem that may not end it.
- The VO screen shows no printer warnings yet, so it doesn't show this one. Showing the printer warnings there is a change of its own.
- No setting turns it off. A board that needs resends has a fault to fix.

## Capabilities

### Modified Capabilities

- `klipper`: a lossy MCU link is a printer warning until it has gone an hour without a resend.

## Impact

- `installer/klipper/extras/klipper_health.py` and `installer/klipper/extras/printer_warnings.py`.
- `installer/runtime/diagnostics.py`: the advice for a lossy link.
- `docs/troubleshooting.md`: the printer warning and when it clears.
