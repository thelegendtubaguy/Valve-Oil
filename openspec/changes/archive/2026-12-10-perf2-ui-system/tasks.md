## 1. Log viewer

- [x] 1.1 `log-tail.ts`: read by byte offset (window, new bytes, earlier bytes), rollover check on the byte before the last read, line sizes in bytes, MAX_LINES dropping that turns Show more off; verify with `system.test.ts` against a fake range server (follow, unchanged, rollover shorter and longer, Show more, cap, non-ASCII size).
- [x] 1.2 `Logs.tsx`: one read at a time, following paused while hidden, blocks with `content-visibility`, debounced search, match count in the memo.

## 2. Diagnostics and System

- [x] 2.1 `collectorObjects`, the payload of named objects, settings sent to the worker once per change, backoff after a hang, pause while hidden with a gap; verify with `diagnostics-collect.test.ts` and `system.test.ts`.
- [x] 2.2 State explorer: one query for open unsubscribed objects, none while hidden, `configfile` and `gcode` once.
- [x] 2.3 System charts not redrawn while hidden, axis time format cached, system info on Overview and Services only, Disk usage kept for a minute per folder.

## 3. Console

- [x] 3.1 `queueConsole` and the console store's queue; verify with `store.test.ts` and `printer-console.test.ts` (one update per burst, a command after the replies, no repeats after a history reload).
- [x] 3.2 Command help from `gcode.commands`, with one `printer.gcode.help` per Klipper start when missing; verify with `printer-console.test.ts`.
- [x] 3.3 Cached time format, off-screen lines skipped, debounced search, completions and filters not recomputed per render.

## 4. SSH console

- [x] 4.1 `shouldRetry` and parked retries; verify with `model.test.ts`.
- [x] 4.2 Window places stored on drag end, terminal size sent after resizing stops, suggestions not recomputed or stored when unchanged.

## 5. Browser checks

- [x] 5.1 Against the fake Moonraker during a print, follow `klippy.log` in System → Logs: after the first window, each 3-second read asks for only the bytes after the last one, and following stops while the tab is hidden and catches up when it's shown.
- [x] 5.2 Run `server.logs.rollover` for Klipper while following `klippy.log`: the viewer shows the new file from its first line.
- [x] 5.3 Open System → Diagnostics with a chart line reading an unsubscribed object, then hide the tab for a minute: no `printer.objects.query` meanwhile, queries resume when shown, and the Speeds chart breaks for that time.
- [x] 5.4 With Klipper's command list carrying help, the Console's list shows help and no `printer.gcode.help` is sent; with a list without help, one `printer.gcode.help` serves Home and the Console.
- [x] 5.5 With the SSH console's service absent, open and close the console: the page stops trying once the window is closed, and tries again at once when it's opened or the tab is shown.
