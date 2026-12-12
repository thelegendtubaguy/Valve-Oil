## Context

vo-status, vo-addons, vo-remote-screen and vo-ssh-console are subcommands of one Rust program, each an HTTP or WebSocket service on loopback behind nginx, with a thread per request and no async runtime. The VO screen, Valve Oil UI and the Fluidd fork poll them, often several at once. The VO screen and Valve Oil UI may both be on Settings, and a browser may be left open on a page during a print.

## Goals / Non-Goals

**Goals:**
- Concurrent and close-together polls share work, and no answer is older than its page can notice.
- The remote screen costs in proportion to what changed, for pages that can draw parts.
- Every page keeps working, including the pinned Fluidd fork and pages from earlier releases.

**Non-Goals:**
- The VO screen publishing its damage to the remote screen. That would couple two programs, and only the VO screen's panel would gain.
- Changing the Fluidd fork's Printer screen card.
- nginx caching headers, and the thread per request.

## Decisions

### A status answer is shared for 1 s, and an action makes the next one fresh

`GET api/status` runs under a single-flight lock. An answer made less than 1 s ago is sent as is. Klipper's own status pass is about a second, so a newer answer couldn't say anything else. Every POST bumps a generation, and an answer made before it isn't shared. A refused POST (4xx) keeps the units' states, since nothing started. Any other POST forgets them too. A shared answer avoids two Moonraker requests, `systemctl`, and about 25 file reads.

Alternative: a longer memo. That was rejected because the VO screen's 2 s busy poll during an update would then see steps late.

### The job log goes out while a page can show it

Valve Oil UI and the Fluidd fork show a job that succeeded for 24 hours, and a failed or interrupted one until it is dismissed. vo-status sends `log: []` only for a job that succeeded over 25 hours ago while the status file's run neither runs nor failed. The field and its shape stay, so no page changes. The log's last lines are kept by the log file's identity and size, and read again only when it changes.

### Moonraker connections are kept alive

vo-status and vo-addons each keep one `http::Client` (a `ureq` agent) for the process. ureq checks a pooled connection before it reuses it, and drops it after 15 s idle.

### Unit and add-on states are kept for just under one poll

`systemctl is-active` for vo-status's units is kept for 9 s, under the 10 s poll. The same goes for the add-ons' services in vo-addons, keyed by the units asked about. Tailscale's and ZeroTier's CLIs are kept for 25 s from when the read finished, under the add-ons page's 30 s idle poll, and are forgotten after their actions and after add-on changes. The print state vo-addons shows the page is kept for 2 s. The check before an action still asks Klipper.

### The add-on list follows the paths add-ons installed outside Valve Oil use

The list's signature had the home folder's modification time, which every shell history write and upload changes. It now has the eight paths that `installer/runtime/addons.py` `foreign_paths` reads, so it reads the list again when one of those paths changes.

### Spoolman's saved address is kept for a minute while Moonraker's files stay the same

`GET /server/config` sends Moonraker's whole configuration. The address read from it is kept for 60 s, keyed by the modification times of the files Moonraker named, and a save forgets it. A hand edit is seen at the next poll. A Moonraker restart on an edit made earlier is seen within a minute.

### The remote screen's parts are negotiated through the hello

The hello carries `"rects": true`. A page that answers `{"type": "hello", "rects": true}` gets binary messages of byte 1, a count, and per part its x and y (u16 BE), its JPEG length (u32 BE), and the JPEG. A whole screen stays a bare JPEG, whose first byte is 0xFF. A page that doesn't answer, like the pinned Fluidd fork, never sees a parts message.

Damage is found while the new frame is compared with the last one. Each row's first and last differing bytes give bands, and a band ends after 32 unchanged rows. The bands are aligned to 16-pixel blocks, which are turbojpeg's 4:2:0 blocks, so a part's pixels come out as in the whole frame, apart from a seam of about 2 pixels where the decoder smooths across a block edge. Bands that meet are merged, and there are at most 4 parts. Parts that cover more than half the screen go out as a whole screen.

A page gets a whole screen first, at a join, and again after its queue fills (8 messages), since a dropped part would leave a stale patch. The whole screen is encoded only when a page needs it. A viewer that joins when only parts were encoded asks for a whole screen at the next pass.

The screen is sampled every 100 ms for 2 s after a change or a touch, then every 300 ms. Rows are sampled in 8 phases, so a 1-pixel row change on a still screen can take up to 2.4 s to be found. Anything that is 8 rows tall or more, such as a digit, is found at the first look.

Alternative: the VO screen publishing its damage through `/run`. Left out, because it couples two programs and helps only while the VO screen owns the panel.

### The SSH console's scrollback is a ring buffer, and sends happen outside its lock

Output goes into a `VecDeque<u8>` capped at the scrollback size, so a chunk costs its own length, not 256 KB. A `sending` lock orders sends, and `inner` is released before writing to the peer. A ping that would block is skipped instead of holding the writer.

### The live accelerometer keeps one Klipper connection per session

A session's control thread keeps its Unix socket to Klipper and makes it again once when a kept one fails. While the state is `printing`, Klipper is asked every 10 s instead of every 2 s. A paused stream keeps the 2 s check, so a Shake&Tune test started from elsewhere shows from its start. The socket thread waits up to 1 s instead of 200 ms while nothing streams. Levels go out for bins 0 to 200 Hz, which is 257 bins. The PSD for peaks and tap tests stays at 400 Hz.

### The clock settles hourly with no display open

The settling thread still looks every minute. It reads Moonraker only when the zone's country changed, which keeps the spec's minute, or when nothing has read the value for an hour. Moonraker is asked outside the lock the status readers share.

## Risks / Trade-offs

- Status answers can be up to 1 s old → inside Klipper's own status pass, and any action makes the next one fresh.
- A unit or add-on service state can be up to 9 s late → a page's poll is 10 s or more, and actions forget it.
- Parts depend on the page drawing them in order → the queue clears and a whole screen follows on overflow, and parts are only sent to pages that asked.
- After a print, the live view comes back up to 10 s later → stated in the spec.
- A Moonraker restart on an earlier hand edit shows the new Spoolman address up to a minute late → saves through Valve Oil forget it at once.
