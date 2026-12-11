# Tasks

## 1. Evidence

- [x] 1.1 Record the `02.03.01.13` / `02.03.01.21` comparison in `openspec/observations/qidi-box/mcu-firmware.md` (dictionary config, enumerations, and command sets; reported version `KLP_MCU_MKS_V2_1.1.3`; USB product strings; bootloader), and the Q2 host-module comparison in `openspec/observations/qidi-platform.md`, each with its qualifier. Verify: `python3 scripts/check_docs.py` passes on them.
- [x] 1.2 Add a check to `scripts/check_box_firmware.py`, taking `--carried-image`, that the carried image's dictionary `config` and `pin`/bus enumerations equal the stock image's, that every command and response it serves is in the stock image with the same format, and that its dictionary version is the manifest's `reports`. Verify: it passes with QIDI's two images and fails on an image whose dictionary differs.

## 2. Box manifest

- [x] 2.1 Add `box.carried` (`02.03.01.13`, `reports` `KLP_MCU_MKS_V2_1.1.3`, 33,776 B, `c09aa5e0…`, firmware `q2-01.01.03.04`) and the `q2-01.01.03.04: patched` target in `scripts/generate_box_firmware_manifest.py`, and regenerate `firmware/max4-box-valve-oil-v5.json`. Verify: `generate_box_firmware_manifest.py --check` passes and the patched SHA-256 is unchanged.
- [x] 2.2 In `scripts/build_box_firmware.py`, admit carried images as `carried` in `known_images`, add a carried image to `programmable_images` only for its firmwares, and add `restore_image(manifest, firmware)`. Verify: unit tests show `02.03.01.13` programmable for `q2-01.01.03.04` and refused for `01.01.07.02`, and the transfer tool's `--firmware` check refuses it off the Q2.
- [x] 2.3 Extend `validate_board_targets` to accept a pinned firmware whose package carries a listed carried version, and to refuse a carried entry for an unpinned firmware or a firmware whose package carries another version. Verify: manifest validation tests for each case, and the release's own manifests pass.

## 3. Bundle

- [x] 3.1 Have `scripts/build_installer_bundle.py` add QIDI's `02.03.01.21` Box application as `firmware/qidi/box-02.03.01.21.bin`, read from the `restore_sets` file pinned with the Box manifest's `stock_sha256` through the cached range reader `scripts/usb_drive_image.py` uses, refusing a mismatch. Verify: a built bundle holds the file with that SHA-256, and a corrupted cache entry is fetched again or refused.
- [x] 3.2 Check the file in `scripts/smoke_test_installer_bundle.py`. Verify: the smoke test passes, and fails with the file missing or changed.

## 4. Box flow

- [x] 4.1 In `installer/runtime/box_firmware.py`, look for the stock image in the bundle after backups and `~/update`, and build the patched image from it for a Box on a carried image. Verify: Box flow tests with a Q2 printer and a Box on `02.03.01.13` flash the patched image built from the bundled stock, and stop before any service change when no stock copy verifies.
- [x] 4.2 Restore and rescue program `restore_image` for the printer's target firmware, found in that Box's backups or `~/update` by size and SHA-256. Verify: Q2 restore and rescue tests program `02.03.01.13`, other printers' still program `02.03.01.21`, and a Q2 with no verified `02.03.01.13` stops before any service change.
- [x] 4.3 Compare reported versions with a carried image's `reports` in `_describe`, `_known_versions`, the restore `wanted` check, the update check's pinned-firmware test, and `box_note`. Verify: tests show a Q2 Box reporting `KLP_MCU_MKS_V2_1.1.3` described as QIDI's firmware, already restored when restore runs, and needing its image in the update check.
- [x] 4.4 Compare Box holds by USB serial number. Verify: a test restores a Box whose by-id name changes and the next update check leaves it held.
- [x] 4.5 After a verified flash, restore, or rescue and before services start, wait for each flashed Box's by-id link and write `box.cfg` with `box_config.write_for_connected`. Verify: tests with a stand-in by-id folder show `box.cfg` naming the new path before Klipper starts, and services still start when the link never appears.
- [x] 4.6 Update `firmware/BOX_FIRMWARE.md`, `docs/firmware.md`, and `docs/qidi-box.md` (Q2 Boxes get the Valve Oil Box firmware, so other brands' tags and tag writing work, and restore puts `02.03.01.13` back). Verify: `python3 scripts/check_docs.py` passes.

## 5. Box numbers across a rename

- [x] 5.1 In `installer/system/vo_box_monitor.py`, move a record entry to a connected name with the same USB serial number when the recorded name isn't connected. Verify: monitor tests rename two Boxes at once and both keep their numbers, and a new Box still takes the lowest free number.

## 6. Integration

- [x] 6.1 Run `python3 scripts/check_changed.py` with `.venv-thr`. Verify: it passes.
- [x] 6.2 Run `openspec validate flash-q2-box-firmware --strict`. Verify: it passes.
- [x] 6.3 Add a `CHANGELOG.md` entry for Q2 operators. The version number is left to the maintainer. Verify: `python3 scripts/check_changelog.py` passes.

## Workflow follow-up

- The PR description lists the Q2 owner test steps from design.md's Migration Plan.
