# Design

## Decisions

- **After the install is kept.** Moonruster starts once the configuration and the host changes are committed, so nothing about it can roll an install back, and before Klipper restarts, so a start can be seen to reach Klipper.
- **QIDI's Moonraker is still seen to run.** The launcher goes back to QIDI's Moonraker at any time, so an install that changes it restarts into it and waits for an answer before the changes are kept, also where Moonruster runs. Moonruster's start is then a second restart. Starting Moonruster in the first one would save a few seconds, and a broken QIDI's Moonraker would show only once Moonruster failed.
- **`off` is a file** in `printer_data`, as the choice of test updates is, and uninstall removes it with the others.
- **Sections it can't use.** The note holds the sections the operator agreed to lose at `on`. An install compares them with what `moonraker.conf` has now, so a section added later brings QIDI's Moonraker back.
- **A build that didn't run** is recorded only when QIDI's Moonraker then reaches Klipper, as otherwise Klipper was the reason. The drop-in goes, so QIDI's unit starts QIDI's Moonraker without the launcher. The same build isn't tried again, and after three builds in a row none is until `on`.
- **Time.** Each server has a limit for its answer, 60 seconds for Moonruster and 120 for QIDI's, so an install ends whatever they do.

## Risks

- A section added to `moonraker.conf` while Moonruster runs does nothing until the next install.
- A server that answers with something wrong isn't noticed. The operator turns it off.
