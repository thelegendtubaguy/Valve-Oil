## Context

Valve Oil UI holds one Moonraker websocket per tab and one Klipper subscription on it. QIDI's Moonraker sends Klipper the union of every connection's subscription, built with this connection's previous entry still in it, so a narrowing subscribe narrows Klipper only at the next subscribe from any connection. Moonraker broadcasts host statistics to every connection once a second. Browsers don't run animation frames in hidden tabs, and Chrome holds a hidden tab's timers to once a minute after 5 minutes.

## Goals / Non-Goals

**Goals:** cut what hidden tabs cost the printer while keeping everything a hidden tab shows or reacts to correct; make charts, the tab title and connection state right after a tab was hidden or the network failed; stop store writes and selectors that redraw cards for changes they don't show.

**Non-Goals:** closing the websocket for hidden tabs (the user chose the slim subscription); sharing one connection between tabs; per-page subscriptions for objects only some screens read (`mcu` stats feed the top bar's health icon on every page).

## Decisions

- **Slim subscription after 60 s hidden (`HIDDEN_NARROW_MS`).** The set (`HIDDEN_SUBSCRIPTION`) is `print_stats` state, file name and message, `virtual_sdcard` and `display_status` progress, `idle_timeout` state, `vo_printer_warnings`, `vo_probe_offset_notice`, `vo_load_alert`, `vo_pause_timeout`, `vo_box_runout_continue`, the external spool question macro, `multi_color_controller` task, Box warnings and `box` (QIDI sends only its keys that change), and `box_extras.box_button_state`, of those the printer has. It's sent twice, the second after the first answer, so Klipper narrows at once. The other objects keep their last values in the store, and `partlySubscribed` reports them, so the State explorer and Diagnostics query them while the tab is slim. Klipper's state still comes from Moonraker's notifications.
- **Return.** On `visibilitychange` to visible the full subscription of the current Klipper session is sent once, its answer replaces the status (notifications queued before it are older), and Moonraker's temperature store replaces the series. Klipper stays `ready` throughout, so no screen unmounts. A failed widen falls back to reading Klipper from the start. A Klipper restart while hidden subscribes in full, then narrows again if the tab has been hidden past the delay.
- **Temperature samples.** The 1 s sample is skipped while the subscription is slim, which marks samples missed. On return the store is read when samples were missed or the last sample is more than 2.5 s old (a sleeping computer, throttled timers). A short hide keeps sampling and needs no read. Appending copies each series once instead of twice.
- **One write per frame.** Status updates, the latest host statistics and the due temperature sample are merged into one `printer.set`, scheduled with `requestAnimationFrame` plus a 1 s timer that also covers a tab hidden before its frame. Only the timer is used while hidden.
- **Liveness.** A 5 s timer checks the time since the last message. After 10 s of silence it sends `server.info` with a 5 s timeout, and a timeout drops the socket at once (its late `onclose` is ignored). Reconnect delays double from 1 s to 10 s, spread by ±30%. Showing the page or coming online reconnects at once while waiting to retry, and otherwise checks liveness.
- **Dropped connection.** `wasOpen` records that this page's connection has been open. With it and the printer's objects and commands known, screens stay mounted when the connection drops, under a strip. A page that never connected still shows the full-page message.
- **Shared Box.** `sharedBox` derives once per printer state and filament lists and returns the previous `BoxState` when the new one is deep-equal, so `useBox` consumers redraw only when the Box changed. The console scan for a paused flow's error is cached per console array, and command checks use a set per command list.

## Risks / Trade-offs

- A hidden tab's objects outside the slim set are stale until it's shown, which takes one subscribe answer (about 30 to 60 KB). Nothing reads them while hidden.
- Klipper keeps polling a slim tab's objects only if another client subscribes them. Moonraker keeps the last subscription of a connection that closed until another connection subscribes.
- The State explorer and Diagnostics charts query objects that are no longer subscribed, as they did for every unsubscribed object.
