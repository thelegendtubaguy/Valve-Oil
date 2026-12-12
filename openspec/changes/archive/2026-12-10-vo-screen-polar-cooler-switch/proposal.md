## Why

An operator can't switch the polar cooler during a print from the touchscreen. The print dialog's choice holds for the whole print, and only Valve Oil UI's Fans and lights card switches the cooler afterwards. Tune's right column is also full. Its **Temp step** chips (5° or 1°) take a row that the cooler's switch needs, and the keypad already sets any heater target.

## What Changes

- On a printer whose polar cooler is offered (it has the pin and **Polar cooler attached** is on, the same rule as the print dialog's choice), the VO screen shows a **Polar cooler** switch row under the fans on **Tune** and on **Control → Fans**. Touching it sends VO UI's `SET_PIN PIN=polar_cooler VALUE=0|1`.
- Tune drops **Temp step**. Heater targets step by 5°, VO UI's default, and touching a target opens the keypad as before. This matches the approved `tune` mockup, which never had the chips.
- Docs: `docs/print-start.md` "Polar cooler" says where to switch it during a print. CHANGELOG.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: Tune's heater step and the polar cooler switch on Tune and Control → Fans.

## Impact

- `rust/crates/vo-screen/src/screens/print_flow/` (Tune, the print view, actions), `src/screens/control.rs` (Fans tab), `src/data/control.rs` (the switch and its command), `src/data/printer.rs` (subscription), `src/fixture.rs`, and fixtures.
- `ui/dev/vo-screen/` mockups for Tune and Control → Fans.
- The committed `vo-services` binary.
