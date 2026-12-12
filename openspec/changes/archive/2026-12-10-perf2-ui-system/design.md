## Context

The System screen, the G-code console, and the SSH console run in operators' browsers, often in several tabs left open for days. Their requests land on Moonraker and Klipper on the printer's four slow cores, shared with the print.

## Decisions

### Log tail by byte offset

`log-tail.ts` keeps, for the lines held, where they start in the file (`first`), where the next read starts (`end`, just after the last line end read), each line's size, and the unfinished last line. Following asks for `bytes=<end - 1>-`. The first byte must equal the byte read there before (a line end). A 416 means the file is now shorter, and a different byte means it was replaced and written past the old end. Either way the viewer reads the last window of the new file, from the size in `Content-Range` when the browser shows it, or from the answer's own length. A 206 with no new bytes returns the same tail object, so nothing redraws. Show more asks for `bytes=<start>-<first - 1>`, at most 4 MB at a time, and prepends. Dropping lines past MAX_LINES moves `first` by their recorded sizes and turns Show more off. Line sizes come from the bytes, so the size shown is in bytes.

Following uses a 3-second interval that skips while a read runs or the page is hidden, and reads at once when the page shows again.

The view groups lines in blocks of 200 by line number. Each block is a memoized component with `content-visibility: auto`, so a poll that adds lines redraws only the last block and the browser lays out only blocks near the view.

### Diagnostics payload

`collectorObjects` lists the objects collectors read through `printer.<name>` or `printer['<name>']`. A collector that reads `printer` any other way gets every subscribed object, as before. `evalCollectors` takes `configfile.settings` out of the message and sends it only when it differs from what the current worker holds (it changes on a Klipper start), and the worker puts it back. The default Speeds card's message drops from about 253 KB to under 0.5 KB.

Collecting pauses while the page is hidden. Browsers already throttle hidden tabs' timers, Chrome to once a minute after 5 minutes, so history from hidden time was already sparse. A NaN sample marks the gap so lines break instead of joining across it.

### Console batching

`queueConsole` (printer state) and `appendSoon` (console store) queue replies for 16 ms. `pushConsole` and `append`, used for commands and mirrored errors, flush the queue first, so order is kept. `replaceConsoleHistory` drops queued lines, which the history it installs already holds, and the console store flushes its queue before a history load starts, as the old code's lines were overwritten by the loaded history. A timer, not an animation frame, flushes, so hidden tabs still record replies for the calibration log.

### Command help

`settingsFrom` keeps `gcode.commands[*].help` as `commandHelp`. Klipper has reported help in `gcode.commands` since 2023, and Valve Oil's Klipper does. When Klipper is ready with commands but no help, `useGcodeHelp` asks `printer.gcode.help` once per command list, which changes per Klipper start.

### SSH console retries

`shouldRetry` in `model.ts` decides. A shell this page had in the last 10 minutes is always sought, since a shell outlives its page for 10 minutes and a page that stops trying would let it end. Otherwise retries wait while the page is hidden, and once the service is unavailable they continue only while a slot shows the console. Showing a slot or the page connects a waiting console. The socket stays attached after the window closes, as the spec keeps the shell running then.

## Left out

- Detaching the SSH console's socket after its window closes. The shell would end 10 minutes later, where it now keeps running while the page is open.
- xterm's WebGL renderer and a shorter scrollback. The renderer is a new dependency in the bundle's package files and draws text differently. A shorter scrollback loses history.
