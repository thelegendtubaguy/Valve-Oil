# What QIDI's `closed_loop.so` does

Recorded from the Max 4 `01.01.07.02` module (`57f0833d…`) with its real `cl_interface.so` and `upgrade_motor.so`, in virtual time, against a modelled mainboard and two modelled drivers. The parts the tests need are in `installer/tests/klipper/closed_loop_frames.json`, and names in `code` below are keys of the full recording, not all of which are in it.

**[run]** means seen in a run. **[inferred]** means worked out from runs, strings or Klipper's source. Times are seconds after `klippy:ready` unless said otherwise. The modelled replies take 6 ms for status and version and 60 ms for the rest, as measured on a printer with QIDI's mainboard firmware.

## Surprises

1. **Polling stops for good.** While a driver's version is unknown, or after it goes `not connect`, it's polled every second, 51 polls in all. Then its poll timer never runs again. A driver that starts answering more than about 56 s after ready is never seen, never set up, and its faults never stop Klipper. A driver lost mid-session is given up about 50 s after `not connect`. `READ_MOTOR_VERSION` lets the pending settings go out but doesn't restart polling. [run, `polling`, `never_answering_bus`]
2. **After a transfer, polling isn't restarted either.** If it had already stopped, a successful transfer ends with `stepper_version` null and `not ready` for good. The earlier module restarted it. [run, `edge`]
3. **Hardware 1.3 drivers get other frames.** When the version reply's hardware byte is exactly `0x13`, the settings are `0xA1` `trigger_current`, `0xA2` `trigger_time`, `0xA3` `trigger_speed`, `0xA4` `run_current` and `0xA0` `microstep`. `home_current`, the homing thresholds and `0x88` aren't sent. `SET_HOMING_MODE` sends `0xA5`, `SET_OPERATING_CURRENT` `0xA4` and `SET_MICROSTEPPING` `0xA0`. The other commands don't change. [run, `hardware_1_3`]
4. **No checksum is checked**, by this module or by `cl_interface.so`. The start byte isn't checked either. A corrupted status reply with 2 to 8 in the status byte shuts Klipper down. [run, `replies`]
5. **`not connect` comes at the fourth missed status, not the third.** Three misses and an answer change nothing and print nothing. [run, `missed`]
6. **An unknown status (9 and up) leaves `stepper_state` as it was.** An idle driver stays `idle`. It reads `not ready` only if that's what it was. [run, `statuses`]
7. **`closed_loop.so` ends the transfer.** The helper only sends status requests. The module must call `complete_upgrade(addr)` when the driver's status reply arrives, or every transfer ends in `timeout`. [run for the call, inferred for the timeout]
8. **A driver that answers again after `not connect` isn't set up again.** [run, `more`]
9. **`SET_OPERATING_CURRENT` also sends the read `00 83`**, which driver `03.01.10.15` never answers, so the bus is held 0.5 s before the next frame. [run, with the missing answer from the repo's observations]
10. **No command has a range check.** A value too big for its field, or negative, raises `OverflowError`. Klipper turns that into `Internal error on command` and shuts down. [run for the exception, inferred from `gcode.py` for the shutdown]
11. **The motor temperature is a raw 16-bit reading, not degrees.** [run for the bands, inferred that it's an ADC value]

## Loading and starting

`load_config_prefix` returns the object that has `get_status`. In `__init__` it calls `cl_interface.register_closedloop_addr(addr, name)`, `register_closedloop_name(addr, name)` and `cl_interface.upgrade_helper.register_gcode(gcode, name)`. It registers `klippy:connect`, `klippy:ready` and `cl:<name>`. [run, `calls_at_load`]

| When | What |
|---|---|
| connect | Logs `Stepper x connected`. Sends `41` with `expects_response=False`, so X's and Y's go out back to back. |
| 5.0 | First poll, `40` then `37`. The next is at 6.0, because the version wasn't known when the first was sent, then every `query_cycle`. |
| 6.0 | Logs `Stepper x initializing default settings` and sends the settings. With no version yet it logs `Stepper x skip init cfg (version not ready yet)` and tries again every 3 s, with no limit. |

For stock X the settings are `fa 01 51 01 90 04 e1`, `fa 01 93 02 bc 4c`, `fa 01 88 00 83`, `fa 01 83 05 dc 00 5f`, `fa 01 84 20 9f`, in that order. Nothing checks their acknowledgements. A driver reporting a fault still gets them. [run, `start`, `statuses`]

Every frame but the connect `41` goes out as `cl_interface.send_command(addr, bytearray, expects_response=True)`, after `is_any_upgrading()` was false. [run, `more/send_command_arguments`]

## Options

| Option | Type | Default | Max | At 0 |
|---|---|---|---|---|
| `addr` | int | required | none | 0 and 255 refuse to load as `closedloop addr 0x00 already registered` |
| `run_current` | int | required | 3000 | `83` not sent |
| `hold_current` | int | required | 3000 | never sent |
| `home_current` | int | required | 3000 | `93` not sent |
| `microstep` | int | 0 | none | `84` not sent |
| `homing_trigger_sval` | int | 0 | none | `51` not sent, whatever `eval` is |
| `homing_trigger_eval` | int | 0 | none | `51` sent with 0 |
| `debug_mode` | boolean | False | | |
| `trigger_current` | int | 500 | none | hardware 1.3 only, sent as 0 |
| `trigger_time` | int | 0 | none | hardware 1.3 only, `a2` not sent |
| `trigger_speed` | int | 10 | none | hardware 1.3 only, sent as 0 |
| `coder_comp_threshold` | int | 1000 | none | |
| `query_cycle` | float | 5.0 | none | raised to 2.0 |

- All are read at load, whatever the others say. None has a minimum. [run, `options`]
- A negative `run_current` or `home_current` raises `OverflowError` at load. A negative or too large `microstep`, `sval` or `eval` raises it in the 6 s timer. In Klipper that ends the session. [run, inferred for Klipper]
- `microstep: 256` is one of those, since the field is one byte.
- A `query_cycle` of 2.0 or under, from the config or the command, prints `Query cycle too short, set to minimum 2.0 seconds` on the console at every poll, for each driver.

## Commands

All are mux commands on `STEPPER` with the section's name, lower case. Values are read with no default and no limits, so a missing or unreadable one gives Klipper's own error. Frames are for address 1.

| Command | Reads | Sends |
|---|---|---|
| `SET_HOMING_STATE` | int `VALUE` | `55 vv` |
| `SET_HOMING_MODE` | int `VALUE` | `56 vv`, hardware 1.3 `a5 vv` |
| `SET_OPERATING_CURRENT` | int `VALUE`, mA | `83 hh ll 00` then `00 83`, hardware 1.3 `a4 hh ll 00` then `00 83` |
| `SET_HOMING_CURRENT` | int `VALUE`, mA | `93 hh ll` |
| `SET_HOMING_TRIGGER_CURRENT` | int `SV`, int `EV` | `51 hh ll ee` |
| `SET_MICROSTEPPING` | int `VALUE` | `84 vv`, hardware 1.3 `a0 vv` |
| `SET_MOTOR_TEMP_PROTECT` | int `VALUE` | `4b vv`, unscaled. Stock's 12 is `fa 01 4b 0c 52` |
| `SET_STALL_TOLERANCE` | int `VALUE` | `89 hh ll` |
| `SET_MINIMUM_PULSE_DUTY` | int `VALUE` | `87` with 0→0, 4→1, 20→2, 40→3 |
| `ENTER_ENFORCE_MODE`, `EXIT_ENFORCE_MODE` | | `82 03`, `82 01` |
| `CLOSE_TLR_ERROR`, `OPEN_TLR_ERROR` | | `88 00`, `88 01` |
| `SET_RESET_MOTOR` | | `41`. Its help says it resets the position error, but it reboots the driver |
| `READ_MOTOR_STATUS`, `READ_MOTOR_VERSION` | | `37`, `40` |
| `READ_MOTOR_TEMP`, `READ_MOTOR_CURRENT` | | `3b`, `00 83` |
| `READ_CODER_ERROR` | | `39` |
| `SET_QUERY_CYCLE` | float `VALUE`, seconds | nothing |
| `COMP_CODER`, `CLEAR_CODER` | | `31`, `92 00` |
| `DEBUG_CL` | string `CMD` | the bytes given, plus the checksum |
| `TEST_READ_DATA` | | the mainboard command `cl_receive`, no driver frame |
| `ENTER_DEBUG_MODE`, `EXIT_DEBUG_MODE` | | nothing |

- Any other `SET_MINIMUM_PULSE_DUTY` value prints `Pulse duty cycle not vaild` and sends 2 anyway. Every value also prints `SET_MINIMUM_PULSE_DUTY x to 4`, before the driver answers. [run, `pulse_duty_accepted` covers -5 to 1000]
- `SET_QUERY_CYCLE` under 1 prints `Query cycle min value is 1.0 seconds` and uses 1.0, which each poll then raises to 2.0. It logs `SET_QUERY_CYCLE x to 3.0 seconds`. The change counts from the next poll, which stays where it was.
- `RESET_MOTOR_POSITION_ERROR` is `cl_interface.so`'s, not this module's. `UPGRADE_MOTOR` and `UPGRADE_MOTOR_V13` are the helper's.
- **Nothing is refused for a driver's state.** Before connect, not ready, silent, `not connect` or after a fault, each command queues its frame, returns at once and prints nothing about it. Klipper's own shutdown handling wasn't modelled. [run, `commands_by_state`]
- **While any driver is upgrading**, no command sends anything to either driver. Only `READ_MOTOR_STATUS` says so, with `Stepping is upgrading`, and `DEBUG_CL` in debug mode with `x is upgrading, ignore DEBUG_CL`. `SET_MINIMUM_PULSE_DUTY` still prints its success line.
- No `READ_*` command prints its result on the console. Results go to `klippy.log`. The one exception is the first version reply.

## Replies

The event argument is the reply's bytes, header and checksum included. Byte 2 is the function, and each reply logs `$0x37` with that function in lower-case hex without padding. Then: [run, `replies`, `statuses`, `versions`, `temperature_bands`]

- **`37`** logs `x Stepper status: 1`. The byte after the function is the status.

| Status | `stepper_state` | Log line, after `⚠️ ` |
|---|---|---|
| 0, 1 | `running`, `idle` | |
| 2 | `overcurrent` | `x stepper overcurrent alarm, please check stepper connection or current settings` |
| 3 | `phase_loss` | `x stepper phase loss alarm, please check stepper connection` |
| 4 | `overvoltage` | `x stepper overvoltage alarm, please check power supply or stepper connection` |
| 5 | `undervoltage` | `x stepper undervoltage alarm, please check power supply or stepper connection` |
| 6 | `out_of_tolerance` | `x stepper out-of-tolerance alarm, please check stepper status or configuration` |
| 7 | `encoder_alarm` | `x encoder alarm, please check encoder connection or status` |
| 8 | `high_temp_alarm` | `x high temp alarm, please check the stepper status or configuration` |
| 9 and up | unchanged | `x stepper unknown status 9, please check the stepper` |

  - 2 to 8 shut Klipper down with `Close loop stepper 'x' reports error state: overcurrent, check the stepper status and reboot the machine`, again at each poll that still shows it. They do so with the version unknown too.
  - 0 and 1 leave the state at `not ready` until the version is known.
- **`40`** needs 4 data bytes, `hh aa bb cc`. The hardware is `h.h` from the two halves of `hh`, and the software `03.01.aa.cc`. `bb` is ignored and `03.01` is fixed. `hh` 0 is taken as `0x10`. A shorter reply prints `Stepper x version data is incomplete`. A changed version prints and logs `Stepper x software version: 03.01.10.15, hardware version: 9.1`. `version_ok` is true for any version. Each version reply calls `cl_interface.register_device_property(addr, …)` for `version` (string), `hd_version` (the byte as an int) and `version_ok` (True).
- **`3b`** logs `Stepper x motor temp value: 40 ` with its trailing space, the first two data bytes as one number, then a band. The bands start at 3104 (60 to 70 °C), 3360, 3552, 3696, 3776 (over 100 °C), 3872 and 3936. It never shuts down.
- **`31`** longer than 8 bytes is compared with the last one, as the repo's observations say. The shutdown is `Stepper x coder value 3000 exceeds threshold 1000, please check the stepper status`. A shorter one prints `Stepper x coder data is incomplete`.
- **Acknowledgements** do nothing more, whether 0, 1 or 2. Only in debug mode do they print, `x 设置工作电流成功` for nonzero and `设置工作电流失败` for 0, for `51 93 83 84 55 87 89 4b`.
- **Other functions** (`39`, `47`, `48`, `f2`, `82` and so on) only log the `$0x` line.
- **Another driver's address** only logs the `$0x` line. `cl_interface.so` sorts replies by address, so this happens only if something sends the event itself.
- **Odd lengths.** A missing checksum or an extra byte is ignored. `fb 01 37 33`, with no status, reads the checksum as status 51. `cl_interface.so` ignores a reply from an unregistered address, and the next frame then waits out the 0.5 s. A reply of 0 or 1 byte raises `IndexError` in `cl_interface.so`, and one of 2 bytes raises it in this module's handler. In Klipper either would be an unhandled exception that ends the session (inferred).
- A reply for another function still frees `cl_interface.so`'s queue for the next frame.

**Missed replies.** Each poll starts a timer of 5 s, or `query_cycle` less 1 s when that's shorter, and a status reply before it runs out clears the count. When it runs out it logs `⚠️ Stepper x status request timeout, no response received`. The fourth in a row prints `⚠️ No response from stepper x, please check the connection or status` and sets `not connect` and `version_ok` False. The version strings stay, and so does `version_ok` True in `cl_interface`'s properties. The one-second polls restart the timer each time, so a driver silent from the start never gets as far as `not connect`. It stays `not ready` with nothing on the console. If only the version is answered, the state flips between `not connect` and `not ready`. Missed replies never shut Klipper down. [run]

**Load on the bus.** One driver that never answers fills the bus with its 0.5 s waits for about 50 s. With both silent, up to 103 frames queue and drain by about 107 s. [run]

## Status

`stepper_name`, `stepper_addr`, `stepper_state`, `stepper_version`, `stepper_hd_version`, `version_ok`, and `upgrade_status`, which is `upgrade_helper.get_upgrade_status(addr)` as it comes (`is_upgrading`, `percentage`, `status`). A new dict is built each time.

`get_status` itself sets the state to `upgrading` while `cl_interface.is_upgrading(addr)` is true. The state then stays there after the transfer until a status reply or `not connect` replaces it. If nobody reads the status during that time, it never changes. [run, `misc`]

| | `stepper_state` | version fields | `upgrade_status` |
|---|---|---|---|
| Command given | `upgrading` | kept | false, 0, `idle` |
| +4.2 s, the command returns | `upgrading` | kept | true, 0 to 98, `in_progress` |
| Sent | `upgrading` | kept | true, 99, `await_motor_status` |
| Status reply | `not ready` | null, null, false | false, 100, `success` |
| Next poll | `idle` | new | false, 100, `success` |
| Loader silent, +24 s | `upgrading`, later `not connect` | kept, then `version_ok` false | false, percentage reached, `timeout` |
| Driver never returns, 60 s after sending | the same | the same | false, 99, `timeout` |

The status stays at `success` or `timeout` until the next transfer. A driver that returns after a timeout reads `idle` again if it's still being polled, and isn't set up again. [run, `upgrade`]

## Around a transfer

1. `UPGRADE_MOTOR` calls `cl_interface.check_version_match(addr, 16)`, or 19 for `_V13`. That reads `hd_version` and `version_ok` from the registered properties. Only `hd_version` 19 fails the first, and only 19 passes the second. Without properties `UPGRADE_MOTOR` passes. [run, `version_gate`]
2. `start_upgrade` marks the address with `cl_interface.mark_upgrading(addr)` and sends silence, silence for 1.3 and enter-boot. 4.2 s later the bus is in upgrade mode. The loader's `C` starts the first packet, or a 5 s timeout does.
3. The poll timer keeps running and sends nothing while `is_any_upgrading()` is true. It doesn't use up the 51 polls.
4. 10 s after the last block the helper sends `37` every 3 s through `send_command`. The reply arrives as the usual event. On a `37` for its own address the module calls `upgrade_helper.get_upgrade_status(addr)`. When its `status` is `await_motor_status`, it logs `x is waiting for motor status, pass status to upgrade helper`, calls `complete_upgrade(addr)` and doesn't look at the status value, so a fault counts as success here. The next poll shuts Klipper down for it.
5. `complete_upgrade` returns None. It calls `cl_interface.clear_upgrade(addr)`, which leaves upgrade mode, calls `upgrade_helper.clear_upgrade(addr)` and sends the end of silence. With no session it raises `KeyError`, so check the status first.
6. The module then sets `not ready`, version None and `version_ok` False, and starts the settings timer again, first after 3 s and then every 3 s until the version is known. `cl_interface`'s properties keep the old version until the next version reply.

On a timeout the helper calls `clear_upgrade` itself and the module isn't told.

`process_rx(addr, data)` was never called in any run. `cl_interface.so` calls `process_rx_char(c)` for each byte in upgrade mode. `is_upgrading(addr)` returns a bool. An unknown address gives `false, 0.0, idle`.

Status replies are acted on during a transfer. A fault on either driver shuts Klipper down, and a version reply changes the version. [run]

## Other firmware

There are two builds in the mirrors, and `cl_interface.so` and `upgrade_motor.so` are the same in all of them.

- `57f0833d…` in Max 4 `01.01.07.01` and `.02`, Plus 5 `01.01.02.01` and `.02`, and Q2 `01.01.03.04`.
- `45722351…` in Max 4 `01.01.06.04` and `.05`, Plus 5 `01.01.01.06` and `.07`, and Smart 5 `01.01.02.01`.

The one difference in any run is after a successful transfer. The earlier build polls again 3 s after it, at 1 s and then every cycle, so the settings go out 6 s after it. With the current one they wait for the next poll, up to a whole `query_cycle` later (9 s after it in the run). A driver whose polling had stopped is also found again by the earlier build. [run, `differences_of_the_earlier_module`]

## Not determined

- When the current build uses its one new string, `' reports overcurrent alarm, check the stepper connection or current settings and reboot the machine`. No run printed it, including overcurrent while homing, running, in enforce or debug mode, and on hardware 1.3.
- The strings `… operating current value match: `, `… homing current value match: `, `… microstepping value match: ` and `… but version not ready, keep NOT READY`. No run printed them.
- What the driver does with the third byte of `83`. `SET_MOTOR_TEMP_PROTECT` 12 is a 120 °C cut-off (`driver-firmware.md`).
- Whether any Max 4 in use has hardware 1.3 drivers, and what such a driver answers to the `47` read the plan relies on. The model answered the known frames for it.
- The loader's own timing and its replies other than `C` and ACK. The transfer here is a model built from the repo's observations.
- Whether X's and Y's `41` going out back to back is why Y often doesn't reboot. It fits, and wasn't tested.
- The module in Max 4 firmware before `01.01.06.04`, which the mirrors don't hold.
- `UPGRADE_MOTOR` with an empty file. Here it was sent as three packets. The repo's observations say it's refused.
