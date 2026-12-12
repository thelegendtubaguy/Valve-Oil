# Tasks

## 1. Box firmware

- [x] 1.1 `firmware/box-rfid/feed.c`: the state 1 and state 3 gates, the stepper check, `mcb_auto_abort`'s state 3, and `move_alloc`'s overflow. `firmware/box-rfid/rearm.c`: the feed stop, the `mcb_config_stepper` and `mcb_auto_start` hooks, and `queue_pwm_out`'s overflow.
- [x] 1.2 The generator places them in the read-FIFO and sdio bodies, points the seven sites at them, sends the sdio commands to `debug_nop`, drops them from the dictionary, versions the image `02.03.01.21-valve-oil.3`, and supersedes `valve-oil.2`. Regenerate `firmware/max4-box-valve-oil-v3.json`.
- [x] 1.3 `scripts/check_box_firmware.py`: run auto-feed from both images in emulation. Verify a feed with the stepper idle is identical, stock piles up behind a 5 s and a 10 s held step and patched doesn't, a re-arm during a feed puts the clock back, an abort in state 3 disarms, and both overflow paths keep the interrupt mask. Verify the check fails with the stock image as patched.

## 2. Host

- [x] 2.1 `box_flow_recovery`: wait for Klipper's queued moves between telling the Box the buffer wants no feed and the aborts, before QIDI's arm; log a wait of 0.5 s or more. Verify with a unit test.

## 3. Docs

- [x] 3.1 `firmware/BOX_FIRMWARE.md`, `docs/firmware.md`, `docs/fixes.md`, `CHANGELOG.md`.

## 4. Checks

- [x] 4.1 `python3 scripts/check_changed.py` passes.
- [x] 4.2 On the Plus 5 with its USB Box: install flashes Box 1 from `valve-oil.2` to `valve-oil.3`, and Klipper reports it and starts with the Box ready.
