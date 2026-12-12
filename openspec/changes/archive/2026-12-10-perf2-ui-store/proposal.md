## Why

Every open Valve Oil UI tab costs the printer, hidden or not. A tab left in the background keeps Moonraker encoding and sending it the whole Klipper status, which on a Box printer is about 9 KB/s and about 1 to 1.5% of a Moonraker core per tab while printing, and keeps Klipper polling objects nothing on the page reads. Meanwhile the hidden tab gets things wrong. Its temperature charts record a flat line for the time it was hidden, its title's print percentage stops moving, and a connection that died without closing (printer power cut, phone changing network) shows frozen values as live for minutes. In the browser, the Box card, the temperature cards and the top bar's status redraw several times a second for changes they don't show.

## What Changes

- After a tab has been hidden for 60 s, its Klipper subscription shrinks to what a hidden tab still shows or reacts to: the print's state and progress for the tab title, the update banner and printer warnings, and the pause, runout, external spool question, Box failure and probe offset notices. The websocket stays open. Shown again, the tab subscribes in full at once and takes the whole answer, with no reconnect and no blank screen.
- The temperature history is read again from Moonraker's store when a tab is shown after samples were missed.
- Status, host statistics and the temperature sample are applied together once per frame, and through a timer while hidden, so the tab title keeps up in the background.
- A silent connection is asked a question after 10 s and dropped if it doesn't answer in 5 s. Reconnect delays are spread, and a reconnect is tried at once when the page is shown or the browser comes back online.
- A connection that drops after it was open keeps the screens on the printer's last state, with a strip saying the printer can't be reached, instead of replacing them with a blank page.
- Objects no screen reads from the subscription (`webhooks`, `pause_resume`, `probe`, TMC drivers, `closed_loop`, `box_heater_fan`, `smart_output_pin`, `gcode_macro TIMELAPSE_TAKE_FRAME`) are no longer subscribed.
- While Klipper is in error or shutdown, its state is checked every 10 s instead of 2 s. Startup and a lost Klipper stay at 2 s.
- Every `useBox` on the page shares one derivation and keeps it while nothing the Box shows changed. The top bar's status and the Control temperature chart select only what they show.

## Capabilities

### New Capabilities

- `valve-oil-ui-printer-connection`: how Valve Oil UI follows the printer over Moonraker's websocket while shown, hidden, and when the connection drops.

### Modified Capabilities

None.

## Impact

- `ui/src/moonraker/client.ts`, `ui/src/state/printer.ts`, `ui/src/state/box.ts`, `ui/src/state/box-model.ts`, `ui/src/state/klipper-commands.ts`, `ui/src/lib/store.ts`, `ui/src/App.tsx`, `ui/src/components/TempChart.tsx`, and their tests.
