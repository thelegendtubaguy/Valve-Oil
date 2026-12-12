## Why

Valve Oil UI's System screen, console, and SSH console kept loading the printer from pages nobody was looking at. Following a log re-read the whole log from where the viewer opened every 3 seconds, several MB an hour into a print. Diagnostics copied all of Klipper's state and configuration to its chart worker every second for the rest of the page's life, and asked Klipper every second for objects the page doesn't subscribe to, hidden or not. The state explorer polled each open object on its own. Each console component asked Klipper for every command's help, on every Home visit and Klipper state change, although the same help arrives with the command list read when Klipper starts. The SSH console retried a missing service every 10 seconds forever. On the printer that is Moonraker and Klipper main-thread time during prints, the kind of host load that has slipped steps. In the browser, console bursts redrew per line and long logs redrew in full.

## What Changes

- The log viewer reads a window from the end, then only bytes written since, and earlier bytes for Show more. It checks the byte before where it left off to see the file wasn't rolled over, and reads a rolled-over log from its new end. Following waits while the page is hidden. Show more stops at the 20,000-line cap, and the size shown counts bytes.
- Diagnostics charts send the worker only the objects their collectors name, and Klipper's settings once per Klipper start. Collecting pauses while the page is hidden, and the lines break there. A collector that hangs backs off up to a minute instead of restarting the worker every second.
- The state explorer queries all its open, unsubscribed objects in one request every 2 seconds, not while hidden, and `configfile` and `gcode` once per opening and Klipper start.
- The console's command help comes from printer state's start-of-Klipper `gcode.commands` read, with one `printer.gcode.help` per Klipper start for a Klipper that leaves help out. Klipper replies are added to printer state and the console in one update per 16 ms.
- System charts aren't redrawn while the page is hidden. System info loads on Overview and Services only, and Disk usage is kept for a minute per folder while its files don't change.
- The SSH console retries a service that doesn't answer only while its window or tab shows and the page is visible, except that a shell the page had in the last 10 minutes is always sought. Window drags store their place once, when they end, and the shell hears a terminal size 120 ms after resizing stops.
- Browser-only savings: log lines drawn in blocks the browser skips off screen, console lines skipped off screen, debounced searches, cached time formats, suggestions and completions not recomputed when nothing changed.

## Capabilities

### New Capabilities

- `valve-oil-system-tools`: how System's log viewer, Diagnostics charts and state explorer, and the console read from the printer.

### Modified Capabilities

- `valve-oil-ssh-console`: when the console retries a service that doesn't answer.

## Impact

- `ui/src/components/system/`, `ui/src/components/console/`, `ui/src/components/ssh-console/`, `ui/src/screens/System.tsx`, `ui/src/screens/Console.tsx`.
- `ui/src/state/printer.ts`: the console's batching and the command help kept from the settings query.
