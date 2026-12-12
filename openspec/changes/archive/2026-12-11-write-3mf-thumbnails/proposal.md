## Why

`.gcode.3mf` prints show no thumbnail in Fluidd, Valve Oil UI, or the VO screen while the VO screen is on the touchscreen. QIDI's Moonraker only names a `.gcode.3mf` file's thumbnail, `.thumbs/<folder>/<name>.gcode/plate_<N>.png` under `printer_data/gcodes`. QIDI's touchscreen app wrote that picture out of the file, and Valve Oil stops the app while the VO screen runs. Change `take-over-qidi-app-duties` missed this duty, so nothing writes the pictures any more.

## What Changes

- Valve Oil's agent, `vo-qidi-agent.service`, writes each `.gcode.3mf` file's plate pictures where QIDI's Moonraker names them, whichever app is on the screen. It writes them when a file is uploaded, copied, changed, or moved into the G-code folder, for the files on a USB drive when the drive is mounted, and for files already there at its start that lack them. It removes them when the file or its folder is deleted or moved away.
- Before the agent starts, systemd gives `gcodes/.thumbs` to `qidi` as root, since QIDI's app, running as root, made the folder root's.
- QIDI's app is patched in every reviewed build so it writes and removes no plate pictures, leaving the duty to the agent alone. It still shows each plate's picture on its own screen.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-app-duties`: plate thumbnails of `.gcode.3mf` files move from QIDI's app to Valve Oil.

## Impact

- `rust/vo-services/src/qidi_agent/`: the agent's thumbnails worker (`thumbnails.rs`), fed by Moonraker's `notify_filelist_changed`, its start, and a USB drive being mounted.
- `installer/runtime/qidi_agent.py`: the agent's unit gives `gcodes/.thumbs` to `qidi` before each start.
- `installer/runtime/qidiclient_firmware_popup.py`: two patch sites per reviewed build of QIDI's app (Max 4 `01.01.07.01` and `01.01.07.02`, Plus 5 `01.01.02.01` and `01.01.02.02`, Smart 5 `01.01.02.01`, Q2 `01.01.03.04`), with new patched hashes. The earlier patched forms stay admitted, and updates finish them.
- Uninstall puts QIDI's app back unpatched, which writes the pictures again. `gcodes/.thumbs` stays `qidi`'s, which QIDI's app, running as root, can still write in.
