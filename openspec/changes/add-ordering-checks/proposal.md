## Why

The owner's second rank is that Valve Oil never fails a print. Several of the bugs that broke it came from an unlucky order, not from a wrong value:

- QIDI's drying turned the Box motors while the printer probed, and Klipper shut down.
- A runout from an unload was handled after the cancel that stopped it.
- `FLOW_STOP` deadlocked and left the nozzle hot.
- Power-loss resume restarted inside a cancelled part (#366).
- A cutter strike was read as an X/Y slip.

The G-code flow harness (`installer/tests/gcode_flow/`) runs Valve Oil's real macros and modules through Klipper's own code, but its reactor runs timers in one fixed order. A test checks the order its author thought of, and nothing tries the others. `installer/klipper/extras/` has grown from 40 modules to 56, and many of the new ones run on timers or events and can move, heat, or act on a print.

`add-exhaustive-safety-checks` adds the rank-2 properties and an actor registry that lists every such actor with what it checks before acting. This change uses that registry. At every point in a print, Box, or calibration flow where Klipper can switch tasks, it tries each actor, operator command, sensor event, and failure, and checks the rank-2 properties.

## What Changes

- **Ordering check.** It runs the harness's print, Box, and calibration flows on each printer. At each point where Klipper can switch tasks, it injects one event and checks that nothing moves, heats, extrudes, or acts on a print where or when it mustn't. The event can be a registered actor coming due, an operator command, a sensor firing, or a failure. Up to two events are injected in the deep run.
- **Commands from Klipper, not from clients.** Operator commands come from Klipper's registered commands and Valve Oil's macros. That covers Valve Oil UI, the VO screen, Fluidd, and the console alike, without scanning each client's source.
- **QIDI's drying timer in the stand-in.** `qidi.py` gets QIDI's 300 s `RUN_STEPPER` turns for when Valve Oil's `box_heat` doesn't take the drying commands, so the regression that removes that takeover can fail.
- **Rank-2 regressions.** The bugs above are put back one at a time, and each must make the check fail on its property.
- **Contract clean-up.** Where a safety property and a `gcode-paths` contract entry state the same rule, the property owns it and the entry goes.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `safety-checks` (added by `add-exhaustive-safety-checks`, which archives first): every ordering of actions within a print or Box flow is checked against the rank-2 properties.

## Impact

- `installer/tests/gcode_flow/hardware.py`'s reactor gains injection points and a scheduler the checker controls. `qidi.py` gains QIDI's drying turns.
- `installer/tests/safety/` gains the ordering explorer, the rank-2 predicates, and the rank-2 regressions. `scripts/check_safety.py` runs it under the `safety` check.
- `openspec/contracts/safety/known.yaml` lists counterexamples until their fixes land. Rules that a property now owns leave `openspec/contracts/gcode-paths/`, `installer/tests/gcode_flow/checks.py`, and `installer/tests/klipper/test_macro_contract.py`.
- No change to what operators get, except fixes for counterexamples, each in its own PR with a changelog line.
