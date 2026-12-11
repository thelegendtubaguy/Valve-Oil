## Context

See proposal.md for why. This change builds on `add-exhaustive-safety-checks`, which adds `openspec/contracts/safety/` (the properties, `actors.yaml`, and `known.yaml`), `scripts/check_safety.py`, and the `safety` check in `scripts/check_changed.py`. It starts once that change's group 1 has landed.

What exists today:

- **The harness** installs Valve Oil into each printer's stock `printer_data` and runs the slicer packs through Klipper's own G-code, macro, and config code. Klipper's modules come from Valve Oil's Klipper (v0.14 with QIDI's changes). QIDI's compiled modules are stand-ins in `qidi.py`, and the hardware is `hardware.py`'s.
- **Its reactor** runs timers when the clock passes them, in a single fixed order. Timers aren't greenlets as on the printer. A timer that waits moves the clock without letting another timer in, so a print from the SD card, which runs inside the card's work timer, runs no other timer from start to end. A timer that would wait on the G-code lock raises `HarnessGap`.
- **Klipper switches tasks** only where the reactor yields. A timer can run at any wait (`reactor.pause`). A command, or a timer that sends G-code, takes the G-code lock, which a running command holds until it returns, macros included. So commands land only between top-level commands: lines of the print file, or the flow's own commands. The set of orderings is finite and can be listed.
- **QIDI's drying** turned every slot of a Box every 300 s with `RUN_STEPPER` and `G4 P5000`. Valve Oil's `box_heat` now takes QIDI's drying commands, so QIDI's timer never starts, and `box_spool_roll` turns the empty slots. `qidi.py` records the drying commands and sets the heater, but it has no timer.
- **The actors** grew from 40 modules to 56. The registry from `add-exhaustive-safety-checks` lists each one, what it can do, and what it checks before acting.

What it costs, measured on dev at 55e41366 on one core with a warm cache:

| Step | Time |
|---|---|
| Build a `FlowPrinter` | ~105 ms |
| A whole Orca print start, in process | 7–10 ms |
| `fork()` and exit | ~1.5 ms |
| `fork()`, then finish a print start | ~14 ms |
| Rebuild, then replay a print start | ~118 ms |

A print start on each printer has about 55 waits and about 70 top-level lines. Its macros send 320 to 530 commands, with or without a Box. Each printer registers about 395 commands. Sent bare on an idle printer, 89 of them changed what the printer did or held. CI's `core-tests` job takes about 2.5 minutes.

## Goals / Non-Goals

**Goals:**
- Run background timers in every flow test, as Klipper does.
- Try every injected event at every point where it could arrive, up to a bound, on the real macros and modules, from each start state the contract lists.
- Fit the PR-depth run in 5 minutes of the `safety` job on a GitHub-hosted runner.

**Non-Goals:**
- **Host stalls and timing.** A slow main loop, a USB drop, a late MCU reply, or a full Box move queue (#648) isn't an ordering, and the harness doesn't model time to that grain.
- **Stand-ins that are wrong.** An ordering check rests on the stand-ins. A bug in what QIDI's code does, such as the unload slot in #663, needs the real-module harness or a trace.
- **The Rust services and the UI**, except the commands they send, which reach Klipper as commands and are injected as such.
- **QIDI's Klipper.** The harness runs Valve Oil's Klipper, the default. A counterexample that needs QIDI's toolhead, such as a drip move held in its lookahead queue, is out of reach and is listed in the contract README as not covered.

## Decisions

### Background timers run on the default schedule

When a timer waits, the reactor runs the other timers that come due during the wait, each to completion, before the waiting timer goes on. That is what Klipper's greenlets do, except that a timer which itself waits finishes before the one it interrupted. A timer that would wait on the G-code lock a command holds tries again after that command, as Klipper's would.

Every existing flow test then runs Valve Oil's background actors during its prints, for the cost of the timers' own work. A flow test that fails on this is a counterexample like any other. It's fixed, or recorded in `known.yaml` with its issue. The PR records the `gcode_flow` suite's time before and after.

**Alternative:** keep the fixed schedule and leave background actors to the explorer. The explorer tries each one at each point, but only one or two per run, while the printer runs all of them all the time.

### Inject where events really arrive

The checker controls the schedule. At each point it either goes on as the clock says or runs one injected event to completion, then goes on. The points are:

- each wait, for actors that don't send G-code;
- each boundary between top-level commands, for operator commands, sensors, and actors that send G-code;
- each of both, for failures.

An event is never injected inside a macro, because nothing can arrive there on the printer. An injected event that itself waits on something only another task can finish raises `HarnessGap`, with the event and the point, and the checker records it as "needs task switching". This covers the bugs in proposal.md, all of which come down to one actor running at another's yield point. Real greenlets follow only if a recorded case could break a property. That is task 5.1.

### Each run forks at its point

The checker runs the flow once and forks the process at each point. The child injects the event and finishes the flow, and the parent goes on to the next point. A run costs the event and the rest of the flow, about ten times less than rebuilding the printer and replaying up to the point. Children run on every core.

A child stops as soon as its state matches the uninjected run's state at the same step. The event left nothing behind, so the rest of the run would repeat the uninjected one. Most events stop there within a few commands.

### What gets injected

- **Actors.** Each entry in `actors.yaml` whose triggers can fire in the flow comes due, including vendor actors such as QIDI's drying and the flow runner.
- **Commands.** Each command Klipper registers and each macro Valve Oil installs that an operator can send, with the arguments the registry or the command's docs give. Sourcing commands from Klipper covers Valve Oil UI, the VO screen, Fluidd, and the console without a scan of each client's source. Internal macros, whose names start with `_`, run only from their callers. The old command names `vo_renamed_commands` keeps run the same command as their new name and are left out.
- **Sensors.** Runout, a Box connecting or disconnecting, and the Box inlet or toolhead sensor changing.
- **Failures.** A Klipper error at that command, a Klipper restart, or a power cut, each followed by QIDI's power-loss resume where the printer offers it.

Before the flows, the checker sends each command once on each printer while idle, homed, printing, and paused. A command that changes nothing in any phase is injected nowhere.

### Start states

Each flow runs from each start state the contract lists that applies to it. The first list:

- no Box;
- a Box attached and in use;
- a Box attached with Use QIDI Box off;
- `enable_box` set with no Box attached (#464);
- an external spool with a Box attached (#553);
- filament at the toolhead or not;
- a part on the bed after a print's end (#563);
- a paused print, including one Klipper restarted (#655).

A start state is a set of saved variables, config values, and stand-in settings, so each costs one more run of the flow before any injection.

### Bounds and pruning

PR depth injects one event per run. The deep run injects two, and the second is an actor, a sensor, or a failure, not an operator command.

Points are pruned by the state each reaches. PR depth uses a coarse state that leaves out positions and the file offset: the flow's phase, the homed axes, heater targets, `print_stats`, `pause_resume`, the Box's state, saved variables, and each actor's own state. A print's many lines in one phase then count as one point. The deep run uses the full state, with the toolhead's and steppers' positions, so a rule that depends on where the nozzle is, such as the rear windows, is checked at every point there.

Measured costs give PR depth about 15 states per flow, about 100 events, and 5–15 ms a run. That's 1–2 thousand runs per flow and printer, and 5–15 minutes of CPU over every flow and printer, which is 2–4 minutes on a 4-core runner. If it passes 5 minutes, the job splits by printer before the bound or pruning changes. The deep run gets the same split and runs at release and by dispatch.

The bound for Box flows may need to be three if two finds nothing new. That is decided from results, as an open question.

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

The S2 properties from the contract are checked after each step of each run. This change adds two:

- **S2.8 Resume where it paused.** After a resume, including power-loss resume and a resume after a Klipper restart, the first print move starts at the print's height, with filament at the toolhead.
- **S2.9 No Z onto a part.** From a print's first layer until the next print's start, no flow or background actor homes or probes Z. An operator's own home or probe command is the exception.

Where `installer/tests/gcode_flow/checks.py` or `installer/tests/klipper/test_macro_contract.py` already checks a rule a property now owns, such as purging only at the chute or the rear windows, the rule moves to the property and the old check goes. Where a `gcode-paths` contract entry states the same rule, the entry goes too. The contracts keep what they're good at, which is the command order inside a branch and the commands a branch must never send.

### Shipped bugs as regressions

Each regression is a patch under `installer/tests/safety/regressions/` with the property it must break:

- `box_heat` no longer taking QIDI's drying commands, so the turns land during probing (S2.1, S2.5);
- a runout from an unload handled after the cancel (S2.6);
- the `FLOW_STOP` deadlock leaving the nozzle hot (S2.4, S2.5);
- power-loss resume with cancelled parts, #366 (S2.7);
- the cutter strike read as a slip (S2.6);
- QIDI's flows homing Z after a print's end, #563 (S2.9);
- power-loss resume of a paused print at its lifted height, #655 (S2.8).

## Risks / Trade-offs

- **[A stand-in is wrong, so a property passes that would fail on the printer]** → Each property names the stand-ins it rests on. Observations, `box_trace`, the real-module harness, and hardware passes keep checking them.
- **[Running an injected event to completion hides an ordering inside it]** → Each such case is recorded as "needs task switching", and greenlets follow if any matters.
- **[The coarse state at PR depth merges points a property tells apart]** → The deep run uses the full state. A counterexample it finds that PR depth missed adds what told the points apart to the coarse state.
- **[CI time grows with flows × points × events × start states]** → Forking, stopping a run once it rejoins the uninjected one, the coarse state, and commands that change nothing left out. The 5-minute budget splits the job by printer before it grows. The deep run happens at release.
- **[Background timers in the flow tests make the `gcode_flow` suite slower or red]** → The PR records the suite's time before and after, and failures are counterexamples handled like the explorer's.
- **[The first runs are red for a while]** → `known.yaml` lets fixes land one PR at a time.

## Migration Plan

It lands in stages, each its own PR to `dev`:

1. Background timers on the default schedule, injection points, and QIDI's drying turns.
2. The explorer with the S2 predicates, on the Max 4's flows and start states.
3. Every printer, the regressions, and the deep bound.
4. The contract and checks clean-up.

Fixes for counterexamples go in their own PRs. To roll back, revert the PR. The checks change no shipped file.

## Open Questions

- Whether Box flows need a bound of three in the deep run.
- Whether any recorded "needs task switching" case justifies real greenlets.
