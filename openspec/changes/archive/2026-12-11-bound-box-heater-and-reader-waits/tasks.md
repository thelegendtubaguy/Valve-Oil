# Tasks

## 1. Box heater limit

- [x] 1.1 `box_heater_refresh`: give every USB Box heater a 5 s limit at `klippy:mcu_identify`. Verify with a unit test that Box heaters get 5 s and other heaters keep theirs.

## 2. Box reader wait

- [x] 2.1 `fm_wait_start` and `fm_wait_check` in `firmware/box-rfid/transceive.c`; the generator points QIDI's wait at them, versions the image `02.03.01.21-valve-oil.2`, and supersedes `valve-oil.1`. Regenerate `firmware/max4-box-valve-oil-v2.json`.
- [x] 2.2 `scripts/check_box_firmware.py`: run QIDI's exchange from the stock and patched images against a modelled reader. Verify the two match while the reader answers, stock keeps waiting on a silent reader, and patched ends with `0x20` after 200 ms, also across the counter's wrap. Run the transfer checks with both admitted bootloaders.

## 3. Board reads

- [x] 3.1 `read_boards`: a board that can't be read (dry run, Klipper not ready) whose last record is current on an image this release no longer pins is unread, not current. Verify with a test that a dry run over a Box recorded current on `valve-oil.1` says it would be read.

## 4. Docs

- [x] 4.1 `firmware/BOX_FIRMWARE.md`, `docs/firmware.md`, `CHANGELOG.md`, and the installer version.

## 5. Checks

- [x] 5.1 `python3 scripts/check_changed.py` passes.
- [x] 5.2 On the Plus 5 with its USB Boxes: install flashes each Box from `valve-oil.1` to `valve-oil.2`; `klippy.log` shows each Box heater's 5 s limit with Valve Oil's Klipper and with QIDI's.
