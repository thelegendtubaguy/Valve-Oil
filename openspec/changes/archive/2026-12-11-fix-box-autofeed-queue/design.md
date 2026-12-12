## Context

The MCB timer (`0x0800b718`) runs auto-feed's states: 1 armed, 2 feeding, 3 feed queued, 5 aborting. State 1 starts a feed when the debounced buffer signal is set, saving the bound stepper's `next_step_time` (`0x20000250`) and direction (`0x2000024c`). State 2 queues a chunk per pass through the `queue_step` handler and moves to state 3 once its planned time has passed and every chunk is queued. State 3 puts the saved clock and direction back, switches the motor off, sends `MCB_DONE`, and returns to state 1. The stepper struct is upstream Klipper's: `count` at `+0x14`, `next_step_time` at `+0x18`, the move queue head at `+0x34`.

New code has to fit in handler bodies no host software calls. The select and transceive caves are full (468 of 472 and 372 of 408 bytes).

## Decisions

**Gate the feed on the stepper, not on time.** State 1 starts a feed only with `count == 0` and an empty queue, and state 3 ends it only then. Otherwise each waits for the next pass. With the stepper idle, a feed sends the same messages at the same clocks as stock. Two `bl`s replace state 1's `cmp r3, #0; beq` and state 3's two loads.

**Stop a feed before re-arming or rebinding.** `mcb_config_stepper` and `mcb_auto_start` call a stop that, with interrupts masked, runs `stepper_abort` on the bound slot (states 2 and 3), puts the saved clock and direction back with QIDI's own `set_last_step_clk` and `set_next_step_dir` handlers (states 2, 3 and 5), switches the motor off, and sets state 0. `mcb_auto_abort` treats state 3 as state 2, so its 10 ms abort path runs and auto-feed ends disarmed, as an abort of a feed still queuing does.

**Unmask on overflow.** `move_alloc`'s empty path calls a helper that keeps the saved mask (in `r2`) across `command_sendf` and restores it. `queue_pwm_out`'s inlined copy jumps to one that restores `r1` before its tail call. The overflow stays an output, not a shutdown, as in QIDI's firmware. With the feed gated it no longer comes from auto-feed.

**Caves.** `rearm.c` takes `fm17550_read_fifo_cb`'s body (`0x08009cb0`, 228 bytes), which command 17's entry no longer points at since `fm17550_transceive` took it. `feed.c` takes `sdio_set_speed` and `sdio_read_data_buffer` (`0x0800bc58`, 168 bytes). The Box has no SD card and its host config none. Their table entries go to `debug_nop` and both commands leave the data dictionary.

**Host: let queued moves run before QIDI's arm.** The arm guard already tells the Box the buffer wants no feed and aborts twice. Between the two it now calls `toolhead.wait_moves()`, so a feed the arm lets start can't queue behind a slot move still queued. QIDI's arms come at Klipper start, the end of a load, print start, a tool change to the loaded slot, and `TIGHTEN_FILAMENT`. Only the last has slot moves queued, and the guard already paused the G-code thread there. A wait of 0.5 s or more is logged.

**Version `valve-oil.3`, manifest `max4-box-valve-oil-v3`.** `valve-oil.2` is superseded. A Box reporting `.2` is read and reflashed.

## Risks

- A feed now waits behind a slot move Klipper queued, where stock fed into it. The buffer is not fed for that long.
- `stepper_abort` in the re-arm stop drops any Klipper moves queued for that slot during the feed, as QIDI's own abort does. Valve Oil's arm guard aborts first, so this applies to other hosts.
- The emulated checks run QIDI's code with a modelled clock and plain-memory peripherals. A hardware pass shows the Box still feeds and reports the new version.
