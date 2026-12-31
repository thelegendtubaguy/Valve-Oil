# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- `vo_print_schedule` already starts a print from Klipper with its slots, mesh, and polar cooler. It fills `.cache` as Moonraker does, names a 3MF's plate, and goes through `vo_print_guard`.
- A tool's slot is `value_t<tool>`, one saved variable for the whole printer. The running print uses it, so a queued print can't write its slots there until it starts.
- Print start holds the G-code lock for minutes, and a command sent through it waits that long.
- moonraker-timelapse deletes its frames when a file is selected, also while ffmpeg reads them, and starts its video when a print is done. ffmpeg runs on Moonraker's CPUs at nice 10, away from Klipper's, but the boards have 486 MB of memory in all.
- Moonraker's queue is in memory and starts files by name.

## Goals / Non-Goals

**Goals:**

- One way to start a print from Klipper, used by the schedule and the queue.
- No added work on Klipper's main loop while a print runs, beyond a save when the operator changes the queue.

**Non-Goals:**

- Compatibility with Moonraker's queue or its API.

## Decisions

### The queue is a Klipper module

`vo_print_queue` holds the list and saves it as `vo_print_queue`. It can check the slots, take the G-code lock, and start the print in one step, and both UIs follow it through the subscription they have. The part of `print_schedule.py` that fills `.cache` and builds the start moves to a helper that both import.

Extending Moonraker's queue was rejected, as it can't hold choices or see the Box, and Moonraker is QIDI's file to patch. A Rust service was rejected because it would start prints from outside Klipper, with a gap between its check and the start.

Each entry has a random ID, the file with its size and time, the copies left, the mesh and polar cooler as `VO_PRINT_CHOICE` takes them, and for each tool the slot with the filament, vendor, and color IDs it held. It also keeps that filament's type, name, brand, and color as text, only for showing, so a UI can say what a print needs once the slot holds something else. The queue holds 50 entries of up to 100 copies.

### Changes come through an endpoint

The UIs send changes to a Klipper endpoint, as Shake&Tune's do, so they don't wait for the G-code lock during a print start. A change names an entry by its ID, so two open pages can't act on the wrong one. Only the start takes the lock.

### The answer is the start

"Start next" names the entry the operator saw. There is no saved "plate is clear" state, since that would be wrong as soon as something else printed. The one wait after an answer is for a timelapse. It is kept in memory, so a Klipper restart asks again, and another print starting ends it.

The question shows after any end of a print, a cancel or failure included, since those leave a part too. It doesn't wake a sleeping screen, and is the first thing there on a touch. Not now closes it on that UI, and Home keeps the next print with the way back to the question. With an empty queue there is no question, and Home's Print again is there as now. An offer to resume after a power cut comes before it.

### A scheduled print hands over to the queue

A schedule may start by itself only because the plate was clear when it was set. Any print that starts ends that, a queued one or one from a slicer. The schedule then keeps its time and is marked for the queue, and the mark is saved with it. At its time it becomes the queue's first entry, since its time has come, whether a print is running, has ended, or the printer was off. The rest of the queue moves down one.

The 10 minutes after its time apply only to a print that starts by itself. A handed-over print doesn't start late, it waits for an answer. The schedule records the filament of its slots when it is set, so the queue can check it as any entry. The limit of 50 doesn't keep it out.

### Running the last print again

The module records each print that starts, whoever started it, with its file, mesh, polar cooler, and the filament of each tool's slot. It takes the tool map as the print starts, before a runout can change it, keeps the tools the file turns out to use, and takes a slot given when print start asks for one. A print whose file names no tools isn't offered again, since nothing says which slots to check. The record is saved once the tools are known and replaced by the next print's. When print start itself picks the external spool, the record keeps the tool's slot, and running it again makes print start decide again.

Run again goes through the same check as a queued print, against the filament the print started with. A print that began on red and ended on blue asks for red. It takes nothing from the queue.

Print more of the running print uses the same record, so it works for a slicer's print too. The copies go first in the queue, because the operator wants them to follow this print and its filament is loaded. When the first entry is the same file with the same choices, its copies go up instead of a second entry. A start with several copies queues the rest only once the start is accepted.

The VO screen adds one copy at a time and can change the number on the queued print. Its print options have little room, and a number is easier to type in a browser.

### A backup for a short spool

The plate question saves the choice with `VO_BOX_BACKUPS`, the slot's saved backup order from the Box page, so a runout follows it as it does now and it stays set for later prints. When an order or the runout setting already continues from a loaded slot, the question names that slot and still gives the weights. The slot that takes over is the first in `takes_over`, below, and the slots to choose from are the runout module's `backup_candidates`, as on the Box page.

### Whether the filament is enough

Both UIs work this out, since they have the spools' weights and the files' metadata. Klipper isn't involved beyond saying which slots take over, as a warning never holds a print back.

They work through the running print, with what it still needs, and then the queue in order. Each copy takes its grams from its slot, then from the slots a print goes on to by itself at a runout. Klipper reports those for each loaded slot as `takes_over` in the queue's status, in order, from the same rules a runout follows, which are the slot's backup order or else the runout setting. A slot that only holds the same filament doesn't count, because a print wouldn't go on to it. What is left goes to the next print, so two prints can't both count one spool. A spool without a known weight among them leaves the amount unknown, and then nothing is said.

Each filament's grams come from `filament_weights` in the file's metadata, a weight for each tool. QIDI's metadata reader gives only the whole print's weight, so Valve Oil's patch to it adds them. Without them, the whole weight counts when one tool prints everything, and otherwise nothing is said.

The rule is written once for each UI, and both run the cases in `ui/src/state/spool-needs.cases.json`. The VO screen reads the queue's wording from Valve Oil UI's messages (`queue.json`), so the warning and the question read the same on both.

### What counts as the same filament

The filament, vendor, and color IDs saved for the slot must be the ones recorded, and the slot must have filament by the runout's own check (`loadable` and `inlet_filament`) and not be marked Tangled. Otherwise the first other slot with the same three takes its place, unless another of the print's tools uses it. A different color or brand always asks. The runout setting decides only what a print that is running does when its spool ends.

A tool left without a slot, or a file whose size or time changed since, also asks. So does Use QIDI Box turned on or off since, because print start would then take the filament from somewhere the operator didn't choose. Entries can be added that way, so a file can be queued before its spools are in. Choosing slots opens the print options for that entry.

These are the cases the maintainer decided (2026-12-28), with red in 1A and blue in 1B:

| Print 1 | Print 2 needs | Print 2 |
|---|---|---|
| Red runs out, the operator continues on blue | Blue | Starts from 1B, and the runout setting applies if blue ends |
| Red runs out, the operator continues on blue | Red | Stops and asks |
| Red runs out, the operator continues on blue | Red, and 1C has the same red | Starts from 1C, which the question shows |

### Skipping

The question names the first entry. If that one can't start, it says why and also offers the first entry after it that can. A skipped entry isn't moved, so it is first again after the next print, when its spool may be in.

### Telling about a missing spool early

The check runs again when a slot's saved filament or inlet changes, which costs nothing between changes. Its result is in the module's status, so both UIs mark the entry. A message is sent only when a spool ran out during a print, once for each entry, as an operator who ejects or edits a slot knows about it. It is a new event in `vo-services notify`. Services that already get pauses get it too.

### The external spool

The external spool is compared by its saved filament only, as nothing senses which spool it is.

### Runouts of the running print

Slots stay ordered as today, the same filament, vendor, and color first. Among equals, those no queued entry uses come first. Refusing the queue's slots outright was rejected, since it would pause a running print to protect one that hasn't started. A saved backup order is followed as saved.

### Timelapse

The wait is there for both reasons at once. Starting would delete the frames, and rendering beside a print takes memory Klipper may need. `vo_moonraker_fixes.py` wraps the component's video and frame zip, and tells the queue's endpoint when one starts, its progress, and when it ends, at least every 10 seconds. Klipper drops the state after 60 seconds without word, so a Moonraker that stopped can't hold the queue. The frame zip holds up Moonraker while it is written, so it reports only its start and end.

The print that waits starts from a timer. The operator's answer makes that timer, and nothing else does, so no print starts without an answer. What would refuse the start is said when the operator answers, and checked again after the wait.

Starting without the video stops that ffmpeg before the file is selected, and Klipper starts after 15 seconds even when it didn't end. Moving the frames aside and rendering during the next print was rejected for the memory.

### Moonraker's queue

Valve Oil UI stops using it. It is empty after each Moonraker restart, which an update makes, so there is nothing to carry over.

## Risks / Trade-offs

- [The operator says the plate is clear when it isn't] → The same is true of Start print today. The question names the plate, and one tap on a waiting screen can't start anything without it.
- [Someone answers from a browser without seeing the plate] → Valve Oil UI can already start a print from anywhere, and its question shows the camera when there is one.
- [An update starts between two prints] → The guard refuses the start with its reason, the queue is kept, and the question stays.
- [A runout uses up a queued print's spool] → The check before its start finds a matching spool or asks.
- [An entry from a newer release after going back] → The earlier release leaves the saved variable alone. An entry that can't be read is dropped and logged.

## Migration Plan

An update adds the module with an empty queue. Uninstall removes it, and leaves its saved variable as it leaves Valve Oil's others.
