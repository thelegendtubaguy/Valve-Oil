# Proposal

## Why

An operator with several files to print has to be at the printer, or at a browser, to set each one up after the last one ends. The time a print runs is when the next one could be prepared, and unused Box slots can already be filled, edited, and ejected during a print.

Valve Oil UI's Queue tab shows Moonraker's own queue, which doesn't do this. It holds only file names, so a queued print starts without the Box slots, mesh, or polar cooler chosen for it. It is lost when Moonraker restarts, it isn't on the VO screen, and nothing checks the filament or asks about the plate. `schedule-a-print` left out a queue because each print after the first would start on the last one's part. Asking about the plate solves that.

## What Changes

- **The printer keeps a queue of prints**, each with its Box slots, bed mesh, polar cooler, and number of copies. Prints are added before or during a print, from both UIs. The queue survives restarts and power cuts.
- **Several copies at once.** Valve Oil UI takes a number of copies when a print starts or is queued. During a print it can queue more of that print, to follow it.
- **The VO screen's Files page becomes Prints,** with the queue as a tab beside Files and Folders.
- **The next print starts only when the operator says the plate is clear.** After a print ends, the VO screen and Valve Oil UI ask whether the build plate is clear. They offer the next print, and to run the one that just ended again. Nothing starts until the operator answers.
- **The filament is checked before the start.** The printer remembers which filament each slot held when the print was queued. If a slot is now empty or holds something else, it uses another slot with the same filament, vendor, and color. Without one it stops and asks, whatever the runout setting, and the operator can fix it or skip to the next print that's ready.
- **A running print leaves the queue's spools alone when it can.** Where a runout can continue from two equally good slots, it takes the one no queued print uses.
- **A missing spool is told early.** When a spool a queued print needs runs out during a print, both UIs mark that print at once and the notification services get a message.
- **A spool that may be too short gets a warning,** where its remaining weight is known. The print can still be queued and started.
- **The message that a print finished names the next one** when it waits for the plate.
- **A timelapse video finishes first.** The next print waits for the last one's video and shows its progress, and the operator can start without the video instead.
- **A scheduled print joins the queue when it can't start by itself.** Today any print that starts first drops the schedule. Now it stays, and at its time it becomes the next print in the queue, waiting for the plate.
- **BREAKING** for Valve Oil UI: the Queue tab shows this queue in place of Moonraker's. Moonraker's queue itself is untouched.

Left out:

- **Starting without being asked,** also for printers that eject their parts. Nothing on the printer can tell that the plate is clear.
- **Holding a print back for a spool that may be too short.** The weight is an estimate, and a spool that ends is handled as in any print.
- **Queueing by a slicer's upload and print during a print.** The file is uploaded as now and can be added from Files.
- **A queue of scheduled prints.** A schedule starts with nobody there to clear the plate.
- **Holding other starts for the timelapse video.** Start print and slicers behave as now.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `print-start`: a scheduled print joins the queue once another print has started, and new requirements for the queue, the plate question, running a print again, the filament check and its warnings, and the wait for a timelapse.
- `pause-cancel-and-resume`: Continue a Box runout without the operator prefers a slot no queued print uses.
- `valve-oil-system`: a new requirement for messages about queued prints.

## Impact

- `installer/klipper/extras/`: a new `print_queue.py`, the start shared with `print_schedule.py`, a schedule that hands over to the queue, and slot order in `box_runout_continue.py`.
- `installer/system/vo_moonraker_fixes.py`: tells Klipper while a timelapse video or frame zip is being made.
- Valve Oil's patch to QIDI's metadata reader (`metadata.py`): adds each filament's weight, which the short spool warning needs for a print with several filaments.
- Valve Oil UI: the print dialog, Files, the Queue tab, Home, and the fake Moonraker.
- VO screen: the print options, Home, the finished print, and a queue page, with the queue's wording read from Valve Oil UI's messages.
- `vo-services notify`: one new event, and the finish message.
- `docs/print-start.md`, `docs/valve-oil-ui.md`, `docs/vo-screen.md`, `docs/qidi-box.md`, `docs/notifications.md`, and `CHANGELOG.md`.
