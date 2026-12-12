## Why

The VO screen asks the printer for more than it shows, and a few of its requests go wrong. Asleep, it keeps the whole awake subscription, so Klipper keeps reporting the toolhead, the Box's lists and every fan's tachometer to a screen showing a clock. Klipper's status is read twice per message, a Klipper start can list and subscribe its objects twice, and a shut-down Klipper is asked for its state every 2 seconds for as long as it stays down. Files asks Moonraker for every file's metadata on every visit while sorting by **Print time**, one request per file, which on a folder of thousands keeps Moonraker busy for 15 to 30 seconds (the pattern of issue #489), and reads the whole print history and the folder again each visit. Meanwhile the Box's **Purging** step never shows, a request lost with Moonraker's connection can stop a print's thumbnail or the Box heater limits from ever loading, a screensaver whose history was refused shows nothing for 10 minutes, a thumbnail decode stuck on a pulled USB drive stops every later Files thumbnail, and a subscription Moonraker answers while Klipper starts marks Klipper ready.

## What Changes

- A sleeping VO screen subscribes only to what wakes it, what standby acts on, and what its screensaver shows: Clock and the screensavers that show no printer state keep the heaters and the print's state, Logo adds whether the Box is busy, and Spools keeps all the screen reads but a page's own objects. Waking subscribes to everything again at once. A subscription that drops objects is sent a second after the change and twice, as QIDI's Moonraker needs to drop them for Klipper.
- Objects whose other fields change all the time are subscribed to the fields the screens read: fans' speed, the Box controller's task, warnings and slot filament keys, the RFID tag write, the load alert's pause, and the Box flow recovery's wiping, which the **Purging** step reads.
- Klipper's state is asked every 30 s while it's shut down or in error, and every 2 s while it starts or Moonraker reconnects. Valve Oil's status is asked once a minute while Klipper's stop screen alone wants it. Settings left open with **Never** sleep stops asking Valve Oil's status after 10 minutes without a touch.
- A Klipper start lists and subscribes its objects once, and a subscription answered while Klipper starts doesn't make it ready.
- Requests lost with Moonraker's connection are asked again after it reconnects. Screensaver history is fresh only once it's answered, and each screensaver reads only its own. Leaving Files forgets a thumbnail decode under way.
- Files asks Moonraker for each file once, not on every visit. Each file's slicer time is kept until Moonraker says the file changed or its modified time does, so sorting by **Print time** asks only for files not seen before. The print history, the metadata of the files on the screen, and a folder of up to 300 files and folders are kept when the operator leaves Files. Metadata is asked one file at a time while a print runs, a file's answer draws a frame only when the file is on the screen or the order changed, and answers that come after the operator left are dropped. A screen's worth of pictures is kept for scrolling back. Opening a print's setup no longer starts Moonraker's metadata rescan while a print runs or for a file whose metadata already shows the tool search.
- Moonraker's messages are read in one pass. The read buffer kept after a large message is 128 KB instead of 1 MB.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: what the VO screen reads while it sleeps and how often it asks for a stopped Klipper's state.

## Impact

- `rust/crates/vo-moonraker/src/rpc.rs`, `rust/crates/vo-screen/src/app.rs`, `src/app/{files,print_flow,saver,system}.rs`, `src/data/{filaments,job,moonraker,printer,saver,system,time_zone}.rs`, and their tests.
- The committed `vo-services` binary, rebuilt once for the combined change.
