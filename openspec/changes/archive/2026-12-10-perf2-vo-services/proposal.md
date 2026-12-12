## Why

Valve Oil's background services repeat work their callers can't see. Each status poll pays for the whole status on its own, with fresh connections to Moonraker, a `systemctl` start, and the last job's log lines however old the job is. The remote screen encodes and sends the whole touchscreen for each changed digit, and samples a still screen 10 times a second. The add-ons page starts `systemctl` and Tailscale's and ZeroTier's programs on almost every poll, and reads the whole add-on list again when any file in the home folder changes. The SSH console moves its whole scrollback for each piece of output once the scrollback is full. The live accelerometer opens a connection to Klipper for each question, keeps asking every 2 s through a print, and sends a spectrum to 400 Hz that Motion draws only to 200 Hz. All of it runs on the printer's CPU 0 beside Klipper and Moonraker.

## What Changes

- vo-status shares one status answer among the polls that come within a second of it, makes one at a time, and makes a fresh one after any action. It keeps its Moonraker connection open between requests, reads the units' states at most every 9 s, keeps the printer's zone and its country while the zone files stay the same, and works out the clock once per answer. It sends the job log while a page can show it, which is while the job runs, after it fails, and for 25 hours after it succeeds. The Diagnostics answer, the time zone list, and a USB drive's zips are kept while their files stay the same. The clock's own thread asks Moonraker hourly, and when the zone's country changes, instead of every minute.
- The remote screen sends only the changed parts of the screen to pages that ask for them in their answer to the hello. Valve Oil UI asks. The Fluidd fork's card and older pages don't ask, so they keep getting the whole screen. After 2 s without a change or a touch, it looks at the screen about 3 times a second instead of 10.
- vo-addons reads the add-ons' service states at most every 9 s and Tailscale's and ZeroTier's state at most every 25 s. Both are read again after an action or a change. The print state the page shows is at most 2 s old, but an action still asks Klipper first. The add-on list is read again only when a path that add-ons installed outside Valve Oil use changes, not for every change in the home folder. Spoolman's saved address is kept for up to a minute while Moonraker's configuration files stay the same.
- The SSH console keeps its scrollback in a ring buffer, and sends nothing to a viewer while it holds the session's lock.
- The live accelerometer asks Klipper over one connection per session, asks every 10 s while a print runs, and sends the spectrum's levels to 200 Hz. Its peaks still come from the whole spectrum.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: the add-ons page's service states and Tailscale's and ZeroTier's state may be a few seconds old, and only the paths of add-ons installed outside Valve Oil make the list read again.
- `live-accelerometer`: after a print, the live view starts again within 10 seconds.

## Impact

- `rust/vo-services/src/status/`, `rust/vo-services/src/addons/`, `rust/vo-services/src/remote_screen/`, `rust/vo-services/src/ssh_console/`, `rust/crates/vo-common/src/tz.rs`.
- `ui/src/components/system/ScreenView.tsx`: reads the parts frames and asks for them.
- `installer/tests/interface/`: status, add-ons, Spoolman, remote screen, live accelerometer, and job tests. The fake Klipper answers several requests per connection, as Klipper does.
- `rust/README.md`.
