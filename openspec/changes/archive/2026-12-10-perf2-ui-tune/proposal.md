## Why

Tune → Motion keeps its live accelerometer connection open through a print and after the stream pauses itself, so Valve Oil's status service asks Klipper for the print state every 2 seconds for as long as the tab stays open. Switching browser tabs for a moment stops and restarts the accelerometer. A sixth tab, or a printer without the service, retries every 10 seconds forever, with two Moonraker requests each time. The rest of Tune does needless work on the operator's device and on Moonraker: Motion redraws its canvases at the display's rate when nothing changes, the Bed tab re-renders its mesh four times a second, every Tune tab lists the same folders again on every change in `config`, and past bed soak runs and Shake&Tune results are downloaded again on each visit.

## What Changes

- Motion holds no connection to the live stream while a print is printing or paused, and closes it once the stream pauses after 10 idle minutes. **Resume** opens it again, and a Shake&Tune run started meanwhile resumes it. Motion shows the same states as before.
- A hidden page closes the live connection after 5 seconds rather than at once, and at once during a hold. Reconnects back off to every 30 seconds after a minute of failures.
- Motion draws only while something it shows changes, and not while the scope is scrolled out of view.
- Tune's folder listings, bed soak runs, Shake&Tune results, phase correction reports and camera list are shared between cards and kept between visits, and read again only when they change.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `live-accelerometer`: when Motion holds its connection to the live stream.

## Impact

- `ui/src/components/tune/` only, plus one translated message in `ui/src/i18n/locales/*/motion.json`.
- No change to vo-status, Klipper or Moonraker.
