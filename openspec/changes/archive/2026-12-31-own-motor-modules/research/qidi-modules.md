# What QIDI's motor modules do

`cl_interface.so` (`6bb1aa52…`), `upgrade_motor.so` (`e7a958f7…`) and `cuc.so` are the same files on every firmware Valve Oil supports, and `installer/tests/gcode_flow/qidi_modules.py` pins them. They were run with `installer/tests/motors/`, which has Klippy, `homing.py` and the C helper for real and models of the mainboards, the drivers and the motors. `scenarios.py` has each thing that was done. `apart.json` and `differences.py` have where Valve Oil's modules do something else, and why.

**[run]** is what a run showed. **[code]** was read from the mainboard's or a driver's program. **[inferred]** is worked out from the two. Times that depend on a board are the model's.

## The Max 4's bus

- One request is out at a time. The next goes out as its answer comes, or 0.5 s later. [run]
- A request is `FA address function data sum`, an answer `FB address function data sum`. The mainboard passes both on as they are. [run]
- Every frame from the bus becomes an event, `cl:x` or `cl:y`, by its address. Neither its sum nor its length is checked. [run]
- Any frame from the asked driver ends the wait, whatever function it names. [run]
- `RESET_MOTOR_POSITION_ERROR` sends `fa 00 57 01 52` to every driver at once and waits for nothing, moves included. [run]
- The address in `[cl_interface]` goes into `config_clmotor`, and nothing else uses it. [run]
- Its status has the driver firmware updates. Nothing reads it. [run]

| What | How it ends with QIDI's | With Valve Oil's |
|---|---|---|
| No answer | The next request after 0.5 s | The same |
| An answer with a wrong sum, cut short, or too long | Handed on as if it were whole | Dropped, and logged |
| An answer of no bytes or one, at rest or in a home | **Klipper shuts down** with `Unhandled exception during run` | Dropped, and the home goes on |
| An answer to another question | Ends the wait | Handed on, and the wait goes on |
| An answer after its time | Handed on | The same |
| A handler of another module raises | **Klipper shuts down** | Logged |
| A fault a driver reports | Klipper shuts down with its name, from `closed_loop.py` | The same |
| The bus goes dead in a print | The print goes on. `not connect` after four polls | The same |
| The bus goes dead in a home | The homing guard stops the home after about half a second | The same, within two steps |
| A driver that never says it met the end | The guard stops the home as the motor falls behind | The same, at the same step |

Five homes of each axis, of two touches each, stop at the same step with both, and every command goes out at the same time to a tenth of a millisecond. [run]

### What the bus can do to a motor

- **Move it: no.** The steps go from the mainboard to the driver on their own wires. A driver that reboots may turn its motor up to two full steps as it finds its place. [code]
- **Change its current: yes, with `0x83`.** Only `closed_loop.py` sends it, from `printer.cfg` and the console, up to 3000 mA. The settings are read back after they're written and before each home.
- **Cut its current for a moment: yes**, with `0x57`, with a setting, and with `0x41`, which reboots the driver. [code]
- **Hide a fault: for a while.** A lost answer to the poll hides it until the next one, 10 s later. X and Y don't home while a driver's status is unknown.
- **Leave a motor unable to notice the end of its axis: yes**, when the frames that arm it are lost. Valve Oil's homing waits until the driver says it's armed.

### Driver firmware

`upgrade_motor.so` is used only by `cl_interface.so`, for `UPGRADE_MOTOR` and `UPGRADE_MOTOR_V13`. `openspec/observations/qidi-platform.md` has what a transfer does. Both firmwares Valve Oil's Klipper runs on ship driver firmware `03.01.10.15`. Without a `FILE` the command fails with an error and sends nothing. [run]

## The Smart 5's motors

- `config_cuc` has the motor's number, the threshold `ec` × 1000, the current in hundredths of an ampere, the microsteps and six gains × 1000. [run] The mainboard doesn't read the gains, and gives Z 0.9 A whatever it's told. [code]
- `theshold` and `homing_delay_us` are read and do nothing. [run]
- The mainboard has no highest current. [code] The module takes up to 2.0625 A. [run]

| When | To the mainboard |
|---|---|
| `home_start` | `query_cuc` with the time between two looks, less 2000 ticks, then `cuc_setup_home` with the move's start, the threshold, the motor and the trigger synchronisation. It follows after that |
| `home_wait` | `cuc_setup_home` with zeros, `query_cuc_home_state`, `query_cuc` with 0, and the end of the trigger synchronisation |

- The detector is armed 0.2 s after `cuc_setup_home` arrives, 0.05 s before the motor turns. A stall is a voltage, squared, over the threshold, which the motor needs as it's thrown back a cycle. A motor at rest needs about 1.5 V² on a home's current, far under 13. [code]
- The mainboard looks every 2 ms, whatever time it's told. [code]
- `SET_CUC_CURRENT` takes effect at once, in a home too. [run]

| What | How it ends with QIDI's | With Valve Oil's |
|---|---|---|
| The motor never looks stalled | It pushes until the homing move ends, 281 mm from the middle, on 0.5 A. Then `No trigger on stepper_x after full movement` | The same |
| It looks stalled as soon as it turns | **Ten retries of 50 mm each way, 1000 mm of pushing**, then `SECOND_HOME: retries over limit[10], fail` | An error after the second touch |
| A false stall on the way | The second touch finds the end, and the home goes on until two agree | The same |
| The mainboard's account of a touch is lost once | Asked again | The same |
| It's lost for good | The home fails. **The next home fails too**, with `No trigger` | The home fails, and the next one works |
| It says it's still watching, or a time after now | The touch counts | The home fails |
| It gives the time 0 | `No trigger` | The home fails, and the error says why |
| The mainboard's cable comes out in a touch | It stops the motors by itself within 0.25 s | The same |
| Emergency stop in a touch | The motors stop with it | The same |
| RESTART in a touch | **X and Y stay on 0.5 A until the next home** | They get the run current as Klipper starts |
| A home fails | X and Y stay on their homing current until the next home, from QIDI's macros | The same |
| A number the mainboard can't use in `printer.cfg` | Some shut the mainboard down, a threshold over 4,294,967 wraps | Klipper doesn't start, and the error names the option |

Five homes of each axis, of two touches each, stop at the same step with both, and every command goes out at the same time to a tenth of a millisecond. [run]
