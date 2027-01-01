# Mainboard firmware

The [Smart 5's mainboard](#the-smart-5s-mainboard) is another board with its own image. Everything before that section is about the Max 4's and Plus 5's.

`max4-mcu-valve-oil-v1` changes how the Max 4 mainboard (firmware `02.01.01.12`) passes the closed-loop X and Y drivers' replies to Klipper. QIDI's firmware forwards a reply as soon as it ends only for status (`0x37`) and version (`0x40`). Every other reply, including encoder (`0x31`), position error (`0x39`), temperature (`0x3b`), and the acknowledgement of every setting QIDI sends, waits until the drivers' bus has been silent for 50 ms, so each takes about 70 ms. With the fix, the mainboard knows the length of those replies and forwards each one at its last byte. Replies with any other function code are handled exactly as before, including the 50 ms wait.

| On the test printer, 30 reads per motor | Stock | Fixed |
| --- | --- | --- |
| Status (`0x37`), median | 6.1–6.7 ms | 6.7–7.5 ms |
| Position error (`0x39`), median | 68.8–69.0 ms | 7.7 ms |
| Temperature (`0x3b`), median | 67.8–73.3 ms | 6.9–7.0 ms |
| Encoder (`0x31`), median | 68.0–72.5 ms | 7.8–7.9 ms |
| Position error, back to back | 60.6–62.2 ms each | 7.6–8.9 ms each |

`G28 X Y` took 12.5–12.7 s on stock and 12.8 s with the fix.

The fixed firmware reports its version as `02.01.01.12-valve-oil.1`, which is QIDI's version, the project name, and a revision that goes up with each new mainboard firmware. You can see it in `klippy.log` (`Loaded MCU 'mcu' … (02.01.01.12-valve-oil.1 …`), in Fluidd's system information, and with `./mainboard-firmware.sh status`. The earlier build, `02.01.01.12-vo-clreplies1`, has the same fix; `install` replaces it.

The fix changes four instructions, the version string, and the space the shorter data dictionary frees, which holds the new reply-length table. Nothing else about the mainboard changes.

The manifest's `targets` pin an image for each printer's target QIDI firmware: the fix for Max 4 `01.01.07.02`, and QIDI's stock `02.01.01.12` for Plus 5 `01.01.02.02`. The Plus 5 ships the same mainboard image, but its motors aren't closed-loop, so it keeps QIDI's. No image is pinned for Q2 `01.01.03.04`, so Valve Oil neither reads nor flashes that mainboard, and `./mainboard-firmware.sh` stops on it without touching the board.

The manifest also lists QIDI's `02.01.01.11` (`33375f0d…`), from Max 4 `01.01.06.03` and the first `01.01.06.04` package, as a predecessor: it is admitted as the firmware a mainboard runs, so it can be backed up and replaced, but it is never programmed. The Klipper of later packages looks up a command `02.01.01.11` doesn't have, so a mainboard on it is replaced only once the printer runs the target firmware, with the fix built from QIDI's stock `02.01.01.12`. Until then the installer and the script say `the mainboard will be updated after the QIDI firmware update to 01.01.07.01` and change nothing.

## Commands

Every install and update, including `--yes` installs, automatic updates, and the QIDI firmware update the installer runs, brings the mainboard to its pinned image, as `install` below does, without the `FLASH` prompt. A mainboard already on it is left alone. Restore and rescue run only from the script.

Run these from the unpacked installer folder (`~/valve-oil`) over SSH:

```sh
./mainboard-firmware.sh status    # read-only: the mainboard's firmware
./mainboard-firmware.sh install   # flash the pinned image: the fix on the Max 4, QIDI's on the Plus 5
./mainboard-firmware.sh restore   # put QIDI's stock firmware back
./mainboard-firmware.sh rescue    # recover a mainboard that is stuck in its bootloader
```

`install` and `restore` show the mainboard's firmware and what they will do, then ask you to type `FLASH`. They need an idle, ready printer with every heater target at zero. Klipper and the touchscreen stop for about three minutes, and the printer can't move or heat until they start again. Keep the printer powered on until the script finishes.

The script:

1. Reads the mainboard's bootloader and firmware through Klipper's connection to it, and admits them only if both match a validated build exactly. When they don't match, it reads the mainboard again one word at a time, which is slower, and decides from that read. The one exception is bytes the manifest declares inert for a bootloader build, which that build never reads or runs. For `60be6289…` they are the vectors of the interrupts it has no handler for and the blank flash after its code. For `d180a22c…` it is only the IRQ 24 vector's byte at `0x080000A2`. A bootloader that differs from a validated build only there is admitted as that build, and `report.json` names the build as `bootloader_build`.
2. Saves the read-back under `~/printer_data/.vo_mainboard_firmware_backups/`.
3. Builds the patched image from the mainboard's own stock firmware, flashes it, reads it back, and checks it matches exactly, with the bootloader unchanged. Once the services stop, closing the SSH session or pressing Ctrl-C doesn't stop it.

A mainboard that already has the requested firmware is skipped. A mainboard with the earlier build, or with QIDI's `02.01.01.11`, is reflashed with a new image built from QIDI's stock firmware, taken from the script's earlier backups or `~/update`; without one, `install` stops before changing anything. If the script doesn't recognize the bootloader or firmware, nothing is changed: it saves a read-only capture and points to a shareable `report.json` in it. A new Valve Oil install is refused in that case, and an existing one keeps the mainboard and THR firmware as they are, with a printer warning and `vo_mainboard_firmware.json` in Fluidd's **Logs**. Attach only `report.json` to a [support issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml); the `.bin` files stay private.

## If a flash fails

The mainboard's bootloader is never erased or written. If a transfer stops part way, the bootloader erases the first 4 KiB of the firmware ten seconds later and keeps waiting for a new transfer, also after the printer is turned off and on. The script then leaves Klipper and the touchscreen stopped, keeps `~/printer_data/.vo_mainboard_firmware_pending.json`, and prints the command to run:

```sh
./mainboard-firmware.sh rescue
```

Rescue flashes QIDI's stock firmware from the backup or from `~/update` through the waiting bootloader, verifies it, and starts the services again. If the transfer failed before anything was erased, the old firmware is still running, and rescue resets the mainboard into its bootloader first. If it reports no reply from the bootloader, wait 15 seconds and run it again. Until the pending record is cleared, the installer refuses other operations.

Rescue flashes only with a backup of a validated bootloader. If every backup is from a bootloader the script doesn't recognize, rescue changes nothing. If a pending record exists and the mainboard is still running its firmware, rescue starts Klipper and the touchscreen again and clears the record. Before 26.11.09.1, rescue on such a mainboard stopped the services and then kept saying the firmware was unverified, though the mainboard was never touched.

**Keep the printer powered on while it flashes.** If power is lost during the transfer, the bootloader may start the partly written firmware at the next power-on instead of waiting, because the printer's computer isn't up within the bootloader's 2-second window. No recovery path for that case has been verified.

During a QIDI firmware update, the update stops with only Moonraker running and says to run rescue; rescue can run once the update has stopped. Then run `./install.sh` to finish the update.

[Uninstall](../docs/install.md#uninstall) runs `./mainboard-firmware.sh restore` first. `restore.sh` does not change mainboard firmware. While Valve Oil is installed, the next install, or the next update check with automatic updates on, flashes the pinned image again.

## Checks for developers

The script runs the transfer tool, `scripts/flash_mcu_firmware.py`, with `transfer --firmware <version>`, the printer's target QIDI firmware, so the tool refuses any image other than the one the manifest pins for it or QIDI's stock image.

`scripts/check_mcu_firmware.py` checks the patch against QIDI's stock image. It runs the firmware's own closed-loop reply parser in emulation, comparing stock and patched, and the data dictionary the mainboard serves to Klipper. Install `firmware/check-requirements.txt` first.

```sh
python3 scripts/check_mcu_firmware.py --stock-image QD_MAX4_MCU_02.01.01.12_20260609.bin \
  [--predecessor-image QD_MAX4_MCU_02.01.01.11_20260402.bin] [--bootloader-backup bootloader.bin]
```

`--predecessor-image QD_MAX4_MCU_02.01.01.11_20260402.bin` (repeat it for each predecessor the manifest lists) checks each predecessor's size and hash, that its own data dictionary reports its version, and that the transfer tool admits it as a board's firmware, finds it in a snapshot, and never programs it.

With a captured bootloader of an admitted build, it runs the transfer tool against that bootloader's own code: stock and patched transfers, lost acknowledgements, a resident bootloader, an unacknowledged first packet, and a non-erasing identity probe. For a build with inert bytes, it also checks that the manifest names the capture's own values there. With all of them changed, the tool must admit the bootloader as that build, and the same transfers must run without reading one. A change to any other vector or to the code must be refused. No bootloader binary is shipped in the repository.

## The Smart 5's mainboard

`smart5-mcu-valve-oil-v1` adds a step loss detector and a stall detector to the Smart 5 mainboard's QIDI firmware `02.01.01.110`, and stops it flooding Klipper with a message it should send every 5 seconds. It reports its version as `02.01.01.110-valve-oil.3`.

`02.01.01.110-valve-oil.2` has no stall detector, and `02.01.01.110-valve-oil.1` has only the step loss detector. `install` replaces both, and QIDI's image is made again from any of the three.

### Step loss detector

This mainboard, an i.MX RT1052, switches the X and Y coils itself, so it knows the voltage and current of each.

The detector is [`smart5-mcu/step_loss.c`](smart5-mcu/step_loss.c). It runs after QIDI's control step for each motor, 50,000 times a second. From the voltage the rotor's magnet makes, it follows the rotor's angle and compares it with the commanded steps. Three quarters of an electrical cycle (0.78 mm of belt) apart is counted as a slip. A motor that doesn't turn for a move at all is counted separately, since nothing tells how far it slipped. It needs at least 25 mm/s of belt. It takes about 160 more instructions a motor step, estimated at 3% of the processor.

The counts are at `0x3650`, right after QIDI's code in the processor's fast memory, behind the magic number `0x504c5356` and version 1. Klipper reads them with its stock `debug_read`, and the [step-loss monitor](../docs/tools.md#xy-step-loss-monitor) turns them into slips. With QIDI's stall detector every touch against the frame makes the motor slip one cycle. `G28 X Y` takes six touches, and the X motor turns the same way in all of them, so it ends six cycles off. The monitor leaves homes out.

| On the test printer | Result |
| --- | --- |
| Slips forced on both motors, 85 mm/s of belt and faster | 9 of 9 runs caught |
| Cycles counted, against a home before and after | within 2 in 8 of 9 runs, 4 off in one 5 mm zigzag |
| 1,918 print-like moves in 264 s | no slip counted, and none measured |

In emulation, with a simulated motor, it caught 467 of 500 slips and all 275 of four cycles or more. The ones it missed were at about 45 mm/s of belt and slower.

### Stall detector

X and Y home by their motors' stall. QIDI's detector adds the squares of the two voltages it sets for a motor's coils and takes a sum over `ec`, 13 V² in QIDI's `printer.cfg`, for a stall, once 13 of its 20 µs periods more were over it than not. That sum falls as the motor stops and jumps only once the motor has been thrown back a cycle. So the motor pushes until it slips, and `ec` can't change that. On the test printer a motor on its way reached 10.9 to 13.2, so `ec` can't go lower either.

[`smart5-mcu/stall.c`](smart5-mcu/stall.c) ends a touch once the motor is a set number of steps behind, which the step loss detector knows 50,000 times a second. It looks only while QIDI's detector for that motor is on, and only after 30 ms at a steady speed of at least 25 mm/s. A motor further behind than the limit for 0.5 ms has stalled. It then sets QIDI's own mark for a stall. QIDI's code ends the touch for it as it does for its own detector, so the commands and Klipper's side stay the same. QIDI's detector keeps running, and ends a touch that starts closer to the frame than about 2 mm.

**The image starts with it off.** Klipper (`cuc.py`) sets a limit of 36 steps as it connects, reads it back, and says in `klippy.log` which detector each motor homes with. On any other firmware, or when the write fails, it's QIDI's.

Its words are at `0x3af0`, behind the magic number `0x4c545356` and version 1, for `debug_read` and `debug_write` with order 2:

| Address | Written by | Meaning |
| --- | --- | --- |
| `0x3af8` | host | Wait at a steady speed, in 20 µs ticks. 1,500 to start with, taken as 1,000 to 50,000 |
| `0x3afc` | host | Ticks past the limit that are a stall. 25 to start with, taken as 10 to 500 |
| Y `0x3b00`, X `0x3b40` | host | Limit in steps, 128 a cycle of 0.78 mm. 0 is off. Anything else is taken as 24 to 90 |
| `+0x04` | board | Touches since the mainboard started |
| `+0x08` | board | Float. The furthest behind, in steps, from the end of the wait to the stall |
| `+0x0c` | board | Float. The same, up to 20 to 41 ms before the stall, so without the frame |
| `+0x10` | board | What ended the touch: 0 nothing, 1 QIDI's detector, 2 this one |
| `+0x14`, `+0x18` | board | Float and signed. Steps behind and the step count at the stall |
| `+0x1c` | board | Ticks from the detector going on to the stall |

The results stay until the next touch begins. They're there with the limit at 0 too. `config_cuc_enable` with `status=1` runs both detectors outside of a home, where neither can end a move.

| | Steps behind |
| --- | --- |
| On the test printer, 50 mm/s in the open, 0.45 to 0.5 A | 5 to 17 |
| The same on 0.4 A | 6 to 20 |
| Where a motor pulls hardest | 32 |
| Where it has slipped | 64 |

In emulation, QIDI's own control interrupt, home commands, and stall task drive a simulated motor, belt, and toolhead. With QIDI's detector every touch costs a cycle, as on the printer. Over 26 varied printers, a limit of 24 steps lost none, 28 lost one in 1 of 26 touches, and 32 in 11. **At 36 steps the touch ends sooner but 25 of 26 still lost a cycle**, since the belt pulls the motor back once it's past its hardest pull. So the limit has to come down toward 24 to keep the cycle, as far as the furthest behind on the way allows.

It takes about 20 more instructions for each motor step, and 80 to 90 while a touch is watched.

QIDI's task looked for the mark every 2 ms, and now does every 0.5 ms. At 50 mm/s that places the end of a touch within 0.025 mm instead of 0.1 mm. The number is a constant in `query_cuc` that nothing else reads, and the timer only runs during a touch.

QIDI's firmware never checks Z for a stall, so Z can't home on `cuc_z:virtual_endstop`.

### The `stats` message

Klipper's firmware sends `stats`, how busy the board is, once in 5 seconds. It compares clock ticks as signed 32-bit numbers, and at this board's 600 MHz, 5 seconds is 3,000,000,000 ticks, which is past what they hold. So QIDI's firmware sends `stats` on every pass of its task loop. With the printer idle, the test printer's mainboard sent 847 bytes a second, against 253 from a Plus 5's, and Klipper's two threads for it took about 3.8% of a processor core. The comparison works up to 429 MHz, and every other board Valve Oil flashes runs at 168 MHz or less.

`stats_update` now takes the time since the last message first and compares it unsigned, as Klipper has since its commit `8e107b228`. That changes three instructions, each for one of the same size, and the constant they compare with. `mcu_awake`, `mcu_task_avg`, and `mcu_task_stddev` in Klipper's status then cover 5 seconds, as on every other board, instead of one pass.

### The image

The changes to QIDI's image are a few words in place (the size and address of the fast code that the start-up code copies, the motors' control step, the check in `stats_update`, the time between two looks for a stall, and the data dictionary's address and length) and what follows its end (the fast code again with the detectors behind it, and the data dictionary with the new version). The installer makes the image from QIDI's on the printer, and makes QIDI's again from it by putting the changed words back.

It is flashed as the THR is, with the same tool, record, boot rescue, and fallback to QIDI's image. See [Flashing the boards on a serial port](FLASHING.md). `./mainboard-firmware.sh rescue` finishes an interrupted flash, as a power cycle and `./install.sh` do.

The manifest marks the board `optional`. A Smart 5 whose mainboard bootloader or firmware the release doesn't know keeps it, and nothing else on the printer waits for it.

`scripts/generate_smart5_mcu_manifest.py` compiles the detectors and writes [`smart5-mcu-valve-oil-v1.json`](smart5-mcu-valve-oil-v1.json). It also makes `valve-oil.1` and `valve-oil.2` again from the same sources, checks their hashes, and checks that QIDI's image comes back from each. It needs Docker and the `zopfli` package. The checks need QIDI's image, and the last two a captured bootloader:

```sh
python3 scripts/check_smart5_mcu_firmware.py --stock-image S5_MCU_02.01.01.110_20260918.bin
python3 scripts/build_mcu_firmware.py --stock-image S5_MCU_02.01.01.110_20260918.bin --output patched-mcu.bin
for check in check_thr_flashing check_thr_recovery; do
  python3 scripts/$check.py --manifest smart5-mcu-valve-oil-v1.json --stock-image S5_MCU_02.01.01.110_20260918.bin \
    --patched-image patched-mcu.bin --bootloader-backup bootloader.bin
done
```
