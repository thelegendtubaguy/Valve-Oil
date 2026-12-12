# Tasks

## 1. Mockups

- [x] 1.1 Add the Polar cooler switch row to `ui/dev/vo-screen/` Tune (under Exhaust fan) and Control → Fans (under Chamber exhaust fan), as approved on renders 2026-12-10.

## 2. VO screen

- [x] 2.1 `data::control`: the cooler's state where it is offered (`polar_cooler_offered`), and VO UI's `SET_PIN` switch. Subscribe `output_pin polar_cooler`. Verify with a unit test against VO UI's command.
- [x] 2.2 Control → Fans: the switch row after the fans, its rows counted for slider drags. Verify with a test that it switches only where offered.
- [x] 2.3 Tune: the switch row in the fans card, and Temp step removed with a fixed 5° heater step. Verify with a test of the offered actions and fixtures `tune-polar-cooler.json` and `control-fans-polar-cooler.json`. Drop `tune-temp-step.json`.
- [x] 2.4 Rebuild `vo-services` with `scripts/build_vo_services.py --install`.

## 3. Docs

- [x] 3.1 `docs/print-start.md` "Polar cooler" and `CHANGELOG.md`.

## 4. Checks

- [x] 4.1 `python3 scripts/check_changed.py` passes.
