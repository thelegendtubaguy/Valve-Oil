## Why

The installer refuses the QIDI Q2: `installer/package.yaml` `printers:` doesn't declare it. QIDI's Q2 firmware `01.01.03.04` is QIDI's package `QD_Q2_01.01.03.04_20261123_Release.zip`, which `installer/package.yaml` pins by size and SHA-256 as the Q2's target firmware. QIDI's earlier `01.01.03.02` isn't on the project's Q2 package mirror, which every listed firmware's restore set comes from, so Valve Oil doesn't support it.

The Q2 differs from the other printers in ways the installer and the common macros assumed away. Its stock configuration keeps QIDI's Q2 macros in `klipper-macros-qd/gcode_macro.cfg` (KAMP's in `KAMP_Settings.cfg`) and lacks the macro library the other printers ship, so names the common macros and slicer packs call don't exist on it. Its USB Box and mainboard firmware are lines no Valve Oil image is built from, while its toolhead board carries the Max 4's THR image. Its touchscreen is 480x272, which none of the installer's screens are drawn for, and too small for a shrunk QR code to scan. QIDI caps its chamber at 65 °C, below the heater's `max_temp`. `openspec/observations/qidi-platform.md` (QIDI Q2) records the evidence.

This change adds Q2 `01.01.03.04` support.

## What Changes

- Admit Q2 `q2-01.01.03.04`, with its stock snapshot, `homing.py` source-patch variant, the Q2's guarded-patch variants, and the macro folder `installer/klipper/printers/q2/`. Its firmware keys carry the `q2-` prefix, and the SOC file prefix `QD_Q2_SOC_` picks it.
- On every printer, refuse a firmware the release doesn't list on a printer it knows by its SOC file name, such as a Q2 on `01.01.03.02`, by naming the printer, its firmware, and the firmware the release supports there, and, when the firmware is older than the target, saying to update with QIDI's own update first. The USB installer's screen says the same, and an automatic update or **Update now** whose installer stops on it reports that refusal instead of `Latest installer failed.`
- Install every common macro file on the Q2, the Box flow recovery, turning spools while the Box heats, and the cold cut included, so Box unloads and ejects between prints run cold as on the other printers. The Q2's cold cut is QIDI's two presses with no pull-back.
- Replace QIDI's Q2 `M604`, the touchscreen's load, which starts with a full home that probes Z, with one that homes only X and Y.
- Replace QIDI's `M603`, the touchscreen's unload, on every printer with one common macro that sends the unload of slot 16 Valve Oil UI and the VO screen send, so it runs cold between prints, drops the bed first, and homes only X and Y. QIDI's heated to 250 °C, and the Q2's started with a full home that probes Z. QIDI's `M603` is removed from `filament.cfg` on the Max 4, Plus 5, and Smart 5 with guarded deletions, and from the Q2's `gcode_macro.cfg` below.
- Run the sweeping resonance test on the Q2. Replace QIDI's Q2 `SHAPER_CALIBRATE` with one that keeps its 20 to 150 Hz range at 130 mm/s² per Hz instead of 150, so the test stays within the Q2's `max_accel` of 20000.
- Add a Q2 compatibility file that defines the stock macro names the common macros, the slicer packs, and QIDI's own Q2 macros call and the Q2's stock configuration lacks.
- Remove QIDI's Q2 `RESUME`, `PAUSE`, `CANCEL_PRINT`, `CUT_FILAMENT_1`, `MOVE_TO_TRASH`, `M106`, `M107`, `M84`, `homing_override`, `_lazy_home_inner`, `save_zoffset`, `set_zoffset`, `SHAPER_CALIBRATE`, `M603`, and `M604` from `gcode_macro.cfg`, and its `filament_switch_sensor` from `printer.cfg` as on the other printers, with guarded deletions; Valve Oil's macros and the Q2 compatibility file provide them.
- Keep QIDI's Q2 motion: homing Y, X, Y at QIDI's homing current and backoffs, QIDI's two-press cut at the front-left cutter with no extruder move, QIDI's chute, wiper, and scrape moves, and the Box print start's wait at QIDI's first Z tilt point. The Q2 keeps QIDI's `max_velocity` of 600 mm/s and its homing and Z retract values, its Z tilt and bed mesh `speed` go from QIDI's 150 and 100 to the 500 mm/s measured on a Q2, the travel to the Z tilt wait of a Box print start or the bed soak test runs at 500 mm/s, QIDI's fastest Q2 travel, instead of 565, and the travel to the Z-home point before every Z home at QIDI's 130 mm/s.
- Trim the shared preflight to what every printer has: `printer.cfg`, its `[save_variables]` section, and its `[include klipper-macros-qd/*.cfg]` line. It no longer names the Max 4, Plus 5, and Smart 5 split macro files, which the Q2 doesn't have; each printer's guarded patches refuse an install when a stock macro file they change is missing.
- Read the paused G-code state's name and the resume temperature from what each firmware's stock `PAUSE` keeps.
- Cap chamber heating at a printer profile's `chamber_max_temp` in the chamber wait, the staggered start, and the bed soak test; 65 °C on the Q2.
- Manage a USB Box only where a Box manifest pins an image for the printer's target firmware. The Q2's Box is neither read nor flashed, and `box-firmware.sh` stops on it. Its mainboard is unmanaged as well. Its THR gets the `02.02.01.08` build shared with the Max 4 and Plus 5.
- Recognize the Q2's Fluidd nginx site, which names QIDI's Fluidd as `/home/mks/fluidd`, a link to `/home/qidi/fluidd`, so the Q2 is served the package Fluidd, the Printer screen route, and Valve Oil UI as the other printers are, and uninstall restores its site as QIDI wrote it.
- Draw the installer's touchscreen screens and static images on an 800x480 panel, upright or turned, and on the Q2's 480x272 panel shrunk by 9/16, without QR codes, with taps mapped back. The USB installer runs on a Q2, where a screen left untouched for 10 minutes quits it; it stops without installing anything on any other screen. The boot logo goes in a Q2 boot partition whose logos are 480x272, as the 800x480 logo shrunk the same way, and the boot animation plays shrunk on its framebuffer. A boot image whose logos carry hashes, as the Q2's do, is written only when it is a stock image Valve Oil has checked or Valve Oil's own. QIDI's app stills stay 800x480 only.
- On every printer, undo a boot partition write that fails or doesn't read back, and check it; keep a pending record while one can't be undone, and put QIDI's partition back from its synced copy on the next install or uninstall.
- Offer the VO screen on 800x480 and 480x272 touchscreens, and keep QIDI's app as the Q2's default.
- Add Q2 OrcaSlicer and QIDI Studio packs and a Q2 start-print contract.
- Run privileged steps through QIDI's second account `mks` (`su mks -c 'sudo -S -p "" …'`, its password on stdin for `su` and again for `sudo`) on a printer where `sudo` refuses the printer user outright and `mks` exists, as on the Q2. The password is QIDI's public default for `mks`, `makerbase`, as `qiditech` is for `qidi`; a run that can ask asks once if it is refused, and one that can't fails where it needs root. A run that Valve Oil's services start as root through `systemd-run` needs neither account's password, as on the other printers; the reboot unit the services schedule runs as the printer user and uses the default. Elsewhere every privileged command line and its input are unchanged, and `su` is never tried.
- Check the printer user's password with `su` in Valve Oil UI's **Settings → Password** and SSH console where `sudo` refuses that user, as on the Q2.
- Patch QIDI's Q2 touchscreen app, `qidiclient`, on `01.01.03.04` as on the other printers.
- Install Shake&Tune on the Q2, where its belt comparison and input shaper test lower `ACCEL_PER_HZ` to 147, as on the Plus 5.
- Load the ZeroTier add-on's `tun` module on the Q2's kernel as well, one boot at a time: after a boot that loaded it without ZeroTier coming online on a network within an hour, ZeroTier isn't started until its load-attempt file is deleted.
- Update the operator docs, the README's supported printers, and the changelog. The version number is left to the maintainer.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: Q2 admission and baseline; a refusal that says what to do on a known printer's unlisted firmware; a shared preflight that every printer passes; Box firmware only where it is managed; the USB installer and screens on 800x480 screens and shrunk on the Q2's 480x272 one; the boot logo and boot animation shrunk on the Q2; the ZeroTier add-on's `tun` module tried one boot at a time on the Q2's kernel.
- `qidi-firmware-updates`: USB Boxes managed per printer; Q2 boards; `box.cfg` in the Q2's layout on a Q2.
- `qidi-box-config`: the Q2's app hands `box.cfg` and `MCU_ID.cfg` to the Box monitor, which writes `box.cfg` in the Q2's layout.
- `firmware-artifacts`: the `02.02.01.08` THR build also serves the Q2.
- `printer-behavior`: Q2 motion and positions under the shared macro names; pause state and resume temperature from stock `PAUSE`; chamber cap per printer; the cold cut's pull-back only where the printer's cut has one; the Q2's touchscreen load, and the touchscreen's cold unload on every printer.
- `valve-oil-screen`: the VO screen offered on 800x480 and 480x272 touchscreens, with QIDI's app the Q2's default.
- `privileged-operations`: an install or update over SSH on the Q2 asks for the `mks` password, since `sudo` refuses `qidi` there.

## Impact

- `installer/package.yaml`, `installer/supported_upgrade_sources.yaml`, a new `installer/stock/qidi-q2-defaults/`, and `installer/klipper/printers/q2/`.
- Installer runtime: `addons.py`, `qidiclient_firmware_popup.py`, `sudo.py`, `messages.py`, `errors.py`, `firmware.py`, `auto_update.py`, `cli.py`, `firmware_update.py`, `addons_cli.py`, `boot_logo.py`, `manifest.py`, `models.py`, `mirror.py`, `preflight.py`, `postflight.py`, `runner.py`, `legacy_manual_install.py`, `board_images.py`, `board_firmware.py`, `box_firmware.py`, `mainboard_firmware.py`, `box_enablement.py`, `install_flow.py`, `usb_install.py`, `update_screen.py`, `remote_screen.py`, `system_optimizations.py`, `touch_ui.py`, `installer/usb/launch.sh`, and the boot animation player `installer/system/vo_boot_animation.py`.
- Common macros `cancel.cfg`, `filament.cfg`, `heaters.cfg`, `kinematics.cfg`, and `start_end.cfg`, and `bed_soak.py`.
- Klipper extras `shaketune.py`.
- `rust/`: the VO screen (`vo-screen`), `vo-common`, and `vo-services`' `ssh_console`, `remote_screen`, `status`, and `qidi_agent`.
- `firmware/max4-thr-valve-oil-v1.json` targets.
- `orcaslicer_gcode/q2/`, `qidistudio_gcode/q2/`, the start-print contracts and generated views, the slicer macro checker, and the bundle builder's macro tree check.
- The USB drive image carries a Q2 zip and the Q2's QIDI package from `thelegendtubaguy/Qidi-Q2-Defaults`.
- Lifecycle, matrix, contract, call-graph, USB, screen, and compatibility tests.
- `docs/`, `firmware/` docs, and the platform observations; `README.md` and `CHANGELOG.md`.
- `.github/ISSUE_TEMPLATE/` and `DEVELOPMENT.md`.
- On the Max 4, Plus 5, and Smart 5: the touchscreen's unload, now Valve Oil's cold unload, the boot logo write record and undo, the trimmed shared preflight, the reboot advice that leaves out zram where the kernel can't run it, and the refusal of a firmware the release doesn't list, which now names the firmware to update to with QIDI's update and reaches the owner from an automatic update too.
