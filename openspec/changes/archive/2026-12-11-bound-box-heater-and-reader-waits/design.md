## Context

`box_heater_refresh` already wraps each Box heater's `set_pwm` to resend every second and sets the Box heaters' PWM cycle time at `klippy:mcu_identify`, before Klippy sends the Box MCUs their configuration. The heater's MCU limit is part of that same configuration (`config_digital_out ... max_duration`).

The Box firmware is QIDI's `02.03.01.21` image with hash-locked patches from `scripts/generate_box_firmware_manifest.py`. New code lives in the bodies of QIDI debug handlers no QIDI software calls. The transceive body has 98 spare bytes.

## Decisions

**Box heater limit: QIDI's 5 s, set by `box_heater_refresh` at `klippy:mcu_identify`.** It goes through the pin's `setup_max_duration`, so it reaches the Box MCU's configuration on both Klippers and is a no-op on QIDI's, which already uses 5 s. 5 s is the limit the Box shipped with, so heater safety is no weaker than stock. Changing `MAX_HEAT_TIME` in Valve Oil's Klipper would also change the bed, chamber and extruder. The refresh's own resend stays at 1 s.

**Reader wait: bounded in QIDI's routine, not in our handlers.** Our handlers call QIDI's anticollision and select helpers, which call the same routine, so only a bound inside it covers every exchange. Two instructions call helpers compiled with `transceive.c`:

- `0x0800aa2e`, `mov.w fp, #0` before the wait, becomes `bl fm_wait_start`, which does that and stores `DWT->CYCCNT` in the frame's unused word at `sp+8`.
- `0x0800aa58`, the wait's `ldrb.w r4, [sp, #0xc]` of ComIrqReg, becomes `bl fm_wait_check`, which does that load and, once 200 ms have passed, sets `r7` to `0x20` and branches to QIDI's timeout ending at `0x0800ab32`.

The helpers run on QIDI's frame (`bl` leaves `sp` alone) and change only `r2`, `r3` and the flags, which QIDI's code overwrites on every path after both sites before reading them. The ending at `0x0800ab32` needs only `r5` and `r7`; the received bit count was zeroed at entry. The cycle counter is the one Klipper's timer uses; stock init enables it.

**200 ms.** The host asks for at most 10 reader-timer units (about 10 ms, `WRITE_TIMEOUT`), and `fm17550_transceive` accepts up to 255. The watchdog is 512 ms nominal (prescaler /4, reload `0xfff`) and about 350 ms at the LSI's fastest. 200 ms is 20 times the longest exchange the host asks for and below the watchdog's shortest period. An exchange that asks for more than 200 ms ends at 200 ms.

**Version `valve-oil.2`, manifest `max4-box-valve-oil-v2`.** `valve-oil.1` becomes a superseded build, so installs and update checks rebuild the image from QIDI's stock image as they did for earlier builds.

## Risks

- The bound ends an exchange the reader would still have finished after 200 ms; no host exchange asks for that.
- The heater limit is longer on Valve Oil's Klipper than it is today. It is QIDI's own value for these heaters.
