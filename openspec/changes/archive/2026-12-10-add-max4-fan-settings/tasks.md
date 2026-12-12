## 1. Klipper module

- [x] 1.1 `vo_max4_fans` in `installer/klipper/printers/max4/fans.cfg` and `extras/max4_fans.py`, installed through `installer/package.yaml`.
- [x] 1.2 `vo_hotend_fan_pin`: set `[heater_fan hotend_fan] pin` before the fan is built for `THR:PA15` or `THR:PB10`; unset leaves the config; anything else logged and ignored.
- [x] 1.3 `vo_board_fan_speed`: 60 to 100 %, applied to `fan_speed` (and a following `idle_speed`) within a second; unset or invalid keeps the config's speeds.
- [x] 1.4 Tests: each pin case, load order on the installed Max 4 config, the tachometer kept, each speed case, the live apply through Klipper's `controller_fan`, and the settings across a QIDI firmware update.

## 2. Valve Oil UI

- [x] 2.1 A **Fans** group with both settings, shown where `vo_max4_fans` is listed; rows without filler help text; en, es, and ru.
- [x] 2.2 `vo-settings.test.ts`: commands, values, and visibility.

## 3. Docs

- [x] 3.1 `docs/tools.md` Max 4 fans, `docs/settings.md`, `docs/valve-oil-ui.md`, `CHANGELOG.md`.

## 4. Hardware

- [ ] 4.1 On a PB10-wired Max 4, choose `THR:PB10`, restart, heat the nozzle past 50 °C, and check the fan runs and reports rpm. Set the mainboard fan to 100% with the Z motors on and check it speeds up without a restart.
