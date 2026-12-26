# What in the repository needs no change

Checked at commit `0c110fb3`. tasks.md names what does change.

**Status readers**
- `installer/runtime/closed_loop_firmware.py:292-320, 378-433, 535-577` reads address, version, `version_ok`, state and `upgrade_status`. A driver that is `idle` with a version at ready only makes it faster. It reads `query_cycle` from Klipper's settings, so the option has to keep its name.
- `installer/runtime/update_check.py:339, 371-397`, `firmware_update.py:1291-1382`.
- `installer/runtime/diagnostics.py:252-265` and `printer_warnings.py:309-317, 782` read `vo_closed_loop_watch`, not the drivers' status.
- `ui/src/components/settings/PrinterSettings.tsx:34` only checks that the section exists. `ui/src/state/printer.ts:133` doesn't subscribe to it. The VO screen and the Rust services don't read it. No Fluidd patch does.

**Install route**, proven with the real modules of 01.01.07.02 and a stub `closed_loop.py`
- The new plan matches with nothing missing, changed or extra, and the tree holds only `closed_loop.py`.
- An update sees the old tree as outdated. A rolled-back old tree still matches its record.
- A changed, renamed or missing `closed_loop.so` in `~/klipper` still matches, in the installer and the launcher.
- v26.12.23.1 already has the code that passes over the tree's own modules, so updating from it and going back both work.
- The loader for operators' own modules takes only `.py` files, and the tree's own always wins (`klipper/klippy/klippy.py:92-122`).

**The six removed commands.** No QIDI config, G-code file, macro, UI, Rust or script here uses them. In QIDI's modules only `cl_interface.so`, `closed_loop.so` and `upgrade_motor.so` name anything of the closed-loop drivers.

**Others.** `scripts/xy_lag_trace` (uses `cl_interface` only), `cold_cut.py`, `shaketune.py`, the Max 4 macros, `config/klipper-macros-qd/`, the firmware-update, Box firmware, diagnostics, status and lifecycle tests, and the homing contracts (`homing.path.json:130-140` sees only `VALUE=2`).
