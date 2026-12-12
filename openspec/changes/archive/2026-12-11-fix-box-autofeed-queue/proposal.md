## Why

A third-party rebuild of the Box firmware (`zombu4/qidi-box-firmware`) reports `Move queue overflow` from its Boxes and Box disconnects on a printer with four Boxes. The overflow output itself is real in QIDI's `02.03.01.21` (`move_alloc` sends it and returns with interrupts still masked), but that alone doesn't drop the Box off USB, since the main loop unmasks them on its next pass. What fills the Box's move queue was the open question.

Each Box's auto-feed (QIDI's MCB) queues chunks of up to 128 steps into the bound slot stepper's step queue, the queue Klipper's moves use. The feed state machine moves on by time, not by whether its steps ran:

- A feed starts as soon as the buffer signal says so, without looking at the slot stepper. Behind a step Klipper queued seconds ahead, its chunks wait.
- It ends on its planned time, puts the saved step clock back while its own chunks may still be queued, and with the buffer still pressed the next feed starts at once.

So behind a held step, feeds pile up about 118 move slots a second, and a hold of about 10 s or more renews itself and fills the pool of about 3,460 (emulated from the stock image). Klipper's host frees slots by clock and never learns of the feed's chunks, so it overflows the Box too. A hold comes from a slot move queued ahead, such as the pulls `TIGHTEN_FILAMENT` queues up to about 6 s ahead before it arms auto-feed, or from a slot step clock left off by a re-arm during a feed (`mcb_config_stepper` and `mcb_auto_start` drop a feed without putting the clock back). There is no leak. Every path that takes or returns a move slot is correct, and every end of a feed, aborts included, leaves the queue empty.

## What Changes

- The Box firmware becomes `02.03.01.21-valve-oil.3` (`max4-box-valve-oil-v3`):
  - a feed starts only once the slot stepper is idle (no step count, nothing queued), and ends (clock and direction put back, `MCB_DONE`, motor off) only once its steps have run;
  - `mcb_config_stepper` and `mcb_auto_start` stop a running feed and put the slot's clock and direction back first;
  - `mcb_auto_abort` stops a feed whose steps are all queued (state 3) as it does one still queuing them, instead of leaving auto-feed armed;
  - `move_alloc` and `queue_pwm_out` put the saved interrupt mask back when the pool is empty.
- Before QIDI arms auto-feed, Valve Oil already stops a running feed; it now also lets Klipper's queued moves run first, with the Box told the buffer wants no feed, so a feed can't start behind them. That covers a Box still on QIDI's firmware.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `firmware-artifacts`: the Box image adds the auto-feed fixes, drops `sdio_set_speed` and `sdio_read_data_buffer`, and reports `02.03.01.21-valve-oil.3`.
- `printer-behavior`: QIDI's auto-feed arms wait for Klipper's queued moves.

## Impact

- `firmware/box-rfid/feed.c`, `firmware/box-rfid/rearm.c`, `firmware/max4-box-valve-oil-v3.json` (replaces `max4-box-valve-oil-v2.json`), `scripts/generate_box_firmware_manifest.py`, `scripts/check_box_firmware.py`, and the paths that name the manifest.
- `installer/klipper/extras/box_flow_recovery.py` and its tests.
- `firmware/BOX_FIRMWARE.md`, `docs/firmware.md`, `docs/fixes.md`, `CHANGELOG.md`.
