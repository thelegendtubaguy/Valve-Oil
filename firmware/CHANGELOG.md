# THR firmware changelog

## open-valve-oil.8

- The accelerometer is read over the chip's own SPI1, which its pins are already wired to, instead of by switching the pins one at a time. The bytes are the same, and reading it takes much less of the THR's processor time. Klipper's commands and `printer.cfg` don't change.
- At power-on and after every reset, the chip goes from QIDI's bootloader's 120 MHz to 72 MHz in steps, and waits for each clock to take over before it turns the old one off, as GigaDevice's application note AN250 asks. Before, it went to 8 MHz at once and turned the PLL off without waiting.
- The stack is 1,024 bytes instead of 512, and interrupts no longer save the FPU's registers after the two bootloaders that use it. The move queue is 32 moves shorter.
- The chip's own temperature is sampled for 53 µs instead of 9 µs. The chip needs 17.
- After Klipper clears a shutdown without resetting the THR, Z homing starts reading the load cell again. Klipper has no path that does this today.
- Three later upstream scheduler changes let other work run sooner while many timers are due (`ea546c789`, `3a700a5f6`, and `a6a6b21e4`).

## open-valve-oil.7

- `record_cs1237 oid=%c enable=%c` sends every load cell reading, 1,280 a second, with the board clock it was found at. It is off until something asks for it, and homing, probing, and the other load cell commands work the same while it is on.

## open-valve-oil.6

- Load cell queries are answered before the THR acknowledges them, as on QIDI's image. Klipper sent every zero and configuration again, and some readings, because the reply came after the acknowledgement. Each repeat took about 10 ms and left a `got {...}` warning in `klippy.log`. A query now waits up to 12 ms for the chip, and a reply that takes longer comes later as before.
- Contact, or a failed load cell, that comes before the homing move's `trsync_start` reaches the THR stops the move as soon as it does. Before, it was lost and the move went on without the load cell.
- A single reading of a load cell at the chip's limit returns the limit. Before, it returned an older reading after 150 ms, or shut the THR down with `CS1237 timeout`.
- Replies no longer get lost when more than 32 bytes wait for the serial port, as while the accelerometer streams.
- A late move no longer shuts the THR down with `Stepper too far in past` when the extruder steps on one edge.
- The image is 27.6 KB instead of 30.8 KB. It has no character displays, LDC1612, or ADS1220, which QIDI's image doesn't have either, and `klipper.patch` changes Klipper's code directly instead of behind a build option.

## open-valve-oil.5

- Z homing stops on contact, and when the load cell stops giving usable readings, however long the move has run. From 29.8 s to 59.7 s into a move, `open-valve-oil.4` ignored both. The first touch on the Max 4 and Plus 5 takes that long from about 240 mm of travel, and the bed was driven into the nozzle.

## open-valve-oil.4

- Each sample of an analog pin is the middle one of three conversions, because spikes shorter than 1 µs reach about 0.6% of conversions of the Smart 5's hotend thermistor. A reading takes 0.3 ms longer. The chip's own temperature, the only analog input the other printers use, is read as before.

## open-valve-oil.2

- The THR runs an image built from Klipper's source instead of a patched QIDI image, the same on every printer. The sources are in [`thr-open/`](thr-open/README.md).
- Z homing and probing stop when the load cell gives no usable reading for 10 ms, reads its limit, or loses its configuration.
- A load cell reading that ran into the chip's next update is dropped and taken again.
- An event that is late when it reaches the THR runs and is reported, at most once a second.
- The FIFO fix and the 150 ms limit on waits for the CS1237 are those of the patched images.
- The installer moves a THR from QIDI's image or any earlier Valve Oil image to this one. The patched images below are no longer built.

## open-valve-oil.1

- The first open image, on test printers only. Its single load cell readings could be spoiled.

## max4-thr-valve-oil-v2

- QIDI's waits for the CS1237 load cell's data-ready signal stop after 150 ms. The THR then shuts down with the new reason `CS1237 timeout`, which Klipper reports, instead of hanging until its watchdog resets it. A CS1237 that answers within the limit gives the same results as on QIDI's firmware.
- The CS1237 homing trigger calls `trsync_do_trigger` with interrupts masked, as QIDI's Smart 5 THR `02.02.01.09` does, so a timer can't run partway through it.
- The THR reports `02.02.01.08-valve-oil.2`. The data dictionary adds the `CS1237 timeout` string and is otherwise unchanged. The FIFO fix is unchanged.
- The installer updates a THR with `max4-thr-valve-oil-v1` from QIDI's stock THR image, and `./thr-firmware.sh restore` puts QIDI's image back from either build.

## smart5-thr-valve-oil-v2

- The same CS1237 wait limit as `max4-thr-valve-oil-v2`. QIDI's `02.02.01.09` already masks interrupts around the homing trigger.
- The THR reports `02.02.01.09-valve-oil.2`. The FIFO fix is unchanged, and the installer updates a THR with `smart5-thr-valve-oil-v1`.

## max4-thr-valve-oil-v1

- The THR reports its version as `02.02.01.08-valve-oil.1`, which is QIDI's version, the project name, and a revision that goes up with each new THR firmware. The data dictionary is recompressed with the new version into its own space, with matching `identify` length constants; it is otherwise identical. The FIFO fix is unchanged.
- The installer updates a THR with `max4-thr-lis2dw-fifo-v1` from QIDI's stock THR image in the THR firmware backups or `~/update`, and falls back to that stock image on a failed transfer.

## max4-thr-lis2dw-fifo-v1

- Corrected the inverted LIS2DW FIFO-empty decision in the Max 4 THR `02.02.01.08` image from QIDI firmware `01.01.07.01`, retaining scheduler wake behavior and changing only five image bytes.
- Added hash-locked generation of a separately named full firmware ZIP and standalone THR image, with checksums and provenance. Other component payloads, the firmware manifest, and vendor version identities are unchanged.
- Added restricted THR-only snapshot, non-erasing probe, confirmed transfer, and readback verification commands with known-image admission, service-ownership checks, preserved stock recovery artifacts, and bounded offline transfer checks. An ambiguous first-data-packet acknowledgement stops the transfer instead of repeating a non-idempotent write. Physical recovery entry must be verified before erasing firmware.
