## Why

Valve Oil UI's Settings, Spoolman, camera, and clock code asked the printer's services far more often than what they show changes. With Settings open, each tab asked the status service every 10 seconds for a subtitle that changes about once a day, each answer costing a Klipper query, a process start, and about 25 file reads. Settings → Add-ons ran the Tailscale and ZeroTier programs on nearly every 10-second poll and read Moonraker's whole configuration every 3 seconds for a minute on each visit. The Spoolman card reloaded its whole spool list through Moonraker at every flap of Moonraker's link to Spoolman. The camera form asked for 15 snapshots a second without waiting for any of them. All of this ran during prints, on the printer whose host stalls have cost prints their steps.

The same code had bugs. Database values (the VO screen's brightness and sleep, Fluidd's settings) never refreshed in an open tab. Spoolman's websocket wasn't opened again after Spoolman restarted, so live weights stopped. A camera tile that failed once stayed dark, and the adaptive camera preview could never paint on a slow link. A page whose status service has no clock kept asking for it each time the tab was shown.

## What Changes

- Settings' Valve Oil row and About read the status once when they open. Settings → Klipper and Touchscreen poll it every 30 s instead of 10 s, and at once when a print starts or ends. The Updates screen keeps 10 s, and an update in progress 2 s. A settings change takes the status its answer carries instead of asking again. Answers that change nothing no longer re-render the screens.
- The printer's clock comes with each status answer and is read on its own only when it is a minute old, never while the tab is hidden, and never again after the service said it has none.
- Settings → Add-ons polls every 30 s, every 10 s while an add-on waits on a sign-in, link, or approval, every 2 s while a change runs, and at once when a print starts or ends. The Spoolman setup card reads once on open, again on Moonraker's Spoolman notifications, a reconnect, a print starting or ending, or the tab being shown, and every 3 s only for a minute after a save until the address connects.
- The Spoolman card reads Spoolman's address once per Moonraker connection, reloads the spool list at most every 30 s (5 s while unavailable), reads a spool missing from the list once, and keeps spools read that way across list reloads. Its websocket to Spoolman opens again after a drop, backing off to a minute, and the list is read again for what it missed. The 30-second print refresh skips hidden tabs. Home's spool selection dialog is built only once opened.
- Database values are read in batches, one read per top-level key, and read again when a component showing them mounts, when the tab is shown again, or when Moonraker reconnects, once they are a minute old. A value saved while a read was on its way is kept.
- Camera tiles and the adaptive preview ask for each still once the last has loaded or failed, at their pace, and not while the tab is hidden. A failed still is tried again.
- The config editor tracks unsaved changes by comparing CodeMirror's document trees instead of copying the whole text per keystroke, and reads the file's permissions from one plain folder listing per open.
- Settings → Printer follows only the status fields it shows; Touchscreen reads whether a Box is present instead of deriving the whole Box. General's time zone list is built once per zone list and its clock changes at each minute while shown. The color picker previews once a frame. Wi-Fi join polling pauses while the tab is hidden and slows after two minutes without an answer. `version.json` isn't checked while the tab is hidden.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: an open VO UI tab follows VO screen settings changed elsewhere.
- `installer-lifecycle`: the add-ons page's poll pace, and how often Valve Oil UI's Settings ask the printer's services.

## Impact

- `ui/src/state/valve-oil.ts`, `printer-clock.ts`, `addons.ts`, `database.ts`, `uninstall.ts` (reuses a recent status answer), `ui/src/lib/update-check.ts`, `ui/src/qidi/vo-addons.ts`.
- `ui/src/screens/Settings.tsx`, `ui/src/components/settings/*`, `ui/src/components/spoolman/*`, `ui/src/components/editor/*`.
- No change on the printer. The status, add-ons, and Moonraker requests these screens send become fewer.
