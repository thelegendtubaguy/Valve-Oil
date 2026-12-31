# Design

## Context

See proposal.md for the motivation. What shapes the approach:

- The printer the file comes from is usually printing. The boards have about 200 MB free, and reading a large file into memory can stall Klipper long enough to fail a print. For that reason a printing printer gives nobody its downloaded release.
- `release.rs` copies an archive between printers in sealed 64 KB pieces.
- Saved filament IDs of an operator's own filaments differ between printers, while shared filaments have a UUID.
- Any printer or the network can go away at any point.

## Decisions

### The free printer takes, the busy one only answers

The free printer asks, copies, and starts. The other printer's work is to list its queue, set a copy aside, send pieces, and drop the copy. The gossip says only that a queue changed. The queue itself is read when a page shows it, from printers of the same model that are on.

### Setting a copy aside

Every take has a random ID, and taking a print has these steps:

1. **Set aside.** The other printer moves one copy out of its queue, marked with the take and this printer. If it has already started, been removed, or been set aside, it refuses.
2. **Copy.** The file is copied here.
3. **Commit.** This printer asks whether the copy is still its own to print, and the other one notes that it may have started. Without that answer nothing starts here. So an operator who takes the copy back before this always gets it.
4. **Start.** Klipper saves the take's ID and then starts the print, with the slots chosen.
5. **Last word.** Once the print has started, the other printer drops the copy. If anything failed or was stopped before, it goes back in its place.

A print that has started belongs to this printer. When it is cancelled or fails, it is run again from here, since its file and slots are here.

The last word is kept in a file and repeated until the other printer answers, through a restart of either. Every step can be repeated without doing it twice. After a restart in the middle, this printer asks its Klipper for the last take that started. Before the commit the copy goes back, and after it only when Klipper says that it didn't start. A copy that is set aside never comes back by a timeout. The other printer shows who has it, and its operator can take it back by hand.

### The answer that the plate is clear

The operator confirms the plate before the file is copied, which can take minutes. Klipper gives out a random word that changes with every print that starts, and the start sends the word the operator's page had. If any print ran here meanwhile, the start is refused and the copy goes back.

### The file is sent slowly from a printing printer

It is read in 64 KB pieces, each sealed, and dropped from the file cache once sent, at the disk priority `vo-peers` already has. While that printer prints or is paused, it sends at most 2 MB a second, so 50 MB takes about 25 seconds. The rate is an estimate that a print won't notice, not a measurement. The seal shows a changed or cut piece, so no checksum is read beforehand. A file whose size or time isn't what was queued isn't sent.

Copying each queued file to every printer beforehand was rejected, since most would never be used.

### Slots are chosen again

Slot numbers mean nothing on another printer. The print options open with this printer's slots matched to the file, as for any file, with a slot that holds the same shared filament and color first. A tool whose filament isn't loaded here gets no slot, and the operator picks one, as the choice of filament is never made for them. The bed mesh and polar cooler start from this printer's settings, because a saved mesh belongs to one bed.

### Where the file goes

The file is saved in `gcodes` under its own name, so history and Print again work. It is written beside `gcodes` and moved there whole. If another file has the name, it gets a number, and when the two turn out to be the same, the one that was there is used.

## Risks / Trade-offs

- [Reading from a printing printer slows its print] → Small pieces at a limited rate, away from Klipper's CPUs. The limit is one constant, and the copy can be refused altogether while printing if a printer shows it matters.
- [A nozzle of another size on the same model] → Neither printer knows its nozzle's size for certain. Start print has the same limit today.
- [The printers can't reach each other after the start] → The copy stays set aside and named on the first printer, so it isn't printed twice.
- [An older release on one printer] → The switch has its own number for the messages, and Settings names the printer to update, as for the others.
