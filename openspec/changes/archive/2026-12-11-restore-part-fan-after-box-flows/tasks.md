## 1. Part fan speed from before the flow

- [x] 1.1 In `vo_box_flow_recovery`, read the part fan's speed when the first Box flow or tool change scope opens with no speed held from a cooldown, and have the first chute wipe in the scope put that speed back; a wipe with no scope open keeps reading the speed when it starts. Update the module's header comment. Verify with the tests in 1.2 and 1.3.
- [x] 1.2 Add a G-code flow test on every printer that the part fan is at full at every wipe and goes back to its speed from before the flow (off and 40%), once the nozzle is below 170 °C, after an external spool load into an empty toolhead and over a Box slot, a Box slot load into an empty toolhead and over another slot, a heated unload, a heated eject, and an external spool unload, and that a `WIPE_NOZZLE_DROP` or `DROP_TRASH` on its own with the nozzle hot or cool does the same.
- [x] 1.3 Add a G-code flow test on every printer that a print's tool change through QIDI's auto-reload purge wipes with the fan at full and leaves the print's fan speed from before the change.
- [x] 1.4 Keep the existing cooldown, takeover, and cancel cooldown tests in `test_box_flows.py` and `test_cancel.py` passing.
- [x] 1.5 Note in `openspec/observations/qidi-platform.md` that QIDI's external wipe turns the part fan to full before its `WIPE_NOZZLE_DROP` and off after it, from the real `multi_color_controller` builds.

## 2. Docs and release

- [x] 2.1 Say in `docs/qidi-box.md`'s nozzle wipes section that the fan goes back to its speed from before the load, unload, or tool change.
- [x] 2.2 Add the operator line to `CHANGELOG.md`'s unreleased 26.12.06.1 section.
- [x] 2.3 Sync the delta spec into `openspec/specs/printer-behavior/spec.md`.
- [x] 2.4 Run `scripts/check_changed.py`.
