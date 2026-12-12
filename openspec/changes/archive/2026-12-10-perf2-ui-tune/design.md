## Context

Motion's live view is a WebSocket to vo-status (`/vo-status/live`). While any viewer is connected, vo-status runs a control thread that queries Klipper every 2 seconds for the print and Shake&Tune state, whether or not samples flow. It streams nothing while a print is printing or paused, and pauses after 10 minutes with no test, hold or tap test, but the viewer stayed connected in both cases.

## Decisions

- **The UI decides "printing" itself.** Motion already reads `print_stats.state` from Moonraker's status. While it is printing or paused, the connection stays closed and Motion shows the same veil vo-status would send, with the reason now translated. vo-status's own check stays, so a print that starts before the UI sees it still stops the stream.
- **An idle pause closes the socket.** When vo-status reports `idle`, Motion closes the connection. With no viewer left, vo-status ends its session and its Klipper checks. **Resume** reconnects and sends `resume` once the socket opens; a new session starts with fresh activity anyway, and one shared with another viewer needs the message. A Shake&Tune run seen in `vo_shaketune` while paused resumes the view, as vo-status unpauses for a run when a viewer is still connected. A paused tab no longer follows another tab's Resume.
- **Five seconds of grace when hidden.** A glance at another browser tab no longer stops the LIS2DW, refills the 1.28 s window and costs two Moonraker requests (the one-shot token and nginx's auth check). During a hold the socket closes at once, since a hold ends with its viewer.
- **Backoff.** The reconnect delays are 1, 2, 5 and 10 seconds, 10 seconds for the rest of a minute, then 30 seconds. A WebSocket can't tell a 503 from a dead service, so both back off the same way.
- **Draw on demand.** Motion's frame loop runs only while a callback asks for another frame. The spectrum's easing snaps to the frame once a step is under 1e-4 decades (a few thousandths of a pixel), the power axis reports whether its top or bottom decade can still move, and the traces whether they still scroll or their scale still eases. New frames, option changes, the pointer, resizes and the scope coming into view wake it.
- **Shared folder listings.** `tune-dirs.ts` lists each folder once for every card showing it, and lists it again only for a Moonraker change inside it (ignoring temporary files and, for phase correction, `progress.json`), at most once a second, and after a reconnect. It doesn't use `state/files.ts`, whose `useDirectory` re-reads on any change in the root.

## Risks

- Browser HTTP caching of Shake&Tune results and phase reports depends on Moonraker's file headers. Their names are timestamps and never reused, so a cached copy is never stale.
