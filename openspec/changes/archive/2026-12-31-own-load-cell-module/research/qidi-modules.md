# What QIDI's load cell modules do

`air.so` (`6d7af36d…`), `cs1237.so` (`7beb5641…`) and `hx711.so` (`8109cbbf…`) are the same files on every firmware Valve Oil supports. They were run with `installer/tests/load_cell/`, which has Klippy, `homing.py`, `probe.py` and `bed_mesh.py` for real, Valve Oil's toolhead image (`open-valve-oil.7`, then `.8`, which does the same but takes its readings at other moments) on its emulated chip, and models of the mainboard, the bed and the load cell. Every scenario's commands, times, heights, console and log are in `installer/tests/load_cell/recording.json`.

**[run]** is what a run showed. **[inferred]** is worked out from runs and Klipper's or the board's source. The mainboard and the load cell's stiffness are models, so times that depend on them are the model's.

## A touch

| When | To the board | What Klippy waits for |
|---|---|---|
| Klipper ready | `query_cs1237_begin config=60`, twice, since the first answer takes longer than Klipper waits | the configuration, about 23 ms |
| `home_zero` | `query_cs1237_zero` | the zero, 8 ms, which is logged as `WEIGHT:CS1237 ZERO:-2.186` in mV |
| `home_start` | `query_cs1237 rest_ticks=3600` and `cs1237_setup_home clock threshold=80 trigger_reason=1 error_reason=5 filter=90`, sent at once, 0.3 to 1.2 s before `clock`, which can be before the trigger synchronisation has started | nothing |
| `home_wait` | after the trigger, `cs1237_setup_home` with zeros and `query_cs1237_home_state`, then Klipper's `trsync_trigger`, then `query_cs1237 rest_ticks=0` | the board's account of the touch |

- The threshold is `delta_v` in mV times 1000, without its fraction. 0.08 gives 80 µV, the Smart 5's 0.04 gives 40, and 0.0799 gives 79. [run]
- `home_wait` returns the print time of the board's `trigger_clock`, or 0 when the synchronisation ended with 2 or 3. It raises `WEIGHT sensor error` for 4 (a board fell silent) and 5 (the load cell stopped reading) alike. [run]
- The contact is where the nozzle was at that clock. Repeated touches of one spot are within 0.004 mm, which is one reading at 5 mm/s. [run]
- A reading is worth 2.5 V / 128 / (2^23 − 1). [run]
- The zero doesn't wait for moves that are still queued. `PROBE` right after a queued `G1` zeroes before that move is done. [run]
- `voltage` changes nothing. `fil` becomes the board's `filter`, 90 for 0.9. [run]
- `probe_accel` sets the acceleration of a touch's move. No config of QIDI's or Valve Oil's has it. [run]
- `query_endstop` is always false, `get_position_endstop` 0, and `multi_probe_*` and `probe_prepare`/`probe_finish` do nothing visible. Nothing calls `home_check`, which reads for about 6 s. [run]
- `WEIGHTING_TEST` and `WEIGHTING_DEBUG_ZERO_DATA` are the same command, and both zero the load cell. [run]

## What goes wrong

| What | How it ends | |
|---|---|---|
| The load cell stops, or reads the end of its range, during a touch | Z stops, `Error during homing probe: WEIGHT sensor error`, 11 to 15 ms | [run] |
| The load cell is dead before the zero | The toolhead board shuts down with `CS1237 timeout` after 0.36 s | [run] |
| The toolhead's or mainboard's cable comes out during a touch | The other board stops its part within 50 ms. The command ends about 41 s later with `Lost communication with MCU` | [run], with the mainboard's part a model |
| Nothing within the travel | `No trigger on probe after full movement` | [run] |
| Emergency stop or a restart during a touch | Z stops with the boards | [run] |
| An answer to the zero, a reading or the configuration is lost | Asked again five times over 0.31 s, then `Unable to obtain '…' response` | [run] |
| The configuration's answer is lost as Klipper starts | Klipper shuts down with `Internal error during ready callback` | [run] |
| **The board's account of the touch is lost** | The command fails, and the synchronisation is never stopped. The Z motors ignore the next moves. Klipper puts the nozzle at Z 5 while it's still on the bed, and the next touch ends with `No trigger` | [run], [inferred] that the mainboard's motors do as the model's |
| **`delta_v` from 0.0001 to 0.00099** | Klipper starts with a threshold of 0, which turns the board's trigger off. `G28 Z` pushed the model's nozzle 507 mm into the bed | [run] |
| `delta_v` above 20 | Klipper starts, and the board holds the threshold at 20 mV, more than the load cell can read | [run] |
| **A zero or reading cut short** | `IndexError`, and Klipper shuts down with `Internal error on command` | [run] |
| **A trigger clock of 0, from before the touch or from after now** | It's taken as the contact. `PROBE` returned Z 6.09 for a bed at 0.05 | [run] |
| Two readings at once | The second gets a `KeyError`, and its reply goes to `klippy.log` | [run] |
| The board says it kept another configuration | The log says so and Klipper goes on | [run] |

## Around the module

These are in `homing.py`, `probe.py` and the kinematics, not in QIDI's modules, and this change leaves them.

- After the two checking touches agree, QIDI's `homing.py` makes one more touch that nothing checks, and that one is Z 0. Valve Oil's checks it since (`openspec/specs/motion-and-hardware/spec.md`). With a rest that drifts by 4,000 counts a second, it homed 0.72 mm above the bed. [run]
- `PROBE` leaves the nozzle on the bed. Another `PROBE` right after it zeroes the load cell while it's pressed, so the touch after the first lift triggers in the air. The samples' tolerance catches that and it zeroes again. `PROBE_ACCURACY` right after `PROBE` has no such check and reported a range of 9 mm. [run]
- One reading far off ends a touch in the air. The samples' tolerance catches that too. [run]
- A Z home that finds nothing is tried again up to five times. [run]
