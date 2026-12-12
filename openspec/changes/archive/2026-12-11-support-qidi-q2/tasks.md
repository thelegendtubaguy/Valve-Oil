## 1. From QIDI's package and a Q2's stock files

- [x] 1.1 Install every common macro file on the Q2, as on the other printers, after checking the Box flow recovery, the cold cut, and turning spools while the Box heats against the names and strings in the Q2's compiled Box modules and QIDI's Q2 Klipper files.
- [x] 1.2 Trim the shared preflight to `printer.cfg`, `[save_variables]`, and `[include klipper-macros-qd/*.cfg]`.
- [x] 1.3 Read the paused state's name from the printer profile and the resume temperature from `etemp` where stock `RESUME_PRINT` keeps it there.
- [x] 1.4 Cap chamber heating at the printer profile's `chamber_max_temp`.
- [x] 1.5 Check that every macro name the installed tree calls resolves on each printer.
- [x] 1.6 Manage a USB Box only where a Box manifest pins it for the printer's target firmware.
- [x] 1.7 Draw the installer's touchscreen screens and static images on an 800x480 panel, upright or turned, and shrunk by 9/16 on the Q2's 480x272 panel, without QR codes and with taps mapped back; quit a Q2 USB installer screen left untouched for 10 minutes; stop the USB installer without installing anything on another screen, removing what the hand-off left.
- [x] 1.8 Write `installer/klipper/printers/q2/` (`homing.cfg`, `nozzle_motion.cfg`, `printer_profile.cfg`, `stock_compat.cfg`) from QIDI's Q2 macros.
- [x] 1.9 Add the `q2` printer to `installer/package.yaml` with its variants, macro folder, target firmware, restore set, and the THR target. Update `installer/supported_upgrade_sources.yaml`.
- [x] 1.10 Add the Q2 OrcaSlicer and QIDI Studio packs and the Q2 start-print contract.
- [x] 1.11 Extend the lifecycle, matrix, contract, call-graph, USB, and screen tests to the Q2 snapshot.
- [x] 1.12 Recognize the Q2's Fluidd nginx site, whose root is `/home/mks/fluidd`, and restore it as QIDI wrote it.
- [x] 1.13 Run privileged steps through `su mks -c 'sudo …'`, with QIDI's default `mks` password, where `sudo` refuses the printer user and `mks` exists, and keep every command line and its input unchanged elsewhere.
- [x] 1.14 Offer the VO screen on 480x272, with QIDI's app the Q2's default.
- [x] 1.15 Turn the Q2's motors off after `vo_motors_off_minutes` idle minutes, with the shared `vo_motors_off`.
- [x] 1.16 Install the sweeping resonance test on the Q2, with QIDI's `SHAPER_CALIBRATE` replaced by one at 130 mm/s² per Hz.
- [x] 1.17 Write the boot logo into a Q2 boot partition whose logos are 480x272, shrunk as the install screens are, and play the boot animation shrunk on a 480x272 framebuffer.
- [x] 1.18 Undo a boot partition write that fails, keep a pending record while one can't be undone, recover from it on the next install or uninstall, and pin boot images whose logos carry hashes to reviewed stock images.
- [x] 1.19 Use the existing `installer/stock/qidi-q2-defaults/firmwares/01.01.03.04/` snapshot of QIDI's `01.01.03.04` package (`QD_Q2_01.01.03.04_20261123_Release.zip`, SHA-256 `fef2290a30f7d19cb725f182829b05698a7c15c9e08ad0d762ccc69f610507bd`, 242,617,367 bytes), admit `q2-01.01.03.04` with its variants, and make it the Q2's target firmware.
- [x] 1.20 On every printer, refuse a firmware the release doesn't list on a printer it knows by its SOC file name by naming the firmware it runs and the firmware the release supports there, and on an older one, saying to update with QIDI's update first. Show it on the USB installer's screen, and report it from an automatic update or **Update now** whose installer stops on it.
- [x] 1.21 Replace QIDI's Q2 `M604`, which starts with a full home that probes Z, with one that homes only X and Y, and QIDI's `M603` on every printer, with guarded deletions, with one macro that sends the unload of slot 16 Valve Oil UI sends, cold between prints.

## 2. Admission and validation

- [x] 2.1 Run the installer core tests, the known-versions check, the slicer macro check, and the start-print contract check.
- [x] 2.2 Run `openspec validate --all --strict`.
- [x] 2.3 Run the bundle smoke test.
- [x] 2.4 Update `docs/`, the README's supported printers, and `CHANGELOG.md`. The version number is left to the maintainer.
