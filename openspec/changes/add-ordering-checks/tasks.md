## 1. Harness

- [ ] 1.1 Give the gcode_flow reactor injection points at each timer callback, `reactor.pause`, wait on the G-code lock, and command boundary, and a scheduler the checker controls. An injected event that waits raises `HarnessGap` recorded as "needs task switching". Keep the existing flow tests passing on the default schedule. Verify with `python3 scripts/run_installer_core_tests.py`.
- [ ] 1.2 Add QIDI's 300 s drying turns to `qidi.py` for when `box_heat` doesn't take the drying commands, from `openspec/observations/qidi-box/` and the harness notes. Verify with a flow test that the turns run every 300 s with the takeover removed, and never with it in place.

## 2. Explorer

- [ ] 2.1 Add the ordering explorer to `installer/tests/safety/`:
  - flows from design.md;
  - actors from `actors.yaml`, commands from Klipper's registered commands and Valve Oil's macros, sensors, and failures;
  - bound 1 at PR depth and 2 deep;
  - state-hash pruning.

  Run it from `scripts/check_safety.py` with `--replay` for its counterexamples. Verify on the Max 4's flows that every injection point is listed and each counterexample replays alone.
- [ ] 2.2 Add the S2 predicates from `openspec/contracts/safety/properties.yaml`. Verify that a scratch macro moving X during a probe fails S2.1 with its source line.

## 3. Every printer and the regressions

- [ ] 3.1 Run every flow on every printer the harness covers. Verify that each flow and printer is in the run list.
- [ ] 3.2 Add the rank-2 regressions from design.md. Verify that each fails on its property and passes without it.
- [ ] 3.3 Record each counterexample found in `known.yaml` with an issue. Verify that `check_safety.py` passes with warnings.

## 4. Contract clean-up

- [ ] 4.1 Move the rules a property now owns out of `installer/tests/gcode_flow/checks.py` and `installer/tests/klipper/test_macro_contract.py`, and remove the `gcode-paths` contract entries that state them. Regenerate with `python3 scripts/check_gcode_paths.py --write`, then check with `python3 scripts/check_gcode_paths.py`.
- [ ] 4.2 List in `openspec/contracts/safety/README.md` each shipped bug the harness can't express, such as one that needs QIDI's toolhead, with the reason.

## 5. Follow-up from results

- [ ] 5.1 Review the "needs task switching" cases from 1.1. If any can break a rank-2 property, give the reactor greenlets as in Klipper and rerun. Otherwise record in the contract README why none was needed.
