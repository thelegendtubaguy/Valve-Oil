## Context

See proposal.md for why. This change builds on `add-exhaustive-safety-checks`, which adds `openspec/contracts/safety/` (the properties, `actors.yaml`, and `known.yaml`), `scripts/check_safety.py`, and the `safety` check in `scripts/check_changed.py`. It starts once that change's group 1 has landed.

What exists today:

- **The harness** installs Valve Oil into each printer's stock `printer_data` and runs the slicer packs through Klipper's own G-code, macro, and config code. Klipper's modules come from Valve Oil's Klipper (v0.14 with QIDI's changes). QIDI's compiled modules are stand-ins in `qidi.py`, and the hardware is `hardware.py`'s.
- **Its reactor** runs timers when the clock passes them, in a single fixed order. Timers aren't greenlets as on the printer. A timer that waits moves the clock without letting another timer in. A timer that would wait on the G-code lock raises `HarnessGap`.
- **Klipper switches tasks** only where the reactor yields. That happens at a timer callback, at `reactor.pause`, at a wait on the G-code lock, and when a command arrives between two others. So the set of orderings is finite and can be listed.
- **QIDI's drying** turned every slot of a Box every 300 s with `RUN_STEPPER` and `G4 P5000`. Valve Oil's `box_heat` now takes QIDI's drying commands, so QIDI's timer never starts, and `box_spool_roll` turns the empty slots. `qidi.py` records the drying commands and sets the heater, but it has no timer.
- **The actors** grew from 40 modules to 56. The registry from `add-exhaustive-safety-checks` lists each one, what it can do, and what it checks before acting.

## Goals / Non-Goals

**Goals:**
- Try every injected event at every point where Klipper can switch tasks, up to a bound, on the real macros and modules.
- Keep the existing flow tests passing on the default schedule.

**Non-Goals:**
- **Host stalls and timing.** A slow main loop, a USB drop, or a late MCU reply isn't an ordering, and the harness doesn't model time to that grain.
- **The Rust services and the UI**, except the commands they send, which reach Klipper as commands and are injected as such.
- **QIDI's Klipper.** The harness runs Valve Oil's Klipper, the default. A counterexample that needs QIDI's toolhead, such as a drip move held in its lookahead queue, is out of reach and is listed in the contract README as not covered.

## Decisions

### Inject at yield points before adding greenlets

At each yield point, the checker either continues as the clock says or runs one injected event to completion, then continues. An injected event that itself waits (a `reactor.pause` or a wait on the G-code lock inside it) raises `HarnessGap` with the event and the point, and the checker records it as "needs task switching". This covers the bugs in proposal.md, all of which come down to one actor running at another's yield point.

Real greenlets, as in Klipper, follow only if the recorded `HarnessGap` injections show counterexamples that this misses. That is task 5.1, and it is decided from the results.

**Alternative:** greenlets first, as the earlier plan had it. They are the most expensive part, they touch every flow test, and most of what they would find is already found by running the injected event to completion.

### What gets injected

- **Actors.** Each entry in `actors.yaml` whose triggers can fire in the flow comes due, including vendor actors such as QIDI's drying and the flow runner.
- **Commands.** Each command Klipper registers and each macro Valve Oil installs that an operator can send, with the arguments the registry or the command's docs give. Sourcing commands from Klipper covers Valve Oil UI, the VO screen, Fluidd, and the console without a scan of each client's source.
- **Sensors.** Runout, a Box connecting or disconnecting, and the Box inlet or toolhead sensor changing.
- **Failures.** A Klipper error at that command, or a power cut followed by QIDI's power-loss resume.

### Bounds and pruning

One injected event per run at PR depth, and two in the deep run. States reached more than once are pruned by a hash of the printer's state, which includes the toolhead, the steppers' positions, heater targets, `print_stats`, `pause_resume`, saved variables, and each actor's own state. The bound for Box flows may need to be three if two finds nothing new. That is decided from results, as an open question.

### Flows

The harness's flows on each printer:

- start print;
- tool changes with and without a Box;
- runout and resume;
- pause, cancel, and end print;
- power-loss resume;
- Box load, unload, cut, eject, and timed heat across a print's end;
- bed soak;
- probe test;
- resonance sweep, Shake&Tune, and phase correction;
- the idle timeout and motors-off timer.

### QIDI's drying turns in the stand-in

`qidi.py`'s `BOX_START_DRYING` and `ENABLE_BOX_DRY` start QIDI's 300 s timer, which sends `RUN_STEPPER` and `G4 P5000` for each slot, whenever Valve Oil's `box_heat` doesn't take the command. On the default install `box_heat` takes it, so the timer never starts. The regression that removes the takeover starts it, and the check must then fail S2.1 or S2.5. The turns' shape comes from `openspec/observations/qidi-box/` and the harness notes in `qidi.py`.

### The rank-2 predicates

The S2 properties from the contract are checked after each step of each run. Where `installer/tests/gcode_flow/checks.py` or `installer/tests/klipper/test_macro_contract.py` already checks a rule a property now owns, such as purging only at the chute or the rear windows, the rule moves to the property and the old check goes. Where a `gcode-paths` contract entry states the same rule, the entry goes too. The contracts keep what they're good at, which is the command order inside a branch and the commands a branch must never send.

### Shipped bugs as regressions

Each regression is a patch under `installer/tests/safety/regressions/` with the property it must break:

- `box_heat` no longer taking QIDI's drying commands, so the turns land during probing (S2.1, S2.5);
- a runout from an unload handled after the cancel (S2.6);
- the `FLOW_STOP` deadlock leaving the nozzle hot (S2.4, S2.5);
- power-loss resume with cancelled parts, #366 (S2.7);
- the cutter strike read as a slip (S2.6).

## Risks / Trade-offs

- **[A stand-in is wrong, so a property passes that would fail on the printer]** → Each property names the stand-ins it rests on. Observations, `box_trace`, and hardware passes keep checking them.
- **[Running an injected event to completion hides an ordering inside it]** → Each such case is recorded as "needs task switching", and greenlets follow if any matters.
- **[CI time grows with flows × points × events]** → State-hash pruning, a bound of one at PR depth, and the `safety` check's own runner. The deep run happens at release.
- **[The first runs are red for a while]** → `known.yaml` lets fixes land one PR at a time.

## Migration Plan

It lands in stages, each its own PR to `dev`:

1. Injection points in the reactor and QIDI's drying turns.
2. The explorer with the S2 predicates, on one printer's flows.
3. Every printer, the regressions, and the deep bound.
4. The contract and checks clean-up.

Fixes for counterexamples go in their own PRs. To roll back, revert the PR. The checks change no shipped file.

## Open Questions

- Whether Box flows need a bound of three in the deep run.
- Whether any recorded "needs task switching" case justifies real greenlets.
