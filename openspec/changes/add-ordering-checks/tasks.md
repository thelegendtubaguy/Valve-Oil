## 1. Harness

- [ ] 1.1 Make the gcode_flow reactor run the timers that come due while a timer waits, each to completion, and retry a timer that would wait on a held G-code lock after the command holding it. Fix each flow test this fails, or record it in `known.yaml` with an issue. Verify with `python3 scripts/run_installer_core_tests.py`, and put the `gcode_flow` suite's time before and after in the PR description.
- [ ] 1.2 Give the reactor injection points at each wait and at each boundary between top-level commands, and a scheduler the checker controls. An injected event that waits on another task raises `HarnessGap` recorded as "needs task switching". Verify that the default schedule runs the flow tests as 1.1 left them.
- [ ] 1.3 Add QIDI's 300 s drying turns to `qidi.py` for when `box_heat` doesn't take the drying commands, from `openspec/observations/qidi-box/` and the harness notes. Verify with a flow test that the turns run every 300 s with the takeover removed, and never with it in place.

## 2. Explorer

- [ ] 2.1 Add the ordering explorer to `installer/tests/safety/`:
  - flows from design.md, each from the start states the contract lists;
  - actors from `actors.yaml`, operator commands from Klipper's registered commands and Valve Oil's macros (no `_` macros, no `vo_renamed_commands` old names, none that change nothing in any phase), sensors, and failures;
  - events at the points design.md gives;
  - a fork per run, stopped once it rejoins the uninjected run;
  - bound 1 with the coarse state at PR depth, and 2 with the full state deep.

  Run it from `scripts/check_safety.py` with `--replay` for its counterexamples. Verify on the Max 4's flows that every injection point is listed and each counterexample replays alone.
- [ ] 2.2 Add S2.8 and S2.9 from design.md to `openspec/contracts/safety/properties.yaml`, and the start states to the contract. Verify with `openspec validate --all --strict`.
- [ ] 2.3 Add the S2 predicates from `openspec/contracts/safety/properties.yaml`. Verify that a scratch macro moving X during a probe fails S2.1 with its source line.

## 3. Every printer and the regressions

- [ ] 3.1 Run every flow on every printer the harness covers. Verify that each flow, printer, and start state is in the run list, and put the PR-depth job's time on CI in the PR description. Split the job by printer if it passes 5 minutes.
- [ ] 3.2 Add the rank-2 regressions from design.md. Verify that each fails on its property and passes without it.
- [ ] 3.3 Record each counterexample found in `known.yaml` with an issue. Verify that `check_safety.py` passes with warnings.
- [ ] 3.4 Run the deep bound from `scripts/check_safety.py --deep` in the release workflow and by dispatch, split by printer. Verify with a dispatch run on the branch.

## 4. Contract clean-up

- [ ] 4.1 Move the rules a property now owns out of `installer/tests/gcode_flow/checks.py` and `installer/tests/klipper/test_macro_contract.py`, and remove the `gcode-paths` contract entries that state them. Regenerate with `python3 scripts/check_gcode_paths.py --write`, then check with `python3 scripts/check_gcode_paths.py`.
- [ ] 4.2 List in `openspec/contracts/safety/README.md` each shipped bug the harness can't express, such as one that needs QIDI's toolhead or a stand-in that's wrong, with the reason.

## 5. Follow-up from results

- [ ] 5.1 Review the "needs task switching" cases from 1.2. If any can break a rank-2 property, give the reactor greenlets as in Klipper and rerun. Otherwise record in the contract README why none was needed.
