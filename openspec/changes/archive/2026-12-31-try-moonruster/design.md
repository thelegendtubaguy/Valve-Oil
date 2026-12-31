# Design

## Decisions

- **One unit.** `moonraker.service` stays the only unit. One drop-in replaces its `ExecStart=` with a launcher that becomes one server or the other, so both never run at once or hold the database together, and everything that restarts or watches `moonraker.service` works with either.
- **The drop-in is the choice.** It is written last and removed first. The launcher and the program are in a folder named for their content, so the drop-in's rename switches both at once.
- **Falling back.** The launcher keeps a note with its starts and crashes. Any doubt about the note or the program starts QIDI's Moonraker. A stop someone asked for counts as neither.
- **A hang** ends through systemd's watchdog, which Moonruster feeds only while it answers its own requests. The launcher turns the watchdog on right before Moonruster starts, as QIDI's Moonraker never feeds one.
- **Memory.** The kernels have no memory cgroups, so `MemoryMax=` does nothing. The launcher limits Moonruster's data to 256 MB, and Moonruster lifts that for programs it starts, such as ffmpeg.
- **The database** is the same file for both. A copy from before the first `on` stays until uninstall.
- **The program** is built from a commit of its own repository that this one names, in that repository's pinned container.

## Risks

- A server that answers with something wrong isn't noticed. The operator turns it off.
- Two power cuts within a minute of a start count as two starts that didn't answer, and QIDI's Moonraker takes over.
