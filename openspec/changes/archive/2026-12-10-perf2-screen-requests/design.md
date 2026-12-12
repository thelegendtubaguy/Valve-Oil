## Context

The VO screen holds one Moonraker connection and one Klipper subscription. QIDI's Moonraker sends Klipper the union of every connection's subscription, built with this connection's previous entry still in it, so a subscription that drops objects or fields takes effect for Klipper only at the next subscribe from any connection.

## Goals / Non-Goals

**Goals:** cut the messages and polls the screen causes while keeping everything it shows correct, and fix the request bugs the review found.

**Non-Goals:** what the screen draws and when (perf2-screen-frames), and the Box's `box_extras.boxes` list (perf2-box-status, whose field rule for `box_extras` this change follows).

## Decisions

- **Sleeping subscriptions.** `Printer::asleep` picks the set from the screensaver. `Readings` (Clock, Off, Gallery, Stats, Rain) keeps `webhooks`, `print_stats`, `vo_start_stages`, `vo_pause_timeout`, the probe offset notice, the case light pin, the print's progress, the load alert's pause, and every heater's temperature and target, so the charts' samples go on. `Status` (Logo) adds `box_extras.box_button_state`. `Boxes` (Spools) keeps the awake set without `Printer::extra` and Move's objects. A Klipper start subscribes the awake set, since its start reads the Box and saved variables, and a sleeping screen narrows it after.
- **When subscriptions are sent.** `App::subscription_tick` runs at the end of every loop pass and compares the wanted subscription, cached by its inputs, with the one sent. A widening goes at once. A narrowing waits `NARROW_AFTER` (1 s), so a quick visit to Move or Objects sends nothing, and is sent twice. Objects' toolhead and Move's steppers no longer send their own subscriptions.
- **Klipper's start.** `listing` and `listing_ready` record that objects were listed and whether Klipper was ready for that listing, which the subscription's `webhooks.state` decides. `notify_klippy_ready` and the 2 s check list again only when the listing wasn't made with Klipper ready.
- **Lost requests.** On connect and disconnect the `meta:*`, `box-settings` and screensaver marks are cleared. The case light's saved sleep is read once per connection, not with the minute's identity poll, since only the screen writes it.
- **Screensaver data.** Each part (Gallery, Stats, Rain) has its own answer time and in-flight count. A refused request lowers the count so the part is asked again the next time it's wanted. The Gallery's timelapse folder is read once per list, not once per slide.
- **Files.** A thumbnail decode carries a run number, raised by leaving Files and by reconnecting, and an answer from an older run is dropped. The print history stays across visits, updated from `notify_history_changed`, and is read again only after a reconnect, an unknown history action, or a visit that left during the read.
- **File times.** `Files::times` maps a path to `Timed { modified, estimated }`, about 100 B a file, recorded from each metadata answer with the modified time of the listing it was asked from. It's valid only while the listing's modified time matches, `notify_filelist_changed` removes the path (and a folder's paths), and a new listing of a folder forgets that folder's files that are gone. Above 5000 entries leaving Files keeps only the shown folder's. A refused answer isn't kept, so it's asked again the next visit. Moonraker's `get_directory` with `extended: true` was not used, since its answer for thousands of files is megabytes parsed whole.
- **Time sort.** Each listing gets its files' name ranks once (`natural_cmp`, which no longer allocates), and every sort compares precomputed keys, so a re-sort is a sort of numbers. The time sort's requests go from a cursor through the listing instead of scanning it from the start each frame. Up to 4 requests are in flight, 1 while a print runs (`job_active`). A metadata answer bypasses the reply's frame and draws one only when the file is on the screen or the order changed; otherwise the next requests go at once.
- **Kept across visits.** Leaving Files keeps the metadata of the files on the screen, so the next visit draws the same cards without asking, and a listing of up to 300 files and folders, read again only when `notify_filelist_changed` names the folder or after a reconnect. While Files shows, metadata is kept for the files on the screen and the latest 48 answered, once the time sort's requests are done. Pictures on the screen and as many more (at least 6) are kept for scrolling back, about one more screen (0.8 MB at most in the grid). Decoding stays one short-lived thread at a time, since a long-lived decode thread would hold every later picture behind a read stuck on a pulled USB drive.
- **Late answers.** A listing, metadata, or setup metadata answered after the operator left Files is dropped, keeping only a metadata answer's time. A dropped listing marks the folder to be read again.
- **Metadata rescan.** `server.files.metascan` is not asked while a print runs, or when the metadata has `referenced_tools`, which says Moonraker's parser already looked for the file's tools.
- **Messages.** `vo_moonraker::rpc` reads a message in one pass with a `DeserializeSeed`. A notification the handler doesn't take has its params skipped without building them, as before. A request whose params came before its id and method is read again whole.

## Risks / Trade-offs

- Objects left out of a sleeping subscription are stale until the screen wakes, which takes one subscribe answer. Nothing asleep reads them.
- A narrowing is sent twice, which costs one extra full answer per sleep.
- Klipper's stop screen can take up to 30 s to see a state change Moonraker doesn't announce. Restarts are announced (`notify_klippy_disconnected`, `notify_klippy_ready`) and checked at once.
