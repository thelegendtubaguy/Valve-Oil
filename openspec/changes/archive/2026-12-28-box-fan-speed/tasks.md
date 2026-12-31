## 1. Klipper module

- [x] 1.1 Set each circulation fan's speed from `vo_box<N>_left_fan_speed` and `vo_box<N>_right_fan_speed` and its side of the heating plate in `installer/klipper/extras/box_circulation.py`, with `vo_box_fan_ramp_start` and `vo_box_fan_ramp_full`.
- [x] 1.2 Run a fan for about 20 seconds once its speed is changed.
- [x] 1.3 Test each case through QIDI's `box_heater_fan` in `installer/tests/klipper/test_box_circulation.py`.

## 2. Valve Oil UI

- [x] 2.1 Show a slider for each fan of each USB Box, and the two temperatures once a fan is below 100%, in every language.
- [x] 2.2 Test the rows, their commands, and that their ranges and defaults are the module's.

## 3. Docs

- [x] 3.1 Update `docs/qidi-box.md`, `docs/settings.md`, `docs/valve-oil-ui.md`, and `CHANGELOG.md`.
