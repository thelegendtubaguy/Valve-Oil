## 1. Load alert

- [x] 1.1 Settings → Printer shows the tune with Play when the printer has `vo_load_alert`, and the light when it also has `neopixel RGB`, read as VO UI's `voSettingValue` reads them; verify with `printer.rs` tests.
- [x] 1.2 The tune's list saves VO UI's quoted `SAVE_VARIABLE`, the light VO UI's 1 or 0, and Play sends `VO_LOAD_ALERT_TEST TUNE=<tune>`, only with Klipper ready and Play not with Off; verify with `commands.rs` and `app/system.rs` tests.

## 2. Timelapse

- [x] 2.1 `src/data/timelapse.rs` holds VO UI's rows, conditions, steps, and limits; verify with tests of the rows each group shows and of stepping.
- [x] 2.2 The Timelapse row and page, the camera and park position lists, the steppers, locked rows, and row-at-a-time scrolling; verify with `app/system.rs` tests and fixtures `settings-printer`, `settings-printer-tune`, and `settings-timelapse*` rendered and checked by `tests/redraw.rs`.
- [x] 2.3 Changes post to `machine.timelapse.post_settings`, the answer replaces the settings, a refusal reads them again, and `notify_timelapse_event`'s `newsetting` updates them; verify with `app/system.rs` tests.
- [x] 2.4 Rebuild the committed `vo-services` with `python3 scripts/build_vo_services.py --install`; verify with the `rust` check.

## 3. Records

- [x] 3.1 `docs/vo-screen.md` Printer settings, the load alert's places in `docs/qidi-box.md` and `docs/print-start.md`, and `CHANGELOG.md`; verify with `python3 scripts/check_changed.py`.
