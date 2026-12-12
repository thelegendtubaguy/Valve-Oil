## Why

Two ways a USB QIDI Box can drop off or shut down get likelier with every Box added.

- Valve Oil's Klipper uses upstream's `MAX_HEAT_TIME` of 3 s, where QIDI's Klipper uses 5 s, and every Box heater inherits it. A Box heater reads its AHT20 from Klipper's main loop, so a main-loop stall stops its updates. `box_heater_refresh` resends every second and was sized for 5 s ("survives stalls of about three seconds"); with 3 s it covers stalls of only about 1.5–2 s, and print start and end stall for over 2 s. The heater's limit then runs out and the Box shuts down (`link-failures.md`).
- QIDI's reader exchange (`0x0800a970`) waits for the FM17550 with no limit of its own (`mcu-firmware.md`, Stall sources). A reader that stops answering mid-exchange holds the Box until its watchdog resets it, which Klipper reports as `Lost communication with MCU`. Valve Oil's `fm17550_select` and `fm17550_transceive` run through that routine, and every Box adds two readers.

A third-party rebuild of the Box firmware (`zombu4/qidi-box-firmware`) lists both faults among its defects. Its other entries are either already fixed in Valve Oil, unreachable on a printer, or left for their own investigation (the move queue).

## What Changes

- Every USB Box heater gets QIDI's 5 s limit on either Klipper, configured with the Box MCU, so the one-second refresh again covers stalls of about three seconds. Other heaters keep their limit.
- The Box firmware becomes `02.03.01.21-valve-oil.2` (`max4-box-valve-oil-v2`). It keeps the shutdown fix and the RFID commands, and bounds QIDI's reader wait at 200 ms: a wait that runs out ends as the reader's own timer timeout does, with error `0x20` and nothing received. Installs and update checks replace `valve-oil.1` with it, as they replace earlier builds.
- A board an install can't read (a dry run, or Klipper not ready) whose last record has it current on the image an earlier release pinned counts as unread, not current. The installer dry run on the Plus 5 said a Box on `valve-oil.1` needed nothing, and an install with Klipper not ready would have recorded it that way and left it on `valve-oil.1`.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `firmware-artifacts`: the Box image adds the bounded reader wait and reports `02.03.01.21-valve-oil.2`.
- `printer-behavior`: Box heaters get a 5 s heater limit on every Klipper.
- `qidi-firmware-updates`: a board recorded current on an earlier pinned image is not current when a run can't read it.

## Impact

- `firmware/box-rfid/transceive.c`, `firmware/max4-box-valve-oil-v2.json` (replaces `max4-box-valve-oil-v1.json`), `scripts/generate_box_firmware_manifest.py`, `scripts/check_box_firmware.py`, and the paths that name the manifest.
- `installer/klipper/extras/box_heater_refresh.py` and its tests.
- `installer/runtime/board_firmware.py` `read_boards` and `installer/tests/firmware/test_box_firmware_flow.py`.
- `firmware/BOX_FIRMWARE.md`, `docs/firmware.md`, `CHANGELOG.md`, and the installer version.
