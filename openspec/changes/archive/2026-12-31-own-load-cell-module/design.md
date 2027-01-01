# Design

## Context

`research/qidi-modules.md` has what QIDI's modules do, from running them against Valve Oil's toolhead firmware in an emulator. `installer/tests/load_cell/recording.json` has every scenario. Three facts shape the design.

- **The board does the measuring.** It zeroes the load cell, compares each reading with the zero, and stops Z itself through Klipper's trigger synchronisation. Klippy's side sends eight commands and reads six replies.
- **The contact is the clock the board names.** `homing.py` turns it into the motors' position at that moment. The same clock gives the same Z offset.
- **A touch crosses two boards.** The toolhead board triggers and the mainboard stops Z. Klipper's `TriggerDispatch` ties them together and stops Z when either falls silent for 50 ms.

## Decisions

### `probe_air.py` stays the module's name

`[probe_air]` loads it today, as a small file around `air.so`. The tree keeps upstream's `load_cell.py` and `load_cell_probe.py`, which serve other hardware, so a new name would only add a file.

### Rust decides, Python does

`vo_klippy.so`'s `vo_lc_` functions (`rust/crates/vo-klippy/src/load_cell.rs`) hold everything that can be wrong about a touch. An operation, such as taking the zero or arming the board, is one small struct. `vo_lc_next` says what to do next, which is to send these bytes, to send them and wait for the acknowledgement, to wait this long, or that it's done or has failed. Python does that and asks again. The library never blocks, allocates or calls back.

In Rust are the commands' bytes, the replies' checks, the retries and their waits, the range of `delta_v`, the configuration's check, whether a trigger counts and its 64-bit clock, millivolts, and every error's words. Replies go into their mailbox on Klipper's serial thread, so a busy main thread can't lose one.

Each Python part is there because Klipper's API is Python.

| Python | Why it can't move |
|---|---|
| Reading `[probe_air]` and looking up the pins | `config` and `pins` are Klippy objects, and an option nothing reads stops Klipper |
| The oid, `config_cs1237`, and the ids of the commands | `MCU` hands them out while it configures the board |
| `TriggerDispatch`, `add_stepper`, `get_steppers` | Klipper's own class ties the boards together, and `homing.py` asks for its steppers |
| Sending and waiting | Klipper's serial port belongs to `serialhdl.py`, and a wait has to give the reactor's other work its turn |
| Registering the serial-thread callback | It takes the port's `serialqueue`, which `serialhdl.py` owns |
| `home_zero`, `home_start`, `home_wait`, `probing_move` and the rest of the endstop | `homing.py` and `probe.py` call them |
| The console commands and the `probe` object | `gcode.py`, `bed_mesh`, `z_tilt` and the status API look them up |
| `QidiReadings` | QIDI's Box modules read the load cell through these names |

### The trigger dispatch always stops

`home_wait` stops it whatever else failed. Until it has, the Z motors ignore every move, which is what a lost answer does with QIDI's module.

### A trigger needs the board's account

When the trigger synchronisation says the load cell triggered, the board must also say that it has stopped watching, at a clock between the start of the touch and now. Anything else is an error. The 32-bit clock is taken as the last time the board's clock had those bits, which holds for a touch of any length, since the board is asked within milliseconds of the trigger.

Both of the other ends of a touch stay as they are. No contact within the travel is `No trigger on probe after full movement`, and a reason of 4 or above is `WEIGHT sensor error`, the text operators, the docs and `vo_klipper_health` know. That module already says which of the two causes it was.

### Commands keep QIDI's order and timing

A touch's commands go in QIDI's order. The arming and disarming use the trigger synchronisation's queue, and the end of the readings uses the queue of the zero that comes next, so the board never gets them the other way round. The board is armed before that synchronisation starts. Its start waits in the queue until 0.25 s before the move, and arming the board after it would wait too, where QIDI's goes out up to 1.2 s before. A query waits and repeats as Klipper's own does (10, 20, 40, 80 and 160 ms).

### No fallback

The accelerometer and the resonance test have Python paths for a Klippy without the library. The probe has none. A second way to home would need all of these checks a second time and would never be run, so Klipper refuses the config with a message that says to run the installer again.

### Options

`voltage`, `fil` and `probe_accel` are read and change nothing, because every stock config sets `voltage` and Klipper stops on an option nothing reads. In QIDI's module `voltage` changes nothing either, and `fil` only reaches a board parameter that Valve Oil's firmware ignores and QIDI's applies in name only (`openspec/observations/qidi-platform.md`). `probe_accel` sets the acceleration of a touch there, and no config of QIDI's or Valve Oil's has it. `sensor_type` takes only `c_sensor`. QIDI's `hx711` needs commands no board has.

### QIDI's Box modules keep their way in

`box_extras.so` and `box2base.so` send `query_cs1237_read` through `probe.mcu_probe._sensor_helper`. A small object with those names gives them the module's reading. It goes when they do.

### The comparison

QIDI's modules load only under the printers' Python, and `vo_klippy.so` is built by the Rust check, so no single place in CI has both. A recording connects them. `test_qidi_modules.py` holds QIDI's modules to it in the printers' container, and `test_probe_air.py` holds Valve Oil's to it where the library is. A scenario in which Valve Oil's does something else is in `compare.py`'s list with its reason. The recording has both modules' runs of it, so what Valve Oil's does there can't change unnoticed either.

## Risks

- **The trigger's clock is the first layer's height.** The recordings compare the nozzle's height at each stop on every printer. A real printer still has to show it. The session takes turns between the two modules at one spot.
- **The mainboard is a model.** Its trigger synchronisation and steppers follow Klipper's source, and QIDI's compiled mainboard firmware was not run.
- **The library is now needed to start.** The installer checks its hash in the tree, as before, and an install that can't put it there fails before it changes Klipper.
