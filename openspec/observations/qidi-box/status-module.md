# What uses `multi_color_controller.so`

QIDI's `multi_color_controller` gives clients the Box's status and registers 28 G-code commands. Unless a line says otherwise, what follows is **harness-recovered (2026-12-31)** from QIDI's compiled modules on the flow tests' simulated printers (`installer/tests/gcode_flow/qidi.py`), a Max 4, Plus 5, Smart 5, and Q2 with no Box and with one, two, and four. Lines marked **static-recovered** were read from string tables and not run.

## Builds

| Build (SHA-256) | Firmware |
|---|---|
| `f87e3141…` | Max 4 `01.01.07.02`, Plus 5 `01.01.02.02`, Q2 and Q2C `01.01.03.04` |
| `caee552f…` | Smart 5 `01.01.02.01`. It lacks `EXTRUSION_AND_FLUSH` and `SET_BOX_BELONG_WITH_ATTR`. |
| `b7e3bc21…` | Max 4 `01.01.07.01`, Plus 5 `01.01.02.01` |

The first two give the same status on every printer for the same saved variables and sensors. Its config section has no options.

## Who reaches into it

| Caller | What it uses |
|---|---|
| `box_extras` | `controller.box_adapter.get_save_vars_filament_id(<variable>)` and `.get_save_vars_color_str(<variable>)` for each slot, and `controller.fila_json.get_filament_info_by_id(<id>)` and `.get_filament_name_by_id(<id>)`. |
| `box_extras` | Imports `DEFAULT_RFID_FILAMENT_ID` and `DEFAULT_RFID_COLOR` from it, and doesn't load without them. |
| `box_extras`, `box_stepper` | `controller.task_queue_manager` and `box_adapter` in the loads, unloads, and retries that Valve Oil runs itself (**static-recovered**). |
| `box2base` | `controller.fila_json`, for an RS-485 Box. |
| `box_rfid` | Imports `LEGACY_RFID_FILAMENT_ID_MAP`, `LEGACY_RFID_COLOR_MAP`, `DEFAULT_RFID_FILAMENT_ID`, and `DEFAULT_RFID_COLOR` from it. |
| QIDI's Moonraker | The endpoint `multi_color_controller/flow_stop` (**config-confirmed**). |

Nothing else of it is used by another QIDI module while prints, loads, unloads, tool changes, ejects, tag reads, drying, runouts, and restarts run.

Clients read its status. Valve Oil UI and the VO screen read `box`, `extra`, and `box_warning_info`, and use its presence. Valve Oil's Fluidd also reads `task`, `operation.active_slot`, and `box.last_load_slot`. QIDI Studio reads `identity`, `box_count`, `last_load_slot`, `box<N>_{aht20_temp,aht20_humidity,dry_state,end_time,box_inserted_<n>,filament_info_<n>_*}`, `extra.filament_info`, `extruder_limit_state`, `auto_read_rfid`, `auto_init_detect`, and `auto_reload_detect` (**config-confirmed**, its `QDSDeviceManager.cpp`), and hides Eject for `box_v2`.

## Commands left to it

Valve Oil's `vo_box_motion` and `vo_box_heat` replace 18 of the 28 at `klippy:ready`. Of the ones left:

| Command | What sends it | What it does |
|---|---|---|
| `UPDATE_FILAMENT_INFORMATION SLOT= COLOR= VENDOR= FILAMENT=` | QIDI Studio | Saves `filament_slot<n>` and `color_slot<n>`. Without `COLOR`, and for a slot that isn't a number, it raises. It takes any slot number. |
| `SET_ENABLE_RFID_READ`, `SET_ENABLE_INIT_READ_RFID`, `SET_ENABLE_AUTO_RELOAD ENABLE=` | QIDI Studio, Valve Oil's Fluidd | Saves `auto_read_rfid`, `auto_init_detect`, `auto_reload_detect`. |
| `BOX_TEMP_SET VT<tool>=` | QIDI Studio's slicer, in each print | With `enable_box` on, calls `box_extras.set_printing_box_temp_box1(gcmd)`. |
| `DISABLE_BOX_HEATER` | Stock end G-code and idle timeout, QIDI Studio's slicer | With `enable_box` on, calls `box_extras.disable_printing_box_temp_box1(gcmd)`. |
| `EXTRUSION_AND_FLUSH HOTEND=` | Stock `PRINT_START` | Sends `CHECK_HOTEND_AND_FLUSH HOTEND=` with the highest of `HOTEND` and the top of the last loaded filament's nozzle range (`last_load_filament_id`), 240 for one it doesn't know. |
| `SET_BOX_TEMP_CONTROL BOX= TEMP=` | QIDI's own screen | Sends `SET_HEATER_TEMPERATURE`. |
| `EX_START_DRYING TIME= TEMP=`, `EX_STOP_DRYING` | QIDI's own screen | Heats the bed and chamber to `TEMP` and counts the hours. |
| `SET_BOX_BELONG_WITH_ATTR` | QIDI's own screen | For RS-485 Boxes alone. |

- The chamber drying's timer raised an error within ten minutes on every simulated printer, which shuts Klipper down. What raises it is unresolved.
- The endpoint `multi_color_controller/set_filament_info` saves the color as a USB Box slot's filament and the filament as its color. Nothing found calls it.

## What its status shows and what it doesn't

- With no USB Box the controller picks the adapter for RS-485 Boxes, with `box.identity` `box_v2` and 12 more fields per Box (11 on the Smart 5), all at their defaults. Each slot shows `QFA00`, whatever is saved for it, and `loaded_slot` is `slot16`, or `None` on the Smart 5.
- With a USB Box, `box_warning_info` is always empty. The heater and humidity-sensor warnings in its strings are for RS-485 Boxes (**static-recovered**).
- `task` and `operation` stay at idle, because Valve Oil runs the flows. So do `dry_state` and `end_time`, because `vo_box_heat` runs the drying.
- `filament_slot16` saved as `None`, a fraction, or a list, and a `box_count` that isn't a number, make `get_status` raise. Klipper shuts down on that.

## Cost

One `get_status` takes 0.20 ms and gives 16.6 KB with a Box, and 0.05 ms and 17.6 KB with none, in the harness on an Apple silicon Mac. That isn't a printer's time. On a Max 4 with two Boxes it took 10.8 ms (**runtime-confirmed**, [state and commands](state-and-commands.md)). Each result is a new copy, so Klipper compares all of it once a second for every client.
