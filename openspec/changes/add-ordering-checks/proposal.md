## Why

The owner's second rank is that Valve Oil never fails a print. Several of the bugs that broke it came from an unlucky order, not from a wrong value:

- QIDI's drying turned the Box motors while the printer probed, and Klipper shut down.
- A runout from an unload was handled after the cancel that stopped it.
- `FLOW_STOP` deadlocked and left the nozzle hot.
- Power-loss resume restarted inside a cancelled part (#366).
- A cutter strike was read as an X/Y slip.

Others came from the state the printer was in when a flow started:

- `enable_box` set with no Box attached sent the print's tool to QIDI's Box code, and the print paused on a filament mismatch (#464).
- With a Box attached, a print meant for the external spool called the Box's first slot (#553).
- An external spool unload after a print homed Z onto the part (#563).
- A paused print restarted after a Klipper restart and printed 5 mm above the part (#655).

The G-code flow harness (`installer/tests/gcode_flow/`) runs Valve Oil's real macros and modules through Klipper's own code. Its reactor runs timers in one fixed order, and it doesn't run a timer inside another one. A print from the SD card runs inside its work timer, so no background actor ever runs during a print in today's flow tests. On dev at 55e41366, a whole Orca print start ran one timer callback on each printer, the SD card's, while about 13 other timers were registered. A test checks the order its author thought of, and nothing tries the others. Its flows vary only whether a Box is attached. `installer/klipper/extras/` has grown from 40 modules to 56, and many of the new ones run on timers or events and can move, heat, or act on a print.

`add-exhaustive-safety-checks` adds the rank-2 properties and an actor registry that lists every such actor with what it checks before acting. This change uses that registry. It tries each actor, operator command, sensor event, and failure at every point where one could arrive during a print, Box, or calibration flow. It runs each flow from each state operators start it in, and it checks the rank-2 properties.

## What Changes

- **Background timers in every flow test.** The harness's reactor runs a timer that comes due while another one waits, as Klipper does, so the existing flow tests run Valve Oil's background actors during prints.
- **Ordering check.** It runs the harness's print, Box, and calibration flows on each printer. At each point where an event could arrive, it injects one and checks that nothing moves, heats, extrudes, or acts on a print where or when it mustn't. The event can be a registered actor coming due, an operator command, a sensor firing, or a failure. Commands arrive between top-level commands, and timers at each wait. Up to two events are injected in the deep run.
- **Start states.** Each flow runs from the states operators start it in, including Box off, `enable_box` with no Box, an external spool with a Box, a part on the bed after a print, and a paused print.
- **Commands from Klipper, not from clients.** Operator commands come from Klipper's registered commands and Valve Oil's macros. That covers Valve Oil UI, the VO screen, Fluidd, and the console alike, without scanning each client's source.
- **QIDI's drying timer in the stand-in.** `qidi.py` gets QIDI's 300 s `RUN_STEPPER` turns for when Valve Oil's `box_heat` doesn't take the drying commands, so the regression that removes that takeover can fail.
- **Two more rank-2 properties.** A resume continues at the print's height with filament loaded (#655), and nothing homes or probes Z onto a part (#563).
- **Rank-2 regressions.** The bugs above are put back one at a time, and each must make the check fail on its property.
- **A time budget.** The check runs in the `safety` job, beside the other CI jobs, and fits in 5 minutes at PR depth. Only changes to what it covers run it.
- **Contract clean-up.** Where a safety property and a `gcode-paths` contract entry state the same rule, the property owns it and the entry goes.

This change leaves out host stalls and timing, the Rust services and the UI except the commands they send, and QIDI's Klipper. design.md gives the reasons. Bugs that come from a stand-in being wrong, such as the unload slot in #663, need the real-module harness, not more orderings.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `safety-checks` (added by `add-exhaustive-safety-checks`, which archives first): every ordering of actions within a print or Box flow is checked against the rank-2 properties, from each start state the contract lists.

## Impact

- `installer/tests/gcode_flow/hardware.py`'s reactor runs due timers inside a waiting timer, and gains injection points and a scheduler the checker controls. `qidi.py` gains QIDI's drying turns. The existing flow tests take somewhat longer, and the PR records by how much.
- `installer/tests/safety/` gains the ordering explorer, the rank-2 predicates, the start states, and the rank-2 regressions. `scripts/check_safety.py` runs it under the `safety` check.
- `openspec/contracts/safety/properties.yaml` gains S2.8 and S2.9, and the contract lists the flows' start states. `known.yaml` lists counterexamples until their fixes land. Rules that a property now owns leave `openspec/contracts/gcode-paths/`, `installer/tests/gcode_flow/checks.py`, and `installer/tests/klipper/test_macro_contract.py`.
- No change to what operators get, except fixes for counterexamples, each in its own PR with a changelog line.
