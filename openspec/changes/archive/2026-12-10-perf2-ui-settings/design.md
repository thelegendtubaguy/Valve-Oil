## Context

Every request from these screens lands on the printer: the status service (a Klipper query, a `systemctl` start, file reads), the add-ons service (`systemctl`, a Moonraker query, the Tailscale and ZeroTier programs), Moonraker's database and Spoolman proxy, and nginx with the camera. Browsers keep tabs open for days, several at once.

## Decisions

- **Poll what changes on its own; follow events for the rest.** The status block's switch state changes mostly when a print starts or ends, which the page already sees in `print_stats.state`, so Klipper and Touchscreen poll on that and every 30 s for the rest (an installer lock, a fallback). The Valve Oil row and About show what changes only with an update, which reaches the page as a change in Klipper's Valve Oil warnings, already a trigger for a fresh read.
- **One read serves every reader.** Status answers carry the clock, so they feed it. Uninstall's progress check uses a status answer from the 2-second update poll when there is one. A read on its way serves a screen that opens meanwhile instead of being aborted and sent again.
- **Add-ons waiting on the operator stay at 10 s.** A Tailscale sign-in, an OctoEverywhere or Obico link, or a ZeroTier approval happens in another tab and the page should notice soon. Everything else on that page changes by actions the page sends (each followed by a read) or by a print starting or ending.
- **Database reads by top-level key.** Moonraker stores each top-level key of a namespace as one record and reads it whole for any key under it, so one read of `uiSettings` costs Moonraker the same as one of `uiSettings.general.x` and replaces many. A lone key is still read as itself, so a small value inside a big record doesn't bring the record along. Values are read again at most once a minute, and only for keys something shows. Moonraker doesn't announce database changes, so the page reads again when it would show one: on mount, on showing the tab, and on reconnecting.
- **Snapshots chain.** Each still is loaded off screen and shown once whole, and the next is asked for only then, as Fluidd's adaptive stream does. That fixes the preview that never painted on a slow link and limits requests to what the link carries.
- **Spoolman list reloads are rate limited, not dropped.** A reload asked for within 30 s of the last waits for the 30 s mark, so a flapping Spoolman costs at most two list reads a minute and the list still ends current.

## Risks

- A Klipper or touchscreen switch blocked by something other than a print (the hourly check holding the installer lock) shows as allowed again up to 30 s later instead of 10 s.
- A VO screen setting changed on the touchscreen while VO UI's Touchscreen settings stay open and shown isn't shown there until the tab is hidden and shown again, or the section opens again, a minute later. Before, it wasn't shown until a reload.
