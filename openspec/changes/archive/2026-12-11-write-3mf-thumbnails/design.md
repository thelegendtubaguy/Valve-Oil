## Context

QIDI's Moonraker `metadata.py` gives a `.gcode.3mf` file one thumbnail, `.thumbs/<folder>/<name>.gcode/plate_<N>.png` relative to `printer_data/gcodes`, with size 0. Valve Oil's patched metadata names plate N as the first plate `Metadata/slice_info.config` lists. Fluidd, Valve Oil UI, and the VO screen build the picture's URL from that relative path alone. Nothing in Moonraker writes the picture.

QIDI's touchscreen app `qidiclient` wrote it. Its file monitor watches `gcodes` with inotify. When a name ending exactly in `.gcode.3mf` is closed after writing or moved in, it reads `slice_info.config`, and for each plate it copies `Metadata/plate_<index>.png` to that path. It does the same for every such file at its start and in every folder that appears, and removes the file's folder of pictures, or a folder's, when it is deleted or moved away. The analysis is in `openspec/observations/qidi-platform.md` under "Touchscreen app duties".

Valve Oil stops `qidiclient` while the VO screen runs, and `vo-qidi-agent.service` already holds the app's other background duties. The agent runs as `qidi`. `gcodes/.thumbs` is root's where QIDI's app wrote in it, since the app runs as root.

## Goals / Non-Goals

**Goals:**
- Plate pictures for every `.gcode.3mf` file in `gcodes`, a USB drive's included, at the path and plate index QIDI's Moonraker names, whichever app is on the screen.
- Pictures follow their file through deletes and moves, as the app's did.
- Little memory and CPU, since a print may be running and the printers have about 200 MB free.
- One writer of the pictures, so QIDI's app is patched out of the duty.

**Non-Goals:**
- Thumbnails for plain `.gcode` files, which Moonraker extracts itself.
- Pictures for `.3mf` files that aren't sliced (`project.3mf`), which the app skipped too.

## Decisions

**The agent writes the pictures.** `qidi_agent/thumbnails.rs` runs one worker thread over a queue of jobs from Moonraker's `notify_filelist_changed`, which the agent already receives:

| Change | Jobs |
| --- | --- |
| `create_file`, `modify_file` | write the file's pictures |
| `delete_file` | remove its folder of pictures |
| `move_file` | remove the old folder, write the new one, and, for a move within `gcodes`, ask Moonraker to rescan the file |
| `create_dir` | write the pictures its files lack |
| `delete_dir` | remove its folder of folders |
| `move_dir` | remove the old folder of folders, and write and rescan every file under the new one |
| `root_update` | write the pictures any file lacks |

A move within `gcodes` keeps the file's old metadata in QIDI's Moonraker, which names the old pictures, so `server.files.metascan` reads it again. Only changes in the `gcodes` root count, and a path that isn't plain names, or that names `.thumbs` itself, is refused.

**Reads stream from the archive.** Each file is opened through the agent's own zip reader in `files.rs`, which reads the central directory and then only the members it needs. `slice_info.config` and each picture are read with an 8 MB limit, compressed or inflated, so one bad file can't take the printer's memory. Plates come from `slice_info.config` as the file list reads them: each plate's `index`, else its position, and plate 1 when none is listed. A missing picture member is skipped.

**Writes are atomic.** Each picture goes to a temporary name in its folder, is synced, and is renamed over the old one, so a client never reads half a picture and a power cut leaves the old one or the new one.

**Files already there get pictures in the background.** At the agent's start, for `create_dir` and `root_update`, and when the USB poll finds a drive newly mounted, a scan walks the folder without following links and queues each `.gcode.3mf` file outside dot folders. The worker takes those files one at a time, only when no change waits, and skips a file whose folder already has a non-empty plate picture no older than the file. After each file it writes, it pauses 0.1 s. Memory is the list of paths plus one picture at a time. QIDI's app rewrote every picture at each start, and the agent doesn't need to.

**Ownership: systemd gives `.thumbs` to `qidi` before each agent start.** The agent's unit runs `ExecStartPre=-+/bin/chown -R -h qidi: /home/qidi/printer_data/gcodes/.thumbs`. The `+` runs that one line as root, so the agent stays `qidi` and no password is needed (`privileged-operations`). `-h` with `-R` changes links themselves and follows none. The `-` lets a missing folder pass, and the agent then makes it. Running at every start heals the tree after a QIDI firmware update, an unpatched or unreviewed app, or an uninstall and reinstall. A one-off chown at install was rejected because the app on an unreviewed build would make new root folders again. Running the agent as root was rejected because it serves Moonraker and the network.

**QIDI's app is patched out of the duty.** Two sites per reviewed build, both in the app's thumbnail code shared by its file monitor and startup scan:
- The path builder's `cbnz x2` to the branch that creates the picture folder becomes a `nop`. The builder then returns its empty result, and the plate parser, seeing an empty folder, loads each picture for its own screen without writing it.
- The remover of a file's or folder's pictures returns false at its entry. Its callers ignore the result.

Each site's bytes were checked against all six reviewed builds, with the builder's single caller, the shape of the whole builder, the parser around its call and use, and the remover's first 0x240 bytes matching instruction for instruction across the builds with addresses masked. Every build's patched forms were rebuilt from QIDI's bytes, and earlier forms without these sites were moved forward to them and back to QIDI's bytes, each checked by SHA-256. The earlier forms stay in `other_patched_sha256` and `other_blocked_sha256`, so updates finish them.

## Risks / Trade-offs

- [The app and the agent both write while an unreviewed app runs] → Both write the same bytes to the same path, the agent by rename, and the chown at the agent's start takes back any folder the app made.
- [A file changed outside Moonraker, such as by SSH, gets no event] → It gets its pictures at the agent's next start, as files present at start do.
- [Uninstall leaves `.thumbs` `qidi`'s] → QIDI's app runs as root and still writes there, and Moonraker's own G-code thumbnails need the folder writable by `qidi` anyway.
