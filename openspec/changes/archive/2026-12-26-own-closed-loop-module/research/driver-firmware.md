# What the Max 4's X/Y drivers do, from their firmware

Static analysis of driver firmware `03.01.10.15` (SHA-256 `d670e910…`) and `03.01.10.13` (`034712c8…`), 2026-12-24. No printer was touched. Addresses are in `.15` unless marked `.13`.

How each answer was reached:

- **[read]** read from the disassembly.
- **[emulated]** the driver's own code run on Unicorn, on both versions. The flash controller, delays, UART hardware and watchdog were stubbed, so timing is not measured.
- **[log]** from operators' logs (see `field-logs.md`).
- **[guess]** fits the evidence, not proven.

`.13` and `.15` gave the same output for every emulated case here except the status table. Their functions for Q1 to Q3 and Q6 match instruction by instruction apart from register choice and addresses.

## Short version

1. **QIDI's run current is never stored in the driver.** QIDI's `0x83` frame has an extra byte that makes the driver keep the value in RAM only, so it loads its old stored current at every boot, however often the right one was acknowledged. This is the likely reason for #921 and #791. See Q1.
2. `0x55` 2 and `0x56` 2 are safe on an idle driver. They must come before `0x83`, not after.
3. The `0x47` dump holds the homing current and the `0x88` flag, so setup can check four of its values, not two. The driver also answers a read of the `0x51` thresholds.
4. After a reboot the driver reports status 1 for at least 10 s, whatever is wrong, except for a phase loss (3) and, on `.15`, overcurrent (9).
5. `fa 00 50 03` ends silence mode and does nothing else.

## Settings storage

- Three copies [read]. The live values are in RAM at `0x20006878`, a staging copy is at `0x20006908`, and flash holds ten 192-byte slots from `0x0801f800`.
- A setter (`0x801b3d8` for `0x83`) compares the new value with the **live** one. If equal it only acknowledges. If different it copies all live settings to staging (`0x80199dc`), changes one, and commits (`0x801932c`).
- A commit (`0x801942c`) turns the outputs off, writes the next blank slot, erases first when it wraps to slot 0, turns the outputs **on**, then reloads the live values from that slot and compares. On a mismatch it blinks and retries forever.
- Boot (`0x801be48`) looks from slot 9 down, takes the first one that isn't blank, and loads it. If that slot isn't complete it writes factory defaults instead (run 2000 mA, homing 1000 mA, 16 microsteps) and never tries an older slot.

## Q1. Why a driver comes up on 700 mA

### Homing itself saves nothing [emulated]

- `0x55` 1 (`0x801b220`) remembers the live run current in RAM and puts the homing current in its place. If the two are already equal it does nothing.
- `0x55` 2 (`0x801b1e6`) puts the remembered value back, if there is one. It never reads flash.
- `0x56` 1 and 2 (`0x801b328`) set and clear one RAM byte, the detector's arm.
- A boot clears the remembered value, so `0x55` 2 can't repair a run current loaded wrong at boot.

### QIDI's frame doesn't store the run current [emulated]

QIDI's module, and `SET_OPERATING_CURRENT`, send `0x83` with a zero after the current. On `.13` and `.15` the driver acknowledges that with `02`, runs on the value and writes no flash. A driver with 1200 stored was given QIDI's whole setup and rebooted, twice. It ran on 1500 after each setup and loaded 1200 at each boot. Given the 6-byte frame once, it loaded 1500 from then on.

This explains #791 and #921 without the page size below. The right current does get stored as a side effect when another setting that differs is written after it. What stored 700 or 1200 in the first place is still **not determined**. A real driver did store the 6-byte one, see the last section. QIDI's frame followed by a reboot hasn't been tried on one.

### Two other faults could do the same

**A commit saves the live run current, homing or not [emulated].** Any commit while a driver is on homing current stores 700 as its run current. `0x55` 2 then puts 1500 back in RAM only, and a later `0x83` 1500 sees 1500 live and writes nothing. The 700 stays hidden until the next boot.

**A boot can load a slot that later writes never replaced [emulated on an assumption].** The commit erases once, at `0x0801f800`, and expects all ten slots (1920 bytes) to be cleared. No erase call in either image names `0x0801fc00` or any other address in the settings area. If the chip's erase page is 1 KB rather than 2 KB, slots 6 to 9 are never erased again after their first use. New settings go to slots 0 to 4, and boot goes on picking slot 9. With a 1 KB erase the emulated driver acknowledged 1500, read 1500 while running, and loaded 1200 after every reboot. With a 2 KB erase it kept 1500.

The image doesn't say what the page size is. The logs were first read as evidence for the 1 KB case, before QIDI's frame was run:

- **#791 X read 1200 before setup on three starts in a row**, and `0x83` 1500 was acknowledged in between, twice. Nothing in that printer's config is 1200. That's what QIDI's frame does on its own, so it's no evidence for the page size.
- **#921 Y read 700 on both starts where it rebooted.** Its detector counters (`starts`, `fires`) run on without a break between them, so it didn't boot in between, and `0x83` 1500 was acknowledged after the first. X's counters restart at every Klipper start that homed afterwards, so X reboots nearly every time and its stored value is 1500.
- Between those two boots no command that could change a setting came while Y was on homing current. The only other periodic writer is the fault recorder below, and no field log shows a fault.

So 700 in #921 is most likely a one-time event, when a settings write or a stored fault landed during a home, and it has come back at every boot since. What wrote it then is **not determined**.

Confidence is high that a commit during homing current stores it and that acknowledged settings don't survive a reboot on at least #791 and #921. It is high that QIDI's frame is why, and the page size is no longer needed to explain it.

**A test that settles it**, on an affected printer and before any setup write, is to note the run current from `0x47`, set 1500 with the 6-byte frame, reboot the driver and read `0x47` again. A driver with working storage reads 1500. It proves nothing on one that already read 1500.

### Other ways to lose the run current

- **Fault recorder** (`0x8013fd0`) [emulated with status 5]. About 20 s or more after boot, a status other than 0 or 1 is stored in a five-entry history with a commit, homing current included. It skips a status equal to the oldest entry. Undervoltage at power-off can trigger it.
- **`0x57` (`fa 00 57 01 52`)** sets the run current to 0 for 30 ms plus 1 ms for each 10 pulses of position error, on both drivers. A 300-pulse error took 60 ms [emulated]. A `0x55` 1 in that window remembers 0, so `0x55` 2 later does nothing and the driver stays at 700 until a `0x83`. A commit in the window stores 0 [read].
- **Power lost during a commit** leaves an incomplete slot, and the driver boots on factory defaults [emulated].

## Q2. The setup sequence

### Safe on a driver that isn't homing

- `0x56` 2 only clears a RAM byte.
- `0x55` 2 changes nothing after a boot, or when the remembered current equals the live one. If `0x83` changed the run current since the last home, `0x55` 2 brings the **older** value back. A `0x83` after it corrects that, and does write flash [emulated].

### Effects of each frame

| Frame | Unchanged value | Changed value |
| --- | --- | --- |
| `0x55`, `0x56` | RAM only | RAM only |
| `0x51`, `0x93`, `0x88`, `0x83`, `0x84` | acknowledges, nothing else | outputs off, flash write, outputs on, angle taken again from the encoder |

- The angle is re-seeded because the control loop sees the outputs off (`0x8015d6c`, `0x80185e0`) [read].
- **A changed setting ends with the outputs on, even if the motor was disabled** (`0x80194e4`) [emulated]. The next disable from the enable pin turns them off again.
- A setter is refused with data `00` while the driver does its own work, such as calibration (`0x20006b10` not 1). `0x55` and `0x56` aren't. The data byte has to be checked, not only that a reply came.
- **QIDI's `0x83` is the exception.** Its 7-byte frame, `fa 01 83 05 dc 00 5f`, changes RAM only, writes no flash, leaves the outputs alone and replies `02`. The 6-byte `fa 01 83 05 dc 65` behaves as the table says and replies `01` [emulated]. The runs behind the table and Q1's slots used the 6-byte one.

### Order

1. `0x55` 2 first. Any setting that changes before it would save the homing current as the run current.
2. `0x56` 2 next. While armed, the driver's main loop does little but watch for the end stop.
3. `0x83` must follow `0x55` 2. The order of `0x51`, `0x93`, `0x88` and `0x84` around it doesn't matter.

This is sufficient for the running driver. It can't be relied on past the driver's next boot.

## Q3. The dumps and the reads

### `0x47`, 38 bytes (`0x8014bd4`) [read, sample emulated]

Byte numbers count from the `FB`.

| Bytes | Content |
| --- | --- |
| 3 | work mode (`0x82`) in the low half, mode bit 4 in the high half |
| 5–6 | run current in effect, mA |
| 7 | microsteps |
| 8, 9 | `0x85` enable mode, `0x86` direction |
| 10 | `0x87` filter |
| 11 | `0x88` flag, as sent |
| 12, 13, 14 | baud index + 1, address, group address |
| 15–16 | reply mode |
| 17, 18, 19 | settings +18, `0x9E`, `0x8F` |
| 21, 22, 23–24, 25 | QIDI's unused `0x90` homing settings (+44, +46, +48, +50) |
| 27–30, 31, 32 | `0x94` settings (+68, +60, +54) |
| **33–34** | **homing current, mA** |
| 35–36 | `0x89` following-error threshold |
| 4, 20, 26 | always `ff` |
| 37 | sum |

It has no `0x51` thresholds and no homing state. A driver left on homing current shows as run current equal to homing current. The request must be 4 bytes, or the reply is 5 bytes with `ff`.

### `0x48`, 24 bytes (`0x8014d68`) [read]

3 work state, 4 enabled by the pin (not whether the outputs are on), 5 following-error stall, 6 the value `0x34` returns, 7–12 relative encoder, 13–14 speed, 15–18 pulses, 19–22 position error, 23 sum. No settings.

### Single reads (`0x80188ec`) [emulated]

| Request | Reply (address 3) |
| --- | --- |
| `00 93` | `fb 03 93 02 bc 4f`, homing current, 6 bytes |
| `00 51` | `fb 03 51 01 90 04 e4`, thresholds, 7 bytes |
| `00 88` | `fb 03 88 00 86`, flag as sent, 5 bytes |
| `00 83` | `fb 03 83 05 dc 62`, run current, 6 bytes |
| `00 84` | `fb 03 84 20 a2`, 5 bytes |
| `00 55`, `00 56` | `ff ff`, not supported |
| `F2` | armed, starts, fires, completions |
| `4A` | five stored fault codes, `ff` when empty. After a boot they come from the loaded slot, so they can be old |

- **Valve Oil's mainboard firmware cuts the longer ones short.** Its reply-length table goes by function code and lists `0x83`, `0x93`, `0x51` and `0x89` as 5 bytes, the length of an acknowledgement. A read of those is longer. That can explain why `00 83` got no usable reply on the test printer. It doesn't explain `00 84`, which is 5 bytes. The driver answers both, so the reason for `00 84` is **not determined**.
- `0x47`, `0x48` and `0x4A` aren't in that table, so they arrive after the 50 ms wait.
- `00 51` and `00 93` haven't been tried on a printer.

## Q4. Status codes from `0x37` (`0x8013690`)

| Status | Meaning | Outputs | Latched, and what clears it |
| --- | --- | --- | --- |
| 2 | overcurrent. On `.15` only after a trip at standstill, see the follow-up | off, but see the follow-up for `.13` | yes. Motor disable |
| 3 | phase loss, found in the boot check | off | yes. Motor disable or reboot |
| 4 | overvoltage, above about 36 V averaged over 0.8 s | on | no. Clears under about 34 V |
| 4 | overvoltage, hardware watchdog (`0x8005b18`) | off | yes. Motor disable |
| 5 | undervoltage, under about 15 V | on | no. Clears by itself |
| 5 | undervoltage, hardware watchdog | off | yes. Motor disable |
| 6 | position error over the `0x89` threshold (`0x801646e`) | off | yes. Motor disable or `0x3D` |
| 7 | start-up angle search failed 15 times (`0x801602a`) | off | yes. Motor disable |
| 8 | over-temperature (`0x801798c`) | held off | yes. **Only a reboot** |
| 9 | `.15`: overcurrent. `.13`: current sensors not calibrated, never shown in practice | `.15`: held off, except when 9 is already the first stored fault | `.15`: the status can clear after a motor disable, the hold **only by a reboot** |
| 10 | `.15`: current sensors not calibrated, never shown in practice | not turned off, but the motor isn't driven | clears when calibration passes |

- The meaning of 7 is a [guess] from the code around it. The voltages come from the firmware's own scaling and assume it reads 24.0 V at its reference point. The rest is [read], and the state-to-status table is [emulated].
- **Status 6 can't appear with QIDI's settings.** The check runs only when `0x88` was sent as 1, and QIDI sends 0. A driver on factory defaults has it on.
- **On `.15`, overcurrent is 9 first** (`0x8006418`), and turns into 2 within about 0.1 s if the motor stood still before the trip. QIDI's module stops Klipper on 2 to 8 only, so a trip while moving leaves the motor dead and Klipper running. The driver also sends `fb addr 35 01 sum` on its own when it trips.
- After 8 or 9 is recorded, the driver holds its outputs off in a loop (`0x80140b4`) that only `0x41`, a firmware transfer or a power cycle leaves. See "Follow-up: held off after a fault" for what it reads then.
- **Faults are hidden after a boot.** Until the driver counts itself ready, every status reads 1 except 3 and, on `.15`, 9. Ready takes at least 100 passes of a 100 ms loop, so 10 s or more, and a motor at rest (`0x80140f8`).
- A normal start shows only 0 and 1. Calibration happens before ready, so 10 is hidden as 1. The 584,179 field status lines are all 0 or 1 [log].

## Q5. Reboot timing

- `0x41` (`0x801b006`) needs exactly 4 bytes. It's acknowledged at once and sets a flag. The main loop acts on it at its next pass, up to about 100 ms later, waits briefly, turns the outputs off and resets (`0x8011f58`, `0x8014ef0`) [read].
- During that wait the driver still answers. From the reset until the application opens its receiver (`0x801457e`), the last step of its start, it drops everything. The application's own start has only short waits, a few ms in all [read].
- The loader runs first, and it isn't in the image, so the total is **not determined**. The logs bound it. #921 and #791 answered reads 3 s after the `0x41` acknowledgement.
- Why Y misses its `0x41` is a [guess]. Both share one RS485 pair. At Klipper's connect the two frames go out back to back, so Y's can collide with X's acknowledgement, and the driver drops a damaged frame silently. Sent 0.2 s apart, Y's arrives while X is resetting, when nothing holds X's transmitter pin. Rebooting Y first and waiting several seconds worked in the observations.
- A frame count of acknowledgements doesn't show who rebooted. In #921, X rebooted on starts that logged none. The `F2` counters do, since they restart.

## Q6. Silence mode

- A silent driver drops everything addressed to it except function `0x50`, in frames under 12 bytes (`0x800c29c`) [emulated].
- It ends with a reboot, a power cycle, or **`fa 00 50 03 4d`** (`0x801b0e8`). Per driver that's `fa 01 50 03 4e` and `fa 03 50 03 50`, acknowledged with `01` [emulated].
- Sending it to a driver that isn't silent clears a byte that is already clear. It touches no setting, output or flash, so it's safe at every start, on both versions.
- It's refused with `00` while the driver does its own work, and silence then stays.
- It must never go out as `50 01`, which enters the loader, or `50 02`, which silences. A one-bit error can't pass, because the sum wouldn't match.
- It doesn't help a driver sitting in its loader after an interrupted transfer. The application isn't running there.


## Not determined

- The chip's flash page size, and so the proof for Q1.
- What stored 700 in #921 and where 1200 in #791 and #799 came from.
- Why `00 84` got no reply on the test printer.
- The loader's time after a reset.
- How long a real flash write or erase takes.


## Follow-up: held off after a fault

The emulation ran the driver's own trip handler, enable handler, control loop, fault recorder and command handler, with interrupts given a turn at each delay. The slow copy of the state, which another task updates about every 300 ms, was made by hand, and so were the sensor values. No real driver has been seen in this state.

### Is it real

| Version, fault | Held off until a reboot | `0x37` at Klipper's connect, motor disabled |
| --- | --- | --- |
| both, 8 over-temperature | yes | **8**. Nothing but a reboot clears it |
| `.15`, overcurrent | yes, if 9 isn't already the first stored fault | **1**, like a healthy driver |
| `.15`, overcurrent, 9 already first in the stored faults | no. The motor works again after a disable and enable | **9** until a reboot |
| `.13`, overcurrent (2) | no. A disable clears it and an enable works | 1, and the driver is fine |
| both, 3 to 7 | no | 1 once cleared |

All rows are [emulated] except the last, which is [read] (`0x8013fd0`, `.13` `0x8013f48`).

- So **the hidden case is real, and only for an overcurrent on `.15`.** The disable clears the state byte, the state goes to "at rest" though the outputs are off, and the loop then clears the overcurrent flag (`0x8011a1c`).
- The skip in row 3 comes from the recorder. It returns early when the status equals the first stored fault (`0x801401c`), before it reaches the loop. The first fault a driver ever stores lands there, so a driver whose first was an overcurrent is only held off that once.
- Status after a trip on `.15` [emulated]: if the motor was moving, 9 until it's disabled and at rest, then 1 after up to about 0.3 s. If it stood still, 9 for up to about 0.1 s, then 2 until it's disabled, then 1. A poll must treat 2 and 9 alike.
- In the loop the driver **answers every command**, because commands run in a timer interrupt (`0x800f7ca`), and **accepts settings**, writing changed ones to flash [emulated]. It goes on counting encoder position, and step pulses while enabled, since both happen in interrupts [read].
- A changed setting, or an enable, turns the outputs on until the loop's next pass, up to about 20 ms [emulated].
- On `.13` storing an overcurrent turns the outputs back **on**, because every settings write ends that way. The status still reads 2 [emulated]. Storing 2 to 7 on `.15` uses the same write [read].

### What tells the host

**No passive read does, for the hidden case.** `run11.py` compared 23 reads between a healthy driver and a held-off one, disabled and enabled. Only `0x4A` differed, apart from leftover buffer bytes in `0xF0` [emulated].

| Read | Held off after an overcurrent, once disabled |
| --- | --- |
| `0x37` | 1 |
| `0x48` | same. Byte 3 is 1. Byte 4 follows the enable pin, not the outputs, and was already 1 in both |
| `0x34`, `0x47` | same |
| `0xF9` | same. Its first counter is the control interrupt, which keeps running. Nothing in the image writes the other three [read] |
| `0xF2` | same, until the driver is armed |
| `0x4A` | holds a 9, but it's loaded from flash at each boot, so an old 9 looks the same. **It can't be told apart** |
| `0x38`, not used by QIDI | same. For 8 its byte 12 is 1. Bytes: 3 state, 4 undervoltage, 5 ready, 6–7 bus voltage, 8–11 temperature readings, 12 over-temperature |

A run on the emulator changed each byte of RAM the main loop writes, one at a time, and compared the replies of the read commands. Apart from settings and stored faults, only `0x38` byte 4 depended on it.

**One active check does [emulated].** `0x56` 1 is accepted in the interrupt, but the detector is started by the main loop (`0x8013bf0`), which is what the loop has stopped. `starts` in `0xF2` therefore goes up by 1 on a healthy driver and not on a held-off one.

| Driver, motor disabled | `F2` before | `0x56` 1, then `F2` | after `0x56` 2 |
| --- | --- | --- | --- |
| healthy, `.13` and `.15` | `00 00` | `01 01` | `00 01` |
| held off, 8 or 9 | `00 01` | `01 01` | `00 01` |

The two bytes are armed and `starts`. On a real driver `starts` is already 1 after a boot. The rise on a healthy one matches the printer observation of 2026-11-25, `00 01` to `01 02` within 0.4 s.

How to run it:

1. `0x37` first. 8 and 9 already mean a reboot and need no check.
2. `0x56` 2, then `0xF2`. It must read armed 0. Note `starts`.
3. `0x56` 1, then `0xF2` until `starts` is one higher (modulo 256), for up to 0.6 s, the homing guard's limit. The main loop sleeps 100 ms a pass, so a healthy driver takes about that.
4. **Always `0x56` 2 at the end.**
5. If `starts` didn't rise, `0x41`, wait for the driver, set it up, and check once more.

- It writes no flash and moves nothing. It works with the motor disabled or enabled. Pushing the toolhead by hand meanwhile can make the detector fire, which pulses the end-stop line and nothing else, so it must not run during a home.
- **A held-off driver can't pass it.** Only a boot restarts the count, and a boot also ends the hold. A healthy driver could fail it only if its main loop is busy for over 0.6 s. That costs one needless reboot, so the error is on the safe side.
- Only `.15` needs it, which is also the only version the homing guard reads `0xF2` on.
- **The homing guard catches this state only on the axis it's homing.** Its arm step waits for the same rise and stops the home before X or Y moves ("its detector didn't start"). A held-off X driver still acknowledges Y's arm, and the Max 4 homes Y first. With the guard off nothing catches it. Its message blames the cables, and homing again can't help until the driver is rebooted.

### `0x41` right after the fault

It would work, but isn't the better choice.

- The driver acknowledges at once from the interrupt and resets from the loop [emulated]. The time is at most the loop's 20 ms delay plus a short busy wait of a few ms [read]. If the loop hasn't been entered yet, or on `.13` after anything but 8, it's one main-loop pass, about 100 ms, plus any flash write in progress.
- Once the acknowledgement is back the driver needs nothing more from the mainboard, so a shutdown can follow directly. Without waiting for it the frame may still be queued.
- **Against it:** the motor is still enabled at that moment, so the driver restarts into whatever tripped it. After an 8 it's worse. The temperature isn't checked until the driver is ready, 10 s or more after a boot (`0x801798c`), and the reboot wipes the 8.
- It's one frame, and Y is known to miss `0x41`. A trip the poll never saw isn't covered either, such as one cleared by a motor disable between two polls.

### The unsolicited `fb addr 35 01 sum`

- Sent from the comparator interrupt (`0x8006418`) in the moment of the trip, on `.15` only. `.13` sends nothing [emulated].
- **Once per trip**, and not again while the overcurrent flag is set. The flag clears in the loop after a disable or at standstill, so a lasting short sends one more each time the motor is enabled [emulated].
- **It can collide.** Nothing checks whether the bus is in use (`0x801bd24`), and silence mode doesn't stop it [read]. It can overlap a host frame or the other driver's reply, which costs that exchange.
- It can also spoil or lose itself. The interrupt outranks the command handler and the transmitter (`0x800e53c`) and uses the same reply buffer, so a reply being built can come out damaged. If the driver is already sending, the frame is dropped [read].
- So it's a hint and never proof. The host should ignore a `0x35` it didn't expect or poll `0x37` at once, and not wait for one.

### Status 10 on `.15`, 9 on `.13`

- **`0x37` never shows them in practice.** The calibration runs only during the start, before the driver is ready, and until then they read 1 [emulated].
- **A calibration that keeps failing never ends.** The driver samples again and again, never gets ready, and never drives the motor, while `0x37` reads 1 [emulated]. The code doesn't turn the output stage off for this.
- It clears by itself at the first good sample. A disable stops the sampling, and the next enable starts it again [emulated]. A reboot does the same, so it helps only if the cause is gone.
- `0x38` shows it with the motor enabled, as state 8, 9 or 10 in byte 3 with ready 0 in byte 5. **Ready 0 alone proves nothing at connect.** A healthy driver booted with its motor disabled may stay unready until the first enable [guess].
- The `F2` check doesn't catch this one, since the main loop runs. A home does, because the motor doesn't move.

### Recommendation

On `.15`, run the `F2` check above at connect after `0x55` 2 and `0x56` 2, and send `0x41` to a driver that fails it or reads 8 or 9. On `.13`, a status of 8 is enough to go by. On a fault, shut Klipper down at once and leave the reboot to the next connect, where the motors are off.

Before relying on it, run the check once on a healthy test printer with the motors disabled, since the failing side can't be tested without a real trip.

## Follow-up: temperatures and stored faults

Run on `.15`'s code in the emulator, 2026-12-24. The readings were set by hand. The first real `0x3B` and `0x4A` replies are below. No real driver has been asked for `0x38`.

### Temperature

- `0x3B` returns two data bytes, the average of the last four readings of one ADC input [emulated]. 1500 comes back as `05 dc`, the same with the motor enabled and disabled.
- **It's a thermistor.** The firmware has a table of 3104, 3360, 3552, 3696, 3776, 3872 and 3936 at `0x0801f648`, and QIDI's module names the same numbers 60, 70, 80, 90, 100, 110 and 120 °C. They fit a thermistor above a fixed resistor on a 12-bit reading.
- `0x4B` picks the table entry where the driver turns itself off, from 6 to 12, as tens of degrees [emulated]. In steps of 16, 6 tripped at 3112, 9 at 3704 and 12 at 3944. A changed value is written to flash like the other settings.
- The reading and the check start only after 100 passes of a 100 ms loop, and once the driver is ready. Until then `0x3B` reads 0 [read].
- A fit with beta 4400 and 1.52 times the fixed resistor at 25 °C is within 2.6 °C of every entry. Beta 4100 to 4300 with 1.22 to 1.42 is within 3.3 °C. They put 25 °C between 1628 and 1845, so room temperature is uncertain by about 6 °C until a real reading is compared.
- Where the thermistor sits is **not determined**. QIDI calls it the motor's temperature. The driver board is on the back of the motor.

**On the project's Max 4**, 2026-12-24 04:41, right after a 15-minute PETG print with the motors already off, three reads 4 s apart gave X 2703, 2702, 2700 and Y 2800, 2798, 2798. That's about 49 °C and 51 °C on the fitted curve, and up to 5 °C lower on the others. The mainboard's sensor read 24 °C and the chamber 27 °C. The readings are steady to a count or two, and a count is about 0.02 °C.

### Stored faults

`0x4A` returns the low byte of five stored codes, the same codes as `0x37`, and `ff` for an empty place.

- A fault goes in the first empty place. With all five full it goes in the first place, over what was there [emulated].
- The recorder compares a fault with the first place only, so a fault that lasts fills one more place at each pass until the first place holds it. From a list of one 5, a lasting 4 gave `04 04 04 04 04` within seven passes [emulated].
- So five equal codes can be one event, and the order says little.

**On the project's Max 4**, 2026-12-24 04:42, through a temporary read-only module, twice with the same answer:

| Driver | Reply | Stored |
| --- | --- | --- |
| X | `fb 01 4a 05 ff ff ff ff 47` | undervoltage in the first place, four empty |
| Y | `fb 03 4a 05 ff ff ff ff 49` | the same |

- That's what switching the printer off would leave, though what caused it isn't recorded. With 5 in the first place, later undervoltages aren't stored again.
- Any other fault would have taken a second place, so this printer's drivers have no overcurrent stored.

## Follow-up: when a driver turns its motor

The driver's own code was run against a simulated motor, encoder and flash, on both versions. Friction, inertia and flash times are assumed. A full step is 0.195 mm of belt.

- **At a boot**, also after `0x41`, the driver puts run current on one fixed angle for about 0.3 s, whatever its enable pin says. The rotor snaps to it, by at most two full steps, 0.39 mm [emulated]. Work modes 2, 3 and 5 sweep further, and QIDI uses mode 1.
- **A stored change** with the motor disabled doesn't turn the rotor, also after the toolhead was pushed by up to 37 mm. With the outputs off, the driver copies the encoder's position into its target. An enable from the pin does the same [emulated].
- **It leaves the outputs on.** The pin works on edges, so only an enable followed by a disable, or a reboot, turns them off [emulated].
- **With the motor enabled**, torque is gone for a few ms, and for longer on the one write in ten that erases a page [guess for the times].
- A blocked rotor at boot leaves the angle wrong by up to two full steps, which it turns by once it's free [emulated].

## Follow-up: storing the run current on a real driver

On the project's Max 4, 2026-12-24, Y driver on `03.01.10.15`, motor off, with QIDI's `cl_interface.so`.

- `fa 03 83 05 78` with its checksum was answered `fb 03 83 01 82`, and `0x47` read 1400. `0x41` was answered `fb 03 41 01 40`, and 5 s later `0x47` still read 1400.
- The same with 1500 read 1500 after its reboot.
- 5 s after each reboot, the detector's `starts` rose 0.09 and 0.11 s after `0x56` 1. So a driver needn't be ready, which takes 10 s, for the held-off test to pass.
- X wasn't tried. Nothing measured whether the rotor turned.
