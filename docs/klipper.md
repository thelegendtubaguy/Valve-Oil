# Valve Oil's Klipper

[← Back to the documentation](README.md)

Valve Oil installs its own Klipper beside QIDI's. It is upstream Klipper v0.14 with QIDI's changes for these printers and Valve Oil's fixes, and it is the Klipper that runs on the printers and firmware below. QIDI's Klipper stays installed and unchanged, and you can go back to it at any time.

An install or update chooses Valve Oil's Klipper when it installs it and no Klipper has been chosen yet, and says so. It runs from the restart that ends the install. If you chose QIDI's Klipper, it stays chosen.

## What changes

- Klipper's main loop does about half the work while printing, because v0.14 generates motor steps on separate threads.
- Motion is the same as with QIDI's Klipper to within a few microsteps, Z moves are identical, and the QIDI Box, load cell, closed-loop motors, lights and 3MF printing work as they do with QIDI's Klipper.
- Klipper sends the boards motor steps about 2 seconds ahead, as QIDI's Klipper does, instead of upstream's half second, which let the Max 4's X and Y motors slip when Klipper was briefly busy. A pause, a cancel, or a speed or flow change takes effect after up to 2.5 seconds of moves already planned, as with QIDI's Klipper.
- If something holds Klipper for longer than that while the toolhead moves, the boards run out of steps and run the late ones at once, which can shift X or Y. The console then says `the boards ran out of steps while X and Y were moving`, with how late the steps were. On the Max 4 the [X/Y step-loss monitor](tools.md#xy-step-loss-monitor) checks both motors straight away and pauses a print only if one slipped. On the Plus 5 and Smart 5 nothing is paused, so check the print for a layer shift at that point.
- Upstream fixes and features since QIDI's August 2024 Klipper come with it, among them input shaper calibration that sweeps as it shakes.
- `PROBE` reports `Result: at X,Y estimate contact at z=…` instead of `Result is z=…`, and `PROBE` and `PROBE_ACCURACY` give the height where the nozzle touches the bed, so their values read higher by the probe's `z_offset` (0.05 mm on the Max 4, 0.075 mm on the Plus 5, 0.11 mm on the Smart 5). Range and standard deviation are the same. Bed meshes, Z offsets and homing don't change.
- `BED_MESH_CALIBRATE` writes its table of probe points to `klippy.log` instead of the console.
- [`RELOAD_GCODE_MACROS`](tools.md#reloading-macros) puts macros you edited into use without restarting Klipper.
- [Input shaper calibration](tools.md#input-shaper-calibration) names the fans running when it starts, since their vibration can show up in the result.

## Which printers

It runs on the firmware whose QIDI modules were checked against it:

| Printer | QIDI firmware |
|---|---|
| QIDI Max 4 | `01.01.07.01`, `01.01.07.02` |
| QIDI Plus 5 | `01.01.02.01`, `01.01.02.02` |
| QIDI Smart 5 | `01.01.02.01` |

On other firmware it isn't installed, and QIDI's Klipper runs.

If your firmware is in the table but QIDI's modules in `~/klipper/klippy` aren't the ones Valve Oil's Klipper was checked with, for example because an older firmware left one behind, the installer says `QIDI's Klipper modules on this printer aren't the ones Valve Oil's Klipper was checked with; Klipper stays QIDI's.`, and the rest of the install carries on. It writes what differs to `vo_klipper_modules.json` in Fluidd's **Logs** and prints a link to a prefilled [support issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml). Open it and attach that file so a release can support your printer. The file goes away once an install finds modules it was checked with.

## Modules you added to Klipper

Add Klipper modules, such as TMC autotune, LED effects, or an NFC spool reader, to QIDI's Klipper in `~/klipper/klippy/extras`. Valve Oil's Klipper loads them from there too. They work with either Klipper, after switching between them, and after Valve Oil updates and QIDI firmware updates, with nothing to link again.

- **Put the module in `~/klipper/klippy/extras`,** as a `.py` file or a folder with an `__init__.py`, linked or copied there. Most projects' installers already put it there.
- **Never put anything in `~/vo-klipper`.** Every Valve Oil update replaces that folder, so a module added there is gone after the next update, and Klipper stops with an error such as `Section 'led_effect' is not a valid config section`. Move the module to `~/klipper/klippy/extras` and restart Klipper.
- **Put its settings in the config folder,** in `printer.cfg` or in a file of their own with an `[include]` line in `printer.cfg`. A [QIDI firmware update](install.md#qidi-firmware-updates) puts back your files and the sections you added.
- **Install the Python packages it needs in `~/klippy-env`,** which both Klippers run from.
- **Restart Klipper** after adding or changing a module.

Some modules only work with QIDI's Klipper:

- **A compiled module,** a `.so` file, keeps Valve Oil's Klipper from starting. QIDI's Klipper runs instead, and the printer warning says `QIDI's Klipper modules changed since Valve Oil's Klipper was installed.` Remove the file and restart Klipper to go back to Valve Oil's.
- **A module with the name of one of Valve Oil's Klipper's own modules** isn't loaded. Valve Oil's Klipper uses its own module of that name.
- **A project that changes Klipper's own files,** rather than adding a module, changes only QIDI's Klipper.
- **A module written for an older Klipper** may not work with v0.14. Its error shows in Fluidd when Klipper starts.

To use one of these, [switch to QIDI's Klipper](#turning-it-on-and-off).

QIDI firmware updates and uninstalling Valve Oil leave the modules you added in `~/klipper/klippy/extras`.

### Writing an installer for a Klipper module

An installer for a module doesn't need anything specific to Valve Oil. It should install the module into `~/klipper/klippy/extras` and restart Klipper, as on any other Klipper printer, whichever Klipper is chosen. It shouldn't write into `~/vo-klipper`, and it shouldn't read Valve Oil's files to find out which Klipper runs.

## Turning it on and off

In the [Valve Oil UI](valve-oil-ui.md), open **Settings**, then **Klipper**, and choose **Valve Oil's Klipper** or **QIDI's Klipper**. In Fluidd's console:

- `VO_KLIPPER` says which Klipper is chosen and which is running.
- `VO_KLIPPER USE=VALVE_OIL` switches to Valve Oil's Klipper.
- `VO_KLIPPER USE=QIDI` switches back to QIDI's.

Switching restarts Klipper, as `FIRMWARE_RESTART` does. It isn't possible during a print, or while Valve Oil is installing or updating. Your settings, saved variables, bed meshes and macros are shared by both, so nothing needs setting up again.

## If it doesn't start

Every time Klipper starts, QIDI's Klipper runs instead of Valve Oil's when:

- QIDI's firmware, or QIDI's modules in its Klipper, changed since Valve Oil's Klipper was installed, as after a QIDI firmware update from the touchscreen;
- a QIDI firmware update is in progress;
- Valve Oil is installing or updating while Valve Oil's Klipper isn't ready, so that the install can run; Valve Oil's starts again when it ends;
- Valve Oil's Klipper is missing, incomplete, or its files changed since they were installed;
- Valve Oil's Klipper didn't stay ready in three starts in a row.

Valve Oil's Klipper stays chosen, and a printer warning says why QIDI's is running. Updating or reinstalling Valve Oil installs Valve Oil's Klipper for the new firmware when it is supported. To try again, choose Valve Oil's Klipper again; to stop trying, choose QIDI's.

Over SSH, choosing QIDI's Klipper in `~/printer_data/.vo_klipper.json` and restarting Klipper goes back to QIDI's Klipper, and later updates keep it:

```bash
echo '{"use": "qidi"}' > ~/printer_data/.vo_klipper.json
curl -X POST "http://127.0.0.1:7125/machine/services/restart?service=klipper"
```

## Uninstalling

Uninstalling Valve Oil goes back to QIDI's Klipper and removes Valve Oil's. See [what the installer changes](under-the-hood.md#valve-oils-klipper) for the files involved.
