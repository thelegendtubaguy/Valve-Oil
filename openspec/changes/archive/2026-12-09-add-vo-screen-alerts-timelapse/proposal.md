## Why

The load alert's tune and RGB light and the timelapse settings can only be changed in Valve Oil UI or Fluidd. An operator at the printer has to find a browser to silence the alert, change its tune, or turn a timelapse on for the next print. The VO screen's Settings → Printer has only Motors off when idle.

## What Changes

- Settings → Printer on the VO screen gets the load alert's tune, as a list of VO UI's tunes with Play beside it, and its RGB light as a switch, shown on the same printers VO UI shows them. Both are saved with VO UI's `SAVE_VARIABLE` commands, and Play sends VO UI's `VO_LOAD_ALERT_TEST`.
- Settings → Printer gets a Timelapse row, while Moonraker has the timelapse component, saying whether it's on. It opens a Timelapse page with VO UI's Settings → Timelapse settings in three tabs, Capture, Parking, and Render, for VO UI's three cards, showing the same rows under the same conditions. Each change is posted to `machine.timelapse.post_settings` at once, as VO UI does. A setting `moonraker.conf` sets is shown and locked. A tab longer than the screen scrolls a row at a time when dragged.
- The VO screen takes `notify_timelapse_event`'s `newsetting`, so a change made in VO UI or Fluidd shows at once.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: the load alert and timelapse settings on Settings → Printer.

## Impact

- `rust/crates/vo-screen/`: Settings → Printer, a new Timelapse page and `src/data/timelapse.rs`, the commands in `src/data/commands.rs`, fixtures, and the committed `vo-services` build.
- `docs/vo-screen.md`, `docs/qidi-box.md`, `docs/print-start.md`, and `CHANGELOG.md`.
