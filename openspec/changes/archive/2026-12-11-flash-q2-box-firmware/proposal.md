## Why

A Q2's USB Boxes keep QIDI's Box firmware `02.03.01.13`, so they get none of the Valve Oil Box firmware's fixes, can't read other brands' spool tags, and can't write spool tags. The Box is the same board on every printer. QIDI's `02.03.01.13` and `02.03.01.21` images serve the same chip, clock, pins, buses, and reserved pins in their data dictionaries, every command and response `02.03.01.13` has is in `02.03.01.21` with the same format, and the Q2's Box bootloader is the Max 4's `64962da8`. QIDI's Q2 Box host modules use only commands both images have, and the Q2's `box.cfg` has no `[box_autofeed]`, so the auto-feed `02.03.01.21` adds never runs there. Nothing but QIDI's packaging keeps the Q2 on the older image.

## What Changes

- Pin the Valve Oil Box build (`02.03.01.21-valve-oil.5`) for Q2 `01.01.03.04`, so installs, updates, update checks, and `box-firmware.sh` bring a Q2's USB Boxes to it as on the other printers.
- List QIDI's Q2 Box image `02.03.01.13` in the Box manifest as the image the Q2's package carries. It is admitted and backed up, replaced by the pinned build, and is the image restore and rescue program on a Q2. On the other printers it is never programmed.
- Carry QIDI's `02.03.01.21` Box image in the installer bundle, taken at build time from the Max 4 mirror release's archive and checked against the Box manifest's stock SHA-256, so a printer whose Boxes and update folder don't hold it can still build the Valve Oil image.
- Keep each USB Box's number when its firmware changes its USB name. `02.03.01.13` names the Box `QIDI_BOX_V2_1.1.3` and `02.03.01.21` names it `QIDI_BOX_V2_1.2.1`, which changes its `/dev/serial/by-id` path. Valve Oil numbers Boxes by the USB serial number in that path, and a Box flash or restore writes `box.cfg` with the new path before Klipper starts.
- Spool tag reading of other brands and spool tag writing follow the firmware, so they work on a Q2 once its Boxes have the Valve Oil Box firmware. No tag code changes.
- Update `docs/firmware.md`, `docs/qidi-box.md`, `firmware/BOX_FIRMWARE.md`, the README if it names the gap, and the changelog. The version number is left to the maintainer.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `box-firmware-transfer`: QIDI's image a printer's package carries, when it isn't the image the build is made from, is admitted, replaced, and the restore and rescue image on that printer; the stock image the build is made from can come from the installer bundle.
- `qidi-firmware-updates`: the Q2's USB Boxes are read and brought to the Valve Oil Box build; a Box image may be pinned for a printer whose package carries another Box image the manifest lists for it.
- `qidi-box-config`: a Box keeps its number when its firmware changes its USB name, and a Box flash or restore leaves `box.cfg` naming the Box's new path before Klipper starts.

## Impact

- `firmware/max4-box-valve-oil-v5.json` (targets, the carried Q2 image), `scripts/generate_box_firmware_manifest.py`, `scripts/build_box_firmware.py`, `scripts/flash_box_firmware.py`, `scripts/check_box_firmware.py`.
- `installer/runtime/box_firmware.py`, `installer/runtime/board_images.py`, `installer/runtime/board_firmware.py`, `installer/system/vo_box_monitor.py`, `installer/runtime/box_config.py`.
- `scripts/build_installer_bundle.py`, `scripts/smoke_test_installer_bundle.py`, the bundle's file list; the USB drive image carries the bundle and so the image.
- Tests under `installer/tests/` for the Box flow, board admission, manifest validation, and the Box monitor.
- Q2 owners with Boxes: the next install or update check flashes their Boxes, which stops Klipper and the touchscreen for about four minutes per Box. A new Q2 install now reads the Boxes and is refused for a Box whose bootloader or firmware the release doesn't admit, as on the other printers.
