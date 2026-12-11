## Context

See proposal.md for why. The Box manifest (`firmware/max4-box-valve-oil-v5.json`) holds hash-locked byte patches against QIDI's `02.03.01.21` (`dcf6bb19…`, 39,392 B), and the installer builds the Valve Oil image from a verified copy of that stock image. It finds that copy in the Box's own readback, in earlier Box backups, or in `~/update`. A Q2 has none of these. Its Boxes run `02.03.01.13` (`c09aa5e0…`, 33,776 B) and its update folder carries `QD_Q2_BOX_02.03.01.13_20251127.bin`. `validate_board_targets` requires a pinned printer's package to carry the stock version, and `TARGETS` in `scripts/generate_box_firmware_manifest.py` doesn't name the Q2, so `board_manifest_path` returns nothing for it and every Box path treats the Q2's Boxes as unmanaged.

Offline comparison (2026-12-11, QIDI's two images and the Q2 `01.01.03.04` package) found the following.

- The data dictionaries' `config` sections are identical (MCU, `CLOCK_FREQ`, `BUS_PINS_*`, `RESERVE_PINS_*`, `ADC_MAX`, `PWM_MAX`), as are the `pin`, `spi_bus`, `i2c_bus`, and `sdio_bus` enumerations. All 81 commands and 34 responses of `02.03.01.13` are in `02.03.01.21` with the same format strings. `02.03.01.21` adds `mcb_*`, `check_queue_empty`, `get_last_step_clk`, `get_last_step_dir`, `set_last_step_clk`, `set_limit_a`, `stepper_abort`, and `irq_button_query`.
- The `02.03.01.13` dictionary version, which Klipper reports as the Box's `mcu_version`, is `KLP_MCU_MKS_V2_1.1.3`, not `02.03.01.13`.
- The USB product string is `QIDI_BOX_V2_1.1.3` in `02.03.01.13` and `QIDI_BOX_V2_1.2.1` in `02.03.01.21`, so `/dev/serial/by-id/usb-Klipper_<product>_<serial>-if00` changes with the image while `<serial>` stays.
- On Q2 `01.01.03.04`, QIDI's `box2base`, `box_autofeed`, `box_detect`, `box_device`, `box_protocol`, `box_rfid`, `multi_color_controller`, and `box485_*` modules are byte-identical to the Max 4's. Only `box_stepper.so` and `box_extras.so` differ. No module in the Q2's Klipper tree names a `02.03.01.21`-only command other than `box_autofeed.so`, which the Q2's `box.cfg` doesn't load (no `[box_autofeed]`). Without `mcb_config` no auto-feed object exists on the Box.
- The Q2's `box.cfg` `[box_config]` pins match the Max 4's line for line. The Q2 Box bootloader is `64962da8`, already admitted.
- Q2 `qidiclient` (`17f28862…`), `vo_box_monitor.is_box`, the Rust `qidi_agent`, and the udev rule all recognise a Box by `usb-Klipper_` with `02.03` or `QIDI_BOX_V`, so both names are found.

## Goals / Non-Goals

**Goals:**
- Every printer's USB Boxes end on `02.03.01.21-valve-oil.5`, including the Q2's.
- A Q2 Box can be restored or rescued to exactly the image QIDI's Q2 package carries.
- No step can program an image on a printer that the manifest doesn't allow for that printer's target firmware.

**Non-Goals:**
- No change to the Box patch, its image, or its version. The patched SHA-256 stays `8ea970b7…`.
- No change to QIDI's update folder or its `firmware_manifest.json`.
- The Q2 mainboard stays unmanaged.

## Decisions

### A "carried" image in the Box manifest

Add `box.carried`, a list of QIDI images a target firmware's package carries in place of the stock image, each with `version` (QIDI's name, `02.03.01.13`), `reports` (the `mcu_version` it reports, `KLP_MCU_MKS_V2_1.1.3`), `size`, `sha256`, and `firmware` (the target firmwares whose package carries it, `["q2-01.01.03.04"]`). `known_images` admits it with identity `carried`. `programmable_images(manifest, firmware)` adds a carried image's hash only for the firmwares it lists. `TARGETS` gains `"q2-01.01.03.04": "patched"`. A new `restore_image(manifest, firmware)` gives the image restore and rescue program, which is the carried image where one is listed for the firmware and the stock image otherwise.

Alternatives considered. Treating `02.03.01.13` as a predecessor fails because predecessors are never programmable, and restore must program it. Writing a second Box manifest for the Q2 with `02.03.01.13` as its stock doesn't work either, because the build is made from `02.03.01.21`, and the manifest's patches are offsets into that image.

`validate_board_targets` accepts a pinned firmware whose package carries the stock version, or a carried entry that lists that firmware with the same version the package carries. It refuses a carried entry for a firmware the manifest doesn't pin, or whose package carries another version.

### The stock image travels in the bundle

`scripts/build_installer_bundle.py` adds QIDI's `02.03.01.21` application as `firmware/qidi/box-02.03.01.21.bin`. It finds the file in a `restore_sets` entry of `installer/package.yaml` whose pin equals the Box manifest's `stock_sha256` (the Max 4 `01.01.07.02` set carries it), reads it with the same cached range reads `scripts/usb_drive_image.py` uses, and refuses a mismatch. `_stock_image` checks that file last, after backups and `~/update`, by the same `image_identity == "stock"` test. The USB drive image carries the bundle, so offline USB installs get it too.

Alternative considered: fetch it on the printer at flash time from the Max 4 mirror with `remote_zip`, as `update_folder` does. That adds a network dependency to every Q2 Box flash, including unattended ones and offline USB installs. It also puts a download inside the window where Klipper is stopped. QIDI's images are already published in the mirror releases and the USB drive image's restore sets, so 39 KB in the bundle exposes nothing new.

### Restore and rescue program the printer's own QIDI image

`run_box_firmware` picks the restore and rescue image with `restore_image(manifest, firmware)`. It looks in that Box's backups and `~/update` (`*_BOX_<version>_*.bin`) for a file matching that entry's size and SHA-256. `wanted` for restore compares the Box's reported version with that image's `reports` value. The transfer tool's `--firmware` check already limits programming to `programmable_images`, so the tool itself refuses `02.03.01.13` on any printer but a Q2.

A Box on `02.03.01.13` is replaced the way a Box on stock is, except the patched image is built from the bundled stock image (`admit` takes `stock_image`, not the Box's own application). Unlike a predecessor it doesn't wait for the target firmware, since the Q2's target package is the one that carries it. A Q2 Box moved to another printer is replaced there the same way, since its image is admitted by hash on every printer.

`box-firmware.sh` run by hand has no `firmware` argument, so `run_box_firmware` takes the target firmware of the printer `told_printer` finds and passes it to the transfer tool. The tool refuses a carried image without `--firmware`.

### Boxes are told by their USB serial number

`vo_box_monitor.number_boxes` matches a connected name the record lacks with a recorded name whose `<serial>` (the token before `-if<N>`) is the same and which isn't connected, and moves that record entry to the new name. Box holds (`held_boxes`) compare by the same serial, since a restore renames the Box it holds. Each of these keeps the full path in its stored record, so no schema change is needed. Neither image holds a serial-number string, so both build it at run time from the chip's unique ID, and the serial is expected to survive the flash. Testers confirm that by checking that the Box keeps its number.

After a flash, restore, or rescue has verified its Boxes, and before it starts services, `run_box_firmware` waits for the by-id link with each flashed Box's serial to appear (udev creates it after the readback's enumeration). It then calls `box_config.write_for_connected`, which the firmware update's board step already uses, so Klipper starts on a `box.cfg` naming the new paths. This happens only when a flashed Box's configured path no longer exists, so a flash that keeps the Box's name, as on the other printers, leaves `box.cfg` alone. The monitor, which waits for board work, then finds `box.cfg` current. If a by-id link doesn't appear within 15 seconds, the flow leaves `box.cfg` alone and still starts services, and the monitor rewrites `box.cfg` and restarts Klipper once the link appears, as it does for any Box change.

### Status text and warnings use the reported version

`_describe`, `_known_versions`, the update check's "not on its pinned firmware" test, and `box_note` compare a Box's `mcu_version` with each image's reported version: `reports` for a carried image, `version` for the rest. A stock Q2 Box (`KLP_MCU_MKS_V2_1.1.3`) is then described as QIDI's firmware and isn't mistaken for "a version no admitted image has".

## Risks / Trade-offs

- [A hardware difference the dictionaries don't show, such as a pin QIDI's own code drives directly] → The Q2 Box's bootloader and `box.cfg` pins match the Max 4's, and `02.03.01.21` is QIDI's newer build for the same board. Flashing never touches the bootloader, every flash is verified by readback, and restore and rescue put `02.03.01.13` back. Q2 owners test before release (see Migration Plan).
- [QIDI's Q2 touchscreen firmware page offers to put `02.03.01.13` back] → The Q2 app's per-board update compares the Box with `~/update`'s manifest. Taking it is harmless. The Box keeps its number, and the next update check or install flashes it again (enrolled) or warns. What the page shows is reported by testers.
- [A new Q2 install is now refused for a Box whose bootloader or firmware isn't admitted] → That is every printer's rule. QIDI's Q2 `01.01.03.02` and `01.01.03.04` both carry `02.03.01.13`.
- [Every Q2 Box flash stops Klipper and the touchscreen for about four minutes] → The same as on the other printers. Automatic flashing happens only when the printer is idle and passes the update checks.
- [Klipper starts before udev has made a renamed Box's link] → The flow waits for the link, and the monitor's own rewrite covers a miss.

## Migration Plan

Nothing on disk migrates. The next release's install or update check on a Q2 reads each USB Box, backs it up, flashes the Valve Oil build, verifies it, and rewrites `box.cfg`. Uninstall runs `box-firmware.sh restore`, which on a Q2 puts `02.03.01.13` back.

Tasks can't include printer runs for the Q2, a community-supported printer. The PR description gives Q2 owners these steps, in order, each stopping the run on a failure: `./box-firmware.sh status`; `./box-firmware.sh install --box 1`; check `klippy.log`, and that `box.cfg` names Box 1 as `mcu_box1` under `QIDI_BOX_V2_1.2.1` with the serial number it had; a Box load, unload, cut, heater on and off, and RFID reads with no print; writing and reading back a blank tag; one multi-color print; `./box-firmware.sh restore --box 1` and a check that the Box is back on `02.03.01.13` under its old name; what QIDI's firmware page shows meanwhile.

## Open Questions

- Does QIDI's Q2 app raise a Box firmware notice or offer its per-board update while a Box runs `02.03.01.21-valve-oil.5`? Testers report it. Either answer leaves the design as is.
